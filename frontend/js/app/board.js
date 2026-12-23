// The status board: one column per step. Move an order with its button or by dragging the card.
import { ICONS, clear, h, pageHead, svg, toast } from '../lib/dom.js';
import { STATUS, api, app, can, go, nextStatus } from './state.js';
import { changeStatus } from './orders.js';

const NEXT_LABEL = { washing: 'Wash', drying: 'Dry', folding: 'Fold', ready: 'Ready', out_for_delivery: 'Send out', completed: 'Hand over' };

export async function show(_p, el) {
  const f = app.f;
  let timer = null;
  const boardEl = h('div', { class: 'board' });
  const hideDone = h('input', { type: 'checkbox' });
  clear(el, pageHead('Status board', 'Open orders, oldest due first. Drag a card or press its button to move it on.',
    h('label', { class: 'check small' }, hideDone, 'Hide completed'),
    h('button', { class: 'small', onclick: () => load() }, 'Refresh')), boardEl);
  el.classList.add('wide');

  async function load() {
    clearTimeout(timer);
    if (!document.body.contains(boardEl)) return;
    let d;
    try { d = await api.get('/board', { branch_id: app.branchId }); } catch (e) { toast(e.message, true); return; }
    const cols = d.columns.filter((c) => !(hideDone.checked && c.status === 'completed'));
    clear(boardEl, cols.map((c) => column(c)));
    timer = setTimeout(load, 30000);
  }
  hideDone.addEventListener('change', load);

  function column(c) {
    const col = h('section', { class: `col s-${c.status}`, 'data-status': c.status },
      h('div', { class: 'col-hd' }, h('span', { class: `badge s-${c.status}` }, c.status === 'completed' ? 'Completed today' : STATUS[c.status]),
        h('span', { class: 'muted small' }, String(c.orders.length))),
      h('div', { class: 'col-bd' }, c.orders.length ? c.orders.map(cardFor) : h('div', { class: 'col-empty' }, 'None')));
    if (can('orders.status')) {
      col.addEventListener('dragover', (e) => { e.preventDefault(); col.classList.add('drop'); });
      col.addEventListener('dragleave', () => col.classList.remove('drop'));
      col.addEventListener('drop', async (e) => {
        e.preventDefault();
        col.classList.remove('drop');
        const id = Number(e.dataTransfer.getData('text/plain'));
        const o = findOrder(id);
        if (o && o.status !== c.status) await move(o, c.status);
      });
    }
    return col;
  }

  const orders = new Map();
  function findOrder(id) { return orders.get(id); }

  function cardFor(o) {
    orders.set(o.id, o);
    const nxt = nextStatus(o);
    const btn = nxt && can('orders.status') && (app.user.role !== 'driver' || ['out_for_delivery', 'completed'].includes(nxt))
      ? h('button', { class: 'small', onclick: (e) => { e.stopPropagation(); move(o, nxt); } }, `${NEXT_LABEL[nxt]} →`) : null;
    const el = h('article', { class: 'ocard' + (o.overdue ? ' late' : ''), draggable: can('orders.status') ? 'true' : null, tabindex: 0,
      onclick: () => go(`orders/${o.id}`), onkeydown: (e) => { if (e.key === 'Enter') go(`orders/${o.id}`); } },
      h('div', { class: 'row', style: { gap: '6px' } }, h('b', o.ticket), o.fulfilment === 'delivery' ? h('span', { title: 'Delivery', class: 'ico' }, svg(ICONS.truck)) : null,
        h('span', { class: 'grow' }), o.balance > 0 ? h('span', { class: 'badge warn' }, f.money(o.balance)) : h('span', { class: 'badge ok' }, 'Paid')),
      h('div', { class: 'who' }, o.customer.name),
      h('div', { class: 'what muted small' }, o.item_summary || '—'),
      h('div', { class: 'row small', style: { gap: '6px' } },
        h('span', { class: o.overdue ? 'bad-text' : 'muted' }, svg(ICONS.clock), ' ', o.status === 'completed' ? f.time(o.completed_at) : f.dayTime(o.due_at)),
        h('span', { class: 'muted' }, `· ${o.bag_count} bag${o.bag_count === 1 ? '' : 's'}`), o.rack ? h('span', { class: 'muted' }, `· ${o.rack}`) : null,
        app.branchId ? null : h('span', { class: 'muted' }, `· ${o.branch_code}`),
        h('span', { class: 'grow' }), btn));
    el.addEventListener('dragstart', (e) => { e.dataTransfer.setData('text/plain', String(o.id)); el.classList.add('dragging'); });
    el.addEventListener('dragend', () => el.classList.remove('dragging'));
    return el;
  }

  async function move(o, status) {
    const done = await changeStatus(o, status);
    if (done) load();
  }

  await load();
}

