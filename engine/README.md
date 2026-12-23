# engine

混合执行引擎源码（标准 MCP Server + TypeScript SDK）。计划模块（待补）：

- `snapshot/` — UIA 无障碍树 / DOM 紧凑快照与 token 预算裁剪
- `router/` — 结构化优先路由与失效判定
- `vision/` — 局部区域截图 + 稀疏视觉兜底
- `verify/` — 写操作核验状态机（防「假成功」）
- `guard/` — 最小权限 CDP、焦点隔离、权限档位、人工接管
- `mcp/` — MCP Server 入口
