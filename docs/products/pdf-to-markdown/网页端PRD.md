# Shopable Station PDF → Markdown 网页产品 PRD

> 文档 ID：PDF-MARKDOWN-WEB-PRD-R1
> 状态：需求草案，待用户确认
> Web 宿主：shopable-station / apps/web
> 首期：产品官网和交互工作台设计；在线转换服务按阶段实施

## 1. 产品定位

在 Shopable Station 现有 Web 平台中提供 PDF → Markdown 产品入口。用户可以先了解产品、查看桌面版下载和使用教程；后续可在浏览器上传 PDF，等待服务器转换并下载离线 ZIP。

网页产品与 OpenDesk 桌面 App 是同一个转换产品的两个使用入口：

- 桌面端优先本地隐私和离线处理。
- 网页端提供免安装访问、在线转换和云端任务。
- 两端共用转换任务语义、结果结构和质量验收合同。
- 不要求桌面用户为了本地转换而登录或上传文件。

## 2. 产品页面结构

建议分成三个层次：

1. 产品介绍页：价值、适用场景、质量边界、桌面下载、在线转换入口。
2. 在线工作台：上传 PDF、选择模式、查看任务和下载结果。
3. 用户服务区（后续）：历史任务、云端文件、额度/套餐、账单和账号设置。

不要把 Template Studio 当成 PDF 产品 UI。它是 Station 模板预览/控制平面，不是这个产品的业务工作台。

## 3. 用户流程

~~~mermaid
flowchart TD
  A[进入 Station PDF 产品页] --> B{选择使用方式}
  B --> C[下载并安装 OpenDesk]
  B --> D[进入在线转换工作台]
  D --> E[选择 PDF / 拖放上传]
  E --> F[校验类型、大小和页数]
  F --> G[选择转换模式]
  G --> H[创建云端任务]
  H --> I[排队 / 转换 / 独立验收]
  I --> J{结果状态}
  J --> K[下载 Markdown ZIP]
  J --> L[需复核 / 失败 / 重试]
  K --> M[可选：登录保存历史]
~~~

## 4. 功能需求

### W01 产品介绍页

- 清楚说明 PDF 转 Markdown 的价值和适用文件类型。
- 展示结果结构示例：Markdown、图片 assets、manifest、ZIP。
- 说明转换质量取决于 PDF 类型、页面布局和 OCR。
- 提供 OpenDesk 桌面版入口。
- 提供在线转换入口（只有服务上线且可用时显示）。
- 提供教程、常见问题、隐私说明和反馈。
- 不展示未经批准的真实价格、套餐和性能承诺。

### W02 上传

- 支持拖放和文件选择。
- 校验文件扩展名、MIME 和 PDF 文件头，不只依赖浏览器文件名。
- 配置最大文件字节数、页数、单用户并发和每日额度。
- 拒绝损坏、空文件、加密或不支持的 PDF，并解释原因。
- 上传前展示文件大小和将要上传到服务器的明确提示。
- 不自动扫描用户本机其他文件。

### W03 转换配置

- 提供默认模式、快速模式、高质量模式。
- UI 选项必须映射到引擎真实参数。
- 显示可能的耗时/资源影响时，必须有真实测量依据。
- 高级选项默认收起。

### W04 任务与进度

- 任务状态与桌面合同一致：queued、preparing、processing、validating、succeeded、needs-review、failed、canceled。
- 任务 ID 全局唯一。
- 进度来自 API/Worker 真实状态，不伪造百分比。
- 支持查询、取消、失败重试。
- 刷新页面或重新登录后，授权用户可以恢复任务状态。
- 游客任务需有短期匿名授权凭据，不能仅凭可猜测 task ID 访问。

### W05 结果下载

标准结果结构与桌面一致：

~~~text
<result>/
├── index.md
├── assets/
├── manifest.json
├── validation-report.json
└── result.zip
~~~

- ZIP 可离线解压。
- Markdown 图片链接为相对路径。
- 下载授权有时效，不能公开可枚举。
- 文件下载后重新校验 SHA-256。
- 结果过期前向用户明确显示时间；过期后不能返回其他用户的文件。

### W06 账号与历史

- 首期可以先不接云端历史，先完成游客或登录用户的单次任务流程。
- 若复用 Station AuthService，必须先核实 Payload CMS 成员、site 字段、cookie/session、权限和数据归属。
- 当前 NextAuth + Payload CMS 认证不等于已经存在 OpenDesk 与 Station 的跨产品 SSO。
- 登录应服务于历史、额度和付费需求，不能无理由阻止免费单次转换。
- 用户可删除历史任务及云端文件（保留义务另行说明）。

### W07 生态入口

- 展示 OpenDesk 桌面版和其他相关工具。
- 展示其他 Shopable 产品时必须使用真实可用的产品链接。
- 用户主动订阅产品更新或教程。
- 不默认订阅营销邮件。
- 不将上传的 PDF 内容、文件名或路径用于广告画像。

## 5. 服务端架构约束

Next.js 负责产品页面、认证、API 网关/代理和用户体验，不在 Next.js 页面请求进程内直接执行长时间 PDF OCR 或模型推理。

推荐服务链路：

~~~text
Station apps/web
  -> Conversion API
  -> 持久任务记录 / 队列
  -> Python Worker（MinerU / Docling / Marker adapter）
  -> 独立质量验收
  -> 对象存储（Markdown、assets、ZIP）
  -> 短时授权下载
~~~

部署分阶段：

- 本地原型：可用单机 API + 单 Worker 验证，不先上 Kubernetes。
- 单机 MVP：明确任务持久化、重启恢复和磁盘配额。
- 多 Worker：再选 Redis/RQ、Celery 或 PostgreSQL-backed queue。
- 多节点：共享对象存储、任务租约、Worker 隔离、监控和告警。

SQLite 适合单机嵌入式数据库，不应让多台主机通过网络共享同一个 SQLite WAL 文件。

## 6. 安全、隐私与资源限制

- 上传文件按用户/任务隔离。
- 检查 PDF 真实格式、大小、页数、页面尺寸和异常结构。
- Worker 使用非特权账号和独立临时目录。
- 设置 CPU、内存、执行时间、并发和磁盘配额。
- 防止路径穿越、ZIP Slip、符号链接和结果目录覆盖。
- 下载使用随机高熵授权 token 或经验证的用户权限，设置过期时间。
- 不将用户上传内容写入普通应用日志。
- 结果过期有明确保留策略和删除作业。
- 防止任务 ID 枚举和跨用户读取。
- 失败、取消和超时都要清理临时文件和子进程。
- 执行恶意/异常 PDF 的隔离测试。

## 7. Station 集成边界

源码快照：`shopable-ai/shopable-station`，`main`，commit `9a5afcb1992f5d9687d7d657b90ab7d4fc649845`。

已存在的能力：

- `apps/web` Next.js 主应用。
- 多站点运行时注册表。
- NextAuth Credentials + Payload CMS 认证。
- 登录、注册和当前用户 API。
- 定价页面，但当前内容明确属于模板模拟。

需要重新审计：

- 具体产品 route / siteId / domain 的归属。
- CMS 会员数据与 PDF 任务数据的 tenant/owner 关系。
- cookie、CSRF、API 鉴权和跨站策略。
- 当前是否有可复用的私有文件存储和上传能力。
- 当前 Pricing simulation 与真实商业报价的边界。

不允许未经核实就宣称 Station 已有统一账号、跨产品 SSO、真实 PDF 套餐、转换额度或完整支付闭环。

## 8. HTML 交互预览要求

必须先完成网页端 HTML 交互预览，再进入 Next.js 生产页面实现。

预览至少包括：

1. 产品介绍页：Hero、功能说明、结果示例、OpenDesk 下载入口。
2. 上传工作台：拖放、文件列表、文件大小和页数。
3. 转换配置：模式选择、费用/资源提示（仅模拟）。
4. 任务进度：排队、处理中、验收、取消、失败。
5. 成功结果：ZIP 下载按钮（演示态）、文件清单、过期提示。
6. 登录/历史：未登录、登录后、额度不足状态（演示数据）。
7. 移动端响应式布局。

HTML 预览不连接真实 API，不上传真实 PDF，不伪造真实转换结果；所有演示数据要明确标注。

## 9. 验收标准

| ID | 用例 | 通过条件 |
|---|---|---|
| W-A01 | 产品页 | 清楚区分桌面本地和网页在线转换 |
| W-A02 | 上传 | 超限/错误文件拒绝并说明原因 |
| W-A03 | 隔离 | 不同用户不能访问彼此任务 |
| W-A04 | 任务恢复 | 刷新页面后可恢复授权任务状态 |
| W-A05 | 取消 | Worker 停止且临时资源清理 |
| W-A06 | 下载授权 | 无权/过期请求拒绝 |
| W-A07 | 结果 | ZIP 解压、相对图片链接和哈希正确 |
| W-A08 | 过期 | 过期文件清理且不可访问 |
| W-A09 | 隐私 | 用户明确知道文件上传服务器 |
| W-A10 | 账号 | 未经确认不依赖跨产品 SSO |
| W-A11 | 服务恢复 | API/Worker 重启后任务状态真实 |
| W-A12 | 资源隔离 | CPU、内存、磁盘和执行时间有限额 |

## 10. 非目标

- 不在 Next.js 请求进程内直接执行 OCR/模型推理。
- 不首期建设复杂多云/多区域架构。
- 不把当前 Pricing simulation 当真实商业报价。
- 不默认保存用户 PDF 永久。
- 不自动订阅营销消息。
- 不在本 PRD 内实现 OpenDesk 本地桥接。


## 2026-12-06 R1 源码审计补充

本节基于 Shopable Station main 审计快照 9a5afcb1992f5d9687d7d657b90ab7d4fc649845；后续实现前必须重新核对最新 main。

### Station 当前能力边界

- 已有 Next.js 多站点运行时、产品路由、AuthService、NextAuth Credentials 和 Payload CMS 会员基础。
- 当前 Pricing 页面属于模板模拟，不能作为 PDF 产品真实价格、套餐或支付能力。
- Payload Media 使用本地媒体目录，当前公开读取策略不能直接复用为用户私有 PDF 存储。
- 本轮未发现 PDF Conversion API、独立 Worker、持久任务队列、私有对象存储、任务授权下载与 TTL 清理闭环。
- 现有 AuthService 不等于 OpenDesk 与 Station 的跨产品 SSO。

### 在线转换服务边界

- Next.js 只负责产品页面、认证和 API 网关；OCR、模型推理和长任务必须由独立 Conversion API / Worker 执行。
- T7 之前，网页工作台只能是交互演示；不得接收或上传真实 PDF。
- 正式上传必须由用户主动提交，并明确告知文件将发送到服务器；不得默认上传、静默上传或把 PDF 内容用于广告画像。
- Worker、任务数据库、私有对象存储、用户/游客授权、短时下载凭据、失败清理和 TTL 必须作为独立服务设计。
- 游客模式可作为后续产品决策，但需要高熵短期凭据和任务隔离；不能只凭 taskId 下载。
- 不得把 CMS Media、Redis 缓存、Bun API 或 Go API 直接宣称为 PDF Worker/任务队列/私有存储。

### 统一任务与结果合同

桌面与网页共用 [共享任务与结果合同](共享任务与结果合同.md)，但不共享数据库、进程或文件目录。产品状态必须按合同映射底层状态；completed 不等于 succeeded，只有独立 Validator passed 且包完整性通过才是 succeeded。

Reader Package 仍为 index.md + 可选 assets/。网页结果 ZIP 候选结构为 result/index.md、result/assets/、manifest.json、validation-report.json；manifest 和验收摘要属于产品交付封装，不是内部工程报告。

### 网页预览

[Shopable Station PDF Converter](../../../产品方案/交互预览/shopable-station-pdf-converter.html) 展示产品介绍、OpenDesk 桌面入口、在线任务演示、状态、ZIP、登录和历史记录。它不会连接 AuthService、CMS、支付、真实上传或 Conversion API。真实在线服务必须等 T7 与安全验收通过后才能开放。
