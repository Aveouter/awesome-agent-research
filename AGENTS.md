# AGENTS.md

本仓库是个人 Agent 论文阅读与知识记录系统，服务于轻量收藏、分层阅读、可靠笔记、知识连接与长期回顾。

## 开始工作前

1. 阅读 `CONTEXT.md`，使用仓库定义的术语。
2. 阅读 `WORKFLOW.md` 中与当前请求对应的阶段。
3. 检查 `papers.md` 和现有笔记，避免重复收录或覆盖人工记录。
4. 论文任务优先使用 `.agents/skills/run-agent-paper-workflow/SKILL.md`。
5. 阅读 `docs/storage-boundaries.md`，确认已启用本地 Git hooks；实际处理的 PDF 必须位于仓库外。

## 内容层次

- `inbox.md`：尚未筛选的候选论文。
- `papers.md`：论文 ID、阅读状态和证据等级的唯一总表。
- `notes/`：每篇论文唯一的、供人阅读的主笔记。
- `artifacts/<paper-id>/`：核心论文的 extract、critic、design、spec、audit 分阶段产物。
- `concepts/`：跨论文稳定概念。
- `entities/`：数据集、benchmark、方法、实验室等实体页。
- `syntheses/`：跨论文对比和综合判断。
- `reports/`：月报、方向报告和阶段性长文。
- `research/`：当前方向地图和待验证想法。
- `experiments/`：复现代码、配置和汇总结果。

## 操作边界

Capture 只写 inbox；Register 查重后分配 ID、登记总表和唯一笔记；Read 更新笔记；Connect 按需链接；Review 更新原页。状态定义及历史迁移见 WORKFLOW.md。

## 不变量

- 论文主页、会议页面、出版方或 arXiv 是元数据与主张的首选来源。
- 数值结论尽量标注页码、表格或图编号；没有核实就明确写“原文尚未核实”。
- 区分“作者报告”“从结果间接观察”“个人推断”；不得把推断写成论文结论。
- 原文未提供的信息写“原文未报告”，不得补全猜测。
- `status` 表示人的工作进度，`evidence_level` 表示当前笔记依赖的证据深度，两者不得混用。
- AI 辅助导读不能自动把用户的阅读状态改成 `SKIMMED` 或 `DEEP_READ`。
- 一篇论文只有一个主笔记和一个 ID；重读时更新原页面，不创建重复页面。
- PDF、模型、数据集、密钥和大型原始轨迹不提交到 Git。
- `D:\paper` 整个目录不纳入 Git。Zotero 数据库、账号配置、附件和全文提取副本只留在本地；不要递归扫描配置目录。
- 仓库以 Markdown 笔记及必要的引用/维护源码为主；文件类型、大小和内容边界由 `scripts/check_git_boundary.py` 检查。不得绕过 hooks 或用改后缀、LFS、符号链接规避规则。
- 共用规则在本仓库维护；Claude Code 通过 `CLAUDE.md` 引用，其他客户端先确认加载 `AGENTS.md`。模型名称不保证规则自动生效。
- 本次重构合并后，普通笔记按阅读批次共用分支与 PR；公共规则、脚本、模板和迁移使用独立维护 PR。并行任务使用独立 worktree 并明确文件归属，不自动委派额外 Agent。
- 所有修改都从最新 `main` 建立独立分支，通过 Pull Request 和自动检查后再合并；不得直接推送 `main`。
- 修改论文笔记时，只改正文叙述（如 TL;DR、Method、Takeaways、个人理解或证据位置）无需同步 `papers.md`，避免无意义的同步修改；若 Status、Evidence、Next Step 或影响总表索引的元数据（方向、年份/会议、标题、笔记链接）改变，须在同一个变更中同步 `papers.md`；元数据改变时同步 `references/library.bib`。
- 保留人工笔记。无法确认内容归属时，只追加有来源的补充，不静默改写原判断。

## 完整分析链

普通阅读（包括完整阅读分析）将事实和批判性理解整合到主笔记。只有用户明确要求分阶段研究或复现产物时，按以下边界执行：

```text
paper note → extract → critic → design → spec → audit
```

- `extract` 只提取实验与证据，不提出方法改进。
- `critic` 分析 claim—机制—证据链，不直接写完整实验方案。
- `design` 把一个明确质疑转成低成本、可控制的验证实验。
- `spec` 把设计翻译成可执行任务，不臆造仓库路径或训练入口。
- `audit` 只检查结构、证据和跨阶段一致性，不代替上游重写。

artifacts/、research/、experiments/ 是可选扩展与历史资料，不是普通阅读校验前提。日志、周报、月报可选，既有资料保留。

## 完成前

运行：

```bash
python3 .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python3 scripts/check_git_boundary.py --staged
```

报告实际更改、当前论文状态、证据缺口以及建议的下一步。除非用户明确要求，不自动发布、分享或将仓库改为公开。
