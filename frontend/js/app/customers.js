// Customers: search, their details and preferences, and their orders.
import { walletCard } from './money.js';
import { pickupForm } from './delivery.js';
import { formModal } from './floor.js';
import { ICONS, alertBox, busy, card, clear, debounce, field, h, modal, pageHead, pager, select, svg, table, toast } from '../lib/dom.js';
import { STATUS, api, app, can, catalog, go } from './state.js';

const PREFS = [['detergent', 'Detergent'], ['softener', 'Softener'], ['water', 'Water temperature'], ['drying', 'Drying'],
  ['fold', 'Folding'], ['starch', 'Starch'], ['hangers', 'Hangers'], ['other', 'Other']];

export async function list(_p, el, query) {
  const f = app.f;
  let page = 1;
  const q = h('input', { type: 'search', value: query.q || '', placeholder: 'Name, phone, email or customer code' });
  const body = h('div');
  const load = async () => {
    const d = await api.get('/customers', { q: q.value, page });
    clear(body, table([
      { label: 'Code', render: (c) => h('span', { class: 'mono' }, c.code) },
      { label: 'Name', render: (c) => h('div', h('b', c.name), c.is_business ? h('span', { class: 'badge info', style: { marginLeft: '6px' } }, 'Business') : null) },
      { label: 'Phone', render: (c) => c.phone_display || '—' },
      { label: 'Email', render: (c) => c.email || '—' },
      { label: 'Orders', num: true, render: (c) => f.int(c.orders) },
      { label: 'Last order', render: (c) => (c.last_order_at ? f.date(c.last_order_at) : '—') },
      { label: 'Owes', num: true, render: (c) => (c.balance > 0 ? h('b', f.money(c.balance)) : '—') },
    ], d.rows, { onRow: (c) => go(`customers/${c.id}`), empty: q.value ? 'No customer matches.' : 'No customers yet.' }),
    d.total > d.per_page ? pager(d, (p) => { page = p; load(); }) : null);
  };
  q.addEventListener('input', debounce(() => { page = 1; load(); }, 300));
  clear(el, pageHead('Customers', null, can('customers.edit') ? h('button', { class: 'primary', onclick: async () => {
    const c = await customerModal(null);
    if (c) go(`customers/${c.id}`);
  } }, svg(ICONS.plus), 'New customer') : null),
  h('section', { class: 'card' }, h('div', { class: 'filters' }, q), h('div', { class: 'bd flush' }, body)));
  await load();
}

export async function detail({ id }, el) {
  const f = app.f;
  const c = await api.get(`/customers/${id}`);
  const cat = await catalog();
  const pl = cat.price_lists.find((p) => p.id === c.price_list_id);
  clear(el,
    h('div', { class: 'crumbs' }, h('a', { href: '#/customers' }, 'Customers'), ' / ', c.code),
    pageHead(c.name, [c.code, c.phone_display, c.email].filter(Boolean).join(' · '),
      can('orders.create') ? h('a', { class: 'btn primary', href: '#/orders/new', onclick: () => { sessionStorage.setItem('fw:new-order-customer', JSON.stringify(c)); } }, svg(ICONS.plus), 'New order') : null,
      can('customers.edit') ? h('button', { onclick: async () => { if (await customerModal(c)) detail({ id }, el); } }, 'Edit') : null),
    h('div', { class: 'grid split' },
      card(`Orders (${c.orders})`, table([
        { label: 'Ticket', render: (o) => h('b', o.ticket) },
        { label: 'Status', render: (o) => h('span', { class: `badge s-${o.status}` }, STATUS[o.status]) },
        { label: 'Received', render: (o) => f.date(o.received_at) },
        { label: 'Total', num: true, render: (o) => f.money(o.total) },
        { label: 'Balance', num: true, render: (o) => (o.balance > 0 && o.status !== 'cancelled' ? h('b', f.money(o.balance)) : '—') },
      ], c.history, { onRow: (o) => go(`orders/${o.id}`), empty: 'No orders yet.' })),
      h('div', { class: 'stack' },
        card('Details', h('dl', { class: 'facts' },
          h('dt', 'Phone'), h('dd', c.phone ? h('a', { href: `tel:${c.phone}` }, c.phone_display) : '—'),
          h('dt', 'Email'), h('dd', c.email || '—'),
          h('dt', 'Address'), h('dd', [c.address_line1, c.address_line2, c.city, c.postal_code].filter(Boolean).join(', ') || '—'),
          h('dt', 'Prices'), h('dd', pl ? pl.name : 'Standard'),
          h('dt', 'Owes'), h('dd', c.balance > 0 ? h('b', f.money(c.balance)) : 'Nothing'),
          h('dt', 'Messages'), h('dd', [c.notify_sms ? 'SMS' : null, c.notify_email ? 'email' : null].filter(Boolean).join(' and ') || 'None'),
          h('dt', 'Marketing'), h('dd', [c.marketing_sms ? 'SMS' : null, c.marketing_email ? 'email' : null].filter(Boolean).join(' and ') || 'Not agreed'),
          c.tax_number ? [h('dt', 'Tax number'), h('dd', c.tax_number)] : null,
          h('dt', 'Customer since'), h('dd', f.date(c.created_at)))),
        card('Preferences', Object.keys(c.preferences || {}).length || c.notes
          ? h('dl', { class: 'facts' }, PREFS.filter(([k]) => c.preferences[k]).map(([k, label]) => [h('dt', label), h('dd', c.preferences[k])]),
            c.notes ? [h('dt', 'Notes'), h('dd', c.notes)] : null)
          : h('div', { class: 'muted' }, 'None saved.')),
        await walletCard(c, () => detail({ id }, el)),
        await addressesCard(c, () => detail({ id }, el)),
        c.is_business && can('reports.view') ? card('Invoices', h('a', { href: `#/invoices?status=` }, 'See invoices')) : null,
        can('deliveries.manage') ? h('div', h('button', { onclick: async () => { if (await pickupForm(null, { customer: c })) toast('Pickup added.'); } }, 'Book a pickup')) : null)));
}

async function addressesCard(c, reload) {
  const rows = await api.get(`/customers/${c.id}/addresses`);
  const form = (a) => {
    const label = h('input', { value: a?.label || '', maxlength: 40, required: true, placeholder: 'Home, Office, Mum’s' });
    const line1 = h('input', { value: a?.address_line1 || '', maxlength: 200, required: true });
    const city = h('input', { value: a?.city || '', maxlength: 100 });
    const notes = h('input', { value: a?.notes || '', maxlength: 200, placeholder: 'Gate code, floor' });
    const body = () => ({ label: label.value, address_line1: line1.value, city: city.value || null, notes: notes.value || null, is_default: false });
    return formModal(a ? `Edit ${a.label}` : 'Add an address', [h('div', { class: 'grid k2' }, field('Name', label), field('City', city)),
      ['Address', line1], ['Notes for the driver', notes]],
    () => (a ? api.put(`/customers/${c.id}/addresses/${a.id}`, body()) : api.post(`/customers/${c.id}/addresses`, body())));
  };
  return card('Other addresses', h('div', { class: 'stack', style: { gap: '6px' } },
    rows.length ? rows.map((a) => h('div', { class: 'row' }, h('div', { class: 'grow' }, h('b', a.label), ` · ${a.text}`, a.notes ? h('div', { class: 'muted small' }, a.notes) : null),
      can('customers.edit') ? h('button', { class: 'small ghost', onclick: () => form(a).then((ok) => ok && reload()) }, 'Edit') : null,
      can('customers.edit') ? h('button', { class: 'small ghost', 'aria-label': `Remove ${a.label}`, onclick: async () => {
        try { await api.del(`/customers/${c.id}/addresses/${a.id}`); reload(); } catch (e) { toast(e.message, true); }
      } }, '✕') : null))
      : h('div', { class: 'muted small' }, 'For pickups at work or a second home.'),
    can('customers.edit') ? h('div', h('button', { class: 'small', onclick: () => form(null).then((ok) => ok && reload()) }, 'Add address')) : null));
}

// A search box that finds a customer by name, phone or code, for the order form.
export function customerPicker(onPick, { autofocus } = {}) {
  const input = h('input', { type: 'search', placeholder: 'Search by name, phone or customer code', autocomplete: 'off', 'aria-label': 'Find a customer' });
  const menu = h('div', { class: 'geo-results', hidden: true });
  let rows = [];
  let at = 0;
  const draw = () => {
    menu.replaceChildren(...rows.map((c, i) => h('button', { type: 'button', class: i === at ? 'on' : '', onclick: () => pick(c) },
      h('b', c.name), h('span', { class: 'muted' }, `  ${[c.phone_display, c.code].filter(Boolean).join(' · ')}`))));
    menu.hidden = !rows.length;
  };
  const pick = (c) => { menu.hidden = true; onPick(c); };
  input.addEventListener('input', debounce(async () => {
    if (input.value.trim().length < 2) { rows = []; draw(); return; }
    rows = (await api.get('/customers', { q: input.value })).rows.slice(0, 8);
    at = 0;
    draw();
    if (!rows.length) {
      menu.replaceChildren(h('div', { class: 'muted', style: { padding: '8px' } }, 'No customer matches. Add them as new.'));
      menu.hidden = false;
    }
  }, 200));
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { at = Math.min(rows.length - 1, at + 1); draw(); e.preventDefault(); }
    if (e.key === 'ArrowUp') { at = Math.max(0, at - 1); draw(); e.preventDefault(); }
    if (e.key === 'Enter' && rows[at]) { e.preventDefault(); pick(rows[at]); }
  });
  const preset = sessionStorage.getItem('fw:new-order-customer');
  if (preset) { sessionStorage.removeItem('fw:new-order-customer'); setTimeout(() => onPick(JSON.parse(preset)), 0); }
  if (autofocus) setTimeout(() => input.focus(), 50);
  return h('div', { class: 'picker' }, input, menu);
}

export async function customerModal(c) {
  const cat = await catalog();
  return new Promise((resolve) => {
    const v = (k) => c?.[k] ?? '';
    const name = h('input', { value: v('name'), required: true, maxlength: 120 });
    const phone = h('input', { type: 'tel', value: c?.phone_display || '', maxlength: 30, placeholder: 'Local number, or + and country code' });
    const email = h('input', { type: 'email', value: v('email') });
    const a1 = h('input', { value: v('address_line1'), maxlength: 200 });
    const a2 = h('input', { value: v('address_line2'), maxlength: 200 });
    const city = h('input', { value: v('city'), maxlength: 100 });
    const postal = h('input', { value: v('postal_code'), maxlength: 20 });
    const notes = h('textarea', { maxlength: 1000 }, v('notes'));
    const prefs = Object.fromEntries(PREFS.map(([k]) => [k, h('input', { value: c?.preferences?.[k] || '', maxlength: 200 })]));
    const plist = select([{ value: '', label: 'Standard prices' }, ...cat.price_lists.filter((p) => !p.branch_id).map((p) => ({ value: p.id, label: p.name }))], c?.price_list_id || '');
    const cb = (k, dflt) => h('input', { type: 'checkbox', checked: c ? c[k] : dflt });
    const checks = { notify_sms: cb('notify_sms', true), notify_email: cb('notify_email', true), marketing_sms: cb('marketing_sms', false),
      marketing_email: cb('marketing_email', false), is_business: cb('is_business', false), is_active: cb('is_active', true) };
    const taxNo = h('input', { value: v('tax_number'), maxlength: 40 });
    const err = alertBox('bad'); err.hidden = true;
    let m;
    const ok = h('button', { class: 'primary' }, c ? 'Save' : 'Add customer');
    ok.addEventListener('click', () => busy(ok, async () => {
      const body = { name: name.value, phone: phone.value || null, email: email.value || null, address_line1: a1.value || null,
        address_line2: a2.value || null, city: city.value || null, postal_code: postal.value || null, notes: notes.value || null,
        preferences: Object.fromEntries(Object.entries(prefs).map(([k, x]) => [k, x.value.trim()]).filter(([, x]) => x)),
        price_list_id: Number(plist.value) || null, tax_number: taxNo.value || null,
        ...Object.fromEntries(Object.entries(checks).map(([k, x]) => [k, x.checked])) };
      const saved = c ? await api.put(`/customers/${c.id}`, body) : await api.post('/customers', body);
      m.close();
      resolve(saved);
    }, err));
    const body = h('div', { class: 'stack' }, err,
      h('div', { class: 'form-grid' }, h('div', { class: 'wide' }, field('Name', name)), field('Phone', phone), field('Email', email),
        h('div', { class: 'wide' }, field('Address', a1)), h('div', { class: 'wide' }, field('Address line 2', a2)), field('City', city), field('Postal code', postal)),
      h('details', h('summary', 'Preferences and notes'), h('div', { class: 'form-grid', style: { marginTop: '10px' } },
        PREFS.map(([k, label]) => field(label, prefs[k])), h('div', { class: 'wide' }, field('Notes', notes)))),
      h('details', h('summary', 'Prices, messages and account'), h('div', { class: 'stack', style: { marginTop: '10px' } },
        h('div', { class: 'form-grid' }, field('Price list', plist), field('Tax number', taxNo)),
        h('div', { class: 'row' }, h('label', { class: 'check' }, checks.notify_sms, 'Order updates by SMS'), h('label', { class: 'check' }, checks.notify_email, 'Order updates by email')),
        h('div', { class: 'row' }, h('label', { class: 'check' }, checks.marketing_sms, 'Agreed to marketing by SMS'), h('label', { class: 'check' }, checks.marketing_email, 'Agreed to marketing by email')),
        h('div', { class: 'row' }, h('label', { class: 'check' }, checks.is_business, 'Business account'), h('label', { class: 'check' }, checks.is_active, 'Active')))));
    m = modal(c ? `Edit ${c.name}` : 'New customer', body, { wide: true, actions: [h('button', { onclick: () => { m.close(); resolve(null); } }, 'Cancel'), ok] });
  });
}
