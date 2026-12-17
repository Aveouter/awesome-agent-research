# ARLE 标准 MCP server：Literature tools（T20）

本文档固定 T20 的 `arle serve-mcp` 命令、official Python MCP SDK stdio server 与
10 个 Literature tools 的输入 schema、响应 envelope、错误语义与安全边界。
范围：把 T06–T18 已合并的 typed core contract 暴露为 MCP tool；不新增检索/抽取/核验算法，
不写 Git 文件，不接受任意路径或命令，不改变人工阅读状态。

## 1. 安装、启动与依赖

基础安装仍只用 Python 标准库；MCP SDK 是 optional extra：

```bash
python -m pip install -e ".[mcp]"       # mcp>=1.30,<2（本票唯一新增的 extra）
python -m arle --db /path/outside/repo/arle.sqlite serve-mcp
# 或 ARLE_DB=/path/outside/repo/arle.sqlite python -m arle serve-mcp
python -m arle serve-mcp --help         # 普通 argparse help；不启动 server
```

- 使用 official Python MCP SDK 的 stdio transport（`mcp.server.Server` +
  `mcp.server.stdio.stdio_server`）。`stdout` 只写 MCP JSON-RPC 帧；日志与 traceback 只到 `stderr`。
- `--db` 必须放在 `serve-mcp` 之前，或使用 `ARLE_DB`；与 T06 其他命令相同，数据库路径解析成绝对路径并拒绝
  Git 工作树内的数据库。没有隐式默认 DB，也没有 tool 级 `db` / `path` 参数。
- 没有安装 `mcp` 时，`serve-mcp` 在开始任何协议前返回普通 T06 envelope：
  `errors[0].code = "mcp_dependency_missing"`，消息包含安装命令 `python -m pip install -e ".[mcp]"`；
  退出码 1，stdout 仍是合法的单对象 JSON envelope。
- 启动成功后不再输出 T06 envelope（否则会污染协议流）；客户端关闭 stdin、server loop 正常结束后
  进程退出码 0。stdout 只有 JSON-RPC 行，这是对 T06 "一命令一份 envelope" 的明确例外。
- `--db`/`ARLE_DB` 未配置时 server 仍可启动；需要 DB 的 tool 各自返回结构化 `database_not_configured`。
  `citation_neighbors` 不需要也不打开数据库。

## 2. 响应：T06 envelope + MCP structuredContent

每个 tool 调用都返回同一个 T06 envelope（成功和失败都是这个形状）：

```json
{"schema_version":"1.0","data":{},"warnings":[],"errors":[]}
```

- `structuredContent` 就是上述 envelope；`content[0]` 是同一对象的 UTF-8 JSON 文本（便于只读文本的客户端）。
- 成功：`isError=false`、`errors=[]`；`data` 是该 tool 的 T06 data 形状（见各票 contract）。
- 失败：`isError=true`、`data=null`、`errors=[{"code":"...","message":"..."}]`；错误仍然是结构化 envelope，
  不会变成松散文本或未捕获异常。
- `warnings` 是 T06 的 `{code,message}` 诊断（例如 T17 citation metadata warnings、T15 provider warnings）。
- 所有 tool 都带 `schema_version`；`research` 的 `data` 本身也是带 `schema_version:"1.0"` 的 T18 evidence package。
- tool 定义同时发布 `inputSchema` 与通用 `outputSchema`（envelope 的四字段）。

### 参数错误与核心错误码

- 参数不是对象、顶层未知字段、缺 required 字段、类型/范围/enum 不符：`errors[0].code = "invalid_arguments"`。
- schema 字段带 `x-arle-error-code` 元数据，沿用对应核心契约的稳定码（如 `limit: 0` → `invalid_limit`，
  `k: 101` → `invalid_k`，`style: "apa"` → `invalid_style`，`max_papers: 101` → `invalid_max_papers`，
  `request` 形状不对 → `invalid_verification_request`）。超出 IEEE-754 有限 float 范围的 JSON 整数
  （如 `timeout: 10**400`）不做有损 `float()` 强转；仍返回结构化 `invalid_timeout` / `invalid_max_seconds`
  （对应字段错误码），不会让 `OverflowError` 变成 text-only MCP error。
- 未知 tool：结构化 `unknown_tool` envelope（不是 JSON-RPC protocol error），消息列出可用 tool。
- core 抛出的 `ArleError` 保留原 code（如 `invalid_query`、`work_not_found`、`claim_not_found`、
  `evidence_not_found`、`research_run_not_found`、`budget_exhausted`、`provider_timeout`）。
- `sqlite3.Error` → `database_error`；其他未预期异常 → `internal_error`，二者仍是结构化 envelope。
- `research` 的运行中 budget exhaustion 按 T18 是**成功 package** 的 `data.execution.stop_reason="budget_exhausted"`，
  不是 envelope error；参数越界（如 `max_calls: 1001`）才是结构化参数错误。`extract` 的 `budget_exhausted`
  则沿用 T14 的 envelope error。

## 3. Tools（名称与输入参数）

所有参数都是 JSON object 字段，`additionalProperties:false`。可选字段的默认值写在 `inputSchema` 中；
可空的可选字符串允许省略或 `null`。

| tool | 参数（默认/范围） | 对应 core contract |
|---|---|---|
| `search_papers` | `query`（必填）；`limit` 1–1000，默认 20 | T06 `catalog.search_works` → `{query,limit,total,works}` |
| `search_passages` | `query`（必填）；`k` 1–100，默认 5；`work_id`、`section` 可选 | T12 `retrieval.bm25.search_passages` → 7 字段 hit（不含正文） |
| `get_evidence` | `evidence_id`（必填） | T15 `analysis.verify.get_evidence` → evidence/relations/checks |
| `citation_neighbors` | `openalex_id`（必填）；`direction` forward/backward/both 默认 both；`limit` 1–1000 默认 10；`depth` 只允许 1 | T13 `providers.openalex_citations.citation_neighbors`；可能访问 OpenAlex，不需要 DB |
| `extract` | `question`、`work_id` 必填；`k` 1–100 默认 5；`max_tokens` ≥1 默认 16384；`timeout` >0 默认 30；`max_calls` ≥0 默认 1；`provider` fake/openai-compatible 默认 fake；`model` 可选 | T14 `analysis.extract.extract_claims` + `ExtractionLimits`（不写 DB） |
| `verify_claim` | `request`（T15 请求 **对象**，必填）；`provider` 仅 fake 默认 fake；`model` 可选；`max_tokens` ≥1 默认 16384；`timeout` >0 默认 30 | T15 `validate_verification_request` + `verify_claim` + `VerificationLimits`；写本地 claims/evidence 快照 |
| `compare` | `claim_ids` 非空 string 数组；`question` 非空 | T16 `analysis.compare.compare_claims` → matrix/comparisons/synthesis/markdown |
| `render_citations` | `work_ids` 非空数组（work_id 或 canonical alias）；`style` bibtex/csl-json | T17 `citations.render_citations` → 原 data + warnings |
| `research` | `question` 必填；`max_papers` 1–100 默认 5；`max_calls` 0–1000 默认 8；`max_tokens` ≥1 默认 65536；`max_seconds` >0 默认 120；`k` 1–100 默认 5；`call_timeout` >0 默认 30；`provider`/`model`、`verifier_provider`（仅 fake）/`verifier_model`、`external`（默认 false） | T18 `research.run_research` + `ResearchLimits`；持久化 run/artifacts |
| `get_run` | `run_id` 必填 | T18 `research.get_research_run` → `{run,package,artifacts}`（即 CLI `get-run`） |

`verify_claim.request` 的 JSON Schema 完整描述 T15 请求：四个顶层键（`schema_version`、`work_id`、`claim`、
`evidence`）、claim 的七键与 scope 六维、field 四键、evidence 六键（`content_sha256` 为 64 位小写 hex）。
语义约束（例如 fields evidence_ids 必须是 claim.evidence_ids 的子集）仍由 core `validate_verification_request` 校验。
把它写成对象的原因是禁止 file path：与 CLI 的 `verify-claim --input PATH` 不同，MCP 不接受任何路径。

### 明确的安全/非目标边界

- 没有 tool 接收文件系统路径、目录、glob、命令、shell、URL 抓取、Git ref 或仓库写入目标；测试扫描 schema 的
  所有嵌套属性名，禁止 `path/file/command/shell/repo/cwd/db` 等。
- 没有 ingest/import/register/seed/discover 写仓库的 tool；不自动注册候选、不写 notes/artifacts/papers.md/
  `references/library.bib`，不创建 Git 提交。`verify_claim` 与 `research` 只写显式本地 SQLite（T15/T18 既有表），
  `extract`/`compare`/`render_citations`/`search_*`/`get_*` 不改 DB 业务数据。
- 默认离线：`extract`/`research`/`verify_claim` 默认 fake provider；`research.external=false` 不调用 OpenAlex。
  只有显式 `citation_neighbors`、`provider:"openai-compatible"` 或 `external:true` 才会触网；`provider` 仍是 core 的
  既有名称（读 `ARLE_OPENAI_*` 环境变量，不在错误中回显秘密）。没有新增网络代码。
- 内部实现只调用 core 既有 typed function 并做参数适配；没有重写搜索、抽取、核验、比较、引用或 research 算法。

## 4. 可执行验证（全部离线，临时目录）

```bash
python -m unittest discover -s tests -p "test_arle_mcp.py" -v   # base：schema/错误/envelope；SDK 测试自动 skip
# 安装 optional extra 后，同一命令会运行官方 ClientSession list_tools/call_tool 与真实 stdio JSON-RPC 测试：
python -m pip install -e ".[mcp]"
python -m unittest discover -s tests -p "test_arle_mcp.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

`tests/test_arle_mcp.py` 的覆盖：

- 10 个 tool 的精确名称、closed object `inputSchema`、范围/enum 上限、`outputSchema` envelope、没有 path/command 参数；
- T06 envelope、`schema_version`、`unknown_tool`、`invalid_arguments` 与字段级核心码、`database_not_configured`；
- 临时 DB 上的 search_papers/search_passages/extract/verify_claim/get_evidence/compare/render_citations/research/get_run，
  包括 `extract` 与 `research` 的 budget 结构化结果；
- `citation_neighbors` 用 fake 注入（不联网）并验证参数映射；默认 research 在禁止 `socket.socket` 的测试里离线运行；
- 官方 `mcp.ClientSession` 的 `list_tools` / `call_tool`（in-memory 连接，以及可用时的 stdio 子进程）；
- 直接以 Popen 写 JSON-RPC 行读取 stdout，断言每一行都是 `jsonrpc:"2.0"` 的 MCP 消息（stdout 纯净），并完成
  initialize → tools/list → tools/call；
- 没装 SDK 时 `serve-mcp` 的 T06 `mcp_dependency_missing` envelope（不创建 DB）。

独立客户端 demo（安装 `[mcp]` 后）：用 official SDK 的 `StdioServerParameters(command=sys.executable,
args=["-m","arle","--db",DB,"serve-mcp"])` + `mcp.client.stdio.stdio_client` + `ClientSession`，
`await session.initialize(); await session.list_tools(); await session.call_tool("search_papers", {"query":"..."})`。
`structuredContent` 即 T06 envelope。`tests/test_arle_mcp.py` 的 `McpStdioClientTests` 是可执行的同一流程。

## 5. 已知边界与未测项

- 本机 Windows 受限 token 下，官方 `mcp.client.stdio.stdio_client` 的 asyncio overlapped pipe 创建报 `WinError 5`，
  该条 SDK 子进程测试会 skip；同一测试类用官方 ClientSession 的 in-memory 连接覆盖 list_tools/call_tool，
  并用 Popen 的真实 stdio JSON-RPC 测试覆盖真实子进程协议。CI 的 Linux 上 stdio_client 测试会运行（本票未在本机实机通过它）。
- 没有 live OpenAlex / 真实 OpenAI-compatible / 付费模型测试；测试全部用 fake provider 或注入 transport。
- 没有 MCP resources/prompts、HTTP/SSE transport、认证、任务队列或取消协议；仅 stdio。
- Python MCP SDK 版本范围固定 `mcp>=1.30,<2`；未验证 2.x。依赖缺失时给出安装提示与结构化错误，不提供降级 server。
- 每个 tool 的 data 形状沿用对应 T06–T18 contract，不新增独立 OpenAPI/SDK schema；`data` 在 outputSchema 中为开放对象。
