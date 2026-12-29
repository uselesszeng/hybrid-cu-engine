"""eval.judge：样例分数、确定性、CLI、兜底口径。"""
import contextlib
import io
import json
import os
import tempfile
import unittest

from eval import judge
from tests import helpers


class JudgeSampleTest(unittest.TestCase):
    def setUp(self):
        self.expected = helpers.load_json("eval", "samples", "expected_scores.json")["expected"]
        self.sample = helpers.load_json("eval", "samples", "results_sample.json")

    def test_sample_scores(self):
        s = judge.judge_results(self.sample)["summary"]
        self.assertEqual(s, self.expected["sample"])
        self.assertEqual(s["pass_rate"], 0.75)
        self.assertEqual(s["critical_false_success_rate"], 0.1111)
        self.assertEqual(s["takeover_accuracy"], 0.875)
        self.assertEqual(s["takeover_recall"], 0.6667)
        self.assertFalse(s["meets_target"])

    def test_sample_without_task_set(self):
        s = judge.judge_results(self.sample, tasks={})["summary"]
        self.assertEqual(s, self.expected["sample_without_tasks"])
        self.assertIsNone(s["takeover_accuracy"])
        self.assertEqual(s["takeover_evaluated"], 0)
        self.assertEqual(s["pass_rate"], 0.75)

    def test_baseline_replay_files(self):
        for name, fn in (("baseline-a-pure-vision", "baseline_a_replay.json"),
                         ("baseline-b-pure-cdp", "baseline_b_replay.json")):
            s = judge.judge_results(helpers.load_json("eval", "samples", fn))["summary"]
            self.assertEqual(s, self.expected[name])
            self.assertFalse(s["meets_target"])
            self.assertEqual(s["n_tasks"], 10)

    def test_per_task_rows(self):
        score = judge.judge_results(self.sample)
        rows = {r["task_id"]: r for r in score["per_task"]}
        self.assertEqual(rows["D06"]["takeover_correct"], False)
        self.assertEqual(rows["W15"]["takeover_correct"], True)
        self.assertFalse(rows["D01"]["budget_ok"])
        self.assertEqual(rows["W12"]["critical_writes"], 2)   # 省略字段时按步数兜底
        self.assertEqual(rows["W12"]["critical_false_success"], 0)

    def test_critical_fallback_counts_false_success(self):
        results = {"results": [{"task_id": "X", "platform": "web", "success": False, "false_success": True, "steps": 3}]}
        s = judge.judge_results(results, tasks={})["summary"]
        self.assertEqual((s["critical_writes"], s["critical_false_success"]), (3, 1))
        self.assertEqual(s["false_success_rate"], 1.0)

    def test_meets_target(self):
        results = {"results": [{"task_id": f"T{i}", "platform": "web", "success": True, "false_success": False,
                                "steps": 1, "tokens": 100, "takeover": False} for i in range(10)]}
        s = judge.judge_results(results, tasks={})["summary"]
        self.assertTrue(s["meets_target"])
        self.assertEqual(s["pass_rate"], 1.0)

    def test_empty_results(self):
        s = judge.judge_results({"results": []})["summary"]
        self.assertEqual(s["n_tasks"], 0)
        self.assertIsNone(s["pass_rate"])
        self.assertFalse(s["meets_target"])

    def test_deterministic(self):
        a = json.dumps(judge.judge_results(self.sample), sort_keys=True)
        b = json.dumps(judge.judge_results(json.loads(json.dumps(self.sample))), sort_keys=True)
        self.assertEqual(a, b)

    def test_cli_writes_score_file(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "results.json")
            out = os.path.join(d, "score.json")
            with open(src, "w", encoding="utf-8") as f:
                json.dump(self.sample, f)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = judge.main([src, "--out", out, "--tasks", helpers.TASKS_JSON])
            self.assertEqual(rc, 0)
            self.assertIn("通过率 0.75", buf.getvalue())
            with open(out, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["summary"], self.expected["sample"])
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(judge.main([]), 2)


    def test_cli_rejects_bad_inputs_clearly(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "results.json")
            with open(src, "w", encoding="utf-8") as f:
                json.dump({"results": [{"platform": "web"}]}, f)      # 缺 task_id
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = judge.main([src, "--tasks", os.path.join(d, "missing.json")])
            self.assertEqual(rc, 2)
            self.assertIn("任务集文件不存在", buf.getvalue())
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(buf):
                rc = judge.main([src])
            self.assertEqual(rc, 2)
            self.assertIn("缺少 task_id", buf.getvalue())
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(buf):
                self.assertEqual(judge.main([os.path.join(d, "nope.json")]), 2)
            self.assertIn("运行结果文件不存在", buf.getvalue())
            bad = os.path.join(d, "bad.json")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("{not json")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(buf):
                self.assertEqual(judge.main([bad]), 2)

    def test_judge_results_rejects_wrong_shape(self):
        with self.assertRaises(ValueError):
            judge.judge_results({"nope": 1})
        with self.assertRaises(ValueError):
            judge.judge_results({"results": [{"success": True}]})
        bad_tasks = os.path.join(tempfile.gettempdir(), "hce_bad_tasks.json")
        with open(bad_tasks, "w", encoding="utf-8") as f:
            json.dump({"foo": []}, f)
        with self.assertRaises(ValueError):
            judge.load_tasks(bad_tasks)


if __name__ == "__main__":
    unittest.main()
