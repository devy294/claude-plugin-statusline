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
