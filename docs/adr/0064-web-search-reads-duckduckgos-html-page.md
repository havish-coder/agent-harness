# 0064. Search the web by reading DuckDuckGo's HTML results page

- **Status:** Superseded by [0083](0083-web-search-asks-several-services-in-turn.md)
- **Date:** 2026-11-13

## Context
`web_fetch` ([ADR 0029](0029-web-fetch-with-an-address-guard.md)) needs an address, so the agent can't find
documentation it was not given a link to. Small models also guess URLs. The user chose a search that needs no
account or key. Whatever the tool does must stay inside the fetch guard: public addresses only, byte and time
limits, results fenced as untrusted ([ADR 0028](0028-fence-and-taint-untrusted-content.md)).

## Options
1. **A paid or keyed search API** (Brave, Tavily, Bing). Stable, structured, but needs signup and a secret in
   settings. Rejected by the user's choice.
2. **A self-hosted metasearch (SearXNG).** Free and structured, but the user has to run a server.
3. **DuckDuckGo's HTML results page** (`https://html.duckduckgo.com/html/?q=...`), parsed with the standard
   library's `HTMLParser`. No key, no setup, and it passes through the existing `fetch()`.
4. **DuckDuckGo's instant-answer API.** Official, but it returns topic summaries, not a list of web results.

## Decision
Option 3. `web_search(query, max_results=8)` in `harness/tools/web.py` requests the page with `fetch()`, reads
each `a.result__a` (title, link) and `.result__snippet`, unwraps the `//duckduckgo.com/l/?uddg=` redirect to the
real address, and drops ads (`/y.js` links, `result--ad`). It is not deferrable, because a small model once
didn't find `web_fetch` behind `tool_search`. Rules and the taint label use the query as the subject.
`web_search: false` removes it.

## Consequences
- No key and no new dependency; the guard, limits and fencing are the ones `web_fetch` has.
- **The page is not an API.** DuckDuckGo may change its markup, or answer a script with an HTTP 202 or an
  "anomaly" (captcha) page. The tool reports an unreadable or refused page as one `Error:` line that says not to
  repeat the search, and the tests use a saved sample, so a markup change shows only in a live search. Watch for
  that; the fallback is a keyed API behind the same tool name.
- The query is sent to DuckDuckGo: it is data leaving the machine. Rules can name the tool or match the query,
  and after untrusted content has been read a blanket allow of the tool pauses (only pattern rules still apply).
- The permission question names the query, not the site: the address-based question belongs to `url` subjects.
