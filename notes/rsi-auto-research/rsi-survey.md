# Recursive Self-Improvement in AI: From Bounded Self-Refinement to Autonomous Research Loops

## Metadata

- ID：RA-001
- Authors：Mingguang Chen, Licheng Wang, Bo Qu
- Year / Venue：2026，arXiv v2（v1 2026-07-08；v2 2026-09-06），44 页
- Paper：https://arxiv.org/abs/2607.07663
- Tags：recursive self-improvement, self-refinement, survey, evaluation, verification, safety
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要（v2）与公开元数据整理，未核对 1,250 篇文献的筛选方法、图表与正文。

## TL;DR

RSI 综述：用“改什么（行为 / 策略 / 评估器 / 研究过程）”和“闭环程度（人在环内到完全闭环）”两轴整理 1,250 篇 2024–2026 文献；把可收敛的 bounded self-refinement 与开放式 RSI 区分开，并把评估器设计放到中心。

## 为什么收录

RSI 方向的锚点综述：给出术语、两轴地图、自评估信号层级与失败模式，也指出“治理级测量”是最空白的部分。

## 摘要级导读

- 调研 1,250 篇 arXiv 论文（2024–2026），批评 self-refine/self-reward/self-play/self-evolve 等词混用。
- 两轴：系统改进什么（deployment 行为、训练中的 policy、evaluator、research process itself）× loop closure 程度（human-in-the-loop 到 fully closed）。
- 单独划出 self-evaluation 类别：每个改进循环都假设某种信号能替代人类判断。
- 评估信号层级：形式化 verifier 最强，process reward model、verifier、rubric、meta-evaluation 等依次，intrinsic self-assessment 最弱；自改进强度与这个层级相关，违背它会产生 self-confirming loops、model/diversity collapse。
- 阻断完全闭环的 “research direction-setting” 瓶颈，一半是 verification problem，一半是“什么值得被评估”的 prior problem（后者层级尚未覆盖）。
- 连接 RSI 理论极限、安全与治理；称 governance-grade measurement 是最欠研究的问题。

## 精读时重点质疑

1. 1,250 篇的检索、筛选和编码如何保证可复现？两轴分类的重叠与边界规则是什么？
2. 评估器层级是否真的按可靠度排序？形式化 verifier 也会被 reward hacking；“strength tracks hierarchy” 是相关还是因果？
3. 对“开放 RSI”的定义是否过严或过宽？与 Auto Research、自我修改 harness、continual learning 的边界？
4. “governance-grade measurement” 的具体指标是什么？谁有能力强制披露？
5. 综述有无系统整理反证与失败案例，还是偏向正面结果？

## Connections

- 测量与反证：[RA-002 Waiting for Gödel](waiting-for-godel.md)、[RA-007 shadow evaluation](shadow-evaluations.md)、[RA-008 Recursive Criticality](recursive-criticality.md)
- 自我修改系统：[RA-005 AIDE²](aide-squared.md)、[RA-006 HyperAgents](hyperagents.md)、[X-001 Mendel Gödel Machine](../cross-cutting/mendel-godel-machine.md)
- 自我纠错边界：[MC-004](../metacognition/self-correction-critical-survey.md)

## 下一步

先建“改什么 × 闭环程度”的 2×2 表，把 RA-002、RA-005、RA-006、RA-003、RA-004 填入；再记下每条评估信号属于哪一层级。
