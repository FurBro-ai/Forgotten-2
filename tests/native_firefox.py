import asyncio
import base64
import json
from pathlib import Path
import socket
import sys
import tempfile
import subprocess
from collections import deque
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
import numpy as np
from aiohttp import web


class CapturedVoice(main.BridgeVoiceClient):
    def __init__(self):
        self.client = SimpleNamespace(loop=asyncio.get_running_loop())
        self._player = None
        self._reader = None
        self.sequence = self.timestamp = 0
        self.decoder = main.discord.opus.Decoder()
        self.chunks = deque(maxlen=200)
        self.packet_count = 0
        self.speaking = []
        async def speak(state):
            self.speaking.append(state)
        def send(data):
            self.packet_count += 1
            self.chunks.append(self.decoder.decode(data))
        self._connection = SimpleNamespace(ws=SimpleNamespace(speak=speak), send_packet=send)

    def is_connected(self):
        return True

    def _get_voice_packet(self, data):
        return data

    async def finish(self):
        player = self._player
        self.stop_playing()
        if player:
            await asyncio.to_thread(player.join, 3)

    def values(self):
        pcm = b''.join(list(self.chunks)[-80:])
        return amplitudes(np.frombuffer(pcm, dtype='<i2')[::2] / 32768)


HTML = '''<!doctype html><meta charset="utf-8"><title>Native audio QA</title>
<h1>Original page</h1><form><input name="theme" value="original"></form>
<button id="searchCompanyBtn">Начать разговор</button>
<button id="qa-unrelated-cancel">Отмена</button>
<div class="chat-step scan" style="display:none"><div class="btnNektoLink">Остановить поиск</div></div>
<div class="callScreen" id="qa-call" style="display:none"><button id="qa-end">Завершить разговор</button></div>
<div id="qa-modal" role="dialog" style="display:none;position:fixed;inset:0;background:white;z-index:100">Завершить разговор? <button id="qa-yes">Да</button></div>
<div id="qa-cover" style="display:none;position:fixed;inset:0;background:white;z-index:200"></div>
<div class="chat-step connect error-1" id="qa-reconnect" style="display:none">
 <div class="main-panel"><div class="opened-label">Вас долго не было, соединение было прервано.<br>Подключиться снова?
  <button class="go-idle-button" id="qa-reconnect-yes">Да</button>
 </div></div>
</div>
<div class="user-sex"><button class="checked">Некто</button><button>Мужской</button><button>Женский</button></div>
<div class="peer-sex"><button class="checked">Любой</button><button>Мужской</button><button>Женский</button></div>
<div class="user-age"><button>18–25</button><button>26–35</button></div>
<div class="peer-age"><button class="checked">18–25</button><button>26–35</button></div>
<script>
for(const group of document.querySelectorAll('.user-sex,.peer-sex,.user-age,.peer-age')){
 for(const button of group.querySelectorAll('button')) button.onclick=event=>{
   if(!group.matches('.peer-age')) for(const other of group.querySelectorAll('button')) other.classList.remove('checked');
   button.classList.toggle('checked');
 };
}
localStorage.setItem('qa-original','original');
window.bootAPI=[fetch,XMLHttpRequest.prototype.open,XMLHttpRequest.prototype.send,
 Storage.prototype.getItem,Storage.prototype.setItem,navigator.mediaDevices.getUserMedia];
window.begin=async()=>{
 window.ctx=new AudioContext({sampleRate:48000});await ctx.resume();
 window.osc=ctx.createOscillator();window.gain=ctx.createGain();gain.gain.value=0;
 osc.connect(gain).connect(ctx.destination);osc.start();
 const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}});
 window.analyser=ctx.createAnalyser();analyser.fftSize=8192;
 ctx.createMediaStreamSource(stream).connect(analyser);
 window.micName=stream.getAudioTracks()[0].label;
};
window.useRTC=async()=>{
 gain.disconnect();const outgoing=ctx.createMediaStreamDestination();gain.connect(outgoing);
 window.sendPeer=new RTCPeerConnection();window.receivePeer=new RTCPeerConnection();
 outgoing.stream.getTracks().forEach(track=>sendPeer.addTrack(track,outgoing.stream));
 receivePeer.ontrack=event=>{window.remotePlayer=new Audio();remotePlayer.srcObject=event.streams[0];remotePlayer.play().catch(error=>window.qaError=String(error))};
 const gather=peer=>new Promise(resolve=>{if(peer.iceGatheringState==='complete')resolve();else peer.onicegatheringstatechange=()=>{if(peer.iceGatheringState==='complete')resolve()}});
 await sendPeer.setLocalDescription(await sendPeer.createOffer());await gather(sendPeer);
 await receivePeer.setRemoteDescription(sendPeer.localDescription);
 await receivePeer.setLocalDescription(await receivePeer.createAnswer());await gather(receivePeer);
 await sendPeer.setRemoteDescription(receivePeer.localDescription);
};
window.samples=()=>{const pcm=new Float32Array(analyser.fftSize);analyser.getFloatTimeDomainData(pcm);return Array.from(pcm)};
window.startClicks=0;window.cancelClicks=0;window.trustedClicks=[];
window.endClicks=0;window.confirmClicks=0;
document.querySelector('#qa-end').onclick=()=>{
 endClicks++;setTimeout(()=>document.querySelector('#qa-modal').style.display='block',300);
};
document.querySelector('#qa-yes').onclick=()=>{
 confirmClicks++;document.querySelector('#qa-modal').style.display='none';
 document.querySelector('#qa-call').style.display='none';document.querySelector('#searchCompanyBtn').style.display='block';
};
window.qaCover=()=>{document.querySelector('#qa-cover').style.display='block';setTimeout(()=>document.querySelector('#qa-cover').style.display='none',450)};
window.qaCall=()=>{document.querySelector('#searchCompanyBtn').style.display='none';document.querySelector('#qa-call').style.display='block'};
window.qaInactive=missing=>{
 document.querySelector('#qa-call').style.display='none';document.querySelector('.scan').style.display='none';
 document.querySelector('#searchCompanyBtn').style.display='none';document.querySelector('#qa-reconnect').style.display='block';
 document.querySelector('#qa-reconnect-yes').style.display=missing?'none':'block';
};
document.querySelector('#qa-reconnect-yes').onclick=event=>{
 sessionStorage.setItem('qa-reconnect-trusted',String(event.isTrusted));location.reload();
};
document.querySelector('#searchCompanyBtn').onclick=event=>{
 startClicks++;trustedClicks.push(event.isTrusted);
 document.querySelector('#searchCompanyBtn').style.display='none';document.querySelector('.scan').style.display='block';
};
document.querySelector('.btnNektoLink').onclick=event=>{
 cancelClicks++;trustedClicks.push(event.isTrusted);
 document.querySelector('.scan').style.display='none';document.querySelector('#searchCompanyBtn').style.display='block';
};
</script>'''
HTML += '<div style="height:1600px"></div><button id="qa-offscreen" onclick="window.offscreenTrusted=event.isTrusted">Offscreen fixture control</button>'


class RecordingPage(main.FirefoxPage):
    def __init__(self, *args):
        self.commands = []
        super().__init__(*args)

    async def command(self, method, params=None):
        self.commands.append((method, params))
        return await super().command(method, params)


async def wait(check, timeout=30):
    async with asyncio.timeout(timeout):
        while not await check():
            await asyncio.sleep(.2)


def amplitudes(pcm):
    values = np.asarray(pcm, dtype=float)
    spectrum = abs(np.fft.rfft(values * np.hanning(len(values))))
    return [float(max(spectrum[max(0, round(freq * len(values) / 48000) - 2):round(freq * len(values) / 48000) + 3]))
            for freq in (550, 850, 1100)]


def windowed_amplitude(samples, frequency):
    frames = np.asarray(samples)[:len(samples)//4800*4800].reshape(-1,4800)
    phase = np.arange(4800)/48000
    return float(np.mean(abs(np.mean(frames*np.exp(-2j*np.pi*frequency*phase),axis=1)))*2)


async def unit_checks():
    phase = np.arange(12*48000)/48000
    drifted = 1750*np.sin(2*np.pi*530.1*phase)
    assert windowed_amplitude(drifted,530)>1700
    assert windowed_amplitude(drifted,410)<10
    assert windowed_amplitude(np.zeros(len(drifted)),530)==0
    print('PASS: audio measurement accepts independent device clock drift while rejecting silence and another channel tone.',flush=True)
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)), \
         patch.object(main, 'clean_firefox_site_data', side_effect=AssertionError('Cleared native profile')):
        choice = main.BrowserChoice('QA Firefox', str(Path(directory) / 'private-firefox-1' / 'firefox.exe'), [])
        manager = main.NativeFirefoxBridgeManager((choice, choice), separate_profiles=True)
        manager.browser_command(choice, 'about:blank')
        profile = manager.profiles[choice.path]
        (profile / 'cookies.sqlite').write_bytes(b'unchanged QA sentinel')
        manager.browser_command(choice, 'about:blank')
        assert (profile / 'cookies.sqlite').read_bytes() == b'unchanged QA sentinel'
    print('PASS: native profiles and stored site data preserved.', flush=True)


async def recording_decode_check():
    import aiohttp
    if main.IS_LINUX:
        from linux_backend import firefox_binary
        path = Path(firefox_binary())
    else:
        active={str(Path(choice.path).resolve()).lower() for choice in main.find_browsers()}
        path=next(path for path in sorted((main.ROOT/'.tools').glob('private-firefox-*/firefox.exe')) if str(path.resolve()).lower() not in active)
    with tempfile.TemporaryDirectory(prefix='recording-qa-',dir=main.ROOT/'.tools',ignore_cleanup_errors=True) as directory:
        recording=await asyncio.to_thread(main.ConversationRecording,9,directory)
        try:
            for frame in range(75):
                t=(np.arange(960)+frame*960)/48000
                recording.submit(main.mix(*[(np.sin(2*np.pi*freq*t)*2000).astype('<i2').tobytes() for freq in (550,850,1100)]))
        finally:
            await asyncio.to_thread(recording.close)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
        process=subprocess.Popen([str(path),'-no-remote','-profile',directory,'--remote-debugging-port',str(port),'about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=main.IS_LINUX)
        page=None
        try:
            async with aiohttp.ClientSession() as session:
                for _ in range(120):
                    try:
                        websocket=await session.ws_connect(f'http://127.0.0.1:{port}/session');break
                    except aiohttp.ClientError:
                        await asyncio.sleep(.25)
                else:
                    raise RuntimeError('QA Firefox did not start')
                page=main.FirefoxPage(session,websocket,lambda pcm:None)
                await page.command('session.new',{'capabilities':{}})
                for _ in range(40):
                    contexts=(await page.command('browsingContext.getTree'))['contexts']
                    if contexts:
                        page.context_id=contexts[0]['context'];break
                    await asyncio.sleep(.2)
                encoded=base64.b64encode(recording.path.read_bytes()).decode('ascii')
                decoded=await page.evaluate('async encoded=>{const ctx=new OfflineAudioContext(1,1,48000);const data=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));const audio=await ctx.decodeAudioData(data.buffer);return {duration:audio.duration,channels:audio.numberOfChannels,samples:Array.from(audio.getChannelData(0).subarray(0,8192))}}',encoded)
                values=amplitudes(decoded['samples'])
                assert decoded['channels']==1 and abs(decoded['duration']-1.5)<.001 and min(values)>30,decoded['duration']
                assert recording.path.stat().st_size<15000
                await page.command('browser.close')
                await page.close()
                page=None
        finally:
            if main.IS_LINUX:
                from linux_backend import close_browser
                await asyncio.to_thread(close_browser, process)
            elif process.poll() is None:
                try:
                    await asyncio.to_thread(process.wait,timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    await asyncio.to_thread(process.wait,timeout=5)
    print('PASS: actual Firefox decodes small mono Ogg Opus file, exact duration and all three voices; existing mixer and browser sessions untouched.',flush=True)


async def browser_controls_check():
    """Real native Firefox control checks; no audio devices or public website."""
    import aiohttp
    if main.IS_LINUX:
        from linux_backend import firefox_binary
        path = Path(firefox_binary())
    else:
        path = main.ROOT / '.tools' / 'firefox' / 'firefox.exe'
    assert path.is_file(), 'QA needs the prepared Firefox executable'
    choices = tuple(main.BrowserChoice(f'QA controls {i + 1}', str(path), []) for i in range(2))
    app = web.Application()
    app.router.add_get('/', lambda _: web.Response(text=HTML, content_type='text/html'))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='native-controls-qa-', dir=main.ROOT / '.tools', ignore_cleanup_errors=True) as directory:
        base = Path(directory)
        with patch.object(main, 'URL', f'http://127.0.0.1:{port}/'), patch.object(main, 'FirefoxPage', RecordingPage), \
             patch.object(main, 'clean_firefox_site_data', side_effect=AssertionError('Native controls cleared site data')):
            manager = main.NativeFirefoxBridgeManager(choices, private=False, separate_profiles=True)
            startup_events = []
            async def prepare_audio():
                startup_events.append('audio')
                return True
            manager._connect_native_audio = AsyncMock(side_effect=prepare_audio)
            manager._pump = AsyncMock()
            manager._watch = AsyncMock()
            manager._route_audio = AsyncMock()
            manager.routes.restore = Mock()
            manager.mixer.close = Mock()
            if main.IS_LINUX:
                manager.mixer.prepare = AsyncMock()
            manager.launch_sequence.wait = AsyncMock()
            def command(choice, url):
                assert startup_events and startup_events[0] == 'audio', 'The mixer must be ready before Firefox launches'
                startup_events.append(choice.name)
                profile = base / choice.name.replace(' ', '-')
                profile.mkdir(exist_ok=True)
                return [choice.path, '-no-remote', '-profile', str(profile), url]
            manager.browser_command = command
            try:
                await manager.start()
                assert manager.running and len(manager.pages) == 2
                for index, page in enumerate(manager.pages):
                    await page.command('browsingContext.reload', {'context': page.context_id, 'wait': 'complete'})
                    assert await page.evaluate('() => bootAPI.every((api,i)=>api===[fetch,XMLHttpRequest.prototype.open,XMLHttpRequest.prototype.send,Storage.prototype.getItem,Storage.prototype.setItem,navigator.mediaDevices.getUserMedia][i])')
                    assert await page.evaluate('() => !window.__nektoAudio && !window.__kapiLocalSettings && localStorage.getItem("qa-original")==="original" && document.querySelector("input").value==="original"')
                    assert (await page.read_call_status())['start']
                    preferences = (await page.read_call_status())['peer_preferences']
                    assert preferences == {'age': ['18–25'], 'gender': ['Любой']}
                    await manager._update_call_state(page, index, False)
                    assert manager.legs[index].peer_preferences == preferences
                    await page.evaluate('() => {history.pushState({},"","/#/qa-settings");dispatchEvent(new PopStateEvent("popstate"));qaCover()}')
                    await manager.find_partner(index)
                    await manager.find_partner(index)
                    assert await page.evaluate('() => startClicks===1 && trustedClicks.every(Boolean)')
                    await manager.disconnect_partner(index)
                    assert await page.evaluate('() => cancelClicks===1')
                    await page.evaluate('() => qaCall()')
                    await manager.find_partner(index)
                    assert await page.evaluate('() => endClicks===0 && startClicks===1')
                    await manager.disconnect_partner(index)
                    assert await page.evaluate('() => endClicks===1 && confirmClicks===1')
                    requested = dict(my_gender=['Мужской'], peer_gender=['Любой'], my_age=['18–25'], peer_age=['18–25','26–35'])
                    assert await manager.apply_settings(index, requested)
                    groups = await manager.prepare_settings(index)
                    assert all([row['label'] for row in groups[key] if row['selected']] == labels for key, labels in requested.items())
                    assert manager.legs[index].peer_preferences == {'age': ['18–25','26–35'], 'gender': ['Любой']}
                    await page.evaluate('() => {document.querySelector(".peer-age").remove();document.querySelector(".peer-sex").remove()}')
                    assert (await page.read_call_status())['peer_preferences'] == {'age': None, 'gender': None}
                    await manager._update_call_state(page, index, False)
                    assert manager.legs[index].peer_preferences == {'age': ['18–25','26–35'], 'gender': ['Любой']}
                    await page.native_click('Array.from(document.querySelectorAll("#qa-offscreen"))')
                    assert await page.evaluate('() => window.offscreenTrusted===true')
                    context = page.context_id
                    page.context_id = 'stale-qa-context'
                    await page.recover_context(main.URL)
                    assert page.context_id == context
                    assert not any(method in ('webExtension.install', 'script.addPreloadScript', 'network.addIntercept', 'network.provideResponse') for method, _ in page.commands)
                    assert not any('removeFromPrincipal' in json.dumps(params) for _, params in page.commands)
                    await page.evaluate('() => qaInactive(false)')
                    assert (await page.read_call_status())['reconnect']
                    await manager.find_partner(index)
                    assert await page.evaluate('() => sessionStorage.getItem("qa-reconnect-trusted")==="true" && startClicks===1 && trustedClicks.every(Boolean)')
                    assert not (await page.read_call_status())['reconnect']
                    await manager.disconnect_partner(index)
                    await page.evaluate('() => qaInactive(true)')
                    # The cooldown is tested separately. Start a fresh independent recovery here.
                    manager._site_recovery_at.clear()
                    commands_before = len(page.commands)
                    await manager.find_partner(index)
                    assert sum(method == 'browsingContext.reload' for method, _ in page.commands[commands_before:]) == 1
                    assert await page.evaluate('() => startClicks===1 && trustedClicks.every(Boolean) && localStorage.getItem("qa-original")==="original"')
                    await manager.disconnect_partner(index)
                    await page.evaluate('() => {qaInactive(false);document.querySelector(".opened-label").firstChild.textContent="Голосовой чат уже был открыт в другой вкладке.";document.querySelector(".opened-label").childNodes[2].textContent="Хотите сделать эту вкладку активной?"}')
                    assert not await manager._reconnect_dialog(page)
                    assert not (await page.read_call_status())['reconnect']
                assert all(process.poll() is None for process in manager.owned_browsers)
                page = manager.pages[0]
                await page.command('browsingContext.reload', {'context': page.context_id, 'wait': 'complete'})
                for markup in ('<div class="banPopup">ОГРАНИЧЕНИЕ</div>',
                               '<div>Доступ к чатам с Вашего IP-адреса временно ограничен.</div>'):
                    # Restriction fixtures only; never search or interact with actual strangers.
                    await page.evaluate('() => {const e=document.createElement("div");e.id="qa-restriction";e.innerHTML=' + json.dumps(markup) + ';document.body.append(e)}')
                    assert (await page.read_call_status())['attention'] == 'Бан'
                    assert await manager._attention(page) == 'Бан'
                    manager.legs[0].auto_search = True
                    commands_before = len(page.commands)
                    await manager._update_call_state(page, 0, False)
                    assert not manager.legs[0].auto_search and manager.legs[0].state == 'Бан'
                    try:
                        await manager.find_partner(0)
                        raise AssertionError('A restriction allowed manual search')
                    except RuntimeError as exc:
                        assert str(exc) == 'Бан'
                    assert not any(method in ('browsingContext.reload', 'input.performActions') for method, _ in page.commands[commands_before:])
                    await page.evaluate('() => document.querySelector("#qa-restriction").style.display="none"')
                    assert not (await page.read_call_status())['attention'] and not await manager._attention(page)
                    await manager._update_call_state(page, 0, False)
                    assert not manager.legs[0].auto_search
                    await page.evaluate('() => document.querySelector("#qa-restriction").remove()')
                print('PASS: visible restriction popup and temporary IP limit stop/persist automatic search, block manual search, send no clicks/reloads, and hiding the popup cannot resume automatic actions.', flush=True)
                print('PASS: real Firefox restores inactivity with a trusted Yes click and site reload; missing Yes uses one F5-equivalent, searches once, preserves storage/APIs, and ignores the duplicate-tab prompt.', flush=True)
                print('PASS: selected peer filters read without opening settings, retained when groups disappear, and no site microphone permission reset.', flush=True)
                print('PASS: two real Firefox windows, reload/SPA, native trusted search/end/settings/scroll, stale binding recovery; original APIs and unrelated settings unchanged, no extension or network replacement.', flush=True)
            finally:
                await manager.stop()
    await runner.cleanup()
    print('PASS: isolated browser check closes only its temporary windows; live bots and mixer untouched.', flush=True)


async def run():
    await unit_checks()
    active_paths = {str(Path(choice.path).resolve()).lower() for choice in main.find_browsers()}
    paths = [path for path in sorted((main.ROOT / '.tools').glob('private-firefox-*/firefox.exe'))
             if str(path.resolve()).lower() not in active_paths][:2]
    assert len(paths) == 2, 'QA needs two unused project Firefox executables'
    choices = tuple(main.BrowserChoice(f'QA Firefox {i + 1}', str(path), []) for i, path in enumerate(paths))
    app = web.Application()
    app.router.add_get('/', lambda _: web.Response(text=HTML, content_type='text/html'))
    runner = web.AppRunner(app)
    await runner.setup()
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    await web.TCPSite(runner, '127.0.0.1', port).start()
    with tempfile.TemporaryDirectory(prefix='native-audio-qa-', dir=main.ROOT / '.tools', ignore_cleanup_errors=True) as directory:
        base = Path(directory)
        with patch.object(main, 'URL', f'http://127.0.0.1:{port}/'), patch.object(main, 'FirefoxPage', RecordingPage), \
             patch.object(main, 'clean_firefox_site_data', side_effect=AssertionError('Native mode cleared site data')):
            manager = main.NativeFirefoxBridgeManager(choices, private=False, separate_profiles=True)
            if '--matrix' in sys.argv:
                hub = main.SharedMatrixMixer(3)
                manager.mixer = hub.pairs[0]
                manager.routes.channels = hub.engine.channels[:2]
            manager.routes.state = base / 'restore-routes.json'
            async def next_browser():
                pass
            manager.launch_sequence.wait = next_browser
            def browser_command(choice, url):
                profile = base / choice.name.replace(' ', '-')
                profile.mkdir(exist_ok=True)
                return [choice.path, '-no-remote', '-profile', str(profile), url]
            manager.browser_command = browser_command
            feeder = None
            voice = None
            try:
                await manager.start()
                assert manager.audio_ready, manager.last_error
                for page in manager.pages:
                    snapshot=await page.read_call_status()
                    assert snapshot==dict(attention='',finished=False,connected=False,start=True,end=False,searching=False),snapshot
                    assert not await manager._button(page,'cancel'), 'An unrelated Cancel button cannot identify an ongoing search'
                    assert not any(method in ('webExtension.install', 'script.addPreloadScript') for method, _ in page.commands)
                    assert await page.evaluate('() => !window.__nektoAudio && !window.__kapiLocalSettings && !document.querySelector("#kapi-local-settings-status")')
                    assert await page.evaluate('() => bootAPI.every((api,i)=>api===[fetch,XMLHttpRequest.prototype.open,XMLHttpRequest.prototype.send,Storage.prototype.getItem,Storage.prototype.setItem,navigator.mediaDevices.getUserMedia][i])')
                    assert await page.evaluate('() => document.querySelector("input").value==="original" && localStorage.getItem("qa-original")==="original"')
                    assert not any(method in ('network.addIntercept','network.provideResponse') for method, _ in page.commands)
                    await page.command('browsingContext.reload', {'context': page.context_id, 'wait': 'complete'})
                    assert await page.evaluate('() => !window.__nektoAudio && !document.querySelector("#kapi-local-settings-status") && localStorage.getItem("qa-original")==="original"')
                    await page._evaluate('void begin().catch(error=>window.qaError=String(error))', activation=True)
                async def routed():
                    return all(manager.routed)
                await wait(routed)
                for index, page in enumerate(manager.pages):
                    async def ready():
                        error = await page.evaluate('() => window.qaError || null')
                        assert not error, error
                        return bool(await page.evaluate('() => window.micName || null'))
                    await wait(ready)
                    assert (await page.evaluate('() => micName')).startswith(manager.routes.channels[index][1])
                    await page.evaluate('async () => useRTC()')
                    await page.evaluate('(frequency) => {osc.frequency.value=frequency;gain.gain.value=.1}', (550, 850)[index])
                async def discord_tone():
                    pcm = (.1 * 32767 * np.sin(2 * np.pi * 1100 * np.arange(960) / 48000)).astype('<i2')
                    stereo = np.repeat(pcm, 2).astype('<i2').tobytes()
                    while True:
                        manager.router.feed_record_discord(1, stereo)
                        manager.feed_discord(1, stereo)
                        await asyncio.sleep(.02)
                feeder = asyncio.create_task(discord_tone())
                record_owner=SimpleNamespace(slot=9,manager=manager,voice_clients=[SimpleNamespace(is_connected=lambda:True)],ensure_voice_audio=lambda _:None)
                constructor=main.ConversationRecording
                with patch.object(main,'ConversationRecording',side_effect=lambda slot:constructor(slot,base)):
                    await main.BridgeBot.start_recording(record_owner)
                try:
                    await asyncio.sleep(2)
                finally:
                    recorded_path=await main.BridgeBot.stop_recording(record_owner)
                encoded=base64.b64encode(recorded_path.read_bytes()).decode('ascii')
                result=await manager.pages[0].evaluate('async encoded => {const data=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));const audio=await ctx.decodeAudioData(data.buffer);return {duration:audio.duration,channels:audio.numberOfChannels,samples:Array.from(audio.getChannelData(0).slice(9600,72000))}}',encoded)
                recorded_values=amplitudes(result['samples'])
                assert result['channels']==1 and 1.8<result['duration']<2.3 and min(recorded_values)>5, result['duration']
                assert recorded_path.stat().st_size<20000
                print('PASS: actual recording-start/stop handlers produce a small Opus file of real Firefox partners + Discord, decoded by Firefox with all three voices.',flush=True)
                for index, page in enumerate(manager.pages):
                    values = amplitudes(await page.evaluate('() => samples()'))
                    own, partner = values[index], values[1 - index]
                    assert partner > 5 and values[2] > 5 and own < min(partner, values[2]) * .05, values
                    print(f'PASS: mic {index+1} gets partner + Discord, no own voice: {values}', flush=True)
                monitor = []
                for _ in range(9):
                    frame = manager.router.read_monitor()
                    monitor.extend(np.frombuffer(frame, dtype='<i2')[::2] / 32768)
                    await asyncio.sleep(.02)
                values = amplitudes(monitor)
                assert min(values[:2]) > 5 and values[2] < min(values[:2]) * .05, values
                print('PASS: Discord monitor gets both partners, no returned Discord voice.', flush=True)
                voice = CapturedVoice()
                owner = SimpleNamespace(manager=manager)
                main.BridgeBot.play_monitor(owner, voice)
                await asyncio.sleep(2)
                values = voice.values()
                assert min(values[:2]) > 5 and values[2] < min(values[:2]) * .05, values
                assert voice.is_playing()
                print('PASS: actual Discord audio-player thread, PCM-to-Opus encoding and decoded outgoing audio contain both partners.', flush=True)
                # Reset a live render route while Discord input is still active, then require automatic recovery.
                def reset_render():
                    policy = main.AudioPolicy()
                    try:
                        pid = manager.routes.browser_pid(choices[0].path, policy, manager.routes.devices())
                        other_virtual = next(row['new'] for row in manager.routes.assigned
                                             if row['path'] == choices[1].path and row['direction'] == 'Render')
                        for role in range(3):
                            policy.set(pid, 'Render', role, other_virtual)
                    finally:
                        policy.close()
                await asyncio.to_thread(reset_render)
                async def repaired():
                    return await asyncio.to_thread(manager.routes.is_assigned, 0)
                await wait(repaired)
                await asyncio.sleep(1)
                values = amplitudes(await manager.pages[1].evaluate('() => samples()'))
                assert values[0] > 5 and values[2] > 5, values
                print('PASS: WebRTC audio element routing and automatic recovery after a lost browser render route.', flush=True)
                for _ in range(2):
                    await manager.connect_audio()
                    main.BridgeBot.play_monitor(owner, voice)
                    await asyncio.sleep(.5)
                    assert voice.is_playing() and all(manager.routed)
                values = voice.values()
                assert min(values[:2]) > 5 and values[2] < min(values[:2]) * .05, values
                print('PASS: repeated connect restores both browsers without stopping Discord playback or returning Discord input.', flush=True)
                pages=list(manager.pages);processes=list(manager.owned_browsers)
                await manager.restart_audio()
                assert manager.pages==pages and manager.owned_browsers==processes and all(process.poll() is None for process in processes)
                await asyncio.sleep(.5)
                assert min(voice.values()[:2])>5
                print('PASS: native bridge restart preserves both Firefox windows, calls and Discord playback; no relaunch or Enter prompt.',flush=True)
                owner.slot=99;owner.operation_lock=asyncio.Lock();owner.voice_clients=[voice];owner.panels={}
                owner.refresh_speakers=AsyncMock();owner.restore_voice=AsyncMock()
                owner.ensure_voice_audio=lambda vc:main.BridgeBot.play_monitor(owner,vc)
                context=manager.pages[0].context_id
                manager.pages[0].context_id='stale-qa-context'
                original_player=voice._player
                assert await main.BotFleet.recheck(SimpleNamespace(),[owner])==[]
                assert manager.pages[0].context_id==context
                assert manager.pages==pages and manager.owned_browsers==processes and voice._player is original_player
                assert all(process.poll() is None for process in processes)
                await asyncio.sleep(.5)
                assert min(voice.values()[:2])>5
                print('PASS: real admin health check recovers a stale tab reference and verifies virtual routes; both Firefox windows and Discord playback preserved.',flush=True)
                if '--matrix' in sys.argv:
                    await asyncio.to_thread(manager.mixer.close)
                    assert not manager.mixer.registered
                    async def restored_mixer():return manager.audio_healthy()
                    await wait(restored_mixer)
                    assert manager.mixer.registered and manager.mixer.hub.engine.audio_callbacks
                    await asyncio.sleep(2)
                    recovered=amplitudes(await manager.pages[1].evaluate('() => samples()'))
                    assert recovered[0]>5 and recovered[2]>5,recovered
                    print('PASS: closed Matrix process restarts automatically; existing audio callback, WebRTC microphones and partner/Discord sound recover.',flush=True)
                await voice.finish()
                voice = None
                for page in manager.pages:
                    await page.evaluate('() => gain.gain.value=0')
                await asyncio.sleep(1)
                manager.router.clear()
                for index, page in enumerate(manager.pages):
                    before = manager.notification_filters[index].detected
                    await page._evaluate('window.notification=new Audio(' + json.dumps(main.NOTIFICATION_URL) + ');void notification.play().catch(error=>window.qaError=String(error))', activation=True)
                    chunks = []
                    for _ in range(75):
                        chunks.append(manager.router.read_monitor())
                        await asyncio.sleep(.02)
                    peak = max(abs(np.frombuffer(b''.join(chunks), dtype='<i2').astype(int)))
                    assert manager.notification_filters[index].detected > before, 'Original Firefox MP3 notification not recognised'
                    assert peak == 0, peak
                print('PASS: original unmodified Nekto MP3 played by Firefox; notification removed inside Python audio bridge.', flush=True)
                # Test native clicks against a controlled page, without searching for real strangers.
                manager.tasks[1].cancel()
                await asyncio.gather(manager.tasks[1], return_exceptions=True)
                page = manager.pages[0]
                await page.evaluate('() => qaCover()')
                await manager.find_partner(0)
                await manager.find_partner(0)
                assert await page.evaluate('() => startClicks') == 1
                assert await manager._searching(page)
                snapshot=await page.read_call_status()
                assert snapshot['searching'] and not snapshot['start'] and not snapshot['end'],snapshot
                await manager._update_call_state(page, 0, False)
                assert manager.legs[0].state == 'Поиск'
                manager.legs[0].search_started_at = main.time.monotonic() - 121
                await manager._update_call_state(page, 0, False)
                assert await page.evaluate('() => cancelClicks') == 1
                assert not manager.legs[0].auto_search
                assert manager.legs[0].search_error and not await manager._searching(page)
                assert await page.evaluate('() => trustedClicks.length===2 && trustedClicks.every(Boolean)')
                assert await page.evaluate('() => document.querySelector("input").value==="original" && localStorage.getItem("qa-original")==="original"')
                print('PASS: real native mouse clicks, long-search stop link recognised, no repeated search, original settings preserved.', flush=True)
                await page.evaluate('() => qaCall()')
                snapshot=await page.read_call_status()
                assert snapshot['connected'] and snapshot['end'] and not snapshot['searching'] and not snapshot['start'],snapshot
                await manager._finish_call(page)
                assert await page.evaluate('() => endClicks===1 && confirmClicks===1 && document.querySelector("#searchCompanyBtn").getClientRects().length>0')
                assert any(method=='browsingContext.activate' for method,_ in page.commands)
                print('PASS: real Firefox waits for a temporary overlay and a late confirmation dialog; one trusted search and one confirmed end, no duplicate calls.',flush=True)
                requested=dict(my_gender=['Мужской'],peer_gender=['Любой'],my_age=['18–25'],peer_age=['18–25','26–35'])
                assert await manager.apply_settings(0,requested)
                groups=await manager.prepare_settings(0)
                assert all([row['label'] for row in groups[key] if row['selected']]==labels for key,labels in requested.items())
                manager.set_auto_search(0,True)
                try:
                    await manager.apply_settings(0,dict(requested,my_gender=['Женский']))
                    raise AssertionError('Settings applied with auto enabled')
                except RuntimeError as exc:
                    assert 'Выключите автопоиск' in str(exc)
                manager.set_auto_search(0,False)
                assert [row['label'] for row in (await manager.prepare_settings(0))['my_gender'] if row['selected']]==['Мужской']
                await page.native_click('Array.from(document.querySelectorAll("#qa-offscreen"))')
                assert await page.evaluate('() => window.offscreenTrusted===true')
                print('PASS: real native settings clicks/verification, auto prevents changes, offscreen controls reached with native wheel input.',flush=True)
                feeder.cancel()
                await asyncio.gather(feeder, return_exceptions=True)
                for page in manager.pages:
                    await page.evaluate('() => {gain.gain.value=0;ctx.close()}')
                manager.router.clear()
                if '--local-only' not in sys.argv:
                    page = manager.pages[0]
                    for command in ('browsingContext.navigate', 'browsingContext.reload'):
                        params = {'context': page.context_id, 'wait': 'complete'}
                        if command.endswith('navigate'):
                            params['url'] = 'https://nekto.me/audiochat#/'
                        await page.command(command, params)
                        assert await page.evaluate('() => !window.__nektoAudio && !window.__kapiLocalSettings && !document.querySelector("#kapi-local-settings-status")')
                        assert not any(m in ('network.addIntercept','network.provideResponse') for m, _ in page.commands)
                    print('PASS: live Nekto load/reload, no network interception or response replacement; no search or CAPTCHA interaction.', flush=True)
                print('PASS: real Firefox native startup, no extension/preload/API or network replacement, original fields/storage unchanged, real virtual microphone selection and independent audio routes.', flush=True)
            finally:
                if voice:
                    await voice.finish()
                if feeder:
                    feeder.cancel()
                    await asyncio.gather(feeder, return_exceptions=True)
                await manager.stop()
                await runner.cleanup()


async def matrix_load_check():
    import ctypes
    initialized=ctypes.windll.ole32.CoInitializeEx(None,0)
    import sounddevice as sd
    import time
    hub = main.SharedMatrixMixer(3)
    class LoadBridge(main.NativeFirefoxBridgeManager):
        async def _watch(self):await asyncio.Event().wait()
        async def _route_audio(self):await asyncio.Event().wait()
    managers = [LoadBridge((main.BrowserChoice('QA','qa.exe'),)*2) for _ in range(3)]
    streams = []
    captured = [[] for _ in range(6)]
    statuses = []
    positions = [0]*6
    frequencies = [410,530,650,770,890,1010]
    tasks = []
    recording_directory=tempfile.TemporaryDirectory(prefix='matrix-recording-qa-',dir=main.ROOT/'.tools')
    recordings=[]
    try:
        for index, manager in enumerate(managers):
            manager.mixer = hub.pairs[index]
            manager.running = True
            manager.routes=SimpleNamespace(is_assigned=lambda _:True,assign=lambda _:(_ for _ in ()).throw(AssertionError('Healthy route changed')))
            await manager.connect_audio()
            tasks.extend(manager.tasks)
        await asyncio.sleep(.1)
        devices = sd.query_devices()
        wasapi = {i for i,h in enumerate(sd.query_hostapis()) if h['name']=='Windows WASAPI'}
        def device(name, capture):
            return next(i for i,d in enumerate(devices) if d['hostapi'] in wasapi and name in d['name'] and d['max_input_channels' if capture else 'max_output_channels']>=2)
        for index,(render,capture,*_) in enumerate(hub.engine.channels):
            def callback(indata,outdata,frames,clock,status,index=index):
                if status:statuses.append(str(status))
                phase=np.arange(positions[index],positions[index]+frames)
                positions[index]+=frames
                pcm=(2500*np.sin(2*np.pi*frequencies[index]*phase/48000)).astype('<i2')
                outdata[:]=np.repeat(pcm[:,None],2,axis=1)
                captured[index].append(indata[:,0].copy())
            stream=sd.Stream(device=(device(capture,True),device(render,False)),samplerate=48000,channels=(2,2),dtype='int16',blocksize=480,callback=callback)
            stream.start();streams.append(stream)
        await asyncio.sleep(2)
        constructor=main.ConversationRecording
        with patch.object(main,'ConversationRecording',side_effect=lambda slot:constructor(slot,recording_directory.name)):
            for index,manager in enumerate(managers):
                owner=SimpleNamespace(slot=index+1,manager=manager,voice_clients=[SimpleNamespace(is_connected=lambda:True)],ensure_voice_audio=lambda _:None)
                await main.BridgeBot.start_recording(owner)
                recordings.append(manager.router.recording)
        for samples in captured:samples.clear()
        statuses.clear()
        gaps=hub.engine.packet_gaps
        ticks=hub.engine.audio_ticks
        # Deliberately block UI work repeatedly while six real Windows streams run.
        start=time.monotonic()
        for _ in range(30):
            await asyncio.gather(*(manager.connect_audio() for manager in managers))
            time.sleep(.15)
            await asyncio.sleep(.25)
        elapsed=time.monotonic()-start
        assert not hub.engine.error,hub.engine.error
        assert hub.engine.packet_gaps==gaps, f'Local UDP packets lost: {hub.engine.packet_gaps-gaps}'
        assert abs((hub.engine.audio_ticks-ticks)*.02-elapsed)<.1
        for index,parts in enumerate(captured):
            samples=np.concatenate(parts).astype(np.float64)
            windows=samples[:len(samples)//480*480].reshape(-1,480)
            silent=float(np.mean(np.sqrt(np.mean(windows**2,axis=1))<20))
            def amplitude(frequency):
                # Independent VAIO clocks can drift: do not cancel tone phases across a 12-second recording.
                return windowed_amplitude(samples,frequency)
            partner=amplitude(frequencies[index^1]);own=amplitude(frequencies[index])
            residual=samples[2:]+samples[:-2]-2*np.cos(2*np.pi*frequencies[index^1]/48000)*samples[1:-1]
            distortion=float(np.sqrt(np.mean(residual**2))/np.sqrt(np.mean(samples**2)))
            assert partner>500 and own<partner*.03 and silent<.01,(index,partner,own,silent)
            assert distortion<.01,(index,'discontinuous audio',distortion)
            print(f'PASS: real channel {index+1}, partner={partner:.0f}, own={own:.1f}, silent windows={silent:.2%}, discontinuity={distortion:.3%}',flush=True)
        assert not statuses,statuses[:10]
        for recording in recordings:
            assert recording.active and recording.samples>=elapsed*48000*.98,(recording.slot,recording.error,recording.samples)
            await asyncio.to_thread(recording.close)
            assert recording.path.stat().st_size<100000
        print(f'PASS: six simultaneous duplex Windows channels, three filtered pairs and Opus recordings, 90 reconnect checks, blocked UI; {elapsed:.2f}s continuous audio, no lost VBAN packets or device underruns.',flush=True)
    finally:
        for manager in managers:manager.router.recording=None
        for recording in recordings:
            if recording.thread.is_alive():await asyncio.to_thread(recording.close)
        for stream in streams:stream.stop();stream.close()
        for manager in managers:manager.running=False
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        for manager in managers:await asyncio.to_thread(manager.mixer.close)
        recording_directory.cleanup()
        if initialized>=0:ctypes.windll.ole32.CoUninitialize()


async def startup_lifecycle_check(*, multi=False):
    # Exercise the production entry point and fleet; only external IO is replaced.
    fleet_size, browser_total = (4, 11) if multi else (3, 6)
    fixture_slots = list(range(1, fleet_size + 1))
    for scenario in (('complete',) if multi else ('complete', 'cancel_ready', 'cancel_launch', 'fail_worker', 'fail_configuration')):
        with tempfile.TemporaryDirectory() as directory:
            events, managers, bots, shutdowns, relays, locks = [], [], [], [], [], []
            clients_ready, launch_paused, release, primary_closed = (asyncio.Event() for _ in range(4))
            counter = {'clients':0}
            original_sleep = asyncio.sleep
            def choices(pair=0, *, count=2):
                if scenario == 'fail_worker' and pair == 2:
                    raise RuntimeError('QA browser preparation failed')
                return tuple(main.BrowserChoice(f'QA Firefox {pair*2+i+1}', f'qa-firefox-{pair*2+i+1}.exe') for i in range(count))
            class Manager:
                def __init__(self, browser_choices, **kwargs):
                    self.choices = browser_choices
                    self.browser_count = len(browser_choices)
                    assert kwargs.get('browser_count', 2) == self.browser_count
                    self.page_audio = False
                    self.running = False
                    self.opened = []
                    self.stop_count = 0
                    self.owner_bot = None
                    managers.append(self)
                async def start(self):
                    if self.running:return
                    self.running = True
                    for choice in self.choices:
                        await self.launch_sequence.wait()
                        self.opened.append(choice.name)
                        events.append(('browser', choice.name))
                        await original_sleep(0)
                        self.launch_sequence.ready()
                async def stop(self):
                    self.stop_count += 1
                    for name in self.opened:
                        events.append(('browser_closed', name))
                    self.opened.clear()
                    self.running = False
            class Bot:
                def __init__(self, manager, slot=1, primary=True):
                    self.manager, self.slot, self.primary = manager, slot, primary
                    self.user = SimpleNamespace(display_name=f'QA bot {slot}')
                    self.control_ready = self.stopping = self.closed = False
                    self.active_controls = set()
                    self.voice_clients, self.panels = [], {}
                    self.resource_closes = 0
                    bots.append(self)
                async def __aenter__(self):return self
                async def __aexit__(self, *args):await self.close()
                async def start(self, token):
                    assert token == f'qa-token-{self.slot}'
                    assert len([item for item in events if item[0] == 'browser']) == browser_total
                    self.control_ready = True
                    counter['clients'] += 1
                    events.append(('client', self.slot))
                    self.fleet.announce_ready()
                    if counter['clients'] == fleet_size:clients_ready.set()
                    if self.primary:
                        await clients_ready.wait()
                        await release.wait()
                    else:
                        await primary_closed.wait()
                        await release.wait()
                        self.stopping = True
                async def close(self):
                    if self.closed:return
                    self.closed = self.stopping = True
                    self.resource_closes += 1
                    await self.manager.stop()
                    events.append(('client_closed', self.slot))
                    if self.primary:
                        primary_closed.set()
            class Shutdown:
                def __init__(self, *args):
                    self.closes = 0
                    shutdowns.append(self)
                def close(self):self.closes += 1
            class Relay:
                def __init__(self, fleet):
                    self.closes = 0
                    relays.append(self)
                async def close(self):self.closes += 1
            class Kernel:
                def CloseHandle(self, handle):locks.append(handle)
            def lock(token):return Kernel(), int(token.rsplit('-', 1)[1])
            def load_environment(_):
                main.os.environ.update(DISCORD_TOKEN='qa-token-1', DISCORD_TOKEN_2='qa-token-2', DISCORD_TOKEN_3='qa-token-3')
                if multi:
                    main.os.environ['DISCORD_TOKEN_4'] = 'qa-token-4'
            def configure(fleet):
                if scenario == 'fail_configuration':
                    raise RuntimeError('QA mixer configuration failed')
                for bot, _ in fleet.entries:
                    bot.fleet = fleet
                    bot.manager.owner_bot = bot
                    bot.manager.session_label = f'Бот {bot.slot}'
            async def enter(prompt):
                events.append(('enter', prompt))
                assert len([item for item in events if item[0] == 'browser']) >= 1
                if scenario == 'cancel_launch' and len([item for item in events if item[0] == 'browser']) == 3:
                    launch_paused.set()
                    await asyncio.Event().wait()
            from contextlib import ExitStack
            from unittest.mock import patch
            loggers = [main.logging.getLogger(name) for name in
                       ('discord.ext.voice_recv.opus', 'discord.ext.voice_recv.reader', 'discord.voice_state', 'discord.client')]
            filters = [list(logger.filters) for logger in loggers]
            task = None
            try:
                with ExitStack() as stack:
                    stack.enter_context(patch.object(main, 'ROOT', Path(directory)))
                    stack.enter_context(patch.object(main.BrowserLaunchSequence, 'delay_seconds', 0))
                    stack.enter_context(patch.dict(main.os.environ, {'KAPITOSHKA_BROWSER_STARTUP': 'step'}, clear=True))
                    if main.IS_LINUX:
                        stack.enter_context(patch('linux_backend.terminal_input', AsyncMock(return_value='2')))
                    for name, replacement in (('configure_console', lambda:None), ('prepare_console', lambda:None), ('configure_audio_priority', lambda:None),
                                              ('load_dotenv', load_environment), ('instance_lock', lock),
                                              ('ConsoleShutdown', Shutdown), ('ConsoleErrorRelay', Relay),
                                              ('private_firefox_copies', choices), ('playwright_chrome_choices', choices), ('choose_chrome_source', lambda:(choices, 'QA')),
                                              ('choose_session_mode', lambda:True), ('choose_audio_mode', lambda _:False),
                                              ('NativeFirefoxBridgeManager', Manager), ('PlaywrightIPCBridgeManager', Manager), ('create_bot', Bot),
                                              ('install_audio_tools', lambda _:None), ('wait_for_browser_enter', enter)):
                        stack.enter_context(patch.object(main, name, replacement))
                    stack.enter_context(patch.object(main.BotFleet, 'configure_native_audio', configure))
                    task = asyncio.create_task(main.main())
                    if scenario.startswith('fail_'):
                        result = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=3)
                        assert isinstance(result[0], RuntimeError)
                        assert len(bots) == (2 if scenario == 'fail_worker' else 3)
                        assert all(bot.resource_closes == 1 and bot.closed for bot in bots)
                        assert all(manager.stop_count == 1 and not manager.running for manager in managers)
                        assert not any(item[0] in ('browser', 'client') for item in events)
                        assert sorted(locks) == [1,2,3]
                        assert all(item.closes == 1 for item in shutdowns) and not relays
                        continue
                    if scenario == 'cancel_launch':
                        await asyncio.wait_for(launch_paused.wait(), timeout=3)
                    else:
                        await asyncio.wait_for(clients_ready.wait(), timeout=3)
                        assert bots[0].fleet.startup_announced and all(bot.control_ready for bot in bots)
                    assert len(bots) == len(managers) == fleet_size
                    assert [manager.browser_count for manager in managers] == ([2, 2, 2, 5] if multi else [2, 2, 2])
                    assert [bot.slot for bot in bots] == fixture_slots
                    assert [bot.primary for bot in bots] == [True] + [False] * (fleet_size - 1)
                    if scenario == 'complete':
                        release.set()
                        await asyncio.wait_for(task, timeout=3)
                        assert bots[0].fleet.failures == {1}
                    else:
                        task.cancel()
                        result = await asyncio.gather(task, return_exceptions=True)
                        assert isinstance(result[0], asyncio.CancelledError)
                    opened = [item[1] for item in events if item[0] == 'browser']
                    expected = [f'QA Firefox {index}' for index in range(1, 4 if scenario == 'cancel_launch' else browser_total + 1)]
                    assert opened == expected
                    assert sorted(item[1] for item in events if item[0] == 'browser_closed') == sorted(opened)
                    assert all(bot.resource_closes == 1 and bot.closed for bot in bots)
                    assert all(manager.stop_count == 1 and not manager.running for manager in managers)
                    assert sorted(locks) == fixture_slots and all(item.closes == 1 for item in shutdowns + relays)
                    if scenario != 'cancel_launch':
                        assert [item[0] for item in events[:11]] == ['browser','enter','browser','enter','browser','enter','browser','enter','browser','enter','browser']
                        assert len([item for item in events if item[0] == 'enter']) == browser_total - 1
                    assert (Path(directory) / 'recordings').is_dir()
                    assert not any(not item.done() for item in bots[0].fleet.tasks)
            finally:
                if task:
                    if not task.done():task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                assert all(logger.filters == previous for logger, previous in zip(loggers, filters))
                for logger, previous in zip(loggers, filters):logger.filters[:] = previous
    print(f'PASS: production main.main + BotFleet starts {fleet_size} isolated voice bots/{browser_total} browsers in Enter order and closes all started resources and token locks once.', flush=True)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    asyncio.run(startup_lifecycle_check() if '--startup-only' in sys.argv else browser_controls_check() if '--browser-only' in sys.argv else matrix_load_check() if '--matrix-load' in sys.argv else recording_decode_check() if '--recording-only' in sys.argv else run())
