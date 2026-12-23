// Today at a glance: orders in, ready, overdue, money owed and taken, and a set-up checklist for new shops.
import { ICONS, alertBox, card, clear, h, pageHead, svg, table } from '../lib/dom.js';
import { STATUS, api, app, branchName, can, go } from './state.js';

export async function show(_p, el, query) {
  const f = app.f;
  const [d, overdue, ready] = await Promise.all([
    api.get('/dashboard', { branch_id: app.branchId }),
    api.get('/orders', { status: 'overdue', branch_id: app.branchId }),
    api.get('/orders', { status: 'ready', branch_id: app.branchId }),
  ]);
  const kpi = (label, value, note, cls, href) => h(href ? 'a' : 'div', { class: `card kpi ${cls || ''}`, href },
    h('div', { class: 'label' }, label), h('div', { class: 'value' }, value), note ? h('div', { class: 'note' }, note) : null);
  const setup = d.setup;
  const todo = [
    !setup.prices && can('catalog.edit') ? h('li', h('a', { href: '#/services' }, 'Set your prices'), ' so you can take orders and customers see them.') : null,
    !setup.hours && can('branches.edit') ? h('li', h('a', { href: '#/branches' }, 'Add opening hours'), ' to show customers when you’re open.') : null,
    !setup.location && can('branches.edit') ? h('li', h('a', { href: '#/branches' }, 'Put every branch on the map.')) : null,
  ].filter(Boolean);
  const listing = {
    pending: alertBox('info', 'Your shop is waiting for a quick check before it appears on the public map. Everything else works already.'),
    rejected: alertBox('warn', 'Your shop isn’t on the public map. ', app.shop.listing_note || '', ' Contact the platform team if you think this is a mistake.'),
  }[setup.listing_status];
  const welcome = query.welcome ? alertBox('ok', h('b', `Welcome to EverydayWash, ${app.user.name.split(' ')[0]}!`), ' Your shop is ready. Set your prices, then take your first order.') : null;
  const chart = d.takings_14d ? takingsChart(d.takings_14d, f) : null;
  const methods = d.takings_by_method && Object.keys(d.takings_by_method).length
    ? h('div', { class: 'legend', style: { marginTop: '8px', flexWrap: 'wrap' } }, Object.entries(d.takings_by_method).map(([m, v]) => h('span', `${m}: ${f.money(v)}`))) : null;
  const orderRow = [
    { label: 'Ticket', render: (o) => h('b', o.ticket) },
    { label: 'Customer', render: (o) => o.customer.name },
    { label: app.branchId ? 'Items' : 'Branch', render: (o) => (app.branchId ? o.item_summary : o.branch_name) },
    { label: 'Due', render: (o) => h('span', { class: o.overdue ? 'bad-text' : '' }, f.dayTime(o.due_at)) },
    { label: 'Balance', num: true, render: (o) => (o.balance > 0 ? h('b', f.money(o.balance)) : h('span', { class: 'muted' }, 'Paid')) },
  ];
  clear(el,
    pageHead(app.branchId ? branchName(app.branchId) : 'Today', `${f.date(new Date().toISOString())} · ${app.shop.name}`,
      can('orders.create') ? h('a', { class: 'btn primary', href: '#/orders/new' }, svg(ICONS.plus), 'New order') : null,
      h('a', { class: 'btn', href: '#/board' }, svg(ICONS.board), 'Status board')),
    h('div', { class: 'stack' },
      welcome, listing,
      todo.length ? card('Finish setting up', h('ul', { style: { margin: 0, paddingLeft: '18px' } }, todo)) : null,
      h('div', { class: 'grid k4' },
        kpi('Orders in today', f.int(d.received_today), null, '', '#/orders'),
        kpi('In progress', f.int(d.in_progress), `${f.int(d.out_for_delivery)} out for delivery`, '', '#/board'),
        kpi('Ready for pickup', f.int(d.ready_waiting), null, d.ready_waiting ? 'ok' : '', '#/orders?status=ready'),
        kpi('Overdue', f.int(d.overdue), 'past their due time', d.overdue ? 'bad' : '', '#/orders?status=overdue')),
      h('div', { class: 'grid split' },
        h('div', { class: 'stack' },
          card(`Overdue (${overdue.total})`, table(orderRow, overdue.rows.slice(0, 8), { onRow: (o) => go(`orders/${o.id}`), empty: 'Nothing is late. Nice.' })),
          card(`Ready, waiting for the customer (${ready.total})`, table([...orderRow.slice(0, 2), { label: 'Rack', render: (o) => o.rack || '—' },
            orderRow[4]], ready.rows.slice(0, 8), { onRow: (o) => go(`orders/${o.id}`), empty: 'No orders are waiting.' }))),
        h('div', { class: 'stack' },
          d.takings_today !== undefined ? card('Money taken', h('div',
            h('div', { class: 'kpi', style: { padding: 0 } }, h('div', { class: 'label' }, 'Today'), h('div', { class: 'value' }, f.money(d.takings_today))),
            methods, chart)) : null,
          card('Still owed by customers', h('div', { class: 'kpi', style: { padding: 0 } }, h('div', { class: 'value' }, f.money(d.owed)),
            h('div', { class: 'note' }, h('a', { href: '#/orders?status=unpaid' }, 'See unpaid orders')))),
          card('Orders by status', h('div', { class: 'stack', style: { gap: '6px' } }, Object.entries(STATUS).filter(([k]) => d.by_status[k]).map(([k, label]) =>
            h('div', { class: 'row' }, h('span', { class: `badge s-${k}` }, label), h('span', { class: 'grow' }), h('b', f.int(d.by_status[k]))))))))));
}

function takingsChart(series, f) {
  const W = 360, H = 120, pad = 18;
  const max = Math.max(1, ...series.map((s) => s.amount));
  const bw = (W - pad) / series.length;
  const bars = series.map((s, i) => {
    const bh = Math.max(1, (s.amount / max) * (H - pad - 6));
    const day = new Date(s.day + 'T12:00:00');
    return `<rect x="${pad + i * bw + 2}" y="${H - pad - bh}" width="${bw - 4}" height="${bh}" rx="2" class="bar-${i === series.length - 1 ? 'today' : 'day'}"><title>${f.date(s.day)}: ${f.money(s.amount)}</title></rect>`
      + (i % 2 === series.length % 2 ? '' : `<text x="${pad + i * bw + bw / 2}" y="${H - 4}" text-anchor="middle">${day.getDate()}</text>`);
  }).join('');
  const t = document.createElement('template');
  t.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Money taken, last 14 days">${bars}</svg>`;
  return h('div', { style: { marginTop: '12px' } }, h('div', { class: 'muted small' }, 'Last 14 days'), t.content.firstElementChild);
}
