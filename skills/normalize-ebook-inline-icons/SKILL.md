---
name: normalize-ebook-inline-icons
description: 扫描并归一化电子书 Markdown 读者副本中被过度引用的项目符号微图与高频行首小图标。高置信项目符号微图转为标准无序列表并可逆隔离无引用图标；高频提示徽章与低频微图保留待人工对图复核，绝不误删行内公式或正文插图。
---

# 归一化电子书行首小图标

适用于两类场景：

1. **已导出的电子书读者副本**（历史转换或第三方工具生成）：正文存在大量类似 `![Images](assets/sq.jpg) ...` 或 `![Bullet](assets/check.png) ...` 的项目符号微图，导致排版破碎。
2. **转换器报告中的 `review_candidates`（Tier B 待复核图标）**：例如 `tip.png`、`warning.png`、`remember.png`、`tick.jpg` 等转换阶段未自动处理、需先看原图再裁决的高频或低频小图标。

> **与转换器的分工边界**：新转换的 EPUB / MOBI / HTML / FB2 / ODT / RTF / PPTX 在转换阶段已由共享核心模块 `adapters/ebook_inline_icon_normalizer.py` 自动完成 **Tier A（高置信项目符号微图）** 的无序列表归一化与冗余资产清理；本 Skill 负责已有读者副本的后置修复，以及对脚本无法独立裁决的 **Tier B 候选图标** 执行“对图复核 → 显式批准 → 哈希锁定写回 → 可逆隔离”。

## 分级判定与防误杀硬边界

所有判定复用唯一事实源 `adapters/ebook_inline_icon_normalizer.py`（契约见 [ebook-inline-icon-normalization.yaml](../../contracts/ebook-inline-icon-normalization.yaml)）：

| 层级 | 判定条件 | 默认行为 | 典型案例 |
| --- | --- | --- | --- |
| **Tier A (`auto-bullet-list`)** | 同时通过全部 5 项硬门：① 像素微图（长宽 `<= 28 px`、面积 `<= 784 px²`、长宽比 `<= 2.5`）；② 高频复用（`>= 5` 次，或 `>= 3` 次且全部连续成组）；③ 严格行首（行首占比 `>= 98%`，零句中、零独占、零表格、零标题）；④ 成组列表特征（`>= 50%` 位于连续 2 条及以上平行组）；⑤ 语义负向排除通过（文件名与 `alt` 不含公式/图表/封面/提示警示词） | 自动转为 Markdown 无序列表 `- ...`，紧缩同组列表项间空行；仅在确认全书 0 残留引用后移除/隔离图标文件 | `assets/sq.jpg`（8×8，946 次）、`assets/check.png`（15×11，72 次） |
| **Tier B (`review-candidate`)** | 中等尺寸高频图标（`<= 128 px` 且 `>= 3` 次，含提示/警示徽章）、低频微图（`<= 28 px` 且 `< 5` 次行首）或高频独占装饰图（`>= 5` 次） | **默认原样保留，绝不自动删除**；输出复核候选清单，必须先看原图再决定是否显式批准 | `remember.png`（60×78，87 次）、`tip.png`（60×78，42 次）、`tick.jpg`（20×18，1 次） |
| **Tier C (`preserve`)** | 行内嵌入公式/符号、普通插图、表格图、封面等 | 零干预，完整保留 | `Equation7-9.jpg`（11×32，句中 1 次）、`Image-1.jpg`（25×20，句中 1 次） |

## 标准执行步骤

### 1. 只读扫描（默认预览，不修改文件）

```bash
python3 adapters/ebook_inline_icon_normalizer.py scan "/绝对路径/书目录/index.md" \
  --report "/绝对路径/scan.json"
```

核对输出中的：

- `auto_bullet_candidates`：已满足全部 5 项硬门的高置信项目符号微图；
- `review_candidates`：需要人工或 AI 查看原图（`read_file` 查看对应图片像素）后再裁决的中置信图标；
- 确认所有句中公式图、普通插图均处于保留状态。

### 2. 预览写回差异（仍不落盘）

仅处理 Tier A 候选：

```bash
python3 adapters/ebook_inline_icon_normalizer.py apply "/绝对路径/书目录/index.md" \
  --report "/绝对路径/scan.json"
```

如需同时处理**已查看原图并经用户确认**的 Tier B 图标，显式传 `--approve-asset`：

- 转为无序列表：`--approve-asset "assets/tick.jpg:bullet"`
- 转为语义提示引用块：`--approve-asset "assets/tip.png:callout:Tip"`
- 仅移除冗余图标前缀、保留原段落：`--approve-asset "assets/badge.png:strip"`

未实际查看原图或语义不清时，严禁传入 `--approve-asset`。

### 3. 哈希锁定写回与可逆隔离

确认预览计数和范围无误后，传入 `--write`（如需同步将零引用图标移入备份目录，追加 `--quarantine-assets`；建议用 `--backup-dir` 指定书目录外的备份路径，避免向书目录引入额外文件）：

```bash
python3 adapters/ebook_inline_icon_normalizer.py apply "/绝对路径/书目录/index.md" \
  --report "/绝对路径/scan.json" \
  --write --quarantine-assets \
  --backup-dir "/绝对路径/backups/书名"
```

写回前会校验 `markdown_sha256` 和资产 SHA-256（任何漂移立即中止，零写入），先备份原稿和 `intent.json`，原子替换 Markdown，再全目录扫描全部 `.md` 确认零残留引用后才将无引用图标迁入备份并记录 `applied.json`。

### 4. 独立核验与回滚

- 核对返回 JSON：`status == "passed"`、`non_target_images_unchanged == true`、`post_scan_auto_bullet_count == 0`。
- 若资产仍在书目录其他 `.md` 或句中存在残留引用，工具自动保留该资产并记入 `retained_assets`，绝不制造断链。
- 回滚方式：将 `<backup-dir>/assets/...` 复制回原相对路径，再用 `<backup-dir>/<原文件名>.md` 覆盖还原即可。

## 严禁事项

- 禁止仅凭“尺寸小”或“出现多次”删除图片；不得绕过 5 项硬门或对未看原图的 Tier B 图标做静默清理。
- 禁止修改围栏代码块、行内代码、YAML frontmatter、原始 EPUB/PDF 或工程证据包。
- 禁止用本工具替代 [清理 Markdown 图片链接](../clean-markdown-image-links/SKILL.md)（失效断链清理）或 [恢复电子书图片里的章节和正文](../restore-ebook-image-text/SKILL.md)（OCR 文字回填）。
