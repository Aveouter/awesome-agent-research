# ARLE Register 变更提案契约（T09）

本文档固定 T09 在 [T06 Work 目录契约](arle-contract.md) 与 T07/T08 之上新增的 `arle register` 命令：
从 candidate JSON 与 family 生成幂等、可预校验的 Register 变更提案，并只在显式指定且 revision 匹配的
临时仓库副本上 apply。Register 的人工含义见 [WORKFLOW.md](../WORKFLOW.md)；本命令只把结构化输入渲染成
仓库现有的 papers.md、唯一主笔记、BibTeX、citekey 映射与 inbox 处置，不改变它们的规则。

范围：仓库文本变更提案。非目标：联网获取元数据、下载全文、打开/写入 SQLite、修改 Git 状态、自动
commit/push，或替代 `workflow.py validate`。

## 1. CLI

```bash
python -m arle register --repo PATH --candidate PATH --family MA [--dry-run]
python -m arle register --repo PATH --candidate PATH --family MA --dry-run
python -m arle register --repo PATH --candidate PATH --family MA --apply --expected-revision SHA256
```

- `--repo` 必填：一份研究仓库 checkout（需带自己的 workflow 校验器）。命令只读它（dry-run），或在
  `--apply` 时只写这个路径里的仓库文件。不会写 `--repo` 之外的仓库文件。
- `--candidate` 必填：本契约第 2 节的 candidate JSON 文件路径，只读。
- `--family` 必填：`MA`、`CL`、`MC`、`X`、`LS`、`RA` 之一；其它值、缺参数、`--dry-run` 与 `--apply` 同用
  都是 T06 `usage_error`。
- 不写 `--dry-run` / `--apply` 时**默认 dry-run**。dry-run 只在系统临时目录做隔离校验，不改 `--repo` 的
  任何字节，也不留下新文件。
- `--apply` 必须同时给 `--expected-revision SHA256`，值与最近一次 dry-run 返回的 `data.revision`
  完全相同；只写 `--expected-revision` 而没有 `--apply` 也是 `usage_error`。
- `register` 不打开、创建或迁移 SQLite，也不需要 `--db` / `ARLE_DB`（与 T08 `discover` 一样是纯仓库命令）。
  全局 `--db` 即使给了也不会被使用；`--db` 不存在或位于 Git 工作树不会影响本命令。
- 命令仍由 T06 的 `arle.commands` 自动发现（`src/arle/commands/register.py`），响应仍是唯一的 T06 JSON
  envelope：成功退出码 0；失败退出码 1、`data: null`、`errors` 非空。成功和失败都只写一个 UTF-8 JSON 到 stdout。

`--apply` 成功后工作区文件已变，但本命令**不会** `git add`、commit、push 或切分支；这些仍由人/上层流程决定。

## 2. candidate JSON

`--candidate` 文件是 UTF-8（允许 BOM）JSON，接受三种等价外形：

```json
{ "candidates": [ { "title": "Example Work", "year": 2026, "doi": "10.1000/example", "openalex_id": "W123" } ] }
```

- 候选数组的顶层对象（可带 T08 的 provider/query/limit/total 等字段）；
- 直接是 JSON 数组 `[ {...}, {...} ]`；
- 完整的 T08 `arle discover` envelope（有 `schema_version`/`data`/`warnings`/`errors`，且 `errors` 为空；会自动取
  `data.candidates`）；或单个 candidate 对象（有 `title` 键）。

T08 的 `WorkCandidate` 字段（`source`、`source_id`、`title`、`year`、`doi`、`openalex_id`、`oa_url`、`query`、
`retrieved_at`）可直接作为输入；`query`/`retrieved_at` 只作为溯源信息被忽略，不入库、不写仓库。
`data.candidates` 的候选字段：

| 字段 | 必需 | 含义 |
|---|---|---|
| `title` | 是 | 非空字符串；仅折叠空白。含 `|` 或 Markdown 链接语法 `](` 时拒绝（会破坏 tracker/笔记）。 |
| `year` | 是 | 1000–2999 的整数（bool 拒绝）。缺失时**拒绝**，绝不从 venue/标题猜。 |
| `doi` | 否 | DOI 或 DOI URL；规范化为 `doi:<小写 DOI>`。 |
| `arxiv` / `arxiv_id` | 否 | arXiv 裸 ID 或 abs/pdf/html URL；规范化为 `arxiv:<id>`（vN 不进入身份）。 |
| `openalex_id` | 否 | `W...` 或 OpenAlex work URL；规范化为 `openalex:<w...>`。省略但 `source == "openalex"` 时用 `source_id`。 |
| `oa_url` / `url` / `paper_url` | 否 | 可规范化的来源；按 `paper_url` > `url` > `oa_url` 顺序选作 Paper URL。URL 若指向 DOI/arXiv 也贡献身份。 |
| `authors` | 否 | 字符串或字符串数组；只用于笔记的 Authors 与 BibTeX `author`。 |
| `venue` | 否 | 字符串；只用于 `年份/会议` 与笔记的 `Year / Venue`。 |
| `version` | 否 | 字符串；写入笔记 `- Version：`；不改变身份。 |

**必要元数据缺失一律 `invalid_candidate`，不猜。** 至少需要 title、year 和一个可解析的来源身份（DOI、arXiv、
OpenAlex ID 或 URL），且候选内的标识不能互相冲突（例如两个不同 DOI，或 `doi` 字段与 URL 推出的 DOI 不同）。
未知附加字段忽略；candidate 自带的 status/evidence 不读取。**无论输入怎么写，新笔记固定写
`Status：TO_READ`、`Evidence level：abstract-only`、tracker 的 `TO_READ | abstract-only`。**

### 2.1 alias 规范化与去重

alias 规范沿用 T06 `canonical_alias` 与 T07 `normalize_source`：arXiv 的 abs/pdf/html/裸 ID、版本后缀与 host
大小写归一；DOI URL/裸 DOI 归一为 `doi:<小写>`；其它 HTTP(S) URL 去 fragment/尾斜线并保留下 path/query；
全部再 `casefold()`。候选内最终写出的身份集合是该组（见下）所有 DOI、arXiv、OpenAlex alias，加上主候选
`paper_url` 的规范身份，按字符串排序、去重；**`aliases[0]` 是该 Work 的 canonical alias**，`work_id` 由它经
`work_id_for_alias` 推导（与 T06/T07 完全一致）。

- 同一 candidate 内的所有 DOI/arXiv/OpenAlex/选定 URL 身份合并；不额外发明身份。
- 同一次输入中，**只要两个 candidate 有任何共同 alias，它们就属于同一个 work 组**（传递闭包），
  只分配一个 ID；组内所有来源身份合并。这是"同 work 两版本相同 ID"的路径，也是重复输入不新增 ID 的路径。
  同一组内 title/year 不一致 → `registration_conflict`，不任取一个猜。
- 与现有仓库 alias（T07 从 note 的 Paper/DOI/arXiv/Preprint、BibTeX 的 url/doi/eprint 解析出的集合，另加
  本命令写入的 `- OpenAlex：` 元数据）任一相交 → `already_registered`，报告原 paper ID，**不新增 ID，也不改写原文**。
  标题相同但不是 alias 不算同一 work；若这种标题会撞上现有或本批另一新论文，`registration_conflict`。
- 只在已有 alias 里做精确命中，不做标题相似度、作者、年份或模糊匹配。

为了支持 T08 的无 DOI 候选，T09 额外把 OpenAlex ID 写成笔记 Metadata 行 `- OpenAlex：W...` 并从这里读回
`openalex:<w...>` alias；T07/`workflow.py validate` 会忽略这行（无副作用）。Paper URL 同时写入笔记 Paper 与
BibTeX url，因此 T07 的 alias 集是 T09 alias 集的子集且两者第一项 canonical alias 相同，`work_id` 一致。
未选为 Paper 的额外 HTTP URL alias 只在查重时参与（用于发现 existing），不写入新 Work。

## 3. 分配 ID 与生成的文件

### 3.1 下一个未用 ID

`next = 当前家族最大数字 + 1`，不填洞；更不会用比现有更小的数。已知 ID 从：papers.md 行、notes 的 `- ID：`、
`references/paper-citekeys.json` 的键，以及（若 repo 根有 `.git` 且 git 可用）`HEAD` 的 `papers.md` 历史 diff
中出现过的 tracker ID 汇总。因此删除过的历史 ID 也不会重新分配；历史读取失败会使命令失败（`repo_history_unreadable`）
而不是冒险复用。达到 `FAMILY-999` 后报 `id_exhausted`。新组按输入中首次出现的顺序依次拿 ID。

### 3.2 文件变更（全部只在临时副本预校验，apply 才写显式 repo）

- **papers.md**：在 tracker 表最后一行后追加 8 列行：`<ID>`、方向、`<venue> <year>`、`<title>`、`TO_READ`、
  `abstract-only`、指向唯一新笔记的 Markdown 导读链接、`待阅读`。方向固定映射：MA=多 Agent，CL=持续学习，
  MC=元认知，X=跨方向，LS=大小模型协同，RA=RSI 与 Auto Research；无 venue 时 `年份/会议` 只写 year。
- **唯一主笔记** `notes/<family dir>/<citekey>.md`：从该 repo 自己的 `templates/paper-note.md` 复制并填 Metadata：
  ID、Authors、Year / Venue（`YYYY，venue`）、Paper URL、可选 Version、Status TO_READ、Evidence level abstract-only；
  在 Paper 后追加 `- DOI：...`、`- arXiv：...`、`- OpenAlex：...`（有几项写几项）。正文仍是模板占位文字，
  不伪造 TL;DR/证据。目录：MA=multi-agent，CL=continual-learning，MC=metacognition，X=cross-cutting，
  LS=large-small-colearning，RA=rsi-auto-research。
- **references/library.bib**：追加一个新的 `@misc{<citekey>, ...}` 条目，含转义后的 title、year、可选 author、
  `eprint` + `archivePrefix = {arXiv}`（组内字典序最小 arXiv）、`doi`（组内字典序最小 DOI）、`url`（主候选 Paper URL）。
  标题/作者按 T17 同规则逐字符转义；不猜 author/journal；原 BibTeX 文本不改。
- **references/paper-citekeys.json**：追加 `<ID>: <citekey>`，保留原有映射。
- **citekey**：默认 `arle-<paper_id 小写>`（如 `arle-ma-005`）；若该 key 已被占用，用 `-2`、`-3`… 确定性后缀。
  新 citekey 保证在映射与 BibTeX 中全局唯一。
- **inbox.md**：`论文/链接` 列的链接经 `normalize_source` 与候选 alias 命中时，把该行**最后一个"处理结果"列**改为
  `已登记为 <ID>`（其它列不变；已相同则不动）。对新登记和 `already_registered` 都适用。找不到匹配行就不写 inbox。
  返回的 `inbox_updates` 列出被改行的 1-based 行号与 paper_id。
- 不改 Git 状态，不改 `workflow.py`、不改已有论文 ID/Status/Evidence/笔记内容。

## 4. revision（CAS）与 dry-run 输出

`data.revision` 是**内容快照** sha256，不是 git HEAD（也不受未提交改动目录里的 .git 影响）。快照由
`REVISION_SCHEME = "arle-register-sha256-v1"` 打头，按相对路径排序地把下列每个文件的
`相对路径 + sha256(字节)` 逐一馈入 SHA-256：`papers.md`、`inbox.md`、`references/library.bib`、
`references/paper-citekeys.json`、`templates/paper-note.md`、`.agents/skills/run-agent-paper-workflow/scripts/workflow.py`，
以及全部 `notes/**/*.md`。对相同文件内容始终相同；任一输入变化即不同。

`--apply --expected-revision <dry-run 的 revision>` 在写前比较当前快照；不一致（包括并发编辑）即 `revision_mismatch`、
不写入。`data.revision` 是"本次提案所基于的 pre-change 快照"。apply 成功后仓库内容改变，revision 当然也变了；
再提案要重新 dry-run。

成功 `data` 形状（dry-run 与 apply 同名同形，`mode`/`applied` 区分）：

```json
{
  "mode": "dry-run",
  "applied": false,
  "family": "MA",
  "revision": "<64 hex sha256>",
  "registrations": [
    {
      "paper_id": "MA-005",
      "title": "Example Work",
      "year": 2026,
      "aliases": ["arxiv:3101.00001", "doi:10.1000/example", "openalex:w123"],
      "work_id": "<T06 uuid5>",
      "note_path": "notes/multi-agent/arle-ma-005.md",
      "citekey": "arle-ma-005"
    }
  ],
  "already_registered": [{"paper_id": "MA-001", "title": "...", "citekey": "...", "matched_aliases": ["doi:..."]}],
  "inbox_updates": [{"line": 12, "paper_id": "MA-005"}],
  "changed_files": ["inbox.md", "notes/multi-agent/arle-ma-005.md", "papers.md", "references/library.bib", "references/paper-citekeys.json"],
  "patch": "--- a/papers.md\n+++ b/papers.md\n@@ ...",
  "validation": "passed"
}
```

- dry-run 只返回 proposal：`patch` 是每个被改文件的 unified diff（新文件从 `/dev/null` 起），`changed_files` 是排序后的
  相对路径。**不写仓库**；只在系统临时目录复制一份 repo、写入候选状态并跑 repo 自己的 `workflow.py validate`；
  校验不过就返回 `repo_validation_failed`（错误 data 为 null）。
- 重复输入（候选 alias 已登记）或只有 inbox 处置需要变时，`registrations` 为空，`already_registered` 有原 ID，
  `changed_files` / `patch` 按实际变化（无需变更时为空字符串/空数组），`applied` 在 apply 成功时仍为 true。
- `validation: "passed"` 表示隔离副本的仓库校验通过；apply 后还会在真实 repo 再校验一次（失败回滚）。
- 同一输入、同 repo 内容的多次 dry-run 输出逐字节确定（排序稳定，未用随机 id 进入数据）。

## 5. apply 的顺序、预校验与回滚

1. build：读 candidate、`validate_repo(repo)` 先校验原仓库（失败 → `repo_validation_failed`）、解析 T07 记录/aliases、
   计算 revision、生成所有新文本。任何 candidate/冲突失败都发生在写之前。
2. `validate_proposal`：在系统临时目录复制 repo，写入所有变更，再跑副本的 `workflow.py validate`（含 citekey↔paper ID
   双射、BibTeX、note metadata、tracker 等全部原仓库规则）。失败 → `repo_validation_failed`，原 repo 未动。
3. apply 再次核对 proposal.revision == `--expected-revision` 与当前 `repository_revision(repo)`（不一致 → `revision_mismatch`）。
4. 在目标文件同目录写 `*.arle-register-<随机>.tmp`；再次核对 revision；按相对路径排序逐个 `os.replace`；最后在真实
   repo 跑 `workflow.py validate`。
5. **任意一步失败都回滚**：已发布的旧文件用原始字节写回；新建文件删除；未用的临时文件删除；报告的 `errors` 为
   `apply_failed`（若原异常是 ArleError 则保留其 code，如 `repo_validation_failed`）。
6. 成功 `data.mode == "apply"`、`applied: true`，并返回与 dry-run 相同的 registrations/changed_files/patch/revision。

整个 apply 过程不进行 `git add/commit`。如果进程在 os.replace 之间被强杀，无法保证多文件原子性；
本实现只覆盖可捕获的 Python/校验失败并主动回滚（已知边界见第 8 节）。

## 6. 错误码

| code | 含义 |
|---|---|
| `usage_error` | argparse 坏参数/缺参、未知 family、`--dry-run --apply` 同用、`--apply` 缺 `--expected-revision`、dry-run 带 expected-revision。 |
| `candidate_unreadable` | candidate 文件不存在/不可读/非 UTF-8。 |
| `invalid_candidate` | JSON 语法错、空候选、字段形状错、缺少 title/year/来源身份、year 非 1000–2999、DOI/arXiv/OpenAlex 非法或冲突、标题含表格/链接语法等。全部在写前，data null。 |
| `repo_unreadable` | repo 不存在、缺 workflow 校验器或必需文件、文件不可读。 |
| `repo_validation_failed` | 原仓库 validate 失败，或隔离副本/apply 后的提案状态 validate 失败（后者已回滚）。 |
| `repo_history_unreadable` | repo 有 `.git` 但 `git log HEAD -- papers.md` 无法读取（为了绝不复用历史 ID 而 fail closed）。 |
| `registration_conflict` | 同组 candidate title/year 冲突；标题与现有/同批新论文重复；alias 同时指向多个既有 ID；提议 note 路径已存在等。 |
| `id_exhausted` | 该 family 的下一个数字超过 999（`FAMILY-999` 已用）。 |
| `revision_mismatch` | `--expected-revision` 与提案或当前 repo 内容快照不同（含并发修改）。 |
| `apply_failed` | apply 时 OS 写/replace 失败或回滚不完整。 |

## 7. 验证与纵向演示

```bash
python -m unittest discover -s tests -p "test_arle_register.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

`tests/test_arle_register.py` 全部离线，SQLite 只在临时目录；真实 checkout 只读（受保护 papers/notes/references 哈希
前后相同）。覆盖：dry-run 不写、apply 后 tracker/note/BibTeX/citekey 映射与 inbox、临时副本 validate + import-repo 双射、
重复输入 0 新 ID、两版本同 alias 同 ID、缺 title/year/identity 拒绝不猜、revision 过期拒绝、标题/citekey 碰撞、
apply 中途 OS replace 失败回滚无 temp 残留、隔离预校验失败不写、Git 历史 ID 不复用、真实 30 篇未改。

临时副本纵向演示（不要对真实 checkout 跑 `--apply`；先复制到临时目录）：

```bash
tmp="$(mktemp -d)"
git ls-files -z | tar --null -T - -cf - | tar -xf - -C "$tmp/repo"   # 仅 tracked 文件到临时副本
cat > "$tmp/candidate.json" <<'JSON'
{"candidates":[{"title":"Synthetic Register Example","year":2031,"doi":"10.5555/arle.t09.demo","arxiv":"3101.00001","openalex_id":"W9000000001"}]}
JSON
python -m arle register --repo "$tmp/repo" --candidate "$tmp/candidate.json" --family MA > "$tmp/dry.json"
python -c "import json,sys; print(json.load(open(sys.argv[1], encoding='utf-8'))['data']['revision'])" "$tmp/dry.json" > "$tmp/revision.txt"
python -m arle register --repo "$tmp/repo" --candidate "$tmp/candidate.json" --family MA --apply \
  --expected-revision "$(cat "$tmp/revision.txt")"
(cd "$tmp/repo" && python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate)
python -m arle --db "$tmp/arle.sqlite" import-repo --repo "$tmp/repo"   # registered: 31, total_citekeys: 31
# 再次运行；应为 registrations: [], already_registered: [{"paper_id": "MA-005", ...}], patch: ""
python -m arle register --repo "$tmp/repo" --candidate "$tmp/candidate.json" --family MA
```

`--apply` 的 revision 必须取自紧接着的同 repo dry-run；不要用 git HEAD 代替。

## 8. 已知边界与未测项

- alias 只按 T06/T07 以及本票写入的 `- OpenAlex：` 行解析；T07 的 `work_aliases` 不存 OpenAlex alias（它对多数 Work
  只是额外 alias，不改变 canonical alias / work_id），后续要统一仍需改 T07。
- 同组多个版本只留一个主候选的展示 metadata（title/year/authors/venue/version 取第一个；组内 title/year 必须一致）；
  不自动更新既有笔记、不自造 abstract、不写 citation。
- 多文件发布使用顺序 os.replace + 异常回滚；不是跨文件事务，也没有文件锁。进程被强杀/机器掉电可能在
  os.replace 之间留下半套文件；revision 只防并发编辑，不能防强杀。未做并发多写者压力测试。
- 只校验 repo 自己的 `workflow.py validate`（本票不复制其规则）；如模板被改坏，预校验失败而不是补造必需字段。
- 不创建 Git commit/PR；不创建或写入 local SQLite；不联网。未跑真实网络/付费模型。
- Windows 沙箱下 `tempfile.mkdtemp` 的 0o700 ACL 可能令普通用户无法再访问它（既有测试环境问题）；本票实现与
  测试改用默认模式创建临时目录，不依赖该异常行为。Windows 以外的文件换行/权限未实机验证（CI Linux 跑同一套测试）。
