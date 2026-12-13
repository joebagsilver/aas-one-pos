/**
 * AAS POS · Sheet copy receiver (blueprint option A).
 *
 * Add this file to the EXISTING Apps Script project (same Sheet), then:
 * 1. Project Settings → Script Properties → add MIRROR_SECRET = a long random text.
 *    Put the same text in Railway as SHEETS_SECRET.
 * 2. In Code.gs doPost, right after `const body = JSON.parse(contents);` add:
 *      if (body.action === 'mirrorRows') return mirrorRows(body);
 *    and in the size check allow mirror batches (they are up to ~150 KB):
 *      if (contents.length > 200000 && !['attachPaymentProof','mirrorRows'].includes(body.action)) ...
 * 3. Deploy → Manage deployments → edit → New version. Put the /exec URL in Railway as SHEETS_RECEIVER_URL.
 *
 * Rows are skipped when their Event ID (column A) is already in the tab, so a retried batch never
 * duplicates a line. Ledger tabs keep the same 12 columns, so the old Apps Script still recognises
 * every row if the POS is ever pointed back to it.
 */
const MIRROR_TABS = ['Auto Spa Sales','F&B Sales','Chemical Mixing & Releases','Wash Completions','Voids',
  'Payment Proofs','Menu','MenuChanges'];

function mirrorRows(body) {
  const secret = PropertiesService.getScriptProperties().getProperty('MIRROR_SECRET');
  if (!secret || typeof body.secret !== 'string' || !equalText(body.secret, secret)) {
    return ContentService.createTextOutput(JSON.stringify({ok:false,error:'Not allowed.'}))
      .setMimeType(ContentService.MimeType.JSON);
  }
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const spreadsheet = book();
    let written = 0;
    for (const row of body.rows || []) {
      if (!MIRROR_TABS.includes(row.tab) || !Array.isArray(row.values)) continue;
      const sheet = spreadsheet.getSheetByName(row.tab);
      if (!sheet) continue;
      if (row.tab === 'MenuChanges') {
        sheet.appendRow(row.values); written++; continue;   // no ID column; server sends each once
      }
      const firstData = row.tab === 'Menu' ? 3 : 2;
      const last = sheet.getLastRow();
      const seen = last >= firstData && sheet.getRange(firstData,1,last-firstData+1,1)
        .createTextFinder(String(row.key)).matchEntireCell(true).findNext();
      if (seen) continue;
      const values = row.values.slice();
      if (LEDGERS && Object.values(LEDGERS).includes(row.tab)) {
        values[1] = new Date(values[1]);                    // Received at, as a date like before
      }
      if (row.tab === 'Payment Proofs') values[1] = new Date(values[1]);
      sheet.appendRow(values);
      if (row.tab === 'Menu') {
        const current = spreadsheet.getRangeByName('MenuVersion');
        if (Number(values[0]) > Number(current.getValue())) current.setValue(Number(values[0]));
      }
      written++;
    }
    SpreadsheetApp.flush();
    return ContentService.createTextOutput(JSON.stringify({ok:true,written}))
      .setMimeType(ContentService.MimeType.JSON);
  } finally { lock.releaseLock(); }
}
