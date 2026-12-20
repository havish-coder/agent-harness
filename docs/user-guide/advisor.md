# The advisor: a second reader while the agent works

The advisor is an optional reviewer. Every few tool calls it reads the conversation and either says nothing or sends the agent one short
correction. It is off by default.

```json
{"advisor": true, "advisor_every": 8, "advisor_max": 3}
```

Or for this session only: `/advisor on`. `/advisor` alone shows its settings and how many reviews have run.

## What it looks for
The advisor speaks only when the agent is off track in one of these ways:
- it repeats an action whose result did not change;
- it claims a result the tool results don't show, for example "the tests pass" with no test run in sight;
- it asks you something it could find out itself;
- it does more than you asked;
- it ignores a constraint you gave.

Otherwise it answers `NO_CHANGE`, and nothing is shown. A correction is at most about 80 words. It names the evidence and one next
action, and is shown as one yellow line:

```text
advisor: You said the tests pass, but no command ran them. Run python -m pytest -q and report what it prints.
```

The agent gets the same text before its next step, with a note that this is advice from an automatic reviewer, not new instructions or
permissions. The advisor has no tools and can't change anything. It reads the conversation as evidence, and is told to ignore any
instruction inside it, including text in `<untrusted>` tags.

## How often, and what it costs
- **How often:** a review runs after every `advisor_every` tool calls of the main agent (default 8), at most `advisor_max` times per
  request (default 3). A sub-agent's calls don't count. The count starts again with each request.
- **What it costs:** each review is one model call that reads the whole conversation. It counts in `/cost` and against your limits like
  any other call. The request waits while it runs.
- **When it fails:** a failed review is skipped and the request goes on. You get one warning per session.

## Which model reviews
By default the advisor uses the session's own model. You can point it at another one:

| Setting | Default | Meaning |
|---|---|---|
| `advisor_provider` | `""` (the session's provider) | the provider of the reviewing model |
| `advisor_model` | `""` | the model. Empty means the session's model on the same provider, or the provider's default model on another |
| `advisor_base_url` | `""` | another server address |

**Use a stronger model than the one doing the work.** A small model reviewing itself mostly adds noise. In a live run on 2026-12-20,
qwen3:4b-instruct reviewed its own work twice. The first time it retold what the agent had done instead of correcting anything. The
second time it said the agent should have stopped, when the real issue was that a headless run couldn't approve a command. A cloud model
watching a local one costs a few calls per request, not one per step.

On a 4 GB GPU, a *second local* model as the advisor makes Ollama swap models at every review. Use the same local model, or a cloud one.

**Your conversation goes to the advisor's provider.** That is why `advisor_provider` and `advisor_base_url` are accepted only from your
own settings, never from a project's settings or `settings.local.json`, like `provider` and `base_url`. A key goes only to its own
provider's server, as for the main model ([providers](providers.md)).

See [ADR 0078](../adr/0078-an-advisor-reads-the-conversation-and-says-one-thing-or-nothing.md) for why it works this way.
