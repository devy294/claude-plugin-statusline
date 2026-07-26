import unittest

from pricing import SYNTHETIC_MODEL, cost_for_usage, rate_for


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

    def test_dated_haiku_id_resolves_to_haiku_rates(self):
        self.assertEqual(rate_for("claude-haiku-4-5-20251001"), (1.0, 5.0, True))

    def test_dated_id_generalises_across_model_families(self):
        # A dated sonnet id, not haiku: proves the rule is general, not a
        # one-off special case for the id that was discovered first.
        self.assertEqual(rate_for("claude-sonnet-4-6-20260101"), (3.0, 15.0, True))

    def test_opus_4_8_not_mangled_by_date_suffix_strip(self):
        # The trailing "-8" is one digit, not an 8-digit date; it must be
        # matched as-is rather than stripped.
        self.assertEqual(rate_for("claude-opus-4-8"), (5.0, 25.0, True))

    def test_unknown_dated_id_falls_back_to_opus_and_is_flagged(self):
        self.assertEqual(
            rate_for("claude-mystery-9-20260101"), (5.0, 25.0, False)
        )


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

    def test_synthetic_sentinel_with_zero_usage_is_free_and_known(self):
        cost, known = cost_for_usage(
            SYNTHETIC_MODEL,
            {
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
            },
        )
        self.assertAlmostEqual(cost, 0.0)
        self.assertTrue(known)

    def test_synthetic_sentinel_with_real_usage_is_flagged_unknown(self):
        # The safety net: a synthetic row that somehow carries real tokens
        # must not be silently priced at $0 — it should price (and flag)
        # like any other unrecognised model.
        _, known = cost_for_usage(SYNTHETIC_MODEL, {"output_tokens": 100})
        self.assertFalse(known)
