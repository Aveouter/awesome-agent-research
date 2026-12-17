# ARLE PDF 逐页解析与证据页码定位契约（T11）

本文档固定 T11 在 [T10 HTML/文本解析与 Passage 契约](arle-ingest.md) 之上新增的本地 PDF
逐页解析、证据 locator 与可选依赖。范围：调用者显式给出的本地 PDF 文件、逐页 blocks、
页码/bbox 定位与无文本页的明确状态。非目标：OCR、版面重建、表格/图表提取、检索、下载、
密码破解或模型调用。T06 的 envelope、显式 DB、命令发现和 T10 的 `DocumentVersion` / `Passage`
身份与 SQLite 表完全复用；本票不新增 migration。

## 1. 安装与 CLI

```bash
python -m pip install -e ".[pdf]"       # 安装可选 PyMuPDF 依赖
python -m arle --db /path/outside/repo/arle.sqlite ingest-pdf \
  --work-id WORK_ID --input /tmp/paper.pdf \
  [--source-url URL] [--version-label LABEL]
```

- `[pdf]` extra 只包含 `PyMuPDF>=1.24.3,<3`（1.24.3 是首个提供顶层 `pymupdf` 模块的版本）；基础安装仍是纯标准库，未安装 PyMuPDF 时 HTML/文本命令不受影响。
- `ingest-pdf` 是独立 command 模块 `arle.commands.ingest_pdf`，由现有命令发现机制自动注册。
- 沿用 T06：`--db PATH` 在子命令之前（或 `ARLE_DB`），数据库必须在 Git 工作树之外；所有响应是同一
  JSON envelope，成功退出码 0，失败退出码 1。
- `--input` 必须是调用者显式给出的本地路径（后缀 `.pdf`，大小写不敏感），不会读取 URL、扫描目录或
  访问 `--source-url`；不会隐式下载或自动安装 PyMuPDF。
- 既有的 `get-passage --passage-id` 和 `list-passages --version-id` 可直接读取 PDF 版本与 Passage。
  复用 T10 身份：`kind="pdf"`，`version_id`、`passage_id`、`sha256` 和 `content_sha256` 的公式不变。

## 2. `ingest-pdf` 成功 data

```json
{
  "version": {
    "version_id": "<uuid5>",
    "work_id": "<uuid5>",
    "sha256": "<raw PDF bytes sha256>",
    "source_url": "https://example.invalid/paper.pdf",
    "version_label": "pdf-v1"
  },
  "passage_count": 2,
  "created": true,
  "passages": [
    {
      "passage_id": "<uuid5>",
      "version_id": "<uuid5>",
      "section": null,
      "ordinal": 1,
      "locator": {"format": "pdf", "page": 1, "block": 1, "bbox": [72.0, 59.1, 190.1, 75.6]},
      "content_sha256": "<normalized passage text sha256>"
    }
  ],
  "page_count": 3,
  "pages": [
    {"page": 1, "status": "extracted", "block_count": 1},
    {"page": 2, "status": "ocr_required", "block_count": 0},
    {"page": 3, "status": "extracted", "block_count": 1}
  ]
}
```

- `version`、`passage_count`、`created`、`passages` 与 T10 的 `IngestOutcome` 形状及语义相同：Passage 摘要
  不含 `text`，正文通过 `get-passage` 按 ID 读取；`passages` 按 `ordinal` 升序。
- 每个有文本的块生成一个 Passage。`section` 恒为 `null`：T11 不做标题推断。块文本只把空白折叠为
  单个 ASCII 空格并去首尾空白（与 T10 `normalize_text` 一致），不改写词句、不补连字符、不 OCR。
- `page_count` 是 PDF 的页数；`pages` 逐页按 1-based 页码排列，每项是 `page`、`status`、`block_count`。
  `block_count` 是该页生成的 Passage/block 数。
- 无文本块（或只有空白/只有图片）且可正常打开的页：`status="ocr_required"`、`block_count=0`，
  不生成该页 Passage，并在成功 envelope 的 `warnings` 追加
  `{"code":"ocr_required","message":"Page 2 has no extractable text; OCR is required."}`。不猜内容，不自动 OCR。
- 已打开但某页文本无法读出：该页 `status="inaccessible"`、`block_count=0`，不生成 Passage；其他页仍可入库，
  并追加 warning `{"code":"pdf_page_inaccessible","message":"..."}`。
- 混合文档（有文本页 + 空/不可读页）成功入库；全文档没有任何可提取文本时不写任何行：
  有 `ocr_required` 页则报错 `ocr_required`，否则报错 `pdf_inaccessible`（`data: null`）。
- `pages` 是每次解析返回的页面状态视图，不是独立的持久表；T11 不新增 migration，也不改 T10 的
  `document_versions` / `passages`。重复摄取会重新解析并返回同样的 `pages`。

### 2.1 locator 与坐标

`locator` 固定为：

```json
{"format": "pdf", "page": 1, "block": 1, "bbox": [x0, y0, x1, y1]}
```

- `page` 是 1-based 页码（不是 PyMuPDF 的 0-based page index）。
- `block` 是该页内 1-based 的文本 block 序号，按 PyMuPDF `get_text("blocks", sort=True)` 的阅读顺序，
  只统计生成了 Passage 的非空文本块。
- `bbox` 是 PyMuPDF 该文本块的 `[x0, y0, x1, y1]` 浮点坐标（PDF page points；原点在左上，y 向下）。
  单行块与 `page.search_for(text)` 的矩形一致；多行块是整块所有行的包围盒。不是推断或重新计算的标点坐标。
- `format` 与 T10 HTML/文本 locator 的 `format` 字段一致；page/block/bbox 始终存在。

## 3. 输入校验与错误码

解析在打开/写入数据库之前完成；被拒绝的输入不写 `document_versions` 或 `passages`。所有预期失败沿用
T06 envelope，`data: null`，一条 `{"code","message"}`。

| code | 条件 |
|---|---|
| `invalid_pdf` | 不是可打开的 PDF（坏文件/空字节）；不读取任何内容，不猜 |
| `pdf_encrypted` | 加密或需要密码的 PDF；不提示/不尝试密码，不读取内容（inaccessible） |
| `pdf_page_limit_exceeded` | 声明页数超过 `MAX_PDF_PAGES=1000`；在逐页提取之前拒绝 |
| `pdf_dependency_missing` | 未安装可选 PyMuPDF；message 含 `python -m pip install -e ".[pdf]"` |
| `ocr_required` | 全文档没有任何可提取文本且有 OCR 页；message 列出需要 OCR 的页码 |
| `pdf_inaccessible` | 全文档没有任何可提取文本且页面均无法读取 |
| `input_not_found` / `input_symlink` / `input_directory` / `input_not_regular_file` | 与 T10 相同；路径本身是符号链接时拒绝，不跟随 |
| `unsupported_input_type` | 后缀不是 `.pdf`（大小写不敏感） |
| `input_too_large` | 文件大小 > 25 MiB（25 * 1024 * 1024 字节；等于上限允许） |
| `input_unreadable` | stat/open/read 的 OS 错误 |
| `work_not_found` / `ingest_conflict` / `invalid_source_url` / `invalid_version_label` / `database_error` / `usage_error` | 复用 T10/T06 语义 |

- 读取上限为 25 MiB + 1 字节；打开后复检普通文件，随后一次性读取并计算原始字节 SHA-256。
- 页数上限 1000 是 T11 新增的资源上限，默认由 `arle.parsers.pdf.MAX_PDF_PAGES` 暴露。
- 非 PDF 字节、加密 PDF 和缺失依赖都不会被当作空文档或无文本页；错误可明确区分。
- PDF 内容只是数据：不执行脚本、注释或嵌入指令，不联网。PyMuPDF 只在本模块解析时懒加载，
  import 本身不会加载它；`tests/test_arle_pdf.py` 的 missing-dependency 测试模拟了缺依赖。

## 4. 身份、重复摄取与新版本

身份公式与 T10 完全一致，`kind="pdf"`：

```text
sha256         = SHA-256(raw PDF file bytes).hexdigest()
version_id     = uuid5(DOCUMENT_VERSION_NAMESPACE, work_id + "\n" + "pdf" + "\n" + sha256)
content_sha256 = SHA-256(stored normalized passage text, UTF-8).hexdigest()
passage_id     = uuid5(PASSAGE_NAMESPACE, version_id + "\n" + str(ordinal) + "\n" + content_sha256)
```

- 相同 Work 的相同 PDF 字节与相同选项重复 `ingest-pdf`：`created: false`，version/passage ID 与 `pages` 不变，
  不新增行、不改历史。相同 `version_id` 但 `source_url` / `version_label` 不同报 `ingest_conflict`，
  由 T10 `ingest_blocks` 的提交路径回滚并拒绝覆盖。
- PDF 字节改变 → 新 `sha256` → 新 `version_id` 与新 Passage IDs；旧版本及其 locator 保留，仍可按 ID 读取。
- 另一 Work 的同字节 PDF 得到不同 `version_id` / `passage_id`（身份绑定 Work）；`kind="pdf"` 与同字节的 HTML/文本
  版本也区分。本地输入路径不进数据库、不参与身份。
- 幂等核对也经过 T10 的 stored-passages 逐项比较；同一 `version_id` 的旧 Passage 不再匹配新解析时报
  `ingest_conflict`，不覆盖历史。

## 5. 公开 Python 入口（`arle.parsers.pdf`）

```python
from arle.parsers.pdf import (
    MAX_PDF_PAGES, PAGE_EXTRACTED, PAGE_INACCESSIBLE, PAGE_OCR_REQUIRED,
    ParsedPdf, PdfPage, load_pdf, page_warnings, parse_pdf,
)
```

- `parse_pdf(data: bytes, *, max_pages: int = MAX_PDF_PAGES) -> ParsedPdf`：只接收显式 PDF bytes，纯内存、无网络、
  不写文件。`ParsedPdf` 有 `sha256`、`blocks: tuple[ParsedBlock, ...]`、`pages: tuple[PdfPage, ...]` 和
  `page_count`；`PdfPage.to_dict()` 给出上述 page/status/block_count。
- `load_pdf(path) -> ParsedPdf`：显式本地路径的 stat/符号链接/普通文件/大小/后缀校验后读取并调用 `parse_pdf`。
- `page_warnings(parsed) -> list[dict[str, str]]`：为 `ocr_required` / `inaccessible` 页生成上述 warning。
- 命令行 handler 只做参数适配：解析成功且有文本后构造 `ParsedInput(kind="pdf", sha256=..., blocks=...)` 并调用
  T10 `ingest_parsed`，再追加 `page_count` / `pages` 与 warnings。

## 6. 可执行验证与演示

`tests/test_arle_pdf.py` 在 runtime 用 PyMuPDF 生成两页及多页合成 PDF（无任何提交的 `.pdf` 文件），并只使用
系统临时目录中的 SQLite。第一步覆盖正常两页的页码/block/bbox（用独立 `page.search_for` 矩形核对 bbox）、
再覆盖空页 OCR flag、坏文件/加密/页数上限/25 MiB/缺依赖、重复与新版本、`get-passage`/`list-passages`、
打包元数据。缺 PyMuPDF 时 PDF 依赖类会 skip 并给出安装提示，missing-dependency 与打包测试仍会运行。

```bash
python -m pip install -e ".[pdf]"
python -m unittest discover -s tests -p "test_arle_pdf.py" -v
python -m unittest discover -s tests
python .agents/skills/run-agent-paper-workflow/scripts/workflow.py validate
python scripts/check_git_boundary.py --staged
git diff --check
```

独立纵向 demo（临时目录生成合成 PDF；在仓库根目录、已安装 `[pdf]` extra 的 shell 中运行）：

```bash
python - <<'PY'
import json, subprocess, sys, tempfile, uuid
from pathlib import Path
import pymupdf

root = Path(tempfile.mkdtemp(prefix="arle-t11-demo-"))
db, fixture, pdf = root / "arle.sqlite", root / "fixture.json", root / "paper.pdf"
alias = "arXiv:2401.01011"
fixture.write_text(json.dumps({"works": [{"title": "PDF Demo", "year": 2024, "aliases": [alias]}]}), encoding="utf-8")
doc = pymupdf.open()
page = doc.new_page(width=300, height=400)
page.insert_text((72, 72), "First synthetic page block.", fontsize=12)
doc.new_page()  # textless page: ocr_required
page3 = doc.new_page(width=300, height=400)
page3.insert_text((50, 80), "Third page evidence block.", fontsize=12)
doc.save(pdf)
doc.close()

def run(*args):
    proc = subprocess.run([sys.executable, "-m", "arle", "--db", str(db), *args],
                          text=True, capture_output=True)
    print(proc.stdout.strip())
    proc.check_returncode()

run("seed-fixture", "--fixture", str(fixture))
work_id = str(uuid.uuid5(uuid.UUID("a6197933-0cfa-5bea-aaba-02aefc5296a4"), alias.casefold()))
result = run("ingest-pdf", "--work-id", work_id, "--input", str(pdf))
PY
```

预期：`page_count=3`，第 2 页 `status="ocr_required"` + 一条 `ocr_required` warning，`passages` 的
locator 分别指向 page 1 与 page 3 的 bbox；返回的 `passage_id` 可直接用于 `get-passage`。

## 7. 已知边界与未测项

- 不做 OCR：仅报告 `ocr_required`，不会生成任何占位文本，也不自动调用 OCR/模型；纯扫描的全文本为空 PDF
  会失败 `ocr_required`，不创建空版本。
- 不做标题/章节、表格、图、脚注、跨页链接结构推断；`section` 恒为 null，locator 只到 block 的 bbox，
  没有 token/字符 offset、line 编号或精确的阅读顺序重建。`sort=True` 按 PyMuPDF 的纵/横顺序，
  多栏或复杂版面可能与人工阅读顺序不同；旋转页、RTL、字体映射异常等未实测。
- 页面状态是解析响应视图，不持久化为独立表；没有 `list-pages` 命令。T11 不新增 migration。
- 密码 PDF 一律拒绝 `pdf_encrypted`，不提供 `--password`；不尝试空密码以外的授权。
- 已验证环境为 Windows + Python 3.12 + PyMuPDF 2.0；依赖范围声明 `>=1.24.3,<3`（更早的 1.24.0–1.24.2 只有 `fitz`），
  没有在 CI 的 Linux 上实际安装所有范围边界。25 MiB/1000 页上限，以及逐页异常/加密路径均有测试；未做大规模真实 PDF 性能测试。
- 没有额外依赖安装到基础环境，也不改现有 30 篇论文的 ID、状态、笔记或 artifacts。