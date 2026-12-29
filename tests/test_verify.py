"""engine.verify：fixtures 配对的期望结论 + 各类边角情形。"""
import copy
import unittest

from engine import verify
from tests import helpers


def pair(pid):
    return next(p for p in helpers.fixture_pairs() if p["id"] == pid)


def run_pair(p, action_override=None):
    before, after = helpers.load_fixture(p["before"]), helpers.load_fixture(p["after"])
    action = dict(p["action"])
    if action_override:
        action.update(action_override)
    return verify.verify_write(before, action, after)


class FixturePairsTest(unittest.TestCase):
    def test_all_pairs_match_expected_verdict(self):
        pairs = helpers.fixture_pairs()
        self.assertGreaterEqual(len(pairs), 6)
        for p in pairs:
            with self.subTest(pair=p["id"]):
                v = run_pair(p)
                self.assertEqual(v["status"], p["expect_verdict"], v["reasons"])
                self.assertTrue(v["reasons"])

    def test_pair_kinds_cover_three_states(self):
        kinds = {p["expect_verdict"] for p in helpers.fixture_pairs()}
        self.assertEqual(kinds, {"verified", "false_success", "unknown"})

    def test_fixture_platform_split(self):
        platforms = [p["platform"] for p in helpers.fixture_pairs()]
        self.assertGreaterEqual(platforms.count("web"), 3)
        self.assertGreaterEqual(platforms.count("desktop"), 3)


class VerifyWebTest(unittest.TestCase):
    def test_type_verified(self):
        v = run_pair(pair("web_search_type"))
        self.assertEqual(v["status"], "verified")
        self.assertIn("值已包含输入文本", v["reasons"][0])

    def test_click_verified_by_url_change(self):
        v = run_pair(pair("web_search_submit"))
        self.assertEqual(v["status"], "verified")
        self.assertTrue(any("url 变化" in r for r in v["reasons"]))

    def test_silent_submit_is_false_success(self):
        v = run_pair(pair("web_signup_silent"))
        self.assertEqual(v["status"], "false_success")
        self.assertIn("无任何可观测变化", v["reasons"][0])

    def test_focus_only_change_is_not_evidence(self):
        p = pair("web_signup_silent")
        before, after = helpers.load_fixture(p["before"]), helpers.load_fixture(p["after"])
        self.assertEqual(verify.diff_fingerprints(verify.fingerprint(before), verify.fingerprint(after)), [])

    def test_canvas_is_unknown_not_false_success(self):
        v = run_pair(pair("web_canvas_drag"))
        self.assertEqual(v["status"], "unknown")
        self.assertIn("L2", v["reasons"][0])

    def test_explicit_expectation_overrides(self):
        v = run_pair(pair("web_search_submit"), {"expect": {"url_contains": "/nope"}})
        self.assertEqual(v["status"], "false_success")
        self.assertTrue(v["checks"][0]["check"] == "url_contains")
        v2 = run_pair(pair("web_search_submit"), {"expect": {"url_contains": "/results", "tab_count": 1}})
        self.assertEqual(v2["status"], "verified")
        self.assertTrue(all(c["ok"] for c in v2["checks"]))

    def test_explicit_expectation_on_canvas_fail_is_false_success(self):
        v = run_pair(pair("web_canvas_drag"), {"expect": {"value": "moved"}})
        self.assertEqual(v["status"], "false_success")

    def test_native_dialog_is_observable(self):
        v = run_pair(pair("web_delete_alert"))
        self.assertEqual(v["status"], "verified")
        self.assertTrue(any("dialog" in r for r in v["reasons"]))

    def test_press_with_expect_dialog_cleared(self):
        v = run_pair(pair("web_alert_accept"))
        self.assertEqual(v["status"], "verified")

    def test_multi_tab_verified(self):
        v = run_pair(pair("web_docs_link"))
        self.assertEqual(v["status"], "verified")
        self.assertTrue(any("标签页数" in r for r in v["reasons"]))

    def test_unknown_cases(self):
        p = pair("web_search_type")
        before = helpers.load_fixture(p["before"])
        self.assertEqual(verify.verify_write(before, {"type": "type", "ref": "@e1", "text": "x"}, {"nodes": []})["status"], "unknown")
        self.assertEqual(verify.verify_write(before, {"type": "click", "ref": "@e99"}, before)["status"], "unknown")
        desktop = helpers.load_fixture("desktop/desktop_notepad_before.json")
        self.assertEqual(verify.verify_write(before, {"type": "click", "ref": "@e2"}, desktop)["status"], "unknown")
        self.assertEqual(verify.verify_write(before, {"type": "read", "ref": "@e2"}, before)["status"], "unknown")

    def test_type_target_vanished_is_unknown(self):
        p = pair("web_search_type")
        before = helpers.load_fixture(p["before"])
        after = helpers.load_fixture("web/web_search_after_submit.json")   # 搜索按钮页里 @e1 仍是输入框，这里改成删除
        after = copy.deepcopy(after)
        after["nodes"] = [n for n in after["nodes"] if n["ref"] != "@e1"]
        v = verify.verify_write(before, {"type": "type", "ref": "@e1", "text": "键盘"}, after)
        self.assertEqual(v["status"], "unknown")

    def test_type_value_unchanged_is_false_success(self):
        p = pair("web_search_type")
        before = helpers.load_fixture(p["before"])
        v = verify.verify_write(before, {"type": "type", "ref": "@e1", "text": "键盘"}, before)
        self.assertEqual(v["status"], "false_success")

    def test_matches_by_role_name_when_ref_changed(self):
        p = pair("web_search_type")
        before, after = helpers.load_fixture(p["before"]), helpers.load_fixture(p["after"])
        after = copy.deepcopy(after)
        for n in after["nodes"]:
            if n["ref"] == "@e1":
                n["ref"] = "@e77"
        v = verify.verify_write(before, {"type": "type", "ref": "@e1", "text": "键盘"}, after)
        self.assertEqual(v["status"], "verified")

    def test_select(self):
        before = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"ref": "@e0", "role": "combobox", "name": "省份", "value": "", "x": 0, "y": 0, "width": 10, "height": 10}]}
        ok = copy.deepcopy(before)
        ok["nodes"][0]["value"] = "浙江省"
        self.assertEqual(verify.verify_write(before, {"type": "select", "ref": "@e0", "option": "浙江省"}, ok)["status"], "verified")
        bad = copy.deepcopy(before)
        bad["nodes"][0]["value"] = "江苏省"
        v = verify.verify_write(before, {"type": "select", "ref": "@e0", "option": "浙江省"}, bad)
        self.assertEqual(v["status"], "false_success")

    def test_coordinate_only_change_is_not_evidence(self):
        before = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"ref": "@e0", "role": "button", "name": "b", "x": 0, "y": 0, "width": 10, "height": 10}]}
        after = copy.deepcopy(before)
        after["nodes"][0].update(x=5, y=5)
        self.assertEqual(verify.verify_write(before, {"type": "click", "ref": "@e0"}, after)["status"], "false_success")


class VerifyDesktopTest(unittest.TestCase):
    def test_toggle_switch_verified(self):
        v = run_pair(pair("desktop_settings_toggle"))
        self.assertEqual(v["status"], "verified")
        self.assertIn("状态切换为 checked", v["reasons"][0])

    def test_toggle_unchanged_is_false_success(self):
        p = pair("desktop_settings_toggle")
        before = helpers.load_fixture(p["before"])
        v = verify.verify_write(before, {"type": "click", "ref": "@e4"}, before)
        self.assertEqual(v["status"], "false_success")

    def test_edit_value_verified(self):
        v = run_pair(pair("desktop_notepad_type"))
        self.assertEqual(v["status"], "verified")

    def test_menu_opens_new_window(self):
        v = run_pair(pair("desktop_file_menu"))
        self.assertEqual(v["status"], "verified")
        self.assertTrue(any("新增元素" in r for r in v["reasons"]))

    def test_save_as_with_title_expectation(self):
        v = run_pair(pair("desktop_save_as"))
        self.assertEqual(v["status"], "verified")
        self.assertEqual([c["check"] for c in v["checks"]], ["title_contains"])

    def test_rename_silent_is_false_success(self):
        self.assertEqual(run_pair(pair("desktop_rename_silent"))["status"], "false_success")

    def test_new_window_expectation(self):
        p = pair("desktop_file_menu")
        v = run_pair(p, {"expect": {"new_window": False}})
        self.assertEqual(v["status"], "false_success")

    def test_deterministic(self):
        p = pair("desktop_settings_toggle")
        self.assertEqual(run_pair(p), run_pair(p))


class AutoRefDriftTest(unittest.TestCase):
    """H1：自动编号快照里无关插入不应让无效点击变 verified。"""

    BEFORE = {"platform": "web", "source": "cdp", "url": "https://sandbox.local/search", "title": "搜索",
              "nodes": [
                  {"role": "web_area", "name": "搜索", "x": 0, "y": 0, "width": 1280, "height": 800},
                  {"role": "textbox", "tag": "input", "name": "搜索关键词", "value": "", "x": 40, "y": 40, "width": 320, "height": 32},
                  {"role": "button", "tag": "button", "name": "搜索", "x": 370, "y": 40, "width": 80, "height": 32},
                  {"role": "text", "tag": "p", "name": "提示", "x": 40, "y": 80, "width": 100, "height": 20},
              ]}

    def _after_with(self, extra, index):
        after = {"platform": "web", "source": "cdp", "url": "https://sandbox.local/search", "title": "搜索",
                 "nodes": [dict(n) for n in self.BEFORE["nodes"]]}
        after["nodes"].insert(index, extra)
        return after

    def test_auto_refs_resist_unrelated_insertion(self):
        after = self._after_with({"tag": "div", "name": "", "visible": False, "x": 0, "y": 0, "width": 0, "height": 0}, 1)
        v = verify.verify_write(self.BEFORE, {"type": "click", "ref": "@e2"}, after)
        self.assertNotEqual(v["status"], "verified")
        self.assertEqual(v["status"], "false_success")
        # 隐藏节点被裁掉后才编号，前后 ref 一致
        self.assertEqual(verify._compact.refs_of(verify._compact.compact(self.BEFORE)),
                         verify._compact.refs_of(verify._compact.compact(after)))

    def test_auto_refs_hidden_nodes_do_not_consume_numbers(self):
        snap = {"platform": "web", "source": "cdp", "nodes": [
            {"tag": "div", "visible": False, "width": 0, "height": 0},
            {"tag": "button", "name": "A", "x": 0, "y": 0, "width": 10, "height": 10},
            {"tag": "div", "visible": False, "width": 0, "height": 0},
            {"tag": "button", "name": "B", "x": 0, "y": 20, "width": 10, "height": 10},
        ]}
        self.assertEqual([e["ref"] for e in verify._compact.compact(snap)["elements"]], ["@e0", "@e1"])

    def test_auto_refs_visible_insertion_at_top_is_not_verified(self):
        after = self._after_with({"tag": "div", "role": "banner", "name": "横幅", "x": 0, "y": 0, "width": 1280, "height": 30}, 1)
        v = verify.verify_write(self.BEFORE, {"type": "click", "ref": "@e2"}, after)
        self.assertIn(v["status"], ("unknown", "false_success"))
        self.assertEqual(v["status"], "unknown")
        self.assertIn("插入 / 删除", v["reasons"][0])

    def test_middle_visible_insertion_is_not_verified(self):
        """H-1 探针：6 个可见元素，在第 4 位插入可见按钮，其余不变 → 不得 verified。"""
        nodes = [
            {"role": "web_area", "name": "页", "x": 0, "y": 0, "width": 1280, "height": 800},
            {"role": "heading", "name": "标题", "x": 0, "y": 10, "width": 300, "height": 30},
            {"role": "textbox", "name": "输入", "x": 0, "y": 50, "width": 200, "height": 30},
            {"role": "button", "name": "提交", "x": 0, "y": 90, "width": 80, "height": 30},
            {"role": "text", "name": "说明", "x": 0, "y": 130, "width": 300, "height": 20},
            {"role": "link", "name": "帮助", "x": 0, "y": 160, "width": 60, "height": 20},
        ]
        before = {"platform": "web", "source": "cdp", "url": "u", "title": "t", "nodes": nodes}
        after = {"platform": "web", "source": "cdp", "url": "u", "title": "t", "nodes": nodes[:3] + [
            {"role": "button", "name": "新按钮", "x": 0, "y": 90, "width": 80, "height": 30}] + nodes[3:]}
        v = verify.verify_write(before, {"type": "click", "ref": "@e1"}, after)
        self.assertIn(v["status"], ("unknown", "false_success"))
        self.assertEqual(v["status"], "unknown")

    def test_tiny_snapshot_top_insertion_is_not_verified(self):
        """H-1 探针：仅 2 个可见元素 + 顶部插入 → 不得 verified。"""
        before = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"role": "web_area", "name": "页", "x": 0, "y": 0, "width": 1280, "height": 800},
            {"role": "button", "name": "提交", "x": 0, "y": 90, "width": 80, "height": 30}]}
        after = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"role": "web_area", "name": "页", "x": 0, "y": 0, "width": 1280, "height": 800},
            {"role": "status", "name": "已保存", "x": 0, "y": 0, "width": 200, "height": 20},
            {"role": "button", "name": "提交", "x": 0, "y": 90, "width": 80, "height": 30}]}
        v = verify.verify_write(before, {"type": "click", "ref": "@e1"}, after)
        self.assertIn(v["status"], ("unknown", "false_success"))
        self.assertEqual(v["status"], "unknown")

    def test_alignment_design(self):
        after = self._after_with({"tag": "div", "role": "status", "name": "已保存", "x": 0, "y": 0, "width": 200, "height": 20}, 1)
        al = verify.align_auto(verify._compact.compact(self.BEFORE), verify._compact.compact(after))
        self.assertEqual(len(al.pairs), 4)          # 4 个原有元素全部对齐，不受插入影响
        self.assertEqual((al.inserted, al.removed), (1, 0))
        self.assertEqual(al.changes, [])

    def test_explicit_ref_mode_unchanged(self):
        # 显式 ref：按 ref 对齐，全部元素改名 → verified（真实页面重绘）；自动编号：同位置同角色同矩形也视为改名 → verified
        before = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"ref": "@e0", "role": "web_area", "name": "A", "x": 0, "y": 0, "width": 10, "height": 10},
            {"ref": "@e1", "role": "textbox", "name": "x", "x": 0, "y": 0, "width": 10, "height": 10},
            {"ref": "@e2", "role": "button", "name": "b", "x": 0, "y": 0, "width": 10, "height": 10},
            {"ref": "@e3", "role": "text", "name": "t", "x": 0, "y": 0, "width": 10, "height": 10}]}
        after = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"ref": "@e0", "role": "web_area", "name": "B", "x": 0, "y": 0, "width": 10, "height": 10},
            {"ref": "@e1", "role": "link", "name": "y", "x": 0, "y": 0, "width": 10, "height": 10},
            {"ref": "@e2", "role": "button", "name": "c", "x": 0, "y": 0, "width": 10, "height": 10},
            {"ref": "@e3", "role": "text", "name": "s", "x": 0, "y": 0, "width": 10, "height": 10}]}
        self.assertEqual(verify.verify_write(before, {"type": "click", "ref": "@e2"}, after)["status"], "verified")
        auto_b = {**before, "nodes": [{k: v for k, v in n.items() if k != "ref"} for n in before["nodes"]]}
        auto_a = {**after, "nodes": [{k: v for k, v in n.items() if k != "ref"} for n in after["nodes"]]}
        self.assertEqual(verify.verify_write(auto_b, {"type": "click", "ref": "@e2"}, auto_a)["status"], "verified")


class AutoRefRealEffectTest(unittest.TestCase):
    """H-2：自动编号快照下真实生效的 type / 开关切换，不因无关插入被判假成功。"""

    def _pair(self, mutate, insert):
        before = {"platform": "web", "source": "cdp", "url": "u", "title": "t", "nodes": [
            {"role": "web_area", "name": "页", "x": 0, "y": 0, "width": 1280, "height": 800},
            {"role": "textbox", "tag": "input", "name": "搜索关键词", "value": "", "x": 40, "y": 40, "width": 320, "height": 32},
            {"role": "checkbox", "tag": "input", "name": "同意条款", "x": 40, "y": 100, "width": 16, "height": 16},
            {"role": "button", "tag": "button", "name": "搜索", "x": 370, "y": 40, "width": 80, "height": 32},
        ]}
        after = {"platform": "web", "source": "cdp", "url": "u", "title": "t",
                 "nodes": [dict(n) for n in before["nodes"]]}
        mutate(after["nodes"])
        after["nodes"].insert(1, insert)
        return before, after

    STATUS = {"role": "status", "name": "已保存", "x": 0, "y": 0, "width": 200, "height": 20}

    def test_real_type_with_top_insertion_is_verified(self):
        def mutate(nodes):
            nodes[1]["value"] = "键盘"
        before, after = self._pair(mutate, self.STATUS)
        v = verify.verify_write(before, {"type": "type", "ref": "@e1", "text": "键盘"}, after)
        self.assertEqual(v["status"], "verified", v["reasons"])
        self.assertIn("值已包含输入文本", v["reasons"][0])

    def test_real_toggle_with_top_insertion_is_verified(self):
        def mutate(nodes):
            nodes[2]["checked"] = True
        before, after = self._pair(mutate, self.STATUS)
        v = verify.verify_write(before, {"type": "click", "ref": "@e2"}, after)
        self.assertEqual(v["status"], "verified", v["reasons"])

    def test_type_not_applied_with_top_insertion_is_false_success(self):
        before, after = self._pair(lambda nodes: None, self.STATUS)
        v = verify.verify_write(before, {"type": "type", "ref": "@e1", "text": "键盘"}, after)
        self.assertEqual(v["status"], "false_success")

    def test_end_to_end_type_performed_once_no_takeover(self):
        from engine import interact

        def mutate(nodes):
            nodes[1]["value"] = "键盘"
        before, after = self._pair(mutate, self.STATUS)

        class Env:
            def __init__(self):
                self.snaps = [before, after]
                self.i = 0
                self.performed = []
                self.takeovers = []

            def observe(self):
                import copy
                return copy.deepcopy(self.snaps[self.i])

            def perform(self, action):
                self.performed.append(action.type)
                self.i = min(self.i + 1, 1)
                return interact.ActionOutcome(True)

            def request_takeover(self, reason, action=None):
                self.takeovers.append(reason)
                return interact.TakeoverResult(True)

        env = Env()
        res = interact.run_actions(env, [interact.Action("type", "@e1", "键盘")])
        self.assertEqual(env.performed, ["type"])       # 不重复输入
        self.assertEqual(env.takeovers, [])
        self.assertTrue(res.success)
        self.assertFalse(res.false_success)

    def test_explicit_expect_value_in_auto_mode(self):
        def mutate(nodes):
            nodes[1]["value"] = "键盘"
        before, after = self._pair(mutate, self.STATUS)
        v = verify.verify_write(before, {"type": "type", "ref": "@e1", "text": "键盘", "expect": {"value": "键盘"}}, after)
        self.assertEqual(v["status"], "verified")
        self.assertEqual([c["check"] for c in v["checks"]], ["value"])


class EmptyAfterViewTest(unittest.TestCase):
    """L-1：操作后元素全部被裁掉 → unknown，而不是 verified「消失元素」。"""

    def test_all_elements_pruned_after_is_unknown(self):
        p = pair("web_search_submit")
        before = helpers.load_fixture(p["before"])
        after = {"platform": "web", "source": "cdp", "url": "https://sandbox.local/search", "title": "搜索",
                 "nodes": [{"ref": "@e0", "role": "web_area", "name": "搜索", "visible": False, "x": 0, "y": 0, "width": 0, "height": 0}]}
        v = verify.verify_write(before, {"type": "click", "ref": "@e2"}, after)
        self.assertEqual(v["status"], "unknown")
        self.assertIn("没有可观测元素", v["reasons"][0])


class NonWriteAndVisualTest(unittest.TestCase):
    """M2 / M3：scroll 非写操作；visual 预期直接 unknown；pressed 可显式检查。"""

    def test_scroll_is_read_like(self):
        p = pair("web_search_type")
        before = helpers.load_fixture(p["before"])
        v = verify.verify_write(before, {"type": "scroll", "ref": "@e0"}, before)
        self.assertEqual(v["status"], "unknown")
        self.assertNotIn("scroll", verify.WRITE_ACTIONS)

    def test_visual_expect_is_unknown_even_on_plain_target(self):
        p = pair("web_search_submit")
        before, after = helpers.load_fixture(p["before"]), helpers.load_fixture(p["after"])
        v = verify.verify_write(before, {"type": "click", "ref": "@e2", "expect": {"visual": True}}, before)
        self.assertEqual(v["status"], "unknown")
        self.assertIn("L2", v["reasons"][0])

    def test_pressed_expect(self):
        before = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"ref": "@e0", "role": "button", "name": "矩形", "x": 0, "y": 0, "width": 10, "height": 10, "pressed": False}]}
        after = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"ref": "@e0", "role": "button", "name": "矩形", "x": 0, "y": 0, "width": 10, "height": 10, "pressed": True}]}
        v = verify.verify_write(before, {"type": "click", "ref": "@e0", "expect": {"pressed": True}}, after)
        self.assertEqual(v["status"], "verified")
        self.assertEqual([c["check"] for c in v["checks"]], ["pressed"])
        v2 = verify.verify_write(before, {"type": "click", "ref": "@e0", "expect": {"pressed": True}}, before)
        self.assertEqual(v2["status"], "false_success")


class AlreadySatisfiedTest(unittest.TestCase):
    """M4：预期在操作前已成立且无变化 → 不是 verified。"""

    def test_url_expect_already_satisfied(self):
        p = pair("web_search_submit")
        page = helpers.load_fixture(p["after"])
        v = verify.verify_write(page, {"type": "click", "ref": "@e2", "expect": {"url_contains": "/results"}}, page)
        self.assertEqual(v["status"], "unknown")
        self.assertTrue(v["already_satisfied"])
        self.assertIn("操作前已满足", v["reasons"][0])

    def test_checked_expect_already_satisfied(self):
        before = {"platform": "web", "source": "cdp", "url": "u", "nodes": [
            {"ref": "@e0", "role": "checkbox", "name": "同意", "x": 0, "y": 0, "width": 10, "height": 10, "checked": True}]}
        v = verify.verify_write(before, {"type": "click", "ref": "@e0", "expect": {"checked": True}}, before)
        self.assertEqual(v["status"], "unknown")
        self.assertTrue(v["already_satisfied"])

    def test_already_satisfied_but_snapshot_changed_is_verified(self):
        p = pair("web_search_type")
        page = helpers.load_fixture(p["after"])
        changed = {"platform": "web", "source": "cdp", "url": page["url"], "title": "变了", "nodes": page["nodes"]}
        v = verify.verify_write(page, {"type": "click", "ref": "@e2", "expect": {"url_contains": "/search"}}, changed)
        self.assertEqual(v["status"], "verified")
        self.assertNotIn("already_satisfied", v)

    def test_expect_not_satisfied_before_is_verified_normally(self):
        v = run_pair(pair("web_search_submit"))
        self.assertEqual(v["status"], "verified")
        self.assertNotIn("already_satisfied", v)

    def test_already_satisfied_is_not_success_in_interact(self):
        from engine import interact
        p = pair("web_search_submit")
        page = helpers.load_fixture(p["after"])

        class Same:
            def observe(self):
                import copy
                return copy.deepcopy(page)

            def perform(self, action):
                return interact.ActionOutcome(True)

            def request_takeover(self, reason, action=None):
                return interact.TakeoverResult(True)

        res = interact.run_actions(Same(), [interact.Action("click", "@e2", expect={"url_contains": "/results"})])
        self.assertFalse(res.success)
        self.assertTrue(res.steps[0].needs_vision)
        self.assertFalse(res.takeover)


if __name__ == "__main__":
    unittest.main()
