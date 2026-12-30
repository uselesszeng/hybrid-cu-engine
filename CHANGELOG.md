# Changelog

本文件记录项目的所有重要变更，格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [Unreleased]

### Added

- 判分器、两条基线回放与样例分数，更新文档
- 实现 L0 紧凑视图、24K 预算器、写操作核验与动作编排
- 新增 30 个 Web/Desktop 基准任务与操作前后快照配对
- 登记备选课题 5.1 的 CNB 主仓与 GitHub 镜像地址，进展文档补充报名与备选情况
- 项目进展文档 docs/progress.md：报名状态、仓库镜像、阶段节点与下一步
- 备选课题 5.1 独立仓库（事件驱动 Personal Agent）与 GitHub 镜像地址登记

### Fixed

- 自动编号快照改按序列对齐核验，修复任意位置插入误判与嵌套 children 父链丢失（现象：自动编号快照 6 个可见元素在第 4 位插入可见按钮、或仅 2 个元素顶部插入，无效点击仍判 verified；真实 type / 开关切换伴随顶部插入时被判 false_success，驱动被重复调用 2 次并升级人工接管；来源不带 ref 且用嵌套 children 时父链丢失，隐藏父节点的菜单项以 actionable 进入 L0 视图、depth 全为 0；操作后元素全部被裁掉时判 verified；根因：ref_drift 的阈值与 len(common) < 3 只覆盖插入点靠近顶部且元素较多的情形，隐式检查在漂移检测之前按 ref 取操作后元素；_flatten 在赋 ref 之前就用 node.get("ref") 作为子节点父引用；verify_write 未检查操作后视图是否为空；引入来源：commit cc4dca9（第二轮修复，rebase 前 c555bf7）与 commit 42486ff（最小可跑版本））
- 判分器对缺失文件与非法字段给出明确提示，同步文档与实现（现象：判分器对显式指定的缺失任务集路径静默返回空、对缺 task_id 的结果记录抛裸异常；baselines / fixtures / tasks / engine 的 README 与实现不一致（接管描述、canvas 配对动作、expect 键枚举、已知限制缺失）；根因：load_tasks 对显式路径不区分「默认路径不存在」与「指定路径不存在」；judge_results 未校验输入形状；实现修改后文档未同步；引入来源：commit b6a1153（判分器与基线回放））
- 修复自动 ref 漂移误判、takeover 送驱动、滚动误判假成功、预期已满足误判与密码明文（现象：无 ref 快照插入隐藏节点后编号整体漂移，无效点击被判 verified；takeover 动作被送给驱动；仅滚动被判假成功并升级人工接管；预期在操作前已成立仍判 verified；密码框明文进入 L0 视图；父容器无几何信息连带裁掉可见子节点；某步 unknown 后仍继续执行写操作；根因：_assign_refs 在裁剪前编号且核验无漂移检测；execute_action 未识别 takeover 类型；scroll 列入 WRITE_ACTIONS；显式预期只检查操作后快照；normalize 未识别 type=password / IsPassword；可见性把「无几何信息」等同于「面积为 0」；run_actions 对 unknown 无停止策略；引入来源：commit 42486ff（最小可跑版本））

### Internal

- docs: 修正 README 快照样例平台计数为 Web 8 + Desktop 5
- docs: 纳管课题 5.2 创空间演示页源码并统一预研口径
- CHANGELOG、NOTICE 与提案残留口径修正为预研项目（已报名，等待初筛）

- README 与进展文档口径修正为课题 5.2 预研项目（已报名，等待初筛）
- rebase reword 补齐 fix 提交四段（推送前改写 cc4dca9 / bafba0b 两条 fix 提交的 commit message，代码树不变）
- 修正 README 镜像链接并回填审查轮次哈希
