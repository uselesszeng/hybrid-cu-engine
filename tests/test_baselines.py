"""两条基线的回放模式：输出格式、确定性、与 fixtures 真值一致。"""
import json
import unittest

from baselines import ReplayEnv, load_tasks, run_all, task_ids_with_fixtures
from baselines.baseline_a_pure_vision import PureVisionRunner
from baselines.baseline_b_pure_cdp import PureCDPRunner, find_node_by_name
from engine.interact import Action
from eval import judge
from tests import helpers

RESULT_KEYS = ["task_id", "platform", "success", "false_success", "steps", "latency_ms", "tokens",
               "takeover", "critical_writes", "critical_false_success", "risk_flags"]


class BaselinesTest(unittest.TestCase):
    def test_fixture_backed_tasks(self):
        ids = task_ids_with_fixtures()
        self.assertEqual(len(ids), 10)
        self.assertIn("W06", ids)
        self.assertTrue(set(ids) <= set(load_tasks()))

    def test_result_format(self):
        for runner in (PureVisionRunner(), PureCDPRunner()):
            res = run_all(runner)
            self.assertEqual(res["schema"], "hce.results.v1")
            self.assertEqual(res["run"]["engine"], runner.name)
            self.assertEqual(res["run"]["mode"], "replay")
            self.assertEqual(len(res["results"]), 10)
            for r in res["results"]:
                for k in RESULT_KEYS:
                    self.assertIn(k, r, f"{runner.name} {r.get('task_id')} 缺 {k}")
                self.assertIsInstance(r["success"], bool)
                self.assertIsInstance(r["false_success"], bool)
                self.assertGreater(r["tokens"], 0)
                self.assertGreaterEqual(r["latency_ms"], 0)
                self.assertFalse(r["takeover"])

    def test_deterministic_and_matches_committed_samples(self):
        for runner, fn in ((PureVisionRunner(), "baseline_a_replay.json"),
                           (PureCDPRunner(), "baseline_b_replay.json")):
            a = json.dumps(run_all(runner), ensure_ascii=False, sort_keys=True)
            b = json.dumps(run_all(runner), ensure_ascii=False, sort_keys=True)
            self.assertEqual(a, b)
            committed = json.dumps(helpers.load_json("eval", "samples", fn), ensure_ascii=False, sort_keys=True)
            self.assertEqual(a, committed, f"{runner.name} 回放结果与 eval/samples/{fn} 不一致，请重新生成样例")

    def test_vision_handles_canvas_but_cdp_cannot(self):
        a = {r["task_id"]: r for r in run_all(PureVisionRunner())["results"]}
        b = {r["task_id"]: r for r in run_all(PureCDPRunner())["results"]}
        self.assertTrue(a["W06"]["success"])
        self.assertFalse(b["W06"]["success"])
        self.assertIn("找不到", b["W06"]["errors"][0])

    def test_both_miss_silent_failure(self):
        for runner in (PureVisionRunner(), PureCDPRunner()):
            r = {x["task_id"]: x for x in run_all(runner)["results"]}["W02"]
            self.assertFalse(r["success"])
            self.assertTrue(r["false_success"])
            self.assertEqual(r["critical_false_success"], 1)
            self.assertTrue(r["claimed_ok"])

    def test_vision_sees_native_dialog_cdp_does_not(self):
        a = {r["task_id"]: r for r in run_all(PureVisionRunner())["results"]}["W12"]
        b = {r["task_id"]: r for r in run_all(PureCDPRunner())["results"]}["W12"]
        self.assertTrue(a["success"])
        self.assertFalse(b["success"])
        self.assertFalse(b["false_success"])

    def test_rename_task_fails_honestly_when_edit_box_never_appears(self):
        for runner in (PureVisionRunner(), PureCDPRunner()):
            r = {x["task_id"]: x for x in run_all(runner)["results"]}["D03"]
            self.assertFalse(r["success"])
            self.assertFalse(r["false_success"])
            self.assertFalse(r["claimed_ok"])

    def test_token_cost_ordering(self):
        a = run_all(PureVisionRunner())["results"]
        b = run_all(PureCDPRunner())["results"]
        self.assertGreater(sum(r["tokens"] for r in a), sum(r["tokens"] for r in b) * 2)
        self.assertGreater(sum(r["latency_ms"] for r in a), sum(r["latency_ms"] for r in b))

    def test_scores(self):
        for runner in (PureVisionRunner(), PureCDPRunner()):
            s = judge.judge_results(run_all(runner))["summary"]
            self.assertEqual(s["takeover_accuracy"], 1.0)   # 回放任务都不需接管，基线也从不接管
            self.assertEqual(s["critical_false_success"], 1)
            self.assertFalse(s["meets_target"])


class ReplayEnvTest(unittest.TestCase):
    def test_ground_prefers_most_specific_match(self):
        env = ReplayEnv.for_task("W04")
        self.assertEqual(env.ground("用户 1001 行的「编辑」按钮"), (892, 180))
        self.assertEqual(env.ground("「API 参考」链接"), None)
        env = ReplayEnv.for_task("W06")
        self.assertEqual(env.ground("卡片「写周报」"), (380, 240))

    def test_truth_tracking(self):
        env = ReplayEnv.for_task("W02")
        self.assertFalse(env.truth_success)
        env.perform(Action("click", "@e4"))
        self.assertFalse(env.truth_success)
        self.assertTrue(env.has_silent_failure)
        env2 = ReplayEnv.for_task("W12")
        env2.perform(Action("click", "@e2"))
        self.assertFalse(env2.truth_success)
        env2.perform(Action("press", key="Enter"))
        self.assertTrue(env2.truth_success)

    def test_observe_returns_copy(self):
        env = ReplayEnv.for_task("D01")
        s = env.observe()
        s["nodes"].clear()
        self.assertTrue(env.observe()["nodes"])

    def test_exhausted_script(self):
        env = ReplayEnv.for_task("D04")
        env.perform(Action("click", "@e4"))
        self.assertFalse(env.perform(Action("click", "@e4")).ok)

    def test_find_node_by_name(self):
        nodes = [{"ref": "@e0", "name": "搜索关键词"}, {"ref": "@e1", "name": "搜索"}]
        self.assertEqual(find_node_by_name(nodes, "搜索")["ref"], "@e1")
        self.assertEqual(find_node_by_name(nodes, "「搜索」")["ref"], "@e1")
        self.assertIsNone(find_node_by_name(nodes, "不存在"))


if __name__ == "__main__":
    unittest.main()
