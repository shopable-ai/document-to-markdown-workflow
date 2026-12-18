"use strict";

const iconPaths = {
  brand: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h6M10 17h6"/><path d="M3 7v14h13"/>',
  home: '<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',
  plusSquare: '<rect x="3" y="3" width="18" height="18" rx="4"/><path d="M12 7v10M7 12h10"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 12 9 5 9-5M3 16l9 5 9-5"/>',
  folder: '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H10l2 2h6.5A2.5 2.5 0 0 1 21 9.5v8a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5z"/><path d="M3 10h18"/>',
  checkCircle: '<circle cx="12" cy="12" r="9"/><path d="m8 12 2.5 2.5L16 9"/>',
  settings: '<path d="M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Z"/><path d="m19.4 15 .1.1 1.4 1.1-1.4 2.4-1.7-.7a8 8 0 0 1-1.5.9l-.3 1.8h-2.8l-.3-1.8a8 8 0 0 1-1.5-.9l-1.7.7-1.4-2.4 1.4-1.1a7 7 0 0 1 0-1.8l-1.4-1.1 1.4-2.4 1.7.7a8 8 0 0 1 1.5-.9l.3-1.8h2.8l.3 1.8a8 8 0 0 1 1.5.9l1.7-.7 1.4 2.4-1.4 1.1a7 7 0 0 1 0 1.7Z" transform="translate(-1 -1) scale(1.08)"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.6 9a2.5 2.5 0 1 1 4.3 1.7c-1.1 1.1-1.9 1.4-1.9 3"/><path d="M12 17.5h.01"/>',
  search: '<circle cx="10.8" cy="10.8" r="6.8"/><path d="m16 16 4.5 4.5"/>',
  sliders: '<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="9" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="8" cy="18" r="2"/>',
  more: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
  filePlus: '<path d="M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10z"/><path d="M13 3v7h7M12 13v6M9 16h6"/>',
  pdf: '<path d="M6 2h8l5 5v15H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Z"/><path d="M14 2v6h5"/>',
  external: '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 13v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h5"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5"/><path d="M4 17v3h16v-3"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 14h10l1-14M9 7V4h6v3"/>',
  eye: '<path d="M2.5 12s3.4-6 9.5-6 9.5 6 9.5 6-3.4 6-9.5 6-9.5-6-9.5-6Z"/><circle cx="12" cy="12" r="2.6"/>',
  archive: '<rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v11a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8m-9 4h4"/>',
  code: '<path d="m8 8-4 4 4 4M16 8l4 4-4 4M14 5l-4 14"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  alert: '<path d="M12 3 2.8 19h18.4L12 3Z"/><path d="M12 9v4m0 3h.01"/>',
  x: '<path d="m6 6 12 12M18 6 6 18"/>',
  fileText: '<path d="M6 2h8l5 5v15H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Z"/><path d="M14 2v6h5M8 13h8M8 17h8"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
  refresh: '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M5.6 9A7 7 0 0 1 18 6l2 6M4 12l2 6a7 7 0 0 0 12.4-3"/>',
  play: '<path d="M7 4.5 19 12 7 19.5Z" fill="currentColor"/>',
  pageRepair: '<path d="M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10zM13 3v7h7"/><path d="M11 12h2v4h-2zm0 5.5h2v2h-2z" fill="currentColor" stroke="none"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>'
};
function icon(name, size = 18) {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${iconPaths[name] || iconPaths.info}</svg>`;
}

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const api = "/api/preview/";
const offlineFile = location.protocol === "file:";
const launchCommand = "python3 preview/server.py";
const demoMarkdown = "# 海岸调查手册\n\n这份样例展示独立验收通过后的 Markdown 阅读稿。\n\n## 调查记录\n\n- 记录潮位、天气和观测时段。\n- 整理采样点及现场记录。";
const demoSnapshot = {
  pending: [{ id: "demo-pending", name: "野外记录模板.epub", format: "epub", unit_label: "章", size: 938110, pages: 12, imported_at: "2026-12-06T09:03:00+08:00" }],
  batches: [
    { id: "demo-finished", status: "needs-review", tasks: [
      { id: "demo-passed", name: "海岸调查手册.pdf", size: 2523146, status: "passed", pages: 128, processed_pages: 128,
        elapsed_seconds: 164, imported_at: "2026-12-06T08:52:00+08:00", completed_at: "2026-12-06T08:55:04+08:00",
        can_delete: true, markdown: true, report: true, package_path: "样例输出目录" },
      { id: "demo-review", name: "历史地图与地名索引.pdf", size: 6184002, status: "needs-review", pages: 76, processed_pages: 76,
        elapsed_seconds: 219, can_delete: true, report: true, package_path: "样例输出目录", reason: "部分插图与原页待复核。" },
    ] },
    { id: "demo-working", status: "running", phase: "mineru-conversion", tasks: [
      { id: "demo-running", name: "城市街区步行观察笔记.pdf", size: 7480361, status: "running", pages: 104, processed_pages: 64,
        elapsed_seconds: 91, processing_window: { first: 65, last: 104 } },
      { id: "demo-queued", name: "社区公共设施调研.pdf", size: 1827321, status: "queued", pages: 58 },
    ] },
  ],
};
const labels = {
  pending: "待提交", queued: "排队中", starting: "正在启动", running: "转换中",
  "awaiting-validation": "待独立验收",
  passed: "验收通过", "needs-review": "待复核", failed: "失败", paused: "已暂停",
  cancelled: "已取消", "budget-exhausted": "达到运行限制", completed: "批次已结束", unknown: "状态未知",
  "cleanup-pending": "待清理"
};
const filters = { all: "全部", pending: "待提交", processing: "进行中", completed: "通过", review: "异常", hidden: "已隐藏" };
const formatLabels = {queued: "格式化排队中", running: "格式化中", completed: "格式化完成", failed: "格式化失败", "needs-review": "格式化待复核"};
const activeStatuses = new Set(["starting", "queued", "running"]);
const resultStatuses = new Set(["passed", "needs-review", "failed"]);
const terminalStatuses = new Set([...resultStatuses, "paused", "cancelled", "budget-exhausted", "completed"]);
const pageRepairLabels = {
  ready: "待核查异常页", running: "正在对照原 PDF 核查异常页", validating: "正在独立验收整本",
  interrupted: "异常页处理已中断", paused: "异常页核查已暂停", "needs-review": "候选结果仍需复核",
  failed: "异常页处理失败", passed: "整本独立验收通过"
};
const terminalPageRepairStatuses = new Set(["interrupted", "paused", "needs-review", "failed", "passed"]);
const phases = {
  "queue-preparing": "初始化队列", "between-sources": "转换队列处理中",
  "waiting-for-dispatch": "等待前序批次释放转换名额",
  "source-preflight": "核对来源", "startup-revalidation": "复验已有结果",
  "source-processing": "整本解析", "waiting-for-resources": "等待本机资源",
  "waiting-local-pdf-slot": "等待本机资源", "mineru-conversion": "MinerU 整本解析",
  "mineru-independent-validation": "独立验收", "ebook-conversion": "电子书转换与验收", "finished": "队列已结束"
};
const state = {
  snapshot: { batches: [], pending: [] }, tasks: [], checked: new Set(),
  selected: null, filter: "all", search: "", view: "preview", online: false,
  revisionTask: new URLSearchParams(location.hash.slice(1)).get("revision"),
  connecting: !offlineFile, busy: false, polling: false, revision: 0, previewKey: null
};
const cleanupButton = $("#cleanupButton");
const cleanupDialog = $("#cleanupDialog");
const confirmCleanup = $("#confirmCleanup");
const cancelCleanup = $("#cancelCleanup");
const cleanupState = { kind: null, ids: [], session: null, bytes: null, loading: false };
const deleteBookDialog = $("#deleteBookDialog");
const retryBookDialog = $("#retryBookDialog");
let retryBookTarget = null;
const pageRepairDialog = $("#pageRepairDialog");
let pageRepairTarget = null;
const confirmDeleteBook = $("#confirmDeleteBook");
let deleteTarget = null;
const bookJobs = $("#bookJobs");
const decreaseBookJobs = $("#decreaseBookJobs");
const increaseBookJobs = $("#increaseBookJobs");
const resetBookJobs = $("#resetBookJobs");
const bookJobsKey = "preview.bookJobs";
const taskSort = $("#taskSort");
const taskSortKey = "preview.taskSort";
const defaultTaskSort = taskSort.value;
let bookJobsPreference = "";
let editingBookJobs = false;
if (!offlineFile) {
  try {
    bookJobsPreference = localStorage.getItem(bookJobsKey) ?? "";
    taskSort.value = localStorage.getItem(taskSortKey) ?? defaultTaskSort;
    if (!taskSort.value) taskSort.value = defaultTaskSort;
  } catch { /* Storage may be unavailable. */ }
}

const icons = {
  brandMark: "fileText", searchIcon: "search", settingsButton: "sliders", uploadIcon: "filePlus",
  exportButton: "download", cleanupButton: "trash", openNewWindowButton: "external", modalClose: "x", settingsClose: "x",
  pageRepairButton: "pageRepair", detailPageRepairButton: "pageRepair"
};
for (const [id, name] of Object.entries(icons)) $("#" + id).innerHTML = icon(name);
const navIcons = { home: "home", new: "plusSquare", tasks: "layers", outputs: "folder", settings: "settings", help: "help" };
for (const [nav, name] of Object.entries(navIcons)) $("[data-nav=" + nav + "] .nav-icon").innerHTML = icon(name);
$("[data-view=preview] .tab-icon").innerHTML = icon("eye", 16);
$("[data-view=source] .tab-icon").innerHTML = icon("code", 16);
$("#downloadZipButton").innerHTML = icon("download", 16) + '<span id="zipLabel">下载 ZIP</span>';
$("#openDirectoryButton").innerHTML = icon("folder", 16) + "打开结果目录";

const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
function formatBytes(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " KB";
  if (bytes < 1073741824) return (bytes / 1048576).toFixed(1) + " MB";
  return (bytes / 1073741824).toFixed(2) + " GB";
}
const isCount = (value) => Number.isSafeInteger(value) && value >= 0;
const selectedTask = () => state.tasks.find((task) => task.id === state.selected);
const waitingForDispatch = (batch) => batch?.phase === "waiting-for-dispatch";
const activeBatch = () => state.snapshot.batches.find((batch) => activeStatuses.has(batch.status) && !waitingForDispatch(batch));
const cancellableBatch = () => {
  if (recoveryQueued(selectedTask())) return null;
  const selected = selectedTask()?.batch;
  return waitingForDispatch(selected) ? selected : activeBatch() || selected;
};
const chosenPending = () => state.snapshot.pending.filter((task) => state.checked.has(task.id));
const taskUrl = (task, kind) => api + "task/" + encodeURIComponent(task.id) + "/" + kind;
const canPreview = (task) => task?.status === "passed" && task.markdown && task.report;
const exportChecked = new Set();
const exportAvailable = () => !!state.snapshot.export_directory;
const canExportTask = (task) => exportAvailable() && canPreview(task) && taskGroup(task) !== "hidden";
const canSelectNonPending = (task) => task.status !== "pending" && taskGroup(task) !== "hidden" &&
  (canRecover(task) || canExportTask(task) || (!offlineFile && !deletionBlockReason(task)));
const canSelectTask = (task) => task.status === "pending" || canSelectNonPending(task);
const chosenExports = () => state.tasks.filter((task) => canExportTask(task) && exportChecked.has(task.id));
const chosenNonPending = () => state.tasks.filter((task) => canSelectNonPending(task) && exportChecked.has(task.id));
const chosenDeletable = () => state.tasks.filter((task) => taskGroup(task) !== "hidden" && !deletionBlockReason(task) && checkedFor(task).has(task.id));
const completedDeletable = () => state.tasks.filter((task) => taskGroup(task) === "completed" && !deletionBlockReason(task));
const chosenReaders = () => {
  const checked = chosenExports();
  return checked.length ? checked : [selectedTask()].filter(canExportTask);
};
const selectableRows = () => visibleTasks().filter(canSelectTask);
const checkedFor = (task) => task.status === "pending" ? state.checked : exportChecked;
const hasResultDirectory = (task) => !!task?.package_path && resultStatuses.has(task.status);
const canOpenDirectory = (task) => state.online && !state.busy && hasResultDirectory(task);
const statusText = (status) => labels[status] || labels.unknown;
const resumeHint = "只续跑这本书，沿用原任务 ID 和转换设置。";
const bookRetryHint = (task) => (isPdfTask(task) ? "从第 1 页重新解析整本 PDF。" : "单独重新转换这本书。") +
  (task.report ? "保留原结果和验收报告。" : "新建任务并保留本次记录。");
const pageRepairFor = (task) => isPdfTask(task) ? task.page_repair : null;
const pageRepairActive = (repair) => repair?.status === "running" || repair?.status === "validating";
const pageRepairPaused = (repair) => repair?.status === "paused";
const pageRepairPauseReason = (repair) => pageRepairPaused(repair) ? repair.reason || "请在复核后查看是否可以重试。" : "";
const pageRepairInProgress = (task) => pageRepairActive(pageRepairFor(task)) ||
  (isPdfTask(task) && recoveryQueued(task) && task.recovery.action === "repair" && task.recovery.phase !== "retry");
const hasRepairTargetPages = (repair) => Array.isArray(repair?.pages) && repair.pages.length > 0 &&
  repair.pages.every(page => isCount(page) && page > 0);
const repairUnavailableLabel = "查看异常页无法处理的原因";
const stopRequested = new Set();
const recoveryHold = (task) => task?.recovery_hold;
const recoveryQueued = (task) => !recoveryHold(task) && ["waiting", "retry", "repairing"].includes(task?.recovery?.phase);
const pdfPageRecoveryOnly = () => state.snapshot.capabilities?.pdf_page_recovery_only === true;
const canRecover = (task) => !!task && state.snapshot.capabilities?.recovery_queue && !recoveryHold(task) && taskGroup(task) === "review" &&
  (isPdfTask(task) ? pdfPageRecoveryOnly() && task.recovery_action === "repair" && !task.page_recovery_block_reason &&
    hasRepairTargetPages(pageRepairFor(task)) && !pageRepairActive(pageRepairFor(task)) && !pageRepairPaused(pageRepairFor(task)) : task.recovery_action === "retry");
const retryOrigin = (task) => task.retry_of || task.batch?.retry_of;
const conversionSubmitted = (task) => ["queued", "starting"].includes(task.status);
const canContinuePageRepair = (repair) => repair?.status === "interrupted" ||
  (repair?.status === "needs-review" && !!repair.review_receipt_sha256);
const pageRepairAction = (repair) => canContinuePageRepair(repair) ? "继续处理异常页" :
  repair?.status === "failed" ? "重试处理异常页" : "处理异常页";
const pageRepairCount = (repair, pages) => new Set((pages ?? []).filter(page => repair.pages.includes(page))).size;
const pageRepairChecked = (repair) => pageRepairCount(repair, repair.checked_pages);
const pageRepairProgress = (repair) => {
  const checked = pageRepairChecked(repair);
  const terminal = terminalPageRepairStatuses.has(repair.status);
  return "目标 " + repair.pages.length + " 页 · " + (terminal || checked ? "已核查 " + checked + " 页" : "尚未核查目标页") +
    (terminal ? " · 已解决 " + pageRepairCount(repair, repair.resolved_pages) + " 页" : "");
};

function pageRepairScope(repair) {
  const target = hasRepairTargetPages(repair) ? "目标 " + repair.pages.length + " 页（PDF 物理页 " + repair.pages.join("、") + "）。" : "";
  const reader = isCount(repair?.reused_pages) ? "复用已有读者稿 " + repair.reused_pages + " 页。" : "";
  const checkpoint = repair?.checkpoint;
  if (!checkpoint) return target + reader;
  const reused = checkpoint.reused_pages.length ? "复用已核查的 PDF 物理页 " + checkpoint.reused_pages.join("、") + "。" : "暂无可复用的已核查页。";
  const recheck = checkpoint.recheck_pages.length ? "需核查的 PDF 物理页 " + checkpoint.recheck_pages.join("、") + "。" : "无需重新核查目标页。";
  return [target + reader + reused + recheck, checkpoint.reason].filter(Boolean).join(" ");
}

const pageRepairConfirmationScope = (repair) => [pageRepairScope(repair), repair.reason,
  repair.review_receipt_sha256 && "将使用已登记的原页复核结果。"].filter(Boolean).join(" ");
const pageRepairScopeKey = (repair) => JSON.stringify([
  repair.id, repair.status, pageRepairConfirmationScope(repair), repair.review_receipt_sha256,
]);

function pageRepairFailureText(failure) {
  if (!failure) return "";
  return [isCount(failure.count) && isCount(failure.limit) && "同类失败 " + failure.count + " / " + failure.limit + " 次",
    isCount(failure.page) && failure.page > 0 && "失败物理页 " + failure.page,
    failure.code && "错误代码 " + failure.code].filter(Boolean).join(" · ");
}

const hasLargePdfMetadataFailure = (task) => isPdfTask(task) && task.status === "failed" &&
  task.reason?.includes("Metadata input exceeds 512 MiB");
const supportsLargePdfMetadata = () => state.snapshot.capabilities?.large_pdf_metadata_recovery === true;

function pageRepairNextStep(task, unavailable) {
  if (!unavailable) return "";
  const exportNote = "独立验收通过后才可导出成品。";
  if (hasLargePdfMetadataFailure(task)) {
    const cause = "原 PDF 超过 MinerU 的 512 MiB 元数据输入限制，尚未生成可修复的页面。";
    if (!supportsLargePdfMetadata()) {
      return cause + "请先更新并重启转换服务。暂时无法更新时，可保留原件，按页拆成较小的分册分别转换和验收。" + exportNote;
    }
    return cause + (task.can_retry ? "当前服务支持大文件，可在详情单独确认「整本重转」。" :
      "请核对原 PDF 和服务状态后再尝试整本转换。") + "若仍超限，可按页拆成较小的分册分别转换和验收。" + exportNote;
  }
  if (pageRepairFor(task)?.review_path && !pageRepairPaused(pageRepairFor(task))) return "";
  if (task.report || pageRepairFor(task)?.report) {
    return "请打开现有验收报告，核对原 PDF 和报告列出的物理页。" + exportNote;
  }
  return "当前没有可供复核的验收报告。请核对原 PDF 路径和文件详情中的失败原因。" + exportNote;
}

function pageRecoveryUnavailable(task) {
  if (offlineFile || !isPdfTask(task) || recoveryHold(task) || recoveryQueued(task)) return "";
  const repair = pageRepairFor(task);
  if (pageRepairActive(repair)) return "";
  if (pageRepairPaused(repair)) return pageRepairPauseReason(repair);
  if (task.page_recovery_block_reason) return task.page_recovery_block_reason;
  if (!["needs-review", "failed"].includes(task.status)) return "";
  if (!hasRepairTargetPages(repair) || (state.snapshot.capabilities?.recovery_queue && task.recovery_action !== "repair")) {
    return repair?.reason || "当前记录没有可安全处理的异常页范围。请查看本书的状态说明或验收报告。";
  }
  return "";
}

function pageRepairBlockReason(task) {
  const repair = pageRepairFor(task);
  const unavailable = pageRecoveryUnavailable(task);
  if (unavailable) return unavailable;
  if (recoveryHold(task)) return "已暂停重试，请查看文件详情。";
  if (!state.online) return "请等待本机服务恢复连接。";
  if (state.busy) return "正在处理请求。";
  if (!hasRepairTargetPages(repair)) return "所选记录没有可核查的异常页范围。";
  if (pageRepairActive(repair)) return pageRepairLabels[repair.status] + "。";
  if (state.tasks.some(recoveryQueued)) return "修复任务已排队，可在「进行中」查看。";
  if (state.snapshot.batches.some(batch => activeStatuses.has(batch.status))) return "批次运行中，结束后可手动核查。";
  if (state.snapshot.page_repair_active) return "已有异常页正在核查，请等待完成或停止。";
  if (!repair.can_start) return repair.reason || "当前记录暂不可提交异常页处理。";
  return "";
}

function setIconLabel(button, label, tooltip = label) {
  button.setAttribute("aria-label", label);
  const tip = button.nextElementSibling;
  if (tip.textContent !== tooltip) tip.textContent = tooltip;
}

function setIconHidden(button, hidden) {
  button.hidden = button.parentElement.hidden = hidden;
}

function renderPageRepairButton(button, hidden, repair, reason) {
  const label = reason ? "查看核查状态" : pageRepairAction(repair);
  setIconHidden(button, hidden);
  button.disabled = hidden || !!reason;
  if (reason) button.removeAttribute("aria-haspopup");
  else button.setAttribute("aria-haspopup", "dialog");
  setIconLabel(button, label, reason ? label + " · " + reason : label);
}

function renderPageRepair(task) {
  const repair = pageRepairFor(task);
  const hasPages = hasRepairTargetPages(repair);
  const active = pageRepairActive(repair);
  const unavailable = pageRecoveryUnavailable(task);
  const reason = pageRepairBlockReason(task);
  const top = $("#pageRepairButton");
  const queued = recoveryQueued(task);
  const hideManual = recoveryHold(task) || queued || (canRecover(task) && !!reason);
  renderPageRepairButton(top, offlineFile || hideManual || !hasPages || !!unavailable || repair.status === "passed", repair, reason);
  $("#pageRepairBlockReason").hidden = top.hidden || !reason;
  setText("#pageRepairBlockReason", reason);

  $("#pageRepairDetails").hidden = !repair && !unavailable;
  const report = $("#pageRepairReportLink");
  report.hidden = !state.online || !repair?.report || repair.status === "passed";
  if (report.hidden) report.removeAttribute("href");
  else report.href = taskUrl(task, "page-repair-report");
  renderPageRepairButton($("#detailPageRepairButton"), hideManual || !repair?.can_start || active || !!unavailable, repair, reason);
  const info = [pageRepairLabels[repair?.status], hasPages && repair.status !== "ready" && pageRepairProgress(repair)].filter(Boolean).join(" · ");
  setText("#pageRepairProgress", info);
  $("#pageRepairProgress").hidden = !info;
  const scope = pageRepairScope(repair);
  setText("#pageRepairScope", scope);
  $("#pageRepairScope").hidden = !scope;
  $("#pageRepairRunningHint").hidden = repair?.status !== "running";
  const restored = repair?.restored_pages ?? [];
  const blanks = repair?.blank_pages ?? [];
  const otherResolved = (repair?.resolved_pages ?? []).filter((page) => !restored.includes(page) && !blanks.includes(page));
  $("#pageRepairRestored").hidden = !restored.length;
  setText("#pageRepairRestored", "已补回内容的物理页 " + restored.join("、"));
  $("#pageRepairBlanks").hidden = !blanks.length;
  setText("#pageRepairBlanks", "已确认空白或仅含印刷标记的物理页 " + blanks.join("、"));
  $("#pageRepairResolved").hidden = !otherResolved.length;
  setText("#pageRepairResolved", "已处理的物理页 " + otherResolved.join("、"));
  const unresolved = repair?.unresolved_pages ?? [];
  $("#pageRepairUnresolved").hidden = !unresolved.length;
  setText("#pageRepairUnresolved", "待复核的原 PDF 物理页 " + unresolved.join("、"));
  $("#pageRepairId").hidden = !repair?.id;
  setText("#pageRepairId", "异常页处理记录 " + (repair?.id || ""));
  const detailReason = [pageRepairPauseReason(repair) || unavailable || repair?.reason ||
    (repair && !active && !hideManual && !repair.can_start && repair.status !== "passed" ? reason : ""),
    pageRepairFailureText(repair?.failure)].filter(Boolean).join(" · ");
  $("#pageRepairReason").hidden = !detailReason;
  setText("#pageRepairReason", detailReason);
  const nextStep = pageRepairNextStep(task, unavailable);
  $("#pageRepairNextStep").hidden = !nextStep;
  setText("#pageRepairNextStep", nextStep);
  const reviewPath = repair?.review_path;
  $("#pageRepairReviewPath").hidden = !reviewPath;
  setText("#pageRepairReviewPath", reviewPath ? "核对原 PDF 后，将复核结果登记到 " + reviewPath + "。刷新后可查看是否能继续处理。" : "");
  $("#stopPageRepairButton").hidden = !active;
  const stopping = active && stopRequested.has(task.id);
  $("#stopPageRepairButton").disabled = !state.online || state.busy || stopping;
  setText("#stopPageRepairButton", stopping ? "已请求停止" : "请求停止这本书的异常页处理");
  $("#pageRepairStopHint").hidden = !active;
  setText("#pageRepairStopHint", stopping ? "等待安全停止。已保存的页面证据可在继续时复核。" :
    "停止只作用于这本书。已保存的页面证据可在继续时复核。");
}

function canResumeOriginalTask(task) {
  return task?.batch?.tasks.length === 1 && task.batch.can_resume && !task.batch.resume_blocked_by_deletion && !hasResultDirectory(task);
}

function recoveryAction(task) {
  if (offlineFile || !task || recoveryHold(task) || taskGroup(task) !== "review" || task.status === "cleanup-pending") return null;
  if (isPdfTask(task) && pageRepairFor(task)?.status === "needs-review" && pdfPageRecoveryOnly()) return null;
  if (hasLargePdfMetadataFailure(task) && !supportsLargePdfMetadata()) return null;
  if (task.can_retry) return "retry";
  if (canResumeOriginalTask(task)) return "resume";
  return null;
}

function recoveryBlockReason() {
  if (!state.online) return "请等待本机服务恢复连接。";
  if (state.tasks.some(recoveryQueued)) return "修复任务已排队，可在「进行中」查看。";
  if (state.snapshot.page_repair_active) return "正在核查异常页，请等待完成或停止。";
  if (state.snapshot.batches.some((batch) => activeStatuses.has(batch.status))) return "已有批次在运行或排队，请等待结束。";
  return state.busy ? "正在处理请求。" : "";
}

function taskRecoveryWaiting(task) {
  return !offlineFile && task && !recoveryHold(task) && taskGroup(task) === "review" && task.status !== "cleanup-pending"
    && activeStatuses.has(task.batch?.status);
}

const taskRecoveryWaitingNote = "原批次仍在运行，结束后可恢复。";
const recoveryWaitingNote = (task) => canRecover(task) ? "可先加入修复队列，原批次结束后自动开始。" : taskRecoveryWaitingNote;

function batchResumeBlockReason(task, recoveryBlocked = recoveryBlockReason()) {
  const batch = task?.batch;
  if (batch?.resume_blocked_by_deletion) return "该批次已启动单本文件清理，无法续跑";
  // Resuming a PDF batch may also revisit a superseded attempt.
  if (batch?.can_resume) {
    const historicalPdfs = new Set(batch.tasks.filter(item => isPdfTask(item) && item.superseded_by).map(item => item.id));
    if (batch.tasks.some(item => !item.superseded_by && recoveryHold(item)) ||
        state.tasks.some(current => recoveryHold(current) && current.previousAttempts?.some(attempt => historicalPdfs.has(attempt.id)))) {
      return "原批次含已暂停重试的书目，请先按文件详情排查。";
    }
  }
  if (recoveryBlocked) return recoveryBlocked;
  if (!batch) return "选择可续跑批次中的文件。";
  return batch.can_resume ? "" : "原批次当前无法续跑。";
}

function renderDetailRecovery(task, blocked) {
  const action = recoveryAction(task);
  const hint = action === "retry" ? bookRetryHint(task) : action === "resume" ? resumeHint : "";
  const waiting = taskRecoveryWaiting(task);
  const reason = waiting && state.online ? recoveryWaitingNote(task) : (action || waiting) ? blocked : "";
  const button = $("#detailRecoveryButton");
  $("#detailRecovery").hidden = (!hint && !reason) || (!!reason && canRecover(task));
  setIconHidden(button, !action);
  button.disabled = !action || !!reason;
  if (action === "retry" && isPdfTask(task)) button.setAttribute("aria-haspopup", "dialog");
  else button.removeAttribute("aria-haspopup");
  if (action) {
    const label = action === "retry" ? (isPdfTask(task) ? "整本重转这本 PDF" : "重新转换这本书") : "续跑原任务";
    const glyph = action === "retry" ? "refresh" : "play";
    if (button.dataset.icon !== glyph) {
      button.dataset.icon = glyph;
      button.innerHTML = icon(glyph);
    }
    setIconLabel(button, label, reason ? label + " · " + reason : label);
  } else {
    setIconLabel(button, "");
  }
  $("#detailRecoveryHint").hidden = !hint;
  setText("#detailRecoveryHint", hint);
  $("#detailRecoveryStatus").hidden = !reason;
  setText("#detailRecoveryStatus", reason);
}

function deletionBlockReason(task) {
  if (!task) return "这条记录已从列表移除。";
  if (!state.online && !offlineFile) return "本机服务未连接。连接恢复后可重新打开删除确认。";
  if (task.status === "pending") return "";
  if (pageRepairActive(pageRepairFor(task))) return "请先停止这本书的异常页处理，再删除转换文件。";
  if (recoveryQueued(task)) return "请先撤回这本书的异常处理。";
  if (activeStatuses.has(task.batch?.status)) return "这本书所在批次仍在运行或排队。批次停写后可删除转换文件。";
  if (task.can_delete === true) return "";
  if (typeof task.can_delete !== "boolean" && task.batch?.status !== "unknown") {
    return "本机服务未提供删除权限。请用当前版本重启预览服务，再刷新页面。";
  }
  return "这本书的批次状态暂时无法核验，核验后可删除转换文件。";
}

const deletionKind = (task) => task.status === "pending" ? "pending" : "conversion";
const cleanupRecord = (id) => state.tasks.find(task => task.id === id) ||
  state.tasks.flatMap(task => task.previousAttempts || []).find(task => task.id === id && task.status === "cleanup-pending");

function renderDeletionDialog() {
  const task = cleanupRecord(deleteTarget.id);
  const reason = deletionBlockReason(task) || (deleteTarget.kind !== deletionKind(task) ? "删除条件已更新，请关闭后重新打开。" : "");
  const available = !reason;
  const pending = deleteTarget.kind === "pending";
  const pdf = !task || isPdfTask(task);
  const isRef = task?.source_mode === "reference";
  const reclaimed = !!task?.source_reclaimed;
  setText("#deleteBookTitle", !available ? "暂不可删除" : offlineFile ? "移除样例记录" : pending ? "移除待提交文件" :
    task.superseded_by ? "清理历史尝试" : "删除转换文件");
  const deleteScope = $("#deleteBookScope");
  if (isRef) {
    deleteScope.innerHTML = "<p>永久删除这本书生成的 Markdown、图片、" + (pdf ? "原始 ZIP、" : "") + "验收报告、格式化副本及转换日志。</p><p>该书采用本机路径直引，你的原文件完全保留，不会被删除。整批清空时回收空批次目录，原批次将无法续跑。</p>";
    setText("#pendingDeleteScope", "移除这条待提交记录。采用本机路径直引，你的本机原文件完全保留。");
  } else if (pdf) {
    deleteScope.innerHTML = "<p>永久删除这本书的" + (reclaimed ? "" : "导入副本、") + "Markdown、图片、原始 ZIP、验收报告、格式化副本及可核验的转换日志和暂存" + (reclaimed ? "（源导入副本已提前释放）" : "") + "。</p><p>本机原 PDF、已下载的 ZIP、同批次其他书的文件和批次共用记录会保留。整批清空时回收空批次目录，原批次将无法续跑。</p>";
    setText("#pendingDeleteScope", "移除这条待提交记录及工作台导入的 PDF 副本。本机原 PDF 会保留。");
  } else {
    deleteScope.innerHTML = "<p>永久删除这本书的" + (reclaimed ? "" : "导入副本、") + "Markdown、图片、验收报告、格式化副本及转换暂存" + (reclaimed ? "（源导入副本已提前释放）" : "") + "。</p><p>本机原文件、已下载的 ZIP、同批次其他书的文件和批次共用记录会保留。整批清空时回收空批次目录，原批次将无法续跑。</p>";
    setText("#pendingDeleteScope", "移除这条待提交记录及工作台导入的副本。本机原文件会保留。");
  }
  deleteScope.hidden = !available || offlineFile || pending;
  $("#pendingDeleteScope").hidden = !available || offlineFile || !pending;
  $("#demoDeleteNote").hidden = !available || !offlineFile;
  $("#deleteBookExplanation").hidden = available;
  setText("#deleteBookExplanation", reason);
  confirmDeleteBook.hidden = !available;
  confirmDeleteBook.disabled = !available || state.busy;
  setText("#confirmDeleteBook", state.busy ? "正在处理…" : offlineFile ? "移除样例" : pending ? "移除副本" : "永久删除");
  $("#cancelDeleteBook").disabled = state.busy;
  setText("#cancelDeleteBook", available ? "取消" : "关闭");
}

function taskGroup(task) {
  if (task.history_cleared) return "hidden";
  if (task.status === "pending") return "pending";
  if (recoveryHold(task)) return "review";
  if (recoveryQueued(task)) return "processing";
  if (task.status === "passed") return "completed";
  return activeStatuses.has(task.status) || task.status === "awaiting-validation" ? "processing" : "review";
}

function taskStatusLabel(task) {
  if (recoveryQueued(task)) return pageRepairActive(pageRepairFor(task)) ? "核查中" : "排队中";
  if (task.stage === "pending-revalidation") return "待复验";
  if (task.stage === "revalidating") return "复验中";
  return statusText(task.status);
}

function statusBadge(task) {
  const kind = taskGroup(task) === "processing" ? "processing" :
    { pending: "idle", failed: "failed", passed: "accepted" }[task.status] || "review";
  const glyph = kind === "failed" || kind === "review" ? icon("alert", 12) : "";
  return '<span class="status-pill status-' + kind + '">' + glyph + taskStatusLabel(task) + "</span>";
}

function acceptedIcon() {
  return '<span class="accepted-icon" role="img" aria-label="验收通过" title="验收通过">' + icon("checkCircle", 15) + '</span>';
}

function unitLabel(task) {
  if (task?.unit_label) return task.unit_label;
  return isPdfTask(task) ? "页" : "册";
}

function fileFormatInfo(task) {
  const explicit = typeof task?.format === "string" ? task.format.toLowerCase() : "";
  const extMatch = String(task?.name || "").match(/\.([a-z0-9]+)$/i);
  const ext = extMatch ? extMatch[1].toLowerCase() : "";
  const byExt = {
    pdf: "pdf", epub: "epub", mobi: "mobi", azw: "mobi", prc: "mobi",
    azw3: "azw3", fb2: "fb2", docx: "docx", doc: "doc", odt: "odt",
    rtf: "rtf", html: "html", htm: "html", xhtml: "html",
    txt: "txt", md: "md", markdown: "md", pptx: "pptx", ppt: "ppt",
  };
  const fmt = explicit || byExt[ext] || "file";
  const label = fmt.toUpperCase().slice(0, 4);
  return { fmt, label };
}

function fileBadge(task) {
  const { fmt, label } = fileFormatInfo(task);
  return '<span class="pdf-badge format-' + escapeHtml(fmt) + '">' + escapeHtml(label) + "</span>";
}

function parsedPageCount(task) {
  const { pages, processed_pages: processed } = task;
  if (isCount(pages) && pages > 0 && isCount(processed) && processed <= pages) {
    return processed + " / " + pages + " " + unitLabel(task);
  }
  return null;
}

function taskProgressFraction(task) {
  if (typeof task.progress_fraction === "number" && Number.isFinite(task.progress_fraction) && task.progress_fraction > 0) {
    return Math.min(1, Math.max(0, task.progress_fraction));
  }
  if (isCount(task.pages) && task.pages > 0 && isCount(task.processed_pages) && task.processed_pages > 0 && task.processed_pages <= task.pages) {
    return task.processed_pages / task.pages;
  }
  return 0;
}

function pageProgress(task) {
  if (pageRepairInProgress(task)) {
    const repair = pageRepairFor(task);
    const checked = hasRepairTargetPages(repair) ? pageRepairChecked(repair) : 0;
    const count = checked ? "已核查 " + checked + " 页" : hasRepairTargetPages(repair) ? "目标 " + repair.pages.length + " 页" : "异常页";
    const fill = checked ? '<span style="width:' + (checked * 100 / repair.pages.length) + '%"></span>' : "";
    return statusBadge(task) + '<span class="page-count">' + count + '</span><span class="page-track" aria-hidden="true">' + fill + '</span>';
  }
  const known = parsedPageCount(task);
  const pages = known ?? (isCount(task.pages) && task.pages > 0 ? "— / " + task.pages + " " + unitLabel(task) : "—");
  const count = '<span class="page-count">' + pages + '</span>';
  const fraction = taskProgressFraction(task);
  const fill = fraction > 0 ? '<span style="width:' + (fraction * 100) + '%"></span>' : '';
  return statusBadge(task) + count + '<span class="page-track" aria-hidden="true">' + fill + '</span>';
}

function formatSubstage(substage) {
  if (!substage || typeof substage !== "object" || !substage.label) return null;
  if (isCount(substage.done) && isCount(substage.total) && substage.total > 0) {
    return substage.label + "（" + substage.done + " / " + substage.total + "）";
  }
  return substage.label;
}

function formatEta(seconds) {
  if (!isCount(seconds) || seconds <= 0) return null;
  if (seconds < 60) return "约 " + seconds + " 秒";
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  if (mins < 60) return secs >= 5 ? "约 " + mins + " 分 " + secs + " 秒" : "约 " + mins + " 分钟";
  const hours = Math.floor(mins / 60);
  const remMins = mins % 60;
  return remMins > 0 ? "约 " + hours + " 小时 " + remMins + " 分钟" : "约 " + hours + " 小时";
}

function taskProgressSummary(task) {
  const parts = [];
  const stage = taskStage(task);
  if (stage) parts.push(stage);
  const sub = formatSubstage(task.substage);
  if (sub) parts.push(sub);
  if (task.status === "running" && isCount(task.estimated_pages) && isCount(task.pages) && task.pages > 0 &&
      task.estimated_pages !== task.processed_pages) {
    parts.push("推算约 " + task.estimated_pages + " / " + task.pages + " " + unitLabel(task));
  }
  const eta = task.status === "running" ? formatEta(task.eta_seconds) : null;
  if (eta) parts.push("预计剩余 " + eta);
  return parts.join(" · ");
}

function taskElapsed(task) {
  const seconds = task.elapsed_seconds;
  if (!isCount(seconds)) return "";
  const parts = [Math.floor(seconds / 60) % 60, seconds % 60];
  if (seconds >= 3600) parts.unshift(Math.floor(seconds / 3600));
  return parts.map((part) => String(part).padStart(2, "0")).join(":");
}

const taskStages = {
  "waiting-for-dispatch": phases["waiting-for-dispatch"],
  "waiting-resource": "等待本机 MinerU 名额",
  "dispatched": "已派发，阶段信息暂缺",
  "parsing": "正在解析，页段暂缺",
  "inference-finished": "整本推理完成",
  "awaiting-validation": "等待独立验收",
  "validating": "正在独立验收",
  "pending-revalidation": "等待复验已有成果",
  "revalidating": "正在复验已有成果",
};

function taskStage(task) {
  const range = task.processing_window;
  if (task.status === "running" && isCount(range?.first) && range.first > 0 &&
      isCount(range.last) && range.first <= range.last && isCount(task.pages) && range.last <= task.pages) {
    return "正在解析第 " + range.first + "–" + range.last + " 页";
  }
  if (!isPdfTask(task) && task.status === "running" && task.stage === "parsing") {
    return "正在转换电子书内容";
  }
  return taskStages[task.stage] || {
    queued: "等待队列派发", running: "转换中，阶段信息暂缺",
    "awaiting-validation": "等待独立验收", unknown: "阶段信息暂缺",
  }[task.status];
}

function formatEventTime(time) {
  const date = new Date(time);
  const twoDigits = (value) => String(value).padStart(2, "0");
  return twoDigits(date.getMonth() + 1) + "-" + twoDigits(date.getDate()) +
    " " + twoDigits(date.getHours()) + ":" + twoDigits(date.getMinutes());
}

function eventTimestamp(value) {
  return typeof value === "string" && /(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? Date.parse(value) : NaN;
}

function eventField(label, value, fallback = null) {
  const time = eventTimestamp(value);
  return Number.isFinite(time) ? [label, formatEventTime(time), value] : [label, fallback];
}

function completionTime(task) {
  if (task.status !== "passed") return null;
  return Object.hasOwn(task, "completed_at") ? task.completed_at : task.finished_at;
}

function taskTimes(task) {
  const fields = [];
  if (task.stage === "revalidating" || task.revalidated_at) {
    fields.push(eventField("复验开始", task.revalidation_started_at, "暂无记录"));
    if (task.revalidated_at) fields.push(eventField("复验完成", task.revalidated_at, "暂无记录"));
    fields.push(eventField("完成时间", completionTime(task)));
    return fields;
  }
  if (task.dispatched_at || ["running", "awaiting-validation", "passed", "failed", "needs-review"].includes(task.status)) {
    fields.push(eventField("本轮派发", task.dispatched_at, "暂无记录"));
  }
  const endLabel = {passed: "完成时间", failed: "失败时间", "needs-review": "验收结束", cancelled: "取消时间"}[task.status];
  if (endLabel) fields.push(eventField(endLabel, task.status === "passed" ? completionTime(task) : task.finished_at, "暂无记录"));
  return fields;
}

function matchingTasks() {
  const query = state.search.trim().toLocaleLowerCase();
  return state.tasks.filter((task) => task.name.toLocaleLowerCase().includes(query));
}

function visibleTasks() {
  const tasks = matchingTasks().filter((task) => {
    const group = taskGroup(task);
    return group === state.filter || (state.filter === "all" && group !== "hidden");
  });
  const sort = taskSort.value;
  if (sort === "review-first") {
    if (state.filter === "all") {
      tasks.sort((a, b) => Number(taskGroup(b) === "review") - Number(taskGroup(a) === "review"));
    }
    return tasks;
  }
  if (sort === "original") return tasks;
  const key = sort === "imported" ? (task) => task.imported_at : completionTime;
  const direction = sort === "completed-asc" ? 1 : -1;
  return tasks.map((task) => ({ task, time: eventTimestamp(key(task)) })).sort((a, b) => {
    if (!Number.isFinite(a.time)) return Number.isFinite(b.time) ? 1 : 0;
    if (!Number.isFinite(b.time)) return -1;
    return direction * (a.time - b.time);
  }).map(({task}) => task);
}

function setText(selector, value) {
  const el = $(selector);
  if (el.textContent !== value) el.textContent = value;
}

function concurrencyPolicy() {
  const policy = state.snapshot.concurrency_policy;
  if (offlineFile || !isCount(policy?.max) || !isCount(policy.recommended) ||
      policy.recommended < 1 || policy.recommended > policy.max) return null;
  return policy;
}

function preferredBookJobs(policy) {
  const jobs = Number(bookJobsPreference);
  return isCount(jobs) && jobs > 0 && jobs <= policy.max ? jobs : null;
}

function renderBookConcurrency(disabled) {
  const policy = state.online ? concurrencyPolicy() : null;
  bookJobs.disabled = disabled || !policy;
  if (bookJobs.disabled) editingBookJobs = false;
  const preferred = policy ? preferredBookJobs(policy) : null;
  const jobs = preferred ?? policy?.recommended;
  bookJobs.max = policy ? String(policy.max) : "";
  if (!editingBookJobs) {
    const value = jobs === undefined ? "" : String(jobs);
    if (bookJobs.value !== value) bookJobs.value = value;
  }
  decreaseBookJobs.disabled = bookJobs.disabled || jobs <= 1;
  increaseBookJobs.disabled = bookJobs.disabled || jobs >= policy?.max;
  resetBookJobs.hidden = preferred === null;
  resetBookJobs.disabled = bookJobs.disabled;
  if (!policy) {
    let hint = "正在读取本机并发设置。";
    if (offlineFile) {
      hint = "在项目根目录运行 " + launchCommand + "，再打开终端显示的地址。";
    } else if (state.online) {
      hint = "服务未提供并发设置。批次结束后，用 " + launchCommand + " 和原启动参数重启服务。";
    } else if (!state.connecting) {
      hint = "本机服务断开。连接恢复后可设置册数。";
    }
    setText("#bookConcurrencyInfo", hint);
    return;
  }

  const hardware = [];
  if (isCount(policy.cpu_cores) && policy.cpu_cores > 0) hardware.push(policy.cpu_cores + " 核 CPU");
  if (isCount(policy.memory_gib) && policy.memory_gib > 0) hardware.push(policy.memory_gib + " GiB 内存");
  const recommendation = (preferred === null ? "自动 · " : "") + "推荐 " + policy.recommended + " 本";
  const range = policy.max === 1 ? "最多 1 本" : "可设 1–" + policy.max + " 本";
  setText("#bookConcurrencyInfo", [recommendation, range, hardware.join(" · ") || "硬件信息未上报"].join(" · "));
}

function batchConcurrencyText(concurrency) {
  if (!concurrency) return "";
  const books = (count) => isCount(count) ? count + " 本" : "未知";
  return "并发上限 " + books(concurrency.file_limit) + " · 转换中 " + books(concurrency.active) +
    " · 排队 " + books(concurrency.queued);
}

const recoverDialog = $("#recoverBooksDialog");
const workbenchTitle = document.title;
let recoveryPlan = [];
let recoveryDialogTaskId = null;

function recoveryTargets(visible) {
  if (!exportChecked.size && !state.checked.size) return visible;
  return visible.filter(task => exportChecked.has(task.id));
}

function recoveryTaskNote(task) {
  if (recoveryHold(task)) return "已暂停重试";
  const entry = task.recovery;
  if (!entry) return "";
  if (entry.phase === "blocked") return ["异常处理受阻", entry.reason].filter(Boolean).join(" · ");
  if (entry.phase === "retry") return "异常页仍待复核，等待整本重转";
  if (entry.phase === "waiting") return "已提交 · " + (entry.action === "repair" ? "等待核查异常页" : isPdfTask(task) ? "等待整本重转" : "等待重新转换");
  if (entry.phase === "done" && retryOrigin(task) && taskGroup(task) === "processing") {
    return (conversionSubmitted(task) ? "已提交整本重转" : "整本重转") +
      (entry.tier === "basic" ? " · MinerU Basic" : " · 本次进度");
  }
  return "";
}

const recoveryInProgress = task => task.status !== "passed" && task.status !== "cancelled" && taskGroup(task) === "processing" &&
  (recoveryQueued(task) || (task.recovery.phase === "done" && retryOrigin(task)));

function recoveryTotals(tasks) {
  const active = tasks.filter(recoveryInProgress);
  const waiting = active.filter(task => ["waiting", "retry"].includes(task.recovery.phase) ||
    (task.recovery.phase === "done" && conversionSubmitted(task)));
  const passed = tasks.filter(task => task.status === "passed").length;
  const cancelled = tasks.filter(task => task.status !== "passed" &&
    (task.recovery.phase === "cancelled" || task.status === "cancelled")).length;
  const remaining = tasks.length - active.length - passed - cancelled;
  const held = tasks.filter(task => recoveryHold(task) && task.status !== "cancelled").length;
  const counts = [active.some(pageRepairInProgress) ? "验收通过 " + passed + " 本，共提交 " + tasks.length + " 本" : "通过 " + passed + " / " + tasks.length + " 本"];
  if (active.length > waiting.length) counts.push("处理中 " + (active.length - waiting.length) + " 本");
  if (waiting.length) counts.push("排队 " + waiting.length + " 本");
  if (remaining) counts.push("仍异常 " + remaining + " 本，请到「异常」查看");
  if (held) counts.push("已暂停重试 " + held + " 本");
  if (cancelled) counts.push("已撤回或停止 " + cancelled + " 本");
  return {active, waiting, passed, counts};
}

function renderAutomaticRecovery(records) {
  const batches = state.snapshot.batches;
  const optedIn = batches.find(batch => batch.auto_recover && !waitingForDispatch(batch));
  const previous = batches.findLast(batch => Object.hasOwn(batch, "auto_recovery_request_id"));
  const queued = batches.some(batch => batch.auto_recover);
  const status = $("#autoRecoveryStatus");
  const tasks = previous?.auto_recovery_request_id ? records.filter(task =>
    task.recovery.request_id === previous.auto_recovery_request_id) : [];
  let message = "";
  if (tasks.length) {
    const {active, waiting, counts} = recoveryTotals(tasks);
    const phase = !active.length ? "已结束" : active.length === waiting.length ? "已提交" : "处理中";
    message = ["新批次自动异常处理" + phase, "现有记录" + counts[0], ...counts.slice(1)].join(" · ");
  } else if (previous) {
    message = "新批次自动异常处理已结束" + (previous.auto_recovery_request_id ? "" : " · 本批没有提交自动处理");
  }
  if (queued) {
    const note = optedIn && !activeStatuses.has(optedIn.status)
      ? "正在核对可自动处理的异常书目" : "有新批次已开启自动异常处理，转换结束后检查一次";
    message = [message, note].filter(Boolean).join("。 ");
  }
  status.hidden = !message;
  setText("#autoRecoveryStatus", message);
  return previous?.auto_recovery_request_id;
}

function renderRecoverySummary(enabled) {
  const records = state.tasks.filter(task => task.recovery && taskGroup(task) !== "hidden");
  const automaticRequest = renderAutomaticRecovery(records);
  $("#recoverySummary").hidden = !records.length;
  if (!records.length) {
    document.title = workbenchTitle;
    return;
  }
  const active = records.filter(recoveryInProgress);
  const latest = Math.max(...records.map(task => task.recovery.order));
  const batches = new Set(active.map(task => task.recovery.request_id));
  const tasks = records.filter(task => batches.size ? batches.has(task.recovery.request_id) : task.recovery.order === latest);
  const {waiting, passed, counts} = recoveryTotals(tasks);
  const phase = !active.length ? "上次修复已结束" : active.length === waiting.length ? "已提交异常处理" : "正在处理异常";
  $("#recoveryStatus").hidden = !!automaticRequest && tasks.every(task => task.recovery.request_id === automaticRequest);
  setText("#recoveryStatus", [phase, ...counts].join(" · "));
  const title = active.length ? "修复剩余 " + active.length + " 本" : "修复结束，已通过 " + passed + "/" + tasks.length;
  document.title = title + " · " + workbenchTitle;
  const withdraw = $("#cancelRecovery");
  withdraw.hidden = !waiting.includes(selectedTask()) || !recoveryQueued(selectedTask()) || pageRepairActive(pageRepairFor(selectedTask()));
  withdraw.disabled = !enabled;
}

function recoveryScope(task) {
  const repair = pageRepairFor(task);
  return JSON.stringify([task.id, task.recovery_action, repair && pageRepairScopeKey(repair)]);
}

const recoverySelectionCount = () => exportChecked.size + state.checked.size;
const automaticRecoveryAllowed = (tasks) => state.snapshot.capabilities?.recovery_queue && tasks.length &&
  (pdfPageRecoveryOnly() || tasks.every(task => !isPdfTask(task)));

function renderRecoveryControls(enabled) {
  const supported = state.snapshot.capabilities?.recovery_queue;
  const visible = supported ? visibleTasks().filter(canRecover) : [];
  const targets = recoveryTargets(visible);
  const button = $("#recoverBooksButton");
  button.hidden = !visible.length;
  button.disabled = !enabled || !targets.length;
  const checked = recoverySelectionCount();
  const scope = checked ? "已勾选 " + checked + " 本 · 可处理 " + targets.length + " 本" : "列表内 " + targets.length + " 本";
  setText("#recoverBooksButton", "一次性修复 · " + scope);
  $("#recoverySelectionHint").hidden = !visible.length || !checked || !!targets.length;
  for (const action of $$("[data-recover-row]", $("#taskRows"))) action.disabled = !enabled;
  const autoAllowed = automaticRecoveryAllowed(chosenPending().length ? chosenPending() : state.snapshot.pending);
  $("#autoRecoverOption").hidden = !autoAllowed;
  $("#autoRecover").disabled = !enabled || !autoAllowed;
  if (recoverDialog.open) {
    const current = new Set(visible.map(recoveryScope));
    const changed = recoveryPlan.some(task => !current.has(recoveryScope(task)));
    $("#recoveryChanged").hidden = !changed;
    $("#confirmRecoverBooks").disabled = !enabled || changed;
  }
  renderRecoverySummary(enabled);
}

function requestRecovery(taskId) {
  if (!state.online || state.busy) return;
  const visible = visibleTasks().filter(canRecover);
  recoveryPlan = taskId ? visible.filter(task => task.id === taskId) : recoveryTargets(visible);
  if (!recoveryPlan.length) return;
  const count = recoveryPlan.filter(task => task.recovery_action === "repair").length;
  const retries = recoveryPlan.length - count;
  const limit = Number(bookJobs.value) || 1;
  const checked = recoverySelectionCount();
  const scope = checked ? "已勾选 " + checked + " 本，其中当前列表可处理 " + recoveryPlan.length + " 本。" :
    "当前列表可处理 " + recoveryPlan.length + " 本。";
  const actions = [count && "PDF 异常页核查 " + count + " 本", retries && "其他格式重新转换 " + retries + " 本"].filter(Boolean).join("，");
  setText("#recoverBooksTitle", taskId ? (count ? "修复这本书" : "重转这本书") : "一次性修复");
  setText("#recoverBooksScope", taskId ? "只处理下方这本书。" : scope + actions + "。最多同时处理 " + Math.min(limit, recoveryPlan.length) + " 本。");
  $("#recoverBooksList").innerHTML = recoveryPlan.map(task => {
    const repair = pageRepairFor(task);
    const action = isPdfTask(task) ? pageRepairConfirmationScope(repair) : "重新转换这本书";
    return "<li><strong>" + escapeHtml(task.name) + "</strong><span>" + escapeHtml(action) + "</span></li>";
  }).join("");
  $("#recoveryRepairHint").hidden = !count;
  recoveryDialogTaskId = taskId ?? null;
  recoverDialog.returnValue = "";
  recoverDialog.showModal();
  renderRecoveryControls(state.online && !state.busy);
}

$("#recoverBooksButton").addEventListener("click", () => requestRecovery());

recoverDialog.addEventListener("close", () => {
  if (recoverDialog.open || recoverDialog.returnValue === "submit") return;
  const row = recoveryDialogTaskId === null ? null : taskRow(recoveryDialogTaskId);
  const trigger = recoveryDialogTaskId === null ? $("#recoverBooksButton") : row?.querySelector("[data-recover-row]");
  (trigger && !trigger.hidden && !trigger.disabled ? trigger : row || $("#detailHeading")).focus({ preventScroll: true });
});

function submitRecovery(ids) {
  const policy = concurrencyPolicy();
  const requestId = crypto.randomUUID().replaceAll("-", "");
  const payload = {ids, request_id: requestId, book_jobs: policy ? preferredBookJobs(policy) : null,
    retry_after_repair: false};
  $("#detailHeading").focus({ preventScroll: true });
  void mutate(async () => {
    const result = await post("recover-books", payload);
    const accepted = result.batches.flatMap(batch => batch.tasks).filter(task => task.recovery?.request_id === requestId);
    for (const task of accepted) exportChecked.delete(task.id);
    if (state.filter === "review") state.filter = "all";
    sync(result, accepted[0]?.id);
    const skipped = ids.length - accepted.length;
    toast("已加入修复队列 " + accepted.length + " 本，可在「进行中」查看。" + (skipped ? "状态已变化，跳过 " + skipped + " 本。" : ""), skipped > 0);
  });
}

$("#confirmRecoverBooks").addEventListener("click", () => {
  if (!recoverDialog.open || $("#confirmRecoverBooks").disabled || !state.online || state.busy) return;
  const ids = recoveryPlan.map(task => task.id);
  recoverDialog.close("submit");
  submitRecovery(ids);
});

$("#cancelRecovery").addEventListener("click", () => {
  const task = selectedTask();
  if (!recoveryQueued(task) || !["waiting", "retry"].includes(task.recovery.phase) || pageRepairActive(pageRepairFor(task))) return;
  void mutate(async () => {
    const result = await post("cancel-recovery", {ids: [task.id], request_id: task.recovery.request_id});
    sync(result, task.id);
    toast("已撤回这本书的异常处理。");
  });
});

function renderControls() {
  const task = selectedTask();
  const active = activeBatch();
  const waitingBatches = state.snapshot.batches.filter(waitingForDispatch);
  const waitingCount = waitingBatches.reduce((count, batch) => count + batch.tasks.length, 0);
  const enqueue = !!active || waitingCount > 0 || state.tasks.some(recoveryQueued) || state.snapshot.page_repair_active;
  const batch = task?.batch;
  const enabled = state.online && !state.busy;
  const selectedCount = chosenPending().length;
  const pendingCount = state.snapshot.pending.length;
  const selectable = selectableRows();
  const exportCount = chosenExports().length;
  const caps = state.snapshot.capabilities;
  if (caps?.extensions?.length) {
    const acceptValue = [...caps.extensions, ...(caps.extensions.includes(".pdf") ? ["application/pdf"] : []),
      ...(caps.extensions.includes(".epub") ? ["application/epub+zip"] : [])].join(",");
    if ($("#fileInput").accept !== acceptValue) $("#fileInput").accept = acceptValue;
    if (caps.formats?.length) {
      setText("#uploadHint", "支持多选或拖入文件/文件夹（" + caps.formats.map((item) => item.label).join("、") + "）。");
    }
  }
  $("#uploadZone").setAttribute("aria-disabled", String(!enabled));
  $("#fileInput").disabled = !enabled;
  const pathImportAvailable = !offlineFile && state.online && !!caps?.path_import;
  $("#pathImportBar").hidden = !pathImportAvailable;
  const nativePicker = pathImportAvailable && !!caps?.native_picker;
  $("#pickLocalFilesButton").hidden = !nativePicker;
  $("#pickLocalFolderButton").hidden = !nativePicker;
  $("#pickLocalFilesButton").disabled = !enabled;
  $("#pickLocalFolderButton").disabled = !enabled;
  $("#pasteLocalPathButton").disabled = !enabled;
  const checkingPages = state.snapshot.page_repair_active && !caps?.recovery_queue;
  renderRecoveryControls(enabled);
  const startButton = $("#startButton");
  const onlyRecoveries = selectedCount === 0 && (state.filter === "review" || exportChecked.size > 0);
  startButton.disabled = !enabled || !!checkingPages || pendingCount === 0 || onlyRecoveries;
  startButton.title = checkingPages ? "正在核查异常页" : enqueue
    ? "将 " + (selectedCount || pendingCount) + " 个文件加入队列"
    : "提交 " + (selectedCount || pendingCount) + " 个文件";
  setText("#startButton", enqueue ? "加入队列" : "开始转换");
  if (onlyRecoveries) startButton.title = "请勾选待提交文件。异常书目可用「一次性修复」。";
  renderBookConcurrency(!enabled || !!checkingPages || (enqueue && pendingCount === 0 && !state.tasks.some(canRecover)));
  const cancellable = cancellableBatch();
  $("#cancelButton").disabled = !enabled || !cancellable?.can_cancel;
  setText("#cancelButton", waitingForDispatch(cancellable) ? "撤回排队" : "取消批次");
  const recoveryBlocked = recoveryBlockReason();
  renderDetailRecovery(task, recoveryBlocked);
  renderPageRepair(task);
  const resumeBlocked = batchResumeBlockReason(task, recoveryBlocked);
  const resume = $("#resumeButton");
  setIconHidden(resume, !!recoveryHold(task));
  const batchSize = batch?.tasks.length || 0;
  const label = batchSize > 1 ? "续跑整批 · " + batchSize + " 本" : batchSize ? "续跑原任务" : "续跑整批";
  setText("#resumeButton", label);
  if (batchSize > 1) resume.setAttribute("aria-haspopup", "dialog");
  else resume.removeAttribute("aria-haspopup");
  resume.disabled = !!resumeBlocked;
  if (resumeBlocked) resume.title = resumeBlocked;
  else resume.removeAttribute("title");
  setIconLabel(resume, label, batchSize > 1 ? "查看原批次书单并确认续跑" : resumeHint);
  $("#resumeBlockReason").hidden = !batch || !resumeBlocked || recoveryHold(task) || recoveryQueued(task) ||
    (canRecover(task) && !batch.resume_blocked_by_deletion);
  setText("#resumeBlockReason", resumeBlocked);
  $$("[data-resume-row], [data-retry-row]", $("#taskRows")).forEach((button) => {
    button.disabled = !!recoveryBlocked;
    if (recoveryBlocked) button.title = recoveryBlocked;
    else button.removeAttribute("title");
    button.setAttribute("aria-description", recoveryBlocked || button.dataset.retryHint || resumeHint);
  });
  for (const button of $$("[data-page-repair-row]", $("#taskRows"))) {
    const rowTask = state.tasks.find((item) => item.id === button.dataset.pageRepairRow);
    const reason = pageRepairBlockReason(rowTask);
    const label = pageRecoveryUnavailable(rowTask) ? repairUnavailableLabel : reason ? "查看核查状态" : pageRepairAction(pageRepairFor(rowTask));
    if (reason) {
      button.removeAttribute("aria-haspopup");
      button.setAttribute("aria-controls", "pageRepairDetails");
      button.setAttribute("aria-description", reason);
    } else {
      button.setAttribute("aria-haspopup", "dialog");
      button.removeAttribute("aria-controls");
      button.removeAttribute("aria-description");
    }
    setIconLabel(button, label, reason ? label + " · " + reason : label);
  }
  $("#removePendingButton").disabled = !enabled || selectedCount === 0;
  const target = cleanupTarget();
  cleanupButton.disabled = !enabled || !target;
  cleanupButton.title = !target ? "没有可删除的转换文件"
    : target.kind === "selected" ? "删除已勾选的 " + target.tasks.length + " 本转换文件"
    : "删除已通过的 " + target.tasks.length + " 本转换文件";
  $("#selectAll").disabled = !selectable.length;
  $("#selectAll").setAttribute("aria-label", exportAvailable() ? "勾选当前列表中的可操作文件" : "勾选列表中的待提交文件");
  $("#selectAll").checked = !!selectable.length && selectable.every((item) => checkedFor(item).has(item.id));
  $("#selectAll").indeterminate = !$("#selectAll").checked && selectable.some((item) => checkedFor(item).has(item.id));
  $("#exportControl").hidden = !exportAvailable();
  $("#exportButton").disabled = !enabled || !(exportCount || canExportTask(task));
  $("#formatButton").hidden = !state.snapshot.formatting_available;
  $("#formatButton").disabled = !enabled || state.snapshot.formatting_active || !(exportCount || canExportTask(task));
  const checkedCount = chosenNonPending().length;
  setText("#exportCount", checkedCount ? "已选 " + checkedCount + " 本" : "");
  $("#openNewWindowButton").disabled = !state.online || !canPreview(task);
  $("#downloadZipButton").disabled = !state.online || !canPreview(task);
  setText("#zipLabel", task?.reader_revision ? "下载通过版 ZIP" : "下载 ZIP");
  if (task?.reader_revision) setText("#resultNote", "结果目录和批量导出使用通过版。");
  else if (!offlineFile) setText("#resultNote", exportAvailable()
    ? "勾选已验收的电子书，即可从列表批量导出。" : "独立验收通过后即可预览 Markdown 和导出读者 ZIP。");
  $("#openDirectoryButton").disabled = !canOpenDirectory(task);
  if (cleanupDialog.open) renderCleanupDialog();
  if (deleteBookDialog.open) renderDeletionDialog();
  if (retryBookDialog.open) renderBookRetryDialog();
  if (resumeBatchDialog.open) renderBatchResumeDialog();
  if (pageRepairDialog.open) renderPageRepairDialog();
  if (settingsDialog.open) renderSettingsRuntime();
  $$("[data-open-folder]", $("#taskRows")).forEach((button) => { button.disabled = !enabled; });
  $$("[data-restore-hidden]", $("#taskRows")).forEach((button) => { button.disabled = !enabled; });
  $$("[data-delete-book]", $("#taskRows")).forEach((button) => { button.disabled = state.busy; });
  $("#connectionStatus").dataset.online = String(state.online);
  setText("#connectionStatus", offlineFile ? "样例演示" : state.online ? "本机服务已连接" : state.connecting ? "连接本机服务…" : "本机服务未连接");
  $("#connectionNotice").hidden = state.online || state.connecting;
  if (offlineFile) {
    setText("#connectionNotice", "点击样例行的垃圾桶可查看删除操作。");
  } else if (!state.online) {
    setText("#connectionNotice", state.tasks.length ? "连接已中断，当前显示上一次成功读取的状态。页面会自动重连。" :
      "在项目根目录运行 " + launchCommand + "，再打开终端显示的本机地址。");
  }
  const displayedBatch = active || waitingBatches[0] || batch;
  const repairNote = state.snapshot.page_repair_active && !pageRepairActive(pageRepairFor(task)) ? "有异常页处理正在进行" : "";
  if (displayedBatch) {
    const passed = displayedBatch.tasks.filter((item) => item.status === "passed").length;
    const repairedBatchPassed = displayedBatch.status === "needs-review" && passed === displayedBatch.tasks.length &&
      displayedBatch.tasks.some((item) => pageRepairFor(item)?.status === "passed");
    const batchPhase = displayedBatch.phase;
    const repeatedPhase = terminalStatuses.has(displayedBatch.status) && (batchPhase === displayedBatch.status || batchPhase === "finished");
    const phase = repeatedPhase ? "" : phases[batchPhase] || batchPhase;
    const waiting = pendingCount ? " · 另有 " + pendingCount + " 本待提交" : "";
    const resumeNote = displayedBatch.resume_blocked_by_deletion ? "原批次无法续跑" : "";
    const isCurrent = active || waitingForDispatch(displayedBatch);
    const supersededCount = displayedBatch.tasks.filter((item) => item.superseded_by).length;
    const historyNote = !isCurrent && supersededCount ? supersededCount + " 本已有后续尝试，当前结果见任务列表" : "";
    const batchLabel = (isCurrent ? "当前批次" : historyNote ? "原批次记录" : "所选批次") + " " +
      (repairedBatchPassed ? "通过" : statusText(displayedBatch.status));
    const concurrency = state.online ? batchConcurrencyText(active?.concurrency) : "";
    const runningTask = active?.tasks?.find((item) => item.status === "running" || item.status === "awaiting-validation");
    const liveSummary = runningTask ? taskProgressSummary(runningTask) : "";
    const liveNote = liveSummary && (runningTask.substage || isCount(runningTask.eta_seconds) || isCount(runningTask.estimated_pages))
      ? "正在处理《" + runningTask.name + "》：" + liveSummary : "";
    const queuedNote = waitingCount ? "待派发 " + waitingCount + " 本" : "";
    const batchCounts = displayedBatch.tasks.some(pageRepairInProgress) ? "原批次验收通过 " + passed + " 本，共 " + displayedBatch.tasks.length + " 本" :
      "通过 " + passed + " / " + displayedBatch.tasks.length + " 本";
    setText("#queueStatus", [batchLabel, batchCounts, historyNote,
      concurrency, queuedNote, phase,
      displayedBatch.reason, resumeNote, liveNote, repairNote].filter(Boolean).join(" · ") + waiting);
  } else {
    const pendingNote = pendingCount ? (selectedCount ? "将提交已勾选的 " + selectedCount + " 本。" : "待提交 " + pendingCount + " 本。") : "选择电子书后即可提交。";
    setText("#queueStatus", [pendingNote, repairNote].filter(Boolean).join(" "));
  }
}

const taskRow = (id) => $("[data-row-id=" + CSS.escape(id) + "]");

function preserveRowFocus(updateRows) {
  const focus = document.activeElement;
  const row = focus?.closest("[data-row-id]");
  const selector = row && ["[data-select-id]", "[data-resume-row]", "[data-retry-row]",
    "[data-page-repair-row]", "[data-recover-row]", "[data-restore-hidden]", "[data-download-row]",
    "[data-open-folder]", "[data-delete-book]"].find((item) => focus.matches(item));
  updateRows();
  if (!row) return;
  const replacement = taskRow(row.dataset.rowId);
  const control = selector && replacement?.querySelector(selector + ":not(:disabled)");
  (control || replacement || $("#uploadZone")).focus({ preventScroll: true });
}

function rowIconTooltip(controlClass, button, label = "") {
  return '<div class="icon-tooltip action-tooltip ' + controlClass + '">' + button +
    '<span class="icon-tooltip-label" aria-hidden="true">' + escapeHtml(label) + '</span></div>';
}

function rowFailureReason(task) {
  const missingImage = isPdfTask(task) && task.reason?.match(/Missing materialized HTML image:[ \t]*([^\r\n]+)/);
  return missingImage ? "MinerU 输出缺少图片 " + missingImage[1].trim() : task.reason;
}

function attemptSummary(task) {
  const counts = task.attempt_counts;
  if (!counts) return "";
  const parts = ["转换 " + counts.converted + " 次"];
  if (counts.failed) parts.push("失败 " + counts.failed + " 次");
  if (counts.revalidated) parts.push("复验原包 " + counts.revalidated + " 次");
  return parts.join(" · ");
}

function conversionAttemptStatus(task) {
  if (conversionSubmitted(task)) return "已提交 · 等待转换";
  if (task.status === "running" || task.status === "awaiting-validation") return statusText(task.status);
  if (resultStatuses.has(task.status)) return "本次转换已结束 · " + statusText(task.status);
  return terminalStatuses.has(task.status) ? statusText(task.status) : null;
}

function emptyTaskMessage() {
  if (state.search) return "<strong>没有找到匹配的任务</strong>可调整筛选或搜索条件。";
  if (state.filter === "review") {
    const active = state.tasks.filter(task => task.recovery && taskGroup(task) === "processing");
    const note = active.length ? active.length + " 本已提交修复，可在「进行中」查看进度。" : "";
    return "<strong>当前没有待处理的异常</strong>" + note;
  }
  return state.tasks.length ? "<strong>当前筛选下暂无任务</strong>可调整筛选或搜索条件。" : "<strong>暂无任务</strong>";
}

function renderRows() {
  const tasks = visibleTasks();
  const counts = { all: 0, pending: 0, processing: 0, completed: 0, review: 0, hidden: 0 };
  state.tasks.forEach((task) => { counts[taskGroup(task)]++; });
  counts.all = state.tasks.length - counts.hidden;
  $$('[data-filter]').forEach((button) => {
    const key = button.dataset.filter;
    button.setAttribute("aria-pressed", String(state.filter === key));
    button.textContent = filters[key] + " " + counts[key];
    if (key === "hidden") button.hidden = !counts[key] && state.filter !== key;
  });
  setText("#navTaskCount", String(counts.all));
  preserveRowFocus(() => {
    $("#taskRows").innerHTML = tasks.length ? tasks.map((task) => {
      const id = escapeHtml(task.id), name = escapeHtml(task.name);
      const selected = state.selected === task.id;
      const duration = taskElapsed(task);
      const elapsed = duration ? '<time datetime="PT' + task.elapsed_seconds + 'S">' + duration + '</time>' : '—';
      const [, completed, completedIso] = eventField("完成时间", completionTime(task));
      const completion = completedIso ? '<span class="completion-label">完成时间</span><time datetime="' +
        escapeHtml(completedIso) + '">' + escapeHtml(completed) + '</time>' : '—';
      const check = canSelectTask(task) ? '<input type="checkbox" data-select-id="' + id + '" aria-label="勾选 ' + name + '"' + (checkedFor(task).has(task.id) ? " checked" : "") + ">" : "";
      const folder = !offlineFile && hasResultDirectory(task) ? '<button type="button" class="row-icon folder-action" data-open-folder="' + id +
        '" title="打开结果目录" aria-label="打开 ' + name + ' 的结果目录"' + (canOpenDirectory(task) ? '' : ' disabled') + '>' + icon("folder", 17) + '</button>' : '';
      const cleanupLabel = task.status === "cleanup-pending" ? "重试删除" : "删除";
      const ready = !deletionBlockReason(task);
      const pending = task.status === "pending";
      const deleteTitle = !ready ? "查看暂不可删除的原因" : offlineFile ? "移除样例记录" : pending ? "移除待提交文件" : cleanupLabel + "转换文件";
      const deleteLabel = !ready ? "查看 " + name + " 暂不可删除的原因" : offlineFile ? "移除 " + name + " 的样例记录" :
        pending ? "移除待提交文件 " + name : cleanupLabel + " " + name + " 的转换文件";
      const remove = '<button type="button" class="row-icon delete-action" data-delete-book="' + id + '" data-delete-ready="' + ready +
        '" title="' + deleteTitle + '" aria-haspopup="dialog" aria-label="' + deleteLabel + '"' + (state.busy ? ' disabled' : '') + '>' + icon("trash", 18) + '</button>';
      const group = taskGroup(task);
      const review = group === "review";
      const repair = pageRepairFor(task);
      const repairingPages = pageRepairInProgress(task);
      const activeRunning = task.status === "running" || task.status === "awaiting-validation";
      const progressClass = task.status === "passed" ? " progress-accepted"
        : repairingPages ? " progress-active"
        : review ? " progress-review"
        : activeRunning ? (" progress-active" + (taskProgressFraction(task) > 0 ? "" : " progress-indeterminate"))
        : "";
      const progressHint = repairingPages && hasRepairTargetPages(repair) ? pageRepairProgress(repair) : activeRunning ? taskProgressSummary(task) : "";
      const progressTitle = progressHint ? ' title="' + escapeHtml(progressHint) + '"' : "";
      const formatStatus = task.formatting?.status;
      const formatLabel = formatLabels[formatStatus];
      const repairStatus = repair && !["ready", "passed"].includes(repair.status) ? pageRepairLabels[repair.status] : "";
      const unavailable = pageRecoveryUnavailable(task);
      const recoverable = canRecover(task);
      const recovery = recoveryAction(task);
      const recoveryReason = state.online && taskRecoveryWaiting(task) ? recoveryWaitingNote(task) : "";
      const recoveryNoteText = recoveryTaskNote(task);
      const hold = recoveryHold(task);
      const holdNote = hold ? [recoveryNoteText, hold.reason].filter(Boolean).join(" · ") : "";
      const pauseReason = pageRepairPauseReason(repair);
      const pauseNote = pauseReason && [repairStatus, pauseReason].join(" · ");
      const description = [taskStatusLabel(task), repairStatus, pauseReason, formatLabel, recoveryReason, holdNote || recoveryNoteText,
        hold?.next_step && "下一步 · " + hold.next_step].filter(Boolean).join(" · ");
      const noteText = pauseNote || holdNote || formatLabel || recoveryNoteText || (repairStatus && !unavailable ? repairStatus : review ? rowFailureReason(task) :
        isPdfTask(task) && retryOrigin(task) && group === "processing" ? "整本重转 · 本次进度" : "");
      const summary = escapeHtml([noteText, recoveryReason].filter(Boolean).join(" · "));
      const noteStyle = hold ? ' row-hold-note"' : formatLabel ? ' format-status" data-status="' + escapeHtml(formatStatus) + '"' : '"';
      const note = summary ? '<span class="row-file-note' + noteStyle + ' title="' + summary + '">' + summary + '</span>' : '';
      let recoveryButton = "";
      if (recoverable) {
        const repairPages = isPdfTask(task);
        const label = repairPages ? pageRepairAction(repair) : "重新转换这本书";
        const style = repairPages ? "page-repair-action" : "recovery-action";
        recoveryButton = rowIconTooltip("recovery-tooltip", '<button type="button" class="row-icon ' + style +
          '" data-recover-row="' + id + '" aria-haspopup="dialog" aria-label="' + label + ' ' + name + '">' +
          icon(repairPages ? "pageRepair" : "refresh", 17) + '</button>', label);
      } else if (recovery === "retry" && !isPdfTask(task)) {
        recoveryButton = rowIconTooltip("recovery-tooltip", '<button type="button" class="row-icon recovery-action" data-retry-row="' + id +
          '" data-retry-hint="' + bookRetryHint(task) + '" aria-label="重新转换 ' + name + '">' +
          icon("refresh", 17) + '</button>', "重新转换这本书");
      } else if (recovery === "resume" || (recovery === "retry" && isPdfTask(task) && canResumeOriginalTask(task))) {
        recoveryButton = rowIconTooltip("recovery-tooltip", '<button type="button" class="row-icon recovery-action" data-resume-row="' + id +
          '" aria-label="续跑原任务 ' + name + '">' + icon("play", 17) + '</button>', "续跑原任务");
      }
      const repairAction = !hold && !recoverable && (unavailable || pageRepairActive(repair) ||
        (!recoveryQueued(task) && hasRepairTargetPages(repair) && repair.status !== "passed")) ? rowIconTooltip("",
        '<button type="button" class="row-icon' + (unavailable ? '' : ' page-repair-action') + '" data-page-repair-row="' + id + '">' +
        icon(unavailable ? "info" : "pageRepair", 17) + '</button>') : '';
      const restore = group === "hidden" ? rowIconTooltip("",
        '<button type="button" class="row-icon recovery-action" data-restore-hidden="' + id +
        '" aria-label="恢复显示">' + icon("eye", 17) + '</button>', "恢复显示") : '';
      const download = state.online && group === "hidden" && canPreview(task) ? rowIconTooltip("",
        '<button type="button" class="row-icon" data-download-row="' + id + '" aria-label="下载通过版 ZIP">' +
        icon("download", 17) + '</button>', "下载通过版 ZIP") : '';
      return '<div class="task-row' + (selected ? ' is-active' : '') + '" data-row-id="' + id + '" tabindex="0" role="group" aria-controls="detailCard" aria-label="' + name + '" aria-description="' + escapeHtml(description) + '">' +
        '<div class="cell check-cell">' + check + '</div><div class="cell file-cell">' + fileBadge(task) + '<div class="row-file-text"><div class="row-file-title"><strong class="file-name" title="' + name + '">' + name + '</strong>' + (task.status === "passed" ? acceptedIcon() : "") + '</div>' + note + '</div></div>' +
        '<div class="cell progress-cell' + progressClass + '"' + progressTitle + '>' + pageProgress(task) + '</div>' +
        '<div class="cell elapsed-cell">' + elapsed + '</div>' +
        '<div class="cell completion-cell' + (completedIso ? '' : ' is-unknown') + '">' + completion + '</div>' +
        '<div class="cell row-actions">' + recoveryButton + repairAction + restore + download + folder + remove + '</div></div>';
    }).join("") : '<div class="empty-state"><div>' + emptyTaskMessage() + '</div></div>';
  });
}

function renderDetails() {
  const task = selectedTask();
  const fields = $("#detailFields");
  fields.hidden = !task;
  setText("#outputHeading", task?.reader_revision ? "通过版与历史报告" : "输出文件");
  if (!task) {
    $("#detailFile").innerHTML = '<p class="card-note">选择文件查看详情。</p>';
    fields.replaceChildren();
    $("#outputList").innerHTML = '<p class="card-note">暂无输出。</p>';
    setText("#outputCount", "");
    return;
  }
  const stage = taskStage(task);
  const sub = task.status === "running" || task.status === "awaiting-validation" ? formatSubstage(task.substage) : null;
  const est = task.status === "running" && isCount(task.estimated_pages) && isCount(task.pages) && task.pages > 0 &&
    task.estimated_pages !== task.processed_pages
    ? "约 " + task.estimated_pages + " / " + task.pages + " " + unitLabel(task) : null;
  const eta = task.status === "running" ? formatEta(task.eta_seconds) : null;
  const sourceModeLabel = task.source_mode === "reference"
    ? "本机路径直引（零复制）"
    : task.source_mode === "copy"
      ? (task.source_reclaimed ? "拖拽上传（过验已释放源副本）" : "工作台导入副本")
      : null;
  const previous = task.previousAttempts?.[0];
  const attemptCount = task.conversion_attempt_count;
  const hasAttemptCount = isCount(attemptCount) && attemptCount > 0;
  const hold = recoveryHold(task);
  const details = [
    ["文件格式", fileFormatInfo(task).label],
    ["来源方式", sourceModeLabel],
    ["原文件路径", task.source_mode === "reference" ? task.source_path : null],
    ["转换引擎", task.adapter],
    ["转换尝试次数", hasAttemptCount ? attemptCount + " 次" : null],
    ["本次转换", hasAttemptCount ? conversionAttemptStatus(task) : null],
    ["来源修复", task.replaces_source_of ? "已补齐原 EPUB 缺失的图片并重新验收。" : null],
    ["尝试记录", retryOrigin(task) ? "整本重转" : null],
    ["上次结果", previous && [statusText(previous.status), parsedPageCount(previous)].filter(Boolean).join(" · ")],
    ["本批记录", attemptSummary(task)],
    ["异常处理", recoveryTaskNote(task)],
    ["暂停原因", hold?.reason],
    ["下一步", hold?.next_step],
    ["解析范围", isPdfTask(task) && task.status === "needs-review" && task.report && parsedPageCount(task) && task.processed_pages === task.pages
      ? "整本已解析，验收仍待复核" : null],
    [state.online || offlineFile ? "当前阶段" : "上次阶段", stage || (state.online ? null : statusText(task.status))],
    ["当前步骤", sub],
    ["推算进度", est],
    ["预计剩余", eta],
    eventField("页数检查点", task.checkpoint_at),
    ...taskTimes(task),
    eventField("加入时间", task.imported_at),
    ["来源指纹", task.sha256],
    ["任务 ID", task.id], ["批次 ID", task.batch?.id], ["Run ID", task.batch?.run_id],
    ["结果目录", task.package_path], ["状态说明", task.reason],
    ["格式化", formatLabels[task.formatting?.status]], ["格式化说明", task.formatting?.message]
  ];
  const name = escapeHtml(task.name);
  const status = task.status === "passed" ? acceptedIcon() : statusBadge(task);
  $("#detailFile").innerHTML = '<div class="detail-file">' + fileBadge(task) + '<div class="detail-file-text"><div class="detail-file-title"><strong title="' + name + '">' + name + '</strong>' + status + '</div><span class="detail-file-size">' + formatBytes(task.size) + '</span></div></div>';
  const expanded = fields.dataset.taskId === task.id && $("details[open]", fields);
  fields.dataset.taskId = task.id;
  fields.innerHTML = details.filter(([, value]) => value !== null && value !== undefined && value !== "").map(([label, value, datetime]) => {
    if (label === "状态说明" && rowFailureReason(task) !== task.reason) {
      return '<dt>' + label + '</dt><dd>' + escapeHtml(rowFailureReason(task)) + '<details' + (expanded ? ' open' : '') +
        '><summary>查看原始错误</summary>' + escapeHtml(value) + '</details></dd>';
    }
    const content = datetime ? '<time datetime="' + escapeHtml(datetime) + '">' + escapeHtml(value) + '</time>' : escapeHtml(value);
    return '<dt>' + label + '</dt><dd>' + content + '</dd>';
  }).join("");
  const outputs = [];
  if (canPreview(task)) outputs.push(["fileText", "index.md", task.reader_revision?.status === "available" ? "通过版 Markdown" : "读者 Markdown", "markdown"]);
  if (pageRepairFor(task)?.status === "passed") {
    outputs.push(["fileText", task.reader_revision ? "通过版 · 独立验收通过" : "validation-result.json", "修复后独立验收报告", "page-repair-report"]);
  }
  if (canPreview(task) && task.asset_count > 0) outputs.push(["folder", "引用资产", task.asset_count + (exportAvailable() ? " 个文件，随完整书导出" : " 个文件，随 ZIP 导出")]);
  if (task.report) outputs.push(["fileText", task.reader_revision ? "历史 · 修复前" : "validation-result.json", pageRepairFor(task) ? "原独立验收报告" : "独立验收报告", "report"]);
  if (task.previous_page_repair_id) {
    outputs.push(["fileText", "历史 · 同范围核查", "历史异常页核查报告", "page-repair-report", {id: task.previous_page_repair_id}]);
  }
  pageRepairFor(task)?.history?.forEach(({id}) => {
    outputs.push(["fileText", "历史 · 同范围核查", "历史异常页核查报告", "page-repair-report/" + encodeURIComponent(id)]);
  });
  task.previousAttempts?.forEach((attempt, index) => {
    if (attempt.status === "cleanup-pending") {
      outputs.push(["trash", "历史尝试待清理", "重试清理此历史尝试", "historical-cleanup", attempt]);
      return;
    }
    if (!attempt.report) return;
    if (task.replaces_source_of) {
      const label = index ? "修复前更早的验收报告" : "补图前验收报告";
      outputs.push(["fileText", "补图前 · " + statusText(attempt.status), label, "report", attempt]);
      return;
    }
    const label = index ? "更早的" : "上次";
    outputs.push(["fileText", "重转前 · " + statusText(attempt.status), label + "独立验收报告", "report", attempt]);
  });
  if (task.formatting?.run) outputs.push(["folder", "格式化结果", "副本与校验报告", "formatted"]);
  setText("#outputCount", outputs.length ? "（" + outputs.length + "）" : "");
  $("#outputList").innerHTML = outputs.length ? outputs.map(([glyph, name, note, kind, sourceTask = task]) => {
    let link = "";
    if (kind === "formatted" && state.online) {
      link = '<button class="output-open" type="button" data-open-formatted aria-label="打开格式化结果目录" title="打开格式化结果目录">' + icon("folder", 15) + '</button>';
    } else if (kind === "historical-cleanup") {
      if (state.online) link = '<button class="output-open" type="button" data-cleanup-history="' + escapeHtml(sourceTask.id) +
        '" aria-label="重试清理此历史尝试" title="重试清理此历史尝试">' + icon("trash", 15) + '</button>';
    } else if (kind && state.online) {
      link = '<a class="output-open" href="' + escapeHtml(taskUrl(sourceTask, kind)) + '" target="_blank" rel="noopener" aria-label="打开' + note + '">' + icon("external", 15) + '</a>';
    }
    return '<div class="output-item"><span class="output-icon">' + icon(glyph, 17) + '</span><span class="output-text"><strong>' + name + '</strong><span>' + note + '</span></span>' + link + '</div>';
  }).join("") : '<p class="card-note">暂无输出。</p>';
}

function safeAssetUrl(readerUrl, path) {
  try {
    const cleaned = path.trim().replace(/\s+(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\s*$/, "").replace(/^<|>$/g, "");
    const parts = cleaned.split("/").map(decodeURIComponent);
    if (parts.some((part) => !part || part === "." || part === ".." || /[\\/\x00-\x1f]/.test(part))) return null;
    if (!/\.(apng|avif|bmp|gif|ico|jpe?g|png|svg|tiff?|webp)$/i.test(parts.at(-1))) return null;
    return readerUrl + "asset/" + parts.map(encodeURIComponent).join("/");
  } catch { return null; }
}

function markdownToHtml(markdown, readerUrl) {
  const inline = (source) => escapeHtml(source)
    .replace(/\x60([^\x60]+)\x60|\\\\|\\([.:-])/g, (match, code, punctuation) => {
      if (code) return "<code>" + code + "</code>";
      return punctuation ?? match;
    })
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
  const blocks = [];
  const lists = [];
  let fence = null;
  const closeList = (indent = -1) => {
    while (lists.length && lists.at(-1).indent > indent) blocks.push("</li></" + lists.pop().tag + ">");
  };
  const tableRow = (line) => {
    const cells = line.trim().split(/(?<!\\)\|/);
    if (cells.length < 2) return null;
    if (cells[0] === "") cells.shift();
    if (cells.at(-1) === "") cells.pop();
    return cells.map(cell => cell.trim().replace(/\\\|/g, "|"));
  };
  const lines = markdown.split(/\r?\n/);
  for (let index = 0; index < lines.length; index++) {
    const rawLine = lines[index];
    const line = rawLine.trimEnd();
    const marker = line.match(/^\s*(\x60{3,}|~{3,})/);
    if (marker && (!fence || line.trim() === fence)) {
      closeList();
      blocks.push(fence ? "</code></pre>" : "<pre><code>");
      fence = fence ? null : marker[1];
      continue;
    }
    if (fence) { blocks.push(escapeHtml(rawLine) + "\n"); continue; }
    if (!line.trim()) continue;
    const bullet = line.match(/^(\s*)(?:[-*+] |(\d+)[.)] )(.+)/);
    if (bullet) {
      const indent = bullet[1].length;
      const tag = bullet[2] ? "ol" : "ul";
      closeList(indent);
      if (lists.at(-1)?.indent === indent && lists.at(-1).tag !== tag) closeList(indent - 1);
      if (lists.at(-1)?.indent === indent) blocks.push("</li>");
      else {
        lists.push({indent, tag});
        blocks.push("<" + tag + ">");
      }
      blocks.push("<li>" + inline(bullet[3]));
      continue;
    }
    // Indented continuation paragraphs belong to the enclosing list item.
    closeList(line.length - line.trimStart().length - 1);
    const header = tableRow(line);
    const divider = header && index + 1 < lines.length ? tableRow(lines[index + 1]) : null;
    if (divider?.length && divider.length === header.length && divider.every(cell => /^:?-+:?$/.test(cell))) {
      blocks.push('<div class="markdown-table"><table><thead><tr>',
        header.map(cell => '<th scope="col">' + inline(cell) + '</th>').join(""), "</tr></thead><tbody>");
      index++;
      while (index + 1 < lines.length) {
        const cells = tableRow(lines[index + 1]);
        if (!cells) break;
        blocks.push("<tr>", header.map((_, col) => "<td>" + inline(cells[col] ?? "") + "</td>").join(""), "</tr>");
        index++;
      }
      blocks.push("</tbody></table></div>");
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    const image = line.match(/^\s*!\[([^\]]*)\]\((.*)\)\s*$/);
    const imageUrl = image && safeAssetUrl(readerUrl, image[2]);
    if (heading) {
      const tag = "h" + heading[1].length;
      blocks.push("<" + tag + ">" + inline(heading[2]) + "</" + tag + ">");
    } else if (imageUrl) {
      blocks.push('<p><img loading="lazy" src="' + escapeHtml(imageUrl) + '" alt="' + escapeHtml(image[1]) + '"></p>');
    } else if (line.startsWith(">")) {
      blocks.push("<blockquote>" + inline(line.slice(1).trimStart()) + "</blockquote>");
    } else {
      blocks.push("<p>" + inline(line) + "</p>");
    }
  }
  closeList();
  if (fence) blocks.push("</code></pre>");
  return blocks.join("");
}

function selectRevision(taskId) {
  state.revisionTask = taskId;
  const url = new URL(location.href);
  url.hash = taskId ? new URLSearchParams({revision: taskId}).toString() : "";
  history.replaceState(null, "", url);
}

function revisionUrl(task) {
  return taskUrl(task, "revision/" + task.reader_revision.sha256 + "/");
}

function readerUrl(task) {
  return state.revisionTask === task.id && task.reader_revision?.status === "available"
    ? revisionUrl(task) : taskUrl(task, "");
}

function renderReaderVersions(task) {
  const requested = state.revisionTask && state.revisionTask === task?.id;
  const revision = state.online && canPreview(task) && task.reader_revision;
  const available = revision?.status === "available";
  const revised = available && !!requested;
  $("#readerVersions").hidden = !state.online || !canPreview(task) || (!revision && !requested);
  $("#readerActions").hidden = !available;
  $("#openRevision").hidden = !available;
  $("#showBaseline").setAttribute("aria-pressed", String(!revised));
  $("#showRevision").setAttribute("aria-pressed", String(revised));
  if (available) {
    $("#downloadRevision").href = revisionUrl(task) + "zip";
    $("#revisionReport").href = revisionUrl(task) + "report";
    setText("#revisionNotice", "修订稿已按原 PDF 核验" + revision.summary + "。整本独立验收对应通过版。");
  } else {
    $("#downloadRevision").removeAttribute("href");
    $("#revisionReport").removeAttribute("href");
    setText("#revisionNotice", $("#readerVersions").hidden ? "" : "修订稿暂不可用，当前显示通过版。");
  }
}

const readerDialog = $("#readerDialog");
const readerButton = $("#openReader");
let readerLoadedKey = null;
let readerScroll = 0;
let inlineScroll = 0;

function renderReaderQuickActions(task, key) {
  if (!readerButton) return;
  $("#readerQuickActions").hidden = !key;
  readerButton.disabled = !key || readerLoadedKey !== key;
  if (key) {
    setText("#previewBookName", task.name);
    $("#previewBookName").title = task.name;
  }
}

function readerHeadings() {
  return $$("h1, h2, h3, h4, h5, h6", $("#markdownPreview"));
}

readerButton?.addEventListener("click", () => {
  const task = selectedTask();
  if (readerButton.disabled || !canPreview(task) || readerDialog.open) return;
  const previewBody = $("#previewBody");
  const select = $("#readerChapter");
  const headings = readerHeadings();
  const options = document.createDocumentFragment();
  options.append(new Option("从头阅读", "top", true, true));
  headings.forEach((heading, index) => options.append(
    new Option((index + 1) + ". " + heading.textContent.trim(), String(index))));
  select.replaceChildren(options);
  $("#readerJump").hidden = !headings.length;
  const revision = state.revisionTask === task.id && task.reader_revision?.status === "available";
  const title = task.name + (revision ? " · 修订稿" : "");
  setText("#readerTitle", title);
  $("#readerTitle").title = title;
  $("#readerDownloadStatus").hidden = true;
  inlineScroll = previewBody.scrollTop;
  $("#readerDownloadSlot").append($("#downloadZipButton"));
  readerDialog.append(previewBody);
  readerDialog.showModal();
  renderView();
  previewBody.scrollTop = readerScroll;
});

$("#readerChapter")?.addEventListener("change", (event) => {
  const body = $("#previewBody");
  const heading = readerHeadings()[event.target.value];
  body.scrollTop = heading ? body.scrollTop + heading.getBoundingClientRect().top - body.getBoundingClientRect().top - 12 : 0;
});

readerDialog?.addEventListener("close", () => {
  const body = $("#previewBody");
  readerScroll = readerLoadedKey ? body.scrollTop : 0;
  $("#previewCard").append(body);
  $("#readerQuickActions").append($("#downloadZipButton"));
  renderView();
  body.scrollTop = readerLoadedKey ? inlineScroll : 0;
  (readerButton.disabled ? $("#detailHeading") : readerButton).focus({preventScroll: true});
});

function renderView() {
  const task = selectedTask();
  const hasContent = canPreview(task);
  const view = readerDialog?.open ? "preview" : state.view;
  $("#markdownPreview").hidden = view !== "preview" && !!hasContent;
  $("#markdownSource").hidden = view !== "source" || !hasContent;
  $$('[data-view]').forEach((button) => {
    button.disabled = !hasContent;
    button.setAttribute("aria-pressed", String((hasContent ? state.view : "preview") === button.dataset.view));
  });
}

function previewMessage(message) {
  $("#markdownPreview").innerHTML = '<p class="preview-empty">' + escapeHtml(message) + '</p>';
  setText("#markdownSource", message);
}

async function renderPreview() {
  renderView();
  const task = selectedTask();
  renderReaderVersions(task);
  const available = canPreview(task) && (state.online || offlineFile);
  const key = available ? readerUrl(task) : null;
  renderReaderQuickActions(task, key);
  if (key === state.previewKey && key) return;
  state.previewKey = key;
  readerLoadedKey = null;
  readerScroll = 0;
  readerDialog?.close();
  if (!available) {
    if (state.online && recoveryHold(task)) {
      previewMessage("已暂停重试。请按「文件详情」中的下一步排查。" + (task.report ? "可在「输出文件」查看验收报告。" : ""));
      return;
    }
    if (state.online && canRecover(task)) {
      const action = isPdfTask(task) ? "点修复图标核查异常页" : "点重新转换图标重试这本书";
      previewMessage("在「异常」列表中" + action + "。" + (task.report ? "可在「输出文件」查看验收报告。" : ""));
      return;
    }
    if (state.online && recoveryQueued(task)) {
      previewMessage(recoveryTaskNote(task) || pageRepairLabels[pageRepairFor(task)?.status] || "正在修复。");
      return;
    }
    if (state.online && pageRecoveryUnavailable(task)) {
      previewMessage("请在「文件详情」查看异常页无法处理的原因。" + (task.report ? "在「输出文件」打开独立验收报告，查看异常详情。" : ""));
      return;
    }
    const unavailable = state.online && task?.report && resultStatuses.has(task.status) && task.status !== "passed";
    previewMessage(unavailable ? "在「输出文件」打开独立验收报告，查看异常详情。" :
      state.online || offlineFile ? "独立验收通过后可预览 Markdown。" : "连接本机服务后可预览 Markdown。");
    return;
  }
  const selection = ++previewRequest;
  previewMessage("正在读取 Markdown…");
  try {
    const markdown = offlineFile ? demoMarkdown : await request(key + "markdown", {}, "text");
    if (selection !== previewRequest || state.previewKey !== key) return;
    $("#markdownPreview").innerHTML = markdownToHtml(markdown, key);
    setText("#markdownSource", markdown);
    $("#previewBody").scrollTop = 0;
    readerLoadedKey = key;
    renderReaderQuickActions(task, key);
  } catch (error) {
    if (selection !== previewRequest || state.previewKey !== key) return;
    if (state.revisionTask === task.id && task.reader_revision?.status === "available") {
      selectRevision(null);
      toast("修订稿暂不可用，已切回通过版。", true);
      return renderPreview();
    }
    previewMessage(error.message);
  }
}
let previewRequest = 0;

function render() {
  if (state.online && state.revisionTask && state.revisionTask !== state.selected) selectRevision(null);
  renderRows();
  renderControls();
  renderDetails();
  void renderPreview();
}

function currentTasks(snapshot) {
  const tasks = snapshot.pending.map(task => ({...task, status: "pending"}));
  const previousBySuccessor = new Map();
  for (const batch of snapshot.batches) {
    for (const task of batch.tasks) {
      if (task.superseded_by) previousBySuccessor.set(task.superseded_by, {...task, batch});
      else tasks.push({...task, batch});
    }
  }
  // The service links surviving attempts even when an intermediate run was deleted.
  for (const task of tasks) {
    let current = task;
    let previous = previousBySuccessor.get(current.id);
    const visited = new Set([task.id]);
    while (previous && !visited.has(previous.id) &&
        (previous.sha256 === current.sha256 || current.replaces_source_of === previous.id)) {
      task.previousAttempts ??= [];
      task.previousAttempts.push(previous);
      visited.add(previous.id);
      current = previous;
      previous = previousBySuccessor.get(current.id);
    }
  }
  return tasks;
}

function sync(snapshot, preferredId) {
  const refresh = JSON.stringify(snapshot) !== JSON.stringify(state.snapshot) || !state.online;
  const previousTask = selectedTask();
  const previousRepair = pageRepairFor(previousTask);
  state.snapshot = snapshot;
  state.online = !offlineFile;
  state.connecting = false;
  if (!refresh && !preferredId) return;
  state.tasks = currentTasks(snapshot);
  for (const id of stopRequested) {
    if (!pageRepairActive(pageRepairFor(state.tasks.find(task => task.id === id)))) stopRequested.delete(id);
  }
  const staged = new Set(snapshot.pending.map((item) => item.id));
  state.checked = new Set([...state.checked].filter((id) => staged.has(id)));
  const selectableNonPending = new Set(state.tasks.filter(canSelectNonPending).map((item) => item.id));
  for (const id of exportChecked) if (!selectableNonPending.has(id)) exportChecked.delete(id);
  const successor = previousTask && state.tasks.find(task => task.previousAttempts?.some(item => item.id === previousTask.id));
  if (!previousTask && state.revisionTask) {
    const linked = state.tasks.find(task => task.id === state.revisionTask && canPreview(task));
    if (linked) {
      state.filter = taskGroup(linked);
      preferredId = linked.id;
    }
  }
  if (successor && state.filter === "review") state.filter = "all";
  preferredId ||= successor?.id;
  const preferred = preferredId && state.tasks.find((task) => task.id === preferredId || task.batch?.id === preferredId);
  const selectable = (item) => item && (taskGroup(item) !== "hidden" || state.filter === "hidden");
  state.selected = (selectable(preferred) ? preferred.id : null) ||
    (selectable(selectedTask()) ? state.selected : null) || state.tasks.find(selectable)?.id || null;
  const current = selectedTask();
  if (state.filter === "review" && current?.id === previousTask?.id && previousRepair && previousRepair.status !== "passed" &&
      current?.status === "passed" && pageRepairFor(current)?.status === "passed") state.filter = "completed";
  render();
  if (!previousTask && state.revisionTask) $("#previewCard").scrollIntoView({block: "nearest"});
  if (!state.polling) scheduleNextPoll();
}

async function request(path, options = {}, responseType = "json") {
  let response;
  try {
    response = await fetch(path, { cache: "no-store", ...options });
  } catch {
    throw new Error("无法连接本机转换服务，请稍后重试。", { cause: "connection" });
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error?.message || "本机服务无法完成请求（" + response.status + "）。");
  }
  return response[responseType]();
}

const post = (action, body) => request(api + action, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
});

const exportDialog = $("#exportDialog");
let exportIds = [];
let exportReceipt = null;
let exportWorking = false;

function exportStatus(message = "", error = false) {
  setText("#exportStatus", message);
  $("#exportStatus").classList.toggle("error", error);
}

function updateExportDialog() {
  $("#exportFields").hidden = !!exportReceipt;
  $("#exportResult").hidden = !exportReceipt;
  $("#confirmExport").hidden = !!exportReceipt;
  $("#openExportDirectory").hidden = !exportReceipt;
  const byGroup = $("#exportMode").value === "attachments";
  $("#exportGroupSizeLabel").hidden = !byGroup;
  for (const control of $$("button, input, select", exportDialog)) control.disabled = exportWorking;
  $("#exportGroupSize").disabled = exportWorking || !byGroup;
  setText("#closeExport", exportReceipt ? "关闭" : "取消");
}

function showExport() {
  const tasks = chosenReaders();
  if (!tasks.length) return;
  exportIds = tasks.map((task) => task.id);
  exportReceipt = null;
  $("#exportForm").reset();
  $("#exportDirectory").value = state.snapshot.export_directory;
  const illustrated = tasks.filter((task) => task.asset_count > 0).length;
  const version = tasks.some(task => task.reader_revision) ? "本次导出使用通过版。" : "";
  setText("#exportSummary", "共 " + tasks.length + " 本，其中 " + illustrated + " 本带引用图片。" + version);
  exportStatus();
  updateExportDialog();
  exportDialog.showModal();
}

async function exportAction(action) {
  if (exportWorking) return;
  exportWorking = true;
  updateExportDialog();
  try {
    await action();
  } catch (error) {
    exportStatus(error.message, true);
  } finally {
    exportWorking = false;
    updateExportDialog();
  }
}

function showExportResult(receipt) {
  exportReceipt = receipt;
  exportStatus("已导出 " + receipt.count + " 本。");
  setText("#exportResultPath", receipt.archive ? receipt.path + "/" + receipt.archive : receipt.path);
  const groups = $("#exportGroups");
  groups.hidden = !receipt.groups.length;
  groups.replaceChildren();
  for (const group of receipt.groups) {
    const item = document.createElement("li");
    const label = document.createElement("span");
    label.textContent = group.name + " · " + group.count + " 本";
    item.append(label);
    for (const [action, text] of [["open", "打开附件文件夹"], ["prompt", "复制本组提示词"]]) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button small";
      button.textContent = text;
      button.setAttribute("aria-label", group.name + " " + text);
      button.dataset.exportAction = action;
      button.dataset.exportGroup = group.name;
      item.append(button);
    }
    groups.append(item);
  }
}

async function refreshState(preferredId) {
  const revision = state.revision;
  try {
    const snapshot = await request(api + "state", { signal: AbortSignal.timeout(35000) });
    if (revision === state.revision) sync(snapshot, preferredId);
  } catch {
    if (revision !== state.revision) return;
    const changed = state.online || state.connecting;
    state.online = false;
    state.connecting = false;
    if (changed) render();
  }
}

let pollTimer = null;
function hasActiveWork() {
  return Boolean(activeBatch()) || state.snapshot.formatting_active || state.snapshot.page_repair_active || state.tasks.some(recoveryQueued) ||
    state.tasks.some((task) => activeStatuses.has(task.status) || task.status === "awaiting-validation" || pageRepairActive(pageRepairFor(task)));
}
function scheduleNextPoll() {
  if (offlineFile) return;
  clearTimeout(pollTimer);
  pollTimer = setTimeout(() => { void poll(); }, hasActiveWork() ? 1500 : 3000);
}
async function poll() {
  if (state.polling || state.busy || offlineFile) {
    scheduleNextPoll();
    return;
  }
  state.polling = true;
  try { await refreshState(); } finally {
    state.polling = false;
    scheduleNextPoll();
  }
}

function toast(message, warning = false) {
  const element = document.createElement("div");
  element.className = "toast";
  element.innerHTML = icon(warning ? "alert" : "info", 16) + "<span>" + escapeHtml(message) + "</span>";
  $("#toastRegion").append(element);
  setTimeout(() => element.remove(), warning ? 8000 : 4300);
}

async function mutate(operation) {
  if (!state.online || state.busy) return;
  state.busy = true;
  state.revision++;
  renderControls();
  try {
    await operation();
  } catch (error) {
    toast(error.message, true);
    // Reconcile after a response is lost or a request races the worker.
    await refreshState();
  } finally {
    state.busy = false;
    renderControls();
  }
}

async function openDirectory(task) {
  if (!canOpenDirectory(task)) return;
  const focus = document.activeElement;
  const folderFocused = focus?.matches("#openDirectoryButton, [data-open-folder]");
  await mutate(() => post("open", { id: task.id }));
  if (folderFocused && document.activeElement === document.body) {
    const row = focus.dataset.openFolder && taskRow(focus.dataset.openFolder);
    const button = focus.isConnected ? focus : row?.querySelector("[data-open-folder]");
    (button && !button.disabled ? button : row)?.focus({ preventScroll: true });
  }
}

const defaultExtensions = [
  ".pdf", ".epub", ".mobi", ".azw", ".prc", ".fb2", ".docx", ".doc",
  ".odt", ".rtf", ".html", ".htm", ".xhtml", ".txt", ".md", ".markdown", ".pptx",
];
const knownExtensions = new Set([...defaultExtensions, ".azw3", ".ppt"]);
const isPdf = (name) => /\.pdf$/i.test(String(name || ""));
const isPdfTask = (task) => (task?.format ? task.format.toLowerCase() === "pdf" : isPdf(task?.name));
const fileExtension = (name) => {
  const match = String(name || "").match(/\.[^./\\]+$/);
  return match ? match[0].toLowerCase() : "";
};
const supportedExtensions = () => new Set(state.snapshot.capabilities?.extensions || defaultExtensions);
const isSupportedInFolder = (name) => supportedExtensions().has(fileExtension(name));
const isKnownUploadFile = (name) => {
  const ext = fileExtension(name);
  return !!ext && (knownExtensions.has(ext) || supportedExtensions().has(ext));
};

async function readSupportedEntry(entry, files, unreadable) {
  try {
    if (entry.isDirectory) {
      const reader = entry.createReader();
      // A directory reader may return its entries in multiple batches.
      while (true) {
        const entries = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
        if (!entries.length) break;
        for (const child of entries) await readSupportedEntry(child, files, unreadable);
      }
    } else if (entry.isFile && isSupportedInFolder(entry.name)) {
      files.push(await new Promise((resolve, reject) => entry.file(resolve, reject)));
    }
  } catch {
    unreadable.push(entry.fullPath);
  }
}

async function readDroppedFiles(transfer) {
  const items = Array.from(transfer.items || []).filter((item) => item.kind === "file");
  if (!items.length) return Array.from(transfer.files);
  // Capture every root while the drop event still exposes its data store.
  const roots = items.map((item) => {
    const entry = item.webkitGetAsEntry?.();
    return entry?.isDirectory ? entry : item.getAsFile();
  }).filter(Boolean);
  const files = [];
  const unreadable = [];
  for (const root of roots) {
    if (root.isDirectory) await readSupportedEntry(root, files, unreadable);
    else files.push(root);
  }
  if (unreadable.length) {
    toast("无法读取 " + unreadable.length + " 个目录或文件（包括 " + unreadable[0] + "）。", true);
  } else if (roots.some((root) => root.isDirectory) && !files.some((file) => isKnownUploadFile(file.name))) {
    toast("拖入的文件夹中没有支持的电子书文件。", true);
  }
  return files;
}

const MAX_CLIENT_HASH_BYTES = 256 * 1024 * 1024;
const importSummary = {
  open: false, expanded: false, imported: [], duplicates: [], historyHits: [], errors: [], unsupported: [], skippedUnsupported: 0,
};

async function computeFileSha256(file) {
  if (!globalThis.crypto?.subtle || !file || file.size <= 0 || file.size > MAX_CLIENT_HASH_BYTES) return null;
  try {
    const buffer = await file.arrayBuffer();
    const digest = await crypto.subtle.digest("SHA-256", buffer);
    return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
  } catch {
    return null;
  }
}

function duplicateKindTag(kind, status) {
  if (kind === "pending") return "已在待提交";
  if (kind === "processing") return "正在转换";
  if (kind === "passed") return "已转换通过";
  if (kind === "passed-hidden") return "已通过（隐藏）";
  if (kind === "review") return "上次" + statusText(status);
  if (kind === "cleanup-pending") return "待清理";
  if (kind === "batch-duplicate") return "本批重复";
  return "重复文件";
}

function singleDuplicateMessage(name, item) {
  const renamed = item?.file?.name && item.file.name !== name ? "（原文件名：" + item.file.name + "）" : "";
  switch (item?.duplicate_kind) {
    case "pending":
      return name + "：内容重复，已在「待提交」列表中" + renamed + "（未重复复制）。";
    case "processing":
      return name + "：内容重复，正在转换队列中" + renamed + "（未重复复制）。";
    case "passed":
      return name + "：内容重复，已转换完成并通过验收" + renamed + "（已跳过重复上传）。";
    case "passed-hidden":
      return name + "：内容重复，已转换通过并位于「已隐藏」列表中" + renamed + "。";
    case "review":
      return name + "：内容重复，上次转换状态为「" + statusText(item.existing_status) + "」" + renamed + "，可在列表续跑/重转或点下方重新导入。";
    case "cleanup-pending":
      return name + "：内容重复，原记录处于「待清理」状态，请先完成清理。";
    default:
      return name + "：重复文件，已存在相同内容的文件。";
  }
}

function locateTaskById(taskId, { hidden = false } = {}) {
  if (!taskId) return;
  const target = state.tasks.find((item) => item.id === taskId);
  if (!target) return;
  const group = taskGroup(target);
  if (group === "hidden" || hidden) state.filter = "hidden";
  else if (state.filter !== "all" && state.filter !== group) state.filter = "all";
  state.search = "";
  $("#globalSearch").value = "";
  changeTask(taskId);
  taskRow(taskId)?.scrollIntoView({ block: "nearest" });
}

async function restoreHidden(ids) {
  const snapshot = await post("restore-hidden", { ids });
  sync(snapshot);
  const restored = ids.find(id => state.tasks.some(task => task.id === id && taskGroup(task) === "completed"));
  if (restored) {
    if (state.filter === "hidden") state.filter = "completed";
    locateTaskById(restored);
    taskRow(restored)?.focus({ preventScroll: true });
  }
  if (snapshot.restored_count) toast("已将 " + snapshot.restored_count + " 本已通过书目恢复到列表。");
  else if (!restored) toast("找不到可恢复显示的书目，请检查最新记录。", true);
}

function renderImportSummaryBanner() {
  const banner = $("#importSummaryBanner");
  if (!importSummary.open) {
    banner.hidden = true;
    return;
  }
  const parts = [];
  if (importSummary.imported.length) parts.push("新增 " + importSummary.imported.length + " 本");
  if (importSummary.duplicates.length) {
    const counts = { passed: 0, pending: 0, processing: 0, review: 0, other: 0 };
    for (const dup of importSummary.duplicates) {
      if (dup.duplicate_kind === "passed" || dup.duplicate_kind === "passed-hidden") counts.passed++;
      else if (dup.duplicate_kind === "pending") counts.pending++;
      else if (dup.duplicate_kind === "processing") counts.processing++;
      else if (dup.duplicate_kind === "review") counts.review++;
      else counts.other++;
    }
    const detail = [];
    if (counts.passed) detail.push("已转换通过 " + counts.passed + " 本");
    if (counts.pending) detail.push("待提交 " + counts.pending + " 本");
    if (counts.processing) detail.push("转换中 " + counts.processing + " 本");
    if (counts.review) detail.push("历史异常 " + counts.review + " 本");
    if (counts.other) detail.push("其他重复 " + counts.other + " 本");
    parts.push("跳过重复 " + importSummary.duplicates.length + " 本" + (detail.length ? "（" + detail.join("、") + "）" : ""));
  }
  if (importSummary.historyHits.length) {
    parts.push("其中 " + importSummary.historyHits.length + " 本曾转换通过（原结果已清理）");
  }
  if (importSummary.errors.length) parts.push("失败 " + importSummary.errors.length + " 本");
  if (importSummary.unsupported.length) parts.push("不支持格式 " + importSummary.unsupported.length + " 本");
  if (importSummary.skippedUnsupported > 0) parts.push("已忽略文件夹内非电子书 " + importSummary.skippedUnsupported + " 个");
  setText("#importSummaryTitle", parts.join(" · ") || "导入完成");

  const actions = $("#importSummaryActions");
  actions.replaceChildren();
  const hiddenIds = [...new Set(importSummary.duplicates
    .filter((item) => item.duplicate_kind === "passed-hidden" && item.file?.id)
    .map((item) => item.file.id))];
  const firstDuplicate = importSummary.duplicates.find((item) => item.file?.id);
  const reimportable = importSummary.duplicates.filter((item) => item.can_force_reimport && (item._file || item._path));
  const historyPendingIds = importSummary.historyHits
    .map((item) => item.file?.id)
    .filter((id) => id && state.snapshot.pending.some((p) => p.id === id));

  const addAction = (label, handler, primary = false) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button small" + (primary ? " primary" : "");
    button.textContent = label;
    button.addEventListener("click", handler);
    actions.append(button);
  };

  if (firstDuplicate) {
    addAction("定位已有记录", () => locateTaskById(firstDuplicate.file.id, { hidden: firstDuplicate.duplicate_kind === "passed-hidden" }));
  }
  if (hiddenIds.length && state.online) {
    addAction("恢复显示已隐藏项（" + hiddenIds.length + " 本）", () => void mutate(async () => {
      await restoreHidden(hiddenIds);
      importSummary.open = false;
      renderImportSummaryBanner();
    }));
  }
  if (reimportable.length && state.online) {
    addAction("仍重新导入重复项（" + reimportable.length + " 本）", () => void forceReimportDuplicates(reimportable));
  }
  if (historyPendingIds.length && state.online) {
    addAction("移出曾转换项（" + historyPendingIds.length + " 本）", () => void mutate(async () => {
      await removePending(historyPendingIds);
      toast("已从待提交移出 " + historyPendingIds.length + " 本之前曾转换通过的书目。");
      importSummary.historyHits = [];
      if (!importSummary.duplicates.length && !importSummary.errors.length) importSummary.open = false;
      renderImportSummaryBanner();
    }));
  }
  actions.hidden = actions.childElementCount === 0;

  const list = $("#importSummaryList");
  const rows = [
    ...importSummary.duplicates.map((item) => ({
      name: item.name || item.file?.name || "未知文件",
      kind: item.duplicate_kind || "duplicate",
      tag: duplicateKindTag(item.duplicate_kind, item.existing_status),
      note: item.file?.name && item.file.name !== item.name ? "原文件：" + item.file.name : "",
      taskId: item.file?.id || null,
      hidden: item.duplicate_kind === "passed-hidden",
    })),
    ...importSummary.historyHits.map((item) => ({
      name: item.file?.name || item.name || "未知文件",
      kind: "history",
      tag: "曾转换已清理",
      note: item.previously_converted?.completed_at
        ? "上次通过：" + formatEventTime(eventTimestamp(item.previously_converted.completed_at))
        : "已重新加入待提交",
      taskId: item.file?.id || null,
      hidden: false,
    })),
    ...importSummary.errors.map((item) => ({
      name: item.name || item.path || "未知文件",
      kind: "error",
      tag: "失败",
      note: item.message || "导入失败",
      taskId: null,
      hidden: false,
    })),
    ...importSummary.unsupported.map((name) => ({
      name,
      kind: "error",
      tag: "不支持",
      note: "暂不支持此文件格式",
      taskId: null,
      hidden: false,
    })),
  ];
  const toggleBtn = $("#toggleImportDetails");
  toggleBtn.hidden = rows.length === 0;
  setText("#toggleImportDetails", importSummary.expanded ? "收起明细" : "查看明细（" + rows.length + "）");
  list.hidden = !importSummary.expanded || rows.length === 0;
  list.replaceChildren();
  if (!list.hidden) {
    for (const item of rows) {
      const li = document.createElement("li");
      const tag = document.createElement("span");
      tag.className = "dup-tag";
      tag.dataset.kind = item.kind;
      tag.textContent = item.tag;
      const name = document.createElement("span");
      name.className = "dup-name";
      name.textContent = item.name;
      li.append(tag, name);
      if (item.note) {
        const note = document.createElement("span");
        note.textContent = "· " + item.note;
        li.append(note);
      }
      if (item.taskId) {
        const jump = document.createElement("button");
        jump.type = "button";
        jump.className = "button small";
        jump.textContent = "定位";
        jump.addEventListener("click", () => locateTaskById(item.taskId, { hidden: item.hidden }));
        li.append(jump);
      }
      list.append(li);
    }
  }
  banner.hidden = false;
}

function presentImportSummary({ imported = [], duplicates = [], errors = [], unsupported = [], skippedUnsupported = 0, totalCount = 0 }) {
  const historyHits = imported.filter((item) => !!item.previously_converted);
  const single = totalCount === 1;
  if (single) {
    if (imported.length === 1) {
      const entry = imported[0];
      const name = entry.file?.name || "文件";
      toast(name + (entry.previously_converted ? "：已重新加入待提交（曾转换通过，原结果已清理）。" : "：已添加到待提交列表。"));
      importSummary.open = historyHits.length > 0;
    } else if (duplicates.length === 1) {
      const dup = duplicates[0];
      toast(singleDuplicateMessage(dup.name || dup.file?.name || "文件", dup));
      if (dup.file?.id && dup.duplicate_kind) {
        locateTaskById(dup.file.id, { hidden: dup.duplicate_kind === "passed-hidden" });
      }
      importSummary.open = Boolean(dup.duplicate_kind && (dup.can_force_reimport || dup.duplicate_kind === "passed-hidden"));
    } else if (errors.length === 1) {
      toast((errors[0].name ? errors[0].name + "：" : "") + errors[0].message, true);
      importSummary.open = false;
    } else if (unsupported.length === 1) {
      toast(unsupported[0] + "：暂不支持此文件格式。", true);
      importSummary.open = false;
    }
  } else {
    const pieces = [];
    if (imported.length) pieces.push("新增 " + imported.length + " 本");
    if (duplicates.length) pieces.push("跳过重复 " + duplicates.length + " 本");
    if (errors.length) pieces.push("失败 " + errors.length + " 本");
    if (unsupported.length) pieces.push("不支持 " + unsupported.length + " 本");
    if (pieces.length) toast("批量导入完成：" + pieces.join("，") + "。", errors.length > 0 || unsupported.length > 0);
    importSummary.open = duplicates.length > 0 || historyHits.length > 0 || errors.length > 0 || unsupported.length > 0;
  }
  importSummary.expanded = false;
  importSummary.imported = imported;
  importSummary.duplicates = duplicates;
  importSummary.historyHits = historyHits;
  importSummary.errors = errors;
  importSummary.unsupported = unsupported;
  importSummary.skippedUnsupported = skippedUnsupported;
  renderImportSummaryBanner();
}

async function uploadSingleFile(file, { force = false } = {}) {
  const encoded = encodeURIComponent(file.name);
  const headers = {
    "Content-Type": isPdf(file.name) ? "application/pdf" : "application/octet-stream",
    "X-File-Name": encoded,
    "X-PDF-Name": encoded,
  };
  if (force) headers["X-Force-Import"] = "1";
  return request(api + "import", { method: "POST", body: file, headers });
}

async function forceReimportDuplicates(items) {
  await mutate(async () => {
    const pathItems = items.filter((item) => item._path);
    const fileItems = items.filter((item) => item._file);
    let added = 0;
    let preferred = null;
    const errors = [];
    if (pathItems.length) {
      const result = await post("import-paths", { paths: pathItems.map((item) => item._path), force: true });
      added += (result.imported || []).length;
      preferred ||= result.imported?.[0]?.file?.id || null;
      if (result.errors?.length) errors.push(...result.errors);
    }
    for (const item of fileItems) {
      try {
        const res = await uploadSingleFile(item._file, { force: true });
        if (!res.duplicate) {
          added++;
          preferred ||= res.file?.id || null;
        }
      } catch (error) {
        errors.push({ name: item._file.name, message: error.message });
      }
    }
    await refreshState(preferred);
    importSummary.open = false;
    renderImportSummaryBanner();
    if (added) toast("已强制重新加入 " + added + " 本到待提交列表。");
    if (errors.length) toast(errors[0].name + "：" + errors[0].message, true);
  });
}

function addFiles(readFiles) {
  void mutate(async () => {
    const files = await readFiles();
    if (!files.length) return;
    const supported = [];
    const unsupported = [];
    for (const file of files) {
      if (!isKnownUploadFile(file.name)) unsupported.push(file.name);
      else supported.push(file);
    }
    const imported = [];
    const duplicates = [];
    const errors = [];
    let preferred = null;

    const canPreflight = !!state.snapshot.capabilities?.preflight_dedup && !!globalThis.crypto?.subtle && supported.length > 0;
    let toUpload = supported;
    if (canPreflight) {
      const hashedEntries = [];
      const seenInBatch = new Map();
      const unhashed = [];
      for (const file of supported) {
        const sha256 = await computeFileSha256(file);
        if (!sha256) {
          unhashed.push(file);
          continue;
        }
        if (seenInBatch.has(sha256)) {
          const first = seenInBatch.get(sha256);
          duplicates.push({
            name: file.name, duplicate: true, duplicate_kind: "batch-duplicate",
            existing_status: "pending", file: { name: first.name, sha256 }, can_force_reimport: false,
          });
          continue;
        }
        seenInBatch.set(sha256, file);
        hashedEntries.push({ file, sha256 });
      }
      if (hashedEntries.length) {
        try {
          const preflight = await post("import/preflight", {
            files: hashedEntries.map(({ file, sha256 }) => ({ name: file.name, size: file.size, sha256 })),
          });
          const preResults = preflight?.results || [];
          toUpload = [...unhashed];
          for (let i = 0; i < hashedEntries.length; i++) {
            const { file } = hashedEntries[i];
            const item = preResults[i];
            if (item?.duplicate) {
              preferred ||= item.file?.id || null;
              duplicates.push({ ...item, name: file.name, _file: file });
            } else {
              toUpload.push(file);
            }
          }
        } catch {
          toUpload = supported;
        }
      } else {
        toUpload = unhashed;
      }
    }

    for (const file of toUpload) {
      try {
        const result = await uploadSingleFile(file);
        preferred ||= result.file?.id || null;
        if (result.duplicate) {
          duplicates.push({ ...result, name: file.name, _file: file });
        } else {
          imported.push(result);
        }
      } catch (error) {
        errors.push({ name: file.name, message: error.message });
        if (error.cause === "connection") break;
      }
    }

    await refreshState(preferred);
    presentImportSummary({ imported, duplicates, errors, unsupported, totalCount: files.length });
  });
}

function importLocalPaths(paths, { force = false } = {}) {
  void mutate(async () => {
    const result = await post("import-paths", { paths, force });
    const imported = result.imported || [];
    const duplicates = (result.duplicates || []).map((item) => ({ ...item, _path: item.path }));
    const errors = result.errors || [];
    const preferred = imported[0]?.file?.id || duplicates[0]?.file?.id || null;
    if (result.state) sync(result.state, preferred);
    else await refreshState(preferred);
    presentImportSummary({
      imported,
      duplicates,
      errors,
      skippedUnsupported: result.skipped_unsupported || 0,
      totalCount: imported.length + duplicates.length + errors.length,
    });
  });
}

function pickLocalSources(kind) {
  void mutate(async () => {
    const result = await request(api + "pick-sources", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind }),
      signal: AbortSignal.timeout(185000),
    });
    if (result.cancelled) return;
    const imported = result.imported || [];
    const duplicates = (result.duplicates || []).map((item) => ({ ...item, _path: item.path }));
    const errors = result.errors || [];
    const total = imported.length + duplicates.length + errors.length;
    if (total === 0) {
      toast(kind === "folder" ? "所选文件夹中没有支持的电子书文件。" : "未选中支持的电子书文件。", true);
      return;
    }
    const preferred = imported[0]?.file?.id || duplicates[0]?.file?.id || null;
    if (result.state) sync(result.state, preferred);
    else await refreshState(preferred);
    presentImportSummary({
      imported,
      duplicates,
      errors,
      skippedUnsupported: result.skipped_unsupported || 0,
      totalCount: total,
    });
  });
}

function changeTask(id) {
  state.selected = id;
  render();
}

function focusTaskDetails() {
  $("#detailHeading").focus({ preventScroll: true });
  $("#detailCard").scrollIntoView({ block: "nearest" });
}

function showPanel(title, content) {
  setText("#modalTitle", title);
  $("#modalContent").innerHTML = content;
  $("#detailsDialog").showModal();
  $("#modalClose").focus();
}

let settingsSession;
const settingsDialog = $("#settingsDialog");
const visionForm = $("#visionForm");
const visionFields = $("#visionFields");
const visionAddress = $("#visionAddress");
const visionModel = $("#visionModel");
const visionStatus = $("#visionStatus");
const visionClear = $("#visionClear");

function showVisionStatus(message, isError = false) {
  visionStatus.textContent = message;
  visionStatus.classList.toggle("error", isError);
}

function fillVisionFields(config) {
  visionAddress.value = config?.address || "";
  visionModel.value = config?.model || "";
  visionClear.disabled = !config;
}

const settingsIsCurrent = (session) => settingsDialog.open && settingsSession === session;

function renderSettingsRuntime() {
  const caps = state.snapshot.capabilities;
  if (caps?.tools) {
    const engines = ["原生 EPUB/MOBI/TXT/MD"];
    if (caps.tools.pandoc) engines.unshift("Pandoc");
    if (caps.tools.textutil) engines.push("macOS textutil");
    if (caps.tools.soffice) engines.push("LibreOffice");
    if (caps.tools.ebook_convert) engines.push("Calibre");
    setText("#settingsEbookEngines", engines.join(" · "));
    setText("#settingsFormats", (caps.formats || []).map((item) => item.label).join("、") || "PDF");
  } else {
    setText("#settingsFormats", offlineFile ? "需连接本机服务读取" : "连接后可读取");
  }
  setText("#settingsOutputRoot", state.snapshot.output_root || "连接后可读取");
  setText("#settingsSourceRoot", state.snapshot.source_root || "连接后可读取");
}

const storageSection = $("#storageSection");
const autoReclaimToggle = $("#autoReclaimToggle");
const reclaimCacheButton = $("#reclaimCacheButton");
const storageStatus = $("#storageStatus");
let storageWorking = false;
let lastStorageInfo = null;

function showStorageStatus(text = "", isError = false) {
  storageStatus.textContent = text;
  storageStatus.classList.toggle("error", isError);
}

function renderStorageSummary(info) {
  if (!info) {
    setText("#storageSourcesStat", "读取中…");
    setText("#storageReclaimableStat", "读取中…");
    setText("#storageOutputsStat", "读取中…");
    reclaimCacheButton.disabled = true;
    autoReclaimToggle.disabled = true;
    return;
  }
  const counts = info.source_mode_counts || {};
  const srcParts = [];
  if (counts.reference) srcParts.push("路径直引 " + counts.reference + " 本（0 B）");
  if (counts.copy_active) srcParts.push("进行中/待处理副本 " + counts.copy_active + " 本");
  if (counts.copy_reclaimable) srcParts.push("已通过待释放副本 " + counts.copy_reclaimable + " 本");
  if (counts.copy_reclaimed) srcParts.push("已释放副本 " + counts.copy_reclaimed + " 本");
  const totalCopiesText = info.source_copies_bytes > 0 ? "（当前副本共 " + formatBytes(info.source_copies_bytes) + "）" : "";
  setText("#storageSourcesStat", (srcParts.join(" · ") || "暂无导入记录") + totalCopiesText);

  const reclaimable = info.total_reclaimable_bytes || 0;
  const reclaimParts = [];
  if (info.reclaimable_source_count > 0) {
    reclaimParts.push("已通过源副本 " + info.reclaimable_source_count + " 本（" + formatBytes(info.reclaimable_source_bytes || 0) + "）");
  }
  if (info.empty_batches_count > 0) {
    reclaimParts.push("空批次残留 " + info.empty_batches_count + " 个（" + formatBytes(info.empty_batches_bytes || 0) + "）");
  }
  if (info.drafts_bytes > 0) reclaimParts.push("临时草稿 " + formatBytes(info.drafts_bytes));
  setText("#storageReclaimableStat", reclaimParts.length ? reclaimParts.join(" · ") : "无需清理（0 B）");

  const outParts = ["总计 " + formatBytes(info.outputs_bytes || 0)];
  if (info.reader_bytes > 0) outParts.push("读者稿与图片 " + formatBytes(info.reader_bytes));
  if (info.evidence_bytes > 0) outParts.push("验收原始证据 " + formatBytes(info.evidence_bytes));
  if (info.formatted_bytes > 0) outParts.push("格式化副本 " + formatBytes(info.formatted_bytes));
  setText("#storageOutputsStat", outParts.join(" · "));

  autoReclaimToggle.checked = info.auto_reclaim_sources !== false;
  autoReclaimToggle.disabled = storageWorking;
  const hasReclaimable = (info.reclaimable_source_count || 0) > 0 || (info.empty_batches_count || 0) > 0 || reclaimable > 0;
  reclaimCacheButton.disabled = storageWorking || !hasReclaimable;
  setText("#reclaimCacheButton", storageWorking
    ? "正在释放…"
    : hasReclaimable
      ? "释放源副本与空批次缓存（约 " + formatBytes(reclaimable) + "）"
      : "暂无可释放缓存");
}

async function loadStorage(session) {
  if (!state.snapshot.capabilities?.storage_management || offlineFile) {
    storageSection.hidden = true;
    return;
  }
  storageSection.hidden = false;
  renderStorageSummary(null);
  showStorageStatus("");
  try {
    const info = await request(api + "storage", { signal: AbortSignal.timeout(12000) });
    if (!settingsIsCurrent(session)) return;
    lastStorageInfo = info;
    renderStorageSummary(info);
  } catch (error) {
    if (settingsIsCurrent(session)) showStorageStatus("无法读取缓存统计：" + error.message, true);
  }
}

async function settings() {
  const session = settingsSession = Symbol();
  renderSettingsRuntime();
  visionFields.disabled = true;
  fillVisionFields(null);
  showVisionStatus(offlineFile ? "请先启动本机服务。" + launchCommand : "正在读取设置…");
  storageSection.hidden = offlineFile || !state.snapshot.capabilities?.storage_management;
  settingsDialog.showModal();
  $("#settingsClose").focus();
  if (offlineFile) return;
  void loadStorage(session);
  try {
    const { vision } = await request(api + "vision-settings", { signal: AbortSignal.timeout(8000) });
    if (!settingsIsCurrent(session)) return;
    fillVisionFields(vision);
    showVisionStatus(vision ? "已保存局域网设置。" : "尚未设置局域网模型。");
    visionFields.disabled = false;
  } catch (error) {
    if (settingsIsCurrent(session)) showVisionStatus(error.message + " 关闭并重新打开设置可重试。", true);
  }
}

autoReclaimToggle.addEventListener("change", () => {
  if (storageWorking) return;
  const session = settingsSession;
  const enabled = autoReclaimToggle.checked;
  storageWorking = true;
  autoReclaimToggle.disabled = true;
  reclaimCacheButton.disabled = true;
  showStorageStatus("正在保存存储设置…");
  void (async () => {
    try {
      const result = await post("storage-settings", { auto_reclaim_sources: enabled });
      if (!settingsIsCurrent(session)) return;
      lastStorageInfo = result.storage;
      showStorageStatus(enabled ? "已开启：验收通过后将自动释放拖拽导入的源副本。" : "已关闭自动释放，可在上方随时手动释放缓存。");
    } catch (error) {
      if (settingsIsCurrent(session)) {
        autoReclaimToggle.checked = !enabled;
        showStorageStatus(error.message, true);
      }
    } finally {
      storageWorking = false;
      if (settingsIsCurrent(session)) {
        if (lastStorageInfo) renderStorageSummary(lastStorageInfo);
        else autoReclaimToggle.disabled = false;
      }
    }
  })();
});

reclaimCacheButton.addEventListener("click", () => {
  if (storageWorking || reclaimCacheButton.disabled) return;
  const session = settingsSession;
  storageWorking = true;
  reclaimCacheButton.disabled = true;
  autoReclaimToggle.disabled = true;
  setText("#reclaimCacheButton", "正在释放…");
  showStorageStatus("正在核验并释放缓存…");
  void (async () => {
    let failed = false;
    try {
      const result = await post("reclaim-cache", { reclaim_passed_sources: true, reclaim_empty_batches: true });
      const { reclaimed_bytes: freed = 0, reclaimed_sources: srcs = 0, reclaimed_empty_batches: empties = 0, storage, ...snapshot } = result;
      sync(snapshot);
      if (storage) lastStorageInfo = storage;
      if (settingsIsCurrent(session)) {
        const msg = freed > 0 || srcs > 0 || empties > 0
          ? "已释放 " + formatBytes(freed) + "（回收 " + srcs + " 个源副本、" + empties + " 个空批次），已通过书目仍可正常预览和导出。"
          : "当前没有需要释放的源副本或空批次缓存。";
        showStorageStatus(msg);
      }
      if (freed > 0 || srcs > 0 || empties > 0) {
        toast("已释放 " + formatBytes(freed) + " 缓存空间（" + srcs + " 个源副本、" + empties + " 个空批次）。");
      }
    } catch (error) {
      failed = true;
      if (settingsIsCurrent(session)) showStorageStatus(error.message, true);
    } finally {
      storageWorking = false;
      if (settingsIsCurrent(session)) {
        if (!failed && lastStorageInfo) renderStorageSummary(lastStorageInfo);
        else void loadStorage(session);
      }
    }
  })();
});

async function updateVision(action, button) {
  if (visionFields.disabled || (action !== "clear" && !visionForm.reportValidity())) return;
  const session = settingsSession;
  const test = action === "test";
  const vision = action === "clear" ? null : { address: visionAddress.value, model: visionModel.value };
  const restoreFocus = visionFields.contains(document.activeElement);
  visionFields.disabled = true;
  showVisionStatus(test ? "正在检查 Ollama 模型能力…" : "正在保存…");
  try {
    const result = await request(api + (test ? "vision-settings/test" : "vision-settings"), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ vision }),
      signal: AbortSignal.timeout(test ? 12000 : 8000)
    });
    if (!settingsIsCurrent(session)) return;
    if (test) {
      showVisionStatus("连接成功，服务报告该模型支持图片输入。");
    } else {
      fillVisionFields(result.vision);
      showVisionStatus(result.vision ? "设置已保存到本机。" : "已清除局域网设置。");
    }
  } catch (error) {
    if (settingsIsCurrent(session)) showVisionStatus(error.message, true);
  } finally {
    if (settingsIsCurrent(session)) {
      visionFields.disabled = false;
      if (restoreFocus && document.activeElement === document.body) {
        (button?.disabled ? visionAddress : button)?.focus();
      }
    }
  }
}

visionForm.addEventListener("input", () => showVisionStatus("有未保存的修改。"));
visionForm.addEventListener("submit", (event) => {
  event.preventDefault();
  void updateVision("save", event.submitter);
});
$("#visionTest").addEventListener("click", (event) => void updateVision("test", event.currentTarget));
visionClear.addEventListener("click", (event) => void updateVision("clear", event.currentTarget));

function help() {
  showPanel("使用帮助", '<p>推荐点击「选取本机文件 / 选取本机文件夹 / 输入路径」直接引用本机路径（零复制，不占额外硬盘副本）。也可直接拖入文件或文件夹；拖拽上传前会自动比对内容指纹跳过重复，并在转换验收通过后自动释放导入源副本。</p><p>拖入已转换完成、待提交或历史异常的重复文件时，会按实际状态分类提示并支持一键定位、恢复隐藏或显式重新导入。</p><p>在「设置 → 存储与缓存管理」中可随时查看副本占用并一键释放已通过书目的源副本和空批次残留，不影响 Markdown 预览与导出。</p><p>在「异常」中，点书名右侧的「修复」或「重转」处理这一本。点「一次性修复」处理列表中可修复的书，也可先勾选要处理的书。已提交的书可在「进行中」查看，重转前的报告在该书的「输出文件」中。</p><p>筛选栏旁的垃圾桶用于批量永久删除已勾选或已通过的转换文件，单行垃圾桶用于删除单本书；路径直引的本机原文件始终保留。</p><p><a href="./pdf-to-markdown-workbench-r2.html" target="_blank" rel="noopener">R2 交互演示</a> · <a href="./ebook-md-workbench.html" target="_blank" rel="noopener">多格式电子书演示</a></p>');
}

function saveBookJobsPreference(jobs) {
  bookJobsPreference = jobs === null ? "" : String(jobs);
  editingBookJobs = false;
  try { localStorage.setItem(bookJobsKey, bookJobsPreference); } catch { /* Keep the current choice in memory. */ }
  renderControls();
}

function enteredBookJobs(policy) {
  if (bookJobs.validity.badInput) return preferredBookJobs(policy);
  const value = bookJobs.valueAsNumber;
  return Number.isFinite(value) ? Math.max(1, Math.min(policy.max, Math.round(value))) : null;
}

function commitBookJobsInput() {
  const policy = concurrencyPolicy();
  if (editingBookJobs && !bookJobs.disabled && policy) saveBookJobsPreference(enteredBookJobs(policy));
}

function stepBookJobs(delta) {
  const policy = concurrencyPolicy();
  if (bookJobs.disabled || !policy) return;
  const current = editingBookJobs ? enteredBookJobs(policy) : preferredBookJobs(policy);
  const jobs = (current ?? policy.recommended) + delta;
  if (jobs >= 1 && jobs <= policy.max) saveBookJobsPreference(jobs);
}

decreaseBookJobs.addEventListener("click", () => stepBookJobs(-1));
increaseBookJobs.addEventListener("click", () => stepBookJobs(1));
resetBookJobs.addEventListener("click", () => {
  const focused = document.activeElement === resetBookJobs;
  saveBookJobsPreference(null);
  if (focused) bookJobs.focus({ preventScroll: true });
});
bookJobs.addEventListener("input", () => { editingBookJobs = true; });
bookJobs.addEventListener("change", commitBookJobsInput);
bookJobs.addEventListener("blur", commitBookJobsInput);
bookJobs.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    commitBookJobsInput();
  } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
    event.preventDefault();
    stepBookJobs(event.key === "ArrowUp" ? 1 : -1);
  }
});

$("#startButton").addEventListener("click", () => void mutate(async () => {
  const chosen = chosenPending();
  const submitted = chosen.length ? chosen : state.snapshot.pending;
  const ids = submitted.map((task) => task.id);
  const hasPdf = submitted.some(isPdfTask);
  const hasEbook = submitted.some((task) => !isPdfTask(task));
  const payload = { ids };
  if (automaticRecoveryAllowed(submitted) && $("#autoRecover").checked) payload.auto_recover = true;
  const policy = concurrencyPolicy();
  if (policy) payload.book_jobs = preferredBookJobs(policy);
  const result = await post("start", payload);
  const batch = result.batches.find((item) => item.tasks.length === ids.length && item.tasks.every((task) => ids.includes(task.id)));
  if (waitingForDispatch(batch) && state.filter !== "all") state.filter = "processing";
  sync(result, batch?.id);
  if (waitingForDispatch(batch)) {
    toast("已将 " + ids.length + " 本加入队列，轮到时自动开始转换。");
  } else if (batch?.run_id) {
    toast(hasPdf && hasEbook ? "已提交混合转换批次（PDF 走 MinerU，其他格式本地转换）。"
      : hasPdf ? "已登记 MinerU 整本转换批次。" : "已开始转换所选电子书。");
  } else {
    toast(batch?.reason || "正式转换任务尚未登记。", true);
  }
}));
$("#cancelButton").addEventListener("click", () => void mutate(async () => {
  const batch = cancellableBatch();
  if (waitingForDispatch(batch)) {
    const result = await post("cancel", {id: batch.id, queued_only: true});
    if (state.filter === "processing") state.filter = "pending";
    sync(result, batch.tasks[0]?.id);
    toast("已撤回排队，书目已返回待提交。");
  } else {
    sync(await post("cancel", {id: batch.id}), batch.id);
  }
}));
const resumeBatchDialog = $("#resumeBatchDialog");
let resumePlan = null;

function batchResumeNote(task) {
  if (task.superseded_by) return isPdfTask(task) ? "历史 PDF 也会按原设置复验或重转" : "已有后续尝试，跳过旧记录";
  if (task.status === "passed") return "复验通过后跳过";
  if (isPdfTask(task) && task.package_path) return "复验原包";
  return "按原设置重新转换";
}

function batchResumeScope(task) {
  return JSON.stringify([task.id, task.batch.id, task.batch.tasks.map(item =>
    [item.id, item.status, item.superseded_by, item.package_path, item.attempt_counts])]);
}

function renderBatchResumeDialog() {
  const task = selectedTask();
  const reason = batchResumeBlockReason(task) || (batchResumeScope(task) !== resumePlan ? "书单或状态已变化，请重新核对。" : "");
  $("#resumeBatchChanged").hidden = !reason;
  setText("#resumeBatchChanged", reason);
  $("#confirmResumeBatch").disabled = !!reason;
}

function requestBatchResume() {
  const task = selectedTask();
  if (batchResumeBlockReason(task)) return;
  const books = task.batch.tasks;
  if (books.length === 1) return resumeBatch(task);
  resumePlan = batchResumeScope(task);
  setText("#resumeBatchScope", "《" + task.name + "》所在批次共 " + books.length + " 本，包含以下书目。勾选和筛选仅适用于列表操作。");
  $("#resumeBatchList").innerHTML = books.map(item => {
    const note = [batchResumeNote(item), attemptSummary(item)].filter(Boolean).join(" · ");
    return "<li><strong>" + escapeHtml(item.name) + "</strong><span>" + escapeHtml(note) + "</span></li>";
  }).join("");
  renderBatchResumeDialog();
  resumeBatchDialog.showModal();
}

async function resumeBatch(task, confirmedScope = null) {
  if (batchResumeBlockReason(task)) return;
  const id = task.batch.id;
  const payload = {id};
  if (task.batch.tasks.length > 1) {
    if (confirmedScope !== batchResumeScope(task)) return;
    payload.confirmed_ids = task.batch.tasks.map(item => item.id);
  }
  if (state.selected !== task.id) changeTask(task.id);
  await mutate(async () => {
    const snapshot = await post("resume", payload);
    sync(snapshot, task.id);
    if (activeStatuses.has(snapshot.batches.find((batch) => batch.id === id)?.status)) {
      toast("已提交原批次续跑，可在「进行中」查看。");
    }
  });
}

$("#resumeButton").addEventListener("click", requestBatchResume);
$("#confirmResumeBatch").addEventListener("click", () => {
  if (!resumeBatchDialog.open) return;
  renderBatchResumeDialog();
  if ($("#confirmResumeBatch").disabled) return;
  resumeBatchDialog.close();
  void resumeBatch(selectedTask(), resumePlan);
});

async function retryBook(task) {
  if (recoveryAction(task) !== "retry" || recoveryBlockReason()) return;
  if (state.selected !== task.id) changeTask(task.id);
  await mutate(async () => {
    const snapshot = await post("retry-book", { id: task.id });
    const batch = snapshot.batches.find((item) => item.retry_of === task.id);
    if (state.filter === "review") state.filter = "all";
    sync(snapshot, batch?.tasks[0]?.id);
    if (batch?.run_id) {
      const submitted = task.retry_tier === "basic" ? "已提交这本书用 MinerU Basic 重转。" : "已提交这本书重转。";
      toast(submitted + (task.report ? "原报告可在这本书的「输出文件」查看。" : "文件详情中可查看上次结果。"));
    }
    else toast(batch?.reason || "重转任务尚未登记。", true);
  });
}

const pendingBookRetry = () => state.tasks.find(task => task.id === retryBookTarget?.id);

function renderBookRetryDialog() {
  const task = pendingBookRetry();
  const reason = recoveryBlockReason() || (recoveryAction(task) === "retry" ? "" : "这条记录目前无法重转。请查看任务状态。");
  $("#confirmRetryBook").disabled = !!reason;
  $("#retryBookBlock").hidden = !reason;
  setText("#retryBookBlock", reason);
}

function requestBookRetry(task, trigger) {
  if (recoveryAction(task) !== "retry" || recoveryBlockReason()) return;
  if (!isPdfTask(task)) return retryBook(task);
  retryBookTarget = { id: task.id, trigger };
  setText("#retryBookName", task.name);
  const count = isCount(task.pages) && task.pages > 0 ? "（" + task.pages + " 页）" : "";
  setText("#retryBookScope", "将从第 1 页重新解析整本 PDF" + count + "。");
  $("#retryBookTier").hidden = task.retry_tier !== "basic";
  setText("#retryBookRetention", "重转会生成独立任务。" + (task.report
    ? "上次的结果和验收报告会保留。原报告可在这本书的「输出文件」查看。" : "文件详情中可查看上次结果。"));
  retryBookDialog.returnValue = "";
  renderBookRetryDialog();
  retryBookDialog.showModal();
}

retryBookDialog.addEventListener("close", () => {
  if (retryBookDialog.open) return;
  const target = retryBookTarget;
  retryBookTarget = null;
  if (!target || retryBookDialog.returnValue === "submit") return;
  const trigger = target.trigger.matches("[data-retry-row]")
    ? taskRow(target.id)?.querySelector("[data-retry-row]") : target.trigger;
  (trigger && !trigger.disabled && !trigger.hidden ? trigger : $("#detailHeading")).focus({ preventScroll: true });
});

$("#confirmRetryBook").addEventListener("click", async () => {
  const task = pendingBookRetry();
  if (!retryBookDialog.open || recoveryAction(task) !== "retry" || recoveryBlockReason()) return;
  retryBookDialog.close("submit");
  await retryBook(task);
  if (document.activeElement === document.body) $("#detailHeading").focus({ preventScroll: true });
});

const pendingPageRepair = () => state.tasks.find((task) => task.id === pageRepairTarget?.id);

function pageRepairDialogBlockReason(task) {
  const repair = pageRepairFor(task);
  return pageRepairBlockReason(task) || (task.id !== state.selected ||
    pageRepairTarget.scope !== pageRepairScopeKey(repair) ? "处理范围或任务状态已更新，请关闭后重新打开。" : "");
}

function renderPageRepairDialog() {
  const reason = pageRepairDialogBlockReason(pendingPageRepair());
  $("#confirmPageRepair").disabled = !!reason;
  $("#pageRepairDialogBlock").hidden = !reason;
  setText("#pageRepairDialogBlock", reason);
}

function requestPageRepair(task, trigger) {
  if (!task) return;
  if (state.selected !== task.id) changeTask(task.id);
  if (pageRepairBlockReason(task)) {
    focusTaskDetails();
    return;
  }
  const repair = pageRepairFor(task);
  pageRepairTarget = { id: task.id, scope: pageRepairScopeKey(repair), trigger };
  setText("#pageRepairName", task.name);
  setText("#pageRepairDialogScope", pageRepairConfirmationScope(repair));
  setText("#confirmPageRepair", canContinuePageRepair(repair) ? "继续处理" : repair.status === "failed" ? "重试处理" : "开始处理");
  pageRepairDialog.returnValue = "";
  renderPageRepairDialog();
  pageRepairDialog.showModal();
}

pageRepairDialog.addEventListener("close", () => {
  if (pageRepairDialog.open) return;
  const target = pageRepairTarget;
  pageRepairTarget = null;
  if (!target || pageRepairDialog.returnValue === "submit") return;
  const row = taskRow(target.id);
  const trigger = target.trigger.matches("[data-page-repair-row]")
    ? row?.querySelector("[data-page-repair-row]") : state.selected === target.id && target.trigger;
  (trigger && !trigger.disabled && !trigger.hidden ? trigger : row || $("#detailHeading")).focus({ preventScroll: true });
});

$("#confirmPageRepair").addEventListener("click", () => {
  if (!pageRepairDialog.open) return;
  const task = pendingPageRepair();
  if (pageRepairDialogBlockReason(task)) return;
  pageRepairDialog.close("submit");
  if (canRecover(task)) {
    submitRecovery([task.id]);
    return;
  }
  focusTaskDetails();
  void mutate(async () => sync(await post("page-repair", { id: task.id })));
});

for (const id of ["#pageRepairButton", "#detailPageRepairButton"]) {
  $(id).addEventListener("click", (event) => requestPageRepair(selectedTask(), event.currentTarget));
}
$("#stopPageRepairButton").addEventListener("click", () => {
  const task = selectedTask();
  if (!pageRepairActive(pageRepairFor(task)) || !state.online || state.busy || stopRequested.has(task.id)) return;
  $("#detailHeading").focus({ preventScroll: true });
  void mutate(async () => {
    const snapshot = await post("cancel-page-repair", { id: task.id });
    const updated = snapshot.batches.flatMap(batch => batch.tasks).find(item => item.id === task.id);
    if (pageRepairActive(pageRepairFor(updated))) stopRequested.add(task.id);
    sync(snapshot);
    toast("已请求安全停止异常页处理。");
  });
});

$("#detailRecoveryButton").addEventListener("click", async (event) => {
  const task = selectedTask();
  const action = recoveryAction(task);
  if (!action || recoveryBlockReason()) return;
  await (action === "retry" ? requestBookRetry(task, event.currentTarget) : resumeBatch(task));
  if (document.activeElement === document.body) $("#detailHeading").focus({ preventScroll: true });
});

async function removePending(ids) {
  const { cleanup_deferred: deferred, ...snapshot } = await post("remove", { ids });
  sync(snapshot);
  if (deferred > 0) {
    toast("已从待提交列表移除。" + deferred + " 个导入副本待清理，重启本机服务会重试。", true);
  }
  return deferred;
}
$("#removePendingButton").addEventListener("click", () => void mutate(() => removePending(chosenPending().map((task) => task.id))));
function cleanupTarget() {
  const selected = chosenDeletable();
  if (selected.length) return { kind: "selected", tasks: selected };
  if (chosenNonPending().length) return null;
  const completed = completedDeletable();
  if (completed.length) return { kind: "completed", tasks: completed };
  return null;
}

function cleanupLiveTasks() {
  const allowed = new Set(cleanupState.ids);
  return state.tasks.filter((task) => allowed.has(task.id) && !deletionBlockReason(task));
}

function renderCleanupDialog() {
  const tasks = cleanupLiveTasks();
  const sizeNote = isCount(cleanupState.bytes) ? "（约 " + formatBytes(cleanupState.bytes) + "）"
    : cleanupState.loading ? "（正在计算占用…）" : "";
  const summary = !tasks.length ? "当前没有可删除的转换文件。"
    : cleanupState.kind === "selected" ? "将永久删除已勾选的 " + tasks.length + " 本转换文件" + sizeNote + "。"
    : "将永久删除所有已停写批次中验收通过的 " + tasks.length + " 本转换文件" + sizeNote + "。";
  setText("#cleanupSummary", summary);
  const feedback = $("#cleanupFeedback");
  if (!state.online) {
    setText("#cleanupFeedback", "本机服务未连接。连接恢复后可继续删除。");
    feedback.hidden = false;
  } else if (feedback.textContent === "本机服务未连接。连接恢复后可继续删除。") {
    feedback.hidden = true;
  }
  confirmCleanup.disabled = !state.online || state.busy || !tasks.length;
  setText("#confirmCleanup", state.busy ? "正在删除…" : "永久删除");
  cancelCleanup.disabled = state.busy;
}

async function openCleanupDialog() {
  const target = cleanupTarget();
  if (!target || state.busy) return;
  const session = cleanupState.session = Symbol();
  cleanupState.kind = target.kind;
  cleanupState.ids = target.tasks.map((task) => task.id);
  cleanupState.bytes = null;
  cleanupState.loading = true;
  $("#cleanupFeedback").hidden = true;
  renderCleanupDialog();
  cleanupDialog.showModal();
  cancelCleanup.focus();
  try {
    const estimate = await request(api + "cleanup-estimate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids: cleanupState.ids }),
      signal: AbortSignal.timeout(10000),
    });
    if (!cleanupDialog.open || cleanupState.session !== session) return;
    cleanupState.bytes = isCount(estimate?.bytes) ? estimate.bytes : null;
  } catch {
    if (!cleanupDialog.open || cleanupState.session !== session) return;
    cleanupState.bytes = null;
  } finally {
    if (cleanupDialog.open && cleanupState.session === session) {
      cleanupState.loading = false;
      renderCleanupDialog();
    }
  }
}

cleanupButton.addEventListener("click", () => { void openCleanupDialog(); });
cleanupDialog.addEventListener("cancel", (event) => {
  if (state.busy) event.preventDefault();
});
cleanupDialog.addEventListener("close", () => {
  cleanupState.session = null;
  cleanupState.ids = [];
  cleanupState.bytes = null;
  cleanupState.loading = false;
  const target = !cleanupButton.disabled ? cleanupButton : $("#filterGroup [aria-pressed=true]");
  target?.focus({ preventScroll: true });
});
confirmCleanup.addEventListener("click", () => {
  if (!cleanupDialog.open || confirmCleanup.disabled) return;
  const ids = cleanupLiveTasks().map((task) => task.id);
  if (!ids.length) return;
  void mutate(async () => {
    const feedback = $("#cleanupFeedback");
    feedback.hidden = true;
    try {
      const {
        deleted_count: deleted = 0,
        pending_count: pending = 0,
        failed_count: failedCount = 0,
        failed = [],
        reclaimed_bytes: reclaimed = 0,
        ...snapshot
      } = await post("delete-books", { ids });
      for (const id of ids) {
        state.checked.delete(id);
        exportChecked.delete(id);
      }
      sync(snapshot);
      if (deleted === 0 && pending === 0 && failedCount > 0) {
        const detail = failed[0]?.message || "所选书目当前无法删除。";
        setText("#cleanupFeedback", failedCount > 1 ? detail + "（共 " + failedCount + " 本未删除）" : detail);
        feedback.hidden = false;
        return;
      }
      cleanupDialog.close();
      const sizeText = reclaimed > 0 ? "，释放 " + formatBytes(reclaimed) + " 空间" : "";
      if (pending === 0 && failedCount === 0) {
        toast(deleted ? "已永久删除 " + deleted + " 本转换文件" + sizeText + "。" : "没有可删除的转换文件。");
      } else {
        const parts = [];
        if (deleted) parts.push("已删除 " + deleted + " 本" + sizeText);
        if (pending) parts.push(pending + " 本待清理（可在「异常」重试）");
        if (failedCount) parts.push(failedCount + " 本暂不可删除");
        toast(parts.join("；") + "。", true);
      }
    } catch (error) {
      setText("#cleanupFeedback", error.message);
      feedback.hidden = false;
      throw error;
    }
  });
});
function showBookDeletion(task) {
  if (!task || state.busy) return;
  deleteTarget = { id: task.id, kind: deletionBlockReason(task) ? null : deletionKind(task) };
  setText("#deleteBookName", task.name);
  $("#deleteBookFeedback").hidden = true;
  renderDeletionDialog();
  deleteBookDialog.showModal();
}
deleteBookDialog.addEventListener("cancel", (event) => {
  if (state.busy) event.preventDefault();
});
deleteBookDialog.addEventListener("close", () => {
  const focus = deleteTarget && (taskRow(deleteTarget.id)?.querySelector("[data-delete-book]:not(:disabled)") ||
    $("[data-cleanup-history=" + CSS.escape(deleteTarget.id) + "]"));
  deleteTarget = null;
  (focus || $("#filterGroup [aria-pressed=true]")).focus({ preventScroll: true });
});
function finishBookDeletion(snapshot, id, pending = false) {
  const historical = pending && snapshot.batches.some(batch => batch.tasks.some(task => task.id === id && task.superseded_by));
  if (pending && !historical) {
    state.filter = "review";
  } else if (state.filter === "hidden" && !snapshot.batches.some((batch) => batch.tasks.some((task) => !task.superseded_by && task.history_cleared))) {
    state.filter = "all";
  }
  sync(snapshot, pending ? id : null);
  deleteBookDialog.close();
  toast(offlineFile ? "已移除样例。刷新可恢复。" : historical ? "历史尝试清理未完成。可从当前书目的详情重试。" :
    pending ? "删除未完成。可从待清理记录重试。" : "已删除这本书的转换文件。", pending);
}
confirmDeleteBook.addEventListener("click", () => {
  if (!deleteBookDialog.open || confirmDeleteBook.disabled) return;
  const { id, kind } = deleteTarget;
  if (offlineFile) {
    const pending = state.snapshot.pending.filter((task) => task.id !== id);
    const batches = state.snapshot.batches.map((batch) => ({ ...batch, tasks: batch.tasks.filter((task) => task.id !== id) }))
      .filter((batch) => batch.tasks.length);
    finishBookDeletion({ ...state.snapshot, pending, batches }, id);
    return;
  }
  void mutate(async () => {
    const feedback = $("#deleteBookFeedback");
    feedback.hidden = true;
    try {
      if (kind === "pending") {
        const deferred = await removePending([id]);
        deleteBookDialog.close();
        if (!deferred) toast("已移除这本书的导入副本。");
      } else {
        const { cleanup_pending, ...snapshot } = await post("delete-book", { id });
        finishBookDeletion(snapshot, id, cleanup_pending);
      }
    } catch (error) {
      setText("#deleteBookFeedback", error.message);
      feedback.hidden = false;
      throw error;
    }
  });
});
$("#openDirectoryButton").addEventListener("click", () => void openDirectory(selectedTask()));
$("#showRevision").addEventListener("click", () => {
  selectRevision(state.selected);
  void renderPreview();
});
$("#openRevision").addEventListener("click", () => {
  state.view = "preview";
  $("#showRevision").click();
  $("#showRevision").focus();
  $("#previewCard").scrollIntoView({block: "nearest"});
});
$("#showBaseline").addEventListener("click", () => {
  selectRevision(null);
  void renderPreview();
});
$("#openNewWindowButton").addEventListener("click", () => window.open(readerUrl(selectedTask()) + "markdown", "_blank", "noopener"));
function downloadReaderZip(target) {
  if (!state.online || !canPreview(target)) return;
  const anchor = document.createElement("a");
  anchor.href = taskUrl(target, "zip");
  anchor.download = target.name.replace(/\.[^.]+$/, "") + ".zip";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  const message = "已请求下载 ZIP。请查看当前浏览器的下载记录。";
  if (readerDialog?.open) {
    $("#readerDownloadStatus").hidden = false;
    setText("#readerDownloadStatus", message);
  } else toast(message);
}
$("#downloadZipButton").addEventListener("click", () => downloadReaderZip(selectedTask()));
$("#exportButton").addEventListener("click", showExport);
$("#formatButton").addEventListener("click", () => {
  const ids = chosenReaders().map((task) => task.id);
  if (!ids.length) return;
  void mutate(async () => {
    const result = await post("format", {ids});
    toast("已提交 " + result.queued + " 本书到本机格式化。");
    await refreshState();
  });
});
$("#outputList").addEventListener("click", (event) => {
  const previousCleanup = event.target.closest("[data-cleanup-history]");
  if (previousCleanup) {
    showBookDeletion(cleanupRecord(previousCleanup.dataset.cleanupHistory));
    return;
  }
  if (event.target.closest("[data-open-formatted]")) {
    void mutate(() => post("format/open", {id: selectedTask().id}));
  }
});
$("#closeExport").addEventListener("click", () => exportDialog.close());
exportDialog.addEventListener("cancel", (event) => { if (exportWorking) event.preventDefault(); });
$("#exportMode").addEventListener("change", updateExportDialog);
$("#pickExportDirectory").addEventListener("click", () => void exportAction(async () => {
  const result = await post("export/pick", {});
  if (result.directory) $("#exportDirectory").value = result.directory;
  exportStatus();
}));
$("#exportForm").addEventListener("submit", (event) => {
  event.preventDefault();
  if (exportReceipt) return;
  const mode = $("#exportMode").value;
  const body = {ids: exportIds, mode, directory: $("#exportDirectory").value};
  if (mode === "attachments") body.group_size = Number($("#exportGroupSize").value);
  void exportAction(async () => {
    exportStatus("正在导出…");
    showExportResult(await post("export", body));
  }).then(() => { if (exportReceipt) $("#openExportDirectory").focus(); });
});
$("#openExportDirectory").addEventListener("click", () => void exportAction(async () => {
  await post("export/open", {id: exportReceipt.id});
  exportStatus("已打开导出文件夹。");
}));
$("#exportGroups").addEventListener("click", (event) => {
  const button = event.target.closest("[data-export-action]");
  if (!button) return;
  const {exportAction: action, exportGroup: group} = button.dataset;
  void exportAction(async () => {
    const result = await post("export/" + action, {id: exportReceipt.id, group});
    if (action === "open") {
      exportStatus("已打开" + group + "附件文件夹。");
    } else {
      try {
        await navigator.clipboard.writeText(result.prompt);
        exportStatus("已复制" + group + "提示词。");
      } catch {
        exportStatus("可在导出文件夹的「提示词」中打开 " + group + ".txt 复制。", true);
      }
    }
  }).then(() => button.focus());
});
$("#settingsButton").addEventListener("click", settings);

$("#filterGroup").addEventListener("click", (event) => {
  const button = event.target.closest("[data-filter]");
  if (!button) return;
  state.filter = button.dataset.filter;
  if (state.filter === "review" || state.filter === "processing") {
    const tasks = visibleTasks();
    if (!tasks.includes(selectedTask())) return changeTask(tasks[0]?.id ?? null);
  }
  renderRows();
  renderControls();
});
$("#globalSearch").addEventListener("input", (event) => {
  state.search = event.target.value;
  renderRows();
  renderControls();
});
taskSort.addEventListener("change", () => {
  if (!offlineFile) {
    try { localStorage.setItem(taskSortKey, taskSort.value); } catch { /* Storage may be unavailable. */ }
  }
  renderRows();
  renderControls();
});
$("#taskRows").addEventListener("click", (event) => {
  const restore = event.target.closest("[data-restore-hidden]");
  if (restore) {
    void mutate(() => restoreHidden([restore.dataset.restoreHidden]));
    return;
  }
  const download = event.target.closest("[data-download-row]");
  if (download) {
    downloadReaderZip(state.tasks.find((task) => task.id === download.dataset.downloadRow));
    return;
  }
  const recover = event.target.closest("[data-recover-row]");
  if (recover) {
    requestRecovery(recover.dataset.recoverRow);
    return;
  }
  const repair = event.target.closest("[data-page-repair-row]");
  if (repair) {
    requestPageRepair(state.tasks.find((task) => task.id === repair.dataset.pageRepairRow), repair);
    return;
  }
  const retry = event.target.closest("[data-retry-row]");
  if (retry) {
    const task = state.tasks.find((task) => task.id === retry.dataset.retryRow);
    if (!isPdfTask(task)) void requestBookRetry(task, retry);
    return;
  }
  const resume = event.target.closest("[data-resume-row]");
  if (resume) {
    void resumeBatch(state.tasks.find((task) => task.id === resume.dataset.resumeRow));
    return;
  }
  const remove = event.target.closest("[data-delete-book]");
  if (remove) {
    showBookDeletion(state.tasks.find((task) => task.id === remove.dataset.deleteBook));
    return;
  }
  const folder = event.target.closest("[data-open-folder]");
  if (folder) {
    void openDirectory(state.tasks.find((task) => task.id === folder.dataset.openFolder));
    return;
  }
  const row = event.target.closest("[data-row-id]");
  if (!row || event.target.matches("input")) return;
  changeTask(row.dataset.rowId);
  if (event.target.closest(".file-cell") || row.querySelector("[data-recover-row], .recovery-action")) focusTaskDetails();
});
$("#taskRows").addEventListener("keydown", (event) => {
  if (event.target.matches("[data-row-id]") && (event.key === "Enter" || event.key === " ")) {
    event.preventDefault();
    changeTask(event.target.dataset.rowId);
    focusTaskDetails();
  }
});
$("#taskRows").addEventListener("change", (event) => {
  const input = event.target;
  if (!input.matches("[data-select-id]")) return;
  const task = state.tasks.find((item) => item.id === input.dataset.selectId);
  if (!task) return;
  if (input.checked) checkedFor(task).add(task.id);
  else checkedFor(task).delete(task.id);
  changeTask(task.id);
});
$("#selectAll").addEventListener("change", (event) => {
  for (const task of selectableRows()) {
    if (event.target.checked) checkedFor(task).add(task.id);
    else checkedFor(task).delete(task.id);
  }
  renderRows();
  renderControls();
});

$$('[data-view]').forEach((button) => button.addEventListener("click", () => {
  state.view = button.dataset.view;
  renderView();
}));
function setActiveNavigation(nav) {
  for (const item of $$('[data-nav]')) {
    const active = item.dataset.nav === nav;
    item.classList.toggle("active", active);
    if (active) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
}

$$('[data-nav]').forEach((button) => button.addEventListener("click", () => {
  const nav = button.dataset.nav;
  if (nav === "settings") return settings();
  if (nav === "help") return help();
  setActiveNavigation(nav);
  if (nav === "home") {
    state.filter = "all";
    state.search = "";
    $("#globalSearch").value = "";
    render();
    $("#conversionPanel").scrollTop = 0;
    $(".workspace").scrollTop = 0;
  }
  const targets = { home: "#pageTop", new: "#uploadZone", tasks: "#taskSection", outputs: "#outputsCard" };
  $(targets[nav]).scrollIntoView({ block: "nearest" });
}));

function parseDroppedLocalPaths(transfer) {
  if (!state.snapshot.capabilities?.path_import) return [];
  const raw = transfer.getData("text/uri-list") || transfer.getData("text/plain") || "";
  if (!raw.trim()) return [];
  const paths = [];
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    if (trimmed.startsWith("file://")) {
      try {
        const parsed = new URL(trimmed);
        if (!parsed.hostname || parsed.hostname === "localhost") {
          paths.push(decodeURIComponent(parsed.pathname));
        }
      } catch { /* Ignore malformed URI. */ }
    } else if (trimmed.startsWith("/")) {
      paths.push(trimmed);
    }
  }
  return paths;
}

const uploadZone = $("#uploadZone");
const fileInput = $("#fileInput");
uploadZone.addEventListener("click", (event) => { if (event.target !== fileInput && !fileInput.disabled) fileInput.click(); });
uploadZone.addEventListener("keydown", (event) => {
  if ((event.key === "Enter" || event.key === " ") && !fileInput.disabled) { event.preventDefault(); fileInput.click(); }
});
fileInput.addEventListener("change", () => {
  const files = [...fileInput.files];
  fileInput.value = "";
  if (files.length) addFiles(() => files);
});
for (const name of ["dragenter", "dragover", "dragleave", "drop"]) {
  uploadZone.addEventListener(name, (event) => {
    event.preventDefault();
    const over = name === "dragenter" || name === "dragover";
    uploadZone.classList.toggle("dragover", over && !fileInput.disabled);
    if (name === "drop" && !fileInput.disabled && event.dataTransfer) {
      const hasFileItems = Array.from(event.dataTransfer.items || []).some((item) => item.kind === "file")
        || (event.dataTransfer.files?.length > 0);
      const localPaths = parseDroppedLocalPaths(event.dataTransfer);
      if (localPaths.length && !hasFileItems) {
        importLocalPaths(localPaths);
      } else {
        addFiles(() => readDroppedFiles(event.dataTransfer));
      }
    }
  });
}

$("#pickLocalFilesButton").addEventListener("click", () => pickLocalSources("files"));
$("#pickLocalFolderButton").addEventListener("click", () => pickLocalSources("folder"));
const pathImportDialog = $("#pathImportDialog");
const pathImportInput = $("#pathImportInput");
const pathImportStatus = $("#pathImportStatus");
$("#pasteLocalPathButton").addEventListener("click", () => {
  pathImportInput.value = "";
  pathImportStatus.textContent = "";
  pathImportStatus.classList.remove("error");
  pathImportDialog.showModal();
  pathImportInput.focus();
});
$("#cancelPathImport").addEventListener("click", () => pathImportDialog.close());
$("#pathImportForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const paths = pathImportInput.value.split(/\r?\n/).map((line) => line.trim().replace(/^['"]|['"]$/g, "")).filter(Boolean);
  if (!paths.length) {
    pathImportStatus.textContent = "请输入至少一个绝对路径。";
    pathImportStatus.classList.add("error");
    return;
  }
  pathImportDialog.close();
  importLocalPaths(paths);
});
$("#toggleImportDetails").addEventListener("click", () => {
  importSummary.expanded = !importSummary.expanded;
  renderImportSummaryBanner();
});
$("#closeImportSummary").addEventListener("click", () => {
  importSummary.open = false;
  renderImportSummaryBanner();
});

setActiveNavigation(offlineFile ? "tasks" : "new");
if (offlineFile) {
  document.body.classList.add("is-demo");
  setText("#resultNote", "导出 ZIP 和打开目录需连接本机服务。");
  sync(demoSnapshot, "demo-passed");
} else {
  render();
  void poll();
  window.addEventListener("online", poll);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) void poll(); });
}
