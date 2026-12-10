'use strict';

// Requires Node.js 22+, Playwright Chromium, and the project Python environment.
// Default: read-only browser replay and historical stop/resume evidence.
// --live: one real hybrid-pdf conversion of a newly generated original PDF.
const assert = require('node:assert/strict');
const {execFile, spawn} = require('node:child_process');
const {createHash, randomInt, randomUUID} = require('node:crypto');
const {once} = require('node:events');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {setTimeout: pause} = require('node:timers/promises');
const {promisify} = require('node:util');
const {chromium} = require('playwright');
const {expect} = require('playwright/test');

const root = path.resolve(__dirname, '../..');
const candidate = process.env.EBOOK2MD_WORKBENCH_UI === 'candidate';
const audit = path.join(root, candidate ? '.audit/2026-12-05-single-book-ui' : '.audit/2026-12-05-single-book-progress');
const uiDirectory = candidate ? 'workbench/single-book-candidate' : 'workbench/single-book';
const python = process.env.EBOOK2MD_PYTHON || 'python3';
const env = {...process.env, PYTHONDONTWRITEBYTECODE: '1'};
const live = process.argv.includes('--live');
assert.ok(process.argv.slice(2).every((arg) => arg === '--live'), 'Usage: single_book_progress_acceptance.cjs [--live]');
const pageCount = 3;
const active = new Set(['queued', 'running', 'validating']);
const stop = new AbortController();
const now = () => new Date().toISOString();
const digest = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');
const read = async (file) => JSON.parse(await fs.readFile(file, 'utf8'));
const run = promisify(execFile);
const command = (args, timeout = 10_000) => run(python, args, {cwd: root, env, timeout});
const manager = (state, action, id) => command(['adapters/pdf_background_task.py', action, id,
  '--state-root', path.join(state, 'tasks')]);
const buildFiles = ['workbench/single_book_server.py', uiDirectory + '/index.html',
  uiDirectory + '/single-book.js', uiDirectory + '/single-book.css',
  'adapters/pdf_background_task.py', 'adapters/lan_pdf_markdown_graph.py',
  'adapters/lan_pdf_to_markdown.py', 'adapters/pdf_single_book_progress.py', 'adapters/pdf_hybrid_output_validator.py',
  'workbench/single-book/sample_pdf.py', 'workbench/tests/single_book_progress_acceptance.cjs'];
const build = async () => Object.fromEntries(await Promise.all(buildFiles.map(async (file) =>
  [file, await digest(path.join(root, file))])));
const exactProgressName = '页处理进度';
const evidence = {kind: live ? 'formal hybrid-pdf, fresh generated original' : 'controlled browser replay and historical evidence',
  started_at: now(), checks: [], browser_errors: []};
let evidenceDir;

function write(name, value) {
  return fs.writeFile(path.join(evidenceDir, name), JSON.stringify(value, null, 2) + '\n');
}

async function check(name, operation, expectation, exercise) {
  const result = {name, operation, expectation, status: 'fail', evidence: {}};
  evidence.checks.push(result);
  try {
    await exercise(result.evidence);
    result.status = 'pass';
  } catch (error) {
    result.error = error.stack || String(error);
  }
  process.stdout.write(result.status + ' ' + name + '\n');
  return result.status === 'pass';
}

async function fixture(temporary) {
  const output = path.join(temporary, 'output');
  const state = path.join(temporary, 'state');
  const nonce = randomUUID();
  const source = path.join(temporary, 'Rain Garden Field Notes ' + nonce.slice(0, 8) + '.pdf');
  await fs.mkdir(output);
  // Keep the original page layout and make the input fingerprint unique to this test.
  await command(['-c', [
    'from pathlib import Path',
    'import sys',
    'sys.path.insert(0, "workbench/single-book")',
    'import sample_pdf as sample',
    'target, nonce, count = sys.argv[1:]',
    'chapters = sample.CHAPTERS',
    'sample.CHAPTERS = chapters[:int(count)]',
    'with Path(target).open("xb") as output:',
    '    output.write(sample.sample_pdf() + f"% Isolated test {nonce}\\n".encode("ascii"))',
  ].join('\n'), source, nonce, String(pageCount)]);
  return {source, state, output, source_sha256: await digest(source), total_pages: pageCount};
}

async function startService({state, output}) {
  for (let attempt = 0; attempt < 4; attempt++) {
    // An atomic bind in this range cannot touch any of the three user trial ports.
    const port = randomInt(20000, 40000);
    const child = spawn(python, ['-u', 'workbench/single_book_server.py', '--port', String(port),
      '--state-dir', state, '--default-output', output, '--ui', candidate ? 'candidate' : 'current'], {cwd: root, env});
    let stderr = '';
    child.stderr.on('data', (chunk) => { stderr += chunk; });
    child.stdout.resume();
    const closed = once(child, 'close');
    const lines = createInterface({input: child.stdout});
    try {
      const expected = 'http://127.0.0.1:' + port + '/';
      const line = await Promise.race([
        once(lines, 'line', {signal: AbortSignal.timeout(10_000)}).then(([value]) => value),
        closed.then(([code]) => { throw new Error('Server exited ' + code + '\n' + stderr); }),
      ]);
      assert.equal(line, expected);
      return {origin: line, async close() {
        child.kill();
        const [code, signal] = await closed;
        return {code, signal, stderr};
      }};
    } catch (error) {
      child.kill();
      await closed.catch(() => {});
      if (!/Address already in use/.test(stderr)) throw error;
    } finally {
      lines.close();
    }
  }
  throw new Error('Unable to bind an isolated loopback port');
}

function watchPage(page) {
  page.on('pageerror', (error) => evidence.browser_errors.push(error.stack || String(error)));
  return page;
}

// Capture the actual rendered status region and its semantic state in one browser turn.
async function dom(page) {
  const captured = await page.evaluate(() => {
    const tracking = document.querySelector('#tracking-stage, .tracking');
    const field = (id) => document.getElementById(id);
    const progress = field('pages-done');
    const visible = (element) => element.getClientRects().length > 0;
    return {text: tracking.innerText, html: tracking.outerHTML,
      badge: field('badge').textContent, phase: field('phase').textContent,
      count: field('page-total').textContent, position: field('page-position').textContent,
      updated: field('updated').textContent, announcement: field('announcement').outerHTML,
      progress: {visible: visible(progress), name: progress.getAttribute('aria-label'),
        value: progress.getAttribute('value'), max: progress.getAttribute('max')},
      markdown: {visible: visible(field('markdown')), disabled: field('markdown').disabled},
      viewport: innerWidth, document_width: document.documentElement.scrollWidth};
  });
  return {captured_at: now(), ...captured};
}

async function picture(page, label, before) {
  const filename = label + '.png';
  await page.screenshot({path: path.join(evidenceDir, filename), animations: 'disabled', timeout: 3000});
  const after = await dom(page);
  return {file: filename, dom_unchanged: before.html === after.html,
    before_at: before.captured_at, after_at: after.captured_at};
}

function assertMeasured(view, task) {
  const done = task.completed_pages;
  const total = task.total_pages;
  assert.equal(view.progress.visible, true);
  assert.equal(view.progress.name, exactProgressName);
  assert.equal(view.progress.value, String(done));
  assert.equal(view.progress.max, String(total));
  assert.match(view.count, new RegExp('已处理\\s*' + done + '\\s*/\\s*' + total + '\\s*页'));
  const found = view.text.match(/页处理进度\s*[：:]?\s*(\d+)\s*%/);
  assert.ok(found, 'Missing visible named percentage: ' + view.text);
  const percent = Number(found[1]);
  const expected = 100 * done / total;
  assert.ok([Math.floor(expected), Math.round(expected)].includes(percent));
  assert.equal(percent === 100, done === total);
  return percent;
}

function assertUnknown(view, total) {
  assert.equal(view.progress.visible, true);
  assert.equal(view.progress.name, exactProgressName);
  assert.equal(view.progress.value, null);
  assert.match(view.count, new RegExp('全书\\s*' + total + '\\s*页'));
  assert.doesNotMatch(view.text, /\d+\s*%|已处理\s*\d|当前第\s*\d/);
}

function assertClock(view, timestamp) {
  assert.ok(Number.isFinite(Date.parse(timestamp)), 'Expected a true ISO progress timestamp');
  const time = new Intl.DateTimeFormat('zh-CN', {timeZone: 'Asia/Shanghai',
    hour: '2-digit', minute: '2-digit', second: '2-digit'}).format(new Date(timestamp));
  assert.ok(view.updated.includes(time), 'Rendered checkpoint time differs: ' + view.updated + ' != ' + time);
}

function sameIdentity(first, second) {
  for (const key of ['run_id', 'run_root', 'source', 'source_sha256']) {
    assert.ok(first[key], 'Missing identity field ' + key);
    assert.equal(first[key], second[key], key);
  }
}

function responseFor(page, endpoint, method = 'GET') {
  return page.waitForResponse((response) => new URL(response.url()).pathname === '/api/' + endpoint &&
    response.request().method() === method, {timeout: 7000});
}

async function getRaw(response) {
  const received_at = now();
  const raw = await response.text();
  return {received_at, endpoint: new URL(response.url()).pathname, http: response.status(), raw,
    task: JSON.parse(raw).task};
}

async function refresh(page) {
  const response = responseFor(page, 'status');
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  return getRaw(await response);
}

async function rendered(page) {
  // The browser response event may precede completion of fetch.json() in the app.
  // Read its request flags only to synchronize the raw response with applied DOM.
  await page.waitForFunction(() => !checking && !busy, undefined, {timeout: 2500});
  return dom(page);
}

async function officialPoll(fixture, runId, signal) {
  const file = await fs.open(path.join(evidenceDir, 'live-official-status.ndjson'), 'a');
  const snapshots = [];
  try {
    while (!signal.aborted && !stop.signal.aborted) {
      const queried_at = now();
      const {stdout, stderr} = await manager(fixture.state, 'status', runId);
      const observed = {queried_at, received_at: now(), raw: stdout, stderr, status: JSON.parse(stdout)};
      snapshots.push(observed);
      await file.appendFile(JSON.stringify(observed) + '\n');
      if (!observed.status.active) break;
      // Bound reads to one real CLI request at a time.
      await pause(25);
    }
    return snapshots;
  } finally {
    await file.close();
  }
}

function sameCheckpoint(task, official) {
  const progress = official.status.hybrid_progress;
  return progress && official.status.task_type === 'hybrid-pdf' && task.backend_status === official.status.status &&
    ['run_id', 'run_root', 'source', 'source_sha256', 'attempt', 'phase', 'completed_pages', 'failed_pages', 'total_pages']
      .every((field) => progress[field] === task[field]) &&
    JSON.stringify(progress.active_pages) === JSON.stringify(task.active_pages) &&
    progress.updated_at === task.progress_updated_at && progress.freshness === task.progress_freshness;
}

async function historicalStopResume(result) {
  const file = path.join(root, '.audit/2026-12-05-single-book-ui/live-browser-controls.json');
  const history = await read(file);
  sameIdentity(history.first, history.cancelled);
  sameIdentity(history.cancelled, history.resumed);
  assert.equal(history.cancelled.backend_status, 'cancelled');
  assert.equal(history.cancelled.can_resume, true);
  assert.equal(history.resumed.backend_status, 'running');
  Object.assign(result, {kind: 'historical real stop/resume; read-only reference', file, sha256: await digest(file),
    run_id: history.first.run_id, run_root: history.first.run_root, observations: {
      before: history.first, cancelled: history.cancelled, resumed: history.resumed,
    }});
}

async function replay(browser, origin) {
  const context = await browser.newContext({viewport: {width: 320, height: 780}, timezoneId: 'Asia/Shanghai'});
  try {
    const page = watchPage(await context.newPage());
    const attempt = '2026-12-05T12:00:00+00:00';
    const checkpoint = '2026-12-05T12:02:03+00:00';
    const newerAttempt = '2026-12-05T12:10:00+00:00';
    const nextCheckpoint = '2026-12-05T12:11:05+00:00';
    const folder = '/fixture/progress-only';
    const base = {run_id: 'replay-never-registered', source: '/fixture/original.pdf',
      source_sha256: 'a'.repeat(64), output_root: '/fixture', run_root: folder, attempt,
      status: 'running', backend_status: 'running', phase: 'planning', validation_status: 'not-run',
      total_pages: 20, completed_pages: null, failed_pages: null, active_pages: [],
      current_page: null, updated_at: newerAttempt, progress_updated_at: null,
      progress_freshness: 'awaiting-checkpoint', can_cancel: true};
    let task = base;
    let blockedPosts = 0;
    const responses = [];
    await context.route('**/api/**', async (route) => {
      const request = route.request();
      if (request.method() !== 'GET') {
        blockedPosts++;
        await route.abort();
      } else if (new URL(request.url()).pathname === '/api/status') {
        const body = JSON.stringify({task});
        responses.push(body);
        await route.fulfill({status: 200, contentType: 'application/json', body});
      } else {
        await route.continue();
      }
    });
    const initial = responseFor(page, 'status');
    await page.goto(origin, {waitUntil: 'domcontentloaded'});
    await initial;
    const show = async (label, next, result) => {
      task = next;
      const response = await refresh(page);
      assert.equal(response.raw, JSON.stringify({task}));
      const view = await rendered(page);
      Object.assign(result, {response, view});
      result.screenshot = await picture(page, 'replay-' + label, view);
      assert.equal(result.screenshot.dom_unchanged, true);
      return view;
    };

    await check('unknown planning and accessible 320px layout', 'Replay a planning snapshot with total only.',
      'Indeterminate named progress, no percentage, no current page, named tracking region and live status, actions do not overflow.', async (result) => {
        const view = await show('unknown', base, result);
        assertUnknown(view, 20);
        assert.match(view.phase, /读取 PDF|准备/);
        assert.ok(view.document_width <= view.viewport);
        assert.equal(view.markdown.visible, false);
        assert.match(view.announcement, /role="status"[^>]*aria-atomic="true"/);
        await expect(page.getByRole('status', {name: '转换状态'})).toHaveCount(1);
        const region = page.getByRole('region', {name: candidate ? view.badge : '转换进度', exact: true});
        await expect(region.getByRole('progressbar', {name: exactProgressName})).toBeVisible();
        result.ax = await region.ariaSnapshot();
      });

    const processing = {...base, phase: 'page-processing', completed_pages: 9, failed_pages: 0,
      progress_freshness: 'recent', progress_updated_at: checkpoint};
    await check('parallel pages, real checkpoint timestamp and waiting stage', 'Replay a page-processing snapshot and then a resource wait with the same checkpoint.',
      'Three current pages are individually visible, 9/20=45%, and a later status poll cannot move the progress clock.', async (result) => {
        const parallel = {...processing, active_pages: [10, 11, 12], current_page: 10};
        const view = await show('parallel', parallel, result);
        assertMeasured(view, parallel);
        for (const index of parallel.active_pages) assert.match(view.position, new RegExp('\\b' + index + '\\b'));
        assert.doesNotMatch(view.position, /^当前第\s*10\s*页$/);
        assert.match(view.phase, /处理/);
        assertClock(view, checkpoint);
        const waiting = {...processing, phase: 'waiting-local-pdf-slot', updated_at: '2026-12-05T12:04:32+00:00'};
        result.waiting = {};
        const waitingView = await show('waiting', waiting, result.waiting);
        assert.match(waitingView.phase, /等待.*本机.*资源/);
        assertMeasured(waitingView, waiting);
        assertClock(waitingView, checkpoint);
        assert.equal(waitingView.position, '');
        assert.equal(waitingView.updated, view.updated);
      });

    await check('stale activity and resumed attempt with no new checkpoint', 'Replay stale progress, cancelled status, then planning for a different attempt.',
      'Stale label identifies the old checkpoint; stop is terminal; same-ID resumed unknown progress clears the old counts and page.', async (result) => {
        const stale = {...processing, active_pages: [10], current_page: 10, progress_freshness: 'stale'};
        const staleView = await show('stale', stale, result);
        assert.match(staleView.text, /已过期|未更新|上次|较久|陈旧|稍早/);
        assertClock(staleView, checkpoint);
        assert.equal(staleView.position, '');
        const cancelled = {...processing, status: 'cancelled', backend_status: 'cancelled', phase: null,
          progress_freshness: 'not-running', can_cancel: false, can_resume: true};
        result.cancelled = {};
        const stopped = await show('cancelled', cancelled, result.cancelled);
        assert.equal(stopped.badge, '已停止');
        await expect(page.locator('#resume')).toBeVisible();
        await expect(page.locator('#cancel')).toBeHidden();
        const resumed = {...base, attempt: newerAttempt, updated_at: newerAttempt};
        result.resumed = {};
        const resumedView = await show('resumed-awaiting', resumed, result.resumed);
        sameIdentity(cancelled, resumed);
        assert.notEqual(cancelled.attempt, resumed.attempt);
        assertUnknown(resumedView, 20);
        assert.notEqual(resumedView.updated, staleView.updated);
        assert.equal(resumedView.markdown.visible, false);
        const mixed = {...processing, attempt: newerAttempt, active_pages: [10], current_page: 10};
        result.injected_old_checkpoint = {};
        const mixedView = await show('old-checkpoint', mixed, result.injected_old_checkpoint);
        assertUnknown(mixedView, 20);
        assert.match(mixedView.text, /等待本次运行的进度记录/);
        result.late_old_attempt = {};
        const lateView = await show('late-old-attempt', processing, result.late_old_attempt);
        assertUnknown(lateView, 20);
        assert.equal(blockedPosts, 0);
      });

    await check('assembling and independent acceptance at full page count', 'Replay assembling and independent_acceptance with all pages processed.',
      'Two distinct stages, named 100% page progress, no opened Markdown gate while validation is active.', async (result) => {
        const full = {...processing, attempt: newerAttempt, progress_updated_at: nextCheckpoint,
          completed_pages: 20, phase: 'assembling'};
        result.assembling = {};
        const assembling = await show('assembling', full, result.assembling);
        assert.match(assembling.phase, /组装|整理/);
        assertMeasured(assembling, full);
        assert.equal(assembling.markdown.visible, false);
        const checking = {...full, phase: 'independent_acceptance'};
        const accepting = await show('full-acceptance', checking, result);
        assert.equal(accepting.badge, '正在验收');
        assert.match(accepting.phase, /独立验收/);
        assert.equal(assertMeasured(accepting, checking), 100);
        assert.equal(accepting.markdown.visible, false);
        assert.match(accepting.announcement, /正在验收/);
      });

    await check('passed, review, failed, and paused gate', 'Replay terminal and paused states over browser GET.',
      'Only passed opens Markdown; review lists the exact pages; failure and pause give an actionable state.', async (result) => {
        const final = {...processing, attempt: newerAttempt, progress_updated_at: nextCheckpoint,
          completed_pages: 20, phase: null,
          can_cancel: false, progress_freshness: 'not-running'};
        const cases = [
          ['passed', {...final, status: 'completed', backend_status: 'completed', validation_status: 'passed',
            can_open_markdown: true, markdown_path: folder + '/index.md'}, '验收通过'],
          ['review', {...final, status: 'needs-review', backend_status: 'completed', validation_status: 'needs-review',
            review_pages: [6, 14], can_open_report: true, validation_report_path: folder + '/reports/reader-visual-validation.json'}, '需要复核'],
          ['failed', {...final, status: 'failed', backend_status: 'failed', validation_status: 'failed',
            completed_pages: 18, failed_pages: 2, can_resume: true}, '转换失败'],
          ['paused', {...final, status: 'paused', backend_status: 'paused', completed_pages: 18, can_resume: true}, '已暂停'],
        ];
        for (const [name, next, badge] of cases) {
          result[name] = {};
          const view = await show(name, next, result[name]);
          assert.equal(view.badge, badge);
          assert.equal(view.markdown.visible, name === 'passed');
          if (name === 'review' && candidate) {
            await page.locator('#review-pages summary').click();
            await expect(page.locator('#review-list')).toHaveText('第 6、14 页');
          } else if (name === 'review') assert.match(view.text, /第 6、14 页/);
          if (next.can_resume) await expect(page.locator('#resume')).toBeVisible();
        }
      });
    await write('replay-status-inputs.json', responses);
    assert.equal(blockedPosts, 0);
  } finally {
    await context.close();
  }
}

async function proveStopResume(page, fixture, launched, result) {
  const waiting = responseFor(page, 'cancel', 'POST');
  await page.locator('#cancel').click();
  const dialog = page.getByRole('dialog', {name: '停止这本书的转换？'});
  await expect(dialog.getByRole('button', {name: '返回'})).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(page.locator('#cancel')).toBeFocused();
  await page.locator('#cancel').click();
  await dialog.getByRole('button', {name: '确认停止'}).click();
  const stopped = await getRaw(await waiting);
  result.cancel = {response: stopped, view: await rendered(page)};
  assert.equal(stopped.http, 200);
  assert.equal(stopped.task.backend_status, 'cancelled');
  sameIdentity(launched, stopped.task);
  assert.equal(result.cancel.view.badge, '已停止');
  assert.equal(result.cancel.view.markdown.visible, false);
  const official = await manager(fixture.state, 'status', launched.run_id);
  const outcome = JSON.parse(official.stdout);
  result.cancel.official = {raw: official.stdout, status: outcome};
  assert.equal(outcome.status, 'cancelled');
  assert.equal(outcome.active, false);
  assert.equal(outcome.run_root, launched.run_root);
  const resumed = responseFor(page, 'resume', 'POST');
  await page.locator('#resume').click();
  const response = await getRaw(await resumed);
  result.resume = {response, view: await rendered(page)};
  assert.equal(response.http, 200);
  sameIdentity(launched, response.task);
  assert.ok(active.has(response.task.backend_status));
  assert.ok(Date.parse(response.task.attempt) > Date.parse(launched.attempt));
  return response;
}

function sampleKey(task) {
  return JSON.stringify([task.attempt, task.backend_status, task.phase, task.completed_pages,
    task.active_pages, task.progress_freshness]);
}

async function captureAttempt(page, fixture, initial, samples, stopEarly) {
  const endPoll = new AbortController();
  const officialPoller = officialPoll(fixture, initial.task.run_id, endPoll.signal);
  // Keep the sampler's error observed immediately while the browser collects its own evidence.
  void officialPoller.catch(() => {});
  const deadline = Date.now() + 300_000;
  const capture = await fs.open(path.join(evidenceDir, 'live-ui-status.ndjson'), 'a');
  let official;
  let latest = initial;
  const seen = new Set();
  try {
    while (!stop.signal.aborted && Date.now() < deadline) {
      const {task} = latest;
      assert.equal(latest.http, 200, latest.raw);
      sameIdentity(initial.task, task);
      assert.equal(task.attempt, initial.task.attempt);
      const key = sampleKey(task);
      const view = await rendered(page);
      const entry = {response: latest, view};
      if (!seen.has(key) && seen.size < 120) {
        seen.add(key);
        if (task.phase === 'independent_acceptance' || task.completed_pages !== null || seen.size <= 3) {
          entry.screenshot = await picture(page, 'live-' + (samples.length + 1), view);
        }
        samples.push(entry);
      }
      await capture.appendFile(JSON.stringify(entry) + '\n');
      if (!active.has(task.backend_status)) break;
      if (stopEarly && task.completed_pages > 0 && task.completed_pages < pageCount / 4 && task.active_pages.length) break;
      await pause(55);
      latest = await refresh(page);
    }
    assert.ok(!stop.signal.aborted && Date.now() < deadline, 'Live capture exceeded its bounded window');
  } finally {
    endPoll.abort();
    await capture.close();
    official = await officialPoller;
  }
  return {latest, official};
}

async function liveRecovery(page, context, fixture, final, result) {
  const {task} = final;
  const first = responseFor(page, 'status');
  await page.reload({waitUntil: 'domcontentloaded'});
  const reloaded = await getRaw(await first);
  sameIdentity(task, reloaded.task);
  assert.equal(task.attempt, reloaded.task.attempt);
  const prior = await rendered(page);
  await context.setOffline(true);
  try {
    const failed = page.waitForEvent('requestfailed', {timeout: 7000, predicate: (request) =>
      request.method() === 'GET' && new URL(request.url()).pathname === '/api/status'});
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    const request = await failed;
    await expect(page.locator('#badge')).toHaveText('连接中断');
    await expect(page.locator('#connection-text')).toContainText('最近一次取得的信息');
    if (prior.markdown.visible) await expect(page.locator('#markdown')).toBeDisabled();
    const offline = await dom(page);
    Object.assign(result, {kind: 'Chromium offline injection against the real service', reload: {response: reloaded, view: prior},
      offline: {failure: request.failure(), url: request.url(), view: offline}});
    result.offline.screenshot = await picture(page, 'fault-offline', offline);
  } finally {
    await context.setOffline(false);
  }
  const restored = responseFor(page, 'status');
  if (await page.locator('#reconnect').isVisible()) await page.locator('#reconnect').click();
  else await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  const recovered = await getRaw(await restored);
  sameIdentity(task, recovered.task);
  assert.equal(task.attempt, recovered.task.attempt);
  await expect(page.locator('#connection')).toBeHidden();
  assert.equal(await digest(fixture.source), fixture.source_sha256);
  result.restored = {response: recovered, view: await dom(page)};
  result.restored.screenshot = await picture(page, 'fault-restored', result.restored.view);
}

async function verifyTerminal(page, fixture, response, result) {
  const {task} = response;
  const official = await manager(fixture.state, 'status', task.run_id);
  result.official = {raw: official.stdout, status: JSON.parse(official.stdout)};
  result.response = response;
  result.view = await dom(page);
  result.screenshot = await picture(page, 'live-terminal', result.view);
  assert.equal(result.official.status.task_type, 'hybrid-pdf');
  assert.equal(result.official.status.active, false);
  assert.equal(result.official.status.status, task.backend_status);
  assert.equal(result.official.status.run_id, task.run_id);
  assert.equal(result.official.status.run_root, task.run_root);
  const report = path.join(task.run_root, 'reports/page-completion.json');
  const coverage = await read(report);
  result.coverage = {file: report, sha256: await digest(report), report: coverage};
  assert.deepEqual(coverage.completed_pages, Array.from({length: pageCount}, (_, index) => index + 1));
  assert.deepEqual(coverage.failed_pages, []);
  const validator = await command(['adapters/pdf_hybrid_output_validator.py', task.run_root, '--source', fixture.source], 30_000);
  const validation = JSON.parse(validator.stdout);
  result.independent = {raw: validator.stdout, stderr: validator.stderr, report: validation};
  const readerPath = path.join(task.run_root, 'reports/reader-visual-validation.json');
  const reader = await read(readerPath);
  result.reader = {file: readerPath, sha256: await digest(readerPath), report: reader};
  assert.equal(validation.status, 'passed');
  assert.equal(validation.actual_full_pdf_coverage, true);
  assert.equal(validation.source_sha256, fixture.source_sha256);
  assert.equal(reader.semantic_status, 'resolved');
  assert.deepEqual(reader.unresolved_pages, []);
  assert.equal(task.validation_status, 'passed');
  assert.equal(task.completed_pages, pageCount);
  assert.equal(task.can_open_markdown, true);
  assert.equal(task.markdown_path, path.join(task.run_root, 'index.md'));
  assert.equal(await digest(task.markdown_path), validation.index_sha256);
  assert.equal(result.view.badge, '验收通过');
  assert.equal(result.view.markdown.visible, true);
  assert.equal(result.view.markdown.disabled, false);
  assert.equal(assertMeasured(result.view, task), 100);
}

async function liveTest(browser, origin, fixture) {
  const context = await browser.newContext({viewport: {width: 390, height: 844}, timezoneId: 'Asia/Shanghai'});
  try {
    const page = watchPage(await context.newPage());
    const initialStatus = responseFor(page, 'status');
    await page.goto(origin, {waitUntil: 'domcontentloaded'});
    assert.equal((await getRaw(await initialStatus)).task, null);
    assert.deepEqual(await fs.readdir(fixture.output), []);
    await assert.rejects(fs.access(path.join(fixture.state, 'current.json')), {code: 'ENOENT'});
    await page.locator('#source').fill(fixture.source);
    await page.locator('#output').fill(fixture.output);
    const awaiting = responseFor(page, 'preflight', 'POST');
    await page.locator('#submit').click();
    const response = await awaiting;
    const raw = await response.text();
    evidence.preflight = {http: response.status(), raw};
    assert.equal(response.status(), 200, raw);
    const {preflight: plan} = JSON.parse(raw);
    assert.equal(plan.source, fixture.source);
    assert.equal(plan.source_sha256, fixture.source_sha256);
    assert.equal(plan.total_pages, pageCount);
    assert.equal(path.dirname(plan.run_root), fixture.output);
    assert.equal(plan.resume_run_id, null);
    await expect(page.locator('#planned-folder')).toHaveText(plan.run_root);
    await expect(page.locator('#source-pages')).toHaveText('全书 ' + pageCount + ' 页');
    process.stdout.write(JSON.stringify({source: fixture.source, type: 'pdf', sha256: fixture.source_sha256,
      pages: pageCount, selected: 'all', planned_run_root: plan.run_root, origin}) + '\n');
    const starting = responseFor(page, 'start', 'POST');
    await page.getByRole('button', {name: '开始转换'}).click();
    const launched = await getRaw(await starting);
    evidence.launch = launched;
    await write('live-launch.json', {preflight: evidence.preflight, launch: launched, fixture});
    assert.equal(launched.http, 200, launched.raw);
    assert.match(launched.task.run_id, /^book-[0-9a-f]{32}$/);
    assert.equal(launched.task.run_root, plan.run_root);
    assert.equal(launched.task.source_sha256, fixture.source_sha256);
    assert.ok(Number.isFinite(Date.parse(launched.task.attempt)));
    const samples = [];
    let {latest, official} = await captureAttempt(page, fixture, launched, samples, true);
    if (active.has(latest.task.backend_status)) {
      let resumed;
      await check('isolated real stop and same-ID resume', 'Open the stop dialog, leave it once, confirm stop, and continue.',
        'Original registration, package and SHA-256 stay fixed; CLI confirms cancellation and resume starts a distinct attempt.', async (result) => {
          resumed = await proveStopResume(page, fixture, launched.task, result);
        });
      assert.ok(resumed, 'Isolated real resume did not return a task');
      const continued = await captureAttempt(page, fixture, resumed, samples, false);
      latest = continued.latest;
      official = [...official, ...continued.official];
    } else {
      await check('historical real stop and same-ID resume', 'Read the prior isolated browser record without invoking any operation.',
        'Observed previous cancellation and resume reuse the same ID, package, source and fingerprint.', historicalStopResume);
    }
    const pairs = samples.map((sample) => {
      const uiTime = Date.parse(sample.response.received_at);
      const matched = official.filter((entry) => sameCheckpoint(sample.response.task, entry))
        .sort((left, right) => Math.abs(Date.parse(left.received_at) - uiTime) - Math.abs(Date.parse(right.received_at) - uiTime))[0];
      const delta_ms = matched ? Math.abs(Date.parse(matched.received_at) - uiTime) : null;
      return {...sample, official: matched ?? null, delta_ms};
    });
    await write('live-paired.json', pairs);
    const paired = pairs.filter((entry) => entry.official && entry.delta_ms <= 1000 && entry.screenshot?.dom_unchanged);
    await check('multiple paired official CLI and visible page progress checkpoints',
      'Sample real browser refreshes and the official CLI concurrently, preserving raw data plus rendered DOM and screenshots.',
      'At least two distinct intermediate counts from one attempt agree on all progress fields, and the UI shows their count, percentage, stage, timestamp and current page.', async (result) => {
        const processing = paired.filter(({response: {task}}) => task.attempt === latest.task.attempt &&
          task.phase === 'page-processing' && task.progress_freshness === 'recent' &&
          task.completed_pages > 0 && task.completed_pages < pageCount && task.active_pages.length);
        const verified = [];
        for (const {response: {task}, view, screenshot, delta_ms} of processing) {
          const percentage = assertMeasured(view, task);
          assert.match(view.phase, /处理|提取|识别/);
          assertClock(view, task.progress_updated_at);
          assert.equal(view.markdown.visible, false);
          for (const pageNumber of task.active_pages) assert.match(view.position, new RegExp('\\b' + pageNumber + '\\b'));
          assert.ok(Date.parse(task.progress_updated_at) >= Date.parse(task.attempt));
          if (verified.length) assert.ok(task.completed_pages >= verified.at(-1).done);
          verified.push({done: task.completed_pages, active_pages: task.active_pages, percentage,
            progress_updated_at: task.progress_updated_at, screenshot: screenshot.file, delta_ms});
        }
        Object.assign(result, {file: 'live-paired.json', attempt: latest.task.attempt, verified});
        assert.ok(new Set(verified.map((entry) => entry.done)).size >= 2, 'Fewer than two distinct paired intermediate counts');
        assert.ok(new Set(verified.map((entry) => entry.progress_updated_at)).size >= 2, 'No distinct checkpoint times');
      });
    await check('same-attempt full page count while independent acceptance is active',
      'Observe the live acceptance phase at 100% before any terminal response.',
      'Official CLI and browser agree on the still-active acceptance checkpoint; the Markdown control is closed.', async (result) => {
        const sample = paired.find(({response: {task}}) => task.attempt === latest.task.attempt &&
          task.phase === 'independent_acceptance' && task.completed_pages === pageCount);
        result.raw_candidates = pairs.filter(({response: {task}}) => task.phase === 'independent_acceptance')
          .map(({response: {task}, screenshot, delta_ms}) => ({task, screenshot, delta_ms}));
        assert.ok(sample, 'No simultaneous official CLI and browser snapshot caught the full-count acceptance window');
        const {response: {task}, view, screenshot} = sample;
        assert.equal(sample.official.status.active, true);
        assert.equal(view.badge, '正在验收');
        assert.match(view.phase, /独立验收/);
        assertClock(view, task.progress_updated_at);
        assert.equal(assertMeasured(view, task), 100);
        assert.equal(view.markdown.visible, false);
        assert.equal(task.can_open_markdown, false);
        Object.assign(result, {file: 'live-paired.json', screenshot: screenshot.file, attempt: task.attempt, delta_ms: sample.delta_ms});
      });
    await check('official terminal status and independent result gate',
      'Check the final UI, official status, page coverage, validator and reader report against the generated original.',
      'Full coverage and independent semantic pass unlock the same package index after terminal verification.', (result) =>
        verifyTerminal(page, fixture, latest, result));
    await check('refresh and loss of actual Chrome network recover the same run',
      'Reload, take Chromium offline for a real GET, then restore and retry.',
      'Offline content is identified as last-known, actions are disabled, and recovery keeps source, hash, package, attempt and run ID.', (result) =>
        liveRecovery(page, context, fixture, latest, result));
  } finally {
    await context.close();
  }
}

async function cleanupTask(facts) {
  const record = await read(path.join(facts.state, 'current.json')).catch((error) => {
    if (error.code === 'ENOENT') return null;
    throw error;
  });
  if (!record) return {registration: null};
  assert.equal(record.source, facts.source);
  assert.equal(record.source_sha256, facts.source_sha256);
  assert.equal(path.dirname(record.run_root), facts.output);
  assert.match(record.run_id, /^book-[0-9a-f]{32}$/);
  const readStatus = async () => JSON.parse((await manager(facts.state, 'status', record.run_id)).stdout);
  const before = await readStatus();
  const cancelled = before.active ? JSON.parse((await manager(facts.state, 'cancel', record.run_id)).stdout) : null;
  const after = cancelled ? await readStatus() : before;
  return {before, cancelled, after};
}

async function main() {
  let browser;
  let service;
  let fixtureFacts;
  const handlers = ['SIGINT', 'SIGTERM'].map((signal) => {
    const handler = () => {
      stop.abort(new Error(signal));
      if (browser) void browser.close().catch(() => {});
    };
    process.once(signal, handler);
    return [signal, handler];
  });
  try {
    await fs.mkdir(audit, {recursive: true});
    evidenceDir = await fs.mkdtemp(path.join(audit, live ? 'live-' : 'replay-'));
    const temporary = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), 'ebook2md-progress-')));
    const facts = live ? await fixture(temporary) : {state: path.join(temporary, 'state'), output: path.join(temporary, 'output')};
    if (live) fixtureFacts = facts;
    evidence.paths = {temporary, ...facts};
    evidence.build_at_start = await build();
    service = await startService(facts);
    evidence.origin = service.origin;
    browser = await chromium.launch({executablePath: process.env.CHROMIUM_PATH || undefined, timeout: 10_000});
    evidence.chromium = browser.version();
    if (live) {
      await liveTest(browser, service.origin, fixtureFacts);
      if (candidate) await replay(browser, service.origin);
    }
    else {
      await replay(browser, service.origin);
      await check('historical real stop and same-ID resume', 'Read the prior isolated browser record without invoking any operation.',
        'Existing real cancellation and resume reuse the same ID, package, source and fingerprint.', historicalStopResume);
      await assert.rejects(fs.access(path.join(facts.state, 'current.json')), {code: 'ENOENT'});
    }
    evidence.build_at_end = await build();
    assert.deepEqual(evidence.build_at_end, evidence.build_at_start, 'Files changed during the isolated verification');
    assert.deepEqual(evidence.browser_errors, []);
  } catch (error) {
    evidence.error = error.stack || String(error);
  } finally {
    if (stop.signal.aborted) evidence.interrupted = String(stop.signal.reason);
    const cleanup = await Promise.allSettled([
      fixtureFacts ? cleanupTask(fixtureFacts) : Promise.resolve(null),
      browser ? browser.close().then(() => !browser.isConnected()) : Promise.resolve(null),
      service ? service.close() : Promise.resolve(null),
    ]);
    evidence.cleanup = Object.fromEntries(['worker', 'browser_closed', 'service_closed'].map((key, index) =>
      [key, cleanup[index].status === 'fulfilled' ? cleanup[index].value : {error: String(cleanup[index].reason)}]));
    for (const [signal, handler] of handlers) process.removeListener(signal, handler);
    evidence.finished_at = now();
    if (evidenceDir) {
      await write('summary.json', evidence);
      process.stdout.write(path.join(evidenceDir, 'summary.json') + '\n');
    }
    if (evidence.error) process.stderr.write(evidence.error + '\n');
    if (evidence.error || evidence.interrupted || cleanup.some((entry) => entry.status === 'rejected') ||
        evidence.cleanup.worker?.after?.active || evidence.checks.some((entry) => entry.status !== 'pass')) process.exitCode = 1;
  }
}

main().catch((error) => {
  process.stderr.write((error.stack || String(error)) + '\n');
  process.exitCode = 1;
});
