// Pickups and deliveries: the day's stops, online requests, routes for drivers, a driver's own list, and
// repeating pickups for regular customers.
import { badge, card, clear, field, h, pageHead, select, table, toast } from '../lib/dom.js';
import { baseMap, pinIcon } from '../lib/map.js';
import { api, app, myBranches } from './state.js';
import { customerPicker } from './customers.js';
import { branchSelect, formModal } from './floor.js';

const PSTATUS = { requested: ['Request', 'warn'], scheduled: ['Planned', ''], en_route: ['On the way', 'info'], done: ['Done', 'ok'],
  failed: ['Didn’t happen', 'bad'], cancelled: ['Cancelled', ''] };
const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

function todayKey(offset = 0) {
  return new Date(Date.now() + offset * 86400000).toLocaleDateString('en-CA', { timeZone: app.f.timezone });
}
const win = (p) => `${app.f.time(p.window_start)}–${app.f.time(p.window_end)}`;
const pbadge = (p) => badge(...PSTATUS[p.status]);

let config = null;
async function mapConfig() { return config ||= await fetch('/api/public/config').then((r) => r.json()); }

export async function board(_p, el, query) {
  const day = h('input', { type: 'date', value: query.day || todayKey() });
  const body = h('div', { class: 'stack' });
  const load = async () => {
    const [d, req, people] = await Promise.all([api.get('/pickups', { day: day.value, branch_id: app.branchId }),
      api.get('/pickups', { status: 'requested', branch_id: app.branchId }), api.get('/drivers')]);
    const reload = load;
    const loose = d.pickups.filter((p) => !p.route_id && p.status !== 'requested');
    const stopRow = (p, route) => h('div', { class: 'stop' },
      route && p.sequence ? h('span', { class: 'seq' }, String(p.sequence)) : null,
      h('div', { class: 'grow' }, h('div', h('b', p.kind === 'pickup' ? 'Pick up from ' : 'Deliver to '), p.customer.name, ' ', pbadge(p)),
        h('div', { class: 'muted small' }, `${win(p)} · ${p.address}`, p.order ? ` · ${p.order.ticket}` : '', p.notes ? ` · ${p.notes}` : '')),
      p.status === 'scheduled' || p.status === 'en_route' ? select([{ value: '', label: 'No route' }, ...d.routes.map((r) => ({ value: r.id, label: r.name }))],
        p.route_id || '', { class: 'small', 'aria-label': 'Route', onchange: async (e) => {
          try { await api.put(`/pickups/${p.id}`, { route_id: Number(e.target.value) || null, sequence: null }); reload(); } catch (x) { toast(x.message, true); }
        } }) : null,
      ['scheduled', 'en_route'].includes(p.status) ? h('button', { class: 'small ghost', onclick: () => statusModal(p).then((ok) => ok && reload()) }, 'Update') : null);
    const requests = req.pickups.length ? card(`Online requests (${req.pickups.length})`, h('div', { class: 'stack', style: { gap: '8px' } },
      req.pickups.map((p) => h('div', { class: 'stop' },
        h('div', { class: 'grow' }, h('b', p.customer.name), ` · ${p.customer.phone_display || ''}`,
          h('div', { class: 'muted small' }, `${app.f.dayTime(p.window_start)} to ${app.f.time(p.window_end)} · ${p.address}${p.notes ? ` · ${p.notes}` : ''}`)),
        h('button', { class: 'small primary', onclick: async () => {
          try { await api.post(`/pickups/${p.id}/confirm`); toast('Confirmed. The customer gets a message if messages are on.'); reload(); } catch (e) { toast(e.message, true); }
        } }, 'Confirm'),
        h('button', { class: 'small ghost', onclick: () => statusModal(p, 'cancelled').then((ok) => ok && reload()) }, 'Decline'))))) : null;
    const routeCards = d.routes.map((r) => {
      const stops = d.pickups.filter((p) => p.route_id === r.id).sort((a, b) => (a.sequence ?? 99) - (b.sequence ?? 99));
      const driver = select([{ value: '', label: 'No driver yet' }, ...people.map((u) => ({ value: u.id, label: u.name }))], r.driver_id || '',
        { class: 'small', 'aria-label': 'Driver', onchange: async () => {
          try { await api.put(`/routes/${r.id}`, { branch_id: r.branch_id, day: day.value, driver_id: Number(driver.value) || null, name: r.name }); toast('Driver set.'); } catch (e) { toast(e.message, true); }
        } });
      const mapEl = h('div', { class: 'route-map' });
      setTimeout(() => drawMap(mapEl, r, stops), 0);
      return card(r.name, h('div', { class: 'stack', style: { gap: '8px' } },
        stops.length ? stops.map((p) => stopRow(p, true)) : h('div', { class: 'muted' }, 'No stops yet. Put stops on this route with the route menu next to each one.'),
        stops.some((p) => p.lat != null) ? mapEl : null),
      driver, h('button', { class: 'small', onclick: async () => {
        try { const x = await api.post(`/routes/${r.id}/optimize`); toast(`Put in order: ${x.stops} stops, about ${app.shop.weight_unit === 'lb' ? `${app.f.num(x.km / 1.609344, 1)} miles` : `${app.f.num(x.km, 1)} km`}.`); reload(); } catch (e) { toast(e.message, true); }
      } }, 'Best order'));
    });
    clear(body, requests,
      card(`Not on a route (${loose.length})`, loose.length ? h('div', { class: 'stack', style: { gap: '8px' } }, loose.map((p) => stopRow(p, false)))
        : h('div', { class: 'muted' }, 'Nothing waiting for a route on this day.')),
      routeCards);
  };
  day.addEventListener('change', load);
  const newRoute = async () => {
    const people = await api.get('/drivers');
    const branch = branchSelect();
    const driver = select([{ value: '', label: 'Later' }, ...people.map((u) => ({ value: u.id, label: u.name }))], people[0]?.role === 'driver' ? people[0].id : '');
    const name = h('input', { maxlength: 80, placeholder: 'e.g. Morning run' });
    if (await formModal('New route', [myBranches().length > 1 ? ['Branch', branch] : null, ['Name', name], ['Driver', driver]],
      () => api.post('/routes', { branch_id: Number(branch.value), day: day.value, driver_id: Number(driver.value) || null, name: name.value || null }))) load();
  };
  clear(el, pageHead('Pickups & deliveries', 'Requests from your public page come in here first, for you to confirm.',
    h('a', { class: 'btn', href: '#/repeating' }, 'Repeating pickups'),
    h('button', { onclick: newRoute }, 'New route'),
    h('button', { class: 'primary', onclick: () => pickupForm(day.value).then((ok) => ok && load()) }, 'New pickup')),
  h('div', { class: 'row daybar' }, h('button', { class: 'small', 'aria-label': 'Day before', onclick: () => { day.value = shift(day.value, -1); load(); } }, '‹'), day,
    h('button', { class: 'small', 'aria-label': 'Day after', onclick: () => { day.value = shift(day.value, 1); load(); } }, '›'),
    h('button', { class: 'small ghost', onclick: () => { day.value = todayKey(); load(); } }, 'Today')), body);
  await load();
}

function shift(d, n) { const x = new Date(d + 'T12:00:00Z'); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); }

async function drawMap(el, route, stops) {
  if (!el.isConnected || !window.L) return;
  const cfg = await mapConfig();
  const pts = stops.filter((p) => p.lat != null);
  if (!pts.length) return;
  const map = baseMap(el, cfg, { center: [pts[0].lat, pts[0].lng], zoom: 13, scrollWheelZoom: false });
  const ll = pts.map((p) => [p.lat, p.lng]);
  pts.forEach((p, i) => L.marker([p.lat, p.lng], { icon: pinIcon(p.kind === 'pickup' ? '#0b7285' : '#c2410c', { label: String(p.sequence || i + 1) }) })
    .addTo(map).bindPopup(`${p.customer.name}<br>${win(p)}`));
  if (ll.length > 1) { L.polyline(ll, { color: '#0b7285', weight: 3, opacity: 0.6 }).addTo(map); map.fitBounds(ll, { padding: [24, 24] }); }
}

export async function pickupForm(dayValue, preset = {}) {
  let customer = preset.customer || null;
  const custBox = h('div');
  const addrSel = h('select');
  const addrText = h('input', { maxlength: 400, placeholder: 'Leave empty to use the saved address' });
  const showCustomer = async () => {
    if (!customer) { clear(custBox, customerPicker((c) => { customer = c; showCustomer(); })); return; }
    clear(custBox, h('div', { class: 'cust-chip' }, h('div', { class: 'grow' }, h('b', customer.name), h('div', { class: 'muted small' }, customer.phone_display || '')),
      preset.customer ? null : h('button', { type: 'button', class: 'ghost small', onclick: () => { customer = null; showCustomer(); } }, 'Change')));
    const addrs = await api.get(`/customers/${customer.id}/addresses`).catch(() => []);
    clear(addrSel, h('option', { value: '' }, customer.address_line1 ? `Main address: ${customer.address_line1}` : 'Type an address below'),
      addrs.map((a) => h('option', { value: a.id }, `${a.label}: ${a.address_line1}`)));
  };
  showCustomer();
  const kind = select([{ value: 'pickup', label: 'Pick up laundry' }, { value: 'delivery', label: 'Deliver an order' }], preset.order ? 'delivery' : 'pickup');
  const branch = branchSelect(preset.branch_id);
  const day = h('input', { type: 'date', value: dayValue || todayKey(1) });
  const start = h('input', { type: 'time', value: '09:00' });
  const end = h('input', { type: 'time', value: '11:00' });
  const notes = h('input', { maxlength: 300, placeholder: 'Gate code, which door, call on arrival' });
  return formModal(preset.order ? `Deliver ${preset.order.ticket}` : 'New pickup or delivery', [
    preset.customer ? null : ['Customer', custBox], preset.order ? null : ['What', kind], myBranches().length > 1 ? ['From branch', branch] : null,
    h('div', { class: 'grid k3' }, field('Day', day), field('From', start), field('To', end)),
    ['Saved address', addrSel], ['Or another address', addrText], ['Notes for the driver', notes]],
  async () => {
    if (!customer) throw new Error('Pick a customer.');
    await api.post('/pickups', { branch_id: Number(branch.value), customer_id: customer.id, kind: preset.order ? 'delivery' : kind.value,
      order_id: preset.order?.id || null, day: day.value, start: start.value, end: end.value, address_id: Number(addrSel.value) || null,
      address: addrText.value || null, notes: notes.value || null });
    toast('Added to the day’s stops.');
  });
}

function statusModal(p, preset) {
  const st = select([{ value: 'en_route', label: 'On the way' }, { value: 'done', label: 'Done' }, { value: 'failed', label: 'Didn’t happen' },
    { value: 'cancelled', label: 'Cancelled' }], preset || (p.status === 'scheduled' ? 'en_route' : 'done'));
  const who = h('input', { maxlength: 120, placeholder: 'Name of the person who received it' });
  const why = h('input', { maxlength: 200, placeholder: 'Nobody home, wrong address…' });
  const whoF = field('Received by', who);
  const whyF = field('Why', why);
  const sync = () => { whoF.hidden = st.value !== 'done' || p.kind !== 'delivery'; whyF.hidden = !['failed', 'cancelled'].includes(st.value); };
  st.addEventListener('change', sync); sync();
  return formModal(`${p.kind === 'pickup' ? 'Pickup' : 'Delivery'} for ${p.customer.name}`, [preset ? null : ['Status', st], whoF, whyF],
    () => api.post(`/pickups/${p.id}/status`, { status: st.value, proof_name: who.value || null, reason: why.value || null }));
}

// ---------------------------------------------------------------- a driver's day

export async function myRoute(_p, el) {
  const d = await api.get('/my-route');
  const reload = () => myRoute(_p, el);
  clear(el, pageHead('My route', app.f.date(d.day)),
    d.routes.length ? d.routes.map((r) => card(r.name, h('div', { class: 'stack', style: { gap: '10px' } }, r.stops.map((p) => h('div', { class: 'stop big' },
      h('span', { class: 'seq' }, String(p.sequence || '·')),
      h('div', { class: 'grow' },
        h('div', h('b', p.kind === 'pickup' ? 'Pick up · ' : 'Deliver · '), p.customer.name, ' ', pbadge(p)),
        h('div', win(p)),
        h('div', h('a', { href: `https://www.openstreetmap.org/search?query=${encodeURIComponent(p.address)}`, target: '_blank', rel: 'noopener' }, p.address)),
        p.customer.phone ? h('div', h('a', { href: `tel:${p.customer.phone}` }, p.customer.phone_display)) : null,
        p.notes ? h('div', { class: 'small' }, p.notes) : null,
        p.order ? h('div', { class: 'small' }, 'Order ', h('a', { href: `#/orders/${p.order.id}` }, p.order.ticket)) : null,
        p.order && p.order.balance > 0 && ['scheduled', 'en_route'].includes(p.status) ? h('div', { class: 'row', style: { marginTop: '6px' } },
          h('b', { class: 'bad-text' }, `Collect ${app.f.money(p.order.balance)}`),
          can('payments.take') ? h('a', { class: 'btn small', href: `#/orders/${p.order.id}` }, 'Take payment') : null) : null),
      ['scheduled', 'en_route'].includes(p.status) ? h('div', { class: 'stop-acts' },
        p.status === 'scheduled' ? h('button', { class: 'small', onclick: () => quick(p, 'en_route') }, 'On my way') : null,
        h('button', { class: 'small primary', onclick: () => statusModal(p, 'done').then((ok) => ok && reload()) }, 'Done'),
        h('button', { class: 'small ghost', onclick: () => statusModal(p, 'failed').then((ok) => ok && reload()) }, 'Couldn’t')) : null)))))
      : h('div', { class: 'empty card' }, 'No route for you today.'));
  async function quick(p, status) {
    try { await api.post(`/pickups/${p.id}/status`, { status }); reload(); } catch (e) { toast(e.message, true); }
  }
}

// ---------------------------------------------------------------- repeating pickups

export async function repeating(_p, el) {
  const rows = await api.get('/recurring');
  const reload = () => repeating(_p, el);
  clear(el, h('div', { class: 'crumbs' }, h('a', { href: '#/pickups' }, 'Pickups & deliveries'), ' / Repeating'),
    pageHead('Repeating pickups', 'For regular customers such as hotels and gyms. The next two weeks of stops are created for you.',
      h('button', { class: 'primary', onclick: () => recurringForm(null).then((ok) => ok && reload()) }, 'Add')),
    card(null, table([
      { label: 'Customer', render: (r) => h('b', r.customer.name) },
      { label: 'When', render: (r) => `${r.every_weeks > 1 ? `Every ${r.every_weeks} weeks on ` : 'Every '}${WEEKDAYS[r.weekday]}, ${r.start}–${r.end}` },
      { label: 'Address', render: (r) => r.address },
      { label: 'From', render: (r) => app.f.date(r.starts_on) },
      { label: 'Until', render: (r) => (r.ends_on ? app.f.date(r.ends_on) : 'No end') },
      { label: '', render: (r) => (r.is_active ? '' : badge('Paused', '')) },
    ], rows, { onRow: (r) => recurringForm(r).then((ok) => ok && reload()), empty: 'No repeating pickups yet.' })));
}

function recurringForm(r) {
  let customer = r ? r.customer : null;
  const custBox = h('div');
  const show = () => clear(custBox, customer ? h('div', { class: 'cust-chip' }, h('b', { class: 'grow' }, customer.name),
    r ? null : h('button', { type: 'button', class: 'ghost small', onclick: () => { customer = null; show(); } }, 'Change'))
    : customerPicker((c) => { customer = c; show(); }));
  show();
  const branch = branchSelect(r?.branch_id);
  const weekday = select(WEEKDAYS.map((d, i) => ({ value: i, label: d })), r?.weekday ?? 0);
  const every = select([1, 2, 3, 4].map((n) => ({ value: n, label: n === 1 ? 'Every week' : `Every ${n} weeks` })), r?.every_weeks || 1);
  const start = h('input', { type: 'time', value: r?.start || '08:00' });
  const end = h('input', { type: 'time', value: r?.end || '10:00' });
  const from = h('input', { type: 'date', value: r?.starts_on || todayKey() });
  const until = h('input', { type: 'date', value: r?.ends_on || '' });
  const addr = h('input', { value: r?.address || '', maxlength: 400, placeholder: 'Leave empty to use the customer’s address' });
  const notes = h('input', { value: r?.notes || '', maxlength: 300 });
  const active = h('input', { type: 'checkbox', checked: r ? r.is_active : true });
  return formModal(r ? `Repeating pickup for ${r.customer.name}` : 'Add a repeating pickup', [['Customer', custBox],
    myBranches().length > 1 ? ['Branch', branch] : null,
    h('div', { class: 'grid k2' }, field('Day', weekday), field('How often', every)),
    h('div', { class: 'grid k2' }, field('From', start), field('To', end)),
    h('div', { class: 'grid k2' }, field('Starting', from), field('Until', until, 'optional')),
    ['Address', addr], ['Notes', notes], r ? h('label', { class: 'check' }, active, ' Active') : null],
  () => {
    if (!customer) throw new Error('Pick a customer.');
    const body = { branch_id: Number(branch.value), customer_id: customer.id, weekday: Number(weekday.value), every_weeks: Number(every.value),
      start: start.value, end: end.value, starts_on: from.value, ends_on: until.value || null, address: addr.value || null, notes: notes.value || null,
      is_active: active.checked };
    return r ? api.put(`/recurring/${r.id}`, body) : api.post('/recurring', body);
  });
}

