# Ebook Library

Ebook Library 是独立应用，负责电子书发现、下载前去重、授权采集/本地导入、书目与文件资源管理、转换任务编排和多语言派生资产登记。

**当前状态：应用骨架，尚未实现业务功能。**

产品与架构入口：
- [产品目标与总体解决方案 R1](../../docs/products/ebook-library/产品目标与总体解决方案R1.md)
- [数据模型与去重规则 R1](../../docs/products/ebook-library/数据模型与去重规则R1.md)
- [仓库结构与多应用边界 R1](../../docs/architecture/仓库结构与多应用边界R1.md)

后续目录约定：
- backend：API、领域服务、任务编排和存储接口。
- frontend：Vue 3 + TypeScript + Vite。
- shared：应用内部共享类型和 Schema。
- migrations：SQLite 数据库迁移。
- tests：应用级单元、集成和端到端测试。

第一阶段先做需求、数据模型和本地导入/网页预检 MVP，不预建复杂微服务。
