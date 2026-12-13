# 原生段落去图试验

[视觉资产契约](../../contracts/visual-asset-pruning.yaml)中的包外试验适用于已正式交付的单路 hybrid PDF 集合。每个试验目录只包含一本完整读者副本和 `trial-audit.json`。历史审计、原始转换和正式交付保持原样。

`inventory` 核对原清单、严格验收总账和正式导出清单，并用旧报告和路由信号标出可进一步核验的页。候选数不是可省图数。实际去图门须在原 PDF 可读时运行。

    python3 adapters/pdf_hybrid_prose_trial.py --collection "/absolute/collection-output" inventory

`build` 复验历史规则及正式读者副本，再审计显式选页，或用 `--pages candidates`（默认）审计该书全部初筛候选。显式选页也可复验旧 OCR 有剩余墨迹的普通文字页，但仍要求无已确认的视觉结构或规则线，并以原生文字坐标核查锁定的图像。目标须为新路径，父目录须已存在。

    python3 adapters/pdf_hybrid_prose_trial.py --collection "/absolute/collection-output" build \
      --source "/absolute/original-source.pdf" --pages 10,11,22 \
      --destination "/absolute/new-trial-book"

在另一进程用同一命令的 `verify` 子命令去掉 `--pages`，重新核对完整试验报告、Markdown 投影及每项保留图片的 SHA-256。通过后打开 `reader/index.md`，保留相邻的 `assets/`。`byte_verification=passed` 说明实际文件与重新判定的投影相同；`semantic_status=needs-review` 仍表示书内有未解决页。`audited_needs_review` 仅包括本次规则实际遇到证据不足的页。未进入试验的页沿用历史判定。

标点、字序和段落边界相等只是文字门。还须确认 PDF 只有白色路径和单列可见普通文字；禁用白路径后的对照渲染只在内存进行，锁定的原 PNG 须没有额外墨迹或规则线。字体及大小仅支持试验观察到的正文形式。扫描、封面、有图或复杂布局、其他字体及任何硬门不通过的页继续保留。正式集合导出不接收试验规则。

在 `inventory` 或 `build` 后传 `--version 2` 可使用增量规则；默认仍是 v1。v2 的 `additional_candidate_pages` 是旧 OCR 曾报残余墨迹、其余初筛条件均符合的候选；要只核验增量，请把这份列表显式传给 `--pages`。`--pages candidates` 则处理该书按 v2 初筛得到的所有候选。候选仍须逐字证明完整 Markdown、独立的原生文本与几何、原图和引用。旧 OCR 只提示重验，不参与省图授权。

v2 会分别报告视觉结构等范围外信号、正文或读序冲突、独立证据缺失、共享或附着的图引用。对白底路径能够独立核验、但在完整原生正文后又有视觉补充的页，报告两个结论，保留原图和完整正文。新版 `verify` 读取报告版本重放；它对照正式副本，要求只删除获准的整行和无其他引用的资产，并逐一核验保留资产的哈希。`audited_out_of_scope` 是有显式选入、但被范围条件保护的对照页；`not_audited` 是未选入的页。请把新版候选写入全新目录，与旧试验分开。

现有正式导出只复制工程包已验收的历史投影。`--delivery-root` 只能换落点，且正式导出会先刷新总账，不能作为 v2 的只读预检或发布入口。
