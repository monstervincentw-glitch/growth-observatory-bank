import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "performance"))
from three_report_continue import gate
from three_report_kernel import strict_excess, select_extra


class ThreeReportContinuationTests(unittest.TestCase):
    def test_declining_three_reports_block_and_recovery_allows_entry(self):
        history = {"2026-03-31": [.4, .2], "2026-06-30": [.35, .19]}
        self.assertFalse(gate(history, {"latest_period": "2026-09-30", "revenue_growth": .3, "operating_margin": .18}))
        self.assertTrue(gate(history, {"latest_period": "2026-09-30", "revenue_growth": .36, "operating_margin": .18}))

    def test_missing_quarter_cannot_be_used(self):
        history = {"2025-12-31": [.4, .2], "2026-06-30": [.35, .19]}
        self.assertFalse(gate(history, {"latest_period": "2026-09-30", "revenue_growth": .36, "operating_margin": .18}))

    def test_extras_require_cash_strictly_above_ten_percent(self):
        self.assertFalse(strict_excess(10., 100.))
        self.assertTrue(strict_excess(10.01, 100.))

    def test_existing_extra_is_included_in_highest_held_score(self):
        positions = {str(i): {"position_type": "core"} for i in range(10)}
        positions["extra"] = {"position_type": "extra"}
        rows = {str(i): {"fundamental_value_score": 50.} for i in range(10)}
        rows["extra"] = {"fundamental_value_score": 90.}
        candidate = {"symbol": "new", "fundamental_value_score": 80., "fundamental_release_key": "q3"}
        selected, threshold = select_extra(positions, rows, [candidate], {})
        self.assertIsNone(selected)
        self.assertEqual(threshold, 90.)


if __name__ == "__main__":
    unittest.main()
