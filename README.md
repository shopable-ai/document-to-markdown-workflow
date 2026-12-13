# 文档转 Markdown 项目

这个项目把用户指定的页或完整文档范围端到端转换成真正可用的 Markdown 结果包：保留内容、文档结构和能够确认的关系；复杂视觉在授权允许时同时具有可搜索表达和最小充分的静态核对依据；Markdown 与获准随附的正文图片可以一起复制和移动。

项目在 Markdown 交付处结束，不负责知识库、问答、内容整理、图片生成或视觉重绘。

## 多应用与电子书资源管理

仓库正在建立多应用结构。新增的 [Ebook Library](apps/ebook-library/README.md) 负责电子书发现、下载前去重、资源管理和转换调度；产品目标与核心工作流见 [docs 文档中心](docs/README.md)。Ebook Library 与现有转换引擎保持职责分离；最终是否拆分独立 Git 仓库尚未决定。

想体验应用如何操作？打开[电子书转 Markdown 交互预览](workbench/product-preview/index.html)，从「使用样书」开始。预览使用模拟状态。[产品与交互设计](workbench/产品与交互设计.md)记录第一期范围、后续扩展和验收计划。

需要在浏览器里转换本机 PDF？从项目根目录运行 `python3 preview/server.py`，打开终端显示的本机地址。可批量提交整本 PDF，并下载独立验收通过的读者 ZIP。[运行说明与 UI 验收](preview/转换目标与UI验收.md)

要了解多格式电子书工作台 ebook-md（MD/EPUB/TXT/DOCX/HTML）的现有工程审计、统一架构和阶段状态，见[ebook-md R2 产品方案](docs/products/ebook-md/Markdown电子书规范化修复工作流.md)与[机器任务合同](contracts/ebook-md-workbench.yaml)。PDF 仍走独立的 PDF Workflow。

已有电子书 Markdown？可参考[简版修复提示词](docs/prompts/ebook-md/ebook-md-电子书格式内容修复-简版.md)、[多语言修复提示词](docs/prompts/ebook-md/ebook-md-电子书格式内容修复-多语言.md)和[R3.1 统一规范](docs/prompts/ebook-md/ebook-md-电子书统一规范-R3.1.md)（[提示词中心](docs/prompts/README.md)）。

章节标题或正文只有图片？用[恢复电子书图片里的章节和正文](skills/restore-ebook-image-text/SKILL.md)筛选图片、对图复核、写回 Markdown，再隔离无引用的图片。

只想清理读者副本里的失效图片链接？用 [清理 Markdown 图片链接 Skill](skills/clean-markdown-image-links/SKILL.md)，也可阅读[任务书](docs/references/Markdown图片链接清洗任务书.md)和[验收规范](docs/references/Markdown图片链接清洗验收规范.md)。默认只预览。

已有提取后的扫描插图？用[扫描插图网页交付](skills/scan-illustrations/SKILL.md)准备分批附件，让 EGO 中的网页处理原图，由本地验收交付件。

## 下游战略探索（不属于当前转换项目范围）

未来可以研究把 Markdown 结果包作为输入，发展独立的 AI 知识资产平台。但这属于下游产品方向探索，不改变当前项目在 Markdown 交付处结束的业务边界，也不构成已经批准的需求或架构基线。

- [AI 知识资产平台总体架构](docs/research/knowledge-assets/AI知识资产平台总体架构.md)：记录平台分层、知识资产与能力资产边界、应用方向和总体治理原则。
- [知识资产完整生命周期](docs/research/knowledge-assets/知识资产完整生命周期.md)：记录从来源登记、内容标准化、知识提取、归一、编译、检索、能力工程，到应用反馈、更新和撤回的完整过程。
- [电子书资源与 AI 内容产品商业机会 R1](docs/research/knowledge-assets/电子书资源与AI内容产品商业机会-R1.md)：记录海量电子书如何转化为跨书融合读物、教材、案例库、课程、Skill 和专业知识服务的候选机会及最小验证方法。

## 先看这四个文件

1. [项目说明](docs/project/项目说明.md)：用一页了解项目做什么、不做什么。
2. [项目需求说明](docs/requirements/说明.md)：直接阅读六项核心需求、非目标和两个仍未回答的问题。
3. [项目目标与范围](docs/requirements/项目目标与范围.md)：核对业务目标、优先级和结束边界。
4. [需求说明](docs/requirements/需求说明.md)：核对转换结果的十一项详细要求，以及 PDF 耗时、吞吐、资源和质量的运行需求草稿。

如果要检查这些要求从哪里来，再读[需求发现说明](docs/requirements/需求发现/说明.md)。如果要了解当前允许推进到哪里，再读[项目治理说明](docs/governance/说明.md)。

要查 PDF 转换的计时、瓶颈与候选实验，见 [PDF 转换吞吐与验收方法](docs/references/pdf-conversion-throughput.zh.md)。
有可靠文字层的单本 PDF 可优先手工试用 MinerU，适用范围和《解决复杂问题的思维》的实测证据见 [MinerU 实测与试用建议](docs/references/mineru-实测与试用建议.md)。

要从零比较现成 PDF 转 Markdown 软件、开源转换引擎与完整产品架构，见 [开源 PDF 转 Markdown 方案与项目选型](docs/references/开源PDF转Markdown方案与项目选型.md)。该文档是外部技术研究，不是当前项目的架构批准或实现状态。

要查看 OpenDesk 桌面产品、Shopable Station 网页产品、总体方案评分、桌面/网页 PRD、UI 设计基准和九个研发工作包，见 [PDF 转 Markdown 产品化方案](docs/products/产品方案总览-迁移前.md)。该组文件是产品化提案，尚未批准为当前需求或架构基线。新对话执行入口：[产品化 R1 任务书](docs/prompts/pdf-to-markdown/PDF转Markdown产品化R1-新对话任务书.md)。

## 现在已经有什么

- 中文需求文件已经形成 C01—C07 的草稿，并从历史 GOAL、TASK 和旧 requirements 恢复了完整转换、内容/结构/视觉保真、可携带结果包和可复核交付主线。
- 仓库已有较成熟的 Workflow、Skill、Contract、适配器、测试和历史运行材料；本轮规格包验证通过，扩展后的核心执行路径 82 项测试通过，但没有执行真实来源转换。
- 这些工程资产仍要逐项对照确认后的需求；“已经能运行”不自动等于“所有需求都正确”。

## 现在要确认什么

人工首先只需判断：

1. 端到端完整转换、内容与结构保真、复杂视觉保真和可携带结果包是否是正确的业务主线。
2. R01—R11 是否完整表达了可信、完整、可用、可复核的结果；R13—R16 是否充分表达了 PDF 运行时的可见性、吞吐和安全边界。
3. [样例与反例](docs/requirements/需求发现/样例与反例.md)是否能帮助区分正确结果和错误结果。
4. U-B01、U-B02 是否继续保持未决定。

在人工完成阅读、讨论、纠正和决定前，不把需求草稿写成已建立的业务范围基线。

## 文件的权威边界

| 内容 | 当前权威 | 其他材料的地位 |
|---|---|---|
| 项目目标、范围和需求 | `docs/requirements/` 中的中文 Markdown | 旧英文需求、代码和历史运行只能提供核对材料 |
| 当前项目怎样推进 | `docs/governance/` 中的中文 Markdown | 通用治理稿只是临时方法来源 |
| 实际执行能力 | `workflows/`、`skills/`、`contracts/`、`adapters/`、`tests/` | C19 以后核对保留、修改、替换或退役 |
| 正式运行证据 | `runs/<source-name>/` 的实际结果包 | 当前阶段不创建空 Run、Evidence、Verdict 或 Claim |

旧英文 `requirements/`、`governance/`、`design/`、`execution/` 和 `PROJECT-DELIVERY-WORKFLOW.md` 均为 Brownfield 或方法参考，不是当前业务权威。

根入口继续使用约定俗成的 `README.md`，不再新建第二个中文 README。其他新增人工文件优先使用中文名称；英文名称需要出现时使用小写。

## 当前阶段

当前正在完善前期需求链和配套治理文件，尚未进入人工阅读、讨论、纠正和决定，也没有建立业务范围基线、完整需求基线或架构基线。

需求与治理草稿的维护不修改执行资产，也不生成正式运行结论。另行授权的运行维护可同步相应实现与运行契约，但不据此提升需求或架构基线。
