# Domain Language

本仓库是个人 Agent 论文阅读与知识记录系统。

- **Capture**：标题、链接与可选理由进入 inbox，无 ID 或笔记。
- **Register**：查重后分配永久 ID，登记 papers.md、唯一笔记与引用。同论文不同版本沿用 ID。MA（多 Agent）、CL（持续学习）、MC（元认知）、X（跨方向）、LS（大小模型协同学习）、RA（RSI 与 Auto Research）编号不复用。
- **Status**：人工阅读进度 TO_READ、SKIMMED、DEEP_READ、ARCHIVED；papers.md 是唯一权威，笔记是镜像。AI 导读不代表人读过。
- **Previous reading status**：ARCHIVED 时在主笔记 Metadata 持久化的归档前人工进度（TO_READ、SKIMMED、DEEP_READ）。恢复只能等于该值；缺失或 legacy 不猜测，须人工迁移。
- **Evidence level**：记录核验材料范围 abstract-only、skimmed、full-paper，不是状态或可信度评分；历史兼容见 WORKFLOW.md。
- **Paper note**：唯一主笔记，记录问题、方法、证据和个人理解，重读更新原页。
- **Claim**：作者主张或个人判断；作者报告、直接证据、间接观察与个人推断分开。
- **Connection / Synthesis**：可选知识链接 / 有来源的跨论文对照与总结。
- **Reading History**：分次阅读、重读、理解变化和明确迁移的历史。
- **Analysis artifact / Research hypothesis / Reproduction**：可选历史研究扩展，分别为分阶段产物、可证伪判断和实验验证，独立于阅读生命周期。
