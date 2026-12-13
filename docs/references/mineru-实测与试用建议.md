# MinerU 实测与试用建议

> 历史测试运行产物保存在本机 `tests/runs/`，默认不提交 Git。路径与产物类别说明见[测试运行记录与 Workflow 结果的区别](../../tests/TEST_RUN_OUTPUTS.zh.md)。下文保留历史证据路径作为可复制定位信息。

## 《解决复杂问题的思维》整书实测

2026 年 12 月 5 日在 macOS arm64 上测试 OpenDataLab MinerU 4.3.0。原 PDF 共 281 页，每页均可提取原生文字。使用 `mineru-kit parse --pages all --tier flash --ocr-mode auto --format zip`，实际走本机 Flash `txt` 原生文本解析与 DocVortex 0.7.2 版面分析。原件 SHA-256 为 `da9ae8bcbf74e99260b32e7f824e175146ad899817e2809c76f70b8f9871b773`，转换前后一致。运行报告（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/REPORT.zh.md`，未纳入 Git）

| 项目 | 实测结果 |
| --- | --- |
| 代表页 | 物理页 1、57、141、236、281，转换命令用时 21.14 秒。 |
| 整书耗时 | 转换命令墙钟用时 **43.41 秒**，退出码 0。安装、代表页试跑和验收均在这段计时之外。 |
| 逐页覆盖 | 两份结构化旁证均按原顺序覆盖 **281/281 页**，无缺页、重复或空记录。 |
| 正文与表格 | 279/281 页与 `pdftotext -layout` 的归一化字母及数字序列一致。原始 Markdown 中有 14 张管道表格和 5 张以代码块呈现的表格。 |
| 待复核 | 120 个 Markdown 标题统一为二级标题。物理第 4 页有一条标题提前。 |

用户阅读本书结果后，反馈 MinerU 版质量明显更好，转换也明显更快。另找到一份同名旧 Markdown，使用一至三级标题，可辅助复核章节层级。旧稿的输入指纹、生成流程和转换耗时尚未找到，同源同机的速度倍数与准确率差值待测。当前实测做了页覆盖、内容和资产核对，读者层仍需复核，Workflow A 的 A7 独立验收尚未运行。

## 表格裁图审计与精简读者版

2026 年 12 月 6 日逐一核对 19 张 JPEG。19 张均为表格裁图，共 2,908,802 字节。原始 Markdown 的图片引用数为 0，Middle JSON 与 Structured Content 均引用了这 19 张图。逐张目视确认，表头加粗和交替底纹用于阅读，分组与对应关系可以由表头和单元格表达。逐表与原 PDF 对照后，归一化文字连同标点均吻合。逐表审计 JSON（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/full-flash/reader-asset-audit.json`，未纳入 Git）

精简版将物理第 32、105、111、183、249 页的代码块转成 Markdown 表格，每个单元格均与原 PDF 的行列坐标核对。第 183 页的二维优先级矩阵保留两轴与四个交叉结果。复验确认精简版能渲染出全部 19 张表格，目录只需存放一个 Markdown 文件。精简读者版（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/reader/解决复杂问题的思维.md`，未纳入 Git）

这 5 张表在 Middle JSON 的表体中保留了空格对齐的文本。DocVortex 0.7.2 将这类表体渲染为代码围栏。其余 14 张表有 HTML 表体并输出为 GFM 表格。19 张裁图均符合 `page_<零基页索引>_table_<块索引>.jpg`。复用时先按文件名筛查，再以结构 JSON、实际正文块及源页证据确认需修复项。按此流程从原 ZIP 重建的读者稿与精简版逐字节一致。[表格核对与修复](mineru-表格修复.md) · 本次筛查报告（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/table-repair/scan.json`，未纳入 Git） · 复跑读者版（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/table-repair/reader/解决复杂问题的思维.md`，未纳入 Git）

独立复核从原 PDF 的矢量边框重建了 19 张表，成品的 262 个单元格全部匹配，表格专项 100/100。发布时核对了独立报告所登记的原件、原 ZIP 和 Markdown 的指纹，读者目录只随附一个 Markdown 文件。独立验收（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/table-repair/EXPERT.zh.md`，未纳入 Git） · 验收后发布版（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/table-repair/reader-verified/解决复杂问题的思维.md`，未纳入 Git）

## 后续优先试用范围

- 新转换使用[单书转换入口](../../adapters/convert_mineru_pdf.py)，由本地 MinerU 直接生成 ZIP，再发布正文引用的资产。尝试目录只保存 `reader/` 和 `evidence/`。原始裁图按需从 `evidence/raw.zip` 提取，避免散图留在输出目录。[运行说明](../prompts/pdf-to-markdown/mineru-单文件PDF转Markdown.md#先试代表页再处理目标页)
- 有可靠文字层的单本 PDF，先用这版 MinerU Flash 试跑正文、章节起始页和含表格或复杂排版的页。代表页的文字、阅读顺序、标题层级和图表可接受时，再用同一配置跑整书。[单文件手工提示词](../prompts/pdf-to-markdown/mineru-单文件PDF转Markdown.md)
- 整书仍要核对物理页覆盖、阅读顺序、章节层级和需要保留的图片或表格。代表页出现明显缺失，或遇到扫描件、复杂图表及其他超出本次样本的版式时，按该样本另做对照，再决定采用哪条路线。
- 日常保存或分发读者版时，只随附正文实际引用且有阅读价值的图片。对于只在结构旁证中引用的裁图，将原始 ZIP 作为工程存档，按需临时解压复核。若单靠表格无法表达原版的合并单元格、颜色或图形关系，保留对应裁图并在正文引用。
- 若评估将 MinerU 纳入生产默认路线，用同一原件、同一机器和同一验收口径对照现行流程，分别记录转换命令用时和到独立验收完成的总用时，按源页核对质量差异。[现行生产运行契约](../../contracts/workflow-a-production-runtime-context.yaml)

## 本机产物

- 已核对整书和试跑 Markdown 的图片引用数均为 0，清理了这两次运行分别解压出来的 19 张和 1 张重复裁图。原 ZIP 的 SHA-256 均通过复验。清理记录（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/table-repair/loose-image-cleanup.json`，未纳入 Git）
- 原始 Markdown（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/full-flash/raw/markdown.md`，未纳入 Git） · 原始 ZIP（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/full-flash/raw.zip`，未纳入 Git）。如需迁移工程证据，保留原始 ZIP 即可，解压时使用原有内部目录结构。整书 ZIP 的 SHA-256 为 `634c45ec073b1acdf541d2f424e312a462b01c7316f67ab8d26ce8a07d4d95ac`。
- 整书命令（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/full-flash/run.zsh`，未纳入 Git） · 转换日志与计时（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/full-flash/parse.log`，未纳入 Git） · 逐页核对 JSON（本机历史测试记录：`tests/runs/mineru-single-pdf-20261205.zMs3f9/full-flash/verification.json`，未纳入 Git）。这些链接指向本机 `tests/runs/`，该目录由 Git 忽略。
