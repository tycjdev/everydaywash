// Shop sign-up: creates the shop's private account, its first branch (with a map pin) and the owner.
import { alertBox, busy, debounce, field, h, select } from '../lib/dom.js';
import { hoursEditor } from '../lib/hours.js';
import { pinPicker } from '../lib/map.js';
import { planPrice } from '../lib/plans.js';
import { api, countries, layout, site } from './main.js';

const LB_COUNTRIES = new Set(['US', 'LR', 'MM']);

function guessCountry(list) {
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const byTz = list.find((c) => c.timezones.includes(tz));
  if (byTz) return byTz.code;
  const region = (navigator.language || '').split('-')[1];
  return list.some((c) => c.code === region) ? region : 'US';
}

function slugify(s) {
  return s.toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
}

export async function show() {
  const token = site.token;
  if (!site.config.signups_open) {
    layout(token, 'signup', h('div', { class: 'page narrow' }, alertBox('warn', 'New shops can’t sign up right now. Please check back later.')));
    return;
  }
  const [{ countries: list, currencies }, { plans }] = await Promise.all([countries(), api.get('/plans')]);
  const wanted = Number(new URLSearchParams(location.search).get('plan'));
  const plan = plans.find((p) => p.id === wanted) || plans.find((p) => p.is_default);
  const err = alertBox('bad'); err.hidden = true;

  // --- step 1: the shop
  const name = h('input', { required: true, maxlength: 120, autocomplete: 'organization' });
  const slug = h('input', { required: true, maxlength: 40, autocapitalize: 'none', spellcheck: 'false' });
  const slugNote = h('div', { class: 'small muted' }, 'Your shop’s own address. Staff sign in there.');
  let slugTouched = false;
  const country = select(list.map((c) => ({ value: c.code, label: c.name })), guessCountry(list));
  const currency = select(currencies.map((c) => ({ value: c.code, label: `${c.code} · ${c.name}` })), '');
  const tz = h('select');
  const locale = h('select');
  const unit = select([{ value: 'kg', label: 'Kilograms (kg)' }, { value: 'lb', label: 'Pounds (lb)' }], 'kg');
  const taxName = h('input', { value: 'Tax', maxlength: 30 });
  const taxRate = h('input', { type: 'number', min: 0, max: 100, step: '0.001', value: 0 });
  const incl = select([{ value: 'true', label: 'Prices include tax' }, { value: 'false', label: 'Tax is added on top' }], 'true');

  const fillCountry = () => {
    const c = list.find((x) => x.code === country.value);
    currency.value = c.currency;
    const zones = c.timezones.length ? c.timezones : Intl.supportedValuesOf?.('timeZone') || ['UTC'];
    const mine = Intl.DateTimeFormat().resolvedOptions().timeZone;
    tz.replaceChildren(...zones.map((z) => h('option', { value: z, selected: z === mine }, z.replace(/_/g, ' '))));
    const opts = [...new Set([c.locale, `en-${c.code}`, 'en'])];
    const label = (l) => {
      let n = l;
      try { n = new Intl.DisplayNames(['en'], { type: 'language' }).of(l); } catch { /* keep code */ }
      const sample = new Date(Date.UTC(2026, 11, 31, 15, 30)).toLocaleString(l, { dateStyle: 'medium', timeStyle: 'short', timeZone: 'UTC' });
      return `${n} · ${sample}`;
    };
    locale.replaceChildren(...opts.map((l) => h('option', { value: l }, label(l))));
    unit.value = LB_COUNTRIES.has(c.code) ? 'lb' : 'kg';
    incl.value = String(!['US', 'CA'].includes(c.code)); // there, tax is added at the till
    taxName.value = { PH: 'VAT', GB: 'VAT', AU: 'GST', NZ: 'GST', IN: 'GST', CA: 'Sales tax', US: 'Sales tax', DE: 'MwSt.', JP: '消費税' }[c.code] || 'Tax';
  };
  country.addEventListener('change', fillCountry);
  fillCountry();

  const checkSlug = debounce(async () => {
    if (!slug.value) { slugNote.textContent = 'Your shop’s own address. Staff sign in there.'; return; }
    const r = await api.get('/slug-available', { slug: slug.value });
    slugNote.className = 'small ' + (r.available ? 'ok-text' : 'bad-text');
    slugNote.textContent = r.available ? `${location.host}/s/${r.slug}/ is free.` : r.reason;
  }, 350);
  name.addEventListener('input', () => { if (!slugTouched) { slug.value = slugify(name.value); checkSlug(); } });
  slug.addEventListener('input', () => { slugTouched = true; slug.value = slug.value.toLowerCase(); checkSlug(); });

  // --- step 2: where
  const bname = h('input', { maxlength: 120, placeholder: 'e.g. Main street branch (optional)' });
  const line1 = h('input', { maxlength: 200, autocomplete: 'address-line1' });
  const line2 = h('input', { maxlength: 200, autocomplete: 'address-line2' });
  const city = h('input', { maxlength: 100, autocomplete: 'address-level2' });
  const region = h('input', { maxlength: 100, autocomplete: 'address-level1' });
  const postal = h('input', { maxlength: 20, autocomplete: 'postal-code' });
  const phone = h('input', { type: 'tel', maxlength: 30, autocomplete: 'tel' });
  const dropOff = h('input', { type: 'checkbox', checked: true });
  const selfService = h('input', { type: 'checkbox' });
  const delivery = h('input', { type: 'checkbox' });
  const listMe = h('input', { type: 'checkbox', checked: true });
  let picker = null;
  const pickerBox = h('div');

  // --- step 3: hours
  const hours = hoursEditor({ mon: [['08:00', '20:00']], tue: [['08:00', '20:00']], wed: [['08:00', '20:00']], thu: [['08:00', '20:00']],
    fri: [['08:00', '20:00']], sat: [['09:00', '18:00']] });

  // --- step 4: you
  const owner = h('input', { required: true, maxlength: 120, autocomplete: 'name' });
  const email = h('input', { type: 'email', required: true, autocomplete: 'email' });
  const pw = h('input', { type: 'password', required: true, minlength: 10, autocomplete: 'new-password' });

  const steps = [
    { title: 'Your shop', body: h('div', { class: 'form-grid' },
      h('div', { class: 'wide' }, field('Shop name', name)),
      h('div', { class: 'wide' }, field('Web address', h('div', { class: 'slugrow' }, h('span', `${location.host}/s/`), slug)), slugNote),
      field('Country', country), field('Currency', currency), field('Time zone', tz),
      field('Dates and numbers', locale), field('Weigh laundry in', unit), field('Tax name', taxName),
      field('Tax rate', taxRate, '%'), field('Prices', incl)),
      check: () => {
        if (!name.value.trim()) throw new Error('Enter your shop’s name.');
        if (!slug.value.trim()) throw new Error('Choose a web address.');
      } },
    { title: 'Where you are', body: h('div', { class: 'stack' },
      h('div', { class: 'form-grid' },
        h('div', { class: 'wide' }, field('Branch name', bname)),
        h('div', { class: 'wide' }, field('Street address', line1)), h('div', { class: 'wide' }, field('Address line 2', line2)),
        field('City or town', city), field('State, province or region', region), field('Postal code', postal),
        field('Shop phone', phone, 'local or with + and country code')),
      field('Map pin', pickerBox, 'customers find you by it'),
      h('div', { class: 'row' }, h('label', { class: 'check' }, dropOff, 'Drop-off wash & fold'),
        h('label', { class: 'check' }, selfService, 'Self-service machines'), h('label', { class: 'check' }, delivery, 'Pickup & delivery')),
      h('label', { class: 'check' }, listMe, 'Show this branch on the public map (after a quick check by our team)')),
      enter: () => {
        if (!picker) {
          picker = pinPicker(site.config, { countrycodes: country.value, onPlace: (a) => {
            const street = [a.house_number, a.road].filter(Boolean).join(' ');
            if (street && !line1.value) line1.value = street;
            city.value = city.value || a.city || a.town || a.village || a.municipality || a.suburb || '';
            region.value = region.value || a.state || a.province || a.region || '';
            postal.value = postal.value || a.postcode || '';
          } });
          pickerBox.replaceChildren(picker.el);
        } else picker.refresh();
      },
      check: () => { if (picker.value().lat == null) throw new Error('Put your shop on the map: search for the address or click the map.'); } },
    { title: 'Opening hours', body: h('div', { class: 'stack' }, h('p', { class: 'muted', style: { margin: 0 } }, 'Customers see these and whether you’re open now. You can change them any time.'), hours.el) },
    { title: 'Your account', body: h('div', { class: 'form-grid' },
      h('div', { class: 'wide' }, field('Your name', owner)), h('div', { class: 'wide' }, field('Email', email)),
      h('div', { class: 'wide' }, field('Password', pw, 'at least 10 characters'))),
      check: () => {
        if (!owner.value.trim() || !email.value.trim()) throw new Error('Enter your name and email.');
        if (pw.value.length < 10) throw new Error('Use a password of at least 10 characters.');
      } },
  ];

  let at = 0;
  const stepsBar = h('div', { class: 'steps' });
  const bodyBox = h('div');
  const back = h('button', { type: 'button', onclick: () => { at -= 1; render(); } }, 'Back');
  const next = h('button', { type: 'submit', class: 'primary' }, 'Next');
  const form = h('form', { class: 'card signup', novalidate: true },
    h('div', { class: 'bd stack' }, stepsBar, err, bodyBox, h('div', { class: 'actions' }, back, next)));

  function render() {
    stepsBar.replaceChildren(...steps.map((s, i) => h('span', { class: i === at ? 'on' : i < at ? 'done' : '' }, `${i + 1}. ${s.title}`)));
    bodyBox.replaceChildren(steps[at].body);
    back.hidden = at === 0;
    next.textContent = at === steps.length - 1 ? 'Create my shop' : 'Next';
    err.hidden = true;
    steps[at].enter?.();
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const was = at;
    await busy(next, async () => {
      steps[at].check?.();
      if (at < steps.length - 1) { at += 1; return; }
      const pin = picker.value();
      const r = await api.post('/signup', {
        shop_name: name.value, slug: slug.value, country: country.value, currency: currency.value, timezone: tz.value,
        locale: locale.value, weight_unit: unit.value, tax_name: taxName.value, tax_rate: Number(taxRate.value || 0),
        prices_include_tax: incl.value === 'true', owner_name: owner.value, email: email.value, password: pw.value,
        list_on_map: listMe.checked, plan_id: plan?.id ?? null,
        branch: { name: bname.value || null, address_line1: line1.value, address_line2: line2.value, city: city.value,
          region: region.value, postal_code: postal.value, lat: pin.lat, lng: pin.lng, phone: phone.value,
          hours: hours.value(), drop_off: dropOff.checked, self_service: selfService.checked, pickup_delivery: delivery.checked },
      });
      location.href = r.app_url + '#/?welcome=1';
    }, err);
    if (at !== was) render(); // after busy(), which puts the old button label back
  });

  layout(token, 'signup', h('div', { class: 'page narrow' },
    h('div', { class: 'hero-note' }, h('h1', 'List your laundromat'),
      h('p', 'Get a private account to run your shop (orders, tickets, prices, staff) and a place on the map so customers find you. Works in any country and currency.'),
      plan ? h('p', h('b', `${plan.name} plan: ${plan.price ? `${plan.trial_days} days free, then ${planPrice(plan)}` : 'free'}. `), plan.price ? 'No card needed now. ' : '',
        h('a', { href: '/pricing' }, 'See all plans')) : null),
    form));
  render();
  name.focus();
}
