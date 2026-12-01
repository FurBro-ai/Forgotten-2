'use strict';

const crypto = require('node:crypto');
const { safeUrl } = require('./browser_network_diagnostics.cjs');

async function nativeFingerprint() {
  const errors = {};
  const read = (name, operation) => {
    try { return operation(); }
    catch (error) { errors[name] = error.name; return null; }
  };
  const native = {
    webdriver: read('webdriver', () => navigator.webdriver ?? null),
    hardwareConcurrency: read('hardwareConcurrency', () => navigator.hardwareConcurrency ?? null),
    deviceMemory: read('deviceMemory', () => navigator.deviceMemory ?? null),
    languages: read('languages', () => [...navigator.languages]),
    userAgent: read('userAgent', () => navigator.userAgent),
    timezone: read('timezone', () => Intl.DateTimeFormat().resolvedOptions().timeZone),
    webgl_vendor: null, webgl_renderer: null, canvas_hash: null
  };
  let context;
  try {
    const canvas = document.createElement('canvas');
    context = canvas.getContext('webgl');
    if (!context) errors.webgl = 'ContextUnavailable';
    else {
      const debug = context.getExtension('WEBGL_debug_renderer_info');
      if (!debug) errors.webgl = 'ExtensionUnavailable';
      else {
        native.webgl_vendor = context.getParameter(debug.UNMASKED_VENDOR_WEBGL);
        native.webgl_renderer = context.getParameter(debug.UNMASKED_RENDERER_WEBGL);
      }
    }
  } catch (error) { errors.webgl = error.name; }
  finally {
    try { context?.getExtension('WEBGL_lose_context')?.loseContext(); }
    catch (error) { errors.webgl_cleanup = error.name; }
  }
  try {
    const canvas = document.createElement('canvas');
    canvas.width = 280;
    canvas.height = 90;
    const drawing = canvas.getContext('2d');
    if (!drawing) throw Error('CanvasUnavailable');
    drawing.fillStyle = '#e3ebf2';
    drawing.fillRect(0, 0, 280, 90);
    drawing.fillStyle = '#165b91';
    drawing.font = '18px sans-serif';
    drawing.fillText('KapiToshka localhost QA 012345', 8, 35);
    drawing.strokeStyle = '#a43c45';
    drawing.beginPath();
    drawing.arc(140, 50, 24, 0, Math.PI * 1.8);
    drawing.stroke();
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(canvas.toDataURL('image/png')));
    native.canvas_hash = [...new Uint8Array(digest)].map(value => value.toString(16).padStart(2, '0')).join('');
  } catch (error) { errors.canvas_hash = error.name; }
  return { native, errors, canvas_algorithm: 'stand-v1: 280x90 PNG dataURL SHA256, sans-serif' };
}

class FingerprintObserver {
  constructor(page, source, profile, emit) {
    this.page = page;
    this.source = source;
    this.profile = crypto.createHash('sha256').update(profile).digest('hex').slice(0, 20);
    this.emit = emit;
    this.latest = null;
    this.closed = false;
    this.generation = 0;
    this.firstSocketConnected = false;
    this.pending = 0;
    this.chain = Promise.resolve();
    this.onNavigation = frame => {
      if (frame === page.mainFrame()) {
        this.generation++;
        this.firstSocketConnected = false;
      }
    };
    this.onDocument = () => this.capture('document-ready');
    page.on('framenavigated', this.onNavigation);
    page.on('domcontentloaded', this.onDocument);
  }

  allowed() {
    try {
      const url = new URL(this.page.url());
      return ['http:', 'https:'].includes(url.protocol) &&
        (url.hostname === 'nekto.me' || url.hostname.endsWith('.nekto.me') || ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname));
    } catch { return false; }
  }

  capture(cause) {
    if (this.closed || !this.allowed()) return this.chain;
    if (this.pending >= 16) {
      this.emit('fingerprint.capture_error', this.source, { reason: 'queue-capacity' });
      return this.chain;
    }
    const generation = this.generation;
    const record = { schema: 1, id: crypto.randomUUID(), time: new Date().toISOString(), source: this.source,
      profile: this.profile, cause, document_generation: generation, url: safeUrl(this.page.url()), native: null, errors: {} };
    this.pending++;
    this.chain = this.chain.then(async () => {
      if (this.closed) return;
      record.sample_started_at = new Date().toISOString();
      let timer;
      try {
        if (generation !== this.generation) throw Error('DocumentReplaced');
        const result = await Promise.race([this.page.evaluate(nativeFingerprint),
          new Promise((_, reject) => { timer = setTimeout(() => reject(Error('ObservationTimeout')), 3000); })]);
        if (generation !== this.generation) throw Error('DocumentReplaced');
        Object.assign(record, result);
      } catch (error) { record.errors.capture = ['DocumentReplaced', 'ObservationTimeout'].includes(error.message) ? error.message : error.name; }
      finally { clearTimeout(timer); }
      this.latest = record;
      record.sample_completed_at = new Date().toISOString();
      this.emit('fingerprint.capture', this.source, { fingerprint: record });
    }).catch(error => this.emit('fingerprint.capture_error', this.source, { error_type: error.name }))
      .finally(() => { this.pending--; });
    return this.chain;
  }

  socketConnected() {
    if (!this.firstSocketConnected) {
      this.firstSocketConnected = true;
      return this.chain;
    }
    return this.capture('websocket-reconnected');
  }

  close() {
    this.closed = true;
    this.page.off('framenavigated', this.onNavigation);
    this.page.off('domcontentloaded', this.onDocument);
  }
}

module.exports = { FingerprintObserver, nativeFingerprint };
