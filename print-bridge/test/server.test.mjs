import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

process.env.AAS_BRIDGE_HOME = fs.mkdtempSync(path.join(os.tmpdir(), 'aas-bridge-test-'));
const srv = await import('../server.mjs');
const { choose } = await import('../transports.mjs');

function fake({ fail = 0, delay = 0, printers } = {}) {
  const jobs = [];
  const list = printers || [{ id: 'cups:AAS_Receipt', type: 'cups', name: 'AAS_Receipt', label: 'AAS Receipt', receipt: true, online: true, detail: 'USB connected' }];
  return { jobs, listPrinters: async () => list, choose,
    send: async (p, data) => { await new Promise(r => setTimeout(r, delay)); if (fail-- > 0) throw new Error('paper out'); jobs.push({ p: p.id, data }); } };
}
const r = (k) => ({ key: k, ticketNo: 'SO-1', receiptNo: k, total: 100, items: [{ name: 'Wash', amount: 100 }], payment: 'Cash' });

test('same receipt key prints once; reprint prints again', async () => {
  const t = fake(); srv._setTransport(t);
  assert.equal((await srv.printReceipt(r('K1'))).ok, true);
  const again = await srv.printReceipt(r('K1'));
  assert.equal(again.duplicate, true);
  assert.equal(t.jobs.length, 1);
  await srv.printReceipt({ ...r('K1'), reprint: true });
  assert.equal(t.jobs.length, 2);
});

test('double tap while printing = one receipt', async () => {
  const t = fake({ delay: 50 }); srv._setTransport(t);
  const [a, b] = await Promise.all([srv.printReceipt(r('K2')), srv.printReceipt(r('K2'))]);
  assert.equal(t.jobs.length, 1);
  assert.ok(a.ok && b.ok && (a.duplicate || b.duplicate));
});

test('failed print is not remembered, so retry prints', async () => {
  const t = fake({ fail: 1, printers: [{ id: 'cups:Q', type: 'cups', name: 'Q', label: 'Q', receipt: true, online: true }] }); srv._setTransport(t);
  await assert.rejects(srv.printReceipt(r('K3')), /paper out/);
  assert.equal(srv.health().lastError, 'paper out');
  assert.equal((await srv.printReceipt(r('K3'))).ok, true);
  assert.equal(t.jobs.length, 1);
  assert.equal(srv.health().lastError, '');
});

test('auto mode falls back from USB to Bluetooth', async () => {
  const t = fake({ fail: 1, printers: [
    { id: 'cups:AAS_Receipt', type: 'cups', name: 'AAS_Receipt', label: 'USB', receipt: true, online: true },
    { id: 'serial:/dev/cu.Printer001', type: 'serial', name: '/dev/cu.Printer001', label: 'BT', receipt: true, online: true }] });
  srv._setTransport(t);
  const out = await srv.printReceipt(r('K4'));
  assert.equal(out.via, 'BT');
});

test('choose: USB first, Bluetooth when USB unplugged, saved choice wins', () => {
  const usb = { id: 'cups:A', type: 'cups', receipt: true, online: true }, bt = { id: 'serial:B', type: 'serial', receipt: true, online: true };
  const office = { id: 'cups:EPSON', type: 'cups', receipt: false, online: true };
  assert.equal(choose([office, bt, usb], 'auto').id, 'cups:A');
  assert.equal(choose([office, bt, { ...usb, online: false }], 'auto').id, 'serial:B');
  assert.equal(choose([office, bt, usb], 'cups:EPSON').id, 'cups:EPSON');
  assert.equal(choose([office], 'auto'), null);
});

test('HTTP: origin allow-list, health, and test-print not triggerable cross-site', async () => {
  srv._setTransport(fake());
  const server = srv.start(0);
  await new Promise(r => server.once('listening', r));
  const base = 'http://127.0.0.1:' + server.address().port;
  try {
    const h = await fetch(base + '/health', { headers: { Origin: 'https://joebagsilver.github.io' } });
    assert.equal(h.headers.get('access-control-allow-origin'), 'https://joebagsilver.github.io');
    assert.equal((await h.json()).ok, true);
    assert.equal((await fetch(base + '/health', { headers: { Origin: 'https://evil.example' } })).status, 403);
    const rw = await fetch(base + '/print-receipt', { method: 'OPTIONS', headers: { Origin: 'https://aas-one-pos-v2-production.up.railway.app' } });
    assert.equal(rw.headers.get('access-control-allow-origin'), 'https://aas-one-pos-v2-production.up.railway.app');
    assert.equal((await fetch(base + '/test-print', { headers: { 'Sec-Fetch-Site': 'cross-site' } })).status, 404);
    const p = await fetch(base + '/print-receipt', { method: 'POST', headers: { Origin: 'app://pos', 'Content-Type': 'application/json' }, body: JSON.stringify(r('K5')) });
    assert.equal((await p.json()).ok, true);
  } finally { server.close(); }
});
