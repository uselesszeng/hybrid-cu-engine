"""24K token 预算器（确定性）。

思路：把上下文拆成若干「分区」（system / task / observation / tools），每个分区带一组
**从最详细到最省**的候选文本（variants）。预算器按优先级顺序分配：

    系统提示 > 当前任务 > 最近观察（越新越优先）> 工具 schema

每个分区选「能装进剩余预算的最详细版本」；装不下则降级；可裁分区（tools / 旧观察）
最低版本也装不下就整段省略；必选分区（system / task）即使超预算也保留最低版本并标记
``overflow``。观察降级时**永远不截断 ref**：每个被保留的元素仍以完整 ``@eN`` 开头，
任务引用的 ref（``must_keep_refs``）在最省版本里也保留在 ref 表中。

token 估算（``estimate_tokens``）：CJK 字符按 1 token/字，其余字符按 4 字符/token，
向上取整。纯函数，不依赖分词器。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Iterable

from . import compact as _compact

TOTAL_BUDGET = 24000          # 课题硬约束：24K 上下文
OUTPUT_RESERVE = 2048         # 给模型回复预留

# 优先级数值越小越优先（稳定排序，同优先级按输入顺序）
PRIORITY_SYSTEM = 0
PRIORITY_TASK = 10
PRIORITY_OBS_NEWEST = 20
PRIORITY_OBS_STEP = 1         # 每老一轮 +1
PRIORITY_TOOLS = 100


# ---------------------------------------------------------------------------
# token 估算
# ---------------------------------------------------------------------------

def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return (0x3040 <= o <= 0x30FF or 0x3400 <= o <= 0x4DBF or 0x4E00 <= o <= 0x9FFF
            or 0xAC00 <= o <= 0xD7AF or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFFEF)


def estimate_tokens(text: Any) -> int:
    """确定性 token 估算：CJK 1 token/字，其余 4 字符/token（向上取整）。"""
    if text is None:
        return 0
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False, separators=(",", ":"))
    if not text:
        return 0
    cjk = sum(1 for ch in text if _is_cjk(ch))
    other = len(text) - cjk
    return cjk + (other + 3) // 4


def estimate_fields(obj: dict[str, Any], fields: Iterable[str] | None = None) -> int:
    """按字段折算：只统计指定字段的文本长度（元素级估算用）。"""
    keys = list(fields) if fields is not None else list(obj.keys())
    return sum(estimate_tokens(str(obj.get(k, ""))) for k in keys)


def estimate_json(obj: Any) -> int:
    return estimate_tokens(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def estimate_screenshot_tokens(width: int, height: int) -> int:
    """截图 token 估算（沿用常见视觉编码器的 ~750 像素/token + 固定开销）。"""
    if width <= 0 or height <= 0:
        return 0
    return 85 + (int(width) * int(height) + 749) // 750


# ---------------------------------------------------------------------------
# 分区候选文本
# ---------------------------------------------------------------------------

@dataclass
class Section:
    """一个上下文分区。variants 从最详细到最省，最后一项是该分区的最低版本。"""
    name: str
    priority: int
    variants: list[str]
    required: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class SectionChoice:
    name: str
    priority: int
    level: int           # -1 = 省略；0 起 = variants 下标
    tokens: int
    text: str
    overflow: bool = False
    required: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("text")
        d["chars"] = len(self.text)
        return d


@dataclass
class ContextPlan:
    budget: int
    output_reserve: int
    sections: list[SectionChoice]
    total_tokens: int
    remaining: int
    overflow: bool

    def text(self) -> str:
        return "\n\n".join(c.text for c in self.sections if c.text)

    def to_dict(self) -> dict[str, Any]:
        return {
            "budget": self.budget,
            "output_reserve": self.output_reserve,
            "total_tokens": self.total_tokens,
            "remaining": self.remaining,
            "overflow": self.overflow,
            "sections": [c.to_dict() for c in self.sections],
        }


def observation_variants(view: dict[str, Any], must_keep_refs: Iterable[str] = ()) -> list[str]:
    """紧凑视图的 5 档文本：全量 → 仅交互元素 → 仅可操作（短名）→ 可操作精简 → ref 表。"""
    must = set(must_keep_refs or ())

    def _keep_must(e: dict[str, Any]) -> bool:
        return e["ref"] in must

    v0 = _compact.render(view)
    v1 = _compact.render(_compact.filter_view(view, lambda e: e.get("interactive") or _keep_must(e),
                                               reason="仅交互元素"), max_name=40)
    v2 = _compact.render(_compact.filter_view(view, lambda e: e.get("actionable") or _keep_must(e),
                                               reason="仅可操作元素"), max_name=40)
    v3 = _compact.render(_compact.filter_view(view, lambda e: e.get("actionable") or _keep_must(e),
                                               reason="可操作精简"), max_name=16,
                         include_values=False, include_states=False)
    v4_view = _compact.filter_view(view, lambda e: e.get("actionable") or _keep_must(e), reason="仅 ref 表")
    v4 = (_compact.render_header(view) + "\n" +
          " ".join(e["ref"] + ":" + e["role"] for e in v4_view["elements"]))
    return [v0, v1, v2, v3, v4]


def tools_variants(schema: Any) -> list[str]:
    """工具 schema 的 3 档：完整 JSON → 名称 + 一句描述 → 仅名称。"""
    tools = schema if isinstance(schema, list) else list(schema.get("tools", [])) if isinstance(schema, dict) else []

    def _name(t: dict[str, Any]) -> str:
        return str(t.get("name") or t.get("function", {}).get("name") or "")

    def _desc(t: dict[str, Any]) -> str:
        return str(t.get("description") or t.get("function", {}).get("description") or "")[:60]

    v0 = json.dumps(schema, ensure_ascii=False, separators=(",", ":")) if schema else ""
    v1 = "\n".join(f"{_name(t)}: {_desc(t)}" for t in tools) if tools else ""
    v2 = "tools: " + ",".join(_name(t) for t in tools) if tools else ""
    return [v0, v1, v2]


def task_variants(task: Any) -> list[str]:
    """任务描述的 3 档：完整 JSON → 仅步骤 → 仅目标。"""
    v0 = json.dumps(task, ensure_ascii=False, separators=(",", ":")) if not isinstance(task, str) else task
    if isinstance(task, dict):
        steps = task.get("steps") or []
        v1 = "目标：" + str(task.get("title", "")) + "\n" + "\n".join(
            f"{i + 1}. {s.get('action', '')} {s.get('target', '')} {s.get('value', '')}".rstrip()
            for i, s in enumerate(steps))
        v2 = "目标：" + str(task.get("title", ""))
    else:
        v1, v2 = v0, v0.splitlines()[0] if v0 else ""
    return [v0, v1, v2]


# ---------------------------------------------------------------------------
# 分配
# ---------------------------------------------------------------------------

def allocate(sections: list[Section], budget: int = TOTAL_BUDGET,
             output_reserve: int = OUTPUT_RESERVE) -> ContextPlan:
    """按优先级给各分区选版本。确定性：稳定排序 + 首个可装下的版本。"""
    order = sorted(range(len(sections)), key=lambda i: (sections[i].priority, i))
    remaining = budget - output_reserve
    choices: dict[int, SectionChoice] = {}
    overflow = False
    for i in order:
        s = sections[i]
        costs = [estimate_tokens(v) for v in s.variants]
        level = -1
        for lv, cost in enumerate(costs):
            if cost <= remaining:
                level = lv
                break
        if level == -1:
            if not s.required:
                choices[i] = SectionChoice(s.name, s.priority, -1, 0, "", False, s.required)
                continue
            overflow = True
            if not costs:          # 必选分区却没有任何候选文本：视为超预算，调用方必须处理
                choices[i] = SectionChoice(s.name, s.priority, -1, 0, "", True, s.required)
                continue
            level = len(costs) - 1
        cost = costs[level]
        remaining -= cost
        choices[i] = SectionChoice(s.name, s.priority, level, cost, s.variants[level],
                                   level == len(costs) - 1 and cost > 0 and remaining < 0, s.required)
    chosen = [choices[i] for i in range(len(sections))]
    total = sum(c.tokens for c in chosen)
    return ContextPlan(budget=budget, output_reserve=output_reserve, sections=chosen,
                       total_tokens=total, remaining=budget - total, overflow=overflow)


def plan_context(system_prompt: str, task: Any, observations: list[Any], tools_schema: Any, *,
                 budget: int = TOTAL_BUDGET, output_reserve: int = OUTPUT_RESERVE,
                 must_keep_refs: Iterable[str] = ()) -> ContextPlan:
    """组装一次模型调用的上下文。observations 为旧→新，最后一项是最新观察。

    观察项可以是紧凑视图 dict（自动生成 5 档）或已经生成好的 variants 列表。
    """
    must = list(must_keep_refs)
    sections = [
        Section("system", PRIORITY_SYSTEM, [system_prompt or ""], required=True),
        Section("task", PRIORITY_TASK, task_variants(task), required=True),
    ]
    n = len(observations)
    for i, obs in enumerate(observations):
        age = n - 1 - i                     # 0 = 最新
        if isinstance(obs, dict) and "elements" in obs:
            variants = observation_variants(obs, must)
        elif isinstance(obs, (list, tuple)) and all(isinstance(x, str) for x in obs):
            variants = list(obs)
        else:
            variants = [json.dumps(obs, ensure_ascii=False, separators=(",", ":"))]
        sections.append(Section(f"observation[{i}]", PRIORITY_OBS_NEWEST + age, variants,
                                meta={"age": age}))
    sections.append(Section("tools", PRIORITY_TOOLS, tools_variants(tools_schema)))
    return allocate(sections, budget=budget, output_reserve=output_reserve)
