const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const payload = '<img src=x onerror=alert(1)>';

function adminPage(file, responses) {
  const elements = new Map();
  const created = [];
  const document = {
    querySelector() { return null; },
    addEventListener() {},
    // Toast notifikasi dibuat dinamis via createElement + document.body.
    createElement(tag) {
      const el = { tagName: tag, className: '', textContent: '', remove() {}, appendChild() {}, classList: { add() {}, remove() {} } };
      created.push(el);
      return el;
    },
    body: { appendChild() {} },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, { value: '', innerHTML: '', textContent: '', disabled: false, files: [], style: {}, classList: { add() {}, remove() {} }, addEventListener(type, fn) { (this._listeners ||= {})[type] = fn; }, appendChild() {}, querySelector() { return { value: '', textContent: '', innerHTML: '', disabled: false, files: [], style: {}, classList: { add() {}, remove() {} }, addEventListener() {}, setAttribute() {} }; }, querySelectorAll() { return []; } });
      return elements.get(id);
    },
  };
  const context = vm.createContext({ document, Date, console, setTimeout, localStorage: { getItem() { return 'test'; } }, fetch: async url => ({ ok: true, status: 200, json: async () => ({ success: true, data: responses(url) }) }) });
  context.window = context;
  // Toast + URL-sync memakai timer/URLSearchParams; vm context minim harus punya
  // global yang sama agar inline script berjalan seperti di browser.
  context.setTimeout = setTimeout;
  context.clearTimeout = clearTimeout;
  context.URLSearchParams = URLSearchParams;
  vm.runInContext(readFileSync(join(__dirname, '../app/static/js/admin.js'), 'utf8'), context);
  // admin_events.html loads the shared Excel-import controller before its inline
  // script, so the harness must do the same for the inline init to resolve.
  vm.runInContext(readFileSync(join(__dirname, '../app/static/js/team_import.js'), 'utf8'), context);
  const source = readFileSync(join(__dirname, '../app/templates/pages', file), 'utf8').match(/<script>([\s\S]*?)<\/script>/)[1];
  vm.runInContext(source, context);
  return { context, elements, created };
}

test('public supporter names and payment text are escaped before rendering admin transactions', async () => {
  // Backend /admin/payments membalut rows dalam envelope {items, page, ...};
  // harness harus meniru bentuk response asli (bukan array polos).
  const { context, elements } = adminPage('admin_transactions.html', url => url.endsWith('/events') ? [{ id: 'event', name: payload }] : { items: [{ id: 'payment', event_name: payload, team_name: payload, package: payload, supporter_name: payload, supporter_phone: payload, status: 'PENDING', amount: 1000, votes: 1 }], page: 1, per_page: 50, total: 1, total_pages: 1 });
  await context.loadTransactions();
  const html = elements.get('transactions-body').innerHTML;
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.ok(!html.includes(payload));
  assert.ok(!elements.get('filter-event').innerHTML.includes(payload));
});

test('transactions pagination renders page meta and carries active filters', async () => {
  const requested = [];
  const { context, elements } = adminPage('admin_transactions.html', url => {
    requested.push(url);
    if (url.endsWith('/events')) return [];
    return { items: [{ id: 'payment', event_name: 'E', team_name: 'T', package: 'p', supporter_name: 'S', supporter_phone: '1', status: 'PENDING', amount: 1000, votes: 1 }], page: 2, per_page: 50, total: 120, total_pages: 3 };
  });
  await context.loadTransactions();
  const fetched = requested.find(u => u.includes('/admin/payments'));
  assert.ok(fetched.includes('page=1'));
  // Tombol "Berikutnya" harus memuat halaman berikutnya dengan filter tetap aktif.
  elements.get('btn-next-page')._listeners.click();
  await new Promise(resolve => setTimeout(resolve, 10));
  const next = requested.filter(u => u.includes('/admin/payments')).pop();
  assert.ok(next.includes('page=2'));
  assert.equal(elements.get('page-info').textContent, 'Halaman 2 dari 3 (120 transaksi)');
  assert.equal(elements.get('btn-prev-page').disabled, false);
  assert.equal(elements.get('btn-next-page').disabled, false);
});

test('participants pagination renders page meta and keeps the event filter', async () => {
  const requested = [];
  const { context, elements } = adminPage('admin_participants.html', url => {
    requested.push(url);
    if (url.endsWith('/admin/events')) return [{ id: 'event', name: 'Event' }];
    return { items: [{ id: 'team', name: 'Tim', event_name: 'Event', education_level: 'sma-smk-ma', event_id: 'event', school: 'SMA' }], page: 2, per_page: 50, total: 60, total_pages: 2 };
  });
  await context.loadParticipants();
  const fetched = requested.find(u => u.includes('/admin/teams'));
  assert.ok(fetched.includes('page=1'));
  elements.get('participants-next-page')._listeners.click();
  await new Promise(resolve => setTimeout(resolve, 10));
  const next = requested.filter(u => u.includes('/admin/teams')).pop();
  assert.ok(next.includes('page=2'));
  assert.equal(elements.get('participants-page-info').textContent, 'Halaman 2 dari 2 (60 peserta)');
  // Halaman 2 adalah halaman terakhir: prev aktif, next nonaktif.
  assert.equal(elements.get('participants-prev-page').disabled, false);
  assert.equal(elements.get('participants-next-page').disabled, true);
});

test('resolving a payment shows a success toast', async () => {
  const { context, created } = adminPage('admin_transactions.html', url => url.endsWith('/events') ? [] : { items: [], page: 1, total: 0, total_pages: 0 });
  context.prompt = () => 'alasan';
  await context.resolvePayment('pay1', 'confirm_paid');
  const toast = created.find(el => el.className.includes('bg-green-600'));
  assert.ok(toast, 'toast sukses harus dibuat');
  assert.ok(toast.textContent.includes('pay1'));
});

test('audit entries render untrusted actors, details and identifiers as text', async () => {
  const { context, elements } = adminPage('admin_audit_logs.html', () => ({ items: [{ actor_name: payload, action: payload, entity_type: payload, entity_id: payload, detail: { name: payload }, ip_address: payload }] }));
  await context.loadAuditLogs();
  const html = elements.get('audit-logs-list').innerHTML;
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.ok(!html.includes(payload));
});

test('event names are text and quoted identifiers remain one JavaScript argument', async () => {
  const id = '\");globalThis.injected=true;//';
  const { context, elements } = adminPage('admin_events.html', () => [{ id, name: payload, status: 'DRAFT' }]);
  await context.loadEvents();
  const html = elements.get('events-body').innerHTML;
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
  assert.ok(!html.includes(payload));
  const attribute = html.match(/onclick="([^"]*)"/)[1];
  const handler = attribute.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
  let selected;
  context.editEvent = value => { selected = value; };
  vm.runInContext(handler, context);
  assert.equal(selected, id);
  assert.equal(context.injected, undefined);
});
