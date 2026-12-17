# PDF → Markdown · 交互预览

PDF 产品化 R1 的三个独立 HTML 原型位于[仓库的预览目录](../../../../产品方案/交互预览/)。页面可本地双击打开，无需 CDN、构建工具或真实后端。

## 页面入口

| 页面 | 文件 | 用途 |
|---|---|---|
| OpenDesk 平台入口 | opendesk-platform-entry.html | 应用发现、分类、搜索、应用详情、安装/打开状态；概念 App Center，不代表现有内嵌商店 |
| PDF 桌面工作台 | pdf-to-markdown-desktop.html | 本地 PDF 导入、模式选择、多文件队列、进度、取消、失败重试、结果 ZIP、引擎管理与设置 |
| Shopable Station 网页产品 | shopable-station-pdf-converter.html | 产品介绍、桌面版入口、在线转换工作台、任务状态、ZIP、登录和历史记录演示 |

三个 HTML 必须放在同一目录，平台入口中的“查看工作台”会相对跳转到桌面工作台。

## 原型边界

- 明确为交互演示，不执行真实 PDF 转换。
- 文件选择只读取浏览器提供的文件名、MIME 和字节数；不读取 PDF 正文、不上传文件。
- 不连接 OpenDesk Runtime、真实引擎、Station API、AuthService、CMS、支付或 Marketplace。
- 所有任务、进度、账号、历史和引擎安装状态均为模拟数据。
- ZIP 下载是真实可解压的演示 ZIP；其中 index.md、manifest.json 和 validation-report.json 均标记为 demo，不可作为转换质量证据。
- 页面展示的引擎为候选项；Workflow A 是现有项目基线。正式选型必须等 T5 同机同样本 POC。
- 页面显示的安装、登录、在线转换和历史记录不代表这些生产能力已经实现。

## 自动交互测试

- 测试脚本：tests/preview-smoke.mjs
- 测试依赖：tests/package.json
- GitHub Actions：../../.github/workflows/pdf-preview-ui.yml
- 运行报告：preview-test-report.md（工作流执行后生成）
- 截图：evidence/（工作流执行后生成）

测试视口：1440×900、1280×800、900×900、390×844。

测试覆盖：搜索/分类/详情/安装/打开、多文件队列、处理中/成功/失败/取消/重试、ZIP 文件完整性、引擎安装向导、设置、登录门槛、历史记录、唯一 DOM ID、隐私边界。

## 本地运行测试

在仓库根目录执行：

~~~bash
cd 产品方案/交互预览/tests
npm install --no-save playwright
npx playwright install chromium
node preview-smoke.mjs
~~~

脚本会在 HTML 原型的 `evidence/` 目录写入 JPEG 截图，并在本目录写入 [preview-test-report.md](preview-test-report.md)。测试覆盖浏览器里的原型交互。


## 视觉概念版本

视觉概念图与 HTML 交互预览分开维护，概念图不代表生产 UI 或可点击交互。

| 版本 | 文件 | 定位 | 评审结论 |
|---|---|---|---|
| R1.1 Layout Candidate V2 | [SVG 概念图](concepts/pdf-to-markdown-desktop-r1.1-layout-v2.svg) · [评审记录](concepts/pdf-to-markdown-desktop-r1.1-layout-v2.md) | 三栏布局候选 | 保留布局结构；视觉风格不通过，不得作为最终视觉基准 |

V2 的用户评审反馈：布局约 65/100，整体视觉偏传统管理后台。下一轮应保留三栏结构，重新设计视觉语言、字体层级、任务列表、Markdown 预览和右侧检查器；不得沿用上一轮 95.5/100 的主观评分。
