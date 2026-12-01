'use strict';

const { safeUrl } = require('./browser_network_diagnostics.cjs');

class ManualCaptchaGate {
  constructor(page, source, emit) {
    this.page = page;
    this.source = source;
    this.emit = emit;
    this.timeoutMs = 60000; // Reduced from 120s to 60s
    this.pollIntervalMs = 1000; // Reduced from 2000ms to 1000ms
    this.retryMs = 3000; // Reduced from 5000ms to 3000ms
    this.generation = 0;
    this.status = 'idle';
    this.task = null;
    this.inspection = null;
    this.closed = false;
    this.started = null;
    this.nextPollAt = 0;
    this.retryAt = 0;
    this.observation = null;
    this.observationSignature = null;
    this.now = () => performance.now();
    this.autoClickEnabled = true;
    this.lastClickAt = 0;
    this.clickCooldownMs = 3000;
  }

  state() {
    return { 
      status: this.status, 
      blocked: ['waiting', 'timed-out', 'aborted', 'observer-error'].includes(this.status),
      timeout_seconds: this.timeoutMs / 1000, 
      poll_seconds: this.pollIntervalMs / 1000,
      retry_seconds: this.retryMs / 1000 
    };
  }

  record(event, message) {
    this.emit('qa.captcha_' + event, this.source, { observed_at_ms: Date.now(), message,
      ...this.state(), page_url: safeUrl(this.page.url()),
      remaining_seconds: this.status === 'waiting' ? Math.max(0, Math.ceil((this.started + this.timeoutMs - this.now()) / 1000)) : null,
      frames: this.observation?.frames || [], challenge_visible: !!this.observation?.challenge_visible });
  }

  start() {
    this.schedule();
  }

  schedule() {
    clearTimeout(this.timer);
    if (this.closed || this.status === 'aborted') return;
    const due = ['timed-out', 'observer-error'].includes(this.status) ? this.retryAt : this.nextPollAt;
    this.timer = setTimeout(() => this.refresh().catch(() => {}).finally(() => this.schedule()), Math.max(50, due - this.now()));
  }

  async read() {
    const result = await this.detectCaptcha();
    return result;
  }

  async detectCaptcha() {
    // Detect various CAPTCHA types: reCAPTCHA, hCaptcha, Turnstile, etc.
    const frames = [];
    let visible = 0, checked = 0;
    let challenge = false;
    let captchaType = null;

    // 1. reCAPTCHA v2/v3 checkbox
    const recaptchaFrames = this.page.locator('iframe[title="reCAPTCHA"], iframe[src*="recaptcha"]');
    const recaptchaCount = await recaptchaFrames.count();
    for (let index = 0; index < recaptchaCount; index++) {
      const iframe = recaptchaFrames.nth(index);
      const shown = await iframe.isVisible();
      const src = await iframe.getAttribute('src', { timeout: 250 });
      let aria = null;
      if (shown) {
        visible++;
        captchaType = 'recaptcha';
        const handle = await iframe.elementHandle({ timeout: 250 });
        try {
          const frame = handle && await handle.contentFrame();
          const anchor = frame?.locator('#recaptcha-anchor');
          if (anchor && await anchor.count()) aria = await anchor.getAttribute('aria-checked', { timeout: 250 });
        } finally { await handle?.dispose(); }
        if (aria === 'true') checked++;
      }
      let url = '[unavailable]';
      try { url = safeUrl(new URL(src || '', this.page.url()).href); } catch {}
      frames.push({ index, title: 'reCAPTCHA', url, visible: shown, type: 'recaptcha',
        aria_checked: ['true', 'false', 'mixed', null].includes(aria) ? aria : '[unexpected]' });
    }

    // 2. hCaptcha
    const hcaptchaFrames = this.page.locator('iframe[src*="hcaptcha.com"], iframe[title*="hCaptcha" i]');
    const hcaptchaCount = await hcaptchaFrames.count();
    for (let index = 0; index < hcaptchaCount; index++) {
      const iframe = hcaptchaFrames.nth(index);
      const shown = await iframe.isVisible();
      const src = await iframe.getAttribute('src', { timeout: 250 });
      if (shown) {
        visible++;
        captchaType = 'hcaptcha';
        challenge = true;
      }
      let url = '[unavailable]';
      try { url = safeUrl(new URL(src || '', this.page.url()).href); } catch {}
      frames.push({ index, title: 'hCaptcha', url, visible: shown, type: 'hcaptcha', aria_checked: null });
    }

    // 3. Cloudflare Turnstile
    const turnstileFrames = this.page.locator('iframe[src*="challenges.cloudflare.com"], iframe[src*="turnstile"], iframe[title*="Turnstile" i]');
    const turnstileCount = await turnstileFrames.count();
    for (let index = 0; index < turnstileCount; index++) {
      const iframe = turnstileFrames.nth(index);
      const shown = await iframe.isVisible();
      const src = await iframe.getAttribute('src', { timeout: 250 });
      if (shown) {
        visible++;
        captchaType = 'turnstile';
        challenge = true;
      }
      let url = '[unavailable]';
      try { url = safeUrl(new URL(src || '', this.page.url()).href); } catch {}
      frames.push({ index, title: 'Turnstile', url, visible: shown, type: 'turnstile', aria_checked: null });
    }

    // 4. Generic challenge overlays (bframe, mask_cap, etc.)
    const overlays = this.page.locator('#mask_cap, #challenge-stage, #challenge-running, iframe[src*="/bframe"], iframe[title*="challenge" i]');
    const overlayCount = await overlays.count();
    for (let index = 0; index < Math.min(overlayCount, 16); index++) {
      const overlay = overlays.nth(index);
      if (await overlay.isVisible()) { 
        challenge = true; 
        if (!captchaType) captchaType = 'generic';
      }
    }

    // 5. Text-based CAPTCHA detection
    const bodyText = await this.page.evaluate(() => document.body?.innerText || '');
    const textCaptcha = /^[^\S\n]*Пройдите капчу[.!]?[^\S\n]*$/im.test(bodyText) ||
      /подтвердите[,\s]+что\s+вы\s+не\s+робот|verify\s+(?:that\s+)?you\s+are\s+(?:a\s+)?human/i.test(bodyText);
    
    if (textCaptcha && !captchaType) captchaType = 'text';

    // 6. Auto-click checkbox if enabled and not in cooldown
    if (this.autoClickEnabled && visible > 0 && checked < visible && this.now() - this.lastClickAt >= this.clickCooldownMs) {
      await this.autoClickCheckbox();
    }

    // 7. Auto-submit verify button if CAPTCHA appears solved
    let submitted = false;
    if (checked > 0 && checked === visible && !challenge && this.autoClickEnabled && this.now() - this.lastClickAt >= this.clickCooldownMs) {
      submitted = await this.autoClickVerifyButton();
    }

    return { 
      frames, visible, challenge_visible: challenge, present: visible > 0 || challenge,
      verified: visible > 0 && visible === checked && !challenge,
      type: captchaType,
      submitted
    };
  }

  async autoClickCheckbox() {
    try {
      // Try reCAPTCHA checkbox
      const recaptchaFrames = this.page.locator('iframe[title="reCAPTCHA"], iframe[src*="recaptcha"]');
      const recaptchaCount = await recaptchaFrames.count();
      for (let index = 0; index < recaptchaCount; index++) {
        const iframe = recaptchaFrames.nth(index);
        const shown = await iframe.isVisible();
        if (!shown) continue;
        
        const handle = await iframe.elementHandle({ timeout: 500 });
        if (!handle) continue;
        
        try {
          const frame = await handle.contentFrame();
          if (!frame) continue;
          
          const anchor = frame.locator('#recaptcha-anchor');
          if (await anchor.count()) {
            const ariaChecked = await anchor.getAttribute('aria-checked', { timeout: 500 });
            if (ariaChecked !== 'true') {
              await anchor.click({ timeout: 2000 });
              this.lastClickAt = this.now();
              this.record('auto_click', `auto-clicked reCAPTCHA checkbox (frame ${index})`);
              return true;
            }
          }
        } finally { 
          await handle?.dispose(); 
        }
      }

      // Try hCaptcha checkbox
      const hcaptchaFrames = this.page.locator('iframe[src*="hcaptcha.com"]');
      const hcaptchaCount = await hcaptchaFrames.count();
      for (let index = 0; index < hcaptchaCount; index++) {
        const iframe = hcaptchaFrames.nth(index);
        const shown = await iframe.isVisible();
        if (!shown) continue;
        
        const handle = await iframe.elementHandle({ timeout: 500 });
        if (!handle) continue;
        
        try {
          const frame = await handle.contentFrame();
          if (!frame) continue;
          
          // hCaptcha checkbox usually has .checkbox or #checkbox
          const checkbox = frame.locator('.checkbox, #checkbox, [role="checkbox"]');
          if (await checkbox.count()) {
            const isChecked = await checkbox.getAttribute('aria-checked', { timeout: 500 });
            if (isChecked !== 'true') {
              await checkbox.click({ timeout: 2000 });
              this.lastClickAt = this.now();
              this.record('auto_click', `auto-clicked hCaptcha checkbox (frame ${index})`);
              return true;
            }
          }
        } finally { 
          await handle?.dispose(); 
        }
      }

      // Try Turnstile checkbox
      const turnstileFrames = this.page.locator('iframe[src*="challenges.cloudflare.com"], iframe[src*="turnstile"]');
      const turnstileCount = await turnstileFrames.count();
      for (let index = 0; index < turnstileCount; index++) {
        const iframe = turnstileFrames.nth(index);
        const shown = await iframe.isVisible();
        if (!shown) continue;
        
        const handle = await iframe.elementHandle({ timeout: 500 });
        if (!handle) continue;
        
        try {
          const frame = await handle.contentFrame();
          if (!frame) continue;
          
          // Turnstile uses .ctp-checkbox-label or input[type="checkbox"]
          const checkbox = frame.locator('.ctp-checkbox-label, input[type="checkbox"][role="checkbox"]');
          if (await checkbox.count()) {
            await checkbox.click({ timeout: 2000 });
            this.lastClickAt = this.now();
            this.record('auto_click', `auto-clicked Turnstile checkbox (frame ${index})`);
            return true;
          }
        } finally { 
          await handle?.dispose(); 
        }
      }

      // Generic checkbox in challenge iframe
      const challengeFrames = this.page.locator('iframe[src*="/bframe"], iframe[title*="challenge" i]');
      const challengeCount = await challengeFrames.count();
      for (let index = 0; index < Math.min(challengeCount, 8); index++) {
        const iframe = challengeFrames.nth(index);
        const shown = await iframe.isVisible();
        if (!shown) continue;
        
        const handle = await iframe.elementHandle({ timeout: 500 });
        if (!handle) continue;
        
        try {
          const frame = await handle.contentFrame();
          if (!frame) continue;
          
          const checkbox = frame.locator('input[type="checkbox"], [role="checkbox"], .checkbox, #checkbox');
          if (await checkbox.count()) {
            const isChecked = await checkbox.getAttribute('aria-checked', { timeout: 500 });
            if (isChecked !== 'true') {
              await checkbox.click({ timeout: 2000 });
              this.lastClickAt = this.now();
              this.record('auto_click', `auto-clicked generic checkbox (frame ${index})`);
              return true;
            }
          }
        } finally { 
          await handle?.dispose(); 
        }
      }
    } catch (error) {
      this.record('auto_click_error', `auto-click failed: ${error.message}`);
    }
    return false;
  }

  async autoClickVerifyButton() {
    try {
      // Common verify/submit/continue button selectors
      const verifySelectors = [
        'button:has-text("Подтвердить"), button:has-text("Verify"), button:has-text("Continue"), button:has-text("Далее")',
        'button[type="submit"]',
        '.recaptcha-submit, .h-captcha-submit, .turnstile-submit',
        'button[id*="verify"], button[id*="submit"], button[id*="continue"]',
        'button[class*="verify"], button[class*="submit"], button[class*="continue"]',
        'input[type="submit"]',
        '#recaptcha-verify-button',
        '.g-recaptcha button',
        '.h-captcha button[type="submit"]',
        '.ctp-button-primary',
        'button:has-text("Я не робот")',
        'button:has-text("I am not a robot")'
      ];

      for (const selector of verifySelectors) {
        const buttons = this.page.locator(selector);
        const count = await buttons.count();
        for (let i = 0; i < count; i++) {
          const btn = buttons.nth(i);
          if (await btn.isVisible({ timeout: 500 }) && await btn.isEnabled({ timeout: 500 })) {
            await btn.click({ timeout: 3000 });
            this.lastClickAt = this.now();
            this.record('auto_submit', `auto-clicked verify button: ${selector}`);
            return true;
          }
        }
      }
    } catch (error) {
      this.record('auto_submit_error', `auto-submit failed: ${error.message}`);
    }
    return false;
  }

  settle() {
    this.resolveWait?.(this.state());
    this.resolveWait = null;
  }

  timeout() {
    this.status = 'timed-out';
    this.retryAt = this.now() + this.retryMs;
    this.record('timeout', 'manual CAPTCHA wait timed out; detection will retry in 3 seconds');
    this.settle();
  }

  async refresh({ force = false, operator = false } = {}) {
    if (this.closed || this.status === 'aborted') return this.state();
    if (this.inspection) {
      await this.inspection;
      return this.state();
    }
    if (this.status === 'waiting' && this.now() - this.started >= this.timeoutMs) {
      this.timeout();
      if (!force) return this.state();
    }
    const retry = ['timed-out', 'observer-error'].includes(this.status);
    if (!force && this.now() < (retry ? this.retryAt : this.nextPollAt)) return this.state();
    const generation = this.generation;
    this.nextPollAt = this.now() + this.pollIntervalMs;
    this.inspection = (async () => {
      try {
        const state = await this.read();
        if (this.closed || generation !== this.generation) return;
        this.observation = state;
        if (operator) this.record('operator_check', 'operator pressed Enter; checking visible CAPTCHA state without clicking');
        if (this.status === 'waiting' && this.now() - this.started >= this.timeoutMs && !force) {
          this.timeout();
          return;
        }
        if (state.verified || !state.present) {
          if (this.state().blocked) {
            this.status = state.verified ? 'passed' : 'cleared';
            this.record(state.verified ? 'passed' : 'cleared', state.verified ?
              'manual CAPTCHA checkbox verified; server acceptance is not inferred' :
              'CAPTCHA no longer visible; run released, server acceptance is not inferred');
            this.settle();
          }
          return;
        }
        if (this.status !== 'waiting') {
          this.status = 'waiting';
          this.started = this.now();
          this.task = new Promise(resolve => { this.resolveWait = resolve; });
          this.record(retry ? 'retry' : 'detected', 'captcha detected, QA mode: manual pass required');
        }
        const signature = JSON.stringify(state);
        if (signature !== this.observationSignature) {
          this.observationSignature = signature;
          this.record('observation', 'manual CAPTCHA state observed');
        }
      } catch (error) {
        if (!this.closed && generation === this.generation) {
          this.status = 'observer-error';
          this.retryAt = this.now() + this.retryMs;
          this.record('error', 'manual CAPTCHA observation failed (' + error.name + '); detection will retry in 3 seconds');
          this.settle();
        }
      }
    })();
    try { await this.inspection; }
    finally { this.inspection = null; }
    return this.state();
  }

  async operatorCheck() {
    const state = await this.refresh({ force: true, operator: true });
    this.schedule();
    return state;
  }

  reset() {
    this.generation++;
    this.resolveWait?.({ ...this.state(), status: 'aborted', blocked: true });
    this.resolveWait = null;
    this.status = 'idle';
    this.started = null;
    this.task = null;
    this.nextPollAt = 0;
    this.retryAt = 0;
    this.observation = null;
    this.observationSignature = null;
    if (this.timer !== undefined) this.schedule();
  }

  abort() {
    if (this.state().blocked) {
      this.generation++;
      this.status = 'aborted';
      this.record('aborted', 'manual CAPTCHA observation interrupted; no action replayed');
      this.settle();
    }
  }

  close() {
    this.closed = true;
    clearTimeout(this.timer);
    this.abort();
  }
}

module.exports = { ManualCaptchaGate };