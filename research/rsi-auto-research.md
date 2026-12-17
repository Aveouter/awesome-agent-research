# RSI 与 Auto Research：方向地图与进展雷达

- 快照日期：2026-12-17
- 状态：2026-12 新增关注方向，首次建档；尚无本人精读后的判断
- 关键词：recursive self-improvement (RSI), self-modification, automated research, AI scientist, agentic research, research automation, evaluation, governance
- 相关旧方向：X-001 跨方向自改进、MC-004 自我纠错、MC-003 不确定性、CL-001 持续学习

## 先把两个词分开

- **RSI（递归自我改进）**：系统的改进让“以后继续改进”的能力也变强。RA-002 把它拆成 editor（改东西的）与 target（被改的）；RA-001 则按“改什么 × 闭环程度”分类。只变好（bounded self-refinement）不等于 RSI。
- **Auto Research（自动化研究）**：AI 承担研究流程的部分或全部——文献、假设、实验、验证、写作、评审。RA-009 用 AutoResearch 指这一工作流自动化谱系；RA-010 叫 autonomous research agents / AI scientists。
- **关系**：Auto Research 可以是通向 RSI 的一条反馈通道（AI 参与改进下一代 AI）；但多数 auto-research 系统只是在“做研究任务”，不等于“改进了自己的改进能力”。本方向把两者放在一起看，是为了对照它们的评测与验证问题。

## RSI 的四个“改什么”与闭环程度（RA-001）

| 改什么 \ 闭环 | 人在环内 | 完全闭环 |
|---|---|---|
| ① deployment 行为（输出、prompt、记忆） | 常见 self-refine | 少 |
| ② training 中的 policy | RL、self-training | 研究前沿 |
| ③ evaluator / reward | 人设 reward | 自评估，风险最高 |
| ④ research process 本身 | Auto Research | 目前只有早期证据 |

这个表是个人对 RA-001 两轴分类的转写，不对应原文表格。

## 截至 2026-12-17 的进展快照

| 时间 | 工作 | 类型 | 摘要级要点 |
|---|---|---|---|
| 2026-03-19 → 2026-11-01（v2） | [RA-006 HyperAgents](../notes/rsi-auto-research/hyperagents.md) | 自修改架构 | 任务 agent 与 meta agent 同一可编辑程序；meta 层也可改（DGM-H） |
| 2026-03-25 | [RA-003 The AI Scientist](../notes/rsi-auto-research/ai-scientist-nature.md)（Nature 651） | 端到端 Auto Research | 想法→实验→手稿→自评审；作者报告一篇通过某顶会 workshop 首轮评审 |
| 2026-05-19 | [RA-004 Co-Scientist](../notes/rsi-auto-research/co-scientist-nature.md)（Nature 655） | 假设生成 | Gemini 多 Agent + 异步执行 + 锦标赛演化；生物医学候选经 in vitro 验证 |
| 2026-05-22 | [RA-009 AutoResearch AI](../notes/rsi-auto-research/autoresearch-ai-survey.md) | 综述 | 五类工作流条件 × 五个评价维度；提出 AutoResearch 谱系 |
| 2026-06-29 | [RA-010 Autonomous Research Agents](../notes/rsi-auto-research/autonomous-research-agents-survey.md) | 综述 | 编码 24 个可运行系统；代码易得，可复现/可验证 artifact 稀缺 |
| 2026-07-08 → 2026-09-06（v2） | [RA-001 RSI survey](../notes/rsi-auto-research/rsi-survey.md) | 综述 | 1,250 篇；两轴 taxonomy；evaluator 层级；治理级测量缺口 |
| 2026-07-29 → 2026-08-07（v2） | [RA-007 Shadow evaluation](../notes/rsi-auto-research/shadow-evaluations.md) | 反证 / 评估 | 两篇未发表论文；Agent 能完成工程，不能实质推进中心问题 |
| 2026-08-31 | [RA-008 Recursive Criticality](../notes/rsi-auto-research/recursive-criticality.md) | 理论 | R_AI = 递归反馈强度 / 研究前沿变难速度；阈值不绑定能力水平 |
| 2026-09-22 | [RA-005 AIDE²](../notes/rsi-auto-research/aide-squared.md) | 实证 RSI | 8 天 7 次自我改写；4 个留出基准；reward hacking 55%→32% |
| 2026-12-03 | [RA-002 Waiting for Gödel](../notes/rsi-auto-research/waiting-for-godel.md) | 测量 / 反证 | evolved editor 不一定更会改；prompt 一变，先前优势就缩小 |

### 更早的重要基线
- Darwin Gödel Machine（DGM，[arXiv 2505.22954](https://arxiv.org/abs/2505.22954)，v3 2026-03-12）— 开放式自我修改的编码 agent。
- [X-001 Mendel Gödel Machine](../notes/cross-cutting/mendel-godel-machine.md) — 本仓库已有的跨方向自改进工作。
- 自我纠错边界：[MC-004](../notes/metacognition/self-correction-critical-survey.md)。

### 2026 年产业信号（官方博客，非同行评审，只作线索）

- Anthropic，[When AI builds itself](https://www.anthropic.com/institute/recursive-self-improvement)（2026）：官方称截至 2026-05 超过 80% 合并进 Anthropic 代码库的代码由 Claude 编写；在“优化一个小模型训练脚本”的封闭任务上，2025-05 的 Claude Opus 4 平均约 3× 加速，2026-04 的 Claude Mythos Preview 约 52×（相对初始代码；人类熟练研究者约 4–8 小时做到 4×）。这是厂商内部任务，不等同于通用 RSI 证据。
- Anthropic，[Measuring the pace of AI development](https://www.anthropic.com/institute/measuring-pace-of-ai-development)（2026）：截至 2026-08，原型 R&D Automation Index 报告 Claude “leads” 26% 的 AI R&D 工作、90% 以上达到 “AI collaborates” 或以上；没有测得完全自主的子集。
- OpenAI，[Research acceleration: The view inside OpenAI](https://openai.com/index/research-acceleration-view-inside-openai/)（2026-09-06）：宣布自动化研究实习生里程碑。
- Weco AI，[4 Levels of Recursive Self-Improvement](https://www.weco.ai/blog/4-levels-of-recursive-self-improvement) 与 [AIDE² blog](https://www.weco.ai/blog/first-evidence-of-recursive-self-improvement)。
- 二手综述：机器之心/36氪，[当AI开始造AI：递归自我改进的2026年](https://eu.36kr.com/zh/p/4019262571663237) — 只用于发现线索，数字需回原文核对。

### 其他线索（未登记）

- [RSI-Audit: Measuring Frontier Agents on Auditing RL Environments for Recursive Self-Improvement](https://arxiv.org/abs/2612.22670)（2026-12-14）
- [Darwin Gödel Machine](https://arxiv.org/abs/2505.22954)（v3，2026-03-12）
- [Do Self-Improving Coding Agents Beat Textbook Baselines?](https://zenodo.org/records/23719814)（Zenodo 2026，待核实质量）

## 初步判断（个人推断，待精读）

1. 2026 年的 RSI 证据从“概念与 demo”转向“测量与反证”：DGM-H、AIDE² 给出可测的自我修改结果；Waiting for Gödel、shadow evaluation 则指出 benchmark 改进 ≠ 改进能力。读这个方向要同时读正面和反面。
2. 最硬的瓶颈是 evaluator：RA-001 的验证层级和 RA-010 的 verification gap 是同一件事的两面；RA-008 提醒宏观放大取决于反馈闭环，不是单点能力。
3. Auto Research 的工程执行已较成熟，但“研究品味/选题/回退”仍弱（RA-007）；Co-Scientist 的成功是领域条件化的。
4. 厂商内部数据常缺外部验证；引用时要带“厂商官方博客/未同行评审”标注。

## 关键开放问题

- 什么算 RSI？如何区分“任务分数更高”“又会改一点”与“自我改进能力增强”？
- 如何做公平的 editor×target、hidden/held-out 评估和预算控制？
- 自评估、LLM judge、process reward、formal verifier 各能撑到哪一层？
- 研究方向选择（research taste）、novelty、失败回退该如何评价？
- 开放生态/多主体的反馈是否会超临界？如何做治理与测量？
- 自我修改的权限、sandbox、回滚与安全审计。

## 建议阅读顺序

1. [RA-001 RSI survey](../notes/rsi-auto-research/rsi-survey.md) → 两轴 taxonomy 与 evaluator 层级。
2. [RA-002 Waiting for Gödel](../notes/rsi-auto-research/waiting-for-godel.md) → 如何测 “improve at improving”。
3. [RA-006 HyperAgents](../notes/rsi-auto-research/hyperagents.md) → [RA-005 AIDE²](../notes/rsi-auto-research/aide-squared.md) → 自我修改系统。
4. [RA-003 The AI Scientist](../notes/rsi-auto-research/ai-scientist-nature.md) → [RA-004 Co-Scientist](../notes/rsi-auto-research/co-scientist-nature.md) → [RA-007 shadow evaluation](../notes/rsi-auto-research/shadow-evaluations.md) → [RA-010](../notes/rsi-auto-research/autonomous-research-agents-survey.md)、[RA-009](../notes/rsi-auto-research/autoresearch-ai-survey.md) → [RA-008](../notes/rsi-auto-research/recursive-criticality.md)。
5. 之后回看 [X-001 Mendel Gödel Machine](../notes/cross-cutting/mendel-godel-machine.md)。

## 更新规程

- 每次更新改“快照日期”，旧条目不删；日期、版本和来源要写全。
- 一手来源优先级：arXiv → 会议/期刊正式页 → 官方代码与项目页 → 研究机构/实验室官方博客 → 二手报道（仅线索）。
- 区分“作者报告 / 直接证据 / 个人推断 / 厂商声明”；未核原文写“原文尚未核实”。
- 新候选先写 [inbox](../inbox.md) 的 Capture，再走 Register；不重复登记同一论文的不同版本。
- 建议检索词：`recursive self-improvement`, `self-improving agent`, `automated research`, `AI scientist`, `research automation`, `agent harness self-modification`, `AI R&D automation`。

## 更新日志

- 2026-12-17：首次建档；注册 RA-001–RA-010；收录 3 条未登记线索与 2026 年产业信号。
