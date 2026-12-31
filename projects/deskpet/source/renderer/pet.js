'use strict';

const petEl = document.getElementById('pet');
const fig = document.getElementById('fig');
const bubble = document.getElementById('bubble');
const bubbleText = document.getElementById('bubble-text');

let dragging = false;
let pointerStart = null;
let pointerId = null;
let dragStarted = false;
let suppressClick = false;
let bubbleTimer = null;
let basePose = 'idle';
let charId = 1;
let edge = 'bottom';

// 默认状态也是爬行；三种真实姿态图：爬行 / 攀爬边框 / 跪下认错
const POSE_FIG = {
  idle: 'crawl',
  crawl: 'crawl',
  climb: 'climb',
  kneel: 'kneel',
};

function figure(pose) {
  const kind = POSE_FIG[pose] || 'stand';
  return `../assets/figures/${charId}-${kind}.png`;
}

function setPose(payload) {
  if (!payload) return;
  const { pose, dir, rot, edge: newEdge } = payload;
  if (dir === 1 || dir === -1) petEl.style.setProperty('--flip', String(dir));
  if (typeof rot === 'number') petEl.style.setProperty('--rot', `${rot}deg`);
  basePose = pose || 'idle';
  edge = typeof newEdge === 'string' && newEdge ? newEdge : edge;
  petEl.dataset.edge = edge;

  const nextSrc = figure(basePose);
  if (fig.getAttribute('src') !== nextSrc) fig.src = nextSrc;

  const cls = `pose-${basePose}`;
  if (!petEl.classList.contains(cls)) petEl.className = cls;
  requestAnimationFrame(updateLayout);
}

fig.addEventListener('load', () => updateLayout());

// 把“人”在舞台里的真实像素框报给主进程，透明区域一律不挡鼠标
function updateLayout() {
  const boxW = fig.clientWidth;
  const boxH = fig.clientHeight;
  const nw = fig.naturalWidth || 0;
  const nh = fig.naturalHeight || 0;
  if (!boxW || !boxH || !nw || !nh) return;

  // object-fit: contain 后的真实画面尺寸
  const drawW = Math.min(boxW, (boxH * nw) / nh);
  const drawH = Math.min(boxH, (boxW * nh) / nw);
  const posX = edge === 'left' ? 0 : edge === 'right' ? 1 : 0.5;
  const posY = edge === 'top' ? 0 : 1;

  const stageH = petEl.clientHeight;
  const drawLeft = fig.offsetLeft + (boxW - drawW) * posX;
  const drawTop = fig.offsetTop + (boxH - drawH) * posY;

  if (window.pet.figRect) {
    window.pet.figRect({
      x: Math.round(drawLeft - 3),
      y: Math.round(drawTop - 3),
      w: Math.round(drawW + 6),
      h: Math.round(drawH + 6),
      dw: Math.round(drawW),
      dh: Math.round(drawH),
    });
  }

  // 气泡：正常情况下挂头顶上方；爬到屏幕顶边时改挂脚下方
  if (edge === 'top') {
    bubble.style.top = `${Math.round(Math.min(drawTop + drawH + 10, stageH - 46))}px`;
    bubble.classList.add('below');
  } else {
    bubble.style.top = `${Math.round(drawTop - 36)}px`;
    bubble.classList.remove('below');
  }
  bubble.style.left = `${Math.round(drawLeft + drawW / 2)}px`;
}

function showBubble(text) {
  if (!text) return;
  bubbleText.textContent = text;
  bubble.classList.add('show');
  clearTimeout(bubbleTimer);
  bubbleTimer = setTimeout(() => bubble.classList.remove('show'), 3200);
}

fig.addEventListener('pointerdown', (event) => {
  if (event.button !== 0) return;
  pointerId = event.pointerId;
  pointerStart = { x: event.clientX, y: event.clientY };
  dragStarted = false;
  fig.setPointerCapture(event.pointerId);
});

fig.addEventListener('pointermove', (event) => {
  if (event.pointerId !== pointerId || !pointerStart) return;
  if (!dragStarted) {
    if (Math.hypot(event.clientX - pointerStart.x, event.clientY - pointerStart.y) < 4) return;
    dragStarted = true;
    window.pet.dragStart();
  }
  window.pet.dragMove();
});

function finish(event) {
  if (event.pointerId !== pointerId) return;
  if (fig.hasPointerCapture(event.pointerId)) fig.releasePointerCapture(event.pointerId);
  pointerId = null;
  pointerStart = null;
  if (dragStarted) {
    dragStarted = false;
    suppressClick = true;
    window.pet.dragEnd();
  }
}

fig.addEventListener('pointerup', finish);
fig.addEventListener('pointercancel', finish);

fig.addEventListener('click', () => {
  if (suppressClick) { suppressClick = false; return; }
  window.pet.tap();
});

fig.addEventListener('contextmenu', (event) => {
  event.preventDefault();
  window.pet.menu();
});

fig.addEventListener('mouseenter', () => window.pet.hover(true));
fig.addEventListener('mouseleave', () => window.pet.hover(false));

window.pet.onInit((payload) => {
  charId = payload.id;
  if (payload.baseW) petEl.style.setProperty('--base-w', `${payload.baseW}px`);
  if (payload.baseH) petEl.style.setProperty('--base-h', `${payload.baseH}px`);
  if (payload.padL !== undefined) petEl.style.setProperty('--pad-l', `${payload.padL}px`);
  if (payload.padB !== undefined) petEl.style.setProperty('--pad-b', `${payload.padB}px`);
  fig.src = figure('stand');
  petEl.dataset.edge = edge;
  if (payload.scale) petEl.style.setProperty('--fig-scale', String(payload.scale));
});

window.pet.onPose(setPose);
window.pet.onScale((scale) => {
  petEl.style.setProperty('--fig-scale', String(scale));
  requestAnimationFrame(updateLayout);
});
window.pet.onBubble((payload) => showBubble(payload && payload.text));
window.pet.ready();

document.addEventListener('dragstart', (event) => event.preventDefault());
document.addEventListener('selectstart', (event) => event.preventDefault());


