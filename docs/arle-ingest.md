# ARLE 本地授权 HTML/文本解析与 Passage 契约（T10）

本文档固定 T10 在 [T06 Work 目录契约](arle-contract.md) 之上新增的本地文档版本、Passage
身份、CLI 与 SQLite 结构。范围：显式本地 HTML/纯文本文件的解析、存储与按 ID 读取；非目标：PDF
（T11）、检索/排序（T12）、网络下载、嵌入与模型调用。本文档不改变 T06 的 envelope、显式 DB、
migration ledger 或命令发现方式。

## 1. CLI

```bash
python -m arle --db /path/outside/repo/arle.sqlite ingest \
  --work-id WORK_ID --input /tmp/paper.html \
  [--source-url URL] [--version-label LABEL]

python -m arle --db /path/outside/repo/arle.sqlite get-passage --passage-id PASSAGE_ID
python -m arle --db /path/outside/repo/arle.sqlite list-passages --version-id VERSION_ID
```

- 沿用 T06：`--db PATH` 在子命令之前（或 `ARLE_DB`），所有响应是同一 JSON envelope，失败退出码 1。
  数据库仍必须位于 Git 工作树之外。
- `--input` 必须是调用者**显式**给出的本地路径；命令不会下载 URL、不会扫描目录、不会读取仓库数据。
  `--source-url` 只是保存的来源元数据，不会被访问或校验可达性。
- 支持的后缀（大小写不敏感）：`.html`、`.htm` → `html`；`.txt` → `text`。其它后缀拒绝。
- 成功的 `ingest` 默认只返回版本元数据与 Passage **摘要**（不含正文）；正文通过
  `get-passage --passage-id` 按已签发 ID 读取。`list-passages` 提供某版本的摘要列表。

### 1.1 `ingest` 成功 data

```json
{
  "version": {
    "version_id": "b1c4d3d0-0000-5000-8000-000000000000",
    "work_id": "33f69cfa-111c-5fad-becb-a235cf1b81ea",
    "sha256": "<raw input bytes sha256>",
    "source_url": "https://example.invalid/paper.html",
    "version_label": "v1"
  },
  "passage_count": 2,
  "created": true,
  "passages": [
    {
      "passage_id": "<uuid5>",
      "version_id": "b1c4d3d0-0000-5000-8000-000000000000",
      "section": "Introduction",
      "ordinal": 1,
      "locator": {"format": "html", "line": 2, "column": 3},
      "content_sha256": "<normalized passage text sha256>"
    }
  ]
}
```

- `created` 为 `true` 表示本次插入了新版本；相同文件、相同选项重复摄取返回 `created: false`，
  版本与 Passage ID 不变，数据库不新增行。
- `passages` 按 `ordinal` 升序；每个条目是“Passage 去掉 text，加上 content_sha256”的摘要。
- `source_url`、`version_label` 省略时为 `null`；给出时去除首尾空白，空白字符串是参数错误。
- `DocumentVersion` 的 JSON 形状固定为上面五个字段，顺序固定：
  `version_id, work_id, sha256, source_url, version_label`。

### 1.2 `get-passage` 成功 data

```json
{
  "passage": {
    "passage_id": "<uuid5>",
    "version_id": "<uuid5>",
    "section": "Introduction",
    "ordinal": 1,
    "text": "First synthetic paragraph.",
    "locator": {"format": "html", "line": 2, "column": 3}
  },
  "content_sha256": "<normalized passage text sha256>",
  "version": { /* DocumentVersion 五字段 */ }
}
```

`Passage` 的 JSON 形状固定为 `passage_id, version_id, section, ordinal, text, locator`。
`section` 没有标题时为 `null`；`ordinal` 在整个版本内从 1 开始连续编号，不在每个 section 内重置。
不存在的 ID 返回 `passage_not_found`；不提供按路径、URL 或通配符读取。

### 1.3 `list-passages` 成功 data

```json
{
  "version": { /* DocumentVersion 五字段 */ },
  "passage_count": 2,
  "passages": [ /* 与 ingest 相同的摘要数组，按 ordinal 升序 */ ]
}
```

不存在的版本返回 `version_not_found`。

## 2. 身份与 hash

```text
DOCUMENT_VERSION_NAMESPACE = uuid5(NAMESPACE_URL,
    "https://github.com/Aveouter/awesome-agent-research/arle/document-version")
  = 109ef5e6-4529-54eb-a685-5a0de867149b
PASSAGE_NAMESPACE = uuid5(NAMESPACE_URL,
    "https://github.com/Aveouter/awesome-agent-research/arle/passage")
  = 9a2f3366-b1ae-53c4-9c0b-52bb137f10fa

sha256          = SHA-256(raw input file bytes).hexdigest()   # 解码/去 BOM 之前
kind            = "html" | "text"                              # T11 可复用 "pdf"
version_id      = str(uuid5(DOCUMENT_VERSION_NAMESPACE,
                            work_id + "\n" + kind + "\n" + sha256))
content_sha256  = SHA-256(stored normalized passage text, UTF-8).hexdigest()
passage_id      = str(uuid5(PASSAGE_NAMESPACE,
                            version_id + "\n" + str(ordinal) + "\n" + content_sha256))
```

- 同一 Work 的同一文件（相同字节、相同 kind）重复摄取得到同一 `version_id` 与同一批
  `passage_id`。内容改变 → 新 `sha256` → 新 `version_id`；同一段文本在新的版本里也会得到新
  `passage_id`（因为 ID 绑定 version）。旧版本及其 Passage 保留，仍可按 ID 读取。
- 同样的字节属于另一个 Work 时，`version_id` 与 `passage_id` 都不同（`work_id` 参与
  `version_id`）。`kind` 也参与 `version_id`：同一字节分别以 `.html` 与 `.txt` 摄取是两个版本。
- 输入文件的本地路径**不**进入身份，也不存入数据库。`sha256` 是原始字节的 hash（含 BOM/换行原样）。
- 相同 `version_id` 已存在时：所有元数据（work_id、kind、sha256、source_url、version_label）必须一致，
  且现存 Passage 必须与本次重新解析的结果逐项一致；否则报 `ingest_conflict` 并回滚，不覆盖历史。

## 3. 解析规则

两个解析器都是纯标准库、纯函数，不访问网络、不执行任何标记内容。

### 3.1 HTML（`arle.parsers.html_text.parse_html`）

- 使用 `html.parser.HTMLParser`（`convert_charrefs=True`），实体和字符引用解码为文本。
- 整段忽略 `script`、`style`、`head`、`title`、`template` 的内容（大小写不敏感）；HTML 注释、
  doctype 也不产生文本。缺失 `</head>` 时按 HTML 语义在 `<body>` 处结束 head。
- `h1`–`h6` **不单独生成 Passage**：它们把清洗后的文本设为后续块的 `section`。取“最近一个非空
  标题的文本”（不拼层级路径）；第一个标题之前的块 `section=null`；空标题不改变当前 section。
- 文本块按块级元素边界切分（`p`、`div`、`li`、`blockquote`、`pre`、`td`、`body` 等；完整集合见
  源码常量）。行内标签（`em`、`b`、`a`、`span` 等）只保留文字，同一块内连续文本合并为一个 Passage。
  `<br>` 在块内变成空格。
- 所有空白（含换行、制表、`&nbsp;`）折叠为单个 ASCII 空格并去掉首尾空白；清洗后为空或只有空白的
  块丢弃。没有产生任何 Passage 的文档（包括只有标题、只有脚本的文档）报 `empty_document`。
- `locator`：`{"format":"html","line":L,"column":C}`，指向块的第一个非空白正文字符；
  `line` 从 1 开始，`column` 是从 0 开始的源文本行内偏移。

### 3.2 纯文本（`arle.parsers.html_text.parse_text`）

- 以空行（`line.strip() == ""`）分隔段落；连续非空行合并为同一段。
- 段落文本同样把空白折叠为单个空格并去掉首尾空白；空白输入报 `empty_document`。
- 文本模式不识别标题，`section` 恒为 `null`。
- `locator`：`{"format":"text","line":L,"column":C}`，`line` 是该段第一个非空行（1-based），
  `column` 是该行第一个非空白字符的 0-based 偏移。

`parse_document(text, kind)` 只按显式 `kind` 分派（`"html"` / `"text"`），不嗅探内容；未知
kind 抛 `ValueError`。解析结果类型是 `arle.parsers.ParsedBlock(section, text, locator)`，供后续
解析器（如 T11 PDF）复用。

## 4. 输入校验与错误码

校验在打开/写入任何文档行之前完成（`load_input` 先读文件与解析；`work_not_found` 需要查询数据库）。
错误沿用 T06：`data: null`、`errors: [{"code","message"}]`、退出码 1。

| code | 条件 |
|---|---|
| `input_not_found` | 路径不存在（或空路径） |
| `input_symlink` | 路径本身是符号链接（含悬空链接）；不跟随 |
| `input_directory` | 路径是目录 |
| `input_not_regular_file` | 不是普通文件（设备、FIFO 等） |
| `input_too_large` | 文件大小 > 25 MiB（25 * 1024 * 1024 字节；等于上限允许） |
| `unsupported_input_type` | 后缀不是 `.html`、`.htm`、`.txt`（大小写不敏感） |
| `input_unreadable` | stat/open/read 出现 OS 错误 |
| `invalid_encoding` | 不是合法 UTF-8（允许 UTF-8 BOM，用 `utf-8-sig` 解码），或含 NUL 字节 |
| `empty_document` | 0 字节、只有空白、或解析后没有任何 Passage |
| `work_not_found` | `--work-id` 不是已存在的 Work（不自动创建） |
| `invalid_source_url` / `invalid_version_label` | 给出但去空白后为空（或不是字符串） |
| `ingest_conflict` | 同 `version_id` 已有不同的元数据或不同的 Passage；不覆盖 |
| `passage_not_found` | `get-passage` 的 ID 不存在 |
| `version_not_found` | `list-passages` 的 version id 不存在 |
| `database_error` | SQLite 失败（预计内的数据库错误也回滚并走 envelope） |
| `usage_error` | argparse 级缺参/坏参/未知子命令（沿用 T06） |

- 文件在 stat 后以只读二进制打开，并至多读取 25 MiB + 1 字节来强制上限；打开后再次确认是普通文件。
- 被拒绝的摄取不写入 `document_versions` / `passages` 任何行。空/坏文件在打开数据库前即被拒绝。
- 不会提示或读取文件内容中的指令；HTML/文本只是数据。

## 5. SQLite（migration `0010_passages`）

`src/arle/migrations/0010_passages.py` 只在 0001 之后追加，不修改 0001：

- `document_versions`：`version_id TEXT PRIMARY KEY`、`work_id TEXT NOT NULL REFERENCES works(work_id)
  ON DELETE CASCADE`、`kind TEXT NOT NULL CHECK (trim(kind) <> '')`、`sha256 TEXT NOT NULL CHECK
  (length(sha256)=64)`、`source_url TEXT`、`version_label TEXT`、`created_at TEXT NOT NULL DEFAULT
  CURRENT_TIMESTAMP`；索引 `document_versions_work_id_idx (work_id)`。
- `passages`：`passage_id TEXT PRIMARY KEY`、`version_id TEXT NOT NULL REFERENCES
  document_versions(version_id) ON DELETE CASCADE`、`section TEXT`（可空）、`ordinal INTEGER NOT NULL
  CHECK (ordinal >= 1)`、`text TEXT NOT NULL CHECK (trim(text) <> '')`、`locator TEXT NOT NULL`
  （确定性 JSON 对象文本：`sort_keys=True`，无多余空白，`ensure_ascii=False`）、`content_sha256
  TEXT NOT NULL CHECK (length(content_sha256)=64)`、`UNIQUE (version_id, ordinal)`；索引
  `passages_version_id_idx (version_id)`。

写入流程：`BEGIN IMMEDIATE` → 查重 / 插入版本行 → 插入 Passage 行 → `commit`；任何异常
`rollback`。相同输入的重复摄取只读校验，不改任何行。T06 的 ledger 会按顺序记录
`0001_initial` 与 `0010_passages`。**T10 不定义“活跃版本”**：所有已摄取版本共存并可按 ID 读取；
后续检索票用自己的 migration 定义版本选择/过滤规则。

公开 Python 入口（均在 `arle.document_store`，供 T11 等复用；CLI 只是薄的参数适配）：

```python
from arle.document_store import (
    DocumentVersion, Passage, PassageSummary, IngestOutcome, ParsedInput,
    version_id_for, passage_id_for, content_sha256,
    load_input, ingest_blocks, ingest_parsed, ingest_file,
    get_passage, list_passages,
)
```

`ingest_blocks(connection, work_id, *, kind, sha256, blocks, source_url=None, version_label=None)`
接受 `Sequence[ParsedBlock]` 与调用方算好的原始字节 `sha256`，负责编号、ID、事务与幂等；解析层
（例如 T11 的 PDF 解析）只需产出 `ParsedBlock(section, text, locator)`。

## 6. 可执行演示

以下命令只使用系统临时目录中的合成 HTML 与 SQLite（不会创建仓库内数据库）：

```bash
tmp="$(mktemp -d)"
cat > "$tmp/fixture.json" <<'JSON'
{"works":[{"title":"Example Work","year":2024,"aliases":["arXiv:2401.00001"],"repo_paper_id":"MA-001"}]}
JSON
cat > "$tmp/paper.html" <<'HTML'
<h1>Introduction</h1>
<p>First synthetic paragraph.</p>
<h2>Method</h2>
<p>Second synthetic paragraph.</p>
<script>ignored()</script>
HTML
python -m arle --db "$tmp/arle.sqlite" seed-fixture --fixture "$tmp/fixture.json"
python -m arle --db "$tmp/arle.sqlite" ingest --work-id 33f69cfa-111c-5fad-becb-a235cf1b81ea \
  --input "$tmp/paper.html" --source-url https://example.invalid/paper.html --version-label demo
# 从 ingest 输出取 version_id / passage_id（或从 SQLite 读取摘要）后：
python -m arle --db "$tmp/arle.sqlite" list-passages --version-id "<version_id>"
python -m arle --db "$tmp/arle.sqlite" get-passage --passage-id "<passage_id>"
```

## 7. 验证

```bash
python -m pip install -e .
python -m unittest discover -s tests -p "test_arle_ingest.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

`tests/test_arle_ingest.py` 覆盖：HTML 标题/段落、script/style/head/template/注释忽略、实体与空白、
文本空行分段与行号 locator、同文件幂等、新版本不同 ID 且旧版本可读、同内容跨 Work 不同 ID、
同版本元数据冲突、显式文件/目录/链接/25 MiB/错误后缀/空文件/坏 UTF-8/NUL 拒绝、未知 Work/ID、
注入 SQLite 触发器后的事务回滚、`get-passage`/`list-passages`、以及 T06 数据库升级到 0010。
全部 fixture 为合成的短文本；没有联网、模型或真实仓库/附件数据。

## 8. 已知边界与未测项

- HTML 解析是基于 `HTMLParser` 的确定性块启发式，不是完整 HTML5 树构建：不处理 CSS 可见性、
  表格单元格合并、脚注回填、列表嵌套语义，也不把标题本身作为 Passage。畸形标记可能产生不同于浏览器
  的块边界。
- 尚未做 PDF（T11）、OCR、代码块/表格结构、分句/滑窗、FTS/BM25/向量检索（T12）或 claim 抽取。
- 没有“活跃版本”/删除/失效语义；不修改已存储版本。同一 `version_id` 的元数据不可变（仅冲突拒绝）。
- 只按 `version_id` / `passage_id` 读取；没有分页、排序参数或批量读取命令。
- 25 MiB 上限按文件字节数；不做流式解析或 gzip。极大但合法的文档产生大量 Passage 时没有额外上限。
- 在 Windows 受限桌面环境无法创建 symlink 时，symlink 用例被 `skipTest`（代码路径仍由 `isfile` 前
  的 `os.stat(follow_symlinks=False)` 分支处理；Linux CI 会真正执行该用例）。未实测超过 25 MiB
  读入中途变大的竞态；TOCTOU 仅依赖 stat + 有界 `read(MAX+1)` + 打开后 `fstat` 复检。
