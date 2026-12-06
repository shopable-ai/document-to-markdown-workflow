# D2MD Desktop Workbench R2 · Browser Test Report

- Task: `D2MD-WORKBENCH-WEB-IMPLEMENTATION-R2`
- Test date: 2026-12-06
- Target: `preview/pdf-to-markdown-workbench-r2.html`
- Runtime: Chromium headless, Playwright
- Scope: standalone UI and browser-side Demo interactions; no production PDF engine

## Visual consistency

- Reused the existing single-PDF preview accent token: `--accent: #4059d8`.
- Replaced the purple selected-filter treatment with the same solid blue used by the primary action and active preview state.
- Kept status semantics independent: green for completed, blue for processing, amber for review.
- No external CDN or framework dependency; HTML, CSS, SVG icons and JavaScript are self-contained.

## Interaction results

| Test | Result | Evidence |
|---|---|---|
| Initial render | PASS — 3 sample tasks; counts show All 3 / Processing 1 / Completed 1 / Review 1 | Chromium DOM |
| Four status filters | PASS — Completed filter returns exactly 1 row | Chromium interaction |
| Selected task → right details | PASS — clicking a row updates file details and Markdown preview | Chromium interaction |
| Multi-select | PASS — two task checkboxes remain selected | Chromium interaction |
| More menu | PASS — opens; “Mark as review” updates the task status and counts | Chromium interaction |
| Clear completed | PASS — confirmation removes completed demo tasks only | Chromium interaction |
| PDF file picker | PASS — a test PDF creates a Demo task | Chromium interaction |
| PDF drag and drop | PASS — a dropped test PDF creates a Demo task | Chromium interaction |
| Search | PASS — searching `用户手册` returns one matching row | Chromium interaction |
| Markdown Preview / Source | PASS — both views toggle and render the selected task content | Chromium interaction |
| Open in new window | PASS — popup opens with title `技术白皮书.md · Markdown 预览` | Chromium popup |
| Output directory modal | PASS — simulated directory view opens and closes | Chromium interaction |
| ZIP export | PASS — downloaded ZIP contains 15 entries; Python `zipfile.testzip()` returns `None` | Download + archive inspection |
| Browser-side runtime | PASS — 0 page errors and 0 console errors in tested flows | Playwright listeners |

## Responsive layout

Document width equals viewport width at every tested size. The task table also has no internal horizontal overflow after the 320px narrow-screen adjustment.

| Viewport | Document width | Table client / scroll width |
|---:|---:|---:|
| 1672 × 941 | 1672 | 978 / 978 |
| 1440 × 900 | 1440 | 746 / 746 |
| 1280 × 800 | 1280 | 674 / 674 |
| 1120 × 800 | 1120 | 857 / 857 |
| 1024 × 768 | 1024 | 761 / 761 |
| 760 × 900 | 760 | 734 / 734 |
| 390 × 844 | 390 | 364 / 364 |
| 350 × 700 | 350 | 324 / 324 |
| 320 × 568 | 320 | 294 / 294 |

At 320 × 568, the directory modal measured 284 × 351px at x=18, y≈108 and stayed fully inside the viewport.

## Demo boundaries and limitations

- The page does not connect to a PDF parser, OCR engine or production conversion service.
- Selected PDFs are not uploaded to a server or parsed. Progress and task state are simulated in the current page.
- ZIP export is a real browser-generated ZIP, but its `assets/` directory contains 12 SVG placeholders, not extracted PDF images.
- The result-directory view is simulated; browser JavaScript cannot open an arbitrary native folder path.
- Demo task changes are in-memory and reset on a fresh page load.
- The sandbox blocked direct `file://` and localhost navigation (`ERR_BLOCKED_BY_ADMINISTRATOR`); the HTML was instead loaded into Chromium using Playwright `page.set_content`, and all listed interactions ran in that browser context. Direct navigation from a normal browser file picker was therefore not independently verified in this session.

## Reference image and screenshots

- Source attachment: `macOS风格 PDF 转 Markdown 工作台.webp` (1672 × 941). The named ZIP was not present in this turn; the supplied WEBP itself was used as the source.
- Reference PNG: `preview/pdf-to-markdown-workbench-reference.png` (1672 × 941), converted directly from the supplied WEBP without redesigning or recoloring it.
- Desktop screenshot: `preview/evidence/pdf-to-markdown-workbench-r2-desktop.png` (1672 × 941).
- Mobile screenshot: `preview/evidence/pdf-to-markdown-workbench-r2-mobile.png` (390 × 844).
- Narrow mobile screenshot: `preview/evidence/pdf-to-markdown-workbench-r2-mobile-320.png` (320 × 568).

All three Chromium screenshots and the reference PNG are committed as binary files in the repository and were fetched back successfully from `main`. The reference PNG also rendered from the fetched repository bytes.

## Overall result

**UI implementation, reference PNG storage, and tested Demo interactions: PASS for the requested preview scope.**

The result is not a production PDF converter and must not be presented as one. The reference PNG, standalone HTML, browser screenshots, and this report are all present on `main`. The protected `preview/single-pdf-to-markdown.html` file remains unchanged.