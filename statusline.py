"""Render the Claude Code statusline from its stdin payload.

Runs on every render, so it does no transcript parsing: the rolling 30-day
cost is read from cache.json, refreshed out of band by rollup.py.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

RESET = "\033[0m"
DIM = "\033[2m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"

MAX_PATH_LEN = 40

# Code lives in the repo; state lives in the user's Claude directory.
STATE_DIR = Path.home() / ".claude" / "statusline"
CACHE_PATH = STATE_DIR / "cache.json"
ROLLUP_PATH = Path(__file__).resolve().parent / "rollup.py"
STALE_SECONDS = 600


def paint(text, code):
    """Wrap text in an ANSI code unless NO_COLOR is set."""
    if os.environ.get("NO_COLOR"):
        return text
    return f"{code}{text}{RESET}"


def pct_code(pct):
    """Colour for a percentage-consumed figure."""
    if pct >= 80:
        return RED
    if pct >= 50:
        return YELLOW
    return GREEN


def human_tokens(n):
    """Abbreviate a token count: 512, 40.0k, 1M, 1.5M."""
    if n >= 1_000_000:
        value = f"{n / 1_000_000:.1f}".removesuffix(".0")
        return f"{value}M"
    if n >= 1_000:
        value = f"{n / 1_000:.1f}"
        return f"{value}k"
    return str(n)


def short_path(raw):
    """Collapse $HOME to ~ and truncate very long paths."""
    if not isinstance(raw, str) or not raw:
        return "?"
    home = os.environ.get("HOME", "")
    path = raw
    if home and (path == home or path.startswith(home + "/")):
        path = "~" + path[len(home):]
    if len(path) > MAX_PATH_LEN:
        parts = path.split("/")
        if len(parts) > 2:
            return "…/" + "/".join(parts[-2:])
    return path


SEP = " · "


def render(payload, cache):
    """Build the two-line statusline. Every payload field is optional."""
    workspace = payload.get("workspace") or {}
    folder = short_path(workspace.get("current_dir") or payload.get("cwd") or "")

    model = (payload.get("model") or {}).get("display_name") or "?"
    if payload.get("fast_mode"):
        model += " ⚡"

    head = [paint(folder, DIM), model]
    effort = (payload.get("effort") or {}).get("level")
    if effort and effort != "high":
        head.append(paint(effort, DIM))

    context = payload.get("context_window")
    ctx = None
    if context:
        used = context.get("used_percentage", 0)
        ctx = (
            f"ctx {human_tokens(context.get('total_input_tokens', 0))}"
            f"/{human_tokens(context.get('context_window_size', 0))} "
            f"{paint(f'{used}%', pct_code(used))}"
        )

    session = (payload.get("cost") or {}).get("total_cost_usd")
    session_text = f"${session:.2f} sess" if session is not None else "— sess"

    total = cache.get("total_30d")
    if total is None:
        rolling = "— 30d"
    else:
        flag = "?" if cache.get("unknown_models") else ""
        rolling = f"${total:.2f}{flag} 30d"

    limits = payload.get("rate_limits") or {}
    body = [x for x in [ctx, session_text, rolling] if x is not None]
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        pct = (limits.get(key) or {}).get("used_percentage")
        if pct is not None:
            body.append(f"{label} {paint(f'{pct}%', pct_code(pct))}")

    return SEP.join(head) + "\n" + SEP.join(body)


def read_cache():
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def maybe_refresh(cache):
    """Fork rollup.py detached if the cache is stale. Never blocks."""
    if time.time() - cache.get("generated_at", 0) < STALE_SECONDS:
        return
    try:
        subprocess.Popen(
            [sys.executable, str(ROLLUP_PATH)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        # Covers malformed JSON as well as stdin being unreadable
        # (e.g. a closed fd leaves sys.stdin as None).
        payload = {}
    try:
        cache = read_cache()
        maybe_refresh(cache)
        print(render(payload, cache))
    except Exception:
        # Must never break the terminal UI. Degrade to the folder alone.
        try:
            workspace = (payload.get("workspace") or {}) if isinstance(payload, dict) else {}
            print(short_path(workspace.get("current_dir") or ""))
        except Exception:
            # Last line of defense: the recovery path itself must not crash.
            print("?")
    return 0


if __name__ == "__main__":
    sys.exit(main())
