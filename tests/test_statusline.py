import os
import unittest
from unittest import mock

from statusline import GREEN, RED, YELLOW, human_tokens, paint, pct_code, short_path, render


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
