from __future__ import annotations

from jimmy.core.apps import AppCatalog, _clean_name


def test_clean_name() -> None:
    assert _clean_name("  The Chrome app ") == "chrome"
    assert _clean_name("my downloads folder") == "downloads"
    assert _clean_name("VS Code for me") == "vs code"
    assert _clean_name("Spotify!") == "spotify"


def _catalog() -> AppCatalog:
    catalog = AppCatalog()
    catalog._indexed = True  # skip scanning the start menu in tests
    catalog._start_menu = {}
    return catalog


def test_system_aliases() -> None:
    catalog = _catalog()
    assert catalog.resolve("notepad").kind == "exe"
    assert catalog.resolve("calculator").target.lower().endswith("calc.exe")
    assert catalog.resolve("wifi").kind == "uri"
    assert catalog.resolve("wifi").target.startswith("ms-settings:")


def test_sites_and_folders() -> None:
    catalog = _catalog()
    youtube = catalog.resolve("youtube")
    assert youtube.kind == "url"
    assert "youtube.com" in youtube.target

    downloads = catalog.resolve("downloads")
    assert downloads.kind == "path"
    assert downloads.target.endswith("Downloads")

    assert catalog.resolve("downloads folder").kind == "path"


def test_unknown_app() -> None:
    catalog = _catalog()
    assert catalog.resolve("definitely not an app 12345").kind == "unknown"


def test_unrelated_phrases_do_not_match_long_shortcut_names() -> None:
    catalog = _catalog()
    catalog._start_menu = {
        "what is new in the latest version": r"C:\ProgramData\WinRAR\whatsnew.lnk",
    }
    assert catalog.resolve("youtube in chrome").kind == "unknown"
    assert catalog.resolve("login page in github").kind == "unknown"
    assert catalog.resolve("in this open the").kind == "unknown"


def test_typos_still_match_known_targets() -> None:
    catalog = _catalog()
    assert catalog.resolve("notpad").target.lower().endswith("notepad.exe")
    assert catalog.resolve("netflx").target == "https://www.netflix.com"
    assert catalog.resolve("whatsap").target == "https://web.whatsapp.com"


def test_site_page_resolution() -> None:
    from jimmy.core.apps import resolve_web_target, site_lookup, site_page_target

    assert site_lookup("github.com") == ("https://github.com", "github.com")
    assert site_lookup("github com") == ("https://github.com", "github")
    assert site_lookup("amazon.in")[0] == "https://amazon.in"
    assert site_page_target("github", "login")[0] == "https://github.com/login"
    assert site_page_target("github", "pull requests")[0] == "https://github.com/pulls"
    assert site_page_target("chrome", "settings")[0] == "chrome://settings"
    assert resolve_web_target("login page in github")[0] == "https://github.com/login"
    assert resolve_web_target("the login page", "github")[0] == "https://github.com/login"
    assert resolve_web_target("cats", "github") is None



def test_domain_becomes_url() -> None:
    catalog = _catalog()
    target = catalog.resolve("example.com")
    assert target.kind == "url"
    assert target.target.startswith("https://")
