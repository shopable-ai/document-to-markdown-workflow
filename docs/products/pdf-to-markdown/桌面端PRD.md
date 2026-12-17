# OpenDesk PDF → Markdown 桌面小应用 PRD

> 文档 ID：PDF-MARKDOWN-DESKTOP-PRD-R1
> 状态：需求草案，待用户确认
> 产品宿主：OpenDesk App Mode
> 首期范围：macOS 与 Windows；Linux 待平台能力审计
> 不包含：重新开发 PDF 解析引擎、强制账号、默认云上传

## 1. 产品定位

在 OpenDesk 中安装和运行的桌面 PDF → Markdown 小应用。用户通过一个清晰的桌面界面导入单个或多个 PDF，选择转换模式，查看任务进度，完成后得到可离线打开的 Markdown + assets + ZIP。

OpenDesk 提供桌面平台能力和产品分发；PDF App 提供转换工作流；实际 PDF/OCR/版面解析由独立引擎完成。

## 2. 目标用户与核心任务

目标用户：

- 需要将 PDF 电子书、技术文档、报告转换为 Markdown 的个人用户。
- 需要批量处理 PDF、希望保留图片和目录结构的开发者、研究者和知识工作者。
- 对隐私敏感、希望文件留在本机的用户。

核心任务：

1. 导入一个或多个 PDF。
2. 选择质量/速度模式。
3. 运行转换并查看进度。
4. 发现失败或需复核页面。
5. 打开结果目录或导出 ZIP。
6. 可再次运行、重试或打开历史任务。

## 3. 产品入口与两层界面

必须把两个不同层级分开：

### 第一层：OpenDesk 平台入口 / App Center

作用：让用户理解 OpenDesk 是一个桌面平台，并发现、安装和打开其他小应用。

用户认可的布局方向：

- 顶部品牌栏：OpenDesk 标识、平台定位、搜索入口、帮助/账号等次级入口（账号未接通前不显示假登录态）。
- 左侧分类导航：全部应用、文档处理、AI 工具、自动化、开发效率、已安装。
- 主内容区：一个简洁的精选应用/平台介绍区域，下方是应用卡片网格。
- 应用卡片：图标、应用名称、一句话价值、分类/标签、安装状态、主操作（安装/打开/更新）。
- 应用详情：功能说明、系统要求、权限、版本、来源、更新记录和安装按钮。
- 视觉风格：清晰的层级、克制的颜色、留白、轻边框、适度圆角、统一图标；避免大面积广告、复杂嵌套卡片和过多徽章。

此界面是产品设计目标，不是当前已存在的完整 OpenDesk Marketplace。OpenDesk 当前官方菜单中的 Marketplace 动作打开配置的 HTTPS URL；已安装 App 的菜单、ZIP 安装和管理能力另有现成机制。必须先确定 App Center 是官方产品 UI、独立 App Mode 小应用还是 Station 网页，再决定真实集成位置。

App Center 不是 PDF 转换的必经步骤。用户已安装 PDF App 后，应能从 OpenDesk 应用菜单直接打开它。

### 第二层：PDF → Markdown 工作界面

建议的主界面布局：

- 顶部：PDF → Markdown 标题、引擎状态、帮助/设置。
- 左侧或顶部任务导航：新建转换、任务队列、历史记录（若 MVP 支持持久历史）。
- 主内容区：
  - 空状态：拖放 PDF / 选择文件。
  - 已导入：文件名、页数、大小、状态、移除操作。
  - 转换配置：质量模式、OCR 语言、输出位置；复杂高级设置默认折叠。
  - 任务队列：等待、处理中、验收中、成功、需复核、失败、已取消。
  - 结果区：Markdown、assets、ZIP、验收报告和打开目录。
- 底部状态：当前任务数、引擎版本、模型状态、剩余磁盘空间（若可可靠获取）。

不要把 PDF 原文预览、复杂调参和推广卡片全部放在主界面；先保证“导入 → 转换 → 交付”主链路清晰。

## 4. 关键用户流程

~~~mermaid
flowchart TD
  A[打开 OpenDesk] --> B[从应用菜单打开 PDF App]
  B --> C{引擎已安装且可用?}
  C -- 否 --> D[引擎安装/模型准备向导]
  D --> E[校验版本与模型完整性]
  E --> F[导入 PDF]
  C -- 是 --> F
  F --> G[选择转换模式与输出目录]
  G --> H[提交任务]
  H --> I[页面解析 / OCR / Markdown]
  I --> J[独立质量验收]
  J --> K{验收结果}
  K -- 通过 --> L[生成 ZIP / 打开结果目录]
  K -- 需复核 --> M[显示页面与问题清单]
  K -- 失败 --> N[错误、重试或取消]
  L --> O[可选：发现其他 OpenDesk 工具]
~~~

## 5. 功能需求

### D01 文件导入

- 支持系统文件选择器和拖放。
- MVP 支持 PDF；其他输入格式不在本 PRD 中自动扩展。
- 显示文件名、大小、页数（页数获取失败时明确显示未知）。
- 拒绝空文件、明显非 PDF、超出本机可用资源限制的输入。
- 多文件默认分别创建任务，不合并为一本书。

### D02 转换模式

至少提供清晰的默认模式与高级选项：

- 默认/平衡：面向普通电子书。
- 高质量：面向扫描件、复杂表格或版面。
- 快速：允许降低部分识别能力，必须明确告知质量差异。

具体档位名称必须映射到引擎真实支持的参数，不能 UI 自创一个实际不生效的“高质量”。

### D03 任务状态与进度

- 状态：queued、preparing、processing、validating、succeeded、needs-review、failed、canceled。
- 展示总进度、当前阶段、页面进度（仅当引擎真实提供）。
- 不用伪造百分比；引擎没有可靠进度时显示阶段状态。
- 支持取消；取消后不再提交新页面任务，清理进程和临时文件。
- 失败要有稳定错误码、可读说明和重试建议。

### D04 输出交付

标准结果：

~~~text
<output>/<source-name>/
├── index.md
├── assets/
├── manifest.json
├── validation-report.json
└── result.zip
~~~

- Markdown 图片引用使用包内相对路径。
- ZIP 解压后不依赖程序安装目录、缓存或网络。
- manifest 记录源文件哈希、引擎/模型版本、页数、文件清单和 SHA-256。
- ZIP 生成后重新读取并校验。
- 验收未通过时不能显示“转换成功”；显示“需复核”或“失败”。

### D05 引擎与模型管理

OpenDesk App ZIP 的压缩/解压体积限制不适合塞入大型 Python 运行时、OCR 原生工具和模型。引擎与模型必须独立安装和版本管理。

需要设计 Engine Manager：

- 首次安装检测目标 OS/CPU 架构。
- 展示需要下载的引擎、运行时、原生依赖和模型。
- 下载前展示体积、版本和许可证/模型声明。
- 下载后验证 SHA-256 和文件完整性。
- 支持离线复用已安装模型。
- 支持更新、回滚、修复和卸载。
- 不把模型下载成功等同于转换功能已经验收。

引擎候选：MinerU CLI、Docling Python API、Marker CLI。首选必须由同一 PDF 测试集和干净系统安装结果决定。

### D06 历史任务

MVP 可先支持当前会话任务列表和输出目录记录。若要跨重启恢复，需要设计本地持久任务数据库、租约/状态恢复和引擎 Worker 生命周期，不可仅靠 UI 内存状态。

### D07 OpenDesk 生态入口

- 从 OpenDesk 已安装应用菜单直接打开 PDF App。
- 可在帮助/关于区域提供 OpenDesk 官网、帮助和应用中心入口。
- 转换成功后可以出现低干扰的“更多 OpenDesk 工具”入口。
- 不在每次转换时强制弹广告。
- 复用 OpenDesk 官方 Promotion 时，必须遵守其已有频次、关闭偏好和自动化期间抑制规则。
- 不读取 PDF 正文、路径或文件名用于推广画像。

## 6. 非功能要求

- 本地转换默认离线可用（首次安装/模型下载后）。
- 不要求注册账号。
- 不自动上传源 PDF。
- 引擎进程必须有超时、取消、进程组清理和资源限制。
- 文件路径和命令参数必须使用参数数组，禁止拼接 shell 命令。
- 任务目录隔离，不能覆盖其他任务。
- 支持磁盘不足、模型缺失、引擎崩溃、权限不足等可理解错误。
- 运行日志不得泄露 PDF 正文或敏感绝对路径。
- macOS / Windows 安装、升级和离线运行必须分别真机验证。

## 7. OpenDesk 技术边界

- App Mode package 由 `opendesk.app.json`、JavaScript entry 和 assets 组成。
- 通过 OpenDesk Custom UI 创建应用主窗口。
- `Command.run` 可运行本地 CLI，支持 timeout、AbortSignal 和进程组清理；它不是 detached daemon API，也没有长期子进程 handle。
- 进度可以通过有界结构化 stdout/stderr 事件、任务状态文件或另行设计的本地 Worker 协议提供；必须先验证 App Mode UI 如何订阅执行事件。
- App package ZIP 限制为最多 4,096 项、32 MiB 压缩、128 MiB 解压；模型和大型 Runtime 不应打进 App ZIP。
- 当前 App Builder 目标为 macOS `.app` 和 Windows portable directory；不生成 MSI/MSIX、安装器、自动更新或签名公证。
- 首期平台范围按 OpenDesk 当前已验证平台确定；Linux 不得提前承诺。

## 8. 交互预览必须覆盖的状态

下一轮必须先创建独立、可点击的 HTML 原型，再实现正式业务代码。

至少覆盖：

1. OpenDesk 平台入口 / App Center：分类、搜索、应用卡片、详情、安装/打开状态。
2. PDF App 首次打开：引擎未安装、安装准备、模型下载、校验完成。
3. PDF App 空状态：拖放、选择文件。
4. 多文件队列：等待、处理中、验收中。
5. 单任务详情：阶段进度、取消、失败重试。
6. 成功结果：Markdown、assets、ZIP、验收报告。
7. 需复核结果：页面问题列表。
8. 设置：输出目录、引擎版本、模型路径、离线状态。

原型可以用模拟数据，但必须标记“交互演示，不执行真实转换”。所有主要按钮都必须有真实的演示行为，不允许只做静态截图或不可点击的源码页面。

## 9. 验收标准

| ID | 用例 | 通过条件 |
|---|---|---|
| D-A01 | 打开应用 | 从 OpenDesk 已安装应用菜单打开正确窗口 |
| D-A02 | 首次引擎准备 | 缺少引擎时给出明确安装/下载流程 |
| D-A03 | 多文件导入 | 每个 PDF 独立任务、ID 唯一 |
| D-A04 | 任务进度 | 不伪造页面进度 |
| D-A05 | 取消 | 子进程和进程组停止，不留下孤儿进程 |
| D-A06 | 输出 | Markdown、assets、manifest、ZIP 完整 |
| D-A07 | 离线 | 模型准备后断网仍能完成本地转换 |
| D-A08 | 质量 | 独立验收未通过时不标记成功 |
| D-A09 | 隔离 | 不同任务输出不覆盖 |
| D-A10 | 隐私 | 不上传本地 PDF，不强制注册 |
| D-A11 | 重启 | 按已批准的恢复策略显示真实状态 |
| D-A12 | 安装 | 干净 macOS / Windows 环境不依赖开发机路径 |

## 10. 非目标

- 不在桌面 App 内建设完整知识库或 RAG。
- 不把 PDF 上传云端作为默认操作。
- 不自研 OCR 或 PDF 版面模型。
- 不首期建设支付、会员、积分、广告竞价。
- 不因未来跨平台而提前引入 Electron/Tauri 第二套桌面壳。


## 2026-12-06 R1 源码审计补充

本节基于 OpenDesk master 审计快照 2aa2527f339bb1a525e03bb835f3604893ab8465；后续实现前必须重新核对最新 master。

### 宿主边界

- 桌面应用采用 OpenDesk App Mode / App Shell / Custom UI，不另建 Electron/Tauri 壳。
- App ZIP 上限为 32 MiB 压缩、128 MiB 解压、4096 个条目。UI、业务脚本和轻量资源放入 ZIP；Python Runtime、Poppler、模型权重和大型依赖由独立 Engine Manager 安装管理。
- Command.run 支持参数数组、timeout、AbortSignal 和进程组清理，但不支持 detached/unref、长期子进程 handle、PTY 或 IPC。
- 首期转换任务由 OpenDesk Execution 管理。窗口 closeBehavior=hide 时任务可继续；用户显式退出应用时应停止受管进程并确认清理。不得承诺退出 OpenDesk 后任务仍在后台运行。
- Builder 当前输出 macOS .app 和 Windows portable directory，不等于 MSI/MSIX、自动更新或签名公证发行闭环。

### 引擎管理

- Workflow A 是现有项目基线，不得在 T5 POC 前从候选列表中排除。
- MinerU、Docling、Marker 和可选 docling.rs 均为候选；UI 不得把未测试引擎标为已选定或已安装。
- Engine Manager 负责运行时、模型、许可证、完整性校验、更新、卸载和磁盘占用展示；这些依赖不得塞入 App ZIP。
- 引擎安装、模型下载和首次联网必须有明确用户确认；本地转换不强制注册或上传 PDF。

### 任务与交付合同

桌面任务状态、进度、取消、重试和结果字段统一引用 [共享任务与结果合同](共享任务与结果合同.md)。特别要求：

- cancel-requested 与 canceled 区分；进程停止和清理确认后才显示已取消。
- Retry 创建新 attempt，不覆盖原任务证据。
- 只有独立 Validator passed 且 ZIP 完整性通过，才显示 succeeded。
- 没有可靠页级进度时只显示处理阶段，不伪造百分比。

转换内核 Reader Package 继续保持 index.md + 可选 assets/。产品 ZIP 是独立封装，候选布局为 result/index.md、result/assets/、manifest.json、validation-report.json；产品元数据不能污染 Reader Package，也不能暴露本机绝对路径或内部日志。

### 交互预览与验收

- OpenDesk 平台入口和 PDF 桌面工作台是两个独立界面；平台入口目前是概念 App Center，不得冒充已存在的完整内嵌商店。
- 独立预览文件：[OpenDesk 平台入口](../../../产品方案/交互预览/opendesk-platform-entry.html)、[PDF 桌面工作台](../../../产品方案/交互预览/pdf-to-markdown-desktop.html)。
- 预览不得执行真实转换或读取 PDF 正文；只可读取文件名和大小用于演示。ZIP 内容必须标记 demo。
- 正式 UI 实现仍受用户确认门槛约束。
