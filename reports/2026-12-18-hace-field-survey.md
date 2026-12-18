# HACE 领域调研：异构 Agent–Specialist 协同进化（2025–2026）

2026-12-18｜范围：2024-12-18 至 2026-12-18，主体是 2025–2026 年的论文｜材料：arXiv 原文、官方代码/项目页、引用索引与 InsightPro API。

> 本报告的 HACE 只指 *Heterogeneous Agentic Coevolution*（Ye et al., arXiv:2610.16078，2026-10-12）。它不是泛称的同名缩写。标记约定：**作者报告**＝论文自报实验结果，未独立复现；**直接观察**＝可在原文、公开代码或官方页面核对；**推断**＝本报告的综合判断。
>
> 本次没有重跑训练。实验数字均标到论文的节/表，代码判断是静态检查（未执行）。检索与核验快照见文末。

## 0. 一页结论

- **HACE 目前是一项 2026-10 的方法，还不是一个有公认边界、benchmark 和复现结果的领域。** 它只有 arXiv v1，官方代码 2026-12-13 才出现；截至 2026-12-18，OpenAlex/Semantic Scholar 只索引到 2–3 条引用，尚未形成后续文献簇。[^hace][^hacecode]
- **HACE 的新意不只是“两个模型一起更新”，而是三个筛选器的闭环：** ① 只把 *比当前 specialist 更好* 的 agent 回答变成 agent 的学习样本；② 让 agent 的探索结果决定 specialist 训练哪些样本；③ 用同一批验证数据共同检验 `(specialist, harness)`，不过就回滚。agent 权重的更新实际上是过滤后的拒绝采样式 SFT，不是 PPO/GRPO。[^hace]
- **作者报告的结果相当亮眼：** 推荐任务 15/15 设置取得最佳 HR@10；CAFA 的 NDCG 从 0.6285→0.6745（ESM-2）与 0.6241→0.6739（ProtT5-XL）；WBM 的 NDCG 从 0.6388→0.6541。消融显示没有哪个组件在所有领域都最重要。[^hace]
- **不能把这份结果直接当成“异构协同进化已被证明”：** CAFA 对比中只有 HACE 重训 specialist；论文 v1 的式 (5) 计入 prompt token，而官方代码把 prompt mask 掉；主文没有给出总 token/GPU-hour 的对等物；只测三个同分布域内划分，没有 OOD、few-shot、跨任务或独立复现。这些是下一批研究问题，不是否定结果。[^hace][^hacecode]
- **2026 年真正密集的相邻线是“model–harness co-evolution”。** 从冻结模型的 harness 搜索（Meta-Harness、DGM、Hyperagents），转向同时改 harness 与模型权重：SIA、HarnessForge、HarnessX、HASE、Co-Harness、HELIX、CoEvo-RSI。HACE 的差异轴是 **specialist 与通用 LLM agent 的跨模型异质性**，不是单模型改自己的 harness。[^coevosurvey][^coevorsi]
- **“递归提升”仍然难：** CoEvoBench 发现多数收益由第一个候选拿到，后续反馈迭代的增量很小；改变 harness 后，同一批权重可能从有效变有害。HACE 的 Theorem 1 只给最终 specialist 的“已接受暴露＋损失”上界，不保证 agent 变强、harness 变好或递归会持续。[^coevobench][^hace]
- **对 IDEA-003：** HACE 不研究少样本/跨域泛化，而且验证需要用真实标签。值得借的是它的**相对贡献验证、联合门控、回滚和 harness 课程**；真正要另立的问题是“某个 Skill 是否让 specialist 在**独立 query/未见任务**上学得更好”，而不是“agent 在这一题上猜得比 specialist 准”。[^hace]

## 1. HACE 原文的机制

### 1.1 一轮循环

设 specialist 为 S（领域模型），LLM agent 为 A，harness 为 H。训练池有标注实例 `(x_i, y_i)`；prompt 只给 agent `x_i` 和当前 specialist 的候选/排序，不给标签。每轮：

1. **提出 harness。** 从已接受的 harness archive 取两个，选记录分数较高者，改动 1–2 个离散字段得到 H′。H 决定 agent 能看到什么、如何解析回答、训练哪批实例。
2. **探索 + specialist 更新。** agent 对候选重排。对回答 τ，任务质量为 q；若 `r_i(τ) = q_i^A(τ) − q_i^S > 0` 且格式合法，则通过验证。注意这是“**在同一个候选视图里比当前 specialist 排得更好**”，不是答对绝对值。harness 的 curriculum 用这些结果选 `I_t^S`，specialist 再用**原始标签**做监督学习得到 S′（固定步数）。
3. **联合选择。** 对候选 c 使用 `s_i(c) + λ·a_i(c)` 融合 specialist 分数与 agent 排名倒数折扣分数；λ 在一个折上拟合、另一个折上评估（说明：按原文 §4.2 与附录 B.3 的规则做折间交换）。若一对 `(S′, H′)` 在同一验证批上的 `ΔJ = J(S′,H′,A_t) − J(S_t,H_t,A_t) > 0` 才接受，否则恢复参数/优化器/校准/harness。
4. **agent 更新。** 用接受后的 `(S̄_t, H̄_t)` 重采回答，每题保留贡献最大的正收益回答（或按 curriculum 保留上半），用 on-policy reinforced self-training 的 NLL 更新 LoRA adapter。论文称之为 RL，但实现是带过滤的离线式/同策略式 SFT，没有策略梯度或 critic。

来源：HACE §4.1–4.2、附录 B.3、C.3。[^hace] 最后一句话的“不是 PPO/GRPO”来自式 (5) 与官方 `hace/agent.py` 的 `sft` 实现：选样本后直接算 next-token NLL。[^hacecode]

### 1.2 HACE 的“harness”其实很窄

论文的 harness 主要是离散提示/上下文/课程配置，不是可执行代码、工具、记忆或控制流。例如：推荐域可搜历史长度 `n_history`、`top_k`、`promote_from`、是否显示年份/类别；蛋白域可搜已知注释数、定义长度、是否显示 aspect/organism；材料域可搜原型长度、是否显示元素集合/名次；外加 `spec_curriculum` 与 `agent_curriculum`。搜索动作是从 archive 采样父代并随机改 1–2 个字段。[^hace][^hacecode]

**推断：** 这更像“候选视图 + 数据课程”的联合配置搜索，而不是其他 2026 工作中那种会改 prompts、tools、middleware 的 harness engineering。两者都可叫 harness，但不能直接比较“搜索空间大小”或“是否自修改代码”。

### 1.3 理论到底保证了什么

- **Theorem 1（Learning from Evolving Experience）**：对任意固定的 specialist 类、损失和源分布，最终 specialist 的源风险 ≤ “覆盖不足的源质量” `U_T(v)` + “已接受暴露上的损失 + log(|F|/δ)” / ((1−e−1)v)。直觉是：**既要把各类实例暴露给 specialist，又要在这些已接受的经验上保持低损失**；后续更新如果遗忘早先实例，界也会变差。
- 这是对“自适应选择后的风险”的条件型充分分析，不是收敛保证：如果接受概率为 0，则 `U_T(v)=1`，界没有信息；它也没有证明 agent 会变强、harness 搜索会找到有用视图、或测试分布会变好。**推断：** “Recursive self-improvement / evolution 的普遍性”仍是愿景，不是定理的推论。
- **Proposition 1** 给 agent 拟合前后验证质量的关系：在固定参照下，需要 `g_t > k_t`（被选回答的加权分布与当前策略在“通过验证的回答集合”上的分布的 KL）；改变参照后还要额外条件 `η_t < α_t(e^{g_t−k_t}−1)` 才能保证验证率上升。它解释了一个关键现象：**更新 agent 不一定使它更会提供正贡献；specialist/harness 的下一步变化可能把旧回答变成无效。**

## 2. 证据强度：结果、边界、代码核验

### 2.1 作者报告的主要结果

| 领域 / 数据 | 主指标（3 seeds） | 相比基线的关键信息 |
|---|---|---|
| 推荐：ML-1M + 四个 Amazon 类目；SASRec、HSTU、Wukong | HR@10 | **15/15 个设置均值最高**；相对 Base 的提升 2.9%–18.5%，平均 12.1%（§5.1，Table 1） |
| 蛋白：CAFA，ESM-2 650M / ProtT5-XL | NDCG（5/10 平均） | 0.6285→0.6745；0.6241→0.6739；Fmax 0.2218→0.2438；0.2221→0.2317（Tables 2、5） |
| 材料：WBM，CHGNet | NDCG（3/5 平均） | 0.6388→0.6541；F1 0.5159→0.5513；DAF 1.644→2.242（Tables 2、6） |

在比较对象上，作者报告超过了 ReST-EM、Meta-Harness、OpenEvolve、DGM、TTT-Discover。各域的 Base specialist 都已先训练到收敛：**再按原监督方案续训 33 epoch，报告指标变化 <0.001**（§C.3）。这说明 HACE 的定位是“把已收敛模型再往前推”，不是普通从零训练。

**消融（Table 3，数值越低越差）**：

| 去掉的组件 | Toys / SASRec HR@10 | CAFA / ESM-2 NDCG | WBM / CHGNet NDCG |
|---|---:|---:|---:|
| HACE 完整 | 0.0706 | 0.6745 | 0.6541 |
| 无 harness 优化 | 0.0658 | 0.6307 | 0.6500 |
| 无 specialist 优化 | 0.0641 | 0.6310 | 0.6395 |
| 无 agent 优化 | 0.0622 | 0.6520 | 0.6502 |
| 无联合选择 | 0.0650 | 0.6531 | 0.6497 |
| 无 agent-guided experience | 0.0662 | 0.6575 | 0.6507 |

推论：移除 agent 优化在推荐任务损失最大；移除 harness 与 specialist 在 CAFA 的损失接近且最大；移除 specialist 在 WBM 损失最大。**推断：** “哪个组件最重要”依任务而异，不能把这归结成一个通用杠杆。

两个额外的**作者报告**发现：

- **模型规模不单调。** CAFA 上 ESM-2 从 35M 到 3B 的 HACE 增益为 +0.0409 到 +0.0460；固定 ESM-2 650M 时，Gemma-4 E2B +0.0012、E4B +0.0460、26B-A4B +0.0054（Table 4；各自 30 轮、3 seeds）。**推断：** agent 的“会教”不等于“更强”，但该实验不能解释为什么 26B-A4B 更差。
- **生成预算很大。** 每轮采 192 个训练实例；推荐与晶体每实例 m=8，蛋白 m=4；验证批 ≤256；推荐/材料 specialist 200 步、蛋白 750 步；B200 集群。按 m 与每轮实例数算，**每轮名义上就要 1536 / 768 个 agent 回答**，还不含多轮验证采样。主文没有给各方法总 token/GPU-hour 对照。[^hace]

### 2.2 证据边界（原文没有报告的）

- 只有三个域内的留出划分；每个域的训练/验证/测试互斥，但**没有跨数据集、跨领域、OOD、1/4/8/16-shot 或 meta-test**。作者用 “universal approach” 的措辞，但该主张的实证范围还很窄。
- specialist 并非都是“基础模型全量更新”：蛋白只训预测头；材料在代码里只训基于冻结 CHGNet 的 residual energy head；推荐才更新模型参数。**推断：** “specialist foundation model 的协同进化”的适用范围/更新粒度需要限定。
- 没有多 specialist、多 agent、长期漂移测试、人类评估或安全审计；作者在附录 A 明确承认只做“一个 specialist + 一个 LLM agent”，并把多 specialist 留给未来工作。
- 没有独立复现；没有报告总成本-收益曲线；是否与基线在等总 token、等 GPU-hour 下比较，无法从主文核实。

### 2.3 公开代码里需要作者澄清的三处

以下均是**直接观察**，不是对结果的否定；但做复现或引用时应当写清。

1. **CAFA 的对比对 HACE 更有利。** 官方 README 写：推荐/晶体稳定性“所有方法都重训 specialist”，**蛋白功能预测“只有 HACE 重训它”**。代码 `hace/tasks/protein.py` 的 `spec_update(arm)` 也只在 `arm == "hace"` 时返回 True；推荐与材料模块所有 arm 都返回 True。[^hacecode] 论文附录 A 承认方法能更新的组件不同。**影响：** CAFA 上的大胜不能读成“同一更新预算下的算法胜出”；去掉 specialist 优化的 HACE 只有 0.6310，接近若干基线。至少应补“所有 arm 都重训 specialist”的对照，或明确把冠军称为完整系统。
2. **式 (5) 与代码的 loss mask 不一致。** arXiv v1 的式 (5) 及附录 B.2（式 35）说 loss 平均包含 prompt 与 response 的预测 token；官方 README 与 `hace/agent.py` 的 `sft` 注释写的是 “response-masked loss”，代码用 `mask = resp[:, 1:]` 只对 response token 求 NLL。[^hace][^hacecode] **影响：** 理论命题含 prompt 项，实验代码却没有；可能只是论文笔误或后修代码，需作者说明以哪一个为准。
3. **CHGNet 的可训练范围表述不一。** 论文 Table 7 把材料的更新参数列为 “Model parameters”，官方 README 则说 CHGNet backbone 冻结、只训 prediction head；代码用 `ResidualEnergyHead`。**影响：** 需在表格中明确“全模型 / 残差头”以判断适配容量与可迁移性；这里更像术语含糊，不足以断定错误。

另外，官方 `hace/loop.py` 的文档直接说所有被比较的方法共用同一个 loop，只是 harness parent 与 agent 更新方式不同（部分 baseline 不更新 agent）。**推断：** 这些结果应理解为“在共同框架下的标准化适配”，不是各方法原始论文的逐字复现。附带的实践提醒：公开代码到 12-14 只有 2 个提交（初始 commit 与项目页），**没有第三方复现**。[^hacecode]

## 3. 2025–2026 的相邻图谱

### 3.1 用“谁在变、什么在监督”看几条路线

| 路线 | 变的是什么 | 代表工作（2025–2026） | 与 HACE 的区别 |
|---|---|---|---|
| 只改 harness / agent 程序 | prompts、tools、memory、control flow、agent code；权重冻结 | Meta-Harness、DGM、Hyperagents、AHE、Self-Harness | 没有权重式的 agent/specialist 互相教；HACE 多了双方参数与相对收益验证。[^meta][^dgm][^hyper][^ahe][^selfharness] |
| 只改模型权重 | self-edit→SFT、test-time RL 等 | SEAL、TTT-Discover | 单模型自我适应；没有“另一个 specialist 改变任务”的耦合。[^seal][^ttt] |
| 模型权重 + harness 协同 | 同一 agent 的模型和外围执行层，或 trainer 级联 | SIA、HarnessForge、HarnessX、HASE、Co-Harness、HELIX、CoEvo-RSI | 同构系统为主：模型主要是同一模型的继续训练；“谁是 specialist / 谁教谁”没有 HACE 的异质分工。[^sia][^harnessforge][^harnessx][^hase][^coharness][^helix][^coevorsi] |
| 任务/数据/环境/伙伴协同 | 数据分布、task proposer、optimizer agent、环境 | CoEvolve、Escher-Loop、Absolute Zero、R-Zero | 改变任务或伙伴，而非在固定标注池中把“谁比谁好”变成监督信号。[^coevolve][^escher][^azr][^rzero] |
| 异构专业模型 × LLM | 专业模型提供推理/预测接口 | Eywa（推理期协作）；HACE（训练期互教）；MAD-OPD（教师集体做 on-policy 蒸馏） | Eywa 不共同训练；HACE 是双向更新；MAD-OPD 是教师固定、学生更新。[^eywa][^madopd] |

此外，2026 年出现了这批工作的“元层”：Co-Evolution in Agentic Systems 把协同演化分为 agent–agent、agent–environment 与 meta co-evolution；RSI roadmap 按 “What improves / Who drives” 两轴整理；CoEvoBench 把“LLM 研究员能否同时训练模型和改 harness”做成 24 小时预算的 benchmark；Auditing the Product, Not the Recursion 则质疑 RSI 论文的过程性证据。[^coevosurvey][^rsroadmap][^coevobench][^rsiaudit]

**推断：HACE 在概念上更接近“异构的 model–model 协同”，而不是狭义多 agent 协作。** 它的 specialist 不执行工具，agent 也不改工具；二者共享一个任务视图与验证器。把它硬塞进“多 Agent 通信/角色分工”会错位；把它看作“模型–harness 同构协同”也会漏掉 specialist 的独立参数。

### 3.2 时间线：从“改脚手架”到“改双方”

- **2025 后半年：** DGM 用 archive + benchmark 验证自修改 agent code；SEAL 让模型生成自己的 SFT self-edits，再用下游表现做 RL；Absolute Zero / R-Zero 让 proposer 与 solver（或任务课程）共同进化。它们提供“生成 → 验证 → 保留”的原型。[^dgm][^seal][^azr][^rzero]
- **2026 Q1：** Meta-Harness 让 proposer 看所有候选的源码/分数/traces 来搜 harness 代码；Hyperagents 把 meta-level 修改程序也变成可编辑对象；TTT-Discover 在测试问题上学；EvoX/AdaEvolve 让搜索策略自己适应。[^meta][^hyper][^ttt][^evox][^adaevolve]
- **2026 Q2–Q3：** AHE 的可观测性/可回滚编辑，Self-Harness 的 weakness→proposal→regression，SIA 的 harness+weights 双杠杆，HarnessForge 的 fault-guided harness + policy alignment，HarnessX 的 typed primitives，HASE 的统一生成/改 harness action space，Co-Harness 的 HarnessCritic + 重训，HELIX 的 source-traceable atoms/sibling trajectories。共同口号从 “prompt optimization” 变成 “co-evolution”。[^ahe][^selfharness][^sia][^harnessforge][^harnessx][^hase][^coharness][^helix]
- **2026 Q4：** 8 月综述给出三阶段分类；10 月 HACE 把“专业模型与通用 agent 的互教”推出来，同月 audit 论文质疑很多 RSI 结论只有 product evidence；11 月 CoEvoBench 显示递归迭代极易“首步很大、后劲不足”；12 月 CoEvo-RSI 用 40 轮对照显示对比方法会进入平台期，而 CoEvo-RSI 仍能继续改进；Co-Harness 更新到 v2，HACE 开源；12-07 的 AutoResearch Arena 又把证据链与过程评估做成了 benchmark。[^coevosurvey][^rsiaudit][^coevobench][^coevorsi][^coharness][^hacecode][^autorearcharena]

截至 2026-12-18 的新意判断：**“同时改模型和 harness”已经拥挤；“异质 specialist–LLM agent、用相对预测增益做验证、并有联合接收门”是 HACE 较清晰的差异位。** 但“新”不等于已证实：这几篇最新工作都还没有交叉引用 HACE，也没有在同一 benchmark 上直接比较。**推断**：一个自然的汇合点是 CoEvo-RSI 式的更新责任分配 + HACE 式的相对收益验证 / HELIX 式的可溯源 harness。

## 4. 可借鉴的方法设计

### 4.1 八项代表方法

| 方法（日期） | 更新对象 | 学习/反馈信号 | 值得注意的机制 |
|---|---|---|---|
| **HACE**（2026-10） | specialist 参数 + LLM agent LoRA + 离散 harness 配置 | 同视图 NDCG 的相对正收益 `r=qA−qS`；原始标签训练 specialist；联合验证 | 相对贡献验证、两个折的 λ 联合接收、回滚、archive + 变异、agent-guided curriculum |
| **Co-Harness**（2026-07；v2 2026-12） | harness 代码/配置 + 模型权重 | 失败轨迹给 HarnessCritic 提局部修改并验证；在改后的 harness 下收迹、筛 quality 做 SFT | 真正交替：harness 改完→模型在新轨迹上学→新模型指导下一轮 harness；有两轮主实验和 200+ 小时案例 |
| **HASE**（2026-07） | 同一模型的任务解与 harness 编辑（统一动作空间） | agentic RL；可修 evaluator | 一个模型在同一个多轮动作空间里“解题或改 harness”，解决职责割裂 |
| **HarnessForge**（2026-06） | harness 结构 + policy | fault-guided harness tailoring；harness-conditioned policy alignment | 把 adaptation 明确拆为 harness 执行结构与 policy 推理行为两层 |
| **HELIX**（2026-08） | 源码可溯源的 harness atoms + 模型 | 已验证的 sibling trajectories（SFT/critic/filter/preference 数据） | typed ports/atoms/recipes/provenance；同一 harness 组合既能提升当前模型，也产生训练数据；主要报告一轮 code repair |
| **SIA**（2026-05） | harness + 模型权重（Feedback-Agent 改两者） | 任务反馈；三域（法律/GPU kernel/单细胞） | “双杠杆”比单改 harness 好；但 harness 与权重之间的责任分配较手工 |
| **CoEvo-RSI**（2026-12） | 模型权重（GRPO）+ harness 代码（evolver） | 对每个任务算 counterpart 最近更新带来的行为变化；失败归因给谁改（self-judgment）；历史干预成功率调 β | 40 轮、四 benchmark、等 rollout cap；明确把“轨迹分给 model 还是 harness”变成分配问题；结果先慢后超 |
| **Meta-Harness**（2026-03） | 只改 harness 代码（模型固定） | proposer 可读全量源码、分数与执行 traces | 以文件系统保全部候选经验；说明“给优化器的反馈保真度”本身是设计变量 |

补充代表：DGM（archive + 自修改 code）、Hyperagents（meta-level 也可改）、SEAL（self-edit→SFT→用下游结果做 RL）、TTT-Discover（在单个难题的测试时 RL）、CoEvolve（从 forgetting/uncertainty 找失败模式→LLM 造任务→环境验证→更新数据分布）、Escher-Loop（Task Agent 与 Optimizer Agent 通过动态 win-loss 互评共进化）、AutoDesign（用 meta-harness 优化长程设计任务的 harness）。[^dgm][^hyper][^seal][^ttt][^coevolve][^escher][^autodesign]

### 4.2 可复用的 6 个设计原则

1. **先定义“贡献”，再更新。** HACE 不是把 agent 的原始回答全部蒸回模型，而是只保留在**当前** specialist 参照下能提高任务质量的正贡献；正贡献阈值随模型状态重算。CoEvoBench 也显示“改进/变差”会随 harness 改而翻转。
2. **把参照对象一起判。** 更新 A 或 S 后，要和当前配对在同一验证批上比联合指标；差就 rollback。HACE 的 joint selection 与 Co-Harness/Self-Harness 的 validation/regression gate 同族。
3. **找“可教样本”而不是“难题”。** HACE 的 curriculum 可分 verified、unsuccessful、uncertainty、uniform；CoEvo-RSI 则用“对方更新带来的行为变化 + 失败归因”来分派轨迹。重点从“样本难度”转为**对谁有信息**。
4. **让 harness 可溯源、可组合。** HELIX 的 typed atoms、HarnessX 的 substitution algebra、AHE 的文件级组件/预测-验证合同，都在解决“改了哪里、为什么改、以后还能不能回滚”的问题。HACE 的窄配置搜索容易复现，但表达力有限。
5. **不要只优化最终分数，也看兼容性。** 维护 `模型 checkpoint × harness checkpoint` 的交叉矩阵；改变其中一个后，旧的对偶可能失配。CoEvo-RSI 报告 mismatch deficit 随 checkpoint 距离增大；CoEvoBench 报告 trained weights 在 reference harness 下从 19.8 跌到 2.6。[^coevorsi][^coevobench]
6. **对“递归”做同起点、同预算的对照。** 比较改进程序本身，而不是只比较改进后的产品：用同一个起点、同 token/GPU 预算，看后续轮次能否比“一次最强更新/较早程序”更优；并至少做两次整环重跑。审计综述指出这些证据在 RSI 文献中系统缺失。[^rsiaudit]

## 5. 问题清单（按可行性/重要性）

### Q1 何时才叫“协同进化”，而不是交替训练？
**依据。** 2026 综述把 co-evolution 定义为至少两个演化单元都改变，并彼此施加演化压力；HACE 观察的是“specialist 进步后，原先的 agent 回答不再正贡献”，但论文没有一个独立的 co-evolution 测量。[^coevosurvey][^hace] **可做的检验：** 建 checkpoint 交叉矩阵：旧/新 agent × 旧/新 specialist × 旧/新 harness。如果旧 agent 对新 specialist 同样好，或新 agent 对旧 specialist 反而更差，就只是并行自训练，而不是“协同”。

### Q2 HACE 的收益到底归因于谁？
**现状。** 消融显示组件重要性随任务变；CAFA 的大胜主要来自只有 HACE 做 specialist 重训；所有对比方法共用一个 loop。**可做的检验：** 2×2×2 factorial：agent 更新 × specialist 更新 × harness 搜索；每个 arm 从相同 Base 和相同总预算出发；另报“HACE 算法在完整可更新组件下的对照”。[^hace][^hacecode]

### Q3 “相对预测增益”是不是对的教师信号？
**现状。** `r=qA−qS>0` 只说明 agent 在这个已标注实例上排得比当前模型好；它不说明它能提供可迁移的技能，也不奖励“有学习价值但暂时答错”的探索。当 harness 的候选视图把相关候选排除了，或者 specialist 已经到视图上限，就不存在正贡献（附录 B.3 的 ceiling）。[^hace] **可做的检验：** 对比三类奖励：① 当前题预测优势；② 把该回答加入 agent 训练后对独立 query 的学习增益；③ 信息增益/不确定性。控制候选数、采样数、标签数。

### Q4 harness 应该搜多宽，如何防验证集过拟合？
**现状。** HACE 只改低维离散配置，30–50 轮都在同一验证集上接受/拒绝；没有报告 val→test 的选择差距或更宽 harness 空间的对照。[^hace] **可做的检验：** 比 protocol-only、code/tool-level、typed harness 三种搜索空间；每一轮留出全新验证批；估计 `max over rounds` 的乐观偏差；报告最好轮 vs 最终轮。

### Q5 何时更新谁：能否学一个预算分配器？
**现状。** HACE 每轮固定做四步；CoEvo-RSI 证明把轨迹分给 model 或 harness 会影响 40 轮后的结果，固定归因会饱和。**可做的检验：** 把 `{agent, specialist, harness}` 的边际增益当作 bandit/因果归因；比较 alternating、uniform、behavioral-change、learning-gain 四种调度，等 rollout cap；把 `β` 的自适应与随机搜索对照。[^coevorsi]

### Q6 长期会不会遗忘、失配或崩塌？
**现状。** HACE 有回滚但只检当前验证批，没有跨 checkpoint 兼容性测试或 100+ 轮。CoEvoBench 的跨评估显示同一批权重在改 harness 后能从有效变有害；CoEvo-RSI 的 mismatch 随 checkpoint 距离增加。[^coevobench][^coevorsi] **可做的检验：** 每轮评 `{latest, previous}` 模型与 harness 的完整交叉矩阵，报 drawdown、恢复时间、遗忘率、第二半程斜率；加入数据/任务分布漂移。

### Q7 递归收益是否真的会复利？
**现状。** CoEvoBench：在改进的 run 中，首个候选通常已经拿到约 3/4 的总增益；在 28 个无缺陷且改进的 run 中，有 25 个这是最大一步；后半程的新最佳率下降过半。HACE 也只展示 best recorded trajectories，没有把“改进 agent 生成更好修改的程序”单独隔离。[^coevobench][^hace] **可做的检验：** 以同一 artifact 起点，比较早期版本与后期版本的修改程序，在相同预算和相同 held-out 上，至少重跑 2 次完整循环。

### Q8 它能迁移到真正缺标签、跨域的任务吗？
**现状。** HACE 的训练池有标签，验证/测试也在同域；没有 few-shot、OOD、跨域或新模型架构上的 transfer。**可做的检验：** 留出一个 domain / environment / architecture；1–16 shot support；只在元训练任务上做验证，meta-test 不参与任何选择；比较“HACE 式相对收益”与“静态 Skill”“随机 Skill”“更长 prompt”。这正是 IDEA-003 的切入点。

### Q9 理论能否给出“双方都变好”的保证？
**现状。** HACE 的 Theorem 1 只控制给定被接受经验下的 specialist 风险；Prop. 1 是验证质量的局部充分条件；都没有刻画 agent 的长期 regret、harness 搜索的探索、或 mutual improvement。**可做的检验：** 先在有限状态/小模型沙盒里定义更新图，问是否存在 `S_t, A_t` 同时单调改进的充分条件；再测试真实系统是否满足假设。注意别把“风险界”写成“递归自提升证明”。

### Q10 多 specialist / 多 agent 时如何分工与监督？
**现状。** HACE 在附录 A 明确只研究一对；多 specialist 会带来 credit assignment、多样性坍塌、串通、错误反馈放大。**可做的检验：** 2–4 个 specialist、不同能力/模态/是否共享验证器；测是否出现某个 specialist 垄断、互教是否产生可验证的跨域增益；预先设定 audit/rollback 与人类介入点。

### Q11 评测标准与可复现性
**现状。** 主文缺统一成本表；基线部分共用一个 loop，且 CAFA 只 HACE 重训；代码与式 (5) 的 loss 不一致。**可做的检验/规范：** 预注册主指标与预算；报 prompt/response tokens、GPU-hours、墙钟；做 matched-budget 与 matched-starting-artifact；公开每轮接受率、验证/测试 gap、失败案例；在正式引用前发 errata 说明。审计研究的数字显示：在其 90 篇自述 RSI 的研究中只有 22% 对全循环做了 ≥2 次重跑；26 篇声称“改进程序更好”的工作里只有 4 篇在相同起点、匹配预算下比较了前后程序。[^rsiaudit]

## 6. Insights（综合判断）

1. **Teacher 的价值是局部的，不是总体能力。** HACE 允许整体更弱的 agent 在某些实例上贡献正收益；scaling 结果甚至非单调。真正要找的是“对当前模型的知识缺口正对的样本/视角”。这比“用更强 LLM 蒸馏更弱 specialist”更能解释异构性。[^hace]
2. **Harness 在这里是“课程控制器”，不是外包装。** 它同时决定模型能看见什么、agent 答什么、specialist 训练哪批样本。HACE 去 harness 在三个域都掉；CoEvoBench 表 2a 中 harness 在 5 个任务里的 4 个拿走大部分增益。这个视角比“prompt engineering”更本质。[^hace][^coevobench]
3. **验证信号决定了一个系统能走多远。** 有标签、可执行 verifier 或清晰层级是好信号的前提。HACE 在候选视图/标签下定义“相对收益”；没有标签的开放任务必须找到别的可验证器；否则就退化为 judge 自评。可验证性越高，越可能得到闭环；也越容易被指标利用。
4. **协同进化必然是非平稳的。** 不仅“对手变了”，**监督分布**也变；旧权重、旧回答、旧 harness 的价值随着另一侧更新而变化。因此交叉兼容性应由一等公民指标来报（checkpoint × checkpoint），而不只看每个时间点的最高分。CoEvoBench、CoEvo-RSI 给了很强的直接证据。[^coevobench][^coevorsi]
5. **“递归”最稀缺的不是新想法，而是把反馈转成下一步正确决策。** CoEvoBench 里弱研究员完成所有步骤却没从负面结果改路线，强研究员一旦负结果就敢放弃训练；HACE 的 joint selection 把这种决策形式化了一小部分。下一步应研究学习“何时停止改、何时回滚、何时换对象”。[^coevobench]
6. **同一套“生成–验证–保留”模板有不同信息流。** 只改代码 harness 的方法从 traces 学；只改权重的方法从任务反馈学；HACE 让两边的学习对象互相定义；CoEvo-RSI 学的是给谁看什么轨迹。**未来差异点会在反馈通道与 credit assignment，而非模型大小。**
7. **广泛的“universal approach”是待检验假说。** HACE 的实测是 3 个域、若干候选排序指标、一个 LLM 家族为主；定理也非收敛保证。把它当作“一种有前景的架构模板”比当作已证实的通用协同进化定律更合适。[^hace]
8. **对研究者：先把单一变量做清楚，再堆组件。** 现有最多的问题是“完整系统 vs 原方法”的对比；最值钱的实验反而是小规模、控制严格的：比如在同一域，固定总采样，只改验证信号（r=qA−qS vs learning gain）。

## 7. 对 IDEA-003（Skill-guided HACE）的直接启示

1. **HACE 不是 few-shot 论文。** 它使用完整标注训练池 + 验证/测试集；每个候选的验证需要 `y_i`；报告没有 OOD/跨任务成绩。因此“HACE 已解决小样本”是错误归因。IDEA-003 的差异不是把 HACE 应用到 1/4/8/16-shot，而是改变更新对象：**从按当前样本增益选经验，转为用 Skill 改善 specialist 的独立学习/泛化。**
2. **不要照搬 `r=qA−qS`。** 在 few-shot 下这要求逐题标签和候选视图，标签会更稀缺；并且它只测短期预测，不测迁移。IDEA-003 原先提出的“在独立 query 上测 Skill 的边际学习收益”恰好补上这个缺口。建议把信号写成一个预注册的、在 support 之外估计的 `ΔR = R(S_base) − R(S_with_skill)`（风险越低越好），且 targets/test 永不参与反馈。
3. **要借的 HACE 机制：**（a）正收益门控；（b）不只看当前候选，还要改 view/curriculum；（c）新 `(specialist, harness)` 的联合验证与回滚；（d）只有正贡献才进 agent 的训练集；（e）把 harness 的显示字段/课程也作为搜索变量。**不要**直接抄它的全量设定和计算预算：它的采样成本很高，而且 CAFA 的强对比有 specialist 适配不对称。
4. **把兼容性写进 Skill-HACE 的安全带。** Specialist 更新后，之前验证过的 Skill 可能失效；Skill 更新后也需要重新测 specialist。至少做 `(旧/新 Skill) × (旧/新 specialist)` 交叉矩阵，报告退化比例；如果 Skill 经过若干轮会伤害旧任务，给出回滚/淘汰规则。
5. **最小、最有判别力的实验：** 在同一 backbone、同样 1/4/8/16-shot 标注、同样总调参次数和 LLM token 预算下，比较：无 Skill prompt tuning；静态人工/LLM Skill；随机/错误 Skill；HACE 式相对增益训练；Skill-HACE（用独立 query 的泛化收益选/改 Skill）。先在 IID 与一个留出的 OOD 环境/任务做。主结论应是 `OOD 的边际收益`，不是训练任务拍脑袋的胜率；反证条件沿用 IDEA-003 原文（控制预算后无益、只等于更长提示、跨任务消失）。
6. **一个新的可检验猜想：** “Skill 是比 single response 更可迁移的 agent→specialist 界面。” HACE 的验证单位是单个实例的排序；IDEA-003 可以把验证单位改成 *(Skill 影响下的学习轨迹)*，并测：同一 Skill 在新任务/新样本上的收益是否比同一长度普通文本稳定；失败时是 Skill 无效、注入失败，还是 specialist 已饱和。

## 8. 建议阅读顺序

1. **先读 HACE 自己**：摘要 → §4.1–4.2 的 4 步 → Table 1/2 → Table 3 → Theorem 1 的直觉与附录 A/B.3 限制；同时打开官方 README 和 `agent.py` 做一个“公式—代码”对照。[^hace][^hacecode]
2. **读最新反面/边界证据**：CoEvoBench（先读 Abstract 与 §5.1–5.3）看为什么递归容易停；CoEvo-RSI 的 §2.2–2.4 看怎样分派轨迹；Co-Harness 看 truly alternating 的 harness→weight 闭环。[^coevobench][^coevorsi][^coharness]
3. **补最短综述坐标系**：Co-Evolution in Agentic Systems 的 §2.2–2.3 与 §6；RSI roadmap 的 §2、§5、§9；Auditing the Product 的 abstract 与 findings。只想知道分类可读前两篇。[^coevosurvey][^rsroadmap][^rsiaudit]
4. **方法线**：Meta-Harness → HELIX / SIA / HarnessForge / HarnessX / HASE → SEAL / TTT-Discover → CoEvolve / Escher-Loop / Eywa。与其全读，不如选一个横切问题：比如“共享验证器会不会被操纵？”“更新谁，用什么信号”或“harness 的可溯源表示”。[^meta][^helix][^sia][^harnessforge][^harnessx][^hase][^seal][^ttt][^coevolve][^escher][^eywa]

## 9. InsightPro 参考了什么（以及它不能给什么）

- [InsightPro 页面](https://lab.einsia.ai/insightpro/)自述：256,227 篇论文、856 个领域、53,301 条 insight、51,858 条 problem（页面合计 105,159 条）；主张把领域文献压成可追溯的 insight/problem，并面向 idea 生成。它提示的组织方式是 **problem → insight → mechanism → Idea Card**；本报告沿用“问题—证据—机制”的结构。
- **直接观察（2026-12-18，API 快照）：** `GET /api/v1/papers/by-arxiv?id=2610.16078` 返回 `not_found`；按 HACE、coevolution、agent harness 等做 domain search，没有出现专门的 HACE 或 model–harness coevolution 领域。与“自我改进”最接近的 `self-improvement` domain 有 325 papers / 76 insights / 89 problems，但主要覆盖 self-training、self-rewarding、self-correction 等更早的文献。
- 可以借用的只是启发：其 `self-improvement-P0122` 指“有限样本、多轮自训练的改进保证依赖难度与采样预算”；`self-improvement-I0041` 是“自主生成任务/轨迹、用环境验证过滤后再监督”；`self-improvement-I0119` 是“代码 agent 的生成–编辑–执行–诊断循环”。这些帮我提出了 Q3/Q4/Q7，但**本报告没有把它们当作 HACE 或 2026 最新方法的原始证据**；真正的证据都在 arXiv 原页。
- InsightPro 自己的说明提醒：条目是从论文抽取合并的摘要，不是全文；无日期遮蔽，不能直接作泄漏抗性评测；没搜到也不证明新颖。这也解释了为什么本报告最终以已读全文/摘要的原始论文为准，没有使用 InsightPro 的排序当“新颖性结论”。

## 10. 检索与核验边界

- **日期与包含：** 2024-12-18 到 2026-12-18；核心论文的首次公开时间主要是 2025-05 至 2026-12。ReST-EM、Eureka 等早于窗口的工作只作为 HACE 的 baseline 被提到，未纳入本报告的“近两年”方法清单。
- **检索：** arXiv 精确短语 “heterogeneous agentic coevolution” 只命中 HACE（+两条同名但不同义的旧文）；用 “agent harness optimization”“co-evolve LLM agents”“self-evolving agent survey” 等扫描近 50 条/查询的结果；用 Semantic Scholar/OpenAlex 读取 HACE 的 36 条 references、2–3 条 citing records；对关键引用做全文检索。还从 CoEvo-RSI 的 bibliography 追到 HarnessForge、HarnessX、HELIX、SIA、HASE、Self-Harness。
- **没做到的：** OpenReview 的审稿页被人工验证页面拦截，未把评审内容或录用结论当作证据；未复现任何模型；部分只读到摘要或主文，未逐页读附录；不能保证漏掉未索引的 2026-12 最新预印本。
- **引用状态：** OpenAlex 在本次检索返回 2 条 citing works；Semantic Scholar 返回 3 条，二者不完全一致。它们主要是引用或背景提及，不是直接的 HACE 实证复现；引用数会变动。

## 参考（脚注即引用）

[^hace]: Wenqian Ye et al., [Heterogeneous Agentic Coevolution](https://arxiv.org/abs/2610.16078), arXiv:2610.16078v1, 2026-10-12. 本报告对全文 HTML 的 §4、§5、附录 A–D 做了核验。
[^hacecode]: [facebookresearch/hace](https://github.com/facebookresearch/hace) — README 与 `hace/agent.py`、`hace/loop.py`、`hace/tasks/protein.py`；核验的快照 SHA `280b98030c9ed3534ec90bdb7e23ae3c117f3dbb`（2026-12-14）；初始 commit 2026-12-13。项目页：<https://facebookresearch.github.io/hace/>。未执行其代码。
[^coevosurvey]: [Co-Evolution in Agentic Systems: Toward Self-Directed Evolution Beyond Human Design](https://arxiv.org/abs/2608.10299), arXiv:2608.10299, 2026-08-10；§2.2–2.3、§6，附录 A。
[^rsroadmap]: [What Improves, Who Drives It: A Roadmap Towards Reliable Recursive Self-Improvement](https://arxiv.org/abs/2611.37168), arXiv:2611.37168, 2026-11-27；§2、§5、§9、§12。
[^rsiaudit]: [Auditing the Product, Not the Recursion: The Evaluation Evidence Behind Recursive Self-Improvement Claims](https://arxiv.org/abs/2610.27610), arXiv:2610.27610, 2026-10-20；abstract 与摘要级数字。
[^coevobench]: [CoEvoBench: Can LLMs Drive Recursive Co-Evolution of Agentic Systems?](https://arxiv.org/abs/2611.27116), arXiv:2611.27116, 2026-11-20；§4.2–5.3、Tables 1–3。
[^coevorsi]: [CoEvo-RSI: A Recursive Self-Improvement Framework for Long-Horizon Model–Harness Co-Evolution](https://arxiv.org/abs/2612.06756), arXiv:2612.06756, 2026-12-04；§2–3、§3.2–3.6。
[^coharness]: [Co-Harness: Co-Evolving Harnesses and Model Weights for LLM Agents](https://arxiv.org/abs/2607.22688), arXiv:2607.22688, v1 2026-07-17 / v2 2026-12-14。
[^hase]: [Harness-Aware Self-Evolving: Co-Evolving Model Weights, Harness, and Task Solutions](https://arxiv.org/abs/2607.03935), arXiv:2607.03935, 2026-07-04。注意此处 HASE 不是 HACE。
[^harnessforge]: [HarnessForge: Joint Harness and Policy Evolution for Adaptive Agent Systems](https://arxiv.org/abs/2606.01779), arXiv:2606.01779, 2026-06-01。
[^harnessx]: [HarnessX: A Composable, Adaptive, and Evolvable Agent Harness Foundry](https://arxiv.org/abs/2606.14249), arXiv:2606.14249, 2026-06-12。
[^helix]: [HELIX: Model-Harness Co-evolution for Recursive Self-Improvement](https://arxiv.org/abs/2608.13951), arXiv:2608.13951, 2026-08-14。
[^sia]: [SIA: Self Improving AI with Harness & Weight Updates](https://arxiv.org/abs/2605.27276), arXiv:2605.27276, 2026-05-26。
[^selfharness]: [Self-Harness: Harnesses That Improve Themselves](https://arxiv.org/abs/2606.09498), arXiv:2606.09498, 2026-06-08。
[^ahe]: [Agentic Harness Engineering: Observability-Driven Automatic Evolution of Coding-Agent Harnesses](https://arxiv.org/abs/2604.25850), arXiv:2604.25850, 2026-04-28。
[^meta]: [Meta-Harness: End-to-End Optimization of Model Harnesses](https://arxiv.org/abs/2603.28052), arXiv:2603.28052, 2026-03-30。
[^dgm]: [Darwin Gödel Machine: Open-Ended Evolution of Self-Improving Agents](https://arxiv.org/abs/2505.22954), arXiv:2505.22954, 2025-05-29。
[^hyper]: [Hyperagents](https://arxiv.org/abs/2603.19461), arXiv:2603.19461, 2026-03-19。
[^seal]: [Self-Adapting Language Models](https://arxiv.org/abs/2506.10943), arXiv:2506.10943, 2025-06-12。
[^ttt]: [Learning to Discover at Test Time](https://arxiv.org/abs/2601.16175), arXiv:2601.16175, 2026-01-22（TTT-Discover）。
[^evox]: [EvoX: Meta-Evolution for Automated Discovery](https://arxiv.org/abs/2602.23413), arXiv:2602.23413, 2026-02-26。
[^adaevolve]: [AdaEvolve: Adaptive LLM Driven Zeroth-Order Optimization](https://arxiv.org/abs/2602.20133), arXiv:2602.20133, 2026-02-23。
[^coevolve]: [CoEvolve: Training LLM Agents via Agent-Data Mutual Evolution](https://arxiv.org/abs/2604.15840), arXiv:2604.15840, 2026-04-17。
[^escher]: [Escher-Loop: Mutual Evolution by Closed-Loop Self-Referential Optimization](https://arxiv.org/abs/2604.23472), arXiv:2604.23472, 2026-04-25。
[^eywa]: [Heterogeneous Scientific Foundation Model Collaboration](https://arxiv.org/abs/2604.27351), arXiv:2604.27351, 2026-04-30（Eywa）。
[^madopd]: [MAD-OPD: Breaking the Ceiling in On-Policy Distillation via Multi-Agent Debate](https://arxiv.org/abs/2605.01347), arXiv:2605.01347, 2026-05-02。
[^azr]: [Absolute Zero: Reinforced Self-play Reasoning with Zero Data](https://arxiv.org/abs/2505.03335), arXiv:2505.03335, 2025-05-06。
[^rzero]: [R-Zero: Self-Evolving Reasoning LLM from Zero Data](https://arxiv.org/abs/2508.05004), arXiv:2508.05004, 2025-08-07。
[^autodesign]: [AutoDesign: Meta-Harness Optimization for Long-Horizon Agentic Design](https://arxiv.org/abs/2608.13560), arXiv:2608.13560, 2026-08-13。
[^autorearcharena]: [AutoResearch Arena: An Evidence-Linked Benchmark for Auto-research Agents](https://arxiv.org/abs/2612.10395), arXiv:2612.10395, 2026-12-07。
