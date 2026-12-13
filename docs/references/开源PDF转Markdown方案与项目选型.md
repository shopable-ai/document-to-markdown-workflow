# 开源 PDF 转 Markdown 完整方案与项目选型

| 字段 | 值 |
|---|---|
| document_id | OPEN-SOURCE-PDF-TO-MARKDOWN-SOLUTIONS |
| 研究日期 | 2026-12-05 |
| 状态 | 外部技术参考；未批准为项目架构基线 |
| 研究范围 | 从零选择现成软件、开源引擎、桌面封装和网页服务 |
| 适用目标 | 本地 PDF 转 Markdown、跨平台桌面客户端、网页上传转换与 ZIP 下载 |

> 本文独立于本仓库现有转换代码、Workflow、Skill、适配器和运行记录。评分是选型预评估，不是本仓库实现状态，也不是同一测试集上的实测排名。任何项目正式采用前，必须重新核对指定版本、模型、许可证、依赖和真实输出。

## 1. 先明确：使用一个开源仓库，不等于获得完整产品

开源项目至少分为四种交付层级：

| 层级 | 实际含义 | 典型例子 | 还需要什么 |
|---|---|---|---|
| A. 完整可运行工具 | 安装后用 CLI 或本地 WebUI 转换 | MinerU、Marker | 安装依赖、模型、验证输出 |
| B. 转换 API / 服务 | 已有 HTTP API、任务入口或 Worker | MinerU API、Docling Serve、Marker Server | 用户系统、持久存储、授权、配额和生产运维 |
| C. 转换框架 / 库 | 在自己的程序中调用解析引擎 | Docling、Unstructured | UI、任务、文件交付、异常恢复 |
| D. 底层组件 | 只解决 PDF 解析、渲染或 OCR 的一部分 | PDFium、Poppler、Tesseract、OCRmyPDF | 版面分析、阅读顺序、Markdown 组装、任务和验收 |

因此，不能只比较 GitHub 仓库名称或 Star 数。应先确认项目究竟提供了哪一层能力。

一套可交付的 PDF → Markdown 产品通常至少包含：

1. 输入：PDF 上传、拖放、目录批量输入、页码范围和文件限制。
2. 解析：原生文字提取、页面渲染、OCR、阅读顺序、表格和图片处理。
3. 模型：布局、OCR、公式或视觉模型及其下载、缓存和离线策略。
4. 调度：任务 ID、进度、取消、超时、失败、重试和资源限制。
5. 结果：Markdown、图片资产、manifest、日志或验收报告。
6. 打包：ZIP 生成、相对图片路径、哈希和解压校验。
7. 产品入口：CLI、桌面 UI 或 Web UI/API。
8. 生产服务附加能力：用户隔离、授权下载、持久存储、限流、过期清理和监控。

开源项目可能覆盖其中几项，也可能已经覆盖大部分，但不能默认它们全部具备。

## 2. 评分方法

所有评分均为 0–100 的架构适配度预估。分数用于帮助比较方案，不代表转换准确率、真实吞吐或第三方专家认证。

### 2.1 直接拿来本地使用

| 维度 | 权重 |
|---|---:|
| PDF 转换能力与质量潜力 | 30% |
| 已有 CLI / WebUI 的完整程度 | 25% |
| 安装和运行复杂度 | 15% |
| 批量处理与结果导出 | 15% |
| 本地及离线能力 | 10% |
| 许可证可用性 | 5% |

### 2.2 自己开发桌面客户端

| 维度 | 权重 |
|---|---:|
| 转换能力与质量潜力 | 25% |
| AI 辅助开发和集成速度 | 20% |
| UI 框架及跨平台能力 | 15% |
| 安装、模型和原生依赖管理 | 15% |
| 运行性能与资源效率潜力 | 15% |
| 许可证与再分发风险 | 10% |

### 2.3 自己开发网页 SaaS

| 维度 | 权重 |
|---|---:|
| 转换能力与质量潜力 | 25% |
| API、任务和 Worker 完整程度 | 20% |
| 多任务和多节点扩展能力 | 15% |
| 用户隔离、存储和下载安全 | 15% |
| 部署和运维复杂度 | 10% |
| 许可证与商业使用风险 | 15% |

AI 辅助开发效率与程序运行性能分开评价。AI 能快速生成 API、UI、测试和脚手架，不意味着程序执行更快；Rust 或 Go 的语言性能也不意味着 OCR、模型推理或版面识别自动更快。

## 3. 优先研究的完整开源项目

### 3.1 MinerU：最接近“安装后直接使用”的 PDF 转换工具

| 项目 | 信息 |
|---|---|
| 项目 | MinerU |
| 仓库 | https://github.com/opendatalab/MinerU |
| 文档 | https://opendatalab.github.io/MinerU/zh/ |
| 快速开始 | https://opendatalab.github.io/MinerU/zh/quick_start/ |
| WebUI | https://opendatalab.github.io/MinerU/zh/usage/webui/ |
| API / CLI | https://opendatalab.github.io/MinerU/usage/cli_tools/ |
| 许可证 | Apache-2.0 + MinerU 附加条款 |
| 研究时最新发布 | 4.3.0，2026-12-01 |

**它是什么**

MinerU 不只是 PDF 解析 Python 库。4.x 版本提供 CLI、本地 WebUI、SDK/API、Router 和解析 Worker。可用于本地单文件、目录批量转换，也可作为其他程序调用的转换服务。

**已经覆盖**

- PDF 原生解析和页面布局分析。
- 扫描件 OCR、公式、表格、图片等内容处理。
- Markdown、JSON 等结构化输出。
- 本地 WebUI：上传、查看原文和解析结果、下载输出。
- CLI：文件或目录输入。
- API Server 和异步 Tasks。
- WebUI 可管理本地 Router 和 Worker，并可设置转换并发。

**官方安装和启动示例**

Python 3.12 是官方快速开始建议的新环境版本；当前 4.x 快速开始标注 Python >=3.11、<3.15。

~~~bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -U "mineru>=4.0,<5"
~~~

启动本地 WebUI：

~~~bash
mineru-kit webui --server-name 127.0.0.1 --server-port 7860
~~~

启动 API：

~~~bash
mineru-kit api-server --host 127.0.0.1 --port 8000 --tier standard
~~~

CLI 转换示例：

~~~bash
mineru -p ./input.pdf -o ./output
~~~

**运行环境与部署判断**

- 官方 4.x 快速开始列出 macOS、Windows、Linux。
- 默认基础包已包含 WebUI、ONNX 小模型运行时和 llama.cpp VLM；Apple Silicon 会自动包含 Torch。
- 没有可用 GPU 时可走 CPU 路线；不同推理档位和加速后端的硬件要求不同。
- 首次使用需要获取模型；模型下载并缓存后可配置为本地离线运行。
- 官方文档对 macOS Docker 部署有额外限制，macOS 应按本机安装路线验证，不应默认照搬 Linux Docker 部署。
- WebUI 托管启动时默认一个 Router 和一个解析 Worker；可配置并发，但这不等于多租户生产服务。

**仍需自己开发的部分**

如果只供自己本地使用，可以不开发 UI。如果要做商业 SaaS，仍需自建用户注册、认证、配额、任务历史、持久化结果存储、授权下载、过期清理、审计和计费等功能。不能把内置 Tasks 自动等同于完整 SaaS 数据层。

**许可证重点**

MinerU 依据 Apache-2.0 并附加条款：

- 可以商业使用。
- 基于 MinerU 向第三方提供在线服务，必须在产品界面或公开文档显著标明使用 MinerU。
- 用户及关联方合并口径达到月活超过 1 亿或月收入超过 2000 万美元时，继续使用前需另行取得商业许可。
- 还应逐项审查模型权重及第三方依赖的许可证。

许可证原文：https://github.com/opendatalab/MinerU/blob/master/LICENSE.md

**适用结论**

- 个人本地转换：首选候选。
- 快速搭建网页转换 Demo：首选候选。
- 自建商业服务：可以复用，但必须履行在线服务标识义务并补齐生产业务层。

### 3.2 Docling + Docling Serve：最适合构建自有文档服务的候选

| 项目 | 信息 |
|---|---|
| Docling 仓库 | https://github.com/docling-project/docling |
| Docling 文档 | https://docling-project.github.io/docling/ |
| 安装 | https://docling-project.github.io/docling/getting_started/installation/ |
| 快速使用 | https://docling-project.github.io/docling/usage/ |
| Docling Serve 仓库 | https://github.com/docling-project/docling-serve |
| Serve 配置 | https://github.com/docling-project/docling-serve/blob/main/docs/configuration.md |
| Serve 部署 | https://docling-project.github.io/docling/usage/api_server/deployment/ |
| 许可证 | Docling 与 Docling Serve 代码均为 MIT |
| 研究时最新发布 | Docling 2.156.0，2026-12-02；Serve 1.41.0，2026-12-01 |

**它们是什么**

Docling 是文档解析和结构化转换框架；Docling Serve 是将 Docling 包装成 HTTP API 和异步任务服务的独立项目。二者组合才是较完整的服务端方案。

**Docling 已有能力**

- PDF 文本和布局解析。
- 阅读顺序、表格、公式、图片等文档结构。
- OCR 和可选视觉模型。
- DoclingDocument 统一结构对象。
- Markdown、HTML、JSON 等导出。
- Python API 和 CLI。

安装和使用：

~~~bash
pip install docling
docling ./input.pdf
~~~

Python API 示例：

~~~python
from docling.document_converter import DocumentConverter

converter = DocumentConverter()
document = converter.convert("./input.pdf").document
markdown = document.export_to_markdown()
print(markdown)
~~~

**Docling Serve 已有能力**

安装并启动本地 API 与演示 UI：

~~~bash
pip install "docling-serve[ui]"
docling-serve run --enable-ui
~~~

默认本地访问：

- API：127.0.0.1:5001
- API 文档：/docs
- 演示 UI：/ui

异步转换接口示例：

~~~bash
curl -X POST "http://127.0.0.1:5001/v1/convert/source/async" \
  -H "Content-Type: application/json" \
  -d '{"http_sources":[{"url":"https://arxiv.org/pdf/2501.17887"}]}'
~~~

**数据库和队列的实际区别**

Docling Serve 默认 Local Engine 在当前服务进程内使用线程池，不需要外部 Redis 或数据库服务，适合单机验证。

若选择 RQ Engine：

- 需要 Redis。
- API 实例把任务放入 Redis。
- 独立 rq-worker 负责真正转换。
- API 和 Worker 可以分别扩展。

官方配置：https://github.com/docling-project/docling-serve/blob/main/docs/configuration.md

**重要限制**

- Serve 演示 UI 是示例界面，不是完整文件管理产品。
- 演示 UI 生成的文件会在约 10 小时后从缓存清理。
- Local Engine 的任务状态具有节点局部性，不应默认视为跨节点持久任务数据库。
- 生产服务仍需自己的用户、任务记录、结果存储、下载授权、保留期限和审计机制。
- Docling 依赖 PyTorch 和模型。官方支持 macOS、Linux、Windows 及 x86_64 / arm64；Intel Mac 需要注意 PyTorch 版本兼容，官方提供 Intel Mac 安装说明。
- 模型和第三方依赖需单独审查许可证；MIT 只说明项目代码许可。

**适用结论**

- 作为自建 SaaS 的转换后端：优先候选。
- 作为桌面端的 Python 转换库：优先候选。
- 作为无需开发即可长期保存用户结果的完整网站：不成立，仍需业务和存储层。

### 3.3 Marker：有 CLI、交互式 Web Viewer 和 API Server 的转换工具

| 项目 | 信息 |
|---|---|
| 仓库 | https://github.com/datalab-to/marker |
| 发布记录 | https://github.com/datalab-to/marker/releases |
| 文档与安装 | https://github.com/datalab-to/marker#installation |
| 许可证 | 代码 Apache-2.0；模型权重使用修改版 AI Pubs OpenRAIL-M |
| 研究时最新发布 | 2.2.0，2026-11-12 |

**它是什么**

Marker 是一套 PDF 和文档转换工具，不是单纯的 OCR 库。2.2.0 增加了交互式 Web Viewer、FastAPI Server 和四种转换模式。

**已经覆盖**

- 单文件 CLI：marker_single。
- 目录批量 CLI：marker。
- 交互式 Web Viewer：marker_gui。
- FastAPI API + Viewer：marker_server。
- 页面布局、阅读顺序、文字、表格和 OCR。
- Preview、Markdown、Blocks、Lines、HTML、Chunks、JSON 检查。
- 递归批量处理和跳过已有结果。
- no_ocr、fast、balanced、vllm 模式。

安装：

~~~bash
pip install marker-pdf
~~~

启动 Web Viewer：

~~~bash
marker_gui --port 8000
~~~

启动 API Server + Viewer：

~~~bash
pip install -U uvicorn fastapi python-multipart
marker_server --port 8001
~~~

转换单文件：

~~~bash
marker_single ./input.pdf --mode fast
~~~

递归批量转换：

~~~bash
marker ./input-folder --output_dir ./output --recursive --skip_existing
~~~

**运行环境**

- Python 3.10+，需要 PyTorch。
- Fast / no_ocr 模式可以使用 CPU / ONNX 路线。
- balanced / vllm 的模型推理依硬件和后端而定。
- NVIDIA GPU 通常需要 Docker、NVIDIA Container Toolkit 和 vLLM 环境。
- CPU / Apple Silicon 的部分 VLM 路线使用 llama.cpp。
- 不同模式在 OCR 覆盖和复杂页面质量上有差异，不能只比较页/秒。

**性能证据边界**

Marker v2.2.0 发布说明报告其 Fast / no_ocr 模式使用进程内 Indra ONNX，CPU 转换可达到项目所报告的 7–33 页/秒，并报告 balanced 模式在其 OmniParseBench 上的结果。该数据是项目维护者发布的特定测试结果，不是本项目同一硬件、同一 PDF 集上的实测，也不能直接与 MinerU 或 Docling 的其他测试数字横向比较。

**许可证重点**

代码 Apache-2.0；模型权重采用修改版 AI Pubs OpenRAIL-M。项目 README 表明研究、个人用途和融资/收入低于 500 万美元的创业公司可免费使用模型权重，其他商业使用需查看 Datalab 的商业授权与定价。闭源商业产品不能只看代码许可证就判定可以免费使用全部模型。

**适用结论**

- 本地快速试用和页面级检查：很有竞争力。
- 追求 CPU 转换吞吐：值得做同机对照。
- 商业产品：先解决模型权重许可，不应只按 Apache-2.0 代码许可判断。

### 3.4 docling.rs：Rust 原生路线，值得作为无 Python 方案验证

| 项目 | 信息 |
|---|---|
| 仓库 | https://github.com/docling-project/docling.rs |
| 发布记录 | https://github.com/docling-project/docling.rs/releases |
| 性能报告 | https://github.com/docling-project/docling.rs/blob/master/docs/PERFORMANCE.md |
| PDF 一致性报告 | https://github.com/docling-project/docling.rs/blob/master/docs/PDF_CONFORMANCE.md |
| 许可证 | MIT，另有第三方组件和模型资产声明 |
| 研究时最新发布 | 2.94.2，2026-12-03 |

**它是什么**

docling.rs 是 Docling 的 Rust 实现路线，提供原生 CLI、HTTP 服务、FFI、Python / Node 接口和 WASM 浏览器路线。它不是一个单纯的 PDFium Rust 绑定。

**已经覆盖**

- CLI 输出 Markdown、JSON、HTML、文本等。
- 目录输入和并行页处理。
- HTTP 服务镜像。
- FFI，供其他语言调用。
- Python、NPM 等集成入口。
- 浏览器 WASM Demo，支持本地浏览器侧处理。
- ONNX 布局、OCR、表格等模型。

CLI 示例：

~~~bash
docling-rs ./input.pdf > ./output.md
docling-rs --input ./pdfs --output ./out --jobs 4
~~~

Docker 示例：

~~~bash
docker run --rm -v "$PWD:/data" ghcr.io/docling-project/docling-rs ./input.pdf
~~~

官方 README 表示 PDF、图片和音频需要 ONNX 模型，模型资产总量低于 1GB；Office、HTML、Markdown 和邮件等部分格式不需要模型。预编译安装脚本和容器会带模型，其他安装方式需按文档下载模型。

**已核实的预编译平台**

v2.94.2 官方 Release 资产中可见：

- macOS ARM64（aarch64-apple-darwin）。
- Linux ARM64。
- Linux x86_64。
- Windows x86_64。
- Windows x86_64 DirectML 变体。
- 另有 s390x Linux 资产。

该 Release 资产列表没有看到 macOS Intel x86_64 预编译包；若要支持 Intel Mac，需要另行验证源码构建或其他分发方式。不要把“Rust 跨平台”理解为每个版本都已经提供所有平台的预编译安装包。

**性能与质量证据必须一起看**

项目维护者的 PERFORMANCE.md 报告：在其 8 线程桌面测试中，Rust 版本相对 Python Docling 的热转换约 4.3 倍、端到端约 4.7 倍，峰值内存约为 Python 路线的 2.3–2.6 倍改善。该结果是项目维护者自己的基准，硬件、样本和模型版本不同，必须自行复测。

同一项目的 PDF_CONFORMANCE.md 截至 2026-12-05 显示：

- 14 个有文字 groundtruth 的 PDF 中，严格字节一致为 6/14。
- 忽略纯空白差异为 7/14。
- 复杂双栏、表格、RTL 和标题页阅读顺序仍有模型级差异。

这不是说其余文件都不可用，而是说明它还不能被默认视为 Python Docling 的完全等价替代。质量门必须使用自己的电子书、中文扫描件和表格样本重新验收。

**适用结论**

- 不希望用户安装 Python 的桌面软件：重点候选。
- 希望一个 Rust 内核覆盖 CLI、服务和 WASM：重点候选。
- 对复杂中文书籍、双栏和表格要求严格：先做质量对照，不直接替换成熟 Python 引擎。

### 3.5 Unstructured：企业文档摄取与 ETL 框架，不是电子书产品

| 项目 | 信息 |
|---|---|
| 仓库 | https://github.com/Unstructured-IO/unstructured |
| 文档 | https://docs.unstructured.io/ |
| 发布记录 | https://github.com/Unstructured-IO/unstructured/releases |
| 许可证 | Apache-2.0 |
| 研究时最新发布 | 0.27.39，2026-12-02 |

**它是什么**

Unstructured 更偏向企业文档 ingestion / ETL：把 PDF、Office、HTML 等不同格式解析为结构化元素，方便后续搜索、RAG 和数据管道。

PDF 处理可选择 fast、hi_res、ocr_only 等策略。具体策略会影响模型、系统依赖和输出结构。

**不应误认为**

- 它不是开箱即用的电子书桌面软件。
- 它不等于完整的 PDF → Markdown SaaS。
- 页面级阅读顺序、电子书目录、图片引用、ZIP 交付和独立验收仍需按目标实现。

**适用结论**

如果目标扩展为企业多格式文档摄取、RAG 数据准备，它值得研究；如果目标仅是高保真 PDF 电子书 Markdown，不排在 MinerU、Docling、Marker 之前。

## 4. 底层组件：它们是什么，不能替代什么

| 组件 | 主要职责 | 不能单独完成 | 许可证 / 注意事项 |
|---|---|---|---|
| PDFium | PDF 页面渲染、文字和对象处理 | 完整阅读顺序、OCR、Markdown 产品 | 需核对 PDFium 与第三方依赖许可 |
| Poppler | pdftotext、pdftoppm、pdfinfo、pdfimages | AI 版面理解和复杂 OCR | GPL 系列许可，闭源再分发需法律审查 |
| Tesseract | OCR 引擎 | PDF 结构、表格和完整电子书输出 | Apache-2.0；语言数据需单独核对 |
| OCRmyPDF | 给扫描 PDF 添加 OCR 文字层、旋转等预处理 | 直接恢复完整 Markdown 结构 | MPL-2.0；部分依赖另有许可 |
| Apache PDFBox | Java PDF 读取、写入、渲染等 | 高级 AI 布局理解和复杂 OCR | Apache-2.0 |
| PyMuPDF | PDF 文字、坐标、图片、渲染和操作 | 完整产品和全部语义恢复 | AGPL-3.0 / 商业许可，闭源产品必须先审查 |

这些组件适合构建自有引擎或替换某个明确瓶颈，不应把“可以读 PDF”当成“可以高质量转换电子书”。

## 5. 六套完整产品方案及评分

下表评分针对完整交付方式，而不是 GitHub 项目本身。

### 5.1 方案 A：直接使用 MinerU 本地工具

**评分：96/100；个人本地使用首选。**

结构：

~~~text
PDF
 ↓
MinerU 本地 WebUI / CLI
 ↓
解析 Worker + 本地模型
 ↓
Markdown + JSON + 图片资产
 ↓
下载 / 导出 ZIP
~~~

已有功能：CLI、WebUI、API、Tasks、Router、Worker 和输出下载。

自己要做：如果只是自己使用，几乎不需要写代码；如果要长期管理批次、用户和结果，则需要再开发。

不需要：自建 UI、Redis、PostgreSQL、Kubernetes。

主要代价：Python 环境、模型下载和磁盘空间；在线服务有 MinerU 标识义务。

### 5.2 方案 B：直接使用 Marker 本地工具

**评分：93/100；本地性能和页面检查的竞争方案。**

结构：

~~~text
PDF
 ↓
marker_gui / marker_single / marker
 ↓
fast / balanced / vllm 等模式
 ↓
Markdown / HTML / JSON / Blocks
 ↓
文件结果
~~~

已有 CLI、Web Viewer、API Server 和批量转换。

自己要做：如果仅本地使用，无需开发 UI；若要长期任务历史和多用户服务，仍需补业务层。

主要代价：Python、PyTorch 和模式相关推理环境；模型 OpenRAIL-M 商业许可需要先核对。

### 5.3 方案 C：Docling + Docling Serve 本地服务

**评分：91/100；API 和服务集成优先。**

结构：

~~~text
PDF / 图片 / 文档
 ↓
Docling Serve API
 ↓
Local Engine
 ↓
Docling 解析管线
 ↓
Markdown / JSON / HTML
~~~

已有 API、异步任务、Local Engine 和演示 UI。

自己要做：持久化结果、长期历史、完整 UI 和授权下载。

单机 Local Engine 不需要 Redis；RQ 分布式 Worker 才需要 Redis。

### 5.4 方案 D：Tauri + MinerU，开发自己的桌面软件

**评分：94/100；跨平台桌面产品首选候选。**

结构：

~~~text
自有桌面 UI（Tauri）
       ↓
本地转换进程（MinerU）
       ↓
模型 + PDF/OCR 解析
       ↓
任务结果与独立验收
       ↓
Markdown + assets + ZIP
~~~

Tauri 负责 UI、窗口、文件选择、更新和宿主能力；MinerU 负责转换。

自己要做：产品 UI、任务列表、进度、取消/恢复、Python 与模型安装、签名、自动更新和跨平台打包。

不需要自己重写 PDF 解析算法。

### 5.5 方案 E：Docling Serve + 自建 Web SaaS

**评分：95/100；在线转换服务首选候选。**

结构：

~~~text
用户浏览器
    ↓
自有 Web 前端
    ↓
API / 用户认证 / 配额
    ↓
PostgreSQL（用户与任务）
    ↓
Docling Serve
    ↓
Local Worker 或 Redis + RQ Worker
    ↓
对象存储（原文件、Markdown、图片、ZIP）
    ↓
授权下载链接
~~~

自己要做：账号、用户隔离、上传限制、任务历史、结果存储、授权下载、过期清理、计费和监控。

不需要自己做：PDF 版面分析、OCR 和 Markdown 解析算法。

推荐演进：

- 单机 Demo：Docling Serve Local Engine，不引入 Redis。
- 单服务器生产：先确定任务持久化和结果存储，再决定是否使用 PostgreSQL。
- 多 Worker：Redis + RQ 或经验证的 PostgreSQL 队列。
- 多节点：对象存储、任务租约、Worker 隔离、指标和告警。

### 5.6 方案 F：Tauri + docling.rs 原生内核

**评分：88/100；无 Python 运行时的候选。**

结构：

~~~text
Tauri 桌面 UI
      ↓
docling.rs 原生 CLI / 库 / HTTP
      ↓
PDFium + Rust 解析 + ONNX 模型
      ↓
Markdown + assets
      ↓
ZIP
~~~

自己要做：桌面 UI、安装更新、模型资产管理、结果管理和质量验收。

优势：可减少 Python/PyTorch 环境依赖，Rust CLI、服务和 WASM 具有复用价值。

风险：预编译架构覆盖不完整；PDF 一致性尚有差异；必须核对模型、PDFium 和第三方资产。

### 5.7 方案 G：完全自己组合 PDF 组件

**评分：74/100；仅在现有成熟引擎不满足特殊要求时采用。**

结构：

~~~text
PDF
 ↓
PDFium / Poppler
 ↓
Tesseract / Apple Vision / RapidOCR
 ↓
布局分析与阅读顺序模型
 ↓
表格、公式、图片关系恢复
 ↓
Markdown Builder
 ↓
独立验收
 ↓
ZIP
~~~

优点：控制权最高，可按页面类型选择最合适的组件。

缺点：需要自行开发布局识别、阅读顺序、OCR 路由、表格重建、图片关联、异常处理和测试基准；这是开发工作最多的路线。

## 6. 三种产品目标的独立排序

### 6.1 只想直接使用，不开发自己的产品

| 排名 | 方案 | 评分 | 理由 |
|---:|---|---:|---|
| 1 | MinerU 本地 WebUI / CLI | 96 | 功能覆盖最完整，直接可用 |
| 2 | Marker GUI / CLI | 93 | 页面检查、模式和批量功能突出 |
| 3 | Docling + Docling Serve | 91 | API 完整，UI 是演示型 |
| 4 | docling.rs CLI / WASM | 88 | 原生路线有吸引力，但需验收质量 |
| 5 | Unstructured | 82 | 偏 ETL，不是电子书产品 |

### 6.2 自己开发跨平台桌面客户端

| 排名 | 方案 | 评分 | 理由 |
|---:|---|---:|---|
| 1 | Tauri + MinerU | 94 | 转换成熟，UI 和宿主可独立开发 |
| 2 | PySide6 + MinerU | 93 | Python 集成直接，原型最快 |
| 3 | Tauri + Docling | 92 | MIT 代码，生态成熟 |
| 4 | Tauri + docling.rs | 88 | 原生性能潜力好，但需验证一致性 |
| 5 | 自建底层转换内核 | 74 | 研发和长期维护成本最高 |

### 6.3 自己开发网页上传转换 SaaS

| 排名 | 方案 | 评分 | 理由 |
|---:|---|---:|---|
| 1 | Docling Serve + 自建业务层 | 95 | MIT 服务端代码，Local/RQ 两种模式 |
| 2 | MinerU API/Tasks + 自建业务层 | 94 | 转换、Router、Worker 和任务入口较完整 |
| 3 | Marker Server + 自建业务层 | 89 | Viewer/API 方便，但不是完整生产队列 |
| 4 | Go API + docling.rs Worker | 87 | 多语言服务架构，前期集成更多 |
| 5 | 自建底层转换服务 | 74 | 只有特殊需求才值得 |

以上是不同目标下的加权决策评分，不能把三张表的分数当作同一场性能测试。

## 7. 框架应该负责什么

框架与转换引擎是不同层次，不应混为一谈。

| 框架 | 负责什么 | 不负责什么 |
|---|---|---|
| Tauri 2 | 桌面窗口、UI 宿主、系统文件能力、sidecar 和更新 | PDF OCR 和布局识别 |
| PySide6 | Python 桌面 UI、拖放、进度、任务窗口 | PDF 复杂解析算法 |
| FastAPI | Web API、上传、状态、下载接口 | 持久任务队列和 PDF 解析 |
| Go Chi / Gin | 高并发 API、业务服务、文件 I/O | 复杂 PDF 文档理解 |
| PostgreSQL | 用户、任务、授权、元数据持久化 | OCR 和模型推理 |
| Redis + RQ / Celery | 后台任务队列、重试、Worker 调度 | 转换质量 |
| SQLite | 单机任务和设置持久化 | 多主机共享 WAL 写入 |
| S3 / MinIO | 原始文件、资产和 ZIP 对象存储 | 用户权限和任务语义 |

**数据库与队列边界**

- 本地单机：可以不使用外部数据库和 Broker。
- SQLite：有数据库引擎，但不需要独立数据库服务。
- Docling Serve Local Engine：单机线程池，不需要 Redis。
- Docling Serve RQ：需要 Redis 和独立 Worker。
- 多节点服务：通常需要 PostgreSQL、Redis 或其他可靠队列，以及共享对象存储。
- 不应让多台电脑通过网络共享同一个 SQLite WAL 数据库。

## 8. AI 辅助开发与运行性能分别评价

### 8.1 AI 辅助开发

| 工作 | AI 辅助潜力 | 仍需人工验证 |
|---|---:|---|
| 桌面 UI 脚手架 | 高 | 多分辨率、系统拖放 |
| API 和 JSON 合同 | 高 | 错误语义、兼容性 |
| ZIP 打包和哈希 | 高 | 中断、路径、文件一致性 |
| 任务状态机 | 中高 | 幂等、取消、重试 |
| 安装包构建 | 中 | 干净系统和原生依赖 |
| 子进程生命周期 | 中 | 真机退出、崩溃和孤儿进程 |
| OCR 保真 | 低至中 | 原 PDF 对照和人工抽样 |
| 多机故障恢复 | 低至中 | 故障注入和并发测试 |

### 8.2 运行性能

不能用语言本身的性能推断完整 PDF 转换速度。

docling.rs 的公开性能分析指出，其 PDF 管线中 ONNX 模型推理占据主要耗时，文本提取和 Markdown 组装所占比例很小。这意味着只把外围 Python 改成 Rust，未必能明显缩短转换时间。

优先测量：

1. PDF 页面渲染。
2. OCR。
3. 布局模型。
4. 表格模型。
5. 图片缩放和预处理。
6. 文件 I/O。
7. 任务排队和资源等待。
8. ZIP 与验收。

只有确认某一环节是实际瓶颈，才决定替换模型、渲染器或单个工序。

## 9. 真实对照测试计划

### 9.1 输入样本

建议先准备 12–20 份相同输入：

| 类型 | 关注点 |
|---|---|
| 原生文字 PDF | 文字提取、标题和段落 |
| 扫描 PDF | 中文 OCR |
| 双栏 PDF | 阅读顺序 |
| 多级标题 | 目录和章节层级 |
| 表格密集 | 行列和合并单元格 |
| 图片密集 | 图片资产和相对引用 |
| 数学公式 | 公式内容 |
| 中英文混合 | 字符和标点 |
| 旋转或裁切 | 页面几何 |
| 超大页面 | 渲染资源 |
| 超长电子书 | 长任务稳定性 |
| 异常 PDF | 崩溃和失败恢复 |

### 9.2 必须统一的条件

- 输入文件 SHA-256 相同。
- 页码范围相同。
- 硬件、系统和温度状态可记录。
- 模型版本、OCR 语言、解析档位记录。
- 首次模型下载时间与正式转换时间分开。
- 冷启动、热启动、缓存命中和续跑分开。
- 不用一个工具的厂商 benchmark 与另一个工具的不同硬件数据直接排名。

### 9.3 质量验收

- 页面覆盖率和页序。
- 正文文字覆盖与关键字符保真。
- 双栏阅读顺序。
- 标题、列表和段落结构。
- 表格行列和单元格内容。
- 图片数量、路径、引用顺序。
- 公式、代码和特殊符号。
- ZIP 解压与 Markdown 离线打开。
- 不允许无证据删除正文。

### 9.4 性能和稳定性验收

- 单本冷跑和热跑墙钟。
- 首个结果出现时间。
- P50、P95。
- CPU、峰值 RSS、交换内存、磁盘峰值。
- 1、2、4、8 个任务并发。
- 任务取消、重复提交、崩溃重启。
- 磁盘空间不足。
- ZIP 写入中断。
- 任务隔离和结果哈希。

### 9.5 采用门槛

候选方案必须同时满足：

1. 输出质量达到预先确定的业务门槛。
2. 没有无法解释的页面、正文或图片丢失。
3. 安装和运行依赖可控。
4. 许可证允许目标分发和商业模式。
5. 性能收益在相同机器和输入上可复现。
6. 故障恢复不产生错误的完成状态。

质量不通过时，不得因为速度快而晋级。

## 10. 最终选型建议

| 目标 | 首选 | 最强替代 | 需要警惕 |
|---|---|---|---|
| 个人立即使用 | MinerU | Marker | 模型下载和硬件要求 |
| 快速做桌面产品 | Tauri + MinerU | PySide6 + MinerU | sidecar、模型和安装包 |
| 商业网页转换服务 | Docling Serve + 自建业务层 | MinerU API + 自建业务层 | 任务持久化、存储和许可证 |
| 无 Python 原生产品 | Tauri + docling.rs | Rust CLI / HTTP | PDF 一致性和预编译架构 |
| 完全自研转换算法 | PDFium/Poppler + OCR + 自有布局模型 | 其他文档模型 | 研发成本和长期维护 |

**建议的决策顺序**

1. 先直接运行 MinerU 和 Marker，确认无需开发时的真实使用体验。
2. 运行 Docling Serve，确认 API、异步任务和单机部署边界。
3. 用同一批 PDF 比较四个核心引擎：MinerU、Docling、Marker、docling.rs。
4. 只有在明确需要自有 UI、用户体系或部署能力时，才开发桌面端或 SaaS。
5. 不因 Go/Rust 的语言优势而提前重写 PDF 转换算法。

## 11. 本次研究已确认与待验证边界

| 结论 | 状态 |
|---|---|
| MinerU 4.3.0 有 CLI、WebUI、API 和任务相关能力 | 官方文档与发布记录已确认 |
| MinerU 在线服务有显著标识义务 | 许可证原文已确认 |
| Docling 2.156.0 提供 Python API、CLI 和 Markdown 导出 | 官方文档已确认 |
| Docling Serve 1.41.0 有 Local 与 RQ 模式 | 官方配置和部署文档已确认 |
| Docling Serve Local 不要求 Redis；RQ 需要 Redis | 官方文档已确认 |
| Marker 2.2.0 有 CLI、GUI 和 API Server | 发布记录与 README 已确认 |
| Marker 模型与代码采用不同许可证 | README 已确认，商业使用须进一步审查 |
| docling.rs 2.94.2 有原生 CLI、HTTP、FFI、WASM 等路线 | README 与 Release 已确认 |
| docling.rs 当前 PDF 一致性 6/14 严格、7/14 空白归一化 | 项目自己的 PDF_CONFORMANCE.md 已确认 |
| docling.rs 约 4.3×/4.7× 性能数据 | 项目自己的性能报告，尚非独立第三方复测 |
| MinerU、Docling、Marker 在中文电子书上的相对质量 | 待同一测试集验证 |
| 各方案在本机上的 25 分钟基准是否改善 | 待实机测试 |
| 三平台完整安装、升级和离线模型运行 | 待干净系统验证 |
| 商业再分发的全部传递依赖和模型许可 | 待 SBOM 与法律审查 |

### 版本校正记录

本次以官方 Release 和文档重新核对后，采用以下版本：

- MinerU：4.3.0，不以浮动的“4.x 最新版”替代本次记录。
- Docling：2.156.0。
- Docling Serve：1.41.0。
- Marker：2.2.0。此前讨论中的 2.2.1 不应作为已确认版本。
- docling.rs：2.94.2。此前讨论中的 0.58.0 不应作为当前版本。

这些是 2026-12-05 的研究快照，不是永久版本约束。正式实验应锁定实际安装版本和依赖。

## 12. 官方资料索引

### 核心转换项目

- MinerU 仓库：https://github.com/opendatalab/MinerU
- MinerU 4.3.0 Release：https://github.com/opendatalab/MinerU/releases/tag/mineru-4.3.0-released
- MinerU 快速开始：https://opendatalab.github.io/MinerU/zh/quick_start/
- MinerU WebUI：https://opendatalab.github.io/MinerU/zh/usage/webui/
- MinerU License：https://github.com/opendatalab/MinerU/blob/master/LICENSE.md
- Docling 仓库：https://github.com/docling-project/docling
- Docling 2.156.0 Release：https://github.com/docling-project/docling/releases/tag/v2.156.0
- Docling 安装：https://docling-project.github.io/docling/getting_started/installation/
- Docling Quickstart：https://docling-project.github.io/docling/usage/
- Docling Serve 仓库：https://github.com/docling-project/docling-serve
- Docling Serve 1.41.0 Release：https://github.com/docling-project/docling-serve/releases/tag/v1.41.0
- Docling Serve 配置：https://github.com/docling-project/docling-serve/blob/main/docs/configuration.md
- Marker 仓库：https://github.com/datalab-to/marker
- Marker 2.2.0 Release：https://github.com/datalab-to/marker/releases/tag/v2.2.0
- Marker README 与商业许可：https://github.com/datalab-to/marker#commercial-usage
- docling.rs 仓库：https://github.com/docling-project/docling.rs
- docling.rs 2.94.2 Release：https://github.com/docling-project/docling.rs/releases/tag/v2.94.2
- docling.rs 性能报告：https://github.com/docling-project/docling.rs/blob/master/docs/PERFORMANCE.md
- docling.rs PDF 一致性报告：https://github.com/docling-project/docling.rs/blob/master/docs/PDF_CONFORMANCE.md
- Unstructured 仓库：https://github.com/Unstructured-IO/unstructured
- Unstructured 文档：https://docs.unstructured.io/

### 桌面与服务框架

- Tauri：https://v2.tauri.app/
- Tauri Sidecar：https://v2.tauri.app/develop/sidecar/
- PySide6：https://doc.qt.io/qtforpython-6/
- FastAPI：https://fastapi.tiangolo.com/
- Celery：https://docs.celeryq.dev/
- RQ：https://python-rq.org/
- River：https://github.com/riverqueue/river
- SQLite：https://www.sqlite.org/docs.html
- PostgreSQL：https://www.postgresql.org/docs/

### 底层 PDF / OCR 组件

- PDFium：https://pdfium.googlesource.com/pdfium/
- Poppler：https://poppler.freedesktop.org/
- Tesseract：https://github.com/tesseract-ocr/tesseract
- OCRmyPDF：https://github.com/ocrmypdf/OCRmyPDF
- Apache PDFBox：https://pdfbox.apache.org/

---

**文档维护原则**

- 本文是外部开源技术研究和候选方案目录，不是当前项目需求或架构权威。
- 新版本发布后，先核对官方 Release、安装说明、许可证和平台资产，再更新版本快照。
- 项目 README 的功能声明、维护者 benchmark 和本仓库真实测试结果必须分开记录。
- 只有完成同一输入、同一硬件、同一验收标准的对照测试后，才允许把候选方案晋级为推荐实施方案。
- 本文不授权替换当前生产转换路线，不代表任何外部引擎已通过本仓库的质量验收。
