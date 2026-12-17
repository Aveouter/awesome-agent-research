# ARLE Research Question 到证据包闭环（T18）

本文档固定 T18 的 `research` 命令、预算语义、证据包 schema、本地 run/artifact 持久化与 stop_reason。
范围：从本地 Research Question 出发，固定 local search → 显式 `--external` 的 OpenAlex discover/citation →
active-passage BM25 → T14 extract → T15 verify → T16 compare → T17 render citations。
非目标：真实模型质量、自动注册外部候选、Git/人工笔记写入、HTTP/MCP 服务、自动恢复/重跑队列。
T22 在其上增加 job 层（断点恢复、合作取消、幂等 key、阶段 checkpoint 与 lease），见
`docs/arle-runs.md`；本文件的 T18 单次契约仍适用，job 驱动的取消会额外产生
`execution.stop_reason = "cancelled"`。

## 1. CLI 与 T06 envelope

```bash
python -m arle --db /path/outside/repo/arle.sqlite research \
  --question "What accuracy does SyntheticLM report on the MiniBench test split?" \
  --max-papers 5 --max-calls 8

python -m arle --db /path/outside/repo/arle.sqlite get-research-run --run-id RUN_ID
python -m arle --db /path/outside/repo/arle.sqlite get-run --run-id RUN_ID   # T22 job view（含 T18 run/package/artifacts）
```

- 沿用 T06：`--db PATH` 必须位于子命令之前或在 `ARLE_DB` 中；stdout 只有一个 UTF-8 T06 JSON envelope。
  成功时 `data` 就是本文的 evidence package（含 `schema_version: "1.0"`），`errors: []`，退出码 0。
- 输入错误、预算参数错误和 DB/migration 错误仍是 `data: null` 的 envelope 错误。运行中的
  budget exhaustion 或 provider failure **不是** envelope error：它们被记录在
  `data.execution.stop_reason` / `budget_events` / `provider_errors` 中，仍返回部分结果与完整 schema。
- 参数错误码：`invalid_question`（去空白后为空）、`invalid_max_papers`（1–100）、
  `invalid_max_calls`（0–1000）、`invalid_max_tokens`（正整数）、`invalid_max_seconds`（有限且 > 0）、
  `invalid_k`（1–100）、`invalid_timeout`（有限且 > 0）；类型不对由 argparse 返回 `usage_error`。
- 默认 `--provider fake` 是 T14 的确定性离线 RuleBasedFakeProvider；默认 `--verifier-provider fake` 是
  T15 的离线拒答基线。后者会给出 `insufficient`，因此默认路径不会伪造 `supported`。测试通过注入
  scripted fake provider 覆盖 supported/insufficient。
- `get-research-run` / `get-run` 用显式本地 DB 读取持久化 run；未知 id 返回
  `research_run_not_found`，空 id 返回 `invalid_run_id`。
- 现有 `research` 不修改任何现有 OAuth/HTTP/付费模型入口；只有显式 `--external` 会调用
  T08 `discover_works` 与 T13 `citation_neighbors`。evaluation 使用注入 provider，不会访问网络。

## 2. 固定 pipeline 与预算

每次 run：

1. **固定 local search**：把 question 按 `str.isalnum()` 切成词，去掉固定的英文疑问停用词表
   （`_STOPWORDS`），按词调用 T06 `search_works`（每个词最多 1000 个 Work）。另以这些词作为 query
   调用一次全局 active-passage BM25 probe（k = min(100, max(8, max_papers * k * 2))）。
   candidate 排序固定为：catalog 命中词数降序 → BM25 best score 降序 → `title.casefold()` → work_id。
   T12 的 BM25 命中还可能单独带入只命中段落的 Work。
2. **显式 external**：默认 `--external` 为 false，完全不调用 discover 或 citation。
   为 true 时，执行一次 `discover_works(question, limit=max_papers)`；对已选 local Work 中带
   `openalex:...` canonical alias 的项，规范化成 `W...` 后调用 T13
   `citation_neighbors(id, direction="both", limit=max_papers, depth=1)`。只记录来源与候选：
   discovery 候选在 `papers` 中以 `origin="external_discovery"`、`work_id=null`、
   `status="external_candidate"` 出现，不注册、不抽取、不参与 claims/comparisons；citation edge
   只是 sourced edge，不当作支持或反证。external 错误记入
   `search_protocol.external.errors`，不阻断本地证据。gap round 不会重复 external 调用。
3. **passage search**：对每个选中的 local Work 用 T12 `search_passages(query, k, work_id=...)`；
   保存 total 与完整 hit（含 score）。原始 question / gap query 会原样记录到
   `search_protocol.rounds[].query`；passage search 的 query 也就是它。
4. **extract**：复用 T14 `extract_claims`，每个 Work 每轮一次 provider 调用；传入当前的剩余 token
   budget、`k` 与 `call_timeout_seconds`。extracted claims 只是候选；本 run 只把
   verify 得到的记录放进 `claims`。
5. **verify**：逐 claim 复用 T15 `verify_claim`，evidence 由本地 `get_passage` 重新读取并附上
   version、locator、content_sha256、`access_status="accessible"`。T15 的 assessment /
   relations / checks 原样进入证据包；T15 持久化 claim/evidence。
6. **最多一次 evidence-gap 补搜**：初始 round 结束后，仅当没有任何 assessment 属于
   `supported`/`contradicted`/`mixed`、且未停、且已选了 local papers 时，执行且只执行一次 round 2：
   kind 为 `evidence_gap_research`、trigger 为 `no_substantive_evidence`，query 为原 question
   加去重后的已抽取 propositions，k 为 min(100, 2*k)。它重跑同一批 selected Works 的
   passage search → extract → verify。相同 claim_id 且 evidence ids 完全相同的候选会被跳过；
   claim_id 相同但 evidence 变化时重验，以最新 T15 结果为准。永不进行第三次补搜。
7. **compare**：若本 run 至少有一个已持久化 claim，调用 T16
   `compare_claims(connection, sorted(claim_ids), question)`，把其完整返回值（含 matrix、
   comparisons、gaps、synthesis、markdown 等）放在 `comparisons`；否则 `comparisons = null`。
8. **render citations**：只对拥有本 run 已持久化 claim 的 Work 调用 T17 两次
   （bibtex 与 csl-json），按 `(citekey, work_id)` 合并为 `citations`。每条 citation 同时带
   `citekey`、`work_id`、`source_links`、原始 `bibtex`、`csl`、`claim_ids`、`evidence_ids`，
   因而 citation → claim → evidence → passage/version/locator/hash 可追溯。没有 claim 时为 `[]`。
   T17 的 metadata warnings 经去重进入 envelope 的 `warnings`。

### 预算

- `--max-papers`（默认 5，1–100）：最多处理的 local candidate Work 数。若 local search 找到更多
  candidate，仍处理前 N 个，但写一条 `max_papers` 的 budget event、`truncated=true`，并在
  `search_protocol.excluded` 列出未进入的 Work；最终 `stop_reason=budget_exhausted`。
- `--max-calls`（默认 8，0–1000）：整次 run 的 extractor + verifier provider 调用总预算。
  只有实际进入 provider 的 generate_json 才计一次；异常也消耗已发生的调用。
- `--max-tokens`（默认 65536，正整数）：整次 run 的保守 prompt+response token 总预算，
  不是每 call 预算。计数与 T14/T15 相同：字符串的 UTF-8 字节数之和；每次调用把
  `max_tokens=剩余额度` 传给 extract/verify，同时独立计量。超出/所剩不足产生 `max_tokens` event。
- `--max-seconds`（默认 120.0）：整次 run 的 wall-clock 预算，在每次 passage search、extract、
  verify 前以及 extract/verify 后检查。注入 `clock`（tests 用）时采用同一逻辑。
- `--k`（默认 5，1–100）：每个 Work、每轮 passage search 与 extract 的 top-k。
- `--call-timeout`（默认 30s）：传给 T14/T15 provider limits 的单次超时；它产生的
  `provider_timeout` 归入 provider error，不是 run-level budget。
- 预算事件在 `execution.budget_events`，元素固定为
  `{code,message,stage,work_id,claim_id}`。除了 `max_papers` 仍继续处理已选 Works 外，
  任何 budget event 都会在下一处安全检查停住后续阶段。
- 因预算拿到 extraction 结果但未 verify 的 claim 放在 `execution.pending_claims`（不是 `claims`）；
  `claims_verified` 只数本 run 已经 T15 verify 并放入 `claims` 的唯一 claim。
- 预算没有承诺尽力用完；精确用满额度不会自动报 budget_exhausted，只有确实阻止后续必要操作时才报。

### stop_reason（位于 `execution.stop_reason`）

按以下优先级决定：

1. 有 `provider_errors` → `provider_error`；
2. 有 `budget_events` → `budget_exhausted`；
3. 至少一个 claim 的 assessment 是 `supported` / `contradicted` / `mixed` → `completed`；
4. 其他 → `insufficient_evidence`（没有候选、没有 passage、没有 claim，或所有 claim 都是
   `insufficient`/`unverified`）。

T14–T17 的预期错误（如 `invalid_extraction`、`provider_timeout`、`invalid_verifier_response`、T15
warning）都转成 `provider_errors`（原 code 保留）或 budget event，不把带部分结果的 run 变成
envelope failure。question / 参数 / DB / migration 错误仍是普通 T06 envelope error。

## 3. Evidence package（`data`）形状

顶层键**按序**恰好是：

```text
schema_version, run_id, question, corpus_snapshot, papers, claims, evidence,
comparisons, citations, open_questions, search_protocol, execution
```

- `schema_version`: `"1.0"`；`run_id`: 每次调用一个新的 uuid4 字符串；`question`: 去首尾空白后的文本。
- `corpus_snapshot`: 运行前本地语料的快照：
  `{snapshot_id, algorithm, works, aliases, document_versions, active_versions, passages}`。
  `snapshot_id` 是对排序后的 works/aliases/versions/active_versions/passages 行做 sha256；
  `algorithm="sha256"`。它不包含 claims、notes 或 Git 状态。
- `papers`: 选中的 local candidate（按 local rank）后跟 external discovery 候选。元素固定键：
  `work_id, title, year, aliases, repo_paper_id, origin, rank, status, version_id,
  version_label, source_url, passage_ids, claim_ids, evidence_ids, provenance`。
  local 的 `origin="local_search"`，`status` 可为 `claims_persisted` / `claims_pending` /
  `no_claims` / `no_matching_passages` / `provider_error` / `not_processed`；external 的
  `origin="external_discovery"`、`status="external_candidate"`，`provenance` 是 discovery candidate。
  local 的 `provenance` 记 matched terms、catalog_match_count、passage_best_score。
- `claims`: 按 `claim_id` 升序的已 verify T15 claim（来自 `get_claim()["claim"] 的 14 个字段）加
  `round`、`relations`（`[{evidence_id, relation, reason}]`）与 T15 `checks`。每条都有
  `assessment`、`evidence_ids`、`scope`、`fields`、`reason`、`checked_at`、`provider`、`model`、`version`。
- `evidence`: 从 T15 snapshot 去重并按 `evidence_id` 升序：
  `evidence_id, work_id, version_id, section, ordinal, locator, content_sha256, access_status,
  text, checked_at, claim_ids`。`claim_ids` 是引用它的本 run claim。缺 snapshot 的 evidence id
  只留在 claim 的 `evidence_ids`/checks 中，不伪造 snapshot。
- `comparisons`: T16 完整 data dict，或 null（本 run 没有 claim）。它保留 T16 的 contract_version、
  matrix、comparisons、conflicts、gaps、synthesis、markdown 等原样，不裁剪冲突，也不平均结果。
- `citations`: 每条固定键 `work_id, citekey, origin, source_links, bibtex, csl, claim_ids,
  evidence_ids`，按 T17 的 `(citekey, work_id)` 排序。`citekey` 是 citation 的稳定 ID；
  `claim_ids` 与 `evidence_ids` 指向本包的 claims/evidence。`source_links` 来自 T17（版本由已存的
  document version 提供）。没有 claim 时为 `[]`。
- `open_questions`: 元素固定 `open_question_id, code, question, detail, work_ids, claim_ids,
  evidence_ids`。code 包括 `no_local_candidates`、`no_matching_passages`、`budget_exhausted`、
  `provider_error`、`insufficient_evidence`、`claim_insufficient_evidence`、`claim_unverified`、
  `comparison_gap`、`unresolved_conflict`。未知问题的缺口是明确的结构化条目，不写“首次”或编造结论。
- `search_protocol`: 固定键 `protocol_version ("arle-research-v1"), local_search,
  passage_searches, rounds, external, excluded`。`local_search` 记录 strategy、query、terms、
  works_scanned、candidate_count、truncated、candidates；每个 candidate 有
  `rank, work_id, title, catalog_matches, passage_best_score`。`passage_searches` 每项
  `round, work_id, query, k, total, results`，hit 为 T12 的 7 字段。`rounds` 每项
  `round, kind ("initial"|"evidence_gap_research"), query, k, work_ids, trigger`。
  `external` 为 `enabled, performed, discover, citation_neighbors, errors`（原 provider dict 保留）。
  `excluded` 为 `{work_id, reason:"max_papers"}`。
- `execution`: 固定键
  `stop_reason, stop_detail, budgets, usage, provider, timing, budget_events, provider_errors,
  artifacts, rounds_used, pending_claims`。
  - `budgets`: `max_papers, max_calls, max_tokens, max_seconds, k, call_timeout_seconds`。
  - `usage`: `calls, prompt_tokens, response_tokens, estimated_tokens,
    evidence_gap_researches, papers_selected, papers_extracted, claims_extracted, claims_verified`。
    `estimated_tokens = prompt_tokens + response_tokens`（UTF-8 字节保守估计）。
  - `provider`: `extraction, verifier, extraction_model, verifier_model`。
  - `timing`: `started_at, finished_at`（UTC 秒）和 `elapsed_ms`。
  - `budget_events` / `provider_errors` 每项恰为 `(code,message,stage,work_id,claim_id)`。
  - `artifacts` 每项 `{artifact_id, ordinal, kind}`（描述持久化 artifact，不含递归 hash）。
  - `pending_claims` 每项 `{work_id, round, claim_id, kind, proposition, scope, fields,
    evidence_ids}`，其中的 `claim_id` 是 T14 的临时 source id。
  - `rounds_used = len(search_protocol.rounds)`（0 个 local candidate 时仍记录一个空 work_ids 的
    initial round）。

## 4. 本地 run / artifacts 持久化（migration 0022_research）

migration 文件是 `src/arle/migrations/0022_research.py`（ticket 的 018 对应 main 上的新前缀 0022；
不改写 0001–0021）。新增：

- `research_runs(run_id PK, schema_version, question, stop_reason, corpus_snapshot JSON,
  created_at)`，stop_reason 有 4 值 CHECK。
- `research_artifacts(artifact_id PK, run_id FK → research_runs ON DELETE CASCADE, ordinal,
  kind, content JSON, content_sha256, created_at, UNIQUE(run_id, ordinal))`，两个索引。

每次成功 run 写入一条 `research_runs` 和有序 artifacts；`content_sha256` 是规范化 JSON 文本
（UTF-8、sort_keys、紧凑分隔符）的 sha256。可能存在的 `kind` 顺序：
`evidence_package`（完整 package 本身）、`comparison`（有 claim 时）、`citations_bibtex`、
`citations_csl_json`（有 claim 时）。run/artifact 记录在一个 INSERT 事务里提交。

`get-research-run` 成功 data 为
`{"run": {run_id, schema_version, question, stop_reason, corpus_snapshot, created_at},
  "package": <same package>, "artifacts": [{artifact_id, ordinal, kind, content_sha256,
  created_at, content}]}`。artifact 的 `content` 是解析后的 JSON（例如 evidence_package 等于 package）。

不写 Git：命令只通过 T06 `use_database` 选显式仓库外 DB，向 `research_runs`/`research_artifacts`
和 T15 的 claim/evidence 表写入；不修改 papers.md、notes、artifacts、references 或工作区。
**人工状态不变**：没有 status / evidence_level 写入路径。重复运行产生新的 `run_id`（run 历史不覆盖），
同一 claim（work + kind + proposition + scope）按 T15 幂等 upsert。真实 DB 里既有 claims/evidence
不会被删除；只改本次 verify 到的 claim。

## 5. 可执行验证（全部离线）

```bash
python -m unittest discover -s tests -p "test_arle_research.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

`tests/test_arle_research.py` 使用临时目录中的合成 fixture/DB，覆盖：

- 两个 fixture question 的完整 local search → extract → verify → compare → citations 流程；
- 未知问题 → `insufficient_evidence` + 结构化 `open_questions`；
- budget：max_calls（部分结果、verify 前 pending）、max_tokens、max_seconds（注入 clock）、
  max_papers（truncated/excluded）；
- provider_error（extract 与 verify）、gap re-search 成功且最多一次、仍不足时 same 上限；
- schema 稳定（所有 stop_reason 使用相同顶层/子结构，可 JSON 序列化）；
- citation → claim → evidence → passage/version/source_link 可追溯；
- 默认 fake provider 在禁止 socket 的测试里离线运行，不调用 external，并且
  `papers.md`/notes/artifacts/references 的人类内容 hash 前后一致；
- `--external` 的 discover/citation 结果进入 protocol、无 external 时绝不调用；
- `get-research-run` round-trip 与 artifacts，migration ledger 0022。

## 6. 已知边界与未测项

- 本地搜索是固定词表 + T06 子串 + T12 BM25 的确定性 baseline，不是语义检索，也没有同义词/
  多语言停用词；停用词表只覆盖英文疑问词。BM25 probe 有界，不保证语料召回率。
- 没有真实模型的 live smoke；CI 没有付费/网络测试。默认 fake verifier 始终拒答（insufficient），
  所以真实 CLI 的 supported 需要注入独立 verifier provider（当前 T15 只提供 fake CLI）；这不是
  本票新增的能力。
- 没有异步队列或跨 run 的增量缓存；没有 `--idempotency-key` 的相同 question 再次运行会新建
  run 并重做 provider 调用，只有 T15 claims 本身按 claim_id upsert。T22 的幂等、resume、
  cancel、stage checkpoint 与 lease 见 `docs/arle-runs.md`。run 写入与已提交的 T15 claims
  不是同一个 SQLite 事务（T15 自己 commit），持久化故障时可能已留下 claim 行。
- 不把 external discovery 候选自动注册/导入/摄取，也不从 citation edge 推断支持或反证。
  external alias 只认 canonical `openalex:...`；discover/citation 的网络重试语义沿用 T08/T13。
- 比较仅覆盖本 run 的 claims；不把历史 claims 自动混入。没有自动重新规划多个 gap 子问题或
  多轮检索（最多一次 evidence gap 补搜）。
- 文本/输出类型保证是 JSON；不确定的 provider 语义质量不因 schema 通过而升级。
- 若 `max_papers` 截断了 candidate，stop_reason 为 `budget_exhausted`，即使已处理的 claims 有
  supported；这是故意的覆盖度信号。`excluded` 与 `budget_events` 可审计。
