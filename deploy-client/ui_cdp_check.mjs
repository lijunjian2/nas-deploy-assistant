import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const build = path.join(here, 'ui_check_build');
const edgePath = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const port = 9333;
const userDir = fs.mkdtempSync(path.join(os.tmpdir(), 'edge-ui-'));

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

await send('Page.enable');
await send('Runtime.enable');
const mock = fs.readFileSync(path.join(build, 'mock.js'), 'utf8');
await send('Page.addScriptToEvaluateOnNewDocument', { source: mock });

const htmlUrl = pathToFileURL(path.join(build, 'ui_preview.html')).href;
events.length = 0;
await send('Page.navigate', { url: htmlUrl });
for (let i = 0; i < 100 && !events.includes('Page.loadEventFired'); i++) await sleep(100);
await sleep(300);

const assertSrc = fs.readFileSync(path.join(build, 'assert.js'), 'utf8');
const res = await send('Runtime.evaluate', { expression: assertSrc, awaitPromise: true, returnByValue: true });
if (res.exceptionDetails) {
  console.error('断言脚本异常：', JSON.stringify(res.exceptionDetails).slice(0, 1200));
  proc.kill();
  process.exit(2);
}
const data = JSON.parse(res.result.value);
let failed = 0;
for (const a of data.assertions) {
  console.log((a.ok ? 'PASS ' : 'FAIL ') + a.name + (a.extra ? ' | ' + a.extra : ''));
  if (!a.ok) failed++;
}
console.log('调用记录：', data.calls.join(', '));
console.log(`总计 ${data.assertions.length} 项，失败 ${failed} 项`);

ws.close();
proc.kill();
try { fs.rmSync(userDir, { recursive: true, force: true }); } catch {}
process.exit(failed ? 1 : 0);
