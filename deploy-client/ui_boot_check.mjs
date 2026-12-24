// 真实启动时序检查：pywebview 的 window.pywebview 在页面加载完成后才注入（并派发 pywebviewready）。
// 本脚本先不带任何 mock 加载界面（模拟真实桌面端：页面脚本执行时 window.pywebview 尚不存在），
// 再把 mock 桥接注入并派发 pywebviewready，验证界面各模块能自动完成初始化并把 21 个内置精选显示出来。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const build = path.join(here, 'ui_check_build');
const edgePath = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const port = 9334;
const userDir = fs.mkdtempSync(path.join(os.tmpdir(), 'edge-boot-'));

const proc = spawn(edgePath, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--disable-extensions', `--remote-debugging-port=${port}`, `--user-data-dir=${userDir}`,
  '--window-size=1080,820', 'about:blank',
], { stdio: 'ignore' });

const sleep = ms => new Promise(r => setTimeout(r, ms));

async function getTarget() {
  for (let i = 0; i < 50; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`);
      const list = await res.json();
      const page = list.find(t => t.type === 'page');
      if (page) return page;
    } catch {}
    await sleep(200);
  }
  throw new Error('无法连接 Edge 调试端口');
}

const target = await getTarget();
const ws = new WebSocket(target.webSocketDebuggerUrl);
let nextId = 1;
const pending = new Map();
const events = [];
ws.addEventListener('message', ev => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) reject(new Error(JSON.stringify(msg.error)));
    else resolve(msg.result);
  } else if (msg.method) {
    events.push(msg.method);
  }
});
await new Promise((resolve, reject) => {
  ws.addEventListener('open', resolve, { once: true });
  ws.addEventListener('error', reject, { once: true });
});
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = nextId++;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params }));
});
const evaluate = async (expression) => {
  const res = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: false });
  if (res.exceptionDetails) throw new Error('页面脚本异常：' + JSON.stringify(res.exceptionDetails).slice(0, 400));
  return res.result.value;
};

await send('Page.enable');
await send('Runtime.enable');

// 不注入 mock：页面启动时 window.pywebview 不存在，与真实 pywebview 桌面端一致
const htmlUrl = pathToFileURL(path.join(build, 'ui_preview.html')).href;
events.length = 0;
await send('Page.navigate', { url: htmlUrl });
for (let i = 0; i < 100 && !events.includes('Page.loadEventFired'); i++) await sleep(100);
await sleep(700);

const results = [];
const ok = (name, pass, extra = '') => results.push({ name, pass: !!pass, extra: String(extra || '') });

const before = JSON.parse(await evaluate(`JSON.stringify({
  api: typeof window.pywebview,
  storeItems: (typeof Store !== 'undefined') ? Store.items.length : -1,
  catOptions: (document.getElementById('storeCategory') || { options: [] }).options.length,
  hubIdx: (typeof Hub !== 'undefined' && Hub.idx) ? Hub.idx.ready : null,
  errs: window.__uiErrors || [],
  deployLen: (document.getElementById('deployCode') || { value: '' }).value.length
})`));
ok('桥接未注入时页面正常加载且无报错（初始化在等桥接就绪，不再中断）',
  before.api === 'undefined' && before.errs.length === 0, JSON.stringify(before));
ok('桥接未注入时不会抢跑初始化', before.storeItems === -1 || before.storeItems === 0, before.storeItems);
ok('桥接未注入时尚未展示列表（等就绪后再加载）', before.catOptions === 0, before.catOptions);

// 注入桥接并派发 pywebviewready（与 pywebview finish.js 的行为一致）
const mock = fs.readFileSync(path.join(build, 'mock.js'), 'utf8');
await evaluate(mock + '\n;true');
await sleep(100);
await evaluate(`window.dispatchEvent(new CustomEvent('pywebviewready')); true`);
await sleep(2500);

const after = JSON.parse(await evaluate(`JSON.stringify({
  api: typeof window.pywebview,
  storeItems: (typeof Store !== 'undefined') ? Store.items.length : -1,
  catOptions: (document.getElementById('storeCategory') || { options: [] }).options.length,
  catValue: (document.getElementById('storeCategory') || {}).value,
  cards: document.querySelectorAll('#appList .app-card').length,
  storeCount: (document.getElementById('storeCount') || {}).textContent,
  detail: (document.querySelector('#appDetail h3') || {}).textContent || '',
  hubCatOptions: (document.getElementById('hubCategory') || { options: [] }).options.length,
  hubReady: (typeof Hub !== 'undefined' && Hub.idx) ? Hub.idx.ready : null,
  calls: (window.__calls || []).map(c => c.fn),
  deployLen: (document.getElementById('deployCode') || { value: '' }).value.length,
  errs: window.__uiErrors || []
})`));
ok('注入桥接并派发 pywebviewready 后商店自动初始化', after.storeItems === 21, after.storeItems + ' / ' + after.storeCount);
ok('内置精选 21 个项目全部显示在列表中', after.cards === 21 && after.storeCount.includes('共 21 个 Docker 项目'), after.cards + ' | ' + after.storeCount);
ok('默认选中「分类：全部」且分类下拉已填充', after.catOptions === 7 && after.catValue === '全部', after.catOptions + '|' + after.catValue);
ok('自动选中第一个项目并显示详情', after.detail.includes('Jellyfin'), after.detail);
ok('自动调用 store_catalog 与 store_sync', after.calls.includes('store_catalog') && after.calls.includes('store_sync'),
  after.calls.slice(0, 8).join(','));
ok('部署代码已自动填入', after.deployLen > 0, after.deployLen);
ok('Docker Hub 商店分类下拉随之填充（Hub.init 已运行）', after.hubCatOptions === 7, after.hubCatOptions);

// 模拟后台索引同步完成，验证 Docker Hub 商店自动进入「全部镜像列表」
await evaluate(`(() => {
  const mk = (id, repo, tagline, official, pulls, stars) => ({id, name: repo, repo, image: repo, tag: 'latest', category: '镜像目录',
    port: 0, ports: [], volumes: [], env: {}, tagline, intro: tagline, highlights: [], official, pulls, stars,
    updated: '2026-12-01', readiness: 'tcp', builtin: false, source: 'mirror_catalog'});
  window.__idxRows = [mk('hubs-nginx', 'nginx', 'Official Nginx web server', true, 20000000000, 20000),
    mk('hubs-redis', 'redis', 'Official Redis', true, 12000000000, 12000)];
  window.__idxState = {ok: true, ready: true, syncing: false, stale: false, phase: 'done', loaded: 2, total: 2,
    pages_done: 1, pages_total: 1, percent: 100, updated_at: '2026-12-25 00:40', count: 2, available_total: 2,
    missing_pages: 0, hosts: ['1ms.run'], error: ''};
  if (typeof Hub !== 'undefined' && Hub.onOpen) Hub.onOpen();
  return true;
})()`);
await sleep(1500);
const hub = JSON.parse(await evaluate(`JSON.stringify({
  ready: (typeof Hub !== 'undefined' && Hub.idx) ? Hub.idx.ready : null,
  total: (typeof Hub !== 'undefined' && Hub.idx) ? Hub.idx.total : null,
  count: (document.getElementById('hubCount') || {}).textContent,
  cards: document.querySelectorAll('#hubList .app-card').length,
  repos: (typeof Hub !== 'undefined' && Hub.idx && Hub.idx.items) ? Hub.idx.items.map(x => x.repo) : [],
  page: (typeof Hub !== 'undefined' && Hub.idx) ? Hub.idx.page : null
})`));
ok('Docker Hub 商店索引就绪后自动切到全部镜像列表', hub.ready === true && String(hub.count).includes('全部镜像列表：共 2 个镜像'),
  JSON.stringify(hub));
// 列表会额外保留先前选中的项目（hubs-alist），所以卡片数 ≥ 索引条数，且索引里的两个镜像都在列表中
ok('全部镜像列表已显示本机索引镜像', hub.repos.length === 2 && hub.repos[0] === 'nginx' && hub.repos[1] === 'redis' && hub.cards >= 2,
  hub.cards + ' 张卡片 | ' + hub.repos.join(','));
ok('全流程无界面初始化异常', after.errs.length === 0, after.errs.join(' | '));

let failed = 0;
for (const r of results) {
  console.log((r.pass ? 'PASS ' : 'FAIL ') + r.name + (r.extra ? ' | ' + r.extra : ''));
  if (!r.pass) failed++;
}
console.log(`总计 ${results.length} 项，失败 ${failed} 项`);

ws.close();
proc.kill();
try { fs.rmSync(userDir, { recursive: true, force: true }); } catch {}
process.exit(failed ? 1 : 0);
