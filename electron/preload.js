'use strict';
// Exposes a small, fixed API to the POS page. No Node access reaches the page.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('aasDesktop', {
  isDesktop: true,
  print: (opts) => ipcRenderer.invoke('aas:print', opts),
  promptSync: (message, defaultValue) => ipcRenderer.sendSync('aas:prompt', message, defaultValue),
  getPrinterSettings: () => ipcRenderer.invoke('aas:printer-settings:get'),
  savePrinterSettings: (s) => ipcRenderer.invoke('aas:printer-settings:save', s),
  onOpenPrinterSettings: (fn) => ipcRenderer.on('aas:open-printer-settings', () => fn())
});
