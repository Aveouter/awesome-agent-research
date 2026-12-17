# Towards end-to-end automation of AI research

## Metadata

- ID：RA-003
- Authors：Chris Lu, Cong Lu, Robert Tjarko Lange, Yutaro Yamada, Shengran Hu, Jakob Foerster, David Ha, Jeff Clune
- Year / Venue：2026，Nature 651, 914–919（online 2026-03-25）
- Paper：https://www.nature.com/articles/s41586-026-10265-5
- DOI：10.1038/s41586-026-10265-5
- Tags：The AI Scientist, end-to-end research automation, peer review, scientific discovery
- Status：TO_READ（AI 摘要级导读已建，本人待阅读）
- Evidence level：abstract-only

> 本页只依据 Nature 论文摘要与 OpenAlex/Crossref 元数据整理，未核对方法、评审过程与补充材料。

## TL;DR

The AI Scientist：把研究想法、写代码、跑实验、画图分析、写整篇手稿和自评审串成端到端流水线。论文报告其生成手稿通过过一个顶会 workshop 的首轮评审。两种模式：人类模板聚焦模式与无模板开放探索模式。

## 为什么收录

Auto Research 的代表性论文（Nature 正式发表），把“AI 能不能做完整研究”从愿景变成可评估系统；也是后面影子评估反证与可重复性质疑的比较基线。

## 摘要级导读

- 端到端流水线：生成 research ideas → 写代码 → 运行实验 → 画图分析 → 撰写完整 manuscript → performs its own peer review。
- 两种设定：focused mode 使用人类提供的代码模板作为初始 scaffold；template-free open-ended mode 用 agentic search 做更广探索。两种都产生多样 ideas 并自动测试、报告、评估。
- 作者报告：一篇生成手稿通过某顶会一个接收率 70% 的 workshop 的第一轮同行评审。
- 作者也提到风险：给同行评审系统增压、给文献增加噪声。

## 精读时重点质疑

1. “通过 workshop 首轮评审” 是具体情况如何？审稿是否为盲审、是 AI 自评审还是外部评审、可否重复？距离主会接收还有多远？
2. 生成论文的想法和执行质量、novelty、正确性如何测量？有没有独立的人类专家盲评与对照？
3. 会否读取/记忆既定 benchmark 或文献？有泄漏控制吗？
4. 成本、失败率、运行时间与复现依赖是什么？“自评审”是否作为选择信号造成自证循环？
5. Nature 版本与早期 arXiv 版本（The AI Scientist）的差异；哪些结果经同行评审后强化或撤回？

## Connections

- 后续系统与综述：[RA-004 Co-Scientist](co-scientist-nature.md)、[RA-009](autoresearch-ai-survey.md)、[RA-010](autonomous-research-agents-survey.md)
- 反证：[RA-007 Shadow evaluation](shadow-evaluations.md)
- 验证与评估层级：[RA-001](rsi-survey.md)

## 下一步

核对 Nature 版的评审与评价细节；把 AI Scientist 的自评估与影子评估的专家评分放在同一张表中。
