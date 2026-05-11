# Chron Trigger — Extension Ideas

These are documented extension directions for future development. Not implemented yet.

---

## Auto-trigger MCP tool calls (not just messages)
Instead of injecting a reminder message that prompts the user/LLM to act, the trigger could automatically execute an MCP tool call and inject the result. Example: "every 15 min, run mcp__research__job_status(job_id=abc123)".

## Shell command execution with output injection
Run a shell command on schedule and inject the output into the session. Example: "every 5 min, run `nvidia-smi --query-gpu=temperature.gpu --format=csv`".

## Persistence to JSON file (survive restart)
Currently triggers are in-memory only — lost if OpenCode or the MCP process restarts. Persist to ``triggers.json` in the project directory` so recurring triggers survive session restarts. Reload on MCP initialize.

## Calendar integration
Watch a Google Calendar feed and auto-create triggers from upcoming events. Example: "inject a reminder 15 minutes before each calendar event today".

## Dependency chains
Trigger B fires after trigger A completes (or after a specific condition is met). Useful for multi-step reminders: "first remind me to start the render, then 10 min later remind me to check progress".

## Conditional triggers
Only fire if a condition is met. Example: "remind me in 30 min, but only if job abc123 is still running".

## Rate limiting
Prevent too many triggers from firing simultaneously. Queue and stagger if more than N triggers fire within the same second.

## Trigger templates
Pre-defined common triggers: "standup reminder at 9:30", "check GPU temps every hour", "backup status at midnight".
