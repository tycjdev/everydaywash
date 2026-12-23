// Public actions: book a pickup, read and leave reviews, pay online, confirm a shop's email, unsubscribe.
import { ICONS, alertBox, busy, card, clear, field, h, svg } from '../lib/dom.js';
import { api, layout, site } from './main.js';

export function stars(n, label = true) {
  const full = Math.round(n);
  return h('span', { class: 'stars', 'aria-label': label ? `${n} out of 5 stars` : null }, '★'.repeat(full), h('span', { class: 'off' }, '★'.repeat(5 - full)));
}

export function reviewsCard(r, f) {
  if (!r || !r.reviews) return card('Reviews', h('p', { class: 'muted', style: { margin: 0 } }, 'No reviews yet. Reviews come only from customers with a completed order.'));
  return card(h('span', 'Reviews ', stars(r.rating), h('span', { class: 'muted small' }, ` ${f.num(r.rating, 1)} from ${r.reviews}`)),
    h('div', { class: 'stack', style: { gap: '12px' } }, r.items.map((x) => h('div', { class: 'review' },
      h('div', stars(x.rating, false), ' ', h('b', x.author), h('span', { class: 'muted small' }, ` · ${f.date(x.created_at)}${x.branch ? ` · ${x.branch}` : ''}`)),
      x.comment ? h('div', x.comment) : null,
      x.reply ? h('div', { class: 'reply' }, h('b', 'The shop replied: '), x.reply) : null)),
    h('p', { class: 'muted small', style: { margin: 0 } }, 'Every review is from a customer with a completed order.')));
}

function dayKey(tz, offset) {
  return new Date(Date.now() + offset * 86400000).toLocaleDateString('en-CA', { timeZone: tz });
}

export function bookCard(shop, branch) {
  const name = h('input', { required: true, maxlength: 120, autocomplete: 'name' });
  const phone = h('input', { required: true, type: 'tel', autocomplete: 'tel' });
  const email = h('input', { type: 'email', autocomplete: 'email', placeholder: 'optional' });
  const address = h('input', { required: true, maxlength: 300, autocomplete: 'street-address' });
  const day = h('input', { type: 'date', required: true, value: dayKey(branch.timezone, 1), min: dayKey(branch.timezone, 0), max: dayKey(branch.timezone, 30) });
  const slot = h('select', ['08:00-10:00', '10:00-12:00', '12:00-14:00', '14:00-16:00', '16:00-18:00', '18:00-20:00']
    .map((s) => h('option', { value: s }, s.replace('-', ' to '))));
  const notes = h('input', { maxlength: 500, placeholder: 'How many bags, gate code, anything the driver should know' });
  const marketing = h('input', { type: 'checkbox' });
  const err = alertBox('bad'); err.hidden = true;
  const btn = h('button', { class: 'primary', type: 'submit' }, 'Ask for a pickup');
  const form = h('form', { class: 'stack' },
    h('p', { class: 'muted small', style: { margin: 0 } }, `${shop.name} confirms your pickup by text or call. Times are local to the shop.`),
    err, h('div', { class: 'grid k2' }, field('Your name', name), field('Phone', phone)), field('Email', email),
    field('Pickup address', address), h('div', { class: 'grid k2' }, field('Day', day), field('Time', slot)), field('Notes', notes),
    h('label', { class: 'check small' }, marketing, ` Send me offers from ${shop.name} (you can stop them any time)`), btn);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    busy(btn, async () => {
      const [start, end] = slot.value.split('-');
      const r = await api.post(`/shops/${shop.slug}/${branch.slug}/book`, { name: name.value, phone: phone.value, email: email.value || null,
        address: address.value, day: day.value, start, end, notes: notes.value || null, marketing: marketing.checked });
      clear(form, alertBox('ok', r.message));
    }, err);
  });
  return card('Book a pickup', form);
}

export async function trackExtras(code, d, f) {
  const x = await api.get(`/track/${code}/extras`).catch(() => null);
  if (!x) return null;
  const out = [];
  if (x.can_pay_online) {
    const btn = h('button', { class: 'primary' }, svg(ICONS.coin), `Pay ${f.money(d.balance)} online`);
    const err = alertBox('bad'); err.hidden = true;
    btn.addEventListener('click', () => busy(btn, async () => { const r = await api.post(`/track/${code}/pay`); location.href = r.url; }, err));
    out.push(card('Pay now', h('div', { class: 'stack' }, err, h('p', { class: 'muted small', style: { margin: 0 } }, 'You pay on a secure card page from Stripe, and come back here after.'), btn)));
  }
  if (new URLSearchParams(location.search).get('paid')) out.unshift(alertBox('ok', 'Thank you. Your payment is being confirmed and shows here in a moment.'));
  if (x.review) {
    out.push(card('Your review', h('div', stars(x.review.rating), x.review.comment ? h('p', x.review.comment) : null,
      x.review.reply ? h('div', { class: 'reply' }, h('b', 'The shop replied: '), x.review.reply) : null)));
  } else if (x.can_review) {
    let rating = 0;
    const starBtns = [1, 2, 3, 4, 5].map((n) => h('button', { type: 'button', class: 'star', 'aria-label': `${n} stars`, onclick: () => { rating = n; paint(); } }, '★'));
    const paint = () => starBtns.forEach((b, i) => b.classList.toggle('on', i < rating));
    const comment = h('textarea', { maxlength: 1000, rows: 3, placeholder: 'What went well, what could be better?' });
    const author = h('input', { maxlength: 60, value: d.customer_first_name });
    const err = alertBox('bad'); err.hidden = true;
    const btn = h('button', { class: 'primary', type: 'submit' }, 'Post review');
    const form = h('form', { class: 'stack' }, err, h('div', { class: 'star-pick' }, starBtns), field('Your review', comment), field('Name shown', author), btn);
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      busy(btn, async () => {
        if (!rating) throw new Error('Tap the stars to give a rating.');
        await api.post(`/track/${code}/review`, { rating, comment: comment.value || null, author: author.value || null });
        clear(form, alertBox('ok', 'Thank you! Your review is on the shop’s page.'));
      }, err);
    });
    out.push(card(`How did ${d.shop.name} do?`, form));
  }
  return out;
}

export async function verify([token]) {
  const t = site.token;
  let body;
  try {
    const r = await api.post(`/verify/${token}`);
    body = alertBox('ok', `Thanks, the email for ${r.shop} is confirmed.`);
  } catch (e) {
    body = alertBox('warn', e.message);
  }
  layout(t, '', h('div', { class: 'page narrow' }, card('Email check', h('div', { class: 'stack' }, body, h('a', { href: '/' }, 'EverydayWash home')))));
}

export async function unsubscribe([token]) {
  const t = site.token;
  const info = await api.get(`/unsubscribe/${token}`);
  const box = h('div', { class: 'stack' });
  const draw = (x) => clear(box,
    x.marketing_sms || x.marketing_email
      ? [h('p', { style: { margin: 0 } }, `Stop offers and news from ${x.shop}? You’ll still get messages about your own orders.`),
        h('div', h('button', { class: 'primary', onclick: async (e) => { await busy(e.target, async () => draw(await api.post(`/unsubscribe/${token}`))); } }, 'Unsubscribe'))]
      : alertBox('ok', `You won’t get offers from ${x.shop} any more. Messages about your own orders still come.`));
  draw(info);
  layout(t, '', h('div', { class: 'page narrow' }, card('Marketing messages', box)));
}
