// A laundromat's public page: photos, hours, services and prices, map, contact and order tracking.
import { ICONS, alertBox, busy, card, field, h, svg } from '../lib/dom.js';
import { countryName, formatter, per } from '../lib/fmt.js';
import { hoursTable, openLabel, todayKey } from '../lib/hours.js';
import { baseMap, pinIcon } from '../lib/map.js';
import { api, go, layout, site } from './main.js';
import { bookCard, reviewsCard, stars } from './extra.js';

export async function show([shopSlug, branchSlug]) {
  const token = site.token;
  const d = await api.get(`/shops/${shopSlug}${branchSlug ? '/' + branchSlug : ''}`);
  const { shop, branch } = d;
  document.title = `${shop.name}${branch.name !== shop.name ? ' · ' + branch.name : ''} · EverydayWash`;
  const f = formatter({ locale: shop.locale, currency: shop.currency, timezone: branch.timezone, decimals: shop.currency_decimals });
  const ol = openLabel(branch.open, f);
  document.documentElement.style.setProperty('--accent', shop.color);

  const photos = d.photos.map((p) => h('img', { src: `/api/public/photos/${p.id}`, alt: p.caption || `${shop.name} photo` }));
  const gallery = photos.length ? h('div', { class: 'gallery' + (photos.length === 1 ? ' single' : '') },
    photos[0], photos.length > 1 ? h('div', { class: 'thumbs' }, photos.slice(1, 3)) : null) : null;

  const tools = [];
  if (branch.lat != null) {
    tools.push(h('a', { class: 'btn', href: `https://www.openstreetmap.org/directions?to=${branch.lat}%2C${branch.lng}`, target: '_blank', rel: 'noopener' }, svg(ICONS.pin), 'Directions'));
  }
  if (branch.phone) tools.push(h('a', { class: 'btn', href: `tel:${branch.phone}` }, svg(ICONS.phone), branch.phone_display));
  if (branch.email) tools.push(h('a', { class: 'btn', href: `mailto:${branch.email}` }, svg(ICONS.mail), 'Email'));
  if (shop.website) tools.push(h('a', { class: 'btn', href: shop.website, target: '_blank', rel: 'noopener nofollow' }, svg(ICONS.ext), 'Website'));

  const head = h('div', { class: 'shop-head' },
    h('div',
      h('h1', shop.name, shop.verified ? h('span', { class: 'badge ok', style: { marginLeft: '10px', verticalAlign: 'middle' }, title: 'Checked by the EverydayWash team' }, svg(ICONS.check), 'Verified') : null),
      branch.name !== shop.name ? h('div', { style: { fontWeight: 600, marginTop: '2px' } }, branch.name) : null,
      h('div', { class: 'where' }, branch.address, branch.country ? ` · ${countryName(branch.country)}` : ''),
      h('div', { style: { marginTop: '6px' } }, h('i', { class: `open-dot ${ol.cls}` }), h('b', ol.text),
        d.reviews?.reviews ? h('span', { style: { marginLeft: '12px' } }, stars(d.reviews.rating), h('span', { class: 'muted small' }, ` ${f.num(d.reviews.rating, 1)} · ${d.reviews.reviews} reviews`)) : null)),
    h('div', { class: 'tools' }, tools));

  const services = d.services.length ? h('div', d.services.map((g) => h('div', { class: 'price-group' },
    h('h3', g.name),
    g.services.map((s) => h('div', { class: 'price-row' },
      h('div', { class: 'what' }, s.name, s.description ? h('small', s.description) : null,
        s.min_qty ? h('small', `Minimum ${f.num(s.min_qty)} ${s.unit}`) : null),
      s.price != null ? h('div', { class: 'amt' }, f.money(s.price), h('span', { class: 'muted small' }, ` ${per(s.unit)}`)) : null)))),
    shop.show_prices && shop.tax_rate ? h('p', { class: 'muted small' }, shop.prices_include_tax
      ? `Prices include ${shop.tax_name} (${f.num(shop.tax_rate)}%).` : `${shop.tax_name} (${f.num(shop.tax_rate)}%) is added at the counter.`) : null,
    !shop.show_prices ? h('p', { class: 'muted small' }, 'Ask the shop for prices.') : null)
    : h('p', { class: 'muted' }, 'This laundromat hasn’t listed its services yet.');

  const turnaround = d.turnaround.length ? card('How fast', h('div', { class: 'feature-list' }, d.turnaround.map((t) => h('div',
    svg(ICONS.clock), h('span', h('b', t.name), ` · ready in ${t.hours < 48 ? `${t.hours} hours` : `${Math.round(t.hours / 24)} days`}`,
      Number(t.surcharge_percent) ? ` · +${f.num(t.surcharge_percent)}%` : '', Number(t.surcharge_flat) ? ` · +${f.money(t.surcharge_flat)}` : ''))))) : null;

  const features = h('div', { class: 'feature-list' },
    branch.drop_off ? h('div', svg(ICONS.bag), 'Drop-off service: wash, dry and fold for you') : null,
    branch.self_service ? h('div', svg(ICONS.coin), 'Self-service washers and dryers') : null,
    branch.pickup_delivery ? h('div', svg(ICONS.truck), h('span', 'Pickup and delivery', branch.delivery_note ? h('span', { class: 'muted' }, ` · ${branch.delivery_note}`) : null)) : null);

  const mini = h('div', { class: 'mini-map' });
  const trackBox = trackForm(shop.slug);

  layout(token, 'map', h('div', { class: 'page' },
    h('div', { class: 'crumbs' }, h('a', { href: '/' }, '← All laundromats')),
    gallery, head,
    branch.description ? h('p', { style: { fontSize: '15px', maxWidth: '760px' } }, branch.description) : null,
    h('div', { class: 'grid split' },
      h('div', { class: 'stack' }, card('Services and prices', services), turnaround, reviewsCard(d.reviews, f)),
      h('div', { class: 'stack' },
        card('Opening hours', hoursTable(branch.hours, f, todayKey(branch.timezone)),
          h('span', { class: 'muted small' }, `Times in ${branch.timezone.replace(/_/g, ' ')}`)),
        card('What they offer', features),
        card('Where', h('div', { class: 'stack' }, mini, h('div', { class: 'muted small' }, branch.address))),
        branch.pickup_delivery ? bookCard(shop, branch) : null,
        card('Track your order', trackBox),
        d.other_branches.length ? card(`More ${shop.name} branches`, h('div', { class: 'feature-list' },
          d.other_branches.map((b) => h('div', svg(ICONS.store), h('a', { href: `/l/${shop.slug}/${b.slug}` }, b.name, b.city ? ` · ${b.city}` : '')))) ) : null))));

  if (branch.lat != null) {
    requestAnimationFrame(() => {
      const m = baseMap(mini, site.config, { center: [branch.lat, branch.lng], zoom: 15, scrollWheelZoom: false });
      L.marker([branch.lat, branch.lng], { icon: pinIcon(shop.color) }).addTo(m);
    });
  }
}

export function trackForm(shopSlug) {
  const ticket = h('input', { required: true, placeholder: 'e.g. BL-1042', autocomplete: 'off' });
  const last4 = h('input', { required: true, inputmode: 'numeric', maxlength: 4, pattern: '[0-9]{4}', placeholder: '1234', autocomplete: 'off' });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit' }, 'Track order');
  const form = h('form', { class: 'stack' },
    h('p', { class: 'muted small', style: { margin: 0 } }, 'Scan the QR code on your ticket, or enter the ticket number and the last 4 digits of your phone number.'),
    err, h('div', { class: 'grid k2' }, field('Ticket number', ticket), field('Phone, last 4 digits', last4)), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => {
      const r = await api.post('/track', { shop: typeof shopSlug === 'function' ? shopSlug() : shopSlug, ticket: ticket.value, phone_last4: last4.value });
      go(`/t/${r.token}`);
    }, err);
  });
  return form;
}
