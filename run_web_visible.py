#!/usr/bin/env python3
"""Run web app with visible browser + extension on real display."""
import os
import sys
os.environ.setdefault('WEB_MODE', 'real')
os.environ.setdefault('WEB_TRUST_PROXY', 'true')
os.environ.setdefault('WEB_PUBLIC_ORIGIN', 'https://bridge.example.com')
os.environ.setdefault('WEB_SECURE_COOKIES', 'false')
os.environ.setdefault('WEB_BROWSER_COUNT', '5')
os.environ.setdefault('NEKTO_PROXY_ENABLED', 'true')
os.environ.setdefault('NEKTO_PROXY_TYPE', 'socks5')
os.environ.setdefault('NEKTO_PROXY_HOST', '127.0.0.1')
os.environ.setdefault('NEKTO_PROXY_PORT', '40000')

# Use real display, not Xvfb
# DISPLAY should be set in your environment (e.g., :0 or :1)
# KAPITOSHKA_XVFB_ACTIVE=0 to disable Xvfb usage

sys.path.insert(0, '/root/Desktop/Nektome')

# Patch bridge to use extension_chromium_choices and non-headless
import webapp.bridge as bridge_module
import main as engine_module
from pathlib import Path
from browser_ipc import BrowserWorker, IPCPage, WorkerCommandError, unpacked_extension_dirs
from main import ROOT, IS_LINUX, URL, session_journal, SimpleNamespace

original_realbridge_init = bridge_module.RealBridge.__init__

def patched_realbridge_init(self, config, events):
    super(bridge_module.RealBridge, self).__init__(config, events)
    import main as engine
    engine.session_journal = None
    self._start_task = None
    # Use extension chromium (loads extension) instead of regular chrome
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
    self._sync_legs()
    self.events.info('Движок браузера готов (extension + visible)', mode='real', browsers=self.browser_count)

bridge_module.RealBridge.__init__ = patched_realbridge_init

# Also patch PlaywrightIPCBridgeManager._open_worker_browser to force headless=False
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

# Now run the web app
from run_web import main
main()