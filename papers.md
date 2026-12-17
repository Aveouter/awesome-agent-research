# Paper Tracker

工作流说明更新：2026-10-09；论文记录保留原进度。

> 本表是阅读状态唯一权威来源。DEEP_READ / skimmed 表示人工已确认精读，而记录仅核验关键章节，不自动升降状态或 Evidence。

> “AI 导读已建”只表示仓库里已有辅助摘要，不代表本人读过。

| ID | 方向 | 年份/会议 | 论文 | 状态 | Evidence | 笔记 | 下一步 |
|---|---|---|---|---|---|---|---|
| MA-001 | 多 Agent | NeurIPS 2025 D&B | Why Do Multi-Agent LLM Systems Fail? | DEEP_READ | skimmed | [导读](notes/multi-agent/why-mas-fail.md) | 已核验表 5 与附录 H；审阅等预算验证设计，固定数据和模型版本 |
| MA-002 | 多 Agent | ACL 2025 | MultiAgentBench | DEEP_READ | skimmed | [导读](notes/multi-agent/multiagentbench.md) | 已核验评测与人数消融；先审计 KPI、无通信编码和客观任务评分 |
| MA-003 | 多 Agent | IJCAI 2024 Survey | Large Language Model Based Multi-agents: A Survey of Progress and Challenges | DEEP_READ | skimmed | [导读](notes/multi-agent/llm-multi-agent-survey.md) | 正文分类已核验；按四维记录一个候选系统及实验控制变量 |
| MA-004 | 多 Agent | arXiv 2025 | Multi-Agent Collaboration Mechanisms: A Survey of LLMs | DEEP_READ | skimmed | [导读](notes/multi-agent/collaboration-mechanisms-survey.md) | 已核验机制分类并对齐 MA-003；选择单一动态控制变量和直接竞争工作 |
| CL-001 | 持续学习 | TPAMI 2026 | Lifelong Learning of LLM-based Agents: A Roadmap | TO_READ | skimmed | [导读](notes/continual-learning/lifelong-agent-roadmap.md) | 重点读定义、记忆和评测章节 |
| CL-002 | 持续学习 | arXiv 2025 | LifelongAgentBench | TO_READ | skimmed | [导读](notes/continual-learning/lifelongagentbench.md) | 选一个环境跑最小基线 |
| CL-003 | 持续学习 | ICML 2026 | Little by Little: Continual Learning via Incremental Mixture of Rank-1 Associative Memory Experts | TO_READ | abstract-only | [导读](notes/continual-learning/moram.md) | 核对 rank-1 原子复用、路由消融和容量增长成本 |
| CL-004 | 持续学习 | ACM TOIS 2025 | A Survey on the Memory Mechanism of Large Language Model-based Agents | TO_READ | abstract-only | [导读](notes/continual-learning/agent-memory-survey.md) | 把记忆写入、管理、读取和评测映射到持续学习 |
| MC-001 | 元认知 | AAAI 2025 | Decoupling Metacognition from Cognition | TO_READ | skimmed | [导读](notes/metacognition/dmc.md) | 复核指标与代码可运行性 |
| MC-002 | 元认知 | ICML 2025 | Reflection-Bench | TO_READ | abstract-only | [导读](notes/metacognition/reflection-bench.md) | 明确七项能力如何映射到 Agent |
| MC-003 | 元认知 | Findings of ACL 2026 | From Passive Metric to Active Signal | TO_READ | abstract-only | [导读](notes/metacognition/uncertainty-as-active-signal-survey.md) | 明日主读：提取监控信号到控制动作的设计模式 |
| MC-004 | 元认知 | TACL 2024 | When Can LLMs Actually Correct Their Own Mistakes? | TO_READ | abstract-only | [导读](notes/metacognition/self-correction-critical-survey.md) | 提取自我纠错成立条件与实验检查表 |
| X-001 | 跨方向 | arXiv 2026 | Mendel Gödel Machine | TO_READ | abstract-only | [导读](notes/cross-cutting/mendel-godel-machine.md) | 精读比较进化算子、基线公平性和迁移实验 |
| LS-001 | 大小模型协同 | arXiv 2026 (v2) | Towards Harnessing the Collaborative Power of Large and Small Models for Domain Tasks | TO_READ | abstract-only | [导读](notes/large-small-colearning/lm-sm-domain-collaboration-survey.md) | 读 taxonomy 与开放挑战；用三类信息流给 LS-002–LS-006 建对照表 |
| LS-002 | 大小模型协同 | ACL 2026 Findings | Tandem: Riding Together with Large and Small Language Models for Efficient Reasoning | TO_READ | abstract-only | [导读](notes/large-small-colearning/tandem.md) | 核对成本口径、同预算基线与 sufficiency 分类器 |
| LS-003 | 大小模型协同 | ICML 2026 | MCCE: A Framework for Multi-LLM Collaborative Search in Discrete Spaces with Similarity-Filtered Preference Learning | TO_READ | abstract-only | [导读](notes/large-small-colearning/mcce.md) | 核对双向收益依据、RL 奖励与消融；确认 v1→v2 差异 |
| LS-004 | 大小模型协同 | AAAI 2026 | Collaborative Enhancement of Large and Small Models for Question Answering via Dual Knowledge Transfer | TO_READ | abstract-only | [导读](notes/large-small-colearning/dual-knowledge-transfer-qa.md) | 核对置信度校准、迭代轮数、8 数据集结果 |
| LS-005 | 大小模型协同 | arXiv 2026 | CORE: Collaborative Reasoning via Cross Teaching | TO_READ | abstract-only | [导读](notes/large-small-colearning/core-cross-teaching.md) | 核对 Pass@2 公平比较、污染风险与 rescue 消融 |
| LS-006 | 大小模型协同 | arXiv 2026 | Sumeru-4B: Pushing the Frontier of Scientific Reasoning at 4B Scale | TO_READ | abstract-only | [导读](notes/large-small-colearning/sumeru-4b.md) | 核对结果表、基线与 ER-OPD/MOPD 消融 |
| LS-007 | 大小模型协同 | arXiv 2026 | Small Language Models are the Future of Agentic AI | TO_READ | abstract-only | [导读](notes/large-small-colearning/slm-future-agentic-ai.md) | 作为立场论文：列同意/反对点并回 LS-001 找证据 |
| RA-001 | RSI 与 Auto Research | arXiv 2026 | Recursive Self-Improvement in AI: From Bounded Self-Refinement to Autonomous Research Loops | TO_READ | abstract-only | [导读](notes/rsi-auto-research/rsi-survey.md) | 读两轴 taxonomy 与 evaluator 层级；填 RA-002–RA-006 |
| RA-002 | RSI 与 Auto Research | arXiv 2026 | Waiting for Gödel: Do Self-Improving Agents Improve at Improving? | TO_READ | abstract-only | [导读](notes/rsi-auto-research/waiting-for-godel.md) | 精读 editor×target 协议；整理 RSI 评测 checklist |
| RA-003 | RSI 与 Auto Research | Nature 2026 | Towards end-to-end automation of AI research | TO_READ | abstract-only | [导读](notes/rsi-auto-research/ai-scientist-nature.md) | 核对 Nature 版评审细节与自评审的选择偏差 |
| RA-004 | RSI 与 Auto Research | Nature 2026 | Accelerating scientific discovery with Co-Scientist | TO_READ | abstract-only | [导读](notes/rsi-auto-research/co-scientist-nature.md) | 核对 judge、人类评估与 in vitro 验证 |
| RA-005 | RSI 与 Auto Research | arXiv 2026 | Recursive self-improvement of AI research agents | TO_READ | abstract-only | [导读](notes/rsi-auto-research/aide-squared.md) | 核对 hidden/held-out 定义、改进接受率与成本 |
| RA-006 | RSI 与 Auto Research | arXiv 2026 | Hyperagents | TO_READ | abstract-only | [导读](notes/rsi-auto-research/hyperagents.md) | 读 DGM-H 元层转移消融；画 DGM 谱系 |
| RA-007 | RSI 与 Auto Research | arXiv 2026 | Can AI agents conduct open-ended AI research? Early evidence from two case studies | TO_READ | abstract-only | [导读](notes/rsi-auto-research/shadow-evaluations.md) | 读 shadow evaluation 方法、预算与失败模式 |
| RA-008 | RSI 与 Auto Research | arXiv 2026 | Recursive Criticality of AI Self-Improvement | TO_READ | abstract-only | [导读](notes/rsi-auto-research/recursive-criticality.md) | 抄 R_AI 组成量并找经验代理；核会议评审状态 |
| RA-009 | RSI 与 Auto Research | arXiv 2026 | AutoResearch AI: Towards AI-Powered Research Automation for Scientific Discovery | TO_READ | abstract-only | [导读](notes/rsi-auto-research/autoresearch-ai-survey.md) | 读五工作流条件 × 五评价维度，与 RA-010 对照 |
| RA-010 | RSI 与 Auto Research | arXiv 2026 | Autonomous Research Agents: A Survey of AI Scientists and the Verification Gap | TO_READ | abstract-only | [导读](notes/rsi-auto-research/autonomous-research-agents-survey.md) | 把七项 audit 维度与 RA-009 合成评估清单 |

## 历史本月目标（2026-09，可选研究记录）

- 完成 [2026-09-16 综述阅读包](reports/2026-09-16-survey-reading-pack.md) 的三篇主读。
- 复现一个低成本 DMC 或 MAST 子实验。
- 将一个研究想法写成“问题—假设—实验—反证条件”。
