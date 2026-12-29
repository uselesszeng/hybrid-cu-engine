"""统一的读 / 写动作抽象 + 动作后自动核验编排（纯函数、适配器可注入）。

- :class:`Action` 是引擎与驱动之间唯一的动作载体（click / type / select / press / read / scroll / drag …）。
- :class:`Adapter` 是驱动协议：``observe()`` 拿快照，``perform(action)`` 执行，``request_takeover()``
  交给人。本文件不实现任何真实驱动；真实驱动（CDP / UIA）在别处实现并注入。
- :func:`execute_action` 做「前快照 → 执行 → 后快照 → verify_write」的闭环。
- :func:`run_actions` 串起多步：假成功自动重试，连续失败升级到人工接管；unknown 标记需 L2，
  默认 ``on_unknown="halt"``（之后不再执行任何后续步骤，含 read / scroll / takeover）。

不送给驱动的动作：``takeover`` 与 ``sensitive=True`` 的动作在任何档位都**不执行**，直接请求人工接管；
``read / observe`` 只看快照；``scroll / hover`` 由驱动执行但不核验、不触发重试与接管。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Protocol

from . import verify as _verify

READ_ACTIONS = {"read", "observe"}
# 需要驱动执行、但不改变状态、不核验的动作
NON_WRITE_DRIVER_ACTIONS = {"scroll", "hover"}
TAKEOVER = "takeover"


@dataclass
class Action:
    type: str                          # click | type | select | press | read | scroll | hover | drag | takeover
    ref: str | None = None             # 结构化目标（@eN / selector）
    text: str | None = None            # type 的文本
    option: str | None = None          # select 的选项
    key: str | None = None             # press 的键名（Enter / Ctrl+S …）
    x: int | None = None               # 坐标兜底（L2）
    y: int | None = None
    expect: dict[str, Any] = field(default_factory=dict)
    sensitive: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # 省略未设置的可选字段；expect / sensitive 始终保留，便于核验与接管逻辑读取
        for k in ("text", "option", "key", "x", "y"):
            if d.get(k) is None:
                d.pop(k)
        return {"type": self.type, **{k: v for k, v in d.items() if k != "type"}}


class ActionOutcome:
    """驱动返回的「执行结果」——只是执行器的说法，是否生效要靠 verify。"""

    def __init__(self, ok: bool, error: str | None = None, raw: Any = None,
                 latency_ms: int = 0) -> None:
        self.ok = ok
        self.error = error
        self.raw = raw
        self.latency_ms = latency_ms


@dataclass
class TakeoverResult:
    handled: bool
    note: str = ""


class Adapter(Protocol):
    def observe(self) -> dict[str, Any]: ...

    def perform(self, action: Action) -> ActionOutcome: ...

    def request_takeover(self, reason: str, action: Action | None = None) -> TakeoverResult: ...


@dataclass
class StepResult:
    index: int
    action: dict[str, Any]
    status: str                       # verified | false_success | unknown | error | read | takeover
    success: bool
    reasons: list[str] = field(default_factory=list)
    attempts: int = 1
    takeover: bool = False
    needs_vision: bool = False
    error: str | None = None
    latency_ms: int = 0
    false_success_detected: bool = False   # 该步是否曾被核验为假成功（即使随后人工接管成功）

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RunResult:
    steps: list[StepResult]
    takeover: bool = False
    takeover_reason: str = ""

    @property
    def success(self) -> bool:
        return bool(self.steps) and all(s.success for s in self.steps)

    @property
    def false_success(self) -> bool:
        return any(s.false_success_detected or (s.status == _verify.FALSE_SUCCESS and not s.success)
                   for s in self.steps)

    def to_dict(self) -> dict[str, Any]:
        return {"success": self.success, "false_success": self.false_success,
                "takeover": self.takeover, "takeover_reason": self.takeover_reason,
                "steps": [s.to_dict() for s in self.steps]}


def is_write(action: Action) -> bool:
    return action.type in _verify.WRITE_ACTIONS


def execute_action(adapter: Adapter, action: Action, *, index: int = 0,
                   verify_fn=_verify.verify_write, allow_unknown: bool = False) -> StepResult:
    """前快照 → 执行 → 后快照 → 核验。takeover / 敏感动作直接接管，不送给驱动。"""
    d = action.to_dict()
    if action.type == TAKEOVER or action.sensitive:
        reason = "任务要求人工接管" if action.type == TAKEOVER else "敏感操作需人工确认"
        tr = adapter.request_takeover(reason, action)
        return StepResult(index, d, TAKEOVER, tr.handled,
                          [reason, "已交人工接管" + ("（人已处理）" if tr.handled else "（人未处理）")], 0, True, False)

    if action.type in READ_ACTIONS:
        snap = adapter.observe()
        el = _verify.find_element(snap, action.ref)
        ok = el is not None
        return StepResult(index, d, "read", ok, [] if ok else [f"未找到 {action.ref}"], 1, False, False)

    if action.type in NON_WRITE_DRIVER_ACTIONS:
        # 滚动 / 悬停：驱动执行即可，不改状态、不核验、不触发重试与接管
        outcome = adapter.perform(action)
        return StepResult(index, d, "read", outcome.ok,
                          [] if outcome.ok else [outcome.error or "驱动执行失败"],
                          1, False, False, outcome.error, outcome.latency_ms)

    before = adapter.observe()
    outcome = adapter.perform(action)
    if not outcome.ok:
        return StepResult(index, d, "error", False, [outcome.error or "驱动执行失败"], 1,
                          False, False, outcome.error, outcome.latency_ms)
    after = adapter.observe()
    verdict = verify_fn(before, d, after)
    status = verdict["status"]
    success = status == _verify.VERIFIED or (allow_unknown and status == _verify.UNKNOWN)
    return StepResult(index, d, status, success, list(verdict["reasons"]), 1, False,
                      status == _verify.UNKNOWN, None, outcome.latency_ms)


def run_actions(adapter: Adapter, actions: list[Action], *, max_retries: int = 1,
                escalate: str = TAKEOVER, allow_unknown: bool = False,
                on_unknown: str = "halt", verify_fn=_verify.verify_write) -> RunResult:
    """顺序执行多步。假成功 → 重试（最多 max_retries 次）→ 仍失败则按 escalate 处理：

    - ``takeover``：请求人工接管；接管成功则该步状态改为 ``takeover`` 并视为完成，继续后续步骤
      （人未处理则停止）
    - ``abort``：停止后续步骤
    - ``continue``：记录失败，继续下一步

    unknown（结构化无法确认）不重试，标记 ``needs_vision`` 交给 L2；默认视为未成功，
    并按 ``on_unknown`` 决定是否继续：``halt``（默认，之后不再执行任何后续步骤，含 read / scroll / takeover）
    或 ``continue``。
    """
    if on_unknown not in ("halt", "continue"):
        raise ValueError(f"on_unknown 只能是 halt 或 continue，收到 {on_unknown!r}")
    steps: list[StepResult] = []
    takeover, reason = False, ""
    for i, action in enumerate(actions):
        result = execute_action(adapter, action, index=i, verify_fn=verify_fn,
                                allow_unknown=allow_unknown)
        attempts = 1
        while (result.status == _verify.FALSE_SUCCESS and attempts <= max_retries):
            attempts += 1
            retry = execute_action(adapter, action, index=i, verify_fn=verify_fn,
                                   allow_unknown=allow_unknown)
            retry.attempts = attempts
            result = retry
        result.attempts = attempts
        if result.status == _verify.FALSE_SUCCESS:
            result.false_success_detected = True
        if result.takeover:
            takeover = True
            reason = reason or (result.reasons[0] if result.reasons else "人工接管")
        if not result.success and result.status == _verify.FALSE_SUCCESS:
            if escalate == TAKEOVER:
                tr = adapter.request_takeover("写操作核验连续失败: " + "; ".join(result.reasons), action)
                result.takeover = True
                takeover = True
                reason = reason or "写操作核验失败"
                if tr.handled:
                    result.status = TAKEOVER
                    result.success = True
                    result.reasons = list(result.reasons) + ["人工已接管并完成该步"]
            elif escalate == "abort":
                steps.append(result)
                break
        steps.append(result)
        if result.status == TAKEOVER and not result.success:
            break
        if result.status == _verify.UNKNOWN and not result.success and on_unknown == "halt":
            break
    return RunResult(steps=steps, takeover=takeover, takeover_reason=reason)
