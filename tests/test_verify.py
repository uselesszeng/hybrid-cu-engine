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


if __name__ == "__main__":
    unittest.main()
