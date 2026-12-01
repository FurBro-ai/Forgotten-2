#!/usr/bin/env python3
"""
Complete runner: visible browsers + extension + WARP proxy + per-leg audio controls
Run on LOCAL machine with desktop (Linux X11/Wayland, macOS, Windows)
"""
import os
import sys

# ============ ENVIRONMENT ============
os.environ.setdefault('WEB_MODE', 'real')
os.environ.setdefault('WEB_TRUST_PROXY', 'true')
os.environ.setdefault('WEB_PUBLIC_ORIGIN', 'https://app.nexushost.fun')
os.environ.setdefault('WEB_SECURE_COOKIES', 'true')  # HTTPS required for mic access
os.environ.setdefault('WEB_BROWSER_COUNT', '2')
os.environ.setdefault('NEKTO_PROXY_ENABLED', 'true')
os.environ.setdefault('NEKTO_PROXY_TYPE', 'socks5')
os.environ.setdefault('NEKTO_PROXY_HOST', '127.0.0.1')
os.environ.setdefault('NEKTO_PROXY_PORT', '40000')
os.environ.setdefault('QA_MODE', 'true')  # Enable CAPTCHA handling
os.environ.setdefault('KAPITOSHKA_NETWORK_DIAGNOSTICS', '1')  # Keep page stable

# Display handling: use real display if available, else start Xvfb
if not os.environ.get('DISPLAY'):
    import subprocess
    print("No DISPLAY set, starting Xvfb on :99...")
    subprocess.Popen(['Xvfb', ':99', '-screen', '0', '1920x1080x24', '-nolisten', 'tcp'], 
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.environ['DISPLAY'] = ':99'
    os.environ['KAPITOSHKA_XVFB_ACTIVE'] = '1'
    import time
    time.sleep(1)  # wait for Xvfb to start

print(f"Using DISPLAY={os.environ.get('DISPLAY')}")

sys.path.insert(0, '/root/Desktop/Nektome')

# ============ PATCH 1: Per-leg audio in Bridge ============
import webapp.bridge as bridge_module

original_bridgebase_init = bridge_module.BridgeBase.__init__

def patched_bridgebase_init(self, config, events):
    original_bridgebase_init(self, config, events)
    for leg in self.legs:
        leg.setdefault('monitor', True)      # listen to this partner
        leg.setdefault('microphone', True)   # speak to this partner
        leg.setdefault('volume', 100)        # volume 0-100 per partner

bridge_module.BridgeBase.__init__ = patched_bridgebase_init

def set_leg_monitor(self, index: int, enabled: bool) -> None:
    leg = self.leg(index)
    leg['monitor'] = bool(enabled)
    self.changed()

def set_leg_microphone(self, index: int, enabled: bool) -> None:
    leg = self.leg(index)
    leg['microphone'] = bool(enabled)
    self.changed()

def set_leg_volume(self, index: int, volume: int) -> None:
    leg = self.leg(index)
    leg['volume'] = max(0, min(100, int(volume)))
    self.changed()

bridge_module.BridgeBase.set_leg_monitor = set_leg_monitor
bridge_module.BridgeBase.set_leg_microphone = set_leg_microphone
bridge_module.BridgeBase.set_leg_volume = set_leg_volume


# ============ PATCH 2: Use extension_chromium_choices + visible (headless=False) ============
import main as engine_module
from pathlib import Path
from browser_ipc import BrowserWorker, IPCPage, WorkerCommandError, unpacked_extension_dirs
from main import ROOT, IS_LINUX, URL, session_journal, SimpleNamespace
from urllib.parse import urlsplit

original_realbridge_init = bridge_module.RealBridge.__init__

def patched_realbridge_init(self, config, events):
    super(bridge_module.RealBridge, self).__init__(config, events)
    import main as engine
    engine.session_journal = None
    self._start_task = None
    # Use EXTENSION chromium (loads extension from Nektome/extension)
    choices = engine.extension_chromium_choices(count=self.browser_count)
    self.manager = engine.PlaywrightIPCBridgeManager(
        choices,
        open_sites=config.open_sites,
        private=config.private,
        separate_profiles=True,
        browser_controls=False,
        browser_count=self.browser_count,
    )
    self.manager.session_label = 'Web'
    self.manager.fleet = None
    self.manager.owner_bot = None
    # Set microphone_origin to public origin for web app (HTTPS required for mic permissions)
    public_origin = os.environ.get('WEB_PUBLIC_ORIGIN', 'https://app.nexushost.fun')
    self.manager.microphone_origin = public_origin
    self._sync_legs()
    self.events.info('Движок браузера готов (extension + visible)', mode='real', browsers=self.browser_count)

bridge_module.RealBridge.__init__ = patched_realbridge_init

# Patch _open_worker_browser to force headless=False
async def patched_open_worker_browser(self, index):
    choice = self.choices[index]
    profile_name = Path(choice.path).parent.name.replace('installed-chrome-', 'private-chrome-') + '-native'
    profile_name = profile_name.replace('sounddlib-chromium-', 'private-chromium-') + '-native'
    profile = ROOT / '.tools' / 'private-profiles' / profile_name
    self.profiles[choice.path] = profile
    source = f'{self.session_label or "Chrome"}/browser-{index+1}'
    environment = self.mixer.environment(index) if IS_LINUX else None
    leg = self.legs[index]
    leg.state = 'Запуск браузера'
    leg.error = ''
    leg.started_at = leg.started_unix = leg.search_started_at = leg.next_at = None
    self.routed[index] = False
    self.notify_status()
    extension_mode = Path(choice.path).parent.name.startswith('sounddlib-chromium-')
    browser_mode = 'Chromium' if extension_mode else 'Chrome'
    extension_dirs = unpacked_extension_dirs(ROOT / 'extension') if extension_mode else ()
    print(f'- Открываем {choice.name}: {browser_mode} / Playwright / локальный IPC (VISIBLE)...', flush=True)
    metadata = await self.worker.launch(source, profile=profile, executable=choice.path,
        private=self.private, audio_environment=environment,
        microphone=self.routes.channels[index][1] if not IS_LINUX else None,
        origin=self.microphone_origin, diagnostics=any(flag in sys.argv for flag in ('--network-diagnostics', '--daily-diagnostics')),
        extension_dirs=extension_dirs,
        headless=False)  # FORCE VISIBLE
    for extension in metadata.get('extensions', ()):
        print(f'[OK] {choice.name}: расширение {extension["name"]} {extension["version"]} загружено (ID: {extension["id"]}).', flush=True)
    for warning in metadata.get('extensionWarnings', ()):
        print(f'[WARNING] {choice.name}: {warning}', flush=True)
    if IS_LINUX:
        self.routes.register(choice, SimpleNamespace(pid=metadata.get('browserPid') or metadata['pids'][0],
            poll=lambda owned=self.worker, session=source: 0 if owned.closed or session in owned.sessions_closed else None))
    page = IPCPage(self.worker, source)
    if index < len(self.pages):
        self.pages[index] = page
    else:
        self.pages.append(page)
    self.routed[index] = False
    self.set_call_audio(index, False)
    self.router.clear(index)
    leg.started_at = leg.started_unix = leg.search_started_at = leg.next_at = None
    leg.error = leg.search_error = ''
    leg.settings_editing = False
    leg.settings_revision += 1
    try:
        await page.goto(URL)
    except WorkerCommandError as exc:
        if exc.kind == 'ProxyUnavailable':
            leg.state = leg.error = 'Прокси недоступен'
            self.notify_status()
            raise RuntimeError(f'{choice.name}: прокси недоступен.') from exc
        raise
    leg.state = 'Ожидание звонка'
    print(f'[OK] {choice.name}: сайт открыт браузером, управление подключено через IPC.', flush=True)

engine_module.PlaywrightIPCBridgeManager._open_worker_browser = patched_open_worker_browser


# ============ PATCH 3: Per-leg audio API endpoints ============
import webapp.server as server_module
from webapp.server import require_role, read_json, json_response, audit, schedule_broadcast, build_bridge_state, ApiError

async def handle_leg_audio(request):
    require_role(request, 'operator')
    index = int(request.match_info['index'])
    action = request.match_info['action']
    bridge = request.app[server_module.BRIDGE]
    try:
        leg = bridge.leg(index)
    except ValueError as exc:
        raise ApiError(404, str(exc))
    data = await read_json(request)
    if action == 'monitor':
        bridge.set_leg_monitor(index, bool(data.get('enabled', True)))
    elif action == 'microphone':
        bridge.set_leg_microphone(index, bool(data.get('enabled', True)))
    elif action == 'volume':
        bridge.set_leg_volume(index, int(data.get('volume', 100)))
    else:
        raise ApiError(404, 'Unknown action')
    audit(request, f'leg.{index}.audio.{action}')
    schedule_broadcast(request.app)
    return json_response({'ok': True, 'state': build_bridge_state(request.app)})

# Monkey-patch create_app to add routes
original_create_app = server_module.create_app

def patched_create_app(config):
    app = original_create_app(config)
    app.router.add_post('/api/leg/{index:\\d+}/audio/{action}', handle_leg_audio)
    return app

server_module.create_app = patched_create_app


# ============ PATCH 4: Inject per-leg UI into static/app.js ============
js_path = Path('/root/Desktop/Nektome/webapp/static/app.js')
if js_path.exists():
    js_content = js_path.read_text(encoding='utf-8')
    
    # Check if already patched
    if 'PER-LEG AUDIO CONTROLS INJECTED' not in js_content:
        injection = '''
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

// Update per-leg audio UI from state - call this from updateLive/refreshState
function updateLegAudioUI(state) {
  if (!state?.legs) return;
  state.legs.forEach((leg, i) => {
    const legEl = $(`[data-leg="${i}"]`);
    if (!legEl) return;
    const monChk = legEl.querySelector('[data-action="leg-monitor"]');
    if (monChk) monChk.checked = leg.monitor !== false;
    const micChk = legEl.querySelector('[data-action="leg-microphone"]');
    if (micChk) micChk.checked = leg.microphone !== false;
    const volRange = legEl.querySelector('[data-action="leg-volume"]');
    const volVal = legEl.querySelector('.vol-value');
    if (volRange && volVal) {
      volRange.value = leg.volume ?? 100;
      volVal.textContent = (leg.volume ?? 100) + '%';
    }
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
'''
        # Append at the end of file
        js_content = js_content.rstrip() + '\n' + injection + '\n'
        
        # Now patch the original refreshState() to call updateLegAudioUI
        # Find: async function refreshState() { ... }
        old_refresh = '''async function refreshState() {
  const data = await api('/api/state');
  S.state = data;
  S.user = data.user;
  S.csrf = data.csrf || S.csrf;
}'''
        new_refresh = '''async function refreshState() {
  const data = await api('/api/state');
  S.state = data;
  S.user = data.user;
  S.csrf = data.csrf || S.csrf;
  updateLegAudioUI(data);
}'''
        if old_refresh in js_content:
            js_content = js_content.replace(old_refresh, new_refresh)
            print("✓ Patched refreshState() to call updateLegAudioUI")
        else:
            print("⚠ Could not find exact refreshState to patch")
        
        # CRITICAL: Remove any redeclaration of refreshState that may have been added
        # Look for and remove the problematic pattern:
        # const originalRefreshState = refreshState;
        # function refreshState(state) { ... }
        bad_pattern = '''const originalRefreshState = refreshState;
function refreshState(state) {'''
        if bad_pattern in js_content:
            # Remove the entire bad block
            import re
            # Remove from "const originalRefreshState = refreshState;" to the closing brace of that function
            js_content = re.sub(
                r'const originalRefreshState = refreshState;\s*function refreshState\(state\) \{[\s\S]*?^\}',
                '',
                js_content,
                flags=re.MULTILINE
            )
            print("✓ Removed problematic refreshState redeclaration")
        
        js_path.write_text(js_content, encoding='utf-8')
        print("✓ Injected per-leg UI into app.js")


# ============ RUN ============
print("=" * 60)
print("Starting NektoBridge with:")
print("  ✅ Visible browsers (headless=False)")
print("  ✅ Extension loaded (extension_chromium_choices)")
print("  ✅ WARP SOCKS5 proxy (port 40000)")
print("  ✅ Per-leg audio controls (mute/speak/volume per partner)")
print("  ✅ Real display (uses your $DISPLAY)")
print("=" * 60)

from run_web import main
main()