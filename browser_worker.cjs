'use strict';

const readline = require('node:readline');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const { execFileSync } = require('node:child_process');
try { os.setPriority(0, os.constants.priority.PRIORITY_NORMAL); } catch {}
const crypto = require('node:crypto');
const { chromium } = require(process.argv[2]);
const protectedLinux = process.platform === 'linux' &&
  ['browser_egress.cjs', 'browser_egress.py', 'browser-chromium'].some(name => fs.existsSync(path.join(__dirname, name)));
const applyBrowserEgress = protectedLinux ? require('./browser_egress.cjs').applyBrowserEgress : null;
const { NetworkDiagnostics } = require('./browser_network_diagnostics.cjs');

function seedZyteCa(profileDir) {
  try {
    const caPath = process.env.ZYTE_CA_PATH || path.join(__dirname, '..', 'certs', 'zyte-ca.crt');
    if (!fs.existsSync(caPath)) return;
    fs.mkdirSync(profileDir, { recursive: true });
    // Reset the NSS certificate database to an empty-password database so Chromium
    // never blocks on an unlock prompt for a password-protected NSS store.
    for (const name of ['cert9.db', 'key4.db', 'secmod.db', 'cert8.db', 'key3.db']) {
      try { fs.rmSync(path.join(profileDir, name), { force: true }); } catch {}
    }
    try { execFileSync('certutil', ['-N', '-d', `sql:${profileDir}`, '--empty-password'], { stdio: 'ignore' }); } catch {}
    try { execFileSync('certutil', ['-A', '-n', 'Zyte CA', '-t', 'C,,', '-d', `sql:${profileDir}`, '-i', caPath], { stdio: 'ignore' }); } catch {}
  } catch {}
}
const { ManualCaptchaGate } = require('./qa_manual_captcha.cjs');
const { BrowserTransport, retryRead, navigatePage } = require('./browser_transport.cjs');
const { FingerprintObserver } = require('./browser_fingerprint.cjs');
const sessions = new Map();
const launching = new Set();
const closing = new Map();
const outstanding = new Set();
const operations = new Map();
const inflightCommands = new Map();
let highestOperation = 0;
let shuttingDown = false;
let drainSessions;

function send(value) {
  if (!process.stdout.destroyed) process.stdout.write(JSON.stringify(value) + '\n');
}

function urlOnly(value) {
  try {
    const url = new URL(value);
    return `${url.protocol}//${url.host}${url.pathname.replace(/[^/]{25,}/g, '[redacted]')}`;
  } catch { return '[local]'; }
}

function event(name, source, fields = {}) {
  send({ event: name, source, ...fields });
}

function createTemporaryDirectory(profile, prefix) {
  const roots = [...new Set([os.tmpdir(), path.dirname(path.resolve(profile))])];
  const failures = [];
  for (const root of roots) {
    try {
      fs.mkdirSync(root, { recursive: true });
      return fs.mkdtempSync(path.join(root, prefix));
    } catch (error) { failures.push(`${error.code || error.name}: ${root}`); }
  }
  throw Error(`Не удалось создать временную папку Chromium: ${failures.join('; ')}`);
}

function flushReads(session, source) {
  if (!session?.readMetrics || !Object.keys(session.readMetrics).length) return;
  event('client.read_metrics', source, { observed_at_ms: Date.now(), operations: session.readMetrics,
    effect: 'browser DOM/IPC reads; no additional website HTTP request by this operation' });
  session.readMetrics = {};
  session.readMetricsAt = performance.now();
}

function buildFingerprintCdpCommands(fp) {
  const commands = [];
  
  // Override navigator properties
  const navigatorScript = `
    Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => ${fp.hardware_concurrency || 8}});
    Object.defineProperty(navigator, 'deviceMemory', {get: () => ${fp.device_memory || 8}});
    Object.defineProperty(navigator, 'maxTouchPoints', {get: () => ${fp.max_touch_points || 0}});
    Object.defineProperty(navigator, 'platform', {get: () => '${fp.platform || 'Win32}'});
    Object.defineProperty(navigator, 'language', {get: () => '${fp.language || 'ru-RU}'});
    Object.defineProperty(navigator, 'languages', {get: () => ${JSON.stringify(fp.languages || ['ru-RU', 'ru', 'en-US', 'en'])}});
    Object.defineProperty(navigator, 'doNotTrack', {get: () => ${fp.do_not_track === null ? 'null' : `'${fp.do_not_track}'`}});
    Object.defineProperty(navigator, 'connection', {get: () => ({
      effectiveType: '4g',
      rtt: ${fp.connection_rtt || 50},
      downlink: ${fp.connection_downlink || 10},
      type: '${fp.connection_type || 'ethernet'}'
    })});
  `;
  commands.push({
    method: 'Page.addScriptToEvaluateOnNewDocument',
    params: { source: navigatorScript }
  });
  
  // Override screen properties
  const screenScript = `
    Object.defineProperty(screen, 'width', {get: () => ${fp.screen_width || 1920}});
    Object.defineProperty(screen, 'height', {get: () => ${fp.screen_height || 1080}});
    Object.defineProperty(screen, 'colorDepth', {get: () => ${fp.screen_color_depth || 24}});
    Object.defineProperty(screen, 'pixelDepth', {get: () => ${fp.screen_color_depth || 24}});
    Object.defineProperty(window, 'devicePixelRatio', {get: () => ${fp.screen_pixel_ratio || 1.0}});
  `;
  commands.push({
    method: 'Page.addScriptToEvaluateOnNewDocument',
    params: { source: screenScript }
  });
  
  // Override WebGL
  const webglScript = `
    const getParameter = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function(parameter) {
      if (parameter === 37445) return '${fp.webgl_vendor || 'Google Inc. (NVIDIA)'}';
      if (parameter === 37446) return '${fp.webgl_renderer || 'ANGLE (NVIDIA, NVIDIA GeForce RTX 3080 Direct3D11 vs_5_0 ps_5_0, D3D11)'}';
      if (parameter === 37447) return '${fp.webgl_version || 'WebGL 1.0 (OpenGL ES 2.0 Chromium)'}';
      return getParameter.apply(this, arguments);
    };
    const getParameter2 = WebGL2RenderingContext.prototype.getParameter;
    WebGL2RenderingContext.prototype.getParameter = function(parameter) {
      if (parameter === 37445) return '${fp.webgl_vendor || 'Google Inc. (NVIDIA)'}';
      if (parameter === 37446) return '${fp.webgl_renderer || 'ANGLE (NVIDIA, NVIDIA GeForce RTX 3080 Direct3D11 vs_5_0 ps_5_0, D3D11)'}';
      if (parameter === 37447) return '${fp.webgl2_version || 'WebGL 2.0 (OpenGL ES 3.0 Chromium)'}';
      return getParameter2.apply(this, arguments);
    };
  `;
  commands.push({
    method: 'Page.addScriptToEvaluateOnNewDocument',
    params: { source: webglScript }
  });
  
  // Canvas fingerprint noise
  const canvasNoise = fp.canvas_noise || 0.001;
  const canvasScript = `
    const originalToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function(type, quality) {
      const ctx = this.getContext('2d');
      if (ctx) {
        const imageData = ctx.getImageData(0, 0, this.width, this.height);
        for (let i = 0; i < imageData.data.length; i += 4) {
          const noise = (Math.random() - 0.5) * ${canvasNoise} * 255;
          imageData.data[i] = Math.min(255, Math.max(0, imageData.data[i] + noise));
          imageData.data[i+1] = Math.min(255, Math.max(0, imageData.data[i+1] + noise));
          imageData.data[i+2] = Math.min(255, Math.max(0, imageData.data[i+2] + noise));
        }
        ctx.putImageData(imageData, 0, 0);
      }
      return originalToDataURL.apply(this, arguments);
    };
    const originalToBlob = HTMLCanvasElement.prototype.toBlob;
    HTMLCanvasElement.prototype.toBlob = function(callback, type, quality) {
      const ctx = this.getContext('2d');
      if (ctx) {
        const imageData = ctx.getImageData(0, 0, this.width, this.height);
        for (let i = 0; i < imageData.data.length; i += 4) {
          const noise = (Math.random() - 0.5) * ${canvasNoise} * 255;
          imageData.data[i] = Math.min(255, Math.max(0, imageData.data[i] + noise));
          imageData.data[i+1] = Math.min(255, Math.max(0, imageData.data[i+1] + noise));
          imageData.data[i+2] = Math.min(255, Math.max(0, imageData.data[i+2] + noise));
        }
        ctx.putImageData(imageData, 0, 0);
      }
      return originalToBlob.apply(this, arguments);
    };
  `;
  commands.push({
    method: 'Page.addScriptToEvaluateOnNewDocument',
    params: { source: canvasScript }
  });
  
  // Audio context fingerprint
  const audioFp = fp.audio_context_fingerprint || 0.0001;
  const audioScript = `
    const originalCreateOscillator = AudioContext.prototype.createOscillator;
    AudioContext.prototype.createOscillator = function() {
      const oscillator = originalCreateOscillator.apply(this, arguments);
      const originalStart = oscillator.start;
      oscillator.start = function() {
        oscillator.frequency.value += (Math.random() - 0.5) * ${audioFp};
        return originalStart.apply(this, arguments);
      };
      return oscillator;
    };
    const originalCreateAnalyser = AudioContext.prototype.createAnalyser;
    AudioContext.prototype.createAnalyser = function() {
      const analyser = originalCreateAnalyser.apply(this, arguments);
      const originalGetFloatFrequencyData = analyser.getFloatFrequencyData;
      analyser.getFloatFrequencyData = function(array) {
        originalGetFloatFrequencyData.apply(this, arguments);
        for (let i = 0; i < array.length; i++) {
          array[i] += (Math.random() - 0.5) * ${audioFp};
        }
      };
      return analyser;
    };
  `;
  commands.push({
    method: 'Page.addScriptToEvaluateOnNewDocument',
    params: { source: audioScript }
  });
  
  // Battery API
  const batteryScript = `
    navigator.getBattery = function() {
      return Promise.resolve({
        charging: ${fp.battery_charging !== false},
        chargingTime: ${fp.battery_charging_time || 0},
        dischargingTime: ${fp.battery_discharging_time === Infinity || fp.battery_discharging_time > 1e10 ? 'Infinity' : (fp.battery_discharging_time || 86400)},
        level: ${fp.battery_level || 1.0},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => true
      });
    };
  `;
  commands.push({
    method: 'Page.addScriptToEvaluateOnNewDocument',
    params: { source: batteryScript }
  });
  
  // Client hints headers (via fetch interception)
  if (fp.client_hints) {
    const hintHeaders = Object.entries(fp.client_hints).map(([k, v]) => `"${k}": "${v}"`).join(', ');
    const clientHintsScript = `
      const originalFetch = window.fetch;
      window.fetch = function(url, options = {}) {
        options.headers = options.headers || {};
        const hints = {${hintHeaders}};
        for (const [key, value] of Object.entries(hints)) {
          options.headers[key] = value;
        }
        return originalFetch.apply(this, [url, options]);
      };
    `;
    commands.push({
      method: 'Page.addScriptToEvaluateOnNewDocument',
      params: { source: clientHintsScript }
    });
  }
  
  return commands;
}

function observe(page, source, primary = false) {
  const requests = new Map();
  page.on('request', request => {
    if (requests.size >= 4096) requests.delete(requests.keys().next().value);
    requests.set(request, performance.now());
  });
  page.on('response', response => {
    if (response.status() >= 400) event('http.error_status', source, {
      status: response.status(), method: response.request().method(), url: urlOnly(response.url())
    });
  });
  page.on('requestfinished', request => {
    const started = requests.get(request);
    requests.delete(request);
    if (started !== undefined && performance.now() - started >= 5000) event('http.slow_request', source, {
      url: urlOnly(request.url()), duration_ms: Math.round(performance.now() - started)
    });
  });
  page.on('requestfailed', request => {
    requests.delete(request);
    event('http.request_failed', source, { url: urlOnly(request.url()), message: request.failure()?.errorText });
  });
  page.on('websocket', socket => {
    const opened = performance.now();
    let sent = 0, received = 0;
    event('site.websocket_open', source, { url: urlOnly(socket.url()) });
    socket.on('framesent', () => sent++);
    socket.on('framereceived', () => received++);
    socket.on('socketerror', error => event('site.websocket_error', source, { message: String(error) }));
    socket.on('close', () => event('site.websocket_close', source, {
      url: urlOnly(socket.url()), close_code: null, code_available: false,
      duration_ms: Math.round(performance.now() - opened), sent_frames: sent, received_frames: received
    }));
  });
  page.on('crash', () => event('browser.crash', source));
  page.on('close', () => { requests.clear(); event('browser.page_closed', source, { primary }); });
  page.on('pageerror', error => event('browser.page_error', source, { message: error.message }));
  page.on('framenavigated', frame => {
    if (frame === page.mainFrame()) event('browser.navigation', source, { url: urlOnly(frame.url()) });
  });
}

function snapshot() {
  const visible = e => !!e && !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden' &&
    (!e.checkVisibility || e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }));
  const enabled = e => visible(e) && !e.disabled && e.getAttribute('aria-disabled') !== 'true';
  const buttons = Array.from(document.querySelectorAll('button,[role=button]'));
  const match = regex => buttons.some(e => enabled(e) && regex.test((e.getAttribute('aria-label') || e.innerText || '').trim()));
  const preference = selector => {
    const group = document.querySelector(selector);
    return group?.querySelector('button') ? Array.from(group.querySelectorAll('button.checked')).map(e => e.innerText.trim()) : null;
  };
  const bodyText = document.body?.innerText || '';
  
  // Enhanced ban detection - multiple detection strategies
  let restrictionEvidence = null;
  let banned = false;
  let banType = null;
  
  // Strategy 1: Check for ban popup elements
  const banPopup = Array.from(document.querySelectorAll('.banPopup, .ban-popup, [class*="ban"][class*="popup"], [class*="ban"][class*="modal"], [id*="ban"][id*="popup"]')).some(visible);
  if (banPopup) {
    restrictionEvidence = 'visible-popup';
    banned = true;
    banType = 'popup';
  }
  
  // Strategy 2: Check for ban text in body
  if (!banned) {
    const banTextPatterns = [
      /^\s*(?:БАН|ОГРАНИЧЕНИЕ|BAN|BLOCKED|RESTRICTED)\s*$/im,
      /IP[-‑–]?адреса?[^\n]{0,70}(?:заблокирован|ограничен|blocked|banned|restricted)/im,
      /(?:ваш|your)\s+IP[-‑–]?\s*(?:адрес|address)\s+(?:заблокирован|blocked|banned)/im,
      /(?:доступ|access)\s+(?:запрещен|denied|blocked)/im,
      /(?:превышен|exceeded)\s+(?:лимит|limit)/im,
      /(?:подозрительная|suspicious)\s+(?:активность|activity)/im,
    ];
    for (const pattern of banTextPatterns) {
      if (pattern.test(bodyText)) {
        restrictionEvidence = 'page-text';
        banned = true;
        banType = 'text';
        break;
      }
    }
  }
  
  // Strategy 3: Check for specific ban elements
  if (!banned) {
    const banSelectors = [
      '.banPopup', '.ban-popup', '.banModal', '.ban-modal',
      '[class*="ban"][class*="popup"]', '[class*="ban"][class*="modal"]',
      '[id*="ban"][id*="popup"]', '[id*="ban"][id*="modal"]',
      '[class*="blocked"]', '[class*="banned"]', '[class*="restricted"]',
      '[data-ban]', '[data-blocked]',
    ];
    for (const selector of banSelectors) {
      const elements = document.querySelectorAll(selector);
      if (Array.from(elements).some(visible)) {
        restrictionEvidence = 'element';
        banned = true;
        banType = 'element';
        break;
      }
    }
  }
  
  // Strategy 4: Check for rate limit / challenge pages
  if (!banned) {
    const challengePatterns = [
      /rate.?limit/i,
      /too many requests/i,
      /подозрительная активность/i,
      /suspicious activity/i,
    ];
    for (const pattern of challengePatterns) {
      if (pattern.test(bodyText)) {
        restrictionEvidence = 'challenge';
        banned = true;
        banType = 'challenge';
        break;
      }
    }
  }

  // Enhanced CAPTCHA detection with type identification
  let captchaType = null;
  let captchaChecked = 0;
  let captchaTotal = 0;
  let captchaChallenge = false;

  // reCAPTCHA
  const recaptchaFrames = Array.from(document.querySelectorAll('iframe[title="reCAPTCHA"], iframe[src*="recaptcha"]'));
  recaptchaFrames.forEach(frame => {
    if (visible(frame)) {
      captchaType = captchaType || 'recaptcha';
      captchaTotal++;
      try {
        const anchor = frame.contentDocument?.querySelector('#recaptcha-anchor');
        if (anchor?.getAttribute('aria-checked') === 'true') captchaChecked++;
      } catch {}
    }
  });

  // hCaptcha
  const hcaptchaFrames = Array.from(document.querySelectorAll('iframe[src*="hcaptcha.com"], iframe[title*="hCaptcha" i]'));
  hcaptchaFrames.forEach(frame => {
    if (visible(frame)) {
      captchaType = captchaType || 'hcaptcha';
      captchaTotal++;
      captchaChallenge = true;
    }
  });

  // Cloudflare Turnstile
  const turnstileFrames = Array.from(document.querySelectorAll('iframe[src*="challenges.cloudflare.com"], iframe[src*="turnstile"], iframe[title*="Turnstile" i]'));
  turnstileFrames.forEach(frame => {
    if (visible(frame)) {
      captchaType = captchaType || 'turnstile';
      captchaTotal++;
      captchaChallenge = true;
    }
  });

  // Generic challenge overlays
  const overlays = Array.from(document.querySelectorAll('#mask_cap, #challenge-stage, #challenge-running, iframe[src*="/bframe"], iframe[title*="challenge" i]'));
  overlays.forEach(frame => {
    if (visible(frame)) {
      captchaChallenge = true;
      if (!captchaType) captchaType = 'generic';
    }
  });

  // Text-based CAPTCHA detection
  const textCaptcha = /^[^\S\n]*Пройдите капчу[.!]?[^\S\n]*$/im.test(bodyText) ||
    /подтвердите[,\s]+что\s+вы\s+не\s+робот|verify\s+(?:that\s+)?you\s+are\s+(?:a\s+)?human/i.test(bodyText);
  if (textCaptcha && !captchaType) captchaType = 'text';

  const captchaVisible = captchaTotal > 0 || captchaChallenge || textCaptcha;

  // Determine attention state with enhanced ban detection
  let attention = '';
  if (banned) {
    attention = 'Бан';
  } else if (captchaVisible) {
    attention = 'Пройдите капчу';
  }
  const callScreen = Array.from(document.querySelectorAll('.callScreen:not(.callFinished)')).find(visible);
  const callText = callScreen?.innerText || '';
  const connectionPhase = /(?:проблем[а-я]* с (?:интернетом|соединением)|не удалось установить соединение)/i.test(callText)
    ? 'Соединение с собеседником не установлено'
    : /обмен данными с собеседником/i.test(callText) ? 'Обмен данными с собеседником'
    : /ожидани[ея] собеседника|ожидаем собеседника/i.test(callText) ? 'Ожидание собеседника' : '';
  return {
    attention, 
    restriction_evidence: restrictionEvidence, 
    ban_type: banType,
    ban_evidence: restrictionEvidence,
    finished: visible(document.querySelector('.callScreen.callFinished')),
    connected: !!callScreen, 
    connection_phase: connectionPhase,
    searchRoute: /^#\/searching(?:[/?]|$)/.test(location.hash),
    settingsOpen: visible(document.querySelector('.user-sex')),
    start: match(/^(Начать (?:разговор|новый разговор|поиск(?:\s+собеседника)?)|Новый разговор|Следующий собеседник|Продолжить поиск)$/i) ||
      Array.from(document.querySelectorAll('#searchCompanyBtn,.callScreen__findBtn')).some(enabled),
    end: match(/^(Завершить(?: разговор| звонок)?|Закончить разговор|Отключиться)$/i),
    searching: visible(document.querySelector('.chat-step.scan')) || match(/^(Остановить поиск|Отменить поиск)$/i) ||
      Array.from(document.querySelectorAll('.stop-scan-button,.btnNektoLink')).some(e => enabled(e) && /Остановить поиск|Отменить поиск/i.test(e.innerText || '')),
    reconnect: Array.from(document.querySelectorAll('.chat-step.connect.error-1 .opened-label,[role="dialog"],.modal,.dialog')).some(e =>
      visible(e) && /Вас\s+долго\s+не\s+было|слишком\s+долго\s+(?:не\s+были|отсутствовали)|(?:восстановить\s+(?:связь|соединение)|подключиться\s+снова)\s*\?/i.test(e.innerText || '')),
    peer_preferences: { age: preference('.peer-age'), gender: preference('.peer-sex') },
    captcha: captchaVisible ? { 
      type: captchaType, 
      visible: captchaTotal > 0, 
      challenge: captchaChallenge,
      checked: captchaChecked,
      total: captchaTotal,
      solved: captchaTotal > 0 && captchaChecked === captchaTotal && !captchaChallenge
    } : null
  };
}

function locator(page, spec, depth = 0) {
  if (!spec || depth > 20) throw Error('Invalid locator');
  if (spec.kind === 'css') return page.locator(spec.selector);
  if (spec.kind === 'role') return page.getByRole(spec.role, { name: new RegExp(spec.pattern, spec.flags || '') });
  if (spec.kind === 'nth') return locator(page, spec.parent, depth + 1).nth(spec.index);
  if (spec.kind === 'or') return locator(page, spec.left, depth + 1).or(locator(page, spec.right, depth + 1));
  if (spec.kind === 'filter') return locator(page, spec.parent, depth + 1).filter({ hasText: new RegExp(spec.pattern, spec.flags || '') });
  if (spec.kind === 'childRole') return locator(page, spec.parent, depth + 1).getByRole(spec.role, { name: new RegExp(spec.pattern, spec.flags || '') });
  throw Error('Unsupported locator');
}

async function closeSession(id) {
  if (closing.has(id)) return await closing.get(id);
  const session = sessions.get(id);
  if (!session) return;
  sessions.delete(id);
  const pending = disposeSession(session);
  closing.set(id, pending);
  try { await pending; }
  finally { closing.delete(id); }
}

async function disposeSession(session) {
  if (!session.closing) session.closing = Promise.resolve().then(async () => {
    session.captcha?.close();
    session.fingerprint?.close();
    await session.transport?.close();
    flushReads(session, session.source);
    await Promise.allSettled((session.diagnostics || []).map(observer => observer.close()));
    try {
      if (session.context && session.context !== session.owner) await session.context.close();
    } finally {
      try { await session.owner.close(); }
      finally {
        await removeTemporaryDirectories(session.temporaryDirectories);
      }
    }
  });
  return await session.closing;
}

async function removeTemporaryDirectories(directories) {
  await Promise.all(directories.map(directory => fs.promises.rm(directory,
    { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })));
}

async function selectMicrophone(session, name, origin, force = false) {
  const url = new URL(origin);
  if (!['http:', 'https:'].includes(url.protocol) || url.origin !== origin) throw Error('Invalid microphone origin');
  if (!name || typeof name !== 'string') throw Error('Invalid microphone name');
  if (session.microphoneTask) await session.microphoneTask;
  if (!force && session.microphone?.name === name && session.microphone.origin === origin) return 'configured';
  session.microphoneTask = (async () => {
    const settings = await session.owner.newPage();
    try {
      await settings.goto('chrome://settings/content/microphone', { waitUntil: 'domcontentloaded', timeout: 8000 });
      const picker = settings.locator('select#mediaPicker,select#defaultDevice').first();
      const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const option = picker.locator('option').filter({ hasText: new RegExp(`^${escaped}(?: \\(|$)`) }).first();
      await option.waitFor({ state: 'attached', timeout: 6000 });
      const value = await option.getAttribute('value');
      await picker.selectOption(value, { timeout: 3000 });
      if (await picker.inputValue() !== value) throw Error('Virtual microphone selection was not confirmed');
      await session.context.grantPermissions(['microphone'], { origin });
      session.microphone = { name, origin };
      return 'selected';
    } catch (error) {
      session.microphone = null;
      throw Error(`Не удалось выбрать виртуальный микрофон «${name}»: ${error.message}`);
    } finally { await settings.close().catch(() => {}); }
  })();
  try { return await session.microphoneTask; }
  finally { session.microphoneTask = null; }
}

async function verifyExtensions(context, directories, warnings) {
  let tab;
  try {
    tab = await context.newPage();
    await tab.goto('chrome://extensions/', { timeout: 3000 });
    const installed = await tab.evaluate(async () => {
      const items = await chrome.developerPrivate.getExtensionsInfo({ includeDisabled: true, includeTerminated: true });
      return items.map(({ name, version, id, path, state }) => ({ name, version, id, path, state }));
    });
    const enabled = [];
    for (const directory of directories) {
      const item = installed.find(candidate => {
        if (!candidate.path) return false;
        try {
          const relative = path.relative(directory, path.resolve(candidate.path));
          return relative === '' || (!relative.startsWith('..') && !path.isAbsolute(relative));
        } catch {
          return false;
        }
      });
      if (item?.state === 'ENABLED') {
        enabled.push({ name: item.name, version: item.version, id: item.id });
      } else {
        const reason = item ? `состояние ${item.state}` : 'нет в списке chrome://extensions';
        warnings.push(`${path.relative(__dirname, directory)}: Chromium не включил расширение (${reason}).`);
      }
    }
    return enabled;
  } catch (error) {
    warnings.push(`Не удалось проверить список расширений в Chromium: ${error.message}`);
    return [];
  } finally {
    await tab?.close().catch(() => {});
  }
}

async function dispatch(method, args) {
  if (method === 'ping') return { version: require(path.join(process.argv[2], 'package.json')).version, ipc: 'stdio' };
  if (method === 'launch') {
    if (shuttingDown) throw Error('Worker shutting down');
    if (sessions.has(args.session) || launching.has(args.session) || closing.has(args.session)) throw Error('Session already exists');
    launching.add(args.session);
    let context, owner;
    const temporaryDirectories = [];
    try {
      const options = { headless: !!args.headless, viewport: null, timeout: 120000 };
      options.args = ['--password-store=basic'];
      if (process.platform === 'linux' && !options.headless) {
        const wayland = process.env.WAYLAND_DISPLAY || '';
        const runtime = process.env.XDG_RUNTIME_DIR || '';
        const waylandSocket = wayland.startsWith('/') ? wayland : path.join(runtime, wayland);
        let displayAvailable = !!process.env.DISPLAY;
        try { displayAvailable ||= !!wayland && fs.statSync(waylandSocket).isSocket(); } catch {}
        if (!displayAvailable) throw Error('Нет доступного рабочего стола. Запустите бота из открытого терминала RDP/VNC; Xvfb создаёт невидимые окна.');
      }
      const extensionDirs = new Set();
      const extensionWarnings = [];
      for (const directory of args.extensionDirs || []) {
        try {
          const resolved = fs.realpathSync(directory);
          if (resolved.includes(',')) throw Error('путь для Chromium не может содержать запятую');
          extensionDirs.add(resolved);
        } catch (error) {
          extensionWarnings.push(`${directory}: ${error.message}`);
        }
      }
      const loadExtensions = extensionDirs.size > 0;
      if (args.lowMemory === true) options.args = ['--disable-sync', '--disable-default-apps',
        '--disable-background-mode', '--no-first-run', '--no-default-browser-check', '--wm-window-animations-disabled',
        '--disk-cache-size=67108864', '--media-cache-size=16777216'];
      if (args.lowMemory === true && !loadExtensions) options.args.push('--disable-extensions');
      if (loadExtensions) {
        const directories = [...extensionDirs].join(',');
        options.artifactsDir = createTemporaryDirectory(args.profile, 'kapitoshka-artifacts-');
        temporaryDirectories.push(options.artifactsDir);
        options.ignoreDefaultArgs = ['--disable-extensions'];
        options.args = [...(options.args || []), `--disable-extensions-except=${directories}`, `--load-extension=${directories}`];
      }

      // Use real audio devices (no fake flags)
      // For headless or when using virtual audio, allow disabling GPU
      if (args.headless) {
        options.args = [...(options.args || []), '--use-fake-ui-for-media-stream'];
      }
      const rendering = process.env.KAPITOSHKA_SOFTWARE_RENDERING;
      const displayNumber = (process.env.DISPLAY || '').match(/^:(\d+)/)?.[1];
      const remoteDisplay = process.env.KAPITOSHKA_PRIVATE_AUDIO === '1' || process.env.XRDP_SESSION === '1' ||
        !!process.env.VNCDESKTOP || process.env.KAPITOSHKA_XVFB_ACTIVE === '1' ||
        !!displayNumber && displayNumber !== '0';
      if (process.platform === 'linux' && !options.headless) {
        const software = rendering === '1' || (rendering !== '0' && remoteDisplay);
        const configured = process.env.KAPITOSHKA_OZONE_PLATFORM;
        const platform = ['wayland', 'x11'].includes(configured) ? configured
          : !process.env.DISPLAY && process.env.WAYLAND_DISPLAY ? 'wayland'
          : software && process.env.DISPLAY ? 'x11' : null;
        if (software) options.args = [...(options.args || []), '--disable-gpu'];
        if (platform) options.args = [...(options.args || []), `--ozone-platform=${platform}`];
      }
      if (!Array.isArray(options.args) || !options.args.includes('--password-store=basic')) {
        options.args = [...(options.args || []), '--password-store=basic'];
      }
      const proxy = protectedLinux
        ? applyBrowserEgress(options, args.executable || chromium.executablePath(), args.proxy)
        : args.proxy;
      if (protectedLinux && args.proxy && proxy?.server !== args.proxy.server) {
        throw Error(`Сетевая изоляция использует другой прокси. Настройте browser_egress на ${args.proxy.server}. Запуск остановлен.`);
      }
      if (!protectedLinux) {
        if (proxy) {
          options.proxy = proxy;
          options.args = [...(options.args || []), '--disable-quic', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'];
        }
        if (args.executable) options.executablePath = args.executable;
        else options.executablePath = chromium.executablePath();
      }
      if (args.audioEnvironment) options.env = { ...(options.env || process.env), ...Object.fromEntries(Object.entries(args.audioEnvironment).filter(([key]) => ['PULSE_SINK', 'PULSE_SOURCE'].includes(key))) };
      
      // Apply fingerprint configuration if provided
      let fingerprintCdpCommands = [];
      if (args.fingerprint) {
        const fp = args.fingerprint;
        // Build CDP commands for fingerprint
        fingerprintCdpCommands = buildFingerprintCdpCommands(fp);
      }
      
      if (args.private) {
        const temporaryProfile = createTemporaryDirectory(args.profile, 'kapitoshka-private-');
        temporaryDirectories.push(temporaryProfile);
        seedZyteCa(temporaryProfile);
        owner = await chromium.launchPersistentContext(temporaryProfile, options);
        context = loadExtensions ? owner : await owner.browser().newContext({ viewport: null, ...(proxy ? { proxy } : {}) });
      } else {
        fs.mkdirSync(args.profile, { recursive: true });
        seedZyteCa(args.profile);
        context = owner = await chromium.launchPersistentContext(args.profile, options);
      }
      
      const page = context.pages().find(opened => !opened.url().startsWith('chrome-extension:')) || await context.newPage();
      
      // Apply fingerprint via CDP on the main context
      if (fingerprintCdpCommands.length > 0) {
        const cdp = await context.newCDPSession(page);
        for (const cmd of fingerprintCdpCommands) {
          try {
            await cdp.send(cmd.method, cmd.params);
          } catch (e) {
            console.warn('[WARN] Failed to apply fingerprint CDP command:', e.message);
          }
        }
        await cdp.detach();
      }
      
      const cdp = await context.browser().newBrowserCDPSession();
      let pids, browserPid;
      try {
        const processes = (await cdp.send('SystemInfo.getProcessInfo')).processInfo;
        pids = processes.map(item => item.id);
        browserPid = processes.find(item => item.type === 'browser')?.id;
        if (protectedLinux) {
          const group = fs.readFileSync(`/proc/${browserPid}/cgroup`, 'utf8').trim();
          if (!/^0::\/system\.slice\/nektome-browser-[a-f0-9]{32}\.scope$/m.test(group)) {
            throw Error('Chromium запустился без сетевой изоляции. Сессия закрыта.');
          }
        }
      } finally { await cdp.detach(); }
      const extensions = loadExtensions ? await verifyExtensions(context, extensionDirs, extensionWarnings) : [];
      if (shuttingDown) throw Error('Worker shutting down');
      if (!options.headless) await page.bringToFront();
      if (args.private && !loadExtensions) await Promise.all(owner.pages().map(opened => opened.close()));
      const session = { context, owner, page, temporaryDirectories, source: args.session };
      if (args.qaMode === true) {
        session.captcha = new ManualCaptchaGate(page, args.session, event);
        page.on('framenavigated', frame => { if (frame === page.mainFrame()) session.captcha.reset(); });
        page.on('close', () => session.captcha.close());
        session.captcha.start();
      }
      if (args.microphone) await selectMicrophone(session, args.microphone, args.origin);
      if (args.audioEnvironment?.PULSE_SOURCE) {
        const origin = new URL(args.origin);
        if (!['http:', 'https:'].includes(origin.protocol) || origin.origin !== args.origin) throw Error('Invalid microphone origin');
        await context.grantPermissions(['microphone'], { origin: origin.origin });
      }
      // Grant microphone/camera permissions for web app origin (fixes no permission prompt / no audio)
      if (args.origin) {
        const originUrl = new URL(args.origin);
        if (['http:', 'https:'].includes(originUrl.protocol)) {
          await context.grantPermissions(['microphone', 'camera'], { origin: originUrl.origin });
        }
      }
      if (shuttingDown) throw Error('Worker shutting down');
      sessions.set(args.session, session);
      session.diagnostics = [];
      session.fingerprint = new FingerprintObserver(page, args.session, path.resolve(args.profile), event);
      session.transport = new BrowserTransport(page, args.session, event);
      session.transport.fingerprint = session.fingerprint;
      try { await session.transport.start(); }
      catch (error) {
        event('session.observer_error', args.session, { stage: 'transport-attach', error_type: error.name });
        await session.transport.close();
      }
      if (args.diagnostics) {
        session.readMetrics = {};
        session.readMetricsAt = performance.now();
        event('client.session_start',args.session,{ observed_at_ms:Date.now(),private:!!args.private,
          standard_automation:true,microphone_configured:!!args.microphone,
          startup_operations:['stock Playwright launch','CDP process inventory','optional browser microphone setting','passive network observer'] });
        const attach = async opened => {
          const observer = new NetworkDiagnostics(opened,`${args.session}/page-${session.diagnostics.length+1}`,event);
          session.diagnostics.push(observer);
          try { await observer.start(); }
          catch (error) { event('network.observer_error',args.session,{ stage:'attach',error_type:error.name }); await observer.close(); }
        };
        await attach(page);
        context.on('page',opened => attach(opened).catch(() => {}));
      }
      context.on('page', opened => observe(opened, args.session));
      for (const opened of context.pages()) observe(opened, args.session, opened === page);
      context.on('close', () => {
        event('browser.context_closed', args.session);
        closeSession(args.session).catch(error => event('browser.cleanup_error', args.session, { message: error.message }));
      });
      return { session: args.session, pids, browserPid, automation_connected: true, microphone: session.microphone?.name || null,
        extensions, extensionWarnings };
    } catch (error) {
      try {
        if (sessions.has(args.session) || closing.has(args.session)) await closeSession(args.session);
        else {
          if (context && context !== owner) await context.close().catch(() => {});
          if (owner) await owner.close().catch(() => {});
          await removeTemporaryDirectories(temporaryDirectories);
        }
      } catch (cleanupError) {
        event('browser.cleanup_error', args.session, { message: cleanupError.message });
      }
      throw error;
    } finally { launching.delete(args.session); }
  }
  if (method === 'close') { await closeSession(args.session); return null; }
  if (method === 'shutdown') {
    await closeAllSessions();
    return null;
  }
  const session = sessions.get(args.session);
  if (!session || session.page.isClosed()) throw Error('Browser page is closed');
  const page = session.page;
  if (method === 'diagnostic_mark') {
    if (!['manual-search','manual-stop','idle','test-start','captcha-1-passed','captcha-2-passed','captcha-1-shown','captcha-2-shown','captcha-failed'].includes(args.name)) throw Error('Invalid diagnostic mark');
    for (const observer of session.diagnostics) observer.action(args.name);
    return null;
  }
  if (method === 'microphone') return await selectMicrophone(session, args.name, args.origin, !!args.force);
  if (method === 'goto') {
    const url = new URL(args.url);
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw Error('Invalid page URL');
    if (session.captcha && (await sessionSnapshot(session)).attention) throw Error('Прогон приостановлен. Проверьте страницу вручную.');
    for (const observer of session.diagnostics) observer.action('navigate');
    await navigatePage(page, args.url, session.source, event, async () => {
      const state = await sessionSnapshot(session);
      return !state.attention && !session.transport?.state().restricted;
    });
    return null;
  }
  if (method === 'snapshot') return await sessionSnapshot(session);
  if (method === 'recover_connection') {
    const state = await sessionSnapshot(session);
    const transport = session.transport?.state();
    if (state.attention) throw Error(state.attention);
    if (!transport?.reconnect_due || transport.outage_id !== args.outage) return 'not-needed';
    if (state.connected || state.searching || state.end || state.searchRoute || state.settingsOpen) return 'busy';
    session.transport.incident('reconnect-attempt', { outage_id: transport.outage_id, action: 'browser-reload' });
    await page.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
    return 'reloaded';
  }
  if (method === 'recheck_manual_captcha') {
    if (!session.captcha) throw Error('QA_MODE is disabled');
    if ((await page.evaluate(snapshot)).attention === 'Бан') {
      session.captcha.abort();
      throw Error('Бан');
    }
    return await session.captcha.operatorCheck();
  }
  if (method === 'wait_manual_captcha') {
    if (!session.captcha) throw Error('QA_MODE is disabled');
    const state = await sessionSnapshot(session);
    if (state.attention === 'Бан') throw Error('Бан');
    const result = session.captcha.state().status === 'waiting' ? await session.captcha.task : session.captcha.state();
    if (result.blocked) {
      const error = Error('Ручная CAPTCHA пока не пройдена. Прогон приостановлен; повторная проверка через 5 секунд или по Enter в CMD.');
      error.name = 'ManualCaptchaRequired';
      throw error;
    }
    return result;
  }
  if (method === 'reload') {
    const state = await sessionSnapshot(session);
    if (state.attention) throw Error(state.attention);
    for (const observer of session.diagnostics) observer.action('reload');
    await page.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
    return null;
  }
  if (method === 'read') {
    if (args.kind === 'readyState') return await page.evaluate(() => document.readyState);
    if (args.kind === 'settings') return await page.evaluate(() => {
      const menu = document.querySelector('.user-sex');
      if (!menu?.getClientRects().length || getComputedStyle(menu).visibility === 'hidden' ||
          (menu.checkVisibility && !menu.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }))) return null;
      const groups = { my_gender: '.user-sex', peer_gender: '.peer-sex', my_age: '.user-age', peer_age: '.peer-age' };
      return Object.fromEntries(Object.entries(groups).map(([key, selector]) =>
        [key, Array.from(document.querySelectorAll(selector + ' button'), e => ({
          label: e.innerText.trim(), selected: e.classList.contains('checked'), disabled: e.disabled || e.classList.contains('disabled')
        }))]));
    });
    if (args.kind === 'selected' || args.kind === 'disabled') {
      const element = page.locator(args.selector).nth(args.index);
      return await element.evaluate((e, kind) => kind === 'selected' ? e.classList.contains('checked') : e.disabled || e.classList.contains('disabled'), args.kind);
    }
    throw Error('Unsupported DOM read');
  }
  if (method === 'locator') {
    const element = locator(page, args.spec);
    if (args.operation === 'count') return await element.count();
    if (args.operation === 'visible') return await element.isVisible();
    if (args.operation === 'enabled') return await element.isEnabled({ timeout: 1000 });
    if (args.operation === 'text') return await element.innerText({ timeout: 1000 });
    if (args.operation === 'value') return await element.inputValue({ timeout: 1000 });
    if (args.operation === 'click') {
      const state = await sessionSnapshot(session);
      if (state.attention) throw Error(state.attention);
      for (const observer of session.diagnostics) observer.action('button-click');
      try { await element.click({ timeout: Math.min(4000, args.timeout || 2000) }); }
      catch (error) {
        if (error.name === 'TimeoutError') {
          const current = await sessionSnapshot(session).catch(() => null);
          if (current?.attention) throw Error(current.attention);
          error.name = 'ActionUnconfirmed';
          error.message = 'Playwright не подтвердил нажатие; проверьте состояние страницы.';
        }
        throw error;
      }
      return null;
    }
    throw Error('Unsupported locator operation');
  }
  throw Error('Unsupported IPC command');
}

async function sessionSnapshot(session) {
  const state = await session.page.evaluate(snapshot);
  state.transport = session.transport?.state() || null;
  if (state.transport?.interaction_blocked && !state.attention) {
    state.attention = state.transport.restricted === 'CAPTCHA redirect' ? 'Пройдите капчу' : state.transport.restricted;
  }
  if (session.captcha) {
    if (state.attention === 'Бан') session.captcha.abort();
    else {
      state.qa_captcha = await session.captcha.refresh();
      if (!state.attention && state.qa_captcha.blocked) state.attention = 'Пройдите капчу';
    }
  }
  if (state.attention && (state.attention !== session.lastAttention ||
      state.restriction_evidence !== session.lastRestrictionEvidence)) {
    const evidence = { attention: state.attention, restriction_evidence: state.restriction_evidence ??
      (state.transport?.interaction_blocked ? 'transport' : null) };
    session.transport?.incident('page-restriction', evidence);
    if (session.fingerprint?.pending) {
      const generation = session.fingerprint.generation;
      session.fingerprint.chain.then(() => {
        if (!session.fingerprint.closed && generation === session.fingerprint.generation)
          session.transport?.incident('restriction-fingerprint-context', evidence);
      }).catch(() => {});
    }
  }
  session.lastAttention = state.attention;
  session.lastRestrictionEvidence = state.restriction_evidence;
  return state;
}

const lines = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
lines.on('line', line => {
  if (line.length > 10485760) {
    event('ipc.protocol_error', 'worker', { message: 'IPC limit exceeded' });
    lines.close();
    return;
  }
  let command;
  try { command = JSON.parse(line); } catch { event('ipc.protocol_error', 'worker'); return; }
  if (!Number.isSafeInteger(command.id) || command.id <= 0 || typeof command.method !== 'string') return;
  const signature = crypto.createHash('sha256').update(JSON.stringify([command.method, command.args || {}],
    (_, value) => value && typeof value === 'object' && !Array.isArray(value) ?
      Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value)).digest('hex');
  const previous = operations.get(command.id);
  if (previous) {
    event('ipc.duplicate_suppressed', command.args?.session || 'worker', { operation: command.id,
      method: command.method, conflict: previous.signature !== signature, scope: 'same-operation-id' });
    if (previous.signature !== signature) send({ id: command.id, error: { type: 'ReplayConflict', message: 'IPC operation id reused with different parameters' } });
    else previous.task.then(send);
    return;
  }
  if (command.id <= highestOperation) {
    send({ id: command.id, error: { type: 'ReplayExpired', message: 'Expired IPC operation; check current state before a new action' } });
    return;
  }
  const duplicate = inflightCommands.get(signature);
  if (outstanding.size >= 64 && !duplicate) {
    send({ id: command.id, error: { type: 'QueueBusy', message: 'IPC queue is full; no action dispatched' } });
    return;
  }
  highestOperation = command.id;
  const entry = { signature, done: false };
  const task = Promise.resolve().then(async () => {
    if (duplicate) {
      event('ipc.duplicate_suppressed', command.args?.session || 'worker', { operation: command.id,
        method: command.method, scope: 'identical-inflight-command' });
      const result = await duplicate.task;
      return { ...result, id: command.id };
    }
    const args = command.args || {};
    const session = sessions.get(args.session);
    const enabled = !!session?.diagnostics?.length;
    const read = command.method === 'snapshot' || command.method === 'read' || command.method === 'locator' && args.operation !== 'click';
    const observed = enabled && !read && ['goto','reload','microphone','locator','diagnostic_mark'].includes(command.method);
    const started = performance.now();
    const target = command.method === 'locator' ? crypto.createHash('sha256').update(JSON.stringify(args.spec || null)).digest('hex').slice(0,16) : null;
    if (observed) event('client.command_start',args.session,{ observed_at_ms:Date.now(),operation:command.id,method:command.method,
      action:args.operation || null,target,force:!!args.force,
      effect:command.method==='locator' ? 'page-input' : command.method==='goto' || command.method==='reload' ? 'navigation' :
        command.method==='microphone' ? 'browser-audio-setting' : 'local-log-mark' });
    try {
      const result = await retryRead(command.method, args, () => dispatch(command.method, args), event);
      if (observed) event('client.command_end',args.session,{ observed_at_ms:Date.now(),operation:command.id,
        method:command.method,target,outcome:'completed',duration_ms:Math.round(performance.now()-started),
        setting_result:command.method==='microphone' ? result : null });
      return { id: command.id, result };
    } catch (error) {
      if (observed) event('client.command_end',args.session,{ observed_at_ms:Date.now(),operation:command.id,
        method:command.method,target,outcome:'failed-or-unconfirmed',duration_ms:Math.round(performance.now()-started),error_type:error.name });
      return { id: command.id, error: { type: error.name, message: error.message } };
    } finally {
      if (enabled && read) {
        const key = command.method==='locator' ? `locator-${args.operation}` : command.method;
        session.readMetrics[key] = (session.readMetrics[key] || 0)+1;
        if (performance.now()-session.readMetricsAt>=10000) flushReads(session,args.session);
      }
    }
  });
  entry.task = task;
  operations.set(command.id, entry);
  if (!duplicate) inflightCommands.set(signature, entry);
  outstanding.add(task);
  task.then(response => {
    entry.done = true;
    outstanding.delete(task);
    if (inflightCommands.get(signature) === entry) inflightCommands.delete(signature);
    for (const [id, cached] of operations) {
      if (operations.size <= 256) break;
      if (cached.done) operations.delete(id);
    }
    send(response);
  });
});

function closeAllSessions() {
  shuttingDown = true;
  drainSessions ??= Promise.allSettled([...closing.values(), ...Array.from(sessions.keys(), closeSession)]);
  return drainSessions;
}

async function shutdown() {
  await closeAllSessions();
  await Promise.allSettled(Array.from(outstanding));
}

lines.on('close', () => shutdown().finally(() => process.exit(0)));
process.on('SIGTERM', () => shutdown().finally(() => process.exit(0)));
process.stdout.on('error', () => shutdown().finally(() => process.exit(1)));
send({ event: 'ipc.ready', source: 'worker', ipc: 'stdio' });
