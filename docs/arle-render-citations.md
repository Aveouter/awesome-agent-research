# ARLE 稳定 citekey 与 BibTeX/CSL-JSON 引用导出契约（T17）

本文档固定 T17 在 [T06 Work 目录契约](arle-contract.md)、[T07 仓库导入契约](arle-import-repo.md) 与
[T10 文档版本契约](arle-ingest.md) 之上新增的只读命令 `arle render-citations`。它复用 T06 的
JSON envelope、显式 `--db` / `ARLE_DB`、Git 工作树拒绝、migration ledger 与命令自动发现；不新增
migration，不联网，也不改写 `references/library.bib` 或仓库笔记。

## 1. CLI

```bash
python -m arle --db /path/outside/repo/arle.sqlite render-citations \
  --work-id WORK_ID_OR_ALIAS [--work-id ...] --style bibtex|csl-json
python -m arle --db /path/outside/repo/arle.sqlite render-citations \
  --work-id c2208a41-5514-5546-b49e-4324efe8018b --style csl-json
```

- `--db PATH` 必须在子命令之前（或设置 `ARLE_DB`）；数据库必须位于 Git 工作树之外。
- `--work-id` 可重复，至少一次。每个值可以是 T06 `work_id`，也可以是已经存在的 canonical alias
  （按 T06 的 `canonical_alias` 去首尾空白、折叠空白并 casefold 后精确查找）。不接受 citekey 查找。
  同一 Work 的不同 alias（例如多个 `arXiv:...v1` / `...v2` alias）解析到同一个 `work_id` 后只输出
  一次。不同 Work 不会按标题、作者或版本号推断合并。
- `--style` 必填，只接受 `bibtex` 或 `csl-json`；其它值或缺参数是 T06 `usage_error`。
- 任一 `--work-id` 找不到 Work 时整次调用失败：退出码 1，`data: null`，`errors` 为
  `{"code": "work_not_found", "message": "Work not found: ..."}`；不会返回部分结果。
- 输出按 `(citekey, work_id)` Unicode 字符串升序稳定排序；同一输入重复调用逐字节一致。
- 业务读取只做 `SELECT`（`works`、`work_aliases`、`work_citations`、`document_versions`）；沿用
  `use_database` 打开时执行既有 migration 的 T06 行为，本票不写任何表或文件。

## 2. 成功 `data` 形状

`bibtex`：

```json
{
  "style": "bibtex",
  "total": 1,
  "citations": [
    {
      "work_id": "c2208a41-5514-5546-b49e-4324efe8018b",
      "citekey": "cemri2025mast",
      "origin": "registered",
      "source_links": [ /* 见第 5 节 */ ],
      "bibtex": "@article{cemri2025mast, ... }"
    }
  ],
  "bibtex": "@article{cemri2025mast, ... }"
}
```

`csl-json`：

```json
{
  "style": "csl-json",
  "total": 1,
  "citations": [
    {
      "work_id": "c2208a41-5514-5546-b49e-4324efe8018b",
      "citekey": "cemri2025mast",
      "origin": "registered",
      "source_links": [ /* 见第 5 节 */ ],
      "csl": { "id": "cemri2025mast", "type": "article-journal", "...": "..." }
    }
  ],
  "csl": [ { "id": "cemri2025mast", "type": "article-journal", "...": "..." } ]
}
```

- `origin` 为 `"registered"`（`work_citations` 有该 Work 的导入关联）或 `"external"`（只有 Work/alias）。
- `data.bibtex` 是各 citation 的 `bibtex` 用空行（`\n\n`）连接的文本，便于直接粘贴；每条已登记的
  `bibtex` 与 T07 `work_citations.bibtex` 逐字符相同，登记 citekey 不做大小写或格式归一。
- `data.csl` 是本次 citation 顺序的纯 CSL-JSON 条目数组；每个条目的 `id` 等于该 citation 的
  `citekey`，可整体作为 CSL-JSON 消费。`citations[].csl` 与 `data.csl` 中对应元素相同。

## 3. citekey 与外部 Work 的渲染

- **登记 Work**：原样使用 T07 写入的 `work_citations.citekey` 与 `work_citations.bibtex`；不重排
  BibTeX 字段、不更新 `library.bib`。
- **外部 Work**（没有 `work_citations` 行）：

  ```text
  citekey = "ext-" + sha256(work_id.encode("utf-8")).hexdigest()[:16]
  ```

  它只依赖 T06 稳定 `work_id`（而该 ID 由 canonical alias 经 uuid5 推导），不含标题、年份、作者，
  因此重复调用稳定。不同 Work 之间同一截断 hash 的碰撞未做额外处理（64 bit 截断在实际目录可忽略）。
- 外部 BibTeX 生成 `@misc{<citekey>, ...}`，字段只来自已存的 Work 字段和 alias：
  - `title`：`works.title` 折叠空白后逐字符转义（`\`→`\textbackslash{}`，`{`/`}`→`\{`/`\}`，
    `& % # _ $` 前加反斜杠，`~`/`^`→`\textasciitilde{}`/`\textasciicircum{}`），因此任意标题都
    能生成可被 `parse_bibtex` 解析的条目，不会闭合字段或注入新字段；
  - `year`：`works.year` 非 null 时写入；
  - `eprint` / `archivePrefix`：通过 arXiv 标识语法校验的字典序最小 `arxiv:` alias 后缀与 `arXiv`；
  - `doi`：通过 DOI 语法校验的字典序最小 `doi:` alias 后缀（`10.NNNN/...`，且不含空白、反斜杠或花括号）；
  - `url`：通过 `urlsplit` 校验的字典序最小 `http://` / `https://` alias（scheme + netloc，且不含空白、
    反斜杠或花括号）；没有时由有效的 `arxiv:` 生成 `https://arxiv.org/abs/<id>`（保留 alias 中的 `vN`），
    或由有效的 `doi:` 生成 `https://doi.org/<doi>`；
  - 非法 alias 派生值不进入 BibTeX、CSL 或 URL 回退；输出 `citation_metadata_invalid` warning；
  - 不写 schema 没有的 `author`、`journal`、`booktitle`、`publisher` 等字段，也不访问网络补全。

## 4. CSL-JSON 与缺失 metadata

登记 Work 的 CSL 由原始 BibTeX 的字段导出（不是重新获取元数据）：`article → article-journal`、
`inproceedings → paper-conference`、`incollection/inbook → chapter`、`book → book`、
`phdthesis/mastersthesis → thesis`、`techreport → report`、`misc → document`，其它类型回退
`document`。映射字段包括 `title`、`author` / `editor`（拆为 `family` / `given`，带外层花括号的机构名
用 `literal`）、`issued.date-parts`（来自四位 `year`）、`container-title`
（`journal` / `journaltitle` / `booktitle`）、`volume`、`issue`（`number`）、`page`（`--` 规范为 `-`）、
`publisher`、`DOI`、`URL`、`note`。CSL 文本会去掉大小写保护花括号并做有限的常见 LaTeX 重音清理；
原始 BibTeX 不受影响。外部 Work 的 CSL `type` 为 `document`，并只填 `title` / `issued` / `DOI` / `URL`。

渲染前按 `(title, author, year)` 检查 metadata。缺失时该字段不写入 BibTeX/CSL（不编造占位作者、
年份或期刊），并输出 T06 diagnostic：

```json
{"code": "citation_metadata_missing", "message": "Work <work_id>: missing author metadata; omitted from the citation instead of being fabricated."}
```

每个缺失字段一条 warning，顺序跟随稳定排序后的 citation 与该字段顺序。外部 Work 在 schema 中
没有作者，所以缺 `author` 时总会 warning；`year` 为 null 时也会 warning；`title` 由 `works` 表保证
非空。登记 Work 若原始 BibTeX 本身就缺字段，也只 warning 并保留原始条目原样。
T10/T11 alias 派生的 `doi` / `url` / `eprint` 若未通过语法校验，会省略该字段并输出
`citation_metadata_invalid` warning，绝不把未经校验的 alias 拼入 BibTeX 字段。

## 5. JSON / Markdown 来源链接与 version

每条 citation（两种 style 都有）带 `source_links` 数组：

```json
{
  "url": "https://example.invalid/paper.html",
  "version": "v1",
  "version_id": "b1c4d3d0-0000-5000-8000-000000000000",
  "kind": "html",
  "markdown": "[https://example.invalid/paper.html (v1)](https://example.invalid/paper.html)"
}
```

- 优先取 T10/T11 `document_versions` 中该 Work 的版本，按 `(COALESCE(version_label, ''), version_id)`
  排序；只收录 `source_url` 非空的版本。`version` 是 `version_label`（没有为 `null`），并同时给出
  `version_id`、`kind`（`html` / `text` / `pdf`）和可直接用于 Markdown 的 `markdown` 字段。
  `markdown` 的 label 折叠空白/换行，HTML 转义 `& < >`，反斜杠转义 `\ [ ] * _ |`；URL destination 用
  RFC 3986 百分号编码（换行、`<` `>`、括号等），原始 `url` / `version` 字段保持不变。
- 没有带 URL 的已存版本时，回退到 BibTeX `url`（登记）或由 alias 导出的 URL（外部）；此时 `version`
  / `version_id` / `kind` 均为 `null`，不猜测版本。
- 没有任何来源 URL 时 `source_links` 为 `[]`。不会改写、拼接或发明 URL；版本信息只来自已存在的
  T10/T11 版本标签，不从 BibTeX `note` 或 alias 猜测。

## 6. 错误码

| code | 含义 |
|---|---|
| `work_not_found` | `--work-id` 既不是现有 work_id 也不是现有 canonical alias；整次失败。 |
| `usage_error` | 缺参数、未知 style 或 argparse 级坏参数。 |
| `database_not_configured` / `database_in_git_repo` / `database_error` / `migration_error` | 沿用 T06 `use_database`。 |
| `invalid_citation` | 本地 DB 中已存 `bibtex` 不再可解析或找不到该 citekey（数据库损坏路径）。 |
| `invalid_style` | 仅 Python helper `render_citations` 直接传入非法 style 时。CLI 经 choices 报 `usage_error`。 |

## 7. 可执行验证（全部离线）

```bash
python -m pip install -e .
python -m unittest discover -s tests -p "test_arle_render_citations.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

`tests/test_arle_render_citations.py` 的 SQLite 只在系统临时目录；真实仓库只读（比对
`references/library.bib` 与数据库文件 hash）。覆盖：真实导入 30 个 citekey 与原 BibTeX 逐字符一致、
CSL 30 条可解析并有合法结构、CSL 字段示例、外部 Work 的 hash citekey 与缺 author/year 不捏造、
v1/v2 alias 与 work_id 合并去重、未知 Work 失败、稳定排序与重复输出逐字节一致、T10/T11 version
来源链接（含 Markdown 标签）、T06 错误 envelope 与未配置 DB 失败；还覆盖任意标题反斜杠/花括号/特殊字符
的转义→parse_bibtex 解析、恶意 doi/url/arxiv alias 无法注入 BibTeX 字段、Markdown 换行/HTML 安全。

短期演示（DB 在仓库外；`--repo` 只读）：

```bash
tmp=$(mktemp -d)
python -m arle --db "$tmp/arle.sqlite" import-repo --repo .
python -m arle --db "$tmp/arle.sqlite" render-citations \
  --work-id c2208a41-5514-5546-b49e-4324efe8018b --style bibtex
python -m arle --db "$tmp/arle.sqlite" render-citations \
  --work-id c2208a41-5514-5546-b49e-4324efe8018b --style csl-json
```

## 8. 已知边界

- CSL 是标准库的最小 BibTeX → CSL 转换，不是完整 BibTeX/LaTeX/citeproc：不解析 `@string` 宏、
  `crossref` 继承或任意 LaTeX 命令；重音清理只覆盖常见形式。
- 外部 title 的 `\` / `{}` 使用 LaTeX 语义的转义文本（如 `\textbackslash{}`）；`parse_bibtex` 只解析
  结构、不做 LaTeX 反解，因此解析出的 `fields["title"]` 保留转义写法而非原始字节。
- `and others` 不生成 CSL 的 et al 占位参与者；外部 Work 的 `@misc` 不做 venue/journal 推断，
  type 固定为 `document`。
- 外部 citekey 的 64 bit hash 截断不做冲突探测/消歧；`work_id` 仍可通过 `--work-id` 唯一定位。
- 版本链接来自 T10/T11 的本地 `document_versions`（可能有多个），没有从 Git 笔记推断的最新版本概念；
  未摄取文档版本时只有无版本回退链接。
- 不提供完整 Markdown 引用样式：`markdown` 仅是每个来源链接的字符串表示。
- 不联网、不写 `library.bib`、不修改原有 Work/alias/citekey 或 `papers.md`/笔记。
