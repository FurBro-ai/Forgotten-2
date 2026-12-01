'use strict';

const crypto = require('node:crypto');

function safeUrl(value) {
  try {
    const url = new URL(value);
    if (!['http:', 'https:', 'ws:', 'wss:'].includes(url.protocol)) return '[local]';
    return `${url.protocol}//${url.host}${url.pathname.replace(/[^/]{25,}/g, '[redacted]')}`;
  } catch { return '[invalid-url]'; }
}

function fields(values) {
  const allowed = /^(?:user-agent|accept|accept-language|accept-encoding|sec-ch-ua(?:-mobile|-platform)?|sec-fetch-(?:dest|mode|site|user)|upgrade-insecure-requests|content-type|content-length|server|cf-mitigated|cache-control|pragma|connection|upgrade|sec-websocket-version|:method|:scheme|:status)$/i;
  return Object.entries(values || {}).slice(0, 128).map(([name, value]) => {
    const key = name.toLowerCase();
    return { name: key, value: /^(?:origin|referer|location)$/i.test(key) ? safeUrl(value) : allowed.test(key) ? String(value).slice(0, 512) : '[redacted]' };
  });
}

function diagnosticText(value) {
  return String(value).replace(/(?:https?|wss?):\/\/[^\s"'<>]+/g, safeUrl)
    .replace(/\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b/gi, '[redacted]')
    .replace(/\b(?:\d{1,3}\.){3}\d{1,3}\b/g, '[redacted]')
    .replace(/\b[A-Za-z0-9_+\/.=-]{24,}\b/g, '[redacted]')
    .replace(/\b(?:PRIVATE|SECRET|TOKEN|PASSWORD|COOKIE|AUTH)_[A-Z0-9_]+\b/g, '[redacted]')
    .replace(/\b(?:bearer|token|password|secret|authorization|session|cookie)\s*[:=]?\s*["']?[^\s,"'};]+/gi, '[redacted]')
    .slice(0, 800);
}

function diagnosticContent(text, mime) {
  const notice = /бан|заблокир|ограничен|подозрительн|капч|captcha|challenge|access denied|forbidden|banned|blocked|rate.?limit|too many requests/i;
  const safeKeys = /^(?:status|code|error|message|reason|detail|title|success|ok|banned|blocked|captcha|retry_after)$/i;
  const noticeLabel = value => [
    [/бан|заблокир|access denied|forbidden|banned|blocked/i, 'blocked'],
    [/капч|captcha|challenge/i, 'captcha'],
    [/rate.?limit|too many requests/i, 'rate-limit'],
    [/ограничен|подозрительн/i, 'restriction']
  ].filter(([pattern]) => pattern.test(value)).map(([, label]) => label).join(', ') || '[redacted]';
  let details = null;
  try {
    const parsed = JSON.parse(text);
    const collect = (value, depth = 0) => {
      if (depth > 3 || value === null) return null;
      if (Array.isArray(value)) return value.slice(0, 8).map(item => collect(item, depth + 1));
      if (typeof value === 'object') return Object.fromEntries(Object.entries(value).slice(0, 64)
        .filter(([key]) => safeKeys.test(key)).map(([key, item]) => [key,
          typeof item === 'object' ? collect(item, depth + 1) :
            typeof item === 'number' || typeof item === 'boolean' ? item :
              typeof item === 'string' && notice.test(item) ? noticeLabel(item) :
                typeof item === 'string' && /^(?:status|code)$/i.test(key) && /^[a-z0-9_.-]{1,24}$/i.test(item) ? item : '[redacted]']));
      return null;
    };
    details = collect(parsed);
  } catch {
    if (/html|text\//i.test(mime || '')) {
      const visible = text.replace(/<(script|style|noscript)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, ' ')
        .replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
      if (notice.test(visible)) details = { message: noticeLabel(visible) };
    }
  }
  const blocked = value => {
    if (typeof value === 'string') return /бан|заблокир|подозрительн|access denied|forbidden|banned|blocked|rate.?limit|too many requests/i.test(value);
    if (!value || typeof value !== 'object') return false;
    return Object.entries(value).some(([key, item]) => /^(?:blocked|banned)$/i.test(key) && item === true || blocked(item));
  };
  return { details, blocking_notice: blocked(details) };
}

function pageState() {
  const visible = element => !!element?.getClientRects().length && getComputedStyle(element).visibility !== 'hidden';
  const text = (document.body?.innerText || '').slice(0, 30000);
  const ban = /IP[-‑–]адреса?[^\n]{0,80}(?:заблокирован|ограничен)|^\s*БАН\s*$/im.test(text) ||
    Array.from(document.querySelectorAll('.banPopup')).some(visible);
  const evidence = [];
  if (/just a moment|checking your browser|проверка браузера/i.test(document.title)) evidence.push('verification-title');
  for (const element of document.querySelectorAll('iframe[src],script[src]')) {
    const src = element.getAttribute('src') || '';
    if (/challenges\.cloudflare\.com|cdn-cgi\/challenge-platform/i.test(src)) evidence.push('cloudflare-resource');
    if (element.tagName === 'IFRAME' && visible(element)) {
      if (/recaptcha|hcaptcha|turnstile|challenge/i.test(src)) evidence.push('visible-challenge-frame');
    }
  }
  if (Array.from(document.querySelectorAll('#mask_cap')).some(visible)) evidence.push('visible-captcha-container');
  const present = selector => Array.from(document.querySelectorAll(selector)).some(visible);
  return { ban, markers: [...new Set(evidence)], searching: present('.chat-step.scan'),
    connected: present('.callScreen:not(.callFinished)'), finished: present('.callScreen.callFinished') };
}

class NetworkDiagnostics {
  constructor(page, source, emit) {
    this.page = page;
    this.source = source;
    this.emit = emit;
    this.started = performance.now();
    this.navigation = null;
    this.lastAction = null;
    this.requests = new Map();
    this.sockets = new Map();
    this.tasks = new Set();
    this.sequence = 0;
    this.closed = false;
    this.state = null;
    this.polling = false;
    this.scriptReads = 0;
    this.captureReads = 0;
    this.phase = 'before-entry';
    this.captchaVisible = false;
    this.captchaEpisode = 0;
    this.banObserved = false;
    this.storageKey = crypto.randomBytes(32);
    this.storageReading = false;
    this.storageAgain = null;
    this.storageState = null;
    this.lastHeartbeat = performance.now();
  }

  record(name, data = {}) {
    if (this.closed) return;
    const now = performance.now();
    this.emit(`network.${name}`, this.source, { elapsed_ms: Math.round(now - this.started),
      observed_at_ms: Math.round(performance.timeOrigin + now),
      since_navigation_ms: this.navigation === null ? null : Math.round(now - this.navigation),
      action: this.lastAction?.name || null, phase: this.phase, captcha_episode: this.captchaEpisode,
      since_action_ms: this.lastAction ? Math.round(now - this.lastAction.at) : null, ...data });
  }

  action(name) {
    if (name === 'navigate') {
      this.navigation = performance.now(); this.state = null; this.phase = 'entry';
      this.captchaVisible = false; this.captchaEpisode = 0; this.banObserved = false;
    }
    this.lastAction = { name, at: performance.now() };
    if (/^captcha-[12]-passed$/.test(name)) {
      this.phase = name.replace('-passed', '-passed-user-reported');
      this.record('captcha_confirmation', { mark: name, evidence: 'operator-report; server acceptance not verified' });
    }
    if (/^captcha-[12]-shown$/.test(name))
      this.record('captcha_confirmation', { mark: name, evidence: 'operator-reported appearance; useful when the visible widget does not close between attempts' });
    this.record('action', { action_name: name });
    this.storageSnapshot(`action:${name}`);
  }

  storageEntry(cookie) {
    return { name: diagnosticText(cookie.name), domain: cookie.domain, path: safeUrl(`https://storage.invalid${cookie.path || '/'}`),
      identity: crypto.createHmac('sha256', this.storageKey).update(cookie.value || '').digest('hex').slice(0, 20),
      length: String(cookie.value || '').length, secure: !!cookie.secure, http_only: !!cookie.httpOnly,
      same_site: cookie.sameSite || null, session: cookie.session ?? cookie.expires === -1,
      expires: cookie.expires ?? null };
  }

  async storageSnapshot(trigger) {
    if (this.closed || this.stopping || !this.page.url || !/^https?:/.test(this.page.url())) return;
    if (this.storageReading) { this.storageAgain = trigger; return; }
    this.storageReading = true;
    const task = (async () => {
      try {
        const all = await this.page.context().cookies([this.page.url()]);
        const entries = all.slice(0, 32)
          .map(cookie => this.storageEntry(cookie)).sort((a, b) => JSON.stringify(a).localeCompare(JSON.stringify(b)));
        const serialized = JSON.stringify(entries);
        if (serialized !== this.storageState) {
          this.storageState = serialized;
          this.record('storage_snapshot', { trigger, entries, total: all.length, truncated: all.length > 32,
            identity_scope: 'same observer only; HMAC key is not saved' });
        }
      } catch (error) { this.record('observer_error', { stage: 'storage', error_type: error.name }); }
    })().finally(() => {
      this.storageReading = false;
      this.tasks.delete(task);
      const again = this.storageAgain;
      this.storageAgain = null;
      if (again) this.storageSnapshot(again);
    });
    this.tasks.add(task);
    return await task;
  }

  async start() {
    this.cdp = await this.page.context().newCDPSession(this.page);
    const listen = (name, fn) => this.cdp.on(`Network.${name}`, data => {
      if (this.stopping) return;
      try { fn(data); } catch (error) { this.record('observer_error', { stage: name, error_type: error.name }); }
    });
    listen('requestWillBeSent', data => {
      if (data.redirectResponse) this.response(data.requestId, data.redirectResponse, true);
      if (this.requests.size >= 4096) {
        this.requests.delete(this.requests.keys().next().value);
        this.record('tracking_loss', { reason: 'request-capacity' });
      }
      const item = { at: performance.now(), id: ++this.sequence, url: safeUrl(data.request.url), type: data.type, phase: this.phase };
      const signatureKnown = !data.request.hasPostData || typeof data.request.postData === 'string';
      const requestSignature = crypto.createHmac('sha256', this.storageKey)
        .update(JSON.stringify([data.request.method, data.request.url, data.request.postData || null])).digest('hex');
      this.requests.set(data.requestId, item);
      this.record('request', { request: item.id, url: item.url, method: data.request.method, resource: data.type,
        request_signature: requestSignature, signature_complete: signatureKnown,
        redirect_hop: !!data.redirectResponse,
        request_fields: fields(data.request.headers), transport_request: data.requestId, initiator: data.initiator?.type,
        initiator_url: data.initiator?.url ? safeUrl(data.initiator.url) : null });
    });
    listen('requestWillBeSentExtraInfo', data => this.record('request_extra', {
      request: this.requests.get(data.requestId)?.id || null, transport_request: data.requestId,
      request_fields: fields(data.headers), storage_total: (data.associatedCookies || []).length,
      storage_truncated: (data.associatedCookies || []).length > 32,
      storage: (data.associatedCookies || []).slice(0, 32).map(item => ({
        ...this.storageEntry(item.cookie), blocked: item.blockedReasons || [] })),
      association: 'transport-request-id; redirect hops may share this id' }));
    listen('responseReceived', data => this.response(data.requestId, data.response));
    listen('responseReceivedExtraInfo', data => this.record('response_extra', {
      request: this.requests.get(data.requestId)?.id || null, transport_request: data.requestId,
      status: data.statusCode, response_fields: fields(data.headers) }));
    listen('loadingFailed', data => {
      const item = this.requests.get(data.requestId);
      this.record('failed', { request: item?.id, url: item?.url, error: data.errorText,
        canceled: data.canceled || false, blocked_reason: data.blockedReason || null });
      this.requests.delete(data.requestId);
    });
    listen('loadingFinished', data => {
      const item = this.requests.get(data.requestId);
      this.requests.delete(data.requestId);
      if (!item) return;
      this.record('finished', { request: item.id, url: item.url, duration_ms: Math.round(performance.now() - item.at),
        transfer_bytes: data.encodedDataLength });
      if (item.type === 'Script') this.hashScript(data, item);
      if (['Document','XHR','Fetch'].includes(item.type)) this.captureResponse(data, item);
    });
    listen('webSocketCreated', data => {
      if (this.sockets.size >= 1024) {
        this.sockets.delete(this.sockets.keys().next().value);
        this.record('tracking_loss', { reason: 'socket-capacity' });
      }
      const item = { id: ++this.sequence, at: performance.now(), url: safeUrl(data.url), sent: 0, received: 0, code: null,
        metrics: {}, metricsAt: performance.now() };
      this.sockets.set(data.requestId, item);
      this.record('websocket_open', { socket: item.id, url: item.url });
    });
    listen('webSocketWillSendHandshakeRequest', data => this.record('websocket_request', {
      socket: this.sockets.get(data.requestId)?.id, request_fields: fields(data.request.headers) }));
    listen('webSocketHandshakeResponseReceived', data => this.record('websocket_response', {
      socket: this.sockets.get(data.requestId)?.id, status: data.response.status, response_fields: fields(data.response.headers) }));
    for (const direction of ['Received', 'Sent']) listen(`webSocketFrame${direction}`, data => {
      const item = this.sockets.get(data.requestId);
      if (!item) return;
      item[direction === 'Sent' ? 'sent' : 'received']++;
      const key = `${direction.toLowerCase()}_${data.response.opcode}`;
      const metrics = item.metrics[key] ||= { frames: 0, bytes: 0, first_ms: this.nowMs(), last_ms: this.nowMs() };
      metrics.frames++;
      metrics.bytes += Buffer.byteLength(data.response.payloadData || '', data.response.opcode === 1 ? 'utf8' : 'base64');
      metrics.last_ms = this.nowMs();
      if (data.response.opcode === 1 && data.response.payloadData.length <= 16384) {
        const content = diagnosticContent(data.response.payloadData, 'application/json');
        if (content.details && /captcha|challenge|бан|заблокир|banned|blocked|forbidden/i.test(JSON.stringify(content.details)))
          this.record('websocket_notice', { socket: item.id, direction: direction.toLowerCase(), ...content });
      }
      if (data.response.opcode === 8) {
        const bytes = Buffer.from(data.response.payloadData, 'base64');
        if (bytes.length >= 2) item.code = bytes.readUInt16BE(0);
      }
    });
    listen('webSocketFrameError', data => this.record('websocket_error', {
      socket: this.sockets.get(data.requestId)?.id, error: data.errorMessage }));
    listen('webSocketClosed', data => {
      const item = this.sockets.get(data.requestId);
      if (item) this.flushSocket(item);
      this.sockets.delete(data.requestId);
      this.record('websocket_close', { socket: item?.id, url: item?.url, close_code: item?.code ?? null,
        code_available: item?.code != null, duration_ms: item ? Math.round(performance.now() - item.at) : null,
        sent_frames: item?.sent, received_frames: item?.received });
    });
    await this.cdp.send('Network.enable', { maxTotalBufferSize: 8000000, maxResourceBufferSize: 2000000 });
    this.record('coverage', { version: 2, browser: this.page.context().browser().version(), passive: true,
      tls_client_fingerprint: 'unavailable: CDP does not expose the wire ClientHello; TLS negotiation is not JA3/JA4',
      websocket_close_coverage: 'only if CDP exposes a close frame; otherwise unknown',
      scope: 'attached page target; out-of-process frames and service workers may be incomplete',
      script_scope: 'external script response hashes only; no script source persisted',
      content_scope: 'bounded sanitized diagnostic response fields only; outgoing content is not saved',
      storage_scope: 'names/flags and per-observer value HMAC; no replayable storage values',
      ui_poll_ms: 1000 });
    this.timer = setInterval(() => this.poll(), 1000);
    this.page.once('close', () => this.close());
    await this.poll();
  }

  response(id, response, redirect = false) {
    const item = this.requests.get(id);
    const security = response.securityDetails;
    const lower = Object.fromEntries(Object.entries(response.headers || {}).map(([k, v]) => [k.toLowerCase(), v]));
    const markers = [];
    if (/cloudflare/i.test(lower.server || '') || 'cf-ray' in lower) markers.push('cloudflare-edge-evidence');
    if (lower['cf-mitigated'] === 'challenge') markers.push('cloudflare-challenge-response');
    if (/cdn-cgi\/challenge-platform|challenges\.cloudflare\.com/.test(response.url)) markers.push('cloudflare-challenge-resource');
    if (item && !redirect) {
      item.status = response.status;
      item.mime = response.mimeType;
      item.responseFields = fields(response.headers);
      item.responseElapsed = Math.round(performance.now() - this.started);
    }
    if (Object.keys(lower).some(key => key === 'set-cookie')) this.storageSnapshot('response-storage-update');
    this.record('response', { request: item?.id, transport_request: id, url: safeUrl(response.url), status: response.status, redirect,
      protocol: response.protocol, mime: response.mimeType, from_cache: !!response.fromDiskCache,
      from_service_worker: !!response.fromServiceWorker, response_fields: fields(response.headers), markers,
      tls: security ? { protocol: security.protocol, cipher: security.cipher, key_exchange: security.keyExchange,
        group: security.keyExchangeGroup, signature: security.serverSignatureAlgorithm,
        ech: security.encryptedClientHello } : null });
  }

  captureResponse(data, item) {
    if (this.captureReads >= 4 || data.encodedDataLength > 65536 || !/json|html|text\//i.test(item.mime || '')) {
      this.record('response_content', { request: item.id, url: item.url, status: item.status, available: false, reason: 'type-or-size-or-concurrency-limit' });
      return;
    }
    this.captureReads++;
    const task = this.cdp.send('Network.getResponseBody', { requestId: data.requestId }).then(result => {
      const bytes = Buffer.from(result.body, result.base64Encoded ? 'base64' : 'utf8');
      if (bytes.length > 65536) {
        this.record('response_content', { request: item.id, url: item.url, status: item.status, available: false, reason: 'decoded-size-limit' });
        return;
      }
      this.record('response_content', { request: item.id, url: item.url, status: item.status, mime: item.mime,
        received_elapsed_ms: item.responseElapsed,
        request_phase: item.phase, response_fields: item.responseFields, bytes: bytes.length, available: true,
        ...diagnosticContent(bytes.toString('utf8'), item.mime), fidelity: 'diagnostic fields only; other values omitted' });
    }).catch(error => this.record('response_content', { request: item.id, url: item.url, status: item.status,
      available: false, reason: error.name })).finally(() => { this.captureReads--; this.tasks.delete(task); });
    this.tasks.add(task);
  }

  hashScript(data, item) {
    if (this.scriptReads >= 4 || data.encodedDataLength > 2000000) {
      this.record('script', { url: item.url, sha256: null, reason: 'capture-limit' });
      return;
    }
    this.scriptReads++;
    const task = this.cdp.send('Network.getResponseBody', { requestId: data.requestId }).then(result => {
      const bytes = Buffer.from(result.body, result.base64Encoded ? 'base64' : 'utf8');
      this.record('script', { url: item.url, bytes: bytes.length,
        sha256: crypto.createHash('sha256').update(bytes).digest('hex') });
    }).catch(error => this.record('script', { url: item.url, sha256: null, reason: error.name }))
      .finally(() => { this.scriptReads--; this.tasks.delete(task); });
    this.tasks.add(task);
  }

  async poll() {
    if (this.polling || this.closed || this.page.isClosed()) return;
    for (const item of this.sockets.values()) if (performance.now() - item.metricsAt >= 10000) this.flushSocket(item);
    if (performance.now() - this.lastHeartbeat >= 30000) {
      this.lastHeartbeat = performance.now();
      this.record('heartbeat', { active_requests: this.requests.size, active_sockets: this.sockets.size });
    }
    this.polling = true;
    try {
      const state = await this.page.evaluate(pageState);
      const visible = state.markers.some(marker => ['visible-captcha-container','visible-challenge-frame'].includes(marker));
      if (visible && !this.captchaVisible) {
        this.captchaEpisode++;
        this.phase = `captcha-${this.captchaEpisode}-visible`;
        this.record('captcha_shown', { episode: this.captchaEpisode, evidence: 'visible DOM; retries inside a continuously visible widget are not counted' });
        this.storageSnapshot('captcha-shown');
      } else if (!visible && this.captchaVisible) {
        this.phase = `after-captcha-${this.captchaEpisode}-hidden`;
        this.record('captcha_hidden', { episode: this.captchaEpisode, outcome: 'unknown; disappearance is not proof of acceptance' });
        this.storageSnapshot('captcha-hidden');
      }
      this.captchaVisible = visible;
      if (state.ban && !this.banObserved) {
        this.banObserved = true;
        this.phase = 'ban-observed';
        this.record('ban_observed', { evidence: 'visible DOM; nearby network responses may not be causal' });
        this.storageSnapshot('ban');
      }
      const value = JSON.stringify(state);
      if (value !== this.state) { this.state = value; this.record('page_state', state); }
    } catch (error) { this.record('observer_error', { stage: 'page-state', error_type: error.name }); }
    finally { this.polling = false; }
  }

  async close() {
    if (this.closing) return await this.closing;
    this.stopping = true;
    this.closing = (async () => {
      clearInterval(this.timer);
      while (this.tasks.size) await Promise.allSettled([...this.tasks]);
      for (const item of this.sockets.values()) this.flushSocket(item);
      this.record('end', { active_requests: this.requests.size, active_sockets: this.sockets.size });
      this.closed = true;
      this.requests.clear();
      this.sockets.clear();
      await this.cdp?.detach().catch(() => {});
    })();
    return await this.closing;
  }

  nowMs() {
    return Math.round(performance.timeOrigin + performance.now());
  }

  flushSocket(item) {
    if (Object.keys(item.metrics).length) this.record('websocket_metrics', {
      socket: item.id, url: item.url, window_ms: Math.round(performance.now() - item.metricsAt),
      frames_by_direction_opcode: item.metrics, content_recorded: false });
    item.metrics = {};
    item.metricsAt = performance.now();
  }
}

module.exports = { NetworkDiagnostics, fields, safeUrl, diagnosticContent };
