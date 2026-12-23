// Orders: the list, the counter's order form, the order page, status changes and payments.
import { ICONS, alertBox, badge, busy, card, clear, confirmBox, debounce, field, h, modal, pageHead, pager, select, svg, table, toast } from '../lib/dom.js';
import { per } from '../lib/fmt.js';
import { COUNTER_METHODS, FLOW, METHOD_LABEL, SLUG, STATUS, api, app, can, catalog, go, myBranches, nextStatus } from './state.js';
import { customerModal, customerPicker } from './customers.js';
import { printOrder } from './print.js';

// ---------------------------------------------------------------- list

const FILTERS = [['active', 'Open'], ['ready', 'Ready'], ['overdue', 'Overdue'], ['unpaid', 'Unpaid'], ['completed', 'Completed'],
  ['cancelled', 'Cancelled'], ['', 'All']];

export async function list(_p, el, query) {
  const f = app.f;
  let status = query.status ?? 'active';
  let page = 1;
  const q = h('input', { type: 'search', value: query.q || '', placeholder: 'Ticket, customer name, phone or tag' });
  const seg = h('div', { class: 'seg' });
  const body = h('div');
  const load = async () => {
    const d = await api.get('/orders', { status, q: q.value, page, branch_id: app.branchId });
    seg.replaceChildren(...FILTERS.map(([k, label]) => h('button', { class: k === status ? 'on' : '', onclick: () => { status = k; page = 1; load(); } }, label)));
    clear(body, table([
      { label: 'Ticket', render: (o) => h('b', o.ticket) },
      { label: 'Customer', render: (o) => h('div', o.customer.name, h('div', { class: 'muted small' }, o.customer.phone_display || '')) },
      { label: 'Items', render: (o) => h('span', { class: 'small' }, o.item_summary) },
      { label: 'Status', render: (o) => statusBadge(o) },
      { label: 'Received', render: (o) => f.dayTime(o.received_at) },
      { label: 'Due', render: (o) => h('span', { class: o.overdue ? 'bad-text' : '' }, ['completed', 'cancelled'].includes(o.status) ? '—' : f.dayTime(o.due_at)) },
      { label: 'Total', num: true, render: (o) => f.money(o.total) },
      { label: 'Balance', num: true, render: (o) => (o.balance > 0 && o.status !== 'cancelled' ? h('b', f.money(o.balance)) : h('span', { class: 'muted' }, '—')) },
    ], d.rows, { onRow: (o) => go(`orders/${o.id}`), empty: 'No orders here.' }), d.total > d.per_page ? pager(d, (p) => { page = p; load(); }) : null);
  };
  q.addEventListener('input', debounce(() => { page = 1; load(); }, 300));
  clear(el, pageHead('Orders', null, can('orders.create') ? h('a', { class: 'btn primary', href: '#/orders/new' }, svg(ICONS.plus), 'New order') : null),
    h('section', { class: 'card' }, h('div', { class: 'filters' }, q, seg), h('div', { class: 'bd flush' }, body)));
  await load();
}

export function taxRows(taxes, row) {
  return Object.entries(taxes || {}).map(([rate, amt]) => row(`${app.shop.tax_name} ${app.f.num(rate)}%`, app.f.money(amt)));
}
export function taxText(taxes) {
  return Object.entries(taxes || {}).map(([rate, amt]) => `${app.shop.tax_name} ${app.f.num(rate)}% ${app.f.money(amt)}`).join(', ');
}

export function statusBadge(o) {
  return h('span', { class: `badge s-${o.status}` }, STATUS[o.status], o.overdue ? ' · late' : '');
}

// ---------------------------------------------------------------- the order form (new and edit)

export async function form({ id }, el) {
  const f = app.f;
  const cat = await catalog();
  const editing = id ? await api.get(`/orders/${id}`) : null;
  if (editing && ['completed', 'cancelled'].includes(editing.status)) { go(`orders/${id}`); return; }
  const branches = myBranches();
  const services = cat.services.filter((s) => s.is_active);
  const state = {
    customer: editing ? editing.customer : null,
    lines: editing ? editing.lines.map((l) => ({ service_id: l.service_id, qty: l.qty, note: l.note || '', unit_price: null })) : [],
    quote: null,
  };
  const err = alertBox('bad'); err.hidden = true;

  // customer
  const custBox = h('div');
  const showCustomer = () => {
    if (!state.customer) {
      clear(custBox, customerPicker((c) => { state.customer = c; showCustomer(); requote(); }, { autofocus: !editing }),
        can('customers.edit') ? h('button', { type: 'button', class: 'small', style: { marginTop: '8px' }, onclick: async () => {
          const c = await customerModal(null);
          if (c) { state.customer = c; showCustomer(); requote(); }
        } }, svg(ICONS.plus), 'New customer') : null);
      return;
    }
    const c = state.customer;
    const prefs = Object.entries(c.preferences || {});
    clear(custBox, h('div', { class: 'cust-chip' },
      h('div', { class: 'grow' }, h('b', c.name), h('div', { class: 'muted small' }, [c.code, c.phone_display, c.email].filter(Boolean).join(' · ')),
        prefs.length ? h('div', { class: 'small', style: { marginTop: '4px' } }, prefs.map(([k, v]) => h('span', { class: 'badge info', style: { marginRight: '4px' } }, `${k}: ${v}`))) : null,
        c.notes ? h('div', { class: 'small', style: { marginTop: '4px' } }, '📝 ', c.notes) : null),
      editing ? null : h('button', { type: 'button', class: 'ghost small', onclick: () => { state.customer = null; showCustomer(); requote(); } }, 'Change')));
  };

  // services and lines
  const linesBody = h('tbody');
  const tiles = h('div', { class: 'tiles' });
  for (const c of cat.categories) {
    const list = services.filter((s) => s.category_id === c.id);
    if (!list.length) continue;
    tiles.append(h('div', { class: 'tile-group' }, h('div', { class: 'tile-hd' }, c.name),
      h('div', { class: 'tile-row' }, list.map((s) => h('button', { type: 'button', class: 'tile' + (s.price ? '' : ' unpriced'), onclick: () => addLine(s) },
        h('span', s.name), h('small', s.price ? `${f.money(s.price)} ${per(s.unit)}` : 'no price yet'))))));
  }
  const addLine = (s) => {
    const existing = state.lines.find((l) => l.service_id === s.id && !['kg', 'lb'].includes(s.unit));
    if (existing) existing.qty = Number(existing.qty || 0) + 1;
    else state.lines.push({ service_id: s.id, qty: ['kg', 'lb'].includes(s.unit) ? '' : 1, note: '', unit_price: null });
    drawLines(true);
    requote();
  };
  const drawLines = (focusLast) => {
    clear(linesBody, state.lines.map((l, i) => {
      const s = cat.services.find((x) => x.id === l.service_id) || { name: '?', unit: '' };
      const qty = h('input', { type: 'number', min: 0, step: ['kg', 'lb'].includes(s.unit) ? '0.1' : '1', value: l.qty, class: 'qty', 'aria-label': `${s.name} quantity`,
        oninput: () => { l.qty = qty.value; requote(); } });
      const note = h('input', { value: l.note, placeholder: 'Stains, damage, colour…', maxlength: 300, oninput: () => { l.note = note.value; } });
      const q = state.quote?.lines?.[i];
      return h('tr',
        h('td', h('b', s.name), s.min_qty ? h('div', { class: 'muted small' }, `min ${f.num(s.min_qty)} ${s.unit}`) : null),
        h('td', h('div', { class: 'row', style: { gap: '4px', flexWrap: 'nowrap' } }, qty, h('span', { class: 'muted small' }, s.unit))),
        h('td', note),
        h('td', { class: 'num' }, q ? f.money(q.amount) : '—', q && q.charged_qty !== q.qty ? h('div', { class: 'muted small' }, `charged ${f.num(q.charged_qty)}`) : null),
        h('td', h('button', { type: 'button', class: 'ghost small', 'aria-label': 'Remove', onclick: () => { state.lines.splice(i, 1); drawLines(); requote(); } }, '✕')));
    }));
    if (!state.lines.length) linesBody.append(h('tr', h('td', { colspan: 5, class: 'muted', style: { textAlign: 'center', padding: '18px' } }, 'Tap a service to add it.')));
    if (focusLast) linesBody.querySelector('tr:last-child input.qty')?.focus();
  };

  // order details
  const branch = select(branches.map((b) => ({ value: b.id, label: b.name })), editing?.branch_id || app.branchId || branches[0]?.id);
  const turn = select(cat.turnaround.filter((t) => t.is_active).map((t) => ({ value: t.id,
    label: `${t.name}${Number(t.surcharge_percent) ? ` (+${f.num(t.surcharge_percent)}%)` : ''}${Number(t.surcharge_flat) ? ` (+${f.money(t.surcharge_flat)})` : ''}` })),
  editing?.turnaround_id || cat.turnaround.find((t) => t.is_default)?.id);
  const fulfil = select([{ value: 'collect', label: 'Customer collects' }, { value: 'delivery', label: 'We deliver' }], editing?.fulfilment || 'collect');
  const address = h('input', { value: editing?.delivery_address || '', placeholder: 'Leave empty to use the customer’s address', maxlength: 400 });
  const addrField = field('Delivery address', address);
  const bags = h('input', { type: 'number', min: 1, max: 50, value: editing?.bag_count || 1 });
  const notes = h('textarea', { maxlength: 1000, placeholder: 'From the customer: e.g. separate whites, no softener' }, editing?.notes || '');
  const internal = h('textarea', { maxlength: 1000, placeholder: 'Only staff see this' }, editing?.internal_notes || '');
  const dueOverride = h('input', { type: 'datetime-local' });
  const discount = h('input', { type: 'number', min: 0, step: 1 / 10 ** f.digits, value: editing ? Number((editing.discount - (editing.promo_discount || 0)).toFixed(f.digits)) || '' : '' });
  const promo = h('input', { value: editing?.promo_code || '', maxlength: 30, placeholder: 'Optional', style: { textTransform: 'uppercase' } });
  const discountWhy = h('input', { maxlength: 120, value: editing?.discount_reason || '', placeholder: 'Reason' });
  const payAmount = h('input', { type: 'number', min: 0, step: 1 / 10 ** f.digits, placeholder: '0' });
  const payMethod = select(COUNTER_METHODS.map((value) => ({ value, label: METHOD_LABEL[value] })), 'cash');
  const totalsBox = h('div', { class: 'totals' });
  const dueBox = h('div', { class: 'muted small' });
  const syncFulfil = () => { addrField.hidden = fulfil.value !== 'delivery'; };
  syncFulfil();
  fulfil.addEventListener('change', syncFulfil);
  for (const x of [branch, turn]) x.addEventListener('change', () => requote());
  for (const x of [discount, promo]) x.addEventListener('input', () => requote());

  const body = () => ({
    branch_id: Number(branch.value), customer_id: state.customer?.id, turnaround_id: Number(turn.value) || null,
    fulfilment: fulfil.value, delivery_address: address.value || null, bag_count: Number(bags.value) || 1,
    notes: notes.value || null, internal_notes: internal.value || null,
    discount: can('orders.discount') ? Number(discount.value || 0) : (editing ? editing.discount - (editing.promo_discount || 0) : 0),
    discount_reason: discountWhy.value || null, promo_code: promo.value.trim() || null,
    due_at: dueOverride.value ? new Date(dueOverride.value).toISOString() : null,
    lines: state.lines.filter((l) => Number(l.qty) > 0).map((l) => ({ service_id: l.service_id, qty: Number(l.qty), note: l.note || null })),
  });

  let seq = 0;
  const requote = debounce(async () => {
    const b = body();
    const mine = ++seq;
    if (!b.customer_id || !b.lines.length) { state.quote = null; drawTotals(); drawLines(); return; }
    try {
      const q = await api.post('/orders/quote', b);
      if (mine !== seq) return;
      state.quote = q;
      err.hidden = true;
    } catch (e) {
      state.quote = null;
      clear(err, e.message); err.hidden = false;
    }
    drawTotals();
    const focused = document.activeElement;
    const pos = focused?.selectionStart;
    const idx = [...linesBody.querySelectorAll('input')].indexOf(focused);
    drawLines();
    if (idx >= 0) { const again = linesBody.querySelectorAll('input')[idx]; again?.focus(); try { again.setSelectionRange(pos, pos); } catch { /* number inputs */ } }
  }, 250);

  const drawTotals = () => {
    const q = state.quote;
    if (!q) {
      clear(totalsBox, h('div', { class: 'muted' }, state.customer ? 'Add services to see the total.' : 'Pick a customer to see prices.'));
      dueBox.textContent = '';
      return;
    }
    const row = (label, v, cls) => h('div', { class: 'trow ' + (cls || '') }, h('span', label), h('span', v));
    clear(totalsBox,
      q.price_list ? h('div', { class: 'muted small' }, `Prices from “${q.price_list}”`) : null,
      row('Services', f.money(q.subtotal)),
      q.surcharge ? row(q.turnaround, `+ ${f.money(q.surcharge)}`) : null,
      q.discount - q.promo_discount ? row('Discount', `− ${f.money(q.discount - q.promo_discount)}`) : null,
      q.promo_discount ? row(`Promo ${q.promo}`, `− ${f.money(q.promo_discount)}`) : null,
      app.shop.prices_include_tax ? null : taxRows(q.taxes, row),
      row('Total', f.money(q.total), 'grand'),
      app.shop.prices_include_tax && q.tax ? h('div', { class: 'muted small' }, `Includes ${taxText(q.taxes)}`) : null,
      editing && editing.paid ? row('Paid so far', f.money(editing.paid)) : null);
    dueBox.textContent = q.due_at && !dueOverride.value ? `Ready by ${f.dayTime(q.due_at)}` : '';
  };

  const save = h('button', { class: 'primary big', type: 'button' }, editing ? 'Save changes' : 'Create order');
  const saveAndPrint = editing ? null : h('button', { class: 'big', type: 'button' }, svg(ICONS.print), 'Create & print ticket');
  const submitOrder = async (btn, print) => busy(btn, async () => {
    const b = body();
    if (!b.customer_id) throw new Error('Pick a customer first.');
    if (!b.lines.length) throw new Error('Add at least one service with a quantity.');
    let o;
    if (editing) o = await api.put(`/orders/${editing.id}`, b);
    else {
      const amt = Number(payAmount.value || 0);
      if (amt > 0) b.payment = { amount: amt, method: payMethod.value };
      o = await api.post('/orders', b);
    }
    toast(editing ? `Order ${o.ticket} saved.` : `Order ${o.ticket} created.`);
    go(`orders/${o.id}`);
    if (print) setTimeout(() => printOrder(o, 'ticket'), 300);
  }, err);
  save.addEventListener('click', () => submitOrder(save, false));
  saveAndPrint?.addEventListener('click', () => submitOrder(saveAndPrint, true));
  const payAll = h('button', { type: 'button', class: 'small', onclick: () => { if (state.quote) payAmount.value = state.quote.total; } }, 'Paid in full');

  clear(el, pageHead(editing ? `Edit order ${editing.ticket}` : 'New order', editing ? editing.customer.name : 'Customer, services, then create the ticket.',
    h('a', { class: 'btn', href: editing ? `#/orders/${editing.id}` : '#/' }, 'Cancel')),
  h('div', { class: 'order-form' },
    h('div', { class: 'stack' },
      card('Customer', custBox),
      card('Services', h('div', { class: 'stack' }, tiles,
        h('div', { class: 'table-wrap' }, h('table', { class: 't lines' }, h('thead', h('tr', h('th', 'Service'), h('th', 'Quantity'), h('th', 'Note'), h('th', { class: 'num' }, 'Amount'), h('th', ''))), linesBody)))),
      card('Instructions', h('div', { class: 'grid k2' }, field('From the customer', notes), field('Internal notes', internal)))),
    h('div', { class: 'stack sticky' },
      card('Order', h('div', { class: 'stack' },
        branches.length > 1 ? field('Branch', branch) : null,
        field('Turnaround', turn), dueBox,
        field('Ready by (optional)', dueOverride, 'only to set a different time'),
        h('div', { class: 'grid k2' }, field('Bags', bags), field('Handover', fulfil)), addrField,
        field('Promo code', promo),
        can('orders.discount') ? h('div', { class: 'grid k2' }, field('Discount', discount), field('Why', discountWhy)) : null)),
      card('Total', h('div', { class: 'stack' }, totalsBox,
        editing || !can('payments.take') ? null : h('div', { class: 'stack', style: { gap: '8px' } },
          h('div', { class: 'grid k2' }, field('Paid now', payAmount, 'deposit or full'), field('How', payMethod)), h('div', payAll)),
        err, h('div', { class: 'stack', style: { gap: '8px' } }, save, saveAndPrint))))));
  el.classList.add('wide');
  showCustomer();
  drawLines();
  drawTotals();
  if (editing) requote();
}

// ---------------------------------------------------------------- the order page

export async function detail({ id }, el) {
  const f = app.f;
  const o = await api.get(`/orders/${id}`);
  const reload = () => detail({ id }, el);
  const closed = ['completed', 'cancelled'].includes(o.status);
  const nxt = nextStatus(o);
  const canMove = (s) => can('orders.status') && (can('orders.view') || (o.fulfilment === 'delivery' && ['out_for_delivery', 'completed'].includes(s)));
  const customerLink = (label) => (can('customers.view') ? h('a', { href: `#/customers/${o.customer.id}` }, label) : h('span', label));
  const tools = [
    h('button', { onclick: () => printOrder(o, 'ticket') }, svg(ICONS.print), 'Ticket'),
    h('button', { onclick: () => printOrder(o, 'tags') }, svg(ICONS.tag), `Tags (${o.tags.length})`),
    h('button', { onclick: () => printOrder(o, 'receipt') }, svg(ICONS.print), 'Receipt'),
    !closed && can('orders.edit') ? h('a', { class: 'btn', href: `#/orders/${o.id}/edit` }, 'Edit') : null,
    o.balance > 0 && o.status !== 'cancelled' && can('payments.take') ? h('button', { onclick: async () => { if (await paymentModal(o)) reload(); } }, svg(ICONS.coin), 'Take payment') : null,
    o.balance > 0 && o.status !== 'cancelled' && o.packages?.length && can('payments.take') ? h('button', { onclick: async () => { if (await packageModal(o)) reload(); } }, 'Use package') : null,
    o.balance > 0 && o.status !== 'cancelled' && app.shop.online_payments_ready && app.shop.stripe_account_id && can('payments.take')
      ? h('button', { onclick: () => linkModal(o) }, 'Payment link') : null,
    nxt && canMove(nxt) ? h('button', { class: 'primary', onclick: async () => { if (await changeStatus(o, nxt)) reload(); } }, `Mark ${STATUS[nxt].toLowerCase()}`) : null,
  ];
  const stepper = h('div', { class: 'stepper' }, FLOW.filter((s) => s !== 'out_for_delivery' || o.fulfilment === 'delivery').map((s) => {
    const done = o.status !== 'cancelled' && FLOW.indexOf(s) <= FLOW.indexOf(o.status);
    return h('button', { class: `step${done ? ' done' : ''}${s === o.status ? ' now' : ''}`, disabled: !canMove(s) || s === o.status || o.status === 'cancelled',
      title: `Set to ${STATUS[s]}`, onclick: async () => { if (await changeStatus(o, s)) reload(); } }, STATUS[s]);
  }));
  const money = h('div', { class: 'totals' },
    h('div', { class: 'trow' }, h('span', 'Services'), h('span', f.money(o.subtotal))),
    o.surcharge ? h('div', { class: 'trow' }, h('span', o.turnaround_name), h('span', `+ ${f.money(o.surcharge)}`)) : null,
    o.discount - o.promo_discount ? h('div', { class: 'trow' }, h('span', `Discount${o.discount_reason ? ` (${o.discount_reason})` : ''}`), h('span', `− ${f.money(o.discount - o.promo_discount)}`)) : null,
    o.promo_discount ? h('div', { class: 'trow' }, h('span', `Promo ${o.promo_code}`), h('span', `− ${f.money(o.promo_discount)}`)) : null,
    o.prices_include_tax ? null : taxRows(o.taxes, (label, v) => h('div', { class: 'trow' }, h('span', label), h('span', v))),
    h('div', { class: 'trow grand' }, h('span', 'Total'), h('span', f.money(o.total))),
    o.prices_include_tax && o.tax ? h('div', { class: 'muted small' }, `Includes ${taxText(o.taxes)}`) : null,
    h('div', { class: 'trow' }, h('span', 'Paid'), h('span', f.money(o.paid))),
    h('div', { class: 'trow ' + (o.balance > 0 ? 'owed' : '') }, h('span', 'Balance'), h('span', f.money(o.balance))));
  const payments = o.payments.length ? table([
    { label: 'When', render: (p) => f.dateTime(p.at) },
    { label: '', render: (p) => (p.kind === 'refund' ? badge('Refund', 'bad') : METHOD_LABEL[p.method]) },
    { label: 'Ref', render: (p) => p.reference || '' },
    { label: 'By', render: (p) => p.user_name },
    { label: 'Amount', num: true, render: (p) => (p.kind === 'refund' ? `− ${f.money(p.amount)}` : f.money(p.amount)) },
    { label: '', render: (p) => (p.method === 'package' && p.kind === 'payment' && can('payments.refund') && o.status !== 'completed'
      ? h('button', { class: 'small ghost', onclick: async () => {
        if (!(await confirmBox('Give the package back?', `${f.money(p.amount)} comes off this order and the quantity goes back on the customer’s package.`, 'Give back'))) return;
        try { await api.post(`/orders/${o.id}/payments/${p.id}/reverse`); reload(); } catch (e) { toast(e.message, true); }
      } }, 'Undo') : '') },
  ], o.payments) : null;
  const refundBtn = o.paid > 0 && can('payments.refund') ? h('button', { class: 'small', onclick: async () => { if (await paymentModal(o, 'refund')) reload(); } }, 'Refund') : null;
  const cancelBtn = !closed && can('orders.cancel') ? h('button', { class: 'small danger', onclick: async () => { if (await cancelModal(o)) reload(); } }, 'Cancel order') : null;

  clear(el,
    h('div', { class: 'crumbs' }, can('orders.view') ? h('a', { href: '#/orders' }, 'Orders') : h('a', { href: '#/my-route' }, 'My route'), ' / ', o.ticket),
    pageHead(h('span', o.ticket, ' ', statusBadge(o)), h('span', customerLink(o.customer.name), ` · ${o.branch.name} · received ${f.dateTime(o.received_at)}`), ...tools),
    o.status === 'cancelled' ? alertBox('warn', `Cancelled ${f.dateTime(o.cancelled_at)}: ${o.cancel_reason}`) : null,
    h('div', { class: 'stack' },
      stepper,
      h('div', { class: 'grid split' },
        h('div', { class: 'stack' },
          card('Items', table([
            { label: 'Service', render: (l) => h('div', h('b', l.name), l.note ? h('div', { class: 'small' }, '⚠ ', l.note) : null) },
            { label: 'Quantity', num: true, render: (l) => `${f.num(l.qty)} ${l.unit}${l.charged_qty !== l.qty ? ` (charged ${f.num(l.charged_qty)})` : ''}` },
            { label: 'Price', num: true, render: (l) => `${f.money(l.unit_price)} ${per(l.unit)}` },
            { label: 'Amount', num: true, render: (l) => f.money(l.amount) },
          ], o.lines)),
          card('Bags and tags', table([
            { label: 'Tag', render: (t) => h('span', { class: 'mono' }, t.code) },
            { label: 'Bag', render: (t) => `${t.position} of ${o.tags.length}` },
            { label: 'Note', render: (t) => t.note || t.description || '' },
          ], o.tags)),
          card('Money', h('div', { class: 'stack' }, money, payments), refundBtn),
          card('History', h('ol', { class: 'timeline' }, o.events.map((e) => h('li',
            h('b', STATUS[e.to] || e.to), ` · ${f.dateTime(e.at)} · ${e.user_name || ''}`, e.note ? h('div', { class: 'muted small' }, e.note) : null))))),
        h('div', { class: 'stack' },
          card('Details', h('dl', { class: 'facts' },
            h('dt', 'Ready by'), h('dd', h('span', { class: o.overdue ? 'bad-text' : '' }, f.dayTime(o.due_at)), o.overdue ? ' (late)' : ''),
            h('dt', 'Turnaround'), h('dd', o.turnaround_name || '—'),
            h('dt', 'Handover'), h('dd', o.fulfilment === 'delivery' ? `Delivery to ${o.delivery_address}` : 'Customer collects'),
            h('dt', 'Rack'), h('dd', o.rack || '—'),
            h('dt', 'Bags'), h('dd', String(o.bag_count)),
            o.ready_at ? [h('dt', 'Ready'), h('dd', f.dateTime(o.ready_at))] : null,
            o.completed_at ? [h('dt', 'Completed'), h('dd', f.dateTime(o.completed_at))] : null,
            h('dt', 'Tracking'), h('dd', h('a', { href: o.track_url, target: '_blank', rel: 'noopener' }, 'Customer’s tracking page')))),
          o.notes || o.internal_notes ? card('Instructions', h('div', { class: 'stack' },
            o.notes ? h('div', h('div', { class: 'muted small' }, 'From the customer'), o.notes) : null,
            o.internal_notes ? h('div', h('div', { class: 'muted small' }, 'Internal'), o.internal_notes) : null)) : null,
          card('Customer', h('div', { class: 'stack', style: { gap: '6px' } },
            customerLink(h('b', o.customer.name)),
            o.customer.phone ? h('a', { href: `tel:${o.customer.phone}` }, o.customer.phone_display) : null,
            o.customer.email ? h('a', { href: `mailto:${o.customer.email}` }, o.customer.email) : null,
            Object.entries(o.customer.preferences || {}).map(([k, v]) => h('div', { class: 'small' }, h('span', { class: 'muted' }, `${k}: `), v)),
            o.customer.notes ? h('div', { class: 'small' }, o.customer.notes) : null)),
          extraCards(o, reload),
          cancelBtn ? h('div', { class: 'actions' }, cancelBtn) : null))));
}

function extraCards(o, reload) {
  const f = app.f;
  const closed = ['completed', 'cancelled'].includes(o.status);
  const out = [];
  if (o.on_account || o.invoice) {
    out.push(card('Billing', h('div', { class: 'stack', style: { gap: '6px' } },
      o.on_account ? h('div', badge('On account', 'info'), ' handed over, billed on the customer’s invoice') : null,
      o.invoice ? h('div', 'Invoice ', can('reports.view') ? h('a', { href: `#/invoices/${o.invoice.id}` }, o.invoice.number) : o.invoice.number, ` · ${o.invoice.status}`) : null)));
  }
  // sent out to a partner (dry-cleaning plant, tailor)
  const partnerBody = h('div', { class: 'stack', style: { gap: '8px' } });
  if (o.at_partner) {
    partnerBody.append(h('div', 'At ', h('b', o.partner.name), ` since ${f.dateTime(o.sent_out_at)}`),
      can('orders.edit') ? h('button', { class: 'small', onclick: () => act(`/orders/${o.id}/back`) }, 'Back from partner') : null);
  } else if (o.partner) {
    partnerBody.append(h('div', { class: 'muted small' }, `Was at ${o.partner.name}, back ${f.dateTime(o.returned_at)}`));
  }
  if (!o.at_partner && !closed && can('orders.edit')) {
    partnerBody.append(h('button', { class: 'small', onclick: () => sendOutModal(o, reload) }, 'Send to a partner'));
  }
  if (partnerBody.childElementCount) out.push(card('Partner', partnerBody));
  // split
  if (!closed && can('orders.edit') && o.lines.length > 1) {
    out.push(card('Split', h('div', { class: 'stack', style: { gap: '8px' } },
      h('div', { class: 'muted small' }, 'Move some items to their own ticket, for example when shirts go to the plant.'),
      h('button', { class: 'small', onclick: () => splitModal(o) }, 'Split this order'),
      o.splits.length ? h('div', 'Split into ', o.splits.map((x, i) => [i ? ', ' : '', h('a', { href: `#/orders/${x.id}` }, x.ticket)])) : null)));
  } else if (o.splits.length) {
    out.push(card('Split', h('div', 'Split into ', o.splits.map((x, i) => [i ? ', ' : '', h('a', { href: `#/orders/${x.id}` }, x.ticket)]))));
  }
  if (o.split_from) out.push(card(null, h('div', 'Split from ', h('a', { href: `#/orders/${o.split_from.id}` }, o.split_from.ticket))));
  // machines
  if (o.loads.length) {
    out.push(card('Machines', table([
      { label: 'Machine', render: (l) => `${l.kind === 'washer' ? 'Washer' : l.kind === 'dryer' ? 'Dryer' : 'Machine'} ${l.machine}` },
      { label: 'Cycle', render: (l) => l.cycle || '' },
      { label: 'Started', render: (l) => f.dayTime(l.started_at) },
      { label: 'Done', render: (l) => (l.ended_at ? f.dayTime(l.ended_at) : badge('Running', 'info')) },
    ], o.loads)));
  }
  // photos
  const photos = h('div', { class: 'photos' }, o.photos.map((p) => h('figure', { class: 'photo' },
    h('a', { href: `/api/s/${SLUG}/order-photos/${p.id}`, target: '_blank', rel: 'noopener' },
      h('img', { src: `/api/s/${SLUG}/order-photos/${p.id}`, alt: p.caption || 'Order photo', loading: 'lazy' })),
    h('figcaption', { class: 'small' }, p.caption || '', h('span', { class: 'muted' }, ` ${f.dayTime(p.at)}`),
      can('orders.edit') ? h('button', { class: 'ghost small', 'aria-label': 'Delete photo', onclick: async () => {
        if (await confirmBox('Delete this photo?', 'It can’t be brought back.', 'Delete', true)) act(`/order-photos/${p.id}`, 'del');
      } }, '✕') : null))));
  const file = h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp', hidden: true });
  const caption = h('input', { maxlength: 120, placeholder: 'What the photo shows, e.g. stain on collar' });
  file.addEventListener('change', async () => {
    if (!file.files[0]) return;
    try {
      await api.upload(`/orders/${o.id}/photos`, file.files[0], { caption: caption.value });
      toast('Photo added.');
      reload();
    } catch (e) { toast(e.message, true); }
  });
  out.push(card('Photos', h('div', { class: 'stack', style: { gap: '8px' } },
    o.photos.length ? photos : h('div', { class: 'muted small' }, 'Photograph stains or damage at drop-off, so there’s no argument later.'),
    can('orders.edit') && o.status !== 'cancelled' ? h('div', { class: 'row' }, caption, file, h('button', { class: 'small', onclick: () => file.click() }, 'Add photo')) : null)));
  if (o.review) out.push(card('Customer review', h('div', h('b', '★'.repeat(o.review.rating) + '☆'.repeat(5 - o.review.rating)), o.review.comment ? h('p', o.review.comment) : null)));
  return out;

  async function act(path, method = 'post') {
    try { await (method === 'del' ? api.del(path) : api.post(path)); reload(); } catch (e) { toast(e.message, true); }
  }
}

async function sendOutModal(o, reload) {
  const partners = (await api.get('/partners')).filter((p) => p.is_active);
  if (!partners.length) { toast('Add a partner first under Floor > Partners.', true); return; }
  const pick = select(partners.map((p) => ({ value: p.id, label: p.name })), partners[0].id);
  const note = h('input', { maxlength: 200 });
  const err = alertBox('bad'); err.hidden = true;
  let m;
  const ok = h('button', { class: 'primary' }, 'Send out');
  ok.addEventListener('click', () => busy(ok, async () => {
    await api.post(`/orders/${o.id}/send-out`, { partner_id: Number(pick.value), note: note.value || null });
    m.close(); reload();
  }, err));
  m = modal(`Send ${o.ticket} to a partner`, h('div', { class: 'stack' }, err, field('Partner', pick), field('Note', note)), { actions: [h('button', { onclick: () => m.close() }, 'Cancel'), ok] });
}

function splitModal(o) {
  const f = app.f;
  const picked = new Set();
  const bags = h('input', { type: 'number', min: 1, max: 50, value: 1 });
  const err = alertBox('bad'); err.hidden = true;
  const list = h('div', { class: 'stack', style: { gap: '6px' } }, o.lines.map((l) => {
    const cb = h('input', { type: 'checkbox', onchange: () => (cb.checked ? picked.add(l.id) : picked.delete(l.id)) });
    return h('label', { class: 'check' }, cb, ` ${l.name} · ${f.num(l.qty)} ${l.unit} · ${f.money(l.amount)}`);
  }));
  let m;
  const ok = h('button', { class: 'primary' }, 'Make a new ticket');
  ok.addEventListener('click', () => busy(ok, async () => {
    const n = await api.post(`/orders/${o.id}/split`, { line_ids: [...picked], bag_count: Number(bags.value) || 1 });
    m.close(); toast(`New ticket ${n.ticket}.`); go(`orders/${n.id}`);
  }, err));
  m = modal(`Split ${o.ticket}`, h('div', { class: 'stack' }, err, h('p', { style: { margin: 0 } }, 'Tick the items that get their own ticket.'), list, field('Bags for the new ticket', bags)),
    { actions: [h('button', { onclick: () => m.close() }, 'Cancel'), ok] });
}

function packageModal(o) {
  return new Promise((resolve) => {
    const pick = select(o.packages.map((p) => ({ value: p.id, label: `${p.name} · ${app.f.num(p.remaining)} ${p.unit || ''} left` })), o.packages[0].id);
    const err = alertBox('bad'); err.hidden = true;
    let m;
    const ok = h('button', { class: 'primary' }, 'Use package');
    ok.addEventListener('click', () => busy(ok, async () => {
      await api.post(`/orders/${o.id}/use-package`, { customer_package_id: Number(pick.value) });
      m.close(); toast('Package used.'); resolve(true);
    }, err));
    m = modal(`Pay ${o.ticket} from a package`, h('div', { class: 'stack' }, err,
      h('p', { style: { margin: 0 } }, 'The matching quantity comes off the package and pays for those items on this order.'), field('Package', pick)),
    { actions: [h('button', { onclick: () => { m.close(); resolve(false); } }, 'Cancel'), ok] });
  });
}

async function linkModal(o) {
  try {
    const l = await api.post(`/orders/${o.id}/payment-link`);
    const input = h('input', { value: l.url, readonly: true, onclick: (e) => e.target.select() });
    const m = modal('Online payment link', h('div', { class: 'stack' },
      h('p', { style: { margin: 0 } }, `Send this link to the customer to pay ${app.f.money(l.amount)} by card. It is also on their tracking page.`), input,
      h('button', { onclick: async () => { try { await navigator.clipboard.writeText(l.url); toast('Link copied.'); } catch { input.select(); } } }, 'Copy link')),
    { actions: [h('button', { onclick: () => m.close() }, 'Close')] });
  } catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------- status, payments, cancel

export async function changeStatus(o, status) {
  if (status === 'completed' && o.balance > 0) {
    const paid = await paymentModal(o, 'payment', { thenComplete: true });
    if (paid === 'unpaid') return post({ status, allow_unpaid: true });
    if (!paid) return false;
    return post({ status });
  }
  if (status === 'ready') {
    const rack = await askRack(o);
    if (rack === null) return false;
    return post({ status, rack: rack || null });
  }
  if (FLOW.indexOf(status) < FLOW.indexOf(o.status)
    && !(await confirmBox('Move this order back?', `${o.ticket} goes back from ${STATUS[o.status]} to ${STATUS[status]}.`, 'Move back'))) return false;
  return post({ status });

  async function post(body) {
    try {
      await api.post(`/orders/${o.id}/status`, body);
      toast(`${o.ticket}: ${STATUS[body.status]}`);
      return true;
    } catch (e) {
      toast(e.message, true);
      return false;
    }
  }
}

function askRack(o) {
  return new Promise((resolve) => {
    const rack = h('input', { value: o.rack || '', maxlength: 30, placeholder: 'e.g. B-12' });
    let m;
    const ok = h('button', { class: 'primary', onclick: () => { m.close(); resolve(rack.value.trim()); } }, 'Mark ready');
    const form = h('form', { class: 'stack', onsubmit: (e) => { e.preventDefault(); ok.click(); } },
      h('p', { style: { margin: 0 } }, `Where is ${o.ticket} waiting? Leave empty if you don’t use racks.`), field('Rack or shelf', rack));
    m = modal(`${o.ticket} is ready`, form, { actions: [h('button', { onclick: () => { m.close(); resolve(null); } }, 'Cancel'), ok] });
  });
}

export function paymentModal(o, kind = 'payment', { thenComplete = false } = {}) {
  const f = app.f;
  return new Promise((resolve) => {
    const max = kind === 'refund' ? o.paid : o.balance;
    const amount = h('input', { type: 'number', min: 0, step: 1 / 10 ** f.digits, value: max });
    const tendered = h('input', { type: 'number', min: 0, step: 1 / 10 ** f.digits, placeholder: 'optional' });
    const change = h('div', { class: 'muted' });
    const methods = [...COUNTER_METHODS, ...(o.customer_credit > 0 ? ['credit'] : [])];
    const method = select(methods.map((value) => ({ value, label: value === 'credit' ? `Store credit (${f.money(o.customer_credit)} left)` : METHOD_LABEL[value] })), 'cash');
    const ref = h('input', { maxlength: 80, placeholder: 'Card slip, e-wallet or bank reference' });
    const note = h('input', { maxlength: 200 });
    const err = alertBox('bad'); err.hidden = true;
    const syncChange = () => {
      const t = Number(tendered.value || 0);
      const a = Number(amount.value || 0);
      change.textContent = t && method.value === 'cash' ? (t >= a ? `Change to give: ${f.money(t - a)}` : `That’s ${f.money(a - t)} short.`) : '';
    };
    tendered.addEventListener('input', syncChange); amount.addEventListener('input', syncChange); method.addEventListener('change', syncChange);
    let m;
    const done = (v) => { m.close(); resolve(v); };
    const ok = h('button', { class: kind === 'refund' ? 'danger' : 'primary' }, kind === 'refund' ? 'Refund' : (thenComplete ? 'Take payment & hand over' : 'Take payment'));
    ok.addEventListener('click', () => busy(ok, async () => {
      await api.post(`/orders/${o.id}/payments`, { kind, amount: Number(amount.value), method: method.value, reference: ref.value || null, note: note.value || null });
      toast(kind === 'refund' ? 'Refund recorded.' : 'Payment recorded.');
      done(true);
    }, err));
    const unpaid = thenComplete && o.customer.is_business ? h('button', { class: 'ghost', onclick: () => done('unpaid') }, 'Hand over on account')
      : thenComplete && can('orders.complete_unpaid') ? h('button', { class: 'ghost', onclick: () => done('unpaid') }, 'Hand over unpaid') : null;
    const body = h('div', { class: 'stack' },
      h('div', { class: 'row' }, h('span', kind === 'refund' ? 'Paid so far' : 'Still to pay'), h('b', { style: { fontSize: '20px' } }, f.money(max))),
      err,
      h('div', { class: 'grid k2' }, field(kind === 'refund' ? 'Refund amount' : 'Amount', amount), field('How', method)),
      kind === 'payment' ? h('div', { class: 'grid k2' }, field('Cash handed over', tendered), h('div', { style: { alignSelf: 'end', paddingBottom: '8px' } }, change)) : null,
      field('Reference', ref), field('Note', note));
    m = modal(`${kind === 'refund' ? 'Refund' : 'Payment'} · ${o.ticket}`, body, { actions: [h('button', { onclick: () => done(false) }, 'Close'), unpaid, ok].filter(Boolean) });
  });
}

function cancelModal(o) {
  return new Promise((resolve) => {
    const reason = h('textarea', { maxlength: 300, required: true });
    const err = alertBox('bad'); err.hidden = true;
    let m;
    const ok = h('button', { class: 'danger' }, 'Cancel the order');
    ok.addEventListener('click', () => busy(ok, async () => {
      await api.post(`/orders/${o.id}/status`, { status: 'cancelled', reason: reason.value });
      m.close(); resolve(true);
    }, err));
    m = modal(`Cancel ${o.ticket}?`, h('div', { class: 'stack' },
      o.paid > 0 ? alertBox('warn', `The customer has paid ${app.f.money(o.paid)}. Refund it first.`) : null, err, field('Reason', reason)),
    { actions: [h('button', { onclick: () => { m.close(); resolve(false); } }, 'Keep it'), ok] });
  });
}
