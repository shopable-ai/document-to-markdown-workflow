# 项目说明

本仓库维护文档转 Markdown 的共享工程能力，并逐步形成多应用结构。Ebook Library 是新增的独立产品应用，负责电子书资源生命周期；现有 ebook-md 与 PDF Workflow 继续作为转换能力，不因新应用而改变原有职责。

## 核心入口
- [项目目标与总体结构](../README.md)
- [项目需求](../requirements/说明.md)
- [项目治理](../governance/说明.md)
- [Ebook Library 产品方案](../products/ebook-library/产品目标与总体解决方案R1.md)

## 产品边界
- Ebook Library：发现、下载前去重、授权采集/本地导入、书目元数据、作品与版本管理、文件资产管理、转换调度和多语言派生版本登记。
- ebook-md：多格式文档转 Markdown、规范化、修复和独立验收。
- PDF Workflow：现有 PDF 专用处理链路。
- Translation Pipeline：后续独立建设。
- 知识库、RAG、知识图谱和 Book-to-Skill 不属于 Ebook Library R1 的核心范围。
