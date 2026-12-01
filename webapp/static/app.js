/* NektoBridge web panel — no Discord, no build step. */

const S = {
  public: null,
  user: null,
  csrf: '',
  state: null,
  view: 'dashboard',
  logs: [],
  recordings: [],
  applications: [],
  invites: [],
  users: [],
  settings: null,
  audit: [],
  stateWs: null,
  wsStatus: 'offline',
  audio: null,
  legsSignature: '',
  loadedView: null,
  busy: false,
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[ch]));

const ICONS = {
  logo: '<path d="M5 17V9l7 4 7-4v8"/><circle cx="19" cy="6" r="2.2"/>',
  dashboard: '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>',
  bots: '<rect x="4" y="7" width="16" height="12" rx="4"/><path d="M12 3v4M8 12h.01M16 12h.01M9 16h6"/>',
  audio: '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/>',
  recordings: '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
  access: '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/><path d="M12 15v2"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M17 8.5a3 3 0 0 1 0 5.8"/><path d="M19 20a5.5 5.5 0 0 0-2-4.3"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1A1.7 1.7 0 0 0 4.6 9a1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  logs: '<path d="M4 5h16M4 10h16M4 15h10M4 20h7"/>',
  profile: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  logout: '<path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3"/><path d="M10 8l-4 4 4 4"/><path d="M6 12h11"/>',
  play: '<path d="m8 5 11 7-11 7z"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0"/><path d="M12 18v3"/>',
  volume: '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M17 9a4 4 0 0 1 0 6"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
  download: '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9M17 3l4 4M15 5l3 3"/>',
  shield: '<path d="M12 3 5 6v6c0 5 3.5 8 7 9 3.5-1 7-4 7-9V6z"/><path d="m9 12 2 2 4-4"/>',
  wave: '<path d="M3 12h2l2-7 3 14 3-11 2 6 2-3h4"/>',
  link: '<path d="M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/><path d="M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
};

function icon(name, cls = '') {
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ICONS.wave}</svg>`;
}

function fmtDate(ts) {
  if (!ts) return '—';
  const date = new Date(Number(ts) * 1000);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function fmtDuration(seconds) {
  seconds = Math.max(0, Math.round(Number(seconds) || 0));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h) return `${h} ч ${m} мин`;
  if (m) return `${m} мин ${s} с`;
  return `${s} с`;
}

function fmtUptime(started) {
  if (!started) return '—';
  return fmtDuration(Date.now() / 1000 - Number(started));
}

function volumePercent() {
  const stored = localStorage.getItem('nekto_volume');
  if (stored === null || stored === '') return 80;
  const raw = Number(stored);
  return Number.isFinite(raw) ? Math.max(0, Math.min(100, raw)) : 80;
}

function fmtBytes(bytes) {
  bytes = Number(bytes) || 0;
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
  return `${(bytes / 1024 / 1024).toFixed(1)} МБ`;
}

const ROLE_NAMES = { admin: 'Администратор', operator: 'Оператор', viewer: 'Наблюдатель' };
const APP_STATUS = {
  pending: ['На рассмотрении', 'tag-amber'],
  approved: ['Одобрена', 'tag-green'],
  rejected: ['Отклонена', 'tag-red'],
};
const ACCESS_NAMES = { active: 'Активен', paused: 'Пауза', revoked: 'Отозван', pending: 'Ожидает' };

function roleName(role) { return ROLE_NAMES[role] || role || '—'; }

function canControl() {
  return Boolean(S.state?.permissions?.control || ['admin', 'operator'].includes(S.user?.role));
}

function featureEnabled(name) {
  const features = S.public?.site?.features;
  return !features || features[name] !== false;
}

function toast(message, kind = 'success', timeout = 4200) {
  const node = $('#toast');
  node.textContent = message;
  node.className = `toast show ${kind}`;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.className = 'toast'; }, timeout);
}

async function api(path, options = {}) {
  const method = options.method || 'GET';
  const headers = { ...(options.headers || {}) };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  if (S.csrf && !['GET', 'HEAD'].includes(method)) headers['X-CSRF-Token'] = S.csrf;
  const response = await fetch(path, {
    method,
    headers,
    credentials: 'same-origin',
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const text = await response.text();
  let data = {};
  if (text) {
    try { data = JSON.parse(text); } catch { data = { error: text }; }
  }
  if (response.status === 401) {
    const wasUser = Boolean(S.user);
    S.user = null;
    S.csrf = '';
    if (wasUser && !['/login', '/register'].includes(currentPath())) {
      toast('Сессия истекла. Войдите снова.', 'error');
      navigate('/login');
    }
  }
  if (!response.ok) {
    const error = new Error(data.error || `Ошибка ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return data;
}

function wsUrl(path) {
  return `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${path}`;
}

function initials(user) {
  const source = (user?.name || user?.login || '?').trim();
  return source.slice(0, 2).toUpperCase();
}

/* ------------------------------------------------------------------ */
/* State socket                                                        */
/* ------------------------------------------------------------------ */

function connectState() {
  if (!S.user || S.stateWs) return;
  let ws;
  try {
    ws = new WebSocket(wsUrl('/api/ws'));
  } catch {
    return;
  }
  S.stateWs = ws;
  ws.onopen = () => {
    S.wsStatus = 'online';
    updateLive();
  };
  ws.onmessage = (event) => {
    let message;
    try { message = JSON.parse(event.data); } catch { return; }
    if (message.type === 'state') {
      S.state = { ...(S.state || {}), ...message.state };
      updateLive();
    } else if (message.type === 'logs') {
      S.logs = message.entries || [];
      updateLiveLogs();
    } else if (message.type === 'log') {
      S.logs.push(message.entry);
      if (S.logs.length > 400) S.logs.shift();
      updateLiveLogs();
    }
  };
  ws.onclose = () => {
    S.stateWs = null;
    S.wsStatus = 'offline';
    updateLive();
    if (S.user) setTimeout(() => { if (S.user && !S.stateWs) connectState(); }, 2500);
  };
  ws.onerror = () => { S.wsStatus = 'offline'; updateLive(); };
}

function disconnectState() {
  if (S.stateWs) {
    const ws = S.stateWs;
    S.stateWs = null;
    try { ws.close(); } catch { /* ignore */ }
  }
  S.wsStatus = 'offline';
}

async function refreshState() {
  const data = await api('/api/state');
  S.state = data;
  S.user = data.user;
  S.csrf = data.csrf || S.csrf;
}

/* ------------------------------------------------------------------ */
/* Audio client                                                        */
/* ------------------------------------------------------------------ */

function resample(input, from, to) {
  if (from === to) return input;
  const ratio = from / to;
  const length = Math.max(1, Math.round(input.length / ratio));
  const output = new Float32Array(length);
  for (let i = 0; i < length; i += 1) {
    const position = i * ratio;
    const index = Math.floor(position);
    const fraction = position - index;
    const a = input[index] || 0;
    const b = input[index + 1] || 0;
    output[i] = a * (1 - fraction) + b * fraction;
  }
  return output;
}

class AudioClient {
  constructor() {
    this.ws = null;
    this.ctx = null;
    this.gain = null;
    this.nextTime = 0;
    this.volume = volumePercent() / 100;
    this.monitor = true;
    this.mic = false;
    this.stream = null;
    this.source = null;
    this.processor = null;
    this.sink = null;
    this.closed = false;
  }

  get connected() {
    return Boolean(this.ws && this.ws.readyState === WebSocket.OPEN);
  }

  async connect() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) throw new Error('Браузер не поддерживает Web Audio.');
    this.ctx = new Ctx({ sampleRate: 48000 });
    await this.ctx.resume();
    this.gain = this.ctx.createGain();
    this.gain.gain.value = this.volume;
    this.gain.connect(this.ctx.destination);

    await new Promise((resolve, reject) => {
      const ws = new WebSocket(wsUrl('/api/audio'));
      this.ws = ws;
      ws.binaryType = 'arraybuffer';
      const timer = setTimeout(() => reject(new Error('Аудиоканал не ответил.')), 6000);
      ws.onopen = () => { clearTimeout(timer); resolve(); };
      ws.onerror = () => { clearTimeout(timer); reject(new Error('Не удалось открыть аудиоканал.')); };
      ws.onclose = () => {
        if (S.audio === this && !this.closed) {
          toast('Аудиоканал закрыт. Подключите звук заново.', 'error');
          S.audio = null;
          updateLive();
        }
      };
      ws.onmessage = (event) => {
        if (event.data instanceof ArrayBuffer) this.play(event.data);
      };
    });
    this.send({ type: 'monitor', enabled: this.monitor });
  }

  send(payload) {
    if (this.connected) this.ws.send(JSON.stringify(payload));
  }

  play(buffer) {
    if (!this.ctx) return;
    const samples = new Int16Array(buffer);
    if (!samples.length) return;
    const floats = new Float32Array(samples.length);
    for (let i = 0; i < samples.length; i += 1) floats[i] = samples[i] / 32768;
    const audioBuffer = this.ctx.createBuffer(1, floats.length, 48000);
    audioBuffer.copyToChannel(floats, 0);
    const source = this.ctx.createBufferSource();
    source.buffer = audioBuffer;
    source.connect(this.gain);
    const now = this.ctx.currentTime;
    if (this.nextTime < now + 0.05) this.nextTime = now + 0.05;
    if (this.nextTime > now + 1.2) this.nextTime = now + 0.05;
    source.start(this.nextTime);
    this.nextTime += audioBuffer.duration;
  }

  setMonitor(enabled) {
    this.monitor = Boolean(enabled);
    this.send({ type: 'monitor', enabled: this.monitor });
  }

  setVolume(percent) {
    const value = Math.max(0, Math.min(100, Math.round(Number(percent) || 0)));
    this.volume = value / 100;
    if (this.gain) this.gain.gain.value = this.volume;
    localStorage.setItem('nekto_volume', String(value));
    return value;
  }

  async setMic(enabled) {
    if (!enabled) {
      this.stopMic();
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) throw new Error('Микрофон недоступен в этом браузере.');
    if (!this.ctx) throw new Error('Сначала подключите звук.');
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    this.stream = stream;
    this.source = this.ctx.createMediaStreamSource(stream);
    this.processor = this.ctx.createScriptProcessor(960, 1, 1);
    this.sink = this.ctx.createGain();
    this.sink.gain.value = 0;
    this.processor.onaudioprocess = (event) => {
      if (!this.connected || !this.mic) return;
      const input = event.inputBuffer.getChannelData(0);
      const resampled = resample(input, this.ctx.sampleRate, 48000);
      const pcm = new Int16Array(resampled.length);
      for (let i = 0; i < resampled.length; i += 1) {
        const value = Math.max(-1, Math.min(1, resampled[i]));
        pcm[i] = value < 0 ? value * 0x8000 : value * 0x7fff;
      }
      this.ws.send(pcm.buffer);
    };
    this.source.connect(this.processor);
    this.processor.connect(this.sink);
    this.sink.connect(this.ctx.destination);
    this.mic = true;
  }

  stopMic() {
    this.mic = false;
    if (this.processor) {
      this.processor.onaudioprocess = null;
      try { this.processor.disconnect(); } catch { /* ignore */ }
      this.processor = null;
    }
    if (this.source) {
      try { this.source.disconnect(); } catch { /* ignore */ }
      this.source = null;
    }
    if (this.sink) {
      try { this.sink.disconnect(); } catch { /* ignore */ }
      this.sink = null;
    }
    if (this.stream) {
      this.stream.getTracks().forEach((track) => track.stop());
      this.stream = null;
    }
  }

  close() {
    this.closed = true;
    this.stopMic();
    if (this.ws) {
      try { this.ws.close(); } catch { /* ignore */ }
      this.ws = null;
    }
    if (this.ctx) {
      try { this.ctx.close(); } catch { /* ignore */ }
      this.ctx = null;
    }
  }
}

async function connectAudio() {
  if (S.audio?.connected) return S.audio;
  const client = new AudioClient();
  await client.connect();
  S.audio = client;
  if (S.state && S.state.monitor === false) client.setMonitor(false);
  updateLive();
  toast('Звук подключён.');
  return client;
}

async function toggleMic(enabled) {
  try {
    let client = S.audio;
    if (enabled) {
      if (!client?.connected) client = await connectAudio();
      await client.setMic(true);
      toast('Микрофон включён.');
    } else if (client) {
      client.setMic(false);
      toast('Микрофон выключен.');
    }
    await api('/api/bridge/microphone', { method: 'POST', body: { enabled } });
  } catch (error) {
    toast(error.message, 'error');
  }
  updateLive();
}

/* ------------------------------------------------------------------ */
/* Router and shell                                                    */
/* ------------------------------------------------------------------ */

function currentPath() {
  return (location.hash.replace(/^#/, '') || '/').split('?')[0];
}

function navigate(path) {
  location.hash = `#${path}`;
}

async function render() {
  const path = currentPath();
  const isAuthPage = path === '/login' || path === '/register';
  if (S.user && isAuthPage) { navigate('/app'); return; }
  if (!S.user && path.startsWith('/app')) { navigate('/login'); return; }

  if (path === '/') { renderLanding(); return; }
  if (path === '/login') { renderLogin(); return; }
  if (path === '/register') { renderRegister(); return; }
  if (path.startsWith('/app')) {
    await renderShell(path);
    return;
  }
  navigate('/');
}

function navItem(path, name, label, active) {
  return `<a class="nav-item ${active ? 'active' : ''}" href="#${path}" title="${esc(label)}">${icon(name)}<span>${esc(label)}</span></a>`;
}

async function renderShell(path) {
  const view = (path.replace('/app', '').replace(/^\//, '') || 'dashboard');
  S.view = view;
  const admin = Boolean(S.state?.permissions?.admin || S.user?.role === 'admin');
  const control = Boolean(S.state?.permissions?.control || ['admin', 'operator'].includes(S.user?.role));

  const titles = {
    dashboard: ['Обзор', 'Состояние моста и собеседников'],
    bots: ['Собеседники', 'Управление каналами Nekto.me'],
    audio: ['Звук', 'Мониторинг, микрофон и запись'],
    recordings: ['Записи', 'Сохранённые разговоры'],
    access: [admin ? 'Доступ' : 'Моя заявка', admin ? 'Заявки и приглашения' : 'Статус доступа'],
    users: ['Пользователи', 'Учётные записи панели'],
    settings: ['Настройки', 'Сайт и параметры моста'],
    logs: ['Журнал', 'События моста и аудит'],
    profile: ['Профиль', 'Личные данные и пароль'],
  };
  const [title, subtitle] = titles[view] || titles.dashboard;

  const shell = `
    <div class="shell">
      <aside class="sidebar">
        <div class="side-brand">
          <a class="brand" href="#/app">${brandMark()}<span>NektoBridge</span></a>
        </div>
        <nav class="side-nav" aria-label="Разделы">
          ${navItem('/app', 'dashboard', 'Обзор', view === 'dashboard')}
          ${navItem('/app/bots', 'bots', 'Собеседники', view === 'bots')}
          ${navItem('/app/audio', 'audio', 'Звук', view === 'audio')}
          ${navItem('/app/recordings', 'recordings', 'Записи', view === 'recordings')}
          ${navItem('/app/access', 'access', admin ? 'Доступ' : 'Моя заявка', view === 'access')}
          ${admin ? '<div class="nav-label">Администрирование</div>' : ''}
          ${admin ? navItem('/app/users', 'users', 'Пользователи', view === 'users') : ''}
          ${admin ? navItem('/app/settings', 'settings', 'Настройки', view === 'settings') : ''}
          ${navItem('/app/logs', 'logs', 'Журнал', view === 'logs')}
          ${navItem('/app/profile', 'profile', 'Профиль', view === 'profile')}
        </nav>
        <div class="side-foot">
          <div class="side-user">
            <div class="avatar">${esc(initials(S.user))}</div>
            <div><b>${esc(S.user?.name || S.user?.login || '')}</b><span>${esc(roleName(S.user?.role))}</span></div>
          </div>
          <button class="btn btn-sm btn-ghost" type="button" data-action="logout">${icon('logout')} Выйти</button>
          <a class="hint" href="https://github.com/FurBro-ai/Forgotten-2" target="_blank" rel="noopener">Forgotten-2 на GitHub</a>
        </div>
      </aside>
      <div class="main">
        <header class="topbar">
          <div>
            <div class="page-title">${esc(title)}</div>
            <div class="page-sub">${esc(subtitle)}</div>
          </div>
          <div class="topbar-right">
            <span class="status-pill" data-live="pill">${statusPill()}</span>
            <button class="btn btn-icon btn-ghost" type="button" data-action="refresh" title="Обновить">${icon('refresh')}</button>
          </div>
        </header>
        <main class="content" id="content">
          <div class="empty"><div class="spinner"></div><span>Загрузка…</span></div>
        </main>
      </div>
    </div>`;
  $('#app').innerHTML = shell + '<div id="modal-root"></div>';
  S.legsSignature = '';
  ensureGlobalHandlers();

  try {
    await loadViewData(view);
  } catch (error) {
    toast(error.message, 'error');
  }
  const content = $('#content');
  if (!content) return;
  content.innerHTML = renderView(view, { admin, control });
  updateLive();
  updateLiveLogs();
}

function brandMark() {
  return `<span class="brand-mark">${icon('logo')}</span>`;
}

function statusPill() {
  const state = S.state;
  const online = S.wsStatus === 'online';
  if (!state) return '<span class="dot"></span> Подключение';
  if (state.starting) return '<span class="dot warn"></span> Запуск';
  if (state.stopping) return '<span class="dot warn"></span> Остановка';
  if (state.running) return `<span class="dot on"></span> ${online ? 'В сети' : 'Работает'}`;
  return '<span class="dot off"></span> Остановлен';
}

async function loadViewData(view) {
  if (['dashboard', 'bots', 'audio'].includes(view) && !S.state) await refreshState();
  if (['audio', 'recordings'].includes(view)) {
    S.recordings = (await api('/api/recordings')).recordings || [];
  }
  if (view === 'access') {
    if (S.user?.role === 'admin') {
      const [apps, invites] = await Promise.all([
        api('/api/admin/applications'),
        api('/api/admin/invites'),
      ]);
      S.applications = apps.applications || [];
      S.applicationStats = apps.stats;
      S.invites = invites.invites || [];
    } else {
      const mine = await api('/api/my/applications');
      S.applications = mine.applications || [];
    }
  }
  if (view === 'users' && S.user?.role === 'admin') {
    S.users = (await api('/api/admin/users')).users || [];
  }
  if (view === 'settings' && S.user?.role === 'admin') {
    S.settings = (await api('/api/admin/settings')).settings;
  }
  if (view === 'logs') {
    const data = await api('/api/logs?limit=400');
    S.logs = data.entries || S.logs;
    if (S.user?.role === 'admin') {
      S.audit = (await api('/api/admin/audit')).entries || [];
    }
  }
}

function renderView(view, permissions) {
  switch (view) {
    case 'bots': return renderBots(permissions);
    case 'audio': return renderAudioView(permissions);
    case 'recordings': return renderRecordings(permissions);
    case 'access': return renderAccess(permissions);
    case 'users': return permissions.admin ? renderUsers() : renderDenied();
    case 'settings': return permissions.admin ? renderSettings() : renderDenied();
    case 'logs': return renderLogs(permissions);
    case 'profile': return renderProfile();
    default: return renderDashboard(permissions);
  }
}

function renderDenied() {
  return `<div class="card"><div class="empty">${icon('shield')}<b>Недостаточно прав</b><span>Этот раздел доступен администраторам.</span></div></div>`;
}

/* ------------------------------------------------------------------ */
/* Landing                                                             */
/* ------------------------------------------------------------------ */

function renderLanding() {
  const site = S.public?.site || {};
  const stats = S.public?.stats || {};
  const name = site.site_name || 'NektoBridge';
  const logged = Boolean(S.user);
  $('#app').innerHTML = `
    <div class="landing">
      <header class="nav">
        <div class="nav-inner">
          <a class="brand" href="#/">${brandMark()}<span>${esc(name)}</span></a>
          <nav class="nav-links">
            <a href="#/" data-scroll="features">Возможности</a>
            <a href="#/" data-scroll="how">Как это работает</a>
            <a href="#/" data-scroll="access">Доступ</a>
            ${logged
              ? `<a class="btn btn-primary btn-sm" href="#/app">Открыть панель</a>`
              : `<a class="btn btn-ghost btn-sm" href="#/login">Войти</a><a class="btn btn-primary btn-sm" href="#/register">Регистрация</a>`}
          </nav>
        </div>
      </header>

      <section class="hero">
        <div class="hero-copy">
          <span class="eyebrow">${icon('shield')} Без Discord · полностью в браузере</span>
          <h1>${esc(site.tagline || 'Голосовой мост Nekto.me прямо в браузере')}</h1>
          <p class="lead">${esc(site.description || '')}</p>
          <div class="hero-actions">
            ${logged
              ? `<a class="btn btn-primary" href="#/app">${icon('dashboard')} Открыть панель</a>`
              : `<a class="btn btn-primary" href="#/login">${icon('play')} Войти в панель</a>`}
            <a class="btn btn-ghost" href="#/" data-scroll="access">${icon('access')} Получить доступ</a>
          </div>
          <div class="hero-meta">
            <span>${icon('server')} ${stats.legs || 2} голосовых канала</span>
            <span>${icon('users')} ${stats.users || 0} участников</span>
            <span>${icon('clock')} 24/7 без установки</span>
          </div>
        </div>
        <div class="hero-visual">
          <div class="mock">
            <div class="mock-bar"><i></i><i></i><i></i><span>nekto-bridge / live</span></div>
            <div class="mock-body">
              <div class="mock-side"><b></b><b></b><b></b><b></b><b></b></div>
              <div class="mock-main">
                <div class="mock-leg"><strong>Собеседник 1 <em>в разговоре</em></strong><p>Поиск новых голосов без Discord</p><div class="mock-wave">${Array.from({ length: 22 }, () => '<i></i>').join('')}</div></div>
                <div class="mock-leg"><strong>Собеседник 2 <em>поиск</em></strong><p>Фильтры по полу и возрасту</p><div class="mock-wave">${Array.from({ length: 22 }, () => '<i></i>').join('')}</div></div>
                <div class="mock-leg"><strong>Запись <em>WAV</em></strong><p>Слушайте разговоры позже</p><div class="mock-wave">${Array.from({ length: 22 }, () => '<i></i>').join('')}</div></div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section class="section" id="features">
        <div class="section-head">
          <h2>Всё управление — в одном окне</h2>
          <p>Мы убрали Discord из схемы. Панель, звук и доступ работают в обычном браузере на компьютере или телефоне.</p>
        </div>
        <div class="features">
          ${feature('bots', 'Два собеседника сразу', 'Каждый канал Nekto.me живёт отдельно: включайте, ищите и переключайте разговоры независимо.')}
          ${feature('volume', 'Живой звук в браузере', 'Слушайте собеседников через веб-аудио и говорите через микрофон. Никаких голосовых каналов Discord.')}
          ${feature('recordings', 'Запись разговоров', 'Включайте запись в один клик и скачивайте готовые WAV-файлы из панели.')}
          ${feature('shield', 'Фильтры и настройки', 'Пол, возраст и тема поиска — прямо из интерфейса, без правки страницы вручную.')}
          ${feature('users', 'Роли и доступы', 'Администраторы, операторы и наблюдатели. Заявки на доступ и приглашения — внутри панели.')}
          ${feature('server', 'Свой сервер', 'Приложение запускается на вашей машине или VPS. Данные и записи остаются у вас.')}
        </div>
      </section>

      <section class="section" id="how">
        <div class="section-head">
          <h2>Как это работает</h2>
          <p>Три шага от заявки до первого разговора.</p>
        </div>
        <div class="steps">
          <div class="step"><h3>Оставьте заявку</h3><p>Расскажите, как с вами связаться. Администратор одобрит доступ и выдаст приглашение.</p></div>
          <div class="step"><h3>Войдите в панель</h3><p>Создайте аккаунт по приглашению. Никаких Discord-аккаунтов и сторонних входов.</p></div>
          <div class="step"><h3>Запустите мост</h3><p>Откройте собеседников, включите звук и общайтесь. Всё управление — в браузере.</p></div>
        </div>
      </section>

      <section class="section" id="access">
        <div class="access-panel">
          <div>
            <span class="eyebrow">${icon('access')} Доступ</span>
            <h2 style="margin-top:16px">Заявка на доступ</h2>
            <p>${esc(site.access_note || 'Доступ выдаётся после рассмотрения заявки администратором.')}</p>
            <div class="notice" style="margin-top:18px">
              ${esc(site.registration_note || 'Регистрация по приглашению.')}
            </div>
          </div>
          ${featureEnabled('applications') ? `<form class="form" data-form="application">
            <div class="row">
              <div class="field"><label for="app-name">Имя</label><input id="app-name" name="name" required maxlength="80" autocomplete="name" placeholder="Как к вам обращаться"></div>
              <div class="field"><label for="app-contact">Контакт</label><input id="app-contact" name="contact" required maxlength="120" placeholder="Telegram, email или телефон"></div>
            </div>
            <div class="field"><label for="app-message">Комментарий</label><textarea id="app-message" name="message" maxlength="1500" placeholder="Расскажите, зачем вам доступ"></textarea></div>
            <div class="form-error" data-error></div>
            <button class="btn btn-primary" type="submit">${icon('check')} Отправить заявку</button>
            <div class="hint">Мы не публикуем контакты и не передаём их третьим лицам.</div>
          </form>` : '<div class="notice warn">Приём заявок временно закрыт. Свяжитесь с администратором другим способом.</div>'}
        </div>
      </section>

      <footer class="footer">
        <div class="footer-inner">
          <span>© ${new Date().getFullYear()} ${esc(name)}. Веб-панель без Discord.</span>
          <span>${site.support_contact ? `Связь: ${esc(site.support_contact)}` : 'Связь с администратором — после входа в панель.'} · <a href="https://github.com/FurBro-ai/Forgotten-2" target="_blank" rel="noopener">Forgotten-2 на GitHub</a></span>
        </div>
      </footer>
    </div>`;
  ensureGlobalHandlers();
}

function feature(iconName, title, text) {
  return `<article class="feature"><div class="ico">${icon(iconName)}</div><h3>${esc(title)}</h3><p>${esc(text)}</p></article>`;
}

/* ------------------------------------------------------------------ */
/* Auth pages                                                          */
/* ------------------------------------------------------------------ */

function authLayout(inner) {
  return `<div class="auth"><div class="auth-card">
    <a class="brand" href="#/">${brandMark()}<span>NektoBridge</span></a>
    ${inner}
  </div></div>`;
}

function renderLogin() {
  $('#app').innerHTML = authLayout(`
    <h1>Вход в панель</h1>
    <p>Введите логин и пароль, выданные администратором.</p>
    <form class="form" data-form="login">
      <div class="field"><label for="login-login">Логин</label><input id="login-login" name="login" required autocomplete="username" autofocus></div>
      <div class="field"><label for="login-password">Пароль</label><input id="login-password" name="password" type="password" required autocomplete="current-password"></div>
      <label class="check"><input type="checkbox" name="remember"> Запомнить меня на 30 дней</label>
      <div class="form-error" data-error></div>
      <button class="btn btn-primary" type="submit">${icon('logout')} Войти</button>
    </form>
    <div class="auth-foot">
      Нет аккаунта? <a href="#/register">Регистрация по приглашению</a><br>
      <a href="#/" data-scroll="access">Оставить заявку на доступ</a>
    </div>`);
  ensureGlobalHandlers();
}

function renderRegister() {
  const open = Boolean(S.public?.open_registration);
  const inviteParam = new URLSearchParams((location.hash.split('?')[1] || '')).get('invite') || '';
  $('#app').innerHTML = authLayout(`
    <h1>Регистрация</h1>
    <p>${open ? 'Регистрация открыта. Создайте аккаунт и войдите в панель.' : 'Введите код приглашения, который выдал администратор.'}</p>
    <form class="form" data-form="register">
      <div class="row">
        <div class="field"><label for="reg-login">Логин</label><input id="reg-login" name="login" required autocomplete="username" pattern="[A-Za-z0-9_.\\-]{3,32}" placeholder="nektouser"></div>
        <div class="field"><label for="reg-name">Имя</label><input id="reg-name" name="name" maxlength="80" autocomplete="name" placeholder="Отображаемое имя"></div>
      </div>
      <div class="field"><label for="reg-password">Пароль</label><input id="reg-password" name="password" type="password" required minlength="10" autocomplete="new-password"><div class="hint">Минимум 10 символов.</div></div>
      ${open ? '' : `<div class="field"><label for="reg-invite">Код приглашения</label><input id="reg-invite" name="invite" required autocomplete="off" value="${esc(inviteParam)}" placeholder="Например, Ab3dEf6hIj9k"><div class="hint">Код выдаёт администратор после одобрения заявки.</div></div>`}
      <div class="form-error" data-error></div>
      <button class="btn btn-primary" type="submit">${icon('plus')} Создать аккаунт</button>
    </form>
    <div class="auth-foot">Уже есть аккаунт? <a href="#/login">Войти</a></div>`);
  ensureGlobalHandlers();
}

/* ------------------------------------------------------------------ */
/* Dashboard                                                           */
/* ------------------------------------------------------------------ */

function renderDashboard(permissions = {}) {
  const state = S.state || {};
  const legs = state.legs || [];
  const control = permissions.control ?? canControl();
  const announcement = S.public?.site?.announcement || '';
  return `
    ${announcement ? `<div class="notice announcement">${icon('volume')}<span>${esc(announcement)}</span></div>` : ''}
    <section class="hero-card">
      <div>
        <h2>${state.running ? 'Мост работает' : 'Мост остановлен'}</h2>
        <p>${state.running
          ? 'Собеседники подключены, звук идёт в браузер. Управляйте каналами ниже.'
          : 'Запустите мост, чтобы открыть браузеры Nekto.me и подключить аудио.'}</p>
        ${state.running ? `<div class="hero-meta">${icon('clock')} В работе <span data-live="uptime">${fmtUptime(state.started_at)}</span></div>` : ''}
        ${state.last_error ? `<div class="notice warn" style="margin-top:12px">${esc(state.last_error)}</div>` : ''}
      </div>
      <div class="actions">
        ${control ? (state.running
          ? `<button class="btn btn-danger" type="button" data-action="bridge-stop">${icon('stop')} Остановить</button>`
          : `<button class="btn btn-primary" type="button" data-action="bridge-start" ${state.starting ? 'disabled' : ''}>${icon('play')} ${state.starting ? 'Запуск…' : 'Запустить мост'}</button>`) + `<button class="btn btn-ghost" type="button" data-action="bridge-restart">${icon('refresh')} Перезапустить</button>`
          : '<span class="tag tag-blue">Только просмотр</span>'}
      </div>
    </section>

    <section class="stats">
      ${stat('Режим', state.mode === 'real' ? 'Боевой' : 'Демо', state.mode === 'real' ? 'Браузеры и звук' : 'Без браузеров')}
      ${stat('Собеседники', `${legs.filter((leg) => leg.enabled).length}<small> / ${legs.length}</small>`, 'Активные каналы')}
      ${stat('В панели', String(state.online || 1), 'Подключено сейчас')}
      ${stat('Запись', state.recording?.active ? 'Идёт' : 'Выкл', state.recording?.active ? fmtDuration(state.recording.duration) : 'WAV по кнопке')}
    </section>

    <div class="grid-2">
      <div class="stack">
        <div class="card">
          <div class="card-head">
            <div><div class="card-title">Собеседники</div><div class="card-sub">Каналы Nekto.me и управление разговором</div></div>
            <div class="spacer"></div>
            <button class="btn btn-sm btn-ghost" type="button" data-nav="/app/bots">Подробнее</button>
          </div>
          <div class="legs" id="legs-container">${legs.map(legCard).join('') || emptyLegs()}</div>
        </div>
      </div>
      <div class="stack">
        ${audioCard(state)}
        ${logCard(12)}
      </div>
    </div>`;
}

function stat(label, value, hint) {
  return `<div class="stat"><div class="stat-label">${esc(label)}</div><div class="stat-value">${value}</div><div class="card-sub">${esc(hint)}</div></div>`;
}

function emptyLegs() {
  return `<div class="empty">${icon('bots')}<b>Собеседники не настроены</b><span>Проверьте WEB_BROWSER_COUNT и запустите мост.</span></div>`;
}

function legCard(leg) {
  const index = leg.index ?? 0;
  const enabled = leg.enabled !== false;
  const control = canControl();
  return `<article class="leg ${enabled ? '' : 'leg-off'}">
    <div class="leg-head">
      <div class="leg-num">${index + 1}</div>
      <div>
        <div class="leg-title">Собеседник ${index + 1}</div>
        <div class="leg-state"><span data-live="leg-state-${index}">${esc(leg.state || 'Отключён')}</span><span class="leg-duration" data-live="leg-duration-${index}"></span></div>
      </div>
      <div class="spacer"></div>
      <label class="switch" title="Включить канал">
        <input type="checkbox" data-action="leg-enable" data-index="${index}" ${enabled ? 'checked' : ''} ${control ? '' : 'disabled'}>
        <span class="track"></span>
        <span>${enabled ? 'Вкл' : 'Выкл'}</span>
      </label>
    </div>
    <div class="leg-body">
      <div class="leg-peer">${icon('user')}<span>${leg.peer ? `В разговоре с <b>${esc(leg.peer)}</b>` : 'Собеседник ещё не выбран'}</span></div>
      ${leg.error ? `<div class="leg-error">${esc(leg.error)}</div>` : ''}
      ${leg.audio_error ? `<div class="leg-error">${esc(leg.audio_error)}</div>` : ''}
      <div class="leg-actions">
        <button class="btn btn-sm btn-primary" type="button" data-action="leg-search" data-index="${index}" ${control ? '' : 'disabled'}>${icon('refresh')} Искать</button>
        <button class="btn btn-sm" type="button" data-action="leg-next" data-index="${index}" ${control ? '' : 'disabled'}>${icon('play')} Следующий</button>
        <button class="btn btn-sm btn-ghost" type="button" data-action="leg-disconnect" data-index="${index}" ${control ? '' : 'disabled'}>${icon('stop')} Завершить</button>
        <button class="btn btn-sm btn-ghost" type="button" data-action="leg-settings" data-index="${index}" ${control ? '' : 'disabled'}>${icon('settings')} Фильтры</button>
      </div>
    </div>
  </article>`;
}

function audioCard(state) {
  const control = canControl();
  const micAllowed = control && featureEnabled('microphone');
  const recordAllowed = control && featureEnabled('recording');
  return `<div class="card">
    <div class="card-head">
      <div><div class="card-title">Звук</div><div class="card-sub">Мониторинг Nekto.me и микрофон</div></div>
      <div class="spacer"></div>
      <button class="btn btn-sm ${S.audio?.connected ? 'btn-ghost' : 'btn-blue'}" type="button" data-action="audio-connect">${icon(S.audio?.connected ? 'check' : 'volume')} ${S.audio?.connected ? 'Подключено' : 'Подключить звук'}</button>
    </div>
    <div class="stack">
      <div class="audio-state ${S.audio?.connected ? 'on' : ''}" data-live="audio-state">
        <span class="dot ${S.audio?.connected ? 'on' : ''}"></span>
        <span>${S.audio?.connected ? 'Аудиоканал открыт. Звук идёт в браузер.' : 'Звук не подключён. Нажмите «Подключить звук».'}</span>
      </div>
      <div class="equalizer ${S.audio?.connected ? 'on' : ''}" data-live="equalizer" aria-hidden="true">${'<i></i>'.repeat(12)}</div>
      <div class="level">
        <div class="level-top"><span>Собеседники</span><span data-live="monitor-value">0%</span></div>
        <div class="level-bar"><i data-live="monitor-bar" style="width:0%"></i></div>
      </div>
      <div class="level">
        <div class="level-top"><span>Ваш микрофон</span><span data-live="mic-value">0%</span></div>
        <div class="level-bar mic"><i data-live="mic-bar" style="width:0%"></i></div>
      </div>
      <div class="level">
        <div class="level-top"><span>Громкость</span><span data-live="volume-value">${volumePercent()}%</span></div>
        <input class="range" type="range" min="0" max="100" step="1" value="${volumePercent()}" data-action="volume" aria-label="Громкость">
      </div>
      <div class="leg-actions">
        <label class="switch"><input type="checkbox" data-action="monitor-toggle" ${state.monitor !== false ? 'checked' : ''}><span class="track"></span><span>Слушать</span></label>
        <label class="switch" title="${micAllowed ? '' : 'Микрофон недоступен'}"><input type="checkbox" data-action="mic-toggle" ${micAllowed && state.microphone !== false ? 'checked' : ''} ${micAllowed ? '' : 'disabled'}><span class="track"></span><span>Микрофон</span></label>
      </div>
      <div class="divider"></div>
      <div class="leg-actions">
        ${recordAllowed ? (state.recording?.active
          ? `<button class="btn btn-sm btn-danger" type="button" data-action="recording-stop">${icon('stop')} Остановить запись</button>`
          : `<button class="btn btn-sm" type="button" data-action="recording-start">${icon('recordings')} Начать запись</button>`)
          : `<span class="small muted">${featureEnabled('recording') ? 'Запись доступна операторам.' : 'Запись отключена администратором.'}</span>`}
        <span class="small muted" data-live="recording-state">${state.recording?.active ? `Пишем ${esc(state.recording.name)}` : 'Запись выключена'}</span>
      </div>
    </div>
  </div>`;
}

function logCard(limit = 14) {
  return `<div class="card">
    <div class="card-head">
      <div><div class="card-title">Журнал</div><div class="card-sub">Последние события моста</div></div>
      <div class="spacer"></div>
      <button class="btn btn-sm btn-ghost" type="button" data-nav="/app/logs">Все события</button>
    </div>
    <div class="log" id="live-logs">${logLines(S.logs.slice(-limit))}</div>
  </div>`;
}

function logLines(entries) {
  if (!entries.length) return '<div class="empty"><span>Событий пока нет.</span></div>';
  return entries.map((entry) => `<div class="log-line">
    <span class="log-time">${new Date((entry.ts || 0) * 1000).toLocaleTimeString('ru-RU')}</span>
    <span class="log-level ${esc(entry.level || 'info')}">${esc(entry.level || 'info')}</span>
    <span class="log-msg">${esc(entry.message || '')}</span>
  </div>`).join('');
}

/* ------------------------------------------------------------------ */
/* Bots / audio / recordings                                           */
/* ------------------------------------------------------------------ */

function renderBots(permissions = {}) {
  const state = S.state || {};
  const legs = state.legs || [];
  const control = permissions.control ?? canControl();
  return `
    <div class="card">
      <div class="card-head">
        <div><div class="card-title">Каналы Nekto.me</div><div class="card-sub">Включайте каналы, запускайте поиск и меняйте фильтры</div></div>
        <div class="spacer"></div>
        ${control ? (state.running
          ? `<button class="btn btn-sm btn-danger" type="button" data-action="bridge-stop">${icon('stop')} Остановить</button>`
          : `<button class="btn btn-sm btn-primary" type="button" data-action="bridge-start">${icon('play')} Запустить</button>`) : '<span class="tag tag-blue">Только просмотр</span>'}
      </div>
      <div class="legs" id="legs-container">${legs.map(legCard).join('') || emptyLegs()}</div>
    </div>
    <div class="grid-2">
      ${audioCard(state)}
      <div class="card">
        <div class="card-head"><div><div class="card-title">Подсказки</div><div class="card-sub">Что делать, если канал не отвечает</div></div></div>
        <div class="stack small muted">
          <p>• Убедитесь, что мост запущен и браузеры открылись на странице Nekto.me.</p>
          <p>• Капчу решайте вручную в окне браузера — панель не обходит её.</p>
          <p>• Если канал показывает ошибку, остановите и перезапустите мост.</p>
          <p>• В демо-режиме браузеры не запускаются: это безопасный предпросмотр интерфейса.</p>
        </div>
      </div>
    </div>`;
}

function renderAudioView() {
  const state = S.state || {};
  return `
    <div class="grid-2">
      <div class="stack">
        ${audioCard(state)}
        <div class="card">
          <div class="card-head"><div><div class="card-title">Как работает звук</div><div class="card-sub">Без Discord и голосовых каналов</div></div></div>
          <div class="stack small muted">
            <p>Сервер захватывает звук из браузеров Nekto.me и отправляет его в панель по защищённому WebSocket. Браузер проигрывает поток через Web Audio.</p>
            <p>Микрофон передаётся в обратную сторону и подмешивается в аудиоканал собеседника. Разрешение на микрофон запрашивается только при включении.</p>
            <p>Запись сохраняется в WAV на сервере. Файлы доступны в разделе «Записи».</p>
          </div>
        </div>
      </div>
      <div class="stack">
        ${recordingCard()}
      </div>
    </div>`;
}

function recordingCard() {
  const state = S.state || {};
  const control = canControl() && featureEnabled('recording');
  return `<div class="card">
    <div class="card-head">
      <div><div class="card-title">Запись</div><div class="card-sub">WAV · 48 кГц · моно</div></div>
      <div class="spacer"></div>
      <span class="tag ${state.recording?.active ? 'tag-red' : ''}">${state.recording?.active ? 'REC' : 'OFF'}</span>
    </div>
    <div class="stack">
      <div class="audio-state ${state.recording?.active ? 'on' : ''}">
        <span class="dot ${state.recording?.active ? 'off' : ''}"></span>
        <span data-live="recording-state">${state.recording?.active ? `Пишем ${esc(state.recording.name)} · ${fmtDuration(state.recording.duration)}` : 'Запись выключена'}</span>
      </div>
      ${control ? (state.recording?.active
        ? `<button class="btn btn-danger" type="button" data-action="recording-stop">${icon('stop')} Остановить и сохранить</button>`
        : `<button class="btn btn-primary" type="button" data-action="recording-start">${icon('recordings')} Начать запись</button>`)
        : `<div class="notice">${featureEnabled('recording') ? 'Запись доступна операторам и администраторам.' : 'Запись отключена администратором.'}</div>`}
      <div class="hint">Запись идёт с текущего микса собеседников. Ваш микрофон в файл не попадает.</div>
    </div>
  </div>`;
}

function renderRecordings() {
  const items = S.recordings || [];
  return `<div class="card">
    <div class="card-head">
      <div><div class="card-title">Записи</div><div class="card-sub">${items.length} файлов в папке recordings</div></div>
      <div class="spacer"></div>
      <button class="btn btn-sm btn-ghost" type="button" data-action="refresh">${icon('refresh')} Обновить</button>
    </div>
    ${items.length ? `<div class="table-wrap"><table>
      <thead><tr><th>Файл</th><th>Длительность</th><th>Размер</th><th>Создан</th><th>Прослушать</th><th></th></tr></thead>
      <tbody>${items.map((item) => `<tr>
        <td class="mono">${esc(item.name)}</td>
        <td>${fmtDuration(item.duration)}</td>
        <td>${fmtBytes(item.bytes)}</td>
        <td>${fmtDate(item.created_at)}</td>
        <td><audio controls preload="none" src="/api/recordings/${encodeURIComponent(item.name)}" style="height:32px;max-width:230px"></audio></td>
        <td><div class="actions">
          <a class="btn btn-sm btn-ghost" href="/api/recordings/${encodeURIComponent(item.name)}" download="${esc(item.name)}">${icon('download')}</a>
          <button class="btn btn-sm btn-danger" type="button" data-action="recording-delete" data-name="${esc(item.name)}">${icon('trash')}</button>
        </div></td>
      </tr>`).join('')}</tbody>
    </table></div>` : `<div class="empty">${icon('recordings')}<b>Записей нет</b><span>Запустите запись в разделе «Звук».</span></div>`}
  </div>`;
}

/* ------------------------------------------------------------------ */
/* Access / applications / invites                                     */
/* ------------------------------------------------------------------ */

function renderAccess({ admin }) {
  if (admin) return renderAdminAccess();
  return renderMyAccess();
}

function renderMyAccess() {
  const items = S.applications || [];
  return `<div class="grid-2">
    <div class="card">
      <div class="card-head"><div><div class="card-title">Заявка на доступ</div><div class="card-sub">Если доступ ещё не выдан</div></div></div>
      <form class="form" data-form="application">
        <div class="field"><label>Имя</label><input name="name" required maxlength="80" value="${esc(S.user?.name || '')}"></div>
        <div class="field"><label>Контакт</label><input name="contact" required maxlength="120" placeholder="Telegram, email или телефон"></div>
        <div class="field"><label>Комментарий</label><textarea name="message" maxlength="1500"></textarea></div>
        <div class="form-error" data-error></div>
        <button class="btn btn-primary" type="submit">${icon('check')} Отправить</button>
      </form>
    </div>
    <div class="card">
      <div class="card-head"><div><div class="card-title">Мои заявки</div><div class="card-sub">Статус рассмотрения</div></div></div>
      ${items.length ? `<div class="table-wrap"><table><thead><tr><th>№</th><th>Статус</th><th>Создана</th></tr></thead><tbody>
        ${items.map((item) => {
          const [label, tone] = APP_STATUS[item.status] || ['—', ''];
          return `<tr><td>#${String(item.number).padStart(4, '0')}</td><td><span class="tag ${tone}">${esc(label)}</span></td><td>${fmtDate(item.created_at)}</td></tr>`;
        }).join('')}
      </tbody></table></div>` : `<div class="empty">${icon('access')}<b>Заявок нет</b><span>Отправьте заявку, чтобы получить доступ.</span></div>`}
    </div>
  </div>`;
}

function renderAdminAccess() {
  const items = S.applications || [];
  const invites = S.invites || [];
  const stats = S.applicationStats || { pending: 0, approved: 0, rejected: 0, total: 0 };
  return `
    <section class="stats">
      ${stat('Всего заявок', String(stats.total || 0), 'За всё время')}
      ${stat('Ожидают', String(stats.pending || 0), 'Нужно решение')}
      ${stat('Одобрены', String(stats.approved || 0), 'Выданы приглашения')}
      ${stat('Отклонены', String(stats.rejected || 0), 'Отказы')}
    </section>
    <div class="card">
      <div class="card-head"><div><div class="card-title">Заявки на доступ</div><div class="card-sub">Одобрение создаёт одноразовое приглашение</div></div></div>
      ${items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>№</th><th>Имя</th><th>Контакт</th><th>Комментарий</th><th>Статус</th><th>Создана</th><th>Действия</th></tr></thead>
        <tbody>${items.map((item) => {
          const [label, tone] = APP_STATUS[item.status] || ['—', ''];
          return `<tr>
            <td class="mono">#${String(item.number).padStart(4, '0')}</td>
            <td><b>${esc(item.name)}</b></td>
            <td class="small">${esc(item.contact)}</td>
            <td class="small muted">${esc(item.message || '—')}</td>
            <td><span class="tag ${tone}">${esc(label)}</span></td>
            <td class="small">${fmtDate(item.created_at)}</td>
            <td><div class="actions">
              ${item.status === 'pending' ? `
                <button class="btn btn-sm btn-primary" type="button" data-action="application-approve" data-id="${esc(item.id)}">${icon('check')} Одобрить</button>
                <button class="btn btn-sm btn-danger" type="button" data-action="application-reject" data-id="${esc(item.id)}">${icon('x')} Отклонить</button>` : '—'}
              ${item.invite ? `<button class="btn btn-sm btn-ghost" type="button" data-action="copy" data-value="${esc(item.invite.code)}">${icon('copy')} Код</button><button class="btn btn-sm btn-ghost" type="button" data-action="copy-invite" data-value="${esc(item.invite.code)}" title="Ссылка">${icon('link')}</button>` : ''}
            </div></td>
          </tr>`;
        }).join('')}</tbody>
      </table></div>` : `<div class="empty">${icon('access')}<b>Заявок нет</b><span>Новые заявки появятся здесь.</span></div>`}
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head"><div><div class="card-title">Приглашения</div><div class="card-sub">Одноразовые коды для регистрации</div></div></div>
        <form class="form" data-form="invite-create">
          <div class="row">
            <div class="field"><label>Роль</label><select name="role"><option value="viewer">Наблюдатель</option><option value="operator">Оператор</option><option value="admin">Администратор</option></select></div>
            <div class="field"><label>Срок, дней</label><input name="days" type="number" min="1" max="365" value="14"></div>
          </div>
          <div class="field"><label>Заметка</label><input name="note" maxlength="160" placeholder="Для кого приглашение"></div>
          <div class="form-error" data-error></div>
          <button class="btn btn-primary" type="submit">${icon('plus')} Создать приглашение</button>
        </form>
      </div>
      <div class="card">
        <div class="card-head"><div><div class="card-title">Активные коды</div><div class="card-sub">${invites.filter((item) => !item.used_by && !item.revoked).length} доступно</div></div></div>
        ${invites.length ? `<div class="invite-list">
          ${invites.map((item) => {
            const status = item.revoked ? ['Отозван', 'tag-red'] : item.used_by ? ['Использован', 'tag-blue'] : item.expires_at * 1000 < Date.now() ? ['Истёк', 'tag-amber'] : ['Активен', 'tag-green'];
            return `<div class="invite-row">
              <div class="invite-code">
                <span class="mono">${esc(item.code)}</span>
                <div class="small muted">${esc(roleName(item.role))}${item.note ? ' · ' + esc(item.note) : ''}</div>
              </div>
              <span class="tag ${status[1]}">${status[0]}</span>
              <div class="actions">
                <button class="btn btn-sm btn-ghost" type="button" data-action="copy" data-value="${esc(item.code)}" title="Скопировать код">${icon('copy')}</button>
                <button class="btn btn-sm btn-ghost" type="button" data-action="copy-invite" data-value="${esc(item.code)}" title="Скопировать ссылку">${icon('link')}</button>
                ${!item.used_by && !item.revoked ? `<button class="btn btn-sm btn-danger" type="button" data-action="invite-revoke" data-code="${esc(item.code)}" title="Отозвать">${icon('x')}</button>` : ''}
              </div>
            </div>`;
          }).join('')}
        </div>` : `<div class="empty">${icon('key')}<b>Кодов нет</b><span>Создайте приглашение или одобрите заявку.</span></div>`}
      </div>
    </div>`;
}

/* ------------------------------------------------------------------ */
/* Users / settings / logs / profile                                   */
/* ------------------------------------------------------------------ */

function renderUsers() {
  const users = S.users || [];
  return `<div class="stack">
    <div class="card">
      <div class="card-head"><div><div class="card-title">Пользователи</div><div class="card-sub">${users.length} учётных записей</div></div></div>
      <div class="table-wrap"><table>
        <thead><tr><th>Пользователь</th><th>Роль</th><th>Доступ</th><th>Активен</th><th>Последний вход</th><th></th></tr></thead>
        <tbody>${users.map((user) => `<tr>
          <td><b>${esc(user.name)}</b><div class="small muted mono">${esc(user.login)}</div></td>
          <td><select data-action="user-role" data-id="${esc(user.id)}" ${user.id === S.user.id ? 'disabled' : ''}>
            ${Object.entries(ROLE_NAMES).map(([value, label]) => `<option value="${value}" ${user.role === value ? 'selected' : ''}>${esc(label)}</option>`).join('')}
          </select></td>
          <td><span class="tag ${user.access === 'active' ? 'tag-green' : user.access === 'paused' ? 'tag-amber' : 'tag-red'}">${esc(ACCESS_NAMES[user.access] || user.access)}</span></td>
          <td><label class="switch"><input type="checkbox" data-action="user-active" data-id="${esc(user.id)}" ${user.active ? 'checked' : ''} ${user.id === S.user.id ? 'disabled' : ''}><span class="track"></span></label></td>
          <td class="small">${fmtDate(user.last_login)}</td>
          <td><div class="actions">
            <button class="btn btn-sm btn-ghost" type="button" data-action="user-reset" data-id="${esc(user.id)}" title="Сбросить пароль">${icon('key')}</button>
            <button class="btn btn-sm btn-danger" type="button" data-action="user-delete" data-id="${esc(user.id)}" ${user.id === S.user.id ? 'disabled' : ''} title="Удалить">${icon('trash')}</button>
          </div></td>
        </tr>`).join('')}</tbody>
      </table></div>
    </div>
    <div class="card" style="max-width:720px">
      <div class="card-head"><div><div class="card-title">Новый пользователь</div><div class="card-sub">Пароль можно задать или сгенерировать</div></div></div>
      <form class="form" data-form="user-create">
        <div class="field"><label>Логин</label><input name="login" required pattern="[A-Za-z0-9_.\\-]{3,32}" placeholder="newuser"></div>
        <div class="field"><label>Имя</label><input name="name" maxlength="80" placeholder="Отображаемое имя"></div>
        <div class="row">
          <div class="field"><label>Роль</label><select name="role"><option value="viewer">Наблюдатель</option><option value="operator">Оператор</option><option value="admin">Администратор</option></select></div>
          <div class="field"><label>Пароль</label><input name="password" type="text" minlength="10" placeholder="Оставьте пустым"></div>
        </div>
        <div class="form-error" data-error></div>
        <button class="btn btn-primary" type="submit">${icon('plus')} Создать</button>
      </form>
    </div>
  </div>`;
}

function renderSettings() {
  const settings = S.settings || {};
  const features = settings.features || {};
  const links = settings.links || {};
  const state = S.state || {};
  return `<div class="grid-2">
    <div class="card">
      <div class="card-head"><div><div class="card-title">Сайт</div><div class="card-sub">Тексты публичной страницы</div></div></div>
      <form class="form" data-form="settings">
        <div class="field"><label>Название</label><input name="site_name" maxlength="60" value="${esc(settings.site_name || '')}" required></div>
        <div class="field"><label>Заголовок</label><input name="tagline" maxlength="140" value="${esc(settings.tagline || '')}"></div>
        <div class="field"><label>Описание</label><textarea name="description" maxlength="1200">${esc(settings.description || '')}</textarea></div>
        <div class="row">
          <div class="field"><label>Контакт поддержки</label><input name="support_contact" maxlength="140" value="${esc(settings.support_contact || '')}"></div>
          <div class="field"><label>Ссылка Telegram</label><input name="links.telegram" maxlength="200" value="${esc(links.telegram || '')}"></div>
        </div>
        <div class="field"><label>Условия доступа</label><textarea name="access_note" maxlength="400">${esc(settings.access_note || '')}</textarea></div>
        <div class="field"><label>Объявление в панели</label><textarea name="announcement" maxlength="600">${esc(settings.announcement || '')}</textarea></div>
        <div class="field"><label>Текст о регистрации</label><textarea name="registration_note" maxlength="400">${esc(settings.registration_note || '')}</textarea></div>
        <label class="check"><input type="checkbox" name="open_registration" ${settings.open_registration ? 'checked' : ''}> Открытая регистрация без приглашения</label>
        <div class="field"><label>Возможности</label><div class="option-row">
          ${Object.entries({ recording: 'Запись', applications: 'Заявки', microphone: 'Микрофон', multi_leg: 'Несколько каналов' }).map(([key, label]) => `<label class="check"><input type="checkbox" name="feature.${key}" ${features[key] ? 'checked' : ''}> ${label}</label>`).join('')}
        </div></div>
        <div class="form-error" data-error></div>
        <button class="btn btn-primary" type="submit">${icon('check')} Сохранить</button>
      </form>
    </div>
    <div class="stack">
      <div class="card">
        <div class="card-head"><div><div class="card-title">Мост</div><div class="card-sub">Параметры запуска</div></div></div>
        <div class="table-wrap"><table><tbody>
          <tr><th>Режим</th><td>${state.mode === 'real' ? 'Боевой (Playwright)' : 'Демо'}</td></tr>
          <tr><th>Собеседников</th><td>${state.browser_count || '—'}</td></tr>
          <tr><th>Состояние</th><td>${state.running ? 'Работает' : 'Остановлен'}</td></tr>
          <tr><th>Версия</th><td class="mono">${esc(state.version || '—')}</td></tr>
        </tbody></table></div>
        <div class="hint" style="margin-top:12px">Режим и число каналов задаются переменными <span class="code">WEB_MODE</span> и <span class="code">WEB_BROWSER_COUNT</span> при запуске сервера.</div>
      </div>
      <div class="card">
        <div class="card-head"><div><div class="card-title">Безопасность</div><div class="card-sub">Рекомендации</div></div></div>
        <div class="stack small muted">
          <p>• Для внешнего доступа ставьте панель за HTTPS-прокси и включите <span class="code">WEB_SECURE_COOKIES=true</span>.</p>
          <p>• Не публикуйте панель в интернет без пароля и ограничения попыток входа.</p>
          <p>• Записи содержат голоса собеседников. Храните их в защищённой папке.</p>
        </div>
      </div>
    </div>
  </div>`;
}

function renderLogs({ admin }) {
  return `<div class="card">
    <div class="card-head">
      <div><div class="card-title">События моста</div><div class="card-sub">${S.logs.length} записей в буфере</div></div>
      <div class="spacer"></div>
      <button class="btn btn-sm btn-ghost" type="button" data-action="refresh">${icon('refresh')} Обновить</button>
    </div>
    <div class="log" id="live-logs">${logLines(S.logs.slice(-300))}</div>
  </div>
  ${admin ? `<div class="card">
    <div class="card-head"><div><div class="card-title">Аудит действий</div><div class="card-sub">Входы, изменения пользователей и настроек</div></div></div>
    ${S.audit.length ? `<div class="table-wrap"><table><thead><tr><th>Время</th><th>Кто</th><th>Действие</th><th>Объект</th><th>IP</th></tr></thead><tbody>
      ${S.audit.slice().reverse().map((entry) => `<tr>
        <td class="small">${fmtDate(entry.ts)}</td>
        <td>${esc(entry.actor)}</td>
        <td class="mono">${esc(entry.action)}</td>
        <td class="small muted">${esc(entry.target || '—')}</td>
        <td class="mono small">${esc(entry.ip || '—')}</td>
      </tr>`).join('')}
    </tbody></table></div>` : `<div class="empty"><span>Записей аудита нет.</span></div>`}
  </div>` : ''}`;
}

function renderProfile() {
  const user = S.user || {};
  return `<div class="grid-2">
    <div class="card">
      <div class="card-head"><div><div class="card-title">Профиль</div><div class="card-sub">Данные учётной записи</div></div></div>
      <div class="table-wrap"><table><tbody>
        <tr><th>Логин</th><td class="mono">${esc(user.login)}</td></tr>
        <tr><th>Имя</th><td>${esc(user.name || '—')}</td></tr>
        <tr><th>Роль</th><td><span class="tag tag-blue">${esc(roleName(user.role))}</span></td></tr>
        <tr><th>Доступ</th><td>${esc(ACCESS_NAMES[user.access] || user.access)}</td></tr>
        <tr><th>Создан</th><td>${fmtDate(user.created_at)}</td></tr>
        <tr><th>Последний вход</th><td>${fmtDate(user.last_login)}</td></tr>
      </tbody></table></div>
      <button class="btn btn-ghost" style="margin-top:16px" type="button" data-action="logout">${icon('logout')} Выйти из панели</button>
    </div>
    <div class="card">
      <div class="card-head"><div><div class="card-title">Смена пароля</div><div class="card-sub">После смены остальные сессии завершатся</div></div></div>
      <form class="form" data-form="password">
        <div class="field"><label>Текущий пароль</label><input name="current" type="password" required autocomplete="current-password"></div>
        <div class="field"><label>Новый пароль</label><input name="password" type="password" required minlength="10" autocomplete="new-password"><div class="hint">Минимум 10 символов.</div></div>
        <div class="form-error" data-error></div>
        <button class="btn btn-primary" type="submit">${icon('key')} Сменить пароль</button>
      </form>
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ */
/* Live updates                                                        */
/* ------------------------------------------------------------------ */

function setText(selector, value) {
  const node = $(selector);
  if (node) node.textContent = value;
}

function updateLive() {
  const state = S.state;
  if (!state) return;
  const pill = $('[data-live="pill"]');
  if (pill) pill.innerHTML = statusPill();

  const monitor = Math.round((state.monitor_level || 0) * 100);
  const mic = Math.round((state.mic_level || 0) * 100);
  const monitorBar = $('[data-live="monitor-bar"]');
  const micBar = $('[data-live="mic-bar"]');
  if (monitorBar) monitorBar.style.width = `${monitor}%`;
  if (micBar) micBar.style.width = `${mic}%`;
  setText('[data-live="monitor-value"]', `${monitor}%`);
  setText('[data-live="mic-value"]', `${mic}%`);

  const audioState = $('[data-live="audio-state"]');
  if (audioState) {
    const connected = Boolean(S.audio?.connected);
    audioState.classList.toggle('on', connected);
    const dot = audioState.querySelector('.dot');
    if (dot) dot.classList.toggle('on', connected);
    const text = audioState.querySelector('span:last-child');
    if (text) text.textContent = connected ? 'Аудиоканал открыт. Звук идёт в браузер.' : 'Звук не подключён. Нажмите «Подключить звук».';
  }

  const rec = state.recording || {};
  const recState = $('[data-live="recording-state"]');
  if (recState) recState.textContent = rec.active ? `Пишем ${rec.name} · ${fmtDuration(rec.duration)}` : 'Запись выключена';

  const legs = state.legs || [];
  const signature = JSON.stringify(legs);
  const container = $('#legs-container');
  if (container && signature !== S.legsSignature) {
    S.legsSignature = signature;
    container.innerHTML = legs.map(legCard).join('') || emptyLegs();
  }
  const uptime = $('[data-live="uptime"]');
  if (uptime) uptime.textContent = fmtUptime(state.started_at);
  const equalizer = $('[data-live="equalizer"]');
  if (equalizer) equalizer.classList.toggle('on', Boolean(S.audio?.connected));
  setText('[data-live="volume-value"]', `${volumePercent()}%`);

  legs.forEach((leg) => {
    setText(`[data-live="leg-state-${leg.index}"]`, leg.state || '—');
    const duration = $(`[data-live="leg-duration-${leg.index}"]`);
    if (duration) {
      const active = leg.state === 'В разговоре' && leg.started_at;
      duration.textContent = active ? `· ${fmtDuration(Date.now() / 1000 - leg.started_at)}` : '';
    }
  });
}

function updateLiveLogs() {
  const container = $('#live-logs');
  if (!container) return;
  const limit = container.dataset.limit ? Number(container.dataset.limit) : 300;
  container.innerHTML = logLines(S.logs.slice(-limit));
  container.scrollTop = container.scrollHeight;
}

/* ------------------------------------------------------------------ */
/* Actions                                                             */
/* ------------------------------------------------------------------ */

async function withBusy(button, task) {
  if (S.busy) return;
  S.busy = true;
  const previous = button?.innerHTML;
  if (button) {
    button.disabled = true;
    button.innerHTML = '<span class="spinner" style="width:16px;height:16px;border-width:2px"></span>';
  }
  try {
    await task();
  } catch (error) {
    toast(error.message || 'Ошибка', 'error');
  } finally {
    S.busy = false;
    if (button) {
      button.disabled = false;
      button.innerHTML = previous;
    }
  }
}

async function handleAction(action, node) {
  switch (action) {
    case 'logout': {
      try { await api('/api/auth/logout', { method: 'POST' }); } catch { /* ignore */ }
      S.user = null;
      S.csrf = '';
      S.state = null;
      S.logs = [];
      S.audio?.close();
      S.audio = null;
      disconnectState();
      navigate('/login');
      render();
      return;
    }
    case 'refresh': {
      await refreshState();
      await loadViewData(S.view);
      render();
      return;
    }
    case 'bridge-start':
      await withBusy(node, async () => {
        await api('/api/bridge/start', { method: 'POST' });
        toast('Запускаем мост…');
        await refreshState();
      });
      await render();
      return;
    case 'bridge-stop':
      await withBusy(node, async () => {
        await api('/api/bridge/stop', { method: 'POST' });
        toast('Мост остановлен.');
        await refreshState();
      });
      await render();
      return;
    case 'bridge-restart':
      await withBusy(node, async () => {
        await api('/api/bridge/restart', { method: 'POST' });
        toast('Перезапускаем мост…');
        await refreshState();
      });
      await render();
      return;
    case 'leg-search':
    case 'leg-next':
    case 'leg-disconnect': {
      const index = node.dataset.index;
      const path = action === 'leg-search' ? 'search' : action === 'leg-next' ? 'next' : 'disconnect';
      await withBusy(node, async () => {
        await api(`/api/legs/${index}/${path}`, { method: 'POST' });
        await refreshState();
      });
      break;
    }
    case 'leg-settings':
      await openLegSettings(Number(node.dataset.index));
      return;
    case 'audio-connect':
      await withBusy(node, async () => { await connectAudio(); });
      await render();
      return;
    case 'recording-start':
      await withBusy(node, async () => {
        await api('/api/recording/start', { method: 'POST', body: { label: 'web' } });
        toast('Запись начата.');
        await refreshState();
      });
      await render();
      return;
    case 'recording-stop':
      await withBusy(node, async () => {
        const data = await api('/api/recording/stop', { method: 'POST' });
        toast(`Запись сохранена: ${data.recording.name}`);
        await refreshState();
      });
      await render();
      return;
    case 'recording-delete': {
      if (!(await askConfirm('Удалить запись?', 'Файл будет удалён с сервера без возможности восстановления.'))) return;
      await withBusy(node, async () => {
        await api(`/api/recordings/${encodeURIComponent(node.dataset.name)}`, { method: 'DELETE' });
        S.recordings = (await api('/api/recordings')).recordings || [];
        toast('Запись удалена.');
        render();
      });
      break;
    }
    case 'copy': {
      const value = node.dataset.value || '';
      try {
        await navigator.clipboard.writeText(value);
        toast('Скопировано: ' + value);
      } catch {
        toast(value, 'success', 8000);
      }
      break;
    }
    case 'copy-invite': {
      const link = `${location.origin}${location.pathname}#/register?invite=${encodeURIComponent(node.dataset.value || '')}`;
      try {
        await navigator.clipboard.writeText(link);
        toast('Ссылка-приглашение скопирована.');
      } catch {
        toast(link, 'success', 10000);
      }
      break;
    }
    case 'application-approve':
      await withBusy(node, async () => {
        const data = await api(`/api/admin/applications/${node.dataset.id}/approve`, { method: 'POST', body: { role: 'viewer', days: 14 } });
        toast(`Одобрено. Приглашение: ${data.invite.code}`, 'success', 10000);
        await loadViewData('access');
        render();
      });
      break;
    case 'application-reject': {
      const reason = prompt('Причина отказа (необязательно):') ?? null;
      if (reason === null) return;
      await withBusy(node, async () => {
        await api(`/api/admin/applications/${node.dataset.id}/reject`, { method: 'POST', body: { reason } });
        toast('Заявка отклонена.');
        await loadViewData('access');
        render();
      });
      break;
    }
    case 'invite-revoke':
      await withBusy(node, async () => {
        await api(`/api/admin/invites/${encodeURIComponent(node.dataset.code)}`, { method: 'DELETE' });
        toast('Приглашение отозвано.');
        await loadViewData('access');
        render();
      });
      break;
    case 'user-reset':
      await withBusy(node, async () => {
        const data = await api(`/api/admin/users/${node.dataset.id}/password`, { method: 'POST' });
        alert(`Новый пароль: ${data.password}`);
        toast('Пароль сброшен.');
      });
      break;
    case 'user-delete':
      if (!(await askConfirm('Удалить пользователя?', 'Сессии пользователя будут завершены, учётная запись удалена.'))) return;
      await withBusy(node, async () => {
        await api(`/api/admin/users/${node.dataset.id}`, { method: 'DELETE' });
        S.users = (await api('/api/admin/users')).users || [];
        toast('Пользователь удалён.');
        render();
      });
      break;
    default:
      break;
  }
  updateLive();
}

function handleChange(event) {
  const node = event.target.closest('[data-action]');
  if (!node) return;
  const action = node.dataset.action;
  if (action === 'leg-enable') {
    withBusy(null, async () => {
      await api(`/api/legs/${node.dataset.index}/enable`, { method: 'POST', body: { enabled: node.checked } });
      await refreshState();
      updateLive();
    });
  } else if (action === 'monitor-toggle') {
    withBusy(null, async () => {
      await api('/api/bridge/monitor', { method: 'POST', body: { enabled: node.checked } });
      S.audio?.setMonitor(node.checked);
      await refreshState();
    });
  } else if (action === 'mic-toggle') {
    if (!canControl()) {
      node.checked = false;
      toast('Микрофон доступен операторам.', 'error');
      return;
    }
    toggleMic(node.checked).then(() => refreshState());
  } else if (action === 'user-role') {
    withBusy(null, async () => {
      await api(`/api/admin/users/${node.dataset.id}`, { method: 'PATCH', body: { role: node.value } });
      toast('Роль обновлена.');
      await loadViewData('users');
      render();
    });
  } else if (action === 'user-active') {
    withBusy(null, async () => {
      await api(`/api/admin/users/${node.dataset.id}`, { method: 'PATCH', body: { active: node.checked } });
      toast(node.checked ? 'Пользователь включён.' : 'Пользователь отключён.');
      await loadViewData('users');
      render();
    });
  }
}

async function handleSubmit(event) {
  const form = event.target.closest('form[data-form]');
  if (!form) return;
  event.preventDefault();
  const kind = form.dataset.form;
  const errorNode = form.querySelector('[data-error]');
  if (errorNode) errorNode.textContent = '';
  const data = Object.fromEntries(new FormData(form).entries());
  const submit = form.querySelector('button[type="submit"]');
  try {
    if (kind === 'login') {
      const result = await api('/api/auth/login', { method: 'POST', body: data });
      S.user = result.user;
      S.csrf = result.csrf;
      await refreshState();
      connectState();
      navigate('/app');
      render();
      toast('Добро пожаловать!');
      return;
    }
    if (kind === 'register') {
      const result = await api('/api/auth/register', { method: 'POST', body: data });
      S.user = result.user;
      S.csrf = result.csrf;
      await refreshState();
      connectState();
      navigate('/app');
      render();
      toast('Аккаунт создан.');
      return;
    }
    if (kind === 'application') {
      const result = await api('/api/applications', { method: 'POST', body: data });
      form.reset();
      toast(`Заявка #${String(result.number).padStart(4, '0')} отправлена.`, 'success', 8000);
      if (S.user) { await loadViewData('access'); render(); }
      return;
    }
    if (kind === 'invite-create') {
      const result = await api('/api/admin/invites', { method: 'POST', body: { ...data, days: Number(data.days) || 14 } });
      form.reset();
      await navigator.clipboard?.writeText(result.invite.code).catch(() => {});
      toast(`Приглашение создано: ${result.invite.code}`, 'success', 10000);
      await loadViewData('access');
      render();
      return;
    }
    if (kind === 'user-create') {
      const body = { ...data };
      if (!body.password) delete body.password;
      const result = await api('/api/admin/users', { method: 'POST', body });
      form.reset();
      alert(`Пользователь создан.\nЛогин: ${result.user.login}\nПароль: ${result.password}`);
      await loadViewData('users');
      render();
      return;
    }
    if (kind === 'settings') {
      const features = {};
      ['recording', 'applications', 'microphone', 'multi_leg'].forEach((key) => {
        features[key] = Boolean(form.querySelector(`[name="feature.${key}"]`)?.checked);
      });
      const body = {
        site_name: data.site_name,
        tagline: data.tagline,
        description: data.description,
        support_contact: data.support_contact,
        access_note: data.access_note,
        announcement: data.announcement,
        registration_note: data.registration_note,
        open_registration: Boolean(form.querySelector('[name="open_registration"]')?.checked),
        features,
        links: { telegram: data['links.telegram'] || '', email: '' },
      };
      await api('/api/admin/settings', { method: 'PUT', body });
      toast('Настройки сохранены.');
      S.settings = (await api('/api/admin/settings')).settings;
      S.public = await api('/api/public');
      render();
      return;
    }
    if (kind === 'password') {
      const result = await api('/api/auth/password', { method: 'POST', body: data });
      S.csrf = result.csrf;
      form.reset();
      toast('Пароль изменён.');
      return;
    }
    if (kind === 'leg-settings') {
      const values = {};
      $$('.option.on', form).forEach((option) => {
        const key = option.dataset.key;
        values[key] = values[key] || [];
        values[key].push(option.dataset.label);
      });
      await api(`/api/legs/${form.dataset.index}/settings`, { method: 'POST', body: { values } });
      closeModal();
      toast('Фильтры сохранены.');
      await refreshState();
      render();
      return;
    }
  } catch (error) {
    if (errorNode) errorNode.textContent = error.message;
    else toast(error.message, 'error');
  }
}

/* ------------------------------------------------------------------ */
/* Modal                                                               */
/* ------------------------------------------------------------------ */

async function openLegSettings(index) {
  try {
    const data = await api(`/api/legs/${index}/settings`);
    const groups = data.groups || {};
    const labels = {
      my_gender: 'Я',
      peer_gender: 'Собеседник',
      my_age: 'Мой возраст',
      peer_age: 'Возраст собеседника',
    };
    const body = Object.entries(groups).map(([key, rows]) => `
      <div class="field">
        <label>${esc(labels[key] || key)}</label>
        <div class="option-row" data-single="${key === 'my_gender' ? 'true' : 'false'}">
          ${(rows || []).map((row) => `<button type="button" class="option ${row.selected ? 'on' : ''}" data-key="${esc(key)}" data-label="${esc(row.label)}" ${row.disabled ? 'disabled' : ''}>${esc(row.label)}</button>`).join('')}
        </div>
      </div>`).join('');
    openModal(`Фильтры собеседника ${index + 1}`, `
      <form class="form" data-form="leg-settings" data-index="${index}">
        ${body || '<div class="notice">Настройки недоступны, пока идёт разговор. Завершите его и попробуйте снова.</div>'}
        <div class="form-error" data-error></div>
        <div class="leg-actions">
          <button class="btn btn-primary" type="submit">${icon('check')} Сохранить</button>
          <button class="btn btn-ghost" type="button" data-action="modal-close">Отмена</button>
        </div>
      </form>`);
    $$('.option', $('#modal-root')).forEach((option) => {
      option.addEventListener('click', () => {
        if (option.closest('.option-row').dataset.single === 'true') {
          $$('.option', option.closest('.option-row')).forEach((item) => item.classList.remove('on'));
          option.classList.add('on');
        } else {
          option.classList.toggle('on');
        }
      });
    });
  } catch (error) {
    toast(error.message, 'error');
  }
}

function openModal(title, body) {
  closeModal();
  const root = $('#modal-root') || document.body.appendChild(Object.assign(document.createElement('div'), { id: 'modal-root' }));
  root.innerHTML = `<div class="modal-backdrop" data-action="modal-backdrop">
    <div class="modal" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="modal-head"><h3>${esc(title)}</h3><div class="spacer"></div><button class="modal-close" type="button" data-action="modal-close" aria-label="Закрыть">${icon('x')}</button></div>
      <div class="modal-body">${body}</div>
    </div>
  </div>`;
}

function closeModal() {
  const root = $('#modal-root');
  if (root) root.innerHTML = '';
}

function askConfirm(title, text, confirmLabel = 'Удалить') {
  return new Promise((resolve) => {
    openModal(title, `
      <p class="muted">${esc(text)}</p>
      <div class="leg-actions">
        <button class="btn btn-danger" type="button" data-confirm="yes">${esc(confirmLabel)}</button>
        <button class="btn btn-ghost" type="button" data-confirm="no">Отмена</button>
      </div>`);
    const root = $('#modal-root');
    if (!root) { resolve(false); return; }
    const finish = (value) => { closeModal(); resolve(value); };
    root.querySelector('[data-confirm="yes"]')?.addEventListener('click', () => finish(true));
    root.querySelector('[data-confirm="no"]')?.addEventListener('click', () => finish(false));
  });
}

/* ------------------------------------------------------------------ */
/* Global event wiring                                                 */
/* ------------------------------------------------------------------ */

let handlersBound = false;

function ensureGlobalHandlers() {
  if (handlersBound) return;
  handlersBound = true;
  document.addEventListener('click', (event) => {
    const scroll = event.target.closest('[data-scroll]');
    if (scroll) {
      event.preventDefault();
      document.getElementById(scroll.dataset.scroll)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      return;
    }
    const nav = event.target.closest('[data-nav]');
    if (nav) {
      event.preventDefault();
      navigate(nav.dataset.nav);
      return;
    }
    const actionNode = event.target.closest('[data-action]');
    if (!actionNode) return;
    const action = actionNode.dataset.action;
    if (action === 'modal-close') { closeModal(); return; }
    if (action === 'modal-backdrop') {
      if (event.target === actionNode) closeModal();
      return;
    }
    if (actionNode.matches('input, select, textarea')) return;
    event.preventDefault();
    handleAction(action, actionNode).catch((error) => {
      if (error?.status !== 401) toast(error.message || 'Ошибка', 'error');
    });
  });
  document.addEventListener('change', handleChange);
  document.addEventListener('submit', handleSubmit);
  document.addEventListener('input', (event) => {
    const node = event.target.closest('[data-action="volume"]');
    if (!node) return;
    const value = Number(node.value);
    if (S.audio) {
      S.audio.setVolume(value);
    } else {
      localStorage.setItem('nekto_volume', String(value));
    }
    setText('[data-live="volume-value"]', `${value}%`);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeModal();
  });
}

/* ------------------------------------------------------------------ */
/* Boot                                                                */
/* ------------------------------------------------------------------ */

async function boot() {
  try {
    S.public = await api('/api/public');
  } catch (error) {
    toast('Сервер недоступен: ' + error.message, 'error');
  }
  try {
    const me = await api('/api/auth/me');
    S.user = me.user;
    S.csrf = me.csrf;
    await refreshState();
    connectState();
  } catch {
    S.user = null;
  }
  window.addEventListener('hashchange', () => { render().catch((error) => toast(error.message, 'error')); });
  render().catch((error) => toast(error.message, 'error'));
  setInterval(() => {
    if (S.stateWs && S.stateWs.readyState === WebSocket.OPEN) {
      S.stateWs.send(JSON.stringify({ type: 'ping' }));
    }
  }, 25000);
}

boot();

// ============ PER-LEG AUDIO CONTROLS INJECTED ============
function renderLegAudioControls(leg, state, control) {
  const legIndex = leg.index;
  const isMonitor = leg.monitor !== false;
  const isMic = leg.microphone !== false;
  const volume = leg.volume ?? 100;
  const micAllowed = control && featureEnabled('microphone');
  
  return `
    <div class="leg-audio-controls" data-leg="${legIndex}">
      <div class="audio-row">
        <label class="switch" title="Слушать этого собеседника">
          <input type="checkbox" data-action="leg-monitor" data-leg="${legIndex}" ${isMonitor ? 'checked' : ''}>
          <span class="track"></span>
          <span>Слушать</span>
        </label>
        <label class="switch" title="Говорить с этим собеседником">
          <input type="checkbox" data-action="leg-microphone" data-leg="${legIndex}" ${micAllowed && isMic ? 'checked' : ''} ${micAllowed ? '' : 'disabled'}>
          <span class="track"></span>
          <span>Микрофон</span>
        </label>
      </div>
      <div class="audio-row">
        <span>Громкость</span>
        <input class="range" type="range" min="0" max="100" step="1" value="${volume}" data-action="leg-volume" data-leg="${legIndex}" aria-label="Громкость собеседника ${legIndex + 1}">
        <span class="vol-value">${volume}%</span>
      </div>
    </div>
  `;
}

const originalRenderLegs = renderLegs;
function renderLegs(state, control) {
  const container = $('[data-legs]');
  if (!container) return;
  
  container.innerHTML = state.legs.map((leg, i) => {
    const enabled = leg.enabled;
    const searching = leg.state === 'Поиск' || leg.state === 'Ожидание звонка';
    const inCall = leg.state === 'В разговоре';
    const error = leg.error || leg.audio_error;
    
    let statusIcon = 'circle';
    let statusClass = 'status-off';
    if (searching) { statusIcon = 'search'; statusClass = 'status-wait'; }
    else if (inCall) { statusIcon = 'call'; statusClass = 'status-on'; }
    else if (error) { statusIcon = 'alert-triangle'; statusClass = 'status-err'; }
    
    return `
      <div class="leg ${enabled ? '' : 'disabled'}" data-leg="${i}">
        <div class="leg-head">
          <span class="leg-num">Собеседник ${i + 1}</span>
          <span class="status ${statusClass}">${icon(statusIcon)}</span>
        </div>
        <div class="leg-state">${esc(leg.state || '—')}</div>
        ${leg.peer ? `<div class="leg-peer">${esc(leg.peer)}</div>` : ''}
        ${error ? `<div class="leg-error">${esc(error)}</div>` : ''}
        
        <!-- PER-LEG AUDIO CONTROLS -->
        ${enabled ? renderLegAudioControls(leg, state, control) : ''}
        
        <div class="leg-actions">
          ${enabled && !inCall && !searching ? `<button class="btn btn-sm btn-blue" data-action="find" data-leg="${i}">${icon('search')} Найти</button>` : ''}
          ${enabled && inCall ? `<button class="btn btn-sm btn-red" data-action="disconnect" data-leg="${i}">${icon('x')} Завершить</button>` : ''}
          ${enabled && (inCall || searching) ? `<button class="btn btn-sm" data-action="next" data-leg="${i}">${icon('skip-forward')} Следующий</button>` : ''}
          ${enabled ? `<button class="btn btn-sm" data-action="settings" data-leg="${i}">${icon('sliders')} Настройки</button>` : ''}
        </div>
      </div>
    `;
  }).join('');
  
  attachLegAudioListeners();
}

function attachLegAudioListeners() {
  $$('[data-action="leg-monitor"]').forEach(node => {
    node.onchange = async () => {
      const leg = +node.dataset.leg;
      const enabled = node.checked;
      await api(`/api/leg/${leg}/audio/monitor`, { method: 'POST', body: { enabled } });
    };
  });
  
  $$('[data-action="leg-microphone"]').forEach(node => {
    node.onchange = async () => {
      const leg = +node.dataset.leg;
      const enabled = node.checked;
      await api(`/api/leg/${leg}/audio/microphone`, { method: 'POST', body: { enabled } });
    };
  });
  
  $$('[data-action="leg-volume"]').forEach(node => {
    node.oninput = () => {
      const leg = +node.dataset.leg;
      const vol = +node.value;
      const valEl = node.parentElement.querySelector('.vol-value');
      if (valEl) valEl.textContent = vol + '%';
      clearTimeout(node._debounce);
      node._debounce = setTimeout(() => {
        api(`/api/leg/${leg}/audio/volume`, { method: 'POST', body: { volume: vol } });
      }, 200);
    };
  });
}



// CSS for per-leg audio controls
if (!document.getElementById('per-leg-audio-css')) {
  const style = document.createElement('style');
  style.id = 'per-leg-audio-css';
  style.textContent = `
    .leg-audio-controls { padding: 8px 12px; background: var(--bg-tertiary); border-radius: 8px; margin: 8px 0; font-size: 13px; }
    .audio-row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
    .audio-row .switch { flex: 1; min-width: 100px; }
    .audio-row .range { flex: 1; min-width: 120px; }
    .vol-value { width: 40px; text-align: right; color: var(--muted); font-size: 12px; }
    .leg .btn { padding: 4px 10px; font-size: 12px; }
  `;
  document.head.appendChild(style);
}

