import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rollup import WINDOW_DAYS, cost_for_file, parse_timestamp, scan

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
        cost, unknown, oldest = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 50.0)  # 2 x 1M output at $25/M
        self.assertEqual(unknown, set())

    def test_deduplicates_repeated_request_ids(self):
        path = write_jsonl([entry("req-1", NOW), entry("req-1", NOW)])
        cost, _, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_skips_entries_older_than_window(self):
        old = NOW - timedelta(days=45)
        path = write_jsonl([entry("req-old", old), entry("req-new", NOW)])
        cost, _, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_counts_sidechain_entries(self):
        path = write_jsonl([entry("req-1", NOW, isSidechain=True)])
        cost, _, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_ignores_non_assistant_rows(self):
        path = write_jsonl(
            [{"type": "user", "timestamp": NOW.isoformat()}, entry("req-1", NOW)]
        )
        cost, _, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_reports_unknown_models(self):
        path = write_jsonl([entry("req-1", NOW, model="claude-nonexistent-9")])
        _, unknown, _ = cost_for_file(path, WINDOW_START)
        self.assertEqual(unknown, {"claude-nonexistent-9"})

    def test_tolerates_malformed_lines(self):
        path = write_jsonl([entry("req-1", NOW)])
        with path.open("a", encoding="utf-8") as handle:
            handle.write("{ this is not json\n")
        cost, _, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_missing_file_is_zero(self):
        cost, unknown, oldest = cost_for_file(Path("/nonexistent/x.jsonl"), WINDOW_START)
        self.assertAlmostEqual(cost, 0.0)
        self.assertEqual(unknown, set())

    def test_tolerates_non_dict_json_values(self):
        """Handles structurally-valid JSON that isn't a dict (null, numbers, strings)."""
        path = write_jsonl([entry("req-1", NOW)])
        with path.open("a", encoding="utf-8") as handle:
            handle.write("null\n")
            handle.write("123\n")
            handle.write('"string"\n')
        cost, _, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)

    def test_tolerates_non_dict_message_field(self):
        """Handles entries where message field is not a dict."""
        path = write_jsonl([entry("req-1", NOW)])
        with path.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps({
                    "type": "assistant",
                    "requestId": "req-bad",
                    "timestamp": NOW.isoformat().replace("+00:00", "Z"),
                    "message": "this is a string, not a dict",
                })
                + "\n"
            )
        cost, _, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)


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

    def test_rechecks_cache_against_moving_window(self):
        """Cached costs are re-validated when the window moves forward.

        A file touched today with one entry 25 days old and one 1 day old
        initially counts both (total 50.0). When scanned 26 days later, the
        25-day-old entry should expire even though the file hasn't changed.
        This is the regression test for cached costs being frozen in time.
        """
        # Create entries: one ~25 days old, one ~1 day old
        old_entry = NOW - timedelta(days=25)
        recent_entry = NOW - timedelta(days=1)
        path = self._project_file(
            "a.jsonl",
            [entry("req-old", old_entry), entry("req-new", recent_entry)],
        )

        # Scan at NOW: both entries are within the 30-day window
        cache1 = scan(self.root, {}, self.now)
        self.assertAlmostEqual(cache1["total_30d"], 50.0)

        # Advance time by 26 days without touching the file
        later_now = self.now + (26 * 86400)

        # Scan again with the cached result: the old entry should now be outside
        # the 30-day window (now at 51 days old) and must be excluded.
        cache2 = scan(self.root, cache1, later_now)
        self.assertAlmostEqual(cache2["total_30d"], 25.0)
