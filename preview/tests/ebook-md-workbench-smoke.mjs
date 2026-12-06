import { chromium } from "playwright";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const htmlPath = path.join(root, "ebook-md-workbench.html");
const evidenceRoot = path.join(root, "evidence", "ebook-md-workbench");
const reportPath = path.join(root, "evidence", "ebook-md-workbench-smoke.md");
const tempRoot = await fs.mkdtemp(path.join(os.tmpdir(), "ebook-md-ui-"));
const results = [];
const pageErrors = [];
const consoleErrors = [];

async function check(name, fn) {
  try {
    await fn();
    results.push({ name, status: "PASS", detail: "" });
  } catch (error) {
    results.push({
      name,
      status: "FAIL",
      detail: String(error && error.stack ? error.stack : error).split("\n").slice(0, 5).join("\n")
    });
  }
}

async function screenshot(page, name) {
  await page.screenshot({ path: path.join(evidenceRoot, name + ".png"), fullPage: true });
}

await fs.mkdir(evidenceRoot, { recursive: true });
const browser = await chromium.launch({ headless: true });
let page;
try {
  page = await browser.newPage({ viewport: { width: 1440, height: 960 }, acceptDownloads: true });
  page.on("pageerror", error => pageErrors.push(error.message));
  page.on("console", message => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });
  await page.goto(pathToFileURL(htmlPath).href);
  await page.waitForLoadState("load");

  await check("初始界面加载且无重复 DOM ID", async () => {
    assert.equal(await page.title(), "ebook-md · 多格式电子书工作台");
    const duplicates = await page.evaluate(() => {
      const ids = Array.from(document.querySelectorAll("[id]")).map(node => node.id);
      return Array.from(new Set(ids.filter((id, index) => ids.indexOf(id) !== index)));
    });
    assert.deepEqual(duplicates, []);
    await screenshot(page, "empty-1440x960");
  });

  const fixtures = [
    { name: "sample.md", mimeType: "text/markdown", buffer: Buffer.from("# Book\n\n## Chapter\n\n\x60\x60\x60md\n## not a heading\n\x60\x60\x60\n\nBody text.\n", "utf8") },
    { name: "sample.epub", mimeType: "application/epub+zip", buffer: Buffer.from("PK\x03\x04fixture-epub") },
    { name: "sample.txt", mimeType: "text/plain", buffer: Buffer.from("第一章\n正文\n", "utf8") },
    { name: "sample.docx", mimeType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document", buffer: Buffer.from("PK\x03\x04fixture-docx") },
    { name: "sample.html", mimeType: "text/html", buffer: Buffer.from("<script>window.__ebookMdXss = true</script><p>HTML source</p>", "utf8") },
    { name: "sample.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\nfixture", "utf8") },
    { name: "sample.mobi", mimeType: "application/x-mobipocket-ebook", buffer: Buffer.from("MOBI fixture") },
    { name: "sample.fb2", mimeType: "application/xml", buffer: Buffer.from("<FictionBook/>") },
    { name: "sample.unknown", mimeType: "application/octet-stream", buffer: Buffer.from("unknown") }
  ];

  await check("多格式文件导入：MD/EPUB/TXT/DOCX/HTML/PDF/P2/未知格式均进入队列", async () => {
    await page.locator("#fileInput").setInputFiles(fixtures);
    await page.waitForFunction(() => document.querySelector("#fileCount").textContent.trim() === "9 个文件");
    assert.equal(await page.locator("#queue .file-row").count(), 9);
    await screenshot(page, "multi-format-queue-1440x960");
  });

  await check("Markdown 原始预览与标题候选", async () => {
    await page.locator(".file-row").filter({ hasText: "sample.md" }).click();
    await page.getByRole("button", { name: "原始预览" }).click();
    assert.match(await page.locator("#viewerContent").innerText(), /# Book/);
    await page.getByRole("button", { name: "章节大纲" }).click();
    const outline = await page.locator("#viewerContent").innerText();
    assert.match(outline, /H1\s+Book/);
    assert.match(outline, /H2\s+Chapter/);
    assert.doesNotMatch(outline, /not a heading/);
  });

  await check("HTML 以纯文本展示，不执行输入脚本", async () => {
    await page.locator(".file-row").filter({ hasText: "sample.html" }).click();
    await page.getByRole("button", { name: "原始预览" }).click();
    assert.match(await page.locator("#viewerContent").innerText(), /<script>/);
    assert.equal(await page.evaluate(() => window.__ebookMdXss), undefined);
  });

  await check("转换、修复和 Diff 不伪造结果", async () => {
    await page.getByRole("button", { name: "转换 Markdown" }).click();
    assert.match(await page.locator("#viewerContent").innerText(), /尚无真实转换结果/);
    await page.getByRole("button", { name: "修复 Markdown" }).click();
    assert.match(await page.locator("#viewerContent").innerText(), /尚未调用 Repair Engine/);
    await page.getByRole("button", { name: "Diff" }).click();
    assert.match(await page.locator("#viewerContent").innerText(), /尚无原始转换结果/);
    assert.equal(await page.locator("#createTask").isDisabled(), true);
    assert.equal(await page.locator("#cancelTask").isDisabled(), true);
    assert.equal(await page.locator("#retryTask").isDisabled(), true);
  });

  await check("PDF 分流保持独立 productId", async () => {
    await page.locator(".filter").filter({ hasText: "PDF 分流" }).click();
    assert.equal(await page.locator("#queue .file-row").count(), 1);
    await page.locator(".file-row").click();
    assert.equal(await page.locator("#detailProduct").innerText(), "pdf-to-markdown");
    assert.match(await page.locator("#viewerContent").innerText(), /独立 productId=pdf-to-markdown/);
  });

  await check("未知格式与未配置 P2 格式不会静默丢弃", async () => {
    await page.locator(".filter").filter({ hasText: "不支持/未配置" }).click();
    assert.equal(await page.locator("#queue .file-row").count(), 3);
    assert.match(await page.locator("#queue").innerText(), /sample\.mobi/);
    assert.match(await page.locator("#queue").innerText(), /sample\.unknown/);
  });

  await check("移除单个来源文件", async () => {
    await page.locator(".filter").filter({ hasText: "全部" }).click();
    const unknownRow = page.locator(".file-row").filter({ hasText: "sample.unknown" });
    await unknownRow.locator("button.remove").click();
    assert.equal(await page.locator("#fileCount").innerText(), "8 个文件");
  });

  await check("下载原始文件而不是伪造修复结果", async () => {
    await page.locator(".file-row").filter({ hasText: "sample.md" }).click();
    const downloadPromise = page.waitForEvent("download");
    await page.locator("#downloadSource").click();
    const download = await downloadPromise;
    assert.equal(download.suggestedFilename(), "sample.md");
  });

  await check("窄屏布局不产生页面级横向溢出", async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(100);
    const metrics = await page.evaluate(() => ({
      viewport: window.innerWidth,
      document: document.documentElement.scrollWidth
    }));
    assert.ok(metrics.document <= metrics.viewport, JSON.stringify(metrics));
    await screenshot(page, "multi-format-390x844");
  });

  await check("浏览器无未处理 pageerror / console error", async () => {
    assert.deepEqual(pageErrors, []);
    assert.deepEqual(consoleErrors, []);
  });
} finally {
  await browser.close();
  await fs.rm(tempRoot, { recursive: true, force: true });
}

const passed = results.filter(result => result.status === "PASS").length;
const failed = results.length - passed;
const report = [
  "# ebook-md 多格式工作台预览 Smoke Test",
  "",
  "- 页面：preview/ebook-md-workbench.html",
  "- 模式：浏览器本地交互预览；不执行转换、模型或云端上传",
  "- 测试项：" + results.length,
  "- 通过：" + passed,
  "- 失败：" + failed,
  "- pageerror：" + pageErrors.length,
  "- console error：" + consoleErrors.length,
  "",
  "| 测试 | 状态 | 说明 |",
  "|---|---|---|",
  ...results.map(result => "| " + result.name + " | " + result.status + " | " + result.detail.replace(/\|/g, "\\|").replace(/\n/g, " ") + " |"),
  "",
  "## 浏览器错误",
  "",
  ...pageErrors.map(error => "- pageerror: " + error),
  ...consoleErrors.map(error => "- console: " + error),
  "",
  "## 证据边界",
  "",
  "这些测试只证明浏览器侧的文件选择、格式候选展示、队列交互、原文预览和诚实状态展示；不证明 Adapter、AI 修复、Validator、OpenDesk Runner 或 Station 云端执行已经实现。"
].join("\n");
await fs.writeFile(reportPath, report + "\n", "utf8");
console.log(report);
if (failed || pageErrors.length || consoleErrors.length) process.exitCode = 1;
