# ARLE 本地 Work 目录契约（T06）

本文档固定 T06 交付的 ARLE CLI、JSON envelope、本地 SQLite 目录、Work 身份与迁移规则。它是 T07–T30 的共享扩展基线：后续票应复用这些入口，而不是另起 envelope、数据库或命令注册方式。

范围：可安装的 `arle` 包、本地 Work 目录的 `seed-fixture` 与 `search-papers` 命令。非目标：仓库论文导入（T07）、外部发现、全文/段落检索、向量、模型调用和网络访问。

## 1. 安装与入口

```bash
python -m pip install -e .
python -m arle --help
arle --help              # console_scripts 入口，等价于 python -m arle
python -m unittest discover -s tests -p "test_arle_catalog.py" -v
```

- `requires-python = ">=3.11"`，运行时 `dependencies = []`：只用 Python 标准库（`sqlite3`、`argparse`、`dataclasses` 等）。
- 构建使用仓库内 `src/arle/build_backend.py` 的最小标准库 PEP 517/PEP 660 后端；`[build-system].requires = []`。因此 `pip install -e .` 不需要下载 setuptools 等构建依赖，也不需要联网。
- 安装暴露 console script `arle = arle.cli:main`。
- 测试直接运行即可：测试文件把仓库的 `src/` 加入 `sys.path`，因此未先安装时也能导入 `arle`。实际安装验证使用上面的 pip 命令。

## 2. 数据库选择与边界

需要数据库的命令必须显式给出路径：全局选项 `--db PATH`（放在子命令之前）或环境变量 `ARLE_DB`。`--db` 优先于 `ARLE_DB`；两者都没有时返回非零 envelope，错误码 `database_not_configured`。没有隐式默认路径。

- 路径会解析为绝对路径；若路径的任一祖先是 Git 工作树（祖先目录存在 `.git` 目录或文件，覆盖 worktree），在创建目录和数据库之前就拒绝，错误码 `database_in_git_repo`。SQLite 数据库、缓存和索引不得提交到本仓库。
- 数据库父目录不存在时由 `open_database` 创建。
- 每次连接都会执行待应用的 migration；连接设置 `PRAGMA foreign_keys = ON`。
- 测试只使用系统临时目录下的唯一临时目录和临时 SQLite。T06 不读写仓库内或 `D:\paper` 的真实数据。

## 3. JSON 响应 envelope

除人类可读的 `--help` 外，每个命令向 stdout 写恰好一个 JSON 对象：

```json
{"schema_version":"1.0","data":null,"warnings":[],"errors":[]}
```

- 四个顶层字段始终存在：`schema_version`、`data`、`warnings`、`errors`；`schema_version` 固定为字符串 `"1.0"`。
- `warnings` 与 `errors` 的元素都是 `{"code": "<stable machine code>", "message": "<human text>"}`。
- 成功：`errors` 为空，退出码 0。失败：`errors` 非空且退出码 1；T06 的失败响应 `data` 为 `null`。
- `usage_error`：argparse 级的坏参数、缺参数、未知子命令或无子命令；`internal_error`：未预期异常。二者同样以 envelope 输出，退出码非零。
- 成功和错误都只写 stdout 的 JSON；不要依赖 stderr 文本。
- stdout envelope 按 UTF-8 字节写出，不依赖 `sys.stdout` 的 locale 文本编码（如 Windows 重定向时的 cp1252，或 `PYTHONIOENCODING=cp1252`）。标题或错误消息含非 ASCII 字符时输出仍是合法的 UTF-8 JSON，且 stdout 只有一个 JSON 对象。
- 其他 T06 错误码：`database_not_configured`、`database_in_git_repo`、`database_error`、`migration_error`、`invalid_query`、`invalid_limit`、`fixture_unreadable`、`invalid_fixture`、`seed_conflict`、`command_registration_error`。

`arle.envelope` 提供 `CommandResult`、`success(data, warnings=None)`、`failure(code, message)`、`as_envelope(result)` 和 `render(result)`。命令 handler 返回 `CommandResult`，绝不要自行 `print` JSON。

## 4. Work 与稳定身份

Work 的 JSON 形状固定为以下五个字段（顺序也固定）：

```json
{
  "work_id": "33f69cfa-111c-5fad-becb-a235cf1b81ea",
  "title": "Zeta Agent Survey",
  "year": 2024,
  "aliases": ["arxiv:2401.00001", "doi:10.1000/zeta"],
  "repo_paper_id": "MA-001"
}
```

| 字段 | 类型 | 约定 |
|---|---|---|
| `work_id` | string | uuid5，固定小写带连字符格式 |
| `title` | string | 去除首尾空白后的标题 |
| `year` | integer 1000–2999 或 null | 缺失写 null |
| `aliases` | 非空 string 数组 | 规范 alias；canonical alias 第一项，其余按字符串升序 |
| `repo_paper_id` | string 或 null | 非空时全局唯一 |

身份规则：

```text
WORK_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL,
    "https://github.com/Aveouter/awesome-agent-research/arle/work")
# = a6197933-0cfa-5bea-aaba-02aefc5296a4
work_id = str(uuid.uuid5(WORK_ID_NAMESPACE, canonical_alias(aliases[0])))
```

- `canonical_alias(value)`：去首尾空白、把连续空白折叠为一个 ASCII 空格、Unicode `casefold()`。接受 `arXiv:2401.00001` 并存储为 `arxiv:2401.00001`。
- `work_id` 只由**第一个** canonical alias 决定。之后为同一 Work 增加更多 alias 不改 `work_id`，第一项仍是 canonical alias。
- alias 在全部 Work 之间唯一；`repo_paper_id` 非 null 时在全部 Work 之间唯一。
- 标题相似或相同不是合并依据：身份只来自 alias。

## 5. SQLite schema、ledger 与 migration

### 5.1 表

`works`：

- `work_id TEXT PRIMARY KEY`
- `title TEXT NOT NULL CHECK (trim(title) <> '')`
- `year INTEGER CHECK (year IS NULL OR (year BETWEEN 1000 AND 2999))`
- `repo_paper_id TEXT`；部分唯一索引 `works_repo_paper_id_unique (repo_paper_id) WHERE repo_paper_id IS NOT NULL`

`work_aliases`（alias 表）：

- `alias TEXT PRIMARY KEY`（保存 canonical 形式，`CHECK (trim(alias) <> '')`）
- `work_id TEXT NOT NULL REFERENCES works(work_id) ON DELETE CASCADE`
- `is_canonical INTEGER NOT NULL DEFAULT 0 CHECK (is_canonical IN (0,1))`
- 索引 `work_aliases_work_id_idx (work_id)`；部分唯一索引 `work_aliases_one_canonical_idx (work_id) WHERE is_canonical = 1`，保证每个 Work 至多一个 canonical alias（写入路径总为新 Work 设置一个）。

`schema_migrations`（migration runner 创建的 ledger）：

- `version TEXT PRIMARY KEY`：四位前缀，例如 `0001`
- `name TEXT NOT NULL`：模块导出的 NAME，例如 `0001_initial`
- `checksum TEXT NOT NULL`：migration 模块 `SQL` 字符串 UTF-8 字节的 SHA-256 hex
- `applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP`

### 5.2 migration 规则

migration 是 `src/arle/migrations/` 下编号的 Python 模块，文件名 `NNNN_lower_snake.py`（四位数字前缀 + 小写 slug），按前缀数值升序应用。每个模块导出三个字符串常量：

```python
VERSION = "0001"
NAME = "0001_initial"
SQL = """CREATE TABLE example (id INTEGER);"""
```

- `VERSION` 必须等于文件名四位前缀；`NAME` 必须等于模块 stem（`0001_initial`）；`SQL` 必须是非空字符串。模块是声明式常量，不加载额外依赖。
- 前缀重复、命名非法、模块无法加载或缺少上述常量都抛 `MigrationError`（`code = migration_error`）。
- ledger 的 `checksum` 是 `SQL` 字符串 UTF-8 字节的 SHA-256 hex；`name` 是模块的 `NAME`，`version` 是 `VERSION`。
- 每个待应用 migration 在单个 `BEGIN IMMEDIATE` 事务中执行其全部语句并插入 ledger 行；任何 SQL 错误回滚该 migration 的全部语句与 ledger 行，之前的 migration 保持已应用。
- 等待 `BEGIN IMMEDIATE` 写锁后会重新读取并校验 ledger；另一个进程已在等待期间应用该 migration 时直接跳过，不会重放 DDL。
- 已应用 migration 的 SQL checksum 与 ledger 不一致时拒绝继续；ledger 中存在磁盘上没有的 version、或已应用 version 不构成按数值排序的连续前缀（ledger gap）时也拒绝（fail closed）。已应用的 migration 文件不可修改，只能追加新的前缀。
- SQL 不得包含自己的 `BEGIN`/`COMMIT`。语句以 SQLite 可识别的分号结束（`sqlite3.complete_statement` 判断）。
- 当前唯一的 migration 是 `migrations/0001_initial.py`。新增表/索引时由后续票追加 `0002_...py` 等，不修改 0001。
- 使用 `.py` 模块而不是 `.sql` 文件，不需要放宽仓库的文本文件 allowlist，也不需要修改 `scripts/check_git_boundary.py`。

`arle.migrations` 包暴露 `Migration`、`MigrationError`、`discover_migrations(directory=None)`、`apply_migrations(connection, directory=None)`（返回本次新应用的 version 列表）。

## 6. 命令

### 6.1 search-papers

```bash
python -m arle --db /path/outside/repo/arle.sqlite search-papers --query "agent" --limit 20
```

- `--query` 必填。去首尾空白后不能为空，否则 `invalid_query`。匹配为 Unicode `casefold()` 后的子串包含，匹配字段：`title`、`work_id`、每个 alias、非 null 的 `repo_paper_id`。T07 起还匹配 `work_citations.citekey`（见 [T07 导入契约](arle-import-repo.md)）；返回的 Work 仍是上述五字段。不做分词、词干化、模糊匹配或相关性打分。
- `--limit` 为整数，默认 20，合法范围 1–1000；越界 `invalid_limit`，非整数 `usage_error`。
- 结果按 `(title.casefold(), work_id)` 升序；同输入与同数据库内容必须得到逐字节相同的 JSON。`total` 是截断前的命中总数，`works` 是最多 `limit` 个 Work。
- `data` 形状：

```json
{
  "query": "agent",
  "limit": 20,
  "total": 2,
  "works": [ /* Work 对象，按上述顺序 */ ]
}
```

空库（或尚无 migration 的新路径）合法返回空的 `works: []` 与 `total: 0`。搜索本身不修改 Work 数据。

### 6.2 seed-fixture

```bash
python -m arle --db /path/outside/repo/arle.sqlite seed-fixture --fixture /path/to/synthetic-fixture.json
```

只接受本地路径的**合成 JSON**，不下载 URL，也不读取真实仓库笔记。文件必须是 UTF-8（允许 BOM）的 JSON 对象：

```json
{
  "schema_version": "1.0",
  "works": [
    {
      "title": "Zeta Agent Survey",
      "year": 2024,
      "aliases": ["arXiv:2401.00001", "doi:10.1000/zeta"],
      "repo_paper_id": "MA-001"
    }
  ]
}
```

- 顶层允许的字段只有 `schema_version`（可省略；存在时必须为 `"1.0"`）和必填的 `works` 数组。Work 对象允许的字段只有 `title`、`aliases`、`year`、`repo_paper_id`；出现未知字段即失败。
- `title`：必填、非空 string（去首尾空白）。`aliases`：必填的非空 string 数组，每项 canonical 化后非空，同一 Work 内 canonical 化后不得重复。`year`：可省或 null，或 1000–2999 的 integer（bool 拒绝）。`repo_paper_id`：可省或 null，或非空 string。任何类型/值错误返回 `invalid_fixture`。
- 文件不存在/无法读取返回 `fixture_unreadable`；JSON 语法错误返回 `invalid_fixture`。
- 每个 Work 的 `work_id` 由第一个 alias 推导。插入时：alias 已被其他 Work 所有 → `seed_conflict`；`repo_paper_id` 已被其他 Work 使用 → `seed_conflict`；同 `work_id` 的既有 Work 的 `title`、`year`、`repo_paper_id` 有任一不同 → `seed_conflict`（不覆盖）。
- 幂等：完全相同的 fixture 重复 seed 不新增任何行。给既有 Work 的 fixture 追加新 alias 会被插入，且不改变 `work_id`；fixture 不删除既有 alias。
- 整个 fixture 在一个 `BEGIN IMMEDIATE` 事务内处理；任何一个 Work 冲突或错误 → 全部回滚，数据库保持原样。
- 成功 `data` 形状：

```json
{
  "works_inserted": 3,
  "works_existing": 0,
  "aliases_inserted": 4,
  "aliases_existing": 0,
  "total_works": 3
}
```

`total_works` 是提交后数据库中的 Work 总数。重复 seed 的计数示例：`works_inserted: 0`、`works_existing: 3`、`aliases_inserted: 0`、`aliases_existing: 4`。

## 7. 后续票的扩展点（T07–T30）

```text
src/arle/
├── cli.py                 # 只负责发现命令、解析参数、输出 envelope；通常不改
├── envelope.py            # CommandResult / success / failure / render
├── errors.py              # ArleError(code, message)
├── db.py                  # resolve_database_path / open_database / use_database
├── migrations/            # 包：runner + 编号 Python migration 模块
│   ├── __init__.py        # discover_migrations / apply_migrations / MigrationError
│   └── 0001_initial.py    # 导出 VERSION / NAME / SQL
├── models.py              # Work
├── catalog.py             # WORK_ID_NAMESPACE / canonical_alias / work_id_for_alias / search_works
├── seed.py                # fixture validation + seed_fixture
├── commands/
│   ├── __init__.py        # iter_command_modules()
│   ├── search_papers.py
│   └── seed_fixture.py
└── build_backend.py       # 无第三方依赖的 PEP 517 / PEP 660 构建后端
```

### 新命令：新增一个模块，不改 cli.py

1. 在 `src/arle/commands/` 新建不以 `_` 开头的模块，例如 `get_paper.py`。
2. 提供 `register(subparsers)`：在其中调用 `parser = subparsers.add_parser("get-paper", ...)`、`parser.add_argument(...)`、`parser.set_defaults(handler=handle)`。
3. 提供 `handle(args) -> CommandResult`。用 `arle.envelope.success(data, warnings=...)` / `failure(...)`，或抛 `ArleError(code, message)` 表示预期失败。handler 不打印。
4. CLI 通过 `arle.commands.iter_command_modules()` 发现并按模块名排序加载命令，`arle.cli.build_parser(command_package=...)` 可注入测试包。新增命令不需要也不应该修改集中的 `cli.py` 或命令注册表。

handler 的数据库入口：

```python
from arle.db import use_database

def handle(args):
    with use_database(args.db) as connection:
        ...
    return success(data)
```

`args.db` 是全局 `--db` 的原始值（未给时为 None）；`use_database` 统一负责 `ARLE_DB`、Git 工作树拒绝、打开连接、执行 migration、启用外键并在退出时关闭。不要为子命令再定义 `--db`，也不要自行连接数据库。

### 新数据：只追加 migration

新的表、索引、约束用新的 `src/arle/migrations/NNNN_slug.py` 表达：导出 `VERSION`、`NAME`（模块 stem）和 `SQL` 字符串，引用已有表使用 `REFERENCES works(work_id)`。不要修改已应用 migration 的 `SQL`（checksum 校验会失败），不要绕过 ledger。公开新模型时放在 `arle.models`，底层查询放在对应领域模块；命令只做参数适配和 envelope。

### 不变约束

- 无第三方运行时依赖；新增网络/模型能力必须显式、可注入，并保持默认离线可测。
- 所有命令使用同一 envelope、显式本地 DB 与稳定错误码；不要在业务模块 `print` 或 `sys.exit`。
- 不在 Git 仓库内创建数据库或缓存；测试只使用临时目录。
- 不要 renumber 或改写 `0001_initial.py`；它代表已发布的 schema。

## 8. T06 验证与演示

```bash
python -m pip install -e .
python -m unittest discover -s tests -p "test_arle_catalog.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

独立纵切演示（fixture 与 DB 都放在仓库外的临时目录）：

```bash
tmp="$(mktemp -d)"
cat > "$tmp/fixture.json" <<'JSON'
{"works":[{"title":"Example Work","year":2024,"aliases":["arXiv:2401.00001"],"repo_paper_id":"MA-001"}]}
JSON
python -m arle --db "$tmp/arle.sqlite" seed-fixture --fixture "$tmp/fixture.json"
python -m arle --db "$tmp/arle.sqlite" search-papers --query "example"
python -m arle --db "$tmp/arle.sqlite" search-papers --query "MA-001"
```

`tests/test_arle_catalog.py` 是 T06 的可执行验收：空库搜索、title/ID 命中、确定性排序与 limit、重复 seed、重开持久、alias 不改变 work_id、冲突与坏输入原子失败、Git 工作树 DB 拒绝、migration 顺序/事务/checksum/gap、并发首次打开重读 ledger、cp1252 stdout 下的 UTF-8 envelope（成功与非 ASCII 错误路径）、命令发现和包元数据。全部离线，SQLite 仅位于临时目录。

## 9. 已知边界与未测项

> 本节记录 T06 交付时的边界；T07 已新增只读 `import-repo`（见 [T07 导入契约](arle-import-repo.md)）。

- 搜索是简单子串匹配，不是 BM25/FTS，也没有相关性分数、分页 offset 或跨 Work 去重。
- T06 时没有真实论文/引用库导入（T07 已补），没有外部发现（T08+），没有全文、段落、claim 或模型；这些均不在 T06。
- 只做了确定性的并发首次打开重读 ledger 回归测试；未做大规模并发写者压力测试。仍然依赖 SQLite 的 `BEGIN IMMEDIATE` 事务与唯一约束。
- 未实现数据库 schema 降级；旧程序打开新 ledger 会 fail closed。
- 已实机验证 Windows + Python 3.12；代码只用 Python 3.11+ 标准库语法，但未实机运行 Windows 以外系统。CI 的 `workflow validate` 与 `unittest discover` 会在 Linux 上执行同一套测试。
- 现有 GitHub workflow 没有单独的 `pip install -e .` 步骤；T06 本地验证过该安装。