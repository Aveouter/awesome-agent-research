# Autonomous Research Agents: A Survey of AI Scientists and the Verification Gap

## Metadata

- ID：RA-010
- Authors：Tianyu Ding, Aditya Nannapaneni, Bingfan Liu, Ling Zhang
- Year / Venue：2026，arXiv（2026-06-29）
- Paper：https://arxiv.org/abs/2608.05179
- Tags：AI scientists, autonomous research agents, verification gap, audit, survey
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要与公开元数据整理，未核对正文、编码手册与附录。

## TL;DR

综述 35 篇（全文编码 26 条）自主研究 Agent 工作：可执行代码越来越常见，但可复现与可验证声明的 artifact 仍然稀缺；核心瓶颈不是能否完成研究任务，而是审稿者能否核查其声明。

## 为什么收录

给 Auto Research 一个“验证缺口”的实证化视角；与 RA-007 的 shadow evaluation 失败证据互相印证。

## 摘要级导读

- 范围：LLM agents 在科研生命周期的应用（ideation、literature search、experiment design/execution、analysis、manuscript drafting、review）。聚焦计算 AI/ML 研究。
- 筛选：125 个候选 → 纳入 35，全文编码 26 条（24 个可运行系统 + 2 篇研究/立场论文）。
- 七个 audit 维度：lifecycle stage、autonomy level、evaluation method、released artifacts、human-in-the-loop points、novelty verification、result-selection disclosure。
- 主要发现：24 个可运行系统中 83% 发布代码；38% 发布 seeds 或 execution traces；38% 报告任何 novelty verification 方法。9 个闭环 L4 系统中，7 个是机械重跑；1 个为作者自称、无外部检查；按其编码规则，没有 LLM-era 系统展示外部验证的 in-loop oracle。
- 贡献：编码语料、lifecycle×autonomy 地图、审计缺口分析、审稿向报告清单。

## 精读时重点质疑

1. 125→35 的筛选标准与编码者间可靠性？是否有 pre-registered protocol？
2. “L4 闭环”定义是什么？七个机械重跑与一个自称的归类是否准确？
3. “没有外部验证的 in-loop oracle” 是否过强？边缘案例如何被编码？
4. novelty verification 只要求“报告方法”，是否真正独立验证？38% 代表什么？
5. 对“verification gap”的解方是否有实证支持？提出的 reporting checklist 是否被任何系统实际采用？

## Connections

- 另一份 AutoResearch 综述：[RA-009](autoresearch-ai-survey.md)
- 系统与反证：[RA-003](ai-scientist-nature.md)、[RA-004](co-scientist-nature.md)、[RA-007](shadow-evaluations.md)
- 元认知/不确定性：[MC-003](../metacognition/uncertainty-as-active-signal-survey.md)

## 下一步

把七个 audit 维度与 RA-009 的五个评价维度合并成一张 “Auto Research 评估清单”，用于看新论文。
