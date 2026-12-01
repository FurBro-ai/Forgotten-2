'use strict';

const { safeUrl } = require('./browser_network_diagnostics.cjs');

class BrowserTransport {
  constructor(page, source, emit) {
    this.page = page;
    this.source = source;
    this.emit = emit;
    this.events = [];
    this.sockets = new Map();
    this.outage = null;
    this.sequence = 0;
    this.restriction = null;
    this.interactionBlocked = false;
    this.had403 = false;
    this.had429 = false;
    this.captchaRedirect = false;
    this.closed = false;
    this.lastClosure = null;
    this.banObserved = false;
    this.now = () => performance.now();
  }

  record(kind, fields = {}) {
    if (this.closed) return;
    this.events.push({ time: new Date().toISOString(), kind, ...fields });
    if (this.events.length > 20) this.events.shift();
  }

  incident(reason, fields = {}) {
    if (fields.attention === 'Бан') this.banObserved = true;
    this.record(reason, fields);
    this.emit('session.incident', this.source, { observed_at_ms: Date.now(), reason,
      http_403_observed: this.had403, http_429_observed: this.had429,
      captcha_redirect_observed: this.captchaRedirect, last_events: this.events.slice(),
      fingerprint: this.fingerprint?.latest ?? null, last_session_close: this.lastClosure,
      session_close_status: this.lastClosure ? this.lastClosure.code_available ? 'available' : 'unknown' : 'not-observed',
      ban_observed: this.banObserved,
      exchange_scope: 'last 20 metadata events; message bodies, tokens and conversation content are not saved', ...fields });
  }

  fail(reason, fields = {}) {
    if (!this.outage) this.outage = { id: ++this.sequence, at: this.now() };
    Object.assign(this.outage, { reason, ...fields });
    this.incident(reason, fields);
  }

  state() {
    return { outage_id: this.outage?.id ?? null, ready: [...this.sockets.values()].some(socket => socket.opened),
      reason: this.outage?.reason ?? null, close_code: this.outage?.close_code ?? null,
      code_available: this.outage?.close_code != null, restricted: this.restriction,
      interaction_blocked: this.interactionBlocked,
      reconnect_due: !this.closed && !this.restriction && !this.sockets.size && !!this.outage && this.now() - this.outage.at >= 10000 };
  }

  errorName(value) {
    return String(value || '').match(/net::ERR_[A-Z_]+/)?.[0] || 'transport-error';
  }

  onRequest(data) {
    const redirect = !!data.redirectResponse;
    const url = safeUrl(data.request.url);
    if (data.type === 'Document' && data.frameId === this.mainFrame) {
      this.mainDocumentRequest = data.requestId;
      try { this.documentOrigin = new URL(data.request.url).origin; } catch {}
    }
    this.record('http.request', { url, method: String(data.request.method).slice(0, 12), redirect });
    if (redirect) {
      this.record('http.redirect', { from: safeUrl(data.redirectResponse.url), to: url, status: data.redirectResponse.status });
      if (data.type === 'Document' && /captcha|challenge|recaptcha|hcaptcha|turnstile/i.test(url)) {
        this.captchaRedirect = true;
        const mainFrame = data.frameId === this.mainFrame;
        if (mainFrame) {
          this.restriction = 'CAPTCHA redirect';
          this.interactionBlocked = true;
        }
        this.incident('captcha-redirect', { url, main_frame: mainFrame });
      }
    }
  }

  onResponse(data) {
    const { status, url } = data.response;
    this.record('http.response', { url: safeUrl(url), status, resource: data.type });
    if (status === 403) this.had403 = true;
    if (status === 429) this.had429 = true;
    let sameOrigin = false;
    try { sameOrigin = new URL(url).origin === (this.documentOrigin || new URL(this.page.url()).origin); } catch {}
    const mainDocument = data.type === 'Document' && data.frameId === this.mainFrame;
    if (sameOrigin && [403, 429].includes(status) && (mainDocument || ['XHR', 'Fetch'].includes(data.type))) {
      this.restriction = 'HTTP ' + status;
      this.interactionBlocked ||= mainDocument;
      this.incident('http-restriction', { status, url: safeUrl(url) });
    } else if (mainDocument && sameOrigin && status >= 200 && status < 300 && !/captcha|challenge/i.test(url)) {
      this.restriction = null;
      this.interactionBlocked = false;
      this.banObserved = false;
    }
  }

  onSocketOpen(data) {
    let siteHost;
    try { siteHost = new URL(this.documentOrigin || this.page.url()).hostname.replace(/^www\./, ''); } catch { return; }
    const host = new URL(data.url).hostname;
    if (host !== siteHost && !host.endsWith('.' + siteHost)) return;
    const item = { url: safeUrl(data.url), code: null, document_generation: this.fingerprint?.generation ?? null };
    if (this.sockets.size >= 128) {
      this.incident('observer-capacity', { tracked_sockets: this.sockets.size });
      this.restriction = 'Transport observer capacity';
      this.interactionBlocked = true;
      return;
    }
    this.sockets.set(data.requestId, item);
    this.record('websocket.created', { url: item.url });
  }

  onSocketFrame(data, direction) {
    const socket = this.sockets.get(data.requestId);
    if (!socket) return;
    const frame = data.response;
    this.record('websocket.frame', { url: socket.url, direction, opcode: frame.opcode,
      bytes: Buffer.byteLength(frame.payloadData || '', frame.opcode === 1 ? 'utf8' : 'base64') });
    if (frame.opcode === 8) {
      const bytes = Buffer.from(frame.payloadData || '', 'base64');
      if (bytes.length >= 2) {
        const code = bytes.readUInt16BE(0);
        if (code >= 1000 && code <= 4999) socket.code = code;
      }
    }
  }

  onSocketClose(data) {
    const socket = this.sockets.get(data.requestId);
    if (!socket) { this.record('websocket.untracked_closed'); return; }
    this.sockets.delete(data.requestId);
    const fields = { url: socket?.url ?? '[unknown]', close_code: socket?.code ?? null, code_available: socket?.code != null };
    this.lastClosure = { ...fields, time: new Date().toISOString(), document_generation: socket.document_generation,
      fingerprint_id: this.fingerprint?.latest?.document_generation === socket.document_generation ? this.fingerprint.latest.id : null };
    if ([1008, 4001, 4003, 4401, 4403].includes(socket?.code)) {
      this.restriction = 'WebSocket policy/auth restriction';
      this.interactionBlocked = true;
    }
    if (!this.sockets.size && socket && ![1000, 1001].includes(socket.code)) this.fail('websocket-closed', fields);
    else this.incident('websocket-closed', fields);
  }

  async start() {
    this.cdp = await this.page.context().newCDPSession(this.page);
    const tree = await this.cdp.send('Page.getFrameTree');
    this.mainFrame = tree.frameTree.frame.id;
    const listen = (name, callback) => this.cdp.on('Network.' + name, data => {
      if (this.closed) return;
      try { callback(data); }
      catch (error) { this.emit('session.observer_error', this.source, { stage: name, error_type: error.name }); }
    });
    listen('requestWillBeSent', data => this.onRequest(data));
    listen('responseReceived', data => this.onResponse(data));
    listen('loadingFailed', data => {
      const fields = { error: this.errorName(data.errorText), canceled: !!data.canceled, resource: data.type };
      if (data.type === 'Document' && data.requestId === this.mainDocumentRequest && !data.canceled) this.fail('document-load-failed', fields);
      else this.record('http.failed', fields);
    });
    listen('webSocketCreated', data => this.onSocketOpen(data));
    listen('webSocketHandshakeResponseReceived', data => {
      if (!this.sockets.has(data.requestId)) return;
      this.record('websocket.handshake', { status: data.response.status });
      if (data.response.status === 101) {
        this.sockets.get(data.requestId).opened = true;
        this.fingerprint?.socketConnected();
        if (this.outage) this.emit('session.transport_restored', this.source, { outage_id: this.outage.id });
        this.outage = null;
      }
      if ([403, 429].includes(data.response.status)) {
        this.restriction = 'HTTP ' + data.response.status;
        this.interactionBlocked = true;
        this.had403 ||= data.response.status === 403;
        this.had429 ||= data.response.status === 429;
        this.incident('websocket-handshake-rejected', { status: data.response.status });
      }
    });
    listen('webSocketFrameReceived', data => this.onSocketFrame(data, 'received'));
    listen('webSocketFrameSent', data => this.onSocketFrame(data, 'sent'));
    listen('webSocketFrameError', data => this.incident('websocket-error', { error: this.errorName(data.errorMessage) }));
    listen('webSocketClosed', data => this.onSocketClose(data));
    await this.cdp.send('Network.enable', { maxTotalBufferSize: 65536, maxResourceBufferSize: 16384 });
    this.record('observer.started');
  }

  async close() {
    this.closed = true;
    let timer;
    try {
      await Promise.race([this.cdp?.detach().catch(() => {}), new Promise(resolve => { timer = setTimeout(resolve, 2000); })]);
    } finally { clearTimeout(timer); this.sockets.clear(); }
  }
}

async function retryRead(method, args, run, emit, sleep = delay => new Promise(resolve => setTimeout(resolve, delay))) {
  const safe = method === 'snapshot' || method === 'read' || method === 'locator' && args.operation !== 'click';
  for (let attempt = 0; ; attempt++) {
    try { return await run(); }
    catch (error) {
      const transient = error.name === 'TimeoutError' || /Execution context was destroyed|Cannot find context|frame was detached|navigation/i.test(error.message || '');
      if (!safe || !transient || attempt >= 3) {
        emit('ipc.command_failed', args.session || 'worker', { method, error_type: error.name,
          retries: attempt, result: safe ? 'read-failed' : 'not-replayed-after-dispatch' });
        throw error;
      }
      const delay = 1000 * 2 ** attempt;
      emit('ipc.command_retry', args.session || 'worker', { method, retry: attempt + 1, delay_ms: delay, error_type: error.name });
      await sleep(delay);
    }
  }
}

async function navigatePage(page, url, source, emit, canRetry, sleep = delay => new Promise(resolve => setTimeout(resolve, delay))) {
  const deadline = performance.now() + 180000;
  for (let attempt = 0; ; attempt++) {
    try {
      return await page.goto(url, { waitUntil: 'domcontentloaded', timeout: Math.max(1, deadline - performance.now()) });
    } catch (error) {
      const networkError = String(error.message || '').match(/net::ERR_(?:SOCKS_CONNECTION_FAILED|PROXY_CONNECTION_FAILED|TUNNEL_CONNECTION_FAILED|CONNECTION_RESET|CONNECTION_CLOSED)\b/)?.[0];
      const delay = 1000 * (attempt + 1);
      if (!networkError || page.isClosed() || !await canRetry()) throw error;
      if (attempt >= 2 || deadline - performance.now() <= delay) {
        if (networkError === 'net::ERR_SOCKS_CONNECTION_FAILED' || networkError === 'net::ERR_PROXY_CONNECTION_FAILED') {
          const unavailable = new Error('Прокси недоступен', { cause: error });
          unavailable.name = 'ProxyUnavailable';
          throw unavailable;
        }
        throw error;
      }
      emit('browser.navigation_retry', source, { retry: attempt + 1, delay_ms: delay, error: networkError });
      await sleep(delay);
    }
  }
}

module.exports = { BrowserTransport, retryRead, navigatePage };
