# MCCE: A Framework for Multi-LLM Collaborative Search in Discrete Spaces with Similarity-Filtered Preference Learning

## Metadata

- ID：LS-003
- Authors：Nian Ran, Zhongzheng Li, Yue Wang, Qingsong Ran, Xiaoyuan Zhang, Shikun Feng, Richard Allmendinger, Xiaoguang Zhao
- Year / Venue：2026，ICML（arXiv 2510.06270v2；初版 2025-10-06）
- Paper：https://arxiv.org/abs/2510.06270
- Tags：co-evolution, collaborative search, LLM-SLM, reinforcement learning, multi-objective optimization, molecular design
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要（v2）与公开元数据整理，未核对正文、实验表格与代码。

## TL;DR

MCCE 把一个冻结的闭源 LLM 和一个可训练的轻量模型放进同一个搜索闭环：共享轨迹记忆、小模型用强化学习逐步吸收经验，两者共同做全局探索。作者把它称为协作共演化，强调不同于单向模型蒸馏。

## 为什么收录

大-小“共同学习”里少见的训练时闭环工作：大模型提供先验与探索，小模型通过可更新参数积累经验。它也是检验“到底是协同、还是蒸馏/更多推理”的试金石。

## 摘要级导读

- 问题：多目标离散优化（如分子设计）的组合空间庞大，进化算法易陷入局部最优；LLM 有先验但闭源模型不可更新，小开源模型可微调但缺通用知识。
- 方法：冻结闭源 LLM + 轻量可训练小模型；维护过去搜索轨迹的记忆；小模型用 RL 逐步改进；两者在全局探索中互补。
- 作者主张：与模型蒸馏不同，该过程通过“相互启发”提升双方能力；在多目标药物设计基准上取得 SOTA Pareto 前沿质量并持续优于基线。
- 版本注记：v2 标题加入 “Similarity-Filtered Preference Learning”，v1 题为 Multi-LLM Collaborative Co-Evolution。

## 精读时重点质疑

1. LLM 是冻结的，“提升双方能力”具体指 LLM 哪一部分提升？上下文记忆、提示还是只是联合系统表现？需要机制级证据。
2. “不同蒸馏”的比较是否控制相同数据、采样预算与候选评估次数？如果移除小模型 RL 或历史记忆，性能掉多少？
3. RL 奖励、偏好过滤与相似度项如何定义？是否会奖励 hack / 模式坍缩？
4. 只在药物设计的多目标离散优化上验证；对通用领域任务、其他模型家族的泛化如何？
5. 共享轨迹记忆的内容与检索成本？两个模型分别消耗多少 token/算力？和纯 LLM 多轮搜索的成本对比？

## Connections

- 综述的分类参照：[LS-001](lm-sm-domain-collaboration-survey.md)
- 双向迁移：[LS-004](dual-knowledge-transfer-qa.md)；同侪互教：[LS-005 CORE](core-cross-teaching.md)
- 持续学习的稳定性—可塑性问题：[CL-001](../continual-learning/lifelong-agent-roadmap.md)

## 下一步

核对“双向收益”的测量方法与消融；确认方法与 v1 版本的差异以及是否有外部独立复现。
