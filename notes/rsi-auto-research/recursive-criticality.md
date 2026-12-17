# Recursive Criticality of AI Self-Improvement

## Metadata

- ID：RA-008
- Authors：Mikhail Burtsev
- Year / Venue：2026，arXiv（2026-08-31）
- Paper：https://arxiv.org/abs/2609.00137
- Code：https://github.com/burtsev/recursive-criticality-ai
- Tags：recursive self-improvement, dynamics, recursive reproduction number, theory, R&D automation
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要与公开元数据整理，未核对模型假设、参数估计与模拟。

## TL;DR

用一个类似流行病学再生数的 R_AI 模型，把自我放大写成“递归反馈强度 / 研究进展变难速度”的比值：R_AI>1 时改进跨周期复合，<1 时衰减；是否超临界不必然对应某个能力水平。

## 为什么收录

给 RSI 提供宏观动态学视角：应测的不是 benchmark 加速，而是“每一份研究能力提升是否让下一份提升更容易”。与 RA-002 的微观测量互补。

## 摘要级导读

- 模型：AI 能力增长率取决于 baseline research productivity、递归反馈强度、研究进展变难的速度。
- 核心量：recursive reproduction number R_AI，比较反馈强度与研究变难速度。
  - R_AI > 1：改进效果跨开发周期放大（self-amplifying）。
  - R_AI < 1：跨周期衰减。
- 阈值不依赖某个模型能力水平：可在加速可见之前进入超临界；也可能快速增长但没有自我放大。
- baseline productivity 高只让进步更快，不改变是否超临界；development-cycle duration 是放大的限制时间尺度。
- 多研究参与者：跨组织共享改进可能让整个生态超临界，即使每个个体都亚临界。研究变难可结束超临界期。

## 精读时重点质疑

1. 模型假设（时滞、可测变量、比例关系）是否过于简化？R_AI 的各个分项可观测吗？
2. 这是概念模型/模拟还是用真实数据估计？数据来源与不确定性如何？
3. “capability 提升”如何定义？用了哪些指标做 simulation/illustration？
4. 多元生态模型的政策含义（开放科学、共享）是否稳健？有没有实证反例？
5. 它与 RA-001 的 evaluator/hierarchy、RA-002 的测量是什么关系——竞争框架还是互补？

## Connections

- 综述理论线：[RA-001](rsi-survey.md)
- 测量与反证：[RA-002](waiting-for-godel.md)、[RA-007](shadow-evaluations.md)
- 方向雷达：[RSI 与 Auto Research](../../research/rsi-auto-research.md)

## 下一步

把 R_AI 的四个组成量抄成一页，并记录每个量当前有什么经验代理。另查是否已经通过 NeurIPS 2026 评审（arXiv 页面/会议页）。
