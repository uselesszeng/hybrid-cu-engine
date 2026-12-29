# bench

Web + Desktop 混合评测基准（目标 15–30 个任务）。要求对齐赛题：

- 覆盖：常规表单、复杂 DOM、局部 Canvas / 自绘 UI、多标签跳转、弹窗异常、跨桌面 / 网页协作
- 每个任务固定初始状态、明确完成判据、支持一键重置
- 以自建沙盒页为主 + 合规公开场景，便于评审复现
- 不含真实账号凭据 / Cookie

任务定义（30 个，15 Web + 15 Desktop）已落在 [`tasks/tasks.json`](../tasks/tasks.json)，schema 与判分口径见
[`tasks/README.md`](../tasks/README.md)；操作前 / 后快照配对见 [`fixtures/`](../fixtures/)。
本目录后续放沙盒页面与一键重置脚本（#6）。
