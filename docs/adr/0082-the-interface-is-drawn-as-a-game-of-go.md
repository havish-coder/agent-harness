# 0082. The interface is drawn as a game of Go

- Status: Accepted
- Date: 2026-12-28

## Context
The terminal and the web page had two different looks, both borrowed: a science-fiction dashboard (letter-spaced titles, ring gauges) and a neon
one (cyan and magenta on near-black, every panel the same glowing card). The start-up screen still spelled out an old product name. Colour meant
several things at once: cyan was the agent, a link, a heading and a running step. The verdict on a fix ([ADR 0081](0081-the-harness-proves-a-fix-with-the-test-that-failed.md)),
the one line the model can't write itself, was a line in the page's Event Log.

The product is called OpenGo, and a run already behaves like a game of Go: two sides take turns, and a node of the run graph never moves once
it is placed (Lesson 60).

## Decision
- You play black, the agent plays white. In the page every request and tool call is a stone with a number, the same in the conversation and on
  the Run Graph, which is a Go board nine points wide. A sub-agent's own calls have no number: a reload doesn't bring them back, and must not
  renumber the rest.
- One colour, one meaning: wood is *your move*, blue is running, green and red are passed and failed. Nothing else is coloured, apart from
  code, file icons and the context bar.
- **Proved** or **Not proved** stands under the answer it belongs to, live and after a reload. The verdict is tied to the message object, never to its
  text: a later answer with the same words must not look proved.
- In the terminal a 9 by 9 board is the context gauge. The start-up screen says only what is true of this computer and this chat.
- System fonts only (Bahnschrift, with fallbacks for macOS and Linux). The page's policy allows no outside address, and a font file would need a
  licence, a content type and a wider policy.

## Consequences
- The numbers let you say "step 4" about either view.
- The graph's layout is a counter on a grid instead of rings with collision checks. It shows the order of the steps; which step called which is shown
  only for sub-agents.
- The setting's values stay `"hud"` and `"classic"`, because people's settings files hold them; the plain look is unchanged.
- A verdict lives as long as the session: a chat resumed later shows the answer without it.
