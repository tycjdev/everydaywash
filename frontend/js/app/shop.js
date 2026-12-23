// The shop's own set-up: branches (map pin, hours, photos), people, settings, audit log and my account.
import { taxRatesCard } from './money.js';
import { ICONS, alertBox, badge, busy, card, clear, confirmBox, debounce, field, h, modal, pageHead, pager, select, svg, table, toast } from '../lib/dom.js';
import { countryName } from '../lib/fmt.js';
import { hoursEditor, openLabel } from '../lib/hours.js';
import { pinPicker } from '../lib/map.js';
import { ROLE_LABEL, SLUG, api, app, can, go, setSession } from './state.js';

let publicConfig = null;
const config = async () => (publicConfig ||= await (await fetch('/api/public/config')).json());

// ---------------------------------------------------------------- branches

export async function branches(_p, el) {
  const list = await api.get('/branches');
  const f = app.f;
  const listed = app.shop.listing_status === 'approved';
  clear(el, pageHead('Branches', listed ? 'Public branches appear on the EverydayWash map.' : 'Your branches appear on the EverydayWash map once the shop is approved.',
    can('branches.edit') ? h('a', { class: 'btn primary', href: '#/branches/new' }, svg(ICONS.plus), 'Branch') : null),
  h('div', { class: 'grid k2' }, list.map((b) => {
    const ol = openLabel(b.open, f);
    return h('a', { class: 'card branch-card', href: `#/branches/${b.id}` },
      b.photos[0] ? h('img', { src: `/api/s/${SLUG}/photos/${b.photos[0].id}`, alt: '' }) : h('div', { class: 'noimg' }, svg(ICONS.store)),
      h('div', { class: 'bd' },
        h('div', { class: 'row' }, h('h2', b.name), h('span', { class: 'mono muted' }, b.code), h('span', { class: 'grow' }),
          b.is_active ? null : badge('Closed', 'bad'), b.is_public ? badge('On the map', listed ? 'ok' : 'warn') : badge('Hidden')),
        h('div', { class: 'muted' }, b.address || 'No address yet'),
        h('div', { class: 'small', style: { marginTop: '6px' } }, h('i', { class: `open-dot ${ol.cls}` }), ol.text),
        h('div', { class: 'row small', style: { marginTop: '6px' } }, b.drop_off ? badge('Drop-off') : null, b.self_service ? badge('Self-service') : null,
          b.pickup_delivery ? badge('Pickup & delivery') : null, b.lat == null ? badge('No map pin', 'bad') : null),
        listed && b.is_public ? h('div', { class: 'small', style: { marginTop: '8px' } }, h('span', { class: 'link', onclick: (e) => { e.preventDefault(); window.open(`/l/${SLUG}/${b.slug}`, '_blank'); } }, 'Open public page ↗')) : null));
  })));
}

export async function branchForm({ id }, el) {
  const isNew = id === 'new';
  const b = isNew ? { hours: {}, drop_off: true, is_public: true, show_phone: true, show_email: true, is_active: true, timezone: app.shop.timezone, photos: [] }
    : (await api.get('/branches')).find((x) => x.id === Number(id));
  if (!b) throw new Error('No such branch.');
  const edit = can('branches.edit');
  const cfg = await config();
  const inp = (k, attrs = {}) => h('input', { value: b[k] ?? '', disabled: !edit, ...attrs });
  const name = inp('name', { maxlength: 120 }); const code = inp('code', { maxlength: 6, class: 'mono' }); const slug = inp('slug', { maxlength: 40 });
  const a1 = inp('address_line1', { maxlength: 200 }); const a2 = inp('address_line2', { maxlength: 200 });
  const city = inp('city', { maxlength: 100 }); const region = inp('region', { maxlength: 100 }); const postal = inp('postal_code', { maxlength: 20 });
  const phone = h('input', { type: 'tel', value: b.phone_display || '', disabled: !edit }); const email = inp('email', { type: 'email' });
  const tz = h('input', { value: b.timezone, list: 'tz-list', disabled: !edit });
  const tzList = h('datalist', { id: 'tz-list' }, (Intl.supportedValuesOf?.('timeZone') || []).map((z) => h('option', { value: z })));
  const desc = h('textarea', { maxlength: 1000, disabled: !edit }, b.description || '');
  const dnote = inp('delivery_note', { maxlength: 200, placeholder: 'e.g. Free pickup within 3 km' });
  const cb = (k) => h('input', { type: 'checkbox', checked: b[k], disabled: !edit });
  const flags = Object.fromEntries(['drop_off', 'self_service', 'pickup_delivery', 'is_public', 'show_phone', 'show_email', 'is_active'].map((k) => [k, cb(k)]));
  const hours = hoursEditor(b.hours, app.shop.locale);
  const picker = pinPicker(cfg, { lat: b.lat, lng: b.lng, color: app.shop.brand_color, countrycodes: app.shop.country, onPlace: (a) => {
    const street = [a.house_number, a.road].filter(Boolean).join(' ');
    if (street && !a1.value) a1.value = street;
    city.value = city.value || a.city || a.town || a.village || a.suburb || '';
    region.value = region.value || a.state || a.province || '';
    postal.value = postal.value || a.postcode || '';
  } });
  const err = alertBox('bad'); err.hidden = true;
  const save = h('button', { class: 'primary' }, isNew ? 'Add branch' : 'Save branch');
  save.addEventListener('click', () => busy(save, async () => {
    const pin = picker.value();
    const body = { name: name.value, code: code.value, slug: slug.value || null, address_line1: a1.value || null, address_line2: a2.value || null,
      city: city.value || null, region: region.value || null, postal_code: postal.value || null, lat: pin.lat, lng: pin.lng, timezone: tz.value,
      phone: phone.value || null, email: email.value || null, hours: hours.value(), description: desc.value || null, delivery_note: dnote.value || null,
      ...Object.fromEntries(Object.entries(flags).map(([k, x]) => [k, x.checked])) };
    const saved = isNew ? await api.post('/branches', body) : await api.put(`/branches/${b.id}`, body);
    toast('Branch saved.');
    const s = await api.get('/session'); setSession(s);
    go(`branches/${saved.id}`);
  }, err));

  const photos = h('div', { class: 'photo-strip' });
  const drawPhotos = (list) => clear(photos, list.map((p) => h('figure', h('img', { src: `/api/s/${SLUG}/photos/${p.id}`, alt: p.caption || '' }),
    edit ? h('button', { class: 'small', 'aria-label': 'Remove photo', onclick: async () => {
      if (!(await confirmBox('Remove this photo?', 'It disappears from your public page.', 'Remove', true))) return;
      await api.del(`/photos/${p.id}`); drawPhotos(list.filter((x) => x.id !== p.id));
    } }, '✕') : null)), list.length ? null : h('div', { class: 'muted' }, 'No photos yet. Shops with photos get more visits.'));
  drawPhotos(b.photos);
  const file = h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp', hidden: true });
  file.addEventListener('change', async () => {
    const fl = file.files[0];
    if (!fl) return;
    if (fl.size > 3 * 1024 * 1024) { toast('That photo is over 3 MB. Use a smaller one.', true); return; }
    try {
      const p = await api.upload(`/branches/${b.id}/photos`, fl);
      b.photos.push(p); drawPhotos(b.photos); toast('Photo added.');
    } catch (e) { toast(e.message, true); }
    file.value = '';
  });

  clear(el, h('div', { class: 'crumbs' }, h('a', { href: '#/branches' }, 'Branches'), ' / ', isNew ? 'New' : b.name),
    pageHead(isNew ? 'New branch' : b.name, null, edit ? save : null), err,
    h('div', { class: 'grid split' },
      h('div', { class: 'stack' },
        card('Branch', h('div', { class: 'form-grid' }, h('div', { class: 'wide' }, field('Name', name)), field('Code', code, 'on tickets'),
          field('Web address', slug, `/l/${SLUG}/…`), field('Phone', phone), field('Email', email), field('Time zone', h('div', tz, tzList)),
          h('div', { class: 'wide' }, field('About this branch', desc, 'shown on your public page')))),
        card('Address and map pin', h('div', { class: 'stack' }, h('div', { class: 'form-grid' },
          h('div', { class: 'wide' }, field('Street address', a1)), h('div', { class: 'wide' }, field('Address line 2', a2)),
          field('City or town', city), field('State, province or region', region), field('Postal code', postal),
          field('Country', h('input', { value: countryName(app.shop.country), disabled: true }))), picker.el)),
        card('Opening hours', hours.el)),
      h('div', { class: 'stack' },
        card('Services here', h('div', { class: 'stack', style: { gap: '8px' } },
          h('label', { class: 'check' }, flags.drop_off, 'Drop-off wash & fold'), h('label', { class: 'check' }, flags.self_service, 'Self-service machines'),
          h('label', { class: 'check' }, flags.pickup_delivery, 'Pickup & delivery'), field('Delivery note', dnote))),
        card('Public page', h('div', { class: 'stack', style: { gap: '8px' } },
          h('label', { class: 'check' }, flags.is_public, 'Show on the EverydayWash map'), h('label', { class: 'check' }, flags.show_phone, 'Show phone number'),
          h('label', { class: 'check' }, flags.show_email, 'Show email address'), h('label', { class: 'check' }, flags.is_active, 'Open for business'))),
        isNew ? null : card('Photos', h('div', { class: 'stack' }, photos,
          edit ? h('div', file, h('button', { class: 'small', onclick: () => file.click() }, svg(ICONS.plus), 'Add photo'), h('span', { class: 'muted small' }, ' JPEG, PNG or WebP, up to 3 MB')) : null)))));
}

// ---------------------------------------------------------------- people

export async function people(_p, el) {
  const users = await api.get('/users');
  const f = app.f;
  const reload = () => people(_p, el);
  clear(el, pageHead('People', 'Everyone who signs in to this shop.', h('button', { class: 'primary', onclick: () => userModal({ role: 'staff', branch_ids: [] }, reload) }, svg(ICONS.plus), 'Person')),
    card(null, table([
      { label: 'Name', render: (u) => h('div', h('b', u.name), h('div', { class: 'muted small' }, u.email)) },
      { label: 'Role', render: (u) => ROLE_LABEL[u.role] },
      { label: 'Branches', render: (u) => (u.branch_ids.length ? u.branch_ids.map((id) => app.branches.find((b) => b.id === id)?.name).join(', ') : 'All') },
      { label: 'Last sign-in', render: (u) => f.ago(u.last_login_at) },
      { label: '', render: (u) => (u.is_active ? (u.must_change_password ? badge('New password needed', 'warn') : '') : badge('Switched off', 'bad')) },
    ], users, { onRow: (u) => userModal(u, reload) })),
    card('What each role can do', table([
      { label: '', render: (r) => r[0] }, { label: 'Owner', render: (r) => r[1] }, { label: 'Manager', render: (r) => r[2] },
      { label: 'Counter staff', render: (r) => r[3] }, { label: 'Driver', render: (r) => r[4] },
    ], [['Take orders, customers, payments', '✓', '✓', '✓', 'payments only'], ['Move orders along the board', '✓', '✓', '✓', 'deliveries'],
      ['Discounts, refunds, cancel, reopen', '✓', '✓', '', ''], ['Prices, branches, people, reports, audit', '✓', '✓', '', ''],
      ['Shop settings (currency, tax)', '✓', '', '', '']])));
}

function userModal(u, done) {
  const name = h('input', { value: u.name || '', maxlength: 120 });
  const email = h('input', { type: 'email', value: u.email || '' });
  const phone = h('input', { type: 'tel', value: u.phone || '' });
  const roles = Object.entries(ROLE_LABEL).filter(([k]) => k !== 'owner' || app.user.role === 'owner' || u.role === 'owner');
  const role = select(roles.map(([value, label]) => ({ value, label })), u.role);
  const pw = h('input', { type: 'text', autocomplete: 'off', placeholder: u.id ? 'Leave empty to keep their password' : 'At least 10 characters' });
  const active = h('input', { type: 'checkbox', checked: u.is_active ?? true });
  const boxes = app.branches.map((b) => h('label', { class: 'check' }, h('input', { type: 'checkbox', value: b.id, checked: u.branch_ids.includes(b.id) }), b.name));
  const err = alertBox('bad'); err.hidden = true;
  let m;
  const ok = h('button', { class: 'primary' }, u.id ? 'Save' : 'Add person');
  ok.addEventListener('click', () => busy(ok, async () => {
    const body = { name: name.value, email: email.value, phone: phone.value || null, role: role.value, password: pw.value || null,
      is_active: active.checked, branch_ids: boxes.map((l) => l.firstChild).filter((c) => c.checked).map((c) => Number(c.value)) };
    if (u.id) await api.put(`/users/${u.id}`, body); else await api.post('/users', body);
    m.close(); toast(u.id ? 'Saved.' : `${body.name} can sign in now. They choose their own password at first sign-in.`); done();
  }, err));
  m = modal(u.id ? u.name : 'Add a person', h('div', { class: 'stack' }, err,
    h('div', { class: 'form-grid' }, h('div', { class: 'wide' }, field('Name', name)), field('Email', email), field('Phone', phone), field('Role', role),
      field(u.id ? 'New password' : 'First password', pw)),
    app.branches.length > 1 ? field('Works at', h('div', { class: 'row' }, boxes), 'none ticked = every branch') : null,
    u.id ? h('label', { class: 'check' }, active, 'Can sign in') : null), { actions: [ok] });
}

// ---------------------------------------------------------------- settings

export async function settings(_p, el) {
  const s = app.shop;
  const data = await (await fetch('/api/public/countries')).json();
  const name = h('input', { value: s.name, maxlength: 120 });
  const country = select(data.countries.map((c) => ({ value: c.code, label: c.name })), s.country);
  const currency = select(data.currencies.map((c) => ({ value: c.code, label: `${c.code} · ${c.name}` })), s.currency);
  const tz = h('input', { value: s.timezone, list: 'tz-all' });
  const tzList = h('datalist', { id: 'tz-all' }, (Intl.supportedValuesOf?.('timeZone') || []).map((z) => h('option', { value: z })));
  const locale = h('input', { value: s.locale, maxlength: 20, placeholder: 'e.g. en-GB, fr-FR, ja-JP' });
  const sample = h('div', { class: 'muted small' });
  const showSample = () => { try { sample.textContent = `Looks like: ${new Date().toLocaleString(locale.value, { dateStyle: 'medium', timeStyle: 'short' })} · ${new Intl.NumberFormat(locale.value, { style: 'currency', currency: currency.value }).format(1234.5)}`; } catch { sample.textContent = 'Not a language code we recognise.'; } };
  locale.addEventListener('input', showSample); currency.addEventListener('change', showSample); showSample();
  const unit = select([{ value: 'kg', label: 'Kilograms' }, { value: 'lb', label: 'Pounds' }], s.weight_unit);
  const taxName = h('input', { value: s.tax_name, maxlength: 30 });
  const taxRate = h('input', { type: 'number', min: 0, max: 100, step: '0.001', value: s.tax_rate });
  const incl = select([{ value: 'true', label: 'Prices include tax' }, { value: 'false', label: 'Tax is added on top' }], String(s.prices_include_tax));
  const taxNo = h('input', { value: s.tax_number || '', maxlength: 40 });
  const prefix = h('input', { value: s.ticket_prefix, maxlength: 6, class: 'mono' });
  const footer = h('textarea', { maxlength: 500 }, s.receipt_footer || '');
  const cEmail = h('input', { type: 'email', value: s.contact_email || '' });
  const cPhone = h('input', { type: 'tel', value: s.contact_phone_display || '' });
  const web = h('input', { value: s.website || '', placeholder: 'https://' });
  const showPrices = h('input', { type: 'checkbox', checked: s.show_prices_public });
  const color = h('input', { type: 'color', value: s.brand_color });
  const loyalty = h('input', { type: 'checkbox', checked: s.loyalty_enabled });
  const spendPer = h('input', { type: 'number', min: 0, step: 'any', value: s.loyalty_spend_per_point ?? 1 });
  const pointValue = h('input', { type: 'number', min: 0, step: 'any', value: s.loyalty_point_value ?? 0 });
  const terms = h('input', { type: 'number', min: 0, max: 120, value: s.invoice_terms_days ?? 30 });
  const err = alertBox('bad'); err.hidden = true;
  const save = h('button', { class: 'primary' }, 'Save settings');
  save.addEventListener('click', () => busy(save, async () => {
    const shop = await api.put('/settings', { name: name.value, country: country.value, currency: currency.value, locale: locale.value, timezone: tz.value,
      weight_unit: unit.value, tax_name: taxName.value, tax_rate: Number(taxRate.value || 0), prices_include_tax: incl.value === 'true', tax_number: taxNo.value || null,
      ticket_prefix: prefix.value, receipt_footer: footer.value || null, contact_email: cEmail.value || null, contact_phone: cPhone.value || null,
      website: web.value || null, show_prices_public: showPrices.checked, brand_color: color.value,
      loyalty_enabled: loyalty.checked, loyalty_spend_per_point: Number(spendPer.value) || null, loyalty_point_value: Number(pointValue.value || 0),
      invoice_terms_days: Number(terms.value || 0) });
    const sess = await api.get('/session'); setSession({ ...sess, shop });
    toast('Settings saved.');
    window.dispatchEvent(new Event('ew:shell'));
  }, err));
  const cfg = await config();
  const listing = { approved: ['On the EverydayWash map', 'ok'], pending: ['Waiting for approval', 'warn'], rejected: ['Not on the map', 'bad'] }[s.listing_status];
  clear(el, pageHead('Settings', s.name, save), err,
    h('div', { class: 'grid split' },
      h('div', { class: 'stack' },
        card('Shop', h('div', { class: 'form-grid' }, h('div', { class: 'wide' }, field('Shop name', name)), field('Brand colour', color),
          field('Ticket prefix', prefix, `tickets read ${prefix.value || ''}1042`), h('div', { class: 'wide' }, field('Receipt footer', footer)))),
        card('Country, money and formats', h('div', { class: 'stack' }, h('div', { class: 'form-grid' },
          field('Country', country), field('Currency', currency, 'locked once you have orders'), field('Time zone', h('div', tz, tzList)),
          field('Language and region', locale, 'controls date and number formats'), field('Weigh laundry in', unit)), sample)),
        card('Tax', h('div', { class: 'form-grid' }, field('Tax name', taxName), field('Rate', taxRate, '%'), field('Prices', incl), field('Your tax number', taxNo))),
        await taxRatesCard(),
        card('Loyalty and business customers', h('div', { class: 'stack' },
          h('label', { class: 'check' }, loyalty, ' Customers earn points when an order is completed'),
          h('div', { class: 'form-grid' }, field('Spend for 1 point', spendPer), field('1 point is worth', pointValue, 'as store credit'),
            field('Invoices are due after', terms, 'days'))))),
      h('div', { class: 'stack' },
        card('Public listing', h('div', { class: 'stack' }, h('div', badge(listing[0], listing[1])),
          s.listing_note ? alertBox('warn', s.listing_note) : null,
          h('label', { class: 'check' }, showPrices, 'Show prices on the public page'),
          field('Contact email', cEmail), field('Contact phone', cPhone), field('Website', web))),
        card('Your shop’s addresses', h('dl', { class: 'facts' },
          h('dt', 'Staff app'), h('dd', h('span', { class: 'mono' }, `${location.origin}/s/${SLUG}/`)),
          cfg.base_domain ? [h('dt', 'Also at'), h('dd', h('span', { class: 'mono' }, `${location.protocol}//${SLUG}.${cfg.base_domain}/`))] : null,
          h('dt', 'Public page'), h('dd', s.listing_status === 'approved' ? h('a', { href: `/l/${SLUG}`, target: '_blank' }, `${location.origin}/l/${SLUG}`) : 'After approval'))),
        domainCard(cfg), await planCard())));
}

function domainCard(cfg) {
  const s = app.shop;
  const input = h('input', { value: s.custom_domain || '', placeholder: 'laundry.yourname.com' });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'small' }, 'Save domain');
  btn.addEventListener('click', () => busy(btn, async () => {
    const r = await api.put('/domain', { custom_domain: input.value || null });
    app.shop.custom_domain = r.custom_domain;
    toast(r.custom_domain ? 'Domain saved. Point it at EverydayWash as below.' : 'Domain removed.');
  }, err));
  return card('Your own domain', h('div', { class: 'stack' }, err,
    h('div', { class: 'muted small' }, 'Use your own address for the staff app, such as laundry.yourname.com. At your domain provider, add a CNAME record for it pointing to ',
      h('b', { class: 'mono' }, cfg.base_domain || location.hostname), '. The platform’s web server needs to issue a certificate for it, which happens on the first visit.'),
    h('div', { class: 'row' }, input, btn)));
}

async function planCard() {
  const b = await api.get('/billing').catch(() => null);
  if (!b) return null;
  const STATE = { free: ['Free', 'ok'], trial: ['Free trial', 'info'], paid: ['Paid', 'ok'], past_due: ['Card declined', 'warn'], overdue: ['Payment due', 'warn'] };
  const resend = h('button', { class: 'small' }, 'Send the check again');
  resend.addEventListener('click', () => busy(resend, async () => {
    const r = await api.post('/auth/verify-email');
    toast(r.verified ? 'Already confirmed.' : `Sent to ${r.sent_to}.`);
  }));
  return card('Your plan', h('dl', { class: 'facts' },
    h('dt', 'Plan'), h('dd', b.plan ? `${b.plan.name}${b.plan.price ? ` · ${new Intl.NumberFormat(app.f.locale, { style: 'currency', currency: b.plan.currency }).format(b.plan.price)} a ${b.plan.interval}` : ''}` : 'None'),
    h('dt', 'Status'), h('dd', badge(...STATE[b.state]), b.days_left != null ? ` ${b.days_left} days left` : ''),
    b.plan ? [h('dt', 'Includes'), h('dd', `${b.plan.max_branches ?? 'Any number of'} branches, ${b.plan.max_staff ?? 'any number of'} staff accounts`)] : null,
    h('dt', ''), h('dd', h('a', { href: '#/billing' }, 'Change plan or pay')),
    h('dt', 'Contact email'), h('dd', b.email_verified ? badge('Confirmed', 'ok') : h('span', badge('Not confirmed yet', 'warn'), ' ', resend))));
}

// ---------------------------------------------------------------- audit

export async function audit(_p, el) {
  const f = app.f;
  let page = 1;
  const q = h('input', { type: 'search', placeholder: 'Search what happened or who did it' });
  const body = h('div');
  const load = async () => {
    const d = await api.get('/audit', { q: q.value, page });
    clear(body, table([
      { label: 'When', render: (e) => h('span', { class: 'nowrap' }, f.dateTime(e.at)) },
      { label: 'Who', render: (e) => e.user_name || '—' },
      { label: 'What', render: (e) => h('div', e.summary, e.changes ? h('div', { class: 'muted small' }, Object.entries(e.changes).map(([k, [a, b]]) => `${k}: ${a ?? '—'} → ${b ?? '—'}`).join(' · ')) : null) },
      { label: 'From', render: (e) => h('span', { class: 'muted small' }, e.ip || '') },
    ], d.rows), d.total > d.per_page ? pager(d, (p) => { page = p; load(); }) : null);
  };
  q.addEventListener('input', debounce(() => { page = 1; load(); }, 300));
  clear(el, pageHead('Audit log', 'Every change and sign-in at this shop.'), h('section', { class: 'card' }, h('div', { class: 'filters' }, q), h('div', { class: 'bd flush' }, body)));
  await load();
}

// ---------------------------------------------------------------- my account

export async function account(_p, el) {
  const u = app.user;
  const name = h('input', { value: u.name, maxlength: 120 });
  const phone = h('input', { type: 'tel', value: u.phone || '' });
  const cur = h('input', { type: 'password', autocomplete: 'current-password' });
  const nw = h('input', { type: 'password', autocomplete: 'new-password' });
  const err1 = alertBox('bad'); err1.hidden = true;
  const err2 = alertBox('bad'); err2.hidden = true;
  const b1 = h('button', { class: 'primary' }, 'Save');
  b1.addEventListener('click', () => busy(b1, async () => { app.user = await api.patch('/me', { name: name.value, phone: phone.value || null }); toast('Saved.'); }, err1));
  const b2 = h('button', { class: 'primary' }, 'Change password');
  b2.addEventListener('click', () => busy(b2, async () => { await api.post('/auth/password', { current: cur.value, new: nw.value }); cur.value = ''; nw.value = ''; toast('Password changed.'); }, err2));
  clear(el, pageHead('My account', `${ROLE_LABEL[u.role]} at ${app.shop.name}`),
    h('div', { class: 'grid k2' }, card('Me', h('div', { class: 'stack' }, err1, field('Name', name), field('Email', h('input', { value: u.email, disabled: true })), field('Phone', phone), h('div', { class: 'actions' }, b1))),
      card('Password', h('div', { class: 'stack' }, err2, field('Current password', cur), field('New password', nw, 'at least 10 characters'), h('div', { class: 'actions' }, b2))),
      pinCard()));
}

function pinCard() {
  const pin = h('input', { type: 'password', inputmode: 'numeric', autocomplete: 'off', maxlength: 8, placeholder: '4 to 8 digits' });
  const err = alertBox('bad'); err.hidden = true;
  const b = h('button', { class: 'primary' }, 'Save PIN');
  b.addEventListener('click', () => busy(b, async () => { await api.put('/me/pin', { pin: pin.value || null }); pin.value = ''; toast('PIN saved.'); }, err));
  const off = h('button', { class: 'ghost' }, 'Remove my PIN');
  off.addEventListener('click', () => busy(off, async () => { await api.put('/me/pin', { pin: null }); toast('PIN removed.'); }, err));
  return card('Quick-switch PIN', h('div', { class: 'stack' }, err,
    h('div', { class: 'muted small' }, 'At a shared counter, a colleague who is signed in can hand over to you with Switch at the top. Your PIN only works on a computer that is already signed in to this shop.'),
    field('PIN', pin), h('div', { class: 'actions' }, off, b)));
}

export function forcePassword(root, then) {
  const cur = h('input', { type: 'password', autocomplete: 'current-password', required: true });
  const nw = h('input', { type: 'password', autocomplete: 'new-password', required: true });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit', style: { width: '100%' } }, 'Set my password');
  const form = h('form', { class: 'stack' }, h('p', { style: { margin: 0 } }, `Welcome, ${app.user.name}. Choose your own password to continue.`), err,
    field('Password you were given', cur), field('Your new password', nw, 'at least 10 characters'), btn);
  form.addEventListener('submit', (e) => { e.preventDefault(); busy(btn, async () => { await api.post('/auth/password', { current: cur.value, new: nw.value }); then(); }, err); });
  clear(root, h('div', { class: 'auth' }, h('div', { class: 'box' }, h('div', { class: 'brand' }, svg(ICONS.logo), app.shop.name), form)));
}

