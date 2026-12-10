---
name: restore-ebook-image-text
description: 对独立电子书 Markdown 批量筛选图片里的章、节和纯文字。对照原图恢复标题、段落和标点，写回后可隔离无引用的读者图片。
---

# 恢复电子书图片里的章节和正文

适用于已有 `.md` 和配套图片的独立读者副本。工程包、逐页单元和原始 PDF/EPUB 仍按各自工作流处理。转换完成时可用此步骤检查读者副本，逐册处理、逐册验收。

## 盘点和排序

macOS 上需能调用 `python3`、`swiftc` 和 `pandoc`，Python 环境需有 Pillow。提供原书目录时，先从 EPUB 导航、PDF 书签或已核对的纸面目录提取标题，每行一条保存为 UTF-8 文本。

图片很多时，先按文件字节数列出已引用的图片。这一步只读取 Markdown 和文件大小，可从最小一批快速查看是否有同版式的章题图。

```bash
python3 adapters/restore_ebook_image_text.py inventory "/绝对路径/书名.md" --report "/绝对路径/size-inventory.json"
```

同书同版式下，文字少、留白多的分隔页常靠前。小公式、小表和线条图也会靠前，文件大小用于决定查看顺序。跨格式、像素尺寸、压缩设置或书籍时，应重新核对大小分布。

```bash
python3 adapters/restore_ebook_image_text.py scan "/绝对路径/书名.md" \
  --report "/绝对路径/scan.json" --jobs 4
```

可加 `--expected-headings toc.txt` 对照原目录，也可用多个 `--only assets/page-002.jpg` 限定样例。报告按真实 Markdown 图片引用盘点本地栅格图，相同 SHA-256 的图片只 OCR 一次。同册章节号断档、已有标题、OCR 文本和文字框布局都用于决定先看哪张。目录精确文字匹配的差异和章号断档只是提示，可能来自简繁、重编号或原书目录缺项。

扫描报告记录每张图的 `size_bytes` 和全量 `size_order`。`review_order` 先排章题候选、纯文字候选、未识别项，再排其他图，每组按字节数从小到大。按大小排序时仍扫描全部选定图片。

| 优先级 | 如何复核 |
| --- | --- |
| `heading-candidate` | 查看整张图，结合 TOC、章节号、相邻正文与现有标题层级，核对章号、主标题和副标题。竖排章号可单独放大或用第二 OCR。稀疏竖幅的文字框用于识别分隔页。首轮无字的竖幅另跑右下局部增强，整幅原图和首轮证据保留。 |
| `text-candidate` | 逐字核对。保留标点、真段落和阅读顺序，合并段内折行。检查是否还有图表关系或字外内容。 |
| `visual-or-sparse-review` | 看图确认是否有表格、箭头、空间关系、插画或刻意留白。首轮 OCR 稀疏也可能是低对比度或装饰字。 |
| `unresolved` | 查看失败原因或无字输出，优先用放大、反色、提对比度、旋转或局部裁图复查。仍无法确认就保留图片和引用。 |

使用本机 MinerU 时，优先复用这册已保留的 middle JSON 中的页、正文、标题、边界框和阅读顺序。只有需要复识的图才另跑本地 OCR，已安装的 4.3.0 可用 `mineru-kit parse 图片 --tier flash --ocr-mode ocr --format middle_json --output 输出.json`。对照原图裁决双方的漏字、字形、标点和层级。文件名或 OCR 置信度只用于排序。带图形语义、无法确认的字符、重复章节号有冲突、同一图里同时有图表和正文的情况，保留对应图或引用，记录待复核项。

## 用脚本生成排版草稿

优先复用扫描报告里的 OCR 字符和坐标。脚本按坐标确定阅读顺序，用行距、标点和编号生成段落与标题候选。中文段内的版面折行可以合并，相邻英文单词保留空格。已有标题会列在对应图片旁，便于核对章号、主副标题与层级。

```bash
python3 adapters/restore_ebook_image_text.py draft "/绝对路径/书名.md" \
  --report "/绝对路径/scan.json" --output "/绝对路径/review.draft.json"
```

可用 `--only` 限定图片。`draft` 复用现有 OCR 结果，不重新识图，也不调用大模型。查看候选与原图，确认文字、段落、标题和纯文字属性后，把已核项目整理成正式复核 JSON。草稿中的 `needs-review`、未填写的复核者或缺失的标题层级都会阻止应用。混合标题、列表或目录结构先列出 OCR 块供核对。准确的常规段落在复核和写回后即可交付。

## 提交复核、预览和写回

在书目录外保留 JSON 复核记录，避免把包含资产路径的记录当成仍在使用该图的文件。顶层填 `markdown_sha256` 和 `edits`。每项从报告抄入 `asset`、`line` 和图片 `sha256`，并填实际 `reviewer`。只有看完原图、核完文字与版面，并确认无需保留视觉信息，才填 `visual_review: all-text-verified`。

| `kind` | 专有字段 |
| --- | --- |
| `heading` | `title` 和 `level`（H2–H6，以本书层级为准），可加 `paragraphs` 保留同图正文。 |
| `text` | `paragraphs` 为已对照原图确认的纯文字字符串数组，每个元素是一段。 |
| `duplicate-heading` | `title` 按原图记录，`title_equivalent` 按书稿写法记录经确认等价的完整标题，并附现有标题行号 `existing_heading_line` 和原始 Markdown 行 `existing_heading_source`。章号、标题或副标题有任何增量，应保留图并复核，不能仅凭相似率去重。 |

```bash
python3 adapters/restore_ebook_image_text.py apply "/绝对路径/书名.md" \
  --report "/绝对路径/scan.json" --review "/绝对路径/review.json"
```

默认输出 diff。核对插入位置、段落和标题层级后，在同一命令加 `--write`。明确要求清理图片文件时再加 `--quarantine`。写回后重新解析 Markdown、核对所有仍有效的引用，并逐项确认图片和备份 SHA-256。仅将书目录 `assets/` 中已没有书内引用的目标移入备份。如果其他项目会跨目录引用这本书的图片，只写回 Markdown，待跨目录引用一并核对后再清理文件。

备份目录 `.ebook-image-text-backup/` 保存旧 Markdown 和迁移的图片。`intent.json` 先落盘，`applied.json` 列出最终写回和迁移结果。遇到中断，先比对当前 Markdown 和 intent 的前后哈希。需要回滚时先按原相对路径恢复图片，再恢复旧 Markdown。原报告只绑定原版书稿，写回后重扫描才会产生适用的新报告。

## 可选的 GPT 排版复核

写回后仍有标题层级、段落边界或列表缩进难以统一时，把受影响的小节及相邻标题交给 GPT，使用[仅限排版的提示词](../../prompts/ebook-md-图片文字回填后的排版复核.md)。先比对它给出的原文和修改后片段，再应用确认的排版差异。疑似 OCR 漏字、字形或标点仍回看原图，书稿内容、资源路径和锚点继续保留。

## 评审与放行

按照[评分卡契约](../../contracts/acceptance-scorecard.yaml)选独立复核者。样例至少覆盖竖排章号、低对比度正文、含字流程图、跨章同名、同一图多处引用及写回失败。扩展到整册或通用时，先锁定人工标注集，再报告章节/正文的召回率、误报数、未决数、耗时与原图/终稿的字符差异。两张真图的成功只能支持两张样例。

逐项核验来源保护 10 分、结构映射 14 分、内容完整 23 分、图形保真 23 分、来源与未知 10 分、资产链接 10 分、覆盖 5 分、恢复 5 分。至少 95 分，且原图可追溯、内容无静默遗漏、共享引用完好、所有输入锁定、独立验收及各维度下限均通过，才可给出相应范围的通过结论。
