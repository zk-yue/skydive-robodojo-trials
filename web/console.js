import { ClockComparison, formatDuration } from './timing.js';

const $ = selector => document.querySelector(selector);
const icon = name => `<svg class="icon" aria-hidden="true"><use href="#ico-${name}"/></svg>`;
const sides = ['左', '右'];
const cameraNames = ['头部主视角', '左腕相机', '右腕相机'];
const message = $('#message');
const streams = [];

for (const index of [1, 0, 2]) {
  const camera = document.createElement('figure');
  camera.className = ['head', 'left', 'right'][index];
  camera.innerHTML = `
    <img alt="${cameraNames[index]}" draggable="false">
    <figcaption><i></i>${cameraNames[index]}</figcaption>`;
  $('#cameras').append(camera);
  streams[index] = camera.querySelector('img');
}

const steps = { xyz: 5, rpy: 3, grip: 20 };
const stepOptions = [
  ['xyz', '平移', 'mm', [1, 5, 10]],
  ['rpy', '旋转', '°', [1, 3, 5]],
  ['grip', '夹爪', '%', [5, 20, 100]]
];
for (const [key, title, unit, options] of stepOptions) {
  const el = document.createElement('div');
  el.className = 'setting';
  el.innerHTML = `<span>${title}步长</span><div class="choices" role="group" aria-label="${title}步长"></div>`;
  for (const step of options) {
    const button = document.createElement('button');
    button.textContent = step + unit;
    button.setAttribute('aria-pressed', step === steps[key]);
    button.onclick = () => {
      steps[key] = step;
      for (const other of el.querySelectorAll('button')) other.setAttribute('aria-pressed', other === button);
    };
    el.querySelector('.choices').append(button);
  }
  $('#settings').append(el);
}

const positionAxes = [['x', '左', '右'], ['y', '近', '远'], ['z', '下', '上']];
const rotationAxes = [['rx', '横滚'], ['ry', '俯仰'], ['rz', '偏航']];

function control(arm, axis, sign, label, content) {
  const title = `${sides[arm]}臂${label}`;
  return `<button class="motion" data-arm="${arm}" data-axis="${axis}" data-sign="${sign}"
    aria-label="${title}" title="${title}" disabled>${content}</button>`;
}

function axisGroup(arm, isPosition) {
  const title = isPosition ? '平移' : '旋转';
  const description = isPosition ? '指尖中心 · mm' : '相对初始姿态 · °';
  const axes = isPosition ? positionAxes : rotationAxes;
  return `<section class="axis-group">
    <h3>${icon(isPosition ? 'axis' : 'rotate')}${title}<small>${description}</small></h3>
    ${axes.map(([axis, neg, pos]) => {
      const label = isPosition ? axis.toUpperCase() : `R${axis[1]}`;
      return `<div class="axis-row">
        <div class="axis">${label}${isPosition ? '' : `<span>${neg}</span>`}</div>
        ${control(arm, axis, -1, label + '− ' + neg, icon('minus') + (isPosition ? neg : ''))}
        <output aria-live="off" id="a${arm}-${axis}">—</output>
        ${control(arm, axis, 1, label + '+ ' + (pos || neg), (pos || '') + icon('plus'))}
      </div>`;
    }).join('')}
  </section>`;
}

for (const arm of [0, 1]) {
  const panel = document.createElement('article');
  panel.className = arm ? 'right' : 'left';
  panel.innerHTML = `
    <div class="arm-heading">
      <h2><b>${arm ? 'R' : 'L'}</b>${sides[arm]}臂<small>ARX X5</small></h2>
      <div class="gripper">
        <span>夹爪</span>
        <div class="meter"><i id="level${arm}"></i></div><output aria-live="off" id="a${arm}-grip">—</output>
        ${control(arm, 'grip', -1, '夹爪闭合', icon('shut') + '闭合')}
        ${control(arm, 'grip', 1, '夹爪张开', icon('open') + '张开')}
        <button class="down button" data-arm="${arm}" disabled aria-label="${sides[arm]}臂夹爪朝下">${icon('down')}夹爪朝下</button>
      </div>
    </div>
    <div class="arm-axes">${axisGroup(arm, true)}${axisGroup(arm, false)}</div>`;
  $('#arms').append(panel);
}

const readouts = [0, 1].map(arm => {
  const values = group => group.map(([axis]) => $(`#a${arm}-${axis}`));
  return {
    xyz: values(positionAxes), rpy: values(rotationAxes),
    grip: $(`#a${arm}-grip`), meter: $(`#level${arm}`)
  };
});
const moveButtons = [...document.querySelectorAll('.motion')];
const downButtons = [...document.querySelectorAll('.down')];
let socket, latestSeq, lastFrame = 0, lastPong = 0, ready = false, hold = null;
let resetTimer = null, waiting = false;
const startButton = $('#start');
let frames = 0, sampleTime = performance.now();
let successTimer, won = false;
const now = () => performance.now();
const connected = () => socket?.readyState === WebSocket.OPEN;
// The service rejects commands using an image more than 650 ms old.
const fresh = () => ready && !waiting && connected() && now() - lastFrame < 600;

const elapsed = $('#simTime');
const multiplier = $('#rtf');
const comparison = new ClockComparison();
const panel = $('#comparison');
const restartTiming = $('#restartTiming');
const clockViews = [$('#wallElapsed'), $('#simElapsed')];
function showComparison(reading) {
  const state = reading?.state ?? (ready ? 'sampling' : 'waiting');
  if (panel.dataset.state !== state) {
    panel.dataset.state = state;
    $('#syncState').textContent = state === 'synced' ? '1∶1 同步' : '时间对照';
    $('#syncIcon').setAttribute('href', state === 'synced' ? '#ico-check' : '#ico-time');
    $('#relation').textContent = state === 'synced' ? '≈' : '·';
  }
  const ratio = reading?.ratio;
  const description = ratio == null ? '—' : `现实 1 秒约合仿真 ${ratio.toFixed(3)} 秒`;
  if ($('#secondRatio').textContent !== description) $('#secondRatio').textContent = description;
  for (const [i, ms] of [reading?.wall, reading?.sim].entries()) {
    const el = clockViews[i];
    el.textContent = ms == null ? '—' : formatDuration(ms);
    el.parentElement.style.setProperty('--turn', ((ms ?? 0) % 10000) / 10000 + 'turn');
  }
  const delta = reading?.delta;
  $('#clockDelta').textContent = delta == null ? '—' :
    (delta > 0 ? '+' : delta < 0 ? '−' : '') +
    (Math.abs(delta) < 1000 ? Math.abs(delta) + ' ms' : (Math.abs(delta) / 1000).toFixed(2) + ' s');
  restartTiming.disabled = !ready || waiting;
}

restartTiming.onclick = () => {
  comparison.reset();
  showComparison(null);
};

function simulationTiming(seconds, factor) {
  let time = '—';
  if (Number.isFinite(seconds) && seconds >= 0) {
    const total = Math.floor(seconds);
    const parts = [Math.floor(total / 60) % 60, total % 60];
    if (total >= 3600) parts.unshift(Math.floor(total / 3600));
    time = parts.map(n => String(n).padStart(2, '0')).join(':');
  }
  const speed = Number.isFinite(factor) && factor >= 0 ? factor.toFixed(2) + '×' : '—';
  if (elapsed.textContent !== time) elapsed.textContent = time;
  if (multiplier.textContent !== speed) multiplier.textContent = speed;
}

function send(packet) {
  if (!connected()) return false;
  socket.send(JSON.stringify({ ...packet, seq: latestSeq }));
  return true;
}

function finishHold(force = false) {
  if (!hold) return;
  clearTimeout(hold.timer);
  const release = force || hold.repeated;
  hold.button.classList.remove('pressed');
  hold = null;
  if (release) send({ type: 'release' });
}

function availability(enabled) {
  ready = enabled;
  if (!enabled) {
    finishHold(true);
    simulationTiming();
    comparison.reset();
    showComparison(null);
    if ($('#confirm').open) $('#confirm').close('cancel');
    clearTimeout(successTimer);
    message.hidden = true;
  }
  $('#link').setAttribute('aria-label', enabled ? '已连接' : '暂不可操作');
  document.body.classList.toggle('online', enabled);
  startButton.hidden = !waiting;
  startButton.disabled = !enabled || !waiting;
  $('#reset').hidden = waiting;
  for (const button of [...moveButtons, ...downButtons, $('#reset'), $('#home'), $('#confirm-reset')]) {
    button.disabled = !enabled || waiting;
  }
  $('#stop').disabled = waiting || !connected() || latestSeq == null;
}

function showResult(success) {
  // The simulator keeps success true until the next episode.
  if (success === won) return;
  won = success;
  clearTimeout(successTimer);
  message.hidden = !success;
  if (success) successTimer = setTimeout(() => { message.hidden = true; }, 4000);
}

function startMove(button, pointerId) {
  if (!fresh() || hold || socket.bufferedAmount > 4096) return;
  const { arm, axis, sign } = button.dataset;
  const key = axis === 'grip' ? 'grip' : axis.startsWith('r') ? 'rpy' : 'xyz';
  const packet = { type: 'move', arm: +arm, axis, delta: sign * steps[key] };
  if (!send(packet) || pointerId == null) return;
  button.classList.add('pressed');
  hold = { button, pointerId, repeated: false };
  function repeat() {
    if (!hold || hold.pointerId !== pointerId) return;
    if (!fresh() || socket.bufferedAmount > 4096) return finishHold(true);
    send(packet);
    hold.repeated = true;
    hold.timer = setTimeout(repeat, 100);
  }
  hold.timer = setTimeout(repeat, 300);
}

for (const button of moveButtons) {
  button.onpointerdown = e => {
    if (!e.isPrimary || e.button !== 0 || hold) return;
    button.setPointerCapture(e.pointerId);
    startMove(button, e.pointerId);
  };
  button.onpointerup = e => { if (hold?.pointerId === e.pointerId) finishHold(); };
  button.onpointercancel = button.onlostpointercapture = e => {
    if (hold?.pointerId === e.pointerId) finishHold(true);
  };
  button.oncontextmenu = e => e.preventDefault();
  // Keyboard and assistive clicks have no pointerdown. Pointer clicks were already sent.
  button.onclick = e => { if (e.detail === 0 && !e.pointerType) startMove(button, null); };
  button.onkeydown = e => { if (e.repeat) e.preventDefault(); };
}
window.addEventListener('blur', () => finishHold(true));
window.addEventListener('pagehide', () => finishHold(true));
document.addEventListener('visibilitychange', () => { if (document.hidden) finishHold(true); });

function stopMotion() {
  finishHold(true);
  if (!waiting && latestSeq != null) send({ type: 'stop' });
}
startButton.onclick = () => {
  if (waiting && ready) send({ type: 'start' });
};
$('#stop').onclick = stopMotion;
window.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !e.repeat) stopMotion();
});
$('#home').onclick = () => {
  finishHold(true);
  if (fresh()) send({ type: 'home' });
};
for (const button of downButtons) {
  button.onclick = () => {
    finishHold(true);
    const arm = +button.dataset.arm;
    if (fresh()) send({ type: 'down', arm });
  };
}
$('#reset').onclick = () => {
  finishHold(true);
  if (fresh()) $('#confirm').showModal();
};
$('#confirm').onclose = () => {
  if ($('#confirm').returnValue === 'reset' && fresh() && send({ type: 'reset' })) {
    availability(false);
    // Don't use in-flight frames as evidence that reset completed. If the
    // command expired, reconnect for fresh state without retrying a reset.
    resetTimer = setTimeout(() => {
      availability(false);
      socket.close();
    }, 4000);
  }
  $('#confirm').returnValue = '';
};

function update(frame) {
  if (!ready || waiting !== (frame.started === false)) {
    waiting = frame.started === false;
    comparison.reset();
    availability(true);
  }
  simulationTiming(frame.simTime, frame.rtf);
  showComparison(waiting ? null : comparison.sample(frame, lastFrame));
  for (let i = 0; i < streams.length; i++) {
    streams[i].src = 'data:image/jpeg;base64,' + frame.images[i];
  }
  frame.arms.forEach((arm, i) => {
    const refs = readouts[i];
    for (const key of ['xyz', 'rpy']) {
      refs[key].forEach((el, j) => {
        const value = arm[key][j].toFixed(1).replace(/^-0\.0$/, '0.0');
        if (el.textContent !== value) el.textContent = value;
      });
    }
    const grip = Math.max(0, Math.min(100, Math.round(arm.grip)));
    if (refs.grip.textContent !== grip + '%') {
      refs.grip.textContent = grip + '%';
      refs.meter.style.width = grip + '%';
    }
  });
  showResult(frame.success === true);
}

function connect() {
  latestSeq = null;
  frames = 0;
  sampleTime = now();
  socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  socket.onopen = () => {
    lastPong = now();
    send({ type: 'ping', t: now() });
    availability(false);
  };
  socket.onmessage = e => {
    const msg = JSON.parse(e.data);
    if (msg.type === 'frame') {
      if (resetTimer !== null) return;
      latestSeq = msg.seq;
      lastFrame = now();
      frames++;
      update(msg);
    } else if (msg.type === 'pong') {
      lastPong = now();
      $('#rtt').textContent = Math.round(lastPong - msg.t) + ' ms';
    } else if (msg.type === 'status') {
      clearTimeout(resetTimer);
      resetTimer = null;
      availability(false);
    }
  };
  socket.onclose = () => {
    clearTimeout(resetTimer);
    resetTimer = null;
    availability(false);
    $('#rtt').textContent = '— ms';
    $('#fps').textContent = '— fps';
    setTimeout(connect, 1500);
  };
}

setInterval(() => {
  if (ready && !waiting && !fresh()) availability(false);
}, 250);
setInterval(() => {
  if (!connected()) return;
  const t = now();
  $('#fps').textContent = waiting ? '— fps' : Math.round(1000 * frames / (t - sampleTime)) + ' fps';
  frames = 0;
  sampleTime = t;
  if (t - lastPong > 12000 && t - lastFrame > 12000) socket.close();
  else send({ type: 'ping', t });
}, 1000);
connect();
