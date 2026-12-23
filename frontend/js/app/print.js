// Printing: the customer ticket (80 mm thermal), bag tags (labels) and a full-page receipt.
import { h } from '../lib/dom.js';
import { per } from '../lib/fmt.js';
import { METHOD_LABEL, SLUG, api, app } from './state.js';

const PAGE = { ticket: '80mm auto', tags: '62mm 40mm', receipt: 'A4', invoice: 'A4' };

// Print any element on A4 (used for invoices).
export async function printDoc(el, kind = 'invoice') {
  const area = h('div', { class: `print-area print-receipt` }, el);
  const style = h('style', `@page { size: ${PAGE[kind]}; margin: 14mm; }`);
  document.head.append(style);
  document.body.append(area);
  document.body.classList.add('printing');
  const cleanup = () => { area.remove(); style.remove(); document.body.classList.remove('printing'); window.removeEventListener('afterprint', cleanup); };
  window.addEventListener('afterprint', cleanup);
  window.print();
  setTimeout(cleanup, 1000);
}

function img(src, alt, cls) { return h('img', { src, alt, class: cls }); }
const barcode = (code, height = 40) => img(`/api/s/${SLUG}/barcode.svg?code=${encodeURIComponent(code)}&height=${height}`, code, 'barcode');

export async function printOrder(o, kind) {
  if (!o.lines) o = await api.get(`/orders/${o.id}`);
  const doc = { ticket, tags, receipt }[kind](o);
  const area = h('div', { class: `print-area print-${kind}` }, doc);
  const style = h('style', `@page { size: ${PAGE[kind]}; margin: ${kind === 'receipt' ? '14mm' : '3mm'}; }`);
  document.head.append(style);
  document.body.append(area);
  document.body.classList.add('printing');
  // wait for barcode and QR images before printing
  await Promise.all([...area.querySelectorAll('img')].map((i) => (i.complete ? null : new Promise((r) => { i.onload = r; i.onerror = r; setTimeout(r, 3000); }))));
  const cleanup = () => { area.remove(); style.remove(); document.body.classList.remove('printing'); window.removeEventListener('afterprint', cleanup); };
  window.addEventListener('afterprint', cleanup);
  window.print();
  setTimeout(cleanup, 1000);
}

function header(o) {
  const s = app.shop;
  return h('div', { class: 'p-head' }, h('div', { class: 'p-shop' }, s.name), h('div', o.branch.name),
    o.branch.address ? h('div', o.branch.address) : null, o.branch.phone_display ? h('div', o.branch.phone_display) : null,
    s.tax_number ? h('div', `${s.tax_name} no. ${s.tax_number}`) : null);
}

function totals(o, f) {
  const row = (a, b, cls) => h('div', { class: 'p-row ' + (cls || '') }, h('span', a), h('span', b));
  return h('div', { class: 'p-totals' },
    row('Services', f.money(o.subtotal)),
    o.surcharge ? row(o.turnaround_name, f.money(o.surcharge)) : null,
    o.discount - (o.promo_discount || 0) ? row('Discount', `−${f.money(o.discount - (o.promo_discount || 0))}`) : null,
    o.promo_discount ? row(`Promo ${o.promo_code}`, `−${f.money(o.promo_discount)}`) : null,
    o.prices_include_tax ? null : Object.entries(o.taxes || {}).map(([r, v]) => row(`${app.shop.tax_name} ${f.num(r)}%`, f.money(v))),
    row('TOTAL', f.money(o.total), 'big'),
    o.prices_include_tax ? Object.entries(o.taxes || {}).map(([r, v]) => row(`incl. ${app.shop.tax_name} ${f.num(r)}%`, f.money(v), 'small')) : null,
    row('Paid', f.money(o.paid)),
    row('To pay', f.money(o.balance), 'big'));
}

function ticket(o) {
  const f = app.f;
  return h('div', { class: 'p-ticket' },
    header(o),
    h('div', { class: 'p-no' }, o.ticket), barcode(o.ticket, 46),
    h('div', { class: 'p-row' }, h('span', 'In'), h('span', f.dateTime(o.received_at))),
    o.due_at ? h('div', { class: 'p-row big' }, h('span', 'Ready'), h('span', f.dayTime(o.due_at))) : null,
    h('div', { class: 'p-row' }, h('span', 'Bags'), h('span', String(o.bag_count))),
    h('div', { class: 'p-cust' }, h('b', o.customer.name), o.customer.phone_display ? ` · ${o.customer.phone_display}` : ''),
    o.fulfilment === 'delivery' ? h('div', { class: 'p-note' }, `Delivery: ${o.delivery_address}`) : null,
    h('div', { class: 'p-lines' }, o.lines.map((l) => h('div', { class: 'p-line' },
      h('div', { class: 'p-row' }, h('span', l.name), h('span', f.money(l.amount))),
      h('div', { class: 'p-sub' }, `${f.num(l.charged_qty)} ${l.unit} × ${f.money(l.unit_price)}`), l.note ? h('div', { class: 'p-sub' }, `! ${l.note}`) : null))),
    totals(o, f),
    o.notes ? h('div', { class: 'p-note' }, o.notes) : null,
    h('div', { class: 'p-qr' }, img(`/api/s/${SLUG}/orders/${o.id}/qr.svg`, 'Tracking QR code', 'qr'),
      h('div', 'Scan to see when your laundry is ready.')),
    app.shop.receipt_footer ? h('div', { class: 'p-foot' }, app.shop.receipt_footer) : null);
}

function tags(o) {
  const f = app.f;
  return o.tags.map((t) => h('div', { class: 'p-tag' },
    h('div', { class: 'p-row' }, h('b', o.ticket), h('b', `${t.position}/${o.tags.length}`)),
    h('div', { class: 'p-tag-name' }, o.customer.name),
    h('div', { class: 'p-row small' }, h('span', o.branch.code), h('span', o.due_at ? `Ready ${f.dayTime(o.due_at)}` : '')),
    barcode(t.code, 36), h('div', { class: 'p-tag-code' }, t.code),
    t.note ? h('div', { class: 'small' }, t.note) : null));
}

function receipt(o) {
  const f = app.f;
  return h('div', { class: 'p-receipt' },
    h('div', { class: 'p-receipt-head' }, header(o), h('div', { style: { textAlign: 'right' } },
      h('div', { class: 'p-title' }, o.balance > 0 ? 'Statement' : 'Receipt'), h('div', `No. ${o.ticket}`), h('div', f.date(o.received_at)))),
    h('div', { class: 'p-bill' }, h('div', h('b', 'Customer'), h('div', o.customer.name), o.customer.phone_display ? h('div', o.customer.phone_display) : null,
      o.customer.email ? h('div', o.customer.email) : null)),
    h('table', { class: 'p-table' }, h('thead', h('tr', h('th', 'Service'), h('th', 'Quantity'), h('th', 'Price'), h('th', 'Amount'))),
      h('tbody', o.lines.map((l) => h('tr', h('td', l.name, l.note ? h('div', { class: 'small' }, l.note) : null),
        h('td', `${f.num(l.charged_qty)} ${l.unit}`), h('td', `${f.money(l.unit_price)} ${per(l.unit)}`), h('td', f.money(l.amount)))))),
    totals(o, f),
    o.payments.length ? h('div', { class: 'p-pays' }, h('b', 'Payments'), o.payments.map((p) => h('div', { class: 'p-row' },
      h('span', `${f.dateTime(p.at)} · ${p.kind === 'refund' ? 'Refund' : METHOD_LABEL[p.method] || p.method}${p.reference ? ` · ${p.reference}` : ''}`),
      h('span', (p.kind === 'refund' ? '−' : '') + f.money(p.amount))))) : null,
    app.shop.receipt_footer ? h('div', { class: 'p-foot' }, app.shop.receipt_footer) : null);
}
