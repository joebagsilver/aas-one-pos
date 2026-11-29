'use strict';
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('aasPrompt', {
  init: () => ipcRenderer.invoke('aas:prompt:init'),
  done: (value) => ipcRenderer.send('aas:prompt:done', value)
});
