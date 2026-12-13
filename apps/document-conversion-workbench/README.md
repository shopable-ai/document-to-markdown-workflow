# Document Conversion Workbench

**状态：逻辑应用边界已确定；运行代码仍位于仓库历史目录，尚未迁移。**

本应用统一承载当前文档转换交互工作台，包括 PDF 转 Markdown、EPUB/其他电子书格式转换、单本 PDF 操作、PDF 集合只读观察和结果导出/格式化。

## 当前运行入口

- 统一本地转换服务：`preview/server.py`
- PDF 集合只读观察：`workbench/server.py`
- 单本 PDF 本地服务：`workbench/single_book_server.py`
- 多格式电子书转换：`preview/ebook_converter.py`
- 电子书结果导出/格式化：`preview/book_export.py`、`preview/book_format.py`

## 相关产品文档

- [PDF to Markdown 产品文档](../../docs/products/pdf-to-markdown/README.md)
- [ebook-md 产品文档](../../docs/products/ebook-md/README.md)
- [现有应用边界与迁移评估 R1](../../docs/architecture/现有应用边界与迁移评估R1.md)

## 共享工程依赖

本应用复用仓库根级 `adapters/`、`workflows/`、`skills/`、`contracts/` 和 `tests/`。电子书正文、用户文件、数据库、缓存和转换运行产物不得放入 Git。

## 迁移约束

不要把 `preview/` 或 `workbench/` 目录直接复制到本目录。当前服务存在跨目录 Python 包导入、仓库根路径推导和运行入口耦合。物理迁移前必须完成应用根路径规范、服务接口解耦、CLI 兼容、CI/测试路径更新，并在本机环境通过 PDF、EPUB、导出、格式化、只读观察和恢复测试。
