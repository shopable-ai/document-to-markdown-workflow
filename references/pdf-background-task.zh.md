# PDF 长任务后台静默运行

`adapters/pdf_background_task.py` 是转换脚本外的一层进程与状态管理器。它不改变 PDF
转换逻辑，只负责让长任务脱离当前 Codex 对话，并提供一次性 `start/status/cancel/resume`
命令。后台 worker 的 stdout、stderr 和生命周期进度全部落盘，不会依赖当前对话持续存在。

## 启动电子书 PDF 整本队列

`转换电子书格式` 默认走本机 MinerU。多本 PDF 用 UTF-8 清单，每行一个绝对路径，启动时去重。

```bash
python3 adapters/pdf_background_task.py start \
  --task-type pdf-collection --route mineru \
  --source-list "/absolute/path/pdfs.txt" --pages all
```

单本沿用同一命令，用 `--source "/absolute/path/book.pdf"` 替换 `--source-list` 及其参数。只处理整本。可加 `--output-root "/absolute/path/output-root"` 指定输出根。省略时，规范化的来源选择和页码决定项目内的 `runs/ebook-<digest>/`，同一选择重用同一根，不同来源选择各有输出根。标准批次根为 `<output-root>/conversions/mineru`，一来源一包，每包一个写入者。

本项目依次查找 `--mineru-kit`、`WORKFLOW_MINERU_KIT`、PATH 中的 `mineru-kit`，或工作区中唯一匹配的环境。启动前核验本机版本为 4.3.0，并检查 `pandoc` 和 `pdfinfo`。找不到或有多个工作区候选时可显式给出可执行文件路径。

默认以 `--tier flash --ocr-mode auto` 离线解析。可在启动 MinerU 队列时用 `--mineru-tier basic` 选择 Basic 档位，原 ID 续跑沿用启动设置。已有正式包要重新解析时使用新的输出根。预览页报告疑似缺页时，单本「重转」会以 Basic + Auto 重跑同一 PDF，并保留前次报告。本机模型缺失或解析失败时，查看任务状态和 `run.log`。扫描/OCR 识别质量以单独实测为准。

命令行默认每队列一本。托管队列可在启动时设置 `--mineru-book-jobs <1..4>`，以实际待转换的 PDF 为上限，完成一本后补位。并发队列共用一个独占本机 PDF 租约，避免同机其他队列叠加转换负载。`status` 的 `concurrency.file_limit` 是批次上限，`active_file_count` 来自当前已登记且仍存活的转换进程。`cancel` 作用于整个进程组，原 ID 的 `resume` 沿用启动时设置并复验已完成的书。

独立验收逐书复核登记来源及 SHA-256、原始 ZIP、整本页覆盖、读者 Markdown 和被引用资产。保留每本的原始 ZIP 和报告。等待、缺依赖或转换失败时不自动改走旧路线。

解析工作目录在正常完成或常规错误退出时释放。硬中断后，原 ID 续跑在持有集合锁且确认旧写入者已退出时，核对来源指纹、包路径和上次已登记的尝试，再在开书磁盘预检前回收对应的废弃解析目录。`run.log` 的 `MINERU_STAGE_CLEANUP` 记录实际回收和跳过情况。无法绑定归属、含非普通项目或正式包已存在的暂存留给人工排查，正式包和批次日志供复验或诊断。

## 启动多 PDF 队列

`文档转 Markdown` 中，两份及以上 PDF（含混合输入中的 PDF 子集）使用正式逐页 `pdf-collection` 队列。`--source-list` 指向
UTF-8 清单，每行一个绝对 PDF 路径。其余输入仍走原单来源入口，不自动配对；队列一来源一包，每包只有一个写入者。

```bash
python3 adapters/pdf_background_task.py start \
  --task-type pdf-collection \
  --source-list "/absolute/path/to/pdfs.txt" \
  --output-root "/absolute/path/to/output-root" \
  --route hybrid \
  --pages all
```

显式 `hybrid` 为推荐的逐页混合路线；只有路线预检批准才用 `--route native-only`。队列不支持
整本视觉集合。不要临时写转换循环或后台脚本；`native-pdf-batch` 仅用于单 PDF 分页，旧通用
`workflow_a_batch.py` 仍 blocked，都不是正式多 PDF 入口。

- 新批次使用 `<output-root>/conversions/<route>`。采纳已有官方批次时，另传 `--run-root <existing-exact-route-batch-root>`；不要传工程包路径或批次父目录。
- 队列按准确批次根生成稳定 run ID，不支持手工 `--run-id`。同根已有活动队列时返回 `already-running`；若同集合锁由另一条路线的队列持有，则返回 `collection-busy`。两种情况均不启动新队列；旧队列若非管理器托管，返回 `managed: false` 和锁归属，不为它伪造 `run_id` 或取消命令。
- 已登记任务未活动时，`start` 返回 `already-registered`，附 `existing_status` 和 `resume_command`。用原 ID 续跑，保持原路线、来源清单、批次根和逐书包，并在恢复前核验原登记证据。`completed` 或 `needs-review` 的集合任务也能 `resume` 原地重验，跳过仍严格验收通过的来源。
- `--min-free-bytes` 默认 `2147483648`（2 GiB）。仅在启动下一本之前检查，空间不足返回 `paused`；释放空间后用原 run ID 继续，沿用原阈值。这不保证单本转换期间磁盘不会耗尽。
- 用户明确授权时，已登记的混合队列可用 `resume <run_id> --disk-floor-bytes 500000000`。这个设置替代该任务的开书门槛，并在书内分页、OCR 缓存与读者版写入检查点生效；预计下一次写入会越过底线时提前暂停。已提交证据保留，未完成书不计失败或已通过。以后用原 ID 续跑沿用此设置；默认其他队列仍为 2 GiB 启动预检。不是对其他进程的磁盘配额或实时系统保留量。
- 单路线批次完成不等于整集合通过。跨路线继续和最终导出仍以来源级 strict acceptance 总账为准，见 [批量转换说明](lan-pdf-markdown-batch.zh.md#集合续接的固定目录约束)。

每次启动或续跑先去重、核对全部来源指纹和包登记，并排除上一轮残留写入者。确认至少两本不能跳过时，先调度已确定要转换的书；一个只读复验工作线程继续核对其他候选。每本必须先完成自己的检查，复验仍严格通过才跳过。全部检查结束后，若只余一本，最多同时运行四个本机页任务；余下两本及以上时，最多同时处理四本不同 PDF，每本一条页流水线，一本退出后由下一本补位。没有待转换来源时不调度。
所有托管任务共享全机四个本机页租约；LAN 视觉请求使用独立的单请求槽。先提取并评估原生文字，只在原有路线要求时才使用 OCR 或视觉回退。

混合队列的 `--local-ocr-jobs <1..4>` 可显式覆盖单书模式的本机页上限，多书模式忽略该设置。
`--batch-size 1` 是每次调用的页批量大小。页面单元和路线记录按原页序提交，独立验收规则照旧。
macOS 同卷新写入的工程页图和包内读者页图可使用系统的写时复制；各是一份独立文件，后续编辑互不影响。不支持时按原方式复制。保留原磁盘检查、哈希验收和已有页图。
读者版独立验收重新计算每页图像和文字指标，按原页序核对全部结果。同一次页审计只解码和分析一次锁定页图，两路 OCR 各自重算覆盖掩膜，不能互相填补缺漏。复验只读，不触发 OCR 或覆盖历史证据。

逐页混合处理中，有些带小幅内嵌图片的页面仍走原生文字路线。新处理的这类页面保留同页原图和原生正文，不另做 OCR；续跑核验页图链接和哈希。历史包仍按原报告复验，缺图项保留待复核。

管理器在返回启动成功前即持有集合锁；同一集合的原生和混合路线不会同时启动。已登记批次的
`manifest.json` 缺失时必须先恢复，不能在同一任务 ID 下重建不同批次。恢复中的当前文件与验收计数
只取自本次启动后写入的快照。默认全页；显式页码只表明本次处理范围，不能推导整本已通过。

## 启动单来源长任务

纯原生 PDF 路线显式写为：

```bash
python3 adapters/pdf_background_task.py start \
  --task-type native-pdf \
  --source "/absolute/path/input.pdf" \
  --output-root "/absolute/path/output-root" \
  --pages all
```

页面级混合路线显式写为：

```bash
python3 adapters/pdf_background_task.py start \
  --task-type hybrid-pdf \
  --source "/absolute/path/input.pdf" \
  --output-root "/absolute/path/existing-or-new-run-root" \
  --pages all
```

`hybrid-pdf` 会逐页选择 `native-only`、`native-plus-visual` 或 `visual-only`，不会把整本
PDF 直接交给视觉模型；恢复时复用同一 run root，并重新校验来源和页面路线记录。

只有已批准整本视觉路线时才显式指定：

```bash
python3 adapters/pdf_background_task.py start \
  --task-type visual-pdf \
  --source "/absolute/path/input.pdf" \
  --output-root "/absolute/path/output-root" \
  --pages all
```

`--task-type` 没有隐式默认值；调用方必须传入已经由 Workflow 路由确定的
`native-pdf`、`native-pdf-batch`、`local-ocr-pdf`、`hybrid-pdf`、`visual-pdf` 或 `workflow-a`，后台管理器不会自行改线。`visual-pdf`
会向 graph 明确传入 `--visual-only`；普通 PDF 默认应使用 `hybrid-pdf`。

启动命令只返回一个紧凑 JSON；成功启动时包括 `run_id`、PID、任务类型、转换 `run_root`、后台状态
`task_root`、`run.log` 路径以及可直接复制的查询和取消命令。返回后 Agent 应结束当前交互，
不得为了保持关注继续调用 `write_stdin`、`ps` 或读取进度。

## 查询、取消与恢复

```bash
python3 adapters/pdf_background_task.py status <run_id>
python3 adapters/pdf_background_task.py cancel <run_id>
python3 adapters/pdf_background_task.py resume <run_id>
```

- `status` 读取当前 `progress-current.json` 和对应的当前来源证据，不读取或复述 `progress.jsonl` 历史。
- 以下逐页调度与 OCR 观测字段适用于 `hybrid` 和 `native-only` 队列。它们返回 `batch_summary`（文件级计数）、`strict_accepted_count`（当前批次严格验收来源数）和 `halt_reason`（停队原因）。托管任务写出本次快照后，`concurrency` 包含：
  - `mode`：`single-book-pages`（剩一本）、`multi-book`（剩多本）或 `none`（无待转换来源）。`file_limit`、`pages_per_file_limit`、`local_page_limit` 分别是本次书位上限、每书页流水线和全机本机页租约上限。提早进入多书模式时，`remaining_at_start` 暂为 `null`；检查完成后写入本轮确需转换的来源数（含已开工的来源）。
  - `active_file_count`、`active_local_page_count` 分别统计已实际开始工作的不同来源和本机来源页。`active_sources` 列出这些活动来源的绝对路径，`waiting_sources` 只列出正在等资源且没有已开始工作的来源。仅被调度的来源不计入两者。
  - 状态只读取当前快照所登记的包、当前调用和存活进程组中的记录。兼容字段 `active_source` 取其中一个实际活动来源；没有则为 `null`。终态的活动数为零、两类来源列表为空；续跑前一次的记录不会出现在新快照中。`machine_resource_policy` 在续跑时刷新。
- `startup_revalidation` 列出 `total`（来源总数）、`checked`（已判定）、`reused`（严格复验通过）、`needs_conversion`（不能跳过）、`remaining`（未判定）及当前复验来源和起止时间。复验未结束且未观察到转换活动或资源等待时，`current_phase` 显示 `startup-revalidation`。复验不占页槽，`run.log` 有逐包复验的起止与耗时。
- `source_activity` 列出本轮已调度的各书。`active_work` 和 `waiting_work` 显示能核实的当前阶段、页码、资源和持续秒数，逐书 `progress_checkpoint` 显示本次派发后最新落盘的页或读者 OCR 缓存。转换活动对应 `source-processing`，只有资源等待时是 `waiting-for-resources`，顶层 `progress_checkpoint` 仍是批次落盘检查点。五分钟无新检查点记为 `no-recent-checkpoint`，不等于卡死、失败或通过；`status` 不重放逐页日志。旧托管记录无按书派发时间时，以本次激活时间为下限；旧非托管格式保留单来源观测。
- 旧混合快照显示 `waiting-local-pdf-slot` 时，表示当前书正在等旧路线的独占本机 PDF 槽。以下窗口和单来源观察规则适用于旧路线；等锁不算转换进度。
  单书仍全程持工程包写入锁。首轮每段按工作数分配最多四轮：单工 4 页、双工 8 页、三工 12 页、四工 16 页。页工作全部退出并按序提交后才交还本机槽。首轮若整段均已通过原生文本路线、没有触发渲染探测，且本次持槽未满 4 秒，可直接开始下一段；同一次最多处理 4 段。遇到渲染、OCR、未通过页面或时间预算用完，完成当前段后交还。
  每页仍使用独占任务锁。释放时仅删除该页的锁文件，保留共享的 `.pdf-task-locks` 目录供其他页创建锁；空锁目录不表示有活动任务。
  首轮续跑时，整段每页均通过原有缓存校验，就在书级写锁内按页序提交，不新申请本机槽。只要有一页缺缓存或校验不过，该段仍走正常排队和逐页处理。磁盘守卫继续生效。
  使用新版槽管理器的等待进程按登记顺序获取槽。仍在运行的旧进程继续与新版互斥；下次启动后才参加排队。
  `local_pdf_slot_wait` 另列等待阶段和时长，独立校验已提交的读者证据时不占用 OCR 槽。
  混合转换正常返回后，可在批次 `results.json` 中对应书目的 `child_result.local_pdf_slot_wait_totals` 查看各阶段的等待次数与累计秒数。计时止于拿到槽，不含随后渲染、OCR 或写盘，亦不作为验收依据。
  续跑可能直接进入读者 OCR。读者审计每次检查最多 32 个连续来源页，把纯文字页、已有缓存的页和按路由确定不需要新 OCR 的有图页放在槽外，只读逐页核验。其余候选按页序分组，每次取槽最多 16 个候选，同时最多处理 4 页；读者审计报告仍按来源页序。新完成页仍单独落盘；即使书级检查点还未更新，本次调度后提交并匹配原来源的第二路 OCR 缓存也会显示为最新页。
  首次提交读者验收时，若仅剩最多 16 个未证实的无图原生页，可在一个本机槽窗口内为全部候选检查原 PDF 的对象、批注和文字，再核对 220 DPI 渲染是否全白。只有全部独立重放通过时才追加空白页证明；原审计、读者验收回执、页单元和路由保留。任何一页不能证实则保持待复核。已提交的历史读者回执在续跑时仍只读复验。
- 托管单来源混合 PDF 使用[单来源混合 PDF 进度](#单来源混合-pdf-进度)。原生和视觉 graph 路线可同步底层逐页 current 快照；`workflow-a` 当前执行器没有独立逐页
  current 文件，因此运行中只报告外层生命周期，终止时再从已经写入 `run.log` 的最终 runner
  JSON 提取实际处理页数，不伪造实时逐页进度。
- `cancel` 先校验 PID、进程组和本次 worker identity，再终止整个进程组；不会向旧 PID
  或身份不匹配的进程发送信号。
- 多 PDF 的外层进程异常退出时，如无法确认组身份，`cancel` 只报告观察到的组成员或残留未知，
  不会把不确定性标成“无残留”。原集合锁仍被持有时不能续跑。
- 支持 `resume` 的单来源任务只允许从 `paused`、`cancelled`、`failed` 或 `budget-exhausted` 恢复，并复用原
  `run_root`。`workflow-a` 同步入口目前没有可验证的原地恢复参数，因此该任务类型不声称支持
  `resume`；原生、混合与视觉 graph 路线支持。`pdf-collection` 还允许 `completed` 或 `needs-review` 后原地重验。

对未活动的混合队列，可用 `resume <run_id> --local-ocr-jobs <1..4>` 覆盖单书模式的本机页上限；设置会保留到后续续跑，多书模式忽略。
`status` 的 `local_ocr_jobs` 是兼容字段，实际调度上限以 `concurrency.pages_per_file_limit` 为准。取消或磁盘暂停后，续跑会重核已提交页面和可复用的单页识别证据。

如果第二轮扫描 OCR 缺少语言模型，可在未活动的混合队列上用
`resume <run_id> --scan-tessdata-dir <目录>` 指定已验证的语言数据目录。目录中必须同时有非空的
`chi_sim.traineddata` 和 `eng.traineddata`。这个设置随原任务保存，仅为该任务进程树设置
`TESSDATA_PREFIX`，`status` 会显示配置路径。已封存的失败记录不会因此被覆盖，也不会自动成为已验收。

继续未完成集合前，先查看 `conversions/_current/CURRENT_PATHS.md`。确认旧队列已停止后，运行：

```bash
python3 adapters/consolidate_pdf_collection_sources.py --output-root <root>
```

命令持有集合锁，从目录登记表找到每本书的原包，重放独立验收，再更新
`conversions/_consolidated/source-consolidation.json`。仍待复核或失败的候选会保留在总账中。

如果唯一未通过项是原生页缺少来源图，可在 macOS 上用相同命令加
`--publish-retained-render <原PDF> <准确登记的包路径> <隔离候选包>`。
必须先等旧写入者退出。登记时持有集合锁和包锁，逐页核对原路由、正文、原始识别证据及原 PDF
重渲染的图片字节。独立验收先检查隔离候选，再检查换入原登记路径后的包；后一次失败就原子换回旧包。
成功时返回 `preserved_original_package`，指向保留完整旧证据的目录。此入口只补来源图，不用于手工修订正文。
补图范围必须与旧审计中未受保护的原生页完全一致。`source_render_recovery_retained` 记录此次补图，
不代表原页含嵌入图像或文字稀疏。可对不同登记包重复传入此选项，逐包独立检查和登记后统一刷新总账。

若旧审计中所有未受保护页都是原生页，且锁定的原生文本证明是行首标点或编号被 Markdown 当成了列表，
可在 macOS 上用 `--publish-native-literal <原PDF> <准确登记的包路径> <隔离候选包>` 登记机械修复。
候选包的路由引用须能相对候选根解析，移到暂存目录后也须通过复验。只允许将匹配原生证据的标点转义，
以及该页确定性格式化产生的软折行变化。原方案、路由、原始识别证据和其他页保留。
此命令同样要求旧写入者退出，持有集合锁和包锁，在原子换入前后重放独立验收，失败则换回。
有多本符合条件时，可对不同登记包重复传入此选项，在一次集合锁内逐包验收、登记，再刷新总账。

已在同机样本验证后，可以在已有队列自然退出、来源级复验完成且磁盘余量足够时，用原 ID
续跑并选用本地 Apple Vision 快速 PNG：

```bash
WORKFLOW_APPLE_VISION_FAST_PNG=1 python3 adapters/pdf_background_task.py resume <run_id>
```

这个环境开关只作用于本次新启动的 worker 及其子进程；之后再续跑需显式提供。它只改变新
Apple Vision 页面图的无损 PNG 编码，不改 Poppler RGB 像素、DPI、OCR 或验收。已存在的
图和其他锁定证据不重编码。每个 worker 根据页图头核对原始 RGB 帧长度，最多缓冲 96 MiB；超出缓冲或时间预算时使用旧渲染路径。

## 单来源混合 PDF 进度

正式 `hybrid-pdf` 的 `status` 在 `hybrid_progress` 返回当前尝试的观察。后台工作进程把最新观察原子更新在任务状态目录的 `hybrid-progress.json`。`run_id`、`source`、`source_sha256`、`run_root` 和 `attempt` 绑定记录。`attempt` 取正式启动或续跑时间，续跑沿用同一任务与包。网页同时核对预检时的指纹和整本页数。

| 字段 | 含义 |
| --- | --- |
| `phase` | 正在读取和准备、等待本机槽、处理页面、组装、核对读者层或独立验收。无可核对事件时为 `null`。 |
| `active_pages` | 当前实际进入页管线的页码。并行时列出全部活动页。等待、观察陈旧及终止时为空。 |
| `completed_pages`、`failed_pages` | 页单元和路线记录写入后，按通过或非通过对页去重计数。需在本次重验后才计入复用页。启动或暂无计量时为 `null`。 |
| `total_pages` | 本次选页范围页数。单本网页仅启动整本。 |
| `updated_at`、`freshness` | 最后一次工作事件及由它计算的新鲜度。分别为等待首个检查点、近期、陈旧及任务停止。五分钟无新事件时标为陈旧；后台生命周期另行核验。 |

100% 表示页处理已达选页范围。组装及独立验收仍可继续。网页在正式终态校验工程报告、读者层字节及语义结论，然后决定是否开放 Markdown。历史完结任务可继续读取原包的正式终态和报告。

## 按需查询计时

普通 `status` 不重放逐页日志。排查 `pdf-collection` 耗时时，可显式查询（先把 `RUN_ID` 设为实际任务 ID）：

```bash
python3 adapters/pdf_background_task.py status "$RUN_ID" --timing
python3 adapters/pdf_background_task.py status "$RUN_ID" --timing --source "/absolute/path/book.pdf" --page 24
python3 adapters/pdf_background_task.py status "$RUN_ID" --timing --source "/absolute/path/book.pdf" --history
```

查询按冻结清单和批次 manifest 绑定来源与包；从包内 `reports/local-page-activity.jsonl` 和批次 `.collection-attempts/timing.jsonl` 汇总。单本或单页查询不读其他包。默认只看本次启动或续跑；单书 `--history` 按尝试列出，不把旧页当作本次新提交。查询不读 PDF 正文，也不写回任务、验收或总账。

| 字段 | 如何解读 |
| --- | --- |
| `supervisor_phases` | 来源判定需转换后的排队、派发到退出的整书墙钟、启动复验及批次验收检查。未结束的书不假报完整墙钟。 |
| `phases`、`slow_work` | 分阶段样本数、中位、P95、最长和慢页；区分原生提取、OCR 渲染、Apple Vision、主 OCR、读者扫描 OCR、LAN、组装、读者审计／投影和独立验收。主 OCR 包含其内部渲染和识别；读者审计包含其扫描 OCR。嵌套阶段的耗时不可相加当作总耗时。 |
| `resource_wait_by_phase`、`local_slot_seconds`、`local_slot_wall_seconds` | 已完成区间的本机和 LAN 等槽按阶段分列。本机占槽秒数可累加；占槽墙钟合并重叠。未配对的起止不按零秒计；当前在等或运行多久看普通状态的 `source_activity`。 |
| `books`、`throughput` | 区分续跑、重试、缓存命中、复用工程页、当次新提交页和扫描缓存。页速按不同来源页去重，扫描缓存另计；书速只计本轮新严格通过的书。总览速率使用本轮激活墙钟（含启动与排队），单书另有首末新提交间的页速。 |
| `eta` | 只估当前已分类的读者扫描窗口。该窗口至少有 25 个近期成功提交，最近三组每 8 个提交的节奏相近时，用最快与最慢的组速推算同窗口剩余缓存提交的秒数。假设负载和槽可用性相近；不含未分类页、投影和验收。证据不足时标 `withheld`；不估整批结束时间。 |

旧 worker 未记录的阶段保持未知；只观察到配对工序的页数不能替代新提交数。旧严格书数仅在结果、登记与进度同代时补计。单日志上限 32 MiB，每次最多读取 96 MiB；输出列出未读、缺失、坏行和未绑定来源。计时追加允许因中断留下断尾，业务检查点才是进度证据。

限幅、渲染与 OCR 重叠都仍是候选，见 [PDF 转换吞吐与验收方法](pdf-conversion-throughput.zh.md)。

## 状态与文件

默认后台状态目录为 `~/.codex/background-tasks/<run_id>/`：

```text
<task-root>/
├── progress-current.json
├── progress.jsonl
├── run.log
└── .state.lock
```

- `progress-current.json`：唯一的最新任务快照，包含 `run_id`、来源、输出目录、PID、进程组、
  状态和时间，以及单来源成功/失败页数或队列的文件级摘要。
- `progress.jsonl`：只追加 queued/running/terminal 等生命周期事件，不记录逐页对话消息。
- `run.log`：转换命令的 stdout/stderr；不得原样转发到当前对话。

集合的所有来源均已尝试，且本次最终快照只含通过和待复核项时，队列终态为 `needs-review`；未通过项仍留在原包和 `results.json`，严格通过计数不增加。

状态只允许 `queued`、`running`、`paused`、`cancelled`、`failed`、`needs-review`、`completed` 和
`budget-exhausted`。`already-running`、`collection-busy` 和 `already-registered` 是启动响应，不是新生命周期状态。状态文件或 PID 单独存在都不能证明任务仍在运行。

## Codex 对话规则

超过 30 秒的任务默认静默。当前对话只允许出现：一次启动摘要、真正需要处理的异常、用户
主动查询时的一次最新快照，以及一次完成或取消摘要。禁止逐页更新、周期性“仍在运行”、
重复粘贴相同路径和自动恢复轮询。完整机器契约见
`contracts/long-task-interaction.yaml`。
