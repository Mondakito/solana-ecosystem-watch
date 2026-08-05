import json
import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).parents[1]))
import report


class ReportTests(unittest.TestCase):
    def test_demo_snapshot_is_read_only_and_renderable(self):
        snapshot = report.collect_snapshot(fetch=report.demo_fetch)
        self.assertEqual(snapshot["metrics"]["health"], "ok")
        self.assertEqual(snapshot["metrics"]["epoch_progress_pct"], 50.0)
        self.assertEqual(snapshot["metrics"]["delinquent_vote_accounts"], 1)
        self.assertIn("Solana Ecosystem Watch", report.render_markdown(snapshot))
        self.assertIn("Raw report JSON", report.render_html(snapshot))

    def test_regression_and_delinquent_jump_are_explained(self):
        previous = {"metrics": {"absolute_slot": 100, "block_height": 80, "delinquent_vote_accounts": 4}}
        current = {"health": "ok", "absolute_slot": 90, "block_height": 79, "delinquent_vote_accounts": 10, "current_vote_accounts": 20}
        codes = {item["code"] for item in report.detect_anomalies(current, previous)}
        self.assertEqual(codes, {"absolute_slot_regressed", "block_height_regressed", "delinquent_accounts_jump"})

    def test_cli_demo_writes_three_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            self.assertEqual(report.main(["--demo", "--out-dir", str(out)]), 0)
            self.assertEqual({p.name for p in out.iterdir()}, {"report.json", "report.md", "dashboard.html"})
            self.assertEqual(json.loads((out / "report.json").read_text())["metrics"]["epoch"], 777)


if __name__ == "__main__":
    unittest.main()
