// The owner's Billing page: where the shop stands, subscribing through Paddle, changing plan, cancelling, receipts.
import { alertBox, badge, busy, card, clear, confirmBox, h, modal, pageHead, toast } from '../lib/dom.js';
import { planCard, planMoney, planPrice } from '../lib/plans.js';
import { api, app } from './state.js';

let paddleJs = null;
function loadPaddle(b, onEvent) {
  paddleJs ??= new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = 'https://cdn.paddle.com/paddle/v2/paddle.js';
    s.onload = () => resolve(window.Paddle);
    s.onerror = () => { paddleJs = null; reject(new Error('The checkout couldn’t load. Check your connection and try again.')); };
    document.head.append(s);
  });
  return paddleJs.then((P) => {
    if (!P.__ready) {
      if (b.mode === 'sandbox') P.Environment.set('sandbox');
      P.Initialize({ token: b.client_token, eventCallback: (e) => P.__on?.(e) });
      P.__ready = true;
    }
    P.__on = onEvent;
    return P;
  });
}

const wait = (ms) => new Promise((r) => { setTimeout(r, ms); });

export async function show(_p, el) {
  const b = await api.get('/billing');
  const f = app.f;
  const redraw = (fresh) => {
    // the banner at the top follows the new state
    app.billing = fresh;
    window.dispatchEvent(new Event('ew:shell'));
  };
  const sub = b.subscription;
  const live = !!sub;
  const canPay = b.mode !== 'off';

  // Paddle says "completed" in the browser a moment before the subscription exists, so ask our server a few times.
  async function confirmPaid(txn) {
    for (let i = 0; i < 10; i += 1) {
      const r = await api.post('/billing/confirm', { transaction_id: txn });
      if (r.subscription) { toast(`You’re subscribed to ${r.plan.name}. Thank you!`); redraw(r); return; }
      await wait(1500);
    }
    toast('Payment received. Your plan switches on in a minute or two; refresh this page to check.');
  }

  async function subscribe(p) {
    const c = await api.post('/billing/checkout', { plan_id: p.id });
    if (c.mode === 'test') {
      let m;
      const pay = h('button', { class: 'primary' }, 'Pretend to pay');
      pay.addEventListener('click', () => busy(pay, async () => { await confirmPaid(c.transaction_id); m.close(); }));
      m = modal('Test checkout', h('div', { class: 'stack' },
        alertBox('info', 'Test mode: no card is asked for and no money moves. With Paddle connected, its secure checkout opens here.'),
        h('dl', { class: 'facts' }, h('dt', 'Plan'), h('dd', h('b', p.name)), h('dt', 'Price'), h('dd', planPrice(p)), h('dt', 'Receipt to'), h('dd', c.email))),
      { actions: [h('button', { onclick: () => m.close() }, 'Not now'), pay] });
      return;
    }
    const P = await loadPaddle(b, (e) => { if (e.name === 'checkout.completed') confirmPaid(c.transaction_id).catch((err) => toast(err.message, true)); });
    P.Checkout.open({ transactionId: c.transaction_id, customer: { email: c.email }, settings: { displayMode: 'overlay', theme: 'light', allowLogout: false } });
  }

  async function change(p) {
    const pre = await api.post('/billing/change/preview', { plan_id: p.id });
    const up = p.price > (b.plan?.price || 0);
    const yes = await confirmBox(`Switch to ${p.name}?`, [
      pre.due_now > 0 ? `You pay ${planMoney(pre.due_now, pre.currency)} now for the rest of this period, then ${planPrice(p)}.`
        : `Nothing to pay now. From your next bill it’s ${planPrice(p)}${up ? '' : ', and what you’ve overpaid is taken off that bill'}.`,
      ' The new limits apply straight away.'].join(''), `Switch to ${p.name}`);
    if (!yes) return;
    redraw(await api.post('/billing/change', { plan_id: p.id }));
    toast(`You’re on ${p.name} now.`);
  }

  async function pick(p) {
    if (!p.price && !(await confirmBox(`Move to ${p.name}?`, `${p.name} includes ${p.max_branches ?? 'any number of'} branch${p.max_branches === 1 ? '' : 'es'} and ${p.max_staff ?? 'any number of'} staff accounts. Your data stays as it is.`, `Move to ${p.name}`))) return;
    redraw(await api.put('/billing/plan', { plan_id: p.id }));
    toast(`You’re on ${p.name} now.`);
  }

  async function cancel() {
    if (!(await confirmBox('Cancel your subscription?', `You keep ${b.plan.name} until ${f.date(sub.renews_at)} and won’t be charged again. Your data stays.`, 'Cancel subscription', true))) return;
    redraw(await api.post('/billing/cancel'));
    toast('Cancelled. You won’t be charged again.');
  }

  const button = (label, fn, cls = '') => {
    const btn = h('button', { class: cls }, label);
    btn.addEventListener('click', () => busy(btn, fn));
    return btn;
  };

  const n = b.days_left;
  const days = `${n} day${n === 1 ? '' : 's'}`;
  const [label, tone, line] = {
    free: ['Free', 'ok', b.plan ? 'Nothing to pay.' : 'This shop has no plan and no limits.'],
    trial: ['Free trial', 'info', `${days} left, until ${f.date(b.trial_ends_at)}. Nothing is charged unless you subscribe.`],
    past_due: ['Card declined', 'bad', 'Your last payment didn’t go through. Update your card to keep your plan.'],
    overdue: ['Payment needed', 'bad', b.orders_paused ? 'New orders are paused. Subscribe or move to a free plan to carry on.'
      : `Subscribe or move to a free plan${b.pauses_on ? `. New orders pause on ${f.date(b.pauses_on)}` : ''}.`],
    paid: ['Paid', 'ok', sub?.ends_at ? `Cancelled. You keep ${b.plan.name} until ${f.date(sub.ends_at)}.`
      : sub ? `Renews on ${f.date(sub.renews_at)}.` : `Paid until ${f.date(b.paid_until)}.`],
  }[b.state];
  const tools = [
    live && b.mode !== 'test' ? button(b.state === 'past_due' ? 'Update card' : 'Receipts and card', async () => {
      const w = window.open('', '_blank'); // opened now, so the browser doesn't treat it as a pop-up
      try { const { url } = await api.post('/billing/portal'); if (w) w.location = url; else location.href = url; } catch (e) { w?.close(); throw e; }
    }, b.state === 'past_due' ? 'primary' : '') : null,
    sub?.ends_at ? button('Keep my subscription', async () => { redraw(await api.post('/billing/keep')); toast('Good to have you. Your plan renews as before.'); }, 'primary') : null,
    live && !sub.ends_at ? button('Cancel subscription', cancel, 'ghost') : null,
  ].filter(Boolean);

  const action = (p) => {
    const current = b.plan?.id === p.id;
    if (current && (live || b.state === 'free' || b.state === 'paid')) return h('button', { disabled: true }, 'Your plan');
    const over = [[b.usage.branches, p.max_branches, 'branches'], [b.usage.staff, p.max_staff, 'staff accounts']]
      .filter(([have, max]) => max != null && have > max).map(([have, , what]) => `${have} ${what}`);
    if (over.length) return h('p', { class: 'small muted', style: { margin: 0 } }, `Too small for your shop now: you have ${over.join(' and ')}.`);
    if (live) {
      if (!p.price) return h('p', { class: 'small muted', style: { margin: 0 } }, 'Cancel first. You can move to it when your paid time ends.');
      if (sub.ends_at || b.state === 'past_due') return h('button', { disabled: true }, `Switch to ${p.name}`);
      return button(`Switch to ${p.name}`, () => change(p));
    }
    if (!p.price) return button(`Move to ${p.name}`, () => pick(p));
    return h('div', { class: 'stack', style: { gap: '8px' } },
      p.can_pay ? button(`Subscribe to ${p.name}`, () => subscribe(p), 'primary') : h('p', { class: 'small muted', style: { margin: 0 } }, 'To pay for this plan, contact the EverydayWash team.'),
      b.state === 'trial' && !current ? button(`Try ${p.name} for the rest of the trial`, () => pick(p)) : null);
  };

  clear(el, pageHead('Billing', 'Your EverydayWash plan and payments'),
    h('div', { class: 'stack' },
      b.mode === 'test' ? alertBox('info', 'Payments are in test mode. You can try everything here; no real card or money is used.') : null,
      card('Your plan', h('div', { class: 'stack' },
        h('div', { class: 'row' }, h('span', { class: 'big-status', style: { margin: 0, fontSize: '22px', fontWeight: 600 } }, b.plan?.name || 'No plan'), badge(label, tone)),
        h('div', line),
        h('div', { class: 'muted' }, `You use ${b.usage.branches} ${b.plan?.max_branches ? `of ${b.plan.max_branches} ` : ''}branch${b.usage.branches === 1 && !b.plan?.max_branches ? '' : 'es'} and ${b.usage.staff} ${b.plan?.max_staff ? `of ${b.plan.max_staff} ` : ''}staff accounts.`),
        tools.length ? h('div', { class: 'row' }, tools) : null)),
      b.plans.length ? h('div', h('h2', 'Plans'), h('div', { class: 'plans' }, b.plans.map((p) => planCard(p, { action: action(p), pick: b.plan?.id === p.id })))) : null,
      canPay && b.mode !== 'test' ? h('p', { class: 'small muted' }, 'Payments are handled by Paddle, which also works out sales tax and sends your receipts. EverydayWash never sees your card.') : null));
}
