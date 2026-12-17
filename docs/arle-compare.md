# ARLE 跨论文实验比较与有条件的综合（T16）

本文档固定 T16 在 [T06 Work 目录契约](arle-contract.md)、[T14 结构化抽取契约](arle-extract.md)
和 [T15 Claim–Evidence 独立核验契约](arle-verify.md) 之上新增的只读比较命令 `arle compare`。
它读取已持久化的 claim/evidence，按显式实验条件对齐，输出可审阅矩阵、比较、冲突和缺口，
并在同一响应中给出有条件的综合与 Markdown 报告。

非目标：不新增 claim，不持久化比较结果，不新增 migration，不调用模型或网络，不改人工状态、
论文笔记、artifacts 或 Git；不做语义检索、自动补搜、排名、显著性检验或自动平均。

## 1. CLI 与 T06 envelope

```bash
python -m arle --db /path/outside/repo/arle.sqlite compare \
  --claims CLAIM_ID [CLAIM_ID ...] \
  --question "What accuracy does SyntheticLM report on MiniBench?"
```

- `--db PATH`（或 `ARLE_DB`）和其他 T06 命令一样必须显式指定；数据库不在仓库工作树内。
- `--claims` 必填，可写多个空白分隔的 claim id，也可写逗号分隔或重复 `--claims`；
  重复 id 会去重，输出按 `claim_id` 升序，调用方参数顺序不影响结果。
- `--question` 必填，去首尾空白后不能为空。它只用于框定报告和 `synthesis`；
  **不会**过滤、排序、检索或改变所选 claim。T16 没有做语义相关性判断。
- 成功仍是一个 T06 JSON envelope（`schema_version: "1.0"`，`data` 如下，`errors: []`），
  退出码 0；失败 `data: null`、`errors` 非空、退出码 1。
- 稳定错误码包括 `invalid_question`（空白 question）、`invalid_claims`（没有非空 claim id）、
  `claim_not_found`（未知 id）；缺参/未知选项仍是 `usage_error`；数据库相关错误沿用 T06。
- 命令只执行 SELECT。不写表、不创建 migration、不写文件；测试对数据库字节和工作目录集合
  做了前后相等断言。

## 2. 对齐门（comparability gate）

固定在 `dimensions` 中、按以下顺序的九个维度必须逐对比较：

```text
dataset, split, metric, unit, budget, model, version, baseline, task
```

- `dataset/split/metric/unit/budget/model` 来自 T15 持久 claim 的六键 `scope`。
- T14/T15 的 `scope` 没有 `version`、`baseline`、`task` 三键；T16 从该 claim 的 `fields`
  读取 `reported` 字段：`version`（别名 `model_version`）、`baseline`、`task`。
  这类字段必须是标量且状态为 `reported`；同名字段值冲突、缺失或非报告状态都按缺失处理，
  不猜测、不补全。例：

```json
{"name": "version", "value": "v1", "evidence_ids": ["<passage_id>"], "status": "reported"}
```

- 除 unit 外的维度做去首尾/折叠空白 + `casefold` 的确定性等价判断，展示保留原值。
- **unit** 仅做两类确定性归一：
  - `%` / `percent` / `percentage` / `pct` → 百分数族；`proportion` → 比例族。
  - 两个值都归为 `normalized_unit: "proportion"`；百分数数值除以 100 后与比例比较。
  - 其他单位只有规范化字符串相同才可比，不做任何猜测性换算（如 ms 与 s 不可比）。
- 任一维度缺失（NULL/空白/没有对应 reported field）会生成 `missing_dimension`；
  任一维度不等会生成 `dimension_mismatch`；单位不属可换算族也会是 unit 的 mismatch。
- 双方九个维度完整且 equal+可换算后，还必须有可唯一选择的数值结果：
  优先选择字段名（规范化后）等于 `scope.metric` 的 reported 数值字段；否则只有在恰有一个
  reported 数值字段时才用它。数值必须是非 bool 的有限 JSON 数字；否则 `missing_result`，
  多个候选为 `ambiguous_result`。字段自己的 `evidence_ids` 就是 result cell 的证据。
- 任何理由存在则 `comparable: false`，`deltas: []`，永不为了补齐矩阵而强行比较。
- `kind` 为 `inference` 或 `hypothesis` 的 claim 是**推断**：在矩阵中 `role: "inference"`，
  单独进入 `inferences`，不参与 pairwise、group、conflict 或 delta。

## 3. `data` 形状

所有数值为 JSON number；`delta` 用 `to - from` 的 normalized 值，`normalized_unit` 为
`proportion`（百分数/比例族）或原单位的 casefold（其他同单位比较）。

### 3.1 顶层

```json
{
  "contract_version": "arle-compare-v1",
  "question": "...",
  "dimensions": ["dataset", "split", "metric", "unit", "budget", "model", "version", "baseline", "task"],
  "matrix": {"columns": ["...九个维度...", "result"], "rows": []},
  "comparisons": [],
  "comparison_groups": [],
  "conflicts": [],
  "counter_evidence": [],
  "insufficient_evidence": [],
  "inferences": [],
  "gaps": [],
  "synthesis": {},
  "markdown": "..."
}
```

### 3.2 矩阵行与每格证据

`matrix.columns` 是九个维度后接 `result`；每行是所选 claim 的一个视角：
`claim_id`, `work_id`, `work_title`, `kind`, `role`, `proposition`, `assessment`,
`recorded_assessment`, `assessment_reason`, `verified`, `evidence_ids`, `alignment`,
`missing_dimensions`, `result`, `result_status`, `value`, `unit`, `normalized_value`,
`normalized_unit`, `cells`, `fields`。

`cells` 的每个键（九个维度 + `result`）都有：

```json
{"value": "MiniBench", "evidence_ids": ["<passage_id>"]}
```

`cells.result` 还有 `unit`, `normalized_value`, `normalized_unit`；缺失维度 cell 为
`{"value": null, "evidence_ids": []}`。`cells.result.evidence_ids` 是结果字段自己的证据，
其余维度 cell 引用 claim 的 evidence ids（从 field 读取的元数据维度用该 field 的 ids）。
`result` 字段对象（无可选结果时为 null）含 `field`, `value`, `unit`, `normalized_value`,
`normalized_unit`, `evidence_ids`；行上的 `value/unit/...` 是它的便利副本。

`assessment` 是保守有效值：`evidence_ids` 为空时固定为 `unverified`（`recorded_assessment`
保留数据库原值）；`verified: true` 只可能在有 evidence ids、已存 assessment 为 `supported`
且所有证据 relation 都为 `supported`、有快照时出现。T16 不重新做语义核验，也不把推断/
无证据 claim 升级为 verified。百分比转换后的 `normalized_value` 与原 `value` 原样并存。

### 3.3 pairwise `comparisons` 与 `comparison_groups`

`comparisons` 是所有非 inference claim 的无序对（按排序后的 claim id），每个含：
`comparison_id`, `claim_ids`, `comparable`, `conflict`, `reasons`, `results`（两条 result 摘要）,
`deltas`, `evidence_ids`。

- 不可比的 `reasons` 元素是 `{code, dimension, claim_ids, message}`，可由 `values` 补充两侧原值；
  `code` ∈ `missing_dimension` / `dimension_mismatch` / `missing_result` / `ambiguous_result`。
- result 摘要含 `claim_id`, `work_id`, `work_title`, `kind`, `value`, `unit`,
  `normalized_value`, `normalized_unit`, `assessment`, `verified`, `evidence_ids`, `result_status`。
- 可比 pair 的 `deltas` 每个是 `{from_claim_id, to_claim_id, delta, unit, delta_percentage_points,
  from_value, to_value, from_unit, to_unit, evidence_ids}`：`delta = to normalized - from normalized`。
  `unit == "proportion"` 时还给出 `delta_percentage_points = delta * 100`；其他单位该值为 null。
- `comparison_groups` 只收九个维度完整、有可唯一选择数值结果的至少两个非 inference claim；
  按完整对齐键分组。`status` 为 `consistent`（所有 normalized 值相等）或 `conflict`（不等）；
  含 `group_id`, `alignment`, `units`, `normalized_unit`, `claim_ids`, `claims`, `deltas`, `evidence_ids`。
  单个 claim 或只有 incomparable pair 时不会伪造 group/delta。

### 3.4 冲突、反证、不足和缺口

`conflicts` 由 `status == "conflict"` 的 group 产生：每组一个 `conflict_id`, `group_id`,
`claim_ids`, 原始 `results`（`value` 和原 `unit` 全部保留、assessment 可见），所有 pairwise
`deltas`, `evidence_ids`, `status: "unresolved"`。**冲突保留所有原结果；不做平均、合并值、
投票或选赢家。** 组内有几个数值就列几个，并给出所有 pair 的 delta。

- `counter_evidence`：assessment 为 `contradicted`/`mixed`，或任一 evidence relation 为
  `contradicted` 的 claim，保留 `contradicted_evidence`（evidence_id/relation/reason）及原 assessment。
- `insufficient_evidence`：有效 assessment 为 `insufficient`/`unverified`，或没有 evidence id
  的 claim；保留 assessment、reason、evidence_ids。
- `inferences`：`inference`/`hypothesis` claim，含 proposition、scope 对齐、assessment、verified、
  evidence relations；不进入比较组或 delta。
- `gaps`：`missing_dimension`（带 `claim_id`, `dimension`）、`missing_result`/`ambiguous_result`、
  `missing_evidence`、`insufficient_evidence`、`unresolved_conflict`、`no_comparable_pair`。
  `no_comparable_pair` 只表示显式所选 claim 里没有可比对；**不**表示文献里不存在可比结果。

### 3.5 `synthesis` 与 `markdown`

```json
{"question": "...", "status": "conditional_conflict | conditional_agreement | no_comparable_claims",
 "scope": "...", "statements": [{"statement_id": "S1", "type": "...", "text": "...",
 "conditions": {}, "claim_ids": [], "evidence_ids": [], "inference": false}],
 "limitations": ["..."], "inference_claim_ids": [],
 "counter_evidence_claim_ids": [], "insufficient_evidence_claim_ids": [], "gap_count": 0}
```

statement 的 `type` 可为 `conditional_conflict`、`conditional_comparison`、`gap`、
`counter_evidence`、`insufficient_evidence`、`inference`。对比 statement 的 text 以
`Conditional on ...` 明列全部条件和规范化单位，带 claim id 与证据 id；冲突 statement 不
平均也不裁决。推断 statement 的 `inference: true`，单独呈现。没有可比组时生成 `gap`
statement，绝不编造结论。`limitations` 固定说明仅限所选 claim、九维门、无平均/无显著性、
T15 assessment 的保守边界及推断隔离。

`markdown` 是同一 JSON 内容的确定性 Markdown 报告：标题、问题、比较矩阵、有条件的综合、
可比 delta、冲突、不可比 pair、反证、证据不足、推断、缺口和 limitations。矩阵的每个数据格
都以 `value (ev: <evidence_id>, ...)` 或 `(ev: none)` 结尾，Markdown 和 JSON 使用同一证据 id。

## 4. 可执行测试与三论文 demo

全部测试仅用系统临时目录里的合成 SQLite/HTML/请求；不联网、不调用真实模型、不读真实论文、
笔记或附件，也不改仓库内文件。`tests/test_arle_compare.py` 包含 T15 的 fake verifier
脚本 provider 与三篇合成论文（SyntheticLM 的精度研究、复现、规模实验）。

```bash
python -m unittest discover -s tests -p "test_arle_compare.py" -v
python -m unittest tests.test_arle_compare.ThreePaperComparisonDemoTests -v
```

三论文 demo 通过真实 `seed-fixture` → `ingest` → T15 `verify-claim` → `arle compare` 的
子进程通道构造三篇合成论文，并包含 `%`/`proportion` 转换、可比 delta、冲突保留原结果、
不同 budget 不可比、推断单独标记、insufficient 证据与 contradicted 反证；断言 JSON 与
Markdown 都带证据 id。测试还覆盖 split/budget/model/dataset/metric 及 version/baseline/
task 不等或缺失、单位不兼容、未知 claim、空参数、只读（数据库字节/目录不变）、输入排序
无关和每格 evidence ids。

## 5. 已知边界与非目标

- 只比较显式 `--claims` 的已持久 claim；没有自动检索、相关性打分、语义匹配或跨库发现。
  `--question` 是报告框架，不决定纳入哪些 claim。
- 单位换算只覆盖百分数族与 `proportion`；其他单位必须文本相同。没有统计显著性、置信区间、
  方差、样本量、舍入或因果判断。delta 只是坐标化后的算术差。
- 对齐值是字符串/标量等价（空白折叠、casefold）；不做语义同义判断，例如 `test` 与 `dev`
  永远不同。`version/baseline/task` 必须存在于 reported fields（见第 2 节），否则该 claim
  缺维不可比。`ambiguous_result` 不猜选中哪个数值字段。
- T16 复制 T15 的 assessment；不重新验证 claim、不改 T15 的证据核验结果，`verified` 只是
  “有证据且已存 supported”的便利布尔值。T15 的 insufficient/unverified/反证仍保留。
- 没有写库、没有新 migration、没有缓存/批量运行/外部模型调用；比较输入规模受 SQLite 和显式
  claim id 列表限制。未做真实论文数据上的性能压测或语义质量评估。
- 本地测试环境为 Windows + Python 3.12；CI 在 Linux 运行同一套标准库 unittest。
