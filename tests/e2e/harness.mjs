// Shared headless-Chrome/CDP harness for the HoopStats browser e2e scripts.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, DB_PATH, PYTHON, SHOTS_DIR).
import { spawn, execFileSync } from 'node:child_process';
import { writeFileSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const BASE = process.env.BASE_URL || 'http://127.0.0.1:8137';
const configuredShotsDir = process.env.SHOTS_DIR;
function prepareShotsDir() {
  if (configuredShotsDir) {
    mkdirSync(configuredShotsDir, { recursive: true, mode: 0o700 });
    return configuredShotsDir;
  }
  return mkdtempSync(join(tmpdir(), 'hoopstats-e2e-shots-'));
}
export const OUT = prepareShotsDir();
const ownsShotsDir = !configuredShotsDir;
export const DB_PATH = process.env.DB_PATH || '';
export const PYTHON = process.env.PYTHON_JSON ? JSON.parse(process.env.PYTHON_JSON) : (process.env.PYTHON || 'python3').split(/\s+/);
const DB_STATE = fileURLToPath(new URL('./db_state.py', import.meta.url));
export const dbState = (mode) => execFileSync(PYTHON[0], [...PYTHON.slice(1), DB_STATE, DB_PATH, mode]);
const DB_FIXTURE = fileURLToPath(new URL('./lazy_fixture.py', import.meta.url));
export const dbFixture = (mode, ids) =>
  execFileSync(PYTHON[0], [...PYTHON.slice(1), DB_FIXTURE, DB_PATH, mode, ...(ids ? [ids] : [])], { encoding: 'utf8' }).trim();

const CHROME = process.env.CHROME_BIN || 'chrome';
const PORT = Number(process.env.CDP_PORT || 20000 + Math.floor(Math.random() * 20000));
const chrome = spawn(CHROME, ['--headless=new', '--no-sandbox', '--disable-gpu', '--autoplay-policy=no-user-gesture-required', `--remote-debugging-port=${PORT}`, '--window-size=1440,987', '--hide-scrollbars', 'about:blank'], { stdio: 'ignore' });
const cleanup = () => {
  try { chrome.kill(); } catch {}
  if (ownsShotsDir) { try { rmSync(OUT, { recursive: true, force: true }); } catch {} }
};
process.on('exit', cleanup);
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => { cleanup(); process.exit(130); });
process.on('uncaughtException', (err) => { cleanup(); console.error(err); process.exit(1); });
process.on('unhandledRejection', (err) => { cleanup(); console.error(err); process.exit(1); });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function targets() { for (let i = 0; i < 160; i++) { try { return await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); } catch { await sleep(150); } } throw new Error('chrome did not start'); }
const list = await targets();
const ws = new WebSocket(list.find((t) => t.type === 'page').webSocketDebuggerUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let seq = 0; const pending = new Map();
export const errors = [];
ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
  if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); return; }
  if (msg.method === 'Runtime.exceptionThrown') errors.push('EXCEPTION: ' + (msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text));
  if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') errors.push('CONSOLE: ' + msg.params.args.map((a) => a.value || a.description).join(' '));
  if (msg.method === 'Log.entryAdded' && msg.params.entry.level === 'error') {
    const e = msg.params.entry;
    let path = '';
    try { path = new URL(e.url || '').pathname; } catch { path = ''; }
    const text = String(e.text || '');
    // Only the expected client errors exercised on purpose: 409 deleting a team in use, 422 splitting outside a segment.
    const expected = (path === '/api/teams/1' && /status of 409/.test(text)) || (path === '/api/segments/2/split' && /status of 422/.test(text));
    if (!expected) errors.push('LOG: ' + text + ' ' + (e.url || ''));
  }
};
export function send(method, params = {}) { return new Promise((res) => { const id = ++seq; pending.set(id, res); ws.send(JSON.stringify({ id, method, params })); }); }
export async function ev(expr) {
  const r = await send('Runtime.evaluate', { expression: `(async () => { ${expr} })()`, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) throw new Error('eval failed: ' + JSON.stringify(r.result.exceptionDetails).slice(0, 500) + ' :: ' + expr.slice(0, 120));
  return r.result?.result?.value;
}
await send('Runtime.enable'); await send('Page.enable'); await send('Log.enable');
await send('Page.addScriptToEvaluateOnNewDocument', { source: `
(() => {
  let active = 0;
  let analysis = 0;
  const realFetch = window.fetch.bind(window);
  window.fetch = function (...args) {
    const url = typeof args[0] === 'string' ? args[0] : ((args[0] && args[0].url) || '');
    if (/\\/api\\/games\\/\\d+\\/analysis(?:\\?|$)/.test(url)) analysis += 1;
    active += 1;
    let result;
    try { result = realFetch(...args); } catch (err) { active -= 1; throw err; }
    return Promise.resolve(result).finally(() => { active -= 1; });
  };
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (...args) {
    active += 1;
    this.addEventListener('loadend', () => { active -= 1; }, { once: true });
    try { return origSend.apply(this, args); } catch (err) { active -= 1; throw err; }
  };
  const realSetTimeout = window.setTimeout.bind(window);
  const realClearTimeout = window.clearTimeout.bind(window);
  const pollTimers = new Set();
  window.setTimeout = function (fn, delay, ...args) {
    if (delay === 2000 && typeof fn === 'function') {
      let id;
      const wrap = function (...a) { pollTimers.delete(id); return fn.apply(this, a); };
      id = realSetTimeout(wrap, delay, ...args);
      pollTimers.add(id);
      return id;
    }
    return realSetTimeout(fn, delay, ...args);
  };
  window.clearTimeout = function (id) { pollTimers.delete(id); return realClearTimeout(id); };
  window.__hsNet = () => ({ active });
  window.__hsAnalysisCount = () => analysis;
  window.__hsGamesPollTimers = () => pollTimers.size;
})();
` });
export async function go(url, w = 1440, h = 900) {
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: 'about:blank' });
  await waitFor(`location.href === 'about:blank'`);
  await send('Page.navigate', { url });
  await waitFor(`location.href === ${JSON.stringify(url)} && document.readyState === 'complete' && !!document.querySelector('#app .dd') && window.__hsNet && window.__hsNet().active === 0`);
}
export async function shot(name) { const r = await send('Page.captureScreenshot', { format: 'png' }); if (r.result?.data) writeFileSync(join(OUT, `${name}.png`), Buffer.from(r.result.data, 'base64')); }
let fails = 0;
export const getFails = () => fails;
export function check(cond, label, extra) { if (!cond) { fails++; console.log('  FAIL', label, extra !== undefined ? JSON.stringify(extra) : ''); } else console.log('  ok  ', label); }
export const apiGet = async (p) => (await fetch(BASE + '/api' + p)).json();
export async function waitFor(expr, timeout = 15000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    try { if (await ev(`return Boolean(await (async () => (${expr}))());`)) return true; } catch (err) { /* page may be re-rendering */ }
    await sleep(25);
  }
  return false;
}
export async function waitQueue(n, timeout = 15000) {
  return waitFor(`(async () => (await (await fetch('/api/games/1/review')).json()).length === ${n} && document.querySelectorAll('.dd-qcard').length === ${n})()`, timeout);
}
export async function idle(timeout = 15000) {
  await waitFor(`window.__hsNet && window.__hsNet().active === 0`, timeout);
}
export async function change(sel, value) {
  await ev(`const el = document.querySelector(${JSON.stringify(sel)}); el.value = ${JSON.stringify(value)}; el.dispatchEvent(new Event('change', { bubbles: true })); return true;`);
  await idle();
}
export async function focusedChange(sel, value) {
  await ev(`const el = document.querySelector(${JSON.stringify(sel)}); el.focus(); el.value = ${JSON.stringify(value)}; el.dispatchEvent(new Event('change', { bubbles: true })); return true;`);
  await idle();
}
export async function key(k) {
  await ev(`const el = document.activeElement && document.activeElement !== document.body ? document.activeElement : document; el.dispatchEvent(new KeyboardEvent('keydown', { key: ${JSON.stringify(k)}, bubbles: true })); return true;`);
  await idle();
}
export function shutdown(code) {
  try { ws.close(); } catch (err) { /* ignore */ }
  cleanup();
  process.exit(code);
}
