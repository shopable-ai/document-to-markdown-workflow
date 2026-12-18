'use strict';

const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const fs = require('node:fs/promises');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

const previewRoot = path.resolve(__dirname, '..');
const api = '/api/preview';
const app = '/preview/index.html';
const desktop = {width: 1440, height: 960};
const compactDesktop = {width: 1280, height: 800};
const mobile = {width: 320, height: 760};
const screenshotDir = process.env.PREVIEW_SCREENSHOT_DIR;
const outputRoot = '/controlled-fixture/output';
const sourceRoot = '/controlled-fixture/state/sources';
const markdown = [
  '# Fixture Markdown', '', 'Body from the Markdown endpoint.', '',
  '| Phase | Result |', '| --- | --- |', '| **Validation** | Report \\| ZIP |', '',
].join('\n');
const acceptedReport = {validator: 'mineru-pdf-package-validator', status: 'passed'};
const reviewReason = '夹具整本页覆盖待复核';
const reviewReport = {
  ...acceptedReport, status: 'needs-review', failures: [{code: 'fixture-incomplete', message: reviewReason}],
};
// Valid ZIP with the exact fixture Markdown and accepted report.
const zip = Buffer.from('UEsDBBQAAAAAAFu6hl3xZNOyegAAAHoAAAAIAAAAaW5kZXgubWQjIEZpeHR1cmUgTWFya2Rvd24KCkJvZHkgZnJvbSB0aGUgTWFya2Rvd24gZW5kcG9pbnQuCgp8IFBoYXNlIHwgUmVzdWx0IHwKfCAtLS0gfCAtLS0gfAp8ICoqVmFsaWRhdGlvbioqIHwgUmVwb3J0IFx8IFpJUCB8ClBLAwQUAAAAAABbuoZdnSwUrT4AAAA+AAAAHgAAAHJlcG9ydHMvdmFsaWRhdGlvbi1yZXN1bHQuanNvbnsidmFsaWRhdG9yIjoibWluZXJ1LXBkZi1wYWNrYWdlLXZhbGlkYXRvciIsInN0YXR1cyI6InBhc3NlZCJ9UEsBAhQDFAAAAAAAW7qGXfFk07J6AAAAegAAAAgAAAAAAAAAAAAAAIABAAAAAGluZGV4Lm1kUEsBAhQDFAAAAAAAW7qGXZ0sFK0+AAAAPgAAAB4AAAAAAAAAAAAAAIABoAAAAHJlcG9ydHMvdmFsaWRhdGlvbi1yZXN1bHQuanNvblBLBQYAAAAAAgACAIIAAAAaAQAAAAA=', 'base64');
const errors = {
  invalidPDF: {code: 'invalid_pdf', message: '夹具 PDF 已损坏，请重新选择'},
  unavailable: {code: 'status_unavailable', message: '暂时无法获取转换状态'},
};

function resolvePlaywright(name) {
  try {
    return require.resolve(name);
  } catch (error) {
    if (error.code !== 'MODULE_NOT_FOUND') throw error;
    const node = process.env.CODEX_MCP_NODE_PATH;
    if (node) {
      const base = path.resolve(path.dirname(node), '../lib');
      return require.resolve(name, {paths: [base]});
    }
    throw new Error('Install Playwright or set NODE_PATH to an existing Playwright installation.', {cause: error});
  }
}

const {chromium} = require(resolvePlaywright('playwright'));
const {expect} = require(resolvePlaywright('playwright/test'));

function upload(name, contents = name) {
  return {name, mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\n' + contents + '\n%%EOF\n')};
}

function fileRecord(id, file) {
  return {
    id, name: file.name, size: file.buffer.length, pages: 4,
    sha256: createHash('sha256').update(file.buffer).digest('hex'),
  };
}

function task(file, status, fields = {}) {
  return {
    ...file, status, processed_pages: null, processing_window: null, package_path: null, elapsed_seconds: null,
    stage: null, dispatched_at: null, finished_at: null, checkpoint_at: null,
    revalidation_started_at: null, revalidated_at: null,
    markdown: false, report: false, asset_count: null, reason: null, ...fields,
  };
}

function batch(id, status, tasks, fields = {}) {
  return {
    id, run_id: 'fixture-run-' + id, status, phase: status, reason: null,
    can_cancel: false, can_resume: false, tasks, ...fields,
  };
}

function json(response, data, status = 200) {
  return response.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store',
  }).end(JSON.stringify(data));
}

async function readBody(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  return Buffer.concat(chunks);
}

function makeFixture(files = []) {
  const uploads = new Map(files.map(([id, file]) => [file.name, {id, file}]));
  const state = {output_root: outputRoot, source_root: sourceRoot, batches: [], pending: []};
  const calls = [];
  const violations = [];
  const deleteOutcomes = [];
  let recoveryOrder = 0;
  let unavailable = false;
  let vision = null;

  async function handle(request, response, endpoint) {
    const method = request.method;
    const call = {method, endpoint};
    calls.push(call);

    try {
      if (method === 'GET' && endpoint === '/state') {
        if (unavailable) return json(response, {error: errors.unavailable}, 503);
        return json(response, state);
      }
      if (method === 'GET' && endpoint === '/vision-settings') return json(response, {vision});
      if (method === 'POST' && ['/vision-settings', '/vision-settings/test'].includes(endpoint)) {
        call.body = JSON.parse(await readBody(request));
        assert.deepEqual(Object.keys(call.body), ['vision']);
        if (endpoint === '/vision-settings/test') {
          if (call.body.vision.model === 'text:latest') {
            return json(response, {error: {message: '服务已响应，但模型未声明支持图片输入。'}}, 422);
          }
          return json(response, {vision: 'supported'});
        }
        vision = call.body.vision;
        return json(response, {vision});
      }
      if (method === 'POST' && endpoint === '/import') {
        const header = request.headers['x-pdf-name'];
        assert.ok(header, 'import must send X-PDF-Name');
        call.name = decodeURIComponent(header);
        const incoming = uploads.get(call.name);
        assert.ok(incoming, 'Unexpected upload ' + call.name);
        assert.deepEqual(await readBody(request), incoming.file.buffer, 'import must send the raw PDF bytes');
        if (incoming.id === 'invalid') return json(response, {error: errors.invalidPDF}, 400);
        const file = fileRecord(incoming.id, incoming.file);
        const duplicate = [...state.pending, ...state.batches.flatMap(item => item.tasks)]
          .find(item => item.sha256 === file.sha256);
        if (duplicate) return json(response, {file: duplicate, duplicate: true});
        state.pending.push(file);
        return json(response, {file, duplicate: false});
      }
      if (method === 'POST' && ['/start', '/remove'].includes(endpoint)) {
        call.body = JSON.parse(await readBody(request));
        const policy = endpoint === '/start' ? state.concurrency_policy : null;
        const fields = policy ? ['ids', 'book_jobs'] : ['ids'];
        if (state.capabilities?.recovery_queue && call.body.auto_recover === true) fields.push('auto_recover');
        assert.deepEqual(Object.keys(call.body).sort(), fields.sort());
        assert.ok(Array.isArray(call.body.ids) && call.body.ids.length > 0);
        assert.equal(new Set(call.body.ids).size, call.body.ids.length);
        const selected = state.pending.filter(file => call.body.ids.includes(file.id));
        assert.equal(selected.length, call.body.ids.length, 'only pending IDs may be submitted');
        if (endpoint === '/start') {
          const id = 'batch-' + (state.batches.length + 1);
          const waiting = state.batches.some(item => ['running', 'queued'].includes(item.status));
          const phase = waiting ? 'waiting-for-dispatch' : 'running';
          const tasks = selected.map(file => task(file, 'queued', {stage: waiting ? phase : null}));
          const started = batch(id, waiting ? 'queued' : 'running', tasks,
            {phase, can_cancel: true, ...(waiting ? {run_id: null} : {})});
          if (policy) {
            const {book_jobs: requested} = call.body;
            assert.ok(requested === null || (Number.isInteger(requested) && requested >= 1 && requested <= policy.max));
            const limit = requested ?? policy.recommended;
            started.concurrency = {requested_limit: limit, file_limit: Math.min(limit, tasks.length), active: null, queued: null};
          }
          state.batches.push(started);
        }
        state.pending = state.pending.filter(file => !call.body.ids.includes(file.id));
        return json(response, endpoint === '/remove' ? {...state, cleanup_deferred: 1} : state);
      }
      if (method === 'POST' && endpoint === '/clear-completed') {
        call.body = JSON.parse(await readBody(request));
        assert.deepEqual(call.body, {});
        let count = 0;
        for (const {history_clearable, tasks} of state.batches) {
          if (!history_clearable) continue;
          for (const current of tasks) {
            if (current.status !== 'passed' || current.history_cleared) continue;
            current.history_cleared = true;
            count++;
          }
        }
        return json(response, {...state, cleared_count: count});
      }
      if (method === 'POST' && endpoint === '/cleanup-estimate') {
        call.body = JSON.parse(await readBody(request));
        assert.ok(Array.isArray(call.body.ids));
        const by_id = Object.fromEntries(call.body.ids.map(id => [id, 2 * 1024 * 1024]));
        return json(response, {bytes: call.body.ids.length * 2 * 1024 * 1024, by_id});
      }
      if (method === 'POST' && endpoint === '/restore-hidden') {
        call.body = JSON.parse(await readBody(request));
        let restored_count = 0;
        for (const item of state.batches.flatMap(batch => batch.tasks)) {
          if (!item.history_cleared || !call.body.ids.includes(item.id)) continue;
          item.history_cleared = false;
          restored_count++;
        }
        return json(response, {...state, restored_count});
      }
      if (method === 'POST' && endpoint === '/delete-books') {
        call.body = JSON.parse(await readBody(request));
        assert.ok(Array.isArray(call.body.ids) && call.body.ids.length > 0);
        let deleted_count = 0;
        let pending_count = 0;
        let reclaimed_bytes = 0;
        const failed = [];
        for (const id of call.body.ids) {
          const pendingIdx = state.pending.findIndex(item => item.id === id);
          if (pendingIdx >= 0) {
            state.pending.splice(pendingIdx, 1);
            deleted_count++;
            reclaimed_bytes += 512 * 1024;
            continue;
          }
          const owner = state.batches.find(item => item.tasks.some(book => book.id === id));
          const book = owner?.tasks.find(item => item.id === id);
          if (!book || !book.can_delete) {
            failed.push({id, name: book?.name || id, message: '批次正在运行或状态无法核验，暂时无法删除。'});
            continue;
          }
          owner.can_resume = false;
          owner.resume_blocked_by_deletion = true;
          owner.tasks = owner.tasks.filter(item => item !== book);
          deleted_count++;
          reclaimed_bytes += 2 * 1024 * 1024;
        }
        state.batches = state.batches.filter(item => item.tasks.length);
        return json(response, {
          ...state,
          deleted_count,
          pending_count,
          failed_count: failed.length,
          failed,
          reclaimed_bytes,
        });
      }
      if (method === 'POST' && endpoint === '/delete-book') {
        call.body = JSON.parse(await readBody(request));
        assert.deepEqual(Object.keys(call.body), ['id']);
        const owner = state.batches.find(item => item.tasks.some(book => book.id === call.body.id));
        const book = owner?.tasks.find(item => item.id === call.body.id);
        assert.ok(book?.can_delete, 'must target an eligible book');
        const outcome = deleteOutcomes.shift();
        if (outcome === 'blocked') {
          return json(response, {error: {message: '该批次仍有写入者，请停止转换后再试。'}}, 409);
        }
        const pending = outcome === 'pending';
        owner.can_resume = false;
        owner.resume_blocked_by_deletion = true;
        owner.tasks = pending ? owner.tasks.map(item => item === book ? task(book, 'cleanup-pending', {
          can_delete: true, history_cleared: false, reason: '部分文件可能已删除。检查本机目录权限后可重试。',
        }) : item) : owner.tasks.filter(item => item !== book);
        state.batches = state.batches.filter(item => item.tasks.length);
        return json(response, {...state, cleanup_pending: pending});
      }
      if (method === 'POST' && ['/cancel', '/resume'].includes(endpoint)) {
        call.body = JSON.parse(await readBody(request));
        const current = state.batches.find(item => item.id === call.body.id);
        assert.ok(current, 'must submit the registered batch id');
        if (endpoint === '/cancel' && current.phase === 'waiting-for-dispatch') {
          assert.deepEqual(call.body, {id: current.id, queued_only: true});
          state.batches = state.batches.filter(item => item !== current);
          state.pending.push(...current.tasks);
          return json(response, state);
        }
        const cancel = endpoint === '/cancel';
        const expected = {id: current.id};
        if (!cancel && current.tasks.length > 1) expected.confirmed_ids = current.tasks.map(book => book.id);
        assert.deepEqual(call.body, expected);
        assert.ok(cancel ? current.can_cancel : current.can_resume);
        current.status = cancel ? 'cancelled' : 'running';
        current.phase = current.status;
        current.can_cancel = !cancel;
        current.can_resume = cancel;
        current.tasks = current.tasks.map(file => task(file, cancel ? 'cancelled' : 'queued',
          cancel && file.dispatched_at ? {dispatched_at: file.dispatched_at,
            finished_at: '2026-12-06T16:02:00Z', elapsed_seconds: 120} : {}));
        return json(response, state);
      }
      if (method === 'POST' && endpoint === '/recover-books' && state.capabilities?.recovery_queue) {
        call.body = JSON.parse(await readBody(request));
        const {ids, request_id, retry_after_repair, book_jobs} = call.body;
        assert.deepEqual(Object.keys(call.body).sort(), ['book_jobs', 'ids', 'request_id', 'retry_after_repair']);
        assert.match(request_id, /^[0-9a-f]{32}$/);
        assert.ok(book_jobs === null || (Number.isInteger(book_jobs) && book_jobs > 0));
        assert.ok(Array.isArray(ids) && ids.length > 0);
        const selected = state.batches.flatMap(item => item.tasks).filter(book => ids.includes(book.id));
        assert.equal(selected.length, ids.length, 'recovery requires distinct registered task IDs');
        assert.ok(selected.every(book => !book.superseded_by));
        assert.ok(selected.every(book => !book.recovery || ['done', 'cancelled'].includes(book.recovery.phase)));
        assert.ok(selected.every(book => (book.format?.toLowerCase() === 'pdf' || !book.format && /\.pdf$/i.test(book.name))
          ? book.recovery_action === 'repair' && book.page_repair?.pages?.length > 0
            && book.page_repair.pages.every(page => Number.isInteger(page) && page > 0)
          : book.recovery_action === 'retry'));
        assert.equal(retry_after_repair, false);
        recoveryOrder++;
        for (const book of selected) {
          book.recovery = {request_id, phase: 'waiting', action: book.recovery_action, order: recoveryOrder};
          book.can_delete = false;
          delete book.recovery_action;
        }
        return json(response, state);
      }
      if (method === 'POST' && endpoint === '/cancel-recovery') {
        call.body = JSON.parse(await readBody(request));
        const book = state.batches.flatMap(item => item.tasks).find(item => item.id === call.body.ids[0]);
        assert.equal(book.recovery.request_id, call.body.request_id);
        book.recovery_action = book.recovery.action;
        book.recovery.phase = 'cancelled';
        return json(response, state);
      }
      if (method === 'POST' && endpoint === '/retry-book') {
        call.body = JSON.parse(await readBody(request));
        assert.deepEqual(Object.keys(call.body), ['id']);
        const original = state.batches.flatMap(item => item.tasks).find(item => item.id === call.body.id);
        assert.ok(original?.can_retry);
        const retried = task({...original, id: 'retried'}, 'queued', {can_retry: false, report: false, reason: null});
        Object.assign(original, {can_retry: false, superseded_by: retried.id});
        state.batches.push(batch('retry-batch', 'running', [retried], {retry_of: original.id, can_cancel: true}));
        return json(response, state);
      }
      if (method === 'POST' && ['/page-repair', '/cancel-page-repair'].includes(endpoint)) {
        call.body = JSON.parse(await readBody(request));
        assert.deepEqual(Object.keys(call.body), ['id']);
        const book = state.batches.flatMap(item => item.tasks).find(item => item.id === call.body.id);
        const repair = book?.page_repair;
        assert.ok(repair, 'must submit the task ID with a repair plan');
        if (endpoint === '/cancel-page-repair') {
          assert.ok(['running', 'validating'].includes(repair.status));
          Object.assign(repair, {status: 'interrupted', can_start: true, reason: '已安全停止，可以续接。'});
          delete state.page_repair_active;
        } else {
          assert.ok(repair.can_start);
          if (state.batches.some(item => item.status === 'running')) {
            return json(response, {error: {message: '存在活动转换，暂时无法核查异常页。'}}, 409);
          }
          Object.assign(repair, {id: repair.id ?? 'fixture-page-repair', status: 'running', can_start: false, reason: null});
          state.page_repair_active = true;
        }
        return json(response, state);
      }
      if (method === 'POST' && endpoint === '/open') {
        call.body = JSON.parse(await readBody(request));
        assert.deepEqual(Object.keys(call.body), ['id']);
        const current = state.batches.flatMap(item => item.tasks).find(item => item.id === call.body.id);
        assert.ok(current?.package_path && ['passed', 'needs-review', 'failed'].includes(current.status));
        return json(response, state);
      }
      const artifact = endpoint.match(/^\/task\/([^/]+)\/(markdown|report|page-repair-report|zip)$/);
      if (method === 'GET' && artifact) {
        const [, id, kind] = artifact;
        const current = state.batches.flatMap(item => item.tasks).find(item => item.id === id);
        assert.ok(current, 'unknown artifact task ' + id);
        if (kind === 'report' && current.report) {
          return json(response, current.status === 'passed' && !current.page_repair ? acceptedReport : reviewReport);
        }
        if (kind === 'page-repair-report' && current.page_repair?.report) {
          return json(response, {...acceptedReport, status: current.page_repair.status, pages: current.page_repair.pages});
        }
        if (kind === 'markdown' && current.markdown) {
          return response.writeHead(200, {'Content-Type': 'text/plain; charset=utf-8'}).end(markdown);
        }
        if (kind === 'zip' && current.status === 'passed' && current.markdown && current.report) {
          return response.writeHead(200, {
            'Content-Type': 'application/zip', 'Content-Disposition': 'attachment; filename="reader-fixture.zip"',
            'Content-Length': zip.length,
          }).end(zip);
        }
      }
      assert.fail('Unexpected request ' + method + ' ' + endpoint);
    } catch (error) {
      violations.push(error.message);
      return json(response, {error: {code: 'unexpected_fixture_request', message: error.message}}, 500);
    }
  }

  return {state, calls, violations, handle, deleteOutcomes, setUnavailable(value) { unavailable = value; }};
}

const types = {'.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css',
  '.svg': 'image/svg+xml', '.png': 'image/png', '.webp': 'image/webp', '.ico': 'image/x-icon',
  '.woff': 'font/woff', '.woff2': 'font/woff2'};

async function servePreview(request, response) {
  try {
    const pathname = decodeURIComponent(new URL(request.url, 'http://127.0.0.1').pathname);
    if (request.method === 'GET' && pathname.startsWith('/preview/')) {
      const file = path.resolve(previewRoot, pathname.slice('/preview/'.length));
      const type = types[path.extname(file)];
      if (file.startsWith(previewRoot + path.sep) && type) {
        const contents = await fs.readFile(file);
        return response.writeHead(200, {'Content-Type': type, 'Cache-Control': 'no-store'}).end(contents);
      }
    }
    return response.writeHead(404).end();
  } catch (error) {
    return response.writeHead(error.code === 'ENOENT' ? 404 : 500).end();
  }
}

const row = (page, id) => page.locator('#taskRows [data-row-id="' + id + '"]');
const rows = (page) => page.locator('#taskRows [data-row-id]');
const filter = (page, status) => page.locator('[data-filter="' + status + '"]');
const zipButton = (page) => page.locator('#downloadZipButton');
const pageProgress = (taskRow) => taskRow.locator('progress, [role=progressbar]');
const detailField = (page, label) => page.locator('#detailFields dt:text-is("' + label + '") + dd');
const previousReport = page => page.locator('#outputList').getByRole('link', {name: '打开上次独立验收报告', exact: true});
const reportHref = book => api + '/task/' + book.id + '/report';

function checkResponse(endpoint, method = 'GET') {
  return response => new URL(response.url()).pathname === api + endpoint && response.request().method() === method;
}

async function openApp(page, origin) {
  const [state] = await Promise.all([page.waitForResponse(checkResponse('/state')), page.goto(origin + app)]);
  assert.ok(state.ok());
  await expect(page.locator('#connectionStatus')).toContainText(/已连接/);
  await expect(page.locator('#fileInput')).toBeEnabled();
}

async function focusByTab(page, locator) {
  for (let index = 0; index < 60; index++) {
    if (await locator.evaluate(element => document.activeElement === element)) return;
    await page.keyboard.press('Tab');
  }
  assert.fail('Tab did not reach ' + locator);
}

async function assertLayout(page, width) {
  const areas = await page.evaluate(() => {
    const box = selector => {
      const {left, right, top, bottom} = document.querySelector(selector).getBoundingClientRect();
      return {left, right, top, bottom};
    };
    return {
      width: innerWidth, documentWidth: document.documentElement.scrollWidth,
      upload: box('#uploadZone'), queue: box('#taskRows'),
      preview: box('#markdownPreview'), details: box('#detailContent'),
    };
  });
  assert.equal(areas.width, width);
  assert.ok(areas.documentWidth <= width, 'document overflows ' + width + ' px: ' + areas.documentWidth);
  assert.ok(areas.upload.bottom <= areas.queue.top, 'queue should follow upload');
  assert.ok(areas.queue.bottom <= areas.preview.top, 'preview should follow queue');
  if (width > 1120) {
    assert.ok(areas.details.left >= areas.upload.right, 'desktop details should be on the right');
  } else {
    assert.ok(areas.details.top >= areas.preview.bottom, 'narrow viewport details should stack below preview');
    assert.ok(areas.preview.right <= width, 'narrow viewport preview should fit');
  }
}

async function assertQueueLayout(page) {
  const layout = await page.evaluate(() => {
    const queue = document.querySelector('.queue-controls');
    const bounds = queue.getBoundingClientRect();
    const controls = ['#startButton', 'label[for="bookJobs"]', '#bookStepper', '#cancelButton', '#resumeButton', '#removePendingButton']
      .map(selector => document.querySelector(selector).getBoundingClientRect().toJSON());
    const notes = ['#queueStatus', '#bookConcurrencyHint'].map(selector => {
      const range = document.createRange();
      range.selectNodeContents(document.querySelector(selector));
      return [...range.getClientRects()].map(rect => rect.toJSON());
    });
    return {width: innerWidth, documentWidth: document.documentElement.scrollWidth, bounds: bounds.toJSON(), controls, notes};
  });
  const {width, documentWidth, bounds, controls, notes} = layout;
  const centerY = box => box.top + box.height / 2;
  const fits = box => box.width > 0 && box.height > 0 && box.left >= bounds.left - 1 && box.right <= bounds.right + 1 &&
    box.top >= bounds.top - 1 && box.bottom <= bounds.bottom + 1;
  assert.ok(documentWidth <= width && bounds.left >= 0 && bounds.right <= width, 'queue overflows the viewport at ' + width + ' px');
  assert.ok(controls.every(fits), 'all queue controls must fit at ' + width + ' px');
  const [start, label, stepper] = controls;
  assert.ok(label.left - start.right >= 0 && label.left - start.right <= 12 &&
    stepper.left - label.right >= 0 && stepper.left - label.right <= 8,
    'the concurrency field should sit immediately to the right of Start at ' + width + ' px');
  assert.ok([label, stepper].every(box => Math.abs(centerY(box) - centerY(start)) <= 1),
    'Start, label and stepper should share a line at ' + width + ' px');
  if (width > 760) {
    assert.ok(controls.every(box => Math.abs(centerY(box) - centerY(start)) <= 1),
      'all queue controls should share one desktop row at ' + width + ' px');
  }
  for (let index = 1; index < controls.length; index++) {
    const previous = controls[index - 1];
    const current = controls[index];
    assert.ok(previous.right <= current.left || previous.bottom <= current.top,
      'queue controls should read in order without overlapping at ' + width + ' px');
  }
  const controlsBottom = Math.max(...controls.map(box => box.bottom));
  assert.ok(notes.every(lines => lines.length && lines.every(box => fits(box) && box.top >= controlsBottom)),
    'the full status and concurrency guidance should fit below the controls at ' + width + ' px');
}

async function assertQueueBreakpoints(page) {
  await assertQueueLayout(page);
  const viewport = page.viewportSize();
  if (viewport.width !== desktop.width) return;
  try {
    for (const width of [compactDesktop.width, 1121, 761, 760, mobile.width]) {
      await page.setViewportSize({...viewport, width});
      await assertQueueLayout(page);
    }
  } finally {
    await page.setViewportSize(viewport);
  }
}

async function assertCompactRow(taskRow) {
  const bounds = await taskRow.boundingBox();
  const width = await taskRow.evaluate(() => innerWidth);
  const minHeight = width > 760 ? 55 : 62;
  assert.ok(bounds && bounds.height >= minHeight && bounds.height <= minHeight + 9,
    'expected a compact row of at least ' + minHeight + ' px, got ' + bounds?.height);
  await expect(taskRow).not.toContainText(/[%％]|已用|耗时|\d+\s*[–—-]\s*\d+\s*页|\d\s*(?:[KMGT]B|B)\b/i, {
    useInnerText: true,
  });
}

async function assertInlineProgress(taskRow, filename) {
  const count = taskRow.locator('.page-count');
  const [rowBox, fileBox, progressBox, countBox, badge, track] = await Promise.all([
    taskRow.boundingBox(),
    taskRow.getByText(filename, {exact: true}).boundingBox(), taskRow.locator('.progress-cell').boundingBox(), count.boundingBox(),
    taskRow.locator('.progress-cell .status-pill').boundingBox(), taskRow.locator('.page-track').boundingBox(),
  ]);
  assert.ok(rowBox && fileBox && progressBox && countBox && badge && track, 'all progress components should be visible');
  const centerY = box => box.y + box.height / 2;
  assert.ok(Math.abs(centerY(badge) - centerY(countBox)) <= 1, 'status and page count should share a line');
  assert.ok(badge.x + badge.width <= countBox.x, 'status should leave space for page count');
  assert.ok(track.y >= Math.max(badge.y + badge.height, countBox.y + countBox.height), 'track should sit below both labels');
  assert.equal(track.width, progressBox.width);
  const width = await taskRow.evaluate(() => innerWidth);
  if (width > 760) {
    assert.ok(fileBox.x + fileBox.width <= progressBox.x, 'filename should leave space for the progress cell');
    assert.ok(Math.abs(centerY(fileBox) - centerY(progressBox)) <= 1, 'desktop progress should center on the filename');
  } else {
    const fileCell = await taskRow.locator('.file-cell').boundingBox();
    assert.ok(fileCell && fileCell.y + fileCell.height <= progressBox.y && Math.abs(fileCell.x - progressBox.x) <= 1,
      'mobile file cell should sit directly above progress');
  }
  assert.ok(progressBox.x <= countBox.x && countBox.x + countBox.width <= progressBox.x + progressBox.width,
    'the page count should fit inside the progress cell');
  assert.ok([fileBox, progressBox, countBox].every(box => box.x >= rowBox.x &&
    box.x + box.width <= rowBox.x + rowBox.width), 'all three elements should fit within the row');
  assert.equal(await count.evaluate(element => {
    const text = document.createRange();
    text.selectNodeContents(element);
    return text.getClientRects().length;
  }), 1, 'page count should fit on one line');
}

async function assertRowActionsFit(taskRow, expectedCount) {
  const {cell, elapsed, icons} = await taskRow.evaluate(row => {
    const bounds = element => element.getBoundingClientRect().toJSON();
    return {
      cell: bounds(row.querySelector('.row-actions')),
      elapsed: bounds(row.querySelector('.elapsed-cell')),
      icons: [...row.querySelectorAll('.row-actions button')].map(bounds),
    };
  });
  assert.equal(icons.length, expectedCount);
  assert.ok(cell.left >= elapsed.right, 'actions should clear the elapsed column');
  for (const [index, icon] of icons.entries()) {
    assert.ok(icon.width >= 24 && icon.left >= cell.left && icon.right <= cell.right, 'action must fit its column');
    assert.equal(icon.top, icons[0].top, 'all actions must share one line');
    if (index > 0) assert.ok(icon.left >= icons[index - 1].right, 'actions must leave space for adjacent icons');
  }
}

async function assertSingleCount(taskRow, filename, count, status = '') {
  const pageCount = taskRow.locator('.page-count');
  await expect(pageCount).toHaveCount(1);
  await expect(pageCount).toBeVisible();
  await expect(pageCount).toHaveText(count);
  await expect(pageProgress(taskRow)).toHaveCount(0);
  const visibleText = (await taskRow.locator('.cell:not(.elapsed-cell, .completion-cell, .row-actions)').allInnerTexts()).join(' ').replace(/\s+/g, ' ');
  const extra = visibleText.replace(filename, '').replace(count, '').replace(status || '验收通过', '').replace(/\bPDF\b/, '').trim();
  assert.equal(extra, '', 'unexpected text beside the filename and page count');
}

async function assertOnFilenameLine(container, filename, indicator) {
  await expect(indicator).toBeVisible();
  const [fileBox, indicatorBox] = await Promise.all([
    container.getByText(filename, {exact: true}).boundingBox(), indicator.boundingBox(),
  ]);
  assert.ok(fileBox && indicatorBox, 'filename and indicator should be visible');
  const centerY = box => box.y + box.height / 2;
  assert.ok(Math.abs(centerY(fileBox) - centerY(indicatorBox)) <= 4,
    'indicator should align vertically with the filename');
  assert.ok(fileBox.x + fileBox.width <= indicatorBox.x || indicatorBox.x + indicatorBox.width <= fileBox.x,
    'indicator should sit beside the filename');
}

async function assertActiveProgress(taskRow, filename, status, current, total) {
  const count = (current ?? '—') + ' / ' + total + ' 页';
  await expect(taskRow).toHaveAttribute('aria-description', status, {timeout: 10_000});
  await assertSingleCount(taskRow, filename, count, status);
  const badge = taskRow.locator('.progress-cell .status-pill');
  await expect(badge).toHaveText(status);
  assert(await badge.evaluate(el => el.scrollWidth <= el.clientWidth), 'status badge text should fit');
}

async function assertReaderUnavailable(page, taskRow) {
  await expect(taskRow.getByRole('img', {name: '验收通过'})).toHaveCount(0);
  await expect(page.locator('#detailContent').getByRole('img', {name: '验收通过'})).toHaveCount(0);
  for (const selector of ['[data-view="preview"]', '[data-view="source"]', '#openNewWindowButton']) {
    await expect(page.locator(selector)).toBeDisabled();
  }
  await expect(zipButton(page)).toBeDisabled();
  await expect(page.locator('#markdownPreview')).toContainText('独立验收通过后可预览 Markdown。');
  await expect(page.locator('#markdownSource')).toBeHidden();
  await expect(page.locator('#outputList').getByRole('link', {name: '打开读者 Markdown'})).toHaveCount(0);
}

async function clickMutation(page, fixture, id, endpoint, body) {
  const button = page.locator(id);
  await expect(button).toBeEnabled();
  const [received] = await Promise.all([page.waitForResponse(checkResponse(endpoint, 'POST')), button.click()]);
  assert.ok(received.ok(), 'mutation ' + endpoint + ' failed');
  assert.deepEqual(fixture.calls.filter(call => call.endpoint === endpoint).at(-1).body, body);
  return received.json();
}

async function selectFile(page, file) {
  await row(page, file.id).getByText(file.name, {exact: true}).click();
  await expect(page.locator('#detailContent')).toContainText(file.name);
}

async function assertCurrentAttempt(page, current, ...older) {
  await expect(row(page, current.id)).toHaveClass(/is-active/, {timeout: 10_000});
  for (const book of older) await expect(row(page, book.id)).toHaveCount(0);
  await expect(filter(page, 'history')).toHaveCount(0);
  await expect(page.locator('[data-latest-attempt-row], #detailLatestAttemptButton, #openCompletedAttempt')).toHaveCount(0);
}

async function checkBookConcurrency(page, fixture, origin, width) {
  const files = [1, 2, 3].map(number => fileRecord('book-' + number, upload('并发样本 ' + number + '.pdf')));
  fixture.state.pending.push(...files);
  fixture.state.concurrency_policy = {cpu_cores: 12, memory_gib: 40, recommended: 3, max: 4};
  await openApp(page, origin);

  const start = page.locator('#startButton');
  const input = page.getByRole('spinbutton', {name: '并发'});
  const decrease = page.getByRole('button', {name: '减少并发'});
  const increase = page.getByRole('button', {name: '增加并发'});
  const reset = page.getByRole('button', {name: '恢复推荐'});
  const hint = page.locator('#bookConcurrencyInfo');
  const status = page.locator('#queueStatus');
  await page.reload();
  await expect(input).toBeEnabled();
  await expect(input).toHaveValue('3');
  await expect(input).toHaveAccessibleDescription('自动 · 推荐 3 本 · 可设 1–4 本 · 12 核 CPU · 40 GiB 内存');
  await expect(reset).toBeHidden();
  await start.focus();
  await page.keyboard.press('Tab');
  await expect(decrease).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(input).toBeFocused();
  await input.press('ArrowDown');
  await expect(input).toHaveValue('2');
  await decrease.click();
  await expect(input).toHaveValue('1');
  await expect(decrease).toBeDisabled();
  await increase.click();
  await expect(input).toHaveValue('2');
  await input.fill('99');
  await input.press('Enter');
  await expect(input).toHaveValue('4');
  await expect(increase).toBeDisabled();
  await input.fill('2');
  await input.press('Tab');
  await expect(input).toHaveValue('2');
  await expect(increase).toBeEnabled();
  await reset.click();
  await expect(input).toHaveValue('3');
  await expect(reset).toBeHidden();
  await assertLayout(page, width);
  await assertQueueBreakpoints(page);

  let disabledDuringStart;
  await page.route('**/api/preview/start', async route => {
    disabledDuringStart = await input.isDisabled();
    await route.continue();
  }, {times: 1});
  for (const file of files.slice(0, 2)) await row(page, file.id).getByRole('checkbox').check();
  await clickMutation(page, fixture, '#startButton', '/start', {ids: ['book-1', 'book-2'], book_jobs: null});
  assert.equal(disabledDuringStart, true, 'the stepper should be disabled before the start response');
  await expect(start).toHaveText('加入队列');
  await expect(input).toBeEnabled();
  await expect(decrease).toBeEnabled();
  await increase.click();
  await expect(input).toHaveValue('4');
  await expect(increase).toBeDisabled();
  await expect(status).toContainText('并发上限 2 本 · 转换中 未知 · 排队 未知');

  const active = fixture.state.batches[0];
  await expect(row(page, files[0].id)).toContainText('排队中');
  active.phase = 'mineru-conversion';
  Object.assign(active.tasks[0], {status: 'running', stage: 'parsing', processed_pages: 1});
  Object.assign(active.concurrency, {active: 1, queued: 1});
  await expect(status).toContainText('并发上限 2 本 · 转换中 1 本 · 排队 1 本', {timeout: 10_000});
  await assertQueueBreakpoints(page);
  active.tasks.forEach((book, index) => Object.assign(book, {status: 'running', stage: 'parsing', processed_pages: index + 1}));
  Object.assign(active.concurrency, {active: 2, queued: 0});
  await expect(status).toContainText('并发上限 2 本 · 转换中 2 本 · 排队 0 本', {timeout: 10_000});
  if (screenshotDir) {
    await page.screenshot({path: path.join(screenshotDir, '并发转换-' + width + '.png'), fullPage: width <= 760});
  }

  Object.assign(active, {status: 'completed', phase: 'finished'});
  await expect(input).toBeEnabled({timeout: 10_000});
  await expect(status).not.toContainText('并发上限');
  await page.reload();
  await expect(input).toBeEnabled();
  await expect(input).toHaveValue('4');

  fixture.setUnavailable(true);
  await expect(page.locator('#connectionStatus')).toHaveText('本机服务未连接', {timeout: 10_000});
  await expect(input).toBeVisible();
  await expect(input).toBeDisabled();
  await expect(input).toHaveValue('');
  await expect(decrease).toBeDisabled();
  await expect(increase).toBeDisabled();
  await expect(hint).toHaveText('本机服务断开。连接恢复后可设置册数。');
  await assertQueueBreakpoints(page);
  fixture.setUnavailable(false);
  await expect(input).toBeEnabled({timeout: 10_000});
  await expect(input).toHaveValue('4');
  await clickMutation(page, fixture, '#startButton', '/start', {ids: ['book-3'], book_jobs: 4});
  await expect(status).toContainText('并发上限 1 本 · 转换中 未知 · 排队 未知');

  fixture.state.concurrency_policy = {cpu_cores: null, memory_gib: null, recommended: 1, max: 1};
  await expect(input).toHaveValue('1', {timeout: 10_000});
  await expect(decrease).toBeDisabled();
  await expect(increase).toBeDisabled();
  await expect(hint).toHaveText('自动 · 推荐 1 本 · 最多 1 本 · 硬件信息未上报');
}

async function checkLayout(page, fixture, origin, width) {
  const file = fileRecord('layout', upload('排版测试-包含一段用于检查窄屏显示的较长名称.pdf'));
  fixture.state.pending.push(file);
  await openApp(page, origin);
  await expect(row(page, file.id)).toContainText('待提交');
  await expect(page.locator('.traffic-lights')).toHaveCount(0);
  await expect(page.getByText('新建转换', {exact: true})).toHaveCount(1);
  await expect(page.locator('#taskSection').getByRole('heading', {name: '转换任务', exact: true})).toHaveCount(1);
  await assertLayout(page, width);
  await assertCompactRow(row(page, file.id));
  const zone = page.locator('#uploadZone');
  await focusByTab(page, zone);
  await expect(zone).toBeFocused();
  const input = page.locator('#fileInput');
  // Observe the input activation in the document instead of racing Chromium's native chooser interception.
  await input.evaluate(element => element.addEventListener('click', event => {
    event.preventDefault();
    element.dataset.fixtureActivated = 'true';
  }, {once: true}));
  await page.keyboard.press('Enter');
  await expect(input).toHaveAttribute('data-fixture-activated', 'true');
  await focusByTab(page, row(page, file.id).getByRole('checkbox'));
  await page.keyboard.press('Space');
  await expect(row(page, file.id).getByRole('checkbox')).toBeChecked();
}

async function checkLegacyQueueLayout(page, origin) {
  await openApp(page, origin);
  const input = page.getByRole('spinbutton', {name: '并发'});
  await expect(input).toBeDisabled();
  await expect(input).toHaveValue('');
  await expect(input).toHaveAccessibleDescription('服务未提供并发设置。批次结束后，用 python3 preview/server.py 和原启动参数重启服务。');
  await assertQueueBreakpoints(page);
}

async function checkLongContent(page, fixture, origin, width) {
  const accepted = fileRecord('long-reader', upload('长预览.pdf'));
  const pending = Array.from({length: 28}, (_, index) => fileRecord('long-' + index, upload('待提交 ' + index + '.pdf')));
  fixture.state.pending.push(...pending);
  const result = task(accepted, 'passed', {markdown: true, report: true, reason: '输出说明。'.repeat(380)});
  fixture.state.batches.push(batch('long-result', 'completed', [result]));
  const markdown = Array.from({length: 80}, (_, index) => '段落 ' + (index + 1)).join('\n\n');
  await page.route('**/task/long-reader/markdown', route => route.fulfill({body: markdown, contentType: 'text/plain'}));
  await openApp(page, origin);
  await assertLayout(page, width);

  const lastBook = row(page, pending.at(-1).id).getByRole('checkbox');
  const sidebar = page.locator('.sidebar');
  const home = sidebar.getByRole('button', {name: '首页'});
  const scroll = locator => locator.evaluate(element => element.scrollTop);
  const previewEnd = page.locator('#markdownPreview').getByText('段落 80', {exact: true});
  const documentScroll = () => page.evaluate(() => scrollY);
  if (width <= 760) {
    await expect(home).toBeInViewport();
    await lastBook.check();
    await expect.poll(documentScroll).toBeGreaterThan(0);
    await selectFile(page, accepted);
    await previewEnd.scrollIntoViewIfNeeded();
    await expect(previewEnd).toBeInViewport();
    await expect.poll(documentScroll).toBeGreaterThan(0);
    await home.click();
    await expect.poll(documentScroll).toBe(0);
    return;
  }

  const [initial, bar, windowBox] = await Promise.all([
    sidebar.boundingBox(), page.locator('.window-bar').boundingBox(), page.locator('.app-window').boundingBox(),
  ]);
  assert.equal(initial.y, bar.y + bar.height, 'sidebar starts below the header');
  assert.equal(initial.y + initial.height, windowBox.y + windowBox.height - 1, 'sidebar fills the window to its bottom border');
  const pane = page.locator(width > 1120 ? '.main-panel' : '.workspace');
  await lastBook.check();
  await expect.poll(() => scroll(pane)).toBeGreaterThan(0);
  await selectFile(page, accepted);
  await previewEnd.scrollIntoViewIfNeeded();
  await expect(previewEnd).toBeInViewport();
  await expect.poll(() => scroll(page.locator('#previewBody'))).toBeGreaterThan(0);
  await sidebar.getByRole('button', {name: '输出文件'}).click();
  await expect(page.locator('#outputsCard h2')).toBeInViewport();
  if (width > 1120) await expect.poll(() => scroll(page.locator('.right-panel'))).toBeGreaterThan(0);
  assert.deepEqual(await sidebar.boundingBox(), initial, 'sidebar position and height are unchanged after list and preview scroll');
  assert.equal(await sidebar.evaluate(element => element.scrollHeight), initial.height, 'sidebar has no vertical overflow');
  assert.equal(await scroll(sidebar), 0);
  assert.equal(await documentScroll(), 0);
  await home.click();
  await expect.poll(() => scroll(pane)).toBe(0);
}

async function checkVisionSettings(page, fixture, origin) {
  await openApp(page, origin);
  const dialog = page.getByRole('dialog', {name: '转换设置'});
  const address = dialog.getByLabel('Ollama 服务地址');
  const model = dialog.getByLabel('Ollama 模型名');
  const status = dialog.getByRole('status');
  const config = {address: 'http://ollama.local:11434', model: 'qwen3-vl:30b'};
  const trigger = page.locator('#settingsButton');
  await expect(trigger).toBeInViewport();
  assert.equal(await trigger.evaluate(el => el.getBoundingClientRect().right <= innerWidth), true);
  await trigger.focus();
  await page.keyboard.press('Enter');
  await expect(status).toContainText('尚未设置');
  await expect(dialog).toContainText('MinerU 4.3.0');
  await expect(dialog).toContainText(outputRoot);
  await expect(dialog).toContainText(sourceRoot);
  assert.equal(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth), true);
  assert.equal(await dialog.evaluate(el => {
    const bounds = el.getBoundingClientRect();
    return bounds.left >= 0 && bounds.right <= innerWidth;
  }), true);
  await address.fill(config.address);
  await model.fill('text:latest');
  await dialog.getByRole('button', {name: '检测连接'}).click();
  await expect(status).toContainText('未声明支持图片输入');
  await expect(model).toHaveValue('text:latest');
  await model.fill(config.model);
  await clickMutation(page, fixture, '#visionTest', '/vision-settings/test', {vision: config});
  await expect(status).toContainText('支持图片输入');
  assert.equal(fixture.calls.some(call => call.method === 'POST' && call.endpoint === '/vision-settings'), false);
  const [saved] = await Promise.all([
    page.waitForResponse(checkResponse('/vision-settings', 'POST')),
    dialog.getByRole('button', {name: '保存设置'}).click(),
  ]);
  assert.deepEqual(await saved.json(), {vision: config});
  await expect(status).toContainText('已保存到本机');
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();

  await openApp(page, origin);
  const sidebarTrigger = page.locator('[data-nav="settings"]');
  await (await sidebarTrigger.isVisible() ? sidebarTrigger : trigger).click();
  await expect(address).toHaveValue(config.address);
  await expect(model).toHaveValue(config.model);
  await clickMutation(page, fixture, '#visionClear', '/vision-settings', {vision: null});
  await expect(address).toHaveValue('');
  await expect(model).toHaveValue('');
  await expect(dialog.getByRole('button', {name: '清除设置'})).toBeDisabled();
  await expect(status).toContainText('已清除');
}

async function checkFolderDrop(page, fixture, origin, books) {
  const temporary = await fs.mkdtemp(path.join(os.tmpdir(), 'preview-folder-drop-'));
  try {
    const root = await fs.realpath(temporary);
    const empty = path.join(root, '无电子书');
    const nested = path.join(root, '书库', '一级', '二级');
    const other = path.join(root, '另一文件夹');
    await Promise.all([empty, nested, other].map(directory => fs.mkdir(directory, {recursive: true})));
    await Promise.all([
      fs.writeFile(path.join(empty, '说明.png'), 'Not an ebook'),
      fs.writeFile(path.join(root, '书库', '目录.png'), 'Ignore this file'),
      ...books.map(([directory, file]) => fs.writeFile(path.join(root, directory, file.name), file.buffer)),
    ]);

    await openApp(page, origin);
    const cdp = await page.context().newCDPSession(page);
    async function drop(files) {
      const {x, y, width, height} = await page.locator('#uploadZone').boundingBox();
      const data = {items: [], files, dragOperationsMask: 1};
      for (const type of ['dragEnter', 'dragOver', 'drop']) {
        await cdp.send('Input.dispatchDragEvent', {type, x: x + width / 2, y: y + height / 2, data});
      }
    }

    await drop([empty]);
    await expect(page.getByText('拖入的文件夹中没有支持的电子书文件。')).toBeVisible();
    await expect(rows(page)).toHaveCount(0);
    await expect(page.locator('#fileInput')).toBeEnabled();
    await drop([path.join(root, '书库'), path.join(root, books[0][1].name), other]);
    await expect(rows(page)).toHaveCount(books.length, {timeout: 20_000});
    await expect(row(page, 'nested')).toContainText('深层.PDF');
    await expect(row(page, 'other')).toContainText('另一册.pdf');
    await expect(page.locator('#startButton')).toBeEnabled();
    assert.deepEqual(fixture.calls.filter(call => call.endpoint === '/import').map(call => call.name).sort(),
      books.map(([, file]) => file.name).sort());
    assert.ok(!fixture.calls.some(call => call.endpoint === '/start'));
  } finally {
    await fs.rm(temporary, {recursive: true, force: true});
  }
}

async function checkQueue(page, fixture, origin, files) {
  const [first, second, third, removable, duplicate, invalid] = files;
  await openApp(page, origin);
  await expect(rows(page)).toHaveCount(0);
  await expect(page.locator('#startButton')).toBeDisabled();
  await expect(page.getByRole('spinbutton', {name: '并发'})).toBeVisible();
  await expect(page.locator('#bookJobs')).toBeDisabled();
  await expect(page.locator('#bookConcurrencyHint')).toContainText('服务未提供并发设置。批次结束后');
  await expect(zipButton(page)).toBeDisabled();
  await expect(page.locator('#startButton')).toHaveAccessibleName(/开始/);
  await expect(page.locator('#removePendingButton')).toHaveAccessibleName(/移除/);
  await expect(zipButton(page)).toHaveAccessibleName(/(?:下载|导出).*ZIP/i);

  const input = page.locator('#fileInput');
  await input.setInputFiles([first, second, third]);
  await expect(row(page, 'first')).toContainText(first.name);
  await expect(row(page, 'second')).toContainText(second.name);
  await expect(row(page, 'third')).toContainText(third.name);
  await expect(input).toBeEnabled();
  const transfer = await page.evaluateHandle(({name, bytes}) => {
    const data = new DataTransfer();
    data.items.add(new File([new Uint8Array(bytes)], name, {type: 'application/pdf'}));
    return data;
  }, {name: removable.name, bytes: [...removable.buffer]});
  try {
    await page.locator('#uploadZone').dispatchEvent('drop', {dataTransfer: transfer});
  } finally {
    await transfer.dispose();
  }
  await expect(row(page, 'remove')).toContainText(removable.name);

  await expect(input).toBeEnabled();
  const [duplicateResponse] = await Promise.all([
    page.waitForResponse(checkResponse('/import', 'POST')), input.setInputFiles(duplicate),
  ]);
  assert.equal((await duplicateResponse.json()).duplicate, true);
  await expect(page.getByText(/同内容副本\.pdf.*(?:重复|已导入|已存在|相同内容)/)).toBeVisible();
  await expect(rows(page)).toHaveCount(4);
  await expect(input).toBeEnabled();
  const [badResponse] = await Promise.all([
    page.waitForResponse(checkResponse('/import', 'POST')), input.setInputFiles(invalid),
  ]);
  assert.equal(badResponse.status(), 400);
  await expect(page.getByText(errors.invalidPDF.message, {exact: false})).toBeVisible();
  await expect(rows(page)).toHaveCount(4);

  await filter(page, 'pending').click();
  await expect(row(page, 'first')).toContainText('待提交');
  const search = page.locator('#globalSearch');
  await search.fill(second.name);
  await expect(rows(page)).toHaveCount(1);
  await expect(row(page, 'second')).toBeVisible();
  await search.clear();
  await expect(rows(page)).toHaveCount(4);
  await row(page, 'remove').getByRole('checkbox').check();
  await clickMutation(page, fixture, '#removePendingButton', '/remove', {ids: ['remove']});
  await expect(row(page, 'remove')).toHaveCount(0);
  await expect(page.locator('#toastRegion')).toContainText('1 个导入副本待清理');
  await row(page, 'first').getByRole('checkbox').check();
  await clickMutation(page, fixture, '#startButton', '/start', {ids: ['first']});
  await filter(page, 'all').click();
  await expect(row(page, 'first')).toContainText('排队中');
  await expect(row(page, 'second')).toContainText('待提交');
  await row(page, 'second').getByRole('checkbox').check();
  await expect(page.getByRole('button', {name: '加入队列', exact: true})).toBeEnabled();

  const [active] = fixture.state.batches;
  const firstRow = row(page, 'first');
  active.tasks[0] = task(active.tasks[0], 'running', {
    processed_pages: 3, processing_window: {first: 4, last: 4}, elapsed_seconds: 83,
    dispatched_at: '2026-12-06T16:00:00Z', checkpoint_at: '2026-12-06T16:01:23Z',
  });
  await assertActiveProgress(firstRow, first.name, '转换中', 3, 4);
  const [reloaded] = await Promise.all([page.waitForResponse(checkResponse('/state')), page.reload()]);
  const refreshed = await reloaded.json();
  assert.equal(refreshed.batches[0].run_id, active.run_id);
  await filter(page, 'processing').click();
  await assertActiveProgress(firstRow, first.name, '转换中', 3, 4);
  await expect(row(page, 'second')).toHaveCount(0);
  await selectFile(page, active.tasks[0]);
  await expect(detailField(page, '当前阶段')).toHaveText('正在解析第 4–4 页');
  await expect(detailField(page, '本轮派发')).toHaveText('12-07 00:00');
  await expect(detailField(page, '页数检查点')).toHaveText('12-07 00:01');

  await filter(page, 'all').click();
  await expect(page.locator('#cancelButton')).toHaveAccessibleName(/取消/);
  await clickMutation(page, fixture, '#cancelButton', '/cancel', {id: active.id});
  await expect(firstRow).toHaveAttribute('aria-description', '已取消');
  await expect(firstRow.locator('.page-count')).toHaveText('— / 4 页');
  await expect(pageProgress(firstRow)).toHaveCount(0);
  await expect(page.locator('#detailContent')).toContainText(first.name);
  await expect(detailField(page, '当前阶段')).toHaveCount(0);
  await expect(detailField(page, '取消时间')).toHaveText('12-07 00:02');
  await expect(page.locator('#resumeButton')).toHaveAccessibleName(/继续|恢复|续跑/);
  await expect(page.locator('#resumeButton')).toBeEnabled();
  const resumed = await clickMutation(page, fixture, '#resumeButton', '/resume', {id: active.id});
  assert.equal(resumed.batches[0].run_id, refreshed.batches[0].run_id);
  await expect(firstRow).toHaveAttribute('aria-description', '排队中');
  await expect(firstRow.locator('.page-count')).toHaveText('— / 4 页');
  await expect(pageProgress(firstRow)).toHaveCount(0);
  await expect(detailField(page, '任务 ID')).toHaveText(active.run_id);
  await expect(detailField(page, '本轮派发')).toHaveCount(0);
  await expect(detailField(page, '页数检查点')).toHaveCount(0);
  await expect(detailField(page, '取消时间')).toHaveCount(0);
  await expect(detailField(page, '当前阶段')).toHaveText('等待队列派发');

  active.tasks[0] = task(active.tasks[0], 'running', {dispatched_at: '2026-12-06T16:03:00Z'});
  await assertActiveProgress(firstRow, first.name, '转换中', null, 4);
  await expect(detailField(page, '当前阶段')).toHaveText('转换中，阶段信息暂缺');
  await expect(detailField(page, '本轮派发')).toHaveText('12-07 00:03');
  Object.assign(active.tasks[0], {processed_pages: 1, processing_window: {first: 2, last: 4}});
  await assertActiveProgress(firstRow, first.name, '转换中', 1, 4);
  await expect(detailField(page, '当前阶段')).toHaveText('正在解析第 2–4 页');

  Object.assign(active, {status: 'paused', phase: 'paused', can_cancel: false, can_resume: true});
  active.tasks[0] = task(active.tasks[0], 'paused', {reason: '夹具磁盘空间不足'});
  await expect(firstRow).toHaveAttribute('aria-description', '已暂停', {timeout: 10_000});
  const resumeButton = page.locator('#resumeButton');
  await expect(resumeButton).toBeEnabled();
  // Lose the response after the service has applied the resume to exercise state reconciliation.
  await page.route('**/api/preview/resume', async route => {
    const response = await route.fetch();
    await response.dispose();
    await route.abort('failed');
  }, {times: 1});
  await resumeButton.click();
  await expect(page.locator('#toastRegion')).toContainText('无法连接本机转换服务，请稍后重试。');
  await expect(firstRow).toHaveAttribute('aria-description', '排队中');
  await expect(firstRow.locator('.page-count')).toHaveText('— / 4 页');
  await expect(detailField(page, '任务 ID')).toHaveText(active.run_id);
  assert.deepEqual(fixture.calls.filter(call => call.method === 'POST' && call.endpoint === '/resume')
    .map(call => call.body), [{id: active.id}, {id: active.id}]);

  Object.assign(active, {status: 'failed', phase: 'failed', can_cancel: false});
  Object.assign(active.tasks[0], {status: 'failed', reason: '夹具转换失败'});
  await expect(row(page, 'first')).toContainText('失败', {timeout: 10_000});
  assert.equal(fixture.calls.filter(call => call.endpoint === '/start').length, 1);
  await expect(row(page, 'second').getByRole('checkbox')).not.toBeChecked();
  await expect(row(page, 'third').getByRole('checkbox')).not.toBeChecked();
  await clickMutation(page, fixture, '#startButton', '/start', {ids: ['second', 'third']});
  await expect(row(page, 'second')).toContainText('排队中');
  await expect(row(page, 'third')).toContainText('排队中');
}

async function checkAppendDuringConversion(page, fixture, origin, first, next) {
  const current = fileRecord('active-book', first);
  const active = batch('current', 'running', [task(current, 'running')], {can_cancel: true});
  fixture.state.batches.push(active);
  await openApp(page, origin);
  await expect(row(page, current.id)).toContainText('转换中');

  const transfer = await page.evaluateHandle(({name, bytes}) => {
    const data = new DataTransfer();
    data.items.add(new File([new Uint8Array(bytes)], name, {type: 'application/pdf'}));
    return data;
  }, {name: next.name, bytes: [...next.buffer]});
  try {
    await page.locator('#uploadZone').dispatchEvent('drop', {dataTransfer: transfer});
  } finally {
    await transfer.dispose();
  }
  await expect(row(page, 'new-book')).toContainText('待提交');
  await filter(page, 'pending').click();
  await row(page, 'new-book').getByRole('checkbox').check();
  await expect(page.getByRole('button', {name: '加入队列', exact: true})).toBeEnabled();
  await clickMutation(page, fixture, '#startButton', '/start', {ids: ['new-book']});
  await expect(row(page, current.id)).toContainText('转换中');
  await expect(row(page, 'new-book')).toContainText('排队中');
  await expect(page.locator('#queueStatus')).toContainText('待派发 1 本');
  await expect(page.locator('#toastRegion')).toContainText('轮到时自动开始转换');
  assert.equal(fixture.state.pending.length, 0);
  assert.equal(fixture.state.batches[1].run_id, null);

  await page.reload();
  await expect(row(page, current.id)).toContainText('转换中');
  await expect(row(page, 'new-book')).toContainText('排队中');
  await row(page, 'new-book').click();
  const waiting = fixture.state.batches[1];
  await expect(page.getByRole('button', {name: '撤回排队', exact: true})).toBeEnabled();
  await clickMutation(page, fixture, '#cancelButton', '/cancel', {id: waiting.id, queued_only: true});
  await expect(row(page, 'new-book')).toContainText('待提交');
  await expect(row(page, current.id)).toContainText('转换中');
  await clickMutation(page, fixture, '#startButton', '/start', {ids: ['new-book']});
  await expect(row(page, 'new-book')).toContainText('排队中');

  const nextBatch = fixture.state.batches[1];
  Object.assign(active, {status: 'completed', phase: 'finished', can_cancel: false});
  active.tasks[0] = task(current, 'passed');
  Object.assign(nextBatch, {status: 'running', phase: 'source-processing', run_id: 'dispatched'});
  nextBatch.tasks[0] = task(nextBatch.tasks[0], 'running', {stage: 'parsing'});
  await expect(row(page, 'new-book')).toContainText('转换中', {timeout: 10_000});
  await expect(page.locator('#queueStatus')).not.toContainText('待派发');
  assert.equal(fixture.calls.filter(call => call.endpoint === '/start').length, 2);
}

async function checkResults(page, context, fixture, origin) {
  const packagePath = outputRoot + '/conversions/mineru/reader';
  const entries = [
    ['accepted', 'passed', '验收通过', {markdown: true, report: true, asset_count: 0}],
    ['missing-report', 'passed', '验收通过', {markdown: true}],
    ['missing-markdown', 'passed', '验收通过', {report: true}],
    ['review', 'needs-review', '待复核', {markdown: true, report: true, reason: reviewReason}],
    ['failed', 'failed', '失败', {reason: '夹具转换失败', package_path: null}],
    ['paused', 'paused', '已暂停', {reason: '夹具磁盘空间不足'}],
    ['unknown', 'unknown', '状态未知', {}],
  ];
  const tasks = entries.map(([id, status, , fields]) => task(fileRecord(id, upload(id + '.pdf')), status, {
    package_path: packagePath, ...fields,
  }));
  const hidden = task(fileRecord('hidden-result', upload('hidden-result.pdf')), 'passed', {history_cleared: true});
  fixture.state.batches.push(batch('results', 'needs-review', [...tasks, hidden]));
  await openApp(page, origin);
  await expect(page.locator('#checksCard, #checkList')).toHaveCount(0);
  await expect(page.locator('[data-resume-row]')).toHaveCount(0);
  for (const [id, , label] of entries) await expect(row(page, id)).toHaveAttribute('aria-description', label);
  for (const id of ['failed', 'paused', 'unknown']) {
    await expect(row(page, id).getByRole('button', {name: /结果目录/})).toHaveCount(0);
  }

  const rowIds = () => rows(page).evaluateAll(items => items.map(item => item.dataset.rowId));
  const reviewIds = ['review', 'failed', 'paused', 'unknown'];
  const allIds = [...reviewIds, 'accepted', 'missing-report', 'missing-markdown'];
  const sort = page.locator('#taskSort');
  await expect(sort).toHaveValue('review-first');
  await expect(filter(page, 'all')).toHaveText('全部 7');
  await expect(filter(page, 'review')).toHaveText('异常 4');
  await expect(filter(page, 'hidden')).toHaveText('已隐藏 1');
  assert.deepEqual(await rowIds(), allIds);
  await filter(page, 'review').click();
  assert.deepEqual(await rowIds(), reviewIds);
  await filter(page, 'hidden').click();
  assert.deepEqual(await rowIds(), [hidden.id]);
  await filter(page, 'all').click();
  const search = page.getByRole('searchbox', {name: '搜索文件'});
  await search.fill('review');
  assert.deepEqual(await rowIds(), ['review']);
  await search.clear();
  await sort.selectOption('original');
  await openApp(page, origin);
  await expect(sort).toHaveValue('original');
  assert.deepEqual(await rowIds(), tasks.map(item => item.id));
  await sort.selectOption('review-first');
  assert.deepEqual(await rowIds(), allIds);
  for (const file of tasks.slice(1)) {
    await selectFile(page, file);
    await expect(zipButton(page)).toBeDisabled();
  }
  await expect(row(page, 'unknown')).not.toContainText(/\d\s*[%％]/);
  await expect(page.locator('#detailContent')).not.toContainText(/\d\s*[%％]/);

  await selectFile(page, tasks[3]);
  const outputs = page.locator('#outputList');
  await expect(page.locator('#markdownPreview')).toContainText('在「输出文件」打开独立验收报告，查看异常详情。');
  const reportAction = outputs.getByRole('link', {name: /报告|report/i});
  const [reportResponse] = await Promise.all([
    context.waitForEvent('response', {predicate: checkResponse('/task/review/report'), timeout: 8_000}), reportAction.click(),
  ]);
  assert.deepEqual(await reportResponse.json(), reviewReport);
  assert.equal(fixture.calls.filter(call => call.endpoint.endsWith('/zip')).length, 0);

  await selectFile(page, tasks[0]);
  await expect(zipButton(page)).toBeEnabled();
  await expect(outputs).toContainText(/Markdown|\.md/i);
  await expect(reportAction).toBeVisible();
  const preview = page.locator('#markdownPreview');
  const source = page.locator('#markdownSource');
  await expect(preview.getByRole('heading', {name: 'Fixture Markdown'})).toBeVisible();
  await expect(preview).toContainText('Body from the Markdown endpoint.');
  const table = preview.getByRole('table');
  await expect(table.getByRole('columnheader', {name: 'Phase'})).toBeVisible();
  await expect(table.getByRole('cell', {name: 'Report | ZIP', exact: true})).toBeVisible();
  await expect(table.getByRole('cell', {name: 'Validation'}).locator('strong')).toBeVisible();
  assert.ok(fixture.calls.some(call => call.method === 'GET' && call.endpoint === '/task/accepted/markdown'));
  await page.locator('[data-view="source"]').click();
  await expect(source).toBeVisible();
  assert.equal(await source.textContent(), markdown);
  await expect(preview).toBeHidden();
  await page.locator('[data-view="preview"]').click();
  await expect(preview).toBeVisible();
  await expect(source).toBeHidden();

  const [download] = await Promise.all([page.waitForEvent('download'), zipButton(page).click()]);
  assert.match(download.suggestedFilename(), /\.zip$/i);
  assert.equal(await download.failure(), null);
  const downloaded = await download.createReadStream();
  assert.deepEqual(Buffer.concat(await downloaded.toArray()), zip);
  assert.deepEqual(fixture.calls.filter(call => call.endpoint.endsWith('/zip')), [
    {method: 'GET', endpoint: '/task/accepted/zip'},
  ]);
}

async function checkRowResume(page, fixture, origin, width) {
  const review = task(fileRecord('review', upload('待复核.pdf')), 'needs-review', {reason: reviewReason, report: true});
  const passed = task(fileRecord('passed', upload('同批已通过.pdf')), 'passed');
  const other = task(fileRecord('other', upload('另一批次.pdf')), 'running');
  const reviewBatch = batch('review-batch', 'needs-review', [review], {can_resume: true});
  const otherBatch = batch('other-batch', 'running', [other], {can_cancel: true});
  fixture.state.batches.push(otherBatch, reviewBatch, batch('unrelated', 'completed', [passed]));
  await openApp(page, origin);

  const target = row(page, review.id);
  const resume = target.getByRole('button', {name: '续跑 待复核.pdf'});
  const detailResume = page.getByRole('button', {name: '续跑这本书'});
  await expect(resume).toBeVisible();
  await expect(resume).toHaveText('');
  await expect(resume.locator('svg path[fill="currentColor"]')).toBeVisible();
  await expect(resume).toBeDisabled();
  await expect(resume).toHaveAttribute('title', /已有批次在运行/);
  await expect(row(page, passed.id).locator('[data-resume-row]')).toHaveCount(0);
  const box = await resume.boundingBox();
  assert.ok(box && box.x >= 0 && box.x + box.width <= width);
  await selectFile(page, review);
  await expect(detailResume).toBeDisabled();
  await expect(page.locator('#detailRecoveryStatus')).toHaveText(/已有批次在运行/);

  otherBatch.tasks[0] = task(other, 'passed');
  Object.assign(otherBatch, {status: 'completed', phase: 'finished', can_cancel: false, can_resume: true});
  await expect(resume).toBeEnabled({timeout: 10_000});
  await target.focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#detailHeading')).toBeFocused();
  await expect(detailResume).toBeEnabled();
  await expect(detailResume).toHaveAccessibleDescription(/只续跑这本书/);
  await expect(page.locator('#outputList').getByRole('link', {name: '打开独立验收报告'})).toBeVisible();
  if (width === mobile.width) await selectFile(page, other);

  const [response] = await Promise.all([
    page.waitForResponse(checkResponse('/resume', 'POST')),
    width === mobile.width ? resume.tap() : detailResume.press('Enter'),
  ]);
  assert.ok(response.ok());
  const snapshot = await response.json();
  assert.equal(snapshot.batches.find(item => item.id === reviewBatch.id).run_id, reviewBatch.run_id);
  assert.deepEqual(fixture.calls.filter(call => call.method === 'POST').map(({endpoint, body}) => ({endpoint, body})),
    [{endpoint: '/resume', body: {id: reviewBatch.id}}]);
  await expect(target).toHaveAttribute('aria-description', '排队中');
  await expect(resume).toHaveCount(0);
  await expect(detailResume).toBeHidden();
  await expect(page.locator('#detailContent')).toContainText(review.name);
  await expect(detailField(page, '任务 ID')).toHaveText(reviewBatch.run_id);
  await expect(page.locator('#toastRegion')).toContainText('已提交原批次续跑');
}

async function checkRowRetry(page, fixture, origin, width) {
  const file = {...fileRecord('review', upload('待复核.pdf')), pages: 466};
  const review = task(file, 'needs-review', {
    reason: '原 PDF 第 462、463、464 页有文字或可见内容，MinerU 未生成内容块。',
    package_path: outputRoot + '/prior', report: true, can_retry: true, retry_tier: 'basic', processed_pages: 466,
  });
  const passed = task(fileRecord('passed', upload('同批已通过.pdf')), 'passed');
  fixture.state.batches.push(batch('prior', 'needs-review', [passed, review], {can_resume: true}));
  await openApp(page, origin);
  await filter(page, 'review').click();
  const original = row(page, review.id);
  await selectFile(page, review);
  const detailRetry = page.getByRole('button', {name: '整本重转这本 PDF'});
  await expect(detailRetry).toBeEnabled();
  await expect(detailRetry).toHaveAccessibleDescription(/从第 1 页重新解析整本 PDF。保留原结果和验收报告/);
  await expect(original.locator('.page-count')).toHaveText('466 / 466 页');
  await expect(detailField(page, '解析范围')).toHaveText('整本已解析，验收仍待复核');
  await expect(page.getByRole('button', {name: '续跑所属批次'})).toBeHidden();
  await expect(original.locator('[data-retry-row]')).toHaveCount(0);
  await expect(original.locator('[data-resume-row]')).toHaveCount(0);
  await expect(original.locator('[data-recover-row]')).toHaveCount(0);

  const dialog = page.getByRole('dialog', {name: '确认重转这本 PDF'});
  const cancel = dialog.getByRole('button', {name: '取消'});
  const confirm = dialog.getByRole('button', {name: '开始整本重转'});
  const open = () => width === mobile.width ? detailRetry.tap() : detailRetry.press('Enter');
  await open();
  await expect(dialog).toContainText(review.name);
  await expect(dialog).toContainText('从第 1 页重新解析整本 PDF（466 页）');
  await expect(dialog).toContainText('MinerU Basic');
  await expect(dialog).toContainText('上次的结果和验收报告会保留');
  await expect(cancel).toBeFocused();
  const dialogBounds = await dialog.boundingBox();
  assert.ok(dialogBounds && dialogBounds.x >= 0 && dialogBounds.x + dialogBounds.width <= width);
  if (width === mobile.width) await cancel.tap();
  else await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  assert.ok(!fixture.calls.some(call => call.method === 'POST'));

  await open();
  if (width === desktop.width) {
    fixture.state.batches.push(batch('other-active', 'running', [task(fileRecord('other', upload('另一批次.pdf')), 'running')]));
    await expect(confirm).toBeDisabled({timeout: 10_000});
    await expect(dialog.getByRole('status')).toHaveText(/已有批次在运行/);
    assert.ok(!fixture.calls.some(call => call.method === 'POST'));
    fixture.state.batches.pop();
    await expect(confirm).toBeEnabled({timeout: 10_000});
  }

  const [response] = await Promise.all([
    page.waitForResponse(checkResponse('/retry-book', 'POST')),
    width === mobile.width ? confirm.tap() : confirm.press('Enter'),
  ]);
  assert.ok(response.ok());
  assert.deepEqual(fixture.calls.filter(call => call.method === 'POST').map(({endpoint, body}) => ({endpoint, body})),
    [{endpoint: '/retry-book', body: {id: review.id}}]);
  const retried = row(page, 'retried');
  await expect(retried).toHaveAttribute('aria-description', '排队中');
  await expect(retried).toContainText('整本重转 · 本次进度');
  await expect(retried.locator('.page-count')).toHaveText('— / 466 页');
  await expect(row(page, passed.id)).toHaveAttribute('aria-description', '验收通过');
  await expect(detailField(page, '任务 ID')).toHaveText('fixture-run-retry-batch');
  await expect(previousReport(page)).toHaveAttribute('href', reportHref(review));
  const current = fixture.state.batches.find(item => item.retry_of === review.id).tasks[0];
  Object.assign(current, {status: 'running', stage: 'parsing', processed_pages: 0, processing_window: {first: 1, last: 64}});
  await expect(retried.locator('.page-count')).toHaveText('0 / 466 页', {timeout: 10_000});
  Object.assign(current, {processed_pages: 64, processing_window: {first: 65, last: 128}});
  await expect(retried.locator('.page-count')).toHaveText('64 / 466 页', {timeout: 10_000});
  await assertCurrentAttempt(page, current, review);
  await expect(filter(page, 'all')).toHaveText('全部 2');
  await expect(filter(page, 'review')).toHaveText('异常 0');
  await expect(filter(page, 'hidden')).toBeHidden();
  await expect(detailRetry).toBeHidden();
  await expect(detailField(page, '上次结果')).toContainText('待复核');
  await expect(detailField(page, '上次结果')).toContainText('466 / 466 页');
  await expect(previousReport(page)).toBeVisible();
  await expect(detailField(page, '任务 ID')).toHaveText('fixture-run-retry-batch');
  assert.equal(fixture.calls.filter(call => call.method === 'POST').length, 1);
}

async function checkMixedBatchRecovery(page, fixture, origin, width) {
  const touch = width === mobile.width;
  const waiting = '原批次仍在运行，结束后可恢复。';
  const missingImage = 'MinerU conversion failed: MinerU exited with code 1\nLoading weights\n错误: Missing materialized HTML image: fig3.png';
  const epubFallback = 'Pandoc 解析异常，已回退使用本地原生 EPUB 解包脚本，建议核对复杂排版';
  const pdf = task(fileRecord('missing-image', upload('深入理解 AI Agent.pdf')), 'failed', {reason: missingImage});
  const epub = task(fileRecord('fallback', upload('Agentic AI Systems.epub')), 'needs-review', {
    format: 'epub', pages: 2, processed_pages: 2, unit_label: '章', package_path: outputRoot + '/ebook', report: true,
    adapter: 'native-epub-fallback', reason: epubFallback,
  });
  const running = task(fileRecord('same-batch-running', upload('同批仍在转换.pdf')), 'running');
  const mixed = batch('mixed', 'running', [pdf, epub, running], {can_cancel: true});
  const reviews = [1, 2].map(number => task(fileRecord('review-' + number, upload('待核查 ' + number + '.pdf')),
    'needs-review', {can_retry: true, report: true}));
  fixture.state.batches.push(batch('earlier', 'needs-review', reviews), mixed);
  await openApp(page, origin);
  await filter(page, 'review').click();
  await expect(filter(page, 'review')).toHaveText('异常 4');
  await expect(rows(page)).toHaveCount(4);
  const pdfRow = row(page, pdf.id), epubRow = row(page, epub.id);
  const resume = pdfRow.locator('[data-resume-row]');
  const retry = epubRow.getByRole('button', {name: '重新转换 ' + epub.name});
  await expect(pdfRow.getByText('MinerU 输出缺少图片 fig3.png')).toBeVisible();
  await expect(epubRow.getByText(epubFallback)).toBeVisible();
  for (const target of [pdfRow, epubRow]) {
    await expect(target.getByText(waiting)).toBeVisible();
    await expect(target).toHaveAttribute('aria-description', new RegExp(waiting));
  }
  await expect(resume).toHaveCount(0);
  await expect(retry).toHaveCount(0);
  await selectFile(page, pdf);
  await expect(detailField(page, '状态说明')).toContainText('Missing materialized HTML image: fig3.png');
  await expect(page.locator('#detailRecoveryStatus')).toHaveText(waiting);
  await selectFile(page, epub);
  await expect(page.locator('#detailRecoveryStatus')).toHaveText(waiting);
  await expect(page.getByRole('link', {name: '打开独立验收报告'})).toBeVisible();
  await expect(zipButton(page)).toBeDisabled();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  assert.equal(fixture.calls.filter(call => call.method === 'POST').length, 0);

  Object.assign(mixed, {status: 'needs-review', phase: 'finished', can_cancel: false, can_resume: true});
  Object.assign(running, {status: 'passed'});
  epub.can_retry = true;
  Object.assign(pdf, {can_retry: true, retry_tier: 'basic', attempt_counts: {converted: 3, failed: 3, revalidated: 0}});
  await expect(pdfRow.locator('[data-retry-row]')).toHaveCount(0);
  await expect(resume).toHaveCount(0);
  await selectFile(page, pdf);
  await expect(detailField(page, '本批记录')).toHaveText('转换 3 次 · 失败 3 次');
  await page.getByRole('button', {name: '整本重转这本 PDF'}).click();
  await expect(page.locator('#retryBookTier')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('#retryBookDialog')).toBeHidden();
  await expect(retry).toBeEnabled();
  await expect(page.getByText(waiting, {exact: true})).toHaveCount(0);

  const [retried] = await Promise.all([
    page.waitForResponse(checkResponse('/retry-book', 'POST')),
    touch ? retry.tap() : retry.press('Enter'),
  ]);
  assert.ok(retried.ok());
  const retryBatch = (await retried.json()).batches.find(item => item.retry_of === epub.id);
  assert.notEqual(retryBatch.run_id, mixed.run_id);
  assert.deepEqual(retryBatch.tasks.map(item => item.name), [epub.name]);
  await assertCurrentAttempt(page, retryBatch.tasks[0], epub);
  await expect(filter(page, 'hidden')).toBeHidden();
  await expect(detailField(page, '任务 ID')).toHaveText(retryBatch.run_id);
  await expect(detailField(page, '上次结果')).toContainText('待复核');
  await expect(detailField(page, '上次结果')).toContainText('2 / 2 章');
  await expect(previousReport(page)).toHaveAttribute('href', reportHref(epub));

  Object.assign(fixture.state.batches.find(item => item.retry_of === epub.id), {status: 'completed', can_cancel: false});
  await filter(page, 'review').click();
  await selectFile(page, pdf);
  const batchButton = page.locator('#resumeButton');
  const dialog = page.locator('#resumeBatchDialog');
  const confirm = page.locator('#confirmResumeBatch');
  await expect(batchButton).toHaveText('续跑整批 · 3 本');
  await expect(batchButton).toBeEnabled({timeout: 10_000});
  await batchButton.click();
  await expect(dialog.getByRole('button', {name: '取消'})).toBeFocused();
  await expect(dialog.locator('li')).toHaveCount(3);
  await expect(dialog).toContainText('跳过旧记录');
  await expect(dialog).toContainText('复验通过后跳过');
  await expect(dialog).toContainText('转换 3 次 · 失败 3 次');
  assert.equal(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth), true);
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  assert.equal(fixture.calls.filter(call => call.endpoint === '/resume').length, 0);
  await batchButton.click();
  const [resumed] = await Promise.all([
    page.waitForResponse(checkResponse('/resume', 'POST')),
    touch ? confirm.tap() : confirm.press('Enter'),
  ]);
  assert.ok(resumed.ok());
  assert.equal((await resumed.json()).batches.find(item => item.id === mixed.id).run_id, mixed.run_id);
  assert.deepEqual(fixture.calls.filter(call => call.method === 'POST').map(call => [call.endpoint, call.body]), [
    ['/retry-book', {id: epub.id}], ['/resume', {id: mixed.id, confirmed_ids: [pdf.id, epub.id, running.id]}],
  ]);
}

async function checkRecoveryQueue(page, fixture, origin, width, scope) {
  const repairs = [1, 2].map(number => task(fileRecord('repair-' + number, upload('选集校样' + number + '.pdf')),
    'needs-review', {
      recovery_action: 'repair', can_delete: true, report: true, package_path: outputRoot + '/repair-' + number,
      page_repair: {status: 'ready', can_start: true, pages: [2], reused_pages: 3, checked_pages: [], resolved_pages: []},
    }));
  const pdf = task(fileRecord('retry-pdf', upload('选集插图.pdf')), 'needs-review', {
    recovery_action: 'retry', retry_tier: 'basic', can_delete: true, report: true, package_path: outputRoot + '/pdf',
  });
  const epub = task(fileRecord('retry-epub', upload('选集原文.epub')), 'needs-review', {
    recovery_action: 'retry', format: 'epub', unit_label: '章', can_delete: true,
    report: true, package_path: outputRoot + '/epub',
  });
  const failed = task(fileRecord('no-package', upload('无包失败.pdf')), 'failed', {
    recovery_action: 'retry', can_delete: true, reason: '未生成转换包',
  });
  const targets = [...repairs, epub];
  const running = task(fileRecord('running', upload('另一批次.pdf')), 'running');
  const active = batch('other', 'running', [running], {can_cancel: true});
  fixture.state.capabilities = {recovery_queue: true, pdf_page_recovery_only: true};
  fixture.state.concurrency_policy = {cpu_cores: 12, memory_gib: 40, recommended: 3, max: 4};
  fixture.state.pending.push(fileRecord('pending', upload('选集待提交.pdf')));
  fixture.state.batches.push(batch('prior', 'needs-review', [
    ...targets, pdf, failed,
    task(fileRecord('passed', upload('选集通过.pdf')), 'passed', {can_delete: true}),
    task(fileRecord('hidden', upload('选集隐藏.pdf')), 'passed', {history_cleared: true}),
    task(fileRecord('cleanup', upload('选集清理.pdf')), 'cleanup-pending', {can_delete: true}),
  ]), active);

  await openApp(page, origin);
  const activate = button => width === mobile.width ? button.tap() : button.click();
  const trigger = page.locator('#recoverBooksButton');
  const dialog = page.locator('#recoverBooksDialog');
  const confirm = dialog.locator('#confirmRecoverBooks');
  const fallback = dialog.locator('#retryAfterRepair');
  const status = page.locator('#recoveryStatus');
  const posts = () => fixture.calls.filter(call => call.method === 'POST');
  const recoverRow = book => row(page, book.id).locator('[data-recover-row]');
  const expectNoEligibleSelection = async () => {
    await expect(trigger).toBeVisible();
    await expect(trigger).toBeDisabled();
    await expect(trigger).toHaveText('一次性修复 · 已勾选 1 本 · 可处理 0 本');
    await expect(page.locator('#recoverySelectionHint')).toBeVisible();
  };
  const openPlan = async (books, button = trigger) => {
    await activate(button);
    await expect(dialog).toBeVisible();
    const items = dialog.locator('#recoverBooksList li');
    await expect(items).toHaveCount(books.length);
    for (const book of books) {
      const item = items.filter({hasText: book.name});
      await expect(item).toContainText(book.page_repair
        ? 'PDF 物理页 ' + book.page_repair.pages.join('、')
        : '重新转换这本书');
    }
    await expect(fallback).toHaveCount(0);
    await expect(confirm).toBeEnabled();
    assert.equal(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth), true);
  };
  const submitPlan = async (books, button) => {
    const before = posts().length;
    await openPlan(books, button);
    assert.equal(posts().length, before);
    const refreshWhileOpen = button && width === desktop.width && scope === 'checked';
    if (refreshWhileOpen) {
      const oldButton = await button.elementHandle();
      running.processed_pages = 2;
      await expect.poll(() => oldButton.evaluate(control => control.isConnected)).toBe(false);
      await oldButton.dispose();
    }
    const [response] = await Promise.all([
      page.waitForResponse(checkResponse('/recover-books', 'POST')),
      button && width === desktop.width ? confirm.evaluate(control => { control.click(); control.click(); }) : activate(confirm),
    ]);
    assert.ok(response.ok());
    await expect(dialog).toBeHidden();
    await expect(status).toBeVisible();
    if (refreshWhileOpen) await expect(page.locator('#detailHeading')).toBeFocused();
    for (const book of books) {
      await expect(row(page, book.id)).toBeVisible();
      await expect(recoverRow(book)).toHaveCount(0);
    }
    const submitted = posts().slice(before);
    assert.deepEqual(submitted.map(call => call.endpoint), ['/recover-books']);
    assert.deepEqual([...submitted[0].body.ids].sort(), books.map(book => book.id).sort());
  };

  await expect(filter(page, 'all')).toHaveAttribute('aria-pressed', 'true');
  await expect(trigger).toBeVisible();
  await expect(trigger).toHaveText('一次性修复 · 列表内 3 本');
  await expect(page.locator('[data-recover-row]')).toHaveCount(targets.length);
  for (const book of [pdf, failed]) await expect(recoverRow(book)).toHaveCount(0);
  for (const book of targets) {
    const button = recoverRow(book);
    const label = book.recovery_action === 'repair' ? '处理异常页' : '重新转换这本书';
    await expect(button).toHaveText('');
    await expect(button.locator('svg[aria-hidden="true"]')).toBeVisible();
    await expect(button).toHaveAccessibleName(label + ' ' + book.name);
    await expect(button).toBeEnabled();
    await assertRowActionsFit(row(page, book.id), book.package_path ? 3 : 2);
  }
  const repairButton = recoverRow(repairs[0]);
  const repairTooltip = row(page, repairs[0].id).locator('.recovery-tooltip .icon-tooltip-label');
  await expect(repairTooltip).toBeHidden();
  await activate(row(page, repairs[0].id).locator('.elapsed-cell'));
  await expect(page.locator('#detailHeading')).toBeFocused();
  if (width === desktop.width) {
    await repairButton.hover();
    await expect(repairTooltip).toBeVisible();
    await page.mouse.move(0, 0);
    await expect(repairTooltip).toBeHidden();
    await repairButton.focus();
    await expect(repairTooltip).toBeVisible();
    await expect(repairTooltip).toHaveText('处理异常页');
    await page.keyboard.press('Enter');
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole('button', {name: '取消'})).toBeFocused();
    await expect(dialog.locator('#recoverBooksList li')).toHaveCount(1);
    await expect(dialog.locator('#recoverBooksList li')).toContainText(repairs[0].name);
    const oldButton = await repairButton.elementHandle();
    running.processed_pages = 1;
    await expect.poll(() => oldButton.evaluate(button => button.isConnected)).toBe(false);
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(repairButton).toBeFocused();
    await oldButton.dispose();
  } else {
    await openPlan([repairs[0]], repairButton);
    await dialog.getByRole('button', {name: '取消'}).tap();
    await expect(dialog).toBeHidden();
  }
  assert.deepEqual(posts(), []);
  if (scope === 'all') {
    const search = page.locator('#globalSearch');
    await row(page, 'passed').getByRole('checkbox').check();
    await expectNoEligibleSelection();
    await row(page, 'passed').getByRole('checkbox').uncheck();
    await row(page, failed.id).getByRole('checkbox').check();
    await search.fill('选集');
    await expectNoEligibleSelection();
    await search.clear();
    await row(page, failed.id).getByRole('checkbox').uncheck();
    await search.fill('选集');
    await expect(trigger).toHaveText('一次性修复 · 列表内 3 本');
    await openPlan(targets);
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await search.clear();
  }

  await filter(page, 'review').click();
  await expect(trigger).toBeVisible();
  await selectFile(page, repairs[0]);
  await expect(page.locator('#markdownPreview')).toContainText('点修复图标核查异常页');
  await expect(page.locator('#pageRepairBlockReason')).toBeHidden();
  const expected = scope === 'checked' ? [repairs[0], epub] : targets;
  if (scope === 'checked') {
    for (const book of [...expected, pdf]) await row(page, book.id).getByRole('checkbox').check();
  } else {
    await expect(row(page, failed.id)).toBeVisible();
    await page.locator('#selectAll').check();
    await expect(row(page, 'cleanup').getByRole('checkbox')).toBeChecked();
    await expect(row(page, failed.id).getByRole('checkbox')).toBeChecked();
  }
  await expect(trigger).toHaveText('一次性修复 · 已勾选 ' + (scope === 'checked' ? 3 : 6) +
    ' 本 · 可处理 ' + expected.length + ' 本');
  assert.deepEqual(posts(), []);
  await submitPlan(expected);
  if (scope === 'checked') {
    await expect(status).toContainText(/排队\s*2\s*本/);
    const checkedPdf = row(page, pdf.id).getByRole('checkbox');
    await expect(checkedPdf).toBeChecked();
    await expectNoEligibleSelection();
    await activate(page.locator('#cancelRecovery'));
    await expect(status).toContainText(/排队\s*1\s*本/);
    await expectNoEligibleSelection();
    assert.deepEqual(posts()[1].body, {ids: [repairs[0].id], request_id: posts()[0].body.request_id});

    const checkedRepair = row(page, repairs[0].id).getByRole('checkbox');
    await checkedRepair.check();
    await expect(trigger).toHaveText('一次性修复 · 已勾选 2 本 · 可处理 1 本');
    await submitPlan([repairs[1]], recoverRow(repairs[1]));
    await expect(status).toContainText(/排队\s*2\s*本/);
    await expect(checkedPdf).toBeChecked();
    await expect(checkedRepair).toBeChecked();
    await expect(trigger).toHaveText('一次性修复 · 已勾选 2 本 · 可处理 1 本');
    await submitPlan([repairs[0]]);
    await expect(status).toContainText(/排队\s*3\s*本/);
    await expect(trigger).toBeHidden();
    await row(page, 'pending').getByRole('checkbox').check();
    await page.locator('#autoRecover').check();
    await clickMutation(page, fixture, '#startButton', '/start', {ids: ['pending'], auto_recover: true, book_jobs: null});
    return;
  }

  await expect(status).toContainText(/排队\s*3\s*本/);
  await expect(trigger).toBeHidden();
  await page.reload();
  await expect(status).toBeVisible();
  await expect(status).toContainText(/排队\s*3\s*本/);
  await expect(trigger).toBeHidden();
  await expect(page.locator('[data-recover-row]')).toHaveCount(0);

  await selectFile(page, epub);
  Object.assign(active, {status: 'completed', phase: 'finished', can_cancel: false});
  running.status = 'passed';
  for (const book of targets) {
    book.recovery.phase = 'done';
    book.can_delete = true;
    book.status = book === epub ? 'failed' : 'passed';
    const repair = book.page_repair;
    if (repair) {
      Object.assign(repair, {status: 'passed', can_start: false, checked_pages: repair.pages, resolved_pages: repair.pages});
    }
  }
  const successor = task({...epub, id: 'recovery-successor'}, 'running', {retry_of: epub.id, recovery: epub.recovery});
  epub.superseded_by = successor.id;
  const successorBatch = batch('recovery-retry', 'running', [successor]);
  fixture.state.batches.push(successorBatch);
  await assertCurrentAttempt(page, successor, epub);
  await expect(detailField(page, '上次结果')).toContainText('失败');
  await expect(filter(page, 'hidden')).toHaveText('已隐藏 1');
  await expect(recoverRow(successor)).toHaveCount(0);

  Object.assign(successor, {status: 'failed', recovery_action: 'retry'});
  Object.assign(successorBatch, {status: 'failed', phase: 'finished'});
  await expect(status).toContainText(/(?:通过|成功)\s*2\s*\/\s*3/, {timeout: 10_000});
  await expect(status).toContainText(/(?:失败|异常|未通过)\s*1\s*本/);
  await expect(status).not.toContainText(/排队\s*[1-9]/);
  assert.equal(posts().length, 1);
  await expect(trigger).toHaveText('一次性修复 · 列表内 1 本');
  await expect(recoverRow(successor)).toHaveAccessibleName('重新转换这本书 ' + successor.name);
  await submitPlan([successor], recoverRow(successor));
  await expect(status).toContainText(/排队\s*1\s*本/);
  await expect(trigger).toBeHidden();
  await assertCurrentAttempt(page, successor, epub);
  assert.equal(posts().length, 2);
  await filter(page, 'review').click();
  await expect(row(page, successor.id)).toHaveCount(0);
  await filter(page, 'processing').click();
  await expect(row(page, successor.id).locator('.status-pill')).toHaveText('排队中');
  await expect(page.locator('#markdownPreview')).toContainText('等待重新转换');
}

async function checkRetryWithoutPackage(page, fixture, origin) {
  const interrupted = task(fileRecord('interrupted', upload('中断书目.pdf')), 'paused', {can_retry: true});
  fixture.state.batches.push(batch('interrupted', 'paused', [interrupted], {resume_blocked_by_deletion: true}));
  await openApp(page, origin);
  await filter(page, 'review').click();
  await selectFile(page, interrupted);
  await expect(page.locator('#resumeButton')).toBeDisabled();
  await expect(page.locator('#resumeBlockReason')).toBeVisible();
  await expect(page.locator('#resumeBlockReason')).toContainText('单本文件清理');
  const target = row(page, interrupted.id);
  await expect(target.locator('[data-resume-row]')).toHaveCount(0);
  await page.getByRole('button', {name: '整本重转这本 PDF'}).tap();
  const dialog = page.getByRole('dialog', {name: '确认重转这本 PDF'});
  await expect(dialog).toContainText('从第 1 页重新解析整本 PDF');
  await expect(dialog).toContainText('上次结果');
  const result = await clickMutation(page, fixture, '#confirmRetryBook', '/retry-book', {id: interrupted.id});
  const retryBatch = result.batches.find(item => item.retry_of === interrupted.id);
  assert.equal(retryBatch.run_id, 'fixture-run-retry-batch');
  await expect(page.locator('#toastRegion')).toContainText('上次结果');
  await assertCurrentAttempt(page, retryBatch.tasks[0], interrupted);
  await expect(detailField(page, '上次结果')).toContainText('已暂停');
  await expect(previousReport(page)).toHaveCount(0);
  await expect(filter(page, 'hidden')).toBeHidden();
}

async function checkPageRepair(page, fixture, origin, width) {
  const touch = width === mobile.width;
  const file = {...fileRecord('repair-current', upload('同名异常书.pdf')), pages: 16};
  const plan = {pages: [2, 4, 8, 12], reused_pages: 12, can_start: true, status: 'ready',
    checked_pages: [], resolved_pages: [], reason: null, id: null, report: false};
  const current = task(file, 'needs-review', {report: true, can_retry: true, processed_pages: 16, page_repair: plan,
    package_path: outputRoot + '/repair-current'});
  const middle = {...current, id: 'repair-middle', processed_pages: 8, page_repair: undefined,
    superseded_by: current.id, can_retry: false};
  const prior = {...current, id: 'repair-prior', superseded_by: middle.id, can_retry: false,
    page_repair: {...plan, can_start: false}};
  const siblings = [1, 2].map(number => task(fileRecord('repair-sibling-' + number, upload('已通过 ' + number + '.pdf')),
    'passed', {report: true, markdown: true}));
  const literalCode = String.raw`a\.b\:c\-d`;
  const repairedMarkdown = [
    markdown,
    String.raw`1\. Title\: Source\-faithful\.`,
    String.raw`\- Recovered front matter\.`,
    'Code `' + literalCode + '`.',
  ].join('\n\n');
  await page.route('**/task/' + current.id + '/markdown', route => route.fulfill({body: repairedMarkdown, contentType: 'text/plain'}));
  fixture.state.batches.push(
    batch('repair-old-batch', 'needs-review', [prior], {resume_blocked_by_deletion: true}),
    batch('repair-middle-batch', 'needs-review', [middle], {retry_of: prior.id}),
    batch('repair-current-batch', 'needs-review', [current, ...siblings], {can_resume: true}),
  );
  await openApp(page, origin);
  await expect(filter(page, 'all')).toHaveText('全部 3');
  await expect(filter(page, 'review')).toHaveText('异常 1');
  await expect(filter(page, 'hidden')).toBeHidden();
  await filter(page, 'review').click();
  await selectFile(page, current);
  await assertCurrentAttempt(page, current, middle, prior);
  await expect(detailField(page, '上次结果')).toContainText('8 / 16 页');
  await expect(previousReport(page)).toHaveAttribute('href', reportHref(middle));
  const priorReport = page.locator('#outputList a[href="' + reportHref(prior) + '"]');
  await expect(priorReport).toBeVisible();
  await expect(page.locator('#pageRepairReportLink')).toBeHidden();
  await expect(page.locator('#pageRepairReportLink')).not.toHaveAttribute('href');
  const top = page.locator('#pageRepairButton');
  const target = row(page, current.id);
  await expect(target.locator('[data-recover-row]')).toHaveCount(0);
  await expect(target.locator('[data-retry-row]')).toHaveCount(0);
  await assertRowActionsFit(target, 3);
  if (!touch) {
    const viewport = page.viewportSize();
    for (const narrow of [1280, 1121, 1024, 760, 320]) {
      await page.setViewportSize({...viewport, width: narrow});
      await assertRowActionsFit(target, 3);
      await assertInlineProgress(target, current.name);
    }
    await page.setViewportSize(viewport);
  }
  const rowAction = target.getByRole('button', {name: '处理异常页', exact: true});
  for (const control of [top, rowAction, page.locator('#detailPageRepairButton')]) {
    await expect(control).toHaveAccessibleName('处理异常页');
    await expect(control).toHaveText('');
    await expect(control.locator('svg')).toBeVisible();
  }
  if (!touch) {
    const tooltip = rowAction.locator('..').locator('.icon-tooltip-label');
    await rowAction.hover();
    await expect(tooltip).toBeVisible();
    await expect(tooltip).toHaveText('处理异常页');
    await page.mouse.move(0, 0);
    await expect(tooltip).toBeHidden();
    await rowAction.focus();
    await expect(tooltip).toBeVisible();
  }
  const dialog = page.getByRole('dialog', {name: '处理异常页'});
  const cancel = dialog.getByRole('button', {name: '取消'});
  const confirm = dialog.locator('#confirmPageRepair');
  const activate = (button) => touch ? button.tap() : button.press('Enter');
  const dismiss = async (selector, action) => {
    const modal = page.locator(selector);
    await modal.evaluate(element => {
      delete element.dataset.testClosed;
      element.addEventListener('close', () => { element.dataset.testClosed = 'true'; }, {once: true});
    });
    await action();
    await expect(modal).toHaveAttribute('data-test-closed', 'true');
  };
  await activate(rowAction);
  await expect(dialog).toContainText(current.name);
  await expect(dialog).toContainText('PDF 物理页 2、4、8、12');
  await expect(dialog).toContainText('复用已有读者稿 12 页');
  await expect(dialog).toContainText('对照原 PDF 核查这些页');
  await expect(dialog).toContainText('空白或仅含印刷标记的页可解除异常');
  await expect(dialog).toContainText('用原页图像和原 PDF 中可提取的文字，在核实的位置补回缺失内容');
  await expect(dialog).toContainText('对整本候选结果做独立验收');
  await expect(confirm).toHaveText('开始处理');
  await expect(cancel).toBeFocused();
  assert.equal(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth), true);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
  await dismiss('#pageRepairDialog', () => touch ? cancel.tap() : page.keyboard.press('Escape'));
  await expect(dialog).toBeHidden();
  await expect(rowAction).toBeFocused();
  await expect(detailField(page, '任务 ID')).toHaveText('fixture-run-repair-current-batch');
  await expect(page.locator('#resumeButton')).toBeEnabled();

  const restartAction = page.getByRole('button', {name: '整本重转这本 PDF'});
  if (touch) await restartAction.tap();
  else await restartAction.click();
  const restart = page.getByRole('dialog', {name: '确认重转这本 PDF'});
  await expect(restart).toContainText('从第 1 页重新解析整本 PDF（16 页）');
  await dismiss('#retryBookDialog', () => restart.getByRole('button', {name: '取消'}).click());
  assert.ok(!fixture.calls.some(call => call.method === 'POST'));

  await activate(top);
  if (!touch) {
    plan.reused_pages = 11;
    await expect(confirm).toBeDisabled();
    await expect(dialog.getByRole('status')).toContainText('处理范围或任务状态已更新');
    await dismiss('#pageRepairDialog', () => page.keyboard.press('Escape'));
    await expect(top).toBeFocused();
    await activate(top);
    await expect(dialog).toContainText('复用已有读者稿 11 页');
    fixture.state.batches.push(batch('conversion-active', 'running', []));
    const [rejected] = await Promise.all([page.waitForResponse(checkResponse('/page-repair', 'POST')), activate(confirm)]);
    assert.equal(rejected.status(), 409);
    await expect(page.locator('#toastRegion')).toContainText('存在活动转换');
    fixture.state.batches.pop();
    await expect(top).toBeEnabled();
    await activate(top);
  }
  const [started] = await Promise.all([
    page.waitForResponse(checkResponse('/page-repair', 'POST')),
    touch ? confirm.tap() : confirm.evaluate(button => { button.click(); button.click(); }),
  ]);
  assert.ok(started.ok());
  assert.deepEqual(fixture.calls.filter(call => call.method === 'POST').map(call => call.body),
    Array.from({length: touch ? 1 : 2}, () => ({id: current.id})));
  const progress = page.locator('#pageRepairProgress');
  const runningHint = page.locator('#pageRepairRunningHint');
  const resolved = page.locator('#pageRepairResolved');
  const restored = page.locator('#pageRepairRestored');
  const blanks = page.locator('#pageRepairBlanks');
  await expect(progress).toHaveText('正在对照原 PDF 核查异常页 · 目标 4 页 · 尚未核查目标页');
  await expect(runningHint).toBeVisible();
  await expect(runningHint).toContainText('按原页补回缺失内容，随后对整本候选结果做独立验收');
  await expect(page.locator('#resumeButton')).toBeDisabled();
  await expect(page.getByRole('button', {name: '整本重转这本 PDF'})).toBeDisabled();
  await expect(page.locator('#stopPageRepairButton')).toBeEnabled();
  await expect(target).toHaveAttribute('aria-description', '待复核 · 正在对照原 PDF 核查异常页');
  plan.checked_pages = [2];
  await expect(progress).toContainText('目标 4 页 · 已核查 1 页');
  await expect(resolved).toBeHidden();

  await openApp(page, origin);
  await filter(page, 'review').click();
  await expect(progress).toContainText('目标 4 页 · 已核查 1 页');
  await expect(page.locator('#pageRepairId')).toContainText(plan.id);
  await clickMutation(page, fixture, '#stopPageRepairButton', '/cancel-page-repair', {id: current.id});
  await expect(progress).toHaveText('异常页处理已中断 · 目标 4 页 · 已核查 1 页');
  await expect(page.locator('#pageRepairReason')).toContainText('已安全停止');
  await expect(top).toHaveAccessibleName('继续处理异常页');
  await expect(top.locator('svg')).toBeVisible();
  await activate(top);
  await expect(confirm).toHaveText('继续处理');
  await clickMutation(page, fixture, '#confirmPageRepair', '/page-repair', {id: current.id});
  await expect(progress).toHaveText('正在对照原 PDF 核查异常页 · 目标 4 页 · 已核查 1 页');
  Object.assign(plan, {status: 'validating', checked_pages: [...plan.pages], resolved_pages: [4]});
  await expect(progress).toHaveText('正在独立验收整本 · 目标 4 页 · 已核查 4 页');
  await expect(runningHint).toBeHidden();
  await expect(resolved).toHaveText('已处理的物理页 4');
  await expect(restored).toBeHidden();
  await expect(blanks).toBeHidden();
  await target.getByRole('button', {name: '查看核查状态'}).focus();
  const status = touch ? 'needs-review' : 'passed';
  Object.assign(plan, {
    status, report: true, reason: touch ? '第 8 页仍需核查内容。' : null,
    resolved_pages: touch ? [2, 4, 12] : [...plan.pages],
  });
  delete fixture.state.page_repair_active;
  if (!touch) {
    Object.assign(plan, {restored_pages: [2, 8], blank_pages: [4, 12]});
    Object.assign(current, {status: 'passed', markdown: true});
  }
  const candidate = page.getByRole('link', {name: touch ? '打开候选结果独立验收报告' : '打开修复后独立验收报告'});
  const original = page.getByRole('link', {name: '打开原独立验收报告'});
  await expect(candidate).toHaveAttribute('href', api + '/task/' + current.id + '/page-repair-report');
  await expect(original).toHaveAttribute('href', api + '/task/' + current.id + '/report');
  for (const [link, expected] of [[candidate, status], [original, 'needs-review']]) {
    const result = await page.request.get(origin + await link.getAttribute('href'));
    assert.equal((await result.json()).status, expected);
  }
  await expect(target).toHaveClass(/is-active/);
  await expect(detailField(page, '任务 ID')).toHaveText('fixture-run-repair-current-batch');
  await expect(page.locator('#pageRepairId')).toHaveText('异常页处理记录 fixture-page-repair');
  await expect(page.locator('#resumeButton')).toBeEnabled();
  await expect(page.locator('#queueStatus')).toHaveText(touch ? '所选批次 待复核 · 通过 2 / 3 本' : '所选批次 通过 · 通过 3 / 3 本');
  if (touch) {
    await expect(progress).toContainText('候选结果仍需复核');
    await expect(top).toBeDisabled();
    await expect(page.locator('#pageRepairBlockReason')).toHaveText(plan.reason);
    await expect(resolved).toHaveText('已处理的物理页 2、4、12');
    await expect(restored).toBeHidden();
    await expect(blanks).toBeHidden();
    plan.blank_pages = [4, 12];
    await expect(resolved).toHaveText('已处理的物理页 2');
    await expect(restored).toBeHidden();
    plan.restored_pages = [2];
  } else {
    await expect(filter(page, 'completed')).toHaveAttribute('aria-pressed', 'true');
    await expect(target).toBeFocused();
    await expect(progress).toContainText('整本独立验收通过');
    const reader = page.locator('#markdownPreview');
    await expect(reader).toContainText('Fixture Markdown');
    await expect(reader.getByText('1. Title: Source-faithful.', {exact: true})).toHaveJSProperty('tagName', 'P');
    await expect(reader.getByText('- Recovered front matter.', {exact: true})).toHaveJSProperty('tagName', 'P');
    await expect(reader.locator('code')).toHaveText(literalCode);
    await page.locator('[data-view="source"]').click();
    await expect(page.locator('#markdownSource')).toBeVisible();
    assert.equal(await page.locator('#markdownSource').textContent(), repairedMarkdown);
  }
  await expect(restored).toBeVisible();
  await expect(restored).toHaveText(touch ? '已补回内容的物理页 2' : '已补回内容的物理页 2、8');
  await expect(blanks).toBeVisible();
  await expect(blanks).toHaveText('已确认空白或仅含印刷标记的物理页 4、12');
  await expect(resolved).toBeHidden();
  assert.equal(prior.status, 'needs-review');
  await expect(previousReport(page)).toHaveAttribute('href', reportHref(middle));
  await expect(priorReport).toBeVisible();

  // The next snapshot links the surviving attempts directly after the middle one is deleted.
  fixture.state.batches = fixture.state.batches.filter(item => item.id !== 'repair-middle-batch');
  prior.superseded_by = current.id;
  await expect(previousReport(page)).toHaveAttribute('href', reportHref(prior), {timeout: 10_000});
  await expect(page.locator('#outputList a[href="' + reportHref(middle) + '"]')).toHaveCount(0);
  await expect(detailField(page, '上次结果')).toContainText('16 / 16 页');
  await expect(filter(page, touch ? 'review' : 'completed')).toHaveAttribute('aria-pressed', 'true');
  await assertCurrentAttempt(page, current, middle, prior);
  if (!touch) await expect(zipButton(page)).toBeEnabled();
  const mutations = fixture.calls.filter(call => call.method === 'POST');
  assert.deepEqual(mutations.map(call => call.endpoint),
    [...(touch ? [] : ['/page-repair']), '/page-repair', '/cancel-page-repair', '/page-repair']);
  assert.ok(mutations.every(call => call.body.id === current.id));
}

async function checkReaderRevision(page, fixture, origin, width) {
  const file = {...fileRecord('reader', upload('读者修订.pdf')), pages: 380};
  const revision = {status: 'available', sha256: 'a'.repeat(64), summary: '封面、表格和索引'};
  const current = task(file, 'passed', {processed_pages: file.pages, markdown: true, report: true, reader_revision: revision});
  const prior = task({...file, id: 'reader-old'}, 'needs-review', {
    processed_pages: file.pages, report: true, superseded_by: current.id,
  });
  const archived = task(fileRecord('archived', upload('手动隐藏的书.pdf')), 'passed', {
    markdown: true, report: true, history_cleared: true, package_path: outputRoot + '/archived',
  });
  fixture.state.export_directory = '/controlled-fixture/export';
  fixture.state.formatting_available = true;
  fixture.state.batches.push(batch('old', 'needs-review', [prior]), batch('latest', 'passed', [current], {retry_of: prior.id}),
    batch('archived', 'completed', [archived], {history_clearable: true}));
  const baseline = api + '/task/' + current.id;
  const revised = baseline + '/revision/' + revision.sha256;
  const contents = [
    '# 修订封面', '', '![封面](images/cover.svg)', '',
    '| 表 1.2 | 值 |', '| --- | --- |', '| 示例 | 修订值 |', '',
    '- 索引', '  - 子项', '    - 三级条目',
  ].join('\n');
  await page.route(origin + revised + '/markdown', route => route.fulfill({body: contents, contentType: 'text/plain'}));
  await page.route(origin + revised + '/asset/images/cover.svg', route => route.fulfill({
    body: '<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>', contentType: 'image/svg+xml',
  }));
  await openApp(page, origin);
  const filters = page.locator('#filterGroup');
  assert.ok(await filters.evaluate(el => el.scrollWidth <= el.clientWidth), 'all filters fit without horizontal scrolling');
  const preview = page.locator('#markdownPreview');
  const outputs = page.locator('#outputList');
  const oldReport = reportHref(prior);
  await expect(filter(page, 'all')).toHaveText('全部 1');
  await expect(filter(page, 'hidden')).toHaveText('已隐藏 1');
  await expect(rows(page)).toHaveCount(1);
  await assertCurrentAttempt(page, current, prior);
  await expect(detailField(page, '上次结果')).toContainText('待复核');
  await expect(detailField(page, '上次结果')).toContainText('380 / 380 页');
  await expect(preview).toContainText('Fixture Markdown');
  await expect(page.locator('#formatButton')).toBeEnabled();
  await expect(previousReport(page)).toHaveAttribute('href', oldReport);
  const response = await page.request.get(origin + oldReport);
  assert.deepEqual(await response.json(), reviewReport);

  const showRevision = page.locator('#showRevision');
  const showBaseline = page.locator('#showBaseline');
  if (width === desktop.width) await page.setViewportSize(compactDesktop);
  const badge = row(page, current.id).locator('.status-pill');
  assert.ok(await badge.evaluate(el => el.scrollWidth <= el.clientWidth), 'accepted status fits beside 380 / 380');
  if (width === desktop.width) await page.setViewportSize(desktop);
  await expect(showRevision).toHaveText('修订稿');
  await expect(showBaseline).toHaveText('通过版');
  for (const [selector, label, suffix] of [
    ['#downloadRevision', '下载修订稿 ZIP', '/zip'], ['#revisionReport', '核验说明', '/report'],
  ]) {
    const link = page.locator(selector);
    await expect(link).toBeVisible();
    await expect(link).toHaveText(label);
    await expect(link).toHaveAttribute('href', revised + suffix);
  }
  await showRevision.click();
  const cover = preview.locator('img');
  await expect(cover).toHaveAttribute('src', revised + '/asset/images/cover.svg');
  await cover.scrollIntoViewIfNeeded();
  await expect(cover).toHaveJSProperty('naturalWidth', 1);
  await expect(preview.getByRole('cell', {name: '修订值'})).toBeVisible();
  await expect(preview.locator('ul li ul li ul li')).toHaveText('三级条目');
  await assertLayout(page, width);

  await page.reload();
  await expect(preview.getByRole('heading', {name: '修订封面'})).toBeVisible();
  await showBaseline.click();
  await expect(preview).toContainText('Fixture Markdown');
  await expect(cover).toHaveCount(0);
  await showRevision.click();
  await expect(preview).toContainText('修订封面');

  current.reader_revision = {status: 'unavailable'};
  await page.reload();
  await expect(page.locator('#revisionNotice')).toBeVisible();
  await expect(page.locator('#revisionNotice')).toContainText('修订稿暂不可用');
  for (const selector of ['#showRevision', '#showBaseline', '#downloadRevision', '#revisionReport']) {
    await expect(page.locator(selector)).toBeHidden();
  }
  await expect(preview).toContainText('Fixture Markdown');
  await expect(outputs.getByRole('link', {name: '打开读者 Markdown'})).toHaveAttribute('href', baseline + '/markdown');
  await expect(outputs.getByRole('link', {name: '打开独立验收报告'})).toHaveAttribute('href', baseline + '/report');
  const [download] = await Promise.all([page.waitForEvent('download'), zipButton(page).click()]);
  assert.equal(download.url(), origin + baseline + '/zip');
  assert.equal(await download.failure(), null);
  delete current.reader_revision;
  await page.reload();
  await expect(page.locator('#revisionNotice')).toContainText('修订稿暂不可用');
  await expect(preview).toContainText('Fixture Markdown');
  current.sha256 = 'b'.repeat(64);
  await page.reload();
  await assertCurrentAttempt(page, current, prior);
  await expect(detailField(page, '上次结果')).toHaveCount(0);
  await expect(outputs.locator('a[href="' + oldReport + '"]')).toHaveCount(0);
  await expect(outputs.getByRole('link', {name: '打开独立验收报告'})).toHaveAttribute('href', baseline + '/report');
  await expect(zipButton(page)).toBeEnabled();

  await expect(filter(page, 'hidden')).toHaveText('已隐藏 1');
  await filter(page, 'hidden').click();
  await expect(rows(page)).toHaveCount(1);
  await expect(row(page, prior.id)).toHaveCount(0);
  const archivedRow = row(page, archived.id);
  await assertRowActionsFit(archivedRow, 4);
  const [archiveDownload] = await Promise.all([page.waitForEvent('download'),
    archivedRow.getByRole('button', {name: '下载通过版 ZIP'}).click()]);
  assert.equal(archiveDownload.url(), origin + api + '/task/' + archived.id + '/zip');
  const restore = archivedRow.getByRole('button', {name: '恢复显示'});
  if (width === mobile.width) await restore.tap();
  else await restore.press('Enter');
  await expect(filter(page, 'completed')).toHaveAttribute('aria-pressed', 'true');
  await expect(archivedRow).toHaveClass(/is-active/);
  await expect(archivedRow).toBeFocused();
  await expect(page.locator('#formatButton')).toBeEnabled();
  assert.deepEqual(fixture.calls.filter(call => call.endpoint === '/restore-hidden'), [
    {method: 'POST', endpoint: '/restore-hidden', body: {ids: [archived.id]}},
  ]);
  await page.reload();
  await expect(archivedRow).toBeVisible();
  await expect(filter(page, 'hidden')).toBeHidden();
  await expect(filter(page, 'all')).toHaveText('全部 2');
  await expect(row(page, prior.id)).toHaveCount(0);
}

async function checkUnavailable(page, fixture, origin) {
  const file = fileRecord('working', upload('working.pdf'));
  const working = task(file, 'running', {processed_pages: 1, processing_window: {first: 2, last: 3},
    dispatched_at: '2026-12-06T16:01:00Z', checkpoint_at: '2026-12-06T16:02:00Z', elapsed_seconds: 70});
  const active = batch('working', 'running', [working], {can_cancel: true});
  fixture.state.batches.push(active);
  const taskRow = row(page, file.id);
  const connection = page.locator('#connectionStatus');
  fixture.setUnavailable(true);
  const [unavailable] = await Promise.all([page.waitForResponse(checkResponse('/state')), page.goto(origin + app)]);
  assert.equal(unavailable.status(), 503);
  await expect(connection).toContainText('本机服务未连接');
  await expect(page.getByRole('spinbutton', {name: '并发'})).toBeDisabled();
  await expect(page.locator('#bookConcurrencyHint')).toContainText('连接恢复后可设置册数');
  await expect(page.locator('#connectionNotice')).toContainText('python3 preview/server.py');
  await expect(rows(page)).toHaveCount(0);
  await expect(zipButton(page)).toBeDisabled();
  fixture.setUnavailable(false);
  await assertActiveProgress(taskRow, file.name, '转换中', 1, 4);
  await expect(connection).toContainText('本机服务已连接');
  await expect(detailField(page, '当前阶段')).toHaveText('正在解析第 2–3 页');
  await expect(page.locator('#cancelButton')).toBeEnabled();

  fixture.setUnavailable(true);
  await expect(connection).toContainText('本机服务未连接', {timeout: 10_000});
  await expect(page.locator('#connectionNotice')).toContainText('当前显示上一次成功读取的状态。页面会自动重连。');
  await assertActiveProgress(taskRow, file.name, '转换中', 1, 4);
  await expect(page.locator('#cancelButton')).toBeDisabled();
  await expect(detailField(page, '当前阶段')).toHaveCount(0);
  await expect(detailField(page, '上次阶段')).toHaveText('正在解析第 2–3 页');
  await expect(detailField(page, '页数检查点')).toHaveText('12-07 00:02');
  await expect(taskRow.locator('.elapsed-cell')).toHaveText('01:10');

  Object.assign(working, {processed_pages: 3, processing_window: {first: 4, last: 4},
    checkpoint_at: '2026-12-06T16:02:30Z', elapsed_seconds: 95});
  fixture.setUnavailable(false);
  await assertActiveProgress(taskRow, file.name, '转换中', 3, 4);
  await expect(connection).toContainText('本机服务已连接');
  await expect(page.locator('#connectionNotice')).toBeHidden();
  await expect(page.locator('#cancelButton')).toBeEnabled();
  await expect(detailField(page, '当前阶段')).toHaveText('正在解析第 4–4 页');
  await expect(detailField(page, '上次阶段')).toHaveCount(0);
  await expect(detailField(page, '页数检查点')).toHaveText('12-07 00:02');
  await expect(detailField(page, '任务 ID')).toHaveText(active.run_id);
  await assertReaderUnavailable(page, taskRow);
  await page.reload();
  await assertActiveProgress(taskRow, file.name, '转换中', 3, 4);
  await expect(detailField(page, '任务 ID')).toHaveText(active.run_id);
}

async function checkClearHistory(page, fixture, origin, width) {
  const makeTask = (id, status, fields) => task(fileRecord(id, upload(id + '.pdf')), status, fields);
  const accepted = makeTask('accepted', 'passed', {can_delete: true, markdown: true, report: true});
  const acceptedTwo = makeTask('accepted-two', 'passed', {can_delete: true, markdown: true, report: true});
  const review = makeTask('review', 'needs-review', {can_delete: true});
  const current = makeTask('current', 'passed', {can_delete: false});
  const running = makeTask('running', 'running', {can_delete: false});
  fixture.state.batches.push(
    batch('finished', 'needs-review', [accepted, acceptedTwo, review], {history_clearable: true}),
    batch('active', 'running', [current, running]),
  );
  fixture.state.pending.push(fileRecord('pending', upload('pending.pdf')));
  await openApp(page, origin);
  const trigger = page.getByRole('button', {name: '删除转换文件'});
  const dialog = page.getByRole('dialog', {name: '删除转换文件'});
  await assertLayout(page, width);
  await expect(trigger).toBeEnabled();
  await expect(page.locator('#removePendingButton')).toBeDisabled();
  await selectFile(page, accepted);
  await expect(zipButton(page)).toBeEnabled();

  // Check one book -> toolbar delete targets ONLY the checked book, with no extra radio options.
  await row(page, accepted.id).getByRole('checkbox').check();
  await trigger.focus();
  await page.keyboard.press('Enter');
  await expect(dialog).toBeVisible();
  await expect(dialog.locator('input[type="radio"]')).toHaveCount(0);
  await expect(dialog).toContainText('将永久删除已勾选的 1 本转换文件（约 2.0 MB）。');
  await expect(dialog.getByRole('button', {name: '取消'})).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
  assert.ok(!fixture.calls.some(call => call.endpoint === '/delete-books'));

  await trigger.click();
  const checkedResult = await clickMutation(page, fixture, '#confirmCleanup', '/delete-books', {ids: [accepted.id]});
  assert.equal(checkedResult.deleted_count, 1);
  await expect(dialog).toBeHidden();
  await expect(page.locator('#toastRegion')).toContainText('已永久删除 1 本转换文件，释放 2.0 MB 空间。');
  await expect(row(page, accepted.id)).toHaveCount(0);
  await expect(row(page, acceptedTwo.id)).toBeVisible();

  // With nothing checked -> toolbar delete targets all remaining deletable passed books (not active batch's passed task).
  await trigger.click();
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText('将永久删除所有已停写批次中验收通过的 1 本转换文件（约 2.0 MB）。');
  const completedResult = await clickMutation(page, fixture, '#confirmCleanup', '/delete-books', {ids: [acceptedTwo.id]});
  assert.equal(completedResult.deleted_count, 1);
  await expect(dialog).toBeHidden();
  await expect(zipButton(page)).toBeDisabled();
  await expect(filter(page, 'completed')).toHaveText('通过 1');
  await expect(page.locator('#navTaskCount')).toHaveText('4');
  await expect(trigger).toBeDisabled();
  await page.reload();
  await expect(rows(page)).toHaveCount(4);
  await expect(row(page, accepted.id)).toHaveCount(0);
  await expect(row(page, acceptedTwo.id)).toHaveCount(0);
  for (const id of [review.id, current.id, running.id, 'pending']) {
    await expect(row(page, id)).toBeVisible();
  }
}

async function checkBookCleanup(page, fixture, origin, width) {
  const book = task(fileRecord('book', upload('要删除的书.pdf')), 'passed', {
    history_cleared: true, markdown: true, report: true,
  });
  const sibling = task(fileRecord('sibling', upload('同批次保留.pdf')), 'passed', {
    can_delete: true, markdown: true, report: true,
  });
  const active = task(fileRecord('active', upload('正在写入.pdf')), 'passed', {can_delete: false});
  const pending = fileRecord('pending', upload('待移除副本.pdf'));
  const otherPending = fileRecord('other-pending', upload('保留的待提交文件.pdf'));
  const finished = batch('finished', 'completed', [book, sibling], {can_resume: true, history_clearable: true});
  fixture.state.batches.push(finished, batch('working', 'running', [active]));
  fixture.state.pending.push(pending, otherPending);
  fixture.deleteOutcomes.push('blocked', 'pending');
  await openApp(page, origin);
  const dialog = page.locator('#deleteBookDialog');
  const cancel = dialog.getByRole('button', {name: '取消'});
  const confirm = page.locator('#confirmDeleteBook');
  await selectFile(page, active);
  const activeDelete = row(page, active.id).locator('[data-delete-book]');
  await expect(activeDelete).toBeVisible();
  await expect(activeDelete).toHaveAttribute('data-delete-ready', 'false');
  await expect(activeDelete).toBeEnabled();
  await activeDelete.click();
  await expect(dialog).toHaveAccessibleName('暂不可删除');
  await expect(dialog).toContainText(active.name);
  await expect(dialog).toContainText('批次停写后可删除');
  await expect(confirm).toBeHidden();
  await dialog.getByRole('button', {name: '关闭'}).click();
  await expect(activeDelete).toBeFocused();
  assert.ok(!fixture.calls.some(call => call.endpoint === '/delete-book'));

  await row(page, pending.id).locator('[data-delete-book]').click();
  await expect(dialog).toHaveAccessibleName('移除待提交文件');
  await expect(dialog).toContainText('本机原 PDF 会保留');
  await expect(confirm).toHaveText('移除副本');
  await clickMutation(page, fixture, '#confirmDeleteBook', '/remove', {ids: [pending.id]});
  await expect(row(page, pending.id)).toHaveCount(0);
  await expect(row(page, otherPending.id)).toBeVisible();
  await filter(page, 'hidden').click();
  const rowDelete = row(page, book.id).locator('[data-delete-book]');
  await rowDelete.click();
  await expect(dialog).toHaveAccessibleName('暂不可删除');
  await expect(dialog).toContainText(book.name);
  await expect(dialog).toContainText('请用当前版本重启预览服务，再刷新页面');
  await expect(confirm).toBeHidden();
  book.can_delete = true;
  await expect(rowDelete).toHaveAttribute('data-delete-ready', 'true');
  await expect(confirm).toBeHidden();
  await dialog.getByRole('button', {name: '关闭'}).click();
  await expect(rowDelete).toBeFocused();
  assert.ok(!fixture.calls.some(call => call.endpoint === '/delete-book'));
  await expect(rowDelete).toBeEnabled();
  await expect(rowDelete).toHaveAccessibleName('删除 ' + book.name + ' 的转换文件');
  await expect(rowDelete).toHaveText('');
  if (width === mobile.width) await rowDelete.tap();
  else {
    await rowDelete.focus();
    await page.keyboard.press('Enter');
  }
  await expect(dialog).toBeVisible();
  await expect(cancel).toBeFocused();
  await expect(dialog).toContainText(book.name);
  await expect(dialog).toContainText('本机原 PDF、已下载的 ZIP、同批次其他书的文件');
  await expect(dialog).toContainText('原批次将无法续跑');
  const bounds = await dialog.boundingBox();
  assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= width);
  if (width === mobile.width) await cancel.tap();
  else await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(rowDelete).toBeFocused();
  assert.ok(!fixture.calls.some(call => call.endpoint === '/delete-book'));

  await rowDelete.click();
  finished.status = 'running';
  book.can_delete = false;
  await expect(confirm).toBeHidden();
  await expect(rowDelete).toHaveAttribute('data-delete-ready', 'false');
  assert.ok(!fixture.calls.some(call => call.endpoint === '/delete-book'));
  finished.status = 'completed';
  book.can_delete = true;
  await expect(confirm).toBeEnabled();
  const [blocked] = await Promise.all([page.waitForResponse(checkResponse('/delete-book', 'POST')), confirm.click()]);
  assert.equal(blocked.status(), 409);
  await expect(dialog.getByRole('alert')).toContainText('仍有写入者');
  await expect(confirm).toBeEnabled();
  const partial = await clickMutation(page, fixture, '#confirmDeleteBook', '/delete-book', {id: book.id});
  assert.equal(partial.cleanup_pending, true);
  await expect(dialog).toBeHidden();
  await expect(row(page, book.id)).toContainText('待清理');
  await expect(rowDelete).toHaveAccessibleName('重试删除 ' + book.name + ' 的转换文件');
  await expect(zipButton(page)).toBeDisabled();
  await page.reload();
  await selectFile(page, book);
  await rowDelete.click();
  const result = await clickMutation(page, fixture, '#confirmDeleteBook', '/delete-book', {id: book.id});
  assert.equal(result.cleanup_pending, false);
  await expect(dialog).toBeHidden();
  await expect(filter(page, 'all')).toBeFocused();
  await expect(row(page, book.id)).toHaveCount(0);
  await expect(page.locator('#toastRegion')).toContainText('已删除这本书的转换文件');
  fixture.state.batches[1].status = 'completed';
  await page.reload();
  await expect(row(page, book.id)).toHaveCount(0);
  await selectFile(page, sibling);
  await expect(zipButton(page)).toBeEnabled();
  await expect(page.locator('#resumeButton')).toBeDisabled();
  await expect(page.locator('#resumeButton')).toHaveAttribute('title', /无法续跑/);
  await expect(page.locator('#queueStatus')).toContainText('原批次无法续跑');
  const siblingDelete = row(page, sibling.id).locator('[data-delete-book]');
  fixture.setUnavailable(true);
  await expect(siblingDelete).toHaveAttribute('data-delete-ready', 'false');
  await siblingDelete.click();
  await expect(dialog).toContainText('本机服务未连接');
  await expect(confirm).toBeHidden();
  fixture.setUnavailable(false);
  await expect(siblingDelete).toHaveAttribute('data-delete-ready', 'true');
  await expect(confirm).toBeHidden();
  await dialog.getByRole('button', {name: '关闭'}).click();
  await expect(siblingDelete).toBeEnabled();
  await assertLayout(page, width);
}

async function checkProgressAndFolders(page, fixture, origin, width) {
  const running = {...fileRecord('running', upload('扫描版-包含一段用于检查窄屏显示的较长名称.pdf')), pages: 104};
  const queued = {...fileRecord('queued', upload('队列样本.pdf')), pages: 7};
  const accepted = {...fileRecord('accepted', upload('已完成.pdf')), pages: 104};
  const packagePath = file => outputRoot + '/conversions/mineru/' + file.id;
  const active = batch('active', 'running', [task(running, 'running'), task(queued, 'queued')]);
  const finished = batch('finished', 'completed', [task(accepted, 'passed', {
    package_path: packagePath(accepted), markdown: true, report: true, processed_pages: accepted.pages,
  })]);
  fixture.state.batches.push(active, finished);
  await openApp(page, origin);
  const liveRow = row(page, running.id);
  const acceptedRow = row(page, accepted.id);
  const queuedRow = row(page, queued.id);
  const details = page.locator('#detailContent');
  const detailStatus = details.locator('.status-pill');
  const currentWindow = detailField(page, '当前阶段');
  const folderFor = file => row(page, file.id).getByRole('button', {name: '打开 ' + file.name + ' 的结果目录'});
  const folder = folderFor(accepted);
  const rowFolders = page.locator('#taskRows').getByRole('button', {name: /打开.*结果目录/});
  await expect(rowFolders).toHaveCount(1);
  for (const file of [running, queued, accepted]) {
    await expect(page.getByRole('group', {name: file.name, exact: true})).toHaveAttribute('data-row-id', file.id);
    await assertCompactRow(row(page, file.id));
  }
  await expect(acceptedRow).toHaveAttribute('aria-description', '验收通过');
  await assertSingleCount(acceptedRow, accepted.name, '104 / 104 页');
  await expect(acceptedRow.getByRole('progressbar')).toHaveCount(0);
  const rowCheck = acceptedRow.locator('.file-cell svg');
  await assertOnFilenameLine(acceptedRow, accepted.name, rowCheck);
  const [red, green, blue] = await rowCheck.evaluate(element =>
    getComputedStyle(element).color.match(/\d+/g).slice(0, 3).map(Number));
  assert.ok(green > red && green > blue, 'the inline check icon should be green');
  await selectFile(page, accepted);
  const detailCheck = details.getByRole('img', {name: '验收通过', exact: true});
  await assertOnFilenameLine(details, accepted.name, detailCheck);
  await expect(detailField(page, '结果目录')).toHaveText(packagePath(accepted));
  await expect(detailStatus).toHaveCount(0);
  await expect(details).not.toContainText('验收通过', {useInnerText: true});
  await expect(page.locator('#checksCard, #checkList')).toHaveCount(0);
  await expect(page.getByText('独立验收通过', {exact: true})).toBeHidden();

  await selectFile(page, queued);
  await expect(queuedRow).toHaveAttribute('aria-description', '排队中');
  await expect(queuedRow.locator('.page-count')).toHaveText('— / 7 页');
  await expect(queuedRow.getByRole('progressbar')).toHaveCount(0);
  await expect(detailCheck).toHaveCount(0);
  await expect(detailStatus).toHaveText('排队中');
  await assertOnFilenameLine(details, queued.name, detailStatus);
  await expect(currentWindow).toHaveText('等待队列派发');
  Object.assign(active.tasks[1], {stage: 'waiting-resource', elapsed_seconds: 8,
    dispatched_at: '2026-12-06T16:02:00Z'});
  await expect(currentWindow).toHaveText('等待本机 MinerU 名额', {timeout: 10_000});
  await assertSingleCount(queuedRow, queued.name, '— / 7 页', '排队中');
  await expect(queuedRow.locator('.elapsed-cell')).toHaveText('00:08');
  await expect(detailField(page, '本轮派发')).toHaveText('12-07 00:02');
  await expect(detailField(page, '页数检查点')).toHaveCount(0);
  active.tasks[1] = task(queued, 'queued');

  await expect(liveRow.locator('.row-actions button')).toHaveCount(1);
  if (width === mobile.width) await liveRow.locator('.file-name').tap();
  else {
    await focusByTab(page, liveRow);
    await page.keyboard.press('Enter');
  }
  await expect(page.locator('#detailHeading')).toBeFocused();
  await assertActiveProgress(liveRow, running.name, '转换中', null, 104);
  await assertInlineProgress(liveRow, running.name);
  await expect(detailStatus).toHaveText('转换中');
  await assertOnFilenameLine(details, running.name, detailStatus);
  await assertReaderUnavailable(page, liveRow);
  await page.waitForResponse(checkResponse('/state'), {timeout: 10_000});
  await expect(page.locator('#detailHeading')).toBeFocused();

  await folder.focus();
  active.tasks[0] = task(running, 'running', {processed_pages: 0, processing_window: {first: 1, last: 64}});
  await assertActiveProgress(liveRow, running.name, '转换中', 0, 104);
  await expect(folder).toBeFocused();
  active.tasks[0] = task(running, 'running', {processed_pages: 64, processing_window: {first: 65, last: 104}});
  await assertActiveProgress(liveRow, running.name, '转换中', 64, 104);
  await expect(currentWindow).toHaveText('正在解析第 65–104 页');
  await selectFile(page, queued);
  await expect(queuedRow.locator('.page-count')).toHaveText('— / 7 页');
  await expect(detailField(page, '已解析页')).toHaveCount(0);
  await expect(currentWindow).toHaveText('等待队列派发');
  await selectFile(page, running);
  await expect(detailField(page, '已解析页')).toHaveCount(0);
  await expect(currentWindow).toHaveText('正在解析第 65–104 页');
  await assertCompactRow(liveRow);
  await assertInlineProgress(liveRow, running.name);
  await assertLayout(page, width);
  await folder.focus();
  const [opened] = await Promise.all([page.waitForResponse(checkResponse('/open', 'POST')), page.keyboard.press('Enter')]);
  assert.ok(opened.ok());
  assert.deepEqual(fixture.calls.find(call => call.endpoint === '/open').body, {id: accepted.id});
  await expect(details).toContainText(running.name);

  active.phase = 'mineru-independent-validation';
  // Simulate staged artifacts being advertised before the acceptance verdict.
  active.tasks[0] = task(running, 'awaiting-validation', {
    processed_pages: 104, package_path: packagePath(running), markdown: true, report: true,
  });
  await assertActiveProgress(liveRow, running.name, '待独立验收', 104, 104);
  await expect(page.locator('#queueStatus')).toContainText('独立验收');
  await assertCompactRow(liveRow);
  await assertInlineProgress(liveRow, running.name);
  await expect(detailStatus).toHaveText('待独立验收');
  await assertReaderUnavailable(page, liveRow);
  await expect(page.locator('#openDirectoryButton')).toBeDisabled();
  await expect(rowFolders).toHaveCount(1);
  await page.reload();
  await assertActiveProgress(liveRow, running.name, '待独立验收', 104, 104);
  await expect(page.locator('#detailContent')).toContainText(running.name);
  await assertReaderUnavailable(page, liveRow);
  await expect(rowFolders).toHaveCount(1);
  assert.ok(!fixture.calls.some(call => ['/task/running/markdown', '/task/running/zip'].includes(call.endpoint)));

  active.phase = 'mineru-conversion';
  active.tasks[0] = task(running, 'passed', {
    processed_pages: 104, package_path: packagePath(running), markdown: true, report: true,
  });
  active.tasks[1] = task(queued, 'running');
  await expect(liveRow).toHaveAttribute('aria-description', '验收通过', {timeout: 10_000});
  await assertSingleCount(liveRow, running.name, '104 / 104 页');
  await expect(pageProgress(liveRow)).toHaveCount(0);
  await assertOnFilenameLine(liveRow, running.name, liveRow.getByRole('img', {name: '验收通过'}));
  await expect(detailCheck).toBeVisible();
  await expect(detailField(page, '结果目录')).toHaveText(packagePath(running));
  await expect(page.locator('#markdownPreview').getByRole('heading', {name: 'Fixture Markdown'})).toBeVisible();
  for (const selector of ['[data-view="preview"]', '[data-view="source"]', '#openNewWindowButton']) {
    await expect(page.locator(selector)).toBeEnabled();
  }
  await expect(zipButton(page)).toBeEnabled();
  await expect(folderFor(running)).toBeEnabled();

  await selectFile(page, queued);
  await assertActiveProgress(queuedRow, queued.name, '转换中', null, 7);
  await expect(currentWindow).toHaveText('转换中，阶段信息暂缺');
  await assertReaderUnavailable(page, queuedRow);
  const [openedAfterSwitch] = await Promise.all([
    page.waitForResponse(checkResponse('/open', 'POST')), folderFor(running).click(),
  ]);
  assert.ok(openedAfterSwitch.ok());
  assert.deepEqual(fixture.calls.filter(call => call.endpoint === '/open').at(-1).body, {id: running.id});
  await expect(details).toContainText(queued.name);

  Object.assign(active.tasks[1], {processed_pages: 2, processing_window: {first: 3, last: 7}});
  await assertActiveProgress(queuedRow, queued.name, '转换中', 2, 7);
  await expect(currentWindow).toHaveText('正在解析第 3–7 页');
  await expect(liveRow.locator('.page-count')).toHaveText('104 / 104 页');

  active.tasks[1] = task(queued, 'needs-review', {processed_pages: 7, package_path: packagePath(queued), report: true});
  Object.assign(active, {status: 'needs-review', phase: 'finished'});
  const reviewFolder = folderFor(queued);
  await expect(reviewFolder).toBeEnabled({timeout: 10_000});
  await assertCompactRow(queuedRow);
  await expect(queuedRow).toHaveAttribute('aria-description', '待复核');
  await expect(queuedRow.getByRole('progressbar')).toHaveCount(0);
  await expect(detailStatus).toHaveText('待复核');
  await assertOnFilenameLine(details, queued.name, detailStatus);
  await expect(detailField(page, '结果目录')).toHaveText(packagePath(queued));
  await expect(zipButton(page)).toBeDisabled();
  await clickMutation(page, fixture, '#openDirectoryButton', '/open', {id: queued.id});
  fixture.setUnavailable(true);
  await expect(reviewFolder).toBeDisabled({timeout: 10_000});
  await expect(page.locator('#openDirectoryButton')).toBeDisabled();
}

async function checkTaskSorting(page, fixture, origin, width) {
  const pending = {...fileRecord('pending', upload('待转换.pdf')), imported_at: '2026-12-09T05:04:00Z'};
  const reused = task(fileRecord('reused', upload('书目重验.pdf')), 'passed', {
    imported_at: '2026-12-09T01:01:00Z', completed_at: '2026-12-09T16:00:05+08:00',
    revalidated_at: '2026-12-09T09:30:00Z', markdown: true, report: true,
  });
  const finished = task(fileRecord('finished', upload('书目通过.pdf')), 'passed', {
    imported_at: '2026-12-09T03:00:00Z', finished_at: '2026-12-09T08:00:55Z', markdown: true, report: true,
  });
  const failed = task(fileRecord('failed', upload('复核样本.pdf')), 'failed', {finished_at: '2026-12-09T05:03:00Z'});
  fixture.state.pending.push(pending);
  fixture.state.batches.push(batch('finished', 'completed', [reused, finished, failed]));
  fixture.state.export_directory = '/fixture/exports';

  await page.goto(origin + app);
  await expect(rows(page)).toHaveCount(4);
  await assertLayout(page, width);
  const sort = page.getByRole('combobox', {name: '排序'});
  const order = (...ids) => expect.poll(() => rows(page).evaluateAll(elements => elements.map(row => row.dataset.rowId))).toEqual(ids);
  await order('failed', 'pending', 'reused', 'finished');
  await sort.selectOption('original');
  await order('pending', 'reused', 'finished', 'failed');
  const completed = row(page, reused.id).locator('.completion-cell time');
  await expect(completed).toBeVisible();
  await expect(completed).toHaveText('12-09 16:00');
  await expect(completed).toHaveAttribute('datetime', reused.completed_at);
  await expect(row(page, finished.id).locator('.completion-cell time')).toHaveText('12-09 16:00');
  await expect(row(page, failed.id).locator('.completion-cell time')).toHaveCount(0);

  const checkbox = row(page, reused.id).getByRole('checkbox');
  await checkbox.check();
  await sort.selectOption('completed-desc');
  await order('finished', 'reused', 'pending', 'failed');
  await expect(checkbox).toBeChecked();
  await expect(page.getByRole('button', {name: '导出', exact: true})).toBeEnabled();
  await sort.selectOption('completed-asc');
  await order('reused', 'finished', 'pending', 'failed');
  await sort.selectOption('imported');
  await order('pending', 'finished', 'reused', 'failed');
  await page.reload();
  await expect(sort).toHaveValue('imported');
  await order('pending', 'finished', 'reused', 'failed');
  await page.locator('[data-filter=completed]').click();
  await order('finished', 'reused');
  await page.getByRole('searchbox', {name: '搜索文件'}).fill('重验');
  await order('reused');
}

async function checkElapsedColumn(page, fixture, origin, width) {
  const running = task(fileRecord('live-pdf', upload('扫描样本.pdf')), 'running', {
    elapsed_seconds: 80, stage: 'parsing', processed_pages: 2, processing_window: {first: 3, last: 4},
    dispatched_at: '2026-12-06T16:00:00Z', checkpoint_at: '2026-12-06T16:01:10Z',
  });
  const finished = task(fileRecord('old-pdf', upload('历史样本.pdf')), 'passed', {elapsed_seconds: 3720});
  const missing = task(fileRecord('no-time', upload('旧版样本.pdf')), 'passed', {processed_pages: 4});
  const active = batch('active', 'running', [running]);
  fixture.state.batches.push(active, batch('finished', 'completed', [finished, missing]));

  const value = file => row(page, file.id).locator('.elapsed-cell');
  const activeRow = row(page, running.id);
  const details = page.locator('#detailContent');

  // A bookmark to the former timing page should still load the workbench.
  await page.goto(origin + app + '#timing');
  await expect(activeRow).toBeVisible();
  await expect(page.locator('#timingPage, [data-nav="timing"]')).toHaveCount(0);
  for (const nav of ['home', 'new', 'tasks', 'outputs']) {
    const button = page.locator('.sidebar [data-nav="' + nav + '"]');
    await expect(button).toBeInViewport({ratio: 1});
    await button.click();
    await expect(button).toHaveAttribute('aria-current', 'page');
  }
  await expect(page.locator('#taskSection')).toBeVisible();
  await expect(page.locator('#outputsCard')).toBeVisible();
  await expect(page.locator('.task-table-head .elapsed-cell')).toHaveText('耗时');
  await expect(value(running)).toHaveText('01:20');
  await expect(value(running).locator('time')).toHaveAttribute('datetime', 'PT80S');
  await expect(value(finished)).toHaveText('01:02:00');
  await expect(value(missing)).toHaveText('—');
  await expect(value(missing).locator('time')).toHaveCount(0);
  await assertLayout(page, width);
  await assertCompactRow(activeRow);
  await assertInlineProgress(activeRow, running.name);
  const [count, elapsed, action, header] = await Promise.all([
    activeRow.locator('.page-count').boundingBox(), value(running).boundingBox(),
    activeRow.locator('.row-actions').boundingBox(), page.locator('.task-table-head .elapsed-cell').boundingBox(),
  ]);
  assert.ok(count.x + count.width <= elapsed.x && elapsed.x + elapsed.width <= action.x);
  assert.ok(Math.abs(action.y + action.height / 2 - elapsed.y - elapsed.height / 2) <= 2);
  assert.equal(elapsed.x, header.x);
  assert.equal(elapsed.width, header.width);
  await selectFile(page, running);
  await expect(detailField(page, '当前阶段')).toHaveText('正在解析第 3–4 页');
  await expect(detailField(page, '本轮派发')).toHaveText('12-07 00:00');
  await expect(detailField(page, '完成时间')).toHaveCount(0);
  for (const [seconds, display] of [[83, '01:23'], [86, '01:26']]) {
    running.elapsed_seconds = seconds;
    await expect(value(running)).toHaveText(display, {timeout: 10_000});
    await expect(activeRow.locator('.page-count')).toHaveText('2 / 4 页');
    await expect(detailField(page, '页数检查点')).toHaveText('12-07 00:01');
  }
  await page.reload();
  await expect(value(running)).toHaveText('01:26');
  await expect(activeRow.locator('.page-count')).toHaveText('2 / 4 页');
  Object.assign(running, {stage: 'inference-finished', elapsed_seconds: 95, processed_pages: 4,
    processing_window: null, checkpoint_at: '2026-12-06T16:01:35Z'});
  await expect(detailField(page, '当前阶段')).toHaveText('整本推理完成', {timeout: 10_000});
  await assertReaderUnavailable(page, activeRow);
  active.phase = 'mineru-independent-validation';
  Object.assign(running, {status: 'awaiting-validation', stage: 'awaiting-validation', elapsed_seconds: 100});
  await expect(value(running)).toHaveText('01:40', {timeout: 10_000});
  await expect(activeRow.locator('.page-count')).toHaveText('4 / 4 页');
  await expect(activeRow.getByRole('img', {name: '验收通过'})).toHaveCount(0);
  Object.assign(active, {status: 'completed', phase: 'finished'});
  Object.assign(running, {status: 'passed', stage: null, elapsed_seconds: 3784,
    finished_at: '2026-12-06T17:03:04Z', markdown: true, report: true});
  await expect(value(running)).toHaveText('01:03:04', {timeout: 10_000});
  await expect(value(finished)).toHaveText('01:02:00');
  await expect(value(missing)).toHaveText('—');

  await page.waitForResponse(checkResponse('/state'), {timeout: 10_000});
  await expect(value(running)).toHaveText('01:03:04');
  await page.reload();
  await expect(value(running)).toHaveText('01:03:04');
  await selectFile(page, running);
  await expect(details.getByRole('img', {name: '验收通过', exact: true})).toBeVisible();
  await expect(detailField(page, '本轮派发')).toHaveText('12-07 00:00');
  await expect(detailField(page, '完成时间')).toHaveText('12-07 01:03');
  await expect(detailField(page, '当前阶段')).toHaveCount(0);
  await expect(zipButton(page)).toBeEnabled();
  await selectFile(page, missing);
  await expect(detailField(page, '本轮派发')).toHaveText('暂无记录');
  await expect(detailField(page, '完成时间')).toHaveText('暂无记录');
  await expect(detailField(page, '页数检查点')).toHaveCount(0);

  const oldBatch = fixture.state.batches[1];
  await selectFile(page, finished);
  Object.assign(oldBatch, {status: 'running', phase: 'startup-revalidation'});
  oldBatch.tasks[0] = task(finished, 'queued', {stage: 'revalidating',
    revalidation_started_at: '2026-12-06T17:05:00Z'});
  await expect(detailField(page, '当前阶段')).toHaveText('正在复验已有成果', {timeout: 10_000});
  await expect(detailField(page, '复验开始')).toHaveText('12-07 01:05');
  await expect(row(page, finished.id)).toHaveAttribute('aria-description', '复验中');
  await expect(detailField(page, '本轮派发')).toHaveCount(0);
  await expect(row(page, finished.id).getByRole('img', {name: '验收通过'})).toHaveCount(0);
  oldBatch.tasks[0] = task(finished, 'passed', {processed_pages: 4, elapsed_seconds: 2,
    revalidation_started_at: '2026-12-06T17:05:00Z', revalidated_at: '2026-12-06T17:05:02Z'});
  Object.assign(oldBatch, {status: 'completed', phase: 'finished'});
  await expect(detailField(page, '复验完成')).toHaveText('12-07 01:05', {timeout: 10_000});
  await expect(detailField(page, '完成时间')).toHaveCount(0);
  await expect(value(running)).toHaveText('01:03:04');
}

async function checkFileDemo(page, width) {
  const apiRequests = [];
  page.on('request', request => {
    if (new URL(request.url()).pathname.startsWith(api)) apiRequests.push(request.url());
  });
  await page.goto(pathToFileURL(path.join(previewRoot, 'index.html')).href);
  await expect(page.locator('#connectionStatus')).toHaveText('样例演示');
  await expect(page.getByRole('spinbutton', {name: '并发'})).toBeVisible();
  await expect(page.locator('#bookJobs')).toBeDisabled();
  await expect(page.locator('#bookConcurrencyHint')).toContainText('python3 preview/server.py');
  await expect(page.locator('#queueStatus')).not.toContainText('并发上限');
  await expect(rows(page)).toHaveCount(5);
  await assertLayout(page, width);
  await assertQueueBreakpoints(page);
  const accepted = row(page, 'demo-passed');
  const running = row(page, 'demo-running');
  const queued = row(page, 'demo-queued');
  const remove = accepted.locator('[data-delete-book]');
  await expect(remove).toBeEnabled();
  await expect(remove).toHaveAccessibleName('移除 海岸调查手册.pdf 的样例记录');
  await expect(row(page, 'demo-review').locator('[data-delete-book]')).toBeEnabled();
  await expect(page.locator('#taskRows [data-delete-book]')).toHaveCount(5);
  await expect(running.locator('[data-delete-book]')).toHaveAttribute('data-delete-ready', 'false');
  await expect(queued.locator('[data-delete-book]')).toHaveAttribute('data-delete-ready', 'false');
  await expect(row(page, 'demo-pending').locator('[data-delete-book]')).toHaveAttribute('data-delete-ready', 'true');
  await expect(page.locator('#fileInput')).toBeDisabled();
  await expect(zipButton(page)).toBeDisabled();
  await expect(page.locator('#markdownPreview')).toContainText('海岸调查手册');
  await assertInlineProgress(running, '城市街区步行观察笔记.pdf');
  await assertSingleCount(running, '城市街区步行观察笔记.pdf', '64 / 104 页', '转换中');
  await expect(queued.locator('.page-track > span')).toHaveCount(0);
  const fraction = await running.locator('.page-track').evaluate(track =>
    track.firstElementChild.getBoundingClientRect().width / track.getBoundingClientRect().width);
  assert.ok(Math.abs(fraction - 64 / 104) < 0.001);
  const headings = await page.locator('.task-table-head .cell').allTextContents();
  assert.ok(headings.includes('进度') && headings.includes('操作'));
  for (const button of await page.locator('.row-actions button').all()) await expect(button).toHaveText('');
  if (screenshotDir) await page.screenshot({path: path.join(screenshotDir, '任务列表-' + width + '.png'), fullPage: width <= 760});

  await running.locator('[data-delete-book]').click();
  const blockedDialog = page.getByRole('dialog', {name: '暂不可删除'});
  await expect(blockedDialog).toContainText('城市街区步行观察笔记.pdf');
  await expect(blockedDialog).toContainText('批次停写后可删除');
  await expect(page.locator('#confirmDeleteBook')).toBeHidden();
  await blockedDialog.evaluate(dialog => {
    dialog.addEventListener('close', () => { dialog.dataset.fixtureClosed = 'true'; }, {once: true});
  });
  await blockedDialog.getByRole('button', {name: '关闭'}).click();
  await expect(page.locator('#deleteBookDialog')).toHaveAttribute('data-fixture-closed', 'true');
  await expect(rows(page)).toHaveCount(5);

  const dialog = page.getByRole('dialog', {name: '移除样例记录'});
  const cancel = dialog.getByRole('button', {name: '取消'});
  await remove.focus();
  await page.keyboard.press('Enter');
  await expect(dialog).toBeVisible();
  await expect(cancel).toBeFocused();
  await expect(dialog).toContainText('海岸调查手册.pdf');
  const box = await dialog.boundingBox();
  assert.ok(box && box.x >= 0 && box.x + box.width <= width);
  if (screenshotDir && width !== compactDesktop.width) {
    await page.screenshot({path: path.join(screenshotDir, width === mobile.width ? '单本删除确认-320.png' : '单本删除确认.png')});
  }
  await page.keyboard.press('Escape');
  await expect(remove).toBeFocused();
  await expect(rows(page)).toHaveCount(5);
  await remove.click();
  await dialog.getByRole('button', {name: '移除样例'}).click();
  await expect(accepted).toHaveCount(0);
  await expect(rows(page)).toHaveCount(4);
  await expect(running).toBeVisible();
  if (screenshotDir && width === desktop.width) {
    await page.screenshot({path: path.join(screenshotDir, '单本删除后.png')});
  }
  await page.reload();
  await expect(rows(page)).toHaveCount(5);
  await expect(page.locator('#bookConcurrencyHint')).toContainText('再打开终端显示的地址');
  assert.deepEqual(apiRequests, []);
}

async function checkMultiFormatUI(page, fixture, origin, width) {
  const epub = {name: '三体.epub', mimeType: 'application/epub+zip', buffer: Buffer.from('PK\x03\x04epub')};
  const mobi = {name: '银河.mobi', mimeType: 'application/x-mobipocket-ebook', buffer: Buffer.from('BOOKMOBI')};
  const txt = {name: '笔记.txt', mimeType: 'text/plain', buffer: Buffer.from('第一章\n正文', 'utf8')};
  const uploads = new Map([
    ['三体.epub', {id: 'epub-1', file: epub, format: 'epub', unit_label: '章', pages: 18}],
    ['银河.mobi', {id: 'mobi-1', file: mobi, format: 'mobi', unit_label: '册', pages: 1}],
    ['笔记.txt', {id: 'txt-1', file: txt, format: 'txt', unit_label: '章', pages: 3}],
  ]);
  fixture.state.capabilities = {
    extensions: ['.pdf', '.epub', '.mobi', '.fb2', '.docx', '.txt', '.md'],
    formats: [
      {id: 'pdf', label: 'PDF'}, {id: 'epub', label: 'EPUB'}, {id: 'mobi', label: 'MOBI'},
      {id: 'fb2', label: 'FB2'}, {id: 'docx', label: 'DOCX'}, {id: 'txt', label: 'TXT'}, {id: 'md', label: 'MD'},
    ],
    tools: {pandoc: true, textutil: true, soffice: false, ebook_convert: false},
  };
  const origHandle = fixture.handle;
  fixture.handle = async (request, response, endpoint) => {
    if (request.method === 'POST' && endpoint === '/import') {
      const name = decodeURIComponent(request.headers['x-file-name'] || request.headers['x-pdf-name'] || '');
      const item = uploads.get(name);
      if (item) {
        const body = await readBody(request);
        assert.deepEqual(body, item.file.buffer);
        const rec = {
          id: item.id, name: item.file.name, size: item.file.buffer.length,
          pages: item.pages, format: item.format, unit_label: item.unit_label,
          sha256: createHash('sha256').update(item.file.buffer).digest('hex'),
        };
        fixture.state.pending.push(rec);
        return json(response, {file: rec, duplicate: false});
      }
    }
    return origHandle(request, response, endpoint);
  };

  await openApp(page, origin);
  await expect(page.locator('#uploadHint')).toContainText('EPUB');
  await expect(page.locator('#fileInput')).toHaveAttribute('accept', /\.epub/);

  await page.locator('#fileInput').setInputFiles([epub, mobi, txt]);
  await expect(rows(page)).toHaveCount(3);
  await expect(row(page, 'epub-1').locator('.pdf-badge')).toHaveText('EPUB');
  await expect(row(page, 'epub-1').locator('.page-count')).toHaveText('— / 18 章');
  await expect(row(page, 'mobi-1').locator('.pdf-badge')).toHaveText('MOBI');
  await expect(row(page, 'txt-1').locator('.pdf-badge')).toHaveText('TXT');
  await assertLayout(page, width);

  const [pEpub, pMobi] = fixture.state.pending.splice(0, 3);
  const doneEpub = task({...pEpub, format: 'epub', unit_label: '章', pages: 18}, 'passed', {
    processed_pages: 18, markdown: true, report: true, adapter: 'pandoc-epub',
  });
  const doneMobi = task({...pMobi, format: 'mobi', unit_label: '册', pages: 1}, 'passed', {
    processed_pages: 1, markdown: true, report: true, adapter: 'palmdoc-mobi',
  });
  fixture.state.batches.push(batch('multi-b1', 'completed', [doneEpub, doneMobi]));
  await expect(row(page, 'epub-1').locator('.page-count')).toHaveText('18 / 18 章', {timeout: 10_000});
  await selectFile(page, doneEpub);
  await expect(detailField(page, '文件格式')).toHaveText('EPUB');
  await expect(detailField(page, '转换引擎')).toHaveText('pandoc-epub');
}

async function checkFineGrainedProgress(page, fixture, origin, width) {
  const running = {...fileRecord('fine-run', upload('两百页扫描书.pdf')), pages: 200};
  const textPdf = {...fileRecord('fine-txt', upload('纯文本书.pdf')), pages: 180};
  const active = batch('fine-b1', 'running', [
    task(running, 'running', {
      processed_pages: 0,
      progress_fraction: 0.052,
      estimated_pages: 10,
      eta_seconds: 185,
      processing_window: {first: 1, last: 16},
      substage: {phase: 'ocr-rec', label: '文字识别', done: 260, total: 500},
      elapsed_seconds: 22,
      dispatched_at: '2026-12-06T16:00:00Z',
      checkpoint_at: '2026-12-06T16:00:05Z',
    }),
    task(textPdf, 'running', {
      processed_pages: null,
      progress_fraction: null,
      stage: 'parsing',
      elapsed_seconds: 4,
      dispatched_at: '2026-12-06T16:00:18Z',
    }),
  ], {phase: 'mineru-conversion'});
  fixture.state.batches.push(active);
  await openApp(page, origin);
  const runRow = row(page, running.id);
  const txtRow = row(page, textPdf.id);
  await assertLayout(page, width);
  await assertInlineProgress(runRow, running.name);
  await expect(runRow.locator('.page-count')).toHaveText('0 / 200 页');
  await expect(runRow.locator('.progress-cell')).toHaveClass(/progress-active/);
  const fraction = await runRow.locator('.page-track').evaluate(track =>
    track.firstElementChild.getBoundingClientRect().width / track.getBoundingClientRect().width);
  assert.ok(Math.abs(fraction - 0.052) < 0.005, 'expected progress_fraction fill ~0.052, got ' + fraction);
  await expect(txtRow.locator('.progress-cell')).toHaveClass(/progress-indeterminate/);
  await expect(page.locator('#queueStatus')).toContainText('文字识别（260 / 500）');
  await expect(page.locator('#queueStatus')).toContainText('预计剩余 约 3 分 5 秒');
  await selectFile(page, running);
  await expect(detailField(page, '当前阶段')).toHaveText('正在解析第 1–16 页');
  await expect(detailField(page, '当前步骤')).toHaveText('文字识别（260 / 500）');
  await expect(detailField(page, '推算进度')).toHaveText('约 10 / 200 页');
  await expect(detailField(page, '预计剩余')).toHaveText('约 3 分 5 秒');
  await expect(page.locator('#detailContent')).not.toContainText(/\d\s*[%％]/);
}

async function checkZeroCopyDedupAndStorage(page, fixture, origin, width) {
  const passedFile = upload('已转换.pdf', 'passed-body');
  const hiddenFile = upload('已隐藏通过.pdf', 'hidden-body');
  const reviewFile = upload('上次待复核.pdf', 'review-body');
  const freshFile = upload('新书.pdf', 'fresh-body');

  const passedRec = {...fileRecord('dup-passed', passedFile), source_mode: 'copy', source_reclaimed: false};
  const hiddenRec = {...fileRecord('dup-hidden', hiddenFile), source_mode: 'copy', source_reclaimed: false};
  const reviewRec = {...fileRecord('dup-review', reviewFile), source_mode: 'copy', source_reclaimed: false};
  const freshRec = {...fileRecord('fresh-1', freshFile), source_mode: 'copy', source_reclaimed: false};
  const refRec = {
    ...fileRecord('ref-1', upload('零复制样书.pdf', 'ref-body')),
    source_mode: 'reference', source_path: '/Users/test/零复制样书.pdf', source_reclaimed: false,
  };

  fixture.state.capabilities = {
    extensions: ['.pdf', '.epub', '.txt'],
    formats: [{id: 'pdf', label: 'PDF'}, {id: 'epub', label: 'EPUB'}, {id: 'txt', label: 'TXT'}],
    tools: {pandoc: true, textutil: true, soffice: false, ebook_convert: false},
    preflight_dedup: true,
    path_import: true,
    native_picker: true,
    storage_management: true,
  };
  fixture.state.batches.push(batch('b-done', 'completed', [
    task(passedRec, 'passed', {processed_pages: 4, markdown: true, report: true, can_delete: true}),
    task(hiddenRec, 'passed', {processed_pages: 4, markdown: true, report: true, can_delete: true, history_cleared: true}),
    task(reviewRec, 'needs-review', {report: true, can_delete: true, can_retry: true, reason: '待复核样本'}),
  ], {history_clearable: true}));

  let storageInfo = {
    auto_reclaim_sources: true,
    source_mode_counts: {reference: 0, copy_active: 1, copy_reclaimable: 2, copy_reclaimed: 0},
    source_copies_bytes: 120 * 1024 * 1024,
    reclaimable_source_bytes: 120 * 1024 * 1024,
    reclaimable_source_count: 2,
    empty_batches_count: 2,
    empty_batches_bytes: 40 * 1024,
    outputs_bytes: 80 * 1024 * 1024,
    reader_bytes: 50 * 1024 * 1024,
    evidence_bytes: 30 * 1024 * 1024,
    formatted_bytes: 0,
    drafts_bytes: 0,
    history_count: 0,
    total_reclaimable_bytes: 120 * 1024 * 1024 + 40 * 1024,
  };
  const uploadedNames = [];
  const forcedNames = [];
  const origHandle = fixture.handle;
  fixture.handle = async (request, response, endpoint) => {
    if (request.method === 'POST' && endpoint === '/import/preflight') {
      const body = JSON.parse(await readBody(request));
      const results = body.files.map((item, index) => {
        if (item.sha256 === passedRec.sha256) {
          return {index, name: item.name, sha256: item.sha256, duplicate: true, duplicate_kind: 'passed',
            existing_status: 'passed', file: passedRec, history_cleared: false, can_force_reimport: true};
        }
        if (item.sha256 === hiddenRec.sha256) {
          return {index, name: item.name, sha256: item.sha256, duplicate: true, duplicate_kind: 'passed-hidden',
            existing_status: 'passed', file: hiddenRec, history_cleared: true, can_force_reimport: true};
        }
        if (item.sha256 === reviewRec.sha256) {
          return {index, name: item.name, sha256: item.sha256, duplicate: true, duplicate_kind: 'review',
            existing_status: 'needs-review', file: reviewRec, history_cleared: false, can_force_reimport: true};
        }
        return {index, name: item.name, sha256: item.sha256, duplicate: false, previously_converted: null};
      });
      return json(response, {results});
    }
    if (request.method === 'POST' && endpoint === '/import') {
      const name = decodeURIComponent(request.headers['x-file-name'] || '');
      const force = request.headers['x-force-import'] === '1';
      await readBody(request);
      if (force) forcedNames.push(name);
      else uploadedNames.push(name);
      const created = force ? {...passedRec, id: 'forced-' + forcedNames.length, name} : freshRec;
      fixture.state.pending.push(created);
      return json(response, {file: created, duplicate: false});
    }
    if (request.method === 'POST' && endpoint === '/restore-hidden') {
      const body = JSON.parse(await readBody(request));
      for (const t of fixture.state.batches[0].tasks) {
        if (body.ids.includes(t.id)) t.history_cleared = false;
      }
      return json(response, {...fixture.state, restored_count: body.ids.length});
    }
    if (request.method === 'POST' && endpoint === '/import-paths') {
      const body = JSON.parse(await readBody(request));
      assert.deepEqual(body.paths, ['/Users/test/零复制样书.pdf']);
      fixture.state.pending.push(refRec);
      return json(response, {imported: [{file: refRec, duplicate: false}], duplicates: [], errors: [], skipped_unsupported: 0, state: fixture.state});
    }
    if (request.method === 'GET' && endpoint === '/storage') {
      return json(response, storageInfo);
    }
    if (request.method === 'POST' && endpoint === '/storage-settings') {
      const body = JSON.parse(await readBody(request));
      storageInfo = {...storageInfo, auto_reclaim_sources: body.auto_reclaim_sources};
      return json(response, {auto_reclaim_sources: body.auto_reclaim_sources, storage: storageInfo});
    }
    if (request.method === 'POST' && endpoint === '/reclaim-cache') {
      await readBody(request);
      const freed = storageInfo.total_reclaimable_bytes;
      for (const t of fixture.state.batches[0].tasks) {
        if (t.status === 'passed') t.source_reclaimed = true;
      }
      storageInfo = {
        ...storageInfo,
        source_mode_counts: {reference: 1, copy_active: 1, copy_reclaimable: 0, copy_reclaimed: 2},
        source_copies_bytes: 0,
        reclaimable_source_bytes: 0,
        reclaimable_source_count: 0,
        empty_batches_count: 0,
        empty_batches_bytes: 0,
        total_reclaimable_bytes: 0,
      };
      return json(response, {
        ...fixture.state,
        reclaimed_bytes: freed,
        reclaimed_sources: 2,
        reclaimed_empty_batches: 2,
        storage: storageInfo,
      });
    }
    return origHandle(request, response, endpoint);
  };

  await openApp(page, origin);
  await expect(page.locator('#pathImportBar')).toBeVisible();
  await expect(page.locator('#pickLocalFilesButton')).toBeVisible();
  await expect(page.locator('#pickLocalFolderButton')).toBeVisible();
  await assertLayout(page, width);

  // Batch upload: 3 duplicates + 1 new -> preflight skips uploading the 3 duplicates (0 bytes uploaded for them!).
  await page.locator('#fileInput').setInputFiles([passedFile, hiddenFile, reviewFile, freshFile]);
  await expect(page.locator('#importSummaryBanner')).toBeVisible();
  await expect(page.locator('#importSummaryTitle')).toContainText('新增 1 本');
  await expect(page.locator('#importSummaryTitle')).toContainText('跳过重复 3 本');
  assert.deepEqual(uploadedNames, ['新书.pdf'], 'preflight must prevent uploading duplicate files');

  await page.locator('#toggleImportDetails').click();
  await expect(page.locator('#importSummaryList')).toContainText('已转换通过');
  await expect(page.locator('#importSummaryList')).toContainText('已通过（隐藏）');
  await expect(page.locator('#importSummaryList')).toContainText('上次待复核');
  await page.getByRole('button', {name: /恢复显示已隐藏项/}).click();
  await expect(row(page, hiddenRec.id)).toBeVisible();

  // Zero-copy local path import modal.
  await page.locator('#pasteLocalPathButton').click();
  await expect(page.locator('#pathImportDialog')).toBeVisible();
  await page.locator('#pathImportInput').fill('/Users/test/零复制样书.pdf');
  await page.locator('#confirmPathImport').click();
  await expect(row(page, refRec.id)).toBeVisible();
  await selectFile(page, refRec);
  await expect(detailField(page, '来源方式')).toHaveText('本机路径直引（零复制）');
  await expect(detailField(page, '原文件路径')).toHaveText('/Users/test/零复制样书.pdf');
  await assertLayout(page, width);

  // Settings -> Storage & Cache Management.
  await page.locator('#settingsButton').click();
  const dialog = page.getByRole('dialog', {name: '转换设置'});
  await expect(dialog.locator('#storageSection')).toBeVisible();
  await expect(dialog.locator('#storageReclaimableStat')).toContainText('120.0 MB');
  await expect(dialog.locator('#storageReclaimableStat')).toContainText('空批次残留 2 个');
  await dialog.locator('#autoReclaimToggle').uncheck();
  await expect(dialog.locator('#storageStatus')).toContainText('已关闭自动释放');
  await dialog.locator('#reclaimCacheButton').click();
  await expect(dialog.locator('#storageReclaimableStat')).toContainText('无需清理');
  await expect(dialog.locator('#storageStatus')).toContainText('已释放 120.0 MB');
  assert.equal(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth), true);
  await page.keyboard.press('Escape');
}

async function main() {
  let activeFixture;
  const server = http.createServer((request, response) => {
    const url = new URL(request.url, 'http://127.0.0.1');
    if (activeFixture && url.pathname.startsWith(api + '/')) {
      void activeFixture.handle(request, response, url.pathname.slice(api.length));
    } else {
      void servePreview(request, response);
    }
  });
  let browserServer, browser;
  let failures = 0;
  try {
    if (screenshotDir) await fs.mkdir(screenshotDir, {recursive: true});
    await new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(0, '127.0.0.1', resolve);
    });
    const origin = 'http://127.0.0.1:' + server.address().port;
    browserServer = await chromium.launchServer({host: '127.0.0.1', executablePath: process.env.CHROMIUM_PATH || process.env.CHROME_BIN});
    const browserProcess = browserServer.process();
    // Chromium children can retain Playwright's pipes after the browser exits.
    browserProcess.once('exit', () => browserProcess.stdio.forEach(pipe => pipe?.destroy()));
    browser = await chromium.connect(browserServer.wsEndpoint());
    console.log('Controlled HTTP fixtures only. Chromium ' + browser.version());

    async function run(name, viewport, fixture, exercise) {
      const context = await browser.newContext({viewport, acceptDownloads: true, serviceWorkers: 'block',
        timezoneId: 'Asia/Shanghai', hasTouch: viewport.width === mobile.width});
      activeFixture = fixture;
      const pageErrors = [];
      try {
        await context.route(url => url.protocol !== 'file:' && url.origin !== origin, route => route.abort());
        context.on('page', page => page.on('pageerror', error => pageErrors.push(String(error))));
        const page = await context.newPage();
        page.setDefaultTimeout(8_000);
        await exercise(page, context);
        console.log('PASS ' + name);
      } catch (error) {
        failures++;
        console.error('FAIL ' + name + '\n' + (error.stack || error));
      } finally {
        await context.close();
        activeFixture = null;
        if (fixture.violations.length || pageErrors.length) {
          failures++;
          console.error('FAIL ' + name + ' browser/API errors\n' + [...fixture.violations, ...pageErrors].join('\n'));
        }
      }
    }

    for (const viewport of [desktop, compactDesktop, mobile]) {
      await run('local HTML demo and readable progress at ' + viewport.width + ' px', viewport, makeFixture(),
        page => checkFileDemo(page, viewport.width));
    }
    await run('legacy service concurrency guidance and queue layout across breakpoints', desktop, makeFixture(),
      page => checkLegacyQueueLayout(page, origin));
    for (const viewport of [desktop, {width: 1024, height: 768}, {width: 1280, height: 300}, mobile]) {
      const fixture = makeFixture();
      await run('long list, long preview and navigation at ' + viewport.width + ' × ' + viewport.height, viewport, fixture,
        page => checkLongContent(page, fixture, origin, viewport.width));
    }
    for (const viewport of [desktop, mobile]) {
      const concurrency = makeFixture();
      await run('book concurrency settings and live counts at ' + viewport.width + ' px', viewport, concurrency,
        page => checkBookConcurrency(page, concurrency, origin, viewport.width));
      const fixture = makeFixture();
      await run('layout and keyboard at ' + viewport.width + ' px', viewport, fixture,
        page => checkLayout(page, fixture, origin, viewport.width));
      const settings = makeFixture();
      await run('vision settings at ' + viewport.width + ' px', viewport, settings,
        page => checkVisionSettings(page, settings, origin));
    }
    const folderBooks = [
      ['', upload('单独拖入.pdf'), 'loose'],
      [path.join('书库', '一级', '二级'), upload('深层.PDF'), 'nested'],
      ['另一文件夹', upload('另一册.pdf'), 'other'],
      ['书库', {name: '随书.epub', mimeType: 'application/epub+zip', buffer: Buffer.from('PK\x03\x04epub')}, 'epub-drop'],
      ['另一文件夹', {name: '附录.txt', mimeType: 'text/plain', buffer: Buffer.from('正文')}, 'txt-drop'],
      ...Array.from({length: 101}, (_, index) => ['书库', upload('分册-' + index + '.pdf'), 'volume-' + index]),
    ];
    const folder = makeFixture(folderBooks.map(([, file, id]) => [id, file]));
    await run('native drop with nested folders, loose PDF/EPUB/TXT, and a multi-batch directory', desktop, folder,
      page => checkFolderDrop(page, folder, origin, folderBooks));
    for (const viewport of [desktop, mobile]) {
      const multi = makeFixture();
      await run('multi-format badges, unit labels and dynamic capabilities at ' + viewport.width + ' px', viewport, multi,
        page => checkMultiFormatUI(page, multi, origin, viewport.width));
    }
    const files = [upload('第一册.pdf'), upload('第二册.pdf'), upload('第三册.pdf'), upload('移除样本.pdf'),
      upload('同内容副本.pdf', '第一册.pdf'), upload('损坏样本.pdf')];
    const queue = makeFixture(['first', 'second', 'third', 'remove', 'duplicate', 'invalid'].map((id, index) => [id, files[index]]));
    await run('import, selection, start, cancel/resume attempt reset and lost-response recovery', desktop, queue,
      page => checkQueue(page, queue, origin, files));
    for (const viewport of [desktop, mobile]) {
      const append = makeFixture([['new-book', files[1]]]);
      await run('drop and append during conversion at ' + viewport.width + ' px', viewport, append,
        page => checkAppendDuringConversion(page, append, origin, files[0], files[1]));
    }
    const results = makeFixture();
    await run('report access, Markdown views and ZIP evidence gates', desktop, results,
      (page, context) => checkResults(page, context, results, origin));
    const unavailable = makeFixture();
    await run('status failures, automatic reconnect and restored progress', mobile, unavailable,
      page => checkUnavailable(page, unavailable, origin));
    const interrupted = makeFixture();
    await run('reconvert without a package when the original batch cannot resume at 320 px', mobile, interrupted,
      page => checkRetryWithoutPackage(page, interrupted, origin));
    for (const viewport of [desktop, mobile]) {
      const recovery = makeFixture();
      await run('resume from the affected book at ' + viewport.width + ' px', viewport, recovery,
        page => checkRowResume(page, recovery, origin, viewport.width));
      const mixedRecovery = makeFixture();
      await run('mixed PDF and EPUB failures become actionable after the owner stops at ' + viewport.width + ' px', viewport,
        mixedRecovery, page => checkMixedBatchRecovery(page, mixedRecovery, origin, viewport.width));
      for (const scope of ['checked', 'all']) {
        const recoveryQueue = makeFixture();
        await run('queue recovery for ' + scope + ' actionable books at ' + viewport.width + ' px', viewport, recoveryQueue,
          page => checkRecoveryQueue(page, recoveryQueue, origin, viewport.width, scope));
      }
      const retry = makeFixture();
      await run('reconvert with old report retained at ' + viewport.width + ' px', viewport, retry,
        page => checkRowRetry(page, retry, origin, viewport.width));
      const repair = makeFixture();
      await run('page repair and original report retained at ' + viewport.width + ' px', viewport, repair,
        page => checkPageRepair(page, repair, origin, viewport.width));
      const revision = makeFixture();
      await run('previous reports, hidden books, reader revision and fallback at ' + viewport.width + ' px', viewport, revision,
        page => checkReaderRevision(page, revision, origin, viewport.width));
      const fixture = makeFixture();
      await run('page progress, queue handoff, acceptance and result folders at ' + viewport.width + ' px', viewport, fixture,
        page => checkProgressAndFolders(page, fixture, origin, viewport.width));
      const timing = makeFixture();
      await run('elapsed column and live updates at ' + viewport.width + ' px', viewport, timing,
        page => checkElapsedColumn(page, timing, origin, viewport.width));
      const sorting = makeFixture();
      await run('completion time and task sorting at ' + viewport.width + ' px', viewport, sorting,
        page => checkTaskSorting(page, sorting, origin, viewport.width));
      const history = makeFixture();
      await run('clear successful history at ' + viewport.width + ' px', viewport, history,
        page => checkClearHistory(page, history, origin, viewport.width));
      const cleanup = makeFixture();
      await run('per-book cleanup, confirmation and retry at ' + viewport.width + ' px', viewport, cleanup,
        page => checkBookCleanup(page, cleanup, origin, viewport.width));
      const fine = makeFixture();
      await run('fine-grained sub-window progress, shimmer and ETA at ' + viewport.width + ' px', viewport, fine,
        page => checkFineGrainedProgress(page, fine, origin, viewport.width));
      const storage = makeFixture();
      await run('zero-copy path import, preflight dedup and cache reclamation at ' + viewport.width + ' px', viewport, storage,
        page => checkZeroCopyDedupAndStorage(page, storage, origin, viewport.width));
    }
  } finally {
    try {
      if (server.listening) await new Promise(resolve => {
        server.close(resolve);
        server.closeAllConnections();
      });
    } finally {
      try {
        if (browser) await browser.close();
      } finally {
        if (browserServer) await browserServer.close();
      }
    }
  }
  if (failures) process.exitCode = 1;
}

main().catch(error => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
