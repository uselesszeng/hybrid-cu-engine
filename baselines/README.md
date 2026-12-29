# baselines

两条对比基线，与混合引擎**同任务、同结果格式**（`hce.results.v1`，直接喂 `eval/judge.py`）。
当前为**回放模式**：不依赖真实浏览器 / 桌面，用 `fixtures/index.json` 里的操作前 / 后快照对
模拟「世界如何响应动作」。

```bash
python -m baselines.baseline_a_pure_vision --out eval/tmp/a.json
python -m baselines.baseline_b_pure_cdp  --out eval/tmp/b.json
```

| 基线 | 每步做什么 | 不做什么 | 回放中的表现 |
|---|---|---|---|
| **A 纯视觉** `baseline_a_pure_vision.py` | 截全屏 → 视觉找目标 → 按坐标点击 / 输入 | 不读控件清单；**不核验**；每步付整张截图的 token | 画布任务能做（靠图找）；按钮无响应时假成功；平均 token 是 B 的 3 倍以上 |
| **B 纯结构化** `baseline_b_pure_cdp.py` | 读整份 DOM / UIA 节点列表 → 按名称找元素 → 调用 click / 设值 | 不裁剪、不预算；**不核验**；没有视觉兜底 | 画布任务直接失败（DOM 里没有卡片）；按钮无响应时假成功；原生对话框看不见 |

回放的 10 个任务都不含 `takeover` 步骤，因此结果里 `takeover` 均为 `false`。若任务含 `takeover` 步骤，
两条基线都只调用 `request_takeover` 转交人工，不会对那一步执行写操作；接管准确率仍由判分器按
任务集 `expected.takeover_required` 逐任务比对。

## 公共部分 `__init__.py`

- `Runner` 协议：`run(task, env) -> result`
- `ReplayEnv`：实现 `engine.interact.Adapter`（`observe` / `perform` / `request_takeover`），
  并记录每步真实效果 `effect`，据此给出 `truth_success`（`applied` / `blocked` 都算有效推进，`no_effect` 不算）
- `make_result`：把「执行器说法」与「环境真值」合成判分记录 —— 执行器说完成但真值否 → `false_success = true`
- `run_all(runner)`：跑完所有有回放数据的任务（当前 10 个）

## 口径说明（如实）

- `MS_PER_STEP`、`PROMPT_TOKENS_PER_STEP`、截图 token 等是**估算常量**，不是实测；回放只能对比
  「决策方式」差异（是否核验、每步信息量、能否处理自绘 / 对话框），不能当作性能数据。
- 回放里的视觉 grounding 由 `ReplayEnv.ground()` 模拟为**完美定位**，不代表真实视觉模型精度。
- 只有 `fixtures/` 覆盖的 10 个任务能回放；其余 20 个任务要等沙盒页面与驱动接入（#6 #13 #14）。
