# M5 全仓库治理审计记录（阶段 A / 第一轮抽样）

**任务：** DOCUMENT-TO-MARKDOWN-REPOSITORY-GOVERNANCE-M5  
**审计日期：** 2026-12-14  
**审计分支：** feat/ebook-library-foundation-r1  
**审计基线 HEAD：** 599bc01b940da19ff28a60b379c28cf8c49dc017  
**状态：** 阶段 A 已完成；阶段 B 仅完成第一轮结构与关键文件抽样，M5 不得标记完成。

## 1. GitHub 真实状态

| 项目 | 结果 |
|---|---|
| main HEAD | f90cdcf3ab72f2d52dcea1634ddef36cb6b5aaeb |
| 功能分支 HEAD | 599bc01b940da19ff28a60b379c28cf8c49dc017 |
| PR #1 | Open / Draft / Mergeable / 未合并 |
| PR commits / changed files | 9 / 188 |
| Git Tree 条目 | 941 |
| docs/ 文件对象 | 100（99 Markdown、1 SVG） |
| Git 符号链接 | 81 |
| tests/ 条目 | 122 |
| adapters/ 条目 | 74 |
| preview/ 条目 | 25 |
| workbench/ 条目 | 42 |
| contracts/ 条目 | 53 |
| workflows/ 条目 | 11 |
| skills/ 条目 | 243 |
| references/ 条目 | 44 |
| prompts/ 条目 | 9 |
| runs/、tests/runs/ | Tree 中均不存在 |

以上为 Tree 条目计数，不应将目录条目数直接解释为源代码文件数或测试用例数。

## 2. 已读取的关键文件

- README.md、AGENTS.md、docs/README.md
- docs/migration/文档迁移清单R1.md
- docs/architecture/README.md
- docs/architecture/现有应用边界与迁移评估R1.md
- docs/architecture/仓库结构与多应用边界R1.md
- docs/governance/权威与变更治理.md
- docs/governance/项目完整性检查.md
- docs/prompts/README.md、docs/references/README.md
- Ebook Library 产品目标与总体解决方案、数据模型与去重规则
- apps/ebook-library/README.md
- preview/book_export.py
- 两个 ebook-md GitHub Actions 工作流定义

## 3. 确定发现

### D-01：迁移清单 M2 状态错误

原迁移清单把 M2 标为“待执行”，但目标文档已存在，PR 历史和当前 Tree 均显示 M2 文档迁移已经完成。本次修正为“已完成迁移”，不把运行资产迁移混为一谈。

### D-02：完整版提示词缺失且存在代码引用

preview/book_export.py 第 22 行将提示词路径固定为：

`prompts/ebook-md-电子书格式内容修复-完整版.md`

该路径在当前分支 Tree 中不存在。docs/prompts/README.md 也列出该历史缺失文件。仓库中存在 R3.1 统一规范，但它不是上述完整版文件。当前没有足够证据证明缺失文件可安全替代，也没有执行导出运行测试，因此该问题是未解决的运行风险。

### D-03：M4 的真实边界是逻辑归属完成、代码物理迁移未执行

现有边界报告明确记录 preview/ 与 workbench/ 的服务导入、仓库根路径、根级 adapters/runs/prompts/tests、静态资源、测试和 CI 依赖。继续保持原位是正确的风险控制，不应为满足目录目标而移动。

### D-04：功能分支没有可用的 CI 成功证据

本轮按当前 PR HEAD 查询 pull_request 事件的 Actions 运行，结果为空。仓库近期成功运行属于 main 分支，不能用来证明当前功能分支通过 CI。两个既有 ebook-md 工作流也未覆盖所有文档迁移路径变更，且其触发范围偏向转换代码/测试。

## 4. 当前未验证项（不得写成通过）

- 81 个符号链接的 target blob 尚未逐个读取和解析；目前只确认 Tree mode=120000 数量。
- 全仓库 Markdown 链接尚未完成递归解析；HTML/CSS/JS/Python/Shell/YAML/JSON/Contract/注册表/CI 路径扫描尚未完成。
- 未执行 Python 测试、Workflow/Contract/Skill 校验、模块导入、CLI、静态资源访问或真实转换。
- 未确认历史 tests/runs、runs/real、示例图片在历史提交中的完整来源及其各自性质。
- 未恢复完整版提示词原件，未验证缺失提示词对所有导出场景的实际影响。
- 未在功能分支运行任何 M5 新增自动化验证。

## 5. 下一轮执行优先级

1. 完成 symlink 目标与路径引用审计，并逐条分类 A-F。
2. 追溯缺失提示词历史来源和 book_export 调用路径，确定最小安全处理。
3. 完成历史运行产物与示例图片分类。
4. 在可执行 checkout 环境运行工程测试；隔离真实运行数据。
5. 根据扫描结果决定是否新增仓库完整性检查工具与 CI；新增后必须实际运行。
6. 修复文档导航、路径与治理记录。
7. 更新 PR 描述并重新读取 PR、HEAD、Actions 状态。

## 6. 验收声明

本记录只证明上述 GitHub 元数据、Tree 统计和已读取文件的事实。它不证明全仓库链接完整、81 个 symlink 均有效、代码可运行或 M5 达到 95 分。当前没有依据宣布 M5 完成或 PR 可转为 Ready。


## 7. 再次核验发现：main 已前进，PR 分支出现分歧

在本记录写入后再次比较远程分支，发现 main 已从早先读取的 `f90cdcf3ab72f2d52dcea1634ddef36cb6b5aaeb` 前进。GitHub compare 当前返回：

- main base commit：`c069a897920453aa4986aaa84056f117718eb1b7`
- feature HEAD：`7f1bdf2d4a045805a1e1ff192b6ec7b41b170e07`
- 状态：`diverged`
- feature ahead：14 commits
- feature behind：4 commits
- PR 状态：Open / Draft / 未合并；最新读取的 mergeable 为 false。

该分歧必须作为独立阻断项处理。当前容器无法解析 github.com，尝试浅克隆失败（DNS 无法解析），因此无法进行可靠的本地 merge-base 冲突检查、回归测试或安全同步。本轮没有执行 merge main、rebase、force push 或 PR 合并。后续必须先取得可联网的 checkout 环境，检查 4 个 main 新提交与功能分支的交互，再决定采用 merge 或 rebase，并在同步后重跑验证。


## 8. 当前最新状态（复核时间：2026-12-14）

第 1 节是阶段 A 初次读取时的历史快照，不应当作当前 HEAD。按本节复核：

- main HEAD：`c069a897920453aa4986aaa84056f117718eb1b7`。
- 功能分支 HEAD：`6bc642cd6692f763dafe624beb19dd9b7dab1fbc`。
- PR #1：Open / Draft / 未合并；GitHub Compare 为 diverged，功能分支 ahead 16、behind 4；GitHub 返回 mergeable=false。
- 最新 Tree：942 个条目；docs/ 下 101 个文件对象（100 Markdown、1 SVG）；symlink 81 个。
- 其他 Tree 目录计数未变：tests 122、adapters 74、preview 25、workbench 42、contracts 53、workflows 11、skills 243。
- 当前容器无法解析 github.com，不能进行本地 checkout、冲突检查和实际测试。此限制不等于代码测试失败，也不等于测试通过。
- PR 描述中的 HEAD、Tree 统计和分支差异已按本节最新证据修正；PR 继续保持 Draft。

## 9. main 后续四个提交的项目相关性与迁移保全

### 9.1 变化来源

功能分支的 merge-base 之后，main 增加了以下四个提交：

- `d002be2e74e7bf1720468d2ea5efa869bf92040f`
- `4667f8bae477e6a5a7e7d9493755c37f0791cad1`
- `5d10abe2b5b6d6b0008dbe5a95d1312803ce81e3`
- `c069a897920453aa4986aaa84056f117718eb1b7`

提交主题是跨仓库知识资产权威与协作治理 R2。四个提交实际涉及三个路径：

1. `skills/asset-deduplication/SKILL.md`：增加文件/来源资产去重与跨书语义知识去重的职责边界。
2. `研究/知识资产平台/AI知识资产平台总体架构.md`：增加下游知识平台与当前转换工程的业务边界，以及 Ebook Library 仍处于 Draft PR 的状态说明。
3. `研究/知识资产平台/知识资产完整生命周期.md`：增加 Ebook Library、当前转换仓库、VizTell、ai-life-system 的对象 Owner 与交接关系。

### 9.2 与本项目的实际相关性

这三项不是镜像站功能，也不是当前转换引擎的新实现；它们是当前仓库与 Ebook Library、VizTell、ai-life-system 的跨仓库数据和职责治理约束。对 Ebook Library 最关键的约束是：文件级 SHA-256/来源资产去重留在资源与资产层；跨书语义候选、CanonicalKnowledge 身份和关系裁决由 VizTell 管理。不能用文件名、文件哈希或语义相似度替代不同层级的对象身份。

本轮另外读取了 VizTell main 的 `docs/AI原生知识系统/25_跨仓库知识资产权威与协作治理_R2.md`（767 行）。该文件自述为架构设计基线，并明确系统尚未通过真实语义 Benchmark；因此它可作为跨仓库 Owner/合同依据，不可写成这些系统已经全部实现。

### 9.3 迁移冲突与本轮保全

main 上的两个研究 Markdown 在功能分支中已迁移到 `docs/research/knowledge-assets/`，原路径变成 Git 符号链接。main 又修改旧原路径，因此后续同步时存在 modify-vs-symlink 的路径冲突风险。

为避免语义丢失，本轮已将 main 新增的 R2 边界段落分别补入功能分支的权威目标：

- `docs/research/knowledge-assets/AI知识资产平台总体架构.md`
- `docs/research/knowledge-assets/知识资产完整生命周期.md`
- `skills/asset-deduplication/SKILL.md`

旧路径符号链接继续保留；没有合并 main，也没有删除或重建旧路径。后续本地同步时应以 docs 目标为迁移后的权威正文，解决旧路径冲突时保留兼容 symlink，并验证 main 新增内容已由目标文件完整承接。

### 9.4 结论

M5 的项目相关性不止是“整理 Markdown 文件”：必须保护文档迁移前后的权威内容，并保留跨仓库对象 Owner、数据交接和去重边界。当前已发现并保全 main 后续四个提交中的三项语义更新；分支同步、冲突解决和测试仍未执行。

