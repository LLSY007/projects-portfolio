'use strict';

const { app, BrowserWindow, Menu, Tray, nativeImage, screen, ipcMain } = require('electron');
const path = require('node:path');
const { spawn } = require('node:child_process');
const fs = require('node:fs');

const WIN_W = 320;
const WIN_H = 300;
const FIG_H = 260;
// 透明窗口比"宠物占地"大一圈，放大时不至于把头顶裁掉
const PAD_L = 20;
const PAD_T = 90;
const PAD_B = 44;
const WIN_OUT_W = WIN_W + PAD_L * 2;
const WIN_OUT_H = WIN_H + PAD_T + PAD_B;
const TICK_MS = 70;
const FLOOR_SPEED = 1.0;
const EDGE_SPEED = 0.9;
const SCREEN_SPEED = 1.4;
const MAX_RECTS = 40;

const ALL_CHARACTERS = [
  { id: 1, name: '一号' },
  { id: 2, name: '二号' },
  { id: 3, name: '三号' },
  { id: 4, name: '四号' },
  { id: 5, name: '五号' },
  { id: 6, name: '六号' },
  { id: 7, name: '七号' },
  { id: 8, name: '八号' },
  { id: 9, name: '九号' },
  { id: 10, name: '十号' },
];

// 用哪几只在 pets.json 里配置：{"ids":[1,2,3]}，改完重启程序即可换人
function loadCharacters() {
  const fallback = ['1', '2', '3'].map(Number);
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(__dirname, 'pets.json'), 'utf8'));
    const ids = Array.isArray(cfg.ids) && cfg.ids.length ? cfg.ids.map(Number) : fallback;
    const picked = ALL_CHARACTERS.filter((item) => ids.includes(item.id));
    return picked.length ? picked : ALL_CHARACTERS.filter((item) => fallback.includes(item.id));
  } catch {
    return ALL_CHARACTERS.filter((item) => fallback.includes(item.id));
  }
}

const characters = loadCharacters();

const pets = [];
let tray = null;
let helper = null;
let rects = [];
let helperHealthy = false;
let isQuitting = false;
let logTimer = 0;
const drags = new Map();

const root = path.join(__dirname, '..');

// 十只宠物同源，限制渲染进程数量让它们共享进程，内存能从 1.2G 降到几百兆
app.commandLine.appendSwitch('renderer-process-limit', '3');
app.commandLine.appendSwitch('process-per-site');

function log(message) {
  try {
    fs.appendFileSync(path.join(root, 'debug.log'), `${new Date().toISOString()} ${message}\n`);
  } catch {}
}

function send(pet, channel, payload) {
  if (pet.win && !pet.win.isDestroyed()) pet.win.webContents.send(channel, payload);
}

function setScale(pet, scale) {
  pet.scale = scale;
  send(pet, 'pet:scale', scale);
}

function place(pet) {
  if (!pet.win || pet.win.isDestroyed()) return;
  const x = Math.round(pet.x) - PAD_L;
  const y = Math.round(pet.y) - PAD_T;
  // 像素没变就不动窗口，省掉大量合成开销
  if (pet.bx === x && pet.by === y) return;
  pet.bx = x;
  pet.by = y;
  pet.win.setBounds({ x, y, width: WIN_OUT_W, height: WIN_OUT_H }, false);
}

function floorArea(pet) {
  return screen.getDisplayNearestPoint({ x: Math.round(pet.x + WIN_W / 2), y: Math.round(pet.y + WIN_H / 2) }).workArea;
}

function floorTop(pet) {
  const area = floorArea(pet);
  return area.y + area.height - WIN_H;
}

function footY(pet) {
  return pet.y + WIN_H;
}

// 用屏幕鼠标坐标判断是否停在“人身上”，比透明窗口的 mouseenter 稳
function updateHover(pet) {
  if (!pet.win || pet.win.isDestroyed()) return;
  const rect = pet.figureRect;
  let inside = false;
  if (rect && !pet.hidden && pet.win.isVisible()) {
    const cursor = screen.getCursorScreenPoint();
    inside = cursor.x >= pet.x + rect.x && cursor.x <= pet.x + rect.x + rect.w
      && cursor.y >= pet.y + rect.y && cursor.y <= pet.y + rect.y + rect.h;
  }
  if (inside !== pet.hover) {
    pet.hover = inside;
    pet.win.setIgnoreMouseEvents(!inside, { forward: true });
    if (inside) pet.pauseUntil = 0;
  }
}

/* ---------------- 窗口矩形采集 ---------------- */
function startWindowWatcher() {
  const script = path.join(__dirname, 'win-env.ps1');
  const shellCandidates = [
    'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe',
    'C:\\Program Files\\PowerShell\\7\\pwsh.exe',
    'powershell.exe',
    'pwsh.exe',
  ];
  const shell = shellCandidates.find((item) => item.includes('\\') ? fs.existsSync(item) : false) || 'powershell.exe';
  let child = null;
  try {
    child = spawn(shell, ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script, String(process.pid)], {
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
  } catch {
    child = null;
  }
  if (!child) { helperHealthy = false; return; }
  helper = child;
  child.on('error', () => {
    helperHealthy = false;
    helper = null;
  });
  helper.stdout.on('data', (chunk) => {
    if (!helperHealthy) log(`watcher alive (${shell})`);
    helperHealthy = true;
    const text = chunk.toString('utf8');
    for (const line of text.split(/\r?\n/)) {
      if (!line.startsWith('R|')) continue;
      const parts = line.slice(2).split('|');
      if (parts.length < 5) continue;
      const [hwnd, x, y, w, h] = parts;
      const rect = { hwnd, x: Number(x), y: Number(y), w: Number(w), h: Number(h), touched: Date.now() };
      if (!Number.isFinite(rect.x) || !Number.isFinite(rect.y)) continue;
      if (rect.w < 200 || rect.h < 120) continue;
      const index = rects.findIndex((item) => item.hwnd === hwnd);
      if (index >= 0) rects[index] = rect;
      else if (rects.length < MAX_RECTS) rects.push(rect);
    }
    const alive = Date.now() - 1800;
    rects = rects.filter((item) => item.touched > alive);
    if (!logTimer || Date.now() - logTimer > 8000) {
      logTimer = Date.now();
      log(`rects=${rects.length}`);
    }
  });
  helper.stderr.on('data', () => {});
  helper.on('error', () => { helperHealthy = false; });
  helper.on('exit', () => {
    helperHealthy = false;
    helper = null;
    if (!isQuitting) setTimeout(() => { if (!isQuitting) startWindowWatcher(); }, 4000);
  });
}

function liveRects() {
  if (!helperHealthy) return [];
  const scale = screen.getPrimaryDisplay().scaleFactor || 1;
  return rects.map((rect) => ({
    hwnd: rect.hwnd,
    x: Math.round(rect.x / scale),
    y: Math.round(rect.y / scale),
    w: Math.round(rect.w / scale),
    h: Math.round(rect.h / scale),
  }));
}

/* ---------------- 屏幕四边框爬行 ---------------- */
const RING_ORDER = ['bottom', 'right', 'top', 'left'];

function ringSideNext(side, step) {
  const i = RING_ORDER.indexOf(side);
  const n = (i + step + RING_ORDER.length) % RING_ORDER.length;
  return RING_ORDER[n];
}

function ringArea(pet) {
  return screen.getDisplayNearestPoint({
    x: Math.round(pet.x + WIN_W / 2),
    y: Math.round(pet.y + WIN_H / 2),
  }).workArea;
}

function ringDims(pet) {
  return {
    dw: Math.max(30, pet.figW || 150),
    dh: Math.max(30, pet.figH || 190),
  };
}

function ringLength(side, pet, area) {
  const { dw, dh } = ringDims(pet);
  if (side === 'bottom' || side === 'top') return Math.max(60, area.width - dw);
  return Math.max(60, area.height - dh);
}

function ringPose(side) {
  if (side === 'left' || side === 'right') return { pose: 'climb', rot: 0, edge: side };
  return { pose: 'crawl', rot: 0, edge: side };
}

// pos：沿该边的起点（底边=左、右边=下、顶边=右、左边=上）算起的像素
function ringPoint(side, pos, pet, area) {
  const { dw, dh } = ringDims(pet);
  const bottom = area.y + area.height;
  switch (side) {
    case 'right':
      return { x: area.x + area.width - WIN_W, y: bottom - WIN_H - pos };
    case 'top':
      return { x: area.x + area.width - (WIN_W + dw) / 2 - pos, y: area.y };
    case 'left':
      return { x: area.x, y: area.y + dh + pos - WIN_H };
    default:
      return { x: area.x - (WIN_W - dw) / 2 + pos, y: bottom - WIN_H };
  }
}

function startRing(pet, area) {
  if (pet.screenEdge) return;
  const { dw } = ringDims(pet);
  const pos = Math.max(0, Math.min(ringLength('bottom', pet, area), pet.x - area.x + (WIN_W - dw) / 2));
  pet.screenEdge = { side: 'bottom', pos };
}

function sendRingPose(pet) {
  const info = ringPose(pet.screenEdge.side);
  send(pet, 'pet:pose', { pose: info.pose, dir: pet.dir, rot: info.rot, edge: info.edge });
}

function stepRing(pet) {
  const area = ringArea(pet);
  startRing(pet, area);
  const edge = pet.screenEdge;
  const len = ringLength(edge.side, pet, area);
  if (edge.pos > len) edge.pos = len;
  // 鼠标停在身上就原地不动，方便点它（否则边爬边跑点不中）
  const speed = pet.hover ? 0 : SCREEN_SPEED;
  if (speed > 0) edge.pos += speed * pet.dir;

  if (edge.pos >= len) {
    edge.pos -= len;
    edge.side = ringSideNext(edge.side, 1);
    sendRingPose(pet);
  } else if (edge.pos <= 0) {
    edge.pos += len;
    edge.side = ringSideNext(edge.side, -1);
    sendRingPose(pet);
  }

  const point = ringPoint(edge.side, edge.pos, pet, area);
  pet.x = point.x;
  pet.y = point.y;
  place(pet);

  if (!pet.lastRingLog || Date.now() - pet.lastRingLog > 9000) {
    pet.lastRingLog = Date.now();
    log(`${pet.character.name} ${edge.side} pos=${Math.round(edge.pos)} x=${Math.round(point.x)} y=${Math.round(point.y)}`);
  }
}

/* ---------------- 主循环 ---------------- */
function tickPet(pet) {
  if (!pet.win || pet.win.isDestroyed()) return;
  const now = Date.now();

  if (pet.mode === 'drag') return;

  updateHover(pet);

  if (pet.mode === 'act') {
    if (now < pet.actUntil) return;
    if (pet.surface) {
      pet.mode = 'edge';
      send(pet, 'pet:pose', { pose: pet.surface.kind === 'top' ? 'crawl' : 'climb', dir: pet.dir, rot: 0, edge: 'bottom' });
    } else {
      pet.mode = 'ring';
      sendRingPose(pet);
    }
    return;
  }

  if (pet.mode === 'fall') {
    pet.vy += 8;
    pet.y += pet.vy;
    const stop = floorTop(pet);
    if (pet.y >= stop) {
      pet.y = stop;
      pet.vy = 0;
      pet.mode = 'idle';
      pet.surface = null;
      pet.screenEdge = null;
      pet.anchorX = pet.x;
      place(pet);
      send(pet, 'pet:pose', { pose: 'idle', dir: pet.dir, rot: 0, edge: 'bottom' });
      send(pet, 'pet:bubble', { text: '哎哟…' });
      return;
    }
    place(pet);
    return;
  }

  if (pet.mode === 'edge' && pet.surface) {
    const target = liveRects().find((rect) => rect.hwnd === pet.surface.hwnd);
    if (!target) {
      pet.mode = 'fall';
      pet.surface = null;
      pet.vy = 1.5;
      send(pet, 'pet:pose', { pose: 'fall', dir: pet.dir, rot: -12 });
      send(pet, 'pet:bubble', { text: '窗没了，我掉下来啦' });
      return;
    }
    if (pet.surface.kind === 'top') {
      pet.x += EDGE_SPEED * pet.dir;
      const leftLimit = target.x - WIN_W * 0.28;
      const rightLimit = target.x + target.w - WIN_W * 0.72;
      if (pet.x < leftLimit) { pet.x = leftLimit; pet.dir = 1; send(pet, 'pet:pose', { pose: 'crawl', dir: pet.dir, rot: 0 }); }
      if (pet.x > rightLimit) { pet.x = rightLimit; pet.dir = -1; send(pet, 'pet:pose', { pose: 'crawl', dir: pet.dir, rot: 0 }); }
      pet.y = target.y - WIN_H;
    } else {
      pet.y += EDGE_SPEED * pet.dir;
      const topLimit = target.y - WIN_H * 0.30;
      const bottomLimit = target.y + target.h - WIN_H * 0.70;
      if (pet.y < topLimit) { pet.y = topLimit; pet.dir = 1; }
      if (pet.y > bottomLimit) { pet.y = bottomLimit; pet.dir = -1; }
      pet.x = pet.surface.kind === 'left' ? target.x - WIN_W * 0.50 : target.x + target.w - WIN_W * 0.50;
      send(pet, 'pet:pose', { pose: 'climb', dir: pet.dir, rot: 0 });
    }
    place(pet);
    return;
  }

  // 平常就在屏幕四边框上爬（底边→右边→顶边→左边，能绕一圈）
  if (now < pet.pauseUntil) {
    if (pet.mode !== 'idle') {
      pet.mode = 'idle';
      sendRingPose(pet);
    }
    return;
  }

  if (pet.mode !== 'ring') {
    pet.mode = 'ring';
    sendRingPose(pet);
  }
  stepRing(pet);

  if (Math.random() < 0.02) {
    pet.pauseUntil = now + 1400 + Math.random() * 2600;
  }
}

/* ---------------- 交互 ---------------- */
function action(pet, kind) {
  if (kind === 'hide') { pet.win.hide(); pet.hidden = true; return; }
  if (kind === 'rest') {
    pet.mode = 'act';
    pet.actUntil = Date.now() + 9000;
    send(pet, 'pet:pose', { pose: 'rest', dir: pet.dir, rot: 0 });
    send(pet, 'pet:bubble', { text: '原地歇一会儿' });
    return;
  }
  const map = {
    dad: { text: '爸爸！', ms: 6500 },
    wrong: { text: '我错了…', ms: 5200 },
    greet: { text: '爸爸你好！', ms: 4200 },
    pat: { text: '嘿嘿…', ms: 3200 },
  };
  const cfg = map[kind];
  if (!cfg) return;
  pet.mode = 'act';
  pet.actUntil = Date.now() + cfg.ms;
  send(pet, 'pet:pose', { pose: kind === 'greet' ? 'greet' : 'kneel', dir: pet.dir, rot: 0 });
  send(pet, 'pet:bubble', { text: cfg.text });
}

function buildMenu(pet) {
  const sizeItem = (label, value) => ({
    label,
    type: 'radio',
    checked: Math.abs(pet.scale - value) < 0.02,
    click: () => setScale(pet, value),
  });
  return Menu.buildFromTemplate([
    { label: `🙇 叫爸爸`, click: () => action(pet, 'dad') },
    { label: `😖 我错了`, click: () => action(pet, 'wrong') },
    { label: `👋 打招呼`, click: () => action(pet, 'greet') },
    { label: `🤚 摸摸头`, click: () => action(pet, 'pat') },
    { label: `🧘 原地休息`, click: () => action(pet, 'rest') },
    { type: 'separator' },
    {
      label: '📏 大小',
      submenu: [
        sizeItem('小（0.6 倍）', 0.6),
        sizeItem('中（0.78 倍）', 0.78),
        sizeItem('默认（1 倍）', 1.0),
        sizeItem('大（1.25 倍）', 1.25),
      ],
    },
    { type: 'separator' },
    { label: '🪟 贴到上面的窗口', click: () => attachNearest(pet) },
    { label: '🧹 回屏幕边', click: () => {
      pet.mode = 'idle';
      pet.surface = null;
      pet.screenEdge = null;
      const area = ringArea(pet);
      pet.y = area.y + area.height - WIN_H;
      place(pet);
      send(pet, 'pet:pose', { pose: 'idle', dir: pet.dir, rot: 0, edge: 'bottom' });
    } },
    { type: 'separator' },
    { label: '🙈 隐藏这一只', click: () => { pet.win.hide(); pet.hidden = true; } },
    { label: '🚪 全部退出', click: () => { isQuitting = true; app.quit(); } },
  ]);
}

function attachNearest(pet) {
  const all = liveRects().filter((rect) => rect.w >= 240 && rect.h >= 160);
  const cx = pet.x + WIN_W / 2;
  const fy = footY(pet);
  let best = null;
  for (const rect of all) {
    const nearX = cx >= rect.x - 90 && cx <= rect.x + rect.w + 90;
    const dTop = nearX ? Math.abs(fy - rect.y) : Infinity;
    const dLeft = Math.abs(cx - rect.x);
    const dRight = Math.abs(cx - (rect.x + rect.w));
    const score = Math.min(dTop, dLeft, dRight);
    if (!best || score < best.score) best = { rect, score, dTop, dLeft, dRight };
  }
  if (!best || best.score > 420) {
    send(pet, 'pet:bubble', { text: '附近没有窗口' });
    return;
  }
  const { rect } = best;
  if (best.dTop <= best.dLeft && best.dTop <= best.dRight) {
    pet.mode = 'edge'; pet.screenEdge = null;
    pet.surface = { hwnd: rect.hwnd, kind: 'top' };
    pet.dir = 1;
    pet.x = Math.max(rect.x - WIN_W * 0.3, Math.min(rect.x + rect.w - WIN_W * 0.7, cx - WIN_W / 2));
    pet.y = rect.y - WIN_H;
    place(pet);
    send(pet, 'pet:pose', { pose: 'crawl', dir: 1, rot: 0, edge: 'bottom' });
    send(pet, 'pet:bubble', { text: '我沿着窗口爬啦' });
    return;
  }
  const side = best.dLeft <= best.dRight ? 'left' : 'right';
  pet.mode = 'edge'; pet.screenEdge = null;
  pet.surface = { hwnd: rect.hwnd, kind: side };
  pet.dir = 1;
  pet.x = side === 'left' ? rect.x - WIN_W * 0.50 : rect.x + rect.w - WIN_W * 0.50;
  pet.y = Math.max(rect.y - WIN_H * 0.4, Math.min(rect.y + rect.h - WIN_H * 0.6, rect.y + rect.h * 0.15 - WIN_H * 0.5));
  place(pet);
  send(pet, 'pet:pose', { pose: 'climb', dir: 1, rot: 0, edge: 'bottom' });
}

function resolveDrop(pet) {
  const all = liveRects();
  const cx = pet.x + WIN_W / 2;
  const fy = footY(pet);
  let best = null;
  for (const rect of all) {
    if (cx < rect.x - 100 || cx > rect.x + rect.w + 100) continue;
    if (fy < rect.y - 120 || fy > rect.y + rect.h + 120) continue;
    const dTop = Math.abs(fy - rect.y);
    const dLeft = Math.abs(pet.x + WIN_W * 0.5 - rect.x);
    const dRight = Math.abs(pet.x + WIN_W * 0.5 - (rect.x + rect.w));
    const score = Math.min(dTop, dLeft, dRight);
    if (!best || score < best.score) best = { rect, dTop, dLeft, dRight, score };
  }
  if (best && best.score < 140) {
    if (best.dTop <= best.dLeft && best.dTop <= best.dRight) {
      pet.mode = 'edge'; pet.screenEdge = null;
      pet.surface = { hwnd: best.rect.hwnd, kind: 'top' };
      pet.dir = 1;
      pet.x = Math.max(best.rect.x - WIN_W * 0.3, Math.min(best.rect.x + best.rect.w - WIN_W * 0.7, cx - WIN_W / 2));
      pet.y = best.rect.y - WIN_H;
      place(pet);
      send(pet, 'pet:pose', { pose: 'crawl', dir: 1, rot: 0, edge: 'bottom' });
      send(pet, 'pet:bubble', { text: '窗口上爬一爬' });
      return;
    }
    const side = best.dLeft < best.dRight ? 'left' : 'right';
    pet.mode = 'edge'; pet.screenEdge = null;
    pet.surface = { hwnd: best.rect.hwnd, kind: side };
    pet.dir = 1;
    pet.x = side === 'left' ? best.rect.x - WIN_W * 0.50 : best.rect.x + best.rect.w - WIN_W * 0.50;
    pet.y = Math.max(best.rect.y - WIN_H * 0.4, Math.min(best.rect.y + best.rect.h - WIN_H * 0.6, pet.y));
    place(pet);
    send(pet, 'pet:pose', { pose: 'climb', dir: 1, rot: 0, edge: 'bottom' });
    return;
    return;
  }
  pet.mode = 'fall';
  pet.surface = null;
  pet.vy = 1.5;
  pet.anchorX = pet.x;
  send(pet, 'pet:pose', { pose: 'fall', dir: pet.dir, rot: -10 });
}

/* ---------------- 窗口 ---------------- */
function createPet(character, index, startX) {
  const win = new BrowserWindow({
    width: WIN_OUT_W,
    height: WIN_OUT_H,
    x: startX,
    y: 100,
    transparent: true,
    frame: false,
    resizable: false,
    skipTaskbar: true,
    hasShadow: false,
    alwaysOnTop: true,
    focusable: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: true,
    },
  });
  win.setAlwaysOnTop(true, 'floating');
  win.setIgnoreMouseEvents(true, { forward: true });
  win.loadFile(path.join(root, 'renderer', 'pet.html'));

  const pet = {
    index,
    character,
    win,
    x: startX,
    y: 100,
    anchorX: startX,
    pauseUntil: 0,
    dir: index % 2 === 0 ? 1 : -1,
    mode: 'idle',
    hover: false,
    vy: 0,
    surface: null,
    actUntil: 0,
    hidden: false,
    scale: 0.72,
  };

  win.webContents.once('did-finish-load', () => {
    const area = screen.getPrimaryDisplay().workArea;
    pet.y = area.y + area.height - WIN_H;
    pet.anchorX = pet.x;
    place(pet);
    send(pet, 'pet:init', {
      id: character.id,
      name: character.name,
      figH: FIG_H,
      scale: pet.scale,
      baseW: WIN_W,
      baseH: WIN_H,
      padL: PAD_L,
      padT: PAD_T,
      padB: PAD_B,
    });
    send(pet, 'pet:pose', { pose: 'idle', dir: pet.dir, rot: 0 });
    setTimeout(() => send(pet, 'pet:bubble', { text: `我是${character.name}` }), 1200 + index * 220);
  });

  win.on('closed', () => { pet.win = null; });
  pets.push(pet);
  return pet;
}

function createTray() {
  const iconPath = path.join(root, 'assets', 'icons', 'tray.png');
  if (!fs.existsSync(iconPath)) return;
  const image = nativeImage.createFromPath(iconPath);
  if (image.isEmpty()) return;
  tray = new Tray(image.resize({ width: 32, height: 32 }));
  tray.setToolTip('五个桌宠');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: '🐾 显示全部', click: () => pets.forEach((pet) => { pet.win.show(); pet.hidden = false; }) },
    { label: '🙈 隐藏全部', click: () => pets.forEach((pet) => { pet.win.hide(); pet.hidden = true; }) },
    { type: 'separator' },
    {
      label: '📏 全部大小',
      submenu: [
        { label: '小（0.6 倍）', click: () => pets.forEach((pet) => setScale(pet, 0.6)) },
        { label: '中（0.78 倍）', click: () => pets.forEach((pet) => setScale(pet, 0.78)) },
        { label: '默认（1 倍）', click: () => pets.forEach((pet) => setScale(pet, 1.0)) },
        { label: '大（1.25 倍）', click: () => pets.forEach((pet) => setScale(pet, 1.25)) },
      ],
    },
    { type: 'separator' },
    { label: '🚪 退出', click: () => { isQuitting = true; app.quit(); } },
  ]));
  tray.on('click', () => {
    const anyVisible = pets.some((pet) => pet.win && pet.win.isVisible());
    pets.forEach((pet) => { if (anyVisible) { pet.win.hide(); pet.hidden = true; } else { pet.win.show(); pet.hidden = false; } });
  });
}

app.whenReady().then(() => {
  const area = screen.getPrimaryDisplay().workArea;
  const gap = Math.round((area.width - 40) / characters.length);
  characters.forEach((character, index) => {
    createPet(character, index, area.x + 10 + index * gap);
  });
  createTray();
  startWindowWatcher();
  setInterval(() => { pets.forEach(tickPet); }, TICK_MS);
});

app.on('window-all-closed', () => {});
app.on('before-quit', () => { isQuitting = true; if (helper) helper.kill(); });
process.on('uncaughtException', (error) => { console.error('uncaught', error); });

/* ---------------- IPC ---------------- */
ipcMain.on('pet:menu', (event) => {
  const pet = pets.find((item) => item.win && item.win.webContents.id === event.sender.id);
  if (pet) buildMenu(pet).popup({ window: pet.win });
});

ipcMain.on('pet:hover', (event, hovering) => {
  // 命中判定统一交给主进程的 updateHover（屏幕坐标轮询），这里只负责把睡觉的唤醒
  if (!hovering) return;
  const pet = pets.find((item) => item.win && item.win.webContents.id === event.sender.id);
  if (pet) pet.pauseUntil = 0;
});

ipcMain.on('pet:figrect', (event, rect) => {
  const pet = pets.find((item) => item.win && item.win.webContents.id === event.sender.id);
  if (!pet || !rect) return;
  const x = Number(rect.x); const y = Number(rect.y); const w = Number(rect.w); const h = Number(rect.h);
  if (![x, y, w, h].every((n) => Number.isFinite(n))) return;
  pet.figureRect = { x, y, w: Math.max(1, w), h: Math.max(1, h) };
  const dw = Number(rect.dw); const dh = Number(rect.dh);
  if (Number.isFinite(dw) && dw > 10) pet.figW = dw;
  if (Number.isFinite(dh) && dh > 10) pet.figH = dh;
});

ipcMain.on('pet:tap', (event) => {
  const pet = pets.find((item) => item.win && item.win.webContents.id === event.sender.id);
  if (pet) action(pet, 'pat');
});

ipcMain.on('drag:start', (event) => {
  const pet = pets.find((item) => item.win && item.win.webContents.id === event.sender.id);
  if (!pet) return;
  drags.set(pet.index, {
    x: pet.x,
    y: pet.y,
    cx: screen.getCursorScreenPoint().x,
    cy: screen.getCursorScreenPoint().y,
  });
  pet.mode = 'drag';
  pet.surface = null;
  if (pet.win && !pet.win.isDestroyed()) pet.win.setIgnoreMouseEvents(false);
  send(pet, 'pet:pose', { pose: 'drag', dir: pet.dir, rot: 0 });
});

ipcMain.on('drag:move', (event) => {
  const pet = pets.find((item) => item.win && item.win.webContents.id === event.sender.id);
  if (!pet) return;
  const drag = drags.get(pet.index);
  if (!drag) return;
  const cursor = screen.getCursorScreenPoint();
  pet.x = drag.x + (cursor.x - drag.cx);
  pet.y = drag.y + (cursor.y - drag.cy);
  place(pet);
});

ipcMain.on('drag:end', (event) => {
  const pet = pets.find((item) => item.win && item.win.webContents.id === event.sender.id);
  if (!pet) return;
  drags.delete(pet.index);
  if (pet.win && !pet.win.isDestroyed()) pet.win.setIgnoreMouseEvents(!pet.hover, { forward: true });
  resolveDrop(pet);
});










