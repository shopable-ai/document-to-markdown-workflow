# ebook-md R1 · Markdown 电子书修复工作台审计与执行合同

> Task ID: EBOOK-MD-INTERACTIVE-WORKBENCH-R1  
> 审计基准：2026-12-06，仓库 main  
> 状态：源码证据审计完成；本文件定义 Markdown 修复产品边界，不代表生产服务已上线。

## 1. 结论

本项目已经具备可复用的 Markdown 修复内核片段，但尚未形成面向独立电子书的端到端产品任务：

- 已有完整文档修复 Skill：`skills/markdown-format-repair/SKILL.md`。
- 已有页面单元内容修复 Skill：`skills/markdown-content-repair/SKILL.md`；它的输入范围、页标记与写回策略针对 Workflow 页面单元，不能直接当作整本电子书产品合同。
- 已有模型路由器：`adapters/markdown_model_router.py`，配置在 `config/markdown-post-merge-models.toml`；默认路由顺序为 LAN Ollama、LAN SSH Ollama、Codex CLI。必须运行时核验模型可用性，不能从配置推断已连通。
- 已有保守格式化器：`adapters/markdown_post_merge_formatter.py`；它面向合并后的 Workflow 文本，具有确定性整理与模型路由能力，但不能单独证明满足本产品全部完整电子书验收项。
- 已有页面噪声清理、图片链接清理与语义守卫等适配器；必须逐项审查其输入/输出契约后复用，不能把页面级规则扩大到整书范围。
- `preview/index.html` 当前是 PDF → Markdown 工作台，含演示任务与模拟进度；没有证据表明它已接入真实 PDF 或 Markdown 修复执行服务。
- `preview/pdf-to-markdown-workbench-r2.html` 是旧 PDF 工作台保留版本，不能覆盖或删除。
- 本轮树检查发现仓库没有 `prompts/ebook-md-电子书格式内容修复-完整版.md`。现存 `prompts/ebook-md-电子书格式内容修复-通用版.md` 是相关规范，但不等同于用户本轮提供的 705 行完整版。用户上传的原始完整版是本轮权威输入，必须原样纳入版本管理后才能声称仓库已保存完整规范。

## 2. 现有能力与边界

| 能力 | 当前源码 | 可复用程度 | 缺口 |
|---|---|---|---|
| 整书格式规则 | `skills/markdown-format-repair/SKILL.md` | 高，作为政策基线 | 与本轮上传规范逐条差异核验 |
| 页面内容修复 | `skills/markdown-content-repair/SKILL.md`、`adapters/markdown_content_repair.py` | 仅页面单元场景 | 不能直接用作整书入口 |
| 模型调用 | `adapters/markdown_model_router.py`、TOML 配置 | 高 | 需验证 LAN/Codex 路由、授权、超时、不可用行为 |
| 保守排版 | `adapters/markdown_post_merge_formatter.py` | 中高 | 需整书级守卫、图片守恒、标题/正文完整性验收 |
| 图片保护 | `markdown_model_router.py` 的结构保护与现有图片守卫 | 中高 | 必须逐条核对路径、顺序、重复次数 |
| 批量任务 | 现有 PDF/Workflow 任务管理 | 低，不能直接套 productId | 需要独立 ebook-md task contract |
| UI | `preview/index.html` | 视觉与布局参考 | 现有业务语义为 PDF，不能伪装成 Markdown 已接通 |
| 本地执行 | OpenDesk Command 能力见既有平台审计 | 有条件复用 | 需单独验证命令白名单、输入目录授权、进程取消/清理 |
| Station | 既有平台审计仅证实 Next.js 平台能力 | 仅承载未来网页入口 | 不存在已证实的 Markdown Repair API/Worker |

## 3. 产品独立性

本产品的唯一 productId 为 `ebook-md-repair`，不得复用 `pdf-to-markdown`。

输入是用户明确选择的一个或多个现有 `.md` 文件。不得读取 EPUB/PDF，不得扫描未选择目录，不得默认上传云端。

## 4. 端到端执行链

~~~mermaid
flowchart TD
  A[用户选择 MD 文件] --> B[建立输入快照与 SHA-256]
  B --> C[预检：标题/表格/代码/图片/杂质]
  C --> D[确定性安全整理]
  D --> E[按策略调用现有模型路由器]
  E --> F[结构守卫与差异生成]
  F --> G[独立质量验收]
  G --> H{验收状态}
  H -->|通过| I[导出独立 MD]
  H -->|需复核| J[保留结果与问题清单]
  H -->|失败| K[保留原文/错误证据]
  J --> L[人工复核后重新验收]
  I --> M[单本文件或批量 ZIP]
~~~

执行状态只允许来自真实阶段事件：queued、preflight、repairing、validating、succeeded、needs-review、failed、cancel-requested、canceled。没有真实子任务进度时只显示阶段，不显示虚构百分比。重试必须创建新 attempt，保留旧结果与失败证据。

## 5. 任务与结果合同

任务对象至少包含：

- `schemaVersion`、`taskId`、`productId=ebook-md-repair`、`executionMode=local|cloud`；
- 用户明确选择的输入文件清单、文件字节数、字符数、SHA-256；不向 UI 暴露不必要的绝对路径；
- `status`、`phase`、`attempt`、时间戳、可执行操作；
- 修复策略、模型 route/model（不可用时如实记录）、授权来源；
- 原始/结果图片引用序列、差异统计、验收报告、待复核项；
- 失败 code、stage、retryable、message；
- 输出路径与 ZIP 校验信息。

建议结果包：

~~~text
<book-name>/
├── <book-name>.md
├── repair-report.json
└── diff.patch
~~~

批量 ZIP：

~~~text
ebook-md-repair-<batch-id>.zip
├── books/<book-name>/<book-name>.md
├── reports/<book-name>.repair-report.json
├── diffs/<book-name>.patch
└── batch-manifest.json
~~~

不覆盖源文件。输出写入用户选择的目标目录；覆盖必须二次确认。原始快照不可变，任何失败都不得以半写入结果替代源文件。

## 6. 安全守卫与验收

### 必须守卫

1. 仅接受明确选择的 `.md` 文件；批量目录仅遍历用户明确选择的目录，并递归范围需在 UI 中明示。
2. 拒绝符号链接逃逸、路径穿越、超出授权根目录的写入。
3. 代码块、公式、URL、HTML、图片路径、表格和引用结构必须进入保护/校验范围。
4. 图片引用逐条按原始字符串比较，顺序和重复次数都必须守恒。
5. 结果非空；字符/词元守卫不得允许未经证据的正文新增。
6. 不确定的候选进入 needs-review，不得按启发式自动删除。
7. 模型输出失败或结构守卫失败时保留原始输入，不得回退到未经授权的在线模型。
8. 写入使用临时文件 + 原子替换；取消必须停止受管子进程并确认清理。

### 验收分层

**确定性硬门：** 文件可读写、输出非空、输入哈希记录、图片引用逐条守恒、代码围栏配对、正文没有明显截断、输出文件可重新读取、ZIP 可解压且清单完整。

**语义复核候选：** 标题候选、页面标题合并、广告/联系方式、繁简转换、疑似 OCR 错字、疑似正文粘连。启发式只能生成候选，不能独立证明错误。

**产品成功：** 所有硬门通过且无阻塞项。存在语义不确定项时状态为 needs-review，而不是 succeeded。

## 7. T1/T2 当前状态

| 项目 | 状态 | 证据 |
|---|---|---|
| 仓库 main 与目录核对 | 已完成 | Git tree、文件 SHA |
| 现有两个 Markdown Skill 核对 | 已完成 | 两个 SKILL.md |
| 模型路由与配置核对 | 已完成（静态） | router.py、TOML |
| 现有格式化器核对 | 已完成（静态） | post_merge_formatter.py |
| 现有 PDF preview 核对 | 已完成（静态） | preview/index.html |
| 完整版规范仓库存在性 | 已确认缺失 | tree 中无指定文件 |
| 原始完整版恢复 | 已提供本轮输入 | 用户上传文件，705 行 |
| 真实模型连通性 | 未测试 | 需要可执行环境 |
| 整书修复端到端 | 未证明 | 尚无 ebook-md-repair runner |
| OpenDesk 受控本地桥接 | 未实现/未验证 | 需在 OpenDesk 仓库做后续集成审计 |
| Station 云端任务 | 未实现/未验证 | 本轮不建设 SaaS |

## 8. 后续依赖顺序

1. 将本轮上传的完整版规范原样保存到仓库，并建立来源/版本校验。
2. 完成独立的 `ebook-md-repair` Python 入口：预检、调用既有格式化器/模型路由、图片守恒、独立验收、原子输出。
3. 建立正常、OCR/标题混乱、复杂表格/代码/图片三类真实 fixture 与失败路径测试。
4. 建立 Markdown 工作台独立页面，并由 `preview/index.html` 提供明确入口；所有未接入能力必须标为预览，不得伪称真实 AI 任务。
5. 本地 POC 通过后再接入 OpenDesk Command；Station 仅保留未来适配点。

## 9. 评分口径

当前不提供 95 分产品评分。现有证据只支持“已有修复基础设施、缺少整书产品闭环”的结论。必须在真实 fixture、真实模型调用、守卫失败测试、取消/重试和 ZIP 验收通过后，才能对质量、速度、可靠性和用户体验打分。
