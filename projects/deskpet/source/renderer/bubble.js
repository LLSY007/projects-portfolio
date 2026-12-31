'use strict';

const bubble = document.getElementById('bubble');
const text = document.getElementById('bubble-text');
let timer = null;

window.pet.onBubble((payload) => {
  if (!payload || !payload.text) return;
  text.textContent = payload.text;
  bubble.classList.add('show');
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => {
    bubble.classList.remove('show');
  }, 2600);
});
