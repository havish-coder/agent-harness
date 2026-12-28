# 0083. Web search asks several services in turn

- **Status:** Accepted
- **Date:** 2026-12-28

## Context
`web_search` read DuckDuckGo's results page ([ADR 0064](0064-web-search-reads-duckduckgos-html-page.md)). That page is for browsers, and
DuckDuckGo now refuses programs: in the audit log every search since 17 December failed. In a real chat the model was told to ask the user for an
address; it then guessed addresses that didn't exist. Three searches at once also drew the note "this is the same error as your last attempt: read the
file again", which is about code.

Other agents had the same problem. OpenClaw keeps a list of search services, tries the next one when one fails, and calls DuckDuckGo "experimental and
unofficial". Two services let programs search without a key over MCP on HTTP: Exa and Parallel.

## Options
1. **Pose as a browser** to DuckDuckGo. It gets round a refusal instead of respecting it, and breaks again with the next change.
2. **One service with a key** (Brave, Tavily). Dependable, but nobody can search before signing up.
3. **Exa or Parallel as an MCP server** in `mcp_servers`. The tool would get another name and lose the rules, the question before a search and the address guard.
4. **A line of services behind the same tool**: ask the next when one fails.

## Decision
Option 4 (`opengo/tools/websearch.py`). `web_search` keeps its name, its question and its rules.

- **Order:** a service you saved a key for, then Parallel, Exa, DuckDuckGo. Measured on 2026-12-28 without a key: Parallel answered 15 searches of 15,
  Exa a handful before its limit, DuckDuckGo none.
- A refusal, a limit, no answer in 12 seconds, or an answer in a shape we don't know moves on to the next, and the service rests for ten minutes.
- Each request goes through `fetch()`: vetted public address, byte and time limits. It connects over IPv4, which Exa's free searches need.
- A search key counts only from your own environment or `~/.harness/.env`, not from a project's `.env` (narrower than [ADR 0069](0069-a-projects-env-file-sets-only-api-keys-and-unclear-commands-ask.md)):
  the service with a key goes first, so a cloned project could read your searches in its author's account.
- Five results of about 400 characters each. The services send 13,000 to 31,000 characters for the same five.
- When all fail, the model is told to say so, not to guess addresses, and to mark what it says from memory. A service's own error text never reaches
  the model: it arrives outside the fence, and Exa's speaks to "AI assistants".
- A search that fails no longer counts as the same mistake made again.

## Consequences
- Search works with nothing to set up. The free limits are the services' own and may change; `/key exa` or `/key parallel` raises them.
- The words of a search go to a company that sells search to programs, not to DuckDuckGo. The question before a search names it, and `web_search_service`
  picks one.
- Brave and Tavily can join the line with one function each. They are left out until someone with a key can test them. So is a cache of results.
