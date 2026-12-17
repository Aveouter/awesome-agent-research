# Waiting for Gödel: Do Self-Improving Agents Improve at Improving?

## Metadata

- ID：RA-002
- Authors：Anja Surina, Thomas Foster, Louis Kirsch, Edward Hughes
- Year / Venue：2026，arXiv（2026-12-03），29 页
- Paper：https://arxiv.org/abs/2612.06167
- Tags：recursive self-improvement, measurement, self-modification, agent harness, editor-target
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要（v1）与公开元数据整理，未核对正文、5 个模型、3 个基准的细节与图表。

## TL;DR

区分自我改进中的两个角色——修改者（editor）与被修改的 target。把“初始 editor”和“自修改后的 editor”放在同一 target 上比较，发现自修改普遍提升验证任务表现，但进化后的 editor 并不稳定地更会改。

## 为什么收录

这是“benchmark 分数提高 ≠ 越来越会改进”的直接测量框架，也是 2026-12 最新的一手反证；适合修正我们对 RSI 证据的标准。

## 摘要级导读

- 问题：RSI 是“系统变好，也让以后变好的能力更强”的反馈；只看加速的 benchmark 分数不足以识别 RSI。
- 方法：区分 editor 与 target；比较初始/自修改 agent 作为同一组 target 的 editor，量化其递归自我改进能力。
- 设置：对 agent harness 的自我修改，跨 5 个模型、3 个基准。
- 结果：自修改提高所有模型的验证任务表现；但演化后的 editor 并不稳定产生更好的修改（即使显式按 editor advantage 选择）；它们每次编辑生成的 token 更少。作者还发现一个简单的 prompt 改变会显著缩小先前工作报告的 evolved-editor 优势。

## 精读时重点质疑

1. “editor 与 target 配对”的具体实验设计、预算控制与选择规则是什么？“显式选择 editor advantage”是否引入选择偏差？
2. 5 个模型、3 个基准分别是什么？结果方差/种子稳定性如何？验证表现和最终表现差距多大？
3. prompt 改变缩小优势——是先前结果的实现细节问题，还是测量方法本身对 prompt 敏感？
4. “更少 token 每次编辑”是效率提高还是搜索不足？它和更会改进是两个概念。
5. 他们如何界定 “self-improved editor 更好”？是否控制了任务难度、编辑空间和评估成本？

## Connections

- 综述语境：[RA-001](rsi-survey.md)
- 正面对照：[RA-005 AIDE²](aide-squared.md)、[RA-006 HyperAgents](hyperagents.md)
- 其他反证：[RA-007](shadow-evaluations.md)、[RA-008](recursive-criticality.md)

## 下一步

精读测量协议：把 “editor×target 对照” 整理成一页可复用的 RSI 评测 checklist，再核对对先前工作的修正是否站得住。
