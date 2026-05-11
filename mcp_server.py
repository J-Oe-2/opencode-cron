#!/usr/bin/env python3
"""Chron Trigger MCP — schedule reminders that inject messages into your OpenCode TUI.

TUI-only: requires an active OpenCode TUI client connected to the server.
Will NOT work with `opencode serve` alone or the Web UI.

Architecture:
  1. User calls schedule_trigger(message, when, ...) via MCP tool
  2. Trigger stored in memory with computed fire_at timestamp
  3. Background scheduler thread polls every 1s
  4. When trigger fires: POST /tui/append-prompt + /tui/submit-prompt
     → simulates user typing, works regardless of session idle/active state
  5. For recurring triggers: reschedule after each fire (up to repeat_count)

Config: OPENCODE_URL env var (e.g. http://localhost:7778)
Lifecycle: Triggers are session-scoped — lost if MCP process restarts.

Start: .venv/bin/python mcp_server.py
"""

import datetime
import json
import logging
import os
import re
import sys
import threading
import time
import uuid

for name in ("mcp", "httpx", "anyio"):
    logger = logging.getLogger(name)
    logger.setLevel(logging.WARNING)
    for h in logger.handlers[:]:
        logger.removeHandler(h)
    if not logger.handlers:
        logger.addHandler(logging.StreamHandler(sys.stderr))

import httpx
from mcp.server.fastmcp import FastMCP

# ── Configuration ──────────────────────────────────────────────
OPENCODE_URL = os.environ.get("OPENCODE_URL", "http://localhost:7778")
SCHEDULER_INTERVAL = 1  # seconds between polls

# ── Trigger Registry ───────────────────────────────────────────
_triggers: dict[str, dict] = {}
_triggers_lock = threading.Lock()
_scheduler_stop = threading.Event()


def _log(msg: str, trigger_id: str = "") -> None:
    ts = datetime.datetime.now().isoformat(timespec="seconds")
    ref = f"[{trigger_id}] " if trigger_id else ""
    print(f"[cron] {ts} {ref}{msg}", file=sys.stderr, flush=True)


# ── Time Parsing ───────────────────────────────────────────────
def _parse_when(when: str) -> float:
    """Parse a 'when' string into a Unix timestamp.
    
    Supports:
      - "now" → now
      - "in 30m", "in 2h", "in 5 minutes", "in 1 hour" → now + duration
      - "at 14:30", "at 3pm", "at 09:00" → today at that time
      - ISO datetime: "2026-05-05T14:30" or "2026-05-05 14:30"
    """
    now = time.time()
    when = when.strip().lower()

    # "now"
    if when == "now":
        return now

    # "in <duration>"
    m = re.match(r"in\s+(\d+)\s*(m|min|minute|minutes|h|hr|hour|hours|s|sec|second|seconds)?$", when)
    if m:
        value = int(m.group(1))
        unit = (m.group(2) or "m").lower()
        if unit.startswith(("h",)):
            return now + value * 3600
        elif unit.startswith(("m",)):
            return now + value * 60
        elif unit.startswith(("s",)):
            return now + value
        return now + value * 60  # default: minutes

    # "at HH:MM" or "at 3pm"
    m = re.match(r"at\s+(\d{1,2}):?(\d{0,2})\s*(am|pm)?$", when)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        ampm = (m.group(3) or "").lower()
        if ampm == "pm" and hour != 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        # Compute target time today; if it's already passed, use tomorrow
        now_dt = datetime.datetime.now()
        target = now_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target.timestamp() <= now:
            target += datetime.timedelta(days=1)
        return target.timestamp()

    # ISO datetime
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.datetime.strptime(when, fmt)
            return dt.timestamp()
        except ValueError:
            continue

    # Fallback: treat as minutes from now
    try:
        return now + float(when) * 60
    except ValueError:
        raise ValueError(f"Cannot parse 'when': '{when}'. Use 'in 30m', 'at 14:30', or ISO datetime.")


# ── TUI Injection ──────────────────────────────────────────────
def _inject_message(message_text: str) -> bool:
    """Inject a message into the active TUI via append-prompt + submit-prompt.

    This simulates user typing into the TUI input box and pressing Enter.
    Works regardless of whether the session is idle or active, and does
    not require a session ID.
    """
    try:
        resp = httpx.post(
            f"{OPENCODE_URL}/tui/append-prompt",
            json={"text": message_text},
            timeout=5,
        )
        if not resp.json():
            _log(f"append-prompt failed: HTTP {resp.status_code}, body={resp.text}")
            return False

        resp = httpx.post(
            f"{OPENCODE_URL}/tui/submit-prompt",
            timeout=5,
        )
        return resp.json()
    except Exception as e:
        _log(f"TUI injection failed: {e}")
        return False


# ── Scheduler ──────────────────────────────────────────────────
def _scheduler_loop() -> None:
    """Background thread: poll triggers every SCHEDULER_INTERVAL seconds."""
    _log("Scheduler started")
    while not _scheduler_stop.is_set():
        now = time.time()
        fired = []

        with _triggers_lock:
            for tid, trig in _triggers.items():
                if trig["status"] == "active" and now >= trig["fire_at"]:
                    fired.append(dict(trig))

        for trig in fired:
            _fire_trigger(trig)

        _scheduler_stop.wait(SCHEDULER_INTERVAL)
    _log("Scheduler stopped")


def _fire_trigger(trig: dict) -> None:
    """Fire a single trigger: inject message, then remove or reschedule."""
    tid = trig["id"]
    _log(f"Firing trigger", trigger_id=tid)

    # Build reminder message
    message = f"""⏰ **Chron Trigger: {trig['note']}**

**Message:** {trig['message']}
**Scheduled:** {datetime.datetime.fromtimestamp(trig['created_at']).strftime('%H:%M')}
**Fire time:** {datetime.datetime.fromtimestamp(trig['fire_at']).strftime('%H:%M')}
"""

    # Inject via TUI
    success = _inject_message(message)
    _log(f"Injected {'successfully' if success else 'FAILED'}", trigger_id=tid)

    # Reschedule or remove
    with _triggers_lock:
        if tid not in _triggers:
            return  # cancelled during injection

        remaining = trig.get("remaining_fires", 0)
        interval = trig.get("interval_seconds", 0)

        if interval > 0 and remaining > 0:
            # Recurring — reschedule
            _triggers[tid]["fire_at"] = time.time() + interval
            _triggers[tid]["remaining_fires"] = remaining - 1
            _triggers[tid]["fires_completed"] = trig.get("fires_completed", 0) + 1
            _log(f"Rescheduled ({remaining - 1} fires left)", trigger_id=tid)
        else:
            # One-shot or exhausted — mark done
            _triggers[tid]["status"] = "done"
            _triggers[tid]["fires_completed"] = trig.get("fires_completed", 0) + 1
            _log("Trigger completed", trigger_id=tid)


# ── MCP Server ─────────────────────────────────────────────────
mcp = FastMCP(
    "cron-trigger",
    instructions=(
        "Schedule reminders that inject messages into your TUI session. "
        "TUI-only: requires an active OpenCode TUI client — will not work with "
        "opencode serve alone or Web UI. "
        "Use schedule_trigger() to set a reminder, list_triggers() to see active ones, "
        "cancel_trigger() to remove one."
    ),
)


@mcp.tool()
def schedule_trigger(message: str, when: str = "now", interval_seconds: int = 0, repeat_count: int = 1, note: str = "") -> str:
    """Schedule a reminder that will be injected into your session.

    Args:
        message: The reminder text to inject when the trigger fires.
        when: When to fire. Examples: "in 30m", "in 2h", "at 14:30", "now", "2026-05-05T14:30".
        interval_seconds: For recurring triggers, seconds between fires (0 = one-shot).
        repeat_count: How many times to fire total (including the first). Default 1.
        note: Short label shown in the reminder header.

    Returns:
        trigger_id for tracking or cancellation.
    """
    when = when.strip() if when else "now"
    note = note.strip() if note else message[:50]

    try:
        fire_at = _parse_when(when)
    except ValueError as e:
        return f"❌ {str(e)}"

    trigger_id = str(uuid.uuid4())[:8]
    now = time.time()

    with _triggers_lock:
        _triggers[trigger_id] = {
            "id": trigger_id,
            "status": "active",
            "message": message,
            "note": note,
            "fire_at": fire_at,
            "interval_seconds": interval_seconds,
            "remaining_fires": max(repeat_count - 1, 0),
            "fires_completed": 0,
            "created_at": now,
            "when_spec": when,
        }

    fire_time = datetime.datetime.fromtimestamp(fire_at).strftime("%H:%M")
    repeat_info = f", repeats {repeat_count}× every {interval_seconds}s" if interval_seconds > 0 else ""
    return f"✅ Trigger scheduled: ID={trigger_id}, fires at {fire_time}{repeat_info}. Message: {message[:80]}"


@mcp.tool()
def list_triggers() -> str:
    """List all active and recent triggers."""
    with _triggers_lock:
        triggers = dict(_triggers)

    if not triggers:
        return "No triggers."

    lines = ["Active Triggers:"]
    now = time.time()
    for tid, t in sorted(triggers.items(), key=lambda x: x[1].get("fire_at", 0)):
        status = t["status"]
        fire_at = datetime.datetime.fromtimestamp(t["fire_at"]).strftime("%H:%M")
        eta = max(0, t["fire_at"] - now)
        if eta > 60:
            eta_str = f"in {eta // 60:.0f}m"
        elif eta > 0:
            eta_str = f"in {int(eta)}s"
        else:
            eta_str = "now"

        repeat = f" ({t['remaining_fires']} more)" if t.get("remaining_fires", 0) > 0 else ""
        lines.append(f"  {tid}: [{status}] {fire_at} ({eta_str}){repeat} — {t['note'][:60]}")

    return "\n".join(lines)


@mcp.tool()
def cancel_trigger(trigger_id: str) -> str:
    """Cancel an active trigger.

    Args:
        trigger_id: The trigger_id returned by schedule_trigger.
    """
    with _triggers_lock:
        trig = _triggers.pop(trigger_id, None)

    if not trig:
        return f"Trigger {trigger_id} not found."

    return f"✅ Cancelled trigger {trigger_id}: {trig['note'][:60]}"


if __name__ == "__main__":
    sched_thread = threading.Thread(target=_scheduler_loop, daemon=True)
    sched_thread.start()
    _log("Chron Trigger MCP initialized")
    try:
        mcp.run(transport="stdio")
    finally:
        _scheduler_stop.set()
        sched_thread.join(timeout=3)
