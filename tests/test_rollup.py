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

    def test_tolerates_non_dict_json_values(self):
        """Handles structurally-valid JSON that isn't a dict (null, numbers, strings)."""
        path = write_jsonl([entry("req-1", NOW)])
        with path.open("a", encoding="utf-8") as handle:
            handle.write("null\n")
            handle.write("123\n")
            handle.write('"string"\n')
        cost, _ = cost_for_file(path, WINDOW_START)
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
        cost, _ = cost_for_file(path, WINDOW_START)
        self.assertAlmostEqual(cost, 25.0)
