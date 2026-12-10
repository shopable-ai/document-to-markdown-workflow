'use strict';

const byId = id => document.getElementById(id);
const views = ['convert', 'queue', 'results', 'formats'];
const sample = { name: '山间手记.pdf', size: 2480000, demo: true };
const folders = ['/演示/文稿/Markdown', '/演示/下载/Markdown'];
const descriptions = {
  pass: '阅读样书的页进度，等独立验收通过后打开 Markdown。',
  review: '全部选页处理后，在验收报告中发现一处需要核对的图示。',
  semantic: '文件校验已通过，仍有两页内容需要人工核对。',
  failure: '组装结果时写入失败。核对失败原因，并在任务允许时从原记录继续。',
  cancel: '演练停止确认、保留进度，以及从同一任务继续。',
  offline: '连接断开时隐藏当前进度，重新连接后读取一条新的快照。',
  unknown: '页已处理，暂时读取不到独立验收结论。',
  waiting: '等待资源时只显示实际阶段，收到页数后再显示进度。',
};
const processing = { kind: 'running', pages: 3, stage: '提取页面文字', page: 4 };
const verifying = { kind: 'verifying', pages: 12, stage: '核对正文、结构和引用文件' };
const passed = { kind: 'passed', pages: 12, stage: '独立验收通过' };
const caseSteps = {
  pass: [processing, verifying, passed],
  review: [processing, verifying, { kind: 'review', pages: 12, stage: '第 7 页图示的方向待核对' }],
  semantic: [processing, verifying, { kind: 'review', pages: 12, stage: '文件校验通过 · 内容需要复核', unresolved: [7, 11] }],
  failure: [processing, { kind: 'failure', pages: 8, stage: '写入结果目录失败' }],
  cancel: [processing, verifying, passed],
  offline: [processing, { kind: 'offline', stage: '状态连接断开' }, { kind: 'running', pages: 6, page: 7, stage: '提取页面文字' }, verifying, passed],
  unknown: [processing, verifying, { kind: 'unknown', pages: 12, stage: '暂未取得独立验收报告' }],
  waiting: [{ kind: 'waiting', stage: '等待本机转换资源' }, processing, verifying, passed],
};
const labels = {
  queued: ['准备中', 'neutral'], running: ['转换中', 'neutral'], waiting: ['等待资源', 'neutral'],
  verifying: ['正在验收', 'neutral'], passed: ['验收通过', 'pass'], review: ['需要复核', 'review'],
  failure: ['转换失败', 'failure'], cancelled: ['已停止', 'neutral'], offline: ['连接中断', 'review'],
  unknown: ['验收结果待确认', 'review'],
};
const activeKinds = ['queued', 'running', 'waiting', 'verifying'];
const sampleParagraphs = ['出发时，石阶仍是湿的。我们沿着溪流辨认前一夜的水位。', '下山前，把经过的岔路和观察结果记在同一页。'];
const sampleReports = {
  passed: { status: 'passed', selected_pages: 12, processed_pages: 12, reader_entry: 'index.md' },
  review: { status: 'needs-review', selected_pages: 12, processed_pages: 12, example_issue: { page: 7, topic: '流程图箭头方向', value: 'Unknown' } },
  failure: { status: 'failed', stage: '写入结果目录', example_issue: '输出目录不可写' },
};
const batchSamples = ['林间地图.pdf', '潮汐笔记.pdf', '地形课堂.pdf'];
let view = 'convert';
let selected = null;
let issue = '';
let folder = folders[0];
let checked = false;
let current = null;
let runSerial = 0;
let resultFilter = 'all';
let batchDraft = [];
let batchIssue = '';
let batchOutcome = 'mixed';
let batchFolder = '/演示/文稿/本批PDF';
let batch = null;
let batchSerial = 0;
let dialogTrigger = null;
const results = new Map();

function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, character => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[character]);
}

function button(action, text, kind = '') {
  return `<button type="button" data-action="${action}" class="${kind}">${text}</button>`;
}

function link(url, text, kind = '') {
  return `<a class="button ${kind}" href="${url}">${text}</a>`;
}

function badge(kind) {
  const [label, tone] = labels[kind];
  return `<span class="pill ${tone}">${label}</span>`;
}

function announce(text) {
  byId('announcer').textContent = text;
}

function setView(focus = true) {
  const target = location.hash.slice(1);
  if (target === 'main') { byId('main').focus(); return; }
  view = views.includes(target) ? target : 'convert';
  for (const key of views) byId(key).hidden = key !== view;
  document.querySelectorAll('nav a').forEach(anchor => {
    if (anchor.hash === '#' + view) anchor.setAttribute('aria-current', 'page');
    else anchor.removeAttribute('aria-current');
  });
  if (view === 'results') renderResults();
  if (focus) byId(view + '-title').focus();
}

function row(label, value) {
  return `<div><dt>${label}</dt><dd>${value}</dd></div>`;
}

function fileName(file) {
  return `<strong class="filename" dir="auto">${escapeHTML(file.name)}</strong>`;
}

function fileSize(bytes) {
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 1 }).format(bytes / 1000000) + ' MB';
}

function chooseSource(files) {
  if (!files.length) return;
  if (files.length !== 1 || !/\.pdf$/i.test(files[0].name) || !files[0].size) {
    if (files.length > 1) issue = '单本转换每次接收一份 PDF。请重新选择，或进入批量与队列。';
    else if (!/\.pdf$/i.test(files[0].name)) issue = '请选择 PDF 文件。其他格式的接入范围可在“格式与资源”查看。';
    else issue = '这份 PDF 是空文件，请选择有内容的 PDF。';
    renderSingle(selected ? 'replace-file' : 'choose-file');
    announce(issue);
    return;
  }
  useSource({ name: files[0].name, size: files[0].size, demo: false });
}

function useSource(file) {
  issue = '';
  selected = file;
  checked = false;
  renderSingle('check');
  announce(`已选择 ${file.name}。请确认保存位置。`);
}

function renderSingle(focusAction) {
  const panel = byId('single-panel');
  if (current) panel.innerHTML = renderTask(current);
  else if (selected) {
    panel.innerHTML = `
      <h2>确认转换</h2>
      <dl class="facts">
        ${row('来源', fileName(selected) + ` <span class="fine muted">PDF · ${fileSize(selected.size)}${selected.demo ? ' · 演示样书' : ''}</span>`)}
        ${row('页码范围', '整本')}
        ${row('保存到', `<span>${escapeHTML(folder)}</span> <span class="fine muted">（示例）</span>`)}
      </dl>
      ${issue ? `<p class="notice review">${escapeHTML(issue)} 当前仍选择 ${fileName(selected)}。</p>` : ''}
      ${checked ? `<p class="notice">模拟检查通过。预计结果目录为 <strong>${escapeHTML(folder)}/${nextRunId()}</strong>。</p>` : '<p class="fine muted">请先检查输入和保存位置。</p>'}
      <div class="actions">${checked ? button('start', '开始转换', 'primary') : button('check', '检查位置', 'primary')}${button('folder', '更改保存位置')}${button('replace-file', '更换文件')}</div>`;
  } else {
    panel.innerHTML = `
      <h2>选择 PDF</h2>
      <div id="single-drop" class="drop" role="group" aria-label="选择或拖入一份 PDF">
        <span class="upload-mark" aria-hidden="true">↑</span>
        <strong>将一本 PDF 拖到这里</strong>
        <span class="fine muted">每次转换一份文件，默认处理整本。</span>
        <div class="actions">${button('choose-file', '选择 PDF', 'primary')}${button('demo-file', '使用样书')}</div>
      </div>
      ${issue ? `<p class="notice review">${escapeHTML(issue)}</p>` : ''}`;
  }
  if (focusAction) panel.querySelector('[data-action="' + focusAction + '"]')?.focus();
}

function nextRunId() {
  return 'S-' + String(runSerial + 1).padStart(3, '0');
}

function checkLocations() {
  if (!selected) return;
  checked = true;
  renderSingle('start');
  announce('模拟位置检查通过，可以开始转换。');
}

function start() {
  if (!selected || current || !checked) return;
  current = {
    id: nextRunId(), source: selected, folder,
    scenario: byId('scenario').value, step: -1, kind: 'queued', stage: '等待后台开始', attempt: 1, observedAt: new Date(),
  };
  runSerial += 1;
  byId('scenario').disabled = true;
  renderSingle('advance');
  announce('已提交模拟任务，等待开始。');
}

function applySnapshot(snapshot) {
  const pages = current.source.demo ? snapshot.pages : undefined;
  const page = current.source.demo ? snapshot.page : undefined;
  const previous = current.pages;
  const observedAt = snapshot.kind === 'offline' ? current.observedAt : new Date();
  Object.assign(current, snapshot, { pages, page, observedAt });
  if (snapshot.kind === 'offline') current.lastKnown = previous;
  if (Object.hasOwn(sampleReports, snapshot.kind) || snapshot.kind === 'unknown') results.set(current.id, { ...current });
  else results.delete(current.id);
  renderSingle(primaryTaskAction(snapshot.kind));
  const coverage = pages === undefined ? '' : `，已处理 ${pages} / 12 页`;
  announce(`${labels[snapshot.kind][0]}，${snapshot.stage}${coverage}。`);
}

function primaryTaskAction(kind) {
  if (activeKinds.includes(kind)) return 'advance';
  return ({ passed: 'markdown', review: 'report', failure: 'report', cancelled: 'resume', offline: 'advance', unknown: 'check-report' })[kind];
}

function advance() {
  const next = caseSteps[current.scenario][current.step + 1];
  if (!next) return;
  current.step += 1;
  applySnapshot(next);
}

function renderTask(task) {
  const active = activeKinds.includes(task.kind);
  const status = task.kind;
  const hints = {
    waiting: '获得转换资源后会更新阶段。',
    verifying: '独立验收正在检查结果。通过后即可打开成品。',
    passed: '复制或移动时请保留整个结果目录。样例为纯文字。',
    review: '打开验收报告，定位示例问题。现有文件可用于复核。',
    failure: '示例原因：输出目录不可写。恢复原目录的写入权限后，在原任务继续。',
    cancelled: '已模拟确认后台退出。继续前需核对原任务、来源和写入状态；样本保留已记录的页进度。',
    offline: '当前状态暂不可用。请重新连接并读取新快照。',
    unknown: '目前没有可用的独立验收结果。可以重新读取报告状态。',
  };
  let actions = '';
  if (active) actions = button('advance', '下一条模拟快照', 'primary') + button('cancel', '停止转换');
  if (status === 'offline') actions = button('advance', '模拟重新连接', 'primary');
  if (status === 'cancelled') actions = button('resume', '继续原任务', 'primary');
  if (status === 'passed') actions = button('markdown', '打开 Markdown', 'primary') + button('directory', '打开结果目录');
  if (status === 'review') actions = button('report', '查看验收报告', 'primary') + button('directory', '打开复核目录');
  if (status === 'failure') actions = button('report', '查看失败详情', 'primary') + button('resume', '恢复写入权限后继续');
  if (status === 'unknown') actions = button('check-report', '模拟重新读取验收', 'primary');
  if (!active && status !== 'offline') actions += button('new', '转换另一本');
  const hint = task.unresolved ? '需要检查第 7、11 页。打开读者层报告查看待复核内容。' : hints[status];
  const tone = labels[status][1];
  const progress = task.pages === undefined ? '' : `
    <div class="progress-panel"><label for="page-progress">已处理页面</label>
      <progress id="page-progress" max="12" value="${task.pages}">${task.pages} / 12</progress>
      <strong>${task.pages} / 12 页</strong>
    </div>`;
  const lastSeen = status === 'offline' && task.lastKnown !== undefined ? row('上次记录', `${task.lastKnown} / 12 页 · 断开前的模拟快照`) : '';
  return `
    <div class="summary-row"><h2 class="filename" dir="auto">${escapeHTML(task.source.name)}</h2>${badge(status)}</div>
    <dl class="facts">
      ${row('当前阶段', task.stage + (task.page ? ` · 第 ${task.page} 页` : ''))}
      ${row(status === 'offline' ? '最后接收' : '最近接收', `<time datetime="${task.observedAt.toISOString()}">${task.observedAt.toLocaleTimeString('zh-CN', { hour12: false })}</time> <span class="fine muted">（模拟快照）</span>`)}
      ${row('保存到', `${escapeHTML(task.folder)} <span class="fine muted">（示例）</span>`)}
      ${lastSeen}
    </dl>
    ${progress}
    ${hint ? `<p class="notice ${tone}">${hint}</p>` : ''}
    <div class="actions">${actions}</div>
    <details class="extra"><summary>任务详情</summary><p class="fine muted">模拟任务 ${task.id} · 第 ${task.attempt} 次运行 · 整本 PDF · 逐页智能识别</p>
    ${status === 'passed' ? button('report', '查看验收报告') : ''}</details>`;
}

function confirmCancel() {
  showDialog('停止这次转换？', `<p>确认后台任务停止后会保留已登记的结果和进度。可以在条件满足时继续原任务。</p>
    <div class="actions"><form method="dialog"><button type="submit" autofocus>返回任务</button></form>${button('confirm-cancel', '确认停止转换')}</div>`);
}

function cancelTask() {
  byId('dialog').close();
  applySnapshot({ kind: 'cancelled', stage: '转换已取消', pages: current.pages });
}

function resume() {
  const pages = current.pages;
  if (current.kind === 'failure') {
    current.scenario = 'pass';
    current.step = 0;
  }
  current.attempt += 1;
  applySnapshot({ kind: 'queued', stage: '等待继续原任务', pages });
}

function newTask() {
  current = null;
  selected = null;
  issue = '';
  byId('scenario').disabled = false;
  renderSingle('choose-file');
  announce('可以选择下一份 PDF。');
}

function showDialog(title, body) {
  const dialog = byId('dialog');
  if (!dialog.open) dialogTrigger = document.activeElement;
  byId('dialog-title').textContent = title;
  byId('dialog-body').innerHTML = body;
  if (!dialog.open) dialog.showModal();
  (dialog.querySelector('[autofocus]') || dialog.querySelector('.dialog-head button')).focus();
}

function chooseFolder() {
  showDialog('更改保存位置（模拟）', `
    <form data-form="folder"><fieldset><legend>选择一个示例目录</legend>
    ${folders.map((value, index) => `<label class="radio-option"><input type="radio" name="folder" value="${index}" ${folder === value ? 'checked' : ''}>${escapeHTML(value)}</label>`).join('')}
    </fieldset><div class="actions"><button class="primary" type="submit">确认保存位置</button></div></form>`);
}

function resultActions(task, showDirectory = true) {
  const item = escapeHTML(task.id);
  const itemButton = (action, label, kind) => button(action + ':' + item, label, kind);
  if (task.kind === 'passed') return itemButton('markdown', '打开 Markdown', 'primary') + (showDirectory ? itemButton('directory', '打开结果目录') : '');
  if (task.kind === 'review') return itemButton('report', '查看验收报告', 'primary') + (showDirectory ? itemButton('directory', '打开复核目录') : '');
  if (task.kind === 'failure') return itemButton('report', '查看失败详情', '');
  return '<p class="fine muted">暂未取得这个转换记录的独立验收报告。</p>';
}

function renderResults() {
  const section = byId('result-content');
  const filtered = [...results.values()].reverse().filter(result => resultFilter === 'all' || result.kind === resultFilter);
  section.innerHTML = `<div class="surface"><div class="summary-row"><h2>转换记录</h2><div><label class="fine" for="result-filter">按状态筛选</label>
    <select id="result-filter">${[['all','全部'], ['passed','通过'], ['review','需复核'], ['failure','失败'], ['unknown','验收状态未知']].map(([value, label]) => `<option value="${value}" ${resultFilter === value ? 'selected' : ''}>${label}</option>`).join('')}</select></div></div>
    ${filtered.length ? `<ul class="list">${filtered.map(task => `<li><div class="summary-row"><div>${fileName(task.source)}<p class="fine muted">${escapeHTML(task.id)} · ${escapeHTML(task.folder)}</p></div>${badge(task.kind)}</div><div class="actions">${resultActions(task)}</div></li>`).join('')}</ul>` :
    `<p class="muted">${results.size ? '这个状态下暂无转换记录。' : '完成一次演练后，可在此找回结果、复核项或失败记录。'}</p><div class="actions">${link('#convert', '进入单本转换', 'primary')}</div>`}</div>`;
}

function markdown(task) {
  if (task.kind !== 'passed') return;
  showDialog('Markdown · 演示样例', `<p class="muted fine">这是预览自带的固定样例，所选 PDF 的内容没有进入转换。</p>
    <article class="notice"><h3>山间手记</h3>${sampleParagraphs.map(text => `<p>${text}</p>`).join('')}</article>
    <div class="actions">${button('download-markdown', '下载样例 Markdown', 'primary')}</div>`);
}

function directory(task) {
  if (!['passed', 'review'].includes(task.kind)) return;
  const primary = task.kind === 'passed' ? button('markdown:' + task.id, '打开 Markdown') : button('review-draft:' + task.id, '查看待复核稿');
  const reportName = task.unresolved ? 'reports/reader-visual-validation.json' : 'reports/validation-result.json';
  showDialog(task.kind === 'passed' ? '结果目录 · 演示' : '复核目录 · 演示', `
    <p class="muted">${escapeHTML(task.folder)}/${escapeHTML(task.id)}</p>
    <ul class="list"><li class="summary-row"><code>index.md</code>${primary}</li><li class="summary-row"><code>${reportName}</code>${button('report:' + task.id, '查看验收报告')}</li></ul>
    <p class="fine muted">正式版将在文件管理器打开登记目录。正文引用图片随整个目录移动。</p>`);
}

function report(task) {
  const bodies = {
    passed: '<p>演练结论：通过。样例展示独立验收通过后才开放的成品入口。</p>',
    review: '<p><strong>第 7 页 · 流程图的方向待核对。</strong></p><p>需要对照原页核实箭头方向。尚无法确认的关系保留为未知。当前录入的文字和示例报告可留作复核。</p>',
    failure: '<p><strong>写入结果目录失败。</strong></p><p>先恢复原目录的写入权限。只有后台确认可续跑时，才从原任务继续。</p>',
  };
  const body = task.unresolved ? '<p><strong>文件校验通过。内容需要复核。</strong></p><ul><li>第 7 页，流程图的箭头方向。</li><li>第 11 页，表格列标题的对应关系。</li></ul>' : bodies[task.kind];
  showDialog(task.kind === 'failure' ? '失败详情 · 演示' : '验收报告 · 演示', `
    ${body}<div class="actions">${button('download-report:' + task.id, '下载示例报告')}</div>`);
}

function sampleReport(task) {
  if (!task.unresolved) return sampleReports[task.kind];
  return { status: 'passed', bytes_verified: true, semantic_status: 'needs-review',
    unresolved_pages: task.unresolved.map(page => ({ page, decision: 'needs-review' })) };
}

function downloadSample(filename, mime, contents) {
  const url = URL.createObjectURL(new Blob([contents], { type: mime }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function reviewDraft(task) {
  showDialog(task.unresolved ? '待复核稿 · 第 7、11 页 · 演示' : '待复核稿 · 第 7 页 · 演示',
    '<p class="notice review">流程图箭头方向未知，现有内容留作复核。</p><p>复核时对照来源第 7 页，检查箭头的起点与终点。此预览只提供模拟文字。</p>' +
    (task.unresolved ? '<p>第 11 页表格的列标题对应关系待核对。</p>' : ''));
}


function addBatch(files) {
  if (!files.length) return;
  let rejected = 0;
  for (const file of files) {
    if (!/\.pdf$/i.test(file.name)) { rejected += 1; continue; }
    if (file.demo && (batchDraft.some(item => item.name === file.name && item.demo) ||
      batch?.items.some(item => item.name === file.name && item.demo))) continue;
    batchDraft.push({ name: file.name, size: file.size, demo: file.demo === true });
  }
  batchIssue = rejected ? `已忽略 ${rejected} 份非 PDF 文件。` : '';
  renderBatch('batch-samples');
  announce(`待提交 ${batchDraft.length} 份 PDF。 ${batchIssue}`);
}

function renderBatch(focusAction) {
  const area = byId('batch-content');
  const canStart = !batch || batch.ended;
  const draft = batchDraft.map((file, index) => `<li class="summary-row">${fileName(file)}
    <button type="button" data-action="remove:${index}" aria-label="移除 ${escapeHTML(file.name)}">移除</button></li>`).join('');
  area.innerHTML = `
    ${batch ? batchRun() : ''}
    <div class="surface"><h2>${batch ? '待提交批次' : '准备批次'}</h2>
      <p class="muted">${batch ? '下一批的草稿独立保留，使用不同的演示保存位置。' : '至少选择两份 PDF。整本转换，每一份都有独立的验收结论。'}</p>
      <div class="actions" id="batch-drop" role="group" aria-label="选择或拖入多份 PDF">${button('batch-files', '选择 PDF 或拖到这里', 'primary')}${button('batch-samples', '添加样书')}</div>
      ${batchIssue ? `<p class="notice review">${batchIssue}</p>` : ''}
      <ul class="list">${draft}</ul>
      ${draft ? `<dl class="facts">${row('保存到', escapeHTML(batchFolder) + (batch ? '/' + (batchSerial + 1) : '/1'))}</dl>
        <label class="fine" for="batch-outcome">演练结论</label><select id="batch-outcome"><option value="mixed" ${batchOutcome === 'mixed' ? 'selected' : ''}>有一本需复核</option><option value="passed" ${batchOutcome === 'passed' ? 'selected' : ''}>全部通过</option></select>` : ''}
      <div class="actions"><button class="primary" type="button" data-action="start-batch" ${canStart && batchDraft.length >= 2 ? '' : 'disabled'}>启动模拟批次</button></div>
      <p class="fine muted">${!canStart ? '当前批次仍占用集合任务，结束后才能启动下一批。' : '正式提交时需核对来源指纹、重复路径和集合锁。'}</p>
    </div>`;
  if (focusAction) area.querySelector('[data-action="' + focusAction + '"]:enabled')?.focus();
}

function batchRun() {
  const strict = batch.items.filter(item => item.kind === 'passed').length;
  const done = batch.ended;
  const content = batch.items.map(item => `<li class="summary-row"><div>${fileName(item)}<p class="fine muted">${item.stage}</p></div>${badge(item.kind)}</li>`).join('');
  return `<div class="surface"><div class="summary-row"><h2>${done ? '刚结束的批次' : '当前批次'}</h2><span class="pill neutral">${escapeHTML(batch.id)}</span></div>
    <div class="mat"><div><span class="fine muted">严格验收通过</span><strong>${strict} / ${batch.items.length} 本</strong></div>
    <div><span class="fine muted">演练中的转换活动</span><strong>${batch.items.filter(item => item.kind === 'running').length} 本</strong></div></div>
    <ul class="list">${content}</ul>
    <div class="actions">${done ? `<button type="button" class="primary" data-action="export-batch" ${strict === batch.items.length ? '' : 'disabled'}>查看模拟导出</button>${link('#results', '查看单本结果')}` : button('batch-next', '下一条模拟快照', 'primary')}</div>
    ${done && strict !== batch.items.length ? '<p class="notice review">整批导出需要所有来源严格验收通过。请先到结果页查看需复核的书。</p>' : ''}</div>`;
}

function startBatch() {
  if ((batch && !batch.ended) || batchDraft.length < 2) return;
  batch = {
    id: '批次 B-' + ++batchSerial, folder: batchFolder + '/' + batchSerial,
    mixed: batchOutcome === 'mixed', ended: false,
    items: batchDraft.map((file, index) => ({ ...file, id: 'B-' + batchSerial + '-' + (index + 1), kind: 'queued', stage: '等待复验与调度' })),
  };
  batchDraft = [];
  batchIssue = '';
  batchOutcome = 'mixed';
  renderBatch('batch-next');
  announce('模拟批次已提交，来源清单已冻结。');
}

function advanceBatch() {
  if (!batch || batch.ended) return;
  const first = batch.items.findIndex(item => item.kind === 'queued');
  const active = batch.items.find(item => item.kind === 'running' || item.kind === 'verifying');
  if (active?.kind === 'running') {
    active.kind = 'verifying';
    active.stage = '独立验收中';
  } else if (active?.kind === 'verifying') {
    active.kind = batch.mixed && active === batch.items[1] ? 'review' : 'passed';
    active.stage = active.kind === 'review' ? '独立验收有待核对项' : '独立验收通过';
    results.set(active.id, { ...active, source: active, folder: batch.folder });
  } else if (first !== -1) {
    batch.items[first].kind = 'running';
    batch.items[first].stage = '正在处理页面';
  }
  batch.ended = batch.items.every(item => ['passed', 'review'].includes(item.kind));
  renderBatch(batch.ended ? 'export-batch' : 'batch-next');
  if (batch.ended && !batch.items.every(item => item.kind === 'passed')) byId('batch-content').querySelector('a[href="#results"]').focus();
  announce(batch.ended ? '模拟批次已结束，请查看逐本验收结论。' : '已读取批次模拟快照。');
}

function exportBatch() {
  if (!batch.ended || !batch.items.every(item => item.kind === 'passed')) return;
  showDialog('模拟导出', `<p>${batch.items.length} 份来源在当前演练中均显示严格通过。</p>
    <p>正式导出会先核对集合锁，重新核对全部来源和登记包，再发布至 <code>Markdown成品/</code>。</p>`);
}

function showScenarioDescription() {
  byId('scenario-description').textContent = descriptions[byId('scenario').value];
}

function actionFor(command, target) {
  const task = target ? results.get(target) : current;
  const actions = {
    'choose-file': () => byId('single-file').click(), 'replace-file': () => byId('single-file').click(),
    'demo-file': () => useSource(sample), folder: chooseFolder, check: checkLocations, start, advance,
    cancel: confirmCancel, 'confirm-cancel': cancelTask, resume, new: newTask,
    directory: () => task && directory(task), markdown: () => task && markdown(task), report: () => task && report(task),
    'review-draft': () => task && reviewDraft(task),
    'download-markdown': () => downloadSample('山间手记.md', 'text/markdown;charset=utf-8', `# 山间手记\n\n> 工作台交互预览自带的纯文字样例。\n\n${sampleParagraphs.join('\n\n')}\n`),
    'download-report': () => downloadSample('validation-result.example.json', 'application/json', JSON.stringify({ simulation: true, ...sampleReport(task) }, null, 2)),
    'check-report': () => announce('重新读取后仍无验收报告，请稍后检查。'),
    'batch-files': () => byId('batch-files').click(),
    'batch-samples': () => addBatch(batchSamples.map(name => ({ name, size: 840000, demo: true }))),
    remove: () => { batchDraft.splice(Number(target), 1); renderBatch('batch-files'); announce(`已移除，剩余 ${batchDraft.length} 份。`); },
    'start-batch': startBatch, 'batch-next': advanceBatch, 'export-batch': exportBatch,
  };
  actions[command]?.();
  if (command === 'check-report') {
    const notice = byId('single-panel').querySelector('.notice');
    notice.textContent = '重新读取后仍无验收报告，请稍后检查。';
  }
}

document.addEventListener('click', event => {
  const trigger = event.target.closest('[data-action]');
  if (trigger) {
    const [action, target] = trigger.dataset.action.split(':');
    actionFor(action, target);
  }
});
document.addEventListener('submit', event => {
  if (event.target.dataset.form !== 'folder') return;
  event.preventDefault();
  folder = folders[Number(new FormData(event.target).get('folder'))];
  checked = false;
  byId('dialog').close();
  renderSingle('check');
  announce('已更改模拟保存位置。');
});
byId('dialog').addEventListener('close', () => {
  if (dialogTrigger?.isConnected) dialogTrigger.focus();
});
document.addEventListener('change', event => {
  switch (event.target.id) {
    case 'single-file': chooseSource(event.target.files); event.target.value = ''; break;
    case 'batch-files': addBatch(event.target.files); event.target.value = ''; break;
    case 'batch-outcome': batchOutcome = event.target.value; break;
    case 'scenario': showScenarioDescription(); break;
    case 'result-filter': resultFilter = event.target.value; renderResults(); byId('result-filter').focus(); break;
  }
});
for (const type of ['dragenter', 'dragover', 'dragleave', 'drop']) {
  document.addEventListener(type, event => {
    if (!event.dataTransfer.types.includes('Files')) return;
    event.preventDefault();
    const area = event.target.closest('#single-drop, #batch-drop');
    if (!area) return;
    if (type === 'drop') {
      delete area.dataset.over;
      if (area.id === 'single-drop') chooseSource(event.dataTransfer.files);
      else addBatch(event.dataTransfer.files);
    } else area.toggleAttribute('data-over', type !== 'dragleave');
  });
}
window.addEventListener('hashchange', () => setView());
showScenarioDescription();
renderSingle();
renderBatch();
setView(false);

