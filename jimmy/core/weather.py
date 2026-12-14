"""Weather without an API key (wttr.in + IP-based location)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

log = logging.getLogger(__name__)

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Jimmy/1.0"


@dataclass
class Weather:
    place: str
    temp_c: float
    feels_c: float
    condition: str
    humidity: int
    wind_kmph: float
    high_c: float | None = None
    low_c: float | None = None
    rain_chance: int | None = None

    def markdown(self) -> str:
        lines = [
            f"**{self.place}** — {self.condition}, **{self.temp_c:.0f}°C**",
            f"- Feels like {self.feels_c:.0f}°C",
            f"- Humidity {self.humidity}%, wind {self.wind_kmph:.0f} km/h",
        ]
        if self.high_c is not None and self.low_c is not None:
            lines.append(f"- Today: {self.low_c:.0f}°C to {self.high_c:.0f}°C")
        if self.rain_chance:
            lines.append(f"- Chance of rain: {self.rain_chance}%")
        return "\n".join(lines)

    def spoken(self) -> str:
        text = f"In {self.place} it's {self.condition.lower()} and {self.temp_c:.0f} degrees"
        if self.high_c is not None and self.low_c is not None:
            text += f", with a high of {self.high_c:.0f} and a low of {self.low_c:.0f}"
        if self.rain_chance:
            text += f". There's a {self.rain_chance} percent chance of rain"
        return text + "."


async def _place_from_ip(client: httpx.AsyncClient) -> str:
    try:
        response = await client.get("https://ipapi.co/json/", timeout=4)
        data = response.json()
        return (data.get("city") or "").strip()
    except Exception:
        return ""


def _parse(data: dict, fallback_place: str) -> Weather | None:
    try:
        current = (data.get("current_condition") or [{}])[0]
        area = (data.get("nearest_area") or [{}])[0]
        place = ""
        try:
            place = area["areaName"][0]["value"]
        except (KeyError, IndexError):
            place = fallback_place
        if not place:
            place = fallback_place or "your area"

        desc = ""
        try:
            desc = current["weatherDesc"][0]["value"]
        except (KeyError, IndexError):
            desc = "clear"

        high = low = None
        rain = None
        days = data.get("weather") or []
        if days:
            try:
                high = float(days[0]["maxtempC"])
                low = float(days[0]["mintempC"])
            except (KeyError, ValueError):
                pass
            try:
                hourly = days[0].get("hourly") or []
                chances = [int(h["chanceofrain"]) for h in hourly if h.get("chanceofrain")]
                if chances:
                    rain = max(chances)
            except (KeyError, ValueError):
                pass

        return Weather(
            place=place,
            temp_c=float(current.get("temp_C", 0)),
            feels_c=float(current.get("FeelsLikeC", current.get("temp_C", 0))),
            condition=desc,
            humidity=int(current.get("humidity", 0) or 0),
            wind_kmph=float(current.get("windspeedKmph", 0) or 0),
            high_c=high,
            low_c=low,
            rain_chance=rain,
        )
    except Exception as exc:
        log.debug("weather parse failed: %s", exc)
        return None


async def get_weather(city: str = "") -> Weather | None:
    headers = {"User-Agent": _UA}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(7, connect=4), headers=headers) as client:
            place = city.strip()
            if not place:
                place = await _place_from_ip(client)
            target = place or ""
            url = f"https://wttr.in/{target}?format=j1" if target else "https://wttr.in/?format=j1"
            response = await client.get(url)
            if response.status_code >= 400:
                return None
            return _parse(response.json(), place)
    except Exception as exc:
        log.warning("weather lookup failed: %s", exc)
        return None
