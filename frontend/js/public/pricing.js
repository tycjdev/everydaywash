// For laundry owners: what EverydayWash does for a shop, the plans, and the questions people ask before paying.
import { ICONS, h, svg } from '../lib/dom.js';
import { planCard } from '../lib/plans.js';
import { api, layout, site } from './main.js';

export async function show() {
  const token = site.token;
  document.title = 'For laundries · EverydayWash';
  const { plans, grace_days: grace } = await api.get('/plans');
  const open = site.config.signups_open;
  const main = plans.find((p) => p.is_default) || plans[0];
  const start = (p, label, primary) => (open ? h('a', { class: `btn ${primary ? 'primary' : ''}`, href: p ? `/signup?plan=${p.id}` : '/signup' }, label) : null);
  const trialText = (p) => (p.price && p.trial_days ? `Try it free for ${p.trial_days} days` : p.price ? 'Choose this plan' : 'Start free');
  const li = (t) => h('li', svg(ICONS.check), h('span', t));
  const does = (icon, title, text) => h('div', h('h3', svg(ICONS[icon]), title), h('p', text));
  const ask = (q, a) => h('details', h('summary', q), h('p', a));

  layout(token, 'signup', h('div', { class: 'page biz' },
    h('div', { class: 'biz-hero' },
      h('div', h('h1', 'Run your laundry shop, and let nearby customers find it'),
        h('p', 'Orders, tickets, machines, deliveries, staff and money in one place, plus your own page on the EverydayWash map.'),
        main ? start(main, trialText(main), true) : start(null, 'List your laundromat', true),
        main?.price ? h('div', { class: 'small muted', style: { marginTop: '10px' } }, 'No card needed to start.') : null),
      h('ul', li('Set up in about five minutes'), li('Works on a phone, tablet or computer'), li('Any country, currency and tax'), h('li', svg(ICONS.check), h('span', h('a', { href: '/s/tycjdev/' }, 'Try the sample shop'), ' first, no sign-up')))),

    h('h2', { class: 'sec' }, 'What your shop gets'),
    h('div', { class: 'grid does' },
      does('scan', 'Fast counter', 'Weigh, price and print a ticket with a tag for every bag. Scan a tag to open its order.'),
      does('board', 'Know where every load is', 'Move orders from received to ready on one board. Late ones turn red.'),
      does('truck', 'Pickups and deliveries', 'Take requests online, plan the driver’s route, and collect payment at the door.'),
      does('till', 'Money that adds up', 'Deposits, balances, invoices for hotels and gyms, and a cash count at closing.'),
      does('mail', 'Customers kept posted', 'Texts and emails when laundry is ready, and a page to track each order.'),
      does('pin', 'Found on the map', 'People nearby see your hours, prices and reviews, and can book a pickup.')),

    plans.length ? [h('h2', { class: 'sec', id: 'plans' }, 'Plans'),
      h('div', { class: 'muted' }, 'Pay for the size of your shop. Every plan has every feature.'),
      h('div', { class: 'plans' }, plans.map((p) => planCard(p, { pick: p === main && plans.length > 1, tag: p === main && plans.length > 1 ? 'A good place to start' : null,
        action: start(p, trialText(p), p === main) })))] : null,

    h('h2', { class: 'sec' }, 'Questions'),
    ask('Do I need a card to start?', 'No. The free trial starts when you sign up, and nothing is charged unless you choose to subscribe.'),
    ask('What happens when the trial ends?', `We remind you first. You can subscribe or move to a free plan if your shop fits it. If you do neither, new orders pause after ${grace} days. Your orders, customers and records stay as they are.`),
    ask('Can I change plan or cancel?', 'Yes, any time, under Billing in your shop. If you cancel, you keep the plan until the end of what you’ve paid for.'),
    ask('Who can see my shop’s data?', 'Only the people you add. Each shop’s data is kept apart from every other shop’s, and customers only see what you put on your public page.'),
    ask('When does my shop appear on the map?', 'You can use your account straight away. Your shop joins the map after a quick check by our team.')));
}
