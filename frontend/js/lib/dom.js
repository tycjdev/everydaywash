// Small DOM helpers shared by every page (public site and shop app).

export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  if (attrs && (typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs))) {
    kids.unshift(attrs);
    attrs = null;
  }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'value') el.value = v;
    else if (k === 'checked' || k === 'disabled' || k === 'selected' || k === 'hidden' || k === 'required') el[k] = !!v;
    else if (k === 'html') el.innerHTML = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  append(el, kids);
  return el;
}

function append(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k === null || k === undefined || k === false) continue;
    el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}

export function clear(el, ...kids) {
  el.replaceChildren();
  append(el, kids);
  return el;
}

export function svg(markup, cls = '') {
  const t = document.createElement('template');
  t.innerHTML = markup.trim();
  const s = t.content.firstElementChild;
  if (cls) s.setAttribute('class', cls);
  return s;
}

// ---------- feedback
export function toast(msg, bad = false) {
  let host = document.querySelector('.toast-host');
  if (!host) document.body.append(host = h('div', { class: 'toast-host', role: 'status', 'aria-live': 'polite' }));
  const t = h('div', { class: 'toast' + (bad ? ' bad' : '') }, msg);
  host.append(t);
  setTimeout(() => t.remove(), bad ? 7000 : 3500);
}

export function modal(title, body, { wide = false, actions = [] } = {}) {
  const close = () => { back.remove(); document.removeEventListener('keydown', onKey); };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  const ft = h('div', { class: 'ft' });
  const back = h('div', { class: 'modal-back', onmousedown: (e) => { if (e.target === back) close(); } },
    h('div', { class: 'modal' + (wide ? ' wide' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
      h('div', { class: 'hd' }, h('h2', title), h('button', { class: 'ghost', 'aria-label': 'Close', onclick: close }, '✕')),
      h('div', { class: 'bd' }, body), ft));
  for (const a of actions) ft.append(a);
  if (!actions.length) ft.hidden = true;
  document.addEventListener('keydown', onKey);
  document.body.append(back);
  setTimeout(() => back.querySelector('input,select,textarea')?.focus(), 30);
  return { close, el: back };
}

export function confirmBox(title, text, okLabel = 'Confirm', danger = false) {
  return new Promise((resolve) => {
    let m;
    const ok = h('button', { class: danger ? 'danger' : 'primary', onclick: () => { m.close(); resolve(true); } }, okLabel);
    const cancel = h('button', { onclick: () => { m.close(); resolve(false); } }, 'Cancel');
    m = modal(title, h('p', text), { actions: [cancel, ok] });
  });
}

export function alertBox(kind, ...kids) { return h('div', { class: `alert ${kind}` }, ...kids); }

// Runs an async action with the button disabled; shows the error as a toast or in `errorEl`.
export async function busy(btn, fn, errorEl) {
  const label = btn?.textContent;
  if (btn) { btn.disabled = true; btn.textContent = 'Working…'; }
  if (errorEl) errorEl.hidden = true;
  try {
    return await fn();
  } catch (e) {
    if (errorEl) { clear(errorEl, e.message); errorEl.hidden = false; errorEl.scrollIntoView({ block: 'nearest' }); }
    else toast(e.message, true);
    return undefined;
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = label; }
  }
}

// ---------- building blocks
export function field(label, input, hint) {
  return h('label', { class: 'f' }, h('span', label, hint ? h('span', { class: 'hint' }, ` · ${hint}`) : null), input);
}

export function select(options, value, attrs = {}) {
  const s = h('select', attrs);
  for (const o of options) {
    if (o.group) {
      const g = h('optgroup', { label: o.group });
      for (const x of o.options) g.append(h('option', { value: x.value, selected: String(x.value) === String(value) }, x.label));
      s.append(g);
    } else {
      s.append(h('option', { value: o.value, selected: String(o.value) === String(value ?? '') }, o.label));
    }
  }
  return s;
}

export function table(columns, rows, { onRow, empty = 'Nothing here yet.', rowClass } = {}) {
  if (!rows.length) return h('div', { class: 'empty' }, empty);
  const thead = h('thead', h('tr', columns.map((c) => h('th', { class: c.num ? 'num' : '' }, c.label))));
  const tbody = h('tbody');
  for (const r of rows) {
    const tr = h('tr', { class: [onRow ? 'link' : '', rowClass ? rowClass(r) : ''].join(' ').trim() || null });
    if (onRow) tr.addEventListener('click', (e) => { if (!e.target.closest('a,button,input,select')) onRow(r); });
    for (const c of columns) {
      const v = c.render ? c.render(r) : r[c.key];
      tr.append(h('td', { class: [c.num ? 'num' : '', c.cls ? (typeof c.cls === 'function' ? c.cls(r) : c.cls) : ''].join(' ').trim() || null }, v ?? '—'));
    }
    tbody.append(tr);
  }
  return h('div', { class: 'table-wrap' }, h('table', { class: 't' }, thead, tbody));
}

export function pager(data, onPage) {
  const pages = Math.max(1, Math.ceil(data.total / data.per_page));
  const int = (n) => Number(n || 0).toLocaleString();
  const from = data.total ? (data.page - 1) * data.per_page + 1 : 0;
  const to = Math.min(data.total, data.page * data.per_page);
  return h('div', { class: 'pager' }, `${int(from)}–${int(to)} of ${int(data.total)}`,
    h('button', { class: 'small', disabled: data.page <= 1, onclick: () => onPage(data.page - 1) }, '‹ Previous'),
    h('button', { class: 'small', disabled: data.page >= pages, onclick: () => onPage(data.page + 1) }, 'Next ›'));
}

export function card(title, body, ...tools) {
  return h('section', { class: 'card' },
    title ? h('div', { class: 'hd' }, h('h2', title), ...tools) : null,
    h('div', { class: 'bd' + (body?.classList?.contains?.('table-wrap') || body?.classList?.contains?.('empty') || body?.dataset?.flush ? ' flush' : '') }, body));
}

export function pageHead(title, sub, ...tools) {
  return h('div', { class: 'page-head' }, h('div', { class: 'titles' }, h('h1', title), sub ? h('div', { class: 'sub' }, sub) : null),
    h('div', { class: 'row' }, ...tools));
}

export function debounce(fn, ms = 250) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

export function badge(text, cls = '') { return h('span', { class: `badge ${cls}` }, text); }

export function chips(options, selected, onChange, { multi = true } = {}) {
  // options: [[value, label]]; selected: Set
  const box = h('div', { class: 'chips', role: 'group' });
  for (const [v, label] of options) {
    const b = h('button', { type: 'button', class: 'chip' + (selected.has(v) ? ' on' : ''), 'aria-pressed': String(selected.has(v)) }, label);
    b.addEventListener('click', () => {
      if (selected.has(v)) selected.delete(v); else { if (!multi) selected.clear(); selected.add(v); }
      [...box.children].forEach((x, i) => { const on = selected.has(options[i][0]); x.classList.toggle('on', on); x.setAttribute('aria-pressed', String(on)); });
      onChange(selected);
    });
    box.append(b);
  }
  return box;
}

export const ICONS = {
  // A leaf growing out of the water in a washing machine door.
  logo: '<svg width="34" height="34" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="7.5" fill="#c9edf2"/><circle cx="16" cy="16" r="10.6" fill="#fff" stroke="#0b7285" stroke-width="2.4"/><path d="M16 8.200c3.700 2.500 3.900 7 0 10.800c-3.900-3.800-3.700-8.300 0-10.800z" fill="#5dbb7d"/><path d="M8.400 17.300c2.500-1.900 5.100-1.900 7.600 0s5.100 1.900 7.600 0A7.700 7.700 0 0 1 8.400 17.300z" fill="#0b7285"/></svg>',
  menu: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M4 12h16M4 17h16"/></svg>',
  route: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="5.5" cy="18.5" r="2.5"/><circle cx="18.5" cy="5.5" r="2.5"/><path d="M8 18.5h7.5a3.5 3.5 0 0 0 0-7h-7a3.5 3.5 0 0 1 0-6H16"/></svg>',
  invoice: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3h8.5L19 7.5V21H6z"/><path d="M14 3v5h5M9.5 12.5h6M9.5 16h6"/></svg>',
  chart: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4v16h16"/><path d="M8.500 16v-4M12.500 16V8M16.500 16v-6"/></svg>',
  calendar: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3.500" y="5" width="17" height="15.500" rx="2"/><path d="M3.500 10h17M8 3v4M16 3v4"/></svg>',
  washer: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="3" width="16" height="18" rx="2.5"/><circle cx="12" cy="13.500" r="4.200"/><path d="M8 6.500h.01M11.500 6.500h4.500"/></svg>',
  bottle: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 3h4v3.500l2.500 3V19a2 2 0 0 1-2 2h-5a2 2 0 0 1-2-2V9.500l2.500-3zM7.500 13.500h9"/></svg>',
  handshake: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 8h15M15.500 4.500 19 8l-3.500 3.500M20 16H5M8.500 12.500 5 16l3.500 3.500"/></svg>',
  till: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12h16v8H4zM6.500 12l1.500-5h8l1.500 5M10 4h5v3M10.500 16h3"/></svg>',
  pricelist: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8.500 8h4M15.500 8h.01M8.500 12h4M15.500 12h.01M8.500 16h4M15.500 16h.01"/></svg>',
  percent: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3.500 9V6h17v3a3 3 0 0 0 0 6v3h-17v-3a3 3 0 0 0 0-6zM14.500 9.500l-5 5M9.700 9.700h.01M14.300 14.300h.01"/></svg>',
  gift: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 11.500h16V21H4zM3 7.500h18v4H3zM12 7.500V21M12 7.500C10 3 6 3.500 7 7.500M12 7.500c2-4.500 6-4 5 0"/></svg>',
  megaphone: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 10v4h3l9 4.500v-13L7 10zM7.500 14l1.500 6h2.500l-1-4.500M19 9.500c1 1.500 1 3.500 0 5"/></svg>',
  star: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3.500 2.600 5.500 6 .8-4.400 4.200 1.100 6L12 17.100 6.700 20l1.100-6-4.400-4.200 6-.8z"/></svg>',
  pin: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 21s7-6.1 7-11.5A7 7 0 0 0 5 9.5C5 14.9 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/></svg>',
  locate: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.5"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/></svg>',
  search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>',
  clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
  phone: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/></svg>',
  mail: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/></svg>',
  truck: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M3 6h11v10H3zM14 9h4l3 3v4h-7"/><circle cx="7" cy="17.5" r="1.8"/><circle cx="17" cy="17.5" r="1.8"/></svg>',
  card: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18M7 15h4"/></svg>',
  coin: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="3" width="16" height="18" rx="2"/><circle cx="12" cy="13" r="4.5"/><path d="M8 6.5h2"/></svg>',
  bag: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M5 8h14l-1 12H6z"/><path d="M9 8V6a3 3 0 0 1 6 0v2"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5 9-10"/></svg>',
  globe: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18"/></svg>',
  dash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/></svg>',
  board: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="5" height="16" rx="1"/><rect x="10" y="4" width="5" height="11" rx="1"/><rect x="17" y="4" width="4" height="7" rx="1"/></svg>',
  list: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/></svg>',
  plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
  users: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.8-3.6 3.4-5.5 6.5-5.5s5.7 1.9 6.5 5.5M16 4.5a3.5 3.5 0 0 1 0 7M18 14.6c1.8.7 3 2.6 3.5 5.4"/></svg>',
  user: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="8" r="4"/><path d="M4 21c1-4.2 4.2-6.5 8-6.5s7 2.3 8 6.5"/></svg>',
  tag: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M3 12V4h8l10 10-8 8z"/><circle cx="7.5" cy="8.5" r="1.5"/></svg>',
  store: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M4 10v10h16V10M3 4h18l-1.5 6h-15z"/><path d="M9 20v-6h6v6"/></svg>',
  gear: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>',
  audit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z"/><path d="m9 12 2 2 4-4"/></svg>',
  print: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M6 9V3h12v6M6 18H4v-7h16v7h-2"/><rect x="6" y="14" width="12" height="7"/></svg>',
  scan: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M3 7V5a2 2 0 0 1 2-2h2M17 3h2a2 2 0 0 1 2 2v2M21 17v2a2 2 0 0 1-2 2h-2M7 21H5a2 2 0 0 1-2-2v-2"/><path d="M7 8v8M10 8v8M13 8v8M17 8v8"/></svg>',
  ext: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>',
};

// On phones a table row turns into a small card, and each cell needs its column's name.
export function watchTables(rootEl) {
  const seen = (el) => {
    const t = el.closest?.('table.t');
    for (const tb of t ? [t] : el.querySelectorAll?.('table.t') || []) {
      const names = [...tb.querySelectorAll(':scope > thead th')].map((x) => x.textContent);
      for (const tr of tb.querySelectorAll(':scope > tbody > tr')) {
        let at = 0;
        [...tr.children].forEach((td, i) => {
          const name = td.colSpan > 1 ? '' : names[at];
          at += td.colSpan;
          if (name) td.dataset.label = name; else delete td.dataset.label;
          td.classList.toggle('none', !td.children.length && ['', '—'].includes(td.textContent.trim()));
          td.classList.toggle('span', i > 0 && (td.colSpan > 1 || !name));
        });
      }
    }
  };
  new MutationObserver((list) => { for (const m of list) for (const n of m.addedNodes) if (n.nodeType === 1) seen(n); })
    .observe(rootEl, { childList: true, subtree: true });
}
