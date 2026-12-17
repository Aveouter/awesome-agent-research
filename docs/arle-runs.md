# ARLE Research job 断点恢复、取消与幂等（T22）

T22 在 T18 的 research pipeline 外增加一层持久化 job：同一 run_id 可以从已完成阶段
继续，重复请求不会重做已完成 provider 调用，取消返回可审计的部分证据包。T18 的固定
pipeline、证据包 schema、预算与本地假 provider 均保持不变。所有新增测试离线运行，
不调用网络或付费模型。

## 1. CLI

所有命令沿用 T06 envelope 和显式本地 DB（--db 必须在子命令前，或设置 ARLE_DB）：

```bash
python -m arle --db /path/outside/repo/arle.sqlite research \
  --question "What accuracy does SyntheticLM report on the MiniBench test split?" \
  --idempotency-key job-key-1 --max-calls 8

python -m arle --db /path/outside/repo/arle.sqlite get-run --run-id RUN_ID
python -m arle --db /path/outside/repo/arle.sqlite resume --run-id RUN_ID
python -m arle --db /path/outside/repo/arle.sqlite cancel --run-id RUN_ID
python -m arle --db /path/outside/repo/arle.sqlite get-research-run --run-id RUN_ID
```

- research 的 data 仍是 T18 证据包，warnings 仍是 envelope warnings。新增可选
  --idempotency-key KEY。没有 key 时每次都新建 run（T18 行为）。
- get-run 返回本文件的 job view（含 stages、lease、state、stop_reason 与已持久化
  的 package/run/artifacts）。T18 直接 run_research 写入、没有 job 行的旧 run 也可读，
  显示为 state="completed"、stages=[] 的 legacy 视图。get-research-run 输出不变；
  已取消的 run 也有 research_runs 行，因此同样可读。
- resume 成功时 data 是恢复后的证据包（与 research 同形），warnings 在 envelope。
  已 completed/cancelled 的 run 原样返回，不执行任何阶段。
- cancel 的 data 是 get-run 同形的 job view；对空闲的 interrupted job 会直接产出
  state="cancelled"、stop_reason="cancelled" 的完整部分证据包。
- 稳定错误码：invalid_run_id（空/空白）、research_run_not_found、invalid_idempotency_key、
  idempotency_conflict、run_lease_held、run_lease_lost、run_corpus_changed、
  run_request_mismatch、run_checkpoint_corrupt、run_checkpoint_missing。
  provider/budget 失败仍按 T18 写入 data.execution，不是 envelope error。

## 2. 状态机与 stop_reason

job.state 的取值：queued → running → completed | cancelled；running 遭遇未处理中断
（进程异常、KeyboardInterrupt、lease 过期后崩掉的 worker）→ interrupted → running。

- queued：job 行已创建，尚无 attempt。
- running：一个持有 lease 的 worker 正在执行（lease 过期后可被新 worker 接管）。
- interrupted：上次 attempt 异常中止；保留已完成 stages，可 resume。job 的
  stop_reason 为 interrupted，error 记录异常类型和消息。
- completed：pipeline 已结束，stop_reason 是 T18 的四种之一：
  completed / insufficient_evidence / budget_exhausted / provider_error。
- cancelled：协作取消结束，stop_reason 为 cancelled。

job.stop_reason 的完整取值：completed、insufficient_evidence、budget_exhausted、
provider_error、cancelled、interrupted。只有 interrupted（以及崩溃后 lease 过期但仍
显示 running 的 job）可恢复；completed / cancelled 是终态。

被取消或被中断的 evidence package 执行部分保留 T18 的完整 schema，execution.stop_reason
额外允许 cancelled。取消时 execution.stop_detail 说明在下一阶段前协作停止；
open_questions 增加 code="cancelled" 的条目。package 可包含已完成的 passage search、
pending_claims、已 verify 的 claims / evidence、comparisons 与 citations（若已有 claim）。

## 3. 固定 stage 与 checkpoint

migration 0023 的 research_job_stages 只记录有外部副作用的 provider 调用阶段：

- stage 只有 extract 与 verify，两阶段的固定相对顺序由 T18 pipeline 决定：
  passage search → extract → verify → compare → citations。同一轮里可以按 Work 交错
  extract/verify，但 verify 绝不会先于对应 extract；stage 行的 ordinal 只追加、不重排。
- 每次 provider 调用的输入是完整 prompt。input_sha256 是 prompt UTF-8 的 sha256；
  output_sha256 是 provider 返回的原始 JSON 文本 UTF-8 的 sha256。恢复时若缓存
  文本的 sha256 与 output_sha256 不符，返回 run_checkpoint_corrupt。
- budget 记录实际用量与该次调用的限额：
  calls=1、prompt_tokens、response_tokens、estimated_tokens（UTF-8 字节）、elapsed_ms、
  max_tokens、max_calls、timeout_seconds。detail 记录 stage、work_id，verify 还记录
  该 claim 的 source claim_id。attempt 是 job.attempts 的值。
- checkpoint 的唯一键是 (run_id, stage, input_sha256)。恢复时用同样的输入命中同一行，
  直接返回已记录的原始输出，不再调用 provider；因此同一个 prompt 的 extract 或 verify
  fake call 不会重复。没有记录且不在取消重放中的步骤才会调用 provider 并追加新 stage。
- 这是确定性的“重放”恢复：确定性、只读的本地搜索/BM25/比较/引用渲染会用相同输入
  重新计算（没有副作用），完成的 provider 调用从 checkpoint 重放。重放调用仍计入
  T18 budget 计量，所以最终 execution.usage 是跨 attempt 的累计实际用量，剩余
  --max-calls / --max-tokens 仍按累计值约束。execution.timing 对应最后一次 attempt
  的窗口；逐 stage 的 elapsed_ms 保留全部 attempt 的实际耗时。

resume 前会校验 corpus_snapshot_id：创建 job 时的本地语料快照必须仍与当前一致，否则
返回 run_corpus_changed（不会用旧 checkpoint 套到新语料上），job 保持可恢复。传入的
provider name 必须与 job request 记录的一致，否则 run_request_mismatch。普通
resume（无 provider 参数）按 request 中记录的 provider/model 重新构建 provider。
--external 的 OpenAlex 发现/引用查询不是 checkpoint stage：中断后 resume 会重新执行
它们（它们是显式只读 enrichment）；取消重放不执行 external，所以 cancelled 部分包的
search_protocol.external 是未启用形状。

## 4. Idempotency key

request 指纹 request_sha256 覆盖：question、全部 limits（max_papers、max_calls、
max_tokens、max_seconds、k、call_timeout_seconds）、external、extraction_provider、
verification_provider、extraction_model、verifier_model。research_jobs.idempotency_key
有 UNIQUE 约束，数据库唯一性冲突按相同 key 的并发提交处理。

- 同 key 同指纹：复用同一 run_id。已完成则原样返回已存 package，不产生新 provider
  调用、不新增 stage；若仍是 interrupted 则按第 3 节继续补齐缺失阶段；若另一个 worker
  的 lease 尚有效则返回 run_lease_held。
- 同 key 不同指纹（包括只改 --max-calls 或 question）：返回 idempotency_conflict，
  不新建 job、不写 stage、不调用 provider、不修改原 run。
- 没有 key 的重复 request 仍和 T18 一样新建另一 run_id。

## 5. Lease 与 CAS

research_jobs 保存 lease_owner、lease_token（uuid）和 lease_expires_at（epoch 秒）。
lease 默认 300 秒；API 可用 lease_seconds/lease_clock 注入。acquire 在
BEGIN IMMEDIATE 事务中读 state/lease 后再 UPDATE（state=running、新 token、新到期时间、
attempts+1）；两个 worker 只有先到者成功，另一个得到 ArleError("run_lease_held")，
不会调用 provider。每条 stage 的 INSERT 也在 BEGIN IMMEDIATE 中重新检查
state='running' 且 lease_token 为本 worker；token 不符（lease 过期后被别人接管）返回
run_lease_lost，不能写入重复 ordinal 或同名 input hash 的 stage。每次 stage 成功写入会
续租；正常结束/中断/取消终态清空 lease。硬崩后 lease 仍在，expires_at 到期前其他
worker 会得到 run_lease_held，到期后可以接管。

围栏不只保护 stage 表：run_research 得到的连接是 lease-fenced 代理。verify_claim 的
BEGIN IMMEDIATE 事务在拿到写锁后立即校验 state='running' 且 lease_token 仍是本 worker，
不符则 rollback 并抛出继承自 BaseException 的围栏信号；该信号故意绕过 T14/T15 把
provider 异常转成 warning 的 except 分支，所以不会进入 `_persist` 改写 claims/evidence。
`_persist_run` 的 research_runs/artifacts 插入同样先 BEGIN IMMEDIATE 再校验；cache 命中
在返回 recorded 输出之前也检查 lease，失去 lease 的 stale worker 既不能重放落盘也不能
写最终 package。失效最终以 ArleError('run_lease_lost') 返回给该 worker 的调用者。expired
lease 被新 worker 接管并完成后，旧 worker 的 release 不能改动新 worker 的 claims,
evidence, checkpoint 或 package（见第 8 节回归测试）。

## 6. 取消（cooperative）

- cancel 一个正在 running 且 lease 有效的 job：只设 cancel_requested=1 并返回当前
  job view（state=running，cancel_requested=true）；不抢占 lease、不调用 provider。
  worker 在每个 passage search / extract / verify 等安全检查点查询该标志，置
  state.cancelled 并停止后续阶段，仍走 T18 的收尾（受限 comparison/citations）并
  持久化部分 package，随后 job.state=stop_reason=cancelled。
- cancel 一个 interrupted/queued（无有效 lease）的 job：取得 lease、设
  cancel_requested，用取消重放 gate：只消费已记录 stage 输出；全部消费完后在下一个
  checkpoint 停止（所有已记录阶段都进入部分包），一个 provider 也不调用，持久化
  stop_reason=cancelled 的 package 并返回 job view。
- 终态 cancel 是幂等 no-op；对 cancelled run 再 resume 返回同一部分包，不产生调用。
- 取消不会删除或改写 T15 的 claims/evidence；公开状态不变。

## 7. Migration 0023_runs

文件 src/arle/migrations/0023_runs.py（VERSION="0023"，NAME="0023_runs"）：

- 新建 research_jobs：run_id PK、question、request_json、request_sha256、
  corpus_snapshot_id、idempotency_key UNIQUE、state、stop_reason、stop_detail、
  attempts、lease_owner、lease_token、lease_expires_at、cancel_requested、error、
  warnings_json、created_at、updated_at、started_at、finished_at。
- 新建 research_job_stages：run_id FK→research_jobs ON DELETE CASCADE，ordinal，
  stage，state，input_sha256，output_sha256，budget_json，output_json，detail_json，
  attempt，created_at；PRIMARY KEY(run_id, ordinal)，UNIQUE(run_id, stage, input_sha256)。
- 为允许 cancelled stop_reason，在同一个事务内重建 research_runs 与
  research_artifacts：先复制数据到新的两张表（新 artifacts 的外键指向新 runs 名），
  删除旧 child 再删旧 parent，随后 RENAME 并把外键引用改回最终表名，重建原两个索引。
  T18 的 0022_research 字节不变（ledger checksum 仍有效）；已有 run/artifact 行、
  ON DELETE CASCADE 与 foreign_key_check 均保持。0023 还放开了原地 stop_reason
  CHECK 的旧 4 值限制 → 额外允许 cancelled；T18 流程不会产生其他值。

## 8. 可执行验证（全部离线）

```bash
python -m unittest discover -s tests -p "test_arle_runs.py" -v
python -m unittest discover -s tests -p "test_arle_research.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

tests/test_arle_runs.py 共 14 个用例，全部使用临时目录和 T18 的合成 fixture / fake
provider，覆盖：

- CLI get-run / resume / cancel 注册与 research --idempotency-key；空/未知 run_id
  的 envelope 错误；0023 ledger、research_jobs/research_job_stages 列与 cancelled
  CHECK；从 0022 带 T18 数据升级保留行/外键/级联。
- 同 key 同输入第二次 request 得到相同 run_id/package，provider 与 verifier call 数
  不增加；同 key 改 question 或 max_calls 返回 idempotency_conflict 且不新增 job。
- failpoint 在第一次 extract checkpoint 提交后抛 BaseException 模拟硬中断：
  state=interrupted、stage 的 input/output sha256 与 provider 实际 prompt/response
  一致、budget 实际值与限额齐全；resume 后 provider 总调用数只补缺失步骤，
  不重复已完成的 extract（from 1 → 2 个 extraction call，verifier 为 2；
  execution.usage.calls=4 是跨 attempt 的累计实际调用数），stage 为 4 条连续
  ordinal（extract/verify/extract/verify），再 resume 无新调用并返回同 package；
  CLI resume 路径在 mock 注入同一 fake provider 时同样只补齐缺失阶段并成功返回。
- interrupted 后 cancel 返回 stop_reason=cancelled 的部分包（pending_claims、
  空 claims/comparisons/citations、cancelled open question），provider 零新调用；
  get-run 与 get-research-run 都能读；重复 cancel 与 resume 是 no-op。
- 运行中 failpoint 在首个 extract checkpoint 后调用 cancel_research_job：只设
  cancel_requested，worker 在 verify 前停止，provider.calls=1、verifier.calls=0，
  package stop_reason=cancelled。
- 两 worker 抢同一 interrupted run：worker A 持 lease 阻塞在 verify 时，worker B
  得 run_lease_held 且零 provider call；释放后只有 A 完成，最终 4 条 stage、1 条
  research_runs 行。
- 过期 lease 接管回归：A 用 lease_seconds=10, 注入 lease_clock，阻塞在 verify；把
  lease clock 推过 10 后 B 以新 lease 接管并 completed（claims 全 supported），再释放 A。
  A 的调用得到 ArleError('run_lease_lost')；之后 claims/evidence/claim_evidence/
  evidence_checks/job/run/stage 全表快照与 B 完成后完全相同（无 unverified 覆盖、
  无重复 research_runs、无新 stage），job 仍 state=completed、lease=None。
- 第二道围栏：A 在 verify checkpoint 写入后经 failpoint 暂停（尚未到 verify_claim._persist），
  lease 过期、B 接管完成；释放 A 后其 _persist 的 BEGIN IMMEDIATE 被 fence 拒绝，
  claims/evidence 等全表快照仍与 B 完成后相同，A 得 ArleError('run_lease_lost')。
- 直接调用 T18 run_research（无 job 行）的旧 run 仍可用 get-run 读。

## 9. 边界与非目标

- 本票只提供同步 CLI + 可恢复 job；没有后台队列、守护进程、自动重试调度或跨 run
  证据缓存。
- 不修改 T19 HTTP / T20 MCP 接口（另票扩展）；它们的 get_run/research 视图不因本票
  自动改变。
- 只 checkpoint 有副作用的 extract/verify provider 调用；确定性的 search/compare/
  citations 在 resume 时重算，无外部代价。--external 的只读 OpenAlex 调用不入
  checkpoint（见第 3 节）。
- 只对 interrupted（及 lease 过期的崩溃 worker）提供 resume；T18 的 completed 四
  种 stop_reason 是终态，resume 不改预算、不重试已结束的 provider_error/budget_exhausted。
- 错误提示（error/stop_detail）可含本地临时路径外的 run id，但不写仓库笔记/human
  status/evidence_level；数据库必须在仓库外。没有联网或付费模型测试。
