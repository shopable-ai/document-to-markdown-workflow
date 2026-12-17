# 项目协作指南

本仓库维护文档转 Markdown 的工作流规格、可执行契约和验收证据。项目全貌见 [README.md](README.md)。
本页只写入口和操作边界；参数、状态字段及验收细节以各节链接的契约为准。

| 要做什么 | 从哪里开始 |
| --- | --- |
| 转换一个或多个文档 | [发起转换](#发起转换) |
| 启动、查询、取消或恢复后台任务 | [管理长任务](#管理长任务) |
| 续跑或导出 PDF 集合 | [续跑与集合交付](#续跑与集合交付) |
| 核对转换结果 | [验收与交付](#验收与交付) |
| 修复读者层页面 | [逐页修复](#逐页修复) |
| 维护规格、文档或目录 | [维护与验证](#维护与验证) |

## 发起转换

> 转换电子书格式：来源 `<SOURCE>`。
>
> 文档转 Markdown：来源 `<SOURCE>`；输出到 `<OUTPUT_ROOT>`；页码全部。

收到上述任一请求后，先读[生产运行契约](contracts/workflow-a-production-runtime-context.yaml)。按类型分流，一来源一包。

1. **先处理明确的候选关系。** 仅当用户明确说明一份 PPTX 和一份 PDF 是同一文档的候选版本时才配对。按[注册表](workflow-registry.yaml)的 `candidate_comparison_entrypoint` 比较两份文件共有的代表页；只有选定的版本进入待转换清单。
2. **再分流待转换来源。** 对 PDF 路径去重。**转换电子书格式**默认把 PDF 送入整本 MinerU 队列，EPUB 走[原生 EPUB](skills/native-epub-to-markdown/SKILL.md)。**文档转 Markdown** 仍按原规则，两份及以上 PDF 走正式逐页 `pdf-collection`，一份 PDF 走原单来源入口。其他格式各走对应入口。

### 电子书 PDF：启动整本 MinerU 队列

一份或多份 PDF 均用 `pdf-collection --route mineru --pages all`。清单为 UTF-8，每行一个绝对 PDF 路径。单份可将 `--source-list` 换成 `--source "/absolute/path/book.pdf"`。

```bash
python3 adapters/pdf_background_task.py start \
  --task-type pdf-collection --route mineru \
  --source-list "/absolute/path/pdfs.txt" --pages all
```

省略 `--output-root` 时，按规范化来源选择和页码确定项目内的 `runs/ebook-<digest>/`，也可显式指定输出根。标准批次根为 `<output_root>/conversions/mineru`。命令行默认每队列一本，可在启动时用 `--mineru-book-jobs <1..4>` 设置整本并发。网页按本机容量推荐并发数。并发转换共用一个队列的本机锁，原 ID 续跑继承设置。

运行前核验本机 MinerU 4.3.0。可用 `--mineru-kit` 或 `WORKFLOW_MINERU_KIT` 指定。当前使用 Flash + Auto 离线解析，缺模型时报告失败。已登记任务沿用原 ID 和路线。旧路线可显式选用，MinerU 缺依赖、失败或耗时较长时不自动改线。[后台任务说明](docs/references/pdf-background-task.zh.md#启动电子书-pdf-整本队列)

### 按需读取上下文

- 默认只载入来源或 PDF 清单、输出根、页码和生产运行契约。仅在用户查询、需要用户决策或遇到真实异常时读取当前进度，结束后读取验收摘要。核对路由时才查[工作流注册表](workflow-registry.yaml)对应条目。
- 参数不明时，给所选命令加 `--help`（后台启动用 `start --help`）。正常生产执行不得读取 `adapters/*.py`。
- 常规运行不预读提示词、目标与任务树、设计、参考资料、测试或历史运行。某个步骤明确要求时才读取该步骤登记的提示词；改变路线、阶段或验收规则时再查[完整工作流](workflows/document-to-markdown-assets/workflow.yaml)与相关契约。
- 排查时先看 stderr、`--help` 和失败报告。仍不足且已定位报错模块，或实际行为与契约不符时，才读相关函数。用户明确要求改代码或审查代码时，可读相关的最小范围。

### 命令环境

全文命令从项目根运行。示例里的 `python3` 指已配置依赖的项目解释器；如系统 Python 缺 Pillow（`PIL`）或 PyYAML（`yaml`），先激活项目环境或换成其解释器路径。用对应入口的 `--help` 确认能启动；生产依赖和放行条件以[生产运行契约](contracts/workflow-a-production-runtime-context.yaml)为准。

### 单来源：选择执行入口

本节用于通用文档请求和显式旧路线。预计超过 30 秒时走[后台入口](#管理长任务)。

**单 PDF**：默认逐页混合。整本视觉仅在明确批准后加 `--visual-only`；同步续跑复用原包的准确 `--run-root`，并加 `--resume`。

```bash
python3 adapters/lan_pdf_markdown_graph.py \
  --source "/absolute/path/input.pdf" \
  --run-root "/absolute/path/output-root/package" \
  --pages all
```

**单份非 PDF**（如 DOCX 或 PPTX）：使用单来源执行器。执行 DOCX 前，确认 runner 能找到可执行的[本机 Pandoc](contracts/workflow-a-source-runner.yaml)；找不到就停在依赖检查。

```bash
python3 adapters/workflow_a_source_runner.py \
  --source "/absolute/path/input.docx" \
  --output-root "/absolute/path/output-root" \
  --pages all \
  --execute
```

- **只预览计划：** 使用上面的单来源执行器，把 `--execute` 换成 `--plan-only`。可把 `--source` 换成 PDF，仅预览，不改变 PDF 的正式执行入口。
- **选页：** `--pages` 支持 `all`、单页、逗号列表和范围（如 `1-3,7`）。选页结果不证明整本 PDF 验收通过。DOCX 只支持 `all`，不按 Word 元数据分页，也不做 OCR。
- 使用 `--source` 代替旧 `--pptx` 或 `--pdf`。不得通过别名、动态 loader 或批处理恢复已淘汰的 document-profile runner。

### 多 PDF：启动正式队列

通用文档的逐页队列使用 UTF-8 来源清单，每行一个绝对 PDF 路径，去重后至少两个路径。默认显式选逐页 `hybrid`；只有通过[检测入口](adapters/pdf_route_detection.py)、按[路线检测契约](contracts/pdf-route-detection.yaml)预检获准后才选 `native-only`。队列不支持整本视觉，不得用临时转换循环、后台脚本、单 PDF 分页的 `native-pdf-batch` 或尚未开放的通用批处理替代。

```bash
python3 adapters/pdf_background_task.py start \
  --task-type pdf-collection \
  --source-list "/absolute/path/pdfs.txt" \
  --output-root "/absolute/path/output-root" \
  --route hybrid \
  --pages all
```

**并发按本次确需转换的来源决定。** 每次启动或续跑先去重、核对来源指纹和登记路径，排除残留写入者。旧包只有经独立验收器复验仍严格通过才能跳过。确认至少两份不能跳过时，可先调度这些来源，同时继续只读复验其余候选；尚未判定的来源不入转换队列。只有全部检查结束后才能确定剩零份或一份。下表用于解读当前默认调度，具体上限以生产运行契约为准。

| 剩余 PDF | 托管队列的调度 |
| --- | --- |
| 0 份 | 不调度转换。 |
| 1 份 | 同一个 PDF 默认最多并行处理 4 个本机页任务。 |
| 2 份及以上 | 同时处理最多 4 份不同 PDF，每份 1 条页流水线；其中一份退出后才补位。 |

- 每个来源包只有一个写入者。全机共享 4 个本机页任务名额；LAN 视觉另有 1 个请求名额。逐页先提取并评估原生文字，仅在原有路线要求时使用 OCR 或视觉回退。
- `--local-ocr-jobs` 只覆盖单书混合模式的页上限；可在启动或未活动的原 ID 续跑时指定，设置随任务保留。多书模式忽略此设置。旧直跑入口仍按书串行；页批量大小见[后台任务说明](docs/references/pdf-background-task.zh.md#启动多-pdf-队列)。
- **验证并发上限时**，用至少 5 份待处理 PDF。查工作起止记录，确认 4 份不同 PDF 的转换确实重叠，第 5 份等空位才获准调度。配置上限、等待记录和同一 PDF 的多个页面都不能作为实际重叠证据。

## 管理长任务

预计超过 30 秒的转换，默认用 `adapters/pdf_background_task.py start` 在后台运行。电子书 PDF 用 `pdf-collection --route mineru`，通用单 PDF 默认用 `hybrid-pdf`，DOCX 用 `workflow-a`。管理器不得静默改线。发送一次启动摘要后结束交互。参数与示例见[后台任务说明](docs/references/pdf-background-task.zh.md#启动单来源长任务)。

优先使用启动结果返回的命令。手工执行时，把下列命令中的 `RUN_ID` 换成实际任务 ID。

| 情况 | 操作 |
| --- | --- |
| 用户查询 | `python3 adapters/pdf_background_task.py status "RUN_ID"`；返回一次当前快照。 |
| 用户要求停止 | 立即运行 `python3 adapters/pdf_background_task.py cancel "RUN_ID"`；检查残留进程，返回一次取消摘要。 |
| 单来源中断后恢复 | 按[恢复规则](docs/references/pdf-background-task.zh.md#查询取消与恢复)核对状态和原包；`workflow-a` 不支持原地 `resume`。 |

`cancel` 核对 PID、进程组和 worker 身份，三者一致才终止整组。无法核验时不发送信号；只报告已观测到的组成员或“残留未知”。

未获监控请求时，不轮询 `write_stdin`、`ps` 或进度文件。详细进度留在任务目录的 `progress-current.json`、`progress.jsonl` 和 `run.log`。仅在启动、真实异常、用户查询、完成或取消时报告，不复述历史。

PDF 队列状态先看当前批次的 `batch_summary`（文件计数）、`strict_accepted_count`（严格验收来源数）和 `halt_reason`（停队原因）。续跑刚启动且还没有本次快照时，不沿用上次计数或停队原因。

逐页队列的实际并发看托管快照的 `concurrency`：报告模式、书和页的上限、实际活动数，并列出活动和等待的来源。`batch_summary.running` 可能包含仅已调度的来源；已调度或等待资源都不算实际转换。`startup_revalidation` 报告本轮复验进度，`source_activity` 按书列出当前页阶段、等待及最近落盘的页；两类进度都不能代替验收。兼容字段 `active_source` 只取一个活动来源；缺少新增字段的旧快照仍按旧版规则解读。

需要诊断耗时或估计剩余扫描时间时，显式执行 `status RUN_ID --timing`；可加 `--source "/absolute/path/book.pdf" --page 24` 查单页，或对单书加 `--history` 按尝试查看续跑。查询只读已登记计时记录；旧 worker 缺少的阶段保持未知。只有当前扫描窗口工作量已确定、近期进度可比时才报条件 ETA。工时和吞吐不构成验收证据，也不能用于放宽资源预算。

完整规则见[长任务交互契约](contracts/long-task-interaction.yaml)，计时字段见[后台任务说明](docs/references/pdf-background-task.zh.md#按需查询计时)。

## 续跑与集合交付

全新标准 MinerU 队列首次写入批次清单时自动创建 `_current` 目录登记。已有集合继续使用原登记。

1. **查入口。** 同一集合只用一个 `<output_root>/conversions/_current/`。先读其中的 `CURRENT_PATHS.md` 和目录登记表，再读总账 `<output_root>/conversions/_consolidated/source-consolidation.json`。工程包仍留在各路线目录。
2. **确认整个集合停写。** 对已登记的托管路线逐个查 `status`，并核对集合锁。发现活动写入者、锁仍被持有或归属无法核验时，先停止后续操作。若需整理，只更新 `_current` 指针和登记表；不移动包或批次根，不刷新总账。
3. **刷新总账。** 已严格验收通过的来源无需再转换；按下方规则选择是否能续接。

**同路线原地续跑：** 用原 ID，保留路线、清单和包。缺少原批次登记 manifest 时停止续跑，先找回登记证据。`completed` 或 `needs-review` 的队列也可原地重验。

**跨路线续接：** 以[生产运行契约](contracts/workflow-a-production-runtime-context.yaml)和总账的未通过来源为准。原 ID 的 `resume` 只核对原批次；如果会重跑已在其他路线通过的来源，就不能用它续接。只在有已核实的正式入口、且能把实际待处理范围限定为总账未通过来源时才继续；否则保留原清单与证据，报告阻断。

刷新总账：独立重验登记包，去重后原子更新总账，不生成读者层成品。

```bash
python3 adapters/consolidate_pdf_collection_sources.py \
  --output-root "/absolute/path/output-root"
```

**正式导出：** 队列停止且 **100% 来源严格验收通过**，才可发布。单路线完成、旧 `results.json`、过期 `running`、smoke、`needs-review`、`failed` 或空 `index.md` 都不能代替总账结论。导出命令持集合锁复验原来源清单及全部登记包；全部通过才一次性发布到新的 `<output_root>/Markdown成品/`。`--source-root` 指向原始 PDF 的共同目录，用于保留来源相对路径。

```bash
python3 adapters/export_pdf_markdown_collection.py \
  --output-root "/absolute/path/output-root" \
  --source-root "/absolute/path/original-sources"
```

### 批次路径与任务身份

新队列用 `conversions/mineru/`、`conversions/hybrid/` 或预检批准的 `conversions/native-only/`。已有 `vision-only/` 可作为登记证据，不能作为新队列路线。新包直接放在 `conversions/<route>/<package>/`；来源相对路径只记录在元数据中。

续跑按原登记路径，不另建带时间戳的批次根；历史兼容别名仅供证据解析。`--run-root` 只接收准确的既有官方批次根。队列按批次根生成 ID，不接受手工 `--run-id`。目录结构见[集合目录约束](docs/references/lan-pdf-markdown-batch.zh.md#集合续接的固定目录约束)；续跑条件以本节和生产运行契约为准。

| 启动返回 | 如何处理 |
| --- | --- |
| `already-running` | 同一批次根已有活动队列，沿用该队列。 |
| `collection-busy` | 另一条路线持有同集合锁。报告已知锁归属，等待释放。 |
| `already-registered` | 队列已登记但未活动。查看 `existing_status`，完成上述复验后，使用返回的 `resume_command`。 |

对于任何返回 `managed: false` 的队列，不得编造 ID 或取消命令。已有原 ID 且符合原地续跑条件时，复验后也可直接运行 `python3 adapters/pdf_background_task.py resume "RUN_ID"`。`resume_command` 来自 `start` 的登记反馈，刷新总账不返回此命令。

### 磁盘暂停

- **默认预检：** `--min-free-bytes` 默认 `2147483648`（2 GiB），只在开下一本前检查。低于阈值先暂停；释放空间后用原 ID 续跑。
- **显式调低：** 仅当用户要求调低已登记混合队列的阈值时，才在原 ID 的 `resume` 命令上加 `--disk-floor-bytes`，最低 `500000000` 字节。该设置替代开书阈值，并检查书内关键写入点，必要时提前暂停，保留已提交页和缓存。暂停不计失败或通过；该设置不限制其他进程占用磁盘。

## 验收与交付

- **执行前：** 报告来源路径、类型、SHA-256 及适用的页数和选页。DOCX 按整份文档处理，Word 元数据页数仅供参考。纯计划不读来源正文，也不计算 SHA-256；缺失信息如实标注。
- **执行后：** 报告状态、已生成的包或成品绝对路径、实际处理量，以及独立验收结果和报告路径（如有）。交代读者 Markdown 的路径和引用资产如何使用。纯文本可以没有 `assets/`。

| 路线 | 处理量和验收证据 |
| --- | --- |
| MinerU 整本 PDF | 逐书报告处理页数、包和独立验收报告。复核来源及 SHA-256、原始 ZIP、整本页覆盖和读者稿及引用资产，保留原始 ZIP 和报告。 |
| PDF 逐页路线 | 报告实际处理页数及该路线的独立验收报告，如混合 PDF 的 `reports/validation-result.json`。多 PDF 另核对来源级总账。 |
| DOCX 原生 | 报告转换文档数及 `reports/validation-result.json`。不支持 `--engineering-output`。仅含图像的文档保留原图并记为 `needs-review`。 |
| 其他非 PDF 默认 `reader-only`（如 PPTX） | 保留 `index.md` 和实际引用的资产。报告可取得的处理量；独立验收为 `not-run`，无报告，结果保留为 `needs-review`。 |
| 显式 `--engineering-output` | 适用路线按[工程包布局](contracts/workflow-a-output-layout.yaml)写完整证据，并核对 Workflow A 的 A7 独立验收。 |

| 结果 | 如何使用 |
| --- | --- |
| `passed` | 独立验收通过才可交给后续流程。 |
| `needs-review` | 保留现有结果；从可用的报告、诊断或相关资产定位待复核事项。 |
| `failed` | 不能声明转换完成。 |

执行器自报不能替代独立验收。单来源 runner 的 `--execute` 退出码：`0` 为通过，`1` 为需复核或未通过；`2` 按[注册表](workflow-registry.yaml)是输入或参数错误，实际也可能来自启动或执行异常。请查看 stderr 或返回的 `error` 确认原因。验收明细见[验收清单](workflows/document-to-markdown-assets/ACCEPTANCE.zh.md)。

电子书读者稿缺少章、节或段落且对应文字可能在图片里时，按[图片文字恢复 Skill](skills/restore-ebook-image-text/SKILL.md)盘点并复核受影响的范围。恢复后核对文字、层级和图片引用，再从读者目录隔离已确认无引用的图片。记录并保留无法裁决的原图。

## 逐页修复

读者层 Markdown 固定按下表推进。用上阶段通过的报告作为 `--prior-gate`；只有实际查看了对应页面，才可记录人工可读性通过。失败或 `needs-review` 不解锁后续阶段，不能用全量运行跳过阶段门。

| 阶段 | 检查通过后 |
| --- | --- |
| 第 1 页 | 本页通过结构守卫、写回检查和人工复核，取得 `validate` 报告后，才处理第 2–5 页。 |
| 第 2–5 页 | 四页均通过相应检查，取得 `validate-small-batch` 报告后，才处理第 6 页至末页。 |
| 第 6 页至末页 | 逐页守卫和写回检查；完整生产包仍按 Workflow A 的 A7 独立验收。 |

- 一次只加载当前页的工作单元及规则允许使用的同页图像。其他页正文、OCR 候选、bbox 和 Vision JSON 不进入修复输入。
- 原始 OCR JSON、bbox、置信度、逐页 Vision JSON、页面图和原始 `manifest.yaml` 只读保留，不覆盖、重排或伪造。
- `document-temp.md` 只预览已通过的页面单元，不覆盖或替代最终 `index.md`，也不作为新证据。
- 视觉证据无法确认时保留 `Unknown` / `needs-review`，不补写未经确认的箭头、层级、流程、矩阵或颜色关系。

命令和报告要求见[页面修复 Skill 的阶段门](skills/page-markdown-unit/SKILL.md#阶段门)；工作单元格式、拆分、合并和预览见[页面单元契约](contracts/page-markdown-unit.yaml)和[工作流](workflows/document-to-markdown-assets/workflow.yaml)。

## 维护与验证

先看 [README 的当前阶段](README.md#当前阶段与-m5-状态)和[文件权威边界](README.md#文件的权威边界)。这里记录长期维护办法；当前批次仍按 README 的治理边界推进。修改机器契约时按[契约目录的配对规则](contracts/CONTRACTS.md#配对规则)同步人工说明。

变更时同步维护机器契约、人工说明和可追溯证据。一次运行的产物不能成为规格；历史运行也不能自动继承新结论。只有对应验收器通过的真实运行才能支撑生产结论。保留 `Unknown`、`needs-review`、候选和失败证据。

| 目录 | 放什么 |
| --- | --- |
| 根目录 | `README.md`、目标与架构说明、注册表等长期入口。 |
| `workflows/`、`skills/`、`contracts/`、`adapters/`、`tests/` | 放可执行工作流、Skill、YAML 契约、适配器和测试。不要把这些运行资产移动到 docs。 |
| `docs/references/` | 放长期人类可读的技术参考、验收方法和故障说明。 |
| `references/profiles/`、`references/prompts/` | 保留运行时 profile/config 与执行器直接读取的提示词；它们不是普通文档，不迁移到 docs。 |
| `docs/prompts/`、`.prompt/`、`tests/prompts/` | 分别放[长期手工提示词](docs/prompts/README.md)、临时任务交接和测试提示词。手工提示词不接入生产；有追溯价值的已完成或被替代提示词归档至 `archive/prompt-history/`。 |
| `runs/`、`tests/runs/` | 仓库内的正式包用 `runs/<source-name>/`，不加 `real/`。`tests/runs/` 只存测试记录，不得作为正式 `output_root`。两者默认不入 Git。 |
| `.audit/`、`archive/` | 本机带日期的审计、评分与复盘只进 `.audit/`，默认不提交；`archive/` 是只读历史，不参与当前路由。 |

PDF 路线检测证据存 `runs/pdf-route-detection/<timestamp>-<digest>/`，不要加 `real-runs-route-detection` 前缀；来源目录仅保留中文总览和分流清单，完整 JSON/NDJSON 留在检测目录。`.omx/`、`.shopme/`、缓存和构建产物不交付。

移动目录只改容器路径，保留运行 ID、包内相对路径、manifest、报告与来源指纹；同步修复链接、命令示例、审计记录及 `.gitignore`。临时提示词只有稳定后才迁入正式目录，并补登记与校验。

从项目根运行规格包校验及相关测试：

```bash
python3 tests/validate_workflow_package.py
python3 -m pytest -q tests/test_repository_layout.py tests/test_real_output_root_validator.py tests/test_production_runtime_context.py
```

真实包验证用 `python3 tests/validate_real_output_root.py "runs/实际包名"`，替换为实际包路径。相关回归测试依赖[本地测试样本](tests/TEST_RUN_OUTPUTS.zh.md)，确认样本存在再运行。单页修复只运行页面结构守卫、当前页写回检查和该阶段的人工复核。
