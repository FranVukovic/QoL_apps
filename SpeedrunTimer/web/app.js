// ===== Speedrun Timer =====
// Everything is saved in localStorage, so a page refresh keeps your run, PB and settings.

const $ = (id) => document.getElementById(id);
const STORE = { run: 'srt-run', pb: 'srt-pb', settings: 'srt-settings' };

// ---------- Settings ----------
const COLOR_FIELDS = [
  ['bg', 'Background'], ['panel', 'Panels'], ['text', 'Text'], ['accent', 'Accent'],
  ['timer-idle', 'Timer (idle)'], ['timer-running', 'Timer (running)'],
  ['timer-paused', 'Timer (paused)'], ['timer-finished', 'Timer (finished)'],
  ['ahead', 'Ahead of PB'], ['behind', 'Behind PB'], ['gold', 'Best segment'],
];

const PRESETS = {
  'Midnight': { bg: '#0f1117', panel: '#1a1d27', text: '#e6e6e6', accent: '#7c5cff', 'timer-idle': '#e6e6e6', 'timer-running': '#3ddc84', 'timer-paused': '#f5c542', 'timer-finished': '#4fc3f7', ahead: '#3ddc84', behind: '#ff5c5c', gold: '#ffd700' },
  'Neon':     { bg: '#07000f', panel: '#150a26', text: '#f0e6ff', accent: '#ff2bd6', 'timer-idle': '#f0e6ff', 'timer-running': '#00f5ff', 'timer-paused': '#ff2bd6', 'timer-finished': '#b6ff00', ahead: '#00f5ff', behind: '#ff3366', gold: '#fff200' },
  'Light':    { bg: '#f2f3f7', panel: '#ffffff', text: '#1d1f27', accent: '#3b6cff', 'timer-idle': '#1d1f27', 'timer-running': '#14a44d', 'timer-paused': '#d08a00', 'timer-finished': '#1976d2', ahead: '#14a44d', behind: '#d32f2f', gold: '#c99700' },
  'Retro':    { bg: '#0a140a', panel: '#102010', text: '#9cff9c', accent: '#33cc33', 'timer-idle': '#9cff9c', 'timer-running': '#33ff33', 'timer-paused': '#ffcc00', 'timer-finished': '#66ffff', ahead: '#33ff33', behind: '#ff4444', gold: '#ffee55' },
  'Ocean':    { bg: '#0b1d2a', panel: '#12293b', text: '#dff3ff', accent: '#20b2aa', 'timer-idle': '#dff3ff', 'timer-running': '#4dd0e1', 'timer-paused': '#ffb74d', 'timer-finished': '#81c784', ahead: '#4dd0e1', behind: '#ef5350', gold: '#ffe082' },
  'Blood':    { bg: '#120000', panel: '#220606', text: '#ffdede', accent: '#d10000', 'timer-idle': '#ffdede', 'timer-running': '#ff3b3b', 'timer-paused': '#ffa000', 'timer-finished': '#ffffff', ahead: '#66ff66', behind: '#ff3b3b', gold: '#ffd700' },
};

const HOTKEY_FIELDS = [
  ['split', 'Start / Split'], ['pause', 'Pause / Resume'],
  ['undo', 'Undo split'], ['finish', 'Finish'], ['reset', 'Reset'],
];

const DEFAULT_SETTINGS = {
  colors: { ...PRESETS['Midnight'] },
  font: "'Segoe UI', system-ui, sans-serif",
  size: 110,
  decimals: 2,
  hotkeys: { split: 'Space', pause: 'KeyP', undo: 'Backspace', finish: 'KeyF', reset: 'KeyR' },
};

let settings = load(STORE.settings, null) || structuredClone(DEFAULT_SETTINGS);
settings = { ...structuredClone(DEFAULT_SETTINGS), ...settings,
  colors: { ...DEFAULT_SETTINGS.colors, ...(settings.colors || {}) },
  hotkeys: { ...DEFAULT_SETTINGS.hotkeys, ...(settings.hotkeys || {}) } };

// ---------- Run state ----------
// status: idle | running | paused | finished
// startedAt: Date.now() of start, shifted forward by paused time
let run = load(STORE.run, null) || freshRun('My Speedrun');
// pb: { splits: [totalMs...], bestSegments: [ms...] }
let pb = load(STORE.pb, null) || { splits: null, bestSegments: [] };

function freshRun(title) {
  return { status: 'idle', startedAt: 0, pausedAt: 0, splits: [], title };
}

function load(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
}
function save() {
  localStorage.setItem(STORE.run, JSON.stringify(run));
  localStorage.setItem(STORE.pb, JSON.stringify(pb));
  localStorage.setItem(STORE.settings, JSON.stringify(settings));
}

// ---------- Time helpers ----------
function elapsed() {
  switch (run.status) {
    case 'running': return Date.now() - run.startedAt;
    case 'paused': return run.pausedAt - run.startedAt;
    case 'finished': return run.splits.length ? run.splits.at(-1).total : 0;
    default: return 0;
  }
}

function fmt(ms, decimals = settings.decimals, signed = false) {
  if (ms == null || isNaN(ms)) return '—';
  const sign = ms < 0 ? '-' : signed ? '+' : '';
  ms = Math.abs(ms);
  const factor = 10 ** (3 - decimals);
  const trimmed = Math.floor(ms / factor) * factor;
  const h = Math.floor(trimmed / 3600000);
  const m = Math.floor((trimmed % 3600000) / 60000);
  const s = Math.floor((trimmed % 60000) / 1000);
  const frac = decimals ? '.' + String(trimmed % 1000).padStart(3, '0').slice(0, decimals) : '';
  let out;
  if (h) out = `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  else if (m) out = `${m}:${String(s).padStart(2, '0')}`;
  else out = `${s}`;
  return sign + out + frac;
}

// ---------- Actions ----------
function startOrSplit() {
  if (run.status === 'idle') {
    run.status = 'running';
    run.startedAt = Date.now();
    run.splits = [];
  } else if (run.status === 'running') {
    split();
  } else if (run.status === 'paused') {
    togglePause();
  }
  save(); render();
}

function split(now = Date.now()) {
  const total = now - run.startedAt;
  const prev = run.splits.length ? run.splits.at(-1).total : 0;
  const seg = total - prev;
  const i = run.splits.length;
  const best = pb.bestSegments[i];
  const gold = best == null || seg < best;
  if (gold) pb.bestSegments[i] = seg;
  run.splits.push({ total, seg, gold, prevBest: best ?? null, name: `Split ${i + 1}` });
  renderSplits(true);
}

function togglePause() {
  if (run.status === 'running') {
    run.status = 'paused';
    run.pausedAt = Date.now();
  } else if (run.status === 'paused') {
    run.startedAt += Date.now() - run.pausedAt;
    run.status = 'running';
  }
  save(); render();
}

function undo() {
  if (!run.splits.length || run.status === 'idle') return;
  const removed = run.splits.pop();
  // Restore the best segment that this split may have overwritten
  if (removed.gold) pb.bestSegments[run.splits.length] = removed.prevBest ?? undefined;
  run.newPb = false;
  if (run.status === 'finished') {
    run.status = 'paused';
    run.pausedAt = run.startedAt + removed.total;
  }
  save(); render();
}

function finish() {
  if (run.status !== 'running' && run.status !== 'paused') return;
  split(run.status === 'paused' ? run.pausedAt : Date.now());
  run.status = 'finished';
  const total = run.splits.at(-1).total;
  const pbTotal = pb.splits?.at(-1);
  if (pbTotal == null || total < pbTotal) {
    pb.splits = run.splits.map((s) => s.total);
    run.newPb = true;
  }
  save(); render();
}

function reset() {
  if ((run.status === 'running' || run.status === 'paused') && run.splits.length &&
      !confirm('Reset the current run? Timestamps will be cleared.')) return;
  run = freshRun(run.title);
  save(); render();
}

// ---------- Rendering ----------
const timerEl = $('timer');

function tick() {
  const t = elapsed();
  timerEl.textContent = fmt(t);
  const last = run.splits.length ? run.splits.at(-1).total : 0;
  $('segment').textContent = run.status === 'idle' ? fmt(0) : fmt(run.status === 'finished' ? run.splits.at(-1)?.seg : t - last);
  requestAnimationFrame(tick);
}

function render() {
  timerEl.className = 'timer ' + run.status;
  const s = run.status;
  $('startBtn').textContent = s === 'idle' ? 'Start' : s === 'paused' ? 'Resume' : 'Split';
  $('startBtn').disabled = s === 'finished';
  $('pauseBtn').textContent = s === 'paused' ? 'Resume' : 'Pause';
  $('pauseBtn').disabled = !(s === 'running' || s === 'paused');
  $('undoBtn').disabled = !run.splits.length || s === 'idle';
  $('finishBtn').disabled = !(s === 'running' || s === 'paused');
  $('pbTime').textContent = pb.splits ? fmt(pb.splits.at(-1)) : '—';
  const sob = pb.bestSegments.filter((x) => x != null);
  $('sobTime').textContent = sob.length ? fmt(sob.reduce((a, b) => a + b, 0)) : '—';
  $('runTitle').value = run.title;
  renderSplits();
}

function renderSplits(flashLast = false) {
  const body = $('splitBody');
  body.innerHTML = '';
  run.splits.forEach((sp, i) => {
    const tr = document.createElement('tr');
    if (flashLast && i === run.splits.length - 1) tr.className = 'new';
    const pbT = pb.splits?.[i];
    const delta = pbT != null && !(run.newPb && run.status === 'finished') ? sp.total - pbT : null;
    const deltaCls = delta == null ? '' : delta < 0 ? 'ahead' : 'behind';
    tr.innerHTML = `
      <td>${i + 1}</td>
      <td><input value="${escapeHtml(sp.name)}" data-i="${i}" /></td>
      <td class="${sp.gold ? 'gold' : ''}">${fmt(sp.seg)}</td>
      <td>${fmt(sp.total)}</td>
      <td class="${deltaCls}">${delta == null ? (run.newPb && i === run.splits.length - 1 ? '<span class="gold">NEW PB!</span>' : '—') : fmt(delta, settings.decimals, true)}</td>`;
    body.appendChild(tr);
  });
  body.querySelectorAll('input').forEach((inp) =>
    inp.addEventListener('input', () => { run.splits[inp.dataset.i].name = inp.value; save(); }));
  $('emptyMsg').style.display = run.splits.length ? 'none' : '';
  // keep newest visible
  if (flashLast) body.lastElementChild?.scrollIntoView({ block: 'nearest' });
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

// ---------- Settings UI ----------
function applySettings() {
  const root = document.documentElement.style;
  for (const [k] of COLOR_FIELDS) root.setProperty('--' + k, settings.colors[k]);
  root.setProperty('--timer-font', settings.font);
  root.setProperty('--timer-size', settings.size + 'px');
  $('fontSelect').value = settings.font;
  $('sizeRange').value = settings.size;
  $('sizeVal').textContent = settings.size + 'px';
  $('decimalsSelect').value = settings.decimals;
  COLOR_FIELDS.forEach(([k]) => { const el = $('color-' + k); if (el) el.value = settings.colors[k]; });
  HOTKEY_FIELDS.forEach(([k]) => { const el = $('key-' + k); if (el) el.textContent = keyName(settings.hotkeys[k]); });
  $('hotkeyHint').textContent = 'Hotkeys: ' + HOTKEY_FIELDS.map(([k, l]) => `${keyName(settings.hotkeys[k])} = ${l}`).join(' · ');
  save();
}

function keyName(code) {
  if (!code) return '(none)';
  return code.replace(/^Key/, '').replace(/^Digit/, '').replace(/^Numpad/, 'Num ');
}

function buildSettingsUI() {
  const presetsEl = $('presets');
  for (const [name, colors] of Object.entries(PRESETS)) {
    const b = document.createElement('button');
    b.className = 'preset';
    b.textContent = name;
    b.style.background = colors.bg;
    b.style.color = colors['timer-running'];
    b.style.borderColor = colors.accent;
    b.onclick = () => { settings.colors = { ...colors }; applySettings(); };
    presetsEl.appendChild(b);
  }

  const colorEl = $('colorInputs');
  for (const [k, label] of COLOR_FIELDS) {
    const l = document.createElement('label');
    l.innerHTML = `<span>${label}</span><input type="color" id="color-${k}" />`;
    colorEl.appendChild(l);
    l.querySelector('input').addEventListener('input', (e) => { settings.colors[k] = e.target.value; applySettings(); });
  }

  const keyEl = $('hotkeyInputs');
  for (const [k, label] of HOTKEY_FIELDS) {
    const l = document.createElement('label');
    l.innerHTML = `<span>${label}</span><button class="key-btn" id="key-${k}"></button>`;
    keyEl.appendChild(l);
    const btn = l.querySelector('button');
    btn.onclick = () => { listeningFor = k; btn.classList.add('listening'); btn.textContent = 'Press key… (Esc = none)'; };
  }

  $('fontSelect').onchange = (e) => { settings.font = e.target.value; applySettings(); };
  $('sizeRange').oninput = (e) => { settings.size = +e.target.value; applySettings(); };
  $('decimalsSelect').onchange = (e) => { settings.decimals = +e.target.value; applySettings(); render(); };
  $('clearPbBtn').onclick = () => {
    if (confirm('Clear your personal best and best segments?')) { pb = { splits: null, bestSegments: [] }; run.newPb = false; save(); render(); }
  };
  $('resetSettingsBtn').onclick = () => { settings = structuredClone(DEFAULT_SETTINGS); applySettings(); render(); };
}

// ---------- Input ----------
let listeningFor = null;

document.addEventListener('keydown', (e) => {
  if (listeningFor) {
    e.preventDefault();
    settings.hotkeys[listeningFor] = e.code === 'Escape' ? '' : e.code;
    $('key-' + listeningFor).classList.remove('listening');
    listeningFor = null;
    applySettings();
    return;
  }
  const tag = document.activeElement?.tagName;
  if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
  const action = Object.entries(settings.hotkeys).find(([, code]) => code && code === e.code)?.[0];
  if (!action) return;
  e.preventDefault();
  if (e.repeat) return;
  ({ split: startOrSplit, pause: togglePause, undo, finish, reset })[action]();
});

// Buttons: blur after click so Space doesn't re-trigger the focused button
function bind(id, fn) { $(id).addEventListener('click', (e) => { fn(); e.currentTarget.blur(); }); }
bind('startBtn', startOrSplit);
bind('pauseBtn', togglePause);
bind('undoBtn', undo);
bind('finishBtn', finish);
bind('resetBtn', reset);
bind('settingsBtn', () => $('settings').classList.toggle('hidden'));
bind('closeSettings', () => $('settings').classList.add('hidden'));

$('runTitle').addEventListener('input', (e) => { run.title = e.target.value; save(); });
$('runTitle').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.target.blur(); });

// Export
function splitsAsRows() {
  return run.splits.map((s, i) => {
    const pbT = pb.splits?.[i];
    return [i + 1, s.name, fmt(s.seg, 3), fmt(s.total, 3), pbT != null ? fmt(s.total - pbT, 3, true) : ''];
  });
}
bind('copyBtn', async () => {
  const text = `${run.title}\n` + splitsAsRows().map((r) => `${r[0]}. ${r[1]}  ${r[2]}  (${r[3]})`).join('\n');
  try { await navigator.clipboard.writeText(text); flashBtn('copyBtn', 'Copied!'); }
  catch { prompt('Copy your timestamps:', text); }
});
bind('csvBtn', () => {
  const rows = [['#', 'Name', 'Segment', 'Total', 'vs PB'], ...splitsAsRows()];
  const csv = rows.map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(',')).join('\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
  a.download = `${run.title.replace(/[^\w\- ]/g, '') || 'speedrun'}.csv`;
  a.click();
});
function flashBtn(id, msg) {
  const b = $(id), old = b.textContent;
  b.textContent = msg; setTimeout(() => (b.textContent = old), 1200);
}

// ---------- Boot ----------
buildSettingsUI();
applySettings();
render();
tick();
