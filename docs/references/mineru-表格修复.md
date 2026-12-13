# MinerU 表格核对与修复

适用于单份 PDF 经本地 MinerU 4.x 生成的 ZIP。包根须包含 `markdown.md`、`structured_content.json` 和 `middle_json.json`，两份 JSON 须使用带零基物理页索引的 `pages[].blocks` 结构。本流程为试用路线的读者层后处理，使用 Python 3.11+、Pandoc 和原 PDF。

## 1. 筛查候选和定位正文

可只列 ZIP 文件名快速筛选。4.3.0 Flash 实测的 `page_31_table_2.jpg` 指向 PDF 物理第 32 页，`2` 是该页块索引。其他版本或档位可能采用不同命名。实际是否需要修复取决于结构旁证和正文渲染结果。

~~~sh
unzip -Z1 "$ARCHIVE" | rg -i '(^|/)page_[0-9]+_table_[0-9]+\.(jpe?g|png|webp)$'
python3 adapters/repair_mineru_tables.py --archive "$ARCHIVE" scan > "$RECORDS/table-scan.json"
~~~

命令从仓库根运行。`ARCHIVE` 指原 MinerU ZIP，`RECORDS` 指本次运行已有的记录目录。扫描无须解码图片。报告用两份 JSON 的表格类型、物理页、区域和资产路径交叉确认，再定位 Pandoc 实际识别的 Markdown 块。

| 扫描状态 | 后续动作 |
| --- | --- |
| `existing_gfm` | 原稿已能渲染成管道表格。对照源页核对，尤其检查合并关系及有语义的颜色和标记。 |
| `review_required` | 已唯一定位无语言标记的表格代码围栏，或纯图片的独立段落。对照同页证据逐格确认后才可替换。 |
| `needs-review` | 缺失或冲突的旁证、重复块、复杂 HTML、含说明的图片或其他未覆盖的表示。先保留原块，记录具体缺口和候选页。 |

## 2. 从原 PDF 确认单元格

文本型 PDF 优先用 `pdftotext -bbox-layout` 的文字和坐标，结合原页边框核对表头、行列、空白格和标点。文字层不足时，检查同页裁图或重渲染页面。本机 OCR 可辅助转录，再逐格目视核对。说明文字、脚注、合并单元格和颜色表达的关系也要核对。纯文本管道表格无法保真时，使用可保真的 HTML 表格或保留经核对的裁图，登记待复核原因。

给可替换的简单表格填写 `table-review.json`。哈希填写实际值，`asset`、`physical_page` 和 `raw_lines` 从本次扫描报告复制。行范围从 1 开始并包含两端。`rows` 第一行是表头。`verified_from` 用 `pdf-text-layout` 或 `same-page-visual`，每项须有同页证据。

~~~json
{
  "archive_sha256": "<原 ZIP 的 SHA-256>",
  "source_pdf_sha256": "<原 PDF 的 SHA-256>",
  "reviewer": "<核对者>",
  "tables": [
    {
      "asset": "images/page_31_table_2.jpg",
      "physical_page": 32,
      "raw_lines": [284, 288],
      "verified_from": "pdf-text-layout",
      "rows": [["表头一", "表头二"], ["值一", "值二"]]
    }
  ]
}
~~~

## 3. 原位替换并核对读者稿

~~~sh
python3 adapters/repair_mineru_tables.py --archive "$ARCHIVE" apply \
  --source-pdf "$PDF" --review "$RECORDS/table-review.json" --output "$RECORDS/draft.md" \
  > "$RECORDS/table-repair.json"
~~~

脚本只写新稿。它核对输入指纹、目标行范围、GFM 渲染后的逐格内容、表外 Markdown 结构和图片引用。退出码 `0` 的 `draft-ready` 表示候选均已有 GFM 或已替换，可以开始独立复核。`1` 表示写出部分修复稿且仍有待复核项，`2` 表示输入或校验失败。`scan` 成功返回 `0`。

## 4. 独立核对原 PDF 并发布

独立按原 PDF 核对原表和新稿。验收通过后，将结论与证据写入 `table-verification.json`。发布入口读取 `status: "passed"` 及 `sha256` 对象中的 `source_pdf`、`raw_zip`、`reader_markdown`，核对三个实际文件的 SHA-256。报告其余字段可记录逐格结果、评分和查看过的源页。输入有任何改动时，应重新验收。

~~~sh
python3 adapters/repair_mineru_tables.py --archive "$ARCHIVE" publish \
  --source-pdf "$PDF" --markdown "$RECORDS/draft.md" --verification "$RECORDS/table-verification.json" \
  --reader-dir "$READER_DIR" --name "$BOOK_NAME.md" > "$RECORDS/table-publication.json"
~~~

`READER_DIR` 指尚未创建的读者目录，`BOOK_NAME` 填书名。发布复用[读者版发布脚本](../../adapters/publish_mineru_reader.py)的资产处理，仅随附正文实际引用的图片。原 ZIP 保留裁图供复查。

## 专项验收目标

独立复核须达到 **95/100 或以上**，按原 PDF 逐表验收。任何漏表、错格、关键版面语义丢失、错误删图、非目标正文改动或待复核项都阻止通过。记录每张表的物理页、行列、核对结果及原件、ZIP、读者稿指纹。

| 项目 | 分值 | 检查方法 |
| --- | ---: | --- |
| 单元格内容 | 40 | 对照源页逐格核对文字、数字和标点。 |
| 结构与关系 | 25 | 核对表头、行列、空白、合并、说明和视觉编码。 |
| 渲染及资产 | 20 | 实际渲染并检查表格、必要图片、失效链接和遗留代码围栏。 |
| 替换范围 | 10 | 比较原始稿和成品，确认表外字节一致。 |
| 可追溯证据 | 5 | 保留指纹、逐表核对记录和复现步骤。 |
