# Sumeru-4B: Pushing the Frontier of Scientific Reasoning at 4B Scale

## Metadata

- ID：LS-006
- Authors：Shengji Tang, Haonan He, Yichen Jiang, Weihao Lin, Fangchen Yu, Wenlong Zhang, Shufei Zhang, Wanli Ouyang, Bo Zhang, Peng Ye
- Year / Venue：2026，arXiv（2026-12-14）
- Paper：https://arxiv.org/abs/2612.22238
- Tags：small language model, scientific reasoning, on-policy distillation, reinforcement learning, multi-teacher distillation
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要与公开元数据整理（2026-12-17 快照）；摘要未报告具体数值结果，未核对正文。

## TL;DR

一个 4B 科学推理小模型：先用“熵正则 on-policy 蒸馏”（ER-OPD）把证明微调模型的行为转回学生并保留探索所需的预测不确定性，再用领域 RL 教师做多教师 on-policy 蒸馏（MOPD）。

## 为什么收录

“多教师/大模型 → 领域小模型”的下行知识迁移新样本。它面对小模型后训练的两个具体症结：SFT 后的低熵限制 RL 探索，以及领域专精教师会损害其他学科。

## 摘要级导读

- 目标：把科学推理推到 4B 规模；作者称前沿科学推理仍集中在 10B 以上的大模型，小模型在长链推导和跨学科问题上吃力。
- 发现的两个瓶颈：1) 用 SFT 加强复杂推理会锐化输出分布，限制后续 RL 探索；2) 用领域专精教师做 MOPD 会伤害其他学科。
- 方法：先做 proof-SFT，再把该模型冻结为教师，通过 ER-OPD 蒸馏回基座（对学生 top-k-plus-tail 熵做正则，保留预测不确定性）；从共享初始化分学科做 RL 得到数学、物理、化学生物、科学编码 4 个 4B 教师，再用 MOPD 合并；按各教师经验强项配提示，减少跨领域弱点迁移。
- 摘要未给出具体分数；结果数字与基准需回正文核对。

## 精读时重点质疑

1. 这里的教师也是 4B 级（领域 RL 教师），并非通常意义的“大语言模型”；它更适合作为小模型蒸馏与多教师组合的案例，不能用来说明“大→小”的规模差收益。
2. 论文摘要没有给出最终成绩；需要核对 benchmark 名称、是否与更大模型或闭源模型对比、以及数据泄漏控制。
3. ER-OPD 的熵正则会不会只是提升多样性而牺牲准确率？与其他保留探索的 RL 方案相比如何？
4. 多教师的权重、提示路由与 “off-domain weaknesses” 的控制如何验证？消融是否充分？
5. 计算成本、数据配比、教师数量对 4B 模型容量与最终表现的影响？

## Connections

- 综述语境：[LS-001](lm-sm-domain-collaboration-survey.md) 的 downward knowledge transfer
- 相关方法：[LS-003 MCCE](mcce.md)、[LS-005 CORE](core-cross-teaching.md)
- 小模型立场：[LS-007](slm-future-agentic-ai.md)

## 下一步

核对结果表、基线与评测；重点看 ER-OPD 熵正则和 MOPD 教师路由的消融。
