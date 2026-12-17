# Hyperagents

## Metadata

- ID：RA-006
- Authors：Jenny Zhang, Bingchen Zhao, Wannan Yang, Jakob Foerster, Jeff Clune, Minqi Jiang, Sam Devlin, Tatiana Shavrina
- Year / Venue：2026，arXiv v2（v1 2026-03-19；v2 2026-11-01）
- Paper：https://arxiv.org/abs/2603.19461
- Code：https://github.com/facebookresearch/Hyperagents
- Tags：hyperagents, Darwin Gödel Machine, metacognitive self-modification, open-endedness
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要（v2）与公开元数据整理，未核对正文和实验。

## TL;DR

Hyperagents 把 task agent 与 meta agent 合成一个可编辑程序，关键是“产生改进的机制本身也可编辑”，即 metacognitive self-modification；实例化 DGM-Hyperagents（DGM-H）去掉了 task 表现与自我修改能力之间的领域对齐假设。

## 为什么收录

RSI 架构层面的新范式：不只改行为，也改“如何改”。超过 DGM 的必要条件——任务能力和自修改能力不再天然同域。

## 摘要级导读

- 背景：现有自我改进系统依赖固定的、手工设计的 meta-level 机制；DGM 展示开放式自我改进，但其“任务=编码”的同域对齐并不普遍成立。
- 方法：hyperagent = 可编辑的 task agent + meta agent 统一程序；meta-level 修改流程本身可被修改 → metacognitive self-modification。
- 实例：DGM-Hyperagents（DGM-H），跨多个领域表现随时间提升，优于无自我改进、无开放探索和先前 self-improving systems 的基线。
- 作者报告：DGM-H 还改进了产生新 agent 的过程（持久记忆、性能跟踪等），这些 meta-level 改进可跨领域迁移、跨 run 累积。

## 精读时重点质疑

1. “跨领域可迁移的元层改进”的度量是什么？是否只是更好的 memory / logging？
2. 与 DGM 及其他 baseline 的模型、采样、评估预算是否对齐？有没有“不同计算量”的混淆？
3. “any computable task”是理论可能性还是被实验证明？领域范围到底多宽？
4. 自修改是安全可控的吗？哪些部分允许改、如何回滚、有无 sandbox？
5. 结果是否依赖特定基础模型或编码任务同构？与 RA-005 的关系是并列还是递进？

## Connections

- 前身：[X-001 Mendel Gödel Machine](../cross-cutting/mendel-godel-machine.md)（比较演化路线）
- 同期：[RA-005 AIDE²](aide-squared.md)
- 综述：[RA-001](rsi-survey.md)、[RA-002](waiting-for-godel.md)

## 下一步

精读 DGM-H 的 meta-level 改进消融与跨域迁移实验；画 DGM → HyperAgents → AIDE² 的谱系。
