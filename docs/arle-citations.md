# ARLE OpenAlex 引用邻域契约（T13）

本文档记录 T13 在 T06 共享契约（[arle-contract.md](arle-contract.md)）与 T08 OpenAlex 发现
（[arle-discover.md](arle-discover.md)）之上新增的只读命令 `arle citation-neighbors`。
它复用 T06 的 JSON envelope 与 `arle.commands` 自动发现，复用 T08 的 OpenAlex transport、重试、
超时、API key 约定和错误码；不新增 migration，不需要也不创建本地数据库。

## 范围与非目标

`arle citation-neighbors --openalex-id W... --direction both --limit 10` 返回种子 Work 的
一跳（depth=1）有来源引用边。

- `forward`：`GET https://api.openalex.org/works/{openalex_id}`，读取该 Work 的
  `referenced_works`。边为 `seed -> referenced`，即种子 Work 引用这些 Work。
- `backward`：`GET https://api.openalex.org/works?filter=cites:{openalex_id}`，
  返回引用种子 Work 的 Work。边为 `citing -> seed`。
- `both`：两种方向都查询，合并为一个共享 `limit` 的边列表（见下文）。
- 每条边的 `relation` 恒为 `"cites"`；`provider` 恒为 `"openalex"`。

该命令**不**：

- 打开、创建或迁移任何 SQLite 数据库；`--db` / `ARLE_DB` 对它不生效，也没有
  `database_not_configured` 失败模式；
- 递归展开多跳引用（`depth` 只接受 1）；
- 返回引用语境（citation context）或 `supporting` / `contrasting` 等引用态度分类；
  citation edge 本身不表示一篇论文支持、反驳或实质性使用另一篇论文的任何主张；
- 下载全文、抓取 `oa_url`、请求摘要或作者；
- 注册候选、写 `inbox.md` / `papers.md` / 笔记 / BibTeX 或修改 Git 文件。

## 命令与选项

```bash
python -m arle citation-neighbors --openalex-id W2741809807 --direction both --limit 10
python -m arle citation-neighbors --openalex-id https://openalex.org/W2741809807 --direction forward
python -m arle citation-neighbors --openalex-id openalex:w2741809807 --direction backward --limit 250
arle citation-neighbors --openalex-id W2741809807 --direction both --limit 10   # 安装后等价入口
```

- `--openalex-id` 必填。接受短式 `W123` / `w123`、`openalex:W123`、
  `https://openalex.org/W123`、`https://openalex.org/works/W123` 和
  `https://api.openalex.org/works/W123`（host 只允许 `openalex.org`、`www.openalex.org`、
  `api.openalex.org`；尾斜线、query、fragment 忽略）。输出与请求中的种子 id 统一为大写短式
  `W123`。其他形式返回 `invalid_openalex_id`。
- `--direction`：`forward`、`backward`、`both` 之一，默认 `both`；去首尾空白并
  casefold 后匹配。其他值返回 `invalid_direction`。
- `--limit`：整数，默认 10，范围 1–1000。它是**本次调用返回的边总数上限**（`both` 的
  两个方向共享同一个上限）。越界或非整数（argparse 级）分别返回 `invalid_limit` 或
  `usage_error`。
- `--depth`：整数，默认 1；只接受 1。其它值返回 `invalid_depth`（本票固定 depth=1）。
- 没有 `--api-key` 选项：密钥只从环境变量 `ARLE_OPENALEX_API_KEY` 读取，放在
  `Authorization: Bearer ...` 头里，不出现在 URL、日志、错误消息或 envelope 中。

## 请求形状

所有请求都是 GET，带 `Accept: application/json` 和 T08 的 `User-Agent`；仅当密钥非空时带
Authorization 头。超时、重试与响应校验完全沿用 T08 的 `_request_works` 实现。

### forward

```text
GET https://api.openalex.org/works/W2741809807
```

只发一次请求，读取顶层 JSON 对象的 `referenced_works`：

- `referenced_works` 必须是数组（可以是空数组 `[]` → 成功返回 0 条边）；缺失或非数组
  返回 `openalex_invalid_response`。
- 数组每项是一个 OpenAlex work URL 或短式 id，统一归一为短式 `W...` 后成为
  `to_work_external_id`；`from_work_external_id` 是种子 id。
- `referenced_works` 是单个 Work 的完整数组，不再分页。先按 alias 去重，再按数组顺序保留前
  `limit` 个不同的边；如果去重后的引用数大于 `limit`，`truncated` 为 `true`。

### backward

```text
GET https://api.openalex.org/works?filter=cites%3AW2741809807&per_page=200&page=1
```

- `filter=cites:<种子短 id>`；`per_page = min(limit, 200)`（OpenAlex 的每页上限）；
  `page` 从 1 开始递增。
- 响应 `results` 必须是数组（空数组 → 成功 0 条边）；每个结果是对象且其 `id` 可归一为
  OpenAlex 短 id。该 id 是 `from_work_external_id`，`to_work_external_id` 是种子 id。
- 满足任一条件即停止翻页：去重后的 backward 边数达到 `limit`；本页结果数少于
  `per_page`；`meta.count` 是整数且 `page * per_page >= meta.count`；或达到页数安全上限
  `MAX_PAGES = 100`。`meta.count` 缺失或不是整数时忽略它，仍按结果数和页数上限继续。
- 跨页按 edge 键去重；重复的 citing work 只保留首次出现的边，不占用 `limit` 名额。

### both

- 先请求 forward，再按需翻页请求 backward；两个方向各收集至多 `limit` 条去重后的边。
- 合并顺序为 round-robin：`forward[0], backward[0], forward[1], backward[1], ...`；
  合并时再次跨方向去重（例如自引 `seed -> seed` 同时在两边出现时只保留一条）。
- 合并后的候选超过全局 `limit` 时截断到前 `limit` 条；因此两个方向共享同一个 `limit`，
  不会出现 forward 单独占满全部名额而 backward 没有机会的情况。
- `truncated` 在任一方向已截断、或合并后的候选数超过 `limit` 时为 `true`。

### 去重与 alias 兼容

- 响应中的 OpenAlex id 无论以 URL、大小写或尾斜线形式出现，都先归一为短式大写 `W...`。
- edge 键使用 T06 `canonical_alias ("openalex:" + id)` 的 `(from, to)` 对（`relation` 与
  `provider` 在本次响应中恒定）。同一键的重复边只保留首次出现：forward 取数组顺序，backward
  取页码顺序与页内 result 顺序，`both` 取 round-robin 合并后的首次出现。
- alias 去重不按标题、DOI 或本地 Work id 合并；本命令不读取本地目录。

## 成功 envelope 的 `data`

```json
{
  "provider": "openalex",
  "openalex_id": "W2741809807",
  "direction": "both",
  "depth": 1,
  "limit": 10,
  "retrieved_at": "2026-12-18T04:05:06Z",
  "total": 2,
  "truncated": false,
  "edges": [
    {
      "from_work_external_id": "W2741809807",
      "to_work_external_id": "W1000000001",
      "relation": "cites",
      "provider": "openalex",
      "retrieved_at": "2026-12-18T04:05:06Z"
    },
    {
      "from_work_external_id": "W1000000002",
      "to_work_external_id": "W2741809807",
      "relation": "cites",
      "provider": "openalex",
      "retrieved_at": "2026-12-18T04:05:06Z"
    }
  ]
}
```

`data` 字段固定顺序为 `provider, openalex_id, direction, depth, limit, retrieved_at, total,
truncated, edges`：

| 字段 | 说明 |
|---|---|
| `provider` | 固定 `"openalex"`。 |
| `openalex_id` | 规范化后的种子短式 id。 |
| `direction` | 本次请求的方向（`forward` / `backward` / `both`）。 |
| `depth` | 固定 `1`。 |
| `limit` | 本次请求的全局边数上限。 |
| `retrieved_at` | 本次调用所有响应的 UTC 获取时间，格式 `YYYY-MM-DDTHH:MM:SSZ`；同一次调用的所有 edge 共享该值（在全部网络读取完成后取样）。 |
| `total` | 去重并截断后实际返回的边数（`len(edges)`，必 ≤ `limit`）。 |
| `truncated` | 达到 `limit`（或页数安全上限）而**未能证明**上游已耗尽时为 `true`，表示可能还有未返回的边；确认取完全部上游结果时为 `false`。`meta.count` 缺失且最后一页恰好填满 `per_page` 时保守地记 `true`。 |
| `edges` | 至多 `limit` 条 citation edge。 |

`CitationEdge` 的字段与顺序固定为
`from_work_external_id, to_work_external_id, relation, provider, retrieved_at`：

| 字段 | 说明 |
|---|---|
| `from_work_external_id` | 引用方（citing work）的 OpenAlex 短式 id。 |
| `to_work_external_id` | 被引用方（cited work）的 OpenAlex 短式 id。 |
| `relation` | 恒为 `"cites"`。 |
| `provider` | 恒为 `"openalex"`。 |
| `retrieved_at` | 与顶层相同的 UTC 获取时间。 |

方向语义：`forward` 的边为 `种子 -> 被种子引用`；`backward` 的边为 `引用种子的 Work -> 种子`。
边里**没有** `supporting` / `contrasting` / 引用语境字段，也不能从 `cites` 推断这些含义。

## 重试、超时与错误

与 T08 完全相同（本票直接复用其 transport 助手）：

- 每次请求 timeout 10 秒；超时不重试。
- 只有 HTTP 429 或 5xx 自动重试，最多 2 次（共至多 3 次尝试）；其它非 200 立即失败。
- `Retry-After`（数字秒或 HTTP-date）最多等待 30 秒；缺失或非法时使用有界退避。
- 网络超时、连接失败、无效 JSON、坏响应形状不重试。
- 失败仍是 T06 envelope：`data: null`、`errors` 非空、退出码 1。

| code | 含义 |
|---|---|
| `invalid_openalex_id` | `--openalex-id` 不是受支持的 OpenAlex work id 形式。 |
| `invalid_direction` | direction 不是 `forward` / `backward` / `both`。 |
| `invalid_limit` | limit 不是 1–1000 的整数（bool 也算非法）。 |
| `invalid_depth` | depth 不是 1。 |
| `openalex_timeout` | 请求或读取在 timeout 内未完成。 |
| `openalex_http_error` | 非 200 HTTP 响应（重试用尽或不可重试）。 |
| `openalex_unreachable` | urllib 非超时的网络错误。 |
| `openalex_invalid_json` | 响应体不是合法 JSON。 |
| `openalex_invalid_response` | JSON 形状不符合预期（如缺 `referenced_works` 数组、缺 `results` 数组、`id` 非法）。 |
| `usage_error` | argparse 级坏参数或缺 `--openalex-id`。 |

## 可测试的注入接口

```python
from arle.providers.openalex_citations import citation_neighbors

result = citation_neighbors(
    "W2741809807",
    direction="both",
    limit=10,
    # transport=my_transport,  # callable(request, timeout=...) -> response-like
    # sleep=lambda seconds: None,
    # now=lambda: datetime.now(timezone.utc),
    # api_key="...", environ={"ARLE_OPENALEX_API_KEY": "..."},
)
data = result.to_dict()
```

- `transport(request, timeout=...)` 的响应对象约定与 T08 相同：带 `status`（或 `getcode()`）、
  `headers`、`read()`、`close()`；也可抛出 `urllib.error.HTTPError` / `URLError` /
  `TimeoutError`。未显式传 `transport` 时在调用时解析 `arle.providers.openalex.default_transport`，
  因此测试既可以注入 `transport=`，也可以 patch `arle.providers.openalex.default_transport`。
- 返回冻结 dataclass `CitationNeighborsResult`（`to_dict()`）与 `CitationEdge`（`to_dict()`），
  字段顺序与上文一致。`DEFAULT_LIMIT`、`MAX_LIMIT`、`MAX_PER_PAGE`、`MAX_PAGES`、`DEPTH`
  为模块常量。
- 该接口不接收数据库连接，也不读写任何本地文件。

## 验证命令（离线）

```bash
python -m unittest discover -s tests -p "test_arle_citations.py" -v
python -m unittest discover -s tests -p "test_arle_discover.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

`tests/test_arle_citations.py` 全部使用注入的 fake urllib transport：覆盖 forward/backward 的方向与
URL、`both` 的 round-robin 与共享 limit、空 `referenced_works`、分页（250 条跨 2 页、`meta.count`
耗尽、缺 meta、跨页重复、页数上限）、429 `Retry-After` 重试与重试耗尽、超时、无效 JSON、
坏响应形状、alias 归一与去重、`--depth` 只接受 1，以及 CLI 的 envelope、命令发现、错误码、
API key 脱敏与无数据库副作用。CI 不联网。

### 可选 live smoke（未运行）

以下是对真实 OpenAlex 的手工 smoke，仅作为可选项；**本票交付没有运行它，也不宣称其成功**。
它不属于自动测试。

```bash
# not_run: optional manual live smoke, not executed for T13 evidence.
# ARLE_OPENALEX_API_KEY is optional; keep it in the environment, never on argv.
python -m arle citation-neighbors --openalex-id W2741809807 --direction both --limit 10
```

## 已知边界与未测项

- 未运行真实 OpenAlex live smoke（标记 not_run）；未实机验证 Windows/Python 3.12 之外的运行时。
- 只支持 depth=1；不实现多跳引用遍历、路径搜索或引用图检索。
- 只有 OpenAlex 一个 provider；不跨 provider 融合，也不通过本地 Work alias 解析种子 id（无数据库）。
- 不返回引用语境或 supporting/contrasting 分类，不判断引用是否实质支持某个主张。
- 不做持久化 / 缓存 / 快照；`retrieved_at` 之外没有版本信息，OpenAlex 元数据变化可能改变后续结果。
- `truncated` 在缺少 `meta.count` 且最后一页恰好填满 `per_page` 时是保守的 `true`（可能实际已没有更多）。
- 不做撤稿、更正或引用完整性检查；这些不在本票范围内。
