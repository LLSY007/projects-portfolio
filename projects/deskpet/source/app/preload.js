'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('pet', {
  onInit: (handler) => ipcRenderer.on('pet:init', (_event, payload) => handler(payload)),
  onPose: (handler) => ipcRenderer.on('pet:pose', (_event, payload) => handler(payload)),
  onBubble: (handler) => ipcRenderer.on('pet:bubble', (_event, payload) => handler(payload)),
  onScale: (handler) => ipcRenderer.on('pet:scale', (_event, payload) => handler(payload)),
  ready: () => ipcRenderer.send('pet:ready'),
  menu: () => ipcRenderer.send('pet:menu'),
  tap: () => ipcRenderer.send('pet:tap'),
  hover: (value) => ipcRenderer.send('pet:hover', value),
  figRect: (rect) => ipcRenderer.send('pet:figrect', rect),
  dragStart: () => ipcRenderer.send('drag:start'),
  dragMove: () => ipcRenderer.send('drag:move'),
  dragEnd: () => ipcRenderer.send('drag:end'),
});
