# 文档转换产品方案与 Markdown 电子书修复工作台

> 状态：产品化提案，待用户确认；不是当前转换需求基线，也不是已实现产品。
> 研究快照：2026-12-06
> 主仓库：shopable-ai/document-to-markdown-workflow（main）

## 这组文档解决什么问题

把 PDF → Markdown 转换能力规划成 Shopable 生态中的可分发产品：

- **桌面端：OpenDesk** 承载 PDF 转 Markdown App Mode 小应用，复用桌面 Runtime、窗口、菜单、安装与应用管理。
- **网页端：Shopable Station** 承载产品官网、在线工作台和后续在线转换服务，复用现有 Web 平台。
- **转换内核：独立运行**，可选择 MinerU、Docling、Marker 等成熟引擎；桌面本地运行与网页服务器运行可以使用不同部署方式。
- **共享合同：统一任务语义、输出目录、manifest、质量验收和错误模型**，不强求桌面与网页共用数据库或文件存储。
- **生态增长：让 PDF 工具成为 OpenDesk 和 Shopable Station 的自然入口**，但不强制注册、不偷偷上传本地文件、不做侵扰式推广。

## 阅读顺序

1. [总体产品架构与方案评分](总体产品架构与方案评分.md)：产品关系、五种架构方案、评分权重、推荐路线和现有平台边界。
2. [桌面端 PRD](桌面端PRD.md)：OpenDesk 小应用的用户、界面、任务、引擎安装、隐私和验收要求。
3. [网页端 PRD](网页端PRD.md)：Shopable Station 产品页面、在线转换工作台、API/Worker、账户和安全要求。
4. [UI 设计基准与视觉参考](UI设计基准与视觉参考.md)：保存用户认可的“OpenDesk 平台入口”布局方向，区分平台入口与 PDF 转换工作台。
5. [研发任务分解与验收门槛](研发任务分解与验收门槛.md)：九个工作包、依赖关系、阶段门和量化验收。
6. [新对话任务书](../prompts/PDF转Markdown产品化R1-新对话任务书.md)：复制到新对话继续推理、完成 HTML 交互预览并形成后续 Codex 任务。

## 权威边界

| 内容 | 权威位置 | 本组文档的地位 |
|---|---|---|
| 转换结果必须满足什么 | `项目需求/` | 继续作为当前转换需求权威 |
| 转换引擎与开源项目研究 | `references/开源PDF转Markdown方案与项目选型.md` | 外部技术候选证据 |
| 当前转换工程事实 | `workflows/`、`skills/`、`contracts/`、`adapters/`、`tests/` | 实现事实，以源码和测试为准 |
| 产品化、桌面/网页入口和生态方案 | `产品方案/` | 提案，待讨论和确认 |
| OpenDesk Runtime 能力 | `shopable-ai/opendesk` 对应源码与文档 | 由 OpenDesk 仓库维护 |
| Shopable Station Web 能力 | `shopable-ai/shopable-station` 对应源码与文档 | 由 Station 仓库维护 |

当前转换项目仍以可信、完整、可用、可复核的 Markdown 结果包交付为结束边界。本组文档只规划如何把转换能力包装成桌面/网页产品，不把知识库、问答或知识资产平台并入转换产品。

## 当前结论

- 长期目标：OpenDesk 桌面产品 + Shopable Station 网页产品 + 独立转换内核。
- 第一阶段推荐：OpenDesk 本地转换小应用 + Station 产品官网；暂不建设完整云端转换 SaaS。
- 第二阶段：验证在线转换需求后，再建设 Station API、持久任务、Worker 和文件存储。
- 第三阶段：再决定跨产品账号、套餐、额度、支付和生态增长能力。
- 用户认可的“第一层：OpenDesk 平台入口”布局作为首选视觉方向，但目前只是对话中的概念示意，不是已经验收的真实 OpenDesk 截图或现有功能。

## 尚未决定

- OpenDesk 平台入口最终是官方 App Center、独立 App Mode 小应用，还是 Station 网页中的产品中心。
- 本地首选引擎最终采用 MinerU、Docling 或其他候选。
- Station 在线服务的第一版是否允许游客转换、免费额度和登录门槛。
- 是否需要独立于 OpenDesk 的桌面安装包。
- 是否以及何时建设跨产品统一账号、订阅和付费。
- Linux 桌面发行是否纳入首期；不得假设当前 OpenDesk App Builder 已支持 Linux。

以上未决事项不得由实现代码、历史 UI 或 AI 推测自动关闭。


## ebook-md R1：Markdown 电子书规范化修复\n\nMarkdown 修复是独立产品任务，productId 为 `ebook-md-repair`，不复用 `pdf-to-markdown`。审计与执行合同见[Markdown 电子书规范化修复工作流](Markdown电子书规范化修复工作流.md)。交互入口为 `preview/index.html`，其 Markdown 工作台入口打开 `preview/ebook-md-workbench.html`。当前页面实现文件导入、预检和本地预览；Python 修复入口已建立，但尚未在受控本地宿主中完成端到端联调。\n\n## R1 执行与交互预览

本轮源码审计和产品合同复核已形成独立记录：

- [T1/T2 源码审计与架构复核](T1-T2源码审计与架构复核.md)
- [共享任务与结果合同（候选，待评审）](共享任务与结果合同.md)
- [三个 HTML 交互预览入口与测试说明](交互预览/README.md)

T3/T4 预览页面：

- [OpenDesk 平台入口](交互预览/opendesk-platform-entry.html)
- [PDF 桌面工作台](交互预览/pdf-to-markdown-desktop.html)
- [Shopable Station 网页产品](交互预览/shopable-station-pdf-converter.html)

预览验收由 GitHub Actions 的 Playwright 工作流执行；截图和测试报告生成后写入交互预览目录。当前页面仅为演示，不执行真实转换、不上传 PDF，也不代表生产 UI 已实现。
