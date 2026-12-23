// The home page: a map of approved laundromats with search, "near me" and filters.
import { ICONS, chips, debounce, h, svg, toast } from '../lib/dom.js';
import { formatter, per, KIND_LABEL } from '../lib/fmt.js';
import { openLabel } from '../lib/hours.js';
import { baseMap, geocode, locate, meIcon, pinIcon } from '../lib/map.js';
import { api, layout, site } from './main.js';

const KINDS = ['wash_fold', 'dry_clean', 'ironing', 'self_service', 'bedding'];
const state = { q: '', kinds: new Set(), open_now: false, delivery: false, drop_off: false, me: null, view: null };

function fmtFor(s) {
  return formatter({ locale: s.locale, currency: s.currency, timezone: s.timezone });
}

function shopUrl(s) { return `/l/${s.shop}/${s.branch}`; }

export async function show() {
  const token = site.token;
  const results = h('div', { class: 'results', role: 'list' });
  const count = h('div', { class: 'count' });
  const mapEl = h('div', { id: 'map' });
  const q = h('input', { type: 'search', value: state.q, placeholder: 'Shop name, city or area', 'aria-label': 'Search laundromats' });
  const toggle = (key, label) => {
    const cb = h('input', { type: 'checkbox', checked: state[key] });
    cb.addEventListener('change', () => { state[key] = cb.checked; load(); });
    return h('label', { class: 'check' }, cb, label);
  };
  const nearBtn = h('button', { type: 'button', class: 'small', title: 'Show laundromats near me' }, svg(ICONS.locate), 'Near me');
  layout(token, 'map', h('div', { class: 'explore' },
    h('aside', { class: 'side' },
      h('div', { class: 'finder' },
        h('h1', 'Find a laundromat'),
        h('form', { class: 'searchrow', onsubmit: (e) => { e.preventDefault(); search(); } },
          h('div', { class: 'grow' }, svg(ICONS.search), q), h('button', { class: 'primary small', type: 'submit' }, 'Search'), nearBtn),
        chips(KINDS.map((k) => [k, KIND_LABEL[k]]), state.kinds, () => load()),
        h('div', { class: 'toggles' }, toggle('open_now', 'Open now'), toggle('delivery', 'Pickup & delivery'), toggle('drop_off', 'Drop-off service'))),
      count, results),
    h('div', { class: 'mapwrap' }, mapEl)));
  if (token !== site.token) return;

  const map = baseMap(mapEl, site.config, state.view || {});
  const layer = L.layerGroup().addTo(map);
  let meMarker = null;
  let shops = [];
  const markers = new Map();
  let selected = null;

  function renderList() {
    const b = map.getBounds();
    const c = map.getCenter();
    const inView = shops.filter((s) => b.contains([s.lat, s.lng]));
    const dist = (s) => map.distance(c, [s.lat, s.lng]);
    inView.sort((a, z) => (state.me ? a.distance_km - z.distance_km : dist(a) - dist(z)));
    count.replaceChildren(shops.length
      ? `${inView.length} of ${shops.length} laundromat${shops.length === 1 ? '' : 's'} in this area of the map`
      : 'No laundromats match. Try fewer filters or another place.');
    results.replaceChildren(...inView.slice(0, 150).map(card));
    if (!inView.length && shops.length) {
      results.append(h('div', { class: 'empty' }, 'None in this part of the map. ',
        h('button', { class: 'small', onclick: fitAll }, 'Show all results')));
    }
  }

  function card(s) {
    const f = fmtFor(s);
    const ol = openLabel(s.open, f);
    const a = h('a', { href: shopUrl(s), class: 'shop-card' + (selected === s.id ? ' on' : ''), role: 'listitem', 'data-id': s.id },
      s.photo_id ? h('img', { src: `/api/public/photos/${s.photo_id}`, alt: '', loading: 'lazy' }) : h('div', { class: 'noimg' }, svg(ICONS.store)),
      h('div', { class: 'info' },
        h('span', { class: 'name' }, s.name),
        h('span', { class: 'sub' }, [s.branch_name, s.address].filter(Boolean).join(' · ')),
        h('span', { class: 'meta' }, h('span', h('i', { class: `open-dot ${ol.cls}` }), ol.text),
          s.distance_km != null ? h('span', { class: 'muted' }, `· ${f.num(s.distance_km, 1)} km`) : null),
        h('span', { class: 'meta' },
          s.rating ? h('span', { class: 'badge', title: `${s.reviews} reviews` }, `★ ${f.num(s.rating, 1)} (${s.reviews})`) : null,
          s.from_price ? h('span', { class: 'badge info' }, `From ${f.money(s.from_price.amount)} ${per(s.from_price.unit)}`) : null,
          s.pickup_delivery ? h('span', { class: 'badge' }, 'Pickup & delivery') : null,
          s.self_service ? h('span', { class: 'badge' }, 'Self-service') : null)));
    a.addEventListener('mouseenter', () => highlight(s.id, false));
    return a;
  }

  function highlight(id, scroll) {
    if (selected === id) return;
    const prev = shops.find((x) => x.id === selected);
    if (prev && markers.get(prev.id)) markers.get(prev.id).setIcon(pinIcon(prev.color));
    selected = id;
    const s = shops.find((x) => x.id === id);
    if (s && markers.get(id)) markers.get(id).setIcon(pinIcon(s.color, { active: true }));
    for (const el of results.querySelectorAll('.shop-card')) el.classList.toggle('on', Number(el.dataset.id) === id);
    if (scroll) results.querySelector(`[data-id="${id}"]`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  function drawMarkers() {
    layer.clearLayers();
    markers.clear();
    for (const s of shops) {
      const m = L.marker([s.lat, s.lng], { icon: pinIcon(s.color), title: s.name, riseOnHover: true });
      const f = fmtFor(s);
      const ol = openLabel(s.open, f);
      m.bindPopup(() => h('div',
        h('b', s.name), s.branch_name ? h('div', s.branch_name) : null, h('div', { class: 'muted' }, s.address),
        h('div', h('i', { class: `open-dot ${ol.cls}` }), ol.text),
        h('div', { style: { marginTop: '6px' } }, h('a', { href: shopUrl(s) }, 'View laundromat →'))));
      m.on('click', () => highlight(s.id, true));
      m.addTo(layer);
      markers.set(s.id, m);
    }
  }

  function fitAll() {
    if (!shops.length) return;
    const pts = shops.map((s) => [s.lat, s.lng]);
    if (state.me) pts.push([state.me.lat, state.me.lng]);
    map.fitBounds(L.latLngBounds(pts).pad(0.15), { maxZoom: 15 });
  }

  async function load(fit = false) {
    try {
      const r = await api.get('/shops', {
        q: state.q, services: [...state.kinds].join(','), open_now: state.open_now, delivery: state.delivery,
        drop_off: state.drop_off, lat: state.me?.lat, lng: state.me?.lng,
      });
      shops = r.shops;
      drawMarkers();
      if (fit) fitAll();
      renderList();
    } catch (e) { toast(e.message, true); }
  }

  async function search() {
    state.q = q.value.trim();
    if (!state.q) { await load(true); return; }
    const r = await api.get('/shops', { q: state.q, services: [...state.kinds].join(','), open_now: state.open_now,
      delivery: state.delivery, drop_off: state.drop_off });
    if (r.shops.length) { await load(true); return; }
    // Not a shop name or city we know: look the place up and show what's around it.
    state.q = '';
    try {
      const places = await geocode(site.config, q.value, { limit: 1 });
      if (!places.length) { toast(`We couldn't find “${q.value}”. Try a city or area name.`, true); await load(); return; }
      const p = places[0];
      if (p.bbox) map.fitBounds([[p.bbox[0], p.bbox[2]], [p.bbox[1], p.bbox[3]]], { maxZoom: 14 });
      else map.setView([p.lat, p.lng], 13);
      await load();
    } catch (e) { toast(e.message, true); }
  }

  nearBtn.addEventListener('click', async () => {
    try {
      state.me = await locate();
      if (meMarker) meMarker.remove();
      meMarker = L.marker([state.me.lat, state.me.lng], { icon: meIcon(), title: 'You are here', zIndexOffset: 2000 }).addTo(map);
      map.setView([state.me.lat, state.me.lng], 13);
      await load();
    } catch (e) { toast(e.message, true); }
  });
  q.addEventListener('input', debounce(() => { if (!q.value.trim() && state.q) { state.q = ''; load(); } }, 400));
  map.on('moveend', () => { state.view = { center: map.getCenter(), zoom: map.getZoom() }; renderList(); });
  await load(!state.view);
  setTimeout(() => map.invalidateSize(), 100);
}

