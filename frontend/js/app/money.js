// Money beyond one order: invoices for business customers, the end-of-day cash-up, promo codes, prepaid
// packages, tax rates, and the customer wallet (store credit, loyalty points, packages).
import { alertBox, badge, busy, card, clear, confirmBox, field, h, modal, pageHead, select, table, toast } from '../lib/dom.js';
import { COUNTER_METHODS, METHOD_LABEL, api, app, can, forget, go, myBranches } from './state.js';
import { branchSelect, formModal } from './floor.js';
import { printDoc } from './print.js';

const today = () => new Date().toLocaleDateString('en-CA', { timeZone: app.f.timezone });
const CREDIT_WHY = { package: 'Bought credit', refund: 'Refund', used: 'Used on an order', adjustment: 'Adjusted by staff', points: 'Turned in points', online: 'Paid online, not owed' };
const ISTATUS = { open: ['Open', 'warn'], paid: ['Paid', 'ok'], void: ['Void', ''] };

// ---------------------------------------------------------------- invoices

export async function invoices(_p, el, query) {
  let status = query.status ?? 'open';
  const body = h('div');
  const seg = h('div', { class: 'seg' });
  const load = async () => {
    const rows = await api.get('/invoices', { status });
    seg.replaceChildren(...[['open', 'Open'], ['paid', 'Paid'], ['void', 'Void'], ['', 'All']].map(([k, l]) =>
      h('button', { class: k === status ? 'on' : '', onclick: () => { status = k; load(); } }, l)));
    const owed = rows.filter((i) => i.status === 'open').reduce((a, i) => a + i.balance, 0);
    clear(body, status === 'open' && rows.length ? h('div', { class: 'filters' }, `Still owed on open invoices: `, h('b', app.f.money(owed))) : null,
      table([
        { label: 'Invoice', render: (i) => h('b', i.number) },
        { label: 'Customer', render: (i) => i.customer.name },
        { label: 'Issued', render: (i) => app.f.date(i.issued_on) },
        { label: 'Due', render: (i) => h('span', { class: i.overdue ? 'bad-text' : '' }, i.due_on ? app.f.date(i.due_on) : '—', i.overdue ? ' (overdue)' : '') },
        { label: 'Status', render: (i) => badge(...ISTATUS[i.status]) },
        { label: 'Total', num: true, render: (i) => app.f.money(i.total) },
        { label: 'Balance', num: true, render: (i) => (i.balance > 0 && i.status === 'open' ? h('b', app.f.money(i.balance)) : '—') },
      ], rows, { onRow: (i) => go(`invoices/${i.id}`), empty: 'No invoices here.' }));
  };
  const generate = async () => {
    const upTo = h('input', { type: 'date', value: today() });
    const r = await formModal('Invoice business customers', [h('p', { style: { margin: 0 } },
      'Every business customer gets one invoice for their completed orders that aren’t paid or invoiced yet.'), ['Orders completed up to', upTo]],
    () => api.post('/invoices/generate', { up_to: upTo.value }), { okLabel: 'Create invoices' });
    if (r) { toast(r.invoices.length ? `${r.invoices.length} invoice${r.invoices.length > 1 ? 's' : ''} created.` : 'Nothing to invoice.'); load(); }
  };
  clear(el, pageHead('Invoices', 'For business customers who take orders on account and pay monthly.',
    can('reports.view') ? h('button', { class: 'primary', onclick: generate }, 'Create invoices') : null),
  h('section', { class: 'card' }, h('div', { class: 'filters' }, seg), h('div', { class: 'bd flush' }, body)));
  await load();
}

export async function invoice({ id }, el) {
  const f = app.f;
  const inv = await api.get(`/invoices/${id}`);
  const reload = () => invoice({ id }, el);
  const doc = () => h('div', { class: 'p-receipt' },
    h('div', { class: 'p-receipt-head' }, h('div', h('div', { class: 'p-shop' }, app.shop.name),
      app.shop.tax_number ? h('div', `${app.shop.tax_name} no. ${app.shop.tax_number}`) : null,
      app.shop.contact_email ? h('div', app.shop.contact_email) : null, app.shop.contact_phone_display ? h('div', app.shop.contact_phone_display) : null),
    h('div', { style: { textAlign: 'right' } }, h('div', { class: 'p-title' }, 'Invoice'), h('div', `No. ${inv.number}`), h('div', `Issued ${f.date(inv.issued_on)}`),
      inv.due_on ? h('div', `Due ${f.date(inv.due_on)}`) : null)),
    h('div', { class: 'p-bill' }, h('div', h('b', 'Bill to'), h('div', inv.customer.name), inv.customer.address ? h('div', inv.customer.address) : null,
      inv.customer.tax_number ? h('div', `Tax no. ${inv.customer.tax_number}`) : null, inv.customer.email ? h('div', inv.customer.email) : null),
    inv.period_start ? h('div', `Orders from ${f.date(inv.period_start)} to ${f.date(inv.period_end)}`) : null),
    h('table', { class: 'p-table' }, h('thead', h('tr', h('th', 'Order'), h('th', 'Amount'))),
      h('tbody', inv.lines.map((l) => h('tr', h('td', l.description), h('td', f.money(l.amount)))))),
    h('div', { class: 'p-totals' }, h('div', { class: 'p-row big' }, h('span', 'Total'), h('span', f.money(inv.total))),
      h('div', { class: 'p-row' }, h('span', 'Paid'), h('span', f.money(inv.paid))),
      h('div', { class: 'p-row big' }, h('span', 'Balance due'), h('span', f.money(inv.balance)))),
    app.shop.receipt_footer ? h('div', { class: 'p-foot' }, app.shop.receipt_footer) : null);
  const pay = async () => {
    const amount = h('input', { type: 'number', min: 0, step: 1 / 10 ** f.digits, value: inv.balance });
    const method = select(COUNTER_METHODS.map((v) => ({ value: v, label: METHOD_LABEL[v] })), 'bank');
    const ref = h('input', { maxlength: 80, placeholder: 'Bank or cheque reference' });
    if (await formModal(`Payment on ${inv.number}`, [h('div', { class: 'grid k2' }, field('Amount', amount), field('How', method)), ['Reference', ref]],
      () => api.post(`/invoices/${inv.id}/payments`, { amount: Number(amount.value), method: method.value, reference: ref.value || null }))) { toast('Payment recorded.'); reload(); }
  };
  const voidIt = async () => {
    if (!(await confirmBox(`Void ${inv.number}?`, 'Its orders can be invoiced again. Payments already taken stay on the orders.', 'Void invoice', true))) return;
    try { await api.post(`/invoices/${inv.id}/void`); reload(); } catch (e) { toast(e.message, true); }
  };
  const link = async () => {
    try {
      const l = await api.post(`/invoices/${inv.id}/payment-link`);
      const input = h('input', { value: l.url, readonly: true });
      const m = modal('Online payment link', h('div', { class: 'stack' }, h('p', { style: { margin: 0 } }, `Send this to ${inv.customer.name} to pay ${f.money(l.amount)} by card.`), input),
        { actions: [h('button', { onclick: () => m.close() }, 'Close')] });
    } catch (e) { toast(e.message, true); }
  };
  clear(el, h('div', { class: 'crumbs' }, h('a', { href: '#/invoices' }, 'Invoices'), ' / ', inv.number),
    pageHead(h('span', inv.number, ' ', badge(...ISTATUS[inv.status])), h('a', { href: `#/customers/${inv.customer.id}` }, inv.customer.name),
      h('button', { onclick: () => printDoc(doc()) }, 'Print or save as PDF'),
      inv.status === 'open' && app.shop.online_payments_ready && app.shop.stripe_account_id && can('payments.counter') ? h('button', { onclick: link }, 'Payment link') : null,
      inv.status === 'open' && can('payments.counter') ? h('button', { class: 'primary', onclick: pay }, 'Record payment') : null,
      inv.status !== 'void' && can('payments.refund') ? h('button', { class: 'danger', onclick: voidIt }, 'Void') : null),
    h('div', { class: 'grid split' },
      card(null, h('div', { class: 'invoice-preview' }, doc())),
      h('div', { class: 'stack' },
        card('Orders', table([
          { label: 'Order', render: (l) => (l.order_id ? h('a', { href: `#/orders/${l.order_id}` }, l.description) : l.description) },
          { label: 'Amount', num: true, render: (l) => f.money(l.amount) },
        ], inv.lines)),
        card('Payments', table([
          { label: 'When', render: (p) => f.dateTime(p.at) },
          { label: 'How', render: (p) => (p.kind === 'refund' ? 'Refund · ' : '') + (METHOD_LABEL[p.method] || p.method) },
          { label: 'Ref', render: (p) => p.reference || '' },
          { label: 'Amount', num: true, render: (p) => (p.kind === 'refund' ? `− ${f.money(-p.amount)}` : f.money(p.amount)) },
        ], inv.payments, { empty: 'No payments yet.' })))));
}

// ---------------------------------------------------------------- cash-up

export async function cashUp(_p, el, query) {
  const f = app.f;
  const mine = myBranches();
  const branch = select(mine.map((b) => ({ value: b.id, label: b.name })), query.branch || app.branchId || mine[0]?.id);
  const day = h('input', { type: 'date', value: query.day || today(), max: today() });
  const body = h('div', { class: 'stack' });
  const load = async () => {
    const d = await api.get('/cash-up', { branch_id: branch.value, day: day.value });
    const float = h('input', { type: 'number', min: 0, step: 1 / 10 ** f.digits, value: d.done?.opening_float ?? '' });
    const counted = h('input', { type: 'number', min: 0, step: 1 / 10 ** f.digits, value: d.done?.counted_cash ?? '' });
    const note = h('input', { maxlength: 300, value: d.done?.note || '' });
    const diff = h('div', { class: 'kpi' });
    const sync = () => {
      const x = Number(counted.value || 0) - Number(float.value || 0) - d.expected_cash;
      clear(diff, h('div', { class: 'label' }, 'Difference'), h('div', { class: 'value ' + (Math.abs(x) > 0.004 ? 'bad-text' : '') },
        counted.value === '' ? '—' : `${x > 0 ? '+' : ''}${f.money(x)}`), h('div', { class: 'note' }, x < 0 ? 'short' : x > 0 ? 'over' : 'balanced'));
    };
    float.addEventListener('input', sync); counted.addEventListener('input', sync); sync();
    const err = alertBox('bad'); err.hidden = true;
    const save = h('button', { class: 'primary' }, d.done ? 'Save again' : 'Close the day');
    save.addEventListener('click', () => busy(save, async () => {
      await api.post('/cash-up', { branch_id: Number(branch.value), day: day.value, opening_float: Number(float.value || 0), counted_cash: Number(counted.value), note: note.value || null });
      toast('Cash-up saved.'); load();
    }, err));
    clear(body,
      h('div', { class: 'grid k3' },
        h('div', { class: 'card kpi' }, h('div', { class: 'label' }, 'Cash taken, less refunds'), h('div', { class: 'value' }, f.money(d.expected_cash))),
        h('div', { class: 'card kpi' }, h('div', { class: 'label' }, 'Other payments'), h('div', { class: 'note' },
          Object.entries(d.by_method).filter(([k]) => k !== 'cash').map(([k, v]) => h('div', `${METHOD_LABEL[k] || k}: ${f.money(v)}`)))),
        h('div', { class: 'card' }, diff)),
      card(d.done ? `Cashed up by ${d.done.user_name}` : 'Count the drawer', h('div', { class: 'stack' }, err,
        h('div', { class: 'grid k3' }, field('Float at opening', float), field('Cash counted now', counted), field('Note', note)), h('div', save))),
      card('Past days', table([
        { label: 'Day', render: (c) => f.date(c.day) },
        { label: 'Expected', num: true, render: (c) => f.money(c.expected_cash + c.opening_float) },
        { label: 'Counted', num: true, render: (c) => f.money(c.counted_cash) },
        { label: 'Difference', num: true, render: (c) => h('span', { class: c.difference ? 'bad-text' : '' }, f.money(c.difference)) },
        { label: 'By', render: (c) => c.user_name },
        { label: 'Note', render: (c) => c.note || '' },
      ], d.history, { empty: 'No cash-ups yet.' })));
  };
  for (const x of [branch, day]) x.addEventListener('change', load);
  clear(el, pageHead('Cash-up', 'Count the cash drawer at closing and see if it matches what was taken.'),
    h('div', { class: 'row', style: { marginBottom: '12px' } }, mine.length > 1 ? field('Branch', branch) : null, field('Day', day)), body);
  await load();
}

// ---------------------------------------------------------------- promo codes

export async function promos(_p, el) {
  const rows = await api.get('/promos');
  const reload = () => promos(_p, el);
  clear(el, pageHead('Promo codes', 'Customers say the code at the counter, and staff type it on the order.',
    can('catalog.edit') ? h('button', { class: 'primary', onclick: () => promoForm(null).then((ok) => ok && reload()) }, 'Add code') : null),
  card(null, table([
    { label: 'Code', render: (p) => h('b', { class: 'mono' }, p.code) },
    { label: 'Off', render: (p) => (p.kind === 'percent' ? `${app.f.num(p.value)}%` : app.f.money(p.value)) },
    { label: 'Conditions', render: (p) => [p.min_total ? `orders over ${app.f.money(p.min_total)}` : null, p.once_per_customer ? 'once per customer' : null,
      p.max_uses ? `first ${p.max_uses} uses` : null, p.ends_on ? `until ${app.f.date(p.ends_on)}` : null].filter(Boolean).join(', ') || 'none' },
    { label: 'Used', num: true, render: (p) => String(p.uses) },
    { label: '', render: (p) => (p.is_active ? badge('On', 'ok') : badge('Off', '')) },
  ], rows, { onRow: can('catalog.edit') ? (p) => promoForm(p).then((ok) => ok && reload()) : null, empty: 'No promo codes yet.' })));
}

function promoForm(p) {
  const code = h('input', { value: p?.code || '', maxlength: 30, required: true, style: { textTransform: 'uppercase' } });
  const desc = h('input', { value: p?.description || '', maxlength: 200 });
  const kind = select([{ value: 'percent', label: 'Percentage off' }, { value: 'amount', label: 'Fixed amount off' }], p?.kind || 'percent');
  const value = h('input', { type: 'number', min: 0, step: 'any', value: p?.value ?? '', required: true });
  const minTotal = h('input', { type: 'number', min: 0, step: 'any', value: p?.min_total ?? '' });
  const starts = h('input', { type: 'date', value: p?.starts_on || '' });
  const ends = h('input', { type: 'date', value: p?.ends_on || '' });
  const maxUses = h('input', { type: 'number', min: 1, value: p?.max_uses ?? '' });
  const once = h('input', { type: 'checkbox', checked: p?.once_per_customer });
  const active = h('input', { type: 'checkbox', checked: p ? p.is_active : true });
  const body = () => ({ code: code.value, description: desc.value || null, kind: kind.value, value: Number(value.value), min_total: minTotal.value || null,
    starts_on: starts.value || null, ends_on: ends.value || null, max_uses: maxUses.value ? Number(maxUses.value) : null,
    once_per_customer: once.checked, is_active: active.checked });
  return formModal(p ? `Edit ${p.code}` : 'Add promo code', [h('div', { class: 'grid k2' }, field('Code', code), field('Description', desc)),
    h('div', { class: 'grid k2' }, field('Kind', kind), field('Value', value)),
    h('div', { class: 'grid k2' }, field('Minimum order', minTotal, 'optional'), field('Total uses', maxUses, 'optional')),
    h('div', { class: 'grid k2' }, field('From', starts), field('Until', ends)),
    h('label', { class: 'check' }, once, ' Once per customer'), h('label', { class: 'check' }, active, ' Can be used now')],
  () => (p ? api.put(`/promos/${p.id}`, body()) : api.post('/promos', body())));
}

// ---------------------------------------------------------------- packages

export async function packages(_p, el) {
  const rows = await api.get('/packages');
  const reload = () => packages(_p, el);
  clear(el, pageHead('Packages', 'Prepaid bundles (for example 20 kg of wash & fold) and prepaid credit customers buy up front.',
    can('catalog.edit') ? h('button', { class: 'primary', onclick: () => packageForm(null).then((ok) => ok && reload()) }, 'Add package') : null),
  card(null, table([
    { label: 'Package', render: (p) => h('b', p.name) },
    { label: 'Price', num: true, render: (p) => app.f.money(p.price) },
    { label: 'Gives', render: (p) => (p.credit_amount ? `${app.f.money(p.credit_amount)} store credit` : `${app.f.num(p.quota_qty)} ${p.quota_unit}`) },
    { label: 'Valid', render: (p) => (p.valid_days ? `${p.valid_days} days` : 'No expiry') },
    { label: '', render: (p) => (p.is_active ? '' : badge('Not sold', '')) },
  ], rows, { onRow: can('catalog.edit') ? (p) => packageForm(p).then((ok) => ok && reload()) : null, empty: 'No packages yet.' })));
}

function packageForm(p) {
  const name = h('input', { value: p?.name || '', maxlength: 120, required: true });
  const kind = select([{ value: 'quota', label: 'A quantity of service' }, { value: 'credit', label: 'Store credit' }], p?.credit_amount ? 'credit' : 'quota');
  const price = h('input', { type: 'number', min: 0, step: 'any', value: p?.price ?? '', required: true });
  const credit = h('input', { type: 'number', min: 0, step: 'any', value: p?.credit_amount ?? '' });
  const qty = h('input', { type: 'number', min: 0, step: 'any', value: p?.quota_qty ?? '' });
  const unit = select(['kg', 'lb', 'item', 'load', 'pair', 'set'].map((u) => ({ value: u, label: u })), p?.quota_unit || app.shop.weight_unit);
  const days = h('input', { type: 'number', min: 1, value: p?.valid_days ?? '' });
  const active = h('input', { type: 'checkbox', checked: p ? p.is_active : true });
  const creditF = field('Credit given', credit, 'can be more than the price');
  const quotaF = h('div', { class: 'grid k2' }, field('Quantity', qty), field('Unit', unit));
  const sync = () => { creditF.hidden = kind.value !== 'credit'; quotaF.hidden = kind.value === 'credit'; };
  kind.addEventListener('change', sync); sync();
  const body = () => ({ name: name.value, price: Number(price.value), credit_amount: kind.value === 'credit' ? Number(credit.value) : null,
    quota_qty: kind.value === 'quota' ? Number(qty.value) : null, quota_unit: kind.value === 'quota' ? unit.value : null,
    valid_days: days.value ? Number(days.value) : null, is_active: active.checked });
  return formModal(p ? `Edit ${p.name}` : 'Add package', [['Name', name], h('div', { class: 'grid k2' }, field('Kind', kind), field('Price', price)),
    creditF, quotaF, ['Valid for (days)', days, 'empty for no expiry'], h('label', { class: 'check' }, active, ' On sale')],
  () => (p ? api.put(`/packages/${p.id}`, body()) : api.post('/packages', body())));
}

// ---------------------------------------------------------------- tax rates (a card on the settings page)

export async function taxRatesCard() {
  const box = h('div', { class: 'stack' });
  const load = async () => {
    const rows = await api.get('/tax-rates');
    clear(box, h('div', { class: 'muted small' }, `Services use the shop rate (${app.f.num(app.shop.tax_rate)}%) unless you give them one of these, on the Services page.`),
      table([
        { label: 'Name', render: (r) => r.name },
        { label: 'Rate', num: true, render: (r) => `${app.f.num(r.rate)}%` },
        { label: '', render: (r) => h('button', { class: 'small ghost', onclick: async () => {
          if (!(await confirmBox(`Remove ${r.name}?`, 'Services using it go back to the shop rate.', 'Remove', true))) return;
          try { await api.del(`/tax-rates/${r.id}`); forget('catalog'); load(); } catch (e) { toast(e.message, true); }
        } }, 'Remove') },
      ], rows, { empty: 'No other rates.' }),
      h('div', h('button', { class: 'small', onclick: async () => {
        const name = h('input', { maxlength: 60, required: true, placeholder: 'e.g. Reduced rate' });
        const rate = h('input', { type: 'number', min: 0, max: 100, step: 'any', required: true });
        if (await formModal('Add a tax rate', [h('div', { class: 'grid k2' }, field('Name', name), field('Rate (%)', rate))],
          () => api.post('/tax-rates', { name: name.value, rate: Number(rate.value) }))) { forget('catalog'); load(); }
      } }, 'Add a rate')));
  };
  await load();
  return card('Other tax rates', box);
}

// ---------------------------------------------------------------- customer wallet (a card on the customer page)

export async function walletCard(c, reload) {
  const f = app.f;
  const w = await api.get(`/customers/${c.id}/wallet`);
  const sell = async () => {
    const pkgs = (await api.get('/packages')).filter((p) => p.is_active);
    if (!pkgs.length) { toast('Set up packages first, under Prices > Packages.', true); return; }
    const pick = select(pkgs.map((p) => ({ value: p.id, label: `${p.name} · ${f.money(p.price)}` })), pkgs[0].id);
    const method = select(COUNTER_METHODS.map((v) => ({ value: v, label: METHOD_LABEL[v] })), 'cash');
    const branch = branchSelect();
    if (await formModal(`Sell a package to ${c.name}`, [['Package', pick], h('div', { class: 'grid k2' }, field('Paid by', method),
      myBranches().length > 1 ? field('Branch', branch) : h('div'))],
    () => api.post(`/customers/${c.id}/packages`, { package_id: Number(pick.value), method: method.value, branch_id: Number(branch.value) }), { okLabel: 'Sell' })) reload();
  };
  const adjust = async () => {
    const change = h('input', { type: 'number', step: 'any', required: true, placeholder: 'e.g. 100, or -50 to take off' });
    const reason = h('input', { maxlength: 60, value: 'goodwill' });
    if (await formModal(`Adjust ${c.name}’s store credit`, [['Amount', change], ['Reason', reason]],
      () => api.post(`/customers/${c.id}/credit`, { change: Number(change.value), reason: reason.value }))) reload();
  };
  const redeem = async () => {
    const pts = h('input', { type: 'number', min: 1, max: w.points, value: w.points });
    if (await formModal('Turn points into credit', [h('p', { style: { margin: 0 } }, `${c.name} has ${w.points} points, worth ${f.money(w.points_value)}.`), ['Points', pts]],
      () => api.post(`/customers/${c.id}/redeem`, { points: Number(pts.value) }), { okLabel: 'Redeem' })) reload();
  };
  return card('Wallet', h('div', { class: 'stack' },
    h('div', { class: 'grid k2' },
      h('div', { class: 'kpi', style: { padding: 0 } }, h('div', { class: 'label' }, 'Store credit'), h('div', { class: 'value' }, f.money(w.credit))),
      app.shop.loyalty_enabled ? h('div', { class: 'kpi', style: { padding: 0 } }, h('div', { class: 'label' }, 'Loyalty points'), h('div', { class: 'value' }, String(w.points)),
        h('div', { class: 'note' }, `worth ${f.money(w.points_value)}`)) : null),
    w.packages.length ? table([
      { label: 'Package', render: (p) => p.name },
      { label: 'Left', num: true, render: (p) => `${f.num(p.remaining)} ${p.unit}` },
      { label: 'Expires', render: (p) => (p.expires_on ? f.date(p.expires_on) : '—') },
    ], w.packages) : null,
    h('div', { class: 'row' },
      can('payments.counter') ? h('button', { class: 'small', onclick: sell }, 'Sell package') : null,
      can('payments.refund') ? h('button', { class: 'small', onclick: adjust }, 'Adjust credit') : null,
      app.shop.loyalty_enabled && w.points > 0 && can('payments.counter') ? h('button', { class: 'small', onclick: redeem }, 'Redeem points') : null),
    w.credit_history.length ? h('details', h('summary', 'Credit history'), table([
      { label: 'When', render: (e) => f.dateTime(e.at) },
      { label: 'Why', render: (e) => CREDIT_WHY[e.reason] || e.reason },
      { label: 'Change', num: true, render: (e) => `${e.change > 0 ? '+' : ''}${f.money(e.change)}` },
    ], w.credit_history)) : null));
}

