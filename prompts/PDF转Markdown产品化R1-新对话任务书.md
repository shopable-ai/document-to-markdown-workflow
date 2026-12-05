# GOAL：PDF → Markdown 产品化 R1 — OpenDesk 桌面生态 + Shopable Station 网页生态

**任务 ID：** PDF-MARKDOWN-ECOSYSTEM-PRODUCTIZATION-R1

**本轮目标：** 把 PDF → Markdown 转换能力规划为 Shopable 生态中的正式产品。桌面端优先复用 OpenDesk，网页端优先复用 Shopable Station；转换内核独立运行，桌面和网页共享任务/结果合同。

**主产品仓库：** https://github.com/shopable-ai/document-to-markdown-workflow

**主分支：** main

**平台仓库：**
- OpenDesk：https://github.com/shopable-ai/opendesk（master）
- Shopable Station：https://github.com/shopable-ai/shopable-station（main）

**任务性质：** 产品架构复核 → PRD 完善 → OpenDesk 平台入口与桌面应用 HTML 交互预览 → Station 网页 HTML 交互预览 → 转换引擎 POC → 分阶段 Codex 实施任务 → 验收。

---

## 一、原始目标（不得漂移）

我不希望再单独开发一套与 OpenDesk、Shopable Station 并行的桌面平台和网站平台。

我要把 PDF → Markdown 变成 Shopable 生态中的一个正式产品：

1. **桌面端使用 OpenDesk。** 用户打开 OpenDesk，安装/打开 PDF → Markdown 小应用，选择 PDF，完成本地转换并得到 Markdown + assets + ZIP。
2. **网页端使用 Shopable Station。** 用户从 Station 产品页面进入，未来可以在线上传 PDF，等待服务器转换并下载 ZIP。
3. **转换内核独立。** 可选择 MinerU、Docling、Marker 等成熟引擎；不因为桌面和网页不同就强行使用同一种部署方式。
4. **统一合同。** 桌面与网页共享任务状态、输出结构、manifest、错误语义和质量验收规范。
5. **生态增长。** PDF 产品可以让用户发现 OpenDesk 的其他桌面小应用和 Station 的其他产品，形成自然的产品关系和用户关系。
6. **隐私优先。** 本地转换不强制注册、不默认上传 PDF；推广不能读取 PDF 正文、文件名或路径作为广告画像。
7. **逐步商业化。** 先验证产品使用，再决定在线转换、账号、额度、订阅和支付，不提前开发完整 SaaS 后台。

当前转换项目仍以可信、完整、可用、可复核的 Markdown 结果包交付为结束边界。本轮产品化不把知识库、RAG、知识提取和问答并入 PDF 转换产品。

## 二、用户认可的 UI 方向（必须保留）

用户明确认可上一轮回答中：

**“第一层：OpenDesk 平台入口”**

认可原因：界面排版、卡片布局、信息层级和整体美观度比此前版本好，值得借鉴甚至作为首版设计基线。

必须区分三个界面：

1. **OpenDesk 平台入口 / App Center：** 展示 OpenDesk 的平台价值、应用分类、精选应用、应用卡片、安装/打开状态。
2. **PDF → Markdown 桌面工作台：** 文件导入、模式选择、任务队列、进度、结果 ZIP。
3. **Shopable Station 网页产品：** 产品介绍、桌面下载、在线转换工作台和结果下载。

平台入口不是 PDF 转换主工作台；用户安装 PDF App 后，应能直接从 OpenDesk 应用菜单打开 PDF App。

上一轮展示的图是通用桌面应用目录视觉示意，不是已核实的 OpenDesk 真实截图。可以采用其布局和视觉方向，但不能声称现有 OpenDesk 已经有完整内嵌 App Center。需要结合真实 OpenDesk 源码确定它应由官方 App Shell、独立 App Mode App 还是 Station 网页承载。

## 三、必须先阅读的仓库文档

在主仓库读取：

1. `产品方案/README.md`
2. `产品方案/总体产品架构与方案评分.md`
3. `产品方案/桌面端PRD.md`
4. `产品方案/网页端PRD.md`
5. `产品方案/UI设计基准与视觉参考.md`
6. `产品方案/研发任务分解与验收门槛.md`
7. `references/开源PDF转Markdown方案与项目选型.md`
8. `references/pdf-conversion-throughput.zh.md`
9. `references/pdf-to-markdown-implementation.zh.md`
10. `项目需求/说明.md`、`项目需求/项目目标与范围.md`、`项目需求/需求说明.md`

这些文档已经保存了产品方向、开源项目候选和当前转换边界。不要重复撰写同样的泛泛技术调研；重点做源码差异审计和原型验证。

## 四、当前方案评分（预评估，需复核）

评分权重：

- OpenDesk / Station 现有能力复用：20%
- 用户体验与桌面、网页协同：15%
- 转换引擎质量与可扩展性：20%
- AI 辅助开发效率：15%
- 运维、可靠性和安全：15%
- 生态推广和商业价值：15%

当前架构预评估：

| 方案 | 评分 | 定位 |
|---|---:|---|
| A. OpenDesk 桌面 + Station 网页 + 共享转换内核 | 95.0 | 长期目标 |
| B. OpenDesk 本地转换 + Station 产品官网 | 94.4 | 第一阶段 MVP |
| C. Station 云端 SaaS + OpenDesk 引流 | 92.4 | 在线商业化阶段 |
| D. Station Web UI + OpenDesk 本地桥接 | 89.8 | 后续高级协同 |
| E. OpenDesk Runtime Builder 独立发行 | 89.1 | 后期独立分发 |

这些不是外部评审或真机结果。必须保留分项评分、权重、证据和扣分原因；不得为了凑到 95 分而虚增分数。

## 五、三个仓库的实际职责

### 5.1 主仓库：document-to-markdown-workflow

负责转换结果需求、开源引擎研究、产品 PRD、UI 原型、转换合同和验收规范。

本轮新增产品方案文档位于 `产品方案/`；它们是产品化提案，不改变当前 `项目需求/` 的权威，也不批准替换现有转换引擎。

### 5.2 OpenDesk：桌面平台

需要核查：

- App Mode / App Shell / Custom UI。
- App ZIP 安装、菜单入口和管理。
- App Builder。
- Command.run、事件、取消、进程组清理。
- 官方 Promotion 和应用市场入口。
- 真实 macOS / Windows 平台边界。

已经发现的重要约束，仍需按最新源码复核：

- App package ZIP 最多 4,096 项、32 MiB 压缩、128 MiB 解压；大型模型和 Python 运行时不应塞入 App ZIP。
- App Builder 当前可生成 macOS `.app` 和 Windows portable directory；不生成 MSI/MSIX、完整安装器、自动更新或签名公证，也不 cross-build。
- 官方 Marketplace 菜单目前打开配置的 HTTPS URL，不是已经实现的完整内嵌 App Store。
- `Command.run` 支持 timeout、AbortSignal、进程组取消和输出事件，但没有 detached long-running process handle、PTY 或 IPC。
- 当前 Promotion 是官方产品推广机制，不是任意第三方广告系统。

源码入口：
- https://github.com/shopable-ai/opendesk/blob/master/apps/opendesk/README.md
- https://github.com/shopable-ai/opendesk/blob/master/docs/api/script-app-packaging.md
- https://github.com/shopable-ai/opendesk/blob/master/docs/api/app-builder.md
- https://github.com/shopable-ai/opendesk/blob/master/docs/api/command.md
- https://github.com/shopable-ai/opendesk/blob/master/docs/architecture/opendesk-promotions.md

### 5.3 Shopable Station：网页平台

需要核查：

- `apps/web` 现有 Next.js 路由、站点注册和多站点运行时。
- 现有登录/注册/AuthService/Payload CMS 数据边界。
- 产品路由和域名归属。
- 文件上传、对象存储、任务数据是否已有可复用实现。
- Pricing 当前是否仍然只是 template simulation。
- `apps/template-studio` 的职责，不得把它当作 PDF 工作台。

约束：

- PDF/OCR 长任务必须放在独立 API/Worker，不在 Next.js 页面请求进程内执行。
- 当前存在认证代码不等于已经有统一的 OpenDesk + Station 跨产品 SSO。
- 当前存在支付代理不等于已有 PDF 套餐、额度和订单闭环。
- 不重复建设新的 Next.js 项目。

源码入口：
- https://github.com/shopable-ai/shopable-station/blob/main/apps/web/src/host/runtime/site-runtime-registry.ts
- https://github.com/shopable-ai/shopable-station/blob/main/apps/web/src/auth.ts
- https://github.com/shopable-ai/shopable-station/blob/main/apps/web/src/lib/api/auth.ts
- https://github.com/shopable-ai/shopable-station/blob/main/docs/productization/website-and-cli/product-definition.zh-CN.md

## 六、明确的九个任务（不能合并到一个大任务里）

### T1：平台源码审计与边界核实

重新读取三个仓库最新分支，记录 commit、源码路径、已存在能力、缺口和未决问题。更新产品方案中的事实，不能依赖旧 commit 或上一轮对话摘要。

### T2：产品 PRD 和总体架构完善

审查并完善桌面 PRD、网页 PRD、总体架构和方案评分。确认产品边界、用户路径、状态、非目标、账号、隐私和商业化阶段。

### T3：OpenDesk 平台入口 + PDF 桌面 App 交互预览 HTML

**这是强制任务，不能跳过。**

创建：
- `产品方案/交互预览/opendesk-platform-entry.html`
- `产品方案/交互预览/pdf-to-markdown-desktop.html`

要求：
- HTML 可双击本地打开。
- 不是源码展示，必须是可直接点击的真实交互原型。
- 平台入口包含顶部品牌栏、分类导航、精选应用、应用卡片、搜索/筛选、详情、安装/打开状态。
- PDF App 包含首次引擎准备、拖放/选择文件、多个文件、模式选择、任务队列、真实演示进度、取消、失败重试、成功结果、ZIP 导出演示和设置。
- 主要按钮全部有可观察行为。
- 使用明确标记的模拟数据，不执行真实 PDF 转换。
- 保存 HTML、CSS/JS（可内嵌）和截图证据。
- 在 1440×900、1280×800 和窄窗口测试。
- 逐页面给出分项评分；综合目标 ≥95，不足时继续修改。
- 用户确认之前，不进入正式生产 UI 实现。

### T4：Shopable Station 网页产品交互预览 HTML

**同样是强制任务。**

创建：
- `产品方案/交互预览/shopable-station-pdf-converter.html`

覆盖：
- 产品介绍、OpenDesk 桌面版入口。
- 在线上传工作台。
- 文件选择、模式选择、任务进度、取消、失败和成功。
- ZIP 下载演示、登录/历史演示。
- 明确告知文件将上传服务器。
- 桌面、平板和移动响应式布局。
- 本地可打开、可点击，不调用真实 API、不上传真实 PDF。
- 截图、逐项评分和修改记录；综合目标 ≥95。

### T5：引擎与安装打包 POC

同一批 PDF 对比 MinerU、Docling、Marker，必要时加入 docling.rs。测试质量、速度、内存、平台安装、模型离线、许可证、取消和故障恢复。桌面本地与云端 Worker 分别选型，不要求必须同一个引擎。

### T6：OpenDesk 桌面 MVP

只有 T3 原型通过、T5 本地引擎路线通过后才执行。交付 App Mode package、Custom UI、Engine Manager、文件队列、进度、取消、独立验收、Markdown/ZIP。不得把模型放入受限 App ZIP，不得擅自修改 OpenDesk Runtime 核心。

### T7：Station 在线转换 MVP

只有 T4 原型通过、T5 云端路线通过后才执行。交付 Station 产品页面、独立 Conversion API、持久任务、Python Worker、对象存储、授权下载、上传限制、结果过期和隔离测试。

### T8：跨平台 E2E、安全和发行验收

覆盖干净安装、离线、升级、回滚、子进程清理、任务隔离、并发、崩溃恢复、磁盘满、ZIP 完整性、隐私和许可证。OpenDesk 未有真实支持证据的平台不能写成已支持。

### T9：生态增长和商业化

MVP 有真实使用后再研究应用市场、其他小应用推荐、Station 产品中心、主动订阅、反馈、社区、跨产品账号、额度、套餐、支付和单位经济模型。

## 七、交互预览的视觉与实现要求

优先采用用户认可的 OpenDesk 平台入口视觉方向：

- 清楚的顶部品牌栏。
- 稳定的分类侧栏。
- 简洁的精选内容区。
- 统一的应用卡片网格。
- 卡片中有图标、名称、一句话价值和安装/打开状态。
- 充足留白、轻边框、适度圆角、克制颜色。
- 不要密集徽章、嵌套卡片、过度营销横幅或后台管理风格。

注意：上一轮视觉示意不是 OpenDesk 真实截图。必须重新做原创 HTML 预览，并基于 OpenDesk 源码确认实际集成方式。

## 八、执行边界

- 本轮先完成 T1/T2 的差异审计和 T3/T4 HTML 交互预览。
- 不要立即写生产 UI 或业务代码。
- 不要同时启动全部九项任务。
- 不要重写 PDF 引擎。
- 不要新建 Electron/Tauri 桌面壳，除非证明 OpenDesk 无法满足独立发行需求。
- 不要把 MinerU/Docling 模型打入 App ZIP。
- 不要把 Next.js 当作 OCR Worker。
- 不要把现有账号/支付/Marketplace 能力夸大为完整商业闭环。
- 不要强制本地用户登录或上传文件。
- 不要把 PDF 内容用于推广画像。
- 所有关键结论引用最新源码路径、官方文档或实测证据。

## 九、交付与评分

每个任务都必须报告：

1. 原始目标。
2. 本任务目标。
3. 已完成。
4. 未完成。
5. 证据（仓库、分支、commit、文件路径、截图、测试结果）。
6. 风险和开放问题。
7. 专家评分（总分 + 分项 + 权重 + 扣分理由）。
8. 下一任务及依赖关系。

方案目标评分 ≥95，但不允许伪造分数。未达到时先列出修改动作。

**新对话的第一步：** 读取本提示词列出的主仓库文档和三个仓库最新状态；复核 T1/T2；然后优先完成 T3/T4 的 HTML 交互预览。不要先写生产代码。
