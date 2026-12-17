# Can AI agents conduct open-ended AI research? Early evidence from two case studies

## Metadata

- ID：RA-007
- Authors：Peter Kirgis, Sayash Kapoor, Andrew Schwartz, Stephan Rabanser, David Africa, Konstantinos Voudouris, Viet Nguyen, Toby Pilditch, Magda Dubois, Harry Coppock, Cozmin Ududec, Nitya Nadgir, Matilda Orona, Tilman Bayer, Derrick Chan-Sew, Yue Ling, Abhishek Shetty, Helen Toner, Gillian Hadfield, Seth Lazar, Steve Newman, Shoshannah Tekofsky, Rishi Bommasani, Arvind Narayanan
- Year / Venue：2026，arXiv v2（v1 2026-07-29；v2 2026-08-07）
- Paper：https://arxiv.org/abs/2607.27191
- Tags：AI research automation, shadow evaluation, open-ended research, failure modes, evaluation
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 arXiv 摘要（v2）与公开元数据整理，未核对正文、评分标准与日志。

## TL;DR

“影子评估”：拿两篇尚未公开的 NeurIPS 2026 投稿的核心问题，让前沿 Agent 用 6 天和数千美元算力独立作答，由原论文作者评分。Agent 能自己把工程做完，却无法实质推进研究问题，两篇都被明确拒绝。

## 为什么收录

支持 Auto Research 的负面一手证据：会 engineering != 会 research。它提供了与 benchmark 分数不同的一类评估方法（shadow evaluation），也归纳了真实失败模式。

## 摘要级导读

- 动机：现有评估要么是狭窄可验证任务，要么是盲审 AI 论文（审稿质量不稳定），都不直接测“开放式 AI 研究能力”。
- 方法：shadow evaluation —— 原论文作者就自己未发表论文的中心开放式问题给 AI 输出打分。
- 设置：两篇未发表的 NeurIPS 2026 投稿；前沿 Agent 6 天 + 数千美元算力。
- 结果：Agent 无人工帮助完成全部工程，但不能实质回答研究问题；两位原作者明确判定不通过。第二个模型和 scaffold 的鲁棒性检查复现了这些失败。
- 五类失败模式：对可发表研究标准的判断差、对研究设计缺陷缺乏创造性回应、无法从死路有效回退、资源意识差、指令漂移。作者公开专家评审、问卷、agent repos 与 logs。

## 精读时重点质疑

1. 只有两篇、两个问题：样本代表性如何？评分者是否为原作者且非盲？会不会对“自己的研究思路”有偏？
2. 6 天、数千美元的预算与人类研究者相比如何？失败是因为预算不够还是能力/判断？
3. 五个 failure modes 是定性编码吗？编码者一致性与可复现性如何？
4. Shadow evaluation 与 peer review / 自动 benchmark 的比较：哪种更信效？评审本身可被挑战吗？
5. 在什么程度上是“当前 agent 能力不足” vs 研究品味、指令遵循等可工程化问题？

## Connections

- 自动研究系统：[RA-003 AI Scientist](ai-scientist-nature.md)、[RA-004 Co-Scientist](co-scientist-nature.md)
- 验证缺口综述：[RA-010](autonomous-research-agents-survey.md)
- 测量讨论：[RA-002](waiting-for-godel.md)、[RA-008](recursive-criticality.md)

## 下一步

读他们对评审标准、失败模式、预算和复现设计的说明，判断能否在个人项目里做小规模 shadow eval。
