# 大小模型协同学习：方向地图与进展雷达

- 快照日期：2026-12-17
- 状态：2026-12 新增关注方向，首次建档；尚无本人精读后的判断
- 关键词：large–small model collaboration, LLM–SLM collaboration, cross-model knowledge transfer, knowledge distillation, co-evolution, collaborative fine-tuning, inference-time collaboration
- 英文检索词：large small model collaboration / LLM SLM collaboration / dual knowledge transfer / collaborative co-evolution / on-policy distillation domain small model

## 一句话

在算力、数据、隐私和领域知识约束下，让通用大语言模型与领域小模型互相提供知识、监督、反馈或推理信号；核心是检验双方是否获得了可验证的净收益，而不是只看“小模型被蒸馏后更好了”。

## 范围与边界

纳入的核心互动：
1. **LM → SM 向下知识迁移**：蒸馏、合成数据、过程监督、教师评判（LS-001 taxonomy 的一类）。
2. **SM → LM 向上知识迁移**：小模型给出答案、置信度、先验、失败样本或 critique，反向改进大模型的推理或数据选择。
3. **推理时协同**：LLM 协调/提示 + SLM 执行；cascade、早停、路由、验证（需要在 token 预算下比较）。
4. **训练时闭环共演化**：双向迁移、cross-teaching、RL 共演化（LS-003、LS-004、LS-005；第 4 类是个人整理，不在 LS-001 的三分法内）。

不作为核心的（但可能作为对照）：
- 只做量化、剪枝、LoRA 微调等单模型压缩；
- 只在云端调用大模型；
- 纯路由器（routing）没有相互学习信号；
- 用更强模型做数据标注但无协作反馈（可算 downward transfer 的基线）。

## 截至 2026-12-17 的进展快照

> 所有“作者报告”都来自摘要或官方元数据；本页没有核对正文数字。

| 时间 | 工作 | 类型 | 摘要级要点 |
|---|---|---|---|
| 2025-04 → 2026-06（v2） | [LS-001 综述](../notes/large-small-colearning/lm-sm-domain-collaboration-survey.md) | 综述 | 向下迁移 / 向上迁移 / 推理时协同三分类，并强调跨参与方隐私与安全约束 |
| 2026-04 | [LS-002 Tandem](../notes/large-small-colearning/tandem.md)（ACL 2026 Findings） | 推理时协同 | LLM 产生少量关键提示，SLM 完成推理；作者报告成本约 -40% |
| 2026（v2） | [LS-003 MCCE](../notes/large-small-colearning/mcce.md)（ICML 2026） | 训练时共演化 | 冻结 LLM + 可训练小模型；轨迹记忆 + RL；多目标药物设计 Pareto 前沿 |
| 2026-03 | [LS-004 Dual Knowledge Transfer](../notes/large-small-colearning/dual-knowledge-transfer-qa.md)（AAAI 2026） | 双向迁移 | small4large（答案 + 置信度提示）与 large4small（蒸馏 / judgment / reflection）交替 |
| 2026-01 → 2026-08（v2） | [LS-005 CORE](../notes/large-small-colearning/core-cross-teaching.md) | 训练时同侪互教 | 失败模型接收成功同侪的 hint；DPP 多样性 + rescue bonus；3B+4B 组合 |
| 2026-12-14 | [LS-006 Sumeru-4B](../notes/large-small-colearning/sumeru-4b.md) | 领域小模型 | 4B 科学推理模型；ER-OPD + 领域 RL 教师的多教师蒸馏 |
| 2025-06 → 2026-09（v3） | [LS-007 SLM position](../notes/large-small-colearning/slm-future-agentic-ai.md) | 立场论文 | “SLM 是 agentic AI 的未来”；异质多模型系统；LLM→SLM agent 转换 |

### 其他线索（未登记，先留在 inbox 或待核）

- [CoT-LM: Toward Communication-Efficient and Data-Free Collaborative Fine-Tuning Between Small and Large Language Models](https://ieeexplore.ieee.org/document/11534177)（IEEE Transactions on Networking, 2026-05-22）：通信高效、无数据的协同微调。
- [Peer Influence across Heterogeneous AI Models](https://arxiv.org/abs/2610.03095)（2026-10-02）：异质模型相互说服；模型规模并不稳定预测说服力。
- [Mighty Models, Terrible Teammates](https://arxiv.org/abs/2612.01514)（2026-12-01）：异质模型在协作工程任务中的 under-informing；任务满分也掩盖协作摩擦。
- [Awesome-LM-SM-Domain-Collaboration](https://github.com/KejiaZhang-Robust/Awesome-LM-SM-Domain-Collaboration)：LS-001 作者维护的持续列表，可作定期扫描入口。

## 三个初步判断（个人推断，待精读修正）

1. 这个方向正在从“蒸馏/压缩”转向“信息流与协作协议”。LS-001 的三分类、LS-004 的迭代双向迁移、LS-003 的共演化、LS-005 的同侪互教，都在给“谁向谁学、何时学”画协议。
2. 很多所谓“协同”里，大模型并没有更新参数：Tandem 是推理时提示，MCCE 的 LLM 是冻结的，DualKT 靠上下文与迭代。要把“大模型真的获得持久能力提升”和“系统级效果提升”分开。
3. 证据更多是摘要级 / 作者报告，成本口径与公平基线最脆弱。后续阅读要优先核对：同 token/FLOPs 预算、baseline 是否同模型、是否把 SLM 成本算进去、数据泄漏与 benchmark contamination。

## 关键开放问题

- **向上迁移到底有什么有效信号？** 置信度、答案、失败例子、critique、隐表示，各在什么条件下有效？如何防自我确认？
- **大模型如何“学到”？** 上下文提示、上下文记忆、数据反馈或真正参数更新；持续收益与一次性收益如何区分？
- **协同收益如何归因？** 去掉互相教学、仅保留更多采样/更多 token 会怎样？
- **跨边界约束**：跨机构时哪些信号可共享、隐私与模型 IP 如何权衡？联邦/无数据协同是否可行？
- **领域小模型的构建路径**：多教师 on-policy 蒸馏、RL、教师路由；小模型容量与数据质量的上限在哪里？
- **评测**：域外泛化、长尾、校准、成本效率、对人类研究者的净价值；如何做独立复现？

## 建议阅读顺序

1. [LS-001 综述](../notes/large-small-colearning/lm-sm-domain-collaboration-survey.md) → 建立三分类与术语。
2. [LS-007 SLM position](../notes/large-small-colearning/slm-future-agentic-ai.md) → 理解“为什么需要小模型”的立场与反驳。
3. [LS-002 Tandem](../notes/large-small-colearning/tandem.md) → 一个清晰的推理时协同例子。
4. [LS-004 DualKT](../notes/large-small-colearning/dual-knowledge-transfer-qa.md) → 双向迁移；[LS-003 MCCE](../notes/large-small-colearning/mcce.md) → 共演化；[LS-005 CORE](../notes/large-small-colearning/core-cross-teaching.md) → 训练时同侪互教。
5. [LS-006 Sumeru-4B](../notes/large-small-colearning/sumeru-4b.md) → 领域小模型的最新训练组合。

## 更新规程

- 每次更新先改本页的“快照日期”，旧条目保留日期。
- 先看 arXiv / ACL Anthology / ICML / AAAI 的正式页与摘要；数字必须标注来源与是否已核正文。博客和二手报道只进入“线索”。
- 新候选先写 [inbox](../inbox.md) 的 Capture，再走 Register；收集新论文前先查重 `papers.md`、`notes/` 和 `references/library.bib`。
- 建议检索词：`large small model collaboration`, `LLM SLM collaboration`, `dual knowledge transfer`, `collaborative co-evolution`, `on-policy distillation small language model`, `domain small language model`。
- 更新频率建议：每月一次；会议截稿/放榜后加一次。

## 更新日志

- 2026-12-17：首次建档；注册 LS-001–LS-007；收录 3 条未登记线索。
