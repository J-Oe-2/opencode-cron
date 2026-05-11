# cron-trigger — a cron for OpenCode

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)

An MCP server that lets you schedule reminders inside an OpenCode TUI session. When a trigger fires, it types a message into your TUI input and submits it — exactly as if you had typed it yourself.

Think of it as a polling thread that pokes you (or the agent) at a scheduled time.

> **🔗 Companion project:** [**opencode-asynchronous-research-orchestrator**](https://github.com/J-Oe-2/opencode-asynchronous-research-orchestrator) — an async web-research MCP that pairs naturally with this one. Cron-trigger gives you the scheduling primitive; the research orchestrator gives you a long-running task to schedule. Together they turn OpenCode into a true autonomous-loop environment.

> **TUI-only.** This works by driving OpenCode's `/tui/*` endpoints. It does **not** work with `opencode serve` alone or the OpenCode Web UI — those don't have a TUI client to inject into.

---

## What it gives you

Three MCP tools:

| Tool | Purpose |
|---|---|
| `schedule_trigger(message, when, interval_seconds, repeat_count, note)` | Schedule a reminder. Returns a `trigger_id`. |
| `list_triggers()` | List active and recently-completed triggers. |
| `cancel_trigger(trigger_id)` | Cancel a scheduled trigger. |

### `when` syntax

- `"now"`
- `"in 30m"`, `"in 2h"`, `"in 45 seconds"`
- `"at 14:30"`, `"at 3pm"`, `"at 09:00"` (today; tomorrow if past)
- ISO: `"2026-05-12T09:00"` or `"2026-05-12 09:00"`

### Recurring triggers

```
schedule_trigger(
  message="Check GPU temps",
  when="in 5m",
  interval_seconds=300,
  repeat_count=12,
)
```

This fires the first time 5 minutes from now, then every 300 s, for a total of 12 fires.

---

## How it works

```
┌─────────────────────┐
│  MCP tool call      │  schedule_trigger("...", "in 30m")
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│  In-memory registry │  {trigger_id: {fire_at, message, ...}}
└──────────┬──────────┘
           ▼
┌─────────────────────┐
│  Background thread  │  polls every 1 s, fires due triggers
└──────────┬──────────┘
           ▼ HTTP
┌─────────────────────────────────────────┐
│  POST $OPENCODE_URL/tui/append-prompt   │  ← simulates typing
│  POST $OPENCODE_URL/tui/submit-prompt   │  ← simulates Enter
└─────────────────────────────────────────┘
```

The injected message appears in the TUI as if you typed it. Because it goes through `submit-prompt`, it works whether the session is idle or busy.

---

## Requirements

- Python 3.10+
- OpenCode running with a TUI client
- `pip install -r requirements.txt`:
  - `mcp >= 1.27.0`
  - `httpx >= 0.28.0`

---

## Install

```bash
git clone <this-repo>
cd opencode-cron
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

---

## Configure OpenCode to use it

Edit `~/.config/opencode/opencode.json` and add:

```json
{
  "mcp": {
    "cron-trigger": {
      "type": "local",
      "command": [
        "/abs/path/to/opencode-cron/.venv/bin/python",
        "/abs/path/to/opencode-cron/mcp_server.py"
      ],
      "enabled": true,
      "environment": {
        "OPENCODE_URL": "http://localhost:7687"
      }
    }
  }
}
```

---

## ⚠️ Important: pin OpenCode to a known port

`cron-trigger` needs to POST to the OpenCode server. By default OpenCode picks a **random port** on each launch — which means the URL in `OPENCODE_URL` won't match.

**Pick a port and pin OpenCode to it.** The simplest way is a shell alias:

```bash
# In ~/.bashrc or ~/.zshrc
alias opencode='~/.opencode/bin/opencode --port 7687'
```

Then make sure the same port is in `OPENCODE_URL` in the MCP config above. The two must match — there is no auto-discovery.

You can pick any free port. We use `7687` (yes, the old Neo4j Bolt port — make sure nothing else is using it on your machine).

---

## Configuration reference

| Env var | Default | What |
|---|---|---|
| `OPENCODE_URL` | `http://localhost:7778` | URL of the OpenCode server (must match `--port`) |

> ⚠️ The default `7778` is a leftover from early development. If you don't set `OPENCODE_URL` explicitly, **and** you don't launch OpenCode on port 7778, triggers will silently fail to fire. Always set it explicitly in your MCP config.

There are no hard-coded models, paths, or secrets. The script is portable as-is.

---

## Usage from inside OpenCode

Once the MCP is registered and OpenCode is running, you can ask the agent things like:

> "Remind me in 30 minutes to check on the build"

> "Every 15 minutes for the next hour, run `mcp__gpu-monitor__current_state` and tell me if anything has changed"

> "Set a reminder for 9 AM tomorrow to push the PR"

The agent will call `schedule_trigger`. When the time comes, the message you specified is injected into the TUI as if you'd typed it, and the agent picks it up and acts on it.

---

## 🚀 Killer use case: fully-autonomous mode for OpenCode

The reason this MCP exists is not really "reminders". It's that **scheduled prompt injection turns OpenCode into an autonomous agent loop**, which it isn't natively. Two patterns unlock this:

### Pattern 1 — Phased autonomous workflows

You give the agent a **phase list** at the start of a session — a sequence of work blocks, each with a goal, success criteria, and an estimated duration. The agent translates each phase into concrete tasks and schedules itself forward with `schedule_trigger`. When a phase completes (or its time slot ends), the next trigger fires and pulls the agent into the next phase.

Example prompt to the agent:

> "Here are 5 research phases for this session. Phase 1: literature scan (30 min). Phase 2: extract findings into a table (20 min). Phase 3: identify gaps (15 min). Phase 4: draft outline (30 min). Phase 5: write summary (45 min). Schedule each phase as a trigger so we run it end-to-end without me needing to poke you. Inject the goal + success criteria for each phase when it fires."
>
> *The agent then calls:*
> - `schedule_trigger("Begin Phase 2: extract findings ...", "in 30m")`
> - `schedule_trigger("Begin Phase 3: identify gaps ...", "in 50m")`
> - `... and so on`

When each trigger fires, the message appears in the TUI and the agent acts on it as if you had typed the next instruction. Walk away. Come back. The session has progressed.

This is the equivalent of `claude-code /loop`, scheduled agents, or n8n-style workflow runners — but driven by the model itself and visible step-by-step in the TUI.

### Pattern 2 — Open-ended self-retriggering tasks

For work that doesn't fit a fixed phase list — long-running monitoring, exploratory research, "keep iterating until you find X" — you can give the agent an **open-ended task** plus permission to re-trigger itself:

> "Every 20 minutes, re-evaluate the current state of the model search. If you have new candidate models to benchmark, queue them. If you've hit a blocker, summarise it and wait for me. Re-schedule yourself when you finish each pass."

The agent now operates as a polling loop: do a pass, schedule its next wakeup, hand the turn back. Recurring triggers (`interval_seconds` + `repeat_count`) work for fixed cadences; explicit `schedule_trigger(..., "in 20m")` at the end of each pass works for variable ones.

### Combining the two

In practice, the most useful sessions mix both:

- A **phase list** as the scaffolding ("we will progress through these 5 milestones tonight")
- One or two **open-ended triggers** layered in for cross-cutting checks ("every 10 minutes: glance at GPU temps and tell me if anything is overheating")

### Caveats

- **The agent must be told to use cron-trigger.** Add it to your CLAUDE.md / system prompt or instruct it explicitly at session start, otherwise it won't think to schedule itself.
- **No cost guard.** Each fired trigger consumes context and tokens. Bound the loop with `repeat_count` or with an explicit "stop when X" condition in the prompt.
- **Triggers vanish on restart** (see below). For long-running phase plans, write the plan itself to a file so the agent can re-bootstrap from disk if anything dies.
- **One TUI session at a time.** Triggers fire into whatever session is currently attached to `OPENCODE_URL` — they aren't routed by session ID.

---

## Known limitations

- **In-memory only.** Triggers are lost if the MCP process restarts or OpenCode is closed. There is no on-disk persistence (yet — see `EXTENSIONS.md`).
- **TUI client required.** `opencode serve` alone or the Web UI won't work — `/tui/append-prompt` needs an attached TUI.
- **One OpenCode server.** No multi-instance routing — `OPENCODE_URL` is a single URL.
- **English time parsing only.** `"in 30m"`, `"at 3pm"` — no localised phrasing.
- **Polling granularity is 1 s.** Don't expect millisecond precision.

---

## Extension ideas

See `EXTENSIONS.md` for a list of features that have been thought about but not implemented:

- Auto-trigger MCP tool calls (not just text injection)
- Shell-command execution with output injection
- Persist triggers to JSON so they survive restarts
- Calendar integration
- Dependency chains, conditional triggers, rate limiting

PRs welcome.

---

## License & credits

Released under the **MIT License** — see [`LICENSE`](LICENSE).

Copyright © 2026 Josef Oehmen.

You are free to use, modify, and redistribute this code, including in your own projects (commercial or otherwise). The only requirement is that the copyright notice and license text travel with the code. If you build something interesting on top of it, a link back is appreciated but not required.
