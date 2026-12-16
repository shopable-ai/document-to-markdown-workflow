'use strict';

const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {createHash} = require('node:crypto');
const {once} = require('node:events');
const fs = require('node:fs/promises');
const path = require('node:path');
const {createInterface} = require('node:readline');

const repo = path.resolve(__dirname, '../..');
const [output, kit, targetPath, siblingPath] = process.argv.slice(2);
assert(process.argv.length === 6, 'Usage: node preview/tests/conversion-live-delete.cjs NEW_ROOT MINERU_KIT TARGET_PDF SIBLING_PDF');
const root = path.resolve(output);
const stateDir = path.join(root, 'state');
const outputDir = path.join(root, 'output');
const api = '/api/preview';
const modulePaths = [__dirname];
if (process.env.CODEX_MCP_NODE_PATH) modulePaths.push(path.resolve(path.dirname(process.env.CODEX_MCP_NODE_PATH), '../lib'));
const {chromium} = require(require.resolve('playwright', {paths: modulePaths}));
const {expect} = require(require.resolve('playwright/test', {paths: modulePaths}));

const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const receipt = (name, value) => fs.writeFile(path.join(root, name + '.json'), JSON.stringify(value, null, 2) + '\n');
const taskUrl = (task, kind) => api + '/task/' + task.id + '/' + kind;

async function withService(exercise) {
  const log = await fs.open(path.join(root, 'server.log'), 'a');
  const server = spawn(process.env.PREVIEW_TEST_PYTHON || 'python3', ['-u', 'preview/server.py', '--port', '0',
    '--state-dir', stateDir, '--output-root', outputDir, '--mineru-kit', path.resolve(kit)], {
    cwd: repo, stdio: ['ignore', 'pipe', log.fd]
  });
  const closed = once(server, 'close');
  try {
    const lines = createInterface({input: server.stdout});
    const [url] = await Promise.race([
      once(lines, 'line', {signal: AbortSignal.timeout(15000)}),
      closed.then(([code]) => { throw new Error('Preview service exited before startup: ' + code); })
    ]);
    await exercise(url);
  } finally {
    try {
      server.kill();
      await closed;
    } finally {
      await log.close();
    }
  }
}

async function checkDeletion(page, url, originals) {
  const read = async kind => (await page.request.get(new URL(api + '/' + kind, url).href)).json();
  const oldUrls = {};
  const deleteRequests = [];
  page.on('request', request => {
    if (request.url() === new URL(api + '/delete-book', url).href) deleteRequests.push(request.postDataJSON());
  });
  await page.goto(url);
  await expect(page.locator('#connectionStatus')).toContainText('已连接');
  await page.locator('#fileInput').setInputFiles(originals.map(book => book.file));
  await expect(page.locator('#startButton')).toBeEnabled();
  await expect.poll(async () => (await read('state')).pending.length).toBe(2);
  await page.locator('#startButton').click();
  await expect.poll(async () => (await read('state')).batches[0]?.status, {timeout: 180_000}).toBe('completed');
  const before = await read('state');
  const [batch] = before.batches;
  const [target, sibling] = originals.map(book => batch.tasks.find(task => task.name === path.basename(book.file)));
  for (const [index, task] of [target, sibling].entries()) {
    assert.equal(task.status, 'passed');
    assert.equal(task.can_delete, true);
    assert.equal(task.sha256, originals[index].hash);
  }
  const packageRoot = path.dirname(target.package_path);
  const targetLog = path.join(packageRoot, 'logs', path.basename(target.package_path) + '-' + sha256(target.package_path).slice(0, 8));
  const targetPaths = [path.join(before.source_root, target.id), target.package_path, targetLog];
  const shared = [path.join(packageRoot, 'manifest.json'), path.join(packageRoot, 'results.json')];
  const sharedBytes = await Promise.all(shared.map(file => fs.readFile(file)));
  for (const file of targetPaths) assert((await fs.stat(file)).isDirectory(), file);
  for (const kind of ['markdown', 'report', 'zip']) {
    oldUrls[kind] = new URL(taskUrl(target, kind), url).href;
    assert.equal((await page.request.get(oldUrls[kind])).status(), 200);
  }
  const siblingZip = new URL(taskUrl(sibling, 'zip'), url).href;
  const siblingBefore = await page.request.get(siblingZip);
  assert.equal(siblingBefore.status(), 200);
  const siblingHash = sha256(await siblingBefore.body());
  const deleteButton = page.getByRole('button', {name: '删除 ' + target.name + ' 的转换文件', exact: true});
  await page.getByRole('group', {name: sibling.name, exact: true}).locator('.file-name').click();
  await expect(page.locator('#detailContent')).toContainText(sibling.name);
  await page.screenshot({path: path.join(root, 'before.png')});
  await deleteButton.click();
  const dialog = page.getByRole('dialog', {name: '删除转换文件'});
  await expect(dialog.locator('#deleteBookName')).toHaveText(target.name);
  await expect(dialog).toContainText('原批次将无法续跑');
  const cancel = dialog.getByRole('button', {name: '取消'});
  await expect(cancel).toBeFocused();
  await page.screenshot({path: path.join(root, 'confirm.png')});
  await cancel.click();
  await expect(deleteButton).toBeFocused();
  assert.deepEqual(deleteRequests, []);
  for (const file of targetPaths) await fs.access(file);

  await deleteButton.click();
  const response = page.waitForResponse(res => res.url() === new URL(api + '/delete-book', url).href);
  await dialog.getByRole('button', {name: '永久删除'}).click();
  const result = await response;
  assert.equal(result.status(), 200);
  assert.equal((await result.json()).cleanup_pending, false);
  assert.deepEqual(deleteRequests, [{id: target.id}]);
  await expect(deleteButton).toHaveCount(0);
  await expect(page.locator('#detailContent')).toContainText(sibling.name);
  await expect(page.locator('#toastRegion')).toContainText('已删除这本书的转换文件');
  for (const file of targetPaths) await assert.rejects(fs.stat(file), {code: 'ENOENT'});
  assert.deepEqual(await Promise.all(shared.map(file => fs.readFile(file))), sharedBytes);
  for (const book of originals) assert.equal(sha256(await fs.readFile(book.file)), book.hash);
  await page.reload();
  await expect(page.locator('#detailContent')).toContainText(sibling.name);
  await expect(deleteButton).toHaveCount(0);
  await expect(page.locator('#resumeButton')).toBeDisabled();
  await expect(page.locator('#downloadZipButton')).toBeEnabled();
  for (const oldUrl of Object.values(oldUrls)) assert.equal((await page.request.get(oldUrl)).status(), 404);
  const siblingAfter = await page.request.get(siblingZip);
  assert.equal(siblingAfter.status(), 200);
  assert.equal(sha256(await siblingAfter.body()), siblingHash);
  await page.screenshot({path: path.join(root, 'refreshed.png')});
  await receipt('deletion', {originals, batchId: batch.run_id, target, sibling, targetPaths, deleteRequests,
    resultStatus: result.status(), expiredResults: Object.keys(oldUrls), siblingZipSha256: siblingHash});
  return {target, sibling};
}

async function main() {
  await fs.mkdir(root);
  const originals = await Promise.all([targetPath, siblingPath].map(async input => {
    const file = path.resolve(input);
    return {file, hash: sha256(await fs.readFile(file))};
  }));
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_PATH || process.env.CHROME_BIN});
  try {
    const context = await browser.newContext({viewport: {width: 1440, height: 960}});
    const page = await context.newPage();
    let deleted;
    await withService(async url => { deleted = await checkDeletion(page, url, originals); });
    await withService(async url => {
      await page.goto(url);
      await expect(page.locator('#detailContent')).toContainText(deleted.sibling.name);
      await expect(page.locator('#taskRows .task-row')).toHaveCount(1);
      await expect(page.locator('#resumeButton')).toBeDisabled();
      assert.equal((await page.request.get(new URL(taskUrl(deleted.target, 'zip'), url).href)).status(), 404);
      await receipt('restart', {targetId: deleted.target.id, retainedId: deleted.sibling.id, oldZipStatus: 404});
    });
    console.log('PASS real MinerU DELETE through browser, disk isolation, refresh and service restart');
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
