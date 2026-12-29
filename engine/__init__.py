"""hybrid-cu-engine 最小可跑版本（纯 Python 标准库，确定性）。

- compact   L0 紧凑结构化视图（UIA / CDP 两种快照归一 + 裁剪）
- budget    24K token 预算器
- verify    写操作后置核验（verified / false_success / unknown）
- interact  统一动作抽象 + 核验编排（适配器注入）
"""
