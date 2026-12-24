# Reader M0：EasyRead 接口与 PDF.js 原版阅读实测（#86）

> 状态：**未通过 · 未解锁 #74**。这是 M0 的实测记录，不是通过报告。R00-01 的完整浏览器基准与 R00-04、R00-06 尚未完成；下文只把实际观察到的结果列为证据。三个 EasyRead 开关本轮均为关闭，关闭原因是验证未完成，而不是断言上游不支持。
>
> 计划依据：[#73 实施版 2026-12-23](https://github.com/Aveouter/awesome-agent-research/issues/73)、[#86](https://github.com/Aveouter/awesome-agent-research/issues/86)。实测日期：2026-12-24（UTC+8）。

## 0. 结论摘要

- **已有可用证据**：F1/F2 合成 PDF 生成器与 7 个契约用例通过；EasyRead v1.5.4 的版本、导入去重、全文哈希 ID、双语块读取、三条样例批注、块级 `/open` 和重启持久化均已在本机隔离库实测。
- **未完成**：PDF.js 基准只跑到了“装载、连续滚动、选中第 2 页第二个重复句”；在跨栏选区步骤出现测试脚本错误后中止，Table 1 框选、缩放与返回没有实测。R00-04 的界面事件/批注写入测试和 R00-06 的两种阅读界面对照也未完成。
- **阻断**：Windows 受限令牌下重新启动 Chromium/Edge 时，浏览器内部 IPC 报 `Access to the path ... denied` / `mojo ... Access is denied`；后续用户要求不使用 computer use，因此没有继续通过桌面窗口补测。需要换一个可运行浏览器的环境或获准在完全权限下重跑。
- **当前开关**：`paper_blocks` 关闭、`reader_notes` 关闭、`deep_link` 关闭。三条都是“验证未完成，暂不启用”，不是“不支持”。原版主阅读面按 #73 仍是 **PDF.js viewer**，但其基准尚未通过，不能把未验证的渲染器带入 #76。
- 本文不声称 #86 已完成；在 #74 的前置条件中，“基准实测通过”仍未满足。

## 1. 实测环境

| 项目 | 值 |
| --- | --- |
| 操作系统 | Windows 10.0.26300（x64） |
| Python | 3.12.10；PyMuPDF 2.0（`fitz`/`pymupdf`） |
| Node / npm | 24.21.0 / 11.19.0 |
| 浏览器 | Microsoft Edge 159.0.4402.72（Chromium 159，UA 含 `Edg/159.0.0.0`） |
| PDF.js | 6.5.438；官方 `pdfjs-6.5.438-dist.zip` 的 `web/viewer.html`，另用同名 npm 包核对版本 |
| EasyRead | v1.5.4，commit `d9af52a383135a502857bbf51729115faaca019b`，MIT，`GET /api/version` → `{"api":1,"version":"1.5.4"}` |
| EasyRead 运行方式 | 从源码在独立 `EASYREAD_HOME` 的隔离目录运行；`--port 0` 后用 `.server.json` 发现端口；未碰真实库，未占 ARLE 的 8765 |
| 浏览器初始窗口 | 内容区 2543 × 1303 CSS px，DPR 1.5；**不是** #84 的 1440×900、DPR 1、60 Hz 正式基准，数值只作 M0 初测 |

隔离与运行说明：EasyRead 是在 DSH 的 Windows 沙箱里从源码启动的。该沙箱中 `tempfile.mkdtemp()` 会把目录权限改成当前受限令牌无法写入，导致原有的 PDF 准备子进程报 `PermissionError`；本地临时副本只把 `tempfile.TemporaryDirectory` 换成等价的 `os.mkdir` 临时目录（`easyread/pdf/prepare_worker.py`），没有改 API、数据格式或保存逻辑，也不把这一本地补丁带入仓库。以普通 Windows 用户运行 EasyRead 时不需要此补丁。

## 2. R00 结果矩阵

| 用例 | 状态 | 实际结果 / 证据 |
| --- | --- | --- |
| R00-01 浏览器基准 | **未通过（部分实测）** | F1/F2 生成与结构断言通过；PDF.js 6.5.438 在 Edge 159 中装载成功，重复句第二次命中可被选中；Table 1 框选、缩放后返回未测，见 §3。 |
| R00-02 隔离导入 | **已通过** | 同 F1 再导入 `new:false`、同一 ID；V2 同题不同文件得到新 ID 并新增副本；`translate=0` 后只出现 `prepare` 任务，`done_pages=0`。详见 §4。 |
| R00-03 part 与 /open | **部分通过** | 实际 1.5.4 API 读出 6 个合成双语块、3 条样例批注（rev 1）；`/open` 返回期望的 `/read/<id>#<block>`；重启后仍在。精确到重复句的定位只能靠 `quote+prefix+suffix` 的本地上下文消歧，不是 `/open` 的参数。详见 §5。 |
| R00-04 事件与写回 | **未完成** | 已核对公开 API 文档：没有选区/键盘事件订阅、批注编辑或写回的受支持入口。私有 `/api/p/<id>/ops` 不当作产品接口；未完成浏览器实测，也未把内部调用当成“支持”。 |
| R00-05 负例 | **部分通过** | 同题异版不串 ID；错误 sha 打开回根路径，错误论文 ID API 为 404；停服务后连接失败，重启保留库；契约测试覆盖未知 API 版本与超时。尚未在真实上游注入 API 版本未知/超时，也未抓包证明“外发零次”。 |
| R00-06 两界面论证对照 | **未完成** | 未在真实两套阅读界面中做两条主张、共用证据、反例的点击/换窗/丢位置对照。 |

## 3. 合成 PDF 与 PDF.js 原版基准

### 3.1 F1 / F2 生成器

`tests/reader_pdf_fixtures.py` 用固定种子 20261223 在运行时生成，不提交任何 PDF。`python tests/reader_pdf_fixtures.py --out <仓库外临时目录>` 可独立运行；`tests/test_reader_integration_contract.py` 在测试内生成并断言。

| 文件 | 页数 | 字节 | SHA-256 | 要点 |
| --- | --- | --- | --- | --- |
| `f1.pdf` | 6 | 37,527 | `c8104ad901864552d819e703ae794dd78cef66bdfc20e45821cae964078828e8` | p1 目录+6 条书签；p2 双栏、跨行 `exam-` / `ple`、同一句出现 2 次；p3 公式与 Table 1（含 +13.3 与 Caption）；p4 `/Rotate 90`；p5 只有位图、无文本层；p6 附录 |
| `f1_v2_inserted.pdf` | 7 | — | `f038335017964066d2bac1e188ebbb72ce1680e0932338e4195520edfe781075` | 同题、只在最前面插入一页 V2 cover；书签页号整体 +1；F1 第 2 页变成 V2 第 3 页 |
| `f1_cross_page.pdf` | 6 | — | — | 跨页段落：p2 末尾开始、p3 顶部续接 |
| `f1_no_bookmarks.pdf` | 6 | — | — | `get_toc()==[]` |
| `f1_encrypted.pdf` | 6 | — | — | AES-256 用户密码 fixture，`needs_pass==1`，未尝试解密 |
| `f1_corrupt.pdf` | — | — | — | PyMuPDF 与 PDF.js 打开会报错（故意损坏的字节） |
| `f2.pdf` | 100 | 1,694,987 | `00650a5653e623a8558759003cbfd0068418a78718e4e287e6df6b19aff96f4c` | 10 组 × 10 页：每组 6 页双栏文本 + 2 页表格 + 1 页公式与插图 + 1 页仅位图；每页有唯一可见 marker |

验证结果：`python -m unittest tests.test_reader_integration_contract -v` → **Ran 7 tests in 17.564s, OK**。断言包括 F1 两次命中分别在左右两栏、Table 1 标题唯一、旋转角=90、p5 文本为空且有图片、V2 书签页号 +1、无书签/加密/损坏变体、F2 的 100 页与每页槽位。

> F2 的 marker 在文本页是文本层；仅位图页把 marker 画进位图，因此 `get_text()` 为空而不是页面没有定位标记。

### 3.2 浏览器里实际得到的部分结果

浏览器原型在仓库外：本地静态服务器提供官方 `pdfjs-viewer` 与 `/fixtures/f1.pdf`；同源 iframe 中读取 `PDFViewerApplication` 与 textLayer DOM，测量结果回传到本地 HTTP 接收器。没有把原型 HTML 提交进 Git。实际跑到的结果如下（一次初测，不是 #84 的正式基线）：

- 版本：`pdfjsLib.version` = **6.5.438**；Edge UA 为 Chromium 159 / Edge 159。
- 装载后：`PDFViewerApplication.pdfViewer.pagesCount` 为 6，页面 textLayer 中能读到 F1 全部文字；一次首屏就绪采样（含一次 RAF）为 342.8 ms，但该次加载把第 2 页当成了当前页（已持久化的 viewer 状态），因此**不把 342.8 ms 当作有效的首次可读指标**。初测内存 `performance.memory.usedJSHeapSize` = 33,663,943；`total` = 46,193,467；limit = 4,395,630,592（字节）。
- 滚动：在 F1 的 `viewerContainer` 上以 1200 CSS px/s 向下滚，有效滚动距离 6410 px（约 5.3 s）。脚本 bug 使循环又空转了约 6.7 s，共 721 个 rAF 样本：p50 16.7 ms、p95 17.1 ms、max 22.0 ms。这里只报告这一原始观测，不把它计作 #84 的 30 s×3 轮正式结果。
- 第 2 页 textLayer 对 `"The evidence is stable across both readings."` 的文本命中恰好 **2** 次（左栏、右栏）。对第 2 个文本节点构造 Range 后，`window.getSelection().toString()` 等于整句；Range 外接框 329.854 × 18.667 CSS px，命中节点与选区外接框左/上差合计 1.333 px；`addRange` 的 JS 调用耗时四舍五入为 0 ms，to-next-paint 为 15.8 ms。
- **未得到**：Table 1 框选的几何对照、缩放后返回/同一锚点的误差、跨栏选区的结果、旋转页/纯图页在浏览器的行为、R00-04 的事件与回写实测。基线脚本在 `union()` 的局部变量写法错误处抛异常后中止；此后没有桌面自动化可用，未重跑。按 #86 的归口，**R00-01 仍是不通过**。

## 4. EasyRead v1.5.4：隔离启动、导入与版本

用 `EASYREAD_HOME=<临时目录>`、`--port 0` 启动，`.server.json` 给出实际地址（本次多次为 51716 / 56564 / 54879 等，端口不是固定值）。首次 `/api/library` 是 `items: []`。通过 `POST /api/import?name=f1.pdf&translate=0` 用原始字节提交，`X-Token` 来自 `/api/library`。

| 操作 | 响应 / 结果 |
| --- | --- |
| 首次导入 F1（SHA-256 `c810…828e`） | `200 {"id":"c8104ad90186","new":true,"queued":true}`；等待 `prepare` 完成（job 类型 `prepare`、状态 `done`）后 item `pages=6`、`done_pages=0`、`en_pages=0`；全局 `jobs: []`。`queued:true` 指的是准备任务，不是翻译任务；`translate=0` 未触发翻译。 |
| 再导入同一个 F1 | `200 {"id":"c8104ad90186","new":false,"queued":false}`，库仍 1 个 item。 |
| 导入 V2（SHA-256 `f038…1075`，同标题） | `200 {"id":"f03833501796","new":true,"queued":true}`；准备完成后 `pages=7`；库中两个 item 的 `title_en` 相同，但 ID 分别是 `c8104ad90186` / `f03833501796`（前者等于 SHA-256 前 12 位）。 |
| 文件副本 | 库目录下每个 ID 各有自己的 `source.pdf`；共 2 个 `source.pdf`。重复导入同一个文件没有多出 item。 |
| `GET /api/p/c8104ad90186/part/paper`（未加块、未翻译时） | `schema:2`，`meta.page_count:6`，`meta.pages` 6 项（含旋转页的 `w/h` 交换：第 4 页 792×612）；`blocks: []`，`translation.scope:"未开始"`，`done_pages:[]`。说明 `translate=0` 只入库/准备，不产生正文块。 |
| `GET /api/p/c8104ad90186/part/reader`（初始） | `data:{schema:2,rev:0,edits:{},notes:{},paper_note:{},progress:{}}`，带 `version`。 |
| 关闭服务再启动 | 旧端口连接失败；在同一个 `EASYREAD_HOME` 重新启动后，两个 item 仍在（6 / 7 页），同一论文的 `part/paper` 仍 200，`/open` 仍 302 到同一路径。 |

### 4.1 合成双语块与三条样例批注

为验证“已存在的块/批注”的读取形状，在隔离库中通过 EasyRead 自带的 `easyread blocks ... --from ... --done ...` 与 `easyread merge ... --from ...` CLI 注入合成数据（不是模型产物，也不证明外部页面有写接口）：

- `part/paper` 之后返回 **6 个块**（`s2-1`, `s2-2`, `s3-1`, `s4-1`, `s5-1`, `s6-1`），每个有 `id`、`type=para`、`page`、`en`、`zh`、`box`。`s2-1`（第 2 页）的 `en` 是重复句两次，`zh` 是两句可区分的合成中文；`s2-1.box=[0.1,0.12,0.45,0.24]`（这是测试给的手工框，不是上游推断的坐标）。`s3-1` 在第 3 页。
- `part/reader` 之后为 `rev:1`，`notes` 恰好 3 条（`n-sample-1`=note、`n-sample-2`=question、`n-sample-3`=highlight）。三条都有公开数据的字段：`id, anchor, key, quote, prefix, suffix, kind, color, body, created, updated`。
- 两条 note 的 `quote` 都是重复句，它在 `s2-1.en` 中位于字符偏移 0 与 45，单看 quote 不能区分。用 **公开响应里** 的 `quote + prefix + suffix` 在块原文中核对后，n-sample-1 只匹配偏移 0、n-sample-2 只匹配偏移 45（`annotation-resolution.json` 的本地记录；测试 `test_R00_03_stub_reads_bilingual_blocks_and_three_notes` 固定了同一逻辑）。这能证明“能定位到原句文本的偏移”，但**不是** `/open` 直接接受 quote/offset 的证明。
- `/open?sha256=<F1>&block=s2-1` → `302 /read/c8104ad90186#s2-1`；`/open?sha256=<F1>` → `/read/c8104ad90186`；`/open?sha256=<V2>` → `/read/f03833501796`。**实测的 1.5.4 对未知 `block=p1` 也直接 302 到 `#p1`，不校验块存在**，所以客户端必须先用 `part/paper` 的块 ID 自己校验。
- `part/paper` 只在 CLI 注块后才有 blocks（之前 0 个）；未配置模型中译时没有真实译文。真实翻译内容的语义、质量不在这张票里验证；合成数据只证明数据流/字段形状。

## 5. 负例与接口边界的已核实部分

- 同题异版：V2 与 F1 仍有同一个 `title_en`，但 ID 不同、页数 6 vs 7，证明不能按标题匹配；全局 `jobs: []`。
- 错误输入：`/open?sha256=000…` → `302 /`；`/api/p/000000000000/part/paper` → `404 {"error":"Paper not found"}`。
- 离线：停掉 EasyRead 后连接被拒；重启后库内记录与 `/api/p/.../part/paper` 的 data 仍可读。
- 契约替身：在 `tests/test_reader_integration_contract.py` 的本地 `ThreadingHTTPServer` 上验证了 `/api/version`、`part/paper`、`part/reader`、`/open` 302 的格式，以及未知 API 版本（api=2）和 0.5 s 延迟下 0.05 s 超时；这些替身测试**不证明真实上游在这些故障下的行为**。
- 只查了公开文档中的 `/api/*`：未见选区/键盘事件的接收接口、批注编辑或写回接口；`/api/p/<id>/ops` 是页面内部接口（文档明确说未列出的 `/api/*` 随时可能改），因此不把它写入依赖。**R00-04 的“能否接收/保存/回读”仍记为未完成**。
- 未做真实网络抓包，“外发零次/静默外发零次”不能判定；只观察到 `translate=0` 未产生翻译任务。

## 6. 三个开关（本轮结论）

| 开关 | 结论 | 依据 / 限制 |
| --- | --- | --- |
| `paper_blocks` | **关闭（验证未完成，暂停启用）** | 公开 `part/paper` 能读出已存在的双语块、块 ID、页码、`box`；但未完成 R00-01/R00-04/R00-06，按 #86 的启用门槛默认关闭。不是声称上游不支持。关闭时用本地 PDF.js 文本层/后续本地解析承担。 |
| `reader_notes` | **关闭（只读形状已实测，但不启用）** | `part/reader` 的 notes 形状、三条样例与上下文消歧已通过；没有公开的批注写/编辑接口，写回不可用；完整 M0 未过。即使以后启用也只能是**读取 + 逐条复制为本地批注**，不双写、不覆盖本地修订。 |
| `deep_link` | **关闭（只证实块级 302，不是精确原句门）** | `/open` 只能带 `block`；重复句的两次出现要靠本地 `quote+prefix+suffix` 消歧后再定位，仅段级信息不能满足“精确原句通过”。未启用时用 #77 的本地锚点与返回栈。 |

所有开关关闭时的**降级行为**：原版 PDF、查找、选文、复制、私人批注、私人脉络和查看旧译文仍由本地路径负责（#76–#82）；没有 EasyRead、没有模型时不阻塞原版阅读；没有模型时只影响新译文。读不到/版本不符时明确显示“待核对”，不得猜。

## 7. 与 #74–#85 的复用/补齐

| 票 | 可直接复用（已实测） | 需要本地补齐或仍待验证 |
| --- | --- | --- |
| #74 | 无 | 基础工程尚未开工；#86 的基准未通过，**不要解锁**。 |
| #75 | `/api/version`、`/api/library`、`.server.json` 发现端口的形状；导入返回 `id/new/queued`；同题异版按 SHA 区分 | 实际启动/会话/迁移接口仍需实现；不把临时端口写死 |
| #76 | PDF.js 6.5.438 能加载 F1；第 1 页文字可读，第 2 页重复句有 2 个文本命中 | PDF.js viewer 的选择/返回完整基准、旋转、纯图页、表格框选、缩放待补测 |
| #77 | Range/选区 API 能得到正确文本和第 2 次命中；`quote+prefix+suffix` 能消歧文本偏移 | 锚点/返回栈/视口与几何还原、跨栏与重开续读待测，不能由 #86 的文本偏移直接替代 |
| #78 | EasyRead 的授权/缓存只读路径的接口形态；“无模型仍可读原文/批注”的降级方向 | 中译服务、发送范围授权、本地缓存、取消由本地实现；未实测真实翻译服务 |
| #79 | 无外部依赖的选词翻译需用 #77 选区 + #78 服务 | 本次未验证；不能借 EasyRead 界面事件补位 |
| #80 | `part/reader` 的 notes 字段形状可读；`quote+prefix+suffix` 可消歧（只作为对照） | 本地私人批注唯一写入、备份、回链由 #80 实现；不双写 |
| #81 | 已验证 `part/paper` 的 `en/zh` 块形状与页码；只读已有译文/合成数据的路径可用 | 段落对照、回跳、队列、断点续译；缺失上游时走本地块 |
| #82 | #80 的私人记录为本票输入 | 研究问题→主张→反例→证据的 UI 与数据完全本地实现 |
| #83 | #82/#80 的来源 ID、版本、锚点约束 | 不依赖 EasyRead 或 #81；只生成候选 diff，不自动改库 |
| #84 | 只能作原始初测参考（非正式基准）：见 §3.2 的滚动 p95 与内存采样 | 用同一生成器重建 F1/F2；正式 1440×900、DPR1、60Hz、30 s×3 轮测量尚未执行 |
| #85 | 隔离数据目录、离线重启仍可读、哈希 ID 的实测经验 | 最终启动/恢复指南与完整验收矩阵尚未完成 |

## 8. 复现命令（本机已执行）

```powershell
# 1) 生成 F1/F2（仓库外目录；需要 PyMuPDF）
python tests/reader_pdf_fixtures.py --out D:\temp\reader-r00-fixtures
# 2) 固定生成器和公开 API 契约（7 个用例）
python -m unittest tests.test_reader_integration_contract -v
# 3) 既有检查
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

浏览器原型（不提交）：下载 `pdfjs-6.5.438-dist.zip` 解压；把生成器输出放到同源 `/fixtures/`；`python -m http.server 58111 --bind 127.0.0.1`；在 Edge 中打开 `http://127.0.0.1:58111/pdfjs-viewer/web/viewer.html?file=/fixtures/f1.pdf#page=1`。`?file=` 需 URL 编码。原型 harness 用 iframe 里的 `PDFViewerApplication.pdfViewer` 与 `.textLayer` 读取页数、textContent、Range 和 `performance.memory`；结果只写到仓库外。

## 9. 未验证 / 本轮阻断

1. **R00-01**：F1 原版基准的 Table 1 框选、跨栏、旋转/纯图页、缩放与返回未完成；首次可读的采样因复用了持久化页码而作废。
2. **R00-04**：没有完成真实 UI 事件/批注编辑/回读测试；因没有公开可依赖的事件或写入接口，不能据此启用 `reader_notes` 的写回。
3. **R00-06**：EasyRead 阅读界面与 PDF.js 原版界面的问题→证据对照未做。
4. 触发阻断的直接原因：在 DSH Windows 受限令牌下启动 Chromium/Edge 时，内部 IPC 无法建立（`Access is denied` 的 mojo 错误）；完全权限重试的审批在时限内没有返回；随后用户要求不使用 computer use，不能再用桌面窗口补测。

补充重试（2026-12-24 18:20–18:45 CST）：在受限令牌下又试了 Playwright 的 Chrome Headless Shell 161.0.8219.4（含 `--single-process --no-zygote`）与 Playwright Firefox 162.0.1（直接 CLI 和 geckodriver/Selenium）；Chrome Headless Shell 仍在 `mojo\public\cpp\platform\platform_channel.cc` 报 `Access is denied`，Firefox 未初始化 profile/未返回 WebDriver 会话。另一次完全权限请求等待 600 s 也未返回。浏览器基准仍缺，未解锁 #74。

**下一步（未解锁之前不要做）**：在有可用浏览器的普通 Windows 用户环境中重跑 PDF.js 基准（先把 `#page=1` 纳入就绪条件，避免复用上次页码），补齐 R00-04/R00-06；再根据结果重审三个开关，任何一项确实通过也仍只能在 #74 合并后由 #75 的后端适配器接入。
