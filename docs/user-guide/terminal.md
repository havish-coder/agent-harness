# Using the terminal app

## Start
```bash
opengo                                   # model qwen3:4b-instruct, workspace: the current folder
opengo --workspace C:\path\to\project    # another folder
opengo --model qwen3:4b                  # another Ollama model
```
All flags: [CLI reference](../reference/cli.md).

## Ask
Type a request and press Enter. While the model thinks you see a spinner; its answer appears
as it is written, rendered as Markdown (headings, lists, code). Each tool call is one line
starting with `●`, with the start of its result underneath:

![The agent fixing a bug](../images/demo.svg)

In plain mode (`--plain`, or when the output is piped to a file) the same information is
printed as simple text:

```text
you> what's in the recipes folder?
  → list_dir(path='recipes/')
    pancakes.md  (163 bytes)
agent> The recipes folder contains one file: `pancakes.md` (163 bytes).
  [699 input + 49 output tokens]
```

The line in brackets shows what this turn cost: input tokens are everything sent to the model
(the whole conversation, every step), output tokens are what it wrote, and *cached* is the part
of the input the model server reused from the previous request instead of processing it again.
The price is `free` for models on your computer, a dollar amount for models with a known
price, and `price unknown` otherwise (add prices in [settings](configuration.md)).

## Typing
| Key | Does |
|---|---|
| Enter | send |
| / | the menu of commands: type on to narrow it, ↑ ↓ to choose, Enter to run, Tab to fill in, Esc to close |
| Ctrl+O | while the agent thinks: show or hide the thinking. At the prompt: read what it thought in the last request |
| Esc then Enter, or Alt+Enter | new line (for longer messages) |
| ↑ / ↓ | previous / next message from your history (kept in `~/.harness/history`) |
| Ctrl+R | search your history |
| → (at the end of the line) | accept the grey suggestion from history |
| Tab | complete a `/command` or an `@file` |

## Attach files with @
Mention a file or folder with `@` and its content is sent with your message:

```text
you> Explain what @project/shop/cart.py does
```

The agent doesn't need to spend a step reading it (it can edit it right away), which is faster
and cheaper: in one measurement a question about a file took 1,835 input tokens with `@`
instead of about 5,100 without. Up to 5 mentions per message; a folder attaches its listing.
Text like `me@example.com` is not a mention. Secrets in an attached file are hidden, as in tool results. Only an `@` you typed attaches a file: not one in a plan's step,
nor in the text of a command that came with a project you haven't trusted.

## Approve or deny actions
Tools that only look at things (listing, reading, searching) run straight away. Any tool that
can **change** something asks first:

```text
  → append_note(text='call the dentist')
  ? append_note wants to run
    allow? [y]es / [n]o / [a]lways for append_note: y
```

| Answer | Effect |
|---|---|
| `y` | run this call |
| `n` or Enter | don't run it; the model is told you declined and asked to check with you |
| `a` | run it, and allow this tool without asking for the rest of the session |

For file edits the prompt shows exactly what will change, as a diff:

```text
  ? edit_file wants to run
    --- a/project/shop/cart.py
    +++ b/project/shop/cart.py
    @@ -13,5 +13,5 @@

         def subtotal(self) -> float:
    -        return sum(price for _, price, qty in self.items)
    +        return sum(price * qty for _, price, qty in self.items)
    allow? [y]es / [n]o / [a]lways allow every edit_file call (this session):
```

Overwriting an existing file with `write_file` is flagged `(may destroy data)`.

To ask less often, pick a [permission mode or rules](permissions.md): for example
`--mode accept-edits` lets file edits run and still asks before commands. `--yes` (bypass mode)
skips nearly every question; use it only in a folder you can afford to lose.

## Ask for verification
The agent can run commands (`run_shell`), such as your tests, but small models rarely check
their own work unless asked. **Say it in the request**:

```text
you> Add a test that adding an item with quantity 0 raises ValueError.
     Then run the tests and fix any problem in your new test.
```

In our measurements with `qwen3:4b-instruct`, the same request without the second sentence
produced a broken test 3 times out of 3; with it, the agent ran the tests, saw the error,
fixed it and re-ran them, 3 times out of 3. Putting the rule in the system prompt instead did
not help (0 of 3).

## Proof that a fix works
"Fixed, all tests pass" is easy to write. So when a test command fails and the agent then changes code, the harness runs the same
command again itself before the answer stands. If it still fails, the agent gets the output and carries on (at most twice). After
the answer you see one line:

```text
✓ Proved: `python -m unittest test_cart`: before the fix: AssertionError: 11.7 != 18.0; it passes now and the tests are unchanged
✗ Not proved: `python -m unittest test_cart`: it passes now, but test_cart.py changed after it failed: compare the test
```

- **Proved** means: this command failed on your code, passes after the change, and no test file that was there changed in between. It
  doesn't mean that the test covers the whole bug, or that nothing else broke.
- **When the agent edits first** and tests afterwards, nobody saw the test fail. If you reported a bug, the harness then runs the test in a temporary copy
  of the project with the agent's change taken out: `✓ Proved: ...: without the fix: AssertionError: 4.5 != 12.0; with it the test passes`. Your files aren't touched.
- **Nothing is shown** when no test was run, or the copy can't tell (a big project, a slow test, missing dependencies, a sandbox). To get a proof for a bug without a test, ask for one: *"write a test that shows the
  bug, run it, then fix it"*.
- It knows the usual test commands (`pytest`, `python -m unittest`, `python test_x.py`, `npm test`, `node --test`, `go test`, `cargo test`,
  `dotnet test`, Maven, Gradle, `make test`). A command with `|`, `;` or `||` doesn't count, because its exit code may not be the tests'.
- You aren't asked again for a command you allowed earlier in the same request. If a rule or a hook has a say, or the agent has read
  something from the web since, the harness doesn't run it: the agent has to, and you are asked as usual.
- It is off in plan mode and while a plan is built (each step has [its own proof](plan-mode.md)). `"prove_fixes": false` turns it off.

Why it works this way: [ADR 0081](../adr/0081-the-harness-proves-a-fix-with-the-test-that-failed.md).

## Make a file and run it
Ask for a file ("make a python file that ...") and the agent saves it with `write_file` and tells you the path.
It runs scripts with `run_shell`, which uses Git Bash on Windows, so write commands the Unix way (`python file.py`).
A program that opens a window or keeps running (an animation, a server) must use `background=true`, or the
agent would wait for it until the timeout; [background tasks](background-tasks.md) explains how it is told when it ends.
To run a file yourself, type `!python file.py` ([commands](commands.md)).

Small models sometimes paste a long script into the answer instead of saving it. When a file was asked for and the
answer shows its code without saving it, the harness saves it for the model: you are asked once, with the file's name and content,
as for any write, and the request ends with `Created dijkstra.cpp (130 lines).` The name comes from the code's first line, your
request or the answer (`program.py` when none of them has one), and a file you already have is never replaced: the new one becomes
`dijkstra-2.cpp`. "Give me the code for ..." only shows it; "save it" afterwards saves it. Earlier versions asked the model to save
the code itself, which `qwen3:4b-instruct` never did: it pasted the whole file again and said it was saved.

## When the model server has a problem
Temporary failures (a crashed GPU runner, an overloaded or rate-limited cloud API, a dropped
connection) are retried automatically, waiting a little longer each time:

```text
  ! HTTP 500: CUDA error — retrying in 0.6 s (retry 1)
  ! HTTP 500: CUDA error — retrying in 1.1 s (retry 2)
```

Up to 4 retries, at most 90 seconds of waiting per model call; if the server says how long to
wait (`Retry-After`), that wins. Permanent errors (a wrong API key, an unknown model) fail
immediately. With `--fallback-model`, a second model gets one try after the retries run out.

## Cancel
Answers appear as the model writes them. Press **Esc** or **Ctrl+C** while the agent is working,
even mid-sentence: the connection to the model is closed, so it stops generating immediately, and the turn is
discarded as if you never asked. You can continue the conversation normally.

Anything you type while the agent is working isn't lost: it appears at the next prompt, ready
to edit and send.

## The look
The terminal app is drawn as a game of Go, like the web page: `○` is you (black), `●` is the agent (white). It opens with a small board
beside the facts. Where a number can't be read (no NVIDIA GPU, Ollama not running) it shows `—`; nothing is measured, so it appears at once.

```text
●─●─●─●─●─●─●─●─●    ○peng●
●─●─●─●─●─●─●─●─●
●─●─●─●─●─●─●─●─●    Model       qwen3:4b-instruct  ollama
●─●─┼─┼─┼─┼─┼─┼─┤    Context     ●●●●······ 35%  2,900 of 8,192 tokens
├─┼─┼─┼─┼─┼─┼─┼─┤    Window      fits in GPU memory
├─┼─┼─┼─┼─┼─┼─┼─┤    GPU memory  ●●●●●●●●·· 75%  3.0 GB of 4.0 GB
├─┼─┼─┼─┼─┼─┼─┼─┤    Folder      shop
├─┼─┼─┼─┼─┼─┼─┼─┤
└─┴─┴─┴─┴─┴─┴─┴─┘    /help   /hud   /window   /context   /cost   /model
```

- **The board is the context window**: it has 81 points, and a stone covers each 81st part in use. The stones turn the colour of wood above 70% and red
  above 90%. In a window under 84 columns the facts go under it.
- **Each step is a stone**: `●`, the tool and what it is about, with the result along the line under it.
- **What you typed stands on a band** across the window, so you can find it when you scroll back.
- **Thinking is one line**, *Thought for 12 s*, however much the model thought. **Ctrl+O** opens it on a page of its own, and so does the menu's
  `/thinking`. While the model thinks, Ctrl+O shows the thinking as it comes, and hides it again.
- **Wood means it is your move**: a request for approval has a wood-coloured bar down its side and starts *Your move: allow ...?*
- **Proved** or **Not proved** has a line of its own after the answer ([proof that a fix works](#proof-that-a-fix-works)).
- The bar under the prompt shows the model, how full the window is, the last reply's tokens and speed, how long the chat has run and its cost:
  `● qwen3:4b-instruct   context ●●●····· 36%   ↑2,900 ↓120   15 tok/s ▂▃▅   12m   $0.00`.

`/hud` opens the live full-screen version, with the GPU's load, free RAM, tokens and speed; any key goes back. Set `"theme": "classic"`
([settings](../reference/configuration.md)) for the earlier, plain look.

## Commands
Lines starting with `/` are commands: `/help`, `/reset`, `/cost`, `/model`, `/fix-tests` and more,
including your own. See [Slash commands](commands.md).
