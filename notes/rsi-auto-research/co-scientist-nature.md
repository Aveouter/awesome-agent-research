# Accelerating scientific discovery with Co-Scientist

## Metadata

- ID：RA-004
- Authors：Juraj Gottweis, Wei-Hung Weng, Alexander Daryin, et al.
- Year / Venue：2026，Nature 655, 487–496（online 2026-05-19）
- Paper：https://www.nature.com/articles/s41586-026-10644-y
- DOI：10.1038/s41586-026-10644-y
- Tags：Co-Scientist, multi-agent, hypothesis generation, test-time compute, automated science, Gemini
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 Nature 论文摘要与 OpenAlex/Crossref 元数据整理，未核对正文、专家评估和实验材料。

## TL;DR

Google 的 Co-Scientist：基于 Gemini 的多 Agent 系统，用异步任务执行和“假设生成—评论—演化锦标赛”提升科研假设质量，并在三个生物医学场景给出可实验验证的候选。

## 为什么收录

Auto Research 的另一条路线：不自动写完整论文，而是聚焦假设生成；展示多 Agent、test-time compute 与裁判/锦标赛机制如何组合。

## 摘要级导读

- 设定：给定自然语言研究目标与已有科学证据，系统生成“可证明新颖”的研究假设供实验验证。
- 架构：multi-agent + asynchronous task execution，可按 test-time compute 扩展；tournament evolution process 做 self-improving hypothesis generation。
- 作者报告：自动评估显示，增加 test-time compute 持续提升假设质量。
- 验证领域：drug repurposing、novel-target discovery、解释 antimicrobial resistance；在急性髓系白血病中发现经 in vitro 验证的 drug-repurposing candidates 与协同组合疗法。

## 精读时重点质疑

1. “novel”“valid” 如何评审？自动评估与人类专家评估分别多少、是否独立、是否盲评？
2. 三个生物医学应用之外是否泛化？“domain-conditioned”限制在哪里？
3. 锦标赛中谁做 judge？会不会偏向可读、流行或迎合的假设？“self-improving hypothesis generation” ≠ 模型/研究能力 RSI。
4. test-time compute 的边际收益与总成本？与人类专家基线、单 LLM 基线如何比较？
5. in vitro 验证的规模、统计、可重复性？有无阴性结果被漏报？

## Connections

- 同类系统：[RA-003 The AI Scientist](ai-scientist-nature.md)
- 综述：[RA-009 AutoResearch AI](autoresearch-ai-survey.md)、[RA-010](autonomous-research-agents-survey.md)
- 多 Agent 评测与失败：[MA-001](../multi-agent/why-mas-fail.md)、[MA-002](../multi-agent/multiagentbench.md)
- 元认知：不确定性信号 [MC-003](../metacognition/uncertainty-as-active-signal-survey.md)

## 下一步

读系统设计中的 judge/prompt 与人类评估；记录其“验证”到底由谁、怎样完成。
