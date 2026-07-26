"""Compute rolling 30-day Claude Code spend from transcript files."""

import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from pricing import cost_for_usage

WINDOW_DAYS = 30

# Runtime state lives outside the repo: a checkout may be read-only, and a
# user may have more than one.
STATE_DIR = Path.home() / ".claude" / "statusline"
PROJECTS_DIR = Path.home() / ".claude" / "projects"
CACHE_PATH = STATE_DIR / "cache.json"
LOCK_PATH = STATE_DIR / "rollup.lock"
LOG_PATH = STATE_DIR / "rollup.log"
LOCK_STALE_SECONDS = 120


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


def _acquire_lock():
    """Best-effort lock so concurrent sessions don't all rescan. True if held.

    Acquisition itself is atomic (O_CREAT|O_EXCL): if two processes race,
    exactly one create wins and the other gets False. A stale lock is
    removed first, but that removal racing another process's removal is
    harmless — at most one of them then wins the create.
    """
    try:
        if LOCK_PATH.exists() and time.time() - LOCK_PATH.stat().st_mtime >= LOCK_STALE_SECONDS:
            LOCK_PATH.unlink(missing_ok=True)
    except OSError:
        pass
    try:
        fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return False
    try:
        os.write(fd, str(os.getpid()).encode("utf-8"))
    finally:
        os.close(fd)
    return True


def _read_cache():
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _write_cache(cache):
    """Write atomically so a reader never sees a half-written file.

    The temp file name is pid-suffixed so concurrent writers can't collide
    on the same temp path.
    """
    tmp = CACHE_PATH.with_name(f"{CACHE_PATH.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(tmp, CACHE_PATH)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def main():
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        return 1
    if not _acquire_lock():
        return 0
    try:
        _write_cache(scan(PROJECTS_DIR, _read_cache(), time.time()))
    except Exception:
        try:
            with LOG_PATH.open("a", encoding="utf-8") as handle:
                handle.write(f"--- {datetime.now(timezone.utc).isoformat()}\n")
                handle.write(traceback.format_exc())
        except OSError:
            pass
        return 1
    finally:
        LOCK_PATH.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
