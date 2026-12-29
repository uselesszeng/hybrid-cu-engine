# engine

混合执行引擎源码。当前为**最小可跑版本的 Python 核心**（纯标准库、确定性、不调用模型），
用快照 JSON 做输入输出；真实驱动（CDP / UIA）、MCP Server 与 TypeScript SDK 在后续 issue 接入，
接入时只需实现 `interact.Adapter` 协议并注入。

| 模块 | 干什么 | 对应 issue |
|---|---|---|
| `compact.py` | L0 紧凑结构化视图：归一化 UIA / CDP 两种快照，裁掉不可见、重复容器、无名非交互节点；输出 `ref / role / name / value / 坐标 / 可操作性` | #10 |
| `budget.py` | 24K token 预算器：确定性 token 估算，按「系统提示 > 当前任务 > 最近观察 > 工具 schema」分配，超预算逐级降级且不截断 ref | #10 |
| `verify.py` | 写操作后置核验：操作前快照 + 操作 + 操作后快照 → `verified / false_success / unknown` 与原因；显式 ref 按 ref 对齐，自动编号按 `(role, name)` 序列对齐 | #12 |
| `interact.py` | 统一读 / 写动作抽象（`Action`）+ 核验编排（`execute_action` / `run_actions`），适配器可注入；假成功自动重试并升级人工接管，unknown 标记需 L2 且默认停止后续步骤 | #12 #13 |

## 快照格式（`hce.snapshot.v1`，所有模块的公共输入）

```json
{
  "schema": "hce.snapshot.v1",
  "platform": "web",            // web | desktop
  "source": "cdp",              // cdp（DOM 可交互元素）| uia（无障碍树）
  "url": "…", "title": "…",     // web 必有 url；desktop 用 app + title
  "focused_ref": "@e1",         // 可选
  "dialog": {"type": "alert", "message": "…"},   // 可选：原生对话框
  "tabs": ["…"],                // 可选：web 标签页 url 列表
  "nodes": [                    // 扁平列表（parent / parent_ref）或嵌套 children 均可
    {"ref": "@e1", "role": "textbox", "name": "搜索关键词", "value": "", "x": 40, "y": 40,
     "width": 320, "height": 32, "visible": true, "enabled": true, "parent": "@e0"}
  ]
}
```

UIA 节点用 `control_type` / `patterns` / `offscreen` / `parent_ref` 字段，详见 `compact.py` 模块说明。
节点列表可以是扁平的（`parent` / `parent_ref` 指向父节点）或嵌套的 `children`，两种写法得到同一结果；
来源不带 `ref` 时，先按前序遍历给所有节点（含嵌套）赋临时 `@eN` 建父链，裁剪后对保留元素重新按文档顺序编号。
`fixtures/` 里有 Web / Desktop 两类真实结构的样例。

## 已知限制（如实）

- **自动编号快照的核验不按 ref 对齐，而按序列对齐**：来源快照不带 `ref` 时，紧凑视图按裁剪后的文档顺序编号，
  编号会随可见节点的插入 / 删除整体偏移。因此 `verify.py` 在自动编号模式下把前后元素序列按 `(role, name)`
  做序列对齐（`difflib.SequenceMatcher`），只有**对齐上的元素自身发生变化**（值 / 状态 / 是否可用 / 改名）
  或 URL / 标题 / 对话框 / 标签页 / 窗口集合变化才算生效证据；纯插入 / 纯删除不算（给 `unknown`）。
  覆盖范围：可见节点插在**任意位置**（含顶部、中部、只有 2 个元素的快照）都不会把无效操作判成 `verified`；
  真实生效的输入 / 开关切换不会因无关插入被判假成功。局限：`replace` 段里同角色同矩形的元素被视为
  「同一元素改名」，同名的相邻元素可能被错位对齐；`focus_ref` / `element_gone` / `element_present` 里的 ref
  会先经对齐转换再比较，**自动编号快照下不要用 ref 写显式预期**。根本解法是驱动层提供稳定 ref
  （CDP `backendNodeId` / UIA `RuntimeId`）。
- **密码 / 敏感值不进视图**：`type=password`、UIA `IsPassword`、显式 `sensitive` 的节点 `value` 固定遮蔽为 `••••`；
  对已有内容的敏感输入框做 `type` 核验只能给 `unknown`。
- **scroll / hover 不核验**：它们不改变状态，由驱动执行后直接记为 `read`，不触发重试与人工接管。
- **预期在操作前已成立**：显式预期全部满足、但在操作前快照上也全部成立且快照无变化时，返回 `unknown`
  （`already_satisfied = true`），不会被判为 `verified`。
- **unknown 之后默认停止**：`run_actions(on_unknown="halt")`（默认）在某步 `unknown` 后**不再执行后续任何步骤**
  （含 read / scroll / takeover）；需要继续可传 `on_unknown="continue"`。
- **操作后无可观测元素**：操作后快照为空或元素全部被裁掉时判 `unknown`，不会把「元素全部消失」当成生效证据。

## 最小示例

```python
from engine import compact, verify
from engine.interact import Action, run_actions

view = compact.compact(snapshot)                       # L0 紧凑视图
verdict = verify.verify_write(before, Action("click", "@e2").to_dict(), after)
assert verdict["status"] in {"verified", "false_success", "unknown"}
result = run_actions(adapter, [Action("type", "@e1", "键盘"), Action("click", "@e2")])
```

## 后续（待 Mentor 确认边界后）

- `router/` — L1 失效判定（定位失败 / 自绘 / 核验失败 → 触发 L2）
- `vision/` — 局部区域截图 + 稀疏视觉兜底
- `guard/` — 最小权限 CDP、焦点隔离、权限档位、人工接管
- `mcp/` — MCP Server 入口（TypeScript SDK 形态见 #14）
