"""engine.budget：token 估算、优先级分配、降级策略与 ref 完整性。"""
import re
import unittest

from engine import budget, compact
from tests import helpers


class EstimateTest(unittest.TestCase):
    def test_ascii_and_cjk(self):
        self.assertEqual(budget.estimate_tokens(""), 0)
        self.assertEqual(budget.estimate_tokens(None), 0)
        self.assertEqual(budget.estimate_tokens("abcd"), 1)
        self.assertEqual(budget.estimate_tokens("abcde"), 2)
        self.assertEqual(budget.estimate_tokens("键盘"), 2)
        self.assertEqual(budget.estimate_tokens("a键盘"), 3)      # 2 CJK + ceil(1/4)
        self.assertEqual(budget.estimate_tokens("ab键盘cd"), 3)   # 2 + ceil(4/4)

    def test_json_and_fields(self):
        self.assertEqual(budget.estimate_json({"a": "bcdef"}), budget.estimate_tokens('{"a":"bcdef"}'))
        self.assertEqual(budget.estimate_fields({"name": "键盘", "value": "x", "junk": "zzzzzzzz"}, ["name", "value"]), 3)

    def test_screenshot_tokens(self):
        self.assertEqual(budget.estimate_screenshot_tokens(1280, 800), 1451)
        self.assertEqual(budget.estimate_screenshot_tokens(0, 100), 0)

    def test_deterministic(self):
        text = compact.render(compact.compact(helpers.load_fixture("web/web_deep_dom_before.json")))
        self.assertEqual(budget.estimate_tokens(text), budget.estimate_tokens(text))


class AllocateTest(unittest.TestCase):
    def test_priority_order_and_trimming(self):
        sections = [
            budget.Section("system", budget.PRIORITY_SYSTEM, ["S" * 400], required=True),
            budget.Section("task", budget.PRIORITY_TASK, ["T" * 400], required=True),
            budget.Section("observation[0]", budget.PRIORITY_OBS_NEWEST + 1, ["O0-long" * 100, "O0-short"]),
            budget.Section("observation[1]", budget.PRIORITY_OBS_NEWEST, ["O1-long" * 100, "O1-short"]),
            budget.Section("tools", budget.PRIORITY_TOOLS, ["L" * 400, "L" * 100, "tools: a,b"]),
        ]
        # 预算 387：system + task + 最新观察全量，旧观察降到最省，工具 schema 只剩名称
        plan = budget.allocate(sections, budget=387, output_reserve=0)
        choice = {c.name: c for c in plan.sections}
        self.assertEqual(choice["system"].level, 0)
        self.assertEqual(choice["task"].level, 0)
        self.assertEqual(choice["observation[1]"].level, 0)
        self.assertEqual(choice["observation[0]"].level, 1)
        self.assertEqual(choice["tools"].level, 2)
        self.assertFalse(plan.overflow)
        self.assertEqual(plan.total_tokens, 100 + 100 + 175 + 2 + 3)

    def test_tools_dropped_before_observations(self):
        sections = [
            budget.Section("system", budget.PRIORITY_SYSTEM, ["S" * 100], required=True),
            budget.Section("task", budget.PRIORITY_TASK, ["T" * 100], required=True),
            budget.Section("observation[0]", budget.PRIORITY_OBS_NEWEST, ["O" * 100]),
            budget.Section("tools", budget.PRIORITY_TOOLS, ["L" * 100]),
        ]
        plan = budget.allocate(sections, budget=75, output_reserve=0)   # 每段 25 token，只够前三段
        choice = {c.name: c for c in plan.sections}
        self.assertEqual(choice["tools"].level, -1)
        self.assertEqual(choice["tools"].text, "")
        self.assertEqual(choice["observation[0]"].level, 0)
        self.assertEqual(plan.total_tokens, 75)

    def test_required_section_overflow_is_flagged(self):
        sections = [
            budget.Section("system", budget.PRIORITY_SYSTEM, ["S" * 1000], required=True),
            budget.Section("task", budget.PRIORITY_TASK, ["T" * 1000], required=True),
        ]
        plan = budget.allocate(sections, budget=400, output_reserve=0)  # 两段各 250，装不下
        self.assertTrue(plan.overflow)
        self.assertEqual([c.level for c in plan.sections], [0, 0])
        self.assertEqual(plan.total_tokens, 500)

    def test_required_section_without_variants_is_overflow(self):
        sections = [budget.Section("system", budget.PRIORITY_SYSTEM, [], required=True),
                    budget.Section("task", budget.PRIORITY_TASK, ["T" * 100], required=True)]
        plan = budget.allocate(sections, budget=1000, output_reserve=0)
        self.assertTrue(plan.overflow)
        self.assertEqual(plan.sections[0].level, -1)
        self.assertTrue(plan.sections[0].overflow)
        self.assertEqual(plan.sections[1].level, 0)

    def test_output_reserve(self):
        sections = [budget.Section("system", budget.PRIORITY_SYSTEM, ["S" * 400], required=True)]
        plan = budget.allocate(sections, budget=1000, output_reserve=2048)
        self.assertTrue(plan.overflow)
        self.assertEqual(plan.remaining, 1000 - plan.total_tokens)


class PlanContextTest(unittest.TestCase):
    def setUp(self):
        self.view = compact.compact(helpers.load_fixture("web/web_deep_dom_before.json"))
        self.tools = {"tools": [{"name": f"tool_{i}", "description": "d" * 200} for i in range(12)]}
        self.task = helpers.load_tasks()[3]   # W04

    def test_default_budget_keeps_full_observation(self):
        plan = budget.plan_context("你是执行引擎。" * 40, self.task, [self.view], self.tools)
        choice = {c.name: c for c in plan.sections}
        self.assertEqual(choice["observation[0]"].level, 0)
        self.assertEqual(choice["tools"].level, 0)
        self.assertFalse(plan.overflow)
        self.assertLessEqual(plan.total_tokens, budget.TOTAL_BUDGET)

    def test_small_budget_trims_old_observations_then_tools(self):
        # 可用 1000：system 150 + task 181 + 最新两轮观察全量 294×2 = 919，剩 81
        # → 最旧观察降到「仅交互元素」(79)，工具 schema 连名称版 (23) 都装不下 → 省略
        plan = budget.plan_context("S" * 600, self.task, [self.view, self.view, self.view], self.tools,
                                   budget=1500, output_reserve=500, must_keep_refs=["@e14"])
        choice = {c.name: c for c in plan.sections}
        self.assertEqual(choice["system"].level, 0)
        self.assertEqual(choice["task"].level, 0)
        self.assertEqual(choice["observation[2]"].level, 0)     # 最新观察保持全量
        self.assertEqual(choice["observation[1]"].level, 0)
        self.assertEqual(choice["observation[0]"].level, 1)     # 最旧的先降级
        self.assertEqual(choice["tools"].level, -1)             # 工具 schema 最后分配，装不下就省略
        self.assertIn("@e14", choice["observation[0]"].text)
        self.assertEqual(plan.total_tokens, 998)
        self.assertLessEqual(plan.total_tokens, 1500)

    def test_must_keep_refs_survive_every_level(self):
        variants = budget.observation_variants(self.view, must_keep_refs=["@e9", "@e14"])
        self.assertEqual(len(variants), 5)
        for text in variants:
            self.assertIn("@e9", text)
            self.assertIn("@e14", text)

    def test_refs_never_truncated(self):
        for text in budget.observation_variants(self.view):
            # 文本中出现的每个 ref 都必须是视图里完整的 ref（不会被截成 @e1 + 4）
            found = set(re.findall(r"@e\d+", text))
            self.assertTrue(found)
            self.assertTrue(found <= set(compact.refs_of(self.view)))

    def test_observation_variants_shrink(self):
        v = budget.observation_variants(self.view)
        costs = [budget.estimate_tokens(t) for t in v]
        self.assertEqual(costs, sorted(costs, reverse=True))
        self.assertTrue(all(costs))

    def test_tools_and_task_variants(self):
        tv = budget.tools_variants(self.tools)
        self.assertEqual(len(tv), 3)
        self.assertIn("tool_11", tv[2])
        self.assertGreater(budget.estimate_tokens(tv[0]), budget.estimate_tokens(tv[1]))
        kv = budget.task_variants(self.task)
        self.assertEqual(len(kv), 3)
        self.assertIn("W04", kv[0])
        self.assertIn("编辑", kv[1])
        self.assertNotIn("steps", kv[2])

    def test_deterministic(self):
        a = budget.plan_context("sys", self.task, [self.view], self.tools).to_dict()
        b = budget.plan_context("sys", self.task, [self.view], self.tools).to_dict()
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
