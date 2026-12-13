# 文档转换产品方案与 Markdown 电子书工作台

- [PDF 上传前本地预检与成本分流](./PDF上传前本地预检与成本分流.md)：在上传前本地检测 PDF，按处理成本与利润潜力选择网页快速通道或桌面客户端。

> PDF 产品化部分：产品化提案，待用户确认；不是当前 PDF 转换需求基线或已实现产品。  
> ebook-md 部分：R2 的 T1/T2 审计与架构设计已完成；T3–T6 仍待真实实现和验收。  
> 研究快照：2026-12-06  
> 主仓库：shopable-ai/document-to-markdown-workflow（main）

## 一、PDF 转 Markdown 产品化

这组文档将 PDF → Markdown 转换能力规划成 Shopable 生态中的可分发产品：

- **桌面端：OpenDesk** 承载 PDF 转 Markdown App Mode 小应用，复用桌面 Runtime、窗口、菜单、安装与应用管理。
- **网页端：Shopable Station** 承载产品官网、在线工作台和后续在线转换服务，复用现有 Web 平台。
- **转换内核：独立运行**，可选择 MinerU、Docling、Marker 等成熟引擎；桌面本地运行与网页服务器运行可以使用不同部署方式。
- **共享合同：统一任务语义、输出目录、manifest、质量验收和错误模型**，不强求桌面与网页共用数据库或文件存储。
- **生态增长：让 PDF 工具成为 OpenDesk 和 Shopable Station 的自然入口**，但不强制注册、不偷偷上传本地文件、不做侵扰式推广。

### PDF 阅读顺序

1. [总体产品架构与方案评分](总体产品架构与方案评分.md)：产品关系、五种架构方案、评分权重、推荐路线和现有平台边界。
2. [桌面端 PRD](桌面端PRD.md)：OpenDesk 小应用的用户、界面、任务、引擎安装、隐私和验收要求。
3. [网页端 PRD](网页端PRD.md)：Shopable Station 产品页面、在线转换工作台、API/Worker、账户和安全要求。
4. [UI 设计基准与视觉参考](UI设计基准与视觉参考.md)：保存用户认可的“OpenDesk 平台入口”布局方向，区分平台入口与 PDF 转换工作台。
5. [研发任务分解与验收门槛](研发任务分解与验收门槛.md)：九个工作包、依赖关系、阶段门和量化验收。
6. [新对话任务书](../prompts/PDF转Markdown产品化R1-新对话任务书.md)：复制到新对话继续推理、完成 HTML 交互预览并形成后续 Codex 任务。

### PDF 权威边界

| 内容 | 权威位置 | 本组文档的地位 |
|---|---|---|
| 转换结果必须满足什么 | `docs/requirements/` | 继续作为当前转换需求权威 |
| 转换引擎与开源项目研究 | `references/开源PDF转Markdown方案与项目选型.md` | 外部技术候选证据 |
| 当前转换工程事实 | `workflows/`、`skills/`、`contracts/`、`adapters/`、`tests/` | 实现事实，以源码和测试为准 |
| 产品化、桌面/网页入口和生态方案 | `产品方案/` | 提案，待讨论和确认 |
| OpenDesk Runtime 能力 | `shopable-ai/opendesk` 对应源码与文档 | 由 OpenDesk 仓库维护 |
| Shopable Station Web 能力 | `shopable-ai/shopable-station` 对应源码与文档 | 由 Station 仓库维护 |

当前 PDF 转换项目仍以可信、完整、可用、可复核的 Markdown 结果包交付为结束边界。PDF 产品化文档不把知识库、问答或知识资产平台并入 PDF 转换产品。

### PDF 当前结论与未决事项

- 长期目标：OpenDesk 桌面产品 + Shopable Station 网页产品 + 独立转换内核。
- 第一阶段推荐：OpenDesk 本地转换小应用 + Station 产品官网；暂不建设完整云端转换 SaaS。
- 第二阶段：验证在线转换需求后，再建设 Station API、持久任务、Worker 和文件存储。
- 第三阶段：再决定跨产品账号、套餐、额度、支付和生态增长能力。
- OpenDesk 平台入口布局目前是概念方向，不是已验收的真实平台截图或生产功能。
- OpenDesk 入口形态、引擎选择、游客额度、付费、独立安装包和 Linux 发行范围仍未决定，不得由代码或 AI 推测自动关闭。

## 三、全球电子书翻译与出版商业方向

[全球电子书翻译与出版商业方案 R1](全球电子书翻译与出版商业方案-R1.md)：研究作者合作型多语言本地化、电子书发行、流量验证、收益模型和后续平台化路线。该方向属于 ebook-md 的下游商业应用探索，不改变 ebook-md 转换内核边界；当前为方案，不代表翻译/出版系统已实现。

## 二、ebook-md R2：多格式电子书工作台

**产品定义：多格式电子书转换与 Markdown 规范化工作台。**

- 正式任务：`EBOOK-MD-MULTIFORMAT-WORKBENCH-R2`
- 独立产品 ID：`ebook-md-repair`
- PDF 仍使用：`pdf-to-markdown`，两者不能混淆。
- 现有工作台：`preview/ebook-md-workbench.html`
- 新增工作台入口：继续由 `preview/index.html` 提供链接；保留原 PDF 工作台。
- 桌面执行目标：OpenDesk 受控本地 Runner。
- 网页平台：Shopable Station 先保留产品入口和 UI 预留，不建设完整云端 SaaS。

### ebook-md 权威文档

1. [R2 产品定义、T1 审计、T2 统一架构与后续验收](Markdown电子书规范化修复工作流.md)：本产品唯一架构说明，后续增量更新此文件。
2. [机器任务、Adapter、Canonical Markdown 与质量验收合同](../contracts/ebook-md-workbench.yaml)：精确字段、格式矩阵、状态和安全不变量。
3. [原始 705 行 Markdown 电子书修复规范](../prompts/ebook-md-电子书格式内容修复-完整版.md)：逐字恢复的原始规则，不得由通用版替代。
4. [手工提示词目录](../prompts/README.md)：简版、通用版、原始完整版及适用边界。


**重要边界：** `preview/ebook-md-workbench.html` 目前只是前端交互原型；MD 修复、EPUB Pandoc 转换、DOCX Workflow 是独立代码资产，尚未通过本地 Runner 与 HTML 串成一次真实任务。仓库既有 `workbench/` 是 PDF collection 的只读观察工作台，不是 ebook-md 后端。

### ebook-md 当前阶段

- **T1 已完成：** 已核对 Markdown、EPUB、DOCX、PDF 的现有 Skill、Adapter、测试、合同和 CI；确认 TXT/HTML 尚无独立 Adapter。
- **T2 已完成：** 已确定 Input Adapter → Canonical Markdown → Repair Engine → Independent Validator → Export；采用 Markdown + 轻量 sidecar，不引入大型 AST。
- **T3 仅交互预览完成：** 三栏多格式 HTML 已通过包含 FB2 P2 候选路由的浏览器 Smoke 11/11；但 `createTask`/`cancelTask`/`retryTask` 均未启用，页面没有调用后端接口，不代表业务工作台已实现。
- **T4 部分完成：** 已有 MD fixture、EPUB Pandoc CLI POC 和 DOCX/Pandoc/OOXML 测试；仍需真实出版物样本、AnyDoc 比较和生产级校验。
- **T5 未完成：** 尚无本轮真实 Ollama/在线模型调用证据。
- **T6 部分完成：** 浏览器 Smoke 和格式转换 POC 已进入 CI；后端批量、取消、重试、安全、ZIP 和真实模型 E2E 尚未完成。

设计阶段和真实工程阶段均以 95/100 为通过门槛。不能把设计文件、模拟进度、Mock 模型或静态代码审计当作工程验收通过。

## 三、两条产品线的边界

| 项目 | PDF → Markdown | ebook-md |
|---|---|---|
| Product ID | `pdf-to-markdown` | `ebook-md-repair` |
| 输入重点 | PDF 页面、OCR、视觉结构 | MD、EPUB、TXT、DOCX、HTML 等电子书 |
| 转换内核 | 现有 PDF Workflow | 独立 Input Adapter |
| AI 修复 | PDF Workflow 自身流程 | 复用 Markdown Repair Engine |
| 质量验收 | PDF 页面/结构/视觉合同 | 正文、章节、图片、表格、代码、公式和来源定位 |
| 本轮关系 | 保持现状，不重做 | 独立扩展，不混淆任务合同 |

两者可以在 OpenDesk 或 Station 中拥有统一入口，但不能因此合并产品 ID、Adapter、状态机或验收责任。
