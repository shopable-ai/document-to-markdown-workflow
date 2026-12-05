# PDF → Markdown 交互预览 · 自动验收记录

- 运行时间（UTC）： 2026-12-05T17:16:37.972Z
- 浏览器： Chromium / Playwright
- 视口： 1440×900、1280×800、900×900、390×844
- 测试项： 9
- 通过： 7
- 失败： 2
- 页面运行时异常： 0

## 测试结果

| 测试项 | 结果 | 备注 |
|---|---|---|
| OpenDesk 平台入口：1440×900 / 1280×800 / 900×900 / 390×844 截图 | PASS |  |
| OpenDesk 平台入口：搜索、分类、详情、安装与打开 | FAIL | locator.click: Error: strict mode violation: locator('#appGrid .app-card') resolved to 6 elements:     1) <article class="app-card" data-detail="pdf">…</article> aka getByText('⇩PDF → Markdown文档处理 · 0.1.0 · 预览将 PDF 电子书与技术文档转换为 Markdown 结果包。演示 · 未安装安装')     2) <article class="app-card" data-detail="voice">…</article> aka getByText('◖Voice InputAI 工具 · 演示版本用手机语音输入，向电脑和编辑器快速投递文本。演示 · 已安装打开')     3) <article class="app-card" data-detail="tab">…</article> aka getByText('▥TabDepot 标签仓开发效率 · 演示版本整理浏览器标签页，减少窗口与标签切换成本。演示 · 已安装打开')     4) <article class="app-card" data-detail="screen">…</article> aka getByText('◉Screen Recorder自动化 · 演示版本快速录制屏幕、选择区域并管理录制结果。演示 · 未安装安装') |
| PDF 桌面工作台：多文件、处理中、成功、失败、取消与重试 | PASS |  |
| PDF 桌面工作台：引擎管理安装向导与设置 | PASS |  |
| PDF 桌面工作台：1280×800 / 900×900 窄窗口布局 | PASS |  |
| Shopable Station：1440×900 / 1280×800 / 900×900 / 390×844 响应式截图 | PASS |  |
| Shopable Station：成功、失败、取消、重试与 ZIP 下载 | PASS |  |
| Shopable Station：登录门槛与历史记录演示 | PASS |  |
| 原型安全边界：不调用网络、不读取 PDF 正文、不提交真实上传 | FAIL | AssertionError [ERR_ASSERTION]: The input did not match the regular expression /不上传\|未上传\|不读取/. Input:  '<!doctype html>\n' +   '<html lang="zh-CN">\n' +   '<head>\n' + |

## 截图证据

- opendesk-platform-entry-1440x900.jpg（1440x900）
- opendesk-platform-entry-1280x800.jpg（1280x800）
- opendesk-platform-entry-900x900.jpg（900x900）
- opendesk-platform-entry-390x844.jpg（390x844）
- pdf-desktop-empty-1440x900.jpg（1440x900）
- pdf-desktop-queue-1440x900.jpg（1440x900）
- pdf-desktop-processing-1440x900.jpg（1440x900）
- pdf-desktop-success-1440x900.jpg（1440x900）
- pdf-desktop-engine-manager-1280x800.jpg（1280x800）
- pdf-desktop-1280x800.jpg（1280x800）
- pdf-desktop-900x900.jpg（900x900）
- shopable-station-1440x900.jpg（1440x900）
- shopable-station-1280x800.jpg（1280x800）
- shopable-station-900x900.jpg（900x900）
- shopable-station-390x844.jpg（390x844）
- shopable-station-processing-1440x900.jpg（1440x900）
- shopable-station-success-1440x900.jpg（1440x900）

## 解释

- 页面使用静态演示数据；未连接真实转换引擎、上传服务、AuthService、CMS、支付或 Marketplace。
- 选择本地 PDF 只读取文件名和字节数；不读取文件正文、不上传。
- ZIP 下载是实际生成的演示 ZIP；内部 Markdown、manifest 和验收报告均明确标记 demo，不代表真实转换质量。
- 本记录是自动化交互验收，不等于生产 UI、OpenDesk 真机 Runtime 或 Station 云端服务验收。
