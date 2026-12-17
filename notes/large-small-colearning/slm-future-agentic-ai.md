# Small Language Models are the Future of Agentic AI

## Metadata

- ID：LS-007
- Authors：Peter Belcak, Greg Heinrich, Shizhe Diao, Yonggan Fu, Xin Dong, Saurav Muralidharan, Yingyan Celine Lin, Pavlo Molchanov
- Year / Venue：2026，arXiv v3（初版 2025-06-02；v3 2026-09-22），position paper
- Paper：https://arxiv.org/abs/2506.02153
- Resources：https://research.nvidia.com/labs/lpr/slm-agents
- Tags：small language models, agentic AI, position paper, heterogeneous agent systems, cost
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要（v3）与公开元数据整理；这是立场论文（value statement），不是实验论文。

## TL;DR

NVIDIA 作者的立场论文：多数 Agent 调用是重复、窄域、低变化的任务，SLM 足够强、更合适且更经济；需要通用对话时，多模型异质 Agent 系统是自然形态。

## 为什么收录

给“大小模型协同学习”提供问题动机与经济视角：为什么要把小模型推到前台，以及何时用异质模型组合。需要注意它是立场论证，不是已证实的经验结论。

## 摘要级导读

- 论点：许多 agentic 场景只是重复执行少数专门任务，SLM 在这些调用上更合适、更经济；因此 SLM 是 agentic AI 的未来。
- 论据：当前 SLM 能力、agentic 系统的常见架构、模型部署经济性。
- 承认需要通用对话能力时，异质 agentic 系统（调用多个不同模型）是自然选择。
- 提出 LLM-to-SLM agent conversion algorithm，并讨论采用 SLM 的障碍。
- 作者公开征集回应并承诺公开 correspondence。

## 精读时重点质疑

1. 这是立场论文：经济性/能力论证的证据基础是什么？有没有对照数据？
2. “大多数 Agent 调用是窄域、重复”这一前提是否对科研 Agent 等长程复杂任务成立？
3. LLM-to-SLM agent conversion 的算法细节、何时会失败？
4. 如果强模型持续降价，“SLM 更经济”的结论是否仍成立？
5. 异质系统如何路由、如何共享上下文、如何保证可靠性？与 LS-001 的分类如何对应？

## Connections

- 综述：[LS-001](lm-sm-domain-collaboration-survey.md)
- 推理时协同：[LS-002 Tandem](tandem.md)
- 领域小模型：[LS-006 Sumeru-4B](sumeru-4b.md)

## 下一步

把它当作“要反驳的立场”来读：列出至少三条同意、三条不同意，并回到 LS-001 找证据。
