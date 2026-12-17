# CORE: Collaborative Reasoning via Cross Teaching

## Metadata

- ID：LS-005
- Authors：Kshitij Mishra, Mirat Aubakirov, Martin Takac, Nils Lukas, Salem Lahlou
- Year / Venue：2026，arXiv v2（v1 2026-01-29；v2 2026-08-03）
- Paper：https://arxiv.org/abs/2601.21600
- Tags：cross-teaching, collaborative reasoning, multi-model training, diversity, reinforcement learning
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要（v2）与公开元数据整理，未核对正文、图表或训练代码。

## TL;DR

CORE 在训练时让多个模型“交叉教学”：先独立作答，再让失败模型收到成功同侪的提示进行 rescue；奖励同时考虑正确性、误差多样性以及成功被救回。实验对象是一对 3B+4B 的开源小模型。

## 为什么收录

训练时协同学习的方法样本：把“同侪成功”转成学习信号，而不是只靠教师蒸馏。它协同的是同规模小模型，不是大-小组合；作为方法对照与“同侪互教”设计参考收录。

## 摘要级导读

- 动机：不同 LLM 的推理错误互补——同一题上，一个用某种分解会成功，另一个会失败。
- 方法：两阶段。cold round 独立采样；contexted rescue round 给失败模型看成功同侪的 hint。组合奖励 = 正确性 + DPP 启发的多样性项（降低误差重叠）+ rescue bonus（成功救回加分）。
- 作者报告：四个推理数据集 GSM8K、MATH、AIME、GPQA；仅 1,000 条训练样本时，3B+4B 模型对 Pass@2 达 GSM8K 99.54%、MATH 92.08%，单模型训练为 82.50% 与 74.82%。较难数据：GPQA 77.34%（348 例）、AIME 79.65%（792 例）；训练时预算至多 1536 上下文 token、3072 生成 token。

## 精读时重点质疑

1. “3B+4B Pass@2” 与单模型训练的比较是否同预算？如果是两次采样的 Pass@2，需要同采样次数的 Pass@2 基线才公平。
2. 1,000 条训练样例就到 GSM8K 99.54%——训练/测试是否严格划分？有无 benchmark 污染？该结果在其他种子下是否重复？
3. diversity 项与 rescue bonus 的权重、消融；hint 的构造方式与信息量上限；若同侪都是错或犯同类错会怎样？
4. 该优化需要同时训练/更新两个模型吗？推理时成本多少？和单一大模型或蒸馏相比如何？
5. 只在 3B+4B 开源模型上验证；是否能推广到不同规模差、不同家族的模型？

## Connections

- 综述分类：[LS-001](lm-sm-domain-collaboration-survey.md)
- 相关：[LS-003 MCCE](mcce.md)、[LS-004 Dual Knowledge Transfer](dual-knowledge-transfer-qa.md)、[LS-002 Tandem](tandem.md)

## 下一步

核对 Pass@k 的公平比较设定、数据污染风险与消融；若做小规模复现，优先复现冷启动→rescue 两阶段。
