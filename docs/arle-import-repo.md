# ARLE 仓库只读导入与引用映射契约（T07）

本文档固定 T07 在 [T06 Work 目录契约](arle-contract.md) 之上新增的 `import-repo` 命令、
`work_citations` 表与只读导入语义。范围：从当前仓库的 `papers.md`、主笔记 Metadata、
`references/paper-citekeys.json` 与 `references/library.bib` 解析论文与 citekey 映射，写入显式指定的
本地 SQLite 目录。非目标：写回 Git、全文/段落摄取、外部发现、引用渲染（T17）与模型调用。

本文档不改变 T06 的 JSON envelope、显式 `--db`/`ARLE_DB`、Git 工作树拒绝、migration ledger、
命令发现方式，也不改变 Work JSON 的固定五字段形状：
`work_id, title, year, aliases, repo_paper_id`。citekey 与原始 BibTeX 保存在独立关联表中，
不加入 Work JSON，因此 T06 的读取契约保持兼容。

## 1. CLI

```bash
python -m arle --db /path/outside/repo/arle.sqlite import-repo --repo /path/to/awesome-agent-research
python -m arle --db /path/outside/repo/arle.sqlite search-papers --query MA-001
python -m arle --db /path/outside/repo/arle.sqlite search-papers --query cemri2025mast
```

- `--repo PATH` 必填：指向一个研究仓库 checkout。只读，不会创建、修改或删除其中任何文件，也不改 Git。
- 数据库必须位于 Git 工作树之外（沿用 `use_database`）；不给 `--db` / `ARLE_DB` 时是
  `database_not_configured`，在 Git 工作树内是 `database_in_git_repo`。
- 所有响应仍是 T06 envelope；成功退出码 0，失败退出码 1。
- 命令由 `src/arle/commands/import_repo.py` 通过 T06 的模块发现注册，不修改 `cli.py`。

## 2. 导入前的仓库 validate 与解析

顺序固定：先 validate，再解析全部输入，最后才打开数据库。

1. `--repo` 必须存在且是目录，并包含仓库工作流校验器
   `.agents/skills/run-agent-paper-workflow/scripts/workflow.py`。缺失或不可读 → `repo_unreadable`。
2. 以 `sys.executable <repo>/.agents/skills/run-agent-paper-workflow/scripts/workflow.py validate`
   运行仓库自己的只读校验器（cwd 为 `--repo`）。非零退出 → `repo_validation_failed`，错误消息
   带出校验器文本；不改变数据库。校验器是“导入前 validate”的唯一权威，导入器不复制其全部规则。
3. `repo_import.load_repo_records` 解析并做本票所需的额外一致性校验。任何结构/元数据错误 →
   `invalid_repo`；文件不存在或读不了 → `repo_unreadable`。这些失败都在打开数据库之前发生。
   解析阶段还检查跨论文 alias 冲突（同 alias 被两个 repo paper 声明）。

### 2.1 数据来源与别名

- `papers.md` 的 8 列表格行：`ID`、`方向`、`年份/会议`、`论文`、`状态`、`Evidence`、`笔记`、`下一步`。
  - `repo_paper_id` = 第 1 列；标题 = 第 4 列（去首尾空白）；年份 = 第 3 列中第一个独立 4 位数字
    （1000–2999）。
  - 笔记链接 = 第 7 列的 Markdown 链接；目标必须在仓库内且存在。笔记 Metadata 的 `ID` 必须与
    总表 ID 一致。
  - `状态` 与 `Evidence` **不导入**：Git tracker 是人工阅读状态的唯一权威，DB 是派生 cache，
    不存 status 列，也不用于回写。
- 笔记 Metadata 的来源身份：`Paper`（必需）以及 `DOI`、`arXiv`/`arXiv ID`、`Preprint` 行。
  每个值按仓库 `workflow.py` 的同一规则规范化：arXiv abs/pdf/html/裸 ID → `arxiv:<id>`，
  DOI URL/裸 DOI → `doi:<小写>`，其他 HTTP(S) URL → `https`、host 小写、去 fragment 和尾斜线、
  保留 path 与 query。
- `references/paper-citekeys.json` 必须是 `{"<paper ID>": "<citekey>"}` 的扁平 JSON 对象：
  与总表 ID 双向一致（无缺失、无孤儿），citekey 非空且不重复，JSON 中重复的 paper ID 也拒绝。
- `references/library.bib` 用标准库 BibTeX 解析器读取（支持嵌套花括号、引号值、`#` 连接、`%` 注释）。
  citekey 不得重复，且必须与映射的 citekey 集合一一对应（缺失/孤儿均拒绝）。
  每条记录的原始 BibTeX 文本（从 `@` 到闭合括号）原样保存。
- 别名集合 = 上述笔记来源身份 ∪ BibTeX 的 `url`、`doi`、以及 `archiveprefix`/`eprinttype` 为
  arxiv 时的 `eprint` 身份；全部经 `canonical_alias`（trim、空白折叠、Unicode casefold）规范化、
  去重后按字符串升序排序。**第一项（字典序最小者）是 canonical alias**，`work_id` 由它经 T06 的
  `work_id_for_alias` 推导；其余别名 `is_canonical = 0`。

当前仓库快照（main @ 1993cff 后的 30 篇）解析结果：30 篇论文、30 个 citekey、41 个 alias；
其中 4 篇 DEEP_READ、26 篇 TO_READ（仅由 `papers.md` 读取，不进入 DB）。

## 3. Schema：migration 0020_repo_import

T07 追加（不修改既有 migration）`src/arle/migrations/0020_repo_import.py`：

```sql
CREATE TABLE work_citations (
    work_id TEXT PRIMARY KEY REFERENCES works (work_id) ON DELETE CASCADE,
    citekey TEXT NOT NULL UNIQUE CHECK (trim(citekey) <> ''),
    bibtex TEXT NOT NULL CHECK (trim(bibtex) <> '')
);
```

- 每个 Work 至多一条 citation 关联；`citekey` 全局唯一；`bibtex` 保存库中原始条目文本（lossless）。
- 前缀 `0020` 与 main 已有的 `0001`、`0010` 以及待合入 T12 的 `0011` 不冲突。
- `work_aliases`、`works.repo_paper_id` 沿用 T06 的唯一性约束。
- `search-papers` 从 T07 起**额外**匹配 `work_citations.citekey`（大小写折叠子串）；
  匹配字段因此是 title、work_id、aliases、repo_paper_id 与 citekey。返回的 Work JSON 仍是 T06 五字段。

## 4. 事务、幂等与冲突

`import_repository(connection, records)` 在一个 `BEGIN IMMEDIATE` 事务中按 `papers.md` 顺序处理
全部记录并分类：

- **registered（新）**：`work_id` 尚不存在，且所有 alias 未被其他 Work 占用、`repo_paper_id` 未被其他
  Work 占用、`citekey` 未被其他 Work 占用。插入 Work、其全部 aliases（canonical 一条）和
  work_citations 行。
- **unchanged**：同 `work_id` 的既有 Work 的 title、year、repo_paper_id 完全一致，alias 集合完全一致，
  citekey 与原始 BibTeX 文本也完全一致。不做任何写入。
- **conflict**：同 `work_id` 的既有 Work 任一字段/别名集合/citation 不同；或 alias、repo_paper_id、
  citekey 已属于其他 Work；或既有 Work 缺少 citation 关联。**冲突一律拒绝，不默认合并、不覆盖、
  不补 alias。**

任何一条记录冲突 → 整批 `rollback`（不留半个 Work），错误退出码 1。
此时 envelope 的 `errors` 为每个冲突原因一条 `{"code": "import_conflict", "message": "..."}`，
并在 `data` 中保留分类计数以便调用者看到 registered/unchanged/conflicts（`applied: false`）：

```json
{
  "schema_version": "1.0",
  "data": {
    "registered": 29,
    "unchanged": 0,
    "conflicts": 1,
    "applied": false,
    "total_works": 1,
    "total_citekeys": 0
  },
  "warnings": [],
  "errors": [{"code": "import_conflict", "message": "MA-002: alias ... already belongs to work ..."}]
}
```

冲突时的分类计数是“本批若成功会怎样”的分类结果（`registered` 为将被登记的记录数、`unchanged` 为
完全一致的记录数）；`applied: false` 表示**没有**任何写入，`total_*` 是回滚后数据库的计数。
其他失败（validate/invalid/unreadable/database）按既有约定 `data: null`。

成功 `data`：

```json
{
  "registered": 30,
  "unchanged": 0,
  "conflicts": 0,
  "applied": true,
  "total_works": 30,
  "total_citekeys": 30
}
```

重复导入同一仓库 → `registered: 0, unchanged: 30, conflicts: 0, applied: true`，不新增行。
因冲突整体回滚同样不清空既有 DB；数据库失败（含事务中途 SQLite 错误）也整体 rollback 并报
`database_error`。

## 5. 错误码

| code | 含义 |
|---|---|
| `repo_unreadable` | `--repo` 不存在/不是目录、校验器或必需文件缺失、文件不可读。 |
| `repo_validation_failed` | 仓库自己的 `workflow.py validate` 非零退出，或无法运行。 |
| `invalid_repo` | 导入器额外校验失败：表格列数/ID/年份、笔记 ID 与 Paper 元数据、citekey 映射双射、BibTeX 语法/键、跨论文 alias 冲突等。 |
| `import_conflict` | 与本地 DB 的 Work/alias/repo_paper_id/citekey/BibTeX 冲突；整批回滚。 |
| `database_error` | SQLite 错误（含事务中途错误）；整批回滚。 |
| `usage_error` | argparse 参数错误（缺 `--repo` 等）。 |
| `database_not_configured` / `database_in_git_repo` / `migration_error` | 沿用 T06 的 `use_database`。 |

## 6. 测试与纵向演示

```bash
python -m pip install -e .
python -m unittest discover -s tests -p "test_arle_repo_import.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
```

`tests/test_arle_repo_import.py` 全部离线，SQLite 只在临时目录：真实仓库只读（哈希前后一致），
变更仓库的用例先复制到临时目录；不访问网络。覆盖：30 Work/30 citekey/41 alias、4 DEEP_READ 与
26 TO_READ 的原文件哈希不变、重复导入 0 新增、按 repo ID/title/citekey 查询、alias 冲突/标题冲突/
repo_paper_id 冲突/citekey 冲突拒绝且整批回滚、事务中途 SQLite 错误回滚、校验失败的坏映射与
`invalid_repo` 坏年份记录在开库前失败、缺 repo/缺参数错误、migration ledger 追加 0020。

纵向演示（DB 必须在仓库外；`--repo` 为只读仓库 checkout）：

```bash
tmp="$(mktemp -d)"
python -m arle --db "$tmp/arle.sqlite" import-repo --repo .
python -m arle --db "$tmp/arle.sqlite" search-papers --query MA-001
python -m arle --db "$tmp/arle.sqlite" search-papers --query "Why Do Multi-Agent LLM Systems Fail?"
python -m arle --db "$tmp/arle.sqlite" search-papers --query cemri2025mast
python -m arle --db "$tmp/arle.sqlite" import-repo --repo .   # registered: 0, unchanged: 30
```

## 7. 已知边界

- 只支持当前仓库的 8 列 `papers.md` 表格与 UTF-8 文本；不解析正文、不导入状态/Evidence/笔记内容。
- 导入是严格幂等 insert-or-verify：已存在但数据不完全相同的 Work 会报冲突，不自动更新；
  如需变更可另建/清理本地 DB 后重导（Git 文件从不被回写）。
- T07 不导出 BibTeX/CSL-JSON；`work_citations.bibtex` 只保存原始条目供后续渲染。T17 的只读导出契约见 [render-citations 契约](arle-render-citations.md)。
- 需要仓库携带自己的 `workflow.py` 校验器；不在本票复制一套完整仓库校验规则。
- 变更只在临时目录测试；未在 CI 之外验证其它宿主系统/并发多写者压力。
