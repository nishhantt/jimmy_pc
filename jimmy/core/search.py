"""Web search + page extraction.

DuckDuckGo is used for results (no API key).  The top few pages are fetched in
parallel and reduced to their main article text so the LLM gets clean context
instead of navigation chrome.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import urllib.parse
from datetime import datetime

import httpx

from ..config import Config
from .models import SearchBundle, SearchResult

log = logging.getLogger(__name__)

_SKIP_DOMAINS = {
    "facebook.com",
    "instagram.com",
    "x.com",
    "twitter.com",
    "tiktok.com",
    "pinterest.com",
    "youtube.com",
    "youtu.be",
    "reddit.com",
    "quora.com",
}

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

_NEWS_WORDS = re.compile(
    r"\b(?:latest|news|today|tonight|current|breaking|live|update|updates|"
    r"price today|stock|score|match|election|result)\b",
    re.IGNORECASE,
)


def _sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+", text)
    return [p.strip() for p in parts if len(p.strip()) > 25]


class SearchService:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.max_results = int(config.get("search.max_results", 5))
        self.fetch_pages = int(config.get("search.fetch_pages", 3))
        self.timeout = float(config.get("search.timeout", 8))
        self.region = config.get("search.region", "us-en")
        self.cache_minutes = float(config.get("search.cache_minutes", 10))
        self._cache: dict[str, tuple[float, SearchBundle]] = {}

    # ------------------------------------------------------------------
    async def search(self, query: str, news: bool | None = None) -> SearchBundle:
        query = query.strip()
        key = query.lower()
        cached = self._cache.get(key)
        if cached and time.time() - cached[0] < self.cache_minutes * 60:
            return cached[1]

        instant = await self._instant_answer(query)
        want_news = bool(news if news is not None else _NEWS_WORDS.search(query))

        results = await asyncio.to_thread(self._ddg_search, query, want_news)
        if not results and want_news:
            results = await asyncio.to_thread(self._ddg_search, query, False)

        results = results[: self.max_results]
        if self.fetch_pages > 0:
            await self._hydrate(results, self.fetch_pages)

        bundle = SearchBundle(query=query, results=results, instant=instant)
        self._cache[key] = (time.time(), bundle)
        if len(self._cache) > 80:
            oldest = min(self._cache, key=lambda k: self._cache[k][0])
            self._cache.pop(oldest, None)
        return bundle

    # ------------------------------------------------------------------
    def _ddg_search(self, query: str, news: bool) -> list[SearchResult]:
        try:
            from ddgs import DDGS

            with DDGS(timeout=8) as ddgs:
                if news:
                    raw = list(
                        ddgs.news(
                            query,
                            region=self.region,
                            safesearch="moderate",
                            timelimit="w",
                            max_results=self.max_results,
                        )
                    )
                else:
                    raw = list(
                        ddgs.text(
                            query,
                            region=self.region,
                            safesearch="moderate",
                            max_results=self.max_results,
                        )
                    )
        except Exception as exc:
            log.warning("DuckDuckGo search failed: %s", exc)
            return []

        results: list[SearchResult] = []
        for item in raw:
            url = item.get("href") or item.get("url") or item.get("link") or ""
            title = item.get("title") or url
            snippet = item.get("body") or item.get("excerpt") or item.get("snippet") or ""
            if not url:
                continue
            if item.get("date"):
                snippet = f"({item['date']}) {snippet}"
            results.append(
                SearchResult(
                    title=re.sub(r"\s+", " ", title).strip(),
                    url=url,
                    snippet=re.sub(r"\s+", " ", snippet).strip(),
                )
            )
        return results

    # ------------------------------------------------------------------
    async def _instant_answer(self, query: str) -> str:
        try:
            params = {"q": query, "format": "json", "no_html": 1, "skip_disambig": 1}
            async with httpx.AsyncClient(timeout=4, headers={"User-Agent": _USER_AGENT}) as client:
                response = await client.get("https://api.duckduckgo.com/", params=params)
                data = response.json()
            for key in ("AbstractText", "Answer", "Definition"):
                value = (data.get(key) or "").strip()
                if len(value) > 40:
                    return value
        except Exception as exc:
            log.debug("instant answer failed: %s", exc)
        return ""

    # ------------------------------------------------------------------
    async def _hydrate(self, results: list[SearchResult], limit: int) -> None:
        candidates = [r for r in results if self._worth_fetching(r.url)][:limit]
        if not candidates:
            return
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout, connect=4),
            follow_redirects=True,
            headers={"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
        ) as client:
            contents = await asyncio.gather(
                *(self._fetch(client, result.url) for result in candidates),
                return_exceptions=True,
            )
        for result, content in zip(candidates, contents):
            if isinstance(content, str) and content:
                result.content = content

    @staticmethod
    def _worth_fetching(url: str) -> bool:
        try:
            host = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")
        except Exception:
            return False
        if not host or host in _SKIP_DOMAINS:
            return False
        if url.lower().endswith((".pdf", ".zip", ".exe", ".mp4", ".jpg", ".png")):
            return False
        return True

    async def _fetch(self, client: httpx.AsyncClient, url: str) -> str:
        try:
            response = await client.get(url)
            if response.status_code >= 400:
                return ""
            content_type = response.headers.get("content-type", "")
            if "html" not in content_type and "text" not in content_type:
                return ""
            html = response.text
            if len(html) > 2_500_000:
                html = html[:2_500_000]
        except Exception:
            return ""
        return await asyncio.to_thread(self._extract, html, url)

    @staticmethod
    def _extract(html: str, url: str) -> str:
        text = ""
        try:
            import trafilatura

            text = trafilatura.extract(
                html,
                url=url,
                include_comments=False,
                include_tables=False,
                favor_precision=True,
            ) or ""
        except Exception:
            text = ""
        if len(text) < 160:
            try:
                from bs4 import BeautifulSoup

                soup = BeautifulSoup(html, "lxml")
                for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form"]):
                    tag.decompose()
                text = soup.get_text(" ", strip=True)
            except Exception:
                text = ""
        text = re.sub(r"\s+", " ", text).strip()
        return text[:2200]


# ----------------------------------------------------------------------
def context_block(bundle: SearchBundle) -> str:
    now = datetime.now().strftime("%A, %d %B %Y, %I:%M %p")
    lines = [f"Current date and time: {now}", "", "Sources:"]
    if bundle.instant:
        lines.append(f"Quick fact: {bundle.instant}")
    for index, result in enumerate(bundle.results, start=1):
        body = (result.content or result.snippet or "")[:1800]
        lines.append(
            f"[{index}] {result.title}\nURL: {result.url}\n{body}\n"
        )
    return "\n".join(lines).strip()


def extractive_answer(bundle: SearchBundle) -> str:
    if bundle.instant:
        return bundle.instant
    chunks: list[str] = []
    for result in bundle.results[:3]:
        text = result.content or result.snippet
        for sentence in _sentences(text)[:2]:
            if sentence.lower() not in {c.lower() for c in chunks}:
                chunks.append(sentence)
        if len(chunks) >= 4:
            break
    if not chunks:
        return ""
    return "Here's the short version from the web: " + " ".join(chunks[:4])


def sources_payload(bundle: SearchBundle) -> list[dict]:
    seen = set()
    payload = []
    for result in bundle.results:
        host = urllib.parse.urlparse(result.url).netloc.removeprefix("www.")
        if result.url in seen:
            continue
        seen.add(result.url)
        payload.append(
            {
                "title": result.title,
                "url": result.url,
                "domain": host,
            }
        )
    return payload
