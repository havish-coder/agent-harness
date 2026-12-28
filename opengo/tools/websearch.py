"""`web_search(query)`: numbered titles, addresses and short extracts from the web (scale S1b, rebuilt in ADR 0083).

The first version read DuckDuckGo's results page, which is made for browsers; since December 2026 DuckDuckGo refuses programs, so every
search failed. Now several services stand in line and the next one is asked when one fails: Parallel and Exa, which let programs search
without a key (measured 2026-12-28: Parallel 15 searches of 15, Exa a handful before its limit), and DuckDuckGo last. One you saved a key for goes first. A service that failed is left alone for ten minutes.

Every request goes through `fetch()` (web.py), so its guards apply: public addresses only, time and byte limits. The results arrive fenced as
untrusted content. A reply in a shape we don't know is a failure like any other: the next service is asked, nothing is guessed.
"""
import json
import os
import re
import socket
import time
from collections.abc import Callable
from html.parser import HTMLParser
from typing import NamedTuple
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx

from opengo.providers.factory import SEARCH_KEYS
from opengo.security.netguard import Blocked, Resolver
from opengo.tools.base import Tool, tool
from opengo.tools.web import DifferentSite, fetch

DUCK_URL = "https://html.duckduckgo.com/html/"
MAX_RESULTS = 10
EXTRACT_CHARS = 400            # of each result, less when many are asked for: Exa alone sends 13,000 characters for five
ALL_EXTRACTS = 2_500
TIMEOUT = 12.0                 # seconds for one service, so three that are silent don't take a minute
REST = 600                     # seconds a service that failed is left alone


class Result(NamedTuple):
    title: str
    url: str
    extract: str
    date: str = ""


class Failed(Exception):
    """A service gave no usable answer. The reason is ours, never the service's words: an error reaches the model without a fence."""


def call_tool(get: Callable, url: str, name: str, arguments: dict, headers: dict) -> str:
    """One `tools/call` to a search service that speaks MCP over HTTP: the text of its answer. (Not a server in `mcp_servers`: the tool keeps
    its name, its rules and its guards whoever answers.)"""
    response, body = get(url, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
                         {"Accept": "application/json, text/event-stream", "User-Agent": "python-httpx", **headers})
    if response.status_code >= 400:
        raise Failed({403: "it refused the request", 429: "its free limit is used up for now"}.get(response.status_code, f"HTTP {response.status_code}"))
    text = body.decode("utf-8", errors="replace")
    events = [line[5:] for line in text.split("\n") if line.startswith("data:")]          # an event stream, or plain JSON (not splitlines: a result may hold a U+2028)
    try:
        result = json.loads(events[-1] if events else text)["result"]
        if result.get("isError"):                 # Exa says "used up" this way, with HTTP 200
            raise Failed("its free limit is used up for now" if "rate limit" in str(result).lower() or "rateLimited" in str(result) else "it reported an error")
        return "\n".join(part["text"] for part in result["content"] if part.get("type") == "text")
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Failed("its answer has changed shape") from None


def exa(query: str, count: int, get: Callable) -> list[Result]:
    key = os.environ.get(SEARCH_KEYS["exa"])
    text = call_tool(get, "https://mcp.exa.ai/mcp", "web_search_exa", {"query": query, "objective": query, "numResults": count}, {"x-api-key": key} if key else {})
    found = []
    for block in re.split(r"^(?=Title: .*\nURL: )", text, flags=re.M):
        if head := re.match(r"Title: (.*)\nURL: (\S+)\n(?:Published: (\S+)\n)?(?:Author: .*\n)?(?:Highlights:|Text:)?", block):
            found.append(Result(head[1], head[2], block[head.end():], head[3] or ""))
    if text.strip() and not found and "no results" not in text.lower()[:200]:
        raise Failed("its answer has changed shape")
    return found


def parallel(query: str, count: int, get: Callable) -> list[Result]:
    key = os.environ.get(SEARCH_KEYS["parallel"])
    text = call_tool(get, "https://search.parallel.ai/mcp", "web_search", {"objective": query, "search_queries": [query]}, {"Authorization": f"Bearer {key}"} if key else {})
    try:
        return [Result(r.get("title") or r["url"], r["url"], "\n".join(r.get("excerpts") or []), r.get("publish_date") or "") for r in json.loads(text)["results"]]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Failed("its answer has changed shape") from None


class DuckResults(HTMLParser):
    """DuckDuckGo's HTML results page to `results`: one dict (title, href, snippet, ad) per `a.result__a`, with its
    `.result__snippet` text. ponytail: a snippet ends at its own closing tag, so a snippet in a div with a div inside is cut short."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results, self.ad, self.field, self.tag = [], False, None, None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if "result" in classes:                                  # a new result container: it says whether it is an ad
            self.ad = "result--ad" in classes
        if "result__a" in classes:
            self.results.append({"title": "", "href": attrs.get("href") or "", "snippet": "",
                                 "ad": self.ad or "result--ad" in classes})
            self.field, self.tag = "title", tag
        elif "result__snippet" in classes and self.results:
            self.field, self.tag = "snippet", tag

    def handle_endtag(self, tag):
        if tag == self.tag:
            self.field = self.tag = None

    def handle_data(self, data):
        if self.field:
            self.results[-1][self.field] += data


def real_url(href: str) -> str | None:
    """The page a result points at: DuckDuckGo wraps links as `//duckduckgo.com/l/?uddg=<address>`. None for an ad
    (`/y.js`) or anything that isn't http(s)."""
    url = urljoin(DUCK_URL, href)
    parts = urlsplit(url)
    if parts.hostname and parts.hostname.endswith("duckduckgo.com"):
        if parts.path.startswith("/y.js"):
            return None
        if parts.path.startswith("/l/") and "uddg" in parse_qs(parts.query):
            url = parse_qs(parts.query)["uddg"][0]
    return url if url.startswith(("http://", "https://")) else None


def duckduckgo(query: str, count: int, get: Callable) -> list[Result]:
    response, body = get(f"{DUCK_URL}?{urlencode({'q': query})}", None, {})
    if response.status_code >= 400:
        raise Failed(f"HTTP {response.status_code}")
    html = body.decode(response.encoding or "utf-8", errors="replace")
    parser = DuckResults()
    parser.feed(html)
    parser.close()
    found = [Result(r["title"], url, r["snippet"]) for r in parser.results if not r["ad"] and (url := real_url(r["href"]))]
    if not found and (response.status_code == 202 or "anomaly" in html.lower() or not re.search(r'class="[^"]*\bresults\b|id="links"', html)):
        raise Failed("it refuses automated searches")           # its page for programs: we stop there, and don't pose as a browser
    return found


SERVICES = {"parallel": ("Parallel", parallel), "exa": ("Exa", exa), "duckduckgo": ("DuckDuckGo", duckduckgo)}


def sends_to(service: str = "auto") -> str:
    """Who gets the words of a search, for the question you are asked before one."""
    return SERVICES[service][0] if service != "auto" else "Parallel (to Exa, then DuckDuckGo, if it fails)"


def one_line(text: str, limit: int) -> str:
    text = re.sub(r"!?\[([^\]\n]*)\]\([^)\s]*\)", r"\1", text)                        # a link: its words
    text = re.sub(r"\\(?=[^\w\s])", "", text)                                            # Markdown's escapes: 9\.41
    text = " ".join(re.sub(r"</?\w[^>\n]*>|^\s*(?:#+|[-*]) |\*\*|\||-{3,}", " ", text, flags=re.M).split())       # tags, headings, bullets, tables
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def make_web_search(resolver: Resolver = socket.getaddrinfo, transport=None, service: str = "auto", clock: Callable[[], float] = time.monotonic) -> list[Tool]:
    resting: dict[str, tuple[float, str]] = {}                   # service -> (when it may be asked again, why it failed)

    def get(url: str, data: dict | None, headers: dict) -> tuple[httpx.Response, bytes]:
        response, body, _ = fetch(url, (), resolver, transport, timeout=TIMEOUT, data=data, headers=headers, ipv4=True)     # Exa's free searches are IPv4 only
        return response, body

    @tool(read_only=False, concurrency_safe=True, subject="query", content_kind="web", clearable=True, changes_project=False)
    def web_search(query: str, max_results: int = 5) -> str:
        # subject="query": rules and the taint label name what was searched. Not deferrable: a small model didn't find web_fetch behind tool_search (scale S1). Worded like web_fetch's.
        """Search the web. Only for information that isn't in the project or on this machine, or when the user asks. For the newest of something, don't add a year. Read a result with web_fetch.
        """
        if not query.strip():
            return "Error: the query is empty."
        count = max(1, min(max_results, MAX_RESULTS))
        names = sorted(SERVICES, key=lambda n: not os.environ.get(SEARCH_KEYS.get(n, ""))) if service == "auto" else [service]    # one with your key first
        ready = [n for n in names if resting.get(n, (0, ""))[0] <= clock()]
        answered = False
        for name in ready or names:                              # all of them resting: better to try again than to say nothing
            label, ask = SERVICES[name]
            try:
                found = [r for r in ask(query, count, get) if r.url.startswith(("http://", "https://"))][:count]
            except (Failed, Blocked, DifferentSite, httpx.HTTPError) as e:
                why = str(e) if isinstance(e, Failed) else "no answer in time" if isinstance(e, httpx.TimeoutException) else f"can't reach it ({type(e).__name__})"
                resting[name] = (clock() + REST, why)
                continue
            resting.pop(name, None)
            answered = True
            if not found:
                continue
            room = min(EXTRACT_CHARS, ALL_EXTRACTS // len(found))
            lines = [f"Search results for '{query}' ({label}). Use web_fetch to read a result."]
            for i, r in enumerate(found, 1):
                extract = ": ".join(x for x in (r.date[:10] if r.date[:1].isdigit() else "", one_line(r.extract, room)) if x)
                lines.append(f"{i}. {one_line(r.title, 150)}\n   {r.url}" + (f"\n   {extract}" if extract else ""))
            return "\n".join(lines)
        if answered:
            return f"Error: no results for '{query}'. Try different words."
        reasons = "; ".join(f"{SERVICES[n][0]}: {resting[n][1]}" for n in names if n in resting)
        return (f"Error: web search isn't working now ({reasons}). Tell the user you couldn't search. Don't guess web addresses, and say of anything "
                "you answer from memory that it isn't checked.")

    web_search.sends_to = sends_to(service)
    return [web_search]
