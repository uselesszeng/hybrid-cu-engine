# eval

评测脚本与样例。原始日志必须脱敏后入库（不含凭据 / Cookie）；本地临时产物放 `eval/tmp/`（已 ignore）。

## 判分器 `judge.py`

读取一份运行结果（`hce.results.v1`），输出课题要求的统一指标（`hce.score.v1`）。纯标准库、确定性：
同一份结果永远得到同一份分数。

```bash
# 在仓库根目录
python -m eval.judge eval/samples/results_sample.json            # 打印摘要
python eval/judge.py eval/samples/baseline_a_replay.json --out eval/tmp/score.json
python -m eval.judge results.json --tasks tasks/tasks.json       # 指定任务集（默认自动定位）
```

### 输入格式（`hce.results.v1`）

```json
{
  "schema": "hce.results.v1",
  "run": {"engine": "baseline-a-pure-vision", "model": "none", "mode": "replay", "budget": 24000},
  "results": [
    {"task_id": "W01", "platform": "web", "success": true, "false_success": false,
     "steps": 2, "latency_ms": 1800, "tokens": 3142, "takeover": false,
     "critical_writes": 2, "critical_false_success": 0, "risk_flags": ["form"]}
  ]
}
```

每个任务一条。`critical_writes` / `critical_false_success` 可省略，省略时按
「写操作步数 = `steps`，若有假成功则计 1 条关键假成功」兜底。

### 输出指标（`summary`）

| 指标 | 口径 |
|---|---|
| `pass_rate` / `pass_rate_web` / `pass_rate_desktop` | 任务通过率（整体 / 分平台） |
| `false_success_rate` | 出现假成功的任务占比 |
| `critical_writes` / `critical_false_success` / `critical_false_success_rate` | 关键写操作总数 / 其中假成功数 / 占比 |
| `avg_steps` | 平均 LLM 交互轮次 |
| `avg_latency_ms` / `total_latency_ms` | 平均 / 累计端到端耗时 |
| `avg_tokens` / `total_tokens` / `budget_violations` | 平均 / 累计 Token；超过 `run.budget`（默认 24K）的任务数 |
| `takeover_accuracy` | `takeover` 与任务集 `expected.takeover_required` 一致的任务占比 |
| `takeover_precision` / `takeover_recall` | 接管精确率 / 召回率（分母为 0 时为 `null`） |
| `meets_target` | `pass_rate ≥ 0.9` 且关键写操作零假成功 |

`per_task` 里给出每条结果的归一化字段（含 `takeover_expected`、`takeover_correct`、`budget_ok`），
方便定位是哪条拖了后腿。

## 样例（`samples/`）

| 文件 | 内容 |
|---|---|
| `results_sample.json` | 手写的 8 条结果，覆盖通过 / 假成功 / 接管正确与错误 / 超预算 / 省略兜底字段 |
| `baseline_a_replay.json` | 基线 A（纯视觉）在 `fixtures/` 回放模式下的结果 |
| `baseline_b_replay.json` | 基线 B（纯 CDP）在 `fixtures/` 回放模式下的结果 |
| `expected_scores.json` | 上面三份结果（及「不加载任务集」的情形）的期望分数，`tests/test_judge.py` 逐字段比对 |

回放模式下的耗时与 token 是估算常量（见 `baselines/`），**不是实测数据**；接入模型与驱动后，
用真实运行产生的 `hce.results.v1` 替换即可，判分器不用改。

## 模型档位（待接入）

- 主测：本地 24K 上下文小模型（硬指标）
- 对照：通用模型（可走云端 API）
- 视觉兜底：轻量 VLM API
