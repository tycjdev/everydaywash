// The shop app's shared state: which shop, who is signed in, formatting, the chosen branch, caches.
import { makeApi } from '../lib/api.js';
import { formatter } from '../lib/fmt.js';

export const SLUG = document.querySelector('meta[name=ew-shop]')?.content || location.pathname.split('/')[2];
export const app = { shop: null, user: null, branches: [], f: formatter(), branchId: null, onSignedOut: () => {} };
export const api = makeApi(`/api/s/${SLUG}`, { onSignedOut: () => app.onSignedOut() });

export function setSession(s) {
  app.shop = s.shop;
  app.user = s.user;
  app.branches = s.branches || [];
  api.setCsrf(s.csrf);
  if (s.shop?.currency) {
    app.f = formatter({ locale: s.shop.locale, currency: s.shop.currency, timezone: s.shop.timezone, decimals: s.shop.currency_decimals });
  }
  if (s.shop?.brand_color) document.documentElement.style.setProperty('--accent', s.shop.brand_color);
  const mine = myBranches();
  const saved = Number(localStorage.getItem(`ew:${SLUG}:branch`));
  app.branchId = mine.some((b) => b.id === saved) ? saved : (mine.length === 1 ? mine[0].id : null);
  cache.clear();
}

export function can(perm) { return !!app.user?.permissions?.includes(perm); }

export function myBranches() {
  const limit = app.user?.branch_ids || [];
  return app.branches.filter((b) => b.is_active && (!limit.length || limit.includes(b.id)));
}

export function chooseBranch(id) {
  app.branchId = id || null;
  localStorage.setItem(`ew:${SLUG}:branch`, id || '');
}

export function branchName(id) { return app.branches.find((b) => b.id === id)?.name || ''; }

export function go(path) { location.hash = '#/' + String(path).replace(/^\/+/, ''); }

const cache = new Map();
function cached(key, loader) {
  if (!cache.has(key)) cache.set(key, loader().catch((e) => { cache.delete(key); throw e; }));
  return cache.get(key);
}
export function forget(...keys) { for (const k of keys) cache.delete(k); if (!keys.length) cache.clear(); }
export const catalog = () => cached('catalog', () => api.get('/catalog'));

export const STATUS = {
  received: 'Received', washing: 'Washing', drying: 'Drying', folding: 'Folding', ready: 'Ready',
  out_for_delivery: 'Out for delivery', completed: 'Completed', cancelled: 'Cancelled',
};
export const FLOW = ['received', 'washing', 'drying', 'folding', 'ready', 'out_for_delivery', 'completed'];
export const ROLE_LABEL = { owner: 'Owner', manager: 'Manager', staff: 'Counter staff', driver: 'Driver' };
export const METHOD_LABEL = { cash: 'Cash', card: 'Card', ewallet: 'E-wallet', bank: 'Bank transfer', credit: 'Store credit', package: 'Package', online: 'Paid online', other: 'Other' };
// what staff can pick at the counter
export const COUNTER_METHODS = ['cash', 'card', 'ewallet', 'bank', 'other'];

export function nextStatus(o) {
  const i = FLOW.indexOf(o.status);
  if (i < 0 || o.status === 'completed') return null;
  let n = FLOW[i + 1];
  if (n === 'out_for_delivery' && o.fulfilment !== 'delivery') n = 'completed';
  return n;
}
