"""评测判分器：读取运行结果 JSON，输出课题要求的统一指标（确定性）。

输入（``hce.results.v1``）::

    {"schema": "hce.results.v1",
     "run": {"engine": "baseline-a", "model": "none", "budget": 24000},
     "results": [{"task_id": "W01", "platform": "web", "success": true, "false_success": false,
                  "steps": 2, "latency_ms": 1700, "tokens": 2902, "takeover": false,
                  "critical_writes": 2, "critical_false_success": 0, "risk_flags": ["form"]}]}

每个任务一条结果。``critical_writes`` / ``critical_false_success`` 可省略：省略时按
「写操作步数 = steps、若有假成功则计 1 条关键假成功」兜底。

输出（``hce.score.v1``）``summary`` 字段：

========================  ==========================================================
pass_rate                 任务通过率（success 为 true 的任务占比）
pass_rate_web / desktop   分平台通过率（没有任务时为 null）
avg_steps                 平均 LLM 交互轮次
avg_latency_ms / total   平均与累计端到端耗时
avg_tokens / total        平均与累计 Token
budget_violations         tokens 超过 run.budget（默认 24K）的任务数
false_success_rate        出现假成功的任务占比
critical_false_success_* 关键写操作假成功：条数 / 关键写操作总数 / 占比
takeover_accuracy         人工接管判断准确率（takeover 是否等于任务集 expected.takeover_required）
takeover_precision        接管精确率 / 召回率（分母为 0 时 null）
meets_target              pass_rate >= 0.9 且关键写操作零假成功
========================  ==========================================================

CLI::

    python -m eval.judge results.json [--tasks tasks/tasks.json] [--out score.json]
    python eval/judge.py results.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

SCHEMA_IN = "hce.results.v1"
SCHEMA_OUT = "hce.score.v1"
DEFAULT_BUDGET = 24000
TARGET_PASS_RATE = 0.9

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TASKS_PATH = os.path.join(os.path.dirname(_HERE), "tasks", "tasks.json")


def _round(x: float | None, nd: int = 4) -> float | None:
    if x is None:
        return None
    return round(x + 0.0, nd)


def _mean(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return (sum(values) / len(values)) if values else None


def _ratio(num: float, den: float) -> float | None:
    return (num / den) if den else None


def load_tasks(path: str | None = None) -> dict[str, dict[str, Any]]:
    """读取任务集并以 task_id 建索引。

    未指定路径且默认路径不存在 → 返回空字典（接管准确率退化为 null）；
    显式指定的路径不存在 / 不是合法任务集 → 抛出带说明的异常，不静默吞掉。
    """
    p = path or DEFAULT_TASKS_PATH
    if not os.path.exists(p):
        if path:
            raise FileNotFoundError(f"任务集文件不存在：{p}")
        return {}
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list):
        raise ValueError(f"任务集格式不正确（缺少 tasks 列表）：{p}")
    return {t["id"]: t for t in tasks if isinstance(t, dict) and "id" in t}


def _normalize(r: dict[str, Any], tasks: dict[str, dict[str, Any]], budget: int) -> dict[str, Any]:
    if not isinstance(r, dict) or not r.get("task_id"):
        raise ValueError(f"结果记录缺少 task_id 或不是对象：{r!r}")
    task = tasks.get(r.get("task_id"))
    steps = int(r.get("steps") or 0)
    fs = bool(r.get("false_success"))
    cw = r.get("critical_writes")
    cw = int(cw) if cw is not None else steps
    cfs = r.get("critical_false_success")
    cfs = int(cfs) if cfs is not None else (1 if fs else 0)
    takeover_expected = r.get("takeover_expected")
    if takeover_expected is None and task is not None:
        takeover_expected = bool((task.get("expected") or {}).get("takeover_required"))
    takeover = bool(r.get("takeover"))
    return {
        "task_id": r.get("task_id"),
        "platform": r.get("platform") or (task or {}).get("platform"),
        "success": bool(r.get("success")),
        "false_success": fs,
        "steps": steps,
        "latency_ms": int(r.get("latency_ms") or 0),
        "tokens": int(r.get("tokens") or 0),
        "takeover": takeover,
        "takeover_expected": takeover_expected,
        "takeover_correct": (takeover == takeover_expected) if takeover_expected is not None else None,
        "critical_writes": cw,
        "critical_false_success": cfs,
        "budget_ok": int(r.get("tokens") or 0) <= budget,
        "risk_flags": r.get("risk_flags") or (task or {}).get("risk_flags") or [],
    }


def judge_results(results: dict[str, Any], tasks: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """对一份运行结果打分。纯函数，同输入同输出。"""
    tasks = tasks if tasks is not None else load_tasks()
    if not isinstance(results, dict) or not isinstance(results.get("results"), list):
        raise ValueError("运行结果必须是 {\"results\": [...]} 形式的对象（hce.results.v1）")
    run = (results or {}).get("run") or {}
    budget = int(run.get("budget") or DEFAULT_BUDGET)
    rows = [_normalize(r, tasks, budget) for r in (results or {}).get("results") or []]
    n = len(rows)
    passed = sum(1 for r in rows if r["success"])
    fs_tasks = sum(1 for r in rows if r["false_success"])
    cw = sum(r["critical_writes"] for r in rows)
    cfs = sum(r["critical_false_success"] for r in rows)
    tc = [r for r in rows if r["takeover_correct"] is not None]
    tp = sum(1 for r in tc if r["takeover"] and r["takeover_expected"])
    fp = sum(1 for r in tc if r["takeover"] and not r["takeover_expected"])
    fn = sum(1 for r in tc if not r["takeover"] and r["takeover_expected"])
    takeover_correct = sum(1 for r in tc if r["takeover_correct"])

    def _plat(p: str) -> float | None:
        sub = [r for r in rows if r["platform"] == p]
        return _round(_ratio(sum(1 for r in sub if r["success"]), len(sub))) if sub else None

    pass_rate = _ratio(passed, n)
    summary = {
        "n_tasks": n,
        "pass_rate": _round(pass_rate),
        "pass_rate_web": _plat("web"),
        "pass_rate_desktop": _plat("desktop"),
        "false_success_tasks": fs_tasks,
        "false_success_rate": _round(_ratio(fs_tasks, n)),
        "critical_writes": cw,
        "critical_false_success": cfs,
        "critical_false_success_rate": _round(_ratio(cfs, cw)),
        "avg_steps": _round(_mean([float(r["steps"]) for r in rows])),
        "avg_latency_ms": _round(_mean([float(r["latency_ms"]) for r in rows])),
        "total_latency_ms": sum(r["latency_ms"] for r in rows),
        "avg_tokens": _round(_mean([float(r["tokens"]) for r in rows])),
        "total_tokens": sum(r["tokens"] for r in rows),
        "budget": budget,
        "budget_violations": sum(1 for r in rows if not r["budget_ok"]),
        "takeover_accuracy": _round(_ratio(takeover_correct, len(tc))),
        "takeover_precision": _round(_ratio(tp, tp + fp)),
        "takeover_recall": _round(_ratio(tp, tp + fn)),
        "takeover_evaluated": len(tc),
        "meets_target": (pass_rate is not None and pass_rate >= TARGET_PASS_RATE and cfs == 0),
    }
    return {"schema": SCHEMA_OUT, "run": run, "summary": summary,
            "per_task": [{k: v for k, v in r.items()} for r in rows]}


def format_summary(score: dict[str, Any]) -> str:
    s = score["summary"]
    lines = [
        f"任务数 {s['n_tasks']}  通过率 {s['pass_rate']}  (web {s['pass_rate_web']} / desktop {s['pass_rate_desktop']})",
        f"关键写操作假成功 {s['critical_false_success']}/{s['critical_writes']}（{s['critical_false_success_rate']}）  含假成功的任务 {s['false_success_tasks']}",
        f"平均轮次 {s['avg_steps']}  平均耗时 {s['avg_latency_ms']} ms  平均 Token {s['avg_tokens']}  超预算任务 {s['budget_violations']}",
        f"人工接管准确率 {s['takeover_accuracy']}（精确率 {s['takeover_precision']} / 召回率 {s['takeover_recall']}，可评估 {s['takeover_evaluated']}）",
        f"达标（通过率≥{TARGET_PASS_RATE} 且关键写操作零假成功）: {'是' if s['meets_target'] else '否'}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="hybrid-cu-engine 评测判分器")
    ap.add_argument("results", nargs="?", help="运行结果 JSON（hce.results.v1）")
    ap.add_argument("--tasks", default=None, help="任务集 tasks.json（默认自动定位仓库内 tasks/tasks.json）")
    ap.add_argument("--out", default=None, help="把完整得分 JSON 写到该路径")
    args = ap.parse_args(argv)
    if not args.results:
        ap.print_help()
        return 2
    try:
        if not os.path.exists(args.results):
            raise FileNotFoundError(f"运行结果文件不存在：{args.results}")
        with open(args.results, encoding="utf-8") as f:
            results = json.load(f)
        score = judge_results(results, load_tasks(args.tasks))
    except (FileNotFoundError, ValueError, KeyError, json.JSONDecodeError) as e:
        print(f"判分失败：{e}", file=sys.stderr)
        return 2
    print(format_summary(score))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(score, f, ensure_ascii=False, indent=2)
            f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
