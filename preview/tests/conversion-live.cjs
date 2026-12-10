'use strict';

const assert = require('node:assert/strict');
const {spawn, execFileSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const {once} = require('node:events');
const fs = require('node:fs/promises');
const path = require('node:path');
const {createInterface} = require('node:readline');

const repository = path.resolve(__dirname, '../..');
const [rootArg, kitArg, ...inputs] = process.argv.slice(2);
assert(rootArg && kitArg && inputs.length === 2,
  'Usage: node preview/tests/conversion-live.cjs LIVE_ROOT MINERU_KIT SCAN_PDF TEXT_PDF');
const root = path.resolve(rootArg);
const kit = path.resolve(kitArg);
assert.notEqual(root, repository);
const evidence = path.join(root, 'observations');
const python = process.env.PREVIEW_TEST_PYTHON || 'python3';
const api = '/api/preview';
const timeout = 600_000;
const desktop = {width: 1440, height: 960};
const mobile = {width: 320, height: 760};
const modulePaths = process.env.CODEX_MCP_NODE_PATH
  ? [__dirname, path.resolve(path.dirname(process.env.CODEX_MCP_NODE_PATH), '../lib')]
  : [__dirname];
const {chromium} = require(require.resolve('playwright', {paths: modulePaths}));
const {expect} = require(require.resolve('playwright/test', {paths: modulePaths}));
const json = (name, value) => fs.writeFile(path.join(evidence, name + '.json'), JSON.stringify(value, null, 2) + '\n');
const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex');
const taskPath = (id, kind) => api + '/task/' + id + '/' + kind;
const rowFor = (page, id) => page.locator('[data-row-id="' + id + '"]');
const elapsedFor = (page, id) => rowFor(page, id).locator('.elapsed-cell time');
const detail = (page, label) => page.locator('#detailContent dt:text-is("' + label + '") + dd');
const batchFor = (state, id) => state.batches.find(batch => batch.tasks.some(task => task.id === id));
const taskFor = (state, id) => batchFor(state, id)?.tasks.find(task => task.id === id);
const partial = task => task?.status === 'running' && task.processed_pages > 0 && task.processed_pages < task.pages;

function elapsedText(seconds) {
  const values = [Math.floor(seconds / 60) % 60, seconds % 60];
  if (seconds >= 3600) values.unshift(Math.floor(seconds / 3600));
  return values.map(value => String(value).padStart(2, '0')).join(':');
}

function logTime(line) {
  const match = line.match(/^(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d\.\d+) ([+-]\d\d:\d\d) \|/);
  assert(match, 'Expected a timestamp with UTC offset in the converter log');
  return Date.parse(match[1] + 'T' + match[2] + match[3]);
}

async function layout(row, view) {
  const boxes = await row.evaluate(el => {
    const box = child => {
      const {x, y, width, height} = el.querySelector(child).getBoundingClientRect();
      return {x, y, width, height};
    };
    return {file: box('.file-name'), count: box('.page-count'), progress: box('.progress-cell'), track: box('.page-track'),
      elapsed: box('.elapsed-cell time'), actions: box('.row-actions'),
      pageCounts: el.querySelectorAll('.page-count').length, bars: el.querySelectorAll('progress, [role=progressbar]').length,
      height: el.offsetHeight, viewport: document.documentElement.clientWidth,
      content: document.documentElement.scrollWidth};
  });
  const center = box => box.y + box.height / 2;
  assert.equal(boxes.viewport, view.width);
  assert(boxes.content <= boxes.viewport);
  assert(view.width > 760 ? boxes.height >= 55 && boxes.height <= 64 : boxes.height >= 62 && boxes.height <= 71);
  assert.deepEqual([boxes.pageCounts, boxes.bars], [1, 0]);
  if (view.width > 760) {
    assert(boxes.file.x + boxes.file.width <= boxes.progress.x);
    assert(Math.abs(center(boxes.file) - center(boxes.progress)) <= 2);
  } else {
    assert(boxes.file.y + boxes.file.height <= boxes.progress.y);
  }
  assert(boxes.count.y + boxes.count.height <= boxes.track.y);
  assert(Math.abs(center(boxes.elapsed) - center(boxes.actions)) <= 2);
  assert(boxes.count.x + boxes.count.width <= boxes.elapsed.x && boxes.elapsed.x + boxes.elapsed.width <= boxes.actions.x);
  return boxes;
}

async function checkpoints(state, task) {
  const batch = batchFor(state, task.id);
  const source = path.join(state.source_root, task.id, task.name);
  const runRoot = path.join(state.output_root, batch.id, 'conversions', 'mineru');
  const timing = (await fs.readFile(path.join(runRoot, '.collection-attempts', 'timing.jsonl'), 'utf8'))
    .trim().split('\n').map(line => JSON.parse(line));
  const dispatch = timing.findLast(entry => entry.phase === 'book-dispatched' && entry.source_path === source);
  assert(dispatch, 'Missing current source dispatch checkpoint');
  const stages = task.package_path ? [task.package_path] : (await fs.readdir(runRoot))
    .filter(name => name.startsWith('.mineru-conversion-' + dispatch.attempt + '-'))
    .map(name => path.join(runRoot, name));
  const converter = await Promise.all(stages.map(async stage => {
    const file = path.join(stage, 'evidence', 'converter.log');
    const contents = await fs.readFile(file, 'utf8').catch(error => {
      if (error.code === 'ENOENT') return '';
      throw error;
    });
    return {file, lines: contents.split('\n').filter(line => /processing window|infer finished/.test(line))};
  }));
  return {dispatch, converter};
}

async function verifyTime(page, label, iso) {
  assert(Number.isFinite(Date.parse(iso)), 'Missing source event ' + label);
  await expect(detail(page, label).locator('time')).toHaveAttribute('datetime', iso);
}

async function gate(page, row, id) {
  await expect(row.getByRole('img', {name: '验收通过'})).toHaveCount(0);
  await expect(row.locator('[data-open-folder]')).toHaveCount(0);
  for (const selector of ['[data-view="preview"]', '[data-view="source"]', '#downloadZipButton']) {
    await expect(page.locator(selector)).toBeDisabled();
  }
  const statuses = await Promise.all(['markdown', 'zip'].map(async kind =>
    (await page.request.get(taskPath(id, kind))).status()));
  assert.deepEqual(statuses, [404, 404]);
  return statuses;
}

async function verifyResult(page, task) {
  const row = rowFor(page, task.id);
  await row.locator('[data-open-row]').click();
  await expect(row.getByRole('img', {name: '验收通过'})).toBeVisible();
  await expect(row.locator('.page-count')).toHaveText(task.pages + ' / ' + task.pages + ' 页');
  await expect(row.locator('progress')).toHaveCount(0);
  await expect(page.locator('#detailContent').getByRole('img', {name: '验收通过'})).toBeVisible();
  await expect(page.locator('[data-view="preview"]')).toBeEnabled();
  await expect(page.locator('#downloadZipButton')).toBeEnabled();
  const reportLink = page.locator('#outputList').getByRole('link', {name: '打开独立验收报告'});
  const reportResponse = page.context().waitForEvent('response', {predicate: response =>
    new URL(response.url()).pathname === taskPath(task.id, 'report')});
  await reportLink.click();
  const reportBytes = await (await reportResponse).body();
  assert.deepEqual(reportBytes, await fs.readFile(path.join(task.package_path, 'reports/validation-result.json')));
  const report = JSON.parse(reportBytes);
  assert.equal(report.status, 'passed');
  assert.equal(report.validator, 'mineru-pdf-package-validator');
  assert.equal(report.source_sha256, task.sha256);
  assert.equal(report.physical_page_count, task.pages);
  assert.deepEqual(report.selected_pages, Array.from({length: task.pages}, (_, i) => i + 1));
  assert.deepEqual(report.failures, []);
  assert(Object.values(report.checks).every(check => check === true));
  const index = await fs.readFile(path.join(task.package_path, 'reader/index.md'), 'utf8');
  await page.locator('[data-view="source"]').click();
  await expect.poll(() => page.locator('#markdownSource').textContent()).toBe(index);
  const archive = path.join(evidence, task.name + '.reader.zip');
  const [download] = await Promise.all([page.waitForEvent('download'), page.locator('#downloadZipButton').click()]);
  await download.saveAs(archive);
  const zipCheck = execFileSync('unzip', ['-t', archive], {encoding: 'utf8'});
  const zipReport = execFileSync('unzip', ['-p', archive, 'reports/validation-result.json']);
  assert.deepEqual(zipReport, reportBytes);
  assert.equal(execFileSync('unzip', ['-p', archive, 'index.md'], {encoding: 'utf8'}), index);
  const raw = path.join(task.package_path, 'evidence/raw.zip');
  const publication = JSON.parse(await fs.readFile(path.join(task.package_path, 'evidence/publication.json'), 'utf8'));
  assert.deepEqual([publication.pages, publication.tier, publication.ocr_mode], ['all', 'flash', 'auto']);
  assert.equal(publication.source_pdf_sha256, task.sha256);
  return {id: task.id, package: task.package_path, report, publication, zipCheck, archive,
    rawArchiveSha256: sha256(await fs.readFile(raw)), readerArchiveSha256: sha256(await fs.readFile(archive))};
}

async function main() {
  await fs.mkdir(root, {recursive: true});
  await fs.mkdir(evidence);
  const stateDir = path.join(root, 'state');
  const output = path.join(root, 'output');
  await fs.mkdir(stateDir);
  await fs.mkdir(output);
  const samples = await Promise.all(inputs.map(async input => {
    const file = path.resolve(input);
    const bytes = await fs.readFile(file);
    const info = execFileSync('pdfinfo', [file], {encoding: 'utf8'});
    return {file, name: path.basename(file), size: bytes.length, sha256: sha256(bytes), pages: Number(info.match(/^Pages:\s+(\d+)/m)[1])};
  }));
  const version = execFileSync(kit, ['--version'], {encoding: 'utf8'});
  assert.match(version, /\b4\.3\.0\b/);
  const serverArgs = ['-u', 'preview/server.py', '--port', '0', '--state-dir', stateDir, '--output-root', output, '--mineru-kit', kit];
  await json('setup', {samples, kit, version, serverArgs, windowOverride: process.env.MINERU_PROCESSING_WINDOW_SIZE ?? null,
    ui: Object.fromEntries(await Promise.all(['preview/index.html', 'preview/conversion.js', 'preview/server.py'].map(async file =>
      [file, sha256(await fs.readFile(path.join(repository, file)))])))});
  const logfile = await fs.open(path.join(evidence, 'server.log'), 'w');
  const server = spawn(python, serverArgs, {cwd: repository, stdio: ['ignore', 'pipe', logfile.fd]});
  const closed = once(server, 'close');
  const requests = [];
  const responseReads = [];
  let browserServer, browser, page, lastState;
  const tasksIn = (state, file) => state.pending.find(task => task.name === file.name);
  try {
    const lines = createInterface({input: server.stdout});
    const [url] = await once(lines, 'line', {signal: AbortSignal.timeout(15000)});
    console.log(url);
    browserServer = await chromium.launchServer({host: '127.0.0.1', executablePath: process.env.CHROMIUM_PATH || process.env.CHROME_BIN});
    const browserProcess = browserServer.process();
    // Chromium children can retain Playwright's pipes after the browser exits.
    browserProcess.once('exit', () => browserProcess.stdio.forEach(pipe => pipe?.destroy()));
    browser = await chromium.connect(browserServer.wsEndpoint());
    const context = await browser.newContext({baseURL: url, viewport: desktop, acceptDownloads: true, timezoneId: 'Asia/Shanghai'});
    page = await context.newPage();
    context.on('response', response => {
      const route = new URL(response.url()).pathname;
      if (!route.startsWith(api) || route.startsWith(api + '/task/')) return;
      const request = response.request();
      const body = request.postDataBuffer();
      const record = {at: new Date().toISOString(), route, status: response.status(),
        request: route === api + '/import' && body ? {size: body.length, sha256: sha256(body)} : request.postData()};
      requests.push(record);
      responseReads.push(response.json().then(state => {
        record.response = state;
        record.timing = request.timing();
      }).catch(() => {}));
    });
    const state = async () => lastState = await (await page.request.get(api + '/state')).json();
    await page.goto(url);
    await expect(page.locator('#connectionStatus')).toContainText('已连接');
    await expect(page.locator('.task-table-head .elapsed-cell')).toHaveText('耗时');
    await expect(page.locator('[data-nav="timing"]')).toHaveCount(0);
    await page.locator('#fileInput').setInputFiles(samples.map(file => file.file));
    await expect(page.locator('#taskRows .task-row')).toHaveCount(2);
    const pending = await state();
    const ids = samples.map(file => {
      const task = tasksIn(pending, file);
      assert.deepEqual([task.pages, task.size, task.sha256], [file.pages, file.size, file.sha256]);
      return task.id;
    });
    const [scan, native] = ids;
    for (const [i, id] of ids.entries()) {
      const uploaded = path.join(pending.source_root, id, samples[i].name);
      assert.equal(sha256(await fs.readFile(uploaded)), samples[i].sha256);
    }
    await page.locator('#startButton').click();
    const row = rowFor(page, scan);
    await row.locator('[data-open-row]').click();
    await expect(row).toHaveAttribute('aria-description', '转换中', {timeout});
    const active = await state();
    assert.equal(taskFor(active, native).status, 'queued');
    assert.equal(taskFor(active, native).processed_pages, null);
    await expect(rowFor(page, native).locator('.page-count')).toHaveText('— / ' + samples[1].pages + ' 页');
    await verifyTime(page, '本轮派发', taskFor(active, scan).dispatched_at);
    await json('active', {state: active, gated: await gate(page, row, scan)});
    const duration = elapsedFor(page, scan);
    await expect(duration).toHaveText(/^(?:\d+:)?\d{2}:\d{2}$/);
    const readDuration = () => duration.evaluate(el => ({text: el.textContent, seconds: Number(el.dateTime.slice(2, -1))}));
    const before = await readDuration();
    await expect(duration).not.toHaveText(before.text);
    const after = await readDuration();
    const timedState = await state();
    assert(after.seconds > before.seconds && after.seconds <= taskFor(timedState, scan).elapsed_seconds);
    assert.equal(after.text, elapsedText(after.seconds));
    await json('elapsed-active', {before, after, state: timedState});
    await expect(row.locator('.page-count')).toHaveText(/^[1-9]\d* \/ \d+ 页$/, {timeout});
    const partialState = await state();
    const scanTask = taskFor(partialState, scan);
    assert(partial(scanTask), 'API must show partial scan progress while browser renders it');
    const log = await checkpoints(partialState, scanTask);
    const windowLine = log.converter.flatMap(item => item.lines).find(line => line.includes(
      'pages ' + scanTask.processing_window.first + '-' + scanTask.processing_window.last + '/' + scanTask.pages));
    assert(windowLine);
    assert.equal(scanTask.processed_pages, scanTask.processing_window.first - 1);
    assert.equal(Date.parse(scanTask.dispatched_at), Date.parse(log.dispatch.details.started_at));
    const count = scanTask.processed_pages + ' / ' + scanTask.pages + ' 页';
    await expect(row.locator('.page-count')).toHaveText(count);
    await expect(detail(page, '当前阶段')).toHaveText('正在解析第 ' + scanTask.processing_window.first + '–' + scanTask.processing_window.last + ' 页');
    assert.equal(Date.parse(scanTask.checkpoint_at), logTime(windowLine));
    await verifyTime(page, '页数检查点', scanTask.checkpoint_at);
    for (const [name, viewport] of [['desktop', desktop], ['mobile', mobile]]) {
      await page.setViewportSize(viewport);
      const bounds = await layout(row, viewport);
      for (const nav of ['home', 'new', 'tasks', 'outputs']) {
        await expect(page.locator('.sidebar [data-nav="' + nav + '"]')).toBeVisible();
      }
      await page.screenshot({path: path.join(evidence, 'partial-' + name + '.png'), fullPage: true});
      await json('partial-' + name, {count, bounds, state: partialState, log});
    }
    const [reloadResponse] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === api + '/state' && response.ok()),
      page.reload(),
    ]);
    const afterReload = await reloadResponse.json();
    const restored = taskFor(afterReload, scan).processed_pages;
    assert(Number.isSafeInteger(restored) && restored >= scanTask.processed_pages && restored <= scanTask.pages);
    await expect(duration).toBeVisible();
    const reloadedCount = row.locator('.page-count');
    await expect(reloadedCount).toHaveText(/^\d+ \/ \d+ 页$/);
    const reloadedText = await reloadedCount.textContent();
    assert(Number(reloadedText.split(' / ')[0]) >= restored);
    await json('partial-reload', {count: reloadedText, state: afterReload});
    console.log('PASS scan progress and reload: ' + count + ' → ' + reloadedText);

    const nativeRow = rowFor(page, native);
    await expect(nativeRow).toHaveAttribute('aria-description', /^(转换中|待独立验收|验收通过)$/, {timeout});
    const switched = await state();
    const nativeTask = taskFor(switched, native);
    assert.equal(taskFor(switched, scan).status, 'passed');
    if (nativeTask.status === 'running' && nativeTask.processed_pages === null) {
      assert.equal(nativeTask.processing_window, null);
      await nativeRow.locator('[data-open-row]').click();
      await expect(nativeRow.locator('.page-count')).toHaveText('— / ' + nativeTask.pages + ' 页');
      await expect(nativeRow.locator('progress, [role=progressbar]')).toHaveCount(0);
      await expect(detail(page, '当前阶段')).toHaveText('正在解析，页段暂缺');
      await verifyTime(page, '本轮派发', nativeTask.dispatched_at);
      await expect(detail(page, '页数检查点')).toHaveCount(0);
      await page.screenshot({path: path.join(evidence, 'native-unknown.png'), fullPage: true});
      await json('native-unknown', {state: switched, log: await checkpoints(switched, nativeTask)});
      console.log('PASS text fallback and book switch');
    } else {
      await json('book-switch', switched);
      console.log('OBSERVED book switch; browser did not sample the text fallback');
    }

    await expect(nativeRow.getByRole('img', {name: '验收通过'})).toBeVisible({timeout});
    const finished = await state();
    const batch = batchFor(finished, scan);
    assert.equal(batch.status, 'completed');
    await json('finished', finished);
    const manager = JSON.parse(execFileSync(python, ['adapters/pdf_background_task.py', 'status', batch.run_id,
      '--state-root', path.join(stateDir, 'manager')], {cwd: repository, encoding: 'utf8'}));
    assert.deepEqual([manager.status, manager.route, manager.strict_accepted_count], ['completed', 'mineru', samples.length]);
    await json('manager-finished', manager);
    const results = JSON.parse(await fs.readFile(path.join(manager.run_root, 'results.json'), 'utf8'));
    for (const task of batch.tasks) {
      assert(Number.isSafeInteger(task.elapsed_seconds));
      await expect(elapsedFor(page, task.id)).toHaveText(elapsedText(task.elapsed_seconds));
    }
    await page.reload();
    for (const task of batch.tasks) {
      const finalDuration = elapsedText(task.elapsed_seconds);
      await expect(elapsedFor(page, task.id)).toHaveText(finalDuration);
      const outputs = await verifyResult(page, task);
      const log = await checkpoints(finished, task);
      const row = results.items.find(item => item.source_sha256 === task.sha256);
      assert.equal(Date.parse(task.dispatched_at), Date.parse(log.dispatch.details.started_at));
      assert(Date.parse(task.dispatched_at) <= Date.parse(row.started_at));
      assert.equal(Date.parse(task.finished_at), Date.parse(row.finished_at));
      assert(Math.abs(task.elapsed_seconds - (Date.parse(task.finished_at) - Date.parse(task.dispatched_at)) / 1000) <= 1);
      await verifyTime(page, '本轮派发', task.dispatched_at);
      await verifyTime(page, '完成时间', task.finished_at);
      if (task.checkpoint_at) {
        const done = log.converter.flatMap(item => item.lines).find(line => line.includes('pages=' + task.pages + ','));
        assert.equal(Date.parse(task.checkpoint_at), logTime(done));
        await verifyTime(page, '页数检查点', task.checkpoint_at);
      }
      await json('accepted-' + task.id, {...outputs, row, log, elapsedSeconds: task.elapsed_seconds, finalDuration});
    }
    // Keep the other book selected so that the directory request proves row ownership.
    const [opened] = await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === api + '/open'),
      row.locator('[data-open-folder]').click(),
    ]);
    assert.equal(opened.status(), 200);
    assert.deepEqual(opened.request().postDataJSON(), {id: scan});
    await expect(page.locator('#detailContent')).toContainText(samples[1].name);
    await page.screenshot({path: path.join(evidence, 'finished-mobile.png'), fullPage: true});
    await Promise.all(responseReads);
    const polls = requests.filter(event => event.route === api + '/state' && event.response);
    const timeline = polls.flatMap(({at, timing, response}) => [scan, native].map(id => {
      const task = taskFor(response, id);
      return task && {at, requestMs: timing.responseEnd, source: id, status: task.status, stage: task.stage,
        processed: task.processed_pages, window: task.processing_window, checkpointAt: task.checkpoint_at,
        dispatchedAt: task.dispatched_at, finishedAt: task.finished_at};
    }).filter(Boolean));
    const confirmed = [];
    for (const event of polls) {
      const task = taskFor(event.response, scan);
      if (!Number.isSafeInteger(task?.processed_pages)) continue;
      assert(task.processed_pages >= (confirmed.at(-1) ?? 0) && task.processed_pages <= task.pages);
      if (confirmed.at(-1) !== task.processed_pages) confirmed.push(task.processed_pages);
    }
    assert(confirmed.includes(scanTask.processed_pages));
    assert.equal(confirmed.at(-1), scanTask.pages);
    const stable = timeline.filter(item => item.source === scan && item.window?.first === 1);
    assert(stable.length >= 2, 'Missing a stable first window over multiple browser polls');
    assert(stable.every(item => item.processed === stable[0].processed && item.checkpointAt === stable[0].checkpointAt));
    const firstPartial = timeline.find(item => item.source === scan && item.processed === scanTask.processed_pages);
    assert(Date.parse(firstPartial.at) >= logTime(windowLine));
    await json('page-checkpoints', {runId: batch.run_id, sourceId: scan, attempt: log.dispatch.attempt, confirmed, timeline});
    console.log('PASS both reports and browser ZIPs, stable timing, row directory: ' + batch.run_id);
  } finally {
    try {
      if (page && lastState) {
        const current = await page.request.get(api + '/state').then(response => response.json()).catch(() => null);
        for (const batch of current?.batches ?? []) {
          if (batch.can_cancel) await page.request.post(api + '/cancel', {data: {id: batch.id}}).catch(() => {});
        }
      }
    } finally {
      server.kill();
      try {
        await closed;
        await logfile.close();
        await Promise.all(responseReads);
        await json('browser-responses', requests);
      } finally {
        try {
          if (browser) await browser.close();
        } finally {
          if (browserServer) await browserServer.close();
        }
      }
    }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
