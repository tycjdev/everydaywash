// The shop app: sign-in, the shell (sidebar, top bar with scan box and branch picker) and a hash router.
import { ICONS, alertBox, busy, clear, field, h, modal, select, svg, toast, watchTables } from '../lib/dom.js';
import { ROLE_LABEL, SLUG, api, app, can, chooseBranch, go, myBranches, setSession } from './state.js';
import * as dashboard from './dashboard.js';
import * as board from './board.js';
import * as orders from './orders.js';
import * as customers from './customers.js';
import * as catalog from './catalog.js';
import * as shop from './shop.js';
import * as delivery from './delivery.js';
import * as floor from './floor.js';
import * as money from './money.js';
import * as reports from './reports.js';
import * as messages from './messages.js';
import * as billing from './billing.js';

const root = document.getElementById('root');
watchTables(root);

const ROUTES = [
  ['', dashboard.show],
  ['board', board.show],
  ['orders', orders.list],
  ['orders/new', orders.form],
  ['orders/:id', orders.detail],
  ['orders/:id/edit', orders.form],
  ['customers', customers.list],
  ['customers/:id', customers.detail],
  ['services', catalog.services],
  ['price-lists', catalog.priceLists],
  ['branches', shop.branches],
  ['branches/:id', shop.branchForm],
  ['people', shop.people],
  ['settings', shop.settings],
  ['audit', shop.audit],
  ['billing', billing.show],
  ['account', shop.account],
  ['pickups', delivery.board],
  ['repeating', delivery.repeating],
  ['my-route', delivery.myRoute],
  ['machines', floor.machines],
  ['supplies', floor.supplies],
  ['partners', floor.partners],
  ['hours', floor.hours],
  ['invoices', money.invoices],
  ['invoices/:id', money.invoice],
  ['cash-up', money.cashUp],
  ['promos', money.promos],
  ['packages', money.packages],
  ['reports', reports.reports],
  ['messages', messages.settings],
  ['messages/outbox', messages.outbox],
  ['campaigns', messages.campaigns],
  ['reviews', messages.reviews],
];

const NAV = [
  { group: null, items: [['', 'Dashboard', 'dash', 'orders.view'], ['board', 'Status board', 'board', 'orders.view'],
    ['orders', 'Orders', 'list', 'orders.view'], ['customers', 'Customers', 'users', 'customers.view'],
    ['pickups', 'Pickups & deliveries', 'truck', 'deliveries.manage'], ['my-route', 'My route', 'route', 'deliveries.drive']] },
  { group: 'Floor', items: [['machines', 'Machines', 'washer', 'machines.use'], ['supplies', 'Supplies', 'bottle', 'supplies.manage'],
    ['partners', 'Partners', 'handshake', 'catalog.edit']] },
  { group: 'Money', items: [['cash-up', 'Cash-up', 'till', 'payments.counter'], ['invoices', 'Invoices', 'invoice', 'reports.view'],
    ['reports', 'Reports', 'chart', 'reports.view']] },
  { group: 'Prices', items: [['services', 'Services & prices', 'tag', 'orders.view'], ['price-lists', 'Price lists', 'pricelist', 'catalog.edit'],
    ['promos', 'Promo codes', 'percent', 'catalog.edit'], ['packages', 'Packages', 'gift', 'catalog.edit']] },
  { group: 'Customers', items: [['messages', 'Messages', 'mail', 'messages.manage'], ['campaigns', 'Campaigns', 'megaphone', 'messages.manage'],
    ['reviews', 'Reviews', 'star', 'orders.view']] },
  { group: 'Shop', items: [['branches', 'Branches', 'store', 'orders.view'], ['people', 'People', 'user', 'people.manage'], ['hours', 'Staff hours', 'calendar', 'people.manage'],
    ['settings', 'Settings', 'gear', 'settings.edit'], ['billing', 'Billing', 'card', 'settings.edit'], ['audit', 'Audit log', 'audit', 'audit.view']] },
];

function match(path) {
  const parts = path.split('/').filter(Boolean);
  for (const [pattern, fn] of ROUTES) {
    const pp = pattern.split('/').filter(Boolean);
    if (pp.length !== parts.length) continue;
    const params = {};
    if (pp.every((p, i) => (p.startsWith(':') ? (params[p.slice(1)] = decodeURIComponent(parts[i]), true) : p === parts[i]))) return [fn, params];
  }
  return [null, {}];
}

function currentPath() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, qs] = raw.split('?');
  return { path, query: Object.fromEntries(new URLSearchParams(qs || '')) };
}

let shell = null;

function brand(small) {
  return h('div', { class: 'brand' }, svg(ICONS.logo), h('div', app.shop?.name || 'EverydayWash', h('small', small)));
}

function buildShell() {
  const nav = h('nav', { class: 'nav', 'aria-label': 'Main' });
  for (const g of NAV) {
    const items = g.items.filter(([, , , perm]) => !perm || can(perm));
    if (!items.length) continue;
    if (g.group) nav.append(h('div', { class: 'group' }, g.group));
    for (const [path, label, icon] of items) nav.append(h('a', { href: '#/' + path, 'data-path': path }, svg(ICONS[icon]), label));
  }
  const scanInput = h('input', { type: 'search', placeholder: 'Scan a tag, ticket or name', 'aria-label': 'Find an order' });
  scanInput.addEventListener('keydown', async (e) => {
    if (e.key !== 'Enter' || !scanInput.value.trim()) return;
    const code = scanInput.value.trim();
    try {
      const r = await api.get('/scan', { code });
      scanInput.value = '';
      go(`orders/${r.id}`);
    } catch (err) {
      scanInput.value = '';
      if (!can('orders.view')) { toast(err.message, true); return; }
      go(`orders?q=${encodeURIComponent(code)}`);
    }
  });
  const mine = myBranches();
  const branchSel = mine.length > 1 ? select([{ value: '', label: can('orders.view') && !app.user.branch_ids.length ? 'All branches' : 'All my branches' },
    ...mine.map((b) => ({ value: b.id, label: b.name }))], app.branchId || '', { 'aria-label': 'Branch', class: 'branch-pick' }) : null;
  branchSel?.addEventListener('change', () => { chooseBranch(Number(branchSel.value) || null); route(); });
  const content = h('main', { class: 'content', id: 'content', tabindex: '-1' });
  const u = app.user;
  const menuBtn = h('button', { type: 'button', class: 'menu', 'aria-label': 'Menu', 'aria-expanded': 'false', onclick: () => openMenu(true) }, svg(ICONS.menu));
  shell = h('div', { class: 'app' },
    h('aside', { class: 'side' }, brand(`/s/${SLUG}/`), nav,
      h('div', { class: 'me' }, h('b', u.name), ROLE_LABEL[u.role], ' · ', h('a', { href: '#/account' }, 'My account'), ' · ',
        h('a', { href: '#', onclick: (e) => { e.preventDefault(); signOut(); } }, 'Sign out'))),
    h('div', { class: 'scrim', onclick: () => openMenu(false) }),
    h('div', { class: 'main' },
      h('header', { class: 'top' }, menuBtn, h('div', { class: 'scan' }, svg(ICONS.scan), scanInput), h('div', { class: 'tools' }, branchSel,
        clockButton(), h('button', { class: 'small ghost', title: 'Hand this counter to a colleague with their PIN', onclick: switchUser }, svg(ICONS.users), 'Switch'),
        can('orders.create') ? h('a', { class: 'btn primary small', href: '#/orders/new' }, svg(ICONS.plus), 'New order') : null)),
      app.shop.status !== 'active' ? alertBox('bad', 'This shop’s account is suspended. Contact the platform team.') : null,
      billingBanner(),
      content));
  clear(root, shell);
}

function openMenu(on) {
  if (!shell) return;
  shell.classList.toggle('menu-open', on);
  shell.querySelector('.top .menu').setAttribute('aria-expanded', String(on));
  if (on) (shell.querySelector('.nav a.active') || shell.querySelector('.nav a')).focus();
}
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && shell?.classList.contains('menu-open')) { openMenu(false); shell.querySelector('.top .menu').focus(); }
});

// The logo, drawn large, beside the sign-in form: a leaf growing out of the water in a washer door.
const ART = '<svg viewBox="0 0 600 600" aria-hidden="true"><defs><clipPath id="door"><circle cx="300" cy="300" r="205"/></clipPath></defs><circle cx="300" cy="300" r="244" fill="#fff" stroke="#0b7285" stroke-width="40"/><path d="M300 118c86 58 90 164 0 252c-90-88-86-194 0-252z" fill="#5dbb7d"/><path d="M300 176v170" stroke="#e6f7ec" stroke-width="7" stroke-linecap="round"/><g clip-path="url(#door)"><path d="M60 330c60-44 120-44 180 0s120 44 180 0 120-44 180 0v256H60z" fill="#7fd0dc"/><path d="M0 396c60-40 120-40 180 0s120 40 180 0 120-40 180 0 60 20 60 20v184H0z" fill="#0b7285"/></g></svg>';

function authShell(...kids) {
  return h('div', { class: 'auth' },
    h('div', { class: 'art' }, svg(ART), h('h2', 'A good wash day, every day.'),
      h('p', 'Tickets, machines, deliveries and money for your laundry shop, in one place.')),
    h('div', { class: 'box' }, ...kids));
}

function authPage(title, ...kids) {
  clear(root, authShell(h('div', { class: 'brand' }, svg(ICONS.logo), h('div', app.shop?.name || 'EverydayWash', h('small', title))), ...kids));
}

function forgotPage() {
  const email = h('input', { type: 'email', autocomplete: 'username', required: true });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit', style: { width: '100%' } }, 'Email me a link');
  const form = h('form', { class: 'stack' }, h('p', { style: { margin: 0 } }, 'We’ll email you a link to choose a new password.'), err, field('Your email', email), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => { const r = await api.post('/auth/forgot', { email: email.value }); clear(form, alertBox('ok', r.message)); }, err);
  });
  authPage('Forgot password', form, h('p', { class: 'small' }, h('a', { href: '#/' }, '← Back to sign-in')));
}

function resetPage(token) {
  const pw = h('input', { type: 'password', autocomplete: 'new-password', required: true, minlength: 10 });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit', style: { width: '100%' } }, 'Save new password');
  const form = h('form', { class: 'stack' }, err, field('New password', pw, 'at least 10 characters'), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => {
      await api.post('/auth/reset', { token, password: pw.value });
      location.hash = '#/';
      signIn();
      toast('Password changed. Sign in with the new one.');
    }, err);
  });
  authPage('Choose a new password', form);
}

async function route() {
  const { path: p0 } = currentPath();
  if (p0 === 'forgot' && !app.user) return forgotPage();
  if (p0.startsWith('reset/')) return resetPage(p0.slice(6));
  if (!app.user) { if (app.shop && !root.querySelector('form input[type=password][autocomplete=current-password]')) signIn(); return; }
  if (app.user.must_change_password) return shop.forcePassword(root, start);
  if (!shell || !document.body.contains(shell)) buildShell();
  openMenu(false);
  const { path: asked, query } = currentPath();
  const path = !asked && !can('orders.view') ? 'my-route' : asked; // a driver's day starts with their route
  const [fn, params] = match(path);
  for (const a of shell.querySelectorAll('.nav a')) {
    const p = a.dataset.path;
    a.classList.toggle('active', p === path || (p && path.startsWith(p + '/')));
  }
  // A fresh element per page: if an older page finishes loading late, it fills a detached element.
  const content = h('main', { class: 'content', id: 'content', tabindex: '-1' }, h('div', { class: 'loading' }, 'Loading…'));
  shell.querySelector('#content').replaceWith(content);
  window.scrollTo(0, 0);
  if (!fn) { clear(content, h('div', { class: 'empty' }, "That page doesn't exist. ", h('a', { href: '#/' }, 'Go to the dashboard'))); return; }
  try {
    await fn(params, content, query);
  } catch (e) {
    clear(content, alertBox('bad', e.message));
  }
}

function billingBanner() {
  const b = app.billing;
  if (!b?.plan) return null;
  if (b.orders_paused && can('orders.create')) {
    return alertBox('bad', 'New orders are paused because this shop’s plan isn’t paid. ',
      can('settings.edit') ? h('a', { href: '#/billing' }, 'Fix it in Billing') : 'Please tell the owner.');
  }
  if (!can('settings.edit')) return null;
  const link = (label) => h('a', { href: '#/billing' }, label);
  if (b.state === 'trial' && b.days_left <= 7) return alertBox('warn', `Your free trial of ${b.plan.name} ends in ${b.days_left} day${b.days_left === 1 ? '' : 's'}. `, link('Choose how to continue'));
  if (b.state === 'past_due') return alertBox('warn', 'Your last payment didn’t go through. ', link('Update your card'));
  if (b.state === 'overdue') return alertBox('warn', `Your ${b.plan.name} plan needs payment${b.pauses_on ? `. New orders pause on ${app.f.date(b.pauses_on)}` : ''}. `, link('Open Billing'));
  return null;
}

function clockButton() {
  const btn = h('button', { class: 'small ghost clock-btn' }, svg(ICONS.clock), '…');
  let on = false;
  const draw = (s) => { on = s.clocked_in; btn.lastChild.textContent = on ? `On the clock since ${app.f.time(s.since)}` : 'Clock in'; btn.classList.toggle('on', on); };
  api.get('/time/me').then(draw).catch(() => { btn.hidden = true; });
  btn.addEventListener('click', async () => {
    try { draw(on ? await api.post('/time/clock-out') : await api.post('/time/clock-in', { branch_id: app.branchId })); toast(on ? 'Clocked in.' : 'Clocked out.'); } catch (e) { toast(e.message, true); }
  });
  return btn;
}

async function switchUser() {
  const people = (await api.get('/switch-users')).filter((u) => u.id !== app.user.id);
  if (!people.length) { toast('Nobody else has a PIN yet. Each person sets one under My account.', true); return; }
  const who = select(people.map((u) => ({ value: u.id, label: `${u.name} (${ROLE_LABEL[u.role]})` })), people[0].id);
  const pin = h('input', { type: 'password', inputmode: 'numeric', autocomplete: 'off', maxlength: 8, required: true });
  const err = alertBox('bad'); err.hidden = true;
  let m;
  const ok = h('button', { class: 'primary' }, 'Switch');
  ok.addEventListener('click', () => busy(ok, async () => {
    const s = await api.post('/auth/pin', { user_id: Number(who.value), pin: pin.value });
    m.close(); begin(s); toast(`Signed in as ${s.user.name}.`);
  }, err));
  m = modal('Switch to a colleague', h('form', { class: 'stack', onsubmit: (e) => { e.preventDefault(); ok.click(); } }, err, field('Who', who), field('Their PIN', pin)),
    { actions: [h('button', { onclick: () => m.close() }, 'Cancel'), ok] });
}

async function signOut() {
  try { await api.post('/auth/logout'); } catch { /* signed out anyway */ }
  setSession({ shop: app.shop, user: null });
  shell = null;
  location.hash = '#/';
  signIn();
}

function signIn(message) {
  const email = h('input', { type: 'email', autocomplete: 'username', required: true });
  const pw = h('input', { type: 'password', autocomplete: 'current-password', required: true });
  const err = alertBox('bad');
  err.hidden = !message;
  if (message) err.textContent = message;
  const btn = h('button', { class: 'primary', type: 'submit', style: { width: '100%' } }, 'Sign in');
  const form = h('form', { class: 'stack' }, err, field('Email', email), field('Password', pw), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => begin(await api.post('/auth/login', { email: email.value, password: pw.value })), err);
  });
  const demo = DEMO[SLUG];
  const demoBox = demo ? h('div', { class: 'demo' }, 'This is a sample shop for trying the staff side. Pick a job and you’re signed in, no password needed:', h('div', { class: 'who' }, Object.entries(demo).map(([role, addr]) =>
    h('button', { type: 'button', onclick: () => { email.value = addr; pw.value = 'Demo-laundry-1'; form.requestSubmit(btn); } }, ROLE_LABEL[role])))) : null;
  authPage('Staff sign-in',
    form, demoBox, h('p', { class: 'muted small', style: { marginTop: '16px', marginBottom: 0 } },
      h('a', { href: '#/forgot' }, 'Forgot your password?'), ' · ', h('a', { href: '/' }, 'Find a laundromat')));
  if (window.innerWidth > 860) email.focus();
}

const DEMO = {
  tycjdev: { owner: 'owner@tycjdev.demo', manager: 'manager@tycjdev.demo', staff: 'counter@tycjdev.demo', driver: 'driver@tycjdev.demo' },
  'rinse-repeat': { owner: 'owner@rinserepeat.demo', manager: 'manager@rinserepeat.demo', staff: 'counter@rinserepeat.demo', driver: 'driver@rinserepeat.demo' },
};

function begin(s) {
  setSession(s);
  app.billing = s.billing || null;
  const p = currentPath().path;
  if (s.user) { shell = null; route(); } else if (p === 'forgot' || p.startsWith('reset/')) route(); else signIn();
}

async function start() {
  try {
    begin(await api.get('/session'));
  } catch (e) {
    clear(root, authShell(alertBox('bad', e.message),
      h('div', { class: 'spacer' }), h('a', { class: 'btn', href: '/' }, 'EverydayWash home')));
  }
}

app.onSignedOut = () => { if (app.user) { setSession({ shop: app.shop, user: null }); shell = null; signIn('Your session ended. Please sign in again.'); } };
window.addEventListener('hashchange', route);
export const restart = start;
window.addEventListener('ew:shell', () => { shell = null; route(); });
start();
window.addEventListener('error', (e) => toast(e.message, true));
