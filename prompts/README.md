# 常用手工提示词

## 产品化任务交接

- [PDF 转 Markdown 产品化 R1：OpenDesk 桌面生态 + Shopable Station 网页生态](PDF转Markdown产品化R1-新对话任务书.md)：用于新对话继续核对产品架构、完善 PRD，并先完成三份可点击 HTML 交互预览；不是直接让 Codex 跳过设计阶段写生产代码。

## 电子书格式与内容修复

把下面任选一份提示词和**已转换的电子书 Markdown** 一起交给 AI，不需要重新转换原书。按任务复杂度选择：

- [简版：单本快速修复](ebook-md-电子书格式内容修复-简版.md)：适合网页版或一次性处理，修复书名和章节层级、排版及明显的 OCR 错误，保留正文含义和图片引用。
- [通用版：完整修复规则](ebook-md-电子书格式内容修复-通用版.md)：仓库内可复用的通用整书规范。
- [原始完整版：705 行电子书格式与内容修复规范](ebook-md-电子书格式内容修复-完整版.md)：用户在 EBOOK-MD-INTERACTIVE-WORKBENCH-R1 提供的逐字原始版本，作为完整修复规则的来源依据；不得以通用版代替或据其重建。
- [多语言版](ebook-md-电子书格式内容修复-多语言.md)：用于明确要求多语言电子书处理的任务。

这里的「内容修复」只指纠正可确认的转换错误、清理非正文杂质，不改写或补写原书。这些文件是长期保留的手工参考，不是生产运行时提示词。

- **如果要修复本仓库生成的运行包或页面单元**：使用正式的 [Markdown 修复 Skill](../skills/markdown-format-repair/SKILL.md)，遵守页面标记、图片顺序和写回边界。
- **如果手上还是 EPUB 原文件**：参见[原生 EPUB 转 Markdown](../skills/native-epub-to-markdown/SKILL.md)。

## 目录约定

- `prompts/`：长期复用、由人选择和粘贴的提示词。新增时用主题命名，并在本页注明适用场景。
- `references/prompts/`：工作流提示词，以 Workflow 或契约登记为准；不在这里维护副本。
- [`.prompt/`](../.prompt/README.zh.md)：跨对话临时交接，不放长期手工模板；测试提示词在 `tests/prompts/`。
