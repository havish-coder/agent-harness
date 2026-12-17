# 0067. Plan mode may look things up on the web, and ends in a plan

- **Status:** Accepted (changes one line of [0026](0026-permission-modes-and-rules.md) and [0029](0029-web-fetch-with-an-address-guard.md))
- **Date:** 2026-12-17

## Context
A user in plan mode asked for "a simple GitHub prototype ... make a plan" in this repository, and said web search was fine. `qwen3:4b-instruct`:

- searched the project for `github|version|commit|branch` nine times, three of them word for word the same: the prompt said "look at what you need to";
- had `web_search` refused twice, because the mode denied every tool that isn't read-only, while the prompt said "you can read and search";
- proposed a *course recommendation system*, after the file names it had seen;
- and that paragraph (614 characters) was offered for approval, because any answer over 200 characters passed for a plan.

## Decision
- **The web asks in plan mode, as it does in `default`.** Plan mode promises that nothing here changes, and a search or a page changes nothing here. What it does do, send
  words out, is what the question is for; `web_search`'s now says so. An address carrying data after untrusted reading still gets the stricter question, and
  deny rules still win. Files and commands are refused as before.
- **The plan rule separates a change from something new.** For something new it says not to search this project, to use `web_search` for what the model doesn't know, and to
  give the project its own folder.
- **A plan has at least two numbered steps**, however they are numbered (`1.`, `### Step 1:`, `**1. ...**`). A long answer without them isn't offered. When something was to be
  made or changed, the model is asked once to write the plan; a question back to the user, or an answer to the user's question, is left alone.

## Consequences
- Plan mode can now ask for approval of a search, where it used to ask nothing before the plan.
- With no one to answer (`harness -p --mode plan`) the web is refused, as in `default`.
- The harness still works better started in an empty folder for a new project: the file names of another one are a distraction no rule removes.
