# ARLE 独立 Auto Research 客户端：消费证据包（T21）

本文档固定 T21 的独立客户端 [examples/auto_research_client.py](../examples/auto_research_client.py) 的
用法、输出 brief 的形状、证据回链校验、证据不足/预算止损语义与可执行演示。范围：一个**独立进程**用
official Python MCP SDK 的 stdio client 调用 T20 server，按固定流程 search → research → get_run 消费
T18 evidence package，并生成 related-work 与实验基线候选 brief。它不新增检索、抽取、核验或比较算法，
不写数据库、Git、笔记或 artifacts，不调度真实实验，也不调用网络或付费模型。

## 1. 文件、安装与依赖

| 文件 | 用途 |
|---|---|
| [examples/auto_research_client.py](../examples/auto_research_client.py) | 独立客户端；只 import Python 标准库与 official `mcp` SDK；不 import `arle` |
| [tests/test_arle_auto_research_client.py](../tests/test_arle_auto_research_client.py) | 独立验收测试；没有 `mcp` 时 SDK 测试自动 skip，纯校验/候选测试仍可运行 |
| [tests/arle_t21_scripted_server.py](../tests/arle_t21_scripted_server.py) | **仅测试**的 MCP stdio server 启动器；把 T14/T15 provider 换成 scripted fake，以合成 MA/RA 问题产生 supported claim 与 reported baseline 字段；server 仍是 T20 的真实协议实现 |

`mcp` 是 T20 引入的 optional extra，基础安装仍只用标准库：

```bash
python -m pip install -e ".[mcp]"          # mcp>=1.30,<2，已在 pyproject.toml 的 [mcp] extra
python examples/auto_research_client.py --help
```

客户端默认自己启动一个 stdio 子进程：

```text
<sys.executable> -m arle --db <PATH> serve-mcp
```

`--db` 是**传给 server** 的显式本地 SQLite 路径（按 T06/T18 必须在 Git 工作树外），客户端从不打开
它；客户端不读仓库文件、不运行 `git`、不读 PDF。使用 `--server-command` 与可重复的
`--server-arg` 可以启动任意自定义 server；一旦给了 `--server-arg` 就**替换**默认的
`-m arle --db PATH serve-mcp` 参数，此时 `--db` 可省略。以 `-` 开头的参数请用
`--server-arg=--flag` 形式（argparse 限制）。

客户端把当前 `os.environ` 传给 server（所以 `PYTHONPATH` 等可用），并调用
`mcp.stdio_client` / `mcp.ClientSession`。在 Windows 上它把 asyncio 事件循环策略设为
`WindowsSelectorEventLoopPolicy`，让 MCP SDK 自带的 Windows fallback（`subprocess.Popen` +
async file stream）可用；受限 token 下 asyncio 的 overlapped pipe 创建可能被拒绝。Linux/macOS 不改变。

## 2. 固定流程：search_papers → research → get_run

1. `session.initialize()`、`list_tools()`；必须存在 `search_papers`、`research`、`get_run` 三个 tool。
2. **search**：对每个 query 调用 `search_papers` 并记录 query、total、work_ids 与去重后的 Work 对象。
   默认从 question 的字母数字 token 派生：casefold 后去掉固定英文停用词、长度 < 2 与重复 token，最多
   `--max-search-queries`（默认 8）次；没有剩余 token 时使用完整 question。`--search-query` 可重复显式
   指定 query；`--search-limit` 默认 20。此 search 只是 client 的派生与审计段落，不替代 T18 内部固定 local
   search，也不把搜索结果当作证据。
3. **research**：调用 `research`，参数为 `question` 加上用户显式提供的 budget 字段（`--max-papers`、
   `--max-calls`、`--max-tokens`、`--max-seconds`、`--k`、`--call-timeout`）；省略的字段使用 server 默认。
   客户端不暴露 `provider`/`external` 等选项，所以 server 默认的 fake extractor、fake verifier 与
   `external=false` 生效：流程离线，不访问 OpenAlex 或模型服务。返回的 `data` 是 T18 evidence package。
4. **get_run**：以 `package["run_id"]` 调用 `get_run`，检查 package 往返一致、artifact hash 等。
5. `verify_package(...)` 后生成 brief；`--package-out` 时同时写出未修改的 research evidence package。

## 3. brief 的顶层形状

不指定 `--out` 时，stdout 是且只是一个 JSON 对象；`--out PATH` 写入同一对象到文件；`--summary` 只向
stderr 写人类可读摘要（不污染 stdout）。

| 顶层 key | 内容 |
|---|---|
| `schema_version` | `"1.0"` |
| `report_kind` | `"arle-auto-research-client-report-v1"` |
| `transport` | `"mcp-stdio"` |
| `question`, `run_id` | 来自 package |
| `status` | stop_reason/message/证据是否充分、budget 与 source-missing 摘要，见下 |
| `search` | `{terms, queries: [{query,total,work_ids}], works}` |
| `claims`, `evidence`, `citations`, `open_questions` | 原样复制自 package（顺序不变），所有 id 可回链 |
| `related_work_candidates` | 每个 package paper 的 Work 级候选（含 citation_keys、claim_ids、evidence_ids、assessments） |
| `baseline_candidates` | 候选实验基线，见 §5；全部是 candidate，不是已验证事实 |
| `coverage` | claims/evidence/citations/papers 数、assessment 计数、无证据 claim、无实质 assessment claim、open_question codes |
| `comparison_summary` | T16 comparisons 的计数摘要（无 comparison 时 `{"available": false}`） |
| `budgets`, `usage` | package.execution 的原值 |
| `verification` | `{ok, errors: [{code,path,message}], checked: {...}}`，见 §4 |
| `warnings` | 来自 MCP envelope 的 warnings，附带 `tool` 名 |
| `artifacts` | get_run artifact 的元数据（artifact_id、ordinal、kind、content_sha256、created_at） |

`status` 固定包含：

- `stop_reason`/`stop_detail`：复制自 `package.execution`；`message` 是明确的英文一句话；
- `evidence_sufficient`：任一 claim 的 assessment 是 `supported`/`contradicted`/`mixed` 时为 true；
  注意 budget stop 时它可能与 `run_complete=false` 同时成立（有部分结果但 run 未完成）；
- `run_complete`（=`stop_reason=="completed"`）、`budget_stopped`（`budget_exhausted`）、
  `provider_error`（`provider_error`）；
- `budget_events`、`provider_errors`（原样）、`pending_claim_count` 与 `pending_claims`（本轮已抽取未验证的 claim）；
- `missing_sources`：从 `open_questions` 展平的 `{open_question_id, code, message}` 列表
  （`message` 取 detail 或 question）。未知问题会出现 `no_local_candidates`。

## 4. 回链校验（verification）

`verify_package(package, get_run_data, question=...)` 是公开的纯函数，失败时不抛异常，而是返回
`ok=false` 与 `{code,path,message}` 错误列表：

- 顶层 T18 字段、`schema_version=="1.0"`、非空 run_id/question（requested question 必须相等）；
- claim、evidence、paper 的 id 唯一；claim→evidence 必须存在，且 `evidence.claim_ids` 反向包含该 claim；
  evidence→claim 同理；还检查 relation/check/field 的 evidence id、work_id 归属；
- citation：claim/evidence 存在，claim.work_id 与 citation.work_id 一致，citation 覆盖 claim 的全部
  evidence id，`csl.id == citekey`；
- paper：claim_ids/evidence_ids 存在且属于同一 Work；
- open_questions：引用的 claim/evidence/work 存在。**特例**：T18 在 budget/provider 止损时会把
  已抽取但未 persisted 的 claim id 放进 `open_questions.claim_ids`；这个 id 只要出现在
  `execution.pending_claims` 或 budget/provider event 的 claim_id 中即视为可回链（不能伪造）；
- `comparisons` 的所有嵌套 claim_id/claim_ids/evidence_id/evidence_ids/work_id 存在；
- `get_run`：`run.run_id` 相同、`get_run.package == research package`；必须有
  `evidence_package` artifact，其 content 等于 package；每个 artifact 的 `content_sha256` 必须等于
  content 的 canonical JSON（UTF-8、sort_keys、紧凑分隔符）sha256。

任何 verification 错误仍会写出 brief（如 `--out` 路径）并以 **exit 1** 结束；`--package-out` 的原始
package 照常写出。缺失来源用错误 code 明确表示（例如 `claim_evidence_missing`、
`evidence_claim_backlink_missing`、`citation_evidence_missing`、`get_run_package_mismatch`、
`artifact_hash_mismatch`）。`verify_package` 已在 `__all__` 中暴露。

## 5. 基线与 related-work 候选语义

`related_work_candidates` 每项对应 package 的一个 paper：`work_id,title,year,origin,status,rank,
citation_keys,claim_ids,evidence_ids,assessments`。它们只是 package 已有的 Work 视图，不筛选、不排序。

`baseline_candidates` 有两种 source，均保留 `claim_ids` 与 `evidence_ids`：

1. `reported_baseline_field`（结构化来源，优先）：某 claim 的 `fields` 中有 `name`（去空白、
   casefold）为 `"baseline"` 且 `status=="reported"` 的标量值（str/int/float，非 bool）；候选
   `name` 是该值字符串。
2. `baseline_mention`（弱启发式来源）：若该 claim 没有 reported baseline field，则在 claim proposition
   及其 evidence text 中含单词 baseline 的句子中抽取短语（如 `the single-agent baseline` →
   `single-agent baseline`）；`quote` 保存原句。可能产生噪声，只是 candidate lead。

每个候选形如：

```json
{
  "candidate_id": "bc-<sha256 prefix>",
  "name": "single-agent",
  "work_id": "<work_id>",
  "source": "reported_baseline_field",
  "status": "candidate_only",
  "claim_ids": ["<claim_id>"],
  "evidence_ids": ["<evidence_id>"],
  "assessments": ["supported"],
  "quote": null,
  "note": "Candidate only: ..."
}
```

`candidate_id` 由 (work_id, casefold(name)) 确定；同一 (work_id,name,source) 的 claim/evidence 会合并。
没有候选时不编造占位项（为空列表；真实缺口看 open_questions）；客户端**不执行**任何实验、不把候选升级为
已验证 baseline，也不把 insufficient 的 claim 当作支持。

## 6. 证据不足、缺失来源与预算止损

- **默认 fake verifier 拒答**：`research` 默认路径的 claims 带真实 passage evidence，但
  `assessment="insufficient"`、`stop_reason="insufficient_evidence"`；`open_questions` 含
  `claim_insufficient_evidence`（及 comparison gap）。brief 的 `status.message` 以
  `insufficient evidence:` 开头，`evidence_sufficient=false`，但 exit code 仍为 **0**，因为这是合法、
  可解析、可审计的 package。消费方必须看 assessment/open_questions，而不能把“存在 claim”当支持。
- **缺失来源**：未知问题 → 空 local candidates → `claims=[]`、`stop_reason="insufficient_evidence"`、
  `open_questions=[{code:"no_local_candidates",...}]`、`status.missing_sources[0].code == "no_local_candidates"`。
  若 package 内引用断裂，`verification.errors` 给出 `claim_evidence_missing` 等 code 并 exit 1。
- **预算止损**：例如 `--max-calls 1` 会在 verify 前耗尽预算，package 保留 `pending_claims`；
  `stop_reason="budget_exhausted"`、`status.budget_stopped=true`、`budget_events[0].code="max_calls"`、
  open_questions 有 `budget_exhausted`、`status.pending_claim_count>0`，仍有合法 package 并 exit 0。
  `budget_events` 与 `pending_claims` 让消费方知道结果不完整。
- **MCP tool 错误**：例如 `--max-papers 101` 由 T20 server 返回 `invalid_max_papers` envelope；
  客户端以 exit **2** 结束，向 stderr 写一个 JSON：
  `{"schema_version":"1.0","report_kind":"arle-auto-research-client-error-v1","errors":[{"code":"invalid_max_papers","tool":"research","message":"..."}]}`，
  不写 report 文件。任何 anyio/ExceptionGroup 内的 ClientError 会被 unwrap 为同一形状。
- **传输/子进程错误**：同样 exit 2，`code="transport_error"`。

退出码：`0` 写出 brief 且 verification.ok（含 insufficient_evidence 与 budget_exhausted 的合法 package）；
`1` 已写 brief 但 verification.ok=false；`2` 参数/传输/tool 错误（stderr JSON，不写 report）。
`--out` 时失败（exit 2）不会留下半成品 report。

## 7. 可执行验证与演示

```bash
python -m pip install -e ".[mcp]"
python -m unittest tests.test_arle_auto_research_client -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

没有 `mcp` SDK 时后两类 SDK 测试自动 skip（提示 `install the optional [mcp] extra to run`）；CI 的依赖
安装包含 `[pdf,mcp]`，因此 Linux CI 会执行真实 stdio 子进程测试（Windows 本机若受限 token 导致
asyncio subprocess pipe 被拒，也由 §1 的 selector-loop fallback 处理）。

`tests/test_arle_auto_research_client.py` 是**可执行 demo**，全部使用系统临时目录中的合成 fixture，
不联网、不调用模型：

- `ClientSourceContractTests`：AST 检查客户端只 import 标准库 + `mcp`，不出现 `arle`；
- `VerifyPackageTests`：合法 package 回链、缺 evidence、缺/不等 get_run package、重复 id、reported
  baseline field 与 baseline mention；
- `AutoResearchClientStdioTests`（官方 `stdio_client` 真实子进程）：
  完整 search→research→get_run + 回链、未知问题（missing source/insufficient）、`max-calls=1` budget stop、
  stdout JSON 可解析（summary 只在 stderr）、server tool error → exit 2 结构化错误；
- `ScriptedMaLARE2ETests`（真实 server + 测试 scripted provider）：两个合成 MA/RA 问题
  （`Synthetic DebateLM` accuracy 81 vs 62；`Synthetic Research Agent` recall 78 vs 51）各产出 2 条
  supported claim、2 条 citation、conflict comparison（`synthesis_status="conditional_conflict"`）、
  structured baseline candidate（`single-agent` / `retrieval-only`）与 comparison_gap/unresolved_conflict
  open questions；client 从无 `.git` 的临时 cwd 运行，`PYTHONPATH` 不含 `src`，证明不 import/不依赖仓库。

快速只看默认 fake 的 smoke：

```bash
python -m unittest tests.test_arle_auto_research_client.AutoResearchClientStdioTests -v
python -m unittest tests.test_arle_auto_research_client.ScriptedMaLARE2ETests -v
```

## 8. 边界与未测项

- 只覆盖 MCP stdio transport 与 T18 package `schema_version` `"1.0"`；没有 HTTP 客户端、resources/
  prompts、异步 job、取消/恢复（T22 的 job 层不在本客户端流程中）。get_run 只是 T18 `get_run`。
- 没有 live OpenAlex、真实 OpenAI-compatible/付费模型测试；默认 fake verifier 总拒答。scripted
  provider 只在测试进程中注入，不是产品功能。**未运行任何真实实验**；所有合成数值均标注
  Synthetic 且只用于 shape/链接演示，不能当作文献事实。
- baseline mention 抽取是明确标注的弱启发式；verification 只检查 id 与 artifact 的结构/哈希，
  不是对 claim 语义的独立再核验，不把 assessment 升级。
- 未修改 T14–T20 的契约、数据库 schema、既有 tests 或 migration；新增文件只有本票客户端、本文档、
  独立测试与测试 server helper（以及启用 [mcp] 的 CI 安装行）。
