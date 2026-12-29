# Changelog

本文件记录项目的所有重要变更，格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [Unreleased]

### Added

- 判分器、两条基线回放与样例分数，更新文档
- 实现 L0 紧凑视图、24K 预算器、写操作核验与动作编排
- 新增 30 个 Web/Desktop 基准任务与操作前后快照配对
- 登记备选课题 5.1 的 CNB 主仓与 GitHub 镜像地址，进展文档补充报名与备选情况
- 参赛进展文档 docs/progress.md：报名状态、仓库镜像、阶段节点与下一步
- 备选课题 5.1 独立仓库（事件驱动 Personal Agent）与 GitHub 镜像地址登记

### Fixed

- 判分器对缺失文件与非法字段给出明确提示，同步文档与实现（现象：判分器对显式指定的缺失任务集路径静默返回空、对缺 task_id 的结果记录抛裸异常；baselines / fixtures / tasks / engine 的 README 与实现不一致（接管描述、canvas 配对动作、expect 键枚举、已知限制缺失）；根因：load_tasks 对显式路径不区分「默认路径不存在」与「指定路径不存在」；judge_results 未校验输入形状；实现修改后文档未同步；引入来源：commit b6a1153（判分器与基线回放））
- 修复自动 ref 漂移误判、takeover 送驱动、滚动误判假成功、预期已满足误判与密码明文（现象：无 ref 快照插入隐藏节点后编号整体漂移，无效点击被判 verified；takeover 动作被送给驱动；仅滚动被判假成功并升级人工接管；预期在操作前已成立仍判 verified；密码框明文进入 L0 视图；父容器无几何信息连带裁掉可见子节点；某步 unknown 后仍继续执行写操作；根因：_assign_refs 在裁剪前编号且核验无漂移检测；execute_action 未识别 takeover 类型；scroll 列入 WRITE_ACTIONS；显式预期只检查操作后快照；normalize 未识别 type=password / IsPassword；可见性把「无几何信息」等同于「面积为 0」；run_actions 对 unknown 无停止策略；引入来源：commit 42486ff（最小可跑版本））
