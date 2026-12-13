// Screenshot demo.html states with headless Edge/Chrome over CDP (real time, so WebGL frames land).
// usage: node shoot.mjs <baseUrl> <outDir> [name=query ...]
// env: W, H (viewport, default 1600x900), WAIT (ms), CLIP=x,y,w,h (crop), SCALE (clip zoom),
//      JPEG=quality (writes .jpg instead of .png), EVAL=js expression to print after the shot
//   node shoot.mjs http://127.0.0.1:8765/web/roast3d/demo.html ../screens early=t=0.08 mid=t=0.4
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync, existsSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [base, outDir, ...jobs] = process.argv.slice(2);
const browsers = [
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
];
const exe = [process.env.SHOOT_BROWSER, ...browsers].find(p => p && existsSync(p));   // not $BROWSER: often set to 'true'
const prof = mkdtempSync(join(tmpdir(), 'r3dshot-'));
const VW = +(process.env.W || 1600), VH = +(process.env.H || 900);
const proc = spawn(exe, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${prof}`,
  '--hide-scrollbars', `--window-size=${VW},${VH}`, '--enable-unsafe-swiftshader', 'about:blank'], { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));

// port 0 + DevToolsActivePort: a fixed/random port can land in a Windows excluded port range
let wsUrl;
for (let i = 0; i < 100 && !wsUrl; i++) {
  await sleep(200);
  try {
    const port = readFileSync(join(prof, 'DevToolsActivePort'), 'utf8').split(/\r?\n/)[0];
    const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    wsUrl = l.find(t => t.type === 'page' && t.url === 'about:blank')?.webSocketDebuggerUrl;
  } catch {}
}
if (!wsUrl) { proc.kill(); throw new Error('browser did not start'); }
const ws = new WebSocket(wsUrl);
await new Promise(r => ws.addEventListener('open', r));
let id = 0; const pend = new Map();
ws.addEventListener('message', e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } else if (m.method === 'Runtime.consoleAPICalled' || m.method === 'Runtime.exceptionThrown') console.log('[page]', JSON.stringify(m.params).slice(0, 300)); });
const cmd = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
await cmd('Runtime.enable');
await cmd('Emulation.setDeviceMetricsOverride', { width: VW, height: VH, deviceScaleFactor: 1, mobile: false });
for (const job of jobs) {
  const k = job.indexOf('='), name = job.slice(0, k), query = job.slice(k + 1);
  await cmd('Page.navigate', { url: `${base}?${query}` });
  await sleep(+(process.env.WAIT || 7000));
  const shot = { format: process.env.JPEG ? 'jpeg' : 'png' };
  if (shot.format === 'jpeg') shot.quality = +process.env.JPEG;
  if (process.env.CLIP) { const [x, y, width, height] = process.env.CLIP.split(',').map(Number); shot.clip = { x, y, width, height, scale: +(process.env.SCALE || 1) }; }
  const r = await cmd('Page.captureScreenshot', shot);
  writeFileSync(join(outDir, `${name}.${shot.format === 'jpeg' ? 'jpg' : 'png'}`), Buffer.from(r.result.data, 'base64'));
  const s = await cmd('Runtime.evaluate', { expression: process.env.EVAL || 'JSON.stringify(window.viewer && window.viewer.stats)', returnByValue: true, awaitPromise: true });
  console.log(name, s.result?.result?.value);
}
ws.close(); proc.kill();
