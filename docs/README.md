# 文档中心

本目录是人类可读的项目文档主入口。工程运行所需的 Skill、Workflow、Contract、测试说明和应用内 README 仍保留在所属工程目录；本目录通过索引引用它们，不复制第二份权威文档。

## 分区
- project：项目总览
- products：产品目标、PRD、方案和交互设计
- requirements：需求正文、需求树、场景与验收
- architecture：总体架构、数据模型和接口边界
- governance：权威、变更、证据和阶段门
- engineering：实施计划、任务分解和测试策略
- references：技术参考
- research：市场、商业和技术研究
- prompts：长期可复用提示词
- migration：迁移映射、审计与验证
- archive：只读历史文档

## 当前项目入口
- [项目说明](project/项目说明.md)
- [项目需求](requirements/说明.md)
- [项目治理](governance/说明.md)

## 当前产品入口
- [Ebook Library R1 产品目标与总体方案](products/ebook-library/产品目标与总体解决方案R1.md)
- [Ebook Library R1 数据模型与去重规则](products/ebook-library/数据模型与去重规则R1.md)
- [Ebook Library 应用工程入口](../apps/ebook-library/README.md)
- [Document Conversion Workbench 应用边界入口](../apps/document-conversion-workbench/README.md)
- [仓库结构与多应用边界](architecture/仓库结构与多应用边界R1.md)
- [现有应用边界与迁移评估](architecture/现有应用边界与迁移评估R1.md)

## 迁移与审计
- [文档迁移清单 R1](migration/文档迁移清单R1.md)
- [M5 全仓库治理审计记录（阶段 A）](migration/M5全仓库治理审计记录-阶段A.md)

## 权威规则
1. 每项业务语义只保留一份权威正文。
2. docs 管理人类文档；工程目录保留可执行资产。
3. 应用 README 说明开发、运行和测试，不复制完整产品需求。
4. 已迁移文档以 docs 路径为权威；旧路径仅作为临时兼容符号链接。
5. 候选决定不得写成已实现事实。
6. 迁移阶段状态必须由文件、Git Tree、测试或 CI 证据支持；历史快照不能替代当前检查。
