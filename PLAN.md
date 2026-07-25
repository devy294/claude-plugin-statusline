# Claude Code Statusline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Claude Code statusline showing current folder, model, context usage, session cost, rolling 30-day cost, and 5h/7d rate-limit consumption — packaged as a publishable repo.

**Architecture:** Three stdlib-only Python modules at the repo root. `statusline.py` renders from the payload Claude Code writes to stdin plus a small cache file — no transcript parsing, so it stays fast on every render. `rollup.py` computes the 30-day cost from `~/.claude/projects/**/*.jsonl` and is forked detached when the cache goes stale. `pricing.py` holds the rate table both share.

**Tech Stack:** Python 3.14.6 (`/opt/homebrew/bin/python3`), stdlib only, `unittest` for tests.

## Global Constraints

- **Repo root:** `/Users/sam/Documents/github/plugins/claude-plugin-statusline` (remote `git@github.com:devy294/claude-plugin-statusline.git`, branch `main`, already has `LICENSE` + an initial commit). All source paths below are relative to it.
- **Code lives in the repo; runtime state does not.** `cache.json`, `rollup.lock`, and `rollup.log` go in `~/.claude/statusline/`, created on demand. A published tool must not write machine-specific state into its own checkout.
- **Stdlib only.** No pytest, no third-party packages. Homebrew Python is externally-managed; installing into it requires a venv or `--break-system-packages`. Tests run via `python3 -m unittest`.
- **Interpreter path is absolute:** `/opt/homebrew/bin/python3`. Claude Code's `PATH` when invoking the statusline command is not guaranteed.
- **`statusline.py` must never exit non-zero and never print a traceback.** It runs on every render; a crash corrupts the terminal UI. Top-level `try/except` prints the bare folder and exits 0.
- **Rates are per million tokens, copied verbatim from `DESIGN.md`:** Fable/Mythos 5 `$10/$50`; Opus 5, 4.8, 4.7, 4.6, 4.5 `$5/$25`; Sonnet 5, 4.6 `$3/$15`; Haiku 4.5 `$1/$5`. Fast mode reprices Opus 5 / 4.8 to `$10/$50`.
- **Cache multipliers on the input rate:** read `0.1×`, 5m creation `1.25×`, 1h creation `2.0×`.
- **Unknown model IDs** price at Opus rates (`$5/$25`) and are recorded so the statusline can append `?`.
- **30-day window** is rolling from now. Both file mtime *and* per-entry timestamp are filtered — a recently-touched file can hold old entries.
- **This is not a Claude Code plugin.** Plugins cannot provide a statusline (the manifest supports `agents`, `commands`, `hooks`, `mcpServers`, `skills` only). Installation is a `statusLine` entry in `settings.json`. Do not add a `.claude-plugin/plugin.json`.

## File Structure

```
claude-plugin-statusline/
├── LICENSE            (exists)
├── README.md          Task 8
├── install.sh         Task 8
├── .gitignore         Task 1
├── DESIGN.md          (exists)
├── PLAN.md            (this file)
├── pricing.py         Task 1  — rate table; rate_for(), cost_for_usage(). No I/O.
├── rollup.py          Tasks 2-4 — transcript scan, cache, lock, CLI.
├── statusline.py      Tasks 5-7 — formatting, render(), stdin/stdout main().
└── tests/
    ├── __init__.py        Task 1
    ├── test_pricing.py    Task 1
    ├── test_rollup.py     Tasks 2-3
    └── test_statusline.py Tasks 5-6
```

Modules are flat rather than under `src/` so `python3 -m unittest` works with no
path setup. `statusline.py` deliberately does **not** import `pricing` or `rollup`:
it only reads the cache file. Keeping it dependency-free is what makes its startup
cheap.

---

### Task 1: Scaffold and pricing module

**Files:**
- Create: `.gitignore`, `tests/__init__.py`, `pricing.py`
- Test: `tests/test_pricing.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `pricing.rate_for(model: str, fast: bool = False) -> tuple[float, float, bool]` returning `(input_rate, output_rate, known)`; `pricing.cost_for_usage(model: str, usage: dict) -> tuple[float, bool]` returning `(cost_usd, known)`.

- [ ] **Step 1: Scaffold the repo**

The repo already exists with `LICENSE` and an initial commit — do **not** run `git init`.

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
mkdir -p tests
touch tests/__init__.py
printf '__pycache__/\n*.pyc\n.DS_Store\n.superpowers/\n' > .gitignore
git add .gitignore tests/__init__.py DESIGN.md PLAN.md
git commit -m "chore: scaffold statusline project"
```

Runtime state is not gitignored because it never lands here — it lives in
`~/.claude/statusline/`.

- [ ] **Step 2: Write the failing test**

Create `tests/test_pricing.py`:

```python
import unittest

from pricing import cost_for_usage, rate_for


class TestRateFor(unittest.TestCase):
    def test_opus_5_standard(self):
        self.assertEqual(rate_for("claude-opus-5"), (5.0, 25.0, True))

    def test_sonnet_5(self):
        self.assertEqual(rate_for("claude-sonnet-5"), (3.0, 15.0, True))

    def test_haiku(self):
        self.assertEqual(rate_for("claude-haiku-4-5"), (1.0, 5.0, True))

    def test_fable_is_premium(self):
        self.assertEqual(rate_for("claude-fable-5"), (10.0, 50.0, True))

    def test_fast_mode_reprices_opus(self):
        self.assertEqual(rate_for("claude-opus-5", fast=True), (10.0, 50.0, True))

    def test_fast_mode_ignored_for_sonnet(self):
        # Sonnet has no fast tier; it must fall back to standard rates.
        self.assertEqual(rate_for("claude-sonnet-5", fast=True), (3.0, 15.0, True))

    def test_unknown_model_falls_back_to_opus_and_is_flagged(self):
        self.assertEqual(rate_for("claude-nonexistent-9"), (5.0, 25.0, False))


class TestCostForUsage(unittest.TestCase):
    def test_plain_input_and_output(self):
        cost, known = cost_for_usage(
            "claude-opus-5", {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
        )
        self.assertAlmostEqual(cost, 30.0)
        self.assertTrue(known)

    def test_cache_read_is_one_tenth_input(self):
        cost, _ = cost_for_usage(
            "claude-opus-5", {"cache_read_input_tokens": 1_000_000}
        )
        self.assertAlmostEqual(cost, 0.5)

    def test_five_minute_cache_write_is_1_25x(self):
        cost, _ = cost_for_usage(
            "claude-opus-5",
            {"cache_creation": {"ephemeral_5m_input_tokens": 1_000_000}},
        )
        self.assertAlmostEqual(cost, 6.25)

    def test_one_hour_cache_write_is_2x(self):
        cost, _ = cost_for_usage(
            "claude-opus-5",
            {"cache_creation": {"ephemeral_1h_input_tokens": 1_000_000}},
        )
        self.assertAlmostEqual(cost, 10.0)

    def test_falls_back_to_flat_creation_total_when_buckets_absent(self):
        # Older transcript entries lack the cache_creation breakdown.
        cost, _ = cost_for_usage(
            "claude-opus-5", {"cache_creation_input_tokens": 1_000_000}
        )
        self.assertAlmostEqual(cost, 6.25)

    def test_speed_fast_in_usage_triggers_fast_rates(self):
        cost, _ = cost_for_usage(
            "claude-opus-5", {"output_tokens": 1_000_000, "speed": "fast"}
        )
        self.assertAlmostEqual(cost, 50.0)

    def test_unknown_model_reports_not_known(self):
        _, known = cost_for_usage("claude-nonexistent-9", {"input_tokens": 10})
        self.assertFalse(known)

    def test_empty_usage_is_zero(self):
        cost, _ = cost_for_usage("claude-opus-5", {})
        self.assertAlmostEqual(cost, 0.0)
```

- [ ] **Step 3: Run the test to verify it fails**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_pricing -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'pricing'`

- [ ] **Step 4: Write the implementation**

Create `pricing.py`:

```python
"""Model pricing table and per-message cost computation.

Rates are USD per million tokens, sourced from the claude-api skill's model
table (cached 2026-06-24). See DESIGN.md for provenance.
"""

MILLION = 1_000_000

# model id -> (input rate, output rate)
RATES = {
    "claude-fable-5": (10.0, 50.0),
    "claude-mythos-5": (10.0, 50.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-opus-4-7": (5.0, 25.0),
    "claude-opus-4-6": (5.0, 25.0),
    "claude-opus-4-5": (5.0, 25.0),
    "claude-sonnet-5": (3.0, 15.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}

# Fast mode is a premium tier on the Opus 5 / 4.8 models only.
FAST_RATES = {
    "claude-opus-5": (10.0, 50.0),
    "claude-opus-4-8": (10.0, 50.0),
}

# Applied to unrecognised model ids. Overestimating is safer than
# underestimating for a cost display, and the caller flags it.
UNKNOWN_RATE = (5.0, 25.0)

CACHE_READ_MULT = 0.1
CACHE_5M_MULT = 1.25
CACHE_1H_MULT = 2.0


def rate_for(model, fast=False):
    """Return (input_rate, output_rate, known) for a model id."""
    if fast and model in FAST_RATES:
        return (*FAST_RATES[model], True)
    if model in RATES:
        return (*RATES[model], True)
    return (*UNKNOWN_RATE, False)


def cost_for_usage(model, usage):
    """Return (cost_usd, known) for one assistant message's usage block."""
    in_rate, out_rate, known = rate_for(model, usage.get("speed") == "fast")

    creation = usage.get("cache_creation") or {}
    if creation:
        cache_write = (
            creation.get("ephemeral_5m_input_tokens", 0) * CACHE_5M_MULT
            + creation.get("ephemeral_1h_input_tokens", 0) * CACHE_1H_MULT
        )
    else:
        # Older entries only carry the flat total; assume the 5m tier.
        cache_write = usage.get("cache_creation_input_tokens", 0) * CACHE_5M_MULT

    billable_input = (
        usage.get("input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0) * CACHE_READ_MULT
        + cache_write
    )
    cost = (
        billable_input * in_rate + usage.get("output_tokens", 0) * out_rate
    ) / MILLION
    return cost, known
```

- [ ] **Step 5: Run the test to verify it passes**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_pricing -v`
Expected: PASS, 15 tests

- [ ] **Step 6: Commit**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
git add pricing.py tests/test_pricing.py
git commit -m "feat: add model pricing table and usage cost computation"
```

---

### Task 2: Rollup — parse a single transcript file

**Files:**
- Create: `rollup.py`
- Test: `tests/test_rollup.py`

**Interfaces:**
- Consumes: `pricing.cost_for_usage(model, usage) -> (cost, known)`.
- Produces: `rollup.cost_for_file(path: pathlib.Path, window_start: float) -> tuple[float, set[str]]` returning `(cost_usd, unknown_model_ids)`; `rollup.parse_timestamp(raw: str | None) -> float | None`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_rollup.py`:

```python
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rollup import cost_for_file, parse_timestamp

NOW = datetime(2026, 7, 25, 12, 0, 0, tzinfo=timezone.utc)
WINDOW_START = (NOW - timedelta(days=30)).timestamp()


def entry(request_id, when, model="claude-opus-5", output=1_000_000, **extra):
    """One assistant transcript line with a usage block."""
    row = {
        "type": "assistant",
        "requestId": request_id,
        "timestamp": when.isoformat().replace("+00:00", "Z"),
        "message": {"model": model, "usage": {"output_tokens": output}},
    }
    row.update(extra)
    return row


def write_jsonl(rows):
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".jsonl", delete=False, encoding="utf-8"
    )
    for row in rows:
        handle.write(json.dumps(row) + "\n")
    handle.close()
    return Path(handle.name)


class TestParseTimestamp(unittest.TestCase):
    def test_parses_z_suffixed_iso(self):
        self.assertEqual(
            parse_timestamp("2026-07-25T12:00:00.000Z"),
            datetime(2026, 7, 25, 12, 0, 0, tzinfo=timezone.utc).timestamp(),
        )

    def test_returns_none_for_garbage(self):
        self.assertIsNone(parse_timestamp("not-a-date"))

    def test_returns_none_for_missing(self):
        self.assertIsNone(parse_timestamp(None))


class TestCostForFile(unittest.TestCase):
    def test_sums_assistant_entries(self):
        path = write_jsonl([entry("req-1", NOW), entry("req-2", NOW)])
        cost, unknown = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 50.0)  # 2 x 1M output at $25/M
        self.assertEqual(unknown, set())

    def test_deduplicates_repeated_request_ids(self):
        path = write_jsonl([entry("req-1", NOW), entry("req-1", NOW)])
        cost, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_skips_entries_older_than_window(self):
        old = NOW - timedelta(days=45)
        path = write_jsonl([entry("req-old", old), entry("req-new", NOW)])
        cost, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_counts_sidechain_entries(self):
        path = write_jsonl([entry("req-1", NOW, isSidechain=True)])
        cost, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_ignores_non_assistant_rows(self):
        path = write_jsonl(
            [{"type": "user", "timestamp": NOW.isoformat()}, entry("req-1", NOW)]
        )
        cost, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_reports_unknown_models(self):
        path = write_jsonl([entry("req-1", NOW, model="claude-nonexistent-9")])
        _, unknown = cost_for_file(path, WINDOW_START)
        self.assertEqual(unknown, {"claude-nonexistent-9"})

    def test_tolerates_malformed_lines(self):
        path = write_jsonl([entry("req-1", NOW)])
        with path.open("a", encoding="utf-8") as handle:
            handle.write("{ this is not json\n")
        cost, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_missing_file_is_zero(self):
        cost, unknown = cost_for_file(Path("/nonexistent/x.jsonl"), WINDOW_START)
        self.assertAlmostEqual(cost, 0.0)
        self.assertEqual(unknown, set())
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_rollup -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'rollup'`

- [ ] **Step 3: Write the implementation**

Create `rollup.py`:

```python
"""Compute rolling 30-day Claude Code spend from transcript files."""

import json
from datetime import datetime, timezone
from pathlib import Path

from pricing import cost_for_usage


def parse_timestamp(raw):
    """Parse a transcript ISO-8601 timestamp to a POSIX float, or None."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return None


def cost_for_file(path, window_start):
    """Return (cost_usd, unknown_model_ids) for one transcript file.

    Entries older than window_start are skipped: a file touched today can
    still contain months-old entries. Duplicate requestIds are counted once
    (a requestId belongs to a single session, hence a single file).
    """
    total = 0.0
    unknown = set()
    seen = set()

    try:
        handle = path.open("r", encoding="utf-8")
    except OSError:
        return 0.0, unknown

    with handle:
        for line in handle:
            try:
                row = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if row.get("type") != "assistant":
                continue

            message = row.get("message") or {}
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

    return total, unknown
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_rollup -v`
Expected: PASS, 11 tests

- [ ] **Step 5: Commit**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
git add rollup.py tests/test_rollup.py
git commit -m "feat: parse per-file transcript cost with dedupe and window filter"
```

---

### Task 3: Rollup — directory scan with per-file cache reuse

**Files:**
- Modify: `rollup.py`, `tests/test_rollup.py`

**Interfaces:**
- Consumes: `rollup.cost_for_file(path, window_start) -> (cost, unknown)`.
- Produces: `rollup.scan(projects_dir: Path, previous: dict, now: float) -> dict` returning the new cache dict with keys `generated_at`, `total_30d`, `unknown_models`, `files`; constant `rollup.WINDOW_DAYS`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_rollup.py`:

```python
import os

from rollup import WINDOW_DAYS, scan


class TestScan(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.root = Path(self._dir.name)
        self.addCleanup(self._dir.cleanup)
        self.now = NOW.timestamp()

    def _project_file(self, name, rows, mtime=None):
        project = self.root / "project-a"
        project.mkdir(exist_ok=True)
        path = project / name
        with path.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")
        stamp = self.now if mtime is None else mtime
        os.utime(path, (stamp, stamp))
        return path

    def test_totals_across_files(self):
        self._project_file("a.jsonl", [entry("req-1", NOW)])
        self._project_file("b.jsonl", [entry("req-2", NOW)])
        cache = scan(self.root, {}, self.now)
        self.assertAlmostEqual(cache["total_30d"], 50.0)
        self.assertEqual(len(cache["files"]), 2)
        self.assertEqual(cache["generated_at"], self.now)

    def test_skips_files_older_than_window(self):
        stale = self.now - (WINDOW_DAYS + 5) * 86400
        self._project_file("old.jsonl", [entry("req-1", NOW)], mtime=stale)
        cache = scan(self.root, {}, self.now)
        self.assertAlmostEqual(cache["total_30d"], 0.0)
        self.assertEqual(cache["files"], {})

    def test_reuses_cached_cost_when_file_unchanged(self):
        path = self._project_file("a.jsonl", [entry("req-1", NOW)])
        first = scan(self.root, {}, self.now)

        # Poison the cached cost. An unchanged file must be reused verbatim,
        # proving the file was not re-parsed.
        first["files"][str(path)]["cost"] = 999.0
        second = scan(self.root, first, self.now)
        self.assertAlmostEqual(second["total_30d"], 999.0)

    def test_reparses_when_file_changes(self):
        path = self._project_file("a.jsonl", [entry("req-1", NOW)])
        first = scan(self.root, {}, self.now)
        first["files"][str(path)]["cost"] = 999.0

        self._project_file("a.jsonl", [entry("req-1", NOW), entry("req-2", NOW)])
        second = scan(self.root, first, self.now)
        self.assertAlmostEqual(second["total_30d"], 50.0)

    def test_collects_unknown_models(self):
        self._project_file(
            "a.jsonl", [entry("req-1", NOW, model="claude-nonexistent-9")]
        )
        cache = scan(self.root, {}, self.now)
        self.assertEqual(cache["unknown_models"], ["claude-nonexistent-9"])

    def test_missing_projects_dir_is_empty_cache(self):
        cache = scan(self.root / "nope", {}, self.now)
        self.assertAlmostEqual(cache["total_30d"], 0.0)
        self.assertEqual(cache["files"], {})
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_rollup -v`
Expected: FAIL — `ImportError: cannot import name 'WINDOW_DAYS' from 'rollup'`

- [ ] **Step 3: Write the implementation**

Add to `rollup.py`, after the imports:

```python
WINDOW_DAYS = 30
```

Add at the end of `rollup.py`:

```python
def scan(projects_dir, previous, now):
    """Walk transcript files and return a fresh cache dict.

    Files whose (mtime, size) match the previous cache are not re-parsed;
    their recorded cost is reused. Files last modified before the window are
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
        if (
            cached
            and cached.get("mtime") == stat.st_mtime
            and cached.get("size") == stat.st_size
        ):
            cost = cached.get("cost", 0.0)
            file_unknown = set(cached.get("unknown", []))
        else:
            cost, file_unknown = cost_for_file(path, window_start)

        files[key] = {
            "mtime": stat.st_mtime,
            "size": stat.st_size,
            "cost": cost,
            "unknown": sorted(file_unknown),
        }
        total += cost
        unknown |= file_unknown

    return {
        "generated_at": now,
        "total_30d": total,
        "unknown_models": sorted(unknown),
        "files": files,
    }
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_rollup -v`
Expected: PASS, 17 tests

- [ ] **Step 5: Commit**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
git add rollup.py tests/test_rollup.py
git commit -m "feat: scan transcript directory with per-file cost cache"
```

---

### Task 4: Rollup — CLI entrypoint, lock, and error log

**Files:**
- Modify: `rollup.py`

**Interfaces:**
- Consumes: `rollup.scan(projects_dir, previous, now) -> dict`.
- Produces: `rollup.main() -> int`; constants `STATE_DIR`, `PROJECTS_DIR`, `CACHE_PATH`, `LOCK_PATH`, `LOG_PATH`, `LOCK_STALE_SECONDS`. Writes `~/.claude/statusline/cache.json` atomically.

- [ ] **Step 1: Write the implementation**

This task has no unit test: it is process-level glue (locking, atomic rename, `__main__`) verified by running it for real in Steps 2–3. The logic it wraps is already covered by Tasks 2 and 3.

Add to the imports at the top of `rollup.py`:

```python
import os
import sys
import time
import traceback
```

Add after `WINDOW_DAYS = 30`:

```python
# Runtime state lives outside the repo: a checkout may be read-only, and a
# user may have more than one.
STATE_DIR = Path.home() / ".claude" / "statusline"
PROJECTS_DIR = Path.home() / ".claude" / "projects"
CACHE_PATH = STATE_DIR / "cache.json"
LOCK_PATH = STATE_DIR / "rollup.lock"
LOG_PATH = STATE_DIR / "rollup.log"
LOCK_STALE_SECONDS = 120
```

Add at the end of `rollup.py`:

```python
def _acquire_lock():
    """Best-effort lock so concurrent sessions don't all rescan. True if held."""
    now = time.time()
    try:
        if LOCK_PATH.exists() and now - LOCK_PATH.stat().st_mtime < LOCK_STALE_SECONDS:
            return False
    except OSError:
        pass
    try:
        LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")
        return True
    except OSError:
        return False


def _read_cache():
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _write_cache(cache):
    """Write atomically so a reader never sees a half-written file."""
    tmp = CACHE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache), encoding="utf-8")
    os.replace(tmp, CACHE_PATH)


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
```

- [ ] **Step 2: Run it for real and inspect the result**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
python3 rollup.py
echo "exit=$?"
python3 -c "
import json, pathlib
c = json.loads((pathlib.Path.home()/'.claude/statusline/cache.json').read_text())
print('total_30d = \$%.2f' % c['total_30d'])
print('files     =', len(c['files']))
print('unknown   =', c['unknown_models'])
"
```

Expected: `exit=0`, a plausible non-zero dollar total, a file count in the tens, and an empty `unknown` list. A non-empty `unknown_models` means a model id is missing from `pricing.RATES` — add it there rather than ignoring it.

- [ ] **Step 3: Verify the cache makes the second run cheap**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
time python3 rollup.py
```

Expected: noticeably faster than Step 2, with `total_30d` unchanged — confirming cached files were not re-parsed.

- [ ] **Step 4: Confirm the full suite still passes**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 32 tests

- [ ] **Step 5: Commit**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
git add rollup.py
git commit -m "feat: add rollup CLI with locking, atomic cache write, error log"
```

---

### Task 5: Statusline — formatting helpers

**Files:**
- Create: `statusline.py`
- Test: `tests/test_statusline.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `statusline.human_tokens(n: int) -> str`; `statusline.short_path(raw: str) -> str`; `statusline.paint(text: str, code: str) -> str`; `statusline.pct_code(pct: int) -> str`; colour constants `DIM`, `GREEN`, `YELLOW`, `RED`, `RESET`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_statusline.py`:

```python
import os
import unittest
from unittest import mock

from statusline import GREEN, RED, YELLOW, human_tokens, paint, pct_code, short_path


class TestHumanTokens(unittest.TestCase):
    def test_small_numbers_are_literal(self):
        self.assertEqual(human_tokens(512), "512")

    def test_thousands(self):
        self.assertEqual(human_tokens(40014), "40.0k")

    def test_exact_million_drops_decimal(self):
        self.assertEqual(human_tokens(1_000_000), "1M")

    def test_fractional_million(self):
        self.assertEqual(human_tokens(1_500_000), "1.5M")

    def test_zero(self):
        self.assertEqual(human_tokens(0), "0")


class TestShortPath(unittest.TestCase):
    def test_collapses_home(self):
        with mock.patch.dict(os.environ, {"HOME": "/Users/sam"}):
            self.assertEqual(short_path("/Users/sam/.claude"), "~/.claude")

    def test_home_itself(self):
        with mock.patch.dict(os.environ, {"HOME": "/Users/sam"}):
            self.assertEqual(short_path("/Users/sam"), "~")

    def test_leaves_non_home_paths(self):
        with mock.patch.dict(os.environ, {"HOME": "/Users/sam"}):
            self.assertEqual(short_path("/tmp/work"), "/tmp/work")

    def test_truncates_long_paths_to_last_two_parts(self):
        with mock.patch.dict(os.environ, {"HOME": "/Users/sam"}):
            long = "/Users/sam/Documents/gitlab-projects/go-api-docker/internal/handlers"
            self.assertEqual(short_path(long), "…/internal/handlers")

    def test_empty_is_placeholder(self):
        self.assertEqual(short_path(""), "?")


class TestPaint(unittest.TestCase):
    def test_wraps_with_code_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(paint("hi", GREEN), f"{GREEN}hi\033[0m")

    def test_no_color_env_disables(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertEqual(paint("hi", GREEN), "hi")


class TestPctCode(unittest.TestCase):
    def test_low_is_green(self):
        self.assertEqual(pct_code(4), GREEN)

    def test_boundary_50_is_yellow(self):
        self.assertEqual(pct_code(50), YELLOW)

    def test_79_is_yellow(self):
        self.assertEqual(pct_code(79), YELLOW)

    def test_boundary_80_is_red(self):
        self.assertEqual(pct_code(80), RED)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_statusline -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'statusline'`

- [ ] **Step 3: Write the implementation**

Create `statusline.py`:

```python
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
    for limit, suffix in ((1_000_000, "M"), (1_000, "k")):
        if n >= limit:
            value = f"{n / limit:.1f}".removesuffix(".0")
            return f"{value}{suffix}"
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
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_statusline -v`
Expected: PASS, 16 tests

- [ ] **Step 5: Commit**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
git add statusline.py tests/test_statusline.py
git commit -m "feat: add statusline formatting helpers"
```

---

### Task 6: Statusline — render the two-line output

**Files:**
- Modify: `statusline.py`, `tests/test_statusline.py`

**Interfaces:**
- Consumes: `human_tokens`, `short_path`, `paint`, `pct_code` from Task 5.
- Produces: `statusline.render(payload: dict, cache: dict) -> str` returning a two-line string (no trailing newline).

- [ ] **Step 1: Write the failing test**

Append to `tests/test_statusline.py`:

```python
from statusline import render

PAYLOAD = {
    "cwd": "/Users/sam/.claude",
    "effort": {"level": "xhigh"},
    "model": {"id": "claude-opus-5", "display_name": "Opus 5"},
    "workspace": {"current_dir": "/Users/sam/.claude", "project_dir": "/Users/sam"},
    "cost": {"total_cost_usd": 0.7712924999999999},
    "context_window": {
        "total_input_tokens": 40014,
        "context_window_size": 1_000_000,
        "used_percentage": 4,
    },
    "fast_mode": False,
    "rate_limits": {
        "five_hour": {"used_percentage": 16},
        "seven_day": {"used_percentage": 2},
    },
}

CACHE = {"total_30d": 12.43, "unknown_models": []}


class TestRender(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(
            os.environ, {"NO_COLOR": "1", "HOME": "/Users/sam"}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_matches_approved_layout(self):
        self.assertEqual(
            render(PAYLOAD, CACHE),
            "~/.claude · Opus 5 · xhigh\n"
            "ctx 40.0k/1M 4% · $0.77 sess · $12.43 30d · 5h 16% · 7d 2%",
        )

    def test_effort_hidden_when_high(self):
        payload = {**PAYLOAD, "effort": {"level": "high"}}
        self.assertEqual(render(payload, CACHE).split("\n")[0], "~/.claude · Opus 5")

    def test_fast_mode_marked(self):
        payload = {**PAYLOAD, "fast_mode": True}
        self.assertIn("Opus 5 ⚡", render(payload, CACHE))

    def test_missing_cache_shows_em_dash(self):
        self.assertIn("— 30d", render(PAYLOAD, {}))

    def test_unknown_models_flag_the_total(self):
        cache = {"total_30d": 12.43, "unknown_models": ["claude-nonexistent-9"]}
        self.assertIn("$12.43? 30d", render(PAYLOAD, cache))

    def test_empty_payload_still_renders_a_folder(self):
        # Every field is optional; a bare payload must not raise.
        self.assertTrue(render({}, {}).startswith("?"))

    def test_colors_applied_when_enabled(self):
        with mock.patch.dict(os.environ, {"HOME": "/Users/sam"}, clear=True):
            out = render(PAYLOAD, CACHE)
        self.assertIn(GREEN, out)

    def test_high_context_is_red(self):
        payload = {
            **PAYLOAD,
            "context_window": {**PAYLOAD["context_window"], "used_percentage": 91},
        }
        with mock.patch.dict(os.environ, {"HOME": "/Users/sam"}, clear=True):
            self.assertIn(RED, render(payload, CACHE))
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_statusline -v`
Expected: FAIL — `ImportError: cannot import name 'render' from 'statusline'`

- [ ] **Step 3: Write the implementation**

Add to the end of `statusline.py`:

```python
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

    context = payload.get("context_window") or {}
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
    body = [ctx, session_text, rolling]
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        pct = (limits.get(key) or {}).get("used_percentage")
        if pct is not None:
            body.append(f"{label} {paint(f'{pct}%', pct_code(pct))}")

    return SEP.join(head) + "\n" + SEP.join(body)
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest tests.test_statusline -v`
Expected: PASS, 24 tests

- [ ] **Step 5: Commit**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
git add statusline.py tests/test_statusline.py
git commit -m "feat: render two-line statusline from payload and cache"
```

---

### Task 7: Statusline — entrypoint and background refresh

**Files:**
- Modify: `statusline.py`

**Interfaces:**
- Consumes: `statusline.render(payload, cache) -> str`.
- Produces: `statusline.main() -> int`; constants `STATE_DIR`, `CACHE_PATH`, `ROLLUP_PATH`, `STALE_SECONDS`.

- [ ] **Step 1: Write the implementation**

`main()` is process glue — stdin, a detached fork, and a catch-all — so it is verified by running it for real in Steps 2–4 rather than unit-tested. `render()` is already covered by Task 6.

Add to the imports at the top of `statusline.py`:

```python
import json
import subprocess
import sys
import time
from pathlib import Path
```

Add after `MAX_PATH_LEN = 40`:

```python
# Code lives in the repo; state lives in the user's Claude directory.
STATE_DIR = Path.home() / ".claude" / "statusline"
CACHE_PATH = STATE_DIR / "cache.json"
ROLLUP_PATH = Path(__file__).resolve().parent / "rollup.py"
STALE_SECONDS = 600
```

Add at the end of `statusline.py`:

```python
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
    except (json.JSONDecodeError, ValueError):
        payload = {}
    try:
        cache = read_cache()
        maybe_refresh(cache)
        print(render(payload, cache))
    except Exception:
        # Must never break the terminal UI. Degrade to the folder alone.
        workspace = (payload.get("workspace") or {}) if isinstance(payload, dict) else {}
        print(short_path(workspace.get("current_dir") or ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: Verify it renders from the captured payload**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
cat > /tmp/payload.json <<'JSON'
{"cwd":"/Users/sam/.claude","effort":{"level":"xhigh"},
 "model":{"id":"claude-opus-5","display_name":"Opus 5"},
 "workspace":{"current_dir":"/Users/sam/.claude","project_dir":"/Users/sam"},
 "cost":{"total_cost_usd":0.771},
 "context_window":{"total_input_tokens":40014,"context_window_size":1000000,"used_percentage":4},
 "fast_mode":false,
 "rate_limits":{"five_hour":{"used_percentage":16},"seven_day":{"used_percentage":2}}}
JSON
python3 statusline.py < /tmp/payload.json
```

Expected: two coloured lines matching the approved layout, with a real 30-day figure from the cache.

- [ ] **Step 3: Verify it degrades instead of crashing**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
echo 'not json at all' | python3 statusline.py; echo "exit=$?"
echo '{}' | python3 statusline.py; echo "exit=$?"
printf '' | python3 statusline.py; echo "exit=$?"
```

Expected: every case prints something and reports `exit=0`. No traceback in any case.

- [ ] **Step 4: Confirm renders are fast**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
time (for i in $(seq 20); do python3 statusline.py < /tmp/payload.json > /dev/null; done)
```

Expected: well under 4s total (~200ms/render including interpreter startup). If it is slower, `maybe_refresh` is blocking — check `start_new_session=True` is set.

- [ ] **Step 5: Run the full suite**

Run: `cd /Users/sam/Documents/github/plugins/claude-plugin-statusline && python3 -m unittest discover -s tests -t . -v`
Expected: PASS, 56 tests (15 pricing + 17 rollup + 24 statusline)

- [ ] **Step 6: Commit**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
git add statusline.py
git commit -m "feat: add statusline entrypoint with lazy background refresh"
```

---

### Task 8: Installer, README, and publish

**Files:**
- Create: `install.sh`, `README.md`
- Modify: `~/.claude/settings.json` (via the installer)

**Interfaces:**
- Consumes: `statusline.py` at the repo root.
- Produces: an installed `statusLine` entry in `~/.claude/settings.json`.

- [ ] **Step 1: Write the installer**

Create `install.sh`:

```bash
#!/usr/bin/env bash
# Point Claude Code's statusLine at this checkout.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SETTINGS="${HOME}/.claude/settings.json"
PYTHON="${PYTHON:-$(command -v python3)}"

if [ ! -f "$SETTINGS" ]; then
  echo "No settings.json at $SETTINGS — start Claude Code once first." >&2
  exit 1
fi

cp "$SETTINGS" "${SETTINGS}.bak"

"$PYTHON" - "$SETTINGS" "$PYTHON" "$REPO" <<'PY'
import json, sys
settings, python, repo = sys.argv[1], sys.argv[2], sys.argv[3]
with open(settings) as fh:
    data = json.load(fh)
data["statusLine"] = {
    "type": "command",
    "command": f"{python} {repo}/statusline.py",
}
with open(settings, "w") as fh:
    json.dump(data, fh, indent=2)
print(f"statusLine -> {python} {repo}/statusline.py")
PY

echo "Backup written to ${SETTINGS}.bak"
```

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
chmod +x install.sh
```

- [ ] **Step 2: Write the README**

Create `README.md`:

````markdown
# claude-plugin-statusline

A statusline for [Claude Code](https://claude.com/claude-code) showing context
usage, session cost, rolling 30-day cost, and rate-limit consumption.

```
~/.claude · Opus 5 · xhigh
ctx 40.0k/1M 4% · $0.77 sess · $12.43 30d · 5h 16% · 7d 2%
```

| Field | Source |
|---|---|
| Folder, model, effort | statusLine payload |
| `ctx` — context tokens and % of window | statusLine payload |
| `sess` — session cost | statusLine payload |
| `30d` — rolling 30-day cost | computed from `~/.claude/projects/**/*.jsonl` |
| `5h` / `7d` — rate-limit consumption | statusLine payload |

Percentages are green below 50%, yellow to 79%, red at 80% and above.

## Requirements

Claude Code 2.1.220+, Python 3.9+. No third-party packages.

## Install

```sh
git clone git@github.com:devy294/claude-plugin-statusline.git
cd claude-plugin-statusline
./install.sh
```

The installer adds a `statusLine` entry to `~/.claude/settings.json` pointing at
this checkout, backing up the previous file to `settings.json.bak`. To do it by
hand instead:

```json
{
  "statusLine": {
    "type": "command",
    "command": "/opt/homebrew/bin/python3 /path/to/claude-plugin-statusline/statusline.py"
  }
}
```

Use an absolute interpreter path — the `PATH` Claude Code invokes the command
with is not guaranteed.

## Uninstall

```sh
mv ~/.claude/settings.json.bak ~/.claude/settings.json
rm -rf ~/.claude/statusline
```

## How it works

The statusline command runs on every render, so it must be fast. Everything
except the 30-day cost comes free in the payload Claude Code writes to stdin.

The 30-day figure is computed by `rollup.py`, which walks the transcript files,
dedupes by `requestId`, and prices each message against a built-in rate table
(including the 0.1× / 1.25× / 2× cache multipliers). Results are cached per file
by `(mtime, size)`, so only changed files are re-parsed.

`statusline.py` never runs that scan inline. It reads the cache and, if it is
older than 10 minutes, forks `rollup.py` detached and renders the previous value.
The 30-day number therefore lags by up to 10 minutes.

Runtime state lives in `~/.claude/statusline/`, never in this checkout.

## Note on cost figures

`sess` and `30d` are notional API-equivalent pricing. On a subscription plan they
are not amounts you are billed — treat them as a measure of how heavy the work
was. The `5h` and `7d` percentages are the figures that actually gate usage.

## Adding a model

A `?` after the 30-day figure (`$12.43? 30d`) means a model id was priced at the
Opus fallback rate because it is not in the table. Add it to `RATES` in
`pricing.py`, then `rm ~/.claude/statusline/cache.json` to force a recompute.

## Tests

```sh
python3 -m unittest discover -s tests -t . -v
```

## Not a plugin

Despite the name, Claude Code plugins cannot provide a statusline — the plugin
manifest supports `agents`, `commands`, `hooks`, `mcpServers`, and `skills` only.
A statusline is always a `settings.json` entry, which is what `install.sh` writes.

## License

See [LICENSE](LICENSE).
````

- [ ] **Step 3: Run the installer**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
./install.sh
python3 -c "import json; json.load(open('/Users/sam/.claude/settings.json')); print('settings.json is valid')"
```

Expected: the `statusLine ->` confirmation, a backup path, and `settings.json is valid`.

- [ ] **Step 4: Confirm it renders live**

Look at the Claude Code statusline. Both lines should appear within a few seconds.
If it is blank, run the configured command by hand to see the error:

```bash
/opt/homebrew/bin/python3 /Users/sam/Documents/github/plugins/claude-plugin-statusline/statusline.py < /tmp/payload.json
```

Rollback if needed: `mv ~/.claude/settings.json.bak ~/.claude/settings.json`

- [ ] **Step 5: Commit and push**

```bash
cd /Users/sam/Documents/github/plugins/claude-plugin-statusline
git add install.sh README.md
git commit -m "docs: add README and settings.json installer"
git push -u origin main
```

- [ ] **Step 6: Clean up**

```bash
rm -f /Users/sam/.claude/settings.json.bak /tmp/payload.json
```

Only after Step 4 confirms the statusline renders — the backup is the rollback.

---

## Post-implementation notes

- **Tuning refresh cadence:** `STALE_SECONDS` in `statusline.py` (default 600).
- **Adding a model:** add its id to `RATES` in `pricing.py`, then `rm ~/.claude/statusline/cache.json`. A `?` after the 30-day figure is the signal.
- **Colour thresholds:** `pct_code()` in `statusline.py`.
- **Debugging the rollup:** it is silent by design; failures append to `~/.claude/statusline/rollup.log`.
