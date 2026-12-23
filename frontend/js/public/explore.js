// The home page: a map of approved laundromats with search, "near me" and filters.
import { ICONS, chips, debounce, h, svg, toast } from '../lib/dom.js';
import { formatter, per, KIND_LABEL } from '../lib/fmt.js';
import { openLabel } from '../lib/hours.js';
import { baseMap, geocode, locate, meIcon, pinIcon } from '../lib/map.js';
import { api, layout, site } from './main.js';

const KINDS = ['wash_fold', 'dry_clean', 'ironing', 'self_service', 'bedding'];
const NEARBY_KM = 40;
const MILES = /^en-(US|GB)$/i.test(navigator.language || '');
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
  const q = h('input', { type: 'search', value: state.q, placeholder: 'Or type a city or shop name', 'aria-label': 'Search laundromats' });
  const toggle = (key, label) => {
    const cb = h('input', { type: 'checkbox', checked: state[key] });
    cb.addEventListener('change', () => { state[key] = cb.checked; load(); });
    return h('label', { class: 'check' }, cb, label);
  };
  const nearBtn = h('button', { type: 'button', class: 'near' }, svg(ICONS.locate), 'Laundromats near me');
  layout(token, 'map', h('div', { class: 'explore' },
    h('aside', { class: 'side' },
      h('div', { class: 'finder' },
        h('h1', 'Find a laundromat'),
        h('form', { class: 'searchrow', onsubmit: (e) => { e.preventDefault(); search(); } },
          h('div', { class: 'grow' }, svg(ICONS.search), q), h('button', { class: 'small', type: 'submit' }, 'Search')),
        nearBtn,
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
    // Near someone: every shop, closest first. Otherwise: what's in this part of the map.
    const inView = state.me ? [...shops] : shops.filter((s) => b.contains([s.lat, s.lng]));
    const dist = (s) => map.distance(c, [s.lat, s.lng]);
    inView.sort((a, z) => (state.me ? a.distance_km - z.distance_km : dist(a) - dist(z)));
    count.replaceChildren(state.me && shops.length ? nearText() : shops.length
      ? `${inView.length} of ${shops.length} laundromat${shops.length === 1 ? '' : 's'} in this area of the map`
      : 'No laundromats match. Try fewer filters or another place.');
    results.replaceChildren(...inView.slice(0, 150).map(card));
    if (!inView.length && shops.length) {
      results.append(h('div', { class: 'empty' }, 'None in this part of the map. ',
        h('button', { class: 'small', onclick: fitAll }, 'Show all results')));
    }
  }

  // Distances are worked out here in the browser, so the visitor's position is never sent to the server.
  const setDistances = () => { for (const s of shops) s.distance_km = state.me ? map.distance([state.me.lat, state.me.lng], [s.lat, s.lng]) / 1000 : null; };
  const nearest = () => [...shops].sort((a, z) => a.distance_km - z.distance_km);
  const far = (s) => { const n = MILES ? s.distance_km / 1.609344 : s.distance_km; return `${n.toLocaleString(undefined, { maximumFractionDigits: n < 10 ? 1 : 0 })} ${MILES ? 'mi' : 'km'}`; };

  function nearText() {
    const close = nearest().filter((s) => s.distance_km <= NEARBY_KM);
    if (close.length) return `${close.length} laundromat${close.length === 1 ? '' : 's'} near you, closest first`;
    const [s] = nearest();
    return `No laundromat listed near you yet. The closest is ${s.name}${s.city ? ` in ${s.city}` : ''}, ${far(s)} away.`;
  }

  // Show the visitor together with the closest few shops, or on their own when nothing is around.
  function fitNear() {
    const close = nearest().filter((s) => s.distance_km <= NEARBY_KM).slice(0, 5);
    const me = [state.me.lat, state.me.lng];
    if (close.length) map.fitBounds(L.latLngBounds([me, ...close.map((s) => [s.lat, s.lng])]).pad(0.2), { maxZoom: 15 });
    else if (shops.length) map.fitBounds(L.latLngBounds([me, [nearest()[0].lat, nearest()[0].lng]]).pad(0.2), { maxZoom: 13 });
    else map.setView(me, 13);
  }

  function markMe() {
    if (meMarker) meMarker.remove();
    meMarker = state.me ? L.marker([state.me.lat, state.me.lng], { icon: meIcon(), title: 'You are here', zIndexOffset: 2000 }).addTo(map) : null;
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
          s.distance_km != null ? h('span', { class: 'muted' }, `· ${far(s)} away`) : null),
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
        drop_off: state.drop_off,
      });
      shops = r.shops;
      setDistances();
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

  async function near() {
    nearBtn.disabled = true;
    nearBtn.lastChild.textContent = 'Finding you…';
    try {
      state.me = await locate();
      state.q = q.value = '';
      await load();
      markMe();
      fitNear();
      renderList();
      results.scrollTop = 0;
      if (innerWidth <= 860) count.scrollIntoView?.({ block: 'center' }); // on a phone the list is below the map
    } catch (e) { toast(e.message, true); }
    nearBtn.disabled = false;
    nearBtn.lastChild.textContent = 'Laundromats near me';
  }
  nearBtn.addEventListener('click', near);
  q.addEventListener('input', debounce(() => { if (!q.value.trim() && state.q) { state.q = ''; load(); } }, 400));
  map.on('moveend', () => { state.view = { center: map.getCenter(), zoom: map.getZoom() }; renderList(); });
  const first = !state.view;
  if (state.me) markMe();
  await load(first);
  // Someone who already allowed their location goes straight to their own area; nobody is asked out of the blue.
  if (first) navigator.permissions?.query({ name: 'geolocation' }).then((p) => { if (p.state === 'granted' && token === site.token) near(); }).catch(() => {});
  setTimeout(() => map.invalidateSize(), 100);
}

