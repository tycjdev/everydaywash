// Reports: a summary for any dates, sales grouped six ways, and CSV downloads.
import { card, clear, field, h, pageHead, select, table } from '../lib/dom.js';
import { METHOD_LABEL, SLUG, api, app, myBranches } from './state.js';

const GROUPS = [['day', 'Day'], ['service', 'Service'], ['method', 'Payment method'], ['branch', 'Branch'], ['staff', 'Staff member'], ['customer', 'Customer']];

function key(offset) { return new Date(Date.now() + offset * 86400000).toLocaleDateString('en-CA', { timeZone: app.f.timezone }); }

export async function reports(_p, el, query) {
  const f = app.f;
  const start = h('input', { type: 'date', value: query.start || key(-29) });
  const end = h('input', { type: 'date', value: query.end || key(0) });
  const mine = myBranches();
  const branch = select([{ value: '', label: 'All branches' }, ...mine.map((b) => ({ value: b.id, label: b.name }))], app.branchId || '');
  const group = select(GROUPS.map(([value, label]) => ({ value, label })), query.group || 'day');
  const presets = h('div', { class: 'seg' }, [['Today', 0, 0], ['7 days', -6, 0], ['30 days', -29, 0], ['This year', null, 0]].map(([label, a, b]) =>
    h('button', { onclick: () => {
      start.value = a === null ? `${key(0).slice(0, 4)}-01-01` : key(a); end.value = key(b); load();
    } }, label)));
  const kpis = h('div', { class: 'grid k4' });
  const body = h('div');
  const csvLinks = h('div', { class: 'row' });
  const kpi = (label, value, note, cls = '') => h('div', { class: `card kpi ${cls}` }, h('div', { class: 'label' }, label), h('div', { class: 'value' }, value), note ? h('div', { class: 'note' }, note) : null);
  const load = async () => {
    const q = { start: start.value, end: end.value, branch_id: branch.value || null };
    const [s, g] = await Promise.all([api.get('/reports/summary', q), api.get('/reports/sales', { ...q, group: group.value })]);
    clear(kpis,
      kpi('Sales', f.money(s.sales), `${f.int(s.orders)} orders · average ${f.money(s.average_order)}`),
      kpi('Money in', f.money(s.money_in), 'payments less refunds'),
      kpi('Owed now', f.money(s.owed_now), `${s.late_now} orders late now`, s.owed_now > 0 ? 'warn' : ''),
      kpi('New customers', f.int(s.new_customers), `${s.cancelled} cancelled orders · ${f.money(s.discounts)} discounts`));
    const max = Math.max(...g.rows.map((r) => Number(r[2])), 1);
    const label = (v) => (group.value === 'method' ? METHOD_LABEL[v] || v : group.value === 'day' ? f.date(v) : v);
    clear(body, card(`Sales by ${GROUPS.find(([k]) => k === group.value)[1].toLowerCase()}`, table([
      { label: g.columns[0], render: (r) => label(r[0]) },
      { label: g.columns[1], num: true, render: (r) => f.int(r[1]) },
      { label: g.columns[2], num: true, render: (r) => f.money(r[2]) },
      { label: '', render: (r) => h('div', { class: 'bar' }, h('span', { style: { width: `${Math.max(2, (Number(r[2]) / max) * 100)}%` } })) },
    ], g.rows, { empty: 'Nothing in these dates.' })));
    const base = `/api/s/${SLUG}`;
    const qs = new URLSearchParams(Object.entries(q).filter(([, v]) => v)).toString();
    clear(csvLinks,
      h('a', { class: 'btn small', href: `${base}/reports/sales?${qs}&group=${group.value}&format=csv` }, 'This table (CSV)'),
      h('a', { class: 'btn small', href: `${base}/export/orders?start=${start.value}&end=${end.value}` }, 'All orders (CSV)'),
      h('a', { class: 'btn small', href: `${base}/export/customers` }, 'Customers (CSV)'));
  };
  for (const x of [start, end, branch, group]) x.addEventListener('change', load);
  clear(el, pageHead('Reports', 'Days are counted in the shop’s time zone. Cancelled orders are left out of sales.', csvLinks),
    h('div', { class: 'row', style: { marginBottom: '12px', alignItems: 'end' } }, field('From', start), field('To', end),
      mine.length > 1 ? field('Branch', branch) : null, field('Group by', group), presets),
    kpis, h('div', { class: 'spacer' }), body);
  await load();
}
