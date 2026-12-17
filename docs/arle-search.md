# ARLE 段落级 BM25 检索与过滤契约（T12）

本文档固定 T12 在 [T06 Work 目录契约](arle-contract.md) 与 [T10 文档/Passage 契约](arle-ingest.md)
之上新增的段落检索命令、活跃版本概念和 SQLite FTS5 结构。范围：对已摄取 Passage 的本地 BM25 检索、
字段过滤和来源定位；非目标：embedding、重排、snippet/highlight、跨语言分词、文档下载与真实数据读取。
本票不改变 T06 的 envelope、显式 DB、migration ledger 或命令发现方式，也不改变 T10 的摄取与按 ID 读取接口。

## 1. CLI

```bash
python -m arle --db /path/outside/repo/arle.sqlite search-passages \
  --query "agent memory" [--k 5] [--work-id WORK_ID] [--section SECTION]
```

- 沿用 T06：`--db PATH` 在子命令之前（或 `ARLE_DB`）；stdout 恰好一个 `schema_version: "1.0"` envelope，
  失败退出码 1 且 `data: null`；数据库必须位于 Git 工作树之外。
- `--query` 必填。去首尾空白后不得为空，否则 `invalid_query`。查询被切成 Unicode 字母/数字连续段
  （`str.isalnum()`；与 FTS5 unicode61 的标点/空白分隔一致），大小写不敏感地去重后，每个词用双引号包成
  FTS5 字面词，再以 ` OR ` 连接。至少要有一个这样的词，否则 `invalid_query`。
  因而引号、`*`、`:`、`NEAR(`、`OR`/`AND`/`NOT` 等用户输入都只是普通词，不会成为 FTS5 语法，
  也不会拼进 SQL 文本；所有值都通过参数绑定。查询不做前缀、词干、模糊、短语或邻近匹配。
- `--k` 为整数，默认 5，合法范围 1–100；越界为 `invalid_k`，非整数为 `usage_error`（argparse 级）。
- `--work-id`、`--section` 可选，各自去掉首尾空白后按**精确值**过滤（section 区分大小写）；给定但为空白
  分别是 `invalid_work_id`、`invalid_section`。不存在的 Work 或 section 过滤返回成功空结果，不算错误。
- 检索只返回每个 Work **活跃版本**的 Passage；没有显式激活/固定版本的命令。

### 1.1 成功 `data`

```json
{
  "query": "retrieval",
  "k": 5,
  "work_id": null,
  "section": null,
  "total": 2,
  "results": [
    {
      "work_id": "55ef8f11-1e7f-5957-bd20-49e27f7679df",
      "version_id": "b1c4d3d0-0000-5000-8000-000000000000",
      "passage_id": "9a2f3366-0000-5000-8000-000000000000",
      "section": "Introduction",
      "ordinal": 1,
      "locator": {"format": "html", "line": 3, "column": 3},
      "score": 0.000123
    }
  ]
}
```

- `query` 是去首尾空白后的原始查询；`k`、`work_id`、`section` 是实际生效的值（未给时 `work_id`/`section` 为 null）。
- `total` 是长度为 k 的截断之前的活跃版本命中总数；`results` 最多 k 项，无结果时是 `[]`。
- `results` 顺序固定为 `score` 降序、`passage_id` 升序。重复同一输入与同一数据库内容得到逐字节相同的 JSON。
- 每条结果只含上面七个字段：来源 Work、文档版本、Passage ID、section、ordinal、原样 locator 和 BM25 分数。
  **不返回 Passage 正文、content_sha256、Work 标题或任何未命中段落的文本**；正文只能按已签发 passage_id
  用 T10 的 `get-passage` 读取。
- `locator` 原样来自 T10（HTML/text 的 line/column，或后续解析器写入的 JSON；T12 不假设都是 PDF 页码）。
- `score = -bm25(passage_fts)`，即 SQLite FTS5 默认 BM25（唯一被索引的列是 `text`，权重 1.0，
  k1=1.2、b=0.75）的相反数；**分数越高越相关**。同分（`bm25` 值完全相等）时按 `passage_id` 升序，
  因此分数与次级键都是稳定的。

### 1.2 错误

| code | 条件 |
|---|---|
| `invalid_query` | query 去空白后为空，或没有任何字母数字检索词 |
| `invalid_k` | k 不在 1–100 |
| `invalid_work_id` / `invalid_section` | 可选过滤值给了但去空白后为空 |
| `usage_error` | 缺 `--query`、k 非整数、未知选项/子命令（T06 argparse 行为） |
| `database_error` / `migration_error` / T06 DB 错误 | 复用 T06/T10 既有语义 |

## 2. 活跃版本（T12 自有的版本选择）

T10 只保存版本、不定义活跃版本。T12 在 migration `0011_passage_search` 增加 `active_versions`，
每个 Work 至多一行：

- `work_id TEXT PRIMARY KEY REFERENCES works(work_id) ON DELETE CASCADE`
- `version_id TEXT NOT NULL UNIQUE REFERENCES document_versions(version_id) ON DELETE CASCADE`
- `activated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP`

**活跃版本 = 该 Work 最近插入的 document_version**（`document_versions.rowid` 最大者）。
migration 应用时按此规则回填已有数据库（包括有多个历史版本的 T10 数据库）。
`document_versions_activate_insert` 触发器在每次插入新 `document_versions` 行后，把该 Work 的活跃版本
upsert 为新版本。因此：

- 摄取新内容 → 新 `version_id` → 新版本立即成为活跃版本；旧版本的行、Passage 和按 ID 读取全部保留，
  只是不会再被 `search-passages` 返回（`get-passage`/`list-passages` 行为不变）。
- 重复摄取完全相同的版本（`created: false`）不插入 `document_versions` 行，所以不改变活跃版本；
  在已有新版本后再次摄取旧版本，也不会把旧版本重新激活。
- 没有独立的“设为活跃”命令；T11 等后续摄取入口只要复用 `ingest_blocks` 就自动获得同样的行为。
- 若一个活跃版本行被级联删除，其 `active_versions` 行一并删除（该 Work 暂时没有活跃版本）；
  未提供额外的版本删除/回退命令。

## 3. SQLite FTS5（migration `0011_passage_search`）

**编号映射：** 票面写“migration 012”，但 main 上的 migration 前缀统一为四位数字，且已被
`0001_initial`、`0010_passages` 占用；按本次工单的明确约定使用下一个唯一空闲前缀
`0011_passage_search`（`VERSION="0011"`, `NAME="0011_passage_search"`）。`012` 不作为 ledger version。
既有 migration 一字未改，ledger 依次为 `0001_initial`、`0010_passages`、`0011_passage_search`。

- `passage_fts` 是 FTS5 external-content 表：
  `USING fts5(text, content='passages', content_rowid='rowid', tokenize='unicode61')`。
  唯一被索引/检索的列是 Passage 正文 `text`；不索引 section，也不复制正文。
- FTS 行的 `rowid` 就是 `passages.rowid`；查询以 `passages p ON p.rowid = passage_fts.rowid` 找回
  `passage_id`、`version_id`、`section`、`ordinal`、`locator`，再 JOIN `active_versions` 限定当前活跃版本
  （并与 `document_versions` 校验 work_id）。SQL 全部使用 `:match`、`:work_id`、`:section`、`:k` 绑定参数。
- migration 回填所有已有 `passages` 的 FTS 行；`passages_fts_after_insert`、`passages_fts_after_delete`、
  `passages_fts_after_update` 触发器用 FTS5 的 insert / `'delete'` 命令维持索引与正文同步。
  新版本摄取失败回滚时，`document_versions` 的活跃标记与 FTS 行一起回滚（同一 SQLite 事务）。
- **BM25 统计量按 FTS 表内全部已存 Passage 计算，包含非活跃历史版本**；只在 WHERE 的
  `active_versions` JOIN 处排除非活跃版本（`total` 也按此过滤）。这是 SQLite FTS5 默认 bm25()
  的表级统计语义；不额外建每 Work 独立索引。
- 需要 Python 自带 SQLite 编译进 FTS5（本例 Windows Python 3.12 / SQLite 3.49.1 与 CI 的 Python 3 可用）。
  缺少 FTS5 时 migration 报 `migration_error`，不会静默降级为 LIKE 检索。

公开 Python 入口（`arle.retrieval.bm25`，`arle.retrieval` 也重导出）：

```python
from arle.retrieval.bm25 import (
    DEFAULT_K, MAX_K, PassageHit, SearchOutcome, build_match_query,
    query_terms, search_passages,
)

outcome = search_passages(connection, "retrieval", k=5, work_id=None, section=None)
outcome.total            # 截断前命中总数
outcome.hits             # tuple[PassageHit, ...]，每项 .work_id/.version_id/.passage_id/.section/.ordinal/.locator/.score
outcome.to_dict()        # 与 CLI 成功 data 相同的 dict
```

`search_passages` 自行校验并规范化 query/k/过滤值，只做 SELECT（不写数据库）。

## 4. 可执行演示（只用合成短 fixture 与仓库外临时 SQLite）

```bash
tmp="$(mktemp -d)"
cat > "$tmp/fixture.json" <<'JSON'
{"works":[
  {"title":"Synthetic Alpha","year":2024,"aliases":["arxiv:2401.12001"]},
  {"title":"Synthetic Beta","year":2024,"aliases":["arxiv:2401.12002"]},
  {"title":"Synthetic Gamma","year":2024,"aliases":["arxiv:2401.12003"]}
]}
JSON
cat > "$tmp/alpha.html" <<'HTML'
<h1>Study</h1>
<p>retrieval retrieval retrieval retrieval.</p>
HTML
cat > "$tmp/beta.html" <<'HTML'
<h1>Study</h1>
<p>retrieval retrieval.</p>
HTML
cat > "$tmp/gamma.html" <<'HTML'
<h1>Study</h1>
<p>retrieval.</p>
HTML
python -m arle --db "$tmp/arle.sqlite" seed-fixture --fixture "$tmp/fixture.json"
# 以下 Work ID 由上面的首个 alias 经 T06 uuid5 规则预先算出。
python -m arle --db "$tmp/arle.sqlite" ingest \
  --work-id 55ef8f11-1e7f-5957-bd20-49e27f7679df --input "$tmp/alpha.html"
python -m arle --db "$tmp/arle.sqlite" ingest \
  --work-id 2e8c0859-9318-5de1-9ed0-57458bf2206f --input "$tmp/beta.html"
python -m arle --db "$tmp/arle.sqlite" ingest \
  --work-id f8fa3a74-7576-5978-9a04-b06497953b33 --input "$tmp/gamma.html"
# Alpha（词频 4）> Beta（词频 2）> Gamma（词频 1）；分数逐项下降。
python -m arle --db "$tmp/arle.sqlite" search-passages --query retrieval --k 3
# work/section filter（section 为 HTML 的 H1 文本 Study）。
python -m arle --db "$tmp/arle.sqlite" search-passages --query retrieval \
  --work-id 55ef8f11-1e7f-5957-bd20-49e27f7679df --section Study --k 1
```

独立验收测试（12 个用例，全部临时目录、离线）：

```bash
python -m unittest discover -s tests -p "test_arle_search.py" -v
```

`tests/test_arle_search.py` 覆盖：三篇合成论文 BM25 排序、高分为优、同分按 passage_id 且重复运行逐字节一致、
work/section 精确过滤与未知过滤空结果、k 边界与 1/2/100 截断、空/无检索词 query 与空过滤错误、
无结果、恶意 FTS/SQL 输入不改变 schema/数据、新版本替换活跃版本且旧版本仍可按 ID 读取、
旧版本幂等重摄取不重新激活、新版本摄取失败时活跃标记与 FTS 回滚、FTS5 unicode61 定义与 integrity-check、
ledger 顺序，以及只有 0001+0010 的 T10 数据库升级到 0011 时按 rowid 回填活跃版本与 FTS 索引。
原 T10 测试只把 migration ledger 的精确断言扩展为包含 `0011_passage_search`，保留 0001/0010 的原有保证。

## 5. 验证

```bash
python -m pip install -e .
python -m unittest discover -s tests -p "test_arle_search.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

没有新增第三方依赖，也不需要 optional extra。

## 6. 已知边界与未测项

- 没有 embedding、向量、rerank、snippet/highlight 或结果摘要；没有 offset/游标分页，只有 k。
- 没有查询语言：短语、`NEAR`、列过滤、前缀、布尔 NOT 等都被当作普通词或分隔符；不做词干化/同义词/模糊匹配。
  unicode61 把连续 CJK 字符视为一个 token（不做中文分词）。
- `query_terms` 用 Python `str.isalnum()` 近似 unicode61 的 token 词字符边界；组合变音符号等少见 Unicode
  边界未单独验证。
- BM25 使用 FTS5 默认参数且不调参；统计量包含所有已存版本（见第 3 节），未做按 Work 独立索引或按语料快照重算。
- 大规模语料延迟/索引体积/更新时间未测（属于后续性能票）；未做并发写与检索压力测试。
- 未在 Linux/macOS 实机运行；CI 在 Linux 上跑同一套 unittest。
