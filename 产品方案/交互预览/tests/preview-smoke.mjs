import { chromium } from "playwright";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const previewDir = path.resolve(here, "..");
const evidenceDir = path.join(previewDir, "evidence");
const reportPath = path.resolve(previewDir, "../../docs/products/pdf-to-markdown/交互预览/preview-test-report.md");
const files = {
  platform: path.join(previewDir, "opendesk-platform-entry.html"),
  desktop: path.join(previewDir, "pdf-to-markdown-desktop.html"),
  station: path.join(previewDir, "shopable-station-pdf-converter.html")
};
const results = [];
const screenshots = [];
const pageErrors = [];

await fs.mkdir(evidenceDir, { recursive: true });

function record(name, status, detail) {
  results.push({ name, status, detail: detail || "" });
}
async function check(name, fn) {
  try {
    await fn();
    record(name, "PASS");
  } catch (error) {
    record(name, "FAIL", String(error && error.stack ? error.stack : error).split("\n").slice(0, 5).join("\n"));
  }
}
async function assertUniqueIds(page) {
  const duplicates = await page.evaluate(() => {
    const ids = Array.from(document.querySelectorAll("[id]")).map(node => node.id);
    return Array.from(new Set(ids.filter((id, index) => ids.indexOf(id) !== index)));
  });
  assert.deepEqual(duplicates, [], "duplicate DOM ids: " + duplicates.join(", "));
}
async function openFile(browser, file, viewport) {
  const page = await browser.newPage({ viewport: viewport, acceptDownloads: true });
  page.on("pageerror", error => pageErrors.push(path.basename(file) + ": " + error.message));
  await page.goto(pathToFileURL(file).href);
  await page.waitForTimeout(250);
  await assertUniqueIds(page);
  return page;
}
async function snap(page, name, viewport) {
  const file = path.join(evidenceDir, name + ".jpg");
  await page.screenshot({ path: file, type: "jpeg", quality: 82, fullPage: false });
  screenshots.push({ name: name + ".jpg", viewport: viewport.width + "x" + viewport.height });
}
async function validateZip(downloadPromise) {
  const download = await downloadPromise;
  const target = path.join(os.tmpdir(), "pdf-preview-" + Date.now() + ".zip");
  await download.saveAs(target);
  const bytes = await fs.readFile(target);
  assert.equal(bytes.readUInt32LE(0), 0x04034b50, "ZIP local-file header missing");
  const result = execFileSync("unzip", ["-t", target], { encoding: "utf8" });
  assert.match(result, /No errors detected/);
  await fs.rm(target, { force: true });
}

const browser = await chromium.launch({ headless: true });
try {
  await check("OpenDesk 平台入口：1440×900 / 1280×800 / 900×900 / 390×844 截图", async () => {
    for (const size of [
      { width: 1440, height: 900 },
      { width: 1280, height: 800 },
      { width: 900, height: 900 },
      { width: 390, height: 844 }
    ]) {
      const page = await openFile(browser, files.platform, size);
      await snap(page, "opendesk-platform-entry-" + size.width + "x" + size.height, size);
      await page.close();
    }
  });

  await check("OpenDesk 平台入口：搜索、分类、详情、安装与打开", async () => {
    const page = await openFile(browser, files.platform, { width: 1440, height: 900 });
    await page.fill("#search", "PDF");
    assert.equal(await page.locator("#appGrid .app-card").count(), 1);
    await page.fill("#search", "");
    await page.locator("[data-category='文档处理']").click();
    assert.equal(await page.locator("#appGrid .app-card").count(), 1);
    await page.locator("[data-category='全部']").click();
    await page.locator("#appGrid [data-detail='pdf']").click();
    await page.locator("#modalBackdrop.show").waitFor();
    await assertUniqueIds(page);
    await page.locator("#modal [data-close]").click();
    await page.click("#featureDetails");
    await page.locator("#modal [data-modal-action='pdf']").click();
    await assertUniqueIds(page);
    assert.match(await page.locator("#modal").innerText(), /已安装/);
    await page.locator("#modal [data-modal-action='pdf']").click();
    await page.waitForURL(/pdf-to-markdown-desktop\.html/);
    await page.close();
  });

  await check("PDF 桌面工作台：多文件、处理中、成功、失败、取消与重试", async () => {
    const page = await openFile(browser, files.desktop, { width: 1440, height: 900 });
    await snap(page, "pdf-desktop-empty-1440x900", { width: 1440, height: 900 });
    await page.click("#loadSamples");
    assert.equal(await page.locator("#taskList .task-card").count(), 3);
    await snap(page, "pdf-desktop-queue-1440x900", { width: 1440, height: 900 });

    const first = page.locator("#taskList .task-card").nth(0);
    await first.locator("[data-start]").click();
    await first.locator(".status.processing").waitFor({ timeout: 3000 });
    await snap(page, "pdf-desktop-processing-1440x900", { width: 1440, height: 900 });
    await first.locator(".status.succeeded").waitFor({ timeout: 10000 });
    await page.locator("#resultPanel #downloadZip").waitFor();
    await snap(page, "pdf-desktop-success-1440x900", { width: 1440, height: 900 });
    await validateZip(Promise.all([
      page.waitForEvent("download"),
      page.click("#downloadZip")
    ]).then(items => items[0]));

    await page.click("#clearQueue");
    assert.equal(await page.locator("#taskList .task-card").count(), 0);
    await page.click("#loadSamples");
    const second = page.locator("#taskList .task-card").nth(1);
    await second.locator("[data-start]").click();
    await second.locator("[data-cancel]").waitFor({ timeout: 3000 });
    await second.locator("[data-cancel]").click();
    await second.locator(".status.canceled").waitFor();

    const third = page.locator("#taskList .task-card").nth(2);
    await third.locator("[data-start]").click();
    await third.locator(".status.failed").waitFor({ timeout: 10000 });
    await third.locator("[data-retry]").click();
    await third.locator(".status.processing").waitFor({ timeout: 3000 });
    await third.locator(".status.failed").waitFor({ timeout: 10000 });
    await page.close();
  });

  await check("PDF 桌面工作台：引擎管理安装向导与设置", async () => {
    const page = await openFile(browser, files.desktop, { width: 1280, height: 800 });
    await page.locator(".sidebar [data-page='engines']").click();
    await page.locator("[data-prepare-engine='MinerU']").click();
    await page.locator("#wizardStart").click();
    await assertUniqueIds(page);
    await page.getByText("演示完成", { exact: true }).waitFor({ timeout: 5000 });
    await snap(page, "pdf-desktop-engine-manager-1280x800", { width: 1280, height: 800 });
    await page.locator("#wizardClose").click();
    await page.locator(".sidebar [data-page='settings']").click();
    await page.click("#savePrefs");
    await page.locator("#toast.show").waitFor();
    await page.close();
  });

  await check("PDF 桌面工作台：1280×800 / 900×900 窄窗口布局", async () => {
    for (const size of [{ width: 1280, height: 800 }, { width: 900, height: 900 }]) {
      const page = await openFile(browser, files.desktop, size);
      await page.click("#loadSamples");
      await snap(page, "pdf-desktop-" + size.width + "x" + size.height, size);
      await page.close();
    }
  });

  await check("Shopable Station：1440×900 / 1280×800 / 900×900 / 390×844 响应式截图", async () => {
    for (const size of [
      { width: 1440, height: 900 },
      { width: 1280, height: 800 },
      { width: 900, height: 900 },
      { width: 390, height: 844 }
    ]) {
      const page = await openFile(browser, files.station, size);
      await snap(page, "shopable-station-" + size.width + "x" + size.height, size);
      await page.close();
    }
  });

  await check("Shopable Station：成功、失败、取消、重试与 ZIP 下载", async () => {
    const page = await openFile(browser, files.station, { width: 1440, height: 900 });
    await page.click("#sampleFile");
    await page.selectOption("#outcome", "succeeded");
    await page.click("#startBtn");
    await page.locator(".status.processing").waitFor({ timeout: 4000 });
    await snap(page, "shopable-station-processing-1440x900", { width: 1440, height: 900 });
    await page.locator(".status.succeeded").waitFor({ timeout: 10000 });
    await snap(page, "shopable-station-success-1440x900", { width: 1440, height: 900 });
    await validateZip(Promise.all([
      page.waitForEvent("download"),
      page.click("#downloadBtn")
    ]).then(items => items[0]));

    await page.click("#startBtn");
    await page.locator("#cancelBtn").waitFor({ timeout: 3000 });
    await page.click("#cancelBtn");
    await page.locator(".status.canceled").waitFor();

    await page.selectOption("#outcome", "failed");
    await page.click("#startBtn");
    await page.locator(".status.failed").waitFor({ timeout: 10000 });
    await page.click("#retryBtn");
    await page.locator(".status.processing").waitFor({ timeout: 4000 });
    await page.locator(".status.failed").waitFor({ timeout: 10000 });
    await page.close();
  });

  await check("Shopable Station：登录门槛与历史记录演示", async () => {
    const page = await openFile(browser, files.station, { width: 1280, height: 800 });
    await page.click("#historyBtn");
    await page.locator("#modal").getByText("登录后查看历史记录").waitFor();
    await assertUniqueIds(page);
    await page.click("#historyLogin");
    await page.locator("#modal").getByText("登录 Shopable Station").waitFor();
    await assertUniqueIds(page);
    await page.click("#demoLogin");
    await page.locator("#avatarBtn").waitFor({ state: "visible" });
    await page.click("#historyBtn");
    await page.locator("#historyArea").waitFor({ state: "visible" });
    await assertUniqueIds(page);
    assert.ok(await page.locator("#historyList .history-item").count() >= 1);
    await page.close();
  });

  await check("原型安全边界：不调用网络、不读取 PDF 正文、不提交真实上传", async () => {
    const sources = {};
    for (const [name, file] of Object.entries(files)) {
      const html = await fs.readFile(file, "utf8");
      sources[name] = html;
      assert.ok(!html.includes("fetch("));
      assert.ok(!html.includes("XMLHttpRequest"));
      assert.ok(!html.includes("sendBeacon"));
      assert.ok(!html.includes("FormData("));
      assert.ok(!html.includes("FileReader"));
      assert.ok(!html.includes("readAsArrayBuffer"));
      assert.ok(!html.includes("readAsDataURL"));
      assert.ok(!html.includes(".arrayBuffer("));
      assert.ok(!html.includes(".text()"));
      assert.ok(html.includes("viewport"));
    }
    assert.ok(sources.desktop.includes("不上传"));
    assert.ok(sources.station.includes("不上传"));
    assert.ok(sources.platform.includes("演示数据"));
    assert.ok(sources.desktop.includes("f.name"));
    assert.ok(sources.desktop.includes("f.size"));
    assert.ok(sources.station.includes("f.name"));
    assert.ok(sources.station.includes("f.size"));
  });
} finally {
  await browser.close();
}

if (pageErrors.length) {
  record("浏览器运行时异常", "FAIL", pageErrors.join("\n"));
}

const passed = results.filter(item => item.status === "PASS").length;
const failed = results.filter(item => item.status === "FAIL").length;
const lines = [
  "# PDF → Markdown 交互预览 · 自动验收记录",
  "",
  "- 运行时间（UTC）： " + new Date().toISOString(),
  "- 浏览器： Chromium / Playwright",
  "- 视口： 1440×900、1280×800、900×900、390×844",
  "- 测试项： " + results.length,
  "- 通过： " + passed,
  "- 失败： " + failed,
  "- 页面运行时异常： " + pageErrors.length,
  "",
  "## 测试结果",
  "",
  "| 测试项 | 结果 | 备注 |",
  "|---|---|---|",
  ...results.map(item => "| " + item.name + " | " + item.status + " | " + item.detail.replace(/\|/g, "\\|").replace(/\n/g, " ") + " |"),
  "",
  "## 截图证据",
  "",
  ...screenshots.map(item => "- " + item.name + "（" + item.viewport + "）"),
  "",
  "## 解释",
  "",
  "- 页面使用静态演示数据；未连接真实转换引擎、上传服务、AuthService、CMS、支付或 Marketplace。",
  "- 选择本地 PDF 只读取文件名和字节数；不读取文件正文、不上传。",
  "- ZIP 下载是实际生成的演示 ZIP；内部 Markdown、manifest 和验收报告均明确标记 demo，不代表真实转换质量。",
  "- 本记录是自动化交互验收，不等于生产 UI、OpenDesk 真机 Runtime 或 Station 云端服务验收。"
];
await fs.writeFile(reportPath, lines.join("\n") + "\n", "utf8");
console.log(JSON.stringify({ passed, failed, pageErrors: pageErrors.length, screenshots: screenshots.length, reportPath }, null, 2));
if (failed > 0 || pageErrors.length > 0) process.exitCode = 1;
