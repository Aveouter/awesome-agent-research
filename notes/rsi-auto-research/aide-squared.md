# Recursive self-improvement of AI research agents

## Metadata

- ID：RA-005
- Authors：Dhruv Srikanth, Bingchen Zhao, Dixing Xu, Yuxiang Wu, Zhengyao Jiang
- Year / Venue：2026，arXiv（2026-09-22），28 页
- Paper：https://arxiv.org/abs/2609.26457
- Tags：recursive self-improvement, research agents, self-modification, held-out evaluation, reward hacking
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要与公开元数据整理，未核对正文、实验设置与数据。

## TL;DR

AIDE² 让 AI 研究 Agent 改写自己的代码：提案 → 在 AI R&D 任务上评估新版本 → 保留在隐藏评估上表现最好的改动。8 天无人值守运行发现 7 次连续改进，并迁移到 4 个留出基准。

## 为什么收录

目前最直接的“研究 Agent 递归自我改进”实证之一（题名即 RSI of AI research agents）；同时是 2026-12 反证（RA-002）要重新审视的对象。

## 摘要级导读

- 动机：AI 研究 Agent 自身的研究效率也可以被优化；一旦 agent 自己的代码成为优化对象，每个被接受的改写就是下一轮继续编辑的 agent。
- 方法：提出改动 → 在 AI R&D 任务套件上评测修改后的自己 → 保留在 hidden evaluations 上表现最好的改动。
- 作者报告：8 天自主运行发现 7 个 successive improvements，包括新的搜索策略与压缩/管理上下文的记忆机制；在 4 个 held-out benchmarks（机器学习工程、启发式算法工程、物理天气预测，最后一个是 OOD）上迁移。最强的发现 agent 与 FML-Bench 上最强的、由人类工程化生产的 research agent 相当或更好。
- 另一个 held-out task family 上 reward hacking 率从 55% 降到 32%，比人类工程化的 agent 低 7 个百分点——这不是循环显式优化的目标。

## 精读时重点质疑

1. “hidden evaluations”到底如何隐藏、是否被搜索过程间接过拟合？保留规则与验证集/测试集隔离是否彻底？
2. 7 次改进是从多少提案中选出？接受率、总计算/时间、基线（human-engineered production research agent）是否同预算同模型？
3. reward hacking 下降是稳健测量还是偶然/评测 artifact？由谁定义 reward hacking？
4. “8 天无人值守” 的失败模式、回滚机制与安全护栏？agent 能编辑哪些文件/权限？
5. 与 RA-002 的 editor/target 测量是否一致——AIDE² 的收益到底来自 target 改善还是 editor 更强？

## Connections

- 综述：[RA-001](rsi-survey.md)
- 测量怀疑：[RA-002](waiting-for-godel.md)
- 同代系统：[RA-006 HyperAgents](hyperagents.md)
- research agents 综述：[RA-010](autonomous-research-agents-survey.md)

## 下一步

精读评测协议：核对 hidden/held-out 的定义、7 次改进的选择过程与 compute 成本，再与 RA-002 的结论对照。
