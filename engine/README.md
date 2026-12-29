# engine

混合执行引擎源码。当前为**最小可跑版本的 Python 核心**（纯标准库、确定性、不调用模型），
用快照 JSON 做输入输出；真实驱动（CDP / UIA）、MCP Server 与 TypeScript SDK 在后续 issue 接入，
接入时只需实现 `interact.Adapter` 协议并注入。

| 模块 | 干什么 | 对应 issue |
|---|---|---|
| `compact.py` | L0 紧凑结构化视图：归一化 UIA / CDP 两种快照，裁掉不可见、重复容器、无名非交互节点；输出 `ref / role / name / value / 坐标 / 可操作性` | #10 |
| `budget.py` | 24K token 预算器：确定性 token 估算，按「系统提示 > 当前任务 > 最近观察 > 工具 schema」分配，超预算逐级降级且不截断 ref | #10 |
| `verify.py` | 写操作后置核验：操作前快照 + 操作 + 操作后快照 → `verified / false_success / unknown` 与原因 | #12 |
| `interact.py` | 统一读 / 写动作抽象（`Action`）+ 核验编排（`execute_action` / `run_actions`），适配器可注入；假成功自动重试并升级人工接管，unknown 标记需 L2 | #12 #13 |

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
`fixtures/` 里有 Web / Desktop 两类真实结构的样例。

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
