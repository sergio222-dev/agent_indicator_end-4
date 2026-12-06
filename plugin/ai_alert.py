#!/usr/bin/env python3
"""Track Claude Code, Copilot CLI and Hermes Agent sessions for the ai_alert bar widget.

  hook   read a Claude Code / Copilot CLI / Hermes Agent hook payload on stdin and update the shared state
  prune  drop sessions whose agent process is gone (also creates the state file)

State file: $XDG_RUNTIME_DIR/ai_alert/state.json, {"sessions": {id: {...}}}.
Hooks never fail or print: a broken widget must not disturb the agent.
"""
import fcntl
import json
import os
import sqlite3
import sys
import time

STATE_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "ai_alert")
STATE = os.path.join(STATE_DIR, "state.json")
LOCK = os.path.join(STATE_DIR, "lock")

AGENTS = ("claude", "copilot", "hermes")  # executable names of the supported CLIs
# Notification types meaning "done, your turn"; everything else needs a decision, except background noise.
DONE = {"idle_prompt", "agent_idle", "agent_completed"}
IGNORED = {"shell_completed", "shell_detached_completed", "auth_success"}

# idle: started, nothing asked yet | working: thinking | attention: needs a decision | waiting: done, your turn
STATES = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PostToolUse": "working",  # clears "attention" once a permission was granted
    "Stop": "waiting",
}

# Hermes Agent runs every session inside its gateway, so its hooks use snake_case event names and
# their process ancestry ends at the gateway, not at the terminal the session lives in.
HERMES_STATES = {
    "on_session_open": "idle",  # a CLI/TUI session was created or resumed
    "pre_llm_call": "working",  # once per turn, before the model is called
    "post_tool_call": "working",  # clears "attention" once an approval was answered
    "on_human_input_request": "attention",  # approval, clarify or sudo prompt
    "on_session_end": "waiting",  # the turn finished
}
HERMES_EVENTS = set(HERMES_STATES) | {"on_session_finalize", "post_compaction"}
# Events that may add a session; the rest only update one already shown. Hermes also fires hooks
# for messaging chats, cron jobs and delegated subagents, which are not terminal sessions.
HERMES_CREATE = {"on_session_open", "pre_llm_call"}
HERMES_PLATFORMS = {"cli", "tui"}


def comm(pid):
    try:
        with open(f"/proc/{pid}/comm") as f:
            return f.read().strip()
    except OSError:
        return None


def argv(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def agent_name(pid):
    """Which agent CLI a process is, or None. comm is not enough: copilot's main thread is "MainThread"."""
    if comm(pid) in AGENTS:
        return comm(pid)
    args = argv(pid)
    name = os.path.basename(args[0]) if args else ""
    return name if name in AGENTS else None


def agent_pid():
    """Nearest ancestor of this process that is Claude Code or Copilot CLI (Hermes hooks run in its gateway)."""
    pid = os.getpid()
    while pid > 1:
        if agent_name(pid) in ("claude", "copilot"):
            return pid
        try:
            with open(f"/proc/{pid}/stat") as f:
                pid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return None
    return None


def mutate(fn):
    """Apply fn(sessions) under a lock; rewrite the file in place only if it changed."""
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existed = os.path.exists(STATE)
        try:
            with open(STATE) as f:
                sessions = json.load(f).get("sessions", {})
        except (OSError, ValueError):
            sessions = {}
        before = json.dumps(sessions, sort_keys=True)
        fn(sessions)
        if not existed or json.dumps(sessions, sort_keys=True) != before:
            # In place (no rename): keeps the inode the widget is watching.
            with open(STATE, "w") as f:
                f.write(json.dumps({"sessions": sessions}))


def drop_dead(sessions):
    for sid, v in list(sessions.items()):
        if not v.get("pid"):
            continue
        name = agent_name(v["pid"])
        if name:
            v["agent"] = name  # backfills sessions recorded before the agent field existed
        else:
            del sessions[sid]


def record(sessions, sid, agent, state, cwd, pid):
    """Set a session's state, keeping its start time; one process shows one session."""
    now = time.time()
    sessions[sid] = {
        "id": sid,
        "agent": agent,
        "state": state,
        "cwd": os.path.basename(cwd.rstrip("/")),
        "pid": pid,
        "ts": sessions.get(sid, {}).get("ts") or now,
        "upd": now,
    }
    # /clear, /new or resume leave older ids behind.
    for other in [o for o, v in sessions.items() if o != sid and pid and v.get("pid") == pid]:
        del sessions[other]


def hermes_update(sessions, sid, event, extra, locate):
    """Apply one Hermes hook event. locate(sid) -> (cwd, client pid) is only called for new sessions."""
    if event == "on_session_finalize":
        sessions.pop(sid, None)
        return
    if event == "post_compaction":
        old = extra.get("old_session_id")
        if old and old != sid and old in sessions:
            sessions[sid] = {**sessions.pop(old), "id": sid}
        return
    state = HERMES_STATES.get(event)
    if not state:
        return
    if sid in sessions:
        sessions[sid] = {**sessions[sid], "state": state, "upd": time.time()}
        return
    if (event not in HERMES_CREATE or extra.get("parent_session_id")
            or extra.get("platform") not in HERMES_PLATFORMS):
        return
    cwd, pid = locate(sid)
    record(sessions, sid, "hermes", state, cwd or "", pid)


def pick_client(clients, cwd, claimed):
    """The newest unclaimed (pid, cwd, start) client running in cwd, or None."""
    matches = [(start, pid) for pid, client_cwd, start in clients
               if cwd and client_cwd == cwd and pid not in claimed]
    return max(matches)[1] if matches else None


def hermes_clients():
    """(pid, cwd, start) of every Hermes CLI/TUI client; the gateway itself is excluded."""
    clients = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or comm(entry) != "hermes" or "gateway" in argv(entry):
            continue
        try:
            cwd = os.readlink(f"/proc/{entry}/cwd")
            with open(f"/proc/{entry}/stat") as f:
                start = int(f.read().rsplit(")", 1)[1].split()[19])
        except (OSError, ValueError, IndexError):
            continue
        clients.append((int(entry), cwd, start))
    return clients


def hermes_locator(sessions):
    """Finds a new session's directory in Hermes' session store and the client running there.

    The hook payload's cwd is the gateway's, so the session's own one comes from state.db. Hermes
    does not record which client owns a session; the client whose working directory matches is the
    best guess, and it lets a session vanish when its terminal is closed without /exit.
    """
    def locate(sid):
        home = os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes")
        try:
            db = sqlite3.connect(f"file:{os.path.join(home, 'state.db')}?mode=ro", uri=True, timeout=1)
            try:
                row = db.execute("SELECT cwd FROM sessions WHERE id = ?", (sid,)).fetchone()
            finally:
                db.close()
        except sqlite3.Error:
            row = None
        cwd = (row[0] if row else None) or ""
        claimed = {v.get("pid") for v in sessions.values()}
        return cwd, pick_client(hermes_clients(), cwd, claimed)

    return locate


def hook():
    payload = json.load(sys.stdin)
    event, sid = payload.get("hook_event_name"), payload.get("session_id")
    if not sid:
        return
    if event in HERMES_EVENTS:
        extra = payload.get("extra") or {}

        def apply_hermes(sessions):
            drop_dead(sessions)
            hermes_update(sessions, sid, event, extra, hermes_locator(sessions))

        mutate(apply_hermes)
        return
    if event == "Notification":
        kind = payload.get("notification_type")
        if kind in IGNORED:
            return
        state = "waiting" if kind in DONE else "attention"
    else:
        state = STATES.get(event)

    def apply(sessions):
        drop_dead(sessions)
        if event == "SessionEnd":
            sessions.pop(sid, None)
        elif state:
            pid = sessions.get(sid, {}).get("pid") or agent_pid()
            record(sessions, sid, agent_name(pid) if pid else None, state, payload.get("cwd", ""), pid)

    mutate(apply)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if cmd == "hook":
            hook()
        elif cmd == "prune":
            mutate(drop_dead)
        else:
            sys.exit(__doc__)
    except SystemExit:
        raise
    except Exception:
        pass


if __name__ == "__main__":
    main()
