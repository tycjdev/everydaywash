// Walk-through of the second wave: promo codes, order photos and split, partners, packages and the wallet,
// machines, supplies, pickups and routes, the driver's day, cash-up, invoices, reports, messages, campaigns,
// reviews, PIN switching, the time clock, plans, password reset, and the public booking, review and
// unsubscribe pages. Runs against a server with the demo data loaded.
import { $, $$, browser, byText, click, ctx, field, ok, problems, setVal, sleep, submit, text, waitFor, waitText } from './harness.mjs';

const SHOP = '/s/tycjdev/';
const go = async (w, path, wait) => {
  w.location.hash = '#/' + path;
  w.dispatchEvent(new w.HashChangeEvent('hashchange'));
  if (wait) await waitFor(w, () => $(w, '#content') && !$(w, '#content .loading') && $(w, '#content').textContent.includes(wait), `page text "${wait}"`);
};
const modalEl = (w) => $(w, '.modal-back .modal');
const inModal = (w, label) => field(w, label, modalEl(w));
const modalBtn = (w, label) => { const b = [...modalEl(w).querySelectorAll('button')].find((x) => x.textContent.trim().startsWith(label)); if (!b) throw new Error(`[${ctx.step}] no modal button ${label}`); b.click(); };
const content = (w) => $(w, '#content').textContent;
const noModal = (w) => waitFor(w, () => !modalEl(w), 'the dialog to close');

async function signIn(w, who) {
  await waitFor(w, () => $(w, '.demo button'), 'sign-in form');
  click(w, '.demo button', who);
  await waitText(w, 'Sign out');
}

try {
  ctx.step = 'sign-in';
  let w = await browser(SHOP, './app.bundle.js');
  await signIn(w, 'Owner');
  ok(!!byText(w, '.nav a', 'Pickups & deliveries') && !!byText(w, '.nav a', 'Machines') && !!byText(w, '.nav a', 'Reports'), 'new pages are in the menu');

  ctx.step = 'promo code';
  await go(w, 'orders/new', 'Pick a customer');
  const run = Date.now() % 100000;
  click(w, 'button', 'New customer');
  await waitFor(w, () => modalEl(w), 'customer dialog');
  setVal(w, inModal(w, 'Name'), `Promo Tester ${run}`);
  setVal(w, inModal(w, 'Phone'), `206 3${String(run).padStart(5, '0')}9`);
  modalBtn(w, 'Add customer');
  await waitFor(w, () => !modalEl(w) && text(w).includes(`Promo Tester ${run}`), 'new customer picked');
  click(w, '.tile', 'Wash & fold');
  setVal(w, await waitFor(w, () => $(w, 'table.lines input.qty'), 'line'), '12');
  await waitText(w, '$24.00');
  setVal(w, field(w, 'Promo code'), 'welcome10');
  await waitText(w, 'Promo WELCOME10');
  ok(text(w).includes('− $2.40') && text(w).includes('$23.84'), 'WELCOME10 takes 10% off: $23.84 with tax');
  click(w, 'button', 'Create order');
  await waitFor(w, () => /#\/orders\/\d+$/.test(w.location.hash) && text(w).includes('Bags and tags'), 'order page');
  const orderId = Number(w.location.hash.split('/').pop());
  ok(content(w).includes('Promo WELCOME10'), 'the promo is on the order');

  ctx.step = 'photos, partner, split';
  ok(content(w).includes('Photograph stains or damage'), 'order page has a photos card');
  // add a shirt so the order can be split
  await go(w, `orders/${orderId}/edit`, 'Save changes');
  click(w, '.tile', 'Shirt');
  await waitFor(w, () => $$(w, 'table.lines tbody tr').length === 2, 'second line');
  await sleep(400);
  click(w, 'button', 'Save changes');
  await waitFor(w, () => /#\/orders\/\d+$/.test(w.location.hash) && text(w).includes('Split this order'), 'order page with split');
  click(w, 'button', 'Split this order');
  await waitFor(w, () => modalEl(w), 'split dialog');
  const boxes = [...modalEl(w).querySelectorAll('input[type=checkbox]')];
  boxes[1].checked = true; boxes[1].dispatchEvent(new w.Event('change'));
  modalBtn(w, 'Make a new ticket');
  await waitFor(w, () => text(w).includes('Split from'), 'the new ticket');
  ok(true, 'split shirts onto their own ticket');
  click(w, 'button', 'Send to a partner');
  await waitFor(w, () => modalEl(w), 'partner dialog');
  modalBtn(w, 'Send out');
  await waitFor(w, () => text(w).includes('Back from partner'), 'at partner');
  ok(content(w).includes('Capital Cleaners Plant'), 'shirts are at the dry-cleaning plant');
  click(w, 'button', 'Back from partner');
  await waitText(w, 'Send to a partner');
  ok(true, 'and back again');

  ctx.step = 'wallet';
  await go(w, 'customers', 'Customers');
  const q = await waitFor(w, () => $(w, '#content input[type=search]'), 'search');
  setVal(w, q, `Promo Tester ${run}`);
  const row = await waitFor(w, () => $$(w, '#content tr.link').find((r) => r.textContent.includes(`Promo Tester ${run}`)), 'customer row');
  row.click();
  await waitText(w, 'Wallet');
  click(w, 'button', 'Sell package');
  await waitFor(w, () => modalEl(w), 'sell dialog');
  modalBtn(w, 'Sell');
  await waitFor(w, () => content(w).includes('50 lb wash & fold bundle') && content(w).includes('Left'), 'package on the wallet');
  ok(content(w).includes(`Promo Tester ${run}`), 'sold a 50 lb bundle to the customer; it shows on their wallet');
  ok(content(w).includes('Loyalty points'), 'loyalty points shown');

  ctx.step = 'machines';
  await go(w, 'machines', 'free');
  ok(content(w).includes('Out of order') && content(w).includes('Door seal'), 'a broken washer shows why');
  const startBtn = $$(w, '.machine').find((m) => m.textContent.includes('Washer W1')).querySelector('button.primary');
  startBtn.click();
  await waitFor(w, () => modalEl(w), 'start dialog');
  setVal(w, inModal(w, 'Order'), `TY-${orderId > 0 ? '' : ''}`);
  setVal(w, inModal(w, 'Order'), '');
  setVal(w, inModal(w, 'Cycle'), 'Warm 40');
  modalBtn(w, 'Start');
  await waitFor(w, () => $$(w, '.machine.in_use').length, 'running machine');
  ok(content(w).includes('Warm 40'), 'washer W1 is running');
  $$(w, '.machine.in_use')[0].querySelector('button.primary').click();
  await waitFor(w, () => !$$(w, '.machine.in_use').length, 'finished');
  ok(true, 'and finished');

  ctx.step = 'supplies';
  await go(w, 'supplies', 'Detergent');
  const lowRows = () => $$(w, '#content tbody tr').filter((r) => r.querySelector('.bad-text'));
  const detergent = () => $$(w, '#content tbody tr').find((r) => r.textContent.includes('Detergent') && !r.querySelector('.bad-text'));
  const before0 = lowRows().length;
  byText(w, 'button', 'Count') && [...detergent().querySelectorAll('button')].find((b) => b.textContent === 'Count').click();
  await waitFor(w, () => modalEl(w), 'count dialog');
  setVal(w, inModal(w, 'Counted'), '3');
  [...modalEl(w).querySelectorAll('button')].find((b) => b.classList.contains('primary')).click();
  await waitFor(w, () => !modalEl(w) && lowRows().length === before0 + 1 && content(w).includes('Running low'), 'low after count');
  ok(true, 'a stock count below the reorder level flags the supply as running low');
  const lowCount = lowRows().length;
  lowRows()[0].querySelector('button').click();
  await waitFor(w, () => modalEl(w), 'receive dialog');
  setVal(w, inModal(w, 'Quantity'), '20');
  [...modalEl(w).querySelectorAll('button')].find((b) => b.classList.contains('primary')).click();
  await waitFor(w, () => !modalEl(w) && lowRows().length === lowCount - 1, 'stock up');
  ok(true, 'recording a delivery takes the supply off the low list');

  ctx.step = 'public booking';
  const pb = await browser('/l/tycjdev', './public.bundle.js');
  await waitText(pb, 'Book a pickup');
  ok($$(pb, '.stars').length > 2 && text(pb).includes('reviews'), 'shop page shows the rating and reviews');
  setVal(pb, field(pb, 'Your name'), 'Walk Tester');
  setVal(pb, field(pb, 'Phone'), '206 555 0321');
  setVal(pb, field(pb, 'Pickup address'), '5 Test Street, Seattle');
  setVal(pb, field(pb, 'Notes'), 'Two bags, gate code 1234');
  submit(pb, byText(pb, 'button', 'Ask for a pickup').closest('form'));
  await waitText(pb, 'will confirm your pickup');
  ok(true, 'a customer asked for a pickup from the public page');

  ctx.step = 'pickups';
  await go(w, 'pickups', 'Online requests');
  ok(content(w).includes('Two bags, gate code'), 'the online pickup request is waiting');
  const before = $$(w, '#content button').filter((b) => b.textContent === 'Confirm').length;
  click(w, 'button', 'Confirm');
  await waitFor(w, () => $$(w, '#content button').filter((b) => b.textContent === 'Confirm').length === before - 1, 'request confirmed');
  ok(true, 'request confirmed');
  ok(content(w).includes('Morning run') && $$(w, '.seq').length >= 4, 'today’s route has its stops in order');
  click(w, 'button', 'Best order');
  await waitFor(w, () => $$(w, '.toast').some((t) => t.textContent.includes('Put in order')), 'route optimised');
  ok(true, 'route put in the best order');

  ctx.step = 'cash-up';
  await go(w, 'cash-up', 'Cash taken, less refunds');
  setVal(w, field(w, 'Float at opening'), '1000');
  setVal(w, field(w, 'Cash counted now'), '1000');
  click(w, 'button', content(w).includes('Cashed up by') ? 'Save again' : 'Close the day');
  await waitText(w, 'Cashed up by');
  ok(true, 'the day is cashed up, with the difference worked out');

  ctx.step = 'invoices';
  await go(w, 'invoices', 'Invoices');
  click(w, 'button', 'Create invoices');
  await waitFor(w, () => modalEl(w), 'invoice dialog');
  modalBtn(w, 'Create invoices');
  await noModal(w);
  click(w, '.seg button', 'All');
  await waitFor(w, () => $(w, '#content tr.link'), 'an invoice');
  ok(/INV-\d{4}-\d{5}/.test(content(w)), 'business customers invoiced for orders on account');
  const openRow = $$(w, '#content tr.link').find((r) => r.textContent.includes('Open')) || $(w, '#content tr.link');
  openRow.click();
  await waitText(w, 'Bill to');
  if (byText(w, 'button', 'Record payment')) {
    click(w, 'button', 'Record payment');
    await waitFor(w, () => modalEl(w), 'payment dialog');
    modalBtn(w, 'Save');
    await waitFor(w, () => $(w, '.page-head .badge.ok'), 'paid invoice');
    ok(true, 'invoice paid by bank transfer');
  }
  w.__printed = 0;
  click(w, 'button', 'Print or save as PDF');
  await sleep(100);
  ok(w.__printed === 1, 'invoice prints');

  ctx.step = 'reports';
  await go(w, 'reports', 'Money in');
  ok(/\$[\d,]+\.\d\d/.test(content(w)), 'report figures in dollars');
  setVal(w, field(w, 'Group by'), 'method');
  await waitFor(w, () => content(w).includes('Sales by payment method'), 'sales by method');
  ok(content(w).includes('Cash') && content(w).includes('All orders (CSV)'), 'sales by payment method, with CSV downloads');

  ctx.step = 'messages';
  await go(w, 'messages', 'Customer messages');
  ok(content(w).includes('{first_name}') && content(w).includes('Ready for pickup'), 'message wording with placeholders');
  click(w, 'button', 'Save');
  await waitFor(w, () => $$(w, '.toast').some((t) => t.textContent.includes('saved')), 'saved');
  await go(w, 'campaigns');
  await waitFor(w, () => content(w).includes('New campaign'), 'campaigns page');
  click(w, 'button', 'New campaign');
  await waitFor(w, () => modalEl(w), 'campaign dialog');
  setVal(w, inModal(w, 'Name'), `Walk campaign ${run}`);
  setVal(w, inModal(w, 'Message'), 'Hi {first_name}, 2 for 1 on comforters this week at {shop}.');
  await waitFor(w, () => /\d+ customers will get it/.test(modalEl(w).textContent), 'audience count');
  modalBtn(w, 'Save draft');
  await waitFor(w, () => content(w).includes(`Walk campaign ${run}`), 'draft listed');
  $$(w, '#content tr').find((r) => r.textContent.includes(`Walk campaign ${run}`)).querySelector('button').click();
  await waitFor(w, () => modalEl(w), 'confirm send');
  ok(/Send “.+” to \d+ customers\?/.test(modalEl(w).textContent), 'sending asks first, with the number of customers');
  modalBtn(w, 'Send to');
  await waitFor(w, () => !modalEl(w) && $$(w, '#content tr').find((r) => r.textContent.includes(`Walk campaign ${run}`))?.textContent.includes('Sent'), 'sent');
  await go(w, 'messages/outbox');
  await waitFor(w, () => content(w).includes('The last 50 messages'), 'outbox');
  const unsub = /\/unsubscribe\/([A-Za-z0-9_-]{24})/.exec(content(w));
  ok(!!unsub, 'campaign messages carry an unsubscribe link');

  ctx.step = 'reviews';
  await go(w, 'reviews', 'Reviews');
  ok($$(w, '#content .stars').length >= 5, 'reviews listed with stars');
  click(w, 'button', 'Reply');
  await waitFor(w, () => modalEl(w), 'reply dialog');
  setVal(w, inModal(w, 'Your reply'), 'Thank you, see you soon!');
  modalBtn(w, 'Save');
  await waitText(w, 'Thank you, see you soon!');
  ok(true, 'the shop replied to a review');

  ctx.step = 'settings';
  await go(w, 'settings', 'Your plan');
  ok(content(w).includes('Pro') && content(w).includes('Paid'), 'plan card: Pro, paid');
  ok(content(w).includes('Other tax rates') && content(w).includes('Your own domain'), 'tax rates and custom domain settings');

  ctx.step = 'hand over';
  await go(w, `orders/${orderId}`, 'Bags and tags');
  const trackHref = $(w, '#content a[href*="/t/"]').getAttribute('href');
  byText(w, '.stepper .step', 'Completed').click();
  await waitFor(w, () => modalEl(w), 'payment dialog');
  modalBtn(w, 'Take payment & hand over');
  await waitFor(w, () => !modalEl(w) && $(w, '.page-head .badge.s-completed'), 'completed');
  ok(true, 'promo order paid and handed over');

  ctx.step = 'time clock and PIN';
  const clockBtn = $(w, '.clock-btn');
  clockBtn.click();
  await waitFor(w, () => clockBtn.textContent.includes('On the clock'), 'clocked in');
  ok(true, 'owner clocked in from the top bar');
  click(w, 'button', 'Switch');
  await waitFor(w, () => modalEl(w), 'switch dialog');
  const who = inModal(w, 'Who');
  setVal(w, who, [...who.options].find((o) => o.text.startsWith('Marco')).value);
  setVal(w, inModal(w, 'Their PIN'), '0000');
  modalBtn(w, 'Switch');
  await waitFor(w, () => modalEl(w).textContent.includes("PIN isn't right"), 'wrong PIN');
  ok(true, 'a wrong PIN is refused');
  setVal(w, inModal(w, 'Their PIN'), '1357');
  modalBtn(w, 'Switch');
  await waitFor(w, () => !modalEl(w) && $(w, '.me b')?.textContent === 'Marco Santos', 'switched');
  ok(!byText(w, '.nav a', 'Settings'), 'switched to the manager, who doesn’t see Settings');

  ctx.step = 'driver';
  w = await browser(SHOP, './app.bundle.js');
  await signIn(w, 'Driver');
  await waitText(w, 'My route');
  ok(!byText(w, '.nav a', 'Orders') && !byText(w, '.nav a', 'Customers') && !byText(w, '.nav a', 'Cash-up'), 'a driver starts on their route and has no orders, customers or cash-up pages');
  const jar = { headers: { cookie: Object.entries(w.__jar).map(([k, v]) => `${k}=${v}`).join('; ') } };
  ok((await fetch(`${process.env.BASE || 'http://localhost:8080'}/api/s/tycjdev/customers`, jar)).status === 403, 'and the server refuses them the customer list');
  await waitFor(w, () => $(w, '.stop.big'), 'stops');
  ok($$(w, '.stop.big').length >= 4, 'the driver sees today’s stops');
  click(w, 'button', 'Done');
  await waitFor(w, () => modalEl(w), 'done dialog');
  [...modalEl(w).querySelectorAll('button')].find((b) => b.classList.contains('primary')).click();
  await waitFor(w, () => $$(w, '.stop.big .badge.ok').length, 'a stop done');
  ok(true, 'first stop marked done');

  ctx.step = 'forgot password';
  w = await browser(SHOP, './app.bundle.js');
  await waitFor(w, () => $(w, '.demo button'), 'sign-in form');
  click(w, 'a', 'Forgot your password?');
  await waitText(w, 'Email me a link');
  setVal(w, field(w, 'Your email'), 'counter@tycjdev.demo');
  submit(w);
  await waitText(w, 'a reset link is on its way');
  ok(true, 'forgot password sends a link (without saying whether the email exists)');

  ctx.step = 'public page';
  const p = await browser('/l/tycjdev', './public.bundle.js');
  await waitText(p, 'Thank you, see you soon!');
  ok(true, 'the shop’s reply shows under the review on its public page');

  ctx.step = 'review from tracking';
  const t = await browser(new URL(trackHref, 'http://x').pathname, './public.bundle.js');
  await waitText(t, 'How did TYCJdev Laundry do?');
  $$(t, '.star-pick .star')[4].click();
  setVal(t, field(t, 'Your review'), 'Folded better than I do it myself.');
  submit(t, byText(t, 'button', 'Post review').closest('form'));
  await waitText(t, 'Your review is on the shop’s page');
  ok(true, 'the customer reviewed the finished order from its tracking page');

  ctx.step = 'unsubscribe';
  const u = await browser(`/unsubscribe/${unsub[1]}`, './public.bundle.js');
  await waitText(u, 'Stop offers and news');
  click(u, 'button', 'Unsubscribe');
  await waitText(u, 'won’t get offers');
  ok(true, 'one click unsubscribes from marketing');

  ctx.step = 'billing';
  const b = await browser('/s/rinse-repeat/', './app.bundle.js');
  await waitText(b, 'Staff sign-in');
  click(b, '.demo button', 'Owner');
  await waitText(b, 'free trial of Starter ends in 5 days');
  ok(true, 'the owner is told the trial is ending');
  await go(b, 'billing', 'Payments are in test mode');
  click(b, 'button', 'Subscribe to Starter');
  await waitText(b, 'no card is asked for');
  click(b, 'button', 'Pretend to pay');
  await waitText(b, 'Renews on');
  ok(!text(b).includes('ends in 5 days'), 'after subscribing, the reminder is gone');
  click(b, 'button', 'Switch to Pro');
  await waitText(b, 'You pay $50 now');
  click(b, '.modal button', 'Switch to Pro');
  await waitText(b, 'on Pro now');
  ok(true, 'an upgrade says what it costs now, then switches');
  await waitFor(b, () => byText(b, 'button', 'Cancel subscription'), 'cancel button');
  click(b, 'button', 'Cancel subscription');
  await waitText(b, 'won’t be charged again');
  click(b, '.modal button', 'Cancel subscription');
  await waitText(b, 'You keep Pro until');
  click(b, 'button', 'Keep my subscription');
  await waitText(b, 'Renews on');
  ok(true, 'cancelling keeps the plan to the end, and can be undone');

  ctx.step = 'admin';
  const a = await browser('/admin', './public.bundle.js');
  await waitFor(a, () => $(a, 'input[type=email]'), 'admin sign-in');
  setVal(a, $(a, 'input[type=email]'), 'admin@everydaywash.demo');
  setVal(a, $(a, 'input[type=password]'), 'Demo-laundry-1');
  submit(a);
  await waitText(a, 'EverydayWash platform');
  click(a, '.seg button', 'Plans');
  await waitText(a, 'Starter');
  ok(text(a).includes('Pro') && text(a).includes('Default'), 'plans listed with the default');
  click(a, '.seg button', 'Reported reviews');
  await waitText(a, 'No reported reviews');
  ok(true, 'reported reviews queue');

  if (problems.length) throw new Error(problems.join('\n'));
  console.log('\nSecond-wave walk-through passed.');
} catch (e) {
  console.error('\nFAILED:', e.message);
  if (problems.length) console.error(problems.join('\n'));
  process.exit(1);
}
