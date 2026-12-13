# ebook-md R2 · 多格式电子书导入、转换、AI 规范化与交互工作台

> Task ID：EBOOK-MD-MULTIFORMAT-WORKBENCH-R2  
> 正式仓库：shopable-ai/document-to-markdown-workflow（main）  
> 状态：T1 现有能力审计完成；T2 产品与技术架构已形成设计基线；T3–T6 尚未完成。  
> 统一机器合同：[contracts/ebook-md-workbench.yaml](../../../contracts/ebook-md-workbench.yaml)  
> 原始修复规则：[705 行原始完整版](../../../prompts/ebook-md-电子书格式内容修复-完整版.md)

## 0. 产品结论

**ebook-md 是多格式电子书转换与 Markdown 规范化修复工作台，不是只能处理 Markdown 的格式修复器。**

用户明确选择一个或多个文件后，工作台识别格式、分发到对应 Input Adapter，将可支持的内容转换为 Canonical Markdown，再复用现有修复规则和模型路由，最后由独立于 AI 的验收器核验内容、结构、图片和输出包。

本轮明确三个边界：

1. EPUB、DOCX、TXT、HTML、Markdown 等格式由各自 Adapter 处理；转换和修复不能混成一个模块。
2. PDF 只通过适配接口委派给现有 PDF Workflow，任务身份仍为 productId=`pdf-to-markdown`，不在 ebook-md 内重新实现 PDF 解析、OCR 或页面视觉重建。
3. Markdown 是阅读与后续知识处理的交付格式；知识资产、RAG、知识图谱、Book-to-Skill 均属于下游独立工作流。

最终产品目标是：**拖入受支持格式的电子书后，用户无需手动复制提示词或逐本上传 ChatGPT；系统能够真实地识别、转换、规范化、修复、验收和导出，并保留原始来源及复核证据。**

## 1. T1：现有工程成果恢复与审计

### 1.1 审计方法与版本边界

审计从 main 的实际 Git tree 和文件内容开始，不以旧对话、文件名或提交说明代替源码证据。初始源码快照为 2026-12-06 的 main；本轮随后恢复原始规范并提交本合同和本架构文档。最终 HEAD 与提交证据以本轮交付回执为准。

### 1.2 原始 705 行规范恢复

仓库原先的 README 已经引用 `prompts/ebook-md-电子书格式内容修复-完整版.md`，但 main 文件树中缺少该文件；当时存在的通用版不能冒充用户上传的原始完整版。

本轮已将当前会话上传的原始文件逐字恢复至该路径，并在写入后重新读取仓库文件与上传源进行全文字符串比较，结果完全一致。

| 属性 | 实测 |
|---|---:|
| 文件 | `prompts/ebook-md-电子书格式内容修复-完整版.md` |
| 逻辑行数 | 705 |
| 字节数 | 27,139 |
| SHA-256 | `f6581bff7c58bc0cde9601297314a247f67203e9875d2f116f2f603fa5ec768e` |
| 上传源与仓库副本 | 全文一致 |

该文件是整书 Markdown 修复规则的原始来源。后续修改 Skill 时应做规则映射和差异审查，不得重建、缩写或用其他版本覆盖它。

### 1.3 已有资产恢复表

| 领域 | 当前资产 | 真实职责与可复用结论 |
|---|---|---|
| 整书 Markdown 规则 | `skills/markdown-format-repair/SKILL.md` | 复用为整书修复政策基线；需与原始 705 行文件做规则映射 |
| 页面单元修复规则 | `skills/markdown-content-repair/SKILL.md` | 输入、页标记和写回边界针对页面单元；不能直接当整书 Adapter |
| 模型路由 | `adapters/markdown_model_router.py`、`config/markdown-post-merge-models.toml` | 已有 LAN Ollama、LAN SSH Ollama、Codex 等路由配置；配置不等于模型当前可用 |
| 保守格式化 | `adapters/markdown_post_merge_formatter.py` | 可复用确定性整理和模型格式化；仍需整书级独立守卫 |
| 整书入口 | `adapters/ebook_md_repair.py` | 现有独立入口只接收 .md；已有哈希、图片引用序列、代码围栏和正文长度守卫 |
| Markdown 单元测试 | `tests/test_ebook_md_repair.py` | 4 项基础测试；测试用 fake formatter 替代真实模型，不能作为真实 AI 证据 |
| EPUB Skill | `skills/native-epub-to-markdown/SKILL.md` | AnyDoc 优先、本地 OPF/XHTML 脚本兜底 |
| EPUB 转换器 | `skills/native-epub-to-markdown/scripts/epub_to_markdown.py` | Python 标准库读取 OPF、spine、XHTML、导航与图片 |
| EPUB 测试 | `tests/test_native_epub_to_markdown.py`、`tests/test_epub_pandoc_poc.py` | 原生 XHTML 路线 1 个 fixture；Pandoc POC 另有复杂 EPUB fixture，真实调用 CLI 并验证章节、列表、表格、代码、公式文本和图片资产 |
| DOCX 转换 | `adapters/workflow_a_docx.py` | 已有 Pandoc JSON AST、图片导出和暂存发布 |
| DOCX 独立校验 | `adapters/validate_docx_markdown.py` | 比较 OOXML 正文、表格数量、图片顺序与字节；无法确认的对象进入 review |
| DOCX Skill / 测试 | `skills/docx-structure-extraction/SKILL.md`、`tests/test_workflow_a_docx.py` | 现有 Workflow A DOCX 路线；Pandoc 安装后纳入转换 POC CI |
| EPUB Pandoc POC | `adapters/epub_pandoc_poc.py`、`tests/test_epub_pandoc_poc.py` | 隔离候选适配器；输出 Markdown、提取媒体、hash 和转换报告；明确标记 source-map/独立验收缺失 |
| P0 Markdown fixture | `tests/fixtures/ebook_md/basic.md` | 独立覆盖标题、正文、列表、表格、代码、公式、链接和图片引用 |
| 转换 POC CI | `.github/workflows/ebook-md-conversion-poc.yml` | 执行 Markdown、native EPUB、Pandoc EPUB 和 DOCX 测试；不代表真实模型 E2E |
| 原生结构模型 | `contracts/native-content-model.yaml` | A2 原生提取的结构证据合同；可选复用，不是所有电子书必须经过的大型 AST |
| PDF 读者包合同 | `contracts/reader-markdown-output-layout.yaml` | Workflow A 读者包规则；不应直接把其 PDF 专用目录要求强加给 ebook-md |
| PDF 工作台 | `preview/index.html` | 保留原 PDF 工作台及其入口，不改写成 ebook-md |
| 既有本地工作台 | `workbench/server.py`、`workbench/app.js`、`workbench/index.html` | R3 只读观察已登记 PDF 集合；仅提供快照/事件，不支持 ebook-md 文件提交、转换、修复或取消；不能作为本产品后端 |
| ebook-md 预览 | `preview/ebook-md-workbench.html` | 当前以 Markdown 文件导入、预检和本地预览为主；不是多格式真实执行服务 |

### 1.4 已确认的实现缺口

**Markdown 修复：**

- 现有 `ebook_md_repair.py` 只接受一个显式选择的 .md 文件，不是多格式任务调度器。
- 当前图片守卫主要通过正则收集常见内联图片引用；不能完整覆盖所有 CommonMark 图片语法、HTML 图片和资源文件哈希。
- 现有长度缩减阈值只是截断风险守卫，不是正文完整性证明。
- 当前 4 项单元测试使用 fake formatter，不证明真实 Ollama、Codex 或在线模型已连通。

**EPUB：**

- 现有本地脚本能读取 EPUB 3 nav、OPF manifest、spine XHTML 和正文图片；测试覆盖书名、目录链接、章节、图片和注释。
- `render_block` 对非 p 节点主要折叠为普通文本，当前没有可靠保留 ol/ul/li、table、pre/code、MathML 的专门转换逻辑。
- 目录读取主要依赖 EPUB 3 nav，缺少完整 EPUB 2 NCX 回退。
- 尚未看到 ZIP 成员数量、解压总量、压缩比、路径规范化等完整生产级资源限制。
- `--overwrite` 会清理输出根下受管的 assets/evidence/reports；正式 Adapter 必须额外验证输出根与来源隔离，并采用受控 staging。
- 当前 Skill 的 AnyDoc CLI 示例只写 Markdown；官方 AnyDoc 文档说明图片原始字节位于 document model，需使用 `toDocument` 路径或等效 API 提取。只执行 Markdown CLI 不能自动证明图片守恒。

**DOCX：**

- 已有较成熟的 Pandoc + OOXML 独立比较路径，可作为 P1 的主要复用对象，不另写第二套 DOCX 解析器。
- 当前 `workflow_a_docx.py` 会把 `reports/validation-result.json` 写入其输出目录，而 Workflow A 的 reader-only 契约禁止读者包含 reports。ebook-md 必须把 reader package 和工程 evidence 分层，不能直接复制整个目录作为最终读者包。
- 现有校验对公式、代码块、超链接、脚注和特殊对象的覆盖仍需扩展，不能只凭正文文本和图片比较宣称完整保真。

**TXT / HTML：**

- 当前 main 文件树没有独立的 TXT 电子书 Adapter。
- 当前 main 文件树没有独立的 HTML 电子书 Adapter。
- 两者需要新增适配层，但优先复用已有 Python 标准库与 Pandoc，不应在 UI 中直接实现转换逻辑。

**CI：**

- `.github/workflows/ebook-md-repair-tests.yml` 当前只运行 `test_ebook_md_repair.py`。
- EPUB fixture 测试和 DOCX 测试没有进入 ebook-md 的统一 CI 验收。
- 本轮没有本地终端执行环境；GitHub Actions 已真实执行 Markdown、EPUB 和 DOCX 转换测试。EPUB POC 使用程序生成的合法复杂 EPUB fixture，不是出版物样本；真实 AI 模型仍未调用。

## 2. 产品范围与格式支持矩阵

### 2.1 优先级

| 优先级 | 输入 | 路线 | 依赖与许可 | 离线/批量 | 当前状态与主要风险 |
|---|---|---|---|---|---|
| P0 | .md | 现有整书修复入口 + Markdown Adapter | Python 标准库及现有项目依赖 | 可离线；批量由队列编排 | 修复入口已有，需扩展任务合同和独立 Validator |
| P0 | .epub | 现有 native EPUB Skill；AnyDoc 与本地 XHTML 路线比较 | AnyDoc MIT；Node CLI 要求 Node 20+，首次使用需获取平台二进制；本地 fallback 主要用 Python 标准库 | 预装/缓存后可离线；批量需受控队列 | 有基础转换器和合成 fixture；列表、表格、代码、公式、NCX、安全限制仍需 POC |
| P1 | .txt | 严格编码识别 + 轻量段落/标题 Adapter | Python 标准库；可选 charset-normalizer（MIT） | 可离线、适合批量 | 尚无 Adapter；编码识别是启发式，歧义必须 needs-review |
| P1 | .docx | 复用 Workflow A DOCX + Pandoc + OOXML Validator | 外部 Pandoc（GPL-2.0-or-later） | 本地离线；批量可编排 | 已有转换和独立校验；需分离 reader package 与工程 evidence |
| P1 | .html/.htm | Pandoc HTML → GFM + 本地媒体提取 | 外部 Pandoc（GPL-2.0-or-later）；Beautiful Soup 可作解析候选但不是首选转换器 | 本地离线；禁止默认抓取远程资源 | 尚无专用 Adapter；需限制本地资源根目录并保留表格/代码/链接 |
| P2 | .mobi/.azw3 | 可选 Calibre CLI 转为中间 EPUB/HTML，再进入统一 Adapter | Calibre GPL-3.0；不嵌入或复制其库到专有 App 包，分发需法务核对 | 安装后可本地运行；外部进程可批量 | 候选能力，不纳入 P0/P1 验收 |
| P2 | .fb2 | Pandoc FB2 reader → GFM；Calibre 可作为备选 | 外部 Pandoc（GPL-2.0-or-later） | 本地离线；外部 CLI 可批量 | 官方 Pandoc reader 支持 FB2；尚未接入专用 Adapter |
| 独立产品 | .pdf | 调用现有 PDF Workflow | 沿用 PDF Workflow 自己的依赖和许可审计 | 由 PDF Workflow 决定 | 不重写、不合并 productId |

### 2.2 工具选择依据

1. **AnyDoc：** 当前 EPUB Skill 已经采用它作为首选。官方项目支持 EPUB、DOCX 等格式，采用 MIT 许可，Node 包要求 Node 20+；其统一文档模型能够暴露嵌入资产。POC 必须测试 `toDocument` 资产路径，而不只比较 Markdown 文本。CLI 首次运行会获取平台二进制，不应把每次 `pnpm dlx` 下载当作离线生产路线。  
   参考：[AnyDoc 项目与格式支持](https://github.com/firecrawl/anydoc)、[AnyDoc API 与资产模型](https://github.com/firecrawl/anydoc/blob/main/README.md)。

2. **Pandoc：** 当前 DOCX 工程已经使用它。官方手册列出 EPUB、FB2、DOCX、HTML 和 plain 等 reader，支持 HTML → Markdown，且有 `--extract-media`；可作为 EPUB POC、DOCX 复用工具和 HTML Adapter 的共同转换引擎候选。它不能保证任意复杂表格无损，官方项目也明确说明跨格式转换可能有损。Pandoc 为 GPL-2.0-or-later；优先检测用户/系统已安装的独立 CLI，不把大型运行时打包进 OpenDesk App。  
   参考：[Pandoc User’s Guide](https://pandoc.org/MANUAL.html)、[Pandoc README 与限制](https://github.com/jgm/pandoc)。

3. **TXT 编码：** 优先 BOM、严格 UTF-8，再使用可选 charset-normalizer 给出候选编码。该库是 MIT、纯 Python，但编码检测属于启发式；短文本、混合语言或相近编码不能被强制判定。低置信或多候选应让用户确认编码，不得使用替换字符静默吞掉原文。  
   参考：[charset-normalizer](https://github.com/jawah/charset_normalizer)。

4. **Calibre：** 官方 `ebook-convert` 支持 AZW/AZW3、MOBI、FB2、EPUB、HTML、TXT、DOCX 等输入，适合 MOBI/AZW3 的 P2 外部格式桥接器；FB2 已有 Pandoc reader 候选，不必强制依赖 Calibre。Calibre 是 GPL-3.0；官方 FAQ 明确指出可自由使用其转换结果，但不能把其代码或库嵌入闭源软件而不遵守 GPL。第一阶段不随 App 分发 Calibre，只检测外部可执行文件并调用独立进程。  
   参考：[Calibre 支持格式与转换 CLI](https://manual.calibre-ebook.com/faq.html)、[ebook-convert](https://manual.calibre-ebook.com/en/generated/en/ebook-convert.html)、[Calibre 许可说明](https://manual.calibre-ebook.com/faq.html#how-is-calibre-licensed)。

5. **Beautiful Soup：** 可用 Python 内置 `html.parser`，也可接 lxml/html5lib；不同 parser 对损坏 HTML 的树结构可能不同。它是解析库，不替代 Markdown 序列化和媒体守恒校验。Beautiful Soup 4 为 MIT 许可；本阶段优先复用 Pandoc，Beautiful Soup/lxml 只作为后续 HTML 解析增强候选。参考：[Beautiful Soup 许可](https://github.com/deepin-community/beautifulsoup4/blob/master/LICENSE)。  
   参考：[Beautiful Soup Parser 说明](https://www.crummy.com/software/BeautifulSoup/bs4/doc/)。

### 2.3 DRM 与不支持格式

- 不绕过 DRM、加密、访问控制或账户限制。
- 无法读取的 DRM/加密文件以失败报告返回明确原因，不尝试解密。
- 未支持的扩展名、内容签名不匹配、损坏压缩包或资源超限必须显示“不支持/失败原因”，不能静默忽略。
- 扩展名只作为线索；能确认时按文件内容签名判断，并记录扩展名不匹配。

## 3. T2：统一产品架构

### 3.1 总体架构

~~~mermaid
flowchart LR
  U[用户选择文件] --> D[格式识别与安全预检]
  D --> R{输入路由}
  R -->|MD| M[Markdown Adapter]
  R -->|EPUB| E[EPUB Adapter]
  R -->|TXT| T[TXT Adapter]
  R -->|DOCX| W[复用 Workflow A DOCX]
  R -->|HTML| H[HTML Adapter]
  R -->|MOBI/AZW3/FB2| C[可选 Calibre Adapter]
  R -->|PDF| P[独立 PDF Workflow]
  M --> CM[Canonical Markdown Package]
  E --> CM
  T --> CM
  W --> CM
  H --> CM
  C --> CM
  CM --> N[确定性规范化]
  N --> A[复用 AI 修复引擎]
  A --> G[结构守卫与 Diff]
  G --> V[独立质量 Validator]
  V --> X{验收}
  X -->|通过| O[Markdown 与图片资产导出]
  X -->|有疑点| Q[needs-review 人工复核]
  X -->|失败| F[失败报告与原文保留]
  Q --> V
~~~

PDF 分支只在工作台层面统一展示任务入口，不进入 ebook-md 的 Canonical/Repair Task，不共享任务状态或结果合同。

### 3.2 每层解决什么问题

| 层 | 输入 | 输出 | 责任边界 |
|---|---|---|---|
| Format Inspector | 用户明确选择的文件 | format、MIME、大小、hash、安全检查 | 不读未授权目录、不运行文件内容 |
| Input Adapter | 已确认格式的源文件 | Canonical Markdown 包、资源清单、转换报告 | 只负责格式解析与结构投影，不调用 AI |
| Canonical Markdown | Markdown + 轻量 sidecar | 稳定的读者正文、资产映射、来源定位 | 不引入大型 AST，不丢来源信息 |
| Repair Engine | Canonical Markdown | 修复候选、差异和审计记录 | 复用现有 Skill、模型路由和格式化器 |
| Structural Guards | 原始/修复 Markdown | 守卫结果、阻塞项 | 不信任模型自报 |
| Quality Validator | 源文件、转换结果、修复结果和资源清单 | passed / needs-review / failed | 独立于 AI 修复模型 |
| Export | 已验收读者包与 evidence | 单本 Markdown/资产目录、批量 ZIP | 原子发布、不可覆盖源文件 |

## 4. Canonical Markdown 设计

### 4.1 选择轻量 Markdown + Sidecar，而不是大型 AST

**Canonical 的正文主体就是 Markdown。** 额外只保存完成回溯和验收所必需的轻量结构：

- `canonical-manifest.json`：书名、副标题、作者、语言、出版信息、来源格式、来源哈希、Adapter 版本。
- `source-map.json`：Markdown 行区间与原始来源位置的映射。
- `asset-inventory.json` 或 manifest 内资产节：资源路径、MIME、SHA-256、来源位置、出现次数。
- `review-items.json`：不能高置信自动处理的内容及其来源定位。

不复制一份完整 Markdown AST，也不让每个格式重复实现第二套正文存储。现有 `contracts/native-content-model.yaml` 可以给需要原生结构提取的 Adapter 提供候选证据，但不作为 TXT/MD/HTML 等所有格式的强制中间层。

### 4.2 必须保留的内容

| 内容 | Canonical 载体 | 保护要求 |
|---|---|---|
| 书名/副标题/作者/语言 | manifest + Markdown H1/元数据 | 区分来源元数据和推断候选 |
| 章节层级 | Markdown headings + sections 索引 | 按语义校准层级，记录原始章节定位 |
| 正文段落 | Markdown 正文 | 不总结、不压缩、不改写观点 |
| 图片 | Markdown 相对引用 + assets + hash | 记录顺序、重复次数、路径与来源 |
| 表格 | Markdown table | 列数、行数、单元格内容和合并关系需校验 |
| 代码 | fenced code / inline code | 保护原始内容、语言标记和围栏 |
| 公式 | LaTeX 数学定界符或保留原始表达 | 不确定时 needs-review，不用常识补公式 |
| 超链接 | Markdown link / anchor | 保留目标、片段、相对资源关系 |
| 来源文件 | manifest | 原始文件只读，hash 可回查 |
| 章节/页面/段落位置 | source-map | 按各格式记录能确认的定位粒度 |
| 不确定内容 | review-items | 使用锚点和来源证据，不写成确定正文 |

### 4.3 来源定位策略

- Markdown：原始行号、字符偏移。
- EPUB：spine 顺序、XHTML 路径、元素 id、文本偏移。
- DOCX：OOXML part、段落/表格索引、关系 ID。
- TXT：字节偏移、行区间。
- HTML：文件路径、DOM locator、可用时的源行号。
- PDF：由独立 PDF Workflow 提供页码/区域引用，不在 ebook-md 内重新计算。

### 4.4 目录和文件层次

内部 Canonical 工作包：

~~~text
task/<task-id>/
├── canonical/
│   ├── index.md
│   ├── assets/
│   ├── canonical-manifest.json
│   ├── source-map.json
│   └── review-items.json
├── repaired/
│   ├── index.md
│   └── assets/
└── evidence/
    ├── conversion-report.json
    ├── repair-report.json
    ├── validation-report.json
    └── diff.patch
~~~

最终读者包不强制携带工程证据：

~~~text
<book-title>/
├── <book-title>.md
└── assets/                 # 仅在存在图片时
~~~

批量 ZIP：

~~~text
ebook-md-<batch-id>.zip
├── books/<book-slug>/<book-title>.md
├── books/<book-slug>/assets/
├── reports/<task-id>/
├── diffs/<task-id>.patch
└── batch-manifest.json
~~~

报告和 Diff 不混入读者 Markdown，也不把工程 evidence 强制塞进单本文件旁边。若导出选项只需要读者内容，ZIP 可以只包含 books 和 batch manifest。

## 5. Adapter 输入输出合同

每种 Adapter 必须实现相同的生命周期接口：

1. `inspect(source)`：检测格式、MIME、大小、SHA-256、加密/DRM、压缩资源风险和可支持能力。
2. `convert(source, staging, options)`：在受控临时目录内转换，返回 Canonical Markdown、资产清单、来源映射和转换报告。
3. `cancel(taskId)`：停止受管子进程或当前转换单元。
4. `cleanup(staging)`：只清理本任务创建的临时资源，并保留失败证据。

Adapter 不调用 AI，不修改原文件，不访问未授权路径，不静默丢弃无法表达的元素。Adapter 必须记录 id、version、实际工具版本、输入 hash 和转换结果 hash。

## 6. Repair Engine 与模型路由

修复顺序固定：

1. 确定性清理：编码、空白、可证实的转换杂质。
2. AI 语义修复：标题层级、正文粘连、OCR 疑点、表格结构等。
3. 结构守卫：图片、URL、代码、公式、正文长度、章节完整性。
4. Diff 和审计：记录每一处变更的输入/输出范围及原因。

优先复用：

- `skills/markdown-format-repair/SKILL.md`
- `skills/markdown-content-repair/SKILL.md`（只复用适用规则，不扩大页面输入合同）
- `adapters/markdown_model_router.py`
- `adapters/markdown_post_merge_formatter.py`
- `adapters/ebook_md_repair.py`

默认路由沿用现有配置的局域网 Ollama、LAN SSH Ollama、Codex 等路线。配置存在不代表当前服务可用；执行时必须记录真实 route、model、model version、调用结果和回退原因。

在线模型回退必须由当前任务明确授权。LAN 不可用时不得偷偷上传或自动切换在线服务。真实模型测试必须真实调用模型；Mock 只用于单元测试，不能计入真实 AI POC。

## 7. 独立 Quality Validator

Validator 不依赖修复模型自报，至少检查：

| 验收项 | 检查方法 | 失败处理 |
|---|---|---|
| 正文完整性 | 源/结果文本指纹、字符/段落/块数量、章节覆盖和截断检测 | 硬缺陷失败；无法判断 needs-review |
| 标题层级 | H1、章节目录、层级跳级、同级重复关系 | 确定错误失败或修复；候选复核 |
| 图片守恒 | Markdown 引用序列、重复次数、路径、文件存在性、资产 SHA-256 | 丢失/损坏阻塞成功 |
| 表格 | 表格数量、列数、行数、单元格文本和结构 | 结构不确定 needs-review |
| 代码 | 代码块数量、语言标记、围栏闭合、内容指纹 | 损坏阻塞成功 |
| 公式 | 公式数量、定界符、原始公式片段映射 | 无法验证 needs-review |
| URL/链接 | 目标、锚点、相对路径和转义检查 | 被破坏则失败 |
| 来源顺序 | EPUB spine、DOCX 顺序、HTML DOM 顺序、TXT 行序 | 丢失或错序阻塞成功 |
| 转换杂质 | 已确认页眉页脚、页码、工具标记、明确广告 CTA | 高置信缺陷处理；候选不自动删除 |
| 未证实补写 | Diff 新增内容与来源证据对照 | 无来源支撑的新增进入 needs-review/failed |

启发式只能产生 review candidate，不能直接变成 actionable defect。原始 705 行规范中的“确定缺陷”和“复核候选”边界继续适用。

## 8. 任务合同与状态机

产品任务类型：

- ebook-md：`productId=ebook-md-repair`
- PDF：`productId=pdf-to-markdown`

每个文件创建独立 task；多个 task 通过 batchId 组织。这样不同格式可以批量拖入，但每个文件仍有自己的 Adapter、模型路线、失败证据和重试次数。

阶段：

~~~text
queued
  → inspecting
  → converting
  → normalizing
  → repairing
  → validating
  → succeeded | needs-review | failed

任何可取消阶段 → cancel-requested → canceled
~~~

Markdown 输入可以跳过 converting，直接进入 normalizing。没有真实可测量的页数、段数或块数时，只显示阶段，不显示百分比。

每个 task 记录：

- taskId、batchId、productId、sourceFiles、sourceFormat。
- adapterId、adapterVersion、outputFormat。
- modelRoute、modelVersion、authorization。
- attempt、progress、timestamps。
- sourceHash、resultHash。
- imageAudit、validationReport、failureReport。
- 输出目录和 ZIP 校验结果。

重试必须递增 attempt，保留上一轮失败报告、输入 hash、模型调用摘要和临时结果证据。失败和取消只清理任务受管临时资源，不删除源文件。

## 9. 文件安全与隐私

1. 只读取用户明确拖入或选择的文件；不扫描目录。
2. 原始文件只读，不覆盖。
3. 输入格式检测后再解析，不能只相信扩展名。
4. EPUB/ZIP 必须检查成员数量、解压总量、压缩比、路径穿越、符号链接和加密标记。
5. 拒绝路径穿越、符号链接逃逸和越权本地资源引用。
6. 不默认下载 HTML/EPUB 引用的远程图片或媒体。
7. 不自动上传云端；浏览器不持有 API Key。
8. DRM 文件不绕过保护。
9. 临时文件写入受控 staging，发布前完成校验并使用原子替换。
10. 取消/失败时停止受管进程并清理本任务临时目录。
11. ZIP 生成后重新打开校验清单、路径、文件数量和 hash。
12. 覆盖已存在的目标输出必须由用户明确确认；默认写入新目标。

## 10. OpenDesk 与 Shopable Station 的执行边界

### OpenDesk

第一阶段优先使用受控本地 Runner：

- 文件选择和本地目录授权由宿主控制。
- 调用本机 Adapter 和现有模型路由。
- 不修改 OpenDesk Runtime 核心。
- 不把大型模型或整个 Pandoc/Calibre 运行时塞进 App ZIP。
- 通过宿主报告真实阶段、进程退出和取消状态。

### Shopable Station

第一阶段只预留产品入口和工作台 UI，不建设完整云端转换 SaaS。

未来在线执行使用独立 API/Worker，用户明确上传后才传输文件；云端 task、存储和模型授权单独定义，不与本地文件路径或本地模型凭据混用。

## 11. T1/T2 完成状态与后续依赖

| 阶段 | 状态 | 证据/缺口 |
|---|---|---|
| T1 多格式现有能力审计 | 已完成静态审计 | 当前 main 文件树、Skill、Adapter、Contract、Test、CI 已核对 |
| 原始 705 行规范恢复 | 已完成 | 仓库文件与上传源全文一致 |
| T2 统一产品架构 | 已形成设计基线 | 本文第 3–10 节与 `contracts/ebook-md-workbench.yaml` |
| T3 多格式交互工作台 | 预览完成 | 三栏多格式队列、格式候选、文件筛选、原文预览、Diff/目录/资源占位和窄屏布局已实现；GitHub Actions 浏览器 Smoke 11/11 通过；尚未连接真实 Runner |
| T4 多格式转换 POC | 部分完成 | MD fixture、现有 native EPUB 转换、Pandoc EPUB 真实 CLI POC、DOCX/Pandoc/OOXML 测试已接入；EPUB POC 使用程序生成的合法复杂 EPUB，不是 Mock；仍需真实出版物样本、AnyDoc 资产路线比较和生产级安全/来源映射 |
| T5 真实 AI 修复 POC | 未完成 | 本轮没有可访问的本地 Ollama/Mac96 执行端点；未调用在线模型，避免越过任务授权；必须在 OpenDesk 本地 Runner 接通后真实调用并记录模型版本 |
| T6 端到端与 CI | 部分完成 | 新增浏览器 Smoke 与 Markdown/EPUB/DOCX 转换 POC CI；批量后端编排、取消/重试、失败清理、ZIP 校验、路径逃逸和真实模型端到端仍未覆盖 |
| T7 OpenDesk | 未开始 | T4–T6 通过后接入受控 Runner |
| T8 Station | 预留 | 第一阶段不建设云端 SaaS |

## 11.1 HTML 预览与业务逻辑的明确边界

本轮对当前 main 的二次源码核对确认：`preview/ebook-md-workbench.html` 只有浏览器侧交互原型，不是已连接的业务工作台。

- 文件拖放/选择、扩展名候选、文件列表、筛选、原文预览、标题候选和下载原始文件由页面 JavaScript 本地完成。
- `createTask` 在渲染时始终保持 disabled；`cancelTask` 和 `retryTask` 也始终 disabled。
- 页面没有调用 Python Adapter 的 HTTP/IPC 接口，没有 `fetch`、XHR、WebSocket、EventSource 或宿主消息桥接。
- 转换 Markdown、修复 Markdown、Diff、图片资源、质量检查目前都是结果展示区域，不是已运行的业务功能。
- 页面显示的格式优先级和 Adapter 名称是前端登记的候选信息，不代表文件内容签名已确认，也不代表 Adapter 已安装或可执行。

因此，T3 只能标记为“浏览器交互预览完成”，不得标记为“工作台业务功能完成”或“端到端流程完成”。

独立代码的真实范围：

| 代码 | 已实现 | 未实现 |
|---|---|---|
| `adapters/ebook_md_repair.py` | 单本 .md 的修复编排入口，复用既有 formatter/model router；含基础守卫与报告 | 多格式 Adapter 调度、批量任务状态、HTML/桌面桥接、完整 Validator |
| `adapters/epub_pandoc_poc.py` | 调用真实 Pandoc CLI，把 EPUB fixture 转为 Markdown 并提取资产、生成 hash 报告 | 生产级 EPUB 安全、来源映射、独立验收、任务队列、HTML 接入 |
| `adapters/workflow_a_docx.py` | 既有 DOCX/Pandoc/OOXML 转换与校验 | ebook-md 专用包装和统一结果合同 |
| TXT / HTML | 仅在 UI 中有扩展名候选和文本试读 | 尚无正式转换 Adapter |

仓库中的 `workbench/` 是另一条既有 PDF 工作流：其 R3 本地服务只读已登记 PDF collection 的状态快照和事件，不能提交 ebook-md 任务。它与本轮 `preview/ebook-md-workbench.html` 没有连接关系。

**下一阶段必须先做真实业务纵向切片：** 从 HTML 文件选择一个 .md → 受控本地 Runner 接收并校验 → 调用现有 `ebook_md_repair.py` → 保存输出/报告 → 把真实 task 状态与结果回传 HTML。该链路真实通过后，才扩展 EPUB Adapter；不能先把所有格式按钮做全，再假设后端自然存在。

## 11.2 本轮 POC 与 CI 证据

- 多格式工作台浏览器 Smoke：GitHub Actions Run [47659373011](https://github.com/shopable-ai/document-to-markdown-workflow/actions/runs/47659373011)，11/11 通过；Artifact ID 15991831934 保存桌面和窄屏截图及报告。
- 该绿灯运行早于后续 FB2 P2 候选路由与对应测试用例；这项增量已推送，但本次回执未确认更新后的最新 UI CI 结果。
- EPUB/DOCX 转换 POC：新增 `adapters/epub_pandoc_poc.py`、`tests/test_epub_pandoc_poc.py`、P0 Markdown fixture 和 `.github/workflows/ebook-md-conversion-poc.yml`。Pandoc 对合法 EPUB fixture 执行真实 CLI 转换，提取图片并生成 Markdown；报告明确标记 source map 和独立验收尚未完成。
- DOCX 复用既有 Workflow A/Pandoc/OOXML Validator。CI 首轮发现一个旧测试把共享 `.pdf-task-locks` 内部目录误认为读者输出；仅修正测试断言，不修改 PDF Runtime 或转换逻辑。
- 当前已知成功的转换 POC Run：[47660339625](https://github.com/shopable-ai/document-to-markdown-workflow/actions/runs/47660339625)。后续加强结构断言的运行以最新 Actions 状态为准。
- 该绿灯运行发生在 EPUB 结构断言与 FB2 UI 覆盖的后续增强提交之前；这些增强已推送，但本次回执未能确认其最新 CI 结果。不得把上一轮绿灯冒充最新提交验收。

## 12. 设计验收门槛与评审规则

- 设计阶段门槛：95/100。
- 工程验收阶段门槛：95/100。
- 评审维度：产品需求、多格式转换、Markdown 修复、文件安全、UI/UX、自动化测试、工程维护、商业产品。
- 综合分按各维度评分与权重的加权算术平均计算，不把分项分数相加。
- 任何硬安全失败、正文/图片丢失或真实模型测试缺失，都不能被高平均分掩盖。
- 本文件的架构设计分不能代替 T3–T6 的真实工程验收分。

详细字段、状态和不变量以 [ebook-md-workbench.yaml](../../../contracts/ebook-md-workbench.yaml) 为机器合同；本文件是唯一产品架构说明，后续增量更新本文件，不另建平行架构文档。


## 13. R2 多角色专家视角设计评审（阶段性）

> 评审性质：基于当前源码审计、架构合同、浏览器 Smoke 和转换 POC 的多角色模拟评审，不是外部第三方签字，也不是工程验收报告。八个维度等权各 12.5%，避免通过调整权重抬高总分。

| 评审维度 | 权重 | 分数 | 主要优点 | 扣分原因与风险 | 改进方案 |
|---|---:|---:|---|---|---|
| 产品需求专家 | 12.5% | 97 | 产品定义、格式优先级、PDF 隔离、下游知识资产边界清楚 | 真实用户批量场景和失败恢复尚未经过实机验证 | 用真实多格式批次验证导入、复核和交付闭环 |
| 多格式转换架构专家 | 12.5% | 95 | Adapter、Canonical Markdown、独立 Validator 分层；复用 AnyDoc/Pandoc/DOCX 现有路线 | EPUB POC 仍是程序生成样本；AnyDoc 资产路径和出版物样本未比较 | 补真实无 DRM EPUB、EPUB 2/3、复杂表格与媒体对照 |
| Markdown 修复专家 | 12.5% | 96 | 恢复原始 705 行规范，复用 Skills、模型路由和既有整书入口 | 真实模型尚未调用；图片、公式、链接 Validator 仍需补强 | 接通本地模型，逐类建立守卫和原文回查证据 |
| 文件安全专家 | 12.5% | 95 | 明确选择文件、只读源文件、DRM 不绕过、路径/ZIP/原子发布边界 | 安全策略仍主要是合同要求，尚无完整攻击样本测试 | 增加 ZIP bomb、路径穿越、符号链接、取消清理和原子发布测试 |
| UI/UX 专家 | 12.5% | 94 | 三栏、多格式队列、筛选、窄屏和真实状态展示；浏览器 Smoke 通过 | 尚未由用户做视觉盲评；没有真实任务状态和人工复核交互 | 对桌面/窄屏截图做视觉审查，再接入真实任务事件和 review 操作 |
| 自动化测试专家 | 12.5% | 95 | 已有 Markdown fixture、EPUB/DOCX 转换 POC 和浏览器 Smoke CI | 批量后端、取消/重试、ZIP、安全和真实模型 E2E 未覆盖 | 建立完整端到端矩阵，并把每种格式 fixture 纳入 CI |
| 工程维护专家 | 12.5% | 96 | 统一机器合同、单一架构文档、独立 Adapter 和既有代码复用 | POC 与生产 Adapter 的边界还需要在实现中继续收紧 | POC 通过后再抽取稳定接口，禁止复制第二套修复规则 |
| 商业产品专家 | 12.5% | 92 | 本地隐私、批量处理、可追溯质量验收形成差异化价值；桌面先行避免过早建设 SaaS | 未验证目标用户付费意愿、竞品差异和处理成本；不能据此定价 | 先测个人电子书库和专业资料批处理场景，再验证成本、节省时间和付费意愿 |

**等权综合加权平均：**

\[ (97+95+96+95+94+95+96+92) / 8 = 95.0 \]

**阶段判断：设计阶段尚未通过 95 分门槛。** 虽然等权算术平均为 95.0，但 UI/UX（94）和商业产品（92）低于 95，按任务要求不能宣告通过；而且这只是基于源码和预览证据的内部模拟评审，不是外部专家签字。必须改进低于 95 的维度并重新评审。工程验收分暂不计算，因为 HTML 未连接真实任务后端、T5 真实模型和 T6 端到端测试仍未完成。

### 13.1 进入下一阶段前的阻塞项

1. T3：用户视觉审查和真实复核交互仍需完成。
2. T4：复杂 EPUB 真实出版物样本、AnyDoc 资产路径、来源映射和安全限制仍需验证；当前 Pandoc POC 不能直接作为生产 Adapter。
3. T5：必须在可访问的 OpenDesk 本地 Runner 中真实调用 LAN Ollama/Mac96；未获授权不得切换在线模型。
4. T6：补齐批量、取消、重试、文件失败、ZIP、安全和模型不可用等端到端验收。
