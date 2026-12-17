# Collaborative Enhancement of Large and Small Models for Question Answering via Dual Knowledge Transfer

## Metadata

- ID：LS-004
- Authors：Shaofei Wang, Yunan Liu, Xiaolan Tang, Wenlong Chen
- Year / Venue：2026，AAAI（Proceedings of AAAI 40(40), 33630–33638）
- Paper：https://ojs.aaai.org/index.php/AAAI/article/view/40652
- DOI：10.1609/aaai.v40i40.40652
- Tags：dual knowledge transfer, question answering, collaborative learning, distillation, reflection
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 AAAI 论文页面摘要与元数据整理，未核对正文、表格与附录。

## TL;DR

面向 QA 的双向知识迁移：小模型先给答案与置信度来提示大模型（small4large），大模型再通过蒸馏、判断和反思帮助小模型（large4small）；两步迭代让双方逐步互相增强。

## 为什么收录

“协同学习”的双向样本：既有大模型向小模型的知识下沉，也有小模型向大模型的反向信号。是 LS-001 向上/向下知识迁移分类的典型实例。

## 摘要级导读

- 观察：大模型 QA 与小模型 QA 之间存在互补现象。
- 迭代两步：i) small4large——小模型预测答案与置信度，作为提示加强大模型；ii) large4small——大模型通过蒸馏、judgment 与 reflection 增强小模型。
- 作者报告：在 5 个领域、8 个数据集上同时提升大模型与小模型的 QA 表现。

## 精读时重点质疑

1. “置信度”是否经过校准？若小模型置信度很差，提示是否会让大模型变差？有没有拒绝/权衡机制？
2. 小模型提示带来的增益，是否只是额外的 ensemble 或上下文信息？需要在相同 token 预算下对比。
3. 两阶段迭代的轮数、停止条件、成本如何？每轮用于小模型蒸馏的数据是否来自同一测试分布、是否存在泄漏？
4. 所谓“同时提升”是取每轮最佳结果还是最终轮？提升幅度与方差？只做抽取式 QA 还是生成式 QA？
5. 与经典双蒸馏、LLM-as-judge、self-refine 等方法的差别在哪里？新颖性是否足够？

## Connections

- 综述分类：[LS-001](lm-sm-domain-collaboration-survey.md)
- 推理时协同：[LS-002 Tandem](tandem.md)
- 共演化：[LS-003 MCCE](mcce.md)、[LS-005 CORE](core-cross-teaching.md)

## 下一步

核对 eight datasets 的具体组合、迭代轮数的消融以及置信度提示的增益来源。
