// Money, dates and numbers in a shop's own locale, currency and time zone (any country).
export function formatter({ locale = 'en', currency = 'USD', timezone, decimals } = {}) {
  const loc = safeLocale(locale);
  const tz = safeZone(timezone);
  const cur = new Intl.NumberFormat(loc, { style: 'currency', currency, minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  const curDigits = cur.resolvedOptions().maximumFractionDigits;
  const dOpts = { year: 'numeric', month: 'short', day: 'numeric', timeZone: tz };
  const tOpts = { hour: 'numeric', minute: '2-digit', timeZone: tz };
  const f = {
    locale: loc, currency, timezone: tz, digits: curDigits,
    money: (v) => (v === null || v === undefined || v === '' ? '—' : cur.format(v)),
    num: (v, max = 3) => (v === null || v === undefined || v === '' ? '—' : new Intl.NumberFormat(loc, { maximumFractionDigits: max }).format(v)),
    int: (v) => new Intl.NumberFormat(loc).format(v || 0),
    date: (v) => (v ? new Date(v.length === 10 ? v + 'T12:00:00' : v).toLocaleDateString(loc, v.length === 10 ? { year: 'numeric', month: 'short', day: 'numeric' } : dOpts) : '—'),
    dateTime: (v) => (v ? new Date(v).toLocaleString(loc, { ...dOpts, ...tOpts }) : '—'),
    time: (v) => (v ? new Date(v).toLocaleTimeString(loc, tOpts) : '—'),
    weekdayTime: (v) => (v ? new Date(v).toLocaleString(loc, { weekday: 'short', ...tOpts }) : '—'),
    dayTime: (v) => {
      if (!v) return '—';
      const d = new Date(v);
      const key = (x) => x.toLocaleDateString('en-CA', { timeZone: tz });
      const today = key(new Date());
      const tomorrow = key(new Date(Date.now() + 86400000));
      const t = d.toLocaleTimeString(loc, tOpts);
      if (key(d) === today) return `Today ${t}`;
      if (key(d) === tomorrow) return `Tomorrow ${t}`;
      return d.toLocaleString(loc, { weekday: 'short', month: 'short', day: 'numeric', ...tOpts });
    },
    clock: (hhmm) => {
      if (!hhmm) return '';
      if (hhmm === '24:00') hhmm = '00:00';
      const [hh, mm] = hhmm.split(':').map(Number);
      return new Date(Date.UTC(2000, 0, 1, hh, mm)).toLocaleTimeString(loc, { hour: 'numeric', minute: '2-digit', timeZone: 'UTC' });
    },
    ago: (v) => {
      if (!v) return 'never';
      const s = (Date.now() - new Date(v).getTime()) / 1000;
      const rtf = new Intl.RelativeTimeFormat(loc, { numeric: 'auto' });
      if (s < 60) return rtf.format(0, 'second');
      if (s < 3600) return rtf.format(-Math.round(s / 60), 'minute');
      if (s < 86400) return rtf.format(-Math.round(s / 3600), 'hour');
      return rtf.format(-Math.round(s / 86400), 'day');
    },
  };
  return f;
}

function safeLocale(l) { try { return Intl.getCanonicalLocales(l)[0] || 'en'; } catch { return 'en'; } }
function safeZone(z) { if (!z) return undefined; try { new Intl.DateTimeFormat('en', { timeZone: z }); return z; } catch { return undefined; } }

export const UNIT_LABEL = { kg: 'kg', lb: 'lb', item: 'item', load: 'load', pair: 'pair', set: 'set' };
export const KIND_LABEL = {
  wash_fold: 'Wash & fold', dry_clean: 'Dry cleaning', ironing: 'Ironing', self_service: 'Self-service',
  bedding: 'Bedding & bulky', shoes: 'Shoes', addon: 'Add-ons', other: 'Other',
};
export function per(unit) { return unit === 'item' ? 'each' : `per ${UNIT_LABEL[unit] || unit}`; }
export function countryName(code, locale = 'en') {
  try { return new Intl.DisplayNames([locale], { type: 'region' }).of(code); } catch { return code; }
}
