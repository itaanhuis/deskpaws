"""Browser control: open URLs and run searches in the user's default browser.

These only *launch* the user's browser (visible to the user), so they are allowed
in offline mode. Agent-side web reading lives in ``web.py`` behind the online toggle.
"""

from __future__ import annotations

import re
import webbrowser
from urllib.parse import quote_plus, urlparse

from ..config import Settings
from . import ToolContext, ToolError, params, tool

SEARCH_ENGINES = {
    "duckduckgo": ("https://duckduckgo.com/?q={q}", "https://duckduckgo.com"),
    "startpage": ("https://www.startpage.com/do/search?q={q}", "https://www.startpage.com"),
    "google": ("https://www.google.com/search?q={q}", "https://www.google.com"),
    "bing": ("https://www.bing.com/search?q={q}", "https://www.bing.com"),
}


def search_url(settings: Settings, query: str) -> str:
    template, _ = SEARCH_ENGINES.get(settings.agent.search_engine, SEARCH_ENGINES["duckduckgo"])
    return template.format(q=quote_plus(query))


def search_url_home(settings: Settings) -> str:
    return SEARCH_ENGINES.get(settings.agent.search_engine, SEARCH_ENGINES["duckduckgo"])[1]


def normalize_url(url: str) -> str:
    url = url.strip().strip("<>\"'")
    if not url:
        raise ToolError("Empty URL")
    if not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ToolError("Only http(s) links can be opened.")
    if not parsed.netloc or " " in parsed.netloc:
        raise ToolError("That does not look like a valid web address.")
    return url


@tool(
    "open_url",
    "Open a web page in the user's default browser.",
    params({"url": {"type": "string", "description": "Full URL or domain, e.g. https://example.com"}}, ["url"]),
    group="browser",
)
def open_url(ctx: ToolContext, url: str) -> str:
    url = normalize_url(url)
    if not webbrowser.open(url, new=2):
        raise ToolError("Could not open the browser.")
    return f"Opened {url} in the browser."


@tool(
    "browser_search",
    "Search the web in the user's browser (opens a search results page for the user to see).",
    params({"query": {"type": "string", "description": "Search terms"}}, ["query"]),
    group="browser",
)
def browser_search(ctx: ToolContext, query: str) -> str:
    url = search_url(ctx.settings, query)
    if not webbrowser.open(url, new=2):
        raise ToolError("Could not open the browser.")
    return f"Opened a search for '{query}' in the browser."
