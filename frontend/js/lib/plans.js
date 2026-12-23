// Plan cards, shared by the public pricing page and the owner's Billing page.
import { ICONS, badge, h, svg } from './dom.js';

export function planMoney(amount, currency) {
  const whole = Number.isInteger(Number(amount));
  return new Intl.NumberFormat(navigator.language || 'en', { style: 'currency', currency, minimumFractionDigits: whole ? 0 : undefined }).format(amount);
}

export const planPrice = (p) => (p.price ? `${planMoney(p.price, p.currency)} a ${p.interval}` : 'Free');

const upTo = (n, one, many) => (n == null ? `Any number of ${many}` : `${n === 1 ? 'One' : `Up to ${n}`} ${n === 1 ? one : many}`);

export function planCard(p, { action, tag, pick = false } = {}) {
  return h('section', { class: 'plan-card' + (pick ? ' pick' : ''), 'data-plan': p.name },
    h('h3', p.name, tag ? badge(tag, 'info') : null),
    h('div', { class: 'price' }, planMoney(p.price, p.currency), p.price ? h('small', ` a ${p.interval}`) : null),
    h('ul', [upTo(p.max_branches, 'branch', 'branches'), upTo(p.max_staff, 'staff account', 'staff accounts'),
      'Every feature included', 'Your place on the customer map'].map((t) => h('li', svg(ICONS.check), t))),
    action || null);
}
