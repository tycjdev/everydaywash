// The public site: map of laundromats (/), shop pages (/l/shop/branch), tracking (/t/token, /track),
// shop sign-up (/signup) and the platform admin console (/admin). Plain history routing.
import { makeApi } from '../lib/api.js';
import { ICONS, alertBox, busy, clear, field, h, modal, svg, watchTables } from '../lib/dom.js';
import * as explore from './explore.js';
import * as shop from './shop.js';
import * as track from './track.js';
import * as signup from './signup.js';
import * as admin from './admin.js';
import * as extra from './extra.js';
import * as pricing from './pricing.js';

export const api = makeApi('/api/public');
export const site = { config: null, countries: null, token: 0 };
const root = document.getElementById('root');
watchTables(root);

const ROUTES = [
  [/^\/$/, explore.show, 'map'],
  [/^\/l\/([a-z0-9-]+)(?:\/([a-z0-9-]+))?\/?$/, shop.show, 'map'],
  [/^\/t\/([A-Za-z0-9_-]+)\/?$/, track.show, 'track'],
  [/^\/track\/?$/, track.lookup, 'track'],
  [/^\/signup\/?$/, signup.show, 'signup'],
  [/^\/pricing\/?$/, pricing.show, 'signup'],
  [/^\/admin\/?$/, admin.show, 'admin'],
  [/^\/admin\/reset\/([A-Za-z0-9_-]+)\/?$/, admin.reset, 'admin'],
  [/^\/verify\/([A-Za-z0-9_-]+)\/?$/, extra.verify, ''],
  [/^\/unsubscribe\/([A-Za-z0-9_-]+)\/?$/, extra.unsubscribe, ''],
];

export function go(path) {
  history.pushState({}, '', path);
  route();
}

// Links inside the site use pushState instead of reloading.
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[href^="/"]');
  if (!a || a.target || e.metaKey || e.ctrlKey || e.shiftKey || a.hasAttribute('data-reload')) return;
  const href = a.getAttribute('href');
  if (href.startsWith('/s/') || href.startsWith('/api/') || href.startsWith('/static/')) return;
  e.preventDefault();
  go(href);
});
window.addEventListener('popstate', route);

export async function countries() {
  if (!site.countries) site.countries = await api.get('/countries');
  return site.countries;
}

function header(active) {
  const link = (href, label, key) => h('a', { href, class: key === active ? 'on' : null }, label);
  return h('header', { class: 'site-top' },
    h('a', { href: '/', class: 'brand', style: { textDecoration: 'none' } }, svg(ICONS.logo), h('div', 'EverydayWash', h('small', 'Laundromats near you'))),
    h('nav', { 'aria-label': 'Main' },
      link('/', 'Find a laundromat', 'map'), link('/track', 'Track an order', 'track'),
      h('a', { href: '#', onclick: (e) => { e.preventDefault(); staffSignIn(); } }, 'Shop sign-in'),
      site.config?.signups_open ? h('a', { href: '/pricing', class: 'btn primary small' }, 'List your laundromat') : null));
}

export function staffSignIn() {
  const input = h('input', { placeholder: 'e.g. TYCJdev Laundry', autocomplete: 'organization', required: true });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit' }, 'Continue');
  const found = h('div', { class: 'stack', style: { gap: '6px' } });
  const sample = h('p', { class: 'small muted', style: { margin: 0 }, hidden: true }, 'Just looking? ',
    h('a', { href: '/s/tycjdev/' }, 'Try the sample shop, TYCJdev Laundry'));
  const form = h('form', { class: 'stack' },
    h('p', { class: 'muted', style: { margin: 0 } }, 'For laundry owners and staff. Customers don’t need to sign in.'),
    err, field('Your shop’s name or web address', input), btn, found, sample);
  const exists = async (slug) => { const r = await api.get('/slug-available', { slug }); return !r.available && !!r.slug; };
  const open = (slug) => { location.href = `/s/${slug}/`; };
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    clear(found);
    busy(btn, async () => {
      const typed = input.value.trim();
      const slug = typed.toLowerCase().replace(/^.*\/s\//, '').replace(/\/.*$/, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
      if (slug.length >= 3 && await exists(slug)) { open(slug); return; }
      const want = typed.toLowerCase();
      const byName = new Map((await api.get('/shops', { q: typed })).shops
        .filter((s) => s.name.toLowerCase().includes(want)).map((s) => [s.shop, s.name]));
      if (!byName.size) throw new Error('We couldn’t find that shop. Check the spelling, or use the web address you chose when you signed up.');
      if (byName.size === 1) { open([...byName.keys()][0]); return; }
      clear(found, h('div', { class: 'small muted' }, 'Which one is yours?'),
        ...[...byName].map(([key, name]) => h('a', { class: 'btn', href: `/s/${key}/` }, name)));
    }, err);
  });
  modal('Shop sign-in', form);
  exists('tycjdev').then((yes) => { sample.hidden = !yes; }).catch(() => {});
}

// Pages take a token when they start and pass it back here, so a slow page can't replace a newer one.
export function layout(token, active, ...content) {
  if (token !== site.token) return;
  clear(root, header(active), ...content);
}

export function notFound(msg) {
  layout(site.token, 'map', h('div', { class: 'page narrow' }, alertBox('warn', msg || "That page doesn't exist."),
    h('p', h('a', { href: '/' }, 'Back to the map'))));
}

async function route() {
  const path = location.pathname;
  site.token += 1;
  document.documentElement.style.removeProperty('--accent'); // a shop's page sets its own colour
  for (const [re, fn, active] of ROUTES) {
    const m = path.match(re);
    if (m) {
      try {
        await fn(m.slice(1), active);
      } catch (e) {
        notFound(e.message);
      }
      return;
    }
  }
  notFound();
}

async function start() {
  try {
    site.config = await api.get('/config');
  } catch (e) {
    clear(root, h('div', { class: 'page narrow' }, alertBox('bad', e.message)));
    return;
  }
  route();
}

start();
