# fixtures

操作前 / 操作后**配对快照**，用于 `engine/compact`、`engine/verify`、`engine/interact` 的测试和
两条基线的回放模式。全部是手工构造的沙盒数据（`sandbox.local` / 系统自带应用的典型结构），
不含任何真实账号、Cookie 或个人信息。

## 内容

| 配对 id | 任务 | 平台 / 来源 | 动作 | 真实效果 `effect` | 期望核验结论 |
|---|---|---|---|---|---|
| `web_search_type` | W01 | web / cdp | type | applied | verified（值包含输入） |
| `web_search_submit` | W01 | web / cdp | click | applied | verified（url / 标题 / 标签页变化） |
| `web_deep_dom_edit` | W04 | web / cdp | click | applied | verified（url 变化、新增表单） |
| `web_canvas_drag` | W06 | web / cdp | click（坐标） | applied（仅视觉可见） | **unknown**（自绘控件，需 L2） |
| `web_signup_silent` | W02 | web / cdp | click | **no_effect** | **false_success** |
| `web_delete_alert` | W12 | web / cdp | click | blocked（出现 alert） | verified（对话框可观测） |
| `web_alert_accept` | W12 | web / cdp | press | applied | verified（显式预期） |
| `web_docs_link` | W09 | web / cdp | click | applied | verified（新标签页） |
| `desktop_settings_toggle` | D04 | desktop / uia | click | applied | verified（Toggle 状态切换） |
| `desktop_notepad_type` | D01 | desktop / uia | type | applied | verified |
| `desktop_file_menu` | D10 | desktop / uia | click | applied | verified（新窗口 + 菜单项展开） |
| `desktop_save_as` | D10 | desktop / uia | click | applied | verified（显式预期 title_contains） |
| `desktop_rename_silent` | D03 | desktop / uia | click | **no_effect** | **false_success** |

`index.json` 是清单：每对给出 `before` / `after` 文件、`action`、`effect`、`expect_verdict`。
`tests/test_verify.py` 遍历全部配对核对 `expect_verdict`；`baselines/` 用它做回放。

## `effect` 的含义（回放环境的「真值」）

- `applied`：动作生效
- `no_effect`：执行器说成功，但世界没变（假成功的来源）
- `blocked`：动作引发了阻塞（如原生对话框），处理后才能继续
- `error`：驱动报错

## 快照里刻意放进去的「噪音」

为了让裁剪规则有东西可裁，几份快照里包含了真实页面常见的无用节点：

- 隐藏的菜单 / tooltip（`visible: false` 或 `offscreen: true`）及其子节点
- 与父节点同名同矩形的纯包裹 `div` / `Pane`（重复容器）
- 无名称的 `td` / `Pane` / `Separator`（无名非交互）
- 仅焦点变化（`web_signup_silent_*`）：点击只让焦点落到按钮上，不算生效证据

`web_canvas_before.json` 另带 `visual_targets`，描述只存在于像素里的目标（卡片位置），
供基线 A 模拟视觉 grounding 使用。

## 新增配对

1. 复制一对 before / after，改 `ref` 与字段
2. 在 `index.json` 追加一条，填好 `action`、`effect`、`expect_verdict`
3. `python -m unittest tests.test_verify -v` 会自动覆盖新配对
