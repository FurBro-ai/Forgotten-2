'use strict';

(() => {
  const fields = ['webgl.vendor', 'webgl.renderer', 'canvas.hash', 'audio.hash', 'hardwareConcurrency', 'deviceMemory', 'languages', 'plugins', 'timezone', 'webdriver', 'userAgent'];
  const button = document.querySelector('#measure');
  const status = document.querySelector('#status');
  const body = document.querySelector('#values');
  const mode = new URL(location.href).searchParams.get('mode');
  const display = value => typeof value === 'string' ? value : JSON.stringify(value);
  let running = false;

  async function hash(bytes) {
    const result = await crypto.subtle.digest('SHA-256', bytes);
    return [...new Uint8Array(result)].map(item => item.toString(16).padStart(2, '0')).join('');
  }

  function webgl() {
    const canvas = document.createElement('canvas');
    const context = canvas.getContext('webgl');
    if (!context) return { 'webgl.vendor': 'unavailable', 'webgl.renderer': 'unavailable' };
    const debug = context.getExtension('WEBGL_debug_renderer_info');
    return {
      'webgl.vendor': debug ? context.getParameter(debug.UNMASKED_VENDOR_WEBGL) : 'extension unavailable',
      'webgl.renderer': debug ? context.getParameter(debug.UNMASKED_RENDERER_WEBGL) : 'extension unavailable'
    };
  }

  async function canvasHash() {
    const canvas = document.createElement('canvas');
    canvas.width = 280;
    canvas.height = 90;
    const context = canvas.getContext('2d');
    if (!context) throw Error('2D canvas unavailable');
    context.fillStyle = '#e3ebf2';
    context.fillRect(0, 0, 280, 90);
    context.fillStyle = '#165b91';
    context.font = '18px sans-serif';
    context.fillText('KapiToshka localhost QA 012345', 8, 35);
    context.strokeStyle = '#a43c45';
    context.beginPath();
    context.arc(140, 50, 24, 0, Math.PI * 1.8);
    context.stroke();
    return await hash(new TextEncoder().encode(canvas.toDataURL('image/png')));
  }

  async function audioHash() {
    if (!window.OfflineAudioContext) throw Error('OfflineAudioContext unavailable');
    const context = new OfflineAudioContext(1, 4096, 44100);
    const oscillator = context.createOscillator();
    oscillator.type = 'sine';
    oscillator.frequency.value = 440;
    oscillator.connect(context.destination);
    oscillator.start();
    let timer;
    try {
      const buffer = await Promise.race([
        context.startRendering(),
        new Promise((_, reject) => { timer = setTimeout(() => reject(Error('offline render timeout')), 12000); })
      ]);
      return await hash(buffer.getChannelData(0).slice().buffer);
    } finally { clearTimeout(timer); }
  }

  function render(report) {
    body.replaceChildren();
    for (const field of fields) {
      const row = document.createElement('tr');
      for (const value of [field, display(report.native[field]), display(report.view[field]) + (report.sources[field] === 'fixture' ? ' [синтетика]' : ' [нативное]')]) {
        const cell = document.createElement('td');
        cell.textContent = value;
        row.append(cell);
      }
      body.append(row);
    }
  }

  async function measure() {
    if (running) return;
    running = true;
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    status.className = '';
    status.textContent = 'Измеряем WebGL, canvas и офлайн-аудио…';
    delete window.__STAND_REPORT__;
    try {
      if (!['playwright', 'chrome'].includes(mode)) throw Error('Откройте адрес, выданный локальным запуском стенда.');
      const native = {
        ...webgl(), hardwareConcurrency: navigator.hardwareConcurrency ?? 'unsupported',
        deviceMemory: navigator.deviceMemory ?? 'unsupported', languages: [...navigator.languages],
        plugins: [...navigator.plugins].map(item => item.name), timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        webdriver: navigator.webdriver, userAgent: navigator.userAgent
      };
      const errors = [];
      await Promise.all([['canvas.hash', canvasHash], ['audio.hash', audioHash]].map(async ([field, operation]) => {
        try { native[field] = await operation(); }
        catch (error) { native[field] = 'unavailable'; errors.push({ field, message: error.message }); }
      }));
      const fixture = window.__LOCAL_STAND_FIXTURE__ || {};
      const view = { ...native };
      const sources = Object.fromEntries(fields.map(field => [field, 'native']));
      for (const field of ['webgl.vendor', 'webgl.renderer', 'hardwareConcurrency', 'deviceMemory']) {
        if (Object.hasOwn(fixture, field)) { view[field] = fixture[field]; sources[field] = 'fixture'; }
      }
      const report = { schema: 1, mode, collected_at: new Date().toISOString(), native, view, sources, errors,
        method: 'local page test provider; browser prototypes and APIs unchanged',
        conditions: { canvas: '280x90, sans-serif, PNG SHA256', audio: 'offline sine 440Hz, 4096 mono samples at 44100Hz, Float32 SHA256' } };
      render(report);
      window.__STAND_REPORT__ = report;
      const response = await fetch('./collect/' + mode, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(report), signal: AbortSignal.timeout(5000) });
      if (!response.ok) throw Error('Не удалось сохранить отчёт: HTTP ' + response.status);
      status.textContent = errors.length ? 'Сохранено с ограничениями: ' + errors.map(error => error.field + ' — ' + error.message).join('; ') : 'Готово. Отчёт сохранён локально; внешних запросов страницы нет.';
    } catch (error) {
      status.className = 'error';
      status.textContent = error.message + ' Проверьте, что локальный сервер запущен, и повторите измерение.';
    } finally {
      running = false;
      button.disabled = false;
      button.removeAttribute('aria-busy');
    }
  }

  button.addEventListener('click', measure);
  measure();
})();
