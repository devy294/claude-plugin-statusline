# Claude Code Statusline — Design

**Date:** 2026-07-25
**Status:** Approved, pending implementation
**Target:** Claude Code 2.1.220, macOS, Python 3 (`/opt/homebrew/bin/python3`)

## Goal

Show, in the Claude Code terminal: context tokens used this session, session cost,
rolling 30-day cost, and the current folder — enough to manage context and spend
without leaving the session.

## Why this is not a Claude Code plugin

Despite the repository name, Claude Code plugins cannot provide a statusline. The
plugin manifest supports `agents`, `commands`, `hooks`, `mcpServers`, and `skills`
only — verified against the 2.1.220 binary, where the sole non-HTTP mention of
`statusLine` is the permission string *"Disable all hooks and statusLine
execution"*.

A statusline is therefore always a `statusLine` entry in `settings.json` pointing
at an executable. This repo is installed by cloning it and pointing `settings.json`
at `statusline.py` — `install.sh` does exactly that.

## What the platform already provides

Verified empirically by installing a probe `statusLine` command that dumped its
stdin payload. On 2.1.220 the payload is:

```json
{
  "session_id": "...",
  "transcript_path": "/Users/sam/.claude/projects/<slug>/<id>.jsonl",
  "cwd": "/Users/sam/.claude",
  "effort": { "level": "xhigh" },
  "model": { "id": "claude-opus-5", "display_name": "Opus 5" },
  "workspace": { "current_dir": "...", "project_dir": "..." },
  "version": "2.1.220",
  "cost": { "total_cost_usd": 0.771, "total_duration_ms": 393733, ... },
  "context_window": {
    "total_input_tokens": 40014,
    "context_window_size": 1000000,
    "used_percentage": 4,
    "current_usage": { "input_tokens": 2, "cache_read_input_tokens": 39478, ... }
  },
  "exceeds_200k_tokens": false,
  "fast_mode": false,
  "rate_limits": {
    "five_hour": { "used_percentage": 16, "resets_at": 1785019200 },
    "seven_day": { "used_percentage": 2,  "resets_at": 1785549600 }
  }
}
```

Five of the six desired fields are therefore free. **Only the rolling 30-day cost
must be computed**, from the transcript files under `~/.claude/projects/`.

### Note on cost semantics

`total_cost_usd` is *notional* API-equivalent pricing. On a subscription plan it is
not billed. It remains a good proxy for session weight, but the figures that
actually constrain usage are `rate_limits.five_hour` and `seven_day`, which is why
both are on the line.

## Architecture

Code lives in this repository; **runtime state does not.** A published tool should
not write machine-specific state into its own checkout — clones may be read-only,
and a user may have several.

| Path | Role | Runs |
|---|---|---|
| `<repo>/statusline.py` | Read payload on stdin, render two lines | Every render |
| `<repo>/rollup.py` | Scan transcripts, compute 30-day cost, write cache | Background, ≤ every 10 min |
| `<repo>/pricing.py` | Rate table shared by both | — |
| `~/.claude/statusline/cache.json` | Per-file cost cache + rolled-up total | — |
| `~/.claude/statusline/rollup.lock` | Concurrency guard | — |
| `~/.claude/statusline/rollup.log` | Rollup failures | — |

The split between `statusline.py` and `rollup.py` exists because the statusline
command runs on **every render**. A 45-file transcript scan inline would make the
terminal feel sticky. `statusline.py` does one small file read and no transcript
parsing.

### Refresh strategy

`statusline.py`:

1. Read `cache.json`. Render `total_30d` from it (or `—` if absent).
2. If `cache.json` is missing or its `generated_at` is older than 600s, fork
   `rollup.py` detached (`Popen`, stdio to `DEVNULL`, `start_new_session=True`)
   and return immediately. Never wait on it.

Consequence: the 30-day figure lags by up to ~10 minutes. That is acceptable for a
trend number and keeps renders instant. First-ever run shows `—` for a few seconds.

A lockfile (`rollup.lock`, containing a pid, stale after 120s) prevents concurrent
rollups when several Claude Code sessions are open at once.

### Rollup algorithm

```
window_start = now - 30 days
for each *.jsonl under ~/.claude/projects/:
    if file mtime < window_start:  skip entirely
    if (path, mtime, size) matches a cache entry and oldest >= window_start:
        reuse its cost, skip parse
    else: parse line by line, tracking the oldest entry timestamp
        for entries where type == "assistant" and message.usage exists:
            if entry timestamp < window_start:  skip   # old entries in a fresh file
            if requestId already seen:          skip   # dedupe retries/replays
            cost += price(message.model, message.usage)
            oldest = min(oldest, entry timestamp)
    store {mtime, size, cost, unknown, oldest} under path
total_30d = sum of per-file costs
```

Three staleness checks work together and none can be removed:

- **File mtime** prunes whole files cheaply — a file untouched before the window
  is definitely stale.
- **Entry timestamp** filters old entries within recent files — a file touched
  today can still contain 45-day-old entries.
- **Cache oldest** validates that a cached cost remains truthful — entries don't
  age out of a file, but they age out of the window. When `oldest` reaches or
  crosses `window_start`, even an unchanged file's cost is no longer trustworthy
  and must be recomputed.

`oldest` is `None` if no counted entry had a parseable timestamp (these entries
never expire, so `oldest = None` means the cache cost is forever valid). Otherwise
it is the minimum timestamp among all counted entries; the cache is reused only
if `oldest >= window_start`.

`requestId` dedupe is **within-file**. A `requestId` belongs to a single session and
a session maps to one transcript file, so the same request never appears in two
files; a global dedupe would additionally require re-parsing cached files to know
their IDs, defeating the cache.

Sidechain entries (`isSidechain: true`, i.e. subagents) **are** counted — they are
real spend.

### Pricing

Rates are per million tokens, from the `claude-api` skill (cached 2026-06-24):

| Model ID | Input | Output |
|---|---|---|
| `claude-fable-5`, `claude-mythos-5` | $10.00 | $50.00 |
| `claude-opus-5`, `claude-opus-4-8`, `claude-opus-4-7`, `claude-opus-4-6`, `claude-opus-4-5` | $5.00 | $25.00 |
| `claude-sonnet-5`, `claude-sonnet-4-6` | $3.00 | $15.00 |
| `claude-haiku-4-5` | $1.00 | $5.00 |

Cache multipliers applied to the **input** rate:

- `cache_read_input_tokens` → 0.1×
- `cache_creation.ephemeral_5m_input_tokens` → 1.25×
- `cache_creation.ephemeral_1h_input_tokens` → 2.0×

The transcripts record the 5m and 1h creation buckets separately, so cache cost is
computed exactly rather than approximated with a blended rate.

Fast mode (`usage.speed == "fast"`) reprices Opus 5 / 4.8 at $10/$50.

**Unknown model IDs** are priced at Opus rates (the most common tier) and their IDs
recorded in `cache.json` under `unknown_models`. When that list is non-empty the
statusline appends `?` to the 30-day figure, e.g. `$12.43? 30d`, signalling the
pricing table needs a new entry rather than silently reporting a wrong number.

## Display

Two lines:

```
~/.claude · Opus 5 · xhigh
ctx 40.0k/1M 4% · $0.77 sess · $12.43 30d · 5h 16% · 7d 2%
```

- Folder: `workspace.current_dir` with `$HOME` collapsed to `~` (so `~/.claude`).
  If the result exceeds 40 characters, keep only the last two components prefixed
  with `…/`.
- Effort shown only when not `high` (the default), to keep the line quiet.
- ` ⚡` appended to the model when `fast_mode` is true.
- Token counts abbreviated: `40.0k`, `1M`.

### Colour thresholds

Applied via ANSI codes to the percentage figures only; costs stay neutral.

| Value | Green | Yellow | Red |
|---|---|---|---|
| `context_window.used_percentage` | < 50 | 50–79 | ≥ 80 |
| `rate_limits.five_hour.used_percentage` | < 50 | 50–79 | ≥ 80 |
| `rate_limits.seven_day.used_percentage` | < 50 | 50–79 | ≥ 80 |

Separators and labels are dimmed so the numbers carry the line. `NO_COLOR` disables
all of it, which is also how the render tests assert exact strings.

## Error handling

The statusline must never break the terminal. Every failure degrades to a partial
line rather than a traceback:

- Malformed or absent stdin JSON → print the folder alone, exit 0.
- Missing payload keys → omit that field (all lookups defaulted).
- Unreadable/corrupt `cache.json` → render `—` for 30d, trigger a rollup.
- `rollup.py` crash → previous cache stays valid; statusline keeps rendering the
  stale number. Errors append to `rollup.log` rather than surfacing in the terminal.
- Top-level `try/except` in `statusline.py` prints the bare folder on any
  unanticipated exception.

## Testing

`rollup.py` and `statusline.py` are both plain stdin/stdout programs, so both are
testable without running Claude Code. Stdlib `unittest` only — pytest is not
installed and Homebrew Python is externally managed.

- `statusline.py` fed the captured payload fixture → asserted rendered string
  (with colour disabled via `NO_COLOR`).
- Pricing function → unit tests per model, including cache-tier mix and fast mode.
- Rollup → run against a temp dir of synthetic `.jsonl` fixtures covering: dedupe
  by `requestId`, entry outside the 30-day window inside a recent file, unknown
  model ID, sidechain entry.
- Cache reuse → second rollup on unchanged files performs no re-parse.

## Installation

`./install.sh` adds to `~/.claude/settings.json`:

```json
"statusLine": {
  "type": "command",
  "command": "/opt/homebrew/bin/python3 <repo>/statusline.py"
}
```

An absolute interpreter path avoids depending on the `PATH` Claude Code happens to
invoke the command with. The script backs up `settings.json` before writing and
resolves the repo path from its own location, so a clone anywhere works.

## Explicitly out of scope

- Per-project or per-model cost breakdown (the line is already dense).
- Any always-running daemon or cron job — refresh is lazy, triggered by rendering.
- Live pricing lookup over the network; the table is baked in and versioned here.
