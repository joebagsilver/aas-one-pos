import test from 'node:test';
import assert from 'node:assert/strict';
import { receipt, report, testSlip, visibleLines, row, wrap, peso, ascii, drawerKick } from '../escpos.mjs';

const long = {
  ticketNo: 'SO-20261217-0042', receiptNo: 'SER-20261217-ABCDEF123456', foodReceiptNo: 'FNB-20261217-XYZ',
  date: 'Dec 17, 2026, 3:45 PM', customerName: 'Maria Concepcion Dela Cruz-Santiago Jr.', plate: 'NBC 1234',
  model: 'Toyota Land Cruiser Prado', color: 'Pearl White Metallic', vehicleType: 'SUV / Pick-up', cashier: 'Cashier One',
  items: [{ name: 'Premium Wash with Hand Wax, Tyre Black and Interior Vacuum (Large)', amount: 1250 }, { name: 'Engine wash', amount: 300.5 }],
  food: [{ name: 'Iced Spanish Latte Grande', qty: 2, amount: 260 }],
  total: 1810.5, payment: 'GCash', reference: '1234567890123456789012345678901234567890', received: null, change: null
};

for (const mm of [58, 80]) {
  test(`no printed line is wider than ${mm}mm paper`, () => {
    const cols = mm === 58 ? 32 : 48;
    for (const job of [receipt(long, { paperMm: mm }), receipt({ ...long, reprint: true }, { paperMm: mm, drawer: true }), testSlip({ printer: 'AAS Receipt (USB, a very long name here)', via: 'usb' }, { paperMm: mm })]) {
      for (const l of visibleLines(job)) assert.ok(l.cols <= cols, `${l.cols} cols > ${cols}: "${l.text}"`);
    }
  });
}

test('58mm receipt keeps every amount and the total', () => {
  const text = visibleLines(receipt(long)).map(l => l.text).join('\n');
  for (const s of ['P1,250.00', 'P300.50', 'P260.00', 'P1,810.50', 'SO-20261217-0042', 'NBC 1234', '#AASPremiumWash', 'GCash']) assert.ok(text.includes(s), s);
  assert.ok(!/detailer/i.test(text), 'detailer names never print');
});

test('reprint is marked, original is not', () => {
  assert.ok(visibleLines(receipt({ ...long, reprint: true })).some(l => l.text.includes('REPRINT')));
  assert.ok(!visibleLines(receipt(long)).some(l => l.text.includes('REPRINT')));
});

test('drawer kick only when asked', () => {
  assert.ok(receipt(long, { drawer: true }).includes(drawerKick('all')));
  assert.ok(!receipt(long).includes('\x1bp'));
  assert.equal(drawerKick('off'), '');
});

test('helpers', () => {
  assert.equal(peso(1234567.891), 'P1,234,567.89');
  assert.equal(peso(-5), '-P5.00');
  assert.equal(peso(0.1 + 0.2), 'P0.30');
  assert.equal(ascii('₱100 – Ñiño × 2'), 'P100 - Nino x 2');
  assert.equal(row('TOTAL', 'P1.00', 32).length, 33);
  assert.deepEqual(wrap('abcdefghij', 4), ['abcd', 'efgh', 'ij']);
});

test('sales report fits 58mm and 80mm paper and keeps every figure', () => {
  const doc = { title: 'DAILY SALES REPORT', subtitle: 'Thursday, December 17, 2026 - printed by Owner',
    lines: [{ head: 'SUMMARY' }, { row: ['Gross sales', 'P12,345.50'], bold: true }, { row: ['Voided (2)', '-P800.00'] },
      { rule: '=' }, { row: ['NET SALES', 'P11,545.50'], bold: true }, { rule: '-' },
      { row: ['SER-20261217-ABCDEF123456 Maria Concepcion Dela Cruz GCash', 'P1,250.00'] }, { text: 'End of report', center: true },
      null, 'junk', { rule: 'x' }] };
  for (const mm of [58, 80]) {
    const job = report(doc, { paperMm: mm });
    for (const l of visibleLines(job)) assert.ok(l.cols <= (mm === 58 ? 32 : 48), `${l.cols}: "${l.text}"`);
    const text = visibleLines(job).map(l => l.text).join('\n');
    for (const s of ['AESTHETIC AUTO SPA', 'DAILY SALES REPORT', 'P12,345.50', '-P800.00', 'P11,545.50', 'P1,250.00', 'End of report']) assert.ok(text.includes(s), s);
  }
  assert.ok(report({}).length > 0, 'empty report still prints a header');
});
