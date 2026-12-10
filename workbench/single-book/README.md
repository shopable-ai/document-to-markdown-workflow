# 单本 PDF 转 Markdown

[打开交互预览](index.html)。直接在浏览器打开这个 HTML 即可操作。选择 PDF 和文件夹、开始转换、停止并继续，或用「演示结果」切换验收通过、需要复核和转换失败。

## 本机转换

在已配置仓库转换依赖的 Mac 上，从项目根执行以下命令。使用项目配置的 Python，确保环境有 Pillow、PyYAML 和 Poppler 工具。扫描页或复杂页面需要的本机 OCR 和视觉能力由现有转换路线处理。

```bash
python3 workbench/single_book_server.py
```

在浏览器中打开 `http://127.0.0.1:8766/`。可把一本 PDF 拖到 PDF 文件区，也可点「选择 PDF」或输入绝对路径。拖放会把文件副本保存在本机应用的状态目录，供后台及续跑使用。选好保存位置后，点「检查保存位置」核对全书页数和新结果文件夹，再点「开始转换」。macOS 选择窗口由本机服务打开，找不到窗口时可回到桌面查看。

等待「验收通过」后点「打开 Markdown」或「打开结果文件夹」。正文入口是 `index.md`。如需移动，请把正文和它引用的图片一起保留。遇到「需要复核」或「转换失败」时，按提示打开可用的报告、日志或文件夹。

运行中可查看后台阶段、活动页和最后一次进度更新时间。后台确认页数后，会显示「已处理 X / Y 页」和「页处理进度」百分比。100% 代表页处理完成，组装和正式验收可继续。连接恢复后，网页会查询同一任务。

关闭网页后，正式后台任务继续运行。浏览器重开后查询同一任务。终止网页服务也会保留后台任务，使用原状态目录重新启动服务即可回看。服务仅监听本机回环地址。默认状态目录为 `~/.codex/single-book-workbench`，可用 `--state-dir` 指定独立目录，用 `--default-output` 改默认保存位置，用 `--port` 改端口。

## 新界面试用

使用单独的端口、状态和输出目录启动候选版。终端会打印实际回环地址。首页「本机试用」可以转换真实 PDF。「交互预览」演示结果，不启动后台转换。

```bash
trial_dir=$(mktemp -d /tmp/ebook2md-design.XXXXXXXX)
python3 workbench/single_book_server.py --ui candidate --port 0 \
  --state-dir "$trial_dir/state" --default-output "$trial_dir/output"
```

[网页设计验收](网页设计验收.md)记录固定量表、发布硬门和证据要求。候选实现位于 `workbench/single-book-candidate/`。

## 用样本复验

```bash
trial_dir=$(mktemp -d /tmp/ebook2md-ui.XXXXXXXX)
python3 workbench/single-book/sample_pdf.py "$trial_dir/Rain Garden Notebook.pdf"
python3 workbench/single_book_server.py --port 8767 \
  --state-dir "$trial_dir/app-state" --default-output "$trial_dir/output"
```

打开 `http://127.0.0.1:8767/` 并选择这个 5 页 PDF，确认默认输出目录后开始。样本正文是为验收编写的原创文本，可自由复制、修改与再分发。

Node.js 与 Playwright Chromium 已配置后，可从项目根运行进度专项检查。第一条用受控回放检查界面和可访问性。第二条生成带唯一指纹的三页 PDF，通过正式本机服务运行一次，保存配对的后台快照、网页响应和截图。

```bash
node workbench/tests/single_book_progress_acceptance.cjs
node workbench/tests/single_book_progress_acceptance.cjs --live
```

从[单本 UI 验收检查表](UI验收检查表.md)复测正常路径、失联、验收门和键盘操作。工具验证、正式运行和独立评分见[验证与评分](验证与评分.md)。续接整体工作台设计时，使用[单本交互与状态映射](单本交互与状态映射.md)。
