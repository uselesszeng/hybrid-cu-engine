"""engine.interact：动作抽象 + 核验编排（重试 / 接管 / 升级 L2 / 敏感动作）。"""
import unittest

from engine import interact, verify
from tests import helpers


def snap(rel):
    return helpers.load_fixture(rel)


class ScriptedAdapter:
    """observe 返回当前快照；perform 推进到下一张（到末尾后停在最后一张）。"""

    def __init__(self, snapshots, *, perform_ok=True):
        self.snapshots = snapshots
        self.i = 0
        self.perform_ok = perform_ok
        self.perform_calls = []
        self.takeover_requests = []
        self.takeover_handled = True

    def observe(self):
        import copy
        return copy.deepcopy(self.snapshots[self.i])

    def perform(self, action):
        self.perform_calls.append(action)
        self.i = min(self.i + 1, len(self.snapshots) - 1)
        return interact.ActionOutcome(self.perform_ok, None if self.perform_ok else "驱动失败")

    def request_takeover(self, reason, action=None):
        self.takeover_requests.append(reason)
        return interact.TakeoverResult(self.takeover_handled, "test")


class ActionTest(unittest.TestCase):
    def test_to_dict_drops_empty(self):
        a = interact.Action("click", "@e1")
        self.assertEqual(a.to_dict(), {"type": "click", "ref": "@e1", "expect": {}, "sensitive": False})
        t = interact.Action("type", "@e1", "hello").to_dict()
        self.assertEqual(t["text"], "hello")
        self.assertTrue(interact.is_write(interact.Action("type", "@e1", "x")))
        self.assertFalse(interact.is_write(interact.Action("read", "@e1")))


class ExecuteActionTest(unittest.TestCase):
    def test_type_then_click_verified(self):
        env = ScriptedAdapter([snap("web/web_search_before.json"), snap("web/web_search_after_type.json"),
                               snap("web/web_search_after_submit.json")])
        r1 = interact.execute_action(env, interact.Action("type", "@e1", "键盘"))
        self.assertEqual((r1.status, r1.success), ("verified", True))
        r2 = interact.execute_action(env, interact.Action("click", "@e2", expect={"url_contains": "/results"}))
        self.assertEqual((r2.status, r2.success), ("verified", True))
        self.assertEqual(len(env.perform_calls), 2)

    def test_false_success_then_takeover(self):
        env = ScriptedAdapter([snap("web/web_signup_silent_before.json"), snap("web/web_signup_silent_after.json")])
        res = interact.run_actions(env, [interact.Action("click", "@e4")], max_retries=1)
        self.assertTrue(res.takeover)
        self.assertTrue(res.success)                 # 回放里人接管成功 → 该步视为完成
        self.assertEqual(res.steps[0].attempts, 2)   # 首次 + 1 次重试
        self.assertEqual(res.steps[0].status, "false_success")
        self.assertEqual(len(env.perform_calls), 2)
        self.assertEqual(len(env.takeover_requests), 1)
        self.assertIn("核验", env.takeover_requests[0])

    def test_takeover_declined_means_failure(self):
        env = ScriptedAdapter([snap("web/web_signup_silent_before.json"), snap("web/web_signup_silent_after.json")])
        env.takeover_handled = False
        res = interact.run_actions(env, [interact.Action("click", "@e4")], max_retries=0)
        self.assertTrue(res.takeover)
        self.assertFalse(res.success)
        self.assertTrue(res.false_success)

    def test_abort_stops_following_steps(self):
        env = ScriptedAdapter([snap("web/web_signup_silent_before.json"), snap("web/web_signup_silent_after.json"),
                               snap("web/web_search_after_submit.json")])
        res = interact.run_actions(env, [interact.Action("click", "@e4"), interact.Action("click", "@e2")],
                                   max_retries=0, escalate="abort")
        self.assertEqual(len(res.steps), 1)
        self.assertFalse(res.takeover)

    def test_unknown_needs_vision(self):
        env = ScriptedAdapter([snap("web/web_canvas_before.json"), snap("web/web_canvas_after.json")])
        res = interact.run_actions(env, [interact.Action("drag", "@e3", x=300, y=200)], max_retries=2)
        self.assertFalse(res.success)
        self.assertFalse(res.false_success)
        self.assertTrue(res.steps[0].needs_vision)
        self.assertEqual(len(env.perform_calls), 1)   # unknown 不重试
        ok = interact.run_actions(env, [interact.Action("drag", "@e3", x=300, y=200)], allow_unknown=True)
        self.assertTrue(ok.success)

    def test_sensitive_action_never_performed(self):
        env = ScriptedAdapter([snap("web/web_signup_silent_before.json")])
        res = interact.run_actions(env, [interact.Action("click", "@e4", sensitive=True)])
        self.assertEqual(env.perform_calls, [])
        self.assertTrue(res.takeover)
        self.assertTrue(res.success)
        self.assertEqual(res.steps[0].status, "takeover")

    def test_driver_error(self):
        env = ScriptedAdapter([snap("web/web_search_before.json")], perform_ok=False)
        res = interact.run_actions(env, [interact.Action("click", "@e2")])
        self.assertEqual(res.steps[0].status, "error")
        self.assertFalse(res.success)
        self.assertEqual(res.steps[0].error, "驱动失败")

    def test_read_action(self):
        env = ScriptedAdapter([snap("web/web_search_before.json")])
        ok = interact.execute_action(env, interact.Action("read", "@e1"))
        self.assertTrue(ok.success)
        missing = interact.execute_action(env, interact.Action("read", "@e99"))
        self.assertFalse(missing.success)
        self.assertEqual(env.perform_calls, [])

    def test_run_result_to_dict_shape(self):
        env = ScriptedAdapter([snap("web/web_search_before.json"), snap("web/web_search_after_type.json")])
        d = interact.run_actions(env, [interact.Action("type", "@e1", "键盘")]).to_dict()
        self.assertEqual(sorted(d), ["false_success", "steps", "success", "takeover", "takeover_reason"])
        self.assertEqual(sorted(d["steps"][0]), ["action", "attempts", "error", "index", "latency_ms", "needs_vision",
                                                 "reasons", "status", "success", "takeover"])


if __name__ == "__main__":
    unittest.main()
