# Towards Harnessing the Collaborative Power of Large and Small Models for Domain Tasks

## Metadata

- ID：LS-001
- Authors：Yang Liu, Kejia Zhang, Bingjie Yan, Tianyuan Zou, Jianqing Zhang, Zixuan Gu, Xiangsen Chen, Jianbing Ding, Xidong Wang, Jingyi Li, Xiaozhou Ye, Ye Ouyang, Qiang Yang, Ya-Qin Zhang
- Year / Venue：2026，arXiv v2（初版 2025-04-24；v2 2026-06-28）
- Paper：https://arxiv.org/abs/2504.17421
- Resources：https://github.com/KejiaZhang-Robust/Awesome-LM-SM-Domain-Collaboration
- Tags：large-small collaboration, domain adaptation, knowledge transfer, privacy, survey
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要与公开元数据整理，未核对正文、分类案例和图表。

## TL;DR

综述把大模型与小模型的协同按信息流分成三类：LM→SM 的向下知识迁移、SM→LM 的向上知识迁移，以及推理时跨参与方的协同；并把它放在私有领域、跨参与方、隐私与资源受限的约束下讨论。

## 为什么收录

作为该方向的总图：先分清“谁向谁学、在何时交互”，再判断每篇方法落在哪一格、是否真的双向受益。它也提醒这个方向不只是蒸馏加速，而是数据隐私、模型安全、完整性与算力成本的多目标权衡。

## 摘要级导读

- 问题背景：大语言模型泛化强，但面向领域任务需要大量数据和算力；小模型更高效、更贴合领域，却缺少通用覆盖。协同可以让大模型适配私有领域。
- 范围：聚焦跨边界环境（cross-boundary），即模型和数据属于不同参与方，因而叠加数据隐私、模型安全、完整性与资源限制等约束。
- 主要分类：downward knowledge transfer（LM to SM）、upward knowledge transfer（SM to LM）、inference-time collaboration across parties。
- 作者把核心挑战归纳为多目标优化问题，并总结开放挑战与未来方向。

## 精读时重点质疑

1. 三类信息流的判别标准是什么？双向共演化（如 LS-003）和训练时同侪互教（LS-005）能放在这个 taxonomy 的哪里？
2. “向上知识迁移”的信号具体是什么——置信度、检索先验、失败样本还是 critique？它如何量化相对 LLM 自身能力的增量？
3. 把挑战写成多目标优化后，目标、约束与可测指标是什么？是概念框架还是有系统实验支撑？
4. “cross-boundary” 假设与同机构普通蒸馏的边界在哪里？综述是否遗漏同机构、无隐私约束的主流 KD 文献？
5. 检索截止时间、文献筛选流程与分类覆盖范围是否清楚？是否只覆盖私有领域适配？

## Connections

- 推理时协同：[LS-002 Tandem](tandem.md)
- 训练时共演化：[LS-003 MCCE](mcce.md)、[LS-005 CORE](core-cross-teaching.md)
- 双向迁移：[LS-004 Dual Knowledge Transfer](dual-knowledge-transfer-qa.md)
- 领域小模型：[LS-006 Sumeru-4B](sumeru-4b.md)、[LS-007 SLM position](slm-future-agentic-ai.md)

## 下一步

先读 taxonomy、挑战定义和开放问题三节；用三类信息流给 LS-002–LS-006 建一张对照表，标出每篇的“信息方向、学习信号、谁更新参数、成本口径”。
