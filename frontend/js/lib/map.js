// Leaflet maps (loaded as the global L from /static/vendor/leaflet). Tiles and place search are settings.
import { h, svg, ICONS, toast } from './dom.js';

export function baseMap(el, config, { center = [20, 10], zoom = 2, scrollWheelZoom = true } = {}) {
  const map = L.map(el, { center, zoom, scrollWheelZoom, worldCopyJump: true, zoomControl: true });
  L.tileLayer(config.tile_url, { maxZoom: config.tile_max_zoom || 19, attribution: config.tile_attribution }).addTo(map);
  return map;
}

export function pinIcon(color = '#7d2450', { active = false, label = '' } = {}) {
  const size = active ? 42 : 34;
  const html = `<svg width="${size}" height="${size}" viewBox="0 0 32 32" aria-hidden="true"><path d="M16 31s11-9.6 11-18A11 11 0 0 0 5 13c0 8.4 11 18 11 18z" fill="${color}" stroke="#fff" stroke-width="2"/><circle cx="16" cy="13" r="${label ? 7.5 : 5}" fill="#fff"/></svg>${label ? `<span class="pin-label">${label}</span>` : ''}`;
  return L.divIcon({ html, className: 'ew-pin' + (active ? ' active' : ''), iconSize: [size, size], iconAnchor: [size / 2, size - 1], popupAnchor: [0, -size + 6] });
}

export function meIcon() {
  return L.divIcon({ html: '<span class="me-dot"></span>', className: 'ew-me', iconSize: [18, 18], iconAnchor: [9, 9] });
}

export async function geocode(config, q, { limit = 5, countrycodes } = {}) {
  if (!config.geocoder_url || !q.trim()) return [];
  const u = new URL(config.geocoder_url);
  u.searchParams.set('q', q.trim());
  u.searchParams.set('format', 'jsonv2');
  u.searchParams.set('limit', String(limit));
  u.searchParams.set('addressdetails', '1');
  if (countrycodes) u.searchParams.set('countrycodes', countrycodes.toLowerCase());
  const res = await fetch(u, { headers: { Accept: 'application/json' } });
  if (!res.ok) throw new Error('Place search is busy right now. Try again in a moment.');
  return (await res.json()).map((r) => ({
    label: r.display_name, lat: Number(r.lat), lng: Number(r.lon), bbox: r.boundingbox?.map(Number),
    address: r.address || {},
  }));
}

export function locate() {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) { reject(new Error("This browser can't share your location.")); return; }
    navigator.geolocation.getCurrentPosition((p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude }),
      () => reject(new Error("We couldn't get your location. Allow location access, or search for a place.")),
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 });
  });
}

// A map where you search for an address or click / drag to set a pin.
// onPlace(address) is called with geocoder address parts when a search result is chosen.
export function pinPicker(config, { lat, lng, color, countrycodes, onPlace } = {}) {
  const mapEl = h('div', { class: 'picker-map' });
  const q = h('input', { type: 'search', placeholder: 'Search for your address or area…', 'aria-label': 'Search for an address' });
  const results = h('div', { class: 'geo-results', hidden: true });
  const status = h('div', { class: 'muted small' });
  let marker = null;
  let map = null;
  const setStatus = () => { status.textContent = marker ? `Pin at ${marker.getLatLng().lat.toFixed(5)}, ${marker.getLatLng().lng.toFixed(5)} · drag it to the exact door` : 'Click the map to drop your pin.'; };
  const place = (ll, zoom) => {
    if (!marker) {
      marker = L.marker(ll, { draggable: true, icon: pinIcon(color) }).addTo(map);
      marker.on('dragend', setStatus);
    } else marker.setLatLng(ll);
    if (zoom) map.setView(ll, zoom);
    setStatus();
  };
  const search = async () => {
    results.hidden = true;
    if (!q.value.trim()) return;
    try {
      const found = await geocode(config, q.value, { countrycodes });
      results.replaceChildren(...(found.length ? found.map((r) => h('button', { type: 'button', onclick: () => {
        results.hidden = true; place([r.lat, r.lng], 17); onPlace?.(r.address, r);
      } }, r.label)) : [h('div', { class: 'muted' }, 'No places found. Try a street and city, or drop the pin by hand.')]));
      results.hidden = false;
    } catch (e) { toast(e.message, true); }
  };
  q.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); search(); } });
  const me = h('button', { type: 'button', class: 'small', onclick: async () => {
    try { const p = await locate(); place([p.lat, p.lng], 17); } catch (e) { toast(e.message, true); }
  } }, svg(ICONS.locate), 'Use my location');
  const el = h('div', { class: 'pin-picker' },
    config.geocoder_url ? h('div', { class: 'row' }, h('div', { class: 'grow' }, q), h('button', { type: 'button', class: 'small', onclick: search }, 'Search'), me) : h('div', { class: 'row' }, me),
    results, mapEl, status);
  // Leaflet needs the element in the page with a size; start it on the next frame.
  requestAnimationFrame(() => {
    map = baseMap(mapEl, config, lat != null ? { center: [lat, lng], zoom: 16 } : {});
    map.on('click', (e) => place(e.latlng));
    if (lat != null) place([lat, lng]);
    else setStatus();
    setTimeout(() => map.invalidateSize(), 200);
  });
  return {
    el,
    value: () => (marker ? { lat: +marker.getLatLng().lat.toFixed(6), lng: +marker.getLatLng().lng.toFixed(6) } : { lat: null, lng: null }),
    refresh: () => map?.invalidateSize(),
  };
}
