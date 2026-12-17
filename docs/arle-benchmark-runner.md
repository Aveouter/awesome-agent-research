# ARLE 可复现 Benchmark runner 与指标基线（T23）

本文档固定 T23 交付的离线 benchmark runner、JSONL fixture 格式、指标定义与报告形状。它是 T24–T30 的共享基线：后续评测应注册自己的 `SystemAdapter` 并复用同一套指标、NA 规则、bootstrap 与报告字段，而不是各写一套聚合逻辑。

范围：`src/arle/eval/metrics.py`、`src/arle/eval/runner.py`、`src/arle/commands/eval.py`、`tests/test_arle_eval.py`。非目标：LitSearch/LitQA2 等真实数据、BM25/向量检索、模型或网络调用、GPU、DB schema 变更。所有测试只用系统临时目录里的合成 fixture，不联网、不调用模型、不读写仓库内或 `D:\paper` 的真实数据。

## 1. 命令

```bash
python -m arle eval --dataset /path/outside/repo/fixture.jsonl --system local --out /path/outside/repo/report.json
python -m arle eval --dataset /path/outside/repo/fixture.jsonl \
  --baseline candidate-order --system local --out /path/outside/repo/compare.json
python -m unittest discover -s tests -p "test_arle_eval.py" -v
```

- `--dataset PATH`（必填）：本地合成 JSONL fixture；不下载 URL，不读取仓库笔记。
- `--system NAME`（必填）：内置 `local`（词面重叠 baseline）或 `candidate-order`（fixture 候选原顺序 baseline）。
- `--baseline NAME`（可选）：额外运行一个 baseline，并在同一批 case 上生成 paired bootstrap 对比。
- `--out PATH`（必填）：报告写到 Git 工作树之外。若任一路径祖先存在 `.git`（含 worktree 的 `.git` 文件），在写文件前以 `report_in_git_repo` 拒绝；父目录不存在时自动创建。
- `eval` 是文件式命令，**不需要** DB、不创建 SQLite、不新增 migration；沿用 T06 的同一 JSON envelope 与命令发现机制（新命令模块，不改 `cli.py`）。
- 成功时 stdout 只有一个 envelope，`data = {"out": "<绝对路径>", "report": <完整报告对象>}`；报告文件是同一 report 对象的确定性 JSON（2 空格缩进、UTF-8、末尾换行）。
- 稳定错误码：`dataset_unreadable`、`invalid_dataset`、`unknown_system`、`invalid_system_profile`、`invalid_option`（如 `--baseline` 与 `--system` 同名）、`report_in_git_repo`、`report_unwritable`；参数级错误沿用 `usage_error`，其他未预期异常为 `internal_error`。

## 2. fixture JSONL

文件是 UTF-8（允许 BOM）；空行忽略。第一行非空记录必须是 benchmark metadata，其后每行一个 case。所有记录都是 JSON 对象；未知字段会被拒绝（避免拼写错误悄悄改变语义）。字段顺序无关。

```json
{"type":"benchmark","schema_version":"1.0","name":"synthetic-t23","corpus_hash":"sha256:1111...","split":{"name":"fixture-dev","hash":"sha256:2222..."},"seed":1729,"budget":{"max_tokens":4096,"max_cost_usd":0.01,"max_latency_ms":60000},"k_values":[1,2,3],"bootstrap":{"samples":200,"confidence":0.9,"seed":7}}
{"type":"case","case_id":"case-a","query":"agent memory","candidates":[{"id":"doc-a","text":"agent memory systems"},{"id":"doc-b","text":"protein folding"}],"gold":{"relevant_ids":["doc-a"],"answers":["agent memory"],"citation_ids":["doc-a"]}}
```

### metadata（`type: "benchmark"`）

| 字段 | 约定 |
|---|---|
| `schema_version` | 必须是 `"1.0"`。 |
| `name` / `corpus_hash` | 非空字符串；原样冻结进报告（hash 格式由调用方决定，推荐 `sha256:<hex>`）。 |
| `split` | 恰好 `{name, hash}`，均为非空字符串。 |
| `seed` | 非负整数；冻结在报告 `meta.seed`。 |
| `budget` | 可省略；允许且仅允许 `max_tokens`、`max_cost_usd`、`max_latency_ms`，值为 null 或非负有限数。省略的字段报告里为 null。 |
| `k_values` | 可省略，默认 `[1, 5, 10]`；必须是严格递增正整数列表。 |
| `bootstrap` | 可省略；`{samples, confidence, seed}`，默认 `samples=1000`、`confidence=0.95`、`seed=meta.seed`。`samples` 为正整数，`confidence` 在 (0,1)。 |

### case（`type: "case"`）

- `case_id`：必填、非空、文件内唯一；它是跨系统配对与 bootstrap 的 case 身份。
- `query`：必填非空字符串。
- `candidates`：可省略（默认 `[]`）；每项必须含唯一非空 `id`，可选字符串 `text`（其他 candidate 字段原样传给 adapter）。
- `gold`：可省略（空对象）；只允许 `relevant_ids`、`answers`、`citation_ids` 三个字符串数组字段。省略等价于空数组。空 gold 表示该指标族没有 gold，不是 0 分。

`Dataset.sha256` 是 fixture 原始字节的 SHA-256（包含 BOM），报告同时冻结 `meta.dataset.sha256`、`name`、`cases` 数与 `corpus_hash`、`split`、`seed`、`budget`、`k_values`、bootstrap 设置。报告不含绝对路径或时间戳，因此同一 fixture + 确定性系统重复执行得到逐字节相同的报告。

## 3. Adapter Protocol 与内置 baseline

```python
class SystemAdapter(Protocol):
    def profile(self) -> Mapping[str, object]: ...
    def run(self, case: Mapping[str, object]) -> Mapping[str, object]: ...
```

- `profile()` 必须返回 JSON 可序列化的对象，并含非空字符串 `model_version`；整个 profile 原样记录在 `systems[].profile`，`model_version` 也平铺在 `systems[].model_version`。`local` 两个内置系统声明 `"network": false`。
- `run(case)` 收到 fixture case 的深拷贝：`{case_id, query, candidates, gold}`。
- 返回对象允许的字段：`ranked_ids`（唯一非空字符串列表，缺失=`[]`）、`answer`（字符串或 null，缺失=null）、`citations`（字符串列表，缺失=`[]`）、`latency_ms` / `tokens` / `cost_usd`（null 或非负有限数，缺失=null）；其他键忽略。
- 字段缺失等价于空预测：在存在 gold 的指标上得 0，但仍留在该指标的分母里；不是 NA。
- `run()` 抛异常，或返回非对象/字段类型非法（如 `ranked_ids` 是字符串、重复 id、负数 telemetry），该 case 记为 `status: "failed"`，`error` 是 `"<ExceptionType>: <message>"` 或 `"invalid_output: <detail>"`，`output` 为 null；其指标按空预测计分（存在 gold 时 0 分并占分母），telemetry 为 null。

内置系统（`arle.eval.runner.get_system(name)`）：

- `local`：`model_version="local-lexical-v1"`。把 query 与每个 candidate 的 `text` 先 casefold，再用 `\w+` 分词；候选得分 = distinct query token 与 candidate token 的交集大小，降序；同分保持 fixture candidate 顺序。只返回 `ranked_ids`（不造 answer/citation），完全确定性、离线。
- `candidate-order`：`model_version="candidate-order-v1"`。按 fixture candidate 原顺序返回 `ranked_ids`，作为“不重排”的 baseline，也用于 CLI `--baseline` 的配对演示。

## 4. 指标定义

每个指标先给出逐 case 值，再按**权重**聚合：`aggregate = Σ(value × weight) / Σ(weight)`。总权重为 0 时值为 `null`，并在 `na` 中标记 `"zero_denominator"`，绝不当 0。报告 `aggregate.denominators` 给出每个指标的 Σweight。

| 指标 | 逐 case 定义 | weight |
|---|---|---|
| `recall@k` | `|top-k ranked_ids ∩ relevant_ids| / |relevant_ids|` | relevant_ids 非空为 1，否则 0 |
| `mrr` | 第一个 relevant 的排名倒数；没有命中为 0 | 同上 |
| `ndcg@k` | binary relevance，`DCG@k = Σ hit_i / log2(i+1)`，`IDCG@k` 用 `min(k, |relevant|)` 个理想命中；比值 | 同上 |
| `exact_match` | `answer` 规范化后等于任一 `answers` 为 1，否则 0；`answer` 缺失为 0 | `answers` 非空为 1，否则 0 |
| `citation_precision` | `TP / predicted`（唯一 id 集合） | `predicted`（预测 citation 数） |
| `citation_recall` | `TP / gold` | `gold`（gold citation 数） |
| `citation_f1` | `2TP / (predicted + gold)` | `predicted + gold`（仅 gold 非空时；否则权重 0） |

- `exact_match` 规范化：NFKC → casefold → 删除 Unicode 标点（category `P*`）→ 空白折叠；不做 stem、同义词或文章词去除。
- citation 的 TP/predicted/gold 都按去重集合计数。`citation_precision` 在没有任何 prediction 时分母为 0 → NA；`citation_recall` 在空 gold 时 NA；`citation_f1` 在空 gold 时 NA，在 gold 非空但没预测时为 0（`2*0/(0+gold)`），因此失败 case 不会从 F1 分母消失。
- 所有以 gold 为分母的指标（retrieval、exact_match、citation_recall/f1）都把失败 case 算进分母、给 0 分；由于 citation 指标是 micro 加权，`denominators` 中 `citation_precision` 是预测 citation 总数、`citation_recall` 是 gold citation 总数。空 gold 的 case 对对应指标权重为 0 → 聚合 NA。
- 每个 case 的 `metrics` 与聚合 `metrics` 都包含全部指标键；未定义值为 null，并在同级 `na` 中给出原因。

## 5. bootstrap 置信区间与系统配对

- `meta.bootstrap.seed`（默认等于 `meta.seed`）决定一次性生成的 case 重采样计划：每次有放回抽 n 个 case 下标，共 `samples` 次；同一计划用于全部指标与全部系统。
- 单系统：对每个指标的加权均值，按每次重采样的加权均值集合取 percentile CI（线性插值分位数，`low=(1-confidence)/2`，`high=1-(1-confidence)/2`）；样本总权重为 0 的次抽样跳过。`aggregate.ci[metric] = {low, high}`，NA 指标为 null。
- 多系统（`--baseline` 会给 `[baseline, system]`，API 可传任意多个）：`comparisons` 对第 1 个（baseline）与其余每个系统给出 `delta = system − baseline`；paired bootstrap 对每次重采样使用**同一组 case 下标**分别算两系统加权均值再作差，任一侧未定义的次抽样跳过。`comparison.ci[metric] = {low, high}`，未定义 delta 在 `na` 中标记。
- 这是 percentile bootstrap，不是 p 值或显著性的宣称；不控制多重比较。配对按 case 的同一数据集顺序与 case_id 进行（与系统顺序无关，交换 baseline/candidate 会翻转 delta 并镜像 CI）。

## 6. 报告形状（report_version "1.0"）

```json
{
  "report_version": "1.0",
  "meta": {
    "dataset": {"name": "...", "sha256": "<fixture 原始字节 sha256>", "cases": 4},
    "corpus_hash": "...",
    "split": {"name": "...", "hash": "..."},
    "seed": 1729,
    "budget": {"max_tokens": 4096, "max_cost_usd": 0.01, "max_latency_ms": 60000},
    "k_values": [1, 2, 3],
    "bootstrap": {"samples": 200, "confidence": 0.9, "seed": 7},
    "protocol": "arle.eval.SystemAdapter/1"
  },
  "systems": [{
    "name": "local",
    "profile": {"name": "local", "version": "1", "kind": "lexical-overlap", "model_version": "local-lexical-v1", "network": false},
    "model_version": "local-lexical-v1",
    "cases": [{
      "case_id": "case-a", "query": "...", "status": "ok", "error": null,
      "output": {"ranked_ids": ["doc-a"], "answer": null, "citations": []},
      "metrics": {"recall@1": 1.0, "mrr": 1.0, "citation_precision": null, "...": "..."},
      "na": {"citation_precision": "zero_denominator"},
      "latency_ms": null, "tokens": null, "cost_usd": null
    }],
    "aggregate": {
      "total_cases": 4, "ok_cases": 4, "failed_cases": 0,
      "metrics": {"recall@1": 0.3333333333333333, "...": "..."},
      "na": {"citation_precision": "zero_denominator"},
      "denominators": {"recall@1": 3, "citation_precision": 0, "...": "..."},
      "ci": {"recall@1": {"low": 0.0, "high": 1.0}, "citation_precision": null},
      "usage": {
        "latency_ms": {"total": null, "mean": null, "observed": 0, "missing": 4},
        "tokens": {"total": null, "mean": null, "observed": 0, "missing": 4},
        "cost_usd": {"total": null, "mean": null, "observed": 0, "missing": 4}
      }
    }
  }],
  "comparisons": [{
    "baseline": "candidate-order", "system": "local",
    "delta": {"recall@2": 0.3333333333333333, "...": "..."},
    "ci": {"recall@2": {"low": 0.0, "high": 0.6666666666666666}, "...": "..."},
    "na": {"citation_precision": "zero_denominator"}
  }]
}
```

`comparisons` 在单系统运行中为空数组。

### telemetry 可空规则

- 逐 case 的 `latency_ms`、`tokens`、`cost_usd` 只来自 adapter 输出；缺失或 null 就保持 null，runner 不测墙钟、不补 0。
- `aggregate.usage[field] = {total, mean, observed, missing}`：`observed` 为有值 case 数；只有全部 case 都有值时 `total`/`mean` 才是数，否则都为 null（绝不把缺失折叠成 0）。测量到的 0 是合法值（observed 计数增加，total 可为 0）。

## 7. 独立演示与验证

测试完全离线（还把 `socket.socket` / `socket.create_connection` patch 为抛错，证明 `local` 运行不触网）：

```bash
python -m unittest discover -s tests -p "test_arle_eval.py" -v
```

可执行的最小演示（fixture 与报告都放在仓库外临时目录；PowerShell 下将 heredoc 换成你自己的写法即可）：

```bash
tmp="$(mktemp -d)"
python - "$tmp/fixture.jsonl" <<'PY'
import json, sys
meta = {"type": "benchmark", "schema_version": "1.0", "name": "demo",
        "corpus_hash": "sha256:demo-corpus", "split": {"name": "demo", "hash": "sha256:demo-split"},
        "seed": 7, "k_values": [1, 2], "bootstrap": {"samples": 100, "confidence": 0.9, "seed": 7}}
cases = [
    {"type": "case", "case_id": "c1", "query": "agent memory",
     "candidates": [{"id": "d1", "text": "agent memory survey"}, {"id": "d2", "text": "protein folding"}],
     "gold": {"relevant_ids": ["d1"], "answers": ["agent memory"], "citation_ids": ["d1"]}},
    {"type": "case", "case_id": "c2", "query": "sleep consolidation", "candidates": [{"id": "d3", "text": "unrelated"}],
     "gold": {"relevant_ids": ["d3"]}},
]
with open(sys.argv[1], "w", encoding="utf-8") as f:
    for record in [meta, *cases]:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
PY
python -m arle eval --dataset "$tmp/fixture.jsonl" --system local --out "$tmp/report.json"
python -m arle eval --dataset "$tmp/fixture.jsonl" --baseline candidate-order --system local --out "$tmp/compare.json"
```

`tests/test_arle_eval.py` 的验收点：手算 retrieval/exact-match/citation/聚合值；空 gold → NA；失败 case 计 0 并留分母；缺失 telemetry 保持 null；`invalid_output` 与 adapter 异常成为 failed；seed 固定下重采样/CI 可重复；paired bootstrap 用相同重采样且交换系统角色翻转差值；fixture/BOM/metadata 校验；报告禁止写进 Git worktree；CLI 的成功 envelope/错误 envelope；重复运行报告逐字节一致。

## 8. 不在本票 / 未测

- 无真实 LitSearch/LitQA2 数据运行，也无模型/embedding/检索实现；score 只针对合成 fixture。
- 没有真实 latency/tokens/cost 采集；telemetry 只是 adapter 自报的可空字段。
- 未做大规模 n 的性能/内存压测，也未做多种子稳定性、多重比较控制或显著性检验。
- bootstrap 每次重采样若某指标总权重为 0 会跳过该次（`ci` 基于剩余有效次抽样；未单列有效次数）。
- 只在 Windows + Python 3.12 实机运行；CI 在 Linux 上运行同一套 unittest。