"""Compute rolling 30-day Claude Code spend from transcript files."""

import json
from datetime import datetime, timezone
from pathlib import Path

from pricing import cost_for_usage

WINDOW_DAYS = 30


def parse_timestamp(raw):
    """Parse a transcript ISO-8601 timestamp to a POSIX float, or None."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return None


def cost_for_file(path, window_start):
    """Return (cost_usd, unknown_model_ids, oldest_timestamp) for one transcript file.

    Entries older than window_start are skipped: a file touched today can
    still contain months-old entries. Duplicate requestIds are counted once
    (a requestId belongs to a single session, hence a single file).

    `oldest_timestamp` is the minimum timestamp among entries that were counted
    (not skipped). If no counted entry had a parseable timestamp, oldest_timestamp
    is None. This is used to validate cache entries: a cached cost is stale when
    its oldest entry has aged past the current window_start, even if the file's
    mtime and size haven't changed.
    """
    total = 0.0
    unknown = set()
    seen = set()
    oldest = None

    try:
        handle = path.open("r", encoding="utf-8")
    except OSError:
        return 0.0, unknown, None

    with handle:
        for line in handle:
            try:
                row = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(row, dict):
                continue
            if row.get("type") != "assistant":
                continue

            message = row.get("message")
            if not isinstance(message, dict):
                continue
            usage = message.get("usage")
            if not usage:
                continue

            when = parse_timestamp(row.get("timestamp"))
            if when is not None and when < window_start:
                continue

            request_id = row.get("requestId")
            if request_id:
                if request_id in seen:
                    continue
                seen.add(request_id)

            model = message.get("model") or "unknown"
            cost, known = cost_for_usage(model, usage)
            total += cost
            if not known:
                unknown.add(model)

            # Track oldest timestamp among counted entries (those with parseable timestamps).
            # Entries without timestamps don't contribute to cache staleness.
            if when is not None:
                if oldest is None or when < oldest:
                    oldest = when

    return total, unknown, oldest


def scan(projects_dir, previous, now):
    """Walk transcript files and return a fresh cache dict.

    Files whose (mtime, size) match the previous cache are not re-parsed;
    their recorded cost is reused, provided the oldest entry in that file is
    still within the current window. Files last modified before the window are
    skipped entirely — all their entries are necessarily too old.
    """
    window_start = now - WINDOW_DAYS * 86400
    previous_files = (previous or {}).get("files", {})

    files = {}
    total = 0.0
    unknown = set()

    for path in sorted(Path(projects_dir).glob("**/*.jsonl")):
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_mtime < window_start:
            continue

        key = str(path)
        cached = previous_files.get(key)
        # Reuse cache only if mtime and size match AND the oldest entry in the file
        # is still within the window. An entry without "oldest" (old cache format) must
        # be re-parsed to get accurate window staleness info.
        if (
            cached
            and cached.get("mtime") == stat.st_mtime
            and cached.get("size") == stat.st_size
            and "oldest" in cached
        ):
            oldest = cached.get("oldest")
            # oldest is None means no counted entries had timestamps; safe to reuse forever.
            # oldest is a number: reuse only if it's still within the window.
            if oldest is None or oldest >= window_start:
                cost = cached.get("cost", 0.0)
                file_unknown = set(cached.get("unknown", []))
                oldest_value = oldest
            else:
                # Oldest entry has aged out; re-parse.
                cost, file_unknown, oldest_value = cost_for_file(path, window_start)
        else:
            cost, file_unknown, oldest_value = cost_for_file(path, window_start)

        files[key] = {
            "mtime": stat.st_mtime,
            "size": stat.st_size,
            "cost": cost,
            "unknown": sorted(file_unknown),
            "oldest": oldest_value,
        }
        total += cost
        unknown |= file_unknown

    return {
        "generated_at": now,
        "total_30d": total,
        "unknown_models": sorted(unknown),
        "files": files,
    }
