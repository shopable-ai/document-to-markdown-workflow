'use strict';

const $ = (id) => document.getElementById(id);
const preview = location.protocol === 'file:' || new URLSearchParams(location.search).has('preview');
const fields = {source: $('source'), output: $('output')};
const sourceDrop = $('source-drop');
const scenario = $('scenario');
const stopDialog = $('stop-dialog');
let current = null;
let confirmation = null;
let busy = false;
let online = preview;
let connecting = !preview;
let statusUnverified = false;
let pollTimer;
let checking;
let preparingAnother = false;
let launchRecovery;
let importSupported = preview;
let importedSource;

const stateCopy = {
  queued: ['准备中', 'active', '正在等待后台开始。'],
  running: ['转换中', 'active', '后台正在处理这本书。'],
  validating: ['正在验收', 'active', '正在检查 Markdown 和引用的图片。'],
  passed: ['验收通过', 'good', '打开 Markdown 阅读，或打开结果文件夹查看整套文件。'],
  'needs-review': ['需要复核', 'warning', '先查看验收报告，再核对其中指出的页面或缺失内容。'],
  failed: ['转换失败', 'bad', '查看失败原因。修正问题后，可用下方操作继续。'],
  cancelled: ['已停止', 'warning', '可继续原任务，后台会检查能复用的处理记录。'],
  paused: ['已暂停', 'warning', '查看暂停原因，处理后可以继续原任务。'],
  'budget-exhausted': ['已暂停', 'warning', '后台达到了本次运行限制。处理原因后，可继续原任务。'],
  unverified: ['验收结果待确认', 'warning', '先查看结果文件夹或诊断信息，确认能否取得验收报告。'],
  unknown: ['状态待确认', 'warning', '请重新读取后台状态，确认任务是否仍在运行。'],
};

const phaseCopy = {
  queued: '正在等待后台开始', running: '后台正在转换',
  starting: '正在准备转换', planning: '正在读取 PDF 和页数', 'pdf-plan': '正在读取 PDF 和页数',
  'page-processing': '正在逐页处理 PDF',
  'extract-native': '正在提取 PDF 文字', 'native-extraction': '正在提取 PDF 文字',
  'native-fast-path': '正在提取 PDF 文字', 'native-text': '正在提取 PDF 文字',
  'waiting-local-pdf-slot': '正在等待本机转换资源', 'waiting-for-resources': '正在等待处理资源',
  'render': '正在生成页面图像', rendering: '正在生成页面图像',
  'ocr': '正在识别图片中的文字', 'local-ocr': '正在识别图片中的文字',
  'remote-visual': '正在识别复杂页面', visual: '正在识别复杂页面',
  'reader-ocr': '正在核对扫描页面', 'reader-scan-ocr': '正在核对扫描页面',
  'reader-visual-audit': '正在核对页面内容', 'reader-export': '正在整理 Markdown 文件',
  reader_visual_projection: '正在核对 Markdown 的页面内容',
  merge: '正在组装 Markdown', merging: '正在组装 Markdown', assembling: '正在组装 Markdown',
  validating: '正在独立验收 Markdown 和引用的图片', validation: '正在独立验收 Markdown 和引用的图片',
  smoke: '正在检查转换环境', page_native_extraction: '正在提取 PDF 文字',
  page_route_detection: '正在判断各页需要的处理', conditional_visual_supplement: '正在补全需要识别的页面',
  page_markdown_noise_cleanup: '正在整理页面文字', heading_audit_and_repair: '正在检查标题和章节',
  final_markdown_page_coverage: '正在检查 Markdown 的页面覆盖', independent_acceptance: '正在独立验收 Markdown 和引用的图片',
};

const recognitionNames = {
  'native-text': '原生文字',
  'apple-vision-ocr': 'Apple Vision OCR',
  'apple-vision-ocr-fallback': 'Apple Vision OCR 回退',
  'lan-visual-model': '局域网视觉模型',
  unknown: '识别方式待确认',
};

function text(id, value) {
  if ($(id).textContent !== value) $(id).textContent = value;
}

function visible(id, show) { $(id).hidden = !show; }
function say(message) { text('announcement', message); }
function clearMessage(id) { visible(id, false); text(id, ''); }
function showMessage(id, message) { text(id, message); visible(id, Boolean(message)); }

async function api(path, data) {
  const options = {cache: 'no-store'};
  if (path === '/api/source/import') {
    Object.assign(options, {method: 'POST', headers: {'Content-Type': 'application/pdf', 'X-PDF-Name': encodeURIComponent(data.name)}, body: data});
  } else {
    options.signal = AbortSignal.timeout(path.startsWith('/api/pick') ? 185000 : 45000);
    if (data !== undefined) Object.assign(options, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
    });
  }
  let response;
  try { response = await fetch(path, options); }
  catch { throw uncertainResponse('无法连接本机转换服务。请确认服务仍在运行，再重试。'); }
  let result;
  try { result = await response.json(); }
  catch { throw uncertainResponse('本机转换服务没有返回可读信息。请重新连接。'); }
  if (!response.ok || result.error) {
    const error = new Error(typeof result.error === 'string' ? result.error : result.error?.message || result.message || '操作失败，请重试。');
    const code = result.error?.code;
    error.field = result.field || result.error?.field || ({invalid_source: 'source', unreadable_pdf: 'source', invalid_output: 'output'})[code];
    error.code = code;
    error.task = result.task;
    error.uncertain = response.status >= 500 && !error.task;
    throw error;
  }
  return result;
}

function uncertainResponse(message) {
  const error = new Error(message);
  error.uncertain = true;
  return error;
}

const demoBook = '/示例文件/雨天植物观察.pdf';
const demoOutput = '/示例文件/Markdown';
let demonstration;
let tick;

function demoStatus() {
  if (!demonstration) return {task: null};
  const {started, stopped, outcome, source, run_root} = demonstration;
  const elapsed = Math.max(0, performance.now() - started);
  let status = 'queued';
  let phase = 'starting';
  let done = null;
  if (elapsed >= 900) {
    status = 'running';
    phase = elapsed < 2600 ? 'extract-native' : 'local-ocr';
    done = Math.min(6, Math.floor((elapsed - 900) / 440));
  }
  if (elapsed >= 3650) { status = 'validating'; phase = 'validating'; done = 6; }
  if (outcome === 'failed' && elapsed >= 2200) { status = 'failed'; phase = ''; done = 2; }
  if (elapsed >= 5000 && status !== 'failed') { status = outcome; phase = ''; }
  if (stopped) ({status, phase, done} = stopped);
  const complete = ['passed', 'needs-review'].includes(status);
  return {task: {
    run_id: 'preview', source, run_root, status, phase, done, total: 6,
    active_pages: status === 'running' && done < 6 ? [done + 1] : [],
    can_cancel: ['queued', 'running', 'validating'].includes(status),
    can_resume: ['cancelled', 'failed'].includes(status),
    reason: status === 'failed' ? '示例错误：一页未能读取。' : '',
    review_pages: status === 'needs-review' ? [5] : [],
    markdown: complete ? run_root + '/index.md' : '',
    report: complete ? run_root + '/reports/validation-result.json' : '',
    folder: ['passed', 'needs-review', 'cancelled', 'failed'].includes(status) ? run_root : '',
  }};
}

const demoTransport = {
  status: demoStatus,
  choose: (field) => ({path: field === 'source' ? demoBook : demoOutput}),
  importSource: (file) => ({path: '/示例文件/' + file.name}),
  inspect: (data) => ({...data, total: 6, run_root: data.output.replace(/\/$/, '') + '/' + basename(data.source).replace(/\.pdf$/i, '')}),
  start: (data) => {
    demonstration = {...data, started: performance.now(), outcome: scenario.value};
    return demoStatus();
  },
  cancel: () => {
    demonstration.stopped = {status: 'cancelled', phase: '', done: demoStatus().task.done};
    return demoStatus();
  },
  resume: () => {
    demonstration = {...demonstration, started: performance.now(), stopped: null, outcome: scenario.value};
    return demoStatus();
  },
  open: (kind) => {
    const task = demoStatus().task;
    const contents = {
      markdown: ['Markdown 预览', '# 雨天植物观察\n\n雨停后，记录一片叶子上留下的水珠。'],
      folder: ['结果文件夹预览', task.folder + (task.markdown ? '\n├── index.md\n└── reports/validation-result.json' : '\n仅保留处理记录。')],
      report: ['验收报告预览', task.status === 'passed' ? '示例结论：验收通过。' : '示例结论：第 5 页的图片需要人工核对。'],
    };
    text('preview-title', contents[kind][0]);
    text('preview-content', contents[kind][1]);
    $('preview-result').showModal();
  },
};

const liveTransport = {
  info: () => api('/api/info'),
  status: async () => ({task: liveTask((await api('/api/status')).task)}),
  choose: (kind) => api('/api/pick/' + kind, {}),
  importSource: (file) => api('/api/source/import', file),
  inspect: async (data) => {
    const {preflight} = await api('/api/preflight', data);
    return {source: preflight.source, total: preflight.total_pages, sha256: preflight.source_sha256,
      run_root: preflight.run_root, token: preflight.token, resume_run_id: preflight.resume_run_id};
  },
  start: async (data) => ({task: liveTask((await api('/api/start', data)).task)}),
  cancel: async (run_id) => ({task: liveTask((await api('/api/cancel', {run_id})).task)}),
  resume: async (run_id) => ({task: liveTask((await api('/api/resume', {run_id})).task)}),
  open: (kind, run_id) => api('/api/open', {kind: kind === 'folder' ? 'directory' : kind, run_id}),
};
const transport = preview ? demoTransport : liveTransport;

function liveTask(task) {
  if (!task) return null;
  const canOpenMarkdown = task.validation_status === 'passed' && task.can_open_markdown === true;
  let status = task.status;
  if (status === 'completed') status = canOpenMarkdown ? 'passed' : 'unverified';
  if (status === 'needs-review' && task.validation_status === 'not-run') status = 'unverified';
  const previousCheckpoint = active(task) && timestamp(task.progress_updated_at) < timestamp(task.attempt);
  return {...task, status, total: task.total_pages, done: task.completed_pages,
    ...(previousCheckpoint ? {
      phase: null, phase_label: null, done: null, failed_pages: null,
      current_page: null, active_pages: [], progress_updated_at: null, progress_freshness: 'awaiting-checkpoint',
    } : {}),
    reason: task.reason || (!['queued', 'running', 'passed'].includes(status) ? task.message : ''),
    markdown: canOpenMarkdown ? task.markdown_path : '', folder: task.can_open_directory ? task.run_root : '',
    report: task.can_open_report ? task.validation_report_path : '', log: task.can_open_log ? task.log_path : ''};
}

function basename(path) { return (path || '').split(/[\\/]/).filter(Boolean).at(-1) || ''; }
function naturalNumber(value) { return Number.isSafeInteger(value) && value >= 0; }
function active(task) { return ['queued', 'running', 'validating'].includes(task?.status); }
function timestamp(value) { return typeof value === 'string' ? Date.parse(value) : NaN; }

function taskState(task) {
  if (!task) return ['等待开始', 'idle', ''];
  if (task.status === 'running' && task.progress_freshness !== 'stale' &&
      ['independent_acceptance', 'validating', 'validation'].includes(task.phase)) return stateCopy.validating;
  return stateCopy[task.status] || stateCopy.unknown;
}

function nextStep(task, fallback) {
  if (task?.status === 'failed' && task.recovery_hint) return task.recovery_hint;
  if (task?.status === 'failed' && !task.can_resume) return '查看失败原因，再重新选择来源或保存位置。';
  if (task?.status === 'needs-review' && task.review_pages?.length) return '文件校验已通过。请打开读者层验收报告，核对待复核页面。';
  if (task?.status === 'needs-review' && !task.report) return '查看现有文件或诊断信息，核对缺失的内容和验收证据。';
  if (task?.status === 'unverified' && !task.folder) return '查看诊断信息，确认能否取得验收报告。';
  return fallback;
}

function resultNote(task) {
  if (task?.status === 'passed') return '移动结果时，请一起保留 Markdown 和其中引用的图片。';
  const pages = task?.review_pages;
  if (task?.status !== 'needs-review' || !Array.isArray(pages) || !pages.length) return '';
  const listed = '请核对第 ' + pages.slice(0, 6).join('、') + ' 页';
  return pages.length > 6 ? listed + '等，共 ' + pages.length + ' 页。' : listed + '。';
}

function formatClock(value) {
  const instant = timestamp(value);
  return Number.isFinite(instant)
    ? new Intl.DateTimeFormat('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit'}).format(instant)
    : '';
}

function formatUpdate(value, label) {
  const clock = formatClock(value);
  return clock ? label + '更新于 ' + clock : '';
}

function formatElapsed(seconds) {
  if (!naturalNumber(seconds)) return '';
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const parts = [];
  if (hours) parts.push(hours + ' 小时');
  if (hours || minutes) parts.push(minutes + ' 分');
  parts.push(seconds % 60 + ' 秒');
  return parts.join(' ');
}

function pagePosition(task, total) {
  const reported = task.active_pages === undefined ? [task.current_page] : task.active_pages;
  if (!Array.isArray(reported)) return '';
  const pages = [...new Set(reported.filter((page) => naturalNumber(page) && page > 0 && (total === null || page <= total)))];
  pages.sort((left, right) => left - right);
  if (!pages.length) return '';
  return pages.length === 1 ? '当前第 ' + pages[0] + ' 页' : '并行处理第 ' + pages.join('、') + ' 页';
}

function renderProgress(task, fallback) {
  const running = active(task);
  const freshness = task?.progress_freshness;
  const stale = freshness === 'stale';
  const phase = running ? phaseCopy[task.phase] || task.phase_label : '';
  showMessage('phase', phase ? (!online || stale ? '上次记录：' + phase : phase) : online && running ? fallback : '');
  const elapsed = formatElapsed(task?.elapsed_seconds);
  showMessage('elapsed', elapsed ? (!online ? '上次记录用时 ' : running ? '已用时 ' : '本次用时 ') + elapsed : '');
  const started = formatClock(task?.attempt);
  const ended = formatClock(task?.attempt_ended_at);
  showMessage('attempt-times', [started && '本次开始于 ' + started, ended && '本次结束于 ' + ended].filter(Boolean).join(' · '));
  const progressUpdate = formatUpdate(task?.progress_updated_at, '进度');
  const stateUpdate = !running && task?.status !== 'unknown' ? formatUpdate(task?.updated_at, '状态') : '';
  showMessage('updated', progressUpdate || stateUpdate);
  $('progress-freshness').toggleAttribute('data-stale', stale);
  showMessage('progress-freshness', online && running
    ? stale ? '进度记录已过期，以下为最后一次确认的进度。'
      : freshness === 'awaiting-checkpoint' ? '正在等待本次运行的进度记录。' : ''
    : '');

  const total = naturalNumber(task?.total) && task.total > 0 ? task.total : null;
  const done = task?.done;
  const measured = total !== null && naturalNumber(done) && done <= total;
  const full = measured && done === total;
  const percent = full ? 100 : measured ? Math.min(99, Math.floor(done * 100 / total)) : null;
  const count = measured ? '已处理 ' + done + ' / ' + total + ' 页'
    : total !== null ? '全书 ' + total + ' 页' : naturalNumber(done) ? '已处理 ' + done + ' 页' : '';
  const failed = naturalNumber(task?.failed_pages) && task.failed_pages > 0 ? '失败 ' + task.failed_pages + ' 页' : '';
  const position = online && running && !stale && freshness !== 'awaiting-checkpoint' && freshness !== 'not-running'
    ? pagePosition(task, total) : '';
  visible('measurement', running || Boolean(count || failed));
  showMessage('page-total', [count, failed].filter(Boolean).join(' · '));
  showMessage('page-position', position);
  visible('page-percent', measured);
  text('page-percent', measured ? percent + '%' : '');
  const progress = $('pages-done');
  visible('pages-done', running || measured);
  if (measured) {
    if (progress.getAttribute('max') !== String(total)) progress.max = total;
    if (!progress.hasAttribute('value') || progress.value !== done) progress.value = done;
    const description = count + '，' + percent + '%';
    if (progress.getAttribute('aria-valuetext') !== description) progress.setAttribute('aria-valuetext', description);
  } else {
    for (const attribute of ['max', 'value', 'aria-valuetext']) progress.removeAttribute(attribute);
  }
  let note = '';
  if (running && !measured) {
    const unknown = total === null ? (naturalNumber(done) ? '全书页数' : '已处理页数和全书页数') : '已处理页数';
    note = unknown + '尚未确认，暂时无法计算百分比。';
  } else if (full && task.status !== 'passed') {
    note = '全部页面已处理。验收通过后才可打开 Markdown。';
  }
  showMessage('progress-note', note);
}

function render() {
  const task = preparingAnother ? null : current;
  const disconnected = !online && !connecting;
  const [label, tone, next] = taskState(task);
  const lockSetup = busy || !online || Boolean(launchRecovery) || active(task);
  const previouslyFocused = document.activeElement;
  for (const field of Object.keys(fields)) {
    fields[field].readOnly = lockSetup;
    $('pick-' + field).disabled = lockSetup;
  }
  sourceDrop.toggleAttribute('data-drop-enabled', importSupported && !lockSetup);
  visible('source-drop-hint', importSupported && !lockSetup);
  if (lockSetup) sourceDrop.removeAttribute('data-dragging');
  scenario.disabled = busy || active(task);
  $('submit').disabled = lockSetup;
  text('submit', busy ? '正在处理…' : active(task) ? '当前有一本书在转换' : confirmation?.resume_run_id ? '继续原任务' : confirmation ? '开始转换' : '检查保存位置');
  visible('idle', !task && !disconnected);
  visible('task', Boolean(task) || disconnected);
  visible('connection', disconnected);
  visible('book', Boolean(task));
  text('badge', connecting ? '正在连接' : disconnected ? (statusUnverified ? '状态待确认' : '连接中断') : label);
  $('badge').dataset.tone = disconnected ? 'warning' : tone;
  const connectionMessage = statusUnverified ? '本机服务暂时无法核对任务记录。' : '暂时无法读取后台状态。';
  text('connection-text', connectionMessage + (task ? '以下为最近一次取得的信息。上次状态：' + label + '。'
    : statusUnverified ? '请重试查询。' : '请确认本机服务已启动。'));
  text('book', basename(task?.source));
  renderProgress(task, next);
  visible('execution-path', task?.task_type === 'hybrid-pdf');
  const counts = task?.page_recognition_counts;
  const recognition = Object.entries(recognitionNames)
    .filter(([route]) => naturalNumber(counts?.[route]) && counts[route] > 0)
    .map(([route, label]) => label + ' ' + counts[route] + ' 页');
  showMessage('page-recognition', recognition.join(' · '));
  visible('decision', Boolean(task) && !active(task));
  text('next-step', nextStep(task, next));
  showMessage('result-note', resultNote(task));
  visible('diagnostics', Boolean(task?.reason));
  text('diagnostic-text', task?.reason || '');
  const actions = {
    cancel: task?.can_cancel, resume: task?.can_resume,
    markdown: task?.status === 'passed' && task.markdown,
    folder: task?.folder, report: task?.report, log: task?.log && task.status !== 'passed',
    'new-book': task && !active(task) && task.status !== 'unknown',
  };
  for (const [id, allowed] of Object.entries(actions)) {
    visible(id, Boolean(allowed));
    $(id).disabled = busy || !online;
  }
  $('confirm-stop').disabled = busy || !online || !task?.can_cancel;
  visible('result-paths', Boolean(task?.folder || task?.report));
  text('actual-folder', task?.folder || '');
  for (const id of ['report-label', 'actual-report']) visible(id, Boolean(task?.report));
  text('actual-report', task?.report || '');
  if (previouslyFocused?.closest('#task') && previouslyFocused.hidden) {
    for (const id of ['resume', 'markdown', 'report', 'folder', 'log', 'new-book', 'reconnect']) {
      if (!$(id).hidden && !$(id).disabled && $(id).getClientRects().length) {
        $(id).focus();
        break;
      }
    }
  }
}

function updateTask(next) {
  if (current?.run_id && current.run_id === next?.run_id && timestamp(next.attempt) < timestamp(current.attempt)) {
    render();
    return;
  }
  const changed = current?.run_id !== next?.run_id || current?.attempt !== next?.attempt || current?.status !== next?.status ||
    current?.phase !== next?.phase || current?.progress_freshness !== next?.progress_freshness;
  current = next;
  if (active(next)) preparingAnother = false;
  render();
  if (next && changed && !preparingAnother) {
    say([taskState(next)[0], $('phase').textContent, $('progress-freshness').textContent].filter(Boolean).join('。'));
  }
}

function watch() {
  window.clearTimeout(pollTimer);
  if (!busy && (!online || active(current) || current?.status === 'unknown')) {
    pollTimer = window.setTimeout(refresh, preview ? 230 : 1000);
  }
}

function refresh() {
  if (checking) return checking;
  if (busy) return Promise.resolve();
  checking = (async () => {
    try {
      const result = await transport.status();
      if (connecting && result.task) {
        setSource(result.task.source || '', result.task.imported_source);
        fields.output.value = result.task.output_root || '';
      }
      if (!online && !preview) say('已连接本机转换服务。');
      connecting = false;
      online = true;
      statusUnverified = false;
      if (launchRecovery) {
        const found = result.task?.run_root === launchRecovery.run_root && result.task?.source_sha256 === launchRecovery.sha256;
        launchRecovery = null;
        if (found) {
          preparingAnother = false;
          clearMessage('form-error');
          showMessage('action-message', '已找回本次转换，任务编号保持不变。');
        } else {
          showMessage('form-error', '未查到本次启动记录。请重新检查保存位置，再开始转换。');
        }
      }
      updateTask(result.task || null);
    } catch (error) {
      const unverified = ['invalid_registration', 'backend_state_unavailable'].includes(error.code);
      if (online || statusUnverified !== unverified) {
        say(unverified ? '状态待确认。本机服务暂时无法核对任务记录。' : '连接中断。暂时无法读取后台状态。');
      }
      statusUnverified = unverified;
      connecting = false;
      online = false;
      render();
    } finally { watch(); }
  })().finally(() => { checking = null; });
  return checking;
}

function resetConfirmation() {
  confirmation = null;
  visible('confirmation', false);
}

function clearError(field) {
  fields[field].removeAttribute('aria-invalid');
  clearMessage(field + '-error');
}

function fieldError(field, message) {
  fields[field].setAttribute('aria-invalid', 'true');
  showMessage(field + '-error', message);
}

function resetFieldFeedback(field) {
  resetConfirmation();
  clearError(field);
  clearMessage('form-error');
}

function setSource(path, imported = false) {
  importedSource = imported ? path : undefined;
  fields.source.value = imported ? basename(path) : path;
}

for (const field of Object.keys(fields)) {
  fields[field].addEventListener('input', () => {
    if (field === 'source') importedSource = undefined;
    resetFieldFeedback(field);
    render();
  });
  $('pick-' + field).addEventListener('click', async () => {
    clearMessage('form-error');
    const selected = await operate(async () => {
      const selection = await transport.choose(field);
      if (!selection.path) return false;
      if (field === 'source') setSource(selection.path);
      else fields[field].value = selection.path;
      resetFieldFeedback(field);
      return true;
    }, {errorTarget: 'form-error'});
    if (selected === true) fields[field].focus();
    else $('pick-' + field).focus();
  });
}

function isFileDrag(event) {
  return event.dataTransfer?.types.includes('Files');
}

sourceDrop.addEventListener('dragover', (event) => {
  if (!isFileDrag(event) || !sourceDrop.hasAttribute('data-drop-enabled')) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = 'copy';
  sourceDrop.setAttribute('data-dragging', '');
});
sourceDrop.addEventListener('dragleave', (event) => {
  if (!sourceDrop.contains(event.relatedTarget)) sourceDrop.removeAttribute('data-dragging');
});
sourceDrop.addEventListener('drop', async (event) => {
  sourceDrop.removeAttribute('data-dragging');
  if (!isFileDrag(event) || !sourceDrop.hasAttribute('data-drop-enabled')) return;
  event.preventDefault();
  resetFieldFeedback('source');
  const files = event.dataTransfer.files;
  if (files.length !== 1 || !files[0].name.toLowerCase().endsWith('.pdf')) {
    const message = '请一次拖入一本 PDF 文件。';
    fieldError('source', message);
    say(message);
    render();
    return;
  }
  const file = files[0];
  say('正在添加 PDF。');
  const imported = await operate(async () => {
    const {path} = await transport.importSource(file);
    setSource(path, true);
    say('已添加 ' + file.name + '。请检查保存位置。');
    return true;
  }, {errorTarget: 'form-error'});
  if (imported === true || imported?.field === 'source') fields.source.focus();
});
// Keep a drop outside the input area from navigating to the local file.
for (const type of ['dragover', 'drop']) {
  document.addEventListener(type, (event) => { if (isFileDrag(event)) event.preventDefault(); });
}

async function operate(work, {errorTarget = 'action-message', refreshAfter = false} = {}) {
  if (busy || !online) return;
  busy = true;
  window.clearTimeout(pollTimer);
  render();
  try {
    if (checking) await checking;
    if (!online) return;
    return await work();
  } catch (error) {
    if (error.task && !preview) { preparingAnother = false; updateTask(liveTask(error.task)); }
    if (['preflight_changed', 'package_exists', 'launch_failed'].includes(error.code)) resetConfirmation();
    if (Object.hasOwn(fields, error.field)) fieldError(error.field, error.message);
    else showMessage(errorTarget, error.message);
    return error;
  } finally {
    busy = false;
    render();
    if (refreshAfter) await refresh();
    else watch();
  }
}

$('setup-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (busy || !online || launchRecovery || (!preparingAnother && active(current))) return;
  clearMessage('form-error');
  clearMessage('action-message');
  for (const field of Object.keys(fields)) clearError(field);
  const data = {source: importedSource || fields.source.value.trim(), output: fields.output.value.trim()};
  if (!/\.pdf$/i.test(data.source)) fieldError('source', '请选择一个 PDF 文件。');
  if (!data.output) fieldError('output', '请选择保存 Markdown 的文件夹。');
  const invalid = Object.values(fields).find((field) => field.hasAttribute('aria-invalid'));
  if (invalid) { invalid.focus(); return; }
  const plan = confirmation;
  const starting = Boolean(plan);
  const outcome = await operate(async () => {
    if (!starting) {
      confirmation = await transport.inspect(data);
      text('planned-folder', confirmation.run_root);
      text('source-pages', naturalNumber(confirmation.total) && confirmation.total > 0 ? '全书 ' + confirmation.total + ' 页' : '整本转换');
      text('verified-source', confirmation.source || data.source);
      text('source-hash', confirmation.sha256 || '');
      visible('source-details', Boolean(confirmation.sha256));
      visible('confirmation', true);
      say('保存位置已确认。可以开始转换。');
      return true;
    }
    let result;
    try {
      result = plan.resume_run_id
        ? await transport.resume(plan.resume_run_id)
        : await transport.start({...data, run_root: plan.run_root, sha256: plan.sha256, preflight_token: plan.token});
    } catch (error) {
      if (error.uncertain) {
        launchRecovery = plan;
        resetConfirmation();
        error.message = '启动回执待确认。正在查询本机任务，请等待。';
      }
      throw error;
    }
    preparingAnother = false;
    resetConfirmation();
    updateTask(result.task);
    return true;
  }, {errorTarget: 'form-error', refreshAfter: starting});
  const found = starting && current?.run_root === plan.run_root;
  if (outcome?.field && Object.hasOwn(fields, outcome.field)) fields[outcome.field].focus();
  else if (!online) $('reconnect').focus();
  else if (found && !$('cancel').hidden) $('cancel').focus({preventScroll: true});
  else if (found && !$('new-book').hidden) $('new-book').focus({preventScroll: true});
  else $('submit').focus({preventScroll: true});
});

$('reconnect').addEventListener('click', refresh);
$('cancel').addEventListener('click', () => {
  stopDialog.returnValue = 'back';
  stopDialog.showModal();
});
stopDialog.addEventListener('close', async () => {
  if (stopDialog.returnValue !== 'stop' || !current?.can_cancel) return;
  clearMessage('action-message');
  await operate(async () => updateTask((await transport.cancel(current.run_id)).task), {refreshAfter: true});
  if (!$('resume').hidden) $('resume').focus();
  else if (!$('cancel').hidden) $('cancel').focus();
});
$('resume').addEventListener('click', async () => {
  clearMessage('action-message');
  await operate(async () => updateTask((await transport.resume(current.run_id)).task), {refreshAfter: true});
  if (!$('cancel').hidden) $('cancel').focus();
  else if (!$('resume').hidden) $('resume').focus();
});
for (const kind of ['markdown', 'folder', 'report', 'log']) {
  $(kind).addEventListener('click', async () => {
    clearMessage('action-message');
    await operate(async () => {
      await transport.open(kind, current.run_id);
      if (!preview) showMessage('action-message', '已向系统发送打开请求。');
    });
    if (!preview) $(kind).focus();
  });
}
$('new-book').addEventListener('click', () => {
  preparingAnother = true;
  setSource('');
  for (const field of Object.keys(fields)) resetFieldFeedback(field);
  clearMessage('action-message');
  render();
  fields.source.focus();
});

document.addEventListener('visibilitychange', () => {
  if (!document.hidden && !preview) refresh();
});
if (!preview) {
  window.addEventListener('offline', refresh);
  window.addEventListener('online', refresh);
}
if (preview) {
  document.documentElement.dataset.mode = 'preview';
  visible('demo', true);
  visible('source-drop-note', false);
  if (location.protocol === 'file:') visible('mode-link', false);
  else {
    $('mode-link').href = location.pathname;
    text('mode-link', '返回实际转换');
  }
}
render();
refresh().then(async () => {
  if (preview) return;
  try {
    const info = await transport.info();
    importSupported = info.pdf_import === true;
    if (!fields.output.value && !current && !busy) fields.output.value = info.default_output_root || '';
    render();
  } catch {
    // The output field still accepts a path if the default cannot be read.
  }
});
