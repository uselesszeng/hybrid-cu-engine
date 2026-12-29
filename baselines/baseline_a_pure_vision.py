"""基线 A：纯视觉截图循环（回放模式）。

每一步：截全屏 → 视觉模型在图上找目标 → 按坐标点击 / 输入 → 下一步。
不看控件清单，也**不做写操作核验**（「点了就算成功」），因此：

- 遇到 DOM 没有名字的自绘内容（看板卡片）仍能靠图找到 → 结构化做不到的它能做；
- 遇到按钮无响应（``effect = no_effect``）会直接宣称完成 → 假成功；
- 每步都要为整张截图付 token，平均 Token 远高于结构化路线。

回放中「视觉 grounding」由 :meth:`ReplayEnv.ground` 模拟为完美定位，只用于对比
**决策方式**（是否核验、每步信息量）带来的差异，不代表真实视觉模型精度。
耗时与 token 为估算常量，非实测。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from baselines import ReplayEnv, make_result, run_all  # noqa: E402
from engine.interact import Action  # noqa: E402

MS_PER_STEP = 900            # 估算：截图 + 视觉模型一轮
PROMPT_TOKENS_PER_STEP = 120  # 估算：指令 + 坐标输出


class PureVisionRunner:
    name = "baseline-a-pure-vision"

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
            # 1) 截全屏并「看」
            tokens += env.screenshot_tokens() + PROMPT_TOKENS_PER_STEP
            latency += MS_PER_STEP
            steps += 1
            if kind in ("read", "observe"):
                continue  # 看一眼就算读完，不再动作
            # 2) 在图上找目标（回放里用 ground 模拟）；按键类动作不需要定位
            if kind == "press":
                coords = (0, 0)
            elif step.get("x") is not None and step.get("y") is not None:
                coords = (int(step["x"]), int(step["y"]))
            else:
                coords = env.ground(step.get("target", ""))
            if coords is None:
                claimed_ok = False
                errors.append(f"第 {steps} 步：视觉未找到目标「{step.get('target')}」")
                break
            action = Action(type=kind, x=coords[0], y=coords[1], text=step.get("value"))
            if kind == "drag" and isinstance(step.get("to"), dict):
                action.text = None
            # 3) 盲目执行，不核验
            outcome = env.perform(action)
            if not outcome.ok:
                claimed_ok = False
                errors.append(f"第 {steps} 步：{outcome.error}")
                break
        return make_result(task, env, steps=steps, tokens=tokens, latency_ms=latency,
                           claimed_ok=claimed_ok, takeover=takeover, errors=errors)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="基线 A（纯视觉）回放模式")
    ap.add_argument("--out", default=None, help="把 hce.results.v1 写到该路径")
    args = ap.parse_args(argv)
    results = run_all(PureVisionRunner())
    text = json.dumps(results, ensure_ascii=False, indent=2)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text + "\n")
    from eval.judge import format_summary, judge_results
    print(format_summary(judge_results(results)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
