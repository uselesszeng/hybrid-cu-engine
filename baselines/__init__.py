"""两条对比基线的公共部分：Runner 接口 + 回放环境（ReplayEnv）。

回放模式不依赖真实浏览器 / 桌面：``fixtures/index.json`` 里每个任务的操作前 / 后快照对
就是「世界如何响应动作」的脚本。基线只负责「怎么决定动作」，环境负责「动作之后世界长什么样」，
并记录真实效果（``effect``）供判分器区分「真成功」和「假成功」。
"""
from __future__ import annotations

import copy
import json
import os
import re
from typing import Any, Protocol

from engine import compact as _compact
from engine.budget import estimate_json, estimate_screenshot_tokens
from engine.interact import Action, ActionOutcome, TakeoverResult

FIXTURES_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures")
DEFAULT_TASKS_PATH = os.path.join(os.path.dirname(FIXTURES_ROOT), "tasks", "tasks.json")


def _load_json(path: str) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_fixture_index(root: str = FIXTURES_ROOT) -> dict[str, Any]:
    return _load_json(os.path.join(root, "index.json"))


def load_tasks(path: str = DEFAULT_TASKS_PATH) -> dict[str, dict[str, Any]]:
    return {t["id"]: t for t in _load_json(path)["tasks"]}


def task_ids_with_fixtures(root: str = FIXTURES_ROOT) -> list[str]:
    """按 index.json 出现顺序返回有回放数据的任务 id（去重）。"""
    seen: list[str] = []
    for p in load_fixture_index(root)["pairs"]:
        if p["task_id"] not in seen:
            seen.append(p["task_id"])
    return seen


class Runner(Protocol):
    """所有引擎 / 基线统一接口：给一个任务和一个环境，返回判分器可读的结果记录。"""
    name: str

    def run(self, task: dict[str, Any], env: "ReplayEnv") -> dict[str, Any]: ...


class ReplayEnv:
    """用快照对回放的执行环境（实现 engine.interact.Adapter 协议）。"""

    def __init__(self, task: dict[str, Any], pairs: list[dict[str, Any]], root: str = FIXTURES_ROOT) -> None:
        self.task = task
        self.pairs = sorted(pairs, key=lambda p: p.get("order", 0))
        self.root = root
        index = load_fixture_index(root)
        screen = index.get("screen") or {"width": 1280, "height": 800}
        self.screen = (int(screen["width"]), int(screen["height"]))
        self._snapshots: dict[str, dict[str, Any]] = {}
        self.current = self._snap(self.pairs[0]["before"]) if self.pairs else {"nodes": []}
        self.cursor = 0
        self.effects: list[str] = []
        self.claimed: list[bool] = []
        self.takeover_requests: list[str] = []

    def _snap(self, rel: str) -> dict[str, Any]:
        if rel not in self._snapshots:
            self._snapshots[rel] = _load_json(os.path.join(self.root, rel))
        return self._snapshots[rel]

    @classmethod
    def for_task(cls, task_id: str, tasks_path: str = DEFAULT_TASKS_PATH,
                 root: str = FIXTURES_ROOT) -> "ReplayEnv":
        tasks = load_tasks(tasks_path)
        if task_id not in tasks:
            raise KeyError(f"tasks.json 中没有任务 {task_id}")
        pairs = [p for p in load_fixture_index(root)["pairs"] if p["task_id"] == task_id]
        return cls(tasks[task_id], pairs, root)

    # ---- Adapter 协议 ---------------------------------------------------------
    def observe(self) -> dict[str, Any]:
        return copy.deepcopy(self.current)

    def perform(self, action: Action) -> ActionOutcome:
        if self.cursor >= len(self.pairs):
            return ActionOutcome(False, "回放脚本已用尽，没有对应的后续快照")
        pair = self.pairs[self.cursor]
        self.cursor += 1
        self.current = self._snap(pair["after"])
        effect = pair.get("effect", "applied")
        self.effects.append(effect)
        ok = effect != "error"
        self.claimed.append(ok)
        return ActionOutcome(ok, None if ok else f"驱动报错（effect={effect}）")

    def request_takeover(self, reason: str, action: Action | None = None) -> TakeoverResult:
        self.takeover_requests.append(reason)
        return TakeoverResult(handled=True, note="回放模式：模拟人工已接管")

    # ---- 仅回放使用的辅助 -----------------------------------------------------
    def ground(self, name: str) -> tuple[int, int] | None:
        """模拟「完美视觉 grounding」：按名称找元素中心，找不到再找 visual_targets。

        目标文本里带「」时优先精确匹配引号内的名称（如「编辑」），避免被短名元素
        （如「用户」）抢先；否则取名称最长、面积最小的匹配。
        """
        if not name:
            return None
        target = str(name)
        quoted = re.findall(r"「([^」]+)」", target)

        def hits(nm: str) -> bool:
            if not nm:
                return False
            if quoted:
                return any(q == nm or q in nm for q in quoted)
            return nm == target or nm in target

        cands: list[tuple[tuple, tuple[int, int]]] = []
        for n in self.current.get("nodes") or []:
            nm = str(n.get("name") or "")
            if hits(nm):
                x, y, w, h = _compact._rect(n)
                if w > 0 and h > 0:
                    cands.append((self._rank(nm, quoted, w * h), (x + w // 2, y + h // 2)))
        for vt in self.current.get("visual_targets") or []:
            nm = str(vt.get("name") or "")
            if hits(nm):
                w, h = int(vt.get("width", 0)), int(vt.get("height", 0))
                cands.append((self._rank(nm, quoted, w * h),
                              (int(vt["x"]) + w // 2, int(vt["y"]) + h // 2)))
        return min(cands)[1] if cands else None

    @staticmethod
    def _rank(nm: str, quoted: list[str], area: int) -> tuple:
        if quoted:
            exact = 0 if nm in quoted else 1
            return (exact, area)
        return (-len(nm), area)

    def screenshot_tokens(self) -> int:
        return estimate_screenshot_tokens(*self.screen)

    def raw_dom_tokens(self) -> int:
        return estimate_json(self.current.get("nodes") or [])

    # ---- 真值 -----------------------------------------------------------------
    @property
    def truth_success(self) -> bool:
        """所有脚本步骤都被执行，且每步真实效果都不是 no_effect（blocked = 出现对话框，处理后可继续）。"""
        return (bool(self.pairs) and self.cursor == len(self.pairs)
                and all(e in ("applied", "blocked") for e in self.effects))

    @property
    def has_silent_failure(self) -> bool:
        return any(e == "no_effect" for e in self.effects)


def make_result(task: dict[str, Any], env: ReplayEnv, *, steps: int, tokens: int, latency_ms: int,
                claimed_ok: bool, takeover: bool = False, errors: list[str] | None = None) -> dict[str, Any]:
    """把「执行器说法」与「环境真值」合成一条判分器结果记录。"""
    truth = env.truth_success
    success = truth and claimed_ok
    false_success = claimed_ok and not truth
    writes = max(steps, 0)
    return {
        "task_id": task["id"],
        "platform": task["platform"],
        "success": success,
        "false_success": false_success,
        "steps": steps,
        "latency_ms": latency_ms,
        "tokens": tokens,
        "takeover": takeover,
        "critical_writes": writes,
        "critical_false_success": 1 if false_success else 0,
        "risk_flags": list(task.get("risk_flags") or []),
        "truth_success": truth,
        "claimed_ok": claimed_ok,
        "errors": errors or [],
    }


def run_all(runner: Runner, tasks_path: str = DEFAULT_TASKS_PATH, root: str = FIXTURES_ROOT) -> dict[str, Any]:
    """对一个 Runner 跑完所有有回放数据的任务，返回 hce.results.v1。"""
    results = []
    for tid in task_ids_with_fixtures(root):
        env = ReplayEnv.for_task(tid, tasks_path, root)
        results.append(runner.run(env.task, env))
    return {"schema": "hce.results.v1",
            "run": {"engine": runner.name, "model": "none", "mode": "replay", "budget": 24000},
            "results": results}
