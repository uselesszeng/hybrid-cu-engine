"""基线 B：传统纯 CDP 逐步点击（回放模式）。

每一步：取整份 DOM 节点列表 → 按名称找元素 → 用 ``element.click()`` / 设值的方式执行 → 下一步。
与基线 A 的区别是读结构化清单而不是截图；与混合引擎的区别是**没有紧凑视图裁剪、没有预算、
没有核验、没有视觉兜底**：

- 画布里的卡片在 DOM 中没有名字 → 找不到 → 任务失败（不会升级到视觉）；
- 按钮无响应时 ``click()`` 仍然返回成功 → 假成功；
- 每步把整份原始 DOM 塞进上下文，Token 比紧凑视图高。

耗时与 token 为估算常量，非实测。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from baselines import ReplayEnv, make_result, run_all  # noqa: E402
from engine import compact as _compact  # noqa: E402
from engine.interact import Action  # noqa: E402

MS_PER_STEP = 150             # 估算：一次 CDP 往返 + 小模型一轮
PROMPT_TOKENS_PER_STEP = 150  # 估算：指令 + 输出


def find_node_by_name(nodes: list[dict], target: str) -> dict | None:
    """传统做法：先精确匹配名称，再子串匹配；同优先级取文档顺序第一个。"""
    if not target:
        return None
    exact = [n for n in nodes if str(n.get("name") or "") == target]
    if exact:
        return exact[0]
    subs = [n for n in nodes if str(n.get("name") or "") and str(n["name"]) in target]
    return subs[0] if subs else None


class PureCDPRunner:
    name = "baseline-b-pure-cdp"

    def run(self, task: dict, env: ReplayEnv) -> dict:
        tokens = 0
        latency = 0
        steps = 0
        claimed_ok = True
        takeover = False
        errors: list[str] = []
        for step in task.get("steps") or []:
            kind = step.get("action", "click")
            if kind == "takeover":
                env.request_takeover(step.get("note") or "任务要求人工接管")
                takeover = True
                break
            snap = env.observe()
            tokens += env.raw_dom_tokens() + PROMPT_TOKENS_PER_STEP  # 整份原始 DOM，不裁剪
            latency += MS_PER_STEP
            steps += 1
            if kind in ("read", "observe"):
                continue
            node = find_node_by_name(snap.get("nodes") or [], step.get("target", ""))
            if node is None:
                claimed_ok = False
                errors.append(f"第 {steps} 步：DOM 中找不到名称为「{step.get('target')}」的元素")
                break
            action = Action(type=kind, ref=node.get("ref"), text=step.get("value"))
            outcome = env.perform(action)  # 传统做法：调用返回即认为成功
            if not outcome.ok:
                claimed_ok = False
                errors.append(f"第 {steps} 步：{outcome.error}")
                break
        return make_result(task, env, steps=steps, tokens=tokens, latency_ms=latency,
                           claimed_ok=claimed_ok, takeover=takeover, errors=errors)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="基线 B（纯 CDP）回放模式")
    ap.add_argument("--out", default=None, help="把 hce.results.v1 写到该路径")
    args = ap.parse_args(argv)
    results = run_all(PureCDPRunner())
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    from eval.judge import format_summary, judge_results
    print(format_summary(judge_results(results)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
