// Screenshot demo.html states with headless Edge/Chrome over CDP (real time, so WebGL frames land).
// usage: node shoot.mjs <baseUrl> <outDir> [name=query ...]
//   node shoot.mjs http://127.0.0.1:8765/web/roast3d/demo.html ../screens early=t=0.08 mid=t=0.4
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [base, outDir, ...jobs] = process.argv.slice(2);
const browsers = [
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
];
const exe = process.env.BROWSER || browsers.find(existsSync);
const port = 9333 + Math.floor(Math.random() * 500);
const prof = mkdtempSync(join(tmpdir(), 'r3dshot-'));
const proc = spawn(exe, ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${prof}`,
  '--hide-scrollbars', '--window-size=1600,900', '--enable-unsafe-swiftshader', 'about:blank'], { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));

let wsUrl;
for (let i = 0; i < 50 && !wsUrl; i++) {
  await sleep(200);
  try { const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); wsUrl = l.find(t => t.type === 'page')?.webSocketDebuggerUrl; } catch {}
}
const ws = new WebSocket(wsUrl);
await new Promise(r => ws.addEventListener('open', r));
let id = 0; const pend = new Map();
ws.addEventListener('message', e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } else if (m.method === 'Runtime.consoleAPICalled' || m.method === 'Runtime.exceptionThrown') console.log('[page]', JSON.stringify(m.params).slice(0, 300)); });
const cmd = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
await cmd('Runtime.enable');
await cmd('Emulation.setDeviceMetricsOverride', { width: 1600, height: 900, deviceScaleFactor: 1, mobile: false });
for (const job of jobs) {
  const k = job.indexOf('='), name = job.slice(0, k), query = job.slice(k + 1);
  await cmd('Page.navigate', { url: `${base}?${query}` });
  await sleep(+(process.env.WAIT || 7000));
  const r = await cmd('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(outDir, `${name}.png`), Buffer.from(r.result.data, 'base64'));
  const s = await cmd('Runtime.evaluate', { expression: 'JSON.stringify(window.viewer && window.viewer.stats)', returnByValue: true });
  console.log(name, s.result?.result?.value);
}
ws.close(); proc.kill();
