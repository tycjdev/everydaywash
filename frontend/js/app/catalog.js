// Services and prices, categories, turnaround options and price lists.
import { ICONS, alertBox, badge, busy, card, clear, confirmBox, field, h, modal, pageHead, select, svg, table, toast } from '../lib/dom.js';
import { KIND_LABEL, UNIT_LABEL, per } from '../lib/fmt.js';
import { api, app, can, catalog, forget } from './state.js';

export async function services(_p, el) {
  forget('catalog');
  const cat = await catalog();
  const f = app.f;
  const edit = can('catalog.edit');
  const reload = () => { forget('catalog'); services(_p, el); };
  const groups = cat.categories.map((c) => {
    const rows = cat.services.filter((s) => s.category_id === c.id);
    return card(h('span', c.name, ' ', h('span', { class: 'badge' }, KIND_LABEL[c.kind] || c.kind)), table([
      { label: 'Code', render: (s) => h('span', { class: 'mono' }, s.code) },
      { label: 'Service', render: (s) => h('div', h('b', s.name), s.description ? h('div', { class: 'muted small' }, s.description) : null) },
      { label: 'Price', num: true, render: (s) => (s.price ? `${f.money(s.price)} ${per(s.unit)}` : h('span', { class: 'bad-text' }, 'No price')) },
      { label: 'Minimum', num: true, render: (s) => (s.min_qty ? `${f.num(s.min_qty)} ${s.unit}` : '—') },
      { label: '', render: (s) => h('div', { class: 'row', style: { gap: '4px' } }, s.is_addon ? badge('Add-on', 'info') : null,
        !s.taxable ? badge('No tax') : null, !s.is_public ? badge('Hidden') : null, !s.is_active ? badge('Off', 'bad') : null) },
    ], rows, { onRow: edit ? (s) => serviceModal(cat, s, reload) : null, empty: 'No services in this category.' }),
    edit ? h('button', { class: 'small', onclick: () => categoryModal(c, reload) }, 'Rename') : null,
    edit ? h('button', { class: 'small', onclick: () => serviceModal(cat, { category_id: c.id }, reload) }, svg(ICONS.plus), 'Service') : null);
  });
  const turn = card('Turnaround and express', table([
    { label: 'Option', render: (t) => h('b', t.name) },
    { label: 'Ready in', render: (t) => (t.hours < 48 ? `${t.hours} hours` : `${f.num(t.hours / 24, 1)} days`) },
    { label: 'Surcharge', render: (t) => [Number(t.surcharge_percent) ? `+${f.num(t.surcharge_percent)}%` : null, Number(t.surcharge_flat) ? `+${f.money(t.surcharge_flat)}` : null].filter(Boolean).join(' and ') || 'None' },
    { label: '', render: (t) => h('div', { class: 'row', style: { gap: '4px' } }, t.is_default ? badge('Default', 'ok') : null, !t.is_active ? badge('Off', 'bad') : null) },
  ], cat.turnaround, { onRow: edit ? (t) => turnModal(t, reload) : null }),
  edit ? h('button', { class: 'small', onclick: () => turnModal({}, reload) }, svg(ICONS.plus), 'Option') : null);
  clear(el, pageHead('Services & prices', `Prices in ${app.shop.currency}, ${app.shop.prices_include_tax ? `including ${app.shop.tax_name}` : `before ${app.shop.tax_name}`}. Services without a price stay off your public page.`,
    edit ? h('button', { onclick: () => categoryModal({}, reload) }, svg(ICONS.plus), 'Category') : null,
    edit ? h('button', { class: 'primary', onclick: () => serviceModal(cat, {}, reload) }, svg(ICONS.plus), 'Service') : null),
  h('div', { class: 'stack' }, turn, ...groups));
}

function serviceModal(cat, s, done) {
  const isNew = !s.id;
  const category = select(cat.categories.map((c) => ({ value: c.id, label: c.name })), s.category_id);
  const code = h('input', { value: s.code || '', maxlength: 20, class: 'mono' });
  const name = h('input', { value: s.name || '', maxlength: 120 });
  if (!s.id) { // suggest a code from the name until someone types their own
    let own = false;
    code.addEventListener('input', () => { own = true; });
    name.addEventListener('input', () => { if (!own) code.value = name.value.normalize('NFKD').toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 4); });
  }
  const desc = h('input', { value: s.description || '', maxlength: 500 });
  const unit = select(cat.units.map((u) => ({ value: u, label: u === 'item' ? 'per item' : `per ${UNIT_LABEL[u]}` })), s.unit || app.shop.weight_unit);
  const price = h('input', { type: 'number', min: 0, step: 1 / 10 ** app.f.digits, value: s.price ?? '' });
  const minq = h('input', { type: 'number', min: 0, step: '0.1', value: s.min_qty ?? '' });
  const cb = (k, d) => h('input', { type: 'checkbox', checked: s[k] ?? d });
  const addon = cb('is_addon', false), taxable = cb('taxable', true), pub = cb('is_public', true), active = cb('is_active', true);
  const sort = h('input', { type: 'number', value: s.sort ?? 0 });
  const rate = select([{ value: '', label: `Shop rate (${app.f.num(app.shop.tax_rate)}%)` }], s.tax_rate_id || '');
  api.get('/tax-rates').then((rows) => {
    for (const r of rows) rate.append(h('option', { value: r.id, selected: r.id === s.tax_rate_id }, `${r.name} (${app.f.num(r.rate)}%)`));
    rateField.hidden = !rows.length;
  }).catch(() => {});
  const rateField = field('Tax rate', rate);
  rateField.hidden = true;
  const err = alertBox('bad'); err.hidden = true;
  let m;
  const ok = h('button', { class: 'primary' }, isNew ? 'Add service' : 'Save');
  ok.addEventListener('click', () => busy(ok, async () => {
    const body = { category_id: Number(category.value), code: code.value, name: name.value, description: desc.value || null, unit: unit.value,
      price: Number(price.value || 0), min_qty: minq.value ? Number(minq.value) : null, is_addon: addon.checked, taxable: taxable.checked,
      tax_rate_id: Number(rate.value) || null, is_public: pub.checked, is_active: active.checked, sort: Number(sort.value || 0) };
    if (isNew) await api.post('/services', body); else await api.put(`/services/${s.id}`, body);
    m.close(); toast('Saved.'); done();
  }, err));
  const del = isNew ? null : h('button', { class: 'danger', onclick: async () => {
    if (!(await confirmBox('Remove this service?', `${s.name} is removed. If it was used on orders it is switched off instead.`, 'Remove', true))) return;
    const r = await api.del(`/services/${s.id}`); m.close(); toast(r.message); done();
  } }, 'Remove');
  m = modal(isNew ? 'New service' : `Edit ${s.name}`, h('div', { class: 'stack' }, err,
    h('div', { class: 'form-grid' }, h('div', { class: 'wide' }, field('Name', name)), field('Code', code, 'short, for staff'), field('Category', category),
      field('Price', price, app.shop.currency), field('Charged', unit), field('Minimum quantity', minq, 'optional'), field('Order on lists', sort), rateField,
      h('div', { class: 'wide' }, field('Description', desc, 'shown on your public page'))),
    h('div', { class: 'row' }, h('label', { class: 'check' }, addon, 'Add-on'), h('label', { class: 'check' }, taxable, `${app.shop.tax_name} applies`),
      h('label', { class: 'check' }, pub, 'Show on public page'), h('label', { class: 'check' }, active, 'Available'))),
  { wide: true, actions: [del, h('span', { class: 'grow' }), h('button', { onclick: () => m.close() }, 'Cancel'), ok].filter(Boolean) });
}

function categoryModal(c, done) {
  const name = h('input', { value: c.name || '', maxlength: 80 });
  const kind = select(Object.entries(KIND_LABEL).map(([value, label]) => ({ value, label })), c.kind || 'other');
  const sort = h('input', { type: 'number', value: c.sort ?? 0 });
  const err = alertBox('bad'); err.hidden = true;
  let m;
  const ok = h('button', { class: 'primary' }, c.id ? 'Save' : 'Add category');
  ok.addEventListener('click', () => busy(ok, async () => {
    const body = { name: name.value, kind: kind.value, sort: Number(sort.value || 0) };
    if (c.id) await api.put(`/categories/${c.id}`, body); else await api.post('/categories', body);
    m.close(); done();
  }, err));
  const del = c.id ? h('button', { class: 'danger', onclick: () => busy(del, async () => { await api.del(`/categories/${c.id}`); m.close(); done(); }, err) }, 'Remove') : null;
  m = modal(c.id ? `Category ${c.name}` : 'New category', h('div', { class: 'stack' }, err, field('Name', name),
    field('Type', kind, 'used for the filters on the public map'), field('Order', sort)), { actions: [del, h('span', { class: 'grow' }), ok].filter(Boolean) });
}

function turnModal(t, done) {
  const name = h('input', { value: t.name || '', maxlength: 60 });
  const hours = h('input', { type: 'number', min: 1, value: t.hours ?? 48 });
  const pct = h('input', { type: 'number', min: 0, step: '0.5', value: t.surcharge_percent ?? 0 });
  const flat = h('input', { type: 'number', min: 0, step: 1 / 10 ** app.f.digits, value: t.surcharge_flat ?? 0 });
  const dflt = h('input', { type: 'checkbox', checked: t.is_default });
  const active = h('input', { type: 'checkbox', checked: t.is_active ?? true });
  const sort = h('input', { type: 'number', value: t.sort ?? 0 });
  const err = alertBox('bad'); err.hidden = true;
  let m;
  const ok = h('button', { class: 'primary' }, t.id ? 'Save' : 'Add option');
  ok.addEventListener('click', () => busy(ok, async () => {
    const body = { name: name.value, hours: Number(hours.value), surcharge_percent: Number(pct.value || 0), surcharge_flat: Number(flat.value || 0),
      is_default: dflt.checked, is_active: active.checked, sort: Number(sort.value || 0) };
    if (t.id) await api.put(`/turnaround/${t.id}`, body); else await api.post('/turnaround', body);
    m.close(); done();
  }, err));
  m = modal(t.id ? `Edit ${t.name}` : 'New turnaround option', h('div', { class: 'stack' }, err,
    h('div', { class: 'form-grid' }, h('div', { class: 'wide' }, field('Name', name)), field('Ready in (hours)', hours), field('Order', sort),
      field('Surcharge %', pct), field('Fixed surcharge', flat, app.shop.currency)),
    h('div', { class: 'row' }, h('label', { class: 'check' }, dflt, 'Default for new orders'), h('label', { class: 'check' }, active, 'Available'))),
  { actions: [ok] });
}

export async function priceLists(_p, el) {
  forget('catalog');
  const cat = await catalog();
  const reload = () => priceLists(_p, el);
  clear(el, pageHead('Price lists', 'Special prices for groups of customers (like business accounts) or for one branch. Services left out use their normal price.',
    h('button', { class: 'primary', onclick: () => listModal(cat, { prices: {} }, reload) }, svg(ICONS.plus), 'Price list')),
  card(null, table([
    { label: 'Name', render: (p) => h('b', p.name) },
    { label: 'Used for', render: (p) => (p.branch_id ? `Every order at ${app.branches.find((b) => b.id === p.branch_id)?.name || 'a branch'}` : 'Customers you assign it to') },
    { label: 'Special prices', num: true, render: (p) => String(Object.keys(p.prices).length) },
    { label: '', render: (p) => (p.is_active ? '' : badge('Off', 'bad')) },
  ], cat.price_lists, { onRow: (p) => listModal(cat, p, reload), empty: 'No price lists yet. Everyone pays your normal prices.' })));
}

function listModal(cat, p, done) {
  const f = app.f;
  const name = h('input', { value: p.name || '', maxlength: 80 });
  const branch = select([{ value: '', label: 'Customers I assign it to' }, ...app.branches.map((b) => ({ value: b.id, label: `Every order at ${b.name}` }))], p.branch_id || '');
  const active = h('input', { type: 'checkbox', checked: p.is_active ?? true });
  const inputs = {};
  const rows = cat.services.filter((s) => s.is_active).map((s) => {
    inputs[s.id] = h('input', { type: 'number', min: 0, step: 1 / 10 ** f.digits, value: p.prices[s.id] ?? '', placeholder: f.money(s.price), style: { width: '130px' } });
    return h('tr', h('td', s.name), h('td', { class: 'muted' }, `${f.money(s.price)} ${per(s.unit)}`), h('td', inputs[s.id]));
  });
  const err = alertBox('bad'); err.hidden = true;
  let m;
  const ok = h('button', { class: 'primary' }, p.id ? 'Save' : 'Add price list');
  ok.addEventListener('click', () => busy(ok, async () => {
    const prices = Object.fromEntries(Object.entries(inputs).filter(([, i]) => i.value !== '').map(([k, i]) => [k, Number(i.value)]));
    const body = { name: name.value, branch_id: Number(branch.value) || null, is_active: active.checked, prices };
    if (p.id) await api.put(`/price-lists/${p.id}`, body); else await api.post('/price-lists', body);
    forget('catalog'); m.close(); done();
  }, err));
  const del = p.id ? h('button', { class: 'danger', onclick: async () => {
    if (!(await confirmBox('Remove this price list?', 'Customers on it go back to normal prices. Past orders keep their prices.', 'Remove', true))) return;
    await api.del(`/price-lists/${p.id}`); forget('catalog'); m.close(); done();
  } }, 'Remove') : null;
  m = modal(p.id ? p.name : 'New price list', h('div', { class: 'stack' }, err,
    h('div', { class: 'form-grid' }, field('Name', name), field('Applies to', branch)), h('label', { class: 'check' }, active, 'In use'),
    h('div', { class: 'table-wrap', style: { maxHeight: '45vh', overflowY: 'auto' } }, h('table', { class: 't' },
      h('thead', h('tr', h('th', 'Service'), h('th', 'Normal price'), h('th', 'Price on this list'))), h('tbody', rows)))),
  { wide: true, actions: [del, h('span', { class: 'grow' }), ok].filter(Boolean) });
}
