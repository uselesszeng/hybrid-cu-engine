"""engine.compact：两种来源归一化、裁剪规则、ref 完整性、确定性。"""
import json
import unittest

from engine import compact
from tests import helpers


class CompactWebTest(unittest.TestCase):
    def setUp(self):
        self.snap = helpers.load_fixture("web/web_deep_dom_before.json")
        self.view = compact.compact(self.snap)

    def test_pruning_counts(self):
        self.assertEqual(self.view["schema"], compact.VIEW_SCHEMA)
        self.assertEqual(self.view["platform"], "web")
        self.assertEqual(self.view["source"], "cdp")
        s = self.view["stats"]
        self.assertEqual((s["input"], s["kept"], s["actionable"]), (26, 19, 6))
        self.assertEqual(s["dropped"], {"invisible": 3, "duplicate_container": 1,
                                        "unnamed_noninteractive": 3})

    def test_dropped_and_kept_refs(self):
        refs = compact.refs_of(self.view)
        for gone in ("@e5", "@e6", "@e25", "@e8", "@e13", "@e18", "@e23"):
            self.assertNotIn(gone, refs)
        for kept in ("@e0", "@e7", "@e9", "@e14", "@e19", "@e24"):
            self.assertIn(kept, refs)
        self.assertEqual(refs, sorted(refs, key=lambda r: int(r[2:])))  # 文档顺序

    def test_depth_recomputed_after_dropping_wrapper(self):
        depth = {e["ref"]: e["depth"] for e in self.view["elements"]}
        self.assertEqual(depth["@e7"], 1)
        self.assertEqual(depth["@e9"], 2)   # 包裹容器 @e8 被裁掉后上提
        self.assertEqual(depth["@e14"], 4)

    def test_actionable_flags(self):
        els = {e["ref"]: e for e in self.view["elements"]}
        self.assertTrue(els["@e14"]["actionable"])
        self.assertFalse(els["@e9"]["actionable"])
        self.assertTrue(els["@e4"]["actionable"])
        self.assertEqual(els["@e3"]["states"], ["focused"])

    def test_header_fields(self):
        self.assertEqual(self.view["url"], "https://sandbox.local/admin/users")
        self.assertEqual(self.view["title"], "用户管理")
        self.assertEqual(self.view["focused_ref"], "@e3")
        self.assertIn("url=https://sandbox.local/admin/users", compact.render(self.view))
        self.assertIn("@e14 button \"编辑\"", compact.render(self.view))

    def test_deterministic(self):
        again = compact.compact(helpers.load_fixture("web/web_deep_dom_before.json"))
        self.assertEqual(json.dumps(self.view, sort_keys=True), json.dumps(again, sort_keys=True))

    def test_sensitive_flag_passthrough(self):
        view = compact.compact(helpers.load_fixture("web/web_signup_silent_before.json"))
        els = {e["ref"]: e for e in view["elements"]}
        self.assertTrue(els["@e3"]["sensitive"])
        self.assertFalse(els["@e2"]["sensitive"])

    def test_filter_view_keeps_refs_intact(self):
        v = compact.filter_view(self.view, lambda e: e["actionable"], reason="test")
        self.assertEqual(compact.refs_of(v), ["@e2", "@e3", "@e4", "@e14", "@e19", "@e24"])
        self.assertTrue(all(e["depth"] == 0 for e in v["elements"]))
        self.assertEqual(v["trim_reason"], "test")
        for line in compact.render(v).splitlines()[1:]:
            self.assertRegex(line, r"^@e\d+ \w+")


class CompactDesktopTest(unittest.TestCase):
    def setUp(self):
        self.view = compact.compact(helpers.load_fixture("desktop/desktop_settings_before.json"))

    def test_pruning_counts(self):
        s = self.view["stats"]
        self.assertEqual((s["input"], s["kept"]), (9, 6))
        self.assertEqual(s["dropped"], {"invisible": 1, "duplicate_container": 1,
                                        "unnamed_noninteractive": 1})

    def test_uia_role_and_states(self):
        els = {e["ref"]: e for e in self.view["elements"]}
        self.assertEqual(els["@e4"]["role"], "switch")
        self.assertEqual(els["@e4"]["states"], ["focused"])
        self.assertEqual(els["@e4"]["value"], "Off")
        self.assertTrue(els["@e4"]["actionable"])
        self.assertEqual(els["@e8"]["role"], "link")
        self.assertEqual(els["@e8"]["depth"], 2)   # 未命名 Pane 被裁掉，链接上提到 @e2 下
        self.assertNotIn("@e2", els)                 # 与父节点同名同矩形的 Pane 被判为重复容器
        self.assertEqual(els["@e1"]["depth"], 1)
        self.assertEqual(self.view["app"], "SystemSettings")

    def test_after_snapshot_toggle_state(self):
        view = compact.compact(helpers.load_fixture("desktop/desktop_settings_after.json"))
        els = {e["ref"]: e for e in view["elements"]}
        self.assertEqual(els["@e4"]["states"], ["focused", "checked"])

    def test_file_menu_popup_window(self):
        view = compact.compact(helpers.load_fixture("desktop/desktop_file_menu_after.json"))
        roots = [e for e in view["elements"] if e["depth"] == 0]
        self.assertEqual([r["name"] for r in roots], ["无标题 - 记事本", "应用程序"])
        els = {e["ref"]: e for e in view["elements"]}
        self.assertIn("expanded", els["@e2"]["states"])
        self.assertNotIn("@e15", els)                # 未命名分隔符被裁掉


class CompactNormalizationTest(unittest.TestCase):
    def test_nested_children_equal_flat_parent_ref(self):
        flat = {"schema": compact.SNAPSHOT_SCHEMA, "platform": "desktop", "source": "uia", "title": "t",
                "nodes": [
                    {"ref": "@e0", "control_type": "Window", "name": "w", "x": 0, "y": 0, "width": 100, "height": 100},
                    {"ref": "@e1", "control_type": "Button", "name": "b", "x": 1, "y": 1, "width": 10, "height": 10, "parent_ref": "@e0", "patterns": ["Invoke"]},
                ]}
        nested = {"schema": compact.SNAPSHOT_SCHEMA, "platform": "desktop", "source": "uia", "title": "t",
                  "nodes": [
                      {"ref": "@e0", "control_type": "Window", "name": "w", "x": 0, "y": 0, "width": 100, "height": 100,
                       "children": [{"ref": "@e1", "control_type": "Button", "name": "b", "x": 1, "y": 1, "width": 10, "height": 10, "patterns": ["Invoke"]}]},
                  ]}
        self.assertEqual(compact.compact(flat)["elements"], compact.compact(nested)["elements"])

    def test_missing_refs_assigned_in_order(self):
        snap = {"platform": "web", "source": "cdp", "nodes": [
            {"role": "button", "name": "A", "x": 0, "y": 0, "width": 10, "height": 10},
            {"role": "button", "name": "B", "x": 0, "y": 20, "width": 10, "height": 10},
        ]}
        self.assertEqual(compact.refs_of(compact.compact(snap)), ["@e0", "@e1"])

    def test_cdp_tag_role_inference(self):
        snap = {"platform": "web", "source": "cdp", "nodes": [
            {"ref": "@e0", "tag": "input", "type": "checkbox", "name": "c", "x": 0, "y": 0, "width": 10, "height": 10, "checked": True},
            {"ref": "@e1", "tag": "a", "name": "l", "x": 0, "y": 0, "width": 10, "height": 10},
            {"ref": "@e2", "tag": "select", "name": "s", "x": 0, "y": 0, "width": 10, "height": 10},
            {"ref": "@e3", "tag": "canvas", "name": "cv", "x": 0, "y": 0, "width": 10, "height": 10},
        ]}
        roles = [e["role"] for e in compact.compact(snap)["elements"]]
        self.assertEqual(roles, ["checkbox", "link", "combobox", "canvas"])
        self.assertEqual(compact.compact(snap)["elements"][0]["states"], ["checked"])

    def test_zero_size_and_offscreen_are_invisible(self):
        snap = {"platform": "desktop", "source": "uia", "nodes": [
            {"ref": "@e0", "control_type": "Window", "name": "w", "x": 0, "y": 0, "width": 100, "height": 100},
            {"ref": "@e1", "control_type": "Text", "name": "a", "x": 0, "y": 0, "width": 0, "height": 0, "parent_ref": "@e0"},
            {"ref": "@e2", "control_type": "Button", "name": "b", "x": 0, "y": 0, "width": 10, "height": 10, "parent_ref": "@e0", "offscreen": True},
            {"ref": "@e3", "control_type": "Button", "name": "c", "x": 0, "y": 0, "width": 10, "height": 10, "parent_ref": "@e2"},
        ]}
        v = compact.compact(snap)
        self.assertEqual(compact.refs_of(v), ["@e0"])
        self.assertEqual(v["stats"]["dropped"]["invisible"], 3)   # 不可见节点的后代一并裁掉

    def test_invisible_ancestor_drops_descendants(self):
        snap = helpers.load_fixture("web/web_deep_dom_before.json")
        v = compact.compact(snap)
        self.assertNotIn("@e6", compact.refs_of(v))   # @e5 不可见 → 子节点 @e6 也不可见


if __name__ == "__main__":
    unittest.main()
