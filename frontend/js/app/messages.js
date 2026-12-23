// Customer messages: which events send a text or email and what it says, the outbox, marketing campaigns
// (only to customers who agreed), and reviews.
import { alertBox, badge, busy, card, clear, confirmBox, field, h, pageHead, select, table, toast } from '../lib/dom.js';
import { api, app, can } from './state.js';
import { formModal } from './floor.js';

const SSTATUS = { queued: ['Waiting', 'warn'], sent: ['Sent', 'ok'], failed: ['Failed', 'bad'], skipped: ['Not sent', ''] };

export async function settings(_p, el) {
  const s = await api.get('/messages/settings');
  const err = alertBox('bad'); err.hidden = true;
  const email = h('input', { type: 'checkbox', checked: s.notify_email });
  const sms = h('input', { type: 'checkbox', checked: s.notify_sms });
  const events = new Set(s.notify_events);
  const remindDays = h('input', { type: 'number', min: 1, max: 90, value: s.reminder_days || 3 });
  const texts = {};
  const rows = Object.entries(s.events).map(([k, label]) => {
    const on = h('input', { type: 'checkbox', checked: events.has(k), onchange: (e) => (e.target.checked ? events.add(k) : events.delete(k)) });
    const ta = texts[k] = h('textarea', { rows: 2, maxlength: 600 }, s.templates[k]);
    return h('div', { class: 'tmpl' }, h('label', { class: 'check' }, on, ' ', h('b', label)), ta,
      h('div', { class: 'row small' }, h('button', { type: 'button', class: 'small ghost', onclick: () => { ta.value = s.defaults[k]; } }, 'Use the default'),
        h('button', { type: 'button', class: 'small ghost', onclick: () => testModal(k) }, 'Send me a test'),
        h('span', { class: 'muted' }, `${ta.value.length} characters${ta.value.length > 160 ? ' (more than one text)' : ''}`)));
  });
  const save = h('button', { class: 'primary' }, 'Save');
  save.addEventListener('click', () => busy(save, async () => {
    await api.put('/messages/settings', { notify_email: email.checked, notify_sms: sms.checked, notify_events: [...events],
      reminder_days: Number(remindDays.value) || 3, templates: Object.fromEntries(Object.entries(texts).map(([k, t]) => [k, t.value])) });
    toast('Message settings saved.');
  }, err));
  const missing = [!s.providers.sms ? 'text messages' : null, !s.providers.email ? 'email' : null].filter(Boolean);
  clear(el, pageHead('Customer messages', 'Customers hear from you when their order is in, ready, out for delivery or done.',
    h('a', { class: 'btn', href: '#/messages/outbox' }, 'Outbox'), h('a', { class: 'btn', href: '#/campaigns' }, 'Campaigns')),
  missing.length ? alertBox('warn', `The platform hasn’t set up ${missing.join(' or ')} yet, so those messages wait in the outbox as “not sent”. Ask the platform team.`) : null,
  h('div', { class: 'stack' },
    card('Channels', h('div', { class: 'stack' }, h('label', { class: 'check' }, sms, ' Text messages (SMS)'), h('label', { class: 'check' }, email, ' Email'),
      h('div', { class: 'muted small' }, 'A customer can be switched off either channel on their own page, and only gets messages if they have a phone number or email.'))),
    card('Messages', h('div', { class: 'stack' },
      h('div', { class: 'muted small' }, 'You can use: ', s.placeholders.map((p) => h('code', { style: { marginRight: '6px' } }, `{${p}}`))),
      rows, field('Send the reminder after this many days waiting', remindDays))),
    h('div', { class: 'row' }, err, save)));
}

function testModal(event) {
  const channel = select([{ value: 'sms', label: 'Text message' }, { value: 'email', label: 'Email' }], 'sms');
  const to = h('input', { value: app.user.phone || '', placeholder: 'Your phone or email' });
  channel.addEventListener('change', () => { to.value = channel.value === 'email' ? app.user.email : (app.user.phone || ''); });
  return formModal('Send yourself a test', [h('div', { class: 'grid k2' }, field('By', channel), field('To', to)),
    h('p', { class: 'muted small', style: { margin: 0 } }, 'It uses the saved wording, with made-up order details.')],
  async () => { const r = await api.post('/messages/test', { event, channel: channel.value, to: to.value }); toast(`Sent: ${r.text}`); }, { okLabel: 'Send' });
}

export async function outbox(_p, el) {
  const rows = await api.get('/messages/outbox');
  clear(el, h('div', { class: 'crumbs' }, h('a', { href: '#/messages' }, 'Customer messages'), ' / Outbox'),
    pageHead('Outbox', 'The last 50 messages. They usually go out within a minute.'),
    card(null, table([
      { label: 'When', render: (m) => app.f.dateTime(m.created_at) },
      { label: 'To', render: (m) => h('div', m.customer_name || '', h('div', { class: 'muted small' }, m.to)) },
      { label: 'By', render: (m) => (m.channel === 'sms' ? 'Text' : 'Email') },
      { label: 'Message', render: (m) => h('div', { class: 'small', style: { maxWidth: '460px' } }, m.subject ? h('b', m.subject, ' · ') : null, m.body) },
      { label: 'Status', render: (m) => h('div', badge(...SSTATUS[m.status]), m.error ? h('div', { class: 'muted small' }, m.error) : null) },
    ], rows, { empty: 'Nothing sent yet.' })));
}

// ---------------------------------------------------------------- campaigns

const AUD = { all: 'Everyone who agreed', inactive_30: 'Haven’t been in for 30 days', business: 'Business customers' };

export async function campaigns(_p, el) {
  const rows = await api.get('/campaigns');
  const reload = () => campaigns(_p, el);
  clear(el, pageHead('Campaigns', 'Offers and news, sent only to customers who agreed to hear from you. Each message has an unsubscribe link.',
    h('button', { class: 'primary', onclick: () => campaignForm(null).then((ok) => ok && reload()) }, 'New campaign')),
  card(null, table([
    { label: 'Name', render: (c) => h('b', c.name) },
    { label: 'By', render: (c) => (c.channel === 'sms' ? 'Text' : 'Email') },
    { label: 'To', render: (c) => AUD[c.audience] },
    { label: 'Status', render: (c) => (c.status === 'sent' ? h('span', badge('Sent', 'ok'), ` ${app.f.dateTime(c.sent_at)} to ${c.recipients}`) : badge('Draft', '')) },
    { label: '', render: (c) => (c.status === 'draft' ? h('button', { class: 'small primary', onclick: () => sendIt(c) }, 'Send') : '') },
  ], rows, { onRow: (c) => (c.status === 'draft' ? campaignForm(c).then((ok) => ok && reload()) : null), empty: 'No campaigns yet.' })));
  async function sendIt(c) {
    const n = (await api.get('/campaigns/audience', { audience: c.audience, channel: c.channel })).count;
    if (!n) { toast('Nobody in this group has agreed to these messages.', true); return; }
    if (!(await confirmBox(`Send “${c.name}” to ${n} customers?`, `It goes out by ${c.channel === 'sms' ? 'text message' : 'email'} within a few minutes. This can’t be undone.`, `Send to ${n}`))) return;
    try { await api.post(`/campaigns/${c.id}/send`); toast('Campaign queued.'); reload(); } catch (e) { toast(e.message, true); }
  }
}

function campaignForm(c) {
  const name = h('input', { value: c?.name || '', maxlength: 120, required: true });
  const channel = select([{ value: 'sms', label: 'Text message' }, { value: 'email', label: 'Email' }], c?.channel || 'sms');
  const audience = select(Object.entries(AUD).map(([value, label]) => ({ value, label })), c?.audience || 'all');
  const subject = h('input', { value: c?.subject || '', maxlength: 200 });
  const body = h('textarea', { rows: 5, maxlength: 1500 }, c?.body || 'Hi {first_name}, ');
  const count = h('div', { class: 'muted small' });
  const subjF = field('Subject', subject);
  const sync = async () => {
    subjF.hidden = channel.value !== 'email';
    const n = await api.get('/campaigns/audience', { audience: audience.value, channel: channel.value }).catch(() => ({ count: '?' }));
    count.textContent = `${n.count} customers will get it. {first_name} and {shop} are filled in for each.`;
  };
  channel.addEventListener('change', sync); audience.addEventListener('change', sync); sync();
  const data = () => ({ name: name.value, channel: channel.value, audience: audience.value, subject: subject.value || null, body: body.value });
  return formModal(c ? `Edit ${c.name}` : 'New campaign', [['Name', name, 'only you see this'],
    h('div', { class: 'grid k2' }, field('By', channel), field('To', audience)), subjF, ['Message', body], count],
  () => (c ? api.put(`/campaigns/${c.id}`, data()) : api.post('/campaigns', data())), { okLabel: 'Save draft' });
}

// ---------------------------------------------------------------- reviews

export async function reviews(_p, el) {
  const d = await api.get('/reviews');
  const reload = () => reviews(_p, el);
  const stars = (n) => h('span', { class: 'stars', 'aria-label': `${n} of 5 stars` }, '★'.repeat(n), h('span', { class: 'off' }, '★'.repeat(5 - n)));
  clear(el, pageHead('Reviews', d.average ? h('span', stars(Math.round(d.average)), ` ${app.f.num(d.average, 1)} from ${d.count} reviews` ) :
    'Customers can review an order from its tracking page once it’s complete.'),
  d.reviews.length ? h('div', { class: 'stack' }, d.reviews.map((r) => card(null, h('div', { class: 'stack', style: { gap: '6px' } },
    h('div', { class: 'row' }, stars(r.rating), h('b', r.author), h('span', { class: 'muted small' }, `${r.branch_name} · ${r.ticket} · ${app.f.date(r.created_at)}`),
      r.status !== 'published' ? badge(r.status === 'hidden' ? 'Hidden by the platform' : 'Reported', r.status === 'hidden' ? '' : 'warn') : null),
    r.comment ? h('div', r.comment) : h('div', { class: 'muted' }, 'No comment.'),
    r.reply ? h('div', { class: 'reply' }, h('b', 'Your reply: '), r.reply) : null,
    can('messages.manage') ? h('div', { class: 'row' },
      h('button', { class: 'small', onclick: () => replyModal(r).then((ok) => ok && reload()) }, r.reply ? 'Edit reply' : 'Reply'),
      r.status === 'published' ? h('button', { class: 'small ghost', onclick: () => reportModal(r).then((ok) => ok && reload()) }, 'Report to the platform') : null) : null))))
    : h('div', { class: 'empty card' }, 'No reviews yet.'));
}

function replyModal(r) {
  const t = h('textarea', { rows: 4, maxlength: 1000 }, r.reply || '');
  return formModal(`Reply to ${r.author}`, [['Your reply', t, 'shown publicly under the review']], () => api.put(`/reviews/${r.id}/reply`, { reply: t.value || null }));
}

function reportModal(r) {
  const t = h('textarea', { rows: 3, maxlength: 300, required: true });
  return formModal('Report this review', [h('p', { style: { margin: 0 } }, 'The platform team looks at it and may hide it, for example if it’s abusive, about another shop, or shares someone’s personal details. Bad reviews alone aren’t removed.'),
    ['Why', t]], () => api.post(`/reviews/${r.id}/report`, { reason: t.value }), { okLabel: 'Report' });
}
