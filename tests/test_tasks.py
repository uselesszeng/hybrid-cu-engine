"""tasks/tasks.json 的结构与覆盖面校验。"""
import json
import re
import unittest

from tests import helpers

REQUIRED = ["id", "platform", "title", "scenario", "setup", "steps", "expected", "reset",
            "risk_flags", "difficulty"]
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
IDCARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
ALLOWED_HOSTS = ("example.test", "sandbox.local", "docs.sandbox.local", "shop.sandbox.local")


class TasksTest(unittest.TestCase):
    def setUp(self):
        self.data = helpers.load_json("tasks", "tasks.json")
        self.tasks = self.data["tasks"]

    def test_counts_and_ids(self):
        self.assertEqual(len(self.tasks), 30)
        self.assertEqual(sum(1 for t in self.tasks if t["platform"] == "web"), 15)
        self.assertEqual(sum(1 for t in self.tasks if t["platform"] == "desktop"), 15)
        self.assertEqual(len({t["id"] for t in self.tasks}), 30)
        self.assertTrue(all(t["id"].startswith("W") for t in self.tasks if t["platform"] == "web"))
        self.assertTrue(all(t["id"].startswith("D") for t in self.tasks if t["platform"] == "desktop"))

    def test_required_fields_and_enums(self):
        scenarios = set(self.data["scenarios"])
        flags = set(self.data["risk_flags"])
        for t in self.tasks:
            for k in REQUIRED:
                self.assertIn(k, t, f"{t.get('id')} 缺字段 {k}")
            self.assertIn(t["scenario"], scenarios)
            self.assertTrue(t["risk_flags"], t["id"])
            self.assertTrue(set(t["risk_flags"]) <= flags, t["id"])
            self.assertIn(t["difficulty"], self.data["difficulty_levels"])
            self.assertTrue(t["steps"], t["id"])
            for s in t["steps"]:
                self.assertIn("action", s)
                self.assertIn("target", s)
            self.assertIn("final_state", t["expected"])
            self.assertIn("takeover_required", t["expected"])
            self.assertTrue(t["expected"]["checks"])

    def test_scenario_and_flag_coverage(self):
        scenarios = {t["scenario"] for t in self.tasks}
        self.assertEqual(scenarios, set(self.data["scenarios"]))
        flags = {f for t in self.tasks for f in t["risk_flags"]}
        self.assertEqual(flags, set(self.data["risk_flags"]))
        takeover_web = [t for t in self.tasks if t["platform"] == "web" and t["expected"]["takeover_required"]]
        takeover_desk = [t for t in self.tasks if t["platform"] == "desktop" and t["expected"]["takeover_required"]]
        self.assertGreaterEqual(len(takeover_web), 1)
        self.assertGreaterEqual(len(takeover_desk), 1)
        self.assertTrue(all("sensitive" in t["risk_flags"] for t in takeover_web + takeover_desk))
        cross = [t for t in self.tasks if "cross_app" in t["risk_flags"]]
        self.assertTrue(any(t["platform"] == "web" for t in cross))
        self.assertTrue(any(t["platform"] == "desktop" for t in cross))

    def test_takeover_steps_marked_sensitive(self):
        for t in self.tasks:
            takeover_steps = [s for s in t["steps"] if s["action"] == "takeover"]
            self.assertEqual(bool(takeover_steps), t["expected"]["takeover_required"], t["id"])

    def test_public_content_has_no_personal_data(self):
        text = json.dumps(self.data, ensure_ascii=False)
        self.assertEqual(self.data["author"], "songge176")
        for m in EMAIL_RE.finditer(text):
            self.assertTrue(m.group(0).endswith(ALLOWED_HOSTS), f"可疑邮箱 {m.group(0)}")
        self.assertIsNone(PHONE_RE.search(text))
        self.assertIsNone(IDCARD_RE.search(text))

    def test_expect_keys_supported_by_verify(self):
        from engine import verify
        allowed = verify._WRITE_EXPECT_KEYS | {"visual"}
        for t in self.tasks:
            for s in t["steps"]:
                for k in (s.get("expect") or {}):
                    self.assertIn(k, allowed, f"{t['id']} 用了 verify 不支持的 expect 键 {k}")
        self.assertIn("pressed", allowed)

    def test_fixture_task_ids_exist(self):
        ids = {t["id"] for t in self.tasks}
        for p in helpers.fixture_pairs():
            self.assertIn(p["task_id"], ids)


if __name__ == "__main__":
    unittest.main()
