// Opening hours: display and an editor. Hours are {"mon": [["08:00","20:00"]], ...}.
import { h } from './dom.js';

export const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];

export function dayName(day, locale = 'en', style = 'long') {
  const d = new Date(Date.UTC(2024, 0, 1 + DAYS.indexOf(day))); // 2024-01-01 was a Monday
  return d.toLocaleDateString(locale, { weekday: style, timeZone: 'UTC' });
}

export function openLabel(open, f) {
  if (!open || !open.known) return { text: 'Hours not listed', cls: '' };
  if (open.open) return { text: open.closes_at ? `Open · closes ${f.time(open.closes_at)}` : 'Open 24 hours', cls: 'ok' };
  return { text: open.opens_at ? `Closed · opens ${f.dayTime(open.opens_at)}` : 'Closed', cls: 'bad' };
}

export function hoursTable(hours, f, todayKey) {
  const rows = DAYS.map((d) => {
    const periods = hours?.[d] || [];
    const txt = !periods.length ? 'Closed'
      : periods.length === 1 && periods[0][0] === '00:00' && periods[0][1] === '24:00' ? 'Open 24 hours'
        : periods.map(([a, b]) => `${f.clock(a)} – ${f.clock(b)}`).join(', ');
    return h('tr', { class: d === todayKey ? 'today' : null }, h('th', dayName(d, f.locale)), h('td', txt));
  });
  return h('table', { class: 'hours' }, h('tbody', rows));
}

export function todayKey(timezone) {
  const wd = new Date().toLocaleDateString('en-US', { weekday: 'short', timeZone: timezone }).toLowerCase().slice(0, 3);
  return DAYS.includes(wd) ? wd : null;
}

// Editor: one row per day with "closed" / up to two periods. getValue() returns the hours object.
export function hoursEditor(hours = {}, locale = 'en') {
  const rows = {};
  const box = h('div', { class: 'hours-editor' });
  const copyBtn = h('button', { type: 'button', class: 'small', onclick: () => {
    const first = value().mon || [];
    for (const d of DAYS.slice(1)) setDay(d, first);
  } }, "Copy Monday's hours to every day");
  for (const d of DAYS) {
    const open = h('input', { type: 'checkbox', 'aria-label': `${dayName(d, locale)} open` });
    const a1 = h('input', { type: 'time', step: 900 }); const b1 = h('input', { type: 'time', step: 900 });
    const a2 = h('input', { type: 'time', step: 900 }); const b2 = h('input', { type: 'time', step: 900 });
    const second = h('span', { class: 'second' }, ' and ', a2, '–', b2);
    const add = h('button', { type: 'button', class: 'ghost small', title: 'Add a second period' }, '+ split');
    const allDay = h('label', { class: 'check small' }, h('input', { type: 'checkbox' }), '24 h');
    const times = h('span', { class: 'times' }, a1, '–', b1, second, add, allDay);
    add.addEventListener('click', () => { second.hidden = !second.hidden; add.textContent = second.hidden ? '+ split' : '− split'; });
    const sync = () => {
      times.hidden = !open.checked;
      const all = allDay.firstChild.checked;
      for (const x of [a1, b1, a2, b2, add]) x.disabled = all;
    };
    open.addEventListener('change', () => { if (open.checked && !a1.value) { a1.value = '08:00'; b1.value = '20:00'; } sync(); });
    allDay.firstChild.addEventListener('change', sync);
    rows[d] = { open, a1, b1, a2, b2, second, add, allDay: allDay.firstChild, sync };
    box.append(h('div', { class: 'hrow' }, h('label', { class: 'check day' }, open, dayName(d, locale)), times));
  }
  function setDay(d, periods) {
    const r = rows[d];
    r.open.checked = !!periods.length;
    const all = periods.length === 1 && periods[0][0] === '00:00' && periods[0][1] === '24:00';
    r.allDay.checked = all;
    r.a1.value = periods[0]?.[0] === '24:00' ? '00:00' : (periods[0]?.[0] || '');
    r.b1.value = periods[0]?.[1] === '24:00' ? '00:00' : (periods[0]?.[1] || '');
    r.a2.value = periods[1]?.[0] || ''; r.b2.value = periods[1]?.[1] === '24:00' ? '00:00' : (periods[1]?.[1] || '');
    r.second.hidden = !periods[1]; r.add.textContent = periods[1] ? '− split' : '+ split';
    r.sync();
  }
  const fixClose = (v) => (v === '00:00' ? '24:00' : v);
  function value() {
    const out = {};
    for (const d of DAYS) {
      const r = rows[d];
      if (!r.open.checked) { out[d] = []; continue; }
      if (r.allDay.checked) { out[d] = [['00:00', '24:00']]; continue; }
      const p = [];
      if (r.a1.value && r.b1.value) p.push([r.a1.value, fixClose(r.b1.value)]);
      if (!r.second.hidden && r.a2.value && r.b2.value) p.push([r.a2.value, fixClose(r.b2.value)]);
      out[d] = p;
    }
    return out;
  }
  for (const d of DAYS) setDay(d, hours?.[d] || []);
  box.append(h('div', { class: 'row', style: { marginTop: '6px' } }, copyBtn));
  return { el: box, value };
}
