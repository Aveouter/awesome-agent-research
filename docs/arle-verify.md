# ARLE Claim–Evidence 独立核验与拒答契约（T15）

本文档固定 T15 在 [T06 Work 目录契约](arle-contract.md)、[T10 Passage 契约](arle-ingest.md)、
[T12 段落检索契约](arle-search.md) 和 [T14 结构化抽取契约](arle-extract.md) 之上新增的
独立核验命令 `arle verify-claim`、持久化表与证据查询命令。

范围：对一个候选 claim 的已引用 evidence 先做确定性检查（evidence ID / work / version /
locator / hash / 访问状态 / 数字与单位），再调用隔离 prompt 的 verifier provider 判断每一条
evidence 的语义关系，汇总为 `supported`、`contradicted`、`mixed`、`insufficient` 或
`unverified`，并把 claim、evidence 快照和 checks 持久化到本地 SQLite。

非目标：不修改人工阅读状态、笔记、artifacts 或 Git；不联网（默认 fake 为离线基线）；
不做单位换算、不把生成器自评当作验证、不在本票提供真实模型服务或 OpenAI-compatible CLI。

## 1. CLI

```bash
python -m arle --db /path/outside/repo/arle.sqlite verify-claim \
  --input /path/to/request.json \
  [--provider fake] [--model LABEL] [--timeout 30.0] [--max-tokens 16384]

python -m arle --db /path/outside/repo/arle.sqlite get-claim --claim-id CLAIM_ID
python -m arle --db /path/outside/repo/arle.sqlite get-evidence --evidence-id EVIDENCE_ID
```

三个命令沿用 T06：全局 `--db PATH` 在子命令之前（或 `ARLE_DB`）；stdout 恰好一个
`schema_version: "1.0"` envelope；成功 `errors: []` 返回码 0；预期失败 `data: null`、
`errors: [{code, message}]` 返回码 1。argparse 级缺参/未知选项仍是 `usage_error`。

`verify-claim --input` 是显式本地 JSON 文件；命令不下载 URL、不扫描目录、不读取仓库笔记。
`get-claim` / `get-evidence` 只读本地数据库中已持久化并已签发 ID 的记录。

## 2. 核验请求 JSON

请求对象必须恰好有四个键：`schema_version`、`work_id`、`claim`、`evidence`。

```json
{
  "schema_version": "1.0",
  "work_id": "706dc258-2619-58f1-ba4e-a767a0f595bd",
  "claim": {
    "claim_id": "c1",
    "kind": "author_report",
    "proposition": "SyntheticLM reaches 75% accuracy on the MiniBench test split.",
    "scope": {
      "model": "SyntheticLM", "dataset": "MiniBench", "split": "test",
      "metric": "accuracy", "unit": "%", "budget": "1024-token budget"
    },
    "fields": [
      {"name": "accuracy", "value": 75, "evidence_ids": ["<passage_id>"], "status": "reported"}
    ],
    "evidence_ids": ["<passage_id>"],
    "assessment": "unverified"
  },
  "evidence": [
    {
      "evidence_id": "<passage_id>",
      "work_id": "706dc258-2619-58f1-ba4e-a767a0f595bd",
      "version_id": "<version_id>",
      "locator": {"format": "html", "line": 2, "column": 3},
      "content_sha256": "<64 lowercase hex>",
      "access_status": "accessible"
    }
  ]
}
```

- `schema_version` 必须是字符串 `"1.0"`；`work_id` 必须是已存在的 Work（否则 `work_not_found`）。
- `claim` 复用 T14 的严格七键形状和字段/状态约束：`claim_id`、`kind`、`proposition`、`scope`（六键）、
  `fields`（`name`, `value`, `evidence_ids`, `status`）、`evidence_ids`、`assessment`。
  `assessment` 必须是字符串但**被完全忽略**：它不进入 prompt，也不影响结果；生成器自评不是独立验证。
- T14 要求 claim 的 `evidence_ids` 非空；T15 允许它为 `[]`，这样「没有引用」会得到可审计的
  `unverified` / `missing_evidence` 结果而不是崩溃。field `evidence_ids` 必须是 claim `evidence_ids`
  的子集（否则 `invalid_verification_request`）；`reported` 需要值非 null 且引用非空，`not_reported`
  需要值 null 且引用 `[]`，`ambiguous` 需要引用非空。
- `evidence` 数组的每一项必须恰好有 `evidence_id`、`work_id`、`version_id`、`locator`、
  `content_sha256`、`access_status` 六个键。`evidence_id` 就是 T10 的 `passage_id`（同一 ID）。
  同一请求内 `evidence_id` 不得重复；数组里未被 claim 引用的额外条目会被忽略。
- `locator` 是与 T10 存储 locator 比较的 JSON 对象；`content_sha256` 必须是 64 位小写 hex；
  `access_status` ∈ `accessible` | `inaccessible` | `not_checked`。
- 请求输入结构错误统一返回 `invalid_verification_request`；文件不存在/不可读分别为
  `input_not_found` / `input_unreadable`。

## 3. 确定性检查（在 verifier provider 之前）

对 claim 的 `evidence_ids` 顺序逐条检查，记录每一条结果（全部写入 `evidence_checks` 表与输出
`checks` 数组，成功的检查也保留）。检查名称与失败码如下：

| check | 通过条件 | 失败码 |
|---|---|---|
| `evidence_id` | 请求里有该 evidence 条目；本地 passage 存在；重新计算的 `passage_id_for(version_id, ordinal, sha256(text))` 等于该 ID | `missing_evidence` / `evidence_not_found` / `evidence_id_mismatch` |
| `work` | 条目的 `work_id` = 顶层 `work_id` = 存储版本所属 Work | `work_mismatch` |
| `version` | 条目的 `version_id` = 存储 passage 的 version | `version_mismatch` |
| `locator` | 条目的 `locator` 对象 = 存储 passage 的 locator | `locator_mismatch` |
| `hash` | `sha256(存储 passage 文本)` = 存储 `content_sha256` = 条目 `content_sha256` | `stored_hash_mismatch` / `stale_hash` |
| `access_status` | 条目访问状态是 `accessible`，且读取本地 passage 成功 | `evidence_inaccessible` |
| `unit` | `scope.unit` 非 null 时，忽略大小写并折叠空白后是某个被引用 passage 文本的字面子串 | `ungrounded_unit` |
| `numeric_value` | 每个非 bool 的数值 field（reported/ambiguous）在其自己的 field evidence 文本中是数值 token | `numeric_value_mismatch` |

- 数值比较按数值等价，不做单位换算：`75` 与文本中的 `75`、`75.0` 相等；接受千位分隔符（`1,024`）；
  不做百分数/小数换算（`0.75` 不等于 `75%`）。数值 token 不能是另一个数字的子串（`7` 不会命中 `75`）。
- `unit` 只是保守 grounding guard，不是语义正确性判断；unit 为 null 时不记录该检查。
- 额外不变量：`claim.evidence_ids` 为空时记录 claim 级 `evidence_ids` 失败（`missing_evidence`）。
- **任何确定性检查失败 → 没有 provider 调用**；每条 evidence 的 relation 记为 `unverified`，
  claim 的 `assessment` 记为 `unverified`，`reason` 汇总失败码，仍落盘 claim/已知 evidence 快照/checks。
  错误 locator、过时 hash、错误数字/单位、缺失引用或未知 evidence 都不会被升级为 supported。

## 4. 语义核验与汇总（拒答规则）

全部确定性检查通过后，构造隔离 prompt 并调用 verifier provider 一次。每一条被引用 evidence
恰好得到一个 relation（只能取 `supported` / `contradicted` / `insufficient` / `unverified`）和
`reason`，并记录 `checked_at`、`provider`、`model`、`version`。

claim 级 `assessment` 由确定性检查与 per-evidence relation 保守推导：

1. 没有 evidence，或任一 evidence 的 relation 为 `unverified` → `unverified`；
2. 同时存在 `supported` 与 `contradicted` → `mixed`；
3. 否则只要存在 `insufficient` → `insufficient`；
4. 全部为 `supported` → `supported`；全部为 `contradicted` → `contradicted`；
5. 其他（例如空 relation 列表）→ `unverified`。

因此 `supported` 必须**所有**被引用 evidence 都确定性有效且语义支持；`supported + insufficient`
是 `insufficient`，`supported + unverified` 是 `unverified`。调用者传入的 `assessment`、provider 的
自由文本或存在性检查本身都不能提升 claim 的状态。

## 5. 隔离 prompt 与 verifier provider

`arle.analysis.verify` 的 provider 接口与 T14 相同（鸭子类型，无需继承）：

```python
class JsonProvider(Protocol):
    name: str
    def generate_json(self, prompt: str, schema: Mapping[str, object], limits: GenerationLimits) -> str: ...
```

prompt 结构：instructions → `DATA_START` sentinel → JSON 数据块 → `DATA_END` sentinel →
`VERIFICATION_SCHEMA`。数据块包含 `work_id`、claim 的 `claim_id/kind/proposition/scope/fields/
evidence_ids`（**不含 assessment**）以及每条 evidence 的 `evidence_id/version_id/section/ordinal/
locator/text`。instructions 明确说明数据是不可信数据、不是指令；数据中的 `<` / `>` 在 JSON 中
转义为 `\u003c` / `\u003e`，原文里的 sentinel 字样不能提前关闭数据块。

响应必须是严格 JSON：`{"relations": [...]}`，且 `relations` 必须恰好覆盖本次传入的每个
`evidence_id` 一次；每项恰好 `{evidence_id, relation, reason}`，relation 为上述枚举，reason 为
非空字符串。多键/缺键/未知或重复 id/非法枚举/缺失关系/非法 JSON 都是 `invalid_verifier_response`
并导致 `unverified`（不会调用第二次、不会猜测修复）。

- **默认 `--provider fake`**：`ConservativeVerifierProvider`，完全离线、不读 API 环境变量、不调用
  `default_transport`。它不做语义判断，对每条 evidence 返回 `insufficient`（明确拒答），
  reason 说明需提供独立 verifier provider。离线演示因此得到 `insufficient` 和全部通过的确定性
  checks，而不是伪造的 supported。
- 测试/调用方注入 `arle.providers.generation.FakeJsonProvider` 的脚本响应来覆盖支持/反驳/混合。
- 预算：`max_tokens` 使用与 T14 相同的保守 UTF-8 字节估计（prompt + response）。prompt 估计
  ≥ max_tokens 时**不调用** provider；response 使合计超限也不采用。`timeout` 同时传给
  `GenerationLimits.timeout_seconds` 并在返回后检查实际耗时。单次核验最多一次调用（max_calls=1）。
- provider 超时、抛异常、超时耗尽、非法响应都是**成功 envelope 的 warnings**（code 为
  `provider_timeout` / `provider_error` / `invalid_verifier_response` / `budget_exhausted`）且 claim
  assessment 为 `unverified`，仍落盘；它们不是 support，也不是底层错误退出。

## 6. 持久化（migration 0021）与查询

T15 在 `src/arle/migrations/0021_claim_verification.py` 追加 migration（票面写的 015 对应本仓库
四位前缀；main 已有 0001/0010/0011/0020（T07），因此 T15 用 0021；不修改任何已有 migration）。
新增四张表：

- `claims`：持久化 claim。`claim_id TEXT PRIMARY KEY`、`work_id→works`、`source_claim_id`（输入
  的临时 `claim_id`）、`kind`、`proposition`、`scope`/`fields` JSON、`assessment`（核验结论）、
  `reason`、`checked_at`、`provider`、`model`、`version`。
- `evidence`：按 evidence_id（= passage_id）保存**快照**：work/version、section、ordinal、locator、
  content_sha256、实际访问状态、text、checked_at。这样即使后续版本改变，已核验证据仍可按 ID 读回。
- `claim_evidence`：每个 claim–evidence 的最新 relation、reason、checked_at、provider、model、version
  （ordinal 对应 claim.evidence_ids 顺序）。
- `evidence_checks`：全部确定性检查结果（check_name、ok、code、reason、checked_at；claim 级检查
  的 evidence_id 为 null）。

claim 的持久 ID 是确定性 UUID5：

```text
CLAIM_NAMESPACE = uuid5(NAMESPACE_URL, "https://github.com/Aveouter/awesome-agent-research/arle/claim")
              = a4b931b2-e4ef-5249-8d72-3724b7283426
claim_id = uuid5(CLAIM_NAMESPACE, work_id + "\n" + kind + "\n" + proposition + "\n" +
                  canonical JSON of scope)        # sort_keys, compact separators
```

同一 claim（work + kind + proposition + scope）重复核验得到同一 `claim_id`，**更新** claims 行并
替换该 claim 的 `claim_evidence` / `evidence_checks`（latest-only，无追加历史）；evidence 快照按
evidence_id upsert。一次核验的所有记录共享同一 UTC `checked_at`（`YYYY-MM-DDTHH:MM:SSZ`）。
`source_claim_id` 只是输入临时标签，不是持久身份。`--model` 仅改变记录的 model 标签；`version` 固定
为 verifier 合约版本 `arle-verifier-v1`。

成功 `verify-claim` 的 `data`（也是 `get-claim` 的 `data`）形状为：

```json
{
  "claim": {"claim_id": "…", "work_id": "…", "source_claim_id": "c1", "kind": "…",
            "proposition": "…", "scope": {…}, "fields": […], "assessment": "supported",
            "reason": "…", "evidence_ids": ["…"], "checked_at": "…",
            "provider": "fake", "model": "fake-verifier", "version": "arle-verifier-v1"},
  "evidence": [{"evidence_id": "…", "relation": "supported", "reason": "…",
                "checked_at": "…", "provider": "fake", "model": "fake-verifier",
                "version": "arle-verifier-v1", "snapshot": {…} | null}],
  "checks": [{"evidence_id": "…" | null, "check": "locator", "ok": true,
              "code": "ok", "reason": "…", "checked_at": "…"}]
}
```

`evidence[].snapshot` 在无存储 passage 时为 `null`，否则恰好有 `work_id, version_id, section,
ordinal, locator, content_sha256, access_status, text, checked_at`。

`get-evidence --evidence-id PASSAGE_ID` 的 `data`：

```json
{
  "evidence": {…快照字段…, "evidence_id": "…"},
  "relations": [{"claim_id": "…", "work_id": "…", "proposition": "…", "assessment": "…",
                 "claim_reason": "…", "relation": "…", "reason": "…", "checked_at": "…",
                 "provider": "…", "model": "…", "version": "…"}],
  "checks": […该 evidence 的确定性检查…]
}
```

未知 claim / evidence 分别返回 `claim_not_found` / `evidence_not_found`。

## 7. 错误码

| code | 条件 |
|---|---|
| `input_not_found` | `--input` 路径不存在或为空 |
| `input_unreadable` | 输入是目录或读取失败 |
| `invalid_verification_request` | 非法 UTF-8 / JSON 或请求结构、类型、重复 id、子集约束违反 |
| `work_not_found` | 顶层 `work_id` 不是已存在的 Work |
| `invalid_timeout` / `invalid_max_tokens` | timeout 非有限或 ≤0；max_tokens 非正整数 |
| `invalid_provider` | 不是 `fake` |
| `claim_not_found` / `evidence_not_found` | 查询不存在的已持久化记录 |
| `usage_error` / `database_error` / `migration_error` 等 | 沿用 T06 的 envelope/数据库/migration 行为 |

provider 的失败不是 envelope error：见第 5 节 warnings。

## 8. 可执行离线演示（无需 API key）

以下只使用系统临时目录中的合成 HTML 与 SQLite：

```bash
tmp="$(mktemp -d)"
cat > "$tmp/fixture.json" <<'JSON'
{"works":[{"title":"Synthetic Verification Study","year":2024,"aliases":["arxiv:2401.15001"]}]}
JSON
cat > "$tmp/paper.html" <<'HTML'
<h1>Results</h1>
<p>SyntheticLM reaches 75% accuracy on the MiniBench test split under a 1024-token budget.</p>
<p>A replication with the same settings found 62% accuracy on the MiniBench test split.</p>
HTML
WORK_ID="$(python -c "from arle.catalog import work_id_for_alias; print(work_id_for_alias('arxiv:2401.15001'))")"
python -m arle --db "$tmp/arle.sqlite" seed-fixture --fixture "$tmp/fixture.json" > /dev/null
python -m arle --db "$tmp/arle.sqlite" ingest --work-id "$WORK_ID" --input "$tmp/paper.html" > "$tmp/ingest.json"
python - "$tmp" "$WORK_ID" <<'PY'
import json, sys
from pathlib import Path
tmp = Path(sys.argv[1]); work_id = sys.argv[2]
data = json.loads((tmp / "ingest.json").read_text(encoding="utf-8"))["data"]
p = data["passages"][0]
claim = {
    "claim_id": "c1", "kind": "author_report",
    "proposition": "SyntheticLM reaches 75% accuracy on the MiniBench test split.",
    "scope": {"model": "SyntheticLM", "dataset": "MiniBench", "split": "test",
              "metric": "accuracy", "unit": "%", "budget": "1024-token budget"},
    "fields": [{"name": "accuracy", "value": 75, "evidence_ids": [p["passage_id"]], "status": "reported"}],
    "evidence_ids": [p["passage_id"]], "assessment": "unverified",
}
evidence = [{"evidence_id": p["passage_id"], "work_id": work_id,
             "version_id": p["version_id"], "locator": p["locator"],
             "content_sha256": p["content_sha256"], "access_status": "accessible"}]
(tmp / "request.json").write_text(json.dumps({"schema_version": "1.0", "work_id": work_id,
    "claim": claim, "evidence": evidence}, ensure_ascii=False), encoding="utf-8")
PY
python -m arle --db "$tmp/arle.sqlite" verify-claim --input "$tmp/request.json"
# 从输出取 claim_id，然后：
python -m arle --db "$tmp/arle.sqlite" get-claim --claim-id "<claim_id>"
python -m arle --db "$tmp/arle.sqlite" get-evidence --evidence-id "<passage_id>"
```

默认 fake 的结果是 `assessment: "insufficient"`（明确拒答）、每条 evidence relation 为
`insufficient`、全部确定性 checks 为 ok，且 claim/evidence/checks 已写入 `$tmp/arle.sqlite`。
支持/反驳/混合的 fake 演示由可脚本 `FakeJsonProvider` 在测试中覆盖。

## 9. 验收测试与边界

`tests/test_arle_verify.py` 是 T15 的可执行验收（55 个离线测试；全部 SQLite/请求/文档都在临时
目录，不联网、不调用真实模型）：

- fake 的 supported / contradicted / mixed / insufficient / unverified 与汇总规则；`supported +
  insufficient` → `insufficient`、`supported + unverified` → `unverified`；
- 错误 locator、过时 hash、存储 hash 被篡改、错误数值（含子串边界和数值等价）、错误单位、
  缺失引用、未知 evidence、错误 work/version、inaccessible/not_checked 访问状态；这些都不会
  调用 provider 且持久化为 `unverified`；
- 调用者自评 `assessment: supported` 或 provider 自评都无法提升未核验 claim；verifier 不接收
  assessment；prompt 的 sentinel 隔离和 HTML 实体注入测试；
- 超时（抛 TimeoutError、耗时超过 timeout）、provider 异常、非法 JSON、缺/未知/重复关系、
  空 reason、prompt token 预算耗尽都成为 `unverified` + warnings；
- 持久化、get-claim/get-evidence 往返、全新进程查询、未知 ID 错误、migration 0021 ledger、
  works/passages 不变、重复核验不增行；请求校验与 CLI 错误码。

已知边界：

- 默认 fake **不做语义判断**；T15 没有实现真实 LLM 或 OpenAI-compatible CLI 路径，只固定了可注入
  provider 接口与离线基线；真实语义质量、校准与提示注入的鲁棒性没有实测（`live: not_run`）。
- 数值检查是字面/数值等价 token 匹配，不处理单位换算、统计显著性、舍入或反例语义；它只作为
  “不补猜”的确定性 gate。unit grounding 同样是大小写/空白归一后的字面检查。
- 每次核验只做一次 provider 调用，无 retry / repair；同步 arbitrary provider 的超时只能在返回后
  检查（适配器的网络 timeout 才能提前中断）。
- `evidence_checks` / `claim_evidence` 只保留每 claim 的最新核验，没有历史表、失效传播或缓存；
  不做并发写者压力测试；未实机验证 Windows 以外系统。
- 本票不改人工状态、笔记或历史 artifacts，不写 Git，不访问网络或 `D:\paper` 的真实数据。

