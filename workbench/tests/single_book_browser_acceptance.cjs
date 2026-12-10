'use strict';

// Requires Node.js 22+, Playwright's Chromium, and the project's configured Python.
// Run from any directory. --controls-only runs real preflight plus read-only replay.
// --finish-registered reuses the five-page task recorded by the full run.
// --verify-registered checks the same package without resuming the task.
// --stable writes a new full-run record while preserving the earlier run.
// --receipt-only verifies recovery, then closes and cancels its own temporary task.
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const {execFile, spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {promisify} = require('node:util');
const {chromium} = require('playwright');
const {expect} = require('playwright/test');

const root = path.resolve(__dirname, '../..');
const python = process.env.EBOOK2MD_PYTHON || 'python3';
const pythonEnv = {...process.env, PYTHONDONTWRITEBYTECODE: '1'};
const controlsOnly = process.argv.includes('--controls-only');
const finishRegistered = process.argv.includes('--finish-registered');
const verifyRegistered = process.argv.includes('--verify-registered');
const receiptOnly = process.argv.includes('--receipt-only');
assert.ok([controlsOnly, finishRegistered, verifyRegistered, receiptOnly].filter(Boolean).length <= 1, 'Use a single check mode');
const audit = path.join(root, '.audit/2026-12-05-single-book-completion');
const fullEvidence = path.join(audit, process.argv.includes('--stable') ? 'browser-controls-stable.json' : 'browser-controls.json');
const evidenceFile = controlsOnly ? path.join(audit, 'browser-controls-only.json') :
  finishRegistered ? path.join(audit, 'browser-controls-resumed.json') :
    verifyRegistered ? path.join(audit, 'browser-controls-verified.json') :
      receiptOnly ? path.join(audit, 'browser-controls-receipt.json') : fullEvidence;
const historical = path.join(root, '.audit/2026-12-05-single-book-ui');
const execute = promisify(execFile);
const read = async (file) => JSON.parse(await fs.readFile(file, 'utf8'));
const digest = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');
const receivedStatus = (response) => response.request().method() === 'GET' &&
  ['/api/status', '/api/task'].includes(new URL(response.url()).pathname) && response.ok();
const buttonIds = ['cancel', 'resume', 'markdown', 'folder', 'report', 'log', 'new-book'];
const artifacts = [
  'workbench/single_book_server.py', 'workbench/single-book/index.html',
  'workbench/single-book/single-book.js', 'workbench/single-book/single-book.css',
];
const evidence = {
  started_at: new Date().toISOString(), controls_only: controlsOnly,
  finish_registered: finishRegistered, verify_registered: verifyRegistered,
  scope: 'Chromium headless over a temporary loopback service. Native file dialogs, VoiceOver, and external editors were outside this run.',
  checks: [], transport: [], browser_errors: [],
};
const runPython = (file, args, options) => execute(python, [path.join(root, file), ...args], {
  cwd: root, env: pythonEnv, timeout: 30_000, ...options,
});

function mark(event, fields = {}) {
  evidence.transport.push({time: new Date().toISOString(), event, ...fields});
}

async function check(name, kind, exercise) {
  const result = {name, kind, status: 'fail', observations: {}};
  evidence.checks.push(result);
  try {
    await exercise(result.observations);
    result.status = 'pass';
  } catch (error) {
    result.error = error.stack || String(error);
  }
  process.stdout.write(result.status + ' ' + name + '\n');
  return result.status === 'pass';
}

async function startService(state, output) {
  const child = spawn(python, ['-u', path.join(root, 'workbench/single_book_server.py'),
    '--port', '0', '--state-dir', state, '--default-output', output], {cwd: root, env: pythonEnv});
  const closed = once(child, 'close');
  const lines = createInterface({input: child.stdout});
  const logs = [];
  child.stderr.on('data', (line) => logs.push(line.toString()));
  try {
    const origin = await Promise.race([
      once(lines, 'line', {signal: AbortSignal.timeout(10_000)}).then(([line]) => line),
      closed.then(([code]) => { throw new Error('Service exited ' + code + '\n' + logs.join('')); }),
    ]);
    assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+\/$/);
    assert.notEqual(new URL(origin).port, '8766');
    return {child, closed, origin, logs};
  } catch (error) {
    child.kill();
    await closed.catch(() => {});
    throw error;
  }
}

function observePage(page) {
  page.on('pageerror', (error) => evidence.browser_errors.push(String(error)));
  page.on('request', (request) => {
    const endpoint = new URL(request.url()).pathname;
    if (endpoint.startsWith('/api/')) mark('browser-request', {endpoint, method: request.method()});
  });
}

async function focusByTab(page, id) {
  const visited = [];
  for (let i = 0; i < 35; i++) {
    const active = await page.evaluate(() => document.activeElement.id || document.activeElement.className);
    visited.push(active);
    if (active === id) return visited;
    await page.keyboard.press('Tab');
  }
  throw new Error('Tab did not reach #' + id + ' from ' + visited.join(' → '));
}

async function typePath(page, id, value) {
  await focusByTab(page, id);
  await page.keyboard.press('ControlOrMeta+A');
  await page.keyboard.insertText(value);
  await expect(page.locator('#' + id)).toHaveValue(value);
}

async function view(page) {
  return page.evaluate((ids) => {
    const byId = (id) => document.getElementById(id);
    const text = (id) => byId(id).textContent;
    const progress = byId('pages-done');
    return {
      badge: text('badge'), phase: text('phase'), pages: text('page-total'), current_page: text('page-position'),
      updated: text('updated'), next: text('next-step'), review: text('result-note'),
      focus: document.activeElement.id || document.activeElement.tagName,
      announcement: {text: text('announcement'), role: byId('announcement').getAttribute('role'),
        atomic: byId('announcement').getAttribute('aria-atomic')},
      progress: {visible: !progress.hidden, value: progress.getAttribute('value'), max: progress.getAttribute('max')},
      visible_actions: ids.filter((id) => !byId(id).hidden),
      viewport_width: innerWidth, document_width: document.documentElement.scrollWidth,
    };
  }, buttonIds);
}

async function preflight(page, context, env, result) {
  const {origin, source, state, output, temporary, sha256} = env;
  await page.goto(origin, {waitUntil: 'domcontentloaded'});
  const submit = page.locator('#submit');
  await expect(submit).toBeEnabled();
  await page.keyboard.press('Tab');
  await expect(page.locator('a.skip')).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.locator('#main')).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.locator('#source')).toBeFocused();
  result.wrong_inputs = [];

  async function reject(sourcePath, outputPath, field, code, message) {
    await typePath(page, 'source', sourcePath);
    await typePath(page, 'output', outputPath);
    await focusByTab(page, 'submit');
    const awaited = page.waitForResponse('**/api/preflight');
    await page.keyboard.press('Enter');
    const response = await awaited;
    const payload = await response.json();
    assert.equal(response.status(), 400);
    assert.equal(payload.error.code, code);
    await expect(page.locator('#' + field)).toBeFocused();
    await expect(page.locator('#' + field)).toHaveAttribute('aria-invalid', 'true');
    await expect(page.locator('#' + field + '-error')).toContainText(message);
    await expect(page.locator('#confirmation')).toBeHidden();
    result.wrong_inputs.push({source: sourcePath, output: outputPath, http: response.status(), ...payload.error});
  }

  const corrupt = path.join(temporary, 'not-a-pdf.pdf');
  await fs.writeFile(corrupt, 'Wrong file bytes');
  await reject(path.join(temporary, 'missing.pdf'), output, 'source', 'invalid_source', '已有的 PDF');
  await reject('relative.pdf', output, 'source', 'invalid_source', '完整路径');
  await reject(corrupt, output, 'source', 'unreadable_pdf', '无法读取');
  await reject(source, corrupt, 'output', 'invalid_output', '无法写入');
  await reject(source, state, 'output', 'invalid_output', '个人文件夹');

  const forbidden = await context.request.post(origin + 'api/preflight', {
    data: {source, output}, headers: {Origin: 'https://cross-origin.invalid', 'Sec-Fetch-Site': 'cross-site'},
  });
  assert.equal(forbidden.status(), 403);
  result.cross_origin = await forbidden.json();
  assert.equal(result.cross_origin.error.code, 'local_only');
  assert.deepEqual(await (await context.request.get(origin + 'api/status')).json(), {task: null});
  assert.deepEqual(await fs.readdir(output), []);

  await typePath(page, 'output', output);
  result.keyboard_to_submit = await focusByTab(page, 'submit');
  const awaiting = page.waitForResponse('**/api/preflight');
  await page.keyboard.press('Enter');
  const response = await awaiting;
  assert.equal(response.status(), 200);
  const {preflight: plan} = await response.json();
  assert.equal(path.dirname(plan.run_root), output);
  assert.equal(plan.source, source);
  assert.equal(plan.source_sha256, sha256);
  assert.equal(plan.total_pages, 5);
  assert.ok(plan.token);
  await expect(page.locator('#planned-folder')).toHaveText(plan.run_root);
  await expect(page.locator('#source-pages')).toHaveText('全书 5 页');
  await expect(submit).toHaveText('开始转换');
  const summary = page.locator('#source-details summary');
  for (let i = 0; i < 15 && !(await summary.evaluate((el) => el === document.activeElement)); i++) {
    await page.keyboard.press('Tab');
  }
  await expect(summary).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.locator('#verified-source')).toHaveText(source);
  await expect(page.locator('#source-hash')).toHaveText(sha256);
  result.plan = {source, sha256, run_root: plan.run_root, total_pages: plan.total_pages};
  result.confirmation_ax = await page.locator('#setup-form').ariaSnapshot();
  return plan;
}

async function lostReceipt(page, context, env, plan, result) {
  const {origin, state, output} = env;
  await focusByTab(page, 'submit');
  const forwarded = Promise.withResolvers();
  const drop = Promise.withResolvers();
  let browserPosts = 0;
  const routeStart = async (route) => {
    browserPosts++;
    if (browserPosts !== 1) return route.abort('aborted');
    try {
      const body = route.request().postDataJSON();
      const response = await route.fetch({maxRetries: 0, timeout: 25_000});
      const payload = await response.json();
      result.real_upstream = {http: response.status(), payload};
      mark('real-start-reply-held', {http: response.status(), run_id: payload.task?.run_id});
      forwarded.resolve({response, payload, body});
      await drop.promise;
      mark('inject-lost-reply');
      await route.abort('failed');
    } catch (error) {
      forwarded.reject(error);
      await route.abort('failed').catch(() => {});
    }
  };
  await page.route('**/api/start', routeStart);
  const failure = page.waitForEvent('requestfailed', {
    predicate: (request) => new URL(request.url()).pathname === '/api/start', timeout: 30_000,
  });
  failure.catch(() => {});
  let receipt;
  let postDrop;
  try {
    await page.keyboard.press('Enter');
    await expect(page.locator('#submit')).toBeDisabled();
    await page.keyboard.press('Enter');
    receipt = await forwarded.promise;
    assert.equal(receipt.response.status(), 200);
    assert.equal(receipt.body.preflight_token, plan.token);
    assert.equal(receipt.payload.task.run_root, plan.run_root);
    assert.equal(receipt.payload.task.source_sha256, env.sha256);
    result.keyboard_attempts = 2;
    result.browser_start_posts_after_keyboard = browserPosts;
    assert.equal(browserPosts, 1);

    // A second real HTTP client repeats the same submission while the browser's
    // first request is pending. The first request has already committed upstream.
    const duplicate = await context.request.post(origin + 'api/start', {data: receipt.body});
    result.real_duplicate = {http: duplicate.status(), payload: await duplicate.json()};
    mark('real-duplicate-start-reply', {http: duplicate.status()});
    assert.equal(duplicate.status(), 409);
    assert.ok(['task_active', 'preflight_changed', 'resume_existing'].includes(result.real_duplicate.payload.error.code));
    postDrop = page.waitForResponse(receivedStatus, {timeout: 30_000});
    postDrop.catch(() => {});
  } finally {
    drop.resolve();
  }
  const request = await failure;
  result.browser_network_failure = request.failure();
  assert.match(request.failure().errorText, /FAILED|ABORTED/i);
  const recovered = (await (await postDrop).json()).task;
  result.real_recovery_get = recovered;
  assert.equal(recovered.run_id, receipt.payload.task.run_id);
  assert.equal(recovered.run_root, plan.run_root);
  const registration = await read(path.join(state, 'current.json'));
  const taskDirs = (await fs.readdir(path.join(state, 'tasks'), {withFileTypes: true}))
    .filter((entry) => entry.isDirectory()).map((entry) => entry.name);
  result.registrations = {current: registration, official_task_dirs: taskDirs, output_dirs: await fs.readdir(output)};
  assert.equal(registration.run_id, recovered.run_id);
  assert.deepEqual(taskDirs, [recovered.run_id]);
  const lockDirectories = ['.pdf-task-lock-gates', '.pdf-task-locks'];
  assert.deepEqual(result.registrations.output_dirs.filter((name) => !lockDirectories.includes(name)),
    [path.basename(plan.run_root)]);
  await expect(page.locator('#book')).toHaveText(path.basename(env.source));
  await expect(page.locator('#connection')).toBeHidden();
  await expect(page.locator('#action-message')).toBeVisible();
  await expect(page.locator('#action-message')).toContainText('已找回本次转换');
  await expect(page.locator('#cancel:focus, #new-book:focus')).toHaveCount(1);
  result.interface = await view(page);
  result.recovery_message = await page.locator('#action-message').textContent();
  result.stale_confirmation_visible = await page.locator('#confirmation').isVisible();
  result.retry_label = await page.locator('#submit').textContent();
  result.form_error = (await page.locator('#form-error').isVisible()) ? await page.locator('#form-error').textContent() : null;
  assert.equal(browserPosts, 1);
  assert.equal(result.stale_confirmation_visible, false, 'reconciled registration should dismiss the consumed preflight');
  assert.notEqual(result.retry_label, '开始转换');
  assert.equal(result.form_error, null, 'reconciled registration should clear the ambiguous launch error');
}

async function startNeverReachedService(page, context, env, result) {
  const start = '**/api/start';
  const failed = page.waitForEvent('requestfailed', {predicate: (request) => request.url().endsWith('/api/start')});
  let intercepted = 0;
  await page.route(start, (route) => { intercepted++; return route.abort('failed'); });
  try {
    await focusByTab(page, 'submit');
    await page.keyboard.press('Enter');
    await failed;
    await expect(page.locator('#form-error')).toContainText('未查到本次启动记录');
    await expect(page.locator('#submit')).toHaveText('检查保存位置');
    await expect(page.locator('#confirmation')).toBeHidden();
    result.status = await (await context.request.get(env.origin + 'api/status')).json();
    assert.deepEqual(result.status, {task: null});
    result.start_requests_blocked_before_server = intercepted;
    assert.equal(intercepted, 1);
    assert.deepEqual(await fs.readdir(env.output), []);
    assert.equal(await fs.stat(path.join(env.state, 'current.json')).catch(() => null), null);
  } finally {
    await page.unroute(start);
  }
}

async function recoverSession(page, context, env, result) {
  const {origin, state} = env;
  const registration = await read(path.join(state, 'current.json'));
  const observe = async (tab, navigate) => {
    const awaiting = tab.waitForResponse(receivedStatus);
    await navigate();
    const task = (await (await awaiting).json()).task;
    assert.equal(task.run_id, registration.run_id);
    assert.equal(task.run_root, registration.run_root);
    await expect(tab.locator('#book')).toHaveText(path.basename(registration.source));
    return task;
  };
  result.reload = await observe(page, () => page.reload({waitUntil: 'domcontentloaded'}));
  await page.close();
  assert.ok(page.isClosed());
  const reopened = await context.browser().newContext({viewport: {width: 390, height: 844}});
  try {
    const tab = await reopened.newPage();
    observePage(tab);
    result.reopened_fresh_context = await observe(tab, () => tab.goto(origin, {waitUntil: 'domcontentloaded'}));
    try {
      await reopened.setOffline(true);
      // Request a fresh read via the app's tab-visibility handler. Chromium really
      // denies the GET while this isolated context is offline.
      const offline = tab.waitForEvent('requestfailed', {predicate: (request) =>
        request.method() === 'GET' && new URL(request.url()).pathname === '/api/status'});
      await tab.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
      result.offline_failed_get = (await offline).failure();
      await expect(tab.locator('#badge')).toHaveText('连接中断');
      await expect(tab.locator('#connection-text')).toContainText('最近一次取得的信息');
      await expect(tab.locator('#submit')).toBeDisabled();
      await expect(tab.locator('#announcement')).toContainText('连接中断');
      result.offline_view = await view(tab);
    } finally {
      await reopened.setOffline(false);
    }
    result.restored = await observe(tab, async () => {
      // The app may recover during normal polling before the keyboard reaches Retry.
      if (await tab.locator('#reconnect').isVisible()) {
        await tab.locator('#reconnect').press('Enter');
      } else {
        await tab.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
      }
    });
    await expect(tab.locator('#connection')).toBeHidden();
    result.restored_view = await view(tab);
  } finally {
    await reopened.close();
  }
}

async function controlledStates(browser, env) {
  const {origin, source, output} = env;
  const historicalReviewPath = path.join(historical, 'live-review-projection.json');
  const review = (await read(historicalReviewPath)).task;
  const runRoot = path.join(output, 'read-only-replay');
  const report = path.join(runRoot, 'reports/validation-result.json');
  const base = {
    run_id: 'replay-never-registered', source, run_root: runRoot, output_root: output,
    status: 'running', backend_status: 'running', phase: null, validation_status: 'not-run',
    total_pages: 5, completed_pages: null, current_page: null, failed_pages: null,
    updated_at: '2026-12-05T12:00:00+00:00', can_cancel: true,
  };
  const context = await browser.newContext({viewport: {width: 320, height: 780}});
  let replayPosts = 0;
  try {
    await context.route('**/api/**', (route) => {
      if (route.request().method() === 'GET') return route.fallback();
      replayPosts++;
      return route.abort('aborted');
    });
    const page = await context.newPage();
    observePage(page);
    let task = base;
    let integrityError;
    const replayInputs = [];
    await page.route('**/api/status', (route) => {
      replayInputs.push(task);
      if (integrityError) return route.fulfill({status: 503, json: {error: {code: 'backend_state_unavailable'}}});
      return route.fulfill({status: 200, json: {task}});
    });
    const open = async () => page.goto(origin, {waitUntil: 'domcontentloaded'});
    await check('missing page measurement, 320px keyboard, dialog, and live status', 'controlled GET replay', async (result) => {
      await open();
      await expect(page.locator('#badge')).toHaveText('转换中');
      await expect(page.locator('#page-total')).toHaveText('全书 5 页');
      const progress = page.getByRole('progressbar', {name: '页处理进度'});
      await expect(progress).toBeVisible();
      assert.equal(await progress.getAttribute('value'), null);
      await expect(page.locator('#markdown')).toBeHidden();
      await expect(page.locator('#announcement')).toHaveAttribute('role', 'status');
      await expect(page.locator('#announcement')).toHaveAttribute('aria-atomic', 'true');
      await expect(page.locator('#announcement')).toContainText('转换中');
      result.tab_order = await focusByTab(page, 'cancel');
      result.focus_indicator = await page.locator('#cancel').evaluate((el) => ({
        focus_visible: el.matches(':focus-visible'), outline: getComputedStyle(el).outlineStyle,
      }));
      assert.equal(result.focus_indicator.focus_visible, true);
      assert.notEqual(result.focus_indicator.outline, 'none');
      await page.keyboard.press('Enter');
      const dialog = page.getByRole('dialog', {name: '停止这本书的转换？'});
      await expect(dialog).toBeVisible();
      await expect(dialog.getByRole('button', {name: '返回'})).toBeFocused();
      result.dialog_ax = await dialog.ariaSnapshot();
      await page.keyboard.press('Escape');
      await expect(dialog).toBeHidden();
      await expect(page.locator('#cancel')).toBeFocused();
      assert.equal(replayPosts, 0);
      result.ui = await view(page);
      result.snapshot = task;
      assert.ok(result.ui.document_width <= result.ui.viewport_width);
      result.widths = [];
      for (const width of [320, 390, 800, 1280]) {
        await page.setViewportSize({width, height: 780});
        const actual = await view(page);
        assert.ok(actual.document_width <= width);
        result.widths.push({viewport: width, document: actual.document_width});
      }
      await page.setViewportSize({width: 320, height: 780});
    });
    await check('full page count during validation keeps delivery closed', 'controlled GET replay', async (result) => {
      task = {...base, completed_pages: 5, failed_pages: 0, phase: 'independent_acceptance'};
      await expect(page.locator('#badge')).toHaveText('正在验收');
      await expect(page.locator('#page-total')).toHaveText('已处理 5 / 5 页');
      await expect(page.locator('#pages-done')).toBeVisible();
      await expect(page.locator('#pages-done')).toHaveAttribute('max', '5');
      await expect(page.locator('#pages-done')).toHaveAttribute('value', '5');
      await expect(page.locator('#markdown')).toBeHidden();
      await expect(page.locator('#report')).toBeHidden();
      await expect(page.locator('#announcement')).toContainText('正在验收');
      result.snapshot = task;
      result.ui = await view(page);
    });
    await check('needs review lists the exact pages and directs focus to the report', 'historical projection replay', async (result) => {
      await expect(page.locator('#cancel')).toBeFocused();
      task = review;
      await expect(page.locator('#badge')).toHaveText('需要复核');
      await expect(page.locator('#result-note')).toHaveText('请核对第 ' + review.review_pages.join('、') + ' 页。');
      await expect(page.locator('#next-step')).toContainText(/(?:查看|打开).*验收报告/);
      await expect(page.locator('#report')).toBeVisible();
      await expect(page.locator('#report')).toBeFocused();
      await expect(page.locator('#markdown')).toBeHidden();
      result.snapshot_file = historicalReviewPath;
      result.snapshot = task;
      result.ui = await view(page);
      result.ax = await page.locator('.tracking').ariaSnapshot();
    });
    await check('failure provides diagnostics, review evidence and resume without Markdown', 'controlled GET replay', async (result) => {
      task = {...base, status: 'failed', backend_status: 'failed', validation_status: 'failed',
        completed_pages: 2, failed_pages: 1, can_cancel: false, can_resume: true,
        can_open_report: true, validation_report_path: report, message: '第 3 页处理失败。'};
      await open();
      await expect(page.locator('#badge')).toHaveText('转换失败');
      await expect(page.locator('#page-total')).toHaveText('已处理 2 / 5 页 · 失败 1 页');
      await expect(page.locator('#next-step')).toContainText('查看失败原因');
      await expect(page.locator('#resume')).toBeVisible();
      await expect(page.locator('#report')).toBeVisible();
      await expect(page.locator('#markdown')).toBeHidden();
      await page.locator('#diagnostics summary').press('Enter');
      await expect(page.locator('#diagnostic-text')).toHaveText('第 3 页处理失败。');
      result.snapshot = task;
      result.ui = await view(page);
    });
    await check('completed backend with unknown acceptance evidence keeps Markdown closed', 'controlled GET replay', async (result) => {
      task = {...base, status: 'needs-review', backend_status: 'completed', completed_pages: 5,
        can_cancel: false, can_open_directory: true, message: '无法核对验收报告与 Markdown。'};
      await open();
      await expect(page.locator('#badge')).toHaveText('验收结果待确认');
      await expect(page.locator('#next-step')).toContainText('确认能否取得验收报告');
      await expect(page.locator('#folder')).toBeVisible();
      await expect(page.locator('#report')).toBeHidden();
      await expect(page.locator('#markdown')).toBeHidden();
      result.snapshot = task;
      result.ui = await view(page);
    });
    await check('connected service with inconsistent registration shows status unverified', 'controlled HTTP 503 replay', async (result) => {
      integrityError = true;
      await open();
      await expect(page.locator('#badge')).toHaveText('状态待确认');
      await expect(page.locator('#reconnect')).toBeVisible();
      await expect(page.locator('#submit')).toBeDisabled();
      await expect(page.locator('#markdown')).toBeHidden();
      result.ui = await view(page);
      integrityError = false;
    });
    assert.equal(replayPosts, 0);
    evidence.replay = {replayed_get_count: replayInputs.length, posted_requests: replayPosts};
  } finally {
    await context.close();
  }
}

async function realTerminal(browser, env, result) {
  const {origin, state} = env;
  const context = await browser.newContext();
  try {
    const page = await context.newPage();
    observePage(page);
    const states = [];
    page.on('response', (response) => {
      if (receivedStatus(response)) states.push(response);
    });
    await page.goto(origin, {waitUntil: 'domcontentloaded'});
    try {
      await expect(page.locator('#badge')).toHaveText(/^(验收通过|需要复核|转换失败|验收结果待确认)$/, {timeout: 240_000});
    } finally {
      result.browser_snapshots = await Promise.all(states.map(async (response) => (await response.json()).task));
      result.ui = await view(page);
    }
    const task = result.browser_snapshots.at(-1);
    const manager = await runPython('adapters/pdf_background_task.py', ['status', task.run_id, '--state-root', path.join(state, 'tasks')]);
    const official = JSON.parse(manager.stdout);
    const coverage = await read(path.join(task.run_root, 'reports/page-completion.json'));
    result.official_snapshot = official;
    result.package_page_completion = coverage;
    assert.equal(official.task_type, 'hybrid-pdf');
    for (const key of ['run_id', 'source', 'run_root', 'updated_at']) assert.equal(official[key], task[key]);
    assert.equal(official.status, task.backend_status);
    assert.deepEqual(coverage.completed_pages, [1, 2, 3, 4, 5]);
    assert.deepEqual(coverage.failed_pages, []);
    assert.equal(task.completed_pages, coverage.completed_pages.length);
    assert.equal(task.completed_pages, official.completed_pages);
    assert.equal(task.failed_pages, coverage.failed_pages.length);
    assert.equal(task.failed_pages, official.failed_pages);
    assert.equal(result.ui.progress.value, String(coverage.completed_pages.length));
    assert.equal(task.validation_status, 'passed');
    assert.equal(task.completed_pages, 5);
    await expect(page.locator('#markdown')).toBeVisible();
    await expect(page.locator('#report')).toBeVisible();
    await expect(page.locator('#folder')).toBeVisible();
    await page.locator('#result-paths summary').press('Enter');
    await expect(page.locator('#actual-folder')).toHaveText(task.run_root);
    await expect(page.locator('#actual-report')).toHaveText(task.validation_report_path);
    await expect(page.locator('#announcement')).toHaveText('验收通过');
    result.rendered_paths_ax = await page.locator('.tracking').ariaSnapshot();
    const validation = await runPython('adapters/pdf_hybrid_output_validator.py', [task.run_root, '--source', task.source]);
    result.independent_package_validator = JSON.parse(validation.stdout);
    assert.equal(result.independent_package_validator.status, 'passed');
    assert.equal(result.independent_package_validator.actual_full_pdf_coverage, true);
    assert.equal(result.independent_package_validator.source_sha256, env.sha256);
    assert.equal(await digest(task.markdown_path), result.independent_package_validator.index_sha256);
  } finally {
    await context.close();
  }
}

async function reuseRegistration(page, env, result) {
  const awaiting = page.waitForResponse(receivedStatus);
  await page.goto(env.origin, {waitUntil: 'domcontentloaded'});
  const {task} = await (await awaiting).json();
  const registration = await read(path.join(env.state, 'current.json'));
  for (const key of ['run_id', 'run_root', 'source_sha256']) assert.equal(task[key], registration[key]);
  result.before = task;
  if (task.can_resume) {
    await expect(page.locator('#resume')).toBeVisible();
    await focusByTab(page, 'resume');
    const responsePending = page.waitForResponse('**/api/resume');
    await page.keyboard.press('Enter');
    const response = await responsePending;
    const payload = await response.json();
    result.resume = {http: response.status(), payload};
    assert.equal(response.status(), 200);
    assert.deepEqual(response.request().postDataJSON(), {run_id: task.run_id});
    assert.equal(payload.task.run_id, task.run_id);
    assert.equal(payload.task.run_root, task.run_root);
    const taskDirs = (await fs.readdir(path.join(env.state, 'tasks'), {withFileTypes: true}))
      .filter((entry) => entry.isDirectory()).map((entry) => entry.name);
    assert.deepEqual(taskDirs, [task.run_id]);
  }
}

async function choosePaths() {
  if (finishRegistered || verifyRegistered) {
    const previous = await read(fullEvidence);
    const paths = previous.paths;
    const tempRoot = await fs.realpath(os.tmpdir());
    const relative = path.relative(tempRoot, paths.temporary);
    assert.match(relative, /^ebook2md-browser-controls-[a-zA-Z0-9]+$/);
    assert.equal(await fs.realpath(paths.temporary), paths.temporary);
    assert.equal(paths.state, path.join(paths.temporary, 'state'));
    assert.equal(paths.output, path.join(paths.temporary, 'output'));
    assert.equal(paths.source, path.join(paths.temporary, 'Rain Garden Notebook.pdf'));
    const registration = await read(path.join(paths.state, 'current.json'));
    assert.equal(registration.source, paths.source);
    assert.equal(registration.output_root, paths.output);
    assert.equal(registration.source_sha256, paths.sha256);
    assert.equal(await digest(paths.source), paths.sha256);
    evidence.original_submission = {file: fullEvidence, run_id: registration.run_id, run_root: registration.run_root};
    return paths;
  }
  const temporary = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), 'ebook2md-browser-controls-')));
  const state = path.join(temporary, 'state');
  const output = path.join(temporary, 'output');
  const source = path.join(temporary, 'Rain Garden Notebook.pdf');
  await fs.mkdir(output);
  await runPython('workbench/single-book/sample_pdf.py', [source]);
  return {temporary, state, output, source, sha256: await digest(source)};
}

async function main() {
  let service;
  let browser;
  try {
    await fs.mkdir(audit, {recursive: true});
    evidence.paths = await choosePaths();
    const {state, output, source, sha256} = evidence.paths;
    const version = async () => Object.fromEntries(await Promise.all(artifacts.map(async (name) => [name, await digest(path.join(root, name))])));
    evidence.files_at_start = await version();
    service = await startService(state, output);
    evidence.origin = service.origin;
    browser = await chromium.launch({executablePath: process.env.CHROMIUM_PATH || undefined});
    evidence.chromium = browser.version();
    const env = {...evidence.paths, origin: service.origin};
    const context = await browser.newContext({viewport: {width: 390, height: 844}});
    try {
      const page = await context.newPage();
      observePage(page);
      if (finishRegistered || verifyRegistered) {
        if (finishRegistered) await check('real browser resume reuses the original registration and output package', 'browser + real HTTP', (result) => reuseRegistration(page, env, result));
        await check('browser terminal result agrees with official backend and independent package validation', 'browser + real HTTP + independent package validator', (result) => realTerminal(browser, env, result));
      } else {
        let plan;
        const ready = await check('real keyboard preflight, bad inputs, output restriction and cross-origin denial', 'browser + real HTTP', async (result) => {
          plan = await preflight(page, context, env, result);
        });
        if (ready && controlsOnly) {
          await check('start request lost before reaching the service requires fresh preflight', 'browser transport fault + real GET', (result) => startNeverReachedService(page, context, env, result));
        } else if (ready) {
          await check('real exactly-once submission with a dropped success reply', 'real HTTP + browser transport fault', (result) => lostReceipt(page, context, env, plan, result));
          if (await fs.stat(path.join(state, 'current.json')).catch(() => null)) {
            await check('reload, close/reopen with fresh browser storage, loss and reconnection', 'real GET + Chromium offline fault', (result) => recoverSession(page, context, env, result));
            if (!receiptOnly) await check('browser terminal result agrees with official backend and independent package validation', 'browser + real HTTP + independent package validator', (result) => realTerminal(browser, env, result));
          }
        }
      }
    } finally {
      await context.close();
    }
    await controlledStates(browser, env);
    await check('official cancellation and original-ID resume historical observations', 'existing real browser evidence, no actions replayed', async (result) => {
      const historicalControls = path.join(historical, 'live-browser-controls.json');
      const previous = await read(historicalControls);
      assert.equal(previous.cancelled.backend_status, 'cancelled');
      assert.equal(previous.cancelled.can_resume, true);
      assert.equal(previous.resumed.backend_status, 'running');
      for (const key of ['run_id', 'source_sha256', 'run_root']) {
        assert.equal(previous.first[key], previous.cancelled[key]);
        assert.equal(previous.cancelled[key], previous.resumed[key]);
      }
      result.original_file = historicalControls;
      result.original_file_sha256 = await digest(historicalControls);
      result.run_id = previous.first.run_id;
      result.run_root = previous.first.run_root;
    });
    evidence.files_at_end = await version();
    assert.deepEqual(evidence.files_at_end, evidence.files_at_start, 'Application files changed while browser checks ran');
    assert.deepEqual(evidence.browser_errors, []);
    assert.equal(await digest(source), sha256);
  } catch (error) {
    evidence.error = error.stack || String(error);
  } finally {
    const state = evidence.paths?.state;
    const finalRegistration = service ? await read(path.join(state, 'current.json')).catch(() => null) : null;
    if (finalRegistration) {
      const args = [finalRegistration.run_id, '--state-root', path.join(state, 'tasks')];
      try {
        const status = JSON.parse((await runPython('adapters/pdf_background_task.py', ['status', ...args])).stdout);
        if (status.active && !verifyRegistered) {
          evidence.cleanup_worker = JSON.parse((await runPython('adapters/pdf_background_task.py', ['cancel', ...args])).stdout);
        } else {
          evidence.cleanup_worker = {run_id: status.run_id, status: status.status, active: status.active};
        }
      } catch (error) {
        evidence.cleanup_worker_error = String(error);
      }
    }
    if (browser) {
      try {
        await browser.close();
        evidence.browser_closed = !browser.isConnected();
      } catch (error) {
        evidence.browser_cleanup_error = String(error);
      }
    }
    if (service) {
      service.child.kill();
      const [code, signal] = await service.closed;
      evidence.service_closed = {code, signal};
      evidence.service_stderr = service.logs.join('');
    }
    evidence.finished_at = new Date().toISOString();
    await fs.writeFile(evidenceFile, JSON.stringify(evidence, null, 2) + '\n');
    process.stdout.write(evidenceFile + '\n');
    if (evidence.error || evidence.cleanup_worker_error || evidence.browser_cleanup_error ||
        evidence.checks.some((entry) => entry.status !== 'pass')) process.exitCode = 1;
  }
}

main().catch((error) => {
  process.stderr.write((error.stack || String(error)) + '\n');
  process.exitCode = 1;
});
