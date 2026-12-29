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


class SpyAdapter:
    """记录送进来的动作；takeover 一律视为已接管。"""

    def __init__(self, snapshots):
        self.snapshots = snapshots
        self.i = 0
        self.performed: list[str] = []
        self.takeovers: list[str] = []

    def observe(self):
        import copy
        return copy.deepcopy(self.snapshots[self.i])

    def perform(self, action):
        self.performed.append(action.type)
        self.i = min(self.i + 1, len(self.snapshots) - 1)
        return interact.ActionOutcome(True)

    def request_takeover(self, reason, action=None):
        self.takeovers.append(reason)
        return interact.TakeoverResult(True)


class ActionTest(unittest.TestCase):
    def test_to_dict_drops_empty(self):
        a = interact.Action("click", "@e1")
        self.assertEqual(a.to_dict(), {"type": "click", "ref": "@e1", "expect": {}, "sensitive": False})
        t = interact.Action("type", "@e1", "hello").to_dict()
        self.assertEqual(t["text"], "hello")
        self.assertTrue(interact.is_write(interact.Action("type", "@e1", "x")))
        self.assertFalse(interact.is_write(interact.Action("read", "@e1")))
        self.assertFalse(interact.is_write(interact.Action("scroll", "@e1")))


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
        self.assertEqual(res.steps[0].status, "takeover")   # 接管成功后状态改为 takeover
        self.assertTrue(res.steps[0].false_success_detected)
        self.assertTrue(res.false_success)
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
        self.assertEqual([a.type for a in env.perform_calls], [])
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
        self.assertEqual([a.type for a in env.perform_calls], [])

    def test_run_result_to_dict_shape(self):
        env = ScriptedAdapter([snap("web/web_search_before.json"), snap("web/web_search_after_type.json")])
        d = interact.run_actions(env, [interact.Action("type", "@e1", "键盘")]).to_dict()
        self.assertEqual(sorted(d), ["false_success", "steps", "success", "takeover", "takeover_reason"])
        self.assertEqual(sorted(d["steps"][0]), ["action", "attempts", "error", "false_success_detected", "index",
                                                 "latency_ms", "needs_vision", "reasons", "status", "success",
                                                 "takeover"])


class TakeoverActionTest(unittest.TestCase):
    """M1：takeover 动作不得送给驱动。"""

    def test_takeover_action_not_sent_to_driver(self):
        env = SpyAdapter([snap("web/web_search_before.json")])
        r = interact.execute_action(env, interact.Action("takeover", "@e2"))
        self.assertEqual(env.performed, [])
        self.assertEqual(env.takeovers, ["任务要求人工接管"])
        self.assertEqual(r.status, "takeover")
        self.assertTrue(r.success)
        self.assertTrue(r.takeover)

    def test_takeover_action_in_run(self):
        env = SpyAdapter([snap("web/web_search_before.json")])
        res = interact.run_actions(env, [interact.Action("takeover", "@e2"), interact.Action("read", "@e2")])
        self.assertTrue(res.takeover)
        self.assertEqual(res.takeover_reason, "任务要求人工接管")
        self.assertEqual(env.performed, [])          # 接管步不执行；人已处理，后续只读步骤照常
        self.assertEqual(len(res.steps), 2)
        self.assertEqual(res.steps[0].status, "takeover")
        self.assertTrue(res.success)


class ScrollTest(unittest.TestCase):
    """M2：仅滚动不是写操作，不得判假成功、不得触发接管。"""

    def _scrolled_pair(self):
        before = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"ref": "@e0", "role": "web_area", "name": "页", "x": 0, "y": 0, "width": 1280, "height": 800},
            {"ref": "@e1", "role": "list", "name": "信息流", "x": 0, "y": 100, "width": 800, "height": 2000},
            {"ref": "@e2", "role": "link", "name": "条目 1", "x": 0, "y": 100, "width": 200, "height": 24, "parent": "@e1"},
            {"ref": "@e3", "role": "link", "name": "条目 2", "x": 0, "y": 140, "width": 200, "height": 24, "parent": "@e1"},
        ]}
        after = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            dict(n, y=n["y"] - 100) for n in before["nodes"][1:]
        ]}
        after["nodes"].insert(0, before["nodes"][0])
        return before, after

    def test_verify_scroll_is_not_a_write(self):
        before, after = self._scrolled_pair()
        v = verify.verify_write(before, {"type": "scroll", "ref": "@e1"}, after)
        self.assertEqual(v["status"], "unknown")
        self.assertIn("非写操作", v["reasons"][0])

    def test_scroll_does_not_retry_or_takeover(self):
        before, after = self._scrolled_pair()
        env = ScriptedAdapter([before, after])
        res = interact.run_actions(env, [interact.Action("scroll", "@e1", text="down")])
        self.assertTrue(res.success)
        self.assertFalse(res.false_success)
        self.assertFalse(res.takeover)
        self.assertEqual(env.takeover_requests, [])
        self.assertEqual(len(env.perform_calls), 1)
        self.assertEqual(res.steps[0].status, "read")

    def test_hover_is_read_like(self):
        before, _ = self._scrolled_pair()
        env = ScriptedAdapter([before])
        res = interact.run_actions(env, [interact.Action("hover", "@e2", x=10, y=10)])
        self.assertTrue(res.success)
        self.assertEqual([a.type for a in env.perform_calls], ["hover"])
        self.assertEqual(env.takeover_requests, [])


class UnknownHaltTest(unittest.TestCase):
    """M7：某步 unknown 后默认不再执行后续写操作。"""

    def test_unknown_halts_following_writes_by_default(self):
        env = ScriptedAdapter([snap("web/web_canvas_before.json"), snap("web/web_canvas_after.json"),
                               snap("web/web_search_before.json"), snap("web/web_search_after_type.json")])
        res = interact.run_actions(env, [interact.Action("drag", "@e3", x=300, y=200),
                                         interact.Action("type", "@e1", "键盘")])
        self.assertEqual(len(res.steps), 1)
        self.assertEqual([a.type for a in env.perform_calls], ["drag"])
        self.assertFalse(res.success)

    def test_on_unknown_continue(self):
        env = ScriptedAdapter([snap("web/web_canvas_before.json"), snap("web/web_canvas_after.json"),
                               snap("web/web_alert_after.json")])
        res = interact.run_actions(env, [interact.Action("drag", "@e3", x=300, y=200),
                                         interact.Action("click", "@e2")], on_unknown="continue")
        self.assertEqual(len(res.steps), 2)
        self.assertEqual([a.type for a in env.perform_calls], ["drag", "click"])
        self.assertFalse(res.success)                 # 第一步仍是 unknown
        self.assertEqual(res.steps[0].status, "unknown")
        self.assertEqual(res.steps[1].status, "verified")   # 第二步观察到了对话框变化

    def test_unknown_halts_even_read_steps(self):
        env = ScriptedAdapter([snap("web/web_canvas_before.json"), snap("web/web_canvas_after.json")])
        res = interact.run_actions(env, [interact.Action("drag", "@e3", x=300, y=200),
                                         interact.Action("read", "@e2"), interact.Action("takeover", "@e2")])
        self.assertEqual(len(res.steps), 1)
        self.assertFalse(res.takeover)

    def test_on_unknown_rejects_unknown_value(self):
        env = ScriptedAdapter([snap("web/web_canvas_before.json")])
        with self.assertRaises(ValueError):
            interact.run_actions(env, [interact.Action("click", "@e2")], on_unknown="ignore")


if __name__ == "__main__":
    unittest.main()
