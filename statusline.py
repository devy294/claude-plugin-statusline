"""Render the Claude Code statusline from its stdin payload.

Runs on every render, so it does no transcript parsing: the rolling 30-day
cost is read from cache.json, refreshed out of band by rollup.py.
"""

import os

RESET = "\033[0m"
DIM = "\033[2m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"

MAX_PATH_LEN = 40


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
    if not raw:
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
