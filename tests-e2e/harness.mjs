// A simulated browser (jsdom) that runs the real page code against a live EverydayWash server.
import { JSDOM, VirtualConsole } from 'jsdom';
import fs from 'node:fs';

export const BASE = process.env.BASE || 'http://localhost:8080';
export const problems = [];
export const ctx = { step: '' };
const leaflet = await (await fetch(BASE + '/static/vendor/leaflet/leaflet.js')).text();

function storeCookies(jar, res) {
  for (const c of res.headers.getSetCookie?.() || []) {
    const [kv] = c.split(';');
    const [k, ...v] = kv.split('=');
    const gone = /max-age=0|expires=Thu, 01 Jan 1970/i.test(c) || v.join('=') === '""';
    if (gone) Reflect.deleteProperty(jar, k); else jar[k] = v.join('=');
  }
}

export async function browser(path, bundleFile, { jar = {}, geo } = {}) {
  const html = await (await fetch(BASE + path)).text();
  const vc = new VirtualConsole();
  vc.on('error', (e) => problems.push(`[${ctx.step}] console.error: ${e?.stack || e}`));
  vc.on('jsdomError', (e) => { if (!/Could not parse CSS|Not implemented: navigation/.test(String(e.message))) problems.push(`[${ctx.step}] jsdom: ${e.message}`); });
  const dom = new JSDOM(html, { url: BASE + path, runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: vc });
  const w = dom.window;
  w.__jar = jar;
  w.fetch = async (url, opts = {}) => {
    const u = new URL(url, BASE);
    if (u.origin !== new URL(BASE).origin) { // the geocoder: answer from a fixture
      return new Response(JSON.stringify(geo ? geo(u) : []), { status: 200, headers: { 'content-type': 'application/json' } });
    }
    const headers = { ...(opts.headers || {}) };
    const cookie = Object.entries(jar).map(([k, v]) => `${k}=${v}`).join('; ');
    if (cookie) headers.cookie = cookie;
    let body = opts.body;
    if (body && typeof body !== 'string' && body.arrayBuffer) body = Buffer.from(await body.arrayBuffer());
    const res = await fetch(u, { ...opts, headers, body });
    storeCookies(jar, res);
    const buf = await res.arrayBuffer();
    return new Response(buf, { status: res.status, headers: Object.fromEntries(res.headers) });
  };
  w.scrollTo = () => {};
  w.print = () => { w.__printed = (w.__printed || 0) + 1; };
  w.Element.prototype.scrollIntoView = () => {};
  Object.defineProperty(w.navigator, 'geolocation', { value: { getCurrentPosition: (okFn) => okFn({ coords: { latitude: 14.56, longitude: 121.03 } }) } });
  w.addEventListener('unhandledrejection', (e) => problems.push(`[${ctx.step}] unhandled: ${e.reason?.stack || e.reason}`));
  w.eval(leaflet);
  w.eval(fs.readFileSync(new URL(bundleFile, import.meta.url), 'utf8'));
  return w;
}

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export async function waitFor(w, fn, what, ms = 8000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    const v = fn();
    if (v) return v;
    await sleep(40);
  }
  throw new Error(`[${ctx.step}] timed out waiting for ${what}. Alerts: ${[...w.document.querySelectorAll('.alert:not([hidden]),.toast')].map((a) => a.textContent).join(' | ')} Page: ${w.document.body.textContent.replace(/\s+/g, ' ').slice(0, 400)}`);
}
export const $ = (w, s) => w.document.querySelector(s);
export const $$ = (w, s) => [...w.document.querySelectorAll(s)];
export const text = (w) => w.document.body.textContent;
export const waitText = (w, t, ms) => waitFor(w, () => text(w).includes(t), `text "${t}"`, ms);
export function setVal(w, el, v) { el.value = v; el.dispatchEvent(new w.Event('input', { bubbles: true })); el.dispatchEvent(new w.Event('change', { bubbles: true })); }
export function key(w, el, k) { el.dispatchEvent(new w.KeyboardEvent('keydown', { key: k, bubbles: true })); }
export function byText(w, sel, t) { return $$(w, sel).find((e) => e.textContent.trim() === t || e.textContent.trim().startsWith(t)); }
export function click(w, sel, t) { const el = t ? byText(w, sel, t) : $(w, sel); if (!el) throw new Error(`[${ctx.step}] no ${sel} "${t || ''}"`); el.click(); return el; }
export const field = (w, label, root) => {
  const l = [...(root || w.document).querySelectorAll('label.f')].find((x) => x.firstChild.textContent.trim().startsWith(label));
  if (!l) throw new Error(`[${ctx.step}] no field ${label}`);
  return l.querySelector('input,select,textarea');
};
export function submit(w, form) { (form || $(w, 'form')).dispatchEvent(new w.Event('submit', { cancelable: true, bubbles: true })); }
export const ok = (cond, msg) => { if (!cond) throw new Error(`[${ctx.step}] ${msg}`); console.log('  ✓', msg); };
