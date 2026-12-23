// Order tracking for customers: by link or QR (/t/token) or by ticket number (/track).
import { ICONS, alertBox, card, debounce, field, h, svg } from '../lib/dom.js';
import { formatter } from '../lib/fmt.js';
import { hoursTable, openLabel, todayKey } from '../lib/hours.js';
import { api, layout, site } from './main.js';
import { trackForm } from './shop.js';
import { trackExtras } from './extra.js';

export async function show([code]) {
  const token = site.token;
  const d = await api.get(`/track/${code}`);
  document.title = `Order ${d.ticket} · ${d.shop.name}`;
  document.documentElement.style.setProperty('--accent', d.shop.color);
  const f = formatter({ locale: d.shop.locale, currency: d.shop.currency, timezone: d.branch.timezone });
  const reached = new Map(d.history.map((e) => [e.status, e.at]));
  const idx = d.flow.findIndex((s) => s.status === d.status);
  const steps = h('div', { class: 'track-steps' }, d.flow.map((s, i) => {
    const done = d.status !== 'cancelled' && i <= idx;
    return h('div', { class: `st${done ? ' done' : ''}${i === idx ? ' now' : ''}` },
      h('span', { class: 'dot' }, done ? svg(ICONS.check) : null),
      h('div', h('div', { class: 'lbl' }, s.label), reached.get(s.status) ? h('div', { class: 'when' }, f.dateTime(reached.get(s.status))) : null));
  }));
  const ol = openLabel(d.branch.open, f);
  const extras = await trackExtras(code, d, f);
  const headline = d.status === 'ready'
    ? (d.fulfilment === 'delivery' ? 'Ready, and going out for delivery soon' : 'Ready for pickup')
    : d.status_label;
  layout(token, 'track', h('div', { class: 'page narrow' },
    h('div', { class: 'crumbs' }, d.shop.listed ? h('a', { href: `/l/${d.shop.slug}/${d.branch.slug}` }, `← ${d.shop.name}`) : d.shop.name),
    h('div', { class: 'stack' },
      card(null, h('div',
        h('div', { class: 'muted' }, `Hi ${d.customer_first_name}, your order ${d.ticket}`),
        h('div', { class: 'big-status' }, headline),
        d.status === 'cancelled' ? alertBox('warn', 'This order was cancelled. Contact the shop if you have questions.') : null,
        h('dl', { class: 'facts', style: { marginTop: '12px' } },
          h('dt', 'Dropped off'), h('dd', f.dateTime(d.received_at)),
          d.due_at && !['completed', 'cancelled'].includes(d.status) ? [h('dt', 'Ready by'), h('dd', f.dayTime(d.due_at))] : null,
          h('dt', 'Bags'), h('dd', String(d.bags)),
          h('dt', 'Total'), h('dd', f.money(d.total)),
          d.balance > 0 && d.status !== 'cancelled' ? [h('dt', 'To pay'), h('dd', h('b', f.money(d.balance)))] : [h('dt', 'Paid'), h('dd', 'In full')]))),
      extras,
      card('Progress', steps),
      card(d.branch.name, h('div', { class: 'stack' },
        h('div', d.branch.address),
        h('div', h('i', { class: `open-dot ${ol.cls}` }), ol.text),
        d.branch.phone ? h('div', h('a', { href: `tel:${d.branch.phone}` }, svg(ICONS.phone), ' ', d.branch.phone_display)) : null,
        hoursTable(d.branch.hours, f, todayKey(d.branch.timezone)))))));
}

export async function lookup() {
  const token = site.token;
  const shopInput = h('input', { placeholder: 'Start typing the laundromat’s name', autocomplete: 'off' });
  const menu = h('div', { class: 'geo-results', hidden: true });
  let chosen = null;
  const chosenEl = h('div', { class: 'muted small' });
  const find = debounce(async () => {
    chosen = null; chosenEl.textContent = '';
    if (shopInput.value.trim().length < 2) { menu.hidden = true; return; }
    const r = await api.get('/shops', { q: shopInput.value.trim(), limit: 8 });
    const seen = new Set();
    menu.replaceChildren(...r.shops.filter((s) => !seen.has(s.shop) && seen.add(s.shop)).map((s) => h('button', { type: 'button', onclick: () => {
      chosen = s.shop; shopInput.value = s.name; menu.hidden = true; chosenEl.textContent = s.address;
    } }, `${s.name} · ${s.city || ''}`)));
    menu.hidden = !menu.children.length;
  }, 250);
  shopInput.addEventListener('input', find);
  const form = trackForm(() => {
    if (!chosen) throw new Error('Pick the laundromat from the list first.');
    return chosen;
  });
  layout(token, 'track', h('div', { class: 'page narrow' },
    h('h1', { style: { marginBottom: '14px' } }, 'Track your laundry'),
    card(null, h('div', { class: 'stack' }, field('Laundromat', h('div', shopInput, menu)), chosenEl, form))));
}
