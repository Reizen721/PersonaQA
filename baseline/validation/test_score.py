"""仅为单元测试临时构造的演示数据，不代表任何系统的真实结果。"""
import csv
import tempfile
import unittest
from pathlib import Path

import score


class ScoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.folder = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        self.cases, self.trials, self.ux = [], [], []
        for i in range(2):
            for truth in ("bug", "clean"):
                cid = f"C{i}{truth}"
                self.cases.append([f"app{i}", "issue", cid, truth, truth, "task", 10, 20, 5, "ref"])
                for method in score.METHODS:
                    for a in range(1, 4):
                        hit = truth == "bug" and (i == 0 or method == "multi")
                        self.trials.append([cid, method, a, "alert" if hit else "pass", int(hit),
                                            4, 9, 0.1, 1.5, f"{cid}/{method}/{a}"])
            self.ux.append(["app", f"T{i}", "missed", 0, 0, 0, 8, 3, "ref"])
        self.ux.extend([
            ["app", "T0", "seen", 1, 0, 1, 6, 2, "ref"],
            ["app", "T0", "small", 1, 0, 0, 2, 2, "ref"],
            ["app", "T1", "rare", 1, 1, 0, 10, 1, "ref"],
        ])

    def save(self):
        for name, table in zip(score.SCHEMA, [self.cases, self.trials, self.ux]):
            with (self.folder / name).open("w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(score.SCHEMA[name].split(","))
                writer.writerows(table)

    def test_paired(self):
        self.save()
        units = score.qa_table(self.folder)
        self.assertEqual(len(units), 2)
        result = score.compare(units, score.qa_metric, 200, 123)
        self.assertEqual(result["cluster"], "app")
        self.assertEqual(result["scores"]["multi"]["human_minutes"], 9)
        self.assertAlmostEqual(result["scores"]["multi"]["usd"], .6)
        delta = result["differences"]["multi_minus_single"]["pair_success"]
        self.assertEqual(delta["delta"], .5)
        self.assertEqual(delta["ci95"], [0, 1])
        self.assertEqual(result, score.compare(list(reversed(units)), score.qa_metric, 200, 123))

    def test_unknown_and_execution_failure(self):
        self.trials[0][3:5] = ["unknown", 0]
        self.trials[9][3] = "error"
        self.save()
        unit = score.qa_table(self.folder)[0]["multi"]
        self.assertFalse(unit["stable_hit"])
        self.assertFalse(unit["clean_all"])
        self.assertFalse(unit["healthy_any_alert"])
        self.assertTrue(unit["unknown_any"])
        self.assertTrue(unit["error_any"])

    def test_stable_and_false_positive(self):
        self.trials[2][4] = 0
        self.trials[9][3] = "alert"
        self.save()
        unit = score.qa_table(self.folder)[0]["multi"]
        self.assertTrue(unit["stable_hit"])
        self.assertTrue(unit["off_target_any"])
        self.assertTrue(unit["healthy_any_alert"])
        self.assertFalse(unit["pair_success"])

    def test_missing_and_duplicate_attempts_rejected(self):
        self.trials.pop()
        self.save()
        with self.assertRaises(ValueError):
            score.qa_table(self.folder)
        self.trials.append(self.trials[-1])
        self.save()
        with self.assertRaises(ValueError):
            score.qa_table(self.folder)

    def test_illegal_labels_and_limits(self):
        for field, wrong in [(4, 1), (5, 11), (6, "NaN"), (7, -1), (8, "inf")]:
            prev = self.trials[9][field]
            self.trials[9][field] = wrong
            self.save()
            with self.assertRaises(ValueError):
                score.qa_table(self.folder)
            self.trials[9][field] = prev

    def test_ux(self):
        self.save()
        data = score.ux_table(self.folder, 6, 2)
        result = score.compare(data, score.ux_metric, 100, 1)
        self.assertEqual(result["cluster"], "task")
        self.assertEqual(result["n_clusters"], 2)
        self.assertEqual(result["human_confirmed"], 3)
        metrics = result["scores"]["multi"]
        self.assertEqual(metrics["precision_qualified"], .5)
        self.assertEqual(metrics["confirmed_share_all"], 1 / 3)
        self.assertEqual(metrics["recall_observed"], 1 / 3)
        self.assertEqual(metrics["eligible_share"], 2 / 3)
        self.assertIsNone(score.ux_metric(data[:2], "multi")["precision_qualified"])

    def test_ux_bad_counts_and_duplicate(self):
        self.ux[-1][-2] = 11
        self.save()
        with self.assertRaises(ValueError):
            score.ux_table(self.folder, 6, 2)
        self.ux[-1][-2] = 1
        self.ux.append(self.ux[-1])
        self.save()
        with self.assertRaises(ValueError):
            score.ux_table(self.folder, 6, 2)


if __name__ == "__main__":
    unittest.main()
