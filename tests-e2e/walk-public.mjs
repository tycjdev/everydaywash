// Walk-through of the public site: map, filters, shop pages, tracking, sign-up, platform admin.
import { $, $$, browser, click, ctx, field, ok, problems, setVal, submit, text, waitFor, waitText } from './harness.mjs';

const run = Number(process.env.RUN || Date.now() % 100000);
const pins = (w) => w.document.querySelectorAll('.leaflet-marker-icon.ew-pin').length;
const shown = (w) => Number(/of (\d+) /.exec($(w, '.explore .count')?.textContent || '')?.[1] ?? -1);

try {
  ctx.step = 'map';
  let w = await browser('/', './public.bundle.js');
  await waitFor(w, () => shown(w) >= 0, 'map results');
  const total = shown(w); // 14 demo branches, plus shops earlier runs of this test signed up
  ok(total >= 14, `map lists ${total} laundromats`);
  ok(pins(w) === total, `${total} pins on the map`);
  click(w, '.chip', 'Self-service');
  await waitFor(w, () => shown(w) !== total, 'filter');
  ok(shown(w) > 0 && shown(w) < total, `self-service filter narrows to ${shown(w)}`);
  click(w, '.chip', 'Self-service');
  await waitFor(w, () => shown(w) === total, 'filter off');
  setVal(w, $(w, '.finder input[type=search]'), 'Austin');
  submit(w, $(w, '.finder form'));
  await waitFor(w, () => pins(w) === 2, 'Austin pins');
  ok(true, 'searching "Austin" shows the 2 Austin branches');
  setVal(w, $(w, '.finder input[type=search]'), '');
  await waitFor(w, () => pins(w) === total, 'all pins again');
  click(w, 'button', 'Laundromats near me');
  await waitFor(w, () => $(w, '.ew-me'), 'my location');
  await waitFor(w, () => /near you, closest first/.test($(w, '.explore .count').textContent), 'nearby list');
  ok($(w, '.shop-card .name').textContent === 'Bubble Lane Laundry' && / away/.test($(w, '.shop-card').textContent), '"Near me" lists the closest laundromat first, with how far it is');

  ctx.step = 'shop sign-in';
  const css = await (await fetch(`${process.env.BASE || 'http://localhost:8080'}/static/css/base.css`)).text();
  const layer = (name) => Number(new RegExp(`^\\.${name} \\{[^}]*z-index: (\\d+)`, 'm').exec(css)?.[1]);
  ok(layer('modal-back') > 1000 && layer('toast-host') > 1000, 'dialogs and messages open above the map');
  click(w, 'a', 'Shop sign-in');
  await waitText(w, 'Try the sample shop');
  setVal(w, field(w, 'Your shop’s name'), 'No Such Laundry');
  submit(w, $(w, '.modal form'));
  await waitText(w, 'couldn’t find that shop');
  setVal(w, field(w, 'Your shop’s name'), 'laundry');
  submit(w, $(w, '.modal form'));
  await waitText(w, 'Which one is yours?');
  ok($$(w, '.modal a.btn').some((a) => a.getAttribute('href') === '/s/tycjdev/'), 'shop sign-in finds a shop by its name');

  ctx.step = 'shop page';
  w = await browser('/l/tycjdev/capitol-hill', './public.bundle.js');
  await waitText(w, 'Services and prices');
  ok(text(w).includes('TYCJdev Laundry') && text(w).includes('Verified'), 'shop page shows name and verified mark');
  ok(/\$2\.00/.test(text(w)) && text(w).includes('Minimum 10 lb'), 'prices in dollars with the minimum');
  ok(text(w).includes('Sales tax (10.35%) is added'), 'tax note');
  ok($$(w, '.gallery img').length === 2, 'photos shown');
  ok(text(w).includes('More TYCJdev Laundry branches') && text(w).includes('Ballard'), 'other branches listed');
  w = await browser('/l/rinse-repeat/south-congress', './public.bundle.js');
  await waitText(w, 'Services and prices');
  ok(text(w).includes('$1.89') && text(w).includes('per lb') && text(w).includes('Sales tax (8.25%) is added'), 'US shop: dollars per pound, tax on top');
  w = await browser('/l/sakura-coin-laundry', './public.bundle.js');
  await waitText(w, 'Services and prices');
  ok(text(w).includes('Open 24 hours') && /[￥¥]500/.test(text(w)) && !/[￥¥]500\./.test(text(w)), 'Tokyo shop: 24 hours, yen without decimals');
  w = await browser('/l/fresh-folds-dubai', './public.bundle.js');
  await waitText(w, "couldn't find");
  ok(true, 'a shop waiting for approval has no public page');

  ctx.step = 'sign-up';
  const slug = `suds-test-${run}`;
  w = await browser('/pricing', './public.bundle.js');
  await waitText(w, 'Run your laundry shop');
  ok($$(w, '.plan-card').length === 3 && /\$29 a month/.test(text(w)) && /\$79 a month/.test(text(w)), 'the page for laundries shows the three plans');
  ok(text(w).includes('No card needed') && text(w).includes('new orders pause after 7 days'), 'it says what happens before and after the trial');
  const proLink = $$(w, '.plan-card').find((c) => c.dataset.plan === 'Pro').querySelector('a').getAttribute('href');
  w = await browser(proLink, './public.bundle.js');
  await waitText(w, 'Pro plan: 30 days free, then $79 a month');
  ok(true, 'the chosen plan follows to sign-up');
  w = await browser('/signup', './public.bundle.js', {
    geo: () => [{ display_name: '5 Rua Augusta, Lisboa, Portugal', lat: '38.7105', lon: '-9.1370', address: { house_number: '5', road: 'Rua Augusta', city: 'Lisboa', postcode: '1100-048' } }],
  });
  await waitText(w, 'List your laundromat');
  setVal(w, field(w, 'Country'), 'PT');
  ok(field(w, 'Currency').value === 'EUR' && field(w, 'Time zone').value.startsWith('Europe/'), 'choosing Portugal sets euros and a Portuguese time zone');
  setVal(w, field(w, 'Shop name'), `Suds Test ${run}`);
  await waitFor(w, () => text(w).includes('is free'), 'slug check');
  ok(field(w, 'Web address').value === slug, `web address suggested: ${slug}`);
  setVal(w, field(w, 'Tax name'), 'IVA'); setVal(w, field(w, 'Tax rate'), '23');
  submit(w, $(w, 'form.signup'));
  await waitText(w, 'Map pin');
  submit(w, $(w, 'form.signup'));
  await waitText(w, 'Put your shop on the map');
  ok(true, 'can’t go on without a map pin');
  setVal(w, $(w, '.pin-picker input[type=search]'), 'Rua Augusta 5');
  click(w, '.pin-picker button', 'Search');
  await waitFor(w, () => $(w, '.geo-results button'), 'geocoder results');
  $(w, '.geo-results button').click();
  await waitFor(w, () => field(w, 'City or town').value === 'Lisboa', 'address filled');
  ok(field(w, 'Street address').value === '5 Rua Augusta', 'choosing a search result drops the pin and fills the address');
  setVal(w, field(w, 'Shop phone'), '21 555 0199');
  submit(w, $(w, 'form.signup'));
  await waitText(w, "Copy Monday's hours");
  submit(w, $(w, 'form.signup'));
  await waitText(w, 'Your name');
  setVal(w, field(w, 'Your name'), 'Inês Teste'); setVal(w, field(w, 'Email'), `ines${run}@example.com`); setVal(w, field(w, 'Password'), 'Lisboa-lav-2026');
  submit(w, $(w, 'form.signup'));
  // the page then goes to /s/<slug>/ (jsdom doesn't follow it, so check the sign-in it leaves behind)
  await waitFor(w, () => Object.keys(w.__jar).some((k) => k.startsWith('ew_s')), 'owner signed in');
  const cookie = Object.entries(w.__jar).map(([k, v]) => `${k}=${v}`).join('; ');
  const me = await (await fetch(`${process.env.BASE || 'http://localhost:8080'}/api/s/${slug}/session`, { headers: { cookie } })).json();
  ok(me.user?.role === 'owner' && me.shop.currency === 'EUR' && me.shop.tax_name === 'IVA', `sign-up creates the shop and signs the owner in (${me.user?.name}, ${me.shop.currency})`);

  ctx.step = 'platform admin';
  w = await browser('/admin', './public.bundle.js');
  await waitText(w, 'Platform admin');
  setVal(w, field(w, 'Email'), 'admin@everydaywash.demo'); setVal(w, field(w, 'Password'), 'Demo-laundry-1');
  submit(w);
  await waitText(w, 'Waiting for approval');
  await waitText(w, `Suds Test ${run}`);
  ok(text(w).includes('Fresh Folds'), 'new shops wait for approval');
  const row = $$(w, 'tr').find((r) => r.textContent.includes(`Suds Test ${run}`));
  row.querySelector('button.primary').click();
  await waitText(w, 'is on the map');
  const anon = await browser(`/l/${slug}`, './public.bundle.js');
  await waitText(anon, `Suds Test ${run}`);
  ok(text(anon).includes('Rua Augusta') && text(anon).includes('Lisboa'), 'approved shop gets its public page');
  ok(text(anon).includes('hasn’t listed its services yet'), 'a new shop without prices shows no price list yet');

  console.log('\nPublic walk-through passed.');
} catch (e) {
  console.error('\nFAILED:', e.message);
  process.exitCode = 1;
}
if (problems.length) { console.error('\nPage problems:\n' + problems.join('\n')); process.exitCode = 1; }
process.exit();
