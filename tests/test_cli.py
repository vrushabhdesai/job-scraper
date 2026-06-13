"""Tests for the CLI mode resolution: which flags scrape, which serve."""
import argparse
import unittest

from job_scraper.__main__ import _resolve_modes


def _args(command=None, silent_scrape=False, dashboard=False, open=False):
    return argparse.Namespace(
        command=command, silent_scrape=silent_scrape,
        dashboard=dashboard, open=open,
    )


class ResolveModesTests(unittest.TestCase):
    def test_default_is_scrape_only(self):
        self.assertEqual(_resolve_modes(_args()), (True, False))

    def test_silent_scrape_is_scrape_only(self):
        self.assertEqual(_resolve_modes(_args(silent_scrape=True)), (True, False))

    def test_dashboard_is_dashboard_only(self):
        self.assertEqual(_resolve_modes(_args(dashboard=True)), (False, True))

    def test_serve_command_is_dashboard_only(self):
        self.assertEqual(_resolve_modes(_args(command="serve")), (False, True))

    def test_silent_scrape_plus_dashboard_does_both(self):
        self.assertEqual(
            _resolve_modes(_args(silent_scrape=True, dashboard=True)), (True, True)
        )

    def test_open_is_scrape_plus_dashboard(self):
        self.assertEqual(_resolve_modes(_args(open=True)), (True, True))


if __name__ == "__main__":
    unittest.main()
