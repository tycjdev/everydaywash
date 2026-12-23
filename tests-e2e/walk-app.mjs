// Walk-through of a shop's app: sign-in, a counter order with tags and ticket, the board, payments,
// customers, prices, settings, people and roles, and that one shop can't see another.
import { $, $$, BASE, browser, byText, click, ctx, field, key, ok, problems, setVal, sleep, submit, text, waitFor, waitText } from './harness.mjs';

const run = Number(process.env.RUN || Date.now() % 100000);
const SHOP = '/s/bubble-lane/';
const go = async (w, path, wait) => { w.location.hash = '#/' + path; w.dispatchEvent(new w.HashChangeEvent('hashchange')); if (wait) await waitText(w, wait); };
const modalEl = (w) => $(w, '.modal-back .modal');
const content = (w) => $(w, '#content').textContent;

async function signIn(w, email, pw = 'Demo-laundry-1') {
  await waitFor(w, () => $(w, 'form input[type=email]'), 'sign-in form');
  setVal(w, $(w, 'input[type=email]'), email);
  setVal(w, $(w, 'input[type=password]'), pw);
  submit(w);
}

try {
  ctx.step = 'sign-in';
  let w = await browser(SHOP, './app.bundle.js');
  await waitText(w, 'Staff sign-in');
  ok(text(w).includes('Bubble Lane Laundry'), 'sign-in page shows the shop');
  setVal(w, $(w, 'input[type=email]'), 'owner@bubblelane.demo');
  setVal(w, $(w, 'input[type=password]'), 'wrong-password-1');
  submit(w);
  await waitText(w, "don't match");
  ok(true, 'a wrong password is refused');
  click(w, '.demo button', 'Owner');
  submit(w);
  await waitText(w, 'Orders in today');
  ok(text(w).includes('Olivia Reyes') && text(w).includes('Ready for pickup'), 'owner lands on the dashboard');
  ok(/₱[\d,]+\.\d\d/.test(content(w)), 'money in pesos');

  ctx.step = 'new order';
  await go(w, 'orders/new', 'Pick a customer');
  const cs = $(w, '.picker input');
  setVal(w, cs, 'Maria');
  await waitFor(w, () => byText(w, '.picker .geo-results button', 'Maria Clara Santos'), 'customer results');
  key(w, cs, 'Enter');
  await waitText(w, 'Add services to see the total');
  ok(text(w).includes('C00001'), 'customer picked by name');
  click(w, '.tile', 'Wash & fold');
  const qty = await waitFor(w, () => $(w, 'table.lines input.qty'), 'line');
  setVal(w, qty, '2.4');
  await waitText(w, 'charged 3');
  ok(text(w).includes('₱195.00'), 'minimum 3 kg applied: 2.4 kg is charged as 3 kg = ₱195.00');
  click(w, '.tile', 'Fabric softener');
  await waitFor(w, () => $$(w, 'table.lines tbody tr').length === 2 && text(w).includes('₱210.00'), 'second line');
  const turn = field(w, 'Turnaround');
  setVal(w, turn, [...turn.options].find((o) => o.text.startsWith('Next day')).value);
  await waitText(w, '₱262.50');
  ok(text(w).includes('Includes VAT'), 'next-day +25%: total ₱262.50 with VAT included');
  setVal(w, field(w, 'Bags'), '2');
  setVal(w, field(w, 'From the customer'), 'Separate whites');
  setVal(w, field(w, 'Paid now'), '100');
  w.__printed = 0;
  click(w, 'button', 'Create & print ticket');
  await waitFor(w, () => /#\/orders\/\d+$/.test(w.location.hash) && text(w).includes('Bags and tags'), 'order page');
  const orderId = Number(w.location.hash.split('/').pop());
  ok(/BL-\d+/.test(content(w)) && content(w).includes('Separate whites'), `order created (${/BL-\d+/.exec(content(w))[0]})`);
  const ticketNo = /BL-(\d+)/.exec(content(w))[0];
  ok(content(w).includes(`${ticketNo.slice(3)}-2`), 'two bag tags with their own codes');
  ok(content(w).includes('₱162.50'), 'balance after the ₱100 deposit: ₱162.50');
  await waitFor(w, () => w.__printed >= 1, 'print dialog');
  ok(true, 'the ticket goes to the printer straight away');
  click(w, 'button', 'Tags (2)');
  await waitFor(w, () => w.__printed >= 2, 'tag print');
  ok(true, 'bag tags print');

  ctx.step = 'board';
  await go(w, 'board', 'Status board');
  const card = await waitFor(w, () => $$(w, '.ocard').find((c) => c.textContent.includes(ticketNo)), 'order on the board');
  ok(card.closest('.col').dataset.status === 'received', 'new order sits in Received');
  byText(w, '.ocard button', 'Wash').click.call(card.querySelector('button'));
  await waitFor(w, () => $$(w, '.col[data-status=washing] .ocard').some((c) => c.textContent.includes(ticketNo)), 'moved to washing');
  ok(true, 'one click moves it to Washing');

  ctx.step = 'order page';
  await go(w, `orders/${orderId}`, 'Bags and tags');
  click(w, '.stepper .step', 'Ready');
  await waitFor(w, () => modalEl(w), 'rack dialog');
  setVal(w, field(w, 'Rack or shelf', modalEl(w)), 'C-7');
  click(w, '.modal button', 'Mark ready');
  await waitFor(w, () => $(w, '.page-head .badge.s-ready'), 'ready');
  ok(content(w).includes('C-7'), 'marked ready on rack C-7');
  click(w, 'button', 'Mark completed');
  await waitFor(w, () => modalEl(w)?.textContent.includes('Still to pay'), 'payment dialog');
  ok(modalEl(w).textContent.includes('₱162.50'), 'handing over asks for the ₱162.50 still owed');
  setVal(w, field(w, 'Cash handed over', modalEl(w)), '200');
  await waitText(w, 'Change to give: ₱37.50');
  ok(true, 'change worked out: ₱37.50');
  click(w, '.modal button', 'Take payment & hand over');
  await waitFor(w, () => $(w, '.page-head .badge.s-completed'), 'completed');
  ok(content(w).includes('Balance') && !$(w, '.totals .owed'), 'paid in full and completed');
  click(w, 'button', 'Receipt');
  await waitFor(w, () => w.__printed >= 3 && w.document.querySelector('.print-receipt')?.textContent.includes('Receipt') !== undefined, 'receipt');
  ok(true, 'receipt prints');

  ctx.step = 'tracking';
  const trackUrl = $$(w, 'a').find((a) => a.textContent.includes('tracking page')).href;
  const t = await browser(new URL(trackUrl).pathname, './public.bundle.js');
  await waitText(t, ticketNo);
  ok(text(t).includes('Hi Maria') && text(t).includes('Completed') && !text(t).includes('Santos'), 'customer tracking page: first name only, status completed');

  ctx.step = 'customers';
  await go(w, 'customers', 'New customer');
  click(w, 'button', 'New customer');
  await waitFor(w, () => modalEl(w), 'customer dialog');
  setVal(w, field(w, 'Name', modalEl(w)), `Test Customer ${run}`);
  setVal(w, field(w, 'Phone', modalEl(w)), `0918 ${String(run).padStart(7, '0').slice(0, 3)} ${String(run).padStart(7, '0').slice(3)}`);
  click(w, '.modal button', 'Add customer');
  await waitFor(w, () => !modalEl(w) && content(w).includes(`Test Customer ${run}`), 'customer page');
  ok(/\+63 ?918|0918/.test(content(w)), 'customer saved with the phone in local format');
  await go(w, 'customers', 'New customer');
  click(w, 'button', 'New customer');
  await waitFor(w, () => modalEl(w), 'customer dialog');
  setVal(w, field(w, 'Name', modalEl(w)), 'Duplicate');
  setVal(w, field(w, 'Phone', modalEl(w)), '+63 917 555 0100');
  click(w, '.modal button', 'Add customer');
  await waitFor(w, () => modalEl(w)?.textContent.includes('already belongs to'), 'duplicate warning');
  ok(true, 'a phone number already on file is caught');
  click(w, '.modal button', 'Cancel');

  ctx.step = 'prices';
  await go(w, 'services', 'Turnaround and express');
  const row = $$(w, 'tr.link').find((r) => r.textContent.includes('Ironing'));
  row.click();
  await waitFor(w, () => modalEl(w), 'service dialog');
  setVal(w, field(w, 'Price', modalEl(w)), '40');
  click(w, '.modal button', 'Save');
  await waitFor(w, () => !modalEl(w) && $$(w, 'tr.link').find((r) => r.textContent.includes('Ironing'))?.textContent.includes('₱40.00'), 'new price');
  ok(true, 'a price change shows straight away');
  const pub = await (await fetch(`${BASE}/api/public/shops/bubble-lane`)).json();
  ok(pub.services.some((g) => g.services.some((s) => s.name === 'Ironing' && s.price === 40)), 'and on the public page');

  ctx.step = 'branches';
  await go(w, 'branches');
  await waitFor(w, () => $$(w, '.branch-card').length, 'branch cards');
  ok($$(w, '.branch-card').length === 3, 'three branches');
  $$(w, '.branch-card')[0].click();
  await waitText(w, 'Opening hours');
  ok($$(w, '.hours-editor .hrow').length === 7 && $(w, '.picker-map'), 'branch page has the hours editor and the map pin');

  ctx.step = 'people';
  await go(w, 'people', 'What each role can do');
  click(w, 'button', 'Person');
  await waitFor(w, () => modalEl(w), 'person dialog');
  const email = `newbie${run}@bubblelane.demo`;
  setVal(w, field(w, 'Name', modalEl(w)), `Nina Newbie ${run}`);
  setVal(w, field(w, 'Email', modalEl(w)), email);
  setVal(w, field(w, 'First password', modalEl(w)), 'Temporary-pass-1');
  click(w, '.modal button', 'Add person');
  await waitText(w, `Nina Newbie ${run}`);
  let s = await browser(SHOP, './app.bundle.js');
  await signIn(s, email, 'Temporary-pass-1');
  await waitText(s, 'Choose your own password');
  setVal(s, field(s, 'Password you were given'), 'Temporary-pass-1');
  setVal(s, field(s, 'Your new password'), `Nina-own-pass-${run}`);
  submit(s);
  await waitText(s, 'Orders in today');
  ok(!$$(s, '.nav a').some((a) => a.textContent === 'People') && $$(s, '.nav a').some((a) => a.textContent === 'Orders'), 'new counter staff must set a password, then sees the counter pages but not People');

  ctx.step = 'branch-limited staff';
  s = await browser(SHOP, './app.bundle.js');
  await signIn(s, 'counter@bubblelane.demo');
  await waitText(s, 'Orders in today');
  await go(s, 'orders?status=', 'Ticket');
  await waitFor(s, () => $$(s, 'tr.link').length, 'orders');
  const branchesSeen = new Set($$(s, 'tr.link').map((r) => r.children[0].textContent));
  const all = await (await fetch(`${BASE}/api/s/bubble-lane/orders?status=`, { headers: { cookie: Object.entries(s.__jar).map(([k, v]) => `${k}=${v}`).join('; ') } })).json();
  ok(all.rows.every((o) => o.branch_code === 'MKT') && branchesSeen.size > 0, 'counter staff at Makati only see Makati orders');

  ctx.step = 'isolation';
  const other = await browser('/s/rinse-repeat/', './app.bundle.js', { jar: w.__jar });
  await waitText(other, 'Staff sign-in');
  ok(text(other).includes('Rinse & Repeat'), 'signed in at Bubble Lane, still signed out at Rinse & Repeat');
  await signIn(other, 'owner@rinserepeat.demo');
  await waitText(other, 'Orders in today');
  ok(/\$[\d,]+\.\d\d/.test(other.document.querySelector('#content').textContent), 'the US shop shows dollars');
  await go(other, `orders/${orderId}`);
  await waitText(other, 'No such order');
  ok(true, 'the US shop can’t open the Philippine shop’s order');
  await go(w, 'dashboard');
  await go(w, '', 'Orders in today');
  ok(text(w).includes('Olivia Reyes'), 'both shops stay signed in side by side in one browser');

  ctx.step = 'settings';
  await go(w, 'settings', 'Country, money and formats');
  setVal(w, field(w, 'Ticket prefix'), 'BL-');
  click(w, 'button', 'Save settings');
  await waitText(w, 'Settings saved');
  ok(true, 'settings save');
  await go(w, 'audit', 'Audit log');
  await waitFor(w, () => $$(w, 'tr').length > 5, 'audit rows');
  ok(content(w).includes(`Nina Newbie ${run} added as staff`) && content(w).includes('signed in'), 'audit log records the changes');

  console.log('\nShop app walk-through passed.');
} catch (e) {
  console.error('\nFAILED:', e.message);
  process.exitCode = 1;
}
if (problems.length) { console.error('\nPage problems:\n' + problems.join('\n')); process.exitCode = 1; }
await sleep(10);
process.exit();
