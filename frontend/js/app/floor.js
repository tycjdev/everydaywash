// The shop floor: washers and dryers, supplies, partners work is sent to, and staff hours.
import { alertBox, badge, busy, card, clear, field, h, modal, pageHead, select, table, toast } from '../lib/dom.js';
import { SLUG, api, app, branchName, can, myBranches } from './state.js';

const KIND = { washer: 'Washer', dryer: 'Dryer', press: 'Press', other: 'Machine' };
const MSTATUS = { available: ['Free', 'ok'], in_use: ['Running', 'info'], out_of_order: ['Out of order', 'bad'] };

export function formModal(title, fields, onSave, { okLabel = 'Save' } = {}) {
  // fields: [[label, input, hint?]]; onSave() may throw to show the error in the form
  return new Promise((resolve) => {
    const err = alertBox('bad'); err.hidden = true;
    let m;
    const ok = h('button', { class: 'primary' }, okLabel);
    ok.addEventListener('click', () => busy(ok, async () => { const r = await onSave(); m.close(); resolve(r ?? true); }, err));
    const form = h('form', { class: 'stack', onsubmit: (e) => { e.preventDefault(); ok.click(); } }, err,
      fields.filter(Boolean).map((x) => (x instanceof Node ? x : field(x[0], x[1], x[2]))));
    m = modal(title, form, { actions: [h('button', { type: 'button', onclick: () => { m.close(); resolve(false); } }, 'Cancel'), ok] });
  });
}

export function branchSelect(value) {
  const mine = myBranches();
  return select(mine.map((b) => ({ value: b.id, label: b.name })), value || app.branchId || mine[0]?.id);
}

// ---------------------------------------------------------------- machines

export async function machines(_p, el) {
  const list = await api.get('/machines', { branch_id: app.branchId });
  const reload = () => machines(_p, el);
  const groups = {};
  for (const m of list) (groups[m.branch_id] ||= []).push(m);
  const tile = (m) => {
    const [label, tone] = MSTATUS[m.status];
    return h('div', { class: `machine ${m.status}` },
      h('div', { class: 'row', style: { justifyContent: 'space-between' } }, h('b', `${KIND[m.kind]} ${m.code}`), badge(label, tone)),
      h('div', { class: 'muted small' }, [m.make_model, m.capacity_kg ? `${app.f.num(m.capacity_kg)} kg` : null].filter(Boolean).join(' · ') || '\u00a0'),
      m.load ? h('div', { class: 'small' }, m.load.ticket ? h('b', m.load.ticket) : 'No ticket', m.load.cycle ? ` · ${m.load.cycle}` : '',
        h('div', { class: 'muted' }, `since ${app.f.time(m.load.started_at)}`)) : null,
      m.status === 'out_of_order' && m.notes ? h('div', { class: 'small bad-text' }, m.notes) : null,
      h('div', { class: 'row', style: { marginTop: 'auto' } },
        m.status === 'available' && can('machines.use') ? h('button', { class: 'small primary', onclick: () => startLoad(m).then((ok) => ok && reload()) }, 'Start') : null,
        m.status === 'in_use' && can('machines.use') ? h('button', { class: 'small primary', onclick: () => post(`/machines/${m.id}/finish`, 'Finished.') }, 'Finish') : null,
        can('machines.use') ? h('button', { class: 'small ghost', onclick: () => brokenModal(m).then((ok) => ok && reload()) },
          m.status === 'out_of_order' ? 'Fixed' : 'Report broken') : null,
        h('button', { class: 'small ghost', onclick: () => historyModal(m) }, 'History'),
        can('branches.edit') ? h('button', { class: 'small ghost', onclick: () => machineForm(m).then((ok) => ok && reload()) }, 'Edit') : null));
  };
  const post = async (path, msg) => { try { await api.post(path); toast(msg); reload(); } catch (e) { toast(e.message, true); } };
  const free = list.filter((m) => m.status === 'available').length;
  clear(el, pageHead('Machines', `${free} of ${list.length} free · starting a load moves its order to washing or drying`,
    can('branches.edit') ? h('button', { class: 'primary', onclick: () => machineForm(null).then((ok) => ok && reload()) }, 'Add machine') : null),
  list.length ? Object.entries(groups).map(([bid, ms]) => card(Object.keys(groups).length > 1 ? branchName(Number(bid)) : null,
    h('div', { class: 'machines' }, ms.map(tile))))
    : h('div', { class: 'empty card' }, 'No machines yet. Add your washers and dryers to track loads and breakdowns.'));
}

function startLoad(m) {
  const ticket = h('input', { placeholder: 'Scan the tag or type the ticket', autocomplete: 'off' });
  const cycle = h('input', { maxlength: 60, placeholder: m.kind === 'dryer' ? 'e.g. Low heat 40 min' : 'e.g. Warm 40°, extra rinse' });
  return formModal(`Start ${KIND[m.kind].toLowerCase()} ${m.code}`, [['Order', ticket, 'optional for self-service'], ['Cycle', cycle]],
    async () => { await api.post(`/machines/${m.id}/start`, { ticket: ticket.value || null, cycle: cycle.value || null }); toast(`${KIND[m.kind]} ${m.code} started.`); },
    { okLabel: 'Start' });
}

function brokenModal(m) {
  const fixing = m.status === 'out_of_order';
  const notes = h('textarea', { maxlength: 300, placeholder: 'What’s wrong, who is coming to fix it' }, fixing ? '' : (m.notes || ''));
  return formModal(fixing ? `${KIND[m.kind]} ${m.code} is fixed?` : `Report ${KIND[m.kind].toLowerCase()} ${m.code} broken`,
    fixing ? [h('p', { style: { margin: 0 } }, 'It goes back on the list of free machines.')] : [['What happened', notes]],
    () => api.put(`/machines/${m.id}`, { branch_id: m.branch_id, code: m.code, kind: m.kind, make_model: m.make_model, capacity_kg: m.capacity_kg,
      status: fixing ? 'available' : 'out_of_order', notes: fixing ? null : notes.value }), { okLabel: fixing ? 'Back in use' : 'Mark out of order' });
}

function machineForm(m) {
  const branch = branchSelect(m?.branch_id);
  const code = h('input', { value: m?.code || '', maxlength: 20, required: true, placeholder: 'W1' });
  const kind = select(Object.entries(KIND).map(([value, label]) => ({ value, label })), m?.kind || 'washer');
  const model = h('input', { value: m?.make_model || '', maxlength: 120 });
  const cap = h('input', { type: 'number', min: 0, step: 0.5, value: m?.capacity_kg ?? '' });
  return formModal(m ? `Edit ${KIND[m.kind].toLowerCase()} ${m.code}` : 'Add machine',
    [myBranches().length > 1 ? ['Branch', branch] : null, h('div', { class: 'grid k2' }, field('Number on the machine', code), field('Kind', kind)),
      h('div', { class: 'grid k2' }, field('Make and model', model), field('Capacity (kg)', cap))],
    () => (m ? api.put(`/machines/${m.id}`, { branch_id: Number(branch.value), code: code.value, kind: kind.value, make_model: model.value || null,
      capacity_kg: cap.value || null, status: m.status, notes: m.notes })
      : api.post('/machines', { branch_id: Number(branch.value), code: code.value, kind: kind.value, make_model: model.value || null, capacity_kg: cap.value || null })));
}

async function historyModal(m) {
  const rows = await api.get(`/machines/${m.id}/history`);
  const md = modal(`${KIND[m.kind]} ${m.code}: recent loads`, table([
    { label: 'Started', render: (r) => app.f.dateTime(r.started_at) },
    { label: 'Finished', render: (r) => (r.ended_at ? app.f.time(r.ended_at) : badge('Running', 'info')) },
    { label: 'Order', render: (r) => r.ticket || '—' },
    { label: 'Cycle', render: (r) => r.cycle || '' },
  ], rows, { empty: 'No loads yet.' }), { wide: true, actions: [h('button', { onclick: () => md.close() }, 'Close')] });
}

// ---------------------------------------------------------------- supplies

const REASON = { received: 'Delivery received', used: 'Used', waste: 'Spilled or wasted', count: 'Stock count' };

export async function supplies(_p, el) {
  const rows = await api.get('/supplies', { branch_id: app.branchId });
  const reload = () => supplies(_p, el);
  const low = rows.filter((s) => s.low);
  clear(el, pageHead('Supplies', 'Detergent, softener, bags and hangers: what’s on hand at each branch',
    h('button', { class: 'primary', onclick: () => supplyForm(null).then((ok) => ok && reload()) }, 'Add supply')),
  low.length ? alertBox('warn', `Running low: ${low.map((s) => `${s.name} (${app.f.num(s.on_hand)} ${s.unit})`).join(', ')}`) : null,
  card(null, table([
    { label: 'Supply', render: (s) => h('b', s.name) },
    myBranches().length > 1 ? { label: 'Branch', render: (s) => branchName(s.branch_id) } : null,
    { label: 'On hand', num: true, render: (s) => h('span', { class: s.low ? 'bad-text' : '' }, `${app.f.num(s.on_hand)} ${s.unit}`) },
    { label: 'Reorder at', num: true, render: (s) => (s.reorder_at != null ? `${app.f.num(s.reorder_at)} ${s.unit}` : '—') },
    { label: 'Value', num: true, render: (s) => (s.unit_cost != null ? app.f.money(s.unit_cost * s.on_hand) : '—') },
    { label: '', render: (s) => h('div', { class: 'row', style: { justifyContent: 'flex-end' } },
      ['received', 'used', 'count'].map((r) => h('button', { class: 'small', onclick: () => moveModal(s, r).then((ok) => ok && reload()) },
        { received: 'Received', used: 'Used', count: 'Count' }[r])),
      h('button', { class: 'small ghost', onclick: () => movesModal(s) }, 'History'),
      h('button', { class: 'small ghost', onclick: () => supplyForm(s).then((ok) => ok && reload()) }, 'Edit')) },
  ].filter(Boolean), rows, { empty: 'Nothing tracked yet. Add the supplies you reorder, and set when to reorder.' })));
}

function supplyForm(s) {
  const branch = branchSelect(s?.branch_id);
  const name = h('input', { value: s?.name || '', maxlength: 120, required: true });
  const unit = h('input', { value: s?.unit || '', maxlength: 20, required: true, placeholder: 'L, kg, pcs, boxes' });
  const reorder = h('input', { type: 'number', min: 0, step: 'any', value: s?.reorder_at ?? '' });
  const cost = h('input', { type: 'number', min: 0, step: 'any', value: s?.unit_cost ?? '' });
  const body = () => ({ branch_id: Number(branch.value), name: name.value, unit: unit.value, reorder_at: reorder.value || null, unit_cost: cost.value || null });
  return formModal(s ? `Edit ${s.name}` : 'Add supply', [!s && myBranches().length > 1 ? ['Branch', branch] : null,
    h('div', { class: 'grid k2' }, field('Name', name), field('Unit', unit)),
    h('div', { class: 'grid k2' }, field('Reorder when down to', reorder), field('Cost per unit', cost))],
  () => (s ? api.put(`/supplies/${s.id}`, body()) : api.post('/supplies', body())));
}

function moveModal(s, reason) {
  const qty = h('input', { type: 'number', min: 0, step: 'any', required: true, value: reason === 'count' ? s.on_hand : '' });
  const kind = select(Object.entries(REASON).filter(([k]) => k !== 'count').map(([value, label]) => ({ value, label })), reason);
  return formModal(`${s.name}: ${REASON[reason].toLowerCase()}`, [
    reason === 'count' ? h('p', { style: { margin: 0 } }, `The system has ${app.f.num(s.on_hand)} ${s.unit}. Enter what’s really on the shelf.`) : ['What happened', kind],
    [reason === 'count' ? `Counted (${s.unit})` : `Quantity (${s.unit})`, qty]],
  async () => { await api.post(`/supplies/${s.id}/moves`, { reason: reason === 'count' ? 'count' : kind.value, qty: Number(qty.value) }); toast('Stock updated.'); });
}

async function movesModal(s) {
  const rows = await api.get(`/supplies/${s.id}/moves`);
  const md = modal(`${s.name}: history`, table([
    { label: 'When', render: (r) => app.f.dateTime(r.at) },
    { label: 'What', render: (r) => REASON[r.reason] || r.reason },
    { label: 'Change', num: true, render: (r) => `${r.change > 0 ? '+' : ''}${app.f.num(r.change)} ${s.unit}` },
    { label: 'By', render: (r) => r.user_name || '' },
  ], rows, { empty: 'No changes yet.' }), { wide: true, actions: [h('button', { onclick: () => md.close() }, 'Close')] });
}

// ---------------------------------------------------------------- partners

const PKIND = { plant: 'Dry-cleaning plant', tailor: 'Tailor', shoes: 'Shoe repair', other: 'Other' };

export async function partners(_p, el) {
  const rows = await api.get('/partners');
  const reload = () => partners(_p, el);
  clear(el, pageHead('Partners', 'Businesses you send work out to. Orders show when they’re out and when they came back.',
    can('catalog.edit') ? h('button', { class: 'primary', onclick: () => partnerForm(null).then((ok) => ok && reload()) }, 'Add partner') : null),
  card(null, table([
    { label: 'Name', render: (p) => h('b', p.name) },
    { label: 'Kind', render: (p) => PKIND[p.kind] },
    { label: 'Phone', render: (p) => p.phone || '' },
    { label: 'Email', render: (p) => p.email || '' },
    { label: 'Notes', render: (p) => p.notes || '' },
    { label: '', render: (p) => (p.is_active ? '' : badge('Not used', '')) },
  ], rows, { onRow: can('catalog.edit') ? (p) => partnerForm(p).then((ok) => ok && reload()) : null, empty: 'No partners yet.' })));
}

function partnerForm(p) {
  const name = h('input', { value: p?.name || '', maxlength: 120, required: true });
  const kind = select(Object.entries(PKIND).map(([value, label]) => ({ value, label })), p?.kind || 'plant');
  const phone = h('input', { value: p?.phone || '', type: 'tel' });
  const email = h('input', { value: p?.email || '', type: 'email' });
  const notes = h('textarea', { maxlength: 300 }, p?.notes || '');
  const active = h('input', { type: 'checkbox', checked: p ? p.is_active : true });
  const body = () => ({ name: name.value, kind: kind.value, phone: phone.value || null, email: email.value || null, notes: notes.value || null, is_active: active.checked });
  return formModal(p ? `Edit ${p.name}` : 'Add partner', [h('div', { class: 'grid k2' }, field('Name', name), field('Kind', kind)),
    h('div', { class: 'grid k2' }, field('Phone', phone), field('Email', email)), ['Notes', notes, 'pickup days, prices'],
    h('label', { class: 'check' }, active, ' Still used')],
  () => (p ? api.put(`/partners/${p.id}`, body()) : api.post('/partners', body())));
}

// ---------------------------------------------------------------- staff hours

export async function hours(_p, el, query) {
  const today = new Date().toLocaleDateString('en-CA', { timeZone: app.f.timezone });
  const weekAgo = new Date(Date.now() - 6 * 86400000).toLocaleDateString('en-CA', { timeZone: app.f.timezone });
  const start = h('input', { type: 'date', value: query.start || weekAgo });
  const end = h('input', { type: 'date', value: query.end || today });
  const body = h('div');
  const csv = h('a', { class: 'btn', href: '#' }, 'Download CSV');
  const load = async () => {
    const d = await api.get('/time', { start: start.value, end: end.value });
    csv.href = `/api/s/${SLUG}/time?start=${start.value}&end=${end.value}&format=csv`;
    clear(body,
      h('div', { class: 'grid k4' }, d.totals.map((t) => h('div', { class: 'card kpi' }, h('div', { class: 'label' }, t.user_name), h('div', { class: 'value' }, `${app.f.num(t.hours, 2)} h`)))),
      h('div', { class: 'spacer' }),
      card('Clock-ins', table([
        { label: 'Person', render: (e) => h('b', e.user_name) },
        { label: 'In', render: (e) => app.f.dateTime(e.clock_in) },
        { label: 'Out', render: (e) => (e.open ? badge('On the clock', 'ok') : app.f.dateTime(e.clock_out)) },
        { label: 'Hours', num: true, render: (e) => app.f.num(e.hours, 2) },
        { label: 'Note', render: (e) => [e.note, e.edited_by ? `corrected by ${e.edited_by}` : null].filter(Boolean).join(' · ') },
      ], d.entries, { onRow: (e) => fixModal(e).then((ok) => ok && load()), empty: 'Nobody clocked in during these days.' })));
  };
  for (const x of [start, end]) x.addEventListener('change', load);
  clear(el, pageHead('Staff hours', 'From the clock-in button at the top of every page. Click a row to correct it.', csv),
    h('div', { class: 'row', style: { marginBottom: '12px' } }, field('From', start), field('To', end)), body);
  await load();
}

function local(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

function fixModal(e) {
  const a = h('input', { type: 'datetime-local', value: local(e.clock_in) });
  const b = h('input', { type: 'datetime-local', value: local(e.clock_out) });
  const note = h('input', { value: e.note || '', maxlength: 200 });
  return formModal(`Correct ${e.user_name}’s hours`, [h('div', { class: 'grid k2' }, field('Clock in', a), field('Clock out', b)), ['Note', note, 'why it was changed']],
    () => api.put(`/time/${e.id}`, { clock_in: new Date(a.value).toISOString(), clock_out: b.value ? new Date(b.value).toISOString() : null, note: note.value || null }));
}
