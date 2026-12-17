# ARLE OpenAlex 发现契约（T08）

本文档记录 T08 在 T06 共享契约（见 `docs/arle-contract.md`）之上新增的只读发现命令 `arle discover`。
它复用 T06 的 JSON envelope、`arle.commands` 自动发现和错误形状；不新增集中的命令注册表，不需要也不创建本地数据库。

## 范围与非目标

`arle discover` 只做一次 OpenAlex `GET /works` 元数据查询，返回可审计的候选。它**不**：

- 注册候选、写 `inbox.md`/`papers.md`/笔记/BibTeX 或修改 Git；
- 打开、创建或迁移任何 SQLite 数据库（全局 `--db` / `ARLE_DB` 对 discover 不生效，也不会被创建）；
- 下载全文、抓取 `oa_url`、拉取摘要/引用邻域或做多来源融合。

它是 T08 的独立纵切；T09 可消费本命令的候选 JSON，T13 可复用这里的可注入 transport 约定。

## 命令与选项

```bash
python -m arle discover --query "agent memory" --limit 20
python -m arle discover --query "agent memory" --limit 20 --filter "publication_year:ge:2020,is_oa:true"
arle discover --query "agent memory" --limit 20    # 安装后等价入口
```

- `--query` 必填；去首尾空白后非空。发送为 OpenAlex 的 `search` 参数。
- `--limit` 默认 20，整数范围 1–200（OpenAlex `per_page` 上限 200）；发送为 `per_page`。
  `--limit 20` 之外的越界值返回 `invalid_limit`；非整数由 argparse 返回 `usage_error`。
- `--filter` 可选；去空白后非空时原样发送为 OpenAlex `filter` 表达式；空串返回 `invalid_filter`。
- 没有 `--api-key` 选项：密钥只从环境变量 `ARLE_OPENALEX_API_KEY` 读取。
- 命令不需要 `--db`/`ARLE_DB`；没有 database_not_configured 失败模式，也没有数据库副作用。

请求形状：

```text
GET https://api.openalex.org/works?search=<query>&per_page=<limit>[&filter=<filter>]
Accept: application/json
User-Agent: arle-discover/0.1.0
Authorization: Bearer <ARLE_OPENALEX_API_KEY>   # 仅当密钥非空
```

密钥只放在 Authorization 头里，不出现在 URL、日志、错误消息或 envelope 中。

## 成功 envelope 的 `data`

```json
{
  "provider": "openalex",
  "query": "agent memory",
  "limit": 20,
  "filter": null,
  "retrieved_at": "2026-12-18T04:05:06Z",
  "total": 2,
  "upstream_total": 137,
  "candidates": [
    {
      "source": "openalex",
      "source_id": "W2741809807",
      "title": "Example Work",
      "year": 2024,
      "doi": "10.1000/example",
      "openalex_id": "W2741809807",
      "oa_url": "https://example.org/open-access",
      "query": "agent memory",
      "retrieved_at": "2026-12-18T04:05:06Z"
    }
  ]
}
```

顶层字段：

| 字段 | 说明 |
|---|---|
| `provider` | 固定 `"openalex"`。 |
| `query` | 去首尾空白后的实际检索词；与候选中的 `query` 一致。 |
| `limit` | 本次请求的 `per_page`。 |
| `filter` | 发送的 OpenAlex filter 表达式；未给时为 `null`。 |
| `retrieved_at` | UTC 时间，格式 `YYYY-MM-DDTHH:MM:SSZ`；同一次响应的候选共享该值。 |
| `total` | 本次响应中按 alias 去重后实际返回的候选数（`len(candidates)`）。 |
| `upstream_total` | OpenAlex `meta.count`（上游匹配总数）；缺失或非整数时为 `null`。它不等于本次返回数。 |
| `candidates` | 候选数组，保持 OpenAlex 默认相关性顺序；重复项保留首个（排名靠前）出现。 |

`WorkCandidate` 的字段与顺序固定为：
`source, source_id, title, year, doi, openalex_id, oa_url, query, retrieved_at`。

| 字段 | 说明 |
|---|---|
| `source` | `"openalex"`。 |
| `source_id` | provider 内的 Work 标识；本 provider 为短式 OpenAlex ID，与 `openalex_id` 相同，例如 `W2741809807`。 |
| `openalex_id` | 从 OpenAlex 的 `id` URL 取出的短式 `W...` ID。 |
| `title` | 去除首尾空白后的标题；缺失时尝试 `display_name`，仍缺失则为空串（下游注册必须自行拒绝缺标题，不能猜）。 |
| `year` | `publication_year` 整数，否则 `null`。 |
| `doi` | 去掉 `https://doi.org/` 等前缀后的裸 DOI，保留来源大小写；缺失为 `null`。 |
| `oa_url` | OpenAlex `open_access.oa_url`，仅作为元数据返回，**从不请求该 URL**；缺失为 `null`。 |
| `query` / `retrieved_at` | 该候选所属检索的可追溯 query 与 UTC 获取时间。 |

### alias 规范去重

去重只使用 T06 的 `canonical_alias`（去空白、折叠空白、Unicode `casefold`）作用于两个候选 alias：
`openalex:<openalex_id>` 与 `doi:<裸 DOI>`。任一 alias 已出现在更早的候选中就跳过当前候选，因此：

- 同 DOI 但 URL 前缀/大小写不同的重复项合并为排名靠前的一条；
- 同 OpenAlex ID 的重复项合并；
- **标题相同不是身份**，不会据此合并；
- 没有 DOI 的候选仍以 `openalex:<id>` 参与去重。

## 重试、超时与错误

- 每次请求 timeout 为 10 秒（`DEFAULT_TIMEOUT_SECONDS = 10.0`）。超时不重试。
- 仅对 HTTP 429 或 5xx 自动重试，**最多 2 次**（共至多 3 次尝试）。其他非 200 响应立即失败。
- `Retry-After`（数字秒或 HTTP-date）解析后最多等待 30 秒（`MAX_RETRY_AFTER_SECONDS = 30.0`）；
  缺失/非法时使用 0.5s、1.0s 的有界退避。测试注入 `sleep`，不会真实等待。
- 网络超时、连接失败、无效 JSON 和坏响应形状不重试。

失败时仍是 T06 envelope：`data: null`、`errors` 非空、退出码 1。错误码：

| code | 含义 |
|---|---|
| `invalid_query` | query 去空白后为空。 |
| `invalid_limit` | limit 不是 1–200 的整数（bool 也算非法）。 |
| `invalid_filter` | 给了 filter 但去空白后为空。 |
| `openalex_timeout` | 请求或读取在 timeout 内未完成。 |
| `openalex_http_error` | 非 200 HTTP 响应（重试用尽或不可重试）。 |
| `openalex_unreachable` | urllib 非超时的网络错误。 |
| `openalex_invalid_json` | 响应体不是合法 JSON。 |
| `openalex_invalid_response` | JSON 顶层/`results`/候选形状不符合预期。 |
| `usage_error` | argparse 级坏参数或缺 `--query`。 |

## 可测试的注入接口

```python
from arle.providers.openalex import discover_works, default_transport

result = discover_works(
    "agent memory",
    limit=20,
    # transport=my_transport,  # callable(request, timeout=...) -> response-like
    # sleep=lambda seconds: None,
    # now=lambda: datetime.now(timezone.utc),
)
data = result.to_dict()
```

- `transport(request, timeout=...)` 返回带 `status`（或 `getcode()`）、`headers`、`read()`、`close()` 的响应对象；
  也可抛出 `urllib.error.HTTPError` / `URLError` / `TimeoutError`。
- 生产默认 `default_transport` 只是 `urllib.request.urlopen(request, timeout=timeout)`；
  测试通过注入 fake transport（或 patch `arle.providers.openalex.default_transport`）离线执行。
- 可注入 `api_key`（显式参数优先于 `environ`/`os.environ` 的 `ARLE_OPENALEX_API_KEY`）、`sleep`、`now` 以便确定性测试。
- 返回冻结 dataclass：`DiscoveryResult.to_dict()`、`WorkCandidate.to_dict()` 的字段顺序与上文一致。

## 验证命令（离线）

```bash
python -m unittest discover -s tests -p "test_arle_discover.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

`tests/test_arle_discover.py` 全部使用注入的 fake urllib transport：覆盖 200、429、500、无效 JSON、timeout、空结果、重复 DOI/OpenAlex alias、limit/query/filter 校验、API key 日志脱敏和 CLI 的 envelope/无数据库副作用。CI 不联网。

### 可选 live smoke（未运行）

以下是对真实 OpenAlex 的手工 smoke，仅作为可选项；**本票交付没有运行它，也不宣称其成功**。它不属于自动测试。

```bash
# not_run: optional manual live smoke, not executed for T08 evidence.
# ARLE_OPENALEX_API_KEY is optional; keep it in the environment, never on argv.
python -m arle discover --query "agent memory evaluation" --limit 5
```

## 已知边界与未测项

- 仅第一页：不实现 cursor/分页、排序选择或跨来源融合；`limit` 上限 200 来自 `per_page`。
- 只保留最小审计元数据：不返回摘要、作者、机构、引用数或全文；不请求 `oa_url`。
- 去重 alias 仅 DOI 与 OpenAlex ID（不含 PMID/MAG 等），依赖 T06 canonical_alias；不保证跨 provider 的全局去重。
- 未运行真实 OpenAlex live smoke（标记 not_run）；未实机验证 Windows/Python 3.12 之外的运行时。
- `total` 是本次去重后实际返回数；上游匹配总览看 `upstream_total`（OpenAlex `meta.count`）。
