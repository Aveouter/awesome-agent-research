# Awesome Agent Research

A personal paper reading and knowledge recording system for AI agents.

本仓库存放研究笔记、引用和必要的维护源码；PDF、Zotero 数据及全文提取材料只保存在本地 `D:\paper`。首次使用请按[文献文件与 Git 边界](docs/storage-boundaries.md)启用提交和推送检查。

本仓库持续整理五个方向：既有的 **多 Agent 协同**、**Agent 持续学习**与 **Agent 元认知**，以及 2026-12 新增的 **大小模型协同学习** 与 **RSI 与 Auto Research**。可选历史研究主线是：利用元认知进行能力评估、路由和验证，通过持续学习积累经验，从而构建可靠、自适应的多 Agent 系统。

[论文总表](papers.md) · [明日综述阅读包](reports/2026-09-16-survey-reading-pack.md) · [阅读工作流](WORKFLOW.md) · [研究方向图](research/direction-map.md) · [仓库使用说明](docs/repository-guide.md) · [BibTeX](references/library.bib)

新增方向雷达（2026-12-17）：[大小模型协同学习](research/large-small-colearning.md) · [RSI 与 Auto Research](research/rsi-auto-research.md) · [研究方向目录](research/README.md)

> [!NOTE]
> 论文状态表示本人阅读进度，Evidence 表示笔记实际核对材料的深度；AI 辅助导读不等于本人已经读过。

## 📣 Updates

- **2026-12** — 新增两个关注方向：**大小模型协同学习（LS）** 与 **RSI 与 Auto Research（RA）**；建立方向雷达并收录 17 篇代表论文的摘要级导读。

- **2026-10** — 阅读与知识记录优先；历史分析保留，实验独立于阅读生命周期。

- **2026-09** — 收录 ICML 2026 的 MoRAM 与跨方向自改进 Agent 工作 Mendel Gödel Machine。
- **2026-09** — 整理三个方向的综述阅读包：每个方向 1 篇主读、1 篇备选。
- **2026-09** — 建立首批 6 篇核心论文导读，覆盖多 Agent 失败分析、协同评测、持续学习与元认知评测。
- **2026-09** — 加入结构化阅读、审稿式批判、实验设计、复现与质量审计工作流。

## 📚 Table of Contents

- [Multi-Agent Collaboration](#-multi-agent-collaboration)
  - [Surveys and Taxonomies](#surveys-and-taxonomies)
  - [Reliability and Failure Analysis](#reliability-and-failure-analysis)
  - [Evaluation and Coordination](#evaluation-and-coordination)
- [Continual and Lifelong Learning](#-continual-and-lifelong-learning)
  - [Roadmaps and Surveys](#roadmaps-and-surveys)
  - [Methods and Memory](#methods-and-memory)
  - [Benchmarks](#benchmarks)
- [Agent Metacognition](#-agent-metacognition)
  - [Surveys and Control](#surveys-and-control)
  - [Calibration and Self-Knowledge](#calibration-and-self-knowledge)
  - [Reflection and Epistemic Agency](#reflection-and-epistemic-agency)
- [Cross-Cutting Agent Self-Improvement](#-cross-cutting-agent-self-improvement)
  - [Recursive Self-Improving Agents](#recursive-self-improving-agents)
- [Large and Small Model Co-Learning](#-large-and-small-model-co-learning)
- [RSI and Auto Research](#-rsi-and-auto-research)
- [Reading Status](#-reading-status)
- [Add a Paper](#-add-a-paper)

## 🤝 Multi-Agent Collaboration

关注多 Agent 系统的失败机理、通信结构、任务分配、验证机制，以及性能与协作成本之间的权衡。

### Surveys and Taxonomies

- **IJCAI 2024 Survey Track** — [Large Language Model Based Multi-agents: A Survey of Progress and Challenges](https://www.ijcai.org/proceedings/2024/890), Taicheng Guo et al.<br>
  从应用环境、Agent profile、通信、能力发展与评测资源建立全局地图，适合作为多 Agent 方向的第一篇综述。<br>
  [Resources](https://github.com/taichengguo/LLM_MultiAgents_Survey_Papers) · [Reading note](notes/multi-agent/llm-multi-agent-survey.md) · `MA-003`

- **arXiv 2025** — [Multi-Agent Collaboration Mechanisms: A Survey of LLMs](https://arxiv.org/abs/2501.06322), Khanh-Tung Tran et al.<br>
  围绕参与者、协作类型、结构、策略与协调协议细分协同机制，作为主综述的机制层补充。<br>
  [Reading note](notes/multi-agent/collaboration-mechanisms-survey.md) · `MA-004`

### Reliability and Failure Analysis

- **NeurIPS Datasets and Benchmarks 2025** — [Why Do Multi-Agent LLM Systems Fail?](https://arxiv.org/abs/2503.13657), Mert Cemri et al.<br>
  从 7 个多 Agent 系统的执行轨迹中归纳失败模式，适合作为失败感知协同控制的起点。<br>
  [Code](https://github.com/multi-agent-systems-failure-taxonomy/MAST) · [Reading note](notes/multi-agent/why-mas-fail.md) · `MA-001`

### Evaluation and Coordination

- **ACL 2025** — [MultiAgentBench: Evaluating the Collaboration and Competition of LLM Agents](https://aclanthology.org/2025.acl-long.421/), Kunlun Zhu et al.<br>
  在六类环境中比较协作策略与通信拓扑，并同时衡量任务表现和协作过程。<br>
  [Code](https://github.com/ulab-uiuc/MARBLE) · [Reading note](notes/multi-agent/multiagentbench.md) · `MA-002`

## 🧠 Continual and Lifelong Learning

关注 Agent 如何写入、选择、压缩和遗忘经验，以及如何同时保持可塑性、稳定性和长期效率。

### Roadmaps and Surveys

- **IEEE TPAMI 2026** — [Lifelong Learning of Large Language Model Based Agents: A Roadmap](https://arxiv.org/abs/2501.07278), Junhao Zheng et al.<br>
  从感知、记忆和行动组织持续学习 Agent 文献，突出稳定性—可塑性矛盾。<br>
  [Resources](https://github.com/qianlima-lab/awesome-lifelong-llm-agent) · [Reading note](notes/continual-learning/lifelong-agent-roadmap.md) · `CL-001`

- **ACM TOIS 2025** — [A Survey on the Memory Mechanism of Large Language Model-based Agents](https://doi.org/10.1145/3748302), Zeyu Zhang et al.<br>
  系统整理 Agent 记忆的设计、管理与评测，将持续学习中最可落地的模块单独展开。<br>
  [Preprint](https://arxiv.org/abs/2404.13501) · [Resources](https://github.com/nuster1128/LLM_Agent_Memory_Survey) · [Reading note](notes/continual-learning/agent-memory-survey.md) · `CL-004`

### Methods and Memory

- **ICML 2026** — [Little by Little: Continual Learning via Incremental Mixture of Rank-1 Associative Memory Experts](https://arxiv.org/abs/2506.21035), Haodong Lu et al.<br>
  MoRAM 将持续学习重写为可复用 rank-1 记忆原子的增量扩展，并使用基于内在 key 的自激活替代显式路由器。<br>
  [Project](https://artificer-ai-lab.github.io/MoRAM/) · [Code](https://github.com/Artificer-AI-Lab/MoRAM) · [Reading note](notes/continual-learning/moram.md) · `CL-003`

### Benchmarks

- **arXiv 2025** — [LifelongAgentBench: Evaluating LLM Agents as Lifelong Learners](https://arxiv.org/abs/2505.11942), Junhao Zheng et al.<br>
  评估交互式环境中的顺序任务与经验回放，揭示更多记忆不一定带来更好表现。<br>
  [Code](https://github.com/caixd-220529/LifelongAgentBench) · [Reading note](notes/continual-learning/lifelongagentbench.md) · `CL-002`

## 🪞 Agent Metacognition

关注 Agent 是否知道自己会什么、何时可能失败，以及如何据此求助、路由、验证和修正行为。

### Surveys and Control

- **Findings of ACL 2026** — [From Passive Metric to Active Signal: The Evolving Role of Uncertainty Quantification in Large Language Models](https://aclanthology.org/2026.findings-acl.2064/), Jiaxin Zhang et al.<br>
  把不确定性从离线指标推进为推理预算、工具调用、信息检索和自我纠错的在线控制信号。<br>
  [Reading note](notes/metacognition/uncertainty-as-active-signal-survey.md) · `MC-003`

- **TACL 2024** — [When Can LLMs Actually Correct Their Own Mistakes? A Critical Survey of Self-Correction of LLMs](https://aclanthology.org/2024.tacl-1.78/), Ryo Kamoi et al.<br>
  批判性梳理自我纠错何时成立，提醒区分模型自身反馈、外部反馈与训练带来的收益。<br>
  [Reading note](notes/metacognition/self-correction-critical-survey.md) · `MC-004`

### Calibration and Self-Knowledge

- **AAAI 2025** — [Decoupling Metacognition from Cognition: A Framework for Quantifying Metacognitive Ability in LLMs](https://ojs.aaai.org/index.php/AAAI/article/view/34723), Guoqing Wang et al.<br>
  区分任务能力与判断自身答案是否可靠的能力，为拒答、求助和验证路由提供量化基础。<br>
  [Code](https://github.com/Angelo3357/DMC) · [Reading note](notes/metacognition/dmc.md) · `MC-001`

### Reflection and Epistemic Agency

- **ICML 2025** — [Reflection-Bench: Evaluating Epistemic Agency in Large Language Models](https://proceedings.mlr.press/v267/li25cu.html), Lingyu Li et al.<br>
  将 epistemic agency 拆分为七类能力，用于定位预测、记忆、信念更新和元反思等薄弱环节。<br>
  [Code](https://github.com/AI45Lab/ReflectionBench) · [Reading note](notes/metacognition/reflection-bench.md) · `MC-002`

## 🧬 Cross-Cutting Agent Self-Improvement

收录连接持续适应、元层控制与 Agent 工作流演化的跨方向研究。RSI 的专门地图与最新进展见 [RSI 与 Auto Research](research/rsi-auto-research.md)。

### Recursive Self-Improving Agents

- **arXiv 2026** — [Mendel Gödel Machine: Recursive Self-Improving Coding Agents via Comparative Evolution](https://arxiv.org/abs/2608.07645), Changzhi Liu et al.<br>
  MGM 利用同一 Agent 跨任务以及不同谱系 Agent 之间的比较证据，指导编码 Agent 递归修改自身工作流。<br>
  [Project](https://reallcz.github.io/MGM/) · [Code](https://github.com/RealLcz/MGM) · [Reading note](notes/cross-cutting/mendel-godel-machine.md) · `X-001`

## 🔗 Large and Small Model Co-Learning

关注大语言模型与领域小模型之间的双向知识迁移、推理时协同与训练时闭环，以及隐私、模型安全和算力约束。方向地图与最新进展见 [大小模型协同学习方向雷达](research/large-small-colearning.md)。

### Surveys and Positions

- **arXiv 2026 (v2)** — [Towards Harnessing the Collaborative Power of Large and Small Models for Domain Tasks](https://arxiv.org/abs/2504.17421), Yang Liu et al.<br>
  以向下迁移、向上迁移和推理时协同三类信息流建立综述地图，聚焦私有领域与跨参与方约束。<br>
  [Resources](https://github.com/KejiaZhang-Robust/Awesome-LM-SM-Domain-Collaboration) · [Reading note](notes/large-small-colearning/lm-sm-domain-collaboration-survey.md) · `LS-001`

- **arXiv 2026 (v3)** — [Small Language Models are the Future of Agentic AI](https://arxiv.org/abs/2506.02153), Peter Belcak et al.<br>
  NVIDIA 立场论文：SLM 足够强且更经济，异质多模型 Agent 是自然形态。<br>
  [Resources](https://research.nvidia.com/labs/lpr/slm-agents) · [Reading note](notes/large-small-colearning/slm-future-agentic-ai.md) · `LS-007`

### Coordination and Knowledge Transfer

- **ACL 2026 Findings** — [Tandem: Riding Together with Large and Small Language Models for Efficient Reasoning](https://arxiv.org/abs/2604.23623), Zichuan Fu et al.<br>
  LLM 作为协调者输出少量关键推理提示，SLM 完成完整推理，并以成本感知的停止机制控制 LLM 生成量。<br>
  [Code](https://github.com/Applied-Machine-Learning-Lab/ACL2026_Tandem) · [Reading note](notes/large-small-colearning/tandem.md) · `LS-002`

- **ICML 2026** — [MCCE: A Framework for Multi-LLM Collaborative Search in Discrete Spaces with Similarity-Filtered Preference Learning](https://arxiv.org/abs/2510.06270), Nian Ran et al.<br>
  冻结闭源 LLM 与可训练轻量小模型共享轨迹记忆、用 RL 逐步强化小模型，在离散优化中共同探索。<br>
  [Reading note](notes/large-small-colearning/mcce.md) · `LS-003`

- **AAAI 2026** — [Collaborative Enhancement of Large and Small Models for Question Answering via Dual Knowledge Transfer](https://ojs.aaai.org/index.php/AAAI/article/view/40652), Shaofei Wang et al.<br>
  小模型以答案和置信度提示大模型（small4large），大模型再蒸馏、判断与反思小模型（large4small），交替迭代。<br>
  [DOI](https://doi.org/10.1609/aaai.v40i40.40652) · [Reading note](notes/large-small-colearning/dual-knowledge-transfer-qa.md) · `LS-004`

- **arXiv 2026** — [CORE: Collaborative Reasoning via Cross Teaching](https://arxiv.org/abs/2601.21600), Kshitij Mishra et al.<br>
  训练时让失败模型借助成功同侪的提示“被救回”，把同侪差异转成学习信号（同规模 3B+4B 小模型对）。<br>
  [Reading note](notes/large-small-colearning/core-cross-teaching.md) · `LS-005`

### Domain Small Models

- **arXiv 2026** — [Sumeru-4B: Pushing the Frontier of Scientific Reasoning at 4B Scale](https://arxiv.org/abs/2612.22238), Shengji Tang et al.<br>
  4B 科学推理小模型：熵正则 on-policy 蒸馏保留探索，再以领域 RL 教师做多教师蒸馏。<br>
  [Reading note](notes/large-small-colearning/sumeru-4b.md) · `LS-006`

## 🧭 RSI and Auto Research

关注递归自我改进（RSI）和自动化 AI 研究的可验证进展：从自我修改 harness、自动研究发现到评测与治理。方向地图与最新进展见 [RSI 与 Auto Research 方向雷达](research/rsi-auto-research.md)。

### Surveys and Taxonomies

- **arXiv 2026** — [Recursive Self-Improvement in AI: From Bounded Self-Refinement to Autonomous Research Loops](https://arxiv.org/abs/2607.07663), Mingguang Chen et al.<br>
  1,250 篇文献的两轴分类（改什么 × 闭环程度），把 bounded self-refinement 与开放式 RSI 区分开。<br>
  [Reading note](notes/rsi-auto-research/rsi-survey.md) · `RA-001`

- **arXiv 2026** — [AutoResearch AI: Towards AI-Powered Research Automation for Scientific Discovery](https://arxiv.org/abs/2605.23204), Guiyao Tie et al.<br>
  定义 AutoResearch 工作流谱系，沿五个工作流条件与五个评价维度梳理。<br>
  [Reading note](notes/rsi-auto-research/autoresearch-ai-survey.md) · `RA-009`

- **arXiv 2026** — [Autonomous Research Agents: A Survey of AI Scientists and the Verification Gap](https://arxiv.org/abs/2608.05179), Tianyu Ding et al.<br>
  编码 24 个可运行系统，指出代码易得而可复现、可验证的声明仍然稀缺。<br>
  [Reading note](notes/rsi-auto-research/autonomous-research-agents-survey.md) · `RA-010`

### Self-Improvement Systems

- **arXiv 2026** — [Hyperagents](https://arxiv.org/abs/2603.19461), Jenny Zhang et al.<br>
  把 task agent 与 meta agent 合成一个可编辑程序，让“如何产生改进”本身也可被改进（DGM-H）。<br>
  [Code](https://github.com/facebookresearch/Hyperagents) · [Reading note](notes/rsi-auto-research/hyperagents.md) · `RA-006`

- **arXiv 2026** — [Recursive self-improvement of AI research agents](https://arxiv.org/abs/2609.26457), Dhruv Srikanth et al.<br>
  AIDE² 在 8 天无人值守运行中先后自我改写七次，并在四个留出基准上迁移（作者报告）。<br>
  [Reading note](notes/rsi-auto-research/aide-squared.md) · `RA-005`

### Automated Research Systems

- **Nature 2026** — [Towards end-to-end automation of AI research](https://www.nature.com/articles/s41586-026-10265-5), Chris Lu et al.<br>
  The AI Scientist 端到端生成想法、代码、实验、手稿与评审；生成手稿通过一个顶会 workshop 的首轮评审（接收率 70%）。<br>
  [Reading note](notes/rsi-auto-research/ai-scientist-nature.md) · `RA-003`

- **Nature 2026** — [Accelerating scientific discovery with Co-Scientist](https://www.nature.com/articles/s41586-026-10644-y), Juraj Gottweis et al.<br>
  基于 Gemini 的多 Agent 假设生成系统，用辩论和锦标赛演化提升假设，并在三个生物医学场景中验证。<br>
  [Reading note](notes/rsi-auto-research/co-scientist-nature.md) · `RA-004`

### Measurement and Critical Evidence

- **arXiv 2026** — [Waiting for Gödel: Do Self-Improving Agents Improve at Improving?](https://arxiv.org/abs/2612.06167), Anja Surina et al.<br>
  区分 editor 与 target；自我修改提高任务分，但进化后的 editor 并不稳定地更会改。<br>
  [Reading note](notes/rsi-auto-research/waiting-for-godel.md) · `RA-002`

- **arXiv 2026** — [Can AI agents conduct open-ended AI research? Early evidence from two case studies](https://arxiv.org/abs/2607.27191), Peter Kirgis et al.<br>
  两篇未发表论文的“影子评估”：Agent 能完成工程，但未能推进核心问题。<br>
  [Reading note](notes/rsi-auto-research/shadow-evaluations.md) · `RA-007`

- **arXiv 2026** — [Recursive Criticality of AI Self-Improvement](https://arxiv.org/abs/2609.00137), Mikhail Burtsev.<br>
  给出递归再生数 R_AI：反馈强度 vs 研究前沿变难速度，区分自我放大与一般快速增长。<br>
  [Code](https://github.com/burtsev/recursive-criticality-ai) · [Reading note](notes/rsi-auto-research/recursive-criticality.md) · `RA-008`

## 🏷 Reading Status

阅读状态只在 [Paper Tracker](papers.md) 维护，README 仅展示稳定元数据和链接。Status 是人工进度，Evidence 是笔记核验范围，两者独立。定义见 [阅读工作流](WORKFLOW.md)。

## ➕ Add a Paper

收藏只需标题、链接和可选理由，加入 [inbox](inbox.md) 或 [Paper intake issue](https://github.com/Aveouter/awesome-agent-research/issues/new?template=paper.yml)。Register 才查重、分配 ID、登记总表与唯一笔记。阅读、关联与重读按需执行，无需实验或研究假设。完整例子见 [Repository Guide](docs/repository-guide.md)。
