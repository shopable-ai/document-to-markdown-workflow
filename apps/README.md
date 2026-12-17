# Applications

本仓库按应用边界组织独立产品。应用代码只在完成运行入口、依赖、测试和 CI 迁移审计后归入对应目录。

- [Ebook Library](ebook-library/README.md)：电子书发现、下载前去重、资源目录和多语言资产管理；当前为应用骨架。
- [Document Conversion Workbench](document-conversion-workbench/README.md)：现有 PDF 与多格式电子书转换工作台的逻辑归属；代码暂时保留在根级 `preview/` 和 `workbench/`，不重复复制。

共享转换能力继续放在仓库根级 `adapters/`、`workflows/`、`skills/`、`contracts/` 和 `tests/`。
