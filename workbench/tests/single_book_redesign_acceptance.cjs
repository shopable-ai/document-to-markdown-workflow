'use strict';

// Run against candidate assets only. No request reaches a workbench backend.
// NODE_PATH may point to an existing installation of Playwright.
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const {once} = require('node:events');
const fs = require('node:fs/promises');
const http = require('node:http');
const path = require('node:path');
const {chromium} = require('playwright');
const {expect} = require('playwright/test');

const root = path.resolve(__dirname, '../..');
const audit = path.join(root, '.audit/2026-12-05-single-book-ui');
const evidence = path.resolve(process.env.UI_EVIDENCE_DIR || path.join(audit, 'accessibility'));
const assetDir = path.resolve(process.env.UI_ASSETS_DIR || path.join(root, 'workbench/single-book-candidate'));
const assets = {'/':'index.html', '/single-book.css':'single-book.css', '/single-book.js':'single-book.js'};
const mime = {'/':'text/html', '/single-book.css':'text/css', '/single-book.js':'text/javascript'};
const name = '城市河流与居民生活考察笔记——'.repeat(6) + '附图及索引.pdf';
const output = '/本机测试/' + '资料归档与阅读摘录/'.repeat(12) + '保存位置';
const source = '/本机测试/电子书与参考资料/' + name;
const runRoot = output + '/' + name.slice(0, -4);
const record = {assetDir, scope:'Chromium on isolated loopback; intercepted API, no native dialogs or VoiceOver.',
  zoom:'200% reflow simulation only: 640x450 CSS viewport, 2 device pixels per CSS px compared with 1280x900 at DPR 1. No native browser zoom.',
  checks:[], requests:[], unexpected:[], browserErrors:[], assets:{}};
let browser, server;
const terminalSignals = {SIGINT:130, SIGTERM:143};
for (const [signal, code] of Object.entries(terminalSignals)) process.once(signal, () => {
  process.exitCode = code;
  void browser?.close().catch(() => {});
});

async function check(label, execute) {
  const item = {label, status:'failed'};
  record.checks.push(item);
  try { await execute(item); item.status = 'passed'; }
  catch (error) { item.error = String(error); }
  console.log(item.status, label, item.error?.split('\n')[0] || '');
}

async function main() {
  await fs.mkdir(evidence, {recursive:true});
  const historical = JSON.parse(await fs.readFile(path.join(audit, 'historical-104.json')));
  assert.equal(historical.status, 'needs-review');
  assert.equal(historical.completed_pages, 104);
  const review = {...historical, source, output_root:output, run_root:runRoot,
    validation_report_path:runRoot + '/reports/validation-result.json'};
  const running = {...review, status:'running', backend_status:'running', phase:'page-processing',
    elapsed_seconds:133, progress_freshness:'recent', completed_pages:42, active_pages:[43,44,46],
    validation_status:'not-run', review_pages:[], can_cancel:true, can_resume:false, can_open_report:false};
  const stopped = {...running, status:'cancelled', backend_status:'cancelled', can_cancel:false, can_resume:true};
  const preflight = {source, total_pages:104, source_sha256:review.source_sha256, run_root:runRoot, token:'controlled'};
  const content = {};
  for (const [url, file] of Object.entries(assets)) {
    content[url] = await fs.readFile(path.join(assetDir, file));
    record.assets[file] = createHash('sha256').update(content[url]).digest('hex');
  }
  assert.ok(content['/'].includes(Buffer.from('id="setup-stage"')) &&
    content['/'].includes(Buffer.from('id="confirmation-stage"')) &&
    content['/'].includes(Buffer.from('id="tracking-stage"')) &&
    ['setup-stage','confirmation-stage','tracking-stage'].every(id=>content['/single-book.js'].includes(Buffer.from(id))),
    'Candidate stage markup and scripts are not ready.');
  server = http.createServer((req, res) => {
    if (req.method !== 'GET' || !Object.hasOwn(content, req.url)) return res.writeHead(404).end();
    res.writeHead(200, {'Content-Type':mime[req.url] + '; charset=utf-8', 'Cache-Control':'no-store'}).end(content[req.url]);
  }).listen(0, '127.0.0.1');
  await once(server, 'listening');
  const origin = 'http://127.0.0.1:' + server.address().port;
  browser = await chromium.launch({executablePath:process.env.CHROME_BIN ||
    (process.platform === 'darwin' ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : undefined)});
  record.browser = browser.version();
  let task = null;
  async function session(scale = 1) {
    const context = await browser.newContext({viewport:{width:1280 / scale,height:900 / scale}, deviceScaleFactor:scale});
    const page = await context.newPage();
    page.setDefaultTimeout(2500);
    page.on('pageerror', error => record.browserErrors.push(error.stack || String(error)));
    await page.route('**/*', async route => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin === origin && (Object.hasOwn(content, url.pathname) || url.pathname === '/favicon.ico')) return route.continue();
      const catalog = {'/api/info':{default_output_root:output,pdf_import:true}, '/api/status':{task},
        '/api/pick/source':{path:source}, '/api/pick/output':{path:output}, '/api/preflight':{preflight}, '/api/open':{}};
      if (url.origin !== origin || !(Object.hasOwn(catalog, url.pathname) ||
        ['/api/start','/api/cancel','/api/resume'].includes(url.pathname))) {
        record.unexpected.push(req.url());
        return route.abort();
      }
      if (!['/api/info','/api/status'].includes(url.pathname))
        record.requests.push({endpoint:url.pathname, method:req.method(), body:req.postDataJSON()});
      if (url.pathname === '/api/start' || url.pathname === '/api/resume') task = running;
      if (url.pathname === '/api/cancel') task = stopped;
      return route.fulfill({json:catalog[url.pathname] || {task}});
    });
    return page;
  }
  const page = await session();
  const runtimeReady = page.goto(origin).then(() => expect(page.locator('#output')).toHaveValue(output,{timeout:2500}));
  await runtimeReady;
  const l = (id, p = page) => p.locator('#' + id);
  const shown = async (id, p = page) => expect(l(id,p)).toBeVisible({timeout:1800});
  const hidden = async (id, p = page) => expect(l(id,p)).toBeHidden({timeout:1800});
  const focused = async (target) => expect(target).toBeFocused({timeout:1600});
  async function load(p, state) {
    task = state;
    await p.goto(origin);
    if (state) {
      await expect(l('book',p)).toHaveText(path.basename(state.source),{timeout:2500});
      await shown('tracking-stage',p);
    } else await expect(l('output',p)).toHaveValue(output,{timeout:2500});
  }

  async function capture(p, key) {
    await p.screenshot({path:path.join(evidence,key + '.png'),fullPage:true});
    const tree = await p.locator('body').ariaSnapshot();
    await fs.writeFile(path.join(evidence,key + '.aria.txt'),tree + '\n');
    return tree;
  }
  async function confirm(p) {
    await l('pick-source',p).click();
    await l('submit',p).click();
    await shown('confirmation-stage',p);
    await expect(l('planned-folder',p)).toHaveText(runRoot);
  }
  async function layout(p, ids, textIds = []) {
    const view = await p.evaluate(({ids,textIds}) => {
      const root = document.documentElement;
      const bounds = rect => ({left:rect.left,right:rect.right,top:rect.top,bottom:rect.bottom,width:rect.width,height:rect.height});
      return {width:root.clientWidth, scrollWidth:root.scrollWidth, height:innerHeight, dpr:devicePixelRatio,
        controls:ids.map(id => { const el = document.getElementById(id); return {id,bounds:bounds(el.getBoundingClientRect())}; }),
        text:textIds.map(id => {
          const el = document.getElementById(id), range = document.createRange(); range.selectNodeContents(el);
          const r = range.getBoundingClientRect();
          const clipped = [];
          for (let parent = el; parent; parent = parent.parentElement) {
            const style = getComputedStyle(parent), box = parent.getBoundingClientRect();
            if ((['hidden','clip','auto','scroll'].includes(style.overflowX) && (r.left < box.left - 1 || r.right > box.right + 1)) ||
              (['hidden','clip','auto','scroll'].includes(style.overflowY) && (r.top < box.top - 1 || r.bottom > box.bottom + 1)))
              clipped.push(parent.id || parent.tagName);
          }
          return {id,text:el.textContent,bounds:bounds(r),clipped};
        })};
    },{ids,textIds});
    return view;
  }
  function assertLayout(view, inFirstViewport) {
    assert.ok(view.scrollWidth <= view.width, 'Page has horizontal overflow');
    for (const {id,bounds:b} of [...view.controls,...view.text])
      assert.ok(b.width > 0 && b.height > 0 && b.left >= -1 && b.right <= view.width + 1, id + ' outside width or invisible');
    for (const {id,clipped} of view.text) assert.deepEqual(clipped,[],id + ' has clipped text');
    for (const c of view.controls.filter(c => inFirstViewport.includes(c.id)))
      assert.ok(c.bounds.top >= 0 && c.bounds.bottom <= view.height,c.id + ' is below initial viewport');
  }
  async function layoutSeries(p,label,width) {
    await check('H7 ' + label + ' empty', async item => {
      await load(p,null);
      item.layout = await layout(p,['pick-source','output','pick-output']);
      await capture(p,label+'-empty');
      assertLayout(item.layout,label === '200pct-sim' ? ['pick-source'] : ['pick-source','output']);
      // 200% reflow allows vertical scrolling. Check that the full control is reachable.
      await l('output',p).scrollIntoViewIfNeeded();
      await expect(l('output',p)).toBeInViewport({ratio:1});
      assert.equal(item.layout.dpr,label === '200pct-sim' ? 2 : 1);
    });
    await check('H7 ' + label + ' confirmation long title and folder', async item => {
      await load(p,null);
      await confirm(p);
      await expect(l('confirm-book',p)).toHaveText(name);
      item.layout = await layout(p,['submit','planned-folder'],['confirm-book','planned-folder']);
      await capture(p,label+'-confirm');
      assertLayout(item.layout,[]);
      assert.equal(item.layout.width,width);
      assert.match(await l('source-pages',p).innerText(),/全书\s*104\s*页/);
    });
    await check('H7 ' + label + ' review long title and paths', async item => {
      await load(p,review);
      await shown('report',p);
      await hidden('markdown',p);
      if (!(await l('result-paths',p).evaluate(el => el.open))) await l('result-paths',p).locator('summary').click();
      await expect(l('actual-folder',p)).toHaveText(runRoot);
      await expect(l('actual-report',p)).toHaveText(review.validation_report_path);
      item.layout = await layout(p,['report','badge'],['book','actual-folder','actual-report']);
      await capture(p,label+'-review');
      assertLayout(item.layout,[]);
      assert.match(await l('badge',p).innerText(),/复核/);
    });
  }
  await check('H6 keyboard setup, submission, modal dismissal, stop and resume', async item => {
    await load(page,null);
    item.focus = [];
    async function tabTo(target, limit=14) {
      for (let i=0;i<limit;i++) {
        await page.keyboard.press('Tab');
        item.focus.push(await page.evaluate(() => document.activeElement.id || document.activeElement.textContent.trim()));
        if (await target.evaluate(el => el === document.activeElement)) return;
      }
      await focused(target);
    }
    await tabTo(l('pick-source'));
    assert.ok(!item.focus.includes('source'),'File picker should precede manual path in Tab order');
    await page.keyboard.press('Enter');
    await focused(l('source'));
    await tabTo(l('output'));
    await page.keyboard.press('Tab');
    await focused(l('pick-output'));
    await page.keyboard.press('Enter');
    await focused(l('output'));
    await tabTo(l('submit'));
    await page.keyboard.press('Enter');
    await shown('confirmation-stage');
    await expect(l('planned-folder')).toHaveText(runRoot);
    await expect.poll(async () => page.evaluate(() => {
      const target = document.activeElement;
      return target && target !== document.body && Boolean(target.getClientRects().length);
    })).toBe(true);
    if (!(await l('submit').evaluate(el=>el===document.activeElement))) await tabTo(l('submit'));
    await page.keyboard.press('Enter');
    await shown('tracking-stage');
    if (!(await l('cancel').evaluate(el=>el===document.activeElement))) {
      assert.ok(await l('tracking-stage').evaluate(el=>el.contains(document.activeElement)),
        'Focus should transition to tracking or a control inside it');
      await tabTo(l('cancel'));
    }
    const count = () => record.requests.filter(r=>r.endpoint==='/api/cancel').length;
    const before = count();
    for (const action of ['Escape','Enter']) {
      await page.keyboard.press('Enter');
      const dialog = page.getByRole('dialog',{name:/停止.*转换/});
      await expect(dialog).toBeVisible();
      await focused(dialog.getByRole('button',{name:'返回'}));
      assert.match(await dialog.getAttribute('aria-describedby'),/stop-copy/);
      await capture(page,'stop-dialog-' + action);
      const back = dialog.getByRole('button',{name:'返回'});
      let returned = false;
      for (const key of ['Shift+Tab','Tab','Tab','Tab']) {
        await page.keyboard.press(key);
        const state = await page.evaluate(() => ({
          active:document.activeElement.id || document.activeElement.tagName,
          safe:document.activeElement === document.body ||
            document.querySelector('dialog[open]').contains(document.activeElement)
        }));
        (item.modalFocus ||= []).push({key,...state});
        assert.ok(state.safe,'Modal leaked focus behind dialog');
        if (key === 'Tab' && await back.evaluate(el=>el === document.activeElement)) { returned = true; break; }
      }
      assert.ok(returned,'Keyboard focus did not cycle back to 返回');
      await page.keyboard.press(action);
      await expect(dialog).toBeHidden();
      await focused(l('cancel'));
      assert.equal(count(),before);
    }
    await page.keyboard.press('Enter');
    await page.keyboard.press('Tab');
    await focused(l('confirm-stop'));
    await page.keyboard.press('Enter');
    await focused(l('resume'));
    await page.keyboard.press('Enter');
    await focused(l('cancel'));
    assert.equal(count(),before+1);
    assert.deepEqual(record.requests.findLast(r=>r.endpoint==='/api/cancel').body,
      {run_id:review.run_id,...(running.attempt ? {attempt:running.attempt} : {})});
    assert.deepEqual(record.requests.findLast(r=>r.endpoint==='/api/resume').body,{run_id:review.run_id});
  });

  await check('H5 a stop confirmation closes when the book or attempt changes', async item => {
    const next = {...running, run_id:'other-run', source:'/测试/另一本.pdf'};
    const retried = {...running, attempt:new Date(Date.parse(running.attempt) + 3600_000).toISOString()};
    const count = () => record.requests.filter(r=>r.endpoint === '/api/cancel').length;
    const before = count();
    for (const replacement of [next, retried]) {
      await load(page, running);
      await l('cancel').click();
      await expect(l('stop-book')).toHaveText(name);
      task = replacement;
      await hidden('stop-dialog');
      await focused(l('tracking-title'));
      await expect(l('action-message')).toContainText('任务状态已变化');
      assert.equal(count(), before);
    }
    item.cancelRequests = count() - before;
  });

  await check('H1/H6 a start field error returns to its visible input with focus', async item => {
    await page.route('**/api/start', route => route.fulfill({status:400,json:{error:{
      code:'invalid_output',message:'请选择另一个可写的文件夹。',
    }}}));
    try {
      await load(page, null);
      await confirm(page);
      await l('submit').click();
      await focused(l('output'));
      await hidden('confirmation-stage');
      await expect(l('output-error')).toBeVisible();
      await expect(l('output')).toHaveAttribute('aria-invalid','true');
      await expect(l('submit')).toHaveText('检查保存位置');
      item.snapshot = await capture(page,'recovery-output-error');
    } finally { await page.unroute('**/api/start'); }
  });

  await check('H5 a stale result refreshes in the same tab', async item => {
    const passed = {...review, status:'completed', validation_status:'passed', can_open_markdown:true,
      markdown_path:runRoot + '/index.md'};
    await load(page, passed);
    await shown('markdown');
    const next = {...running, run_id:'other-run', source:'/测试/另一任务.pdf'};
    await page.route('**/api/open', async route => {
      task = next;
      await route.fulfill({status:404,json:{error:{code:'unknown_task',message:'请刷新状态。'}}});
    });
    try {
      await l('markdown').click();
      await expect(l('book')).toHaveText('另一任务.pdf');
      await hidden('markdown');
      await expect(l('action-message')).toContainText('已重新查询');
      await focused(l('tracking-title'));
      item.snapshot = await capture(page,'recovery-stale-result');
    } finally { await page.unroute('**/api/open'); }
  });

  await check('H1 320×640 keeps file and folder actions in the first viewport', async item => {
    await page.setViewportSize({width:320,height:640});
    try {
      await load(page, null);
      item.layout = await layout(page,['pick-source','output','pick-output','submit']);
      assertLayout(item.layout,['pick-source','output','pick-output','submit']);
      await capture(page,'first-viewport-long-folder');
    } finally { await page.setViewportSize({width:1280,height:900}); }
  });

  await check('H4 all historical review pages and report target (controlled replay)', async item => {
    await load(page,historical);
    await shown('report');
    await hidden('markdown');
    await l('review-pages').locator('summary').click();
    await shown('review-list');
    item.reviewText = await l('review-list').innerText();
    await capture(page,'review-expanded');
    const pages = [...item.reviewText.matchAll(/(\d+)(?:\s*[–—-]\s*(\d+))?/g)].flatMap(match => {
      const first = Number(match[1]), last = Number(match[2] || match[1]);
      assert.ok(last >= first && last <= review.total_pages, 'Invalid review range');
      return Array.from({length:last-first+1},(_,i)=>first+i);
    });
    assert.deepEqual(pages,review.review_pages);
    await l('report').click();
    await expect.poll(() => record.requests.findLast(r=>r.endpoint==='/api/open')?.body)
      .toEqual({kind:'report', run_id:review.run_id});
  });

  await check('H6 Chromium accessible tree and semantic progress', async item => {
    await load(page,null);
    item.empty = await capture(page,'aria-empty');
    for (const name of [/PDF/, /保存/]) await expect(page.getByRole('textbox',{name}).first()).toBeVisible();
    assert.match(item.empty,/main:/);
    await load(page,running);
    const progress = page.getByRole('progressbar',{name:'页处理进度'});
    await expect(progress).toHaveAttribute('value','42');
    await expect(progress).toHaveAttribute('max','104');
    await expect(page.getByRole('status',{name:'转换状态'})).toHaveAttribute('aria-atomic','true');
    item.running = await capture(page,'aria-running');
    assert.match(item.running,/progressbar "页处理进度"/);
    assert.match(item.running,/status "转换状态"/);
  });

  for (const width of [320,390,800,1280]) {
    await page.setViewportSize({width,height:900});
    await layoutSeries(page,width+'px',width);
  }
  const zoom = await session(2);
  await layoutSeries(zoom,'200pct-sim',640);

  await check('H7 contrast, visible keyboard focus and reduced motion', async item => {
    await load(page,null);
    for (let i=0;i<8;i++) {
      await page.keyboard.press('Tab');
      if (await l('pick-source').evaluate(el=>el === document.activeElement)) break;
    }
    await focused(l('pick-source'));
    const focusSelector = await page.evaluate(() => document.activeElement.id);
    assert.ok(focusSelector,'No identified keyboard focus');
    item.focus = await page.evaluate(() => {
      const target = document.activeElement;
      const candidates = [target,...[target.parentElement,target.parentElement.parentElement].filter(Boolean)];
      return candidates.map(el=>({id:el.id,focusVisible:el.matches(':focus-visible'),outline:getComputedStyle(el).outlineStyle,
        width:parseFloat(getComputedStyle(el).outlineWidth),color:getComputedStyle(el).outlineColor,
        surroundings:getComputedStyle(el.parentElement).backgroundColor,shadow:getComputedStyle(el).boxShadow}));
    });
    await capture(page,'keyboard-focus');
    function rgb(css) {
      const match = css.match(/^rgba?\(([^)]+)\)$/);
      assert.ok(match, 'Unsupported computed color ' + css);
      const channels = match[1].split(',').map(Number);
      return channels.length===3 ? [...channels,1] : channels;
    }
    function composite(front, back) {
      return front.slice(0,3).map((v,i)=>v*front[3]+back[i]*(1-front[3])).concat(1);
    }
    function ratio(a,b) {
      const lum = color => color.slice(0,3).map(v=>v/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4)
        .reduce((sum,v,i)=>sum+v*[0.2126,0.7152,0.0722][i],0);
      const values = [lum(a),lum(b)].sort((x,y)=>y-x);
      return (values[0]+0.05)/(values[1]+0.05);
    }
    async function colors(ids) {
      return page.evaluate(ids => ids.map(id => {
        const node = document.getElementById(id);
        const colors = [];
        const images = [];
        for (let el=node;el;el=el.parentElement) {
          const style = getComputedStyle(el);
          colors.push(style.backgroundColor);
          if (style.backgroundImage !== 'none') images.push(style.backgroundImage);
        }
        const style=getComputedStyle(node);
        return {id,text:style.color,background:colors,images,border:style.borderTopColor,borderWidth:parseFloat(style.borderTopWidth)};
      }),ids);
    }
    const samples = await colors(['source','output','pick-source','submit','output-hint',focusSelector]);
    await load(page,review);
    samples.push(...await colors(['badge','report','next-step','book']));
    const background = layers => layers.slice().reverse().map(rgb).reduce((base,layer)=>composite(layer,base),[255,255,255,1]);
    item.textContrast = samples.map(({id,text,background:layers,images})=>{
      const base = background(layers);
      return {id,ratio:ratio(composite(rgb(text),base),base),images};
    });
    item.controlContrast = samples.filter(s=>['source','output','pick-source','submit','report'].includes(s.id))
      .map(s=>{
        const outside=background(s.background.slice(1)), fill=background(s.background);
        return {id:s.id,ratio:Math.max(ratio(fill,outside),s.borderWidth>0?ratio(composite(rgb(s.border),outside),outside):0)};
      });
    const focusBase = background(samples.find(s=>s.id===focusSelector).background.slice(2));
    item.focusContrast = item.focus.filter(f=>f.outline!=='none'&&f.width>=1).map(f=>ratio(composite(rgb(f.color),focusBase),focusBase));
    const motion = async (preference) => {
      await page.emulateMedia({reducedMotion:preference});
      return page.evaluate(() => {
        const ms = entry=>parseFloat(entry)*(entry.endsWith('ms')?1:1000);
        return {reduce:matchMedia('(prefers-reduced-motion: reduce)').matches,
          active:document.getAnimations().filter(a=>a.playState==='running').length,
          durations:[...document.querySelectorAll('main *, dialog *')].filter(el=>el.getClientRects().length)
            .flatMap(el=>{const s=getComputedStyle(el);return [...s.animationDuration.split(', '),...s.transitionDuration.split(', ')].map(ms);})
            .filter(v=>v>0)};
      });
    };
    item.motion = {normal:await motion('no-preference'), reduced:await motion('reduce')};
    const issues = [];
    for (const sample of item.textContrast) if (!sample.images.length && sample.ratio<4.5) issues.push(sample);
    for (const sample of item.controlContrast) if (sample.ratio<3) issues.push(sample);
    for (const sample of item.textContrast) if (sample.images.length) issues.push({id:sample.id,reason:'background image requires visual/pixel contrast measurement'});
    if (!item.focus.some(f=>f.focusVisible) || !item.focusContrast.some(value=>value>=3)) issues.push('Missing measurable keyboard focus contrast');
    if (!item.motion.reduced.reduce || item.motion.reduced.active || item.motion.reduced.durations.some(v=>v>1)) issues.push('Motion present under reduced preference');
    assert.deepEqual(issues,[]);
  });
  assert.deepEqual(record.unexpected,[]);
  assert.deepEqual(record.browserErrors,[]);
  if (record.checks.some(c=>c.status==='failed')) process.exitCode ||= 1;
}

(async () => {
  try { await main(); }
  catch (error) { record.error = error.stack || String(error); console.error(record.error); process.exitCode ||= 1; }
  finally {
    try { await browser?.close(); }
    finally {
      if (server?.listening) await new Promise(resolve=>server.close(resolve));
      await fs.writeFile(path.join(evidence,'checks.json'), JSON.stringify(record,null,2)+'\n');
    }
  }
})();
