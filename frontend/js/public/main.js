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
      site.config?.signups_open ? h('a', { href: '/signup', class: 'btn primary small' }, 'List your laundromat') : null));
}

export function staffSignIn() {
  const input = h('input', { placeholder: 'your-shop', autocomplete: 'organization', 'aria-label': 'Shop web address' });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit' }, 'Continue');
  const form = h('form', { class: 'stack' },
    h('p', { class: 'muted', style: { margin: 0 } }, 'Staff sign in on their shop’s own page. Enter your shop’s web address, the part after /s/.'),
    err, field('Shop web address', h('div', { class: 'signup' }, h('div', { class: 'slugrow' }, h('span', `${location.host}/s/`), input))), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => {
      const slug = input.value.trim().toLowerCase().replace(/^.*\/s\//, '').replace(/\/.*$/, '');
      const r = await api.get('/slug-available', { slug });
      if (r.available || !r.slug) throw new Error("We couldn't find a shop at that address.");
      location.href = `/s/${r.slug}/`;
    }, err);
  });
  modal('Shop sign-in', form);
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
