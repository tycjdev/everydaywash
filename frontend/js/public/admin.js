// Platform admin console: approve shops for the map, verify, suspend.
import { makeApi } from '../lib/api.js';
import { alertBox, badge, busy, card, clear, field, h, modal, table, toast } from '../lib/dom.js';
import { countryName, formatter } from '../lib/fmt.js';
import { layout, site } from './main.js';

const papi = makeApi('/api/platform', { onSignedOut: () => show() });
const f = formatter({ locale: navigator.language || 'en' });
let tab = 'pending';
let section = 'shops';

export async function show() {
  const token = site.token;
  document.title = 'Platform admin · EverydayWash';
  const s = await papi.get('/session');
  papi.setCsrf(s.csrf);
  if (!s.user) return signIn();
  const body = h('div');
  const nav = h('div', { class: 'seg' }, [['shops', 'Shops'], ['plans', 'Plans'], ['reviews', 'Reported reviews']].map(([k, label]) =>
    h('button', { class: k === section ? 'on' : '', onclick: () => { section = k; show(); } }, label)));
  layout(token, 'admin', h('div', { class: 'page' },
    h('div', { class: 'page-head' }, h('div', { class: 'titles' }, h('h1', 'EverydayWash platform'),
      h('div', { class: 'sub' }, `Signed in as ${s.user.name} · `, h('a', { href: '#', onclick: async (e) => {
        e.preventDefault(); await papi.post('/logout'); show();
      } }, 'Sign out'))), nav),
    body));
  await ({ shops: render, plans: plans, reviews: reviews })[section](body);
}

// ---------------------------------------------------------------- plans

async function plans(body) {
  const rows = await papi.get('/plans');
  const money = (p) => (Number(p.price) ? new Intl.NumberFormat(f.locale, { style: 'currency', currency: p.currency }).format(p.price) + ` a ${p.interval}` : 'Free');
  clear(body, h('div', { class: 'stack' },
    h('p', { class: 'muted', style: { margin: 0 } }, 'New shops start on the default plan, with its free trial. Shops pay online for plans that have a Paddle price ID. You can also bill a shop yourself and record how far it has paid.'),
    h('div', h('button', { class: 'primary', onclick: () => planForm(null, () => plans(body)) }, 'Add plan')),
    card(null, table([
      { label: 'Plan', render: (p) => h('b', p.name, p.is_default ? h('span', { class: 'badge info', style: { marginLeft: '6px' } }, 'Default') : null) },
      { label: 'Price', render: money },
      { label: 'Limits', render: (p) => `${p.max_branches ?? 'Any'} ${p.max_branches === 1 ? 'branch' : 'branches'} · ${p.max_staff ?? 'any'} staff` },
      { label: 'Online payment', render: (p) => (!Number(p.price) ? '' : p.paddle_price_id ? badge('Ready', 'ok') : badge('No Paddle price', '')) },
      { label: 'Trial', render: (p) => (p.trial_days ? `${p.trial_days} days` : 'None') },
      { label: 'Shops', num: true, render: (p) => String(p.shops) },
      { label: '', render: (p) => (p.is_active ? '' : badge('Retired', '')) },
    ], rows, { onRow: (p) => planForm(p, () => plans(body)), empty: 'No plans yet. Without plans, shops have no limits.' }))));
}

function planForm(p, done) {
  const name = h('input', { value: p?.name || '', maxlength: 60 });
  const price = h('input', { type: 'number', min: 0, step: 'any', value: p?.price ?? 0 });
  const currency = h('input', { value: p?.currency || 'USD', maxlength: 3, style: { textTransform: 'uppercase' } });
  const interval = h('select', ['month', 'year'].map((v) => h('option', { value: v, selected: v === (p?.interval || 'month') }, v === 'month' ? 'Monthly' : 'Yearly')));
  const branches = h('input', { type: 'number', min: 1, value: p?.max_branches ?? '', placeholder: 'any' });
  const staff = h('input', { type: 'number', min: 1, value: p?.max_staff ?? '', placeholder: 'any' });
  const trial = h('input', { type: 'number', min: 0, max: 365, value: p?.trial_days ?? 30 });
  const paddle = h('input', { value: p?.paddle_price_id || '', placeholder: 'pri_…', maxlength: 40, class: 'mono' });
  const def = h('input', { type: 'checkbox', checked: p?.is_default });
  const active = h('input', { type: 'checkbox', checked: p ? p.is_active : true });
  const err = alertBox('bad'); err.hidden = true;
  let m;
  const ok = h('button', { class: 'primary' }, 'Save');
  ok.addEventListener('click', () => busy(ok, async () => {
    const b = { name: name.value, price: Number(price.value || 0), currency: currency.value.toUpperCase(), interval: interval.value,
      max_branches: branches.value ? Number(branches.value) : null, max_staff: staff.value ? Number(staff.value) : null,
      trial_days: Number(trial.value || 0), is_default: def.checked, is_active: active.checked, paddle_price_id: paddle.value || null };
    if (p) await papi.put(`/plans/${p.id}`, b); else await papi.post('/plans', b);
    m.close(); done();
  }, err));
  m = modal(p ? `Edit ${p.name}` : 'Add plan', h('div', { class: 'stack' }, err, field('Name', name),
    h('div', { class: 'grid k3' }, field('Price', price), field('Currency', currency), field('Billed', interval)),
    h('div', { class: 'grid k3' }, field('Branches', branches), field('Staff accounts', staff), field('Free trial (days)', trial)),
    field('Paddle price ID', paddle, 'from Paddle, under Catalog. Its price must match the price above'),
    h('label', { class: 'check' }, def, ' New shops start on this plan'), h('label', { class: 'check' }, active, ' Offered')),
  { actions: [h('button', { onclick: () => m.close() }, 'Cancel'), ok] });
}

async function shopPlan(t, done) {
  const all = await papi.get('/plans');
  const plan = h('select', [h('option', { value: '' }, 'No plan (no limits)'), ...all.map((p) => h('option', { value: p.id, selected: p.id === t.plan_id }, p.name))]);
  const trial = h('input', { type: 'date', value: t.trial_ends_at ? t.trial_ends_at.slice(0, 10) : '' });
  const paid = h('input', { type: 'date', value: t.paid_until || '' });
  const acct = h('input', { value: t.stripe_account_id || '', placeholder: 'acct_…', class: 'mono' });
  const err = alertBox('bad'); err.hidden = true;
  let m;
  const ok = h('button', { class: 'primary' }, 'Save');
  ok.addEventListener('click', () => busy(ok, async () => {
    await papi.put(`/tenants/${t.id}/plan`, { plan_id: Number(plan.value) || null, trial_ends_at: trial.value ? `${trial.value}T23:59:00Z` : null, paid_until: paid.value || null });
    if ((acct.value || null) !== (t.stripe_account_id || null)) await papi.patch(`/tenants/${t.id}`, { stripe_account_id: acct.value });
    m.close(); toast('Saved.'); done();
  }, err));
  m = modal(`${t.name}: plan and payments`, h('div', { class: 'stack' }, err, field('Plan', plan),
    h('div', { class: 'grid k2' }, field('Free trial ends', trial), field('Paid up to', paid)),
    field('Stripe account for card payments', acct, 'from your Stripe Connect dashboard; customers’ online payments go to this account'),
    h('p', { class: 'muted small', style: { margin: 0 } }, 'Only link an account that belongs to this shop and is connected to your platform in Stripe.')),
  { actions: [h('button', { onclick: () => m.close() }, 'Cancel'), ok] });
}

// ---------------------------------------------------------------- reviews shops reported

async function reviews(body) {
  const rows = await papi.get('/reviews', { status: 'reported' });
  const decide = (r, status) => async () => {
    try { await papi.put(`/reviews/${r.id}`, { status }); toast(status === 'hidden' ? 'Review hidden.' : 'Review kept.'); reviews(body); } catch (e) { toast(e.message, true); }
  };
  clear(body, h('div', { class: 'stack' },
    h('p', { class: 'muted', style: { margin: 0 } }, 'Shops can’t delete reviews; they can report one here. Hide a review only if it breaks the rules (abuse, wrong shop, personal details), not because it’s negative.'),
    rows.length ? rows.map((r) => card(null, h('div', { class: 'stack', style: { gap: '6px' } },
      h('div', h('b', `${'★'.repeat(r.rating)}${'☆'.repeat(5 - r.rating)} ${r.author}`), h('span', { class: 'muted small' }, ` · ${r.shop} · ${f.date(r.created_at)}`)),
      r.comment ? h('div', r.comment) : h('div', { class: 'muted' }, 'No comment.'),
      h('div', { class: 'small' }, h('b', 'The shop says: '), r.report_reason),
      h('div', { class: 'row' }, h('button', { class: 'small danger', onclick: decide(r, 'hidden') }, 'Hide'), h('button', { class: 'small', onclick: decide(r, 'published') }, 'Keep'))))
    ) : h('div', { class: 'empty card' }, 'No reported reviews.')));
}

async function render(body) {
  const d = await papi.get('/tenants', { status: tab === 'all' ? '' : tab });
  const tabs = h('div', { class: 'seg' }, [['pending', `Waiting for approval (${d.summary.pending})`], ['approved', `On the map (${d.summary.approved})`],
    ['rejected', `Not listed (${d.summary.rejected})`], ['suspended', `Suspended (${d.summary.suspended})`], ['all', 'All']].map(([k, label]) =>
    h('button', { class: k === tab ? 'on' : '', onclick: () => { tab = k; render(body); } }, label)));
  const act = (t, change, msg) => async () => {
    try { await papi.patch(`/tenants/${t.id}`, change); toast(msg); render(body); } catch (e) { toast(e.message, true); }
  };
  const rows = table([
    { label: 'Shop', render: (t) => h('div', h('b', t.name), h('div', { class: 'muted small' }, `/s/${t.slug}/ · ${t.contact_email || ''}`)) },
    { label: 'Country', render: (t) => `${countryName(t.country)} · ${t.currency}` },
    { label: 'Signed up', render: (t) => f.date(t.created_at) },
    { label: 'Size', render: (t) => `${t.branches} branch${t.branches === 1 ? '' : 'es'} · ${t.staff} staff · ${t.orders} orders` },
    { label: 'Map', render: (t) => h('div', { class: 'row' }, badge(t.listing_status === 'approved' ? 'Listed' : t.listing_status === 'pending' ? 'Waiting' : 'Not listed',
      t.listing_status === 'approved' ? 'ok' : t.listing_status === 'pending' ? 'warn' : ''), t.verified ? badge('Verified', 'info') : null,
    t.status === 'suspended' ? badge('Suspended', 'bad') : null, t.email_verified ? null : badge('Email not confirmed', '')) },
    { label: '', render: (t) => h('div', { class: 'row', style: { justifyContent: 'flex-end' } },
      t.listing_status === 'approved' ? h('a', { href: `/l/${t.slug}`, target: '_blank' }, 'Public page') : null,
      t.listing_status !== 'approved' ? h('button', { class: 'small primary', onclick: act(t, { listing_status: 'approved' }, `${t.name} is on the map.`) }, 'Approve') : null,
      t.listing_status !== 'rejected' ? h('button', { class: 'small', onclick: () => reject(t, () => render(body)) }, t.listing_status === 'approved' ? 'Take off map' : 'Reject') : null,
      h('button', { class: 'small', onclick: () => shopPlan(t, () => render(body)) }, 'Plan'),
      h('button', { class: 'small', onclick: act(t, { verified: !t.verified }, t.verified ? 'Verified mark removed.' : `${t.name} is marked verified.`) }, t.verified ? 'Unverify' : 'Verify'),
      h('button', { class: 'small ' + (t.status === 'active' ? 'danger' : ''), onclick: act(t, { status: t.status === 'active' ? 'suspended' : 'active' },
        t.status === 'active' ? `${t.name} is suspended.` : `${t.name} is active again.`) }, t.status === 'active' ? 'Suspend' : 'Restore')) },
  ], d.tenants, { empty: 'No shops here.' });
  clear(body, h('div', { class: 'stack' }, tabs, card(null, rows)));
}

function reject(t, done) {
  const note = h('textarea', { maxlength: 300, placeholder: 'Why (the shop sees this in its settings)' });
  let m;
  const ok = h('button', { class: 'danger', onclick: () => busy(ok, async () => {
    await papi.patch(`/tenants/${t.id}`, { listing_status: 'rejected', listing_note: note.value });
    m.close(); done();
  }) }, 'Keep off the map');
  m = modal(`Keep ${t.name} off the map?`, h('div', { class: 'stack' }, h('p', { style: { margin: 0 } }, 'The shop can still use its account. It just won’t appear on the public map.'), field('Note', note)), { actions: [ok] });
}

function signIn() {
  const token = site.token;
  const email = h('input', { type: 'email', required: true, autocomplete: 'username' });
  const pw = h('input', { type: 'password', required: true, autocomplete: 'current-password' });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit', style: { width: '100%' } }, 'Sign in');
  const form = h('form', { class: 'stack' }, err, field('Email', email), field('Password', pw), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => { await papi.post('/login', { email: email.value, password: pw.value }); show(); }, err);
  });
  const forgot = h('a', { href: '#', onclick: (e) => {
    e.preventDefault();
    busy(btn, async () => {
      if (!email.value) throw new Error('Type your email first, then choose “Forgot your password?”.');
      const r = await papi.post('/forgot', { email: email.value });
      toast(r.message);
    }, err);
  } }, 'Forgot your password?');
  layout(token, 'admin', h('div', { class: 'page narrow' }, h('h1', { style: { marginBottom: '14px' } }, 'Platform admin'), card(null, h('div', { class: 'stack' }, form, h('div', { class: 'small' }, forgot)))));
  email.focus();
}

export async function reset([code]) {
  const token = site.token;
  const pw = h('input', { type: 'password', required: true, autocomplete: 'new-password', minlength: 10 });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit', style: { width: '100%' } }, 'Save new password');
  const form = h('form', { class: 'stack' }, err, field('New password', pw, 'at least 10 characters'), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => { await papi.post('/reset', { token: code, password: pw.value }); clear(form, alertBox('ok', 'Password changed. '), h('a', { href: '/admin' }, 'Sign in')); }, err);
  });
  layout(token, 'admin', h('div', { class: 'page narrow' }, h('h1', { style: { marginBottom: '14px' } }, 'Choose a new password'), card(null, form)));
}
