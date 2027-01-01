import { spawn } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';

const [binary, out] = process.argv.slice(2);
const PORT = 9333;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** Opens one DevTools session and records its console errors. */
const attach = async (target, problems) => {
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((ok, no) => {
    socket.onopen = ok;
    socket.onerror = no;
  });
  let next = 0;
  const pending = new Map();
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data);
    if (message.id) {
      pending.get(message.id)?.(message.result ?? message.error);
      return;
    }
    const { method, params } = message;
    if (method === 'Runtime.exceptionThrown')
      problems.push({ page: target.url, kind: 'exception', text: params.exceptionDetails.exception?.description ?? params.exceptionDetails.text });
    if (method === 'Runtime.consoleAPICalled' && ['error', 'warning', 'assert'].includes(params.type))
      problems.push({ page: target.url, kind: `console.${params.type}`, text: params.args.map((a) => a.value ?? a.description).join(' ') });
    if (method === 'Log.entryAdded' && ['error', 'warning'].includes(params.entry.level))
      problems.push({ page: target.url, kind: `log.${params.entry.level}`, text: params.entry.text, url: params.entry.url });
  };
  const send = (method, params = {}) =>
    new Promise((done) => {
      const id = ++next;
      pending.set(id, done);
      socket.send(JSON.stringify({ id, method, params }));
    });
  await send('Runtime.enable');
  await send('Log.enable');
  await send('Page.enable');
  return send;
};

const app = spawn(binary, [`--remote-debugging-port=${PORT}`, '--remote-allow-origins=*'], { stdio: ['ignore', 'pipe', 'pipe'] });
let log = '';
app.stdout.on('data', (d) => (log += d));
app.stderr.on('data', (d) => (log += d));
let exited = null;
app.on('exit', (code, signal) => (exited = { code, signal }));

let targets = [];
for (let i = 0; i < 60 && !targets.some((t) => t.url.startsWith('https://')); i += 1) {
  await wait(1000);
  targets = await fetch(`http://127.0.0.1:${PORT}/json/list`).then((r) => r.json()).catch(() => []);
}
await wait(5000);
targets = (await fetch(`http://127.0.0.1:${PORT}/json/list`).then((r) => r.json())).filter((t) => t.type === 'page' || t.type === 'webview');
console.log('targets', JSON.stringify(targets.map((t) => [t.type, t.title, t.url])));

const problems = [];
const sessions = [];
for (const target of targets) sessions.push([target, await attach(target, problems)]);
const [, send] = sessions.find(([t]) => t.url.startsWith('https://'));
await send('Page.reload', { ignoreCache: true });
await wait(15000);
const read = async (expression) => (await send('Runtime.evaluate', { expression, returnByValue: true })).result.value;
const page = JSON.parse(await read(`JSON.stringify({url: location.href, title: document.title, agent: navigator.userAgent, ready: document.readyState, headings: [...document.querySelectorAll('h1,h2')].map(e => e.innerText), buttons: [...document.querySelectorAll('button')].map(e => e.innerText.trim()).filter(Boolean), inputs: [...document.querySelectorAll('input')].map(e => e.type + ':' + (e.autocomplete || e.name))})`));
const shot = await send('Page.captureScreenshot', { format: 'png' });
writeFileSync(join(out, 'sign-in.png'), Buffer.from(shot.data, 'base64'));
writeFileSync(join(out, 'app.log'), log);
const alive = exited === null;
app.kill();
console.log(JSON.stringify({ page, alive, exited, problems }, null, 2));
console.log('APP LOG\n' + log.slice(-3000));

const electron = /Electron\/([\d.]+)/.exec(page.agent)?.[1] ?? 'not in user agent';
console.log('electron', electron);
const signIn = new URL(page.url).pathname.startsWith('/login') && page.buttons.length > 0;
const errors = problems.filter((p) => !p.kind.endsWith('warning'));
if (!alive || !signIn || errors.length > 0) {
  console.log(`::error::alive=${alive} signIn=${signIn} errors=${errors.length}`);
  process.exit(1);
}
process.exit(0);
