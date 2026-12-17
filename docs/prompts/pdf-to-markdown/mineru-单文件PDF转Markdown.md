# 用 MinerU 将单个 PDF 转为 Markdown

把本页交给 Codex，填写输入块后执行。

## 输入

```text
PDF 绝对路径 = <填写一个本地 PDF 文件>
输出目录绝对路径 = <填写本次转换的输出根目录>
目标页范围 = all
代表页 = <可选，从 1 开始的 PDF 物理页码。留空则按版面选取>
本机 MinerU 环境或源码位置 = <可选，留空则先查现有环境>
指定 MinerU 版本或本地配置 = <可选，留空则根据本机条件和试跑结果选择>
```

目标页范围支持整书 `all` 或指定的物理页，例如 `1-3,7`。按所用 CLI 的语法传参，版面印刷页码仅供对照。只处理输入块中的这一个 PDF。

## 核对原件和本机环境

1. 确认源文件可读、输出根可写。用本机工具只读确认 PDF 总页数、加密状态、文件大小和 SHA-256，并核对目标页范围。保留原件和已有转换包。用新的运行子目录保留本次结果，若重试则另建尝试目录。
2. 先查 PATH、已知的隔离环境和本地源码 checkout。确认代码或发行包来自 OpenDataLab 官方项目，并记录实际可执行文件的路径和对应的 Python 环境。记录已安装发行版本，源码运行时再记上游 tag 或 commit，并注明 checkout 是否含本地改动。4.x 可用同一环境的 `mineru version --json` 核对版本，再查 `mineru-kit --help`、`mineru-kit parse --help`。旧版本从对应上游发行说明和本机入口的 `--help` 确认命令、页码基准、区间端点和输出选项。保留实际使用的帮助输出。[OpenDataLab 上游](https://github.com/opendatalab/MinerU) · [官方快速入门](https://opendatalab.github.io/MinerU/zh/quick_start/) · [旧版本平台指南](https://opendatalab.github.io/MinerU/zh/usage/compatibility/)
3. 检查系统架构、Python、本机计算资源，以及安装目录、缓存、临时目录、输出目录所在卷的剩余空间。优先复用兼容的隔离环境和已就绪的模型缓存。确需安装时，在有空间的位置新建独立环境，按对应上游版本安装必要依赖和权重，避免升级共享环境或删除用户文件和缓存。4.x 如支持，可先查 `mineru-kit models --help`，用 `models show` 和 `models verify` 确认所选模型组合。记录实际环境与安装路径、缓存位置及模型来源、设备、后端和解析档位。[档位与运行环境](https://opendatalab.github.io/MinerU/zh/usage/tiers/) · [模型下载与配置](https://opendatalab.github.io/MinerU/zh/usage/model_source/)
4. 解析、渲染和核对都在本机完成。禁止上传 PDF、页面图、正文及其派生内容。运行前核对生效的命令、环境变量和配置，关闭远程解析、远程 VLM 和外部 LLM 辅助后处理，并排查既有配置中的服务地址。4.x 的 `mineru-kit parse` 省略 `--remote` 和 `--remote-url` 即选择本地解析。需要联网时，仅下载官方代码、必要依赖和模型权重。模型就绪后，支持该设置的版本可用 `MINERU_MODEL_SOURCE=local` 固定权重来源。[命令行工具](https://opendatalab.github.io/MinerU/zh/usage/cli_tools/) · [模型配置及远程连接](https://opendatalab.github.io/MinerU/zh/usage/model_source/)

## 先试代表页，再处理目标页

1. 从目标范围挑少量页，尽量覆盖普通正文、章节起始，以及书中确有的图表、扫描或复杂排版。记录物理页码和选择理由。4.x 遇到有可靠文本层的 PDF，可先试 `flash`。复杂版面或试跑出现明显缺失时，根据依赖、磁盘、模型和设备条件试 `basic` 或 `standard`。需要比较配置时，用同一组代表页分别运行。结合 Markdown、同页 PDF 和结构化输出，核对文字、顺序、标题、图表及图片。[档位与运行环境](https://opendatalab.github.io/MinerU/zh/usage/tiers/)
2. 4.x 使用[单书转换入口](../../../adapters/convert_mineru_pdf.py)。从仓库根执行，使用 Python 3.11+ 和本机 Pandoc。脚本在临时目录执行本地 `mineru-kit parse --format zip`，直接从 ZIP 发布 Markdown 和正文引用的图片。按实装 CLI 已核对的语法给 `PILOT_PAGES` 和 `TARGET_PAGES` 赋值，例如 `1-3,7` 或 `all`。[命令行工具](https://opendatalab.github.io/MinerU/zh/usage/cli_tools/) · [输出文件格式](https://opendatalab.github.io/MinerU/zh/reference/output_files/)

   ```sh
   python3 adapters/convert_mineru_pdf.py --mineru-kit "$MINERU_KIT" --source "$PDF" \
     --run-root "$PILOT_DIR" --pages "$PILOT_PAGES" --tier "$TIER" --ocr-mode "$OCR_MODE"
   python3 adapters/convert_mineru_pdf.py --mineru-kit "$MINERU_KIT" --source "$PDF" \
     --run-root "$TARGET_DIR" --pages "$TARGET_PAGES" --tier "$TIER" --ocr-mode "$OCR_MODE"
   ```

   `MINERU_KIT` 和 `PDF` 分别是已核对的可执行文件和源文件的绝对路径，`TIER` 取当前档位，`OCR_MODE` 先用 `auto`。先运行第一条并核对代表页，再运行第二条。`PILOT_DIR` 和 `TARGET_DIR` 是各自尚未创建的尝试目录，父目录须已存在。多次尝试使用不同目录。
3. 检查尝试目录的 `reader/` 和 `evidence/publication.json`。原 ZIP 和转换日志分别存于 `evidence/raw.zip` 和 `evidence/converter.log`。只由结构 JSON 引用的裁图保留在 ZIP 内，转换退出时自动清理临时工作目录。需要核对结构时直接读取 ZIP 成员，需目视时按需临时提取同页成员。旧版若无法使用本入口，按实装 CLI 生成 ZIP 后使用下方发布步骤。

## 从已有 ZIP 发布或修订读者版

转换入口已自动创建尝试目录下的 `reader/`。处理已有 ZIP 或修订稿时使用 [MinerU 读者版发布脚本](../../../adapters/publish_mineru_reader.py)，按 GitHub Flavored Markdown 解析图片引用。以下命令在仓库根目录运行。`ARCHIVE` 指原 ZIP，例如 `$TARGET_DIR/evidence/raw.zip`，`RUN_ROOT` 指已有的交付根目录，`BOOK_NAME` 填书名。先创建 `records/`，发布目标 `reader/` 须使用新目录。

```sh
python3 adapters/publish_mineru_reader.py \
  --archive "$ARCHIVE" \
  --reader-dir "$RUN_ROOT/reader" \
  --name "$BOOK_NAME.md" \
  > "$RUN_ROOT/records/reader-publication.json"
```

- 默认原样发布 ZIP 内的 `markdown.md`，只随附正文实际引用的本地图。运行[表格筛查](../../../references/mineru-表格修复.md#1-筛查候选和定位正文)，核对已有表格，并找出以代码块或图片呈现的表。按同页证据逐格确认后，生成修订稿。结构 JSON 中仅用于旁证的裁图留在原始 ZIP。
- 执行表格替换后，按[表格发布步骤](../../../references/mineru-表格修复.md#4-独立核对原-pdf-并发布)，用独立验收报告核对原 PDF、ZIP 和修订稿后发布。其他有证据的正文修订可用通用发布入口 `--markdown "/absolute/path/已核对的正文.md"`。每个新增引用都用 `--reviewed-image "images/文件.jpg" "PDF 第 N 页，需保留的具体视觉信息"` 单独登记。补图文件可来自原始 ZIP 或修订稿目录，只有确有阅读缺口时才登记，例如正文未能表达的双栏读序、说话人或图形关系。
- 发布脚本检查图片路径、缺失资产和新增引用登记，要求使用新的读者目录。发布报告记录交付图片、仅存档图片数量及逐项补图理由。旧版若没有根目录为 `markdown.md` 的 ZIP，按同样的引用和补图规则整理独立读者目录。

## 验收和交付

- **执行**　记录试跑和目标范围运行各自的实际退出码、日志与产物。检查 Markdown 可读、ZIP 可解压、JSON 可解析。退出码、页覆盖、抽查质量分别记录。
- **覆盖**　从 Middle JSON 或可追溯到源页的等价旁证读取页标识，查明对应版本的页码基准，并用非首页试跑核对选页索引是否需要映射。将映射后的物理页序列与请求页序列比较，报告确认覆盖的唯一页数、缺失、重复、越界和乱序。整书与源 PDF 总页数对照，选页与实际请求对照。区分经原件确认的空白页、源页有内容但输出空白的页，以及缺失的页记录。页数相符后仍要抽查内容。[Middle JSON 格式](https://opendatalab.github.io/MinerU/zh/reference/output_files/)
- **图片**　解析 Markdown 行内与引用式图片、HTML `<img>` 以及指向图片文件的普通链接。以该 Markdown 所在目录为基准解析相对路径，确认本地目标位于结果包内、可读且能打开，记录缺失或不可移植的引用。逐项核对只由结构旁证引用的图片是否包含正文遗漏的图、图注或视觉关系。
- **表格**　按[表格核对与修复](../../../references/mineru-表格修复.md)执行，核对原页的表头、行列、文字、标点、图注及有语义的样式和合并关系。独立复核修订稿的渲染结果、替换范围及必须随附的图片。信息缺失或无法确认时，保留必要的同页裁图并标为 `needs-review`。
- **读者文件**　确认 `reader/` 内的图片集合与 Markdown 的本地图片引用集合相等，检查每项相对路径。正文没有图片依赖时，`reader/` 只含一个 Markdown 文件。仅供复核的裁图留在原 ZIP，核对尝试目录中没有解压残留。
- **质量**　对照实际源页，抽查目标范围的开头、中段、末尾及含图表、章节切换、扫描或复杂排版的页，用物理页码记录抽样范围与所见问题。检查原文完整性、阅读顺序、章节标题与层级、图表及说明。标明未能确认的项目，抽查结论只适用于已检查的页。
- **失败或需复核**　定位到具体阶段和错误。依赖、模型、网络或磁盘阻断时，在资源允许的范围内尝试可行的本地 MinerU 配置，并重新验证代表页。仍无法完成时，交付保留下来的试跑和部分结果、可复现命令与必要配置、具体报错、已确证的页码和数量，以及缺失范围。只把已验证的产物计入覆盖，缺少旁证的范围标为未知。

将验收记录写到 `records/`。最终报告列出源 PDF 总页数、请求和确认覆盖的页数、MinerU 版本或提交、实际档位与后端、进程状态、质量抽查结果、待复核事项和读者目录随附的图片数。给出读者 Markdown、随附资产（如有）、原始 ZIP 和验收记录的绝对路径。

## 已运行示例

以下为 2026 年 12 月 5 日本机实测的输入。重跑时填入新输出目录。

```text
PDF 绝对路径 = /Users/a0000/Documents/workspace_agent/knowledge/电子书废旧-已转换md/解决复杂问题的思维.pdf
输出目录绝对路径 = /Users/a0000/Documents/workspace_agent/workflow/workflow-ebook2md/tests/runs/mineru-single-pdf-20261205.zMs3f9
目标页范围 = all
代表页 = 1,57,141,236,281
本机 MinerU 环境或源码位置 = /Users/a0000/Documents/workspace_agent/env/mineru-4.3.0.qj4qEf/venv
指定 MinerU 版本或本地配置 = 4.3.0，mineru-kit parse，flash，auto，zip
```

实际环境为 macOS arm64、Python 3.12.12。该 PDF 的 `auto` 选中了 `txt`，使用本地 Flash 原生文本和 DocVortex 版面解析。试跑与整书各自保留一份 ZIP，内有 `markdown.md`、`middle_json.json`、`structured_content.json` 及 `images/`。此版 Middle JSON 的 `pages[].page_idx` 从 0 开始，选页运行仍保留原 PDF 索引。整书覆盖 281 页。19 张表格裁图均由结构旁证引用，其中 5 张在原始 Markdown 里是代码块。精简读者版按源页行列转为表格，随附图片数为 0。验收发现 120 个标题统一输出为二级标题，第 4 页有一条标题被提前。[表格审计与精简读者版](../../../references/mineru-实测与试用建议.md#表格裁图审计与精简读者版)
