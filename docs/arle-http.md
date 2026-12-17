# ARLE 版本化本地 HTTP API（T19）

本文档固定 T19 的 `serve-http` 命令、`/openapi.json` 契约、v1 路由、请求体边界与错误语义。
它在 [T06 envelope 契约](arle-contract.md)、[T15 verify-claim](arle-verify.md) 和
[T18 evidence package](arle-research.md) 之上只做协议适配，不新增领域逻辑、migration 或数据库。

范围：标准库 `ThreadingHTTPServer`，默认只绑定 `127.0.0.1`，同步调用既有
search-papers、search-passages、verify-claim 和 research，并读取已持久化 run。
非目标：公网部署、鉴权/TLS、异步任务、取消/重试/恢复、流式输出、任意文件路径或 provider 选择、
外部网络/真实模型调用，以及 Git/人工笔记写入。

## 1. 启动

```bash
python -m pip install -e .     # ARLE 包；只用标准库，无需额外依赖
python -m arle --db /path/outside/repo/arle.sqlite serve-http \
  --host 127.0.0.1 --port 8765
```

- `--db PATH` 沿用 T06，必须放在子命令之前；也可用 `ARLE_DB`。数据库必须位于 Git 工作树外，
  路径在启动时解析为绝对路径，所有请求共享这个显式本地 DB，请求体不能提供数据库/文件路径。
- `--host` 默认 `127.0.0.1`，`--port` 默认 `8765`；`--port 0` 由系统选择临时 loopback 端口。
- 非 loopback 地址（`0.0.0.0`、`192.0.2.10`、域名等）默认拒绝，错误码 `invalid_host`。
  只有显式加 `--allow-non-loopback` 才允许绑定；API 本身没有鉴权或 TLS，不应公开暴露。
- 启动成功后在 stderr 打印实际监听地址；`serve-http` 阻塞在 `serve_forever`。
  Ctrl-C 会关闭服务器和监听 socket，并在退出时返回一个普通 T06 success envelope
  `{"host": ..., "port": ...}`（只有这一条 stdout JSON）。绑定前的参数/DB 错误返回 T06 error envelope、退出码 1。
- 命令通过 `arle.commands` 自动发现，新增模块为 `src/arle/commands/serve_http.py`；
  HTTP 实现位于 `src/arle/api/http.py`。
- 测试不启动 CLI 长进程，而是直接 `create_server(...)` + 临时 loopback 端口线程。

## 2. 路由与响应

| 方法与路径 | 请求体/参数 | 成功 `data` |
|---|---|---|
| `POST /search-papers` | `{"query": "...", "limit": 20}`，limit 可选 | 与 CLI `search-papers` 的 `data` 相同 |
| `POST /search-passages` | `{"query": "...", "k": 5, "work_id": null, "section": null}` | 与 CLI `search-passages` 的 `data` 相同 |
| `POST /verify-claim` | `{"request": <T15 request>, "max_tokens": 16384, "timeout": 30}` | 与 CLI `verify-claim` 的 `data` 相同 |
| `POST /research` | `{"question": "...", "max_papers": 5, ...}` | 与 CLI `research` 的 `data`（完整 evidence package）相同 |
| `GET /runs/{id}` | 路径中的不透明 `run_id` | 与 CLI `get-research-run` / `get-run` 的 `data` 相同 |
| `GET /openapi.json` | 无 | 原始 OpenAPI 3.1 文档本身（**不**包 T06 envelope） |

除 `GET /openapi.json` 外，成功与失败都是 T06 envelope，四个顶层键始终存在且顺序一致：

```json
{"schema_version":"1.0","data":null,"warnings":[],"errors":[]}
```

成功 HTTP 200：`errors == []`，`data` 是上表的对象，`warnings` 为 T15/T18 产生的诊断列表。
失败：`data == null`，`errors` 至少一项且每项恰好 `{code, message}`。所有响应都是
`Content-Type: application/json; charset=utf-8`，附带 `X-ARLE-API-Version: v1`、
`Cache-Control: no-store`、`X-Content-Type-Options: nosniff`，并带准确 `Content-Length`。

### 状态与错误码

| HTTP | 稳定错误码（主） | 场景 |
|---|---|---|
| 200 | — | 成功；预算耗尽/provider 失败仍是 200，写在 package 的 `execution.stop_reason` 中（同 CLI research） |
| 400 | core 的稳定客户端校验码（白名单） | `invalid_query`、`invalid_limit`、`invalid_k`、`invalid_work_id`、`invalid_section`、`invalid_verification_request`、`invalid_question`、`invalid_max_papers`、`invalid_max_calls`、`invalid_max_tokens`、`invalid_max_seconds`、`invalid_timeout`、`invalid_request` |
| 400 | `invalid_json`、`invalid_request`、`invalid_content_length`、`incomplete_body` | JSON 语法/UTF-8/重复 key/非法常量失败；顶层不是 JSON object；未知字段；不支持的 query string / absolute-form；非法 Content-Length |
| 403 | `invalid_host` | loopback 绑定时缺/重复 Host，Host 不是 localhost 或 loopback IP literal，或端口不等于实际监听端口 |
| 404 | `not_found` | 未知路由、非法的 run 路径段（编码斜杠/反斜杠/NUL、`..` 等） |
| 404 | `research_run_not_found`、`work_not_found` | run_id 不存在；verify request 引用不存在的 Work |
| 405 | `method_not_allowed` | 路由存在但方法不对，响应带 `Allow` 头 |
| 411 | `length_required` | POST 没有 `Content-Length` |
| 413 | `payload_too_large` | JSON 请求体超过 1,048,576 字节（含恰为 1 MiB 合法） |
| 415 | `unsupported_media_type` | POST 的 Content-Type 不是恰好一个 `application/json`（允许 charset 等参数） |
| 500 | `database_error`、`migration_error`、`research_run_corrupt`、`internal_error` 等 | 核心抛出的服务端 ArleError（保留原 code）、SQLite 错误或未预期异常。仍为 T06 envelope，不暴露堆栈 |

只有上表白名单里的核心客户端校验码映射为 400；核心抛出的 `database_error`、`research_run_corrupt`、`migration_error` 或其它未知 ArleError 一律映射 500（保留 code/message），不会伪装成 HTTP 400。

`GET /openapi.json` 自身被错误调用（如 query string、错误方法）同样返回上述 T06 error envelope；
只有它成功时的 200 是原始 OpenAPI 文档。

## 3. 请求契约（严格字段）

所有 POST 请求体必须是一个 JSON object，**只能**含该端点列出的字段；任何未知字段都返回
400 `invalid_request`。请求不能携带 `db`、`path`、`input`、`file`、`provider`、`model`、
`external` 等路径/provider/执行选择。所有 POST 必须带恰好一个 `Content-Type: application/json`
（可有 charset 等参数，media type 大小写不敏感）；缺失、`text/plain`、表单类型、`+json` 子类型或
重复 Content-Type 都返回 415 `unsupported_media_type`。服务只接受 JSON body，任何 query string
（包括空 `?`）、fragment、absolute-form request-target 和 `//` protocol-relative target 都返回
400 `invalid_request`（不存在的“路径参数”不会被解释）。所有数字必须是 JSON 中对应的
number/integer，`true/false` 不接受为整数。

### 安全边界（Host 与 Content-Type）

- **DNS rebinding 防线**：loopback 绑定（默认）下，每个请求必须恰有一个 `Host`，其 hostname 必须是
  `localhost` 或 loopback IP literal（如 `127.0.0.1`、`[::1]`），且端口必须等于实际监听端口
  （仅实际端口为 80 时可省略端口）。任意域名（`evil.example:9999`）、错误端口、缺失/重复 Host
  都返回 403 `invalid_host`。浏览器即使通过 DNS rebinding 连到 loopback，也不能以攻击者域名作为
  Host 读取响应。`--allow-non-loopback` 的显式 opt-in 禁用该 loopback authority 限制（该模式本身
  没有鉴权/TLS，不是安全边界）。
- **simple/no-cors CSRF 防线**：强制 `application/json` 后，跨源浏览器 fetch 必须经过 CORS 预检，
  而本服务不返回任何 CORS 允许头（也没有凭证）；`text/plain`、`application/x-www-form-urlencoded`
  等 simple POST 在解析 body/执行任何写库、verify 或 research 前即 415 拒绝。
- 请求行只接受 origin-form path（以单个 `/` 开头）。absolute-form（`http://host/path`）与
  `//host/path` 会返回 400，避免被当作代理请求或与 authority 解析产生歧义。

### POST /search-papers

```json
{"query": "agent", "limit": 20}
```

`query` 必填、去空白后非空（否则 `invalid_query`）；`limit` 可选，默认 20，范围 1–1000
（否则 `invalid_limit`）。返回 `{query, limit, total, works}`，`works` 为 T06 Work 五字段列表。

### POST /search-passages

```json
{"query": "accuracy", "k": 5, "work_id": null, "section": null}
```

`query` 必填；`k` 默认 5、1–100；`work_id`/`section` 可省略或为 null，否则必须是去空白后
非空的字符串。返回 `{query, k, work_id, section, total, results}`，`results` 是 T12 的 7 字段
passage hit（`work_id, version_id, passage_id, section, ordinal, locator, score`）。

### POST /verify-claim

```json
{
  "request": {
    "schema_version": "1.0",
    "work_id": "…",
    "claim": {"claim_id": "c1", "kind": "author_report", "proposition": "…",
      "scope": {"model": null, "dataset": null, "split": null, "metric": null, "unit": null, "budget": null},
      "fields": [], "evidence_ids": [], "assessment": "unverified"},
    "evidence": [
      {"evidence_id": "…", "work_id": "…", "version_id": "…", "locator": {},
       "content_sha256": "<64 hex>", "access_status": "accessible"}
    ]
  },
  "max_tokens": 16384,
  "timeout": 30
}
```

`request` 必填，其对象与 CLI 的 `verify-claim --input PATH` 文件**完全相同**（T15 的
`schema_version` = `"1.0"`，恰好 `schema_version, work_id, claim, evidence` 四键，claim/evidence
细节按 T15 严格校验）；HTTP 只是把文件的读取替换为内联 JSON，不接受路径。
`max_tokens` 默认 16384、正整数；`timeout` 默认 30 秒、有限且 > 0；违反分别和 CLI 一样给出
`invalid_max_tokens` / `invalid_timeout`。provider 固定为离线 `fake`（T15 拒答基线），没有
provider/model 选项。成功 `data` 为 `{claim, evidence, checks}`（与 CLI verify-claim 相同），
并持久化到既有 T15 表；`warnings` 原样返回。

### POST /research

```json
{
  "question": "What accuracy does SyntheticLM report on the MiniBench test split?",
  "max_papers": 5,
  "max_calls": 8,
  "max_tokens": 65536,
  "max_seconds": 120.0,
  "k": 5,
  "call_timeout": 30.0
}
```

`question` 必填；其余均可选，默认/范围与 CLI `research` 一致：`max_papers` 默认 5（1–100）、
`max_calls` 默认 8（0–1000）、`max_tokens` 默认 65536（正整数）、`max_seconds` 默认 120
（有限 >0）、`k` 默认 5（1–100）、`call_timeout` 默认 30 秒（有限 >0，写到 evidence package 的
`execution.budgets.call_timeout_seconds`）。参数错误分别给 `invalid_question`、
`invalid_max_papers`、`invalid_max_calls`、`invalid_max_tokens`、`invalid_max_seconds`、
`invalid_k`、`invalid_timeout`（HTTP 400）。

初版 `research` 是**同步**的：连接保持到完整 evidence package 生成并持久化后，响应 HTTP 200
的 `data` 就是该 package（同 CLI research `data`）；预算/停止原因/计费字段都在
`execution.budgets`、`execution.usage`、`execution.stop_reason` 中。运行期 `budget_exhausted`、
`provider_error`、`insufficient_evidence` 不是 HTTP/envelope 错误，仍是 200，同 T18。
HTTP API **固定** `external=false`，且不提供 provider/model 参数：extractor 与 verifier 都使用
确定性离线 fake provider，因此不会因请求开启 OpenAlex/真实模型；内部 HTTP 客户端不能通过
body 选择 provider 或模型。package 的 run_id 随后可用于 `GET /runs/{id}`。

### GET /runs/{id}

`run_id` 是 `POST /research` package 中的不透明字符串，只在 SQLite 的 research 表按参数查询；
从不映射为文件路径。返回与 CLI `get-research-run` / `get-run` 完全相同的
`{run, package, artifacts}`。百分号解码后含 `/`、`\\`、NUL，或者为空、`.`、`..` 的路径段
返回 404 `not_found`。未知但形式合法的 id 返回 404 `research_run_not_found`。

### GET /openapi.json

返回模块级常量 `arle.api.http.OPENAPI_DOCUMENT` 的固定、逐字节稳定的 OpenAPI 3.1.0 JSON
（`info.version` = `1.0.0`）；不带动态 host/port 或 `servers` 列表。顶层扩展：

- `x-arle-api-version: "v1"`
- `x-arle-default-host: "127.0.0.1"`
- `x-arle-required-post-content-type: "application/json"`
- `x-arle-loopback-host-names: ["localhost", "127.0.0.0/8", "::1"]`
- `x-arle-max-body-bytes: 1048576`
- `x-arle-synchronous-research: true`

`paths` 恰好是上表六个 route，所有组件 `$ref` 可解析。文档声明请求/成功 data 的 schema、
`additionalProperties: false` 与默认值；POST response 声明 400/403/405/411/413/415/500
（verify-claim 另有 404），GET 声明 403 等实际状态。`CheckRecord.evidence_id` 必填但为
`["string", "null"]`：T15 claim 级检查（numeric/scope）正常返回 null，不能把它写成必填 string。
测试用真实 `/verify-claim` 响应对 `OPENAPI_DOCUMENT` 做递归 schema 校验（含该 null 的 claim 级
check）；复杂 T18 package/T15 result 在 OpenAPI 中固定顶层必需字段和基元类型，逐字段语义仍以各自
票的契约为准。

## 4. 请求体、连接与线程边界

- 整个 HTTP request body 上限 **1,048,576 字节 = 1 MiB**（含等号）。声明/实际超过时返回
  413 `payload_too_large` T06 error envelope，并关闭该连接；恰好 1 MiB 的合法 JSON 可成功。
  为避免 Windows 在客户端尚未读完响应时重置连接，服务器在关闭前最多丢弃 16 MiB 未读 body
  以便普通客户端能读到 413；这不改变 1 MiB 的 JSON 接受上限。
- 缺少 `Content-Length` → 411；非 ASCII 十进制（如 `abc`、`-1`、`+5`、`²`）、超过 20 位数字、
  多余/逗号合并的 Content-Length → 400 `invalid_content_length`（所有 int 转换都受保护，不会抛
  ValueError 后无 envelope 地断连）；`Transfer-Encoding` 非 identity → 400 `invalid_request`；
  短于声明 → 400 `incomplete_body`。JSON 必须是 UTF-8（允许 BOM）、恰为 object、无重复 key、
  无 NaN/Infinity。
- 每个请求通过 T06 `use_database` 在新线程中打开自己的 SQLite connection，并在请求结束时关闭
  （`ThreadingHTTPServer` 不跨线程共享 connection）。`create_server` 启动前按 T06 解析 `--db` 路径并应用
  待执行 migration。写端点（verify-claim、research）用服务器内的一把进程内锁串行化，读端点各自
  使用自己的 connection；这避免 SQLite 写竞争，同时保留读取并发。锁不是跨进程分布式锁。
- `ThreadingHTTPServer.daemon_threads = True`；`shutdown()` 后 `server_close()` 关闭并释放
  loopback 监听 socket，`serve_forever` 线程可 join，`--port 0` 的临时端口可再次绑定。
  处理器的 socket idle timeout 为 30 秒（只约束连接读写，不截断已经开始的同步 research 计算；
  同步计算自身由 `max_seconds` 预算约束）。
- 默认绑定仅 `127.0.0.1`。若显式 `--allow-non-loopback`，没有鉴权/TLS/CORS/限流：只应在明确可信
  的本地/隔离网络使用；不要将本机端口映射到公网。不使用请求日志，不记录 body 或凭据。

## 5. 可执行验证与演示

```bash
python -m pip install -e .
python -m unittest discover -s tests -p "test_arle_http.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

`tests/test_arle_http.py` 只使用系统临时目录中的合成 fixture/DB 和真实 TCP loopback
临时端口（`port=0`）；不联网、不调用模型。它覆盖：

- 四个 POST 成功路径和 `GET /runs/{id}`；成功 envelope 键、`schema_version` 与 CLI
  search-papers / search-passages / verify-claim / get-research-run 的直接逐对象相等，以及
  `/research` 与 T18 package 顶层顺序/预算字段一致；
- 用真实 `/verify-claim`（含 `evidence_id: null` 的 claim 级 check）等 5 个成功响应和 400 error
  对 `OPENAPI_DOCUMENT` 做递归 schema 校验；CheckRecord.evidence_id 必填且 nullable；
- `GET /openapi.json` 的固定值、六个 path、refs 可解析、默认 host/上限扩展、完整状态码集合和
  重复请求逐字节一致；
- 400（坏 JSON、非 object、重复 key、NaN、所有核心校验码）、403 `invalid_host`、
  404（未知路由/run）、405 + Allow、411/413 边界（恰好 1 MiB 成功、1 MiB+1 与更大的 2/4 MiB
  得到 413）、415 Content-Type、非法/超长 Content-Length（非 ASCII digits、5000 位、重复/逗号）、
  500 envelope；核心抛出的 `database_error`（真实 INSERT trigger）与 `research_run_corrupt`
  （真实 corrupt artifact）映射 500 而非 400；未知 core ArleError 也映射 500；
- loopback Host authority allowlist（`localhost`、127/8、`[::1]` + 实际端口；缺/重复/wrong port/
  `evil.example` 拒绝）；POST 强制 `application/json`（文本、表单、子类型、缺失/重复拒绝）；
  absolute-form、`//` target、空 `?` 拒绝；
- 无路径越权（`..`、编码斜杠/反斜杠、NUL、绝对路径形式）；请求体拒绝 `db/path/input/file/
  provider/model/external`；query string 不被当作参数；
- 非 loopback host 默认拒绝；CLI 参数发现与默认值；并发读、并发写两请求都成功且各自 run 持久化；
  shutdown/server_close 后线程结束、监听 socket fileno 为 -1。

手工 demo（另一个终端）：

```bash
# 终端 A：先按 T18 的 demo seed/ingest 一个仓库外临时 DB，然后启动
python -m arle --db "$TMP/arle.sqlite" serve-http --host 127.0.0.1 --port 8765

# 终端 B：读取固定 OpenAPI，调用搜索，再同步发起 research
curl -s http://127.0.0.1:8765/openapi.json
curl -s -X POST http://127.0.0.1:8765/search-papers \
  -H "Content-Type: application/json" -d '{"query":"Synthetic","limit":5}'
curl -s -X POST http://127.0.0.1:8765/research \
  -H "Content-Type: application/json" \
  -d '{"question":"What accuracy does SyntheticLM report on the MiniBench test split?","max_papers":2,"max_calls":4,"max_seconds":30,"k":2,"call_timeout":5}'
# 复制上一步 data.run_id，再读：
curl -s http://127.0.0.1:8765/runs/<RUN_ID>
```

## 6. 已知边界与未测项

- 同步 research 会阻塞请求线程；没有异步 job、取消、断点恢复、队列表或 streaming；客户端断连不会
  取消已在进行的预算内 pipeline。
- 没有鉴权、TLS、CORS、限流或公网硬化；默认依赖 loopback。loopback 绑定下强制 loopback Host
  authority 与实际端口、POST JSON Content-Type，以缓解 DNS rebinding 与 simple/no-cors CSRF；
  `--allow-non-loopback` 是显式选择，会跳过 loopback Host allowlist，且不是安全边界。Host 校验
  只保护 loopback 模式，不能防同机恶意进程。没有做多进程/多服务器并发测试，写锁只覆盖单进程内
  的 HTTP 请求。
- HTTP API 只暴露离线 fake extractor/verifier 且 external 固定 false；没有真实模型/网络 live smoke
  （not_run）。T15 的 offline fake verifier 对语义证据总拒答（insufficient），这是保守基线，不是质量判断。
- OpenAPI 固定了路径、请求字段、错误 envelope 和顶层 data 结构；T14/T15/T18 的复杂嵌套对象的逐
  字段语义不在 OpenAPI 里重复完整展开（以各自文档/测试为准）。
- 没有大规模性能/负载、慢客户端/恶意请求压力、TLS 终止或反向代理测试；只在 Windows + Python 3.12
  实机跑过，CI 用同一套 unittest 在 Linux 上跑。
- 未修改任何现有 migration、paper 状态、笔记或 artifacts；没有新增数据库表/索引。