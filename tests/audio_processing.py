import asyncio
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock, Mock
import struct
from contextlib import ExitStack
from collections import deque

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
import numpy as np
from discord.ext.voice_recv.reader import AudioReader, SpeakingTimer, UDPKeepAlive


def ready_gateway(bot):
    bot._ready = asyncio.Event()
    bot._ready.set()
    bot.ws = SimpleNamespace(open=True, socket=SimpleNamespace(), close=AsyncMock())


def test_live_audio_backlog():
    frame=lambda value:np.full(960,value,dtype='<i2').tobytes()
    buffer=main.FrameBuffer()
    for value in range(1,26):buffer.put(frame(value))
    assert np.frombuffer(buffer.pop(),dtype='<i2')[0]==23 and len(buffer.frames)==2
    buffer=main.FrameBuffer();buffer.put(frame(1)+frame(2))
    assert buffer.pop()==frame(1) and buffer.pop()==frame(2)
    router=main.AudioRouter()
    for value in range(1,26):router.monitor.append(frame(value))
    assert np.frombuffer(router.read_monitor(),dtype='<i2')[0]==24
    output=main.SampleQueue();output.put(frame(1));output.take(100)
    for value in range(2,11):output.put(frame(value))
    latest=output.take(960)
    assert np.max(abs(latest-8/32768))<1e-8 and len(output.frames)==2
    output.clear();output.put(frame(1234))
    assert np.max(abs(output.take(1000)[:960]-1234/32768))<1e-8
    print('PASS: delayed live PCM queues discard stale speech, preserve normal frame order and never return the old partial output after a backlog.')

def test_discord_outgoing_jitter():
    router = main.AudioRouter(discord_jitter_frames=2)
    output = []
    for tick in range(30):
        arrivals = [] if tick == 7 else [7, 8] if tick == 8 else [tick]
        for number in arrivals:
            router.feed_discord(1, np.full(1920, (number + 1) * 100, dtype='<i2').tobytes())
        output.append(int(np.frombuffer(router.tick()[0], dtype='<i2')[0]))
    assert output[:2] == [0, 0]
    assert output[2:] == [number * 70 for number in range(1, 29)], output
    assert router.discord_short_gaps == 0
    print('PASS: outgoing Discord voice absorbs one delayed 20ms packet without inserting silence and preserves sample order.')


def test_call_boundary_discards_old_audio():
    choice = main.BrowserChoice('QA', 'qa-firefox.exe')
    manager = main.NativeFirefoxBridgeManager((choice, choice))
    manager.running = manager.audio_ready = True
    manager.routed[:] = [True, True]
    manager.notification_filters = [None, None]
    router = manager.router = main.AudioRouter()
    mixer = manager.mixer = SimpleNamespace(
        received=deque(), outputs=[main.SampleQueue(), main.SampleQueue()],
        playback=[main.queue.Queue(), main.queue.Queue()],
    )
    old = np.full(main.SAMPLES, 2000, dtype='<i2').tobytes()
    new = np.full(main.SAMPLES, 6000, dtype='<i2').tobytes()
    router.feed_remote(0, old)
    router.monitor.append(old)
    mixer.received.append((0, old))
    mixer.outputs[1].put(old)
    mixer.playback[1].put(old)
    manager.set_call_audio(0, False)
    assert not any(mixer.outputs[1].take(main.SAMPLES))
    assert mixer.playback[1].empty()
    assert not any(router.read_monitor())
    mixer.received.append((0, old))
    manager._audio_tick()
    assert not any(mixer.outputs[1].take(main.SAMPLES))
    mixer.received.extend(((0, old), (1, new)))
    manager.set_call_audio(0, True)
    manager._audio_tick()
    assert not any(mixer.outputs[1].take(main.SAMPLES))
    assert np.allclose(mixer.outputs[0].take(main.SAMPLES), 4200 / 32768)
    mixer.received.append((0, new))
    manager._audio_tick()
    assert np.allclose(mixer.outputs[1].take(main.SAMPLES), 4200 / 32768)
    with patch.object(main, 'IS_LINUX', True):
        router.feed_remote(0, old)
        mixer.outputs[1].put(old)
        manager.set_audio_route(0, False)
        assert not any(mixer.outputs[1].take(main.SAMPLES))
        mixer.received.append((0, old))
        manager._audio_tick()
        assert not any(mixer.outputs[1].take(main.SAMPLES))
        mixer.received.append((0, old))
        manager.set_audio_route(0, True)
        mixer.received.append((0, new))
        manager._audio_tick()
        assert np.allclose(mixer.outputs[1].take(main.SAMPLES), 4200 / 32768)
    print('PASS: call boundaries discard old capture, monitor and mixed playback, preserving fresh audio from either peer.')


def test_matrix_worker_backlog():
    from unittest.mock import Mock
    engine=main.MatrixMixer(6)
    engine.pending_ticks=4
    engine.process_audio=Mock(side_effect=engine.stopped.set)
    engine.audio_worker()
    assert engine.pending_ticks==0 and engine.process_audio.call_count==1
    choice=main.BrowserChoice('QA','qa-firefox.exe')
    manager=main.NativeFirefoxBridgeManager((choice,choice))
    manager.running=manager.audio_ready=True
    received=deque((0,np.full(960,value,dtype='<i2').tobytes()) for value in range(1,101))
    manager.mixer=SimpleNamespace(received=received,outputs=[main.SampleQueue(),main.SampleQueue()])
    manager.notification_filters=[SimpleNamespace(reset=Mock()),None]
    manager.filter_remote=Mock(side_effect=lambda index,pcm:pcm)
    manager._audio_tick()
    assert manager.filter_remote.call_count==1 and len(manager.filter_remote.call_args.args[1])==5760
    manager.notification_filters[0].reset.assert_called_once()
    result=manager.mixer.outputs[1].take(960)
    assert abs(float(result.mean())-68/32768)<1e-7
    print('PASS: a stalled Matrix worker coalesces overdue ticks instead of generating a burst of silence; only recent audio is filtered and forwarded.')

def test_matrix_threaded_pipeline():
    import threading, time
    hub=main.SharedMatrixMixer(3)
    engine=hub.engine
    managers=[]
    for pair in hub.pairs:
        manager=main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),)*2)
        manager.running=manager.audio_ready=True
        manager.mixer=pair
        assert all(manager.notification_filters), 'Exercise the actual six DSP filters'
        engine.audio_callbacks[pair.number]=manager._audio_tick
        engine.prime_audio(pair.number)
        managers.append(manager)
    engine.enabled[:]=[True]*6
    engine.audio_thread=threading.Thread(target=engine.audio_worker,daemon=True)
    engine.audio_thread.start()
    outputs=[]
    frequencies=200+np.arange(6)*150
    blocked=threading.Event()
    holder=None
    def hold_processing():
        with engine.callback_lock:
            blocked.set()
            time.sleep(.24)
    beginning=time.perf_counter()
    try:
        for sequence in range(700):
            if sequence==200:
                holder=threading.Thread(target=hold_processing,daemon=True)
                holder.start()
                assert blocked.wait(1)
            phase=(np.arange(119)+119*sequence)/48000
            pcm=(2500*np.sin(2*np.pi*phase[:,None]*frequencies)).astype('<i2')
            packet=struct.pack('<4sBBBB16sI',b'VBAN',3,118,5,1,b'KapiOutput',sequence)+pcm.tobytes()
            result=engine.accept_packet(packet)
            assert result is not None
            outputs.append(np.frombuffer(result[28:],dtype='<i2').reshape(119,6))
            time.sleep(max(0,beginning+(sequence+1)*119/48000-time.perf_counter()))
        holder.join(timeout=2)
        assert not holder.is_alive()
        # Allow the last signalled tick to finish before checking the queues.
        deadline=time.perf_counter()+1
        while engine.pending_ticks and time.perf_counter()<deadline:
            time.sleep(.01)
        assert not engine.error, engine.error
        assert engine.audio_ticks==(700*119)//960 and engine.pending_ticks==0
        recovered=np.concatenate(outputs)[50000:].astype(float)
        rms=np.sqrt(np.mean(recovered**2,axis=0))
        assert min(rms)>1000, rms
        phase=np.arange(len(recovered))/48000
        levels=2*abs(np.exp(-2j*np.pi*frequencies[:,None]*phase)@recovered)/len(recovered)
        partners=(1,0,3,2,5,4)
        for destination,source in enumerate(partners):
            assert levels[source,destination]>1000, levels
            assert np.max(np.delete(levels[:,destination],source))<300, levels
        assert all(len(pair.received)<=20 for pair in hub.pairs)
        assert all(len(output.frames)<=3 for output in engine.outputs)
    finally:
        engine.stopped.set()
        with engine.audio_condition:
            engine.audio_condition.notify_all()
        if holder:
            holder.join(timeout=2)
        engine.audio_thread.join(timeout=2)
        assert not engine.audio_thread.is_alive(), 'The simulated audio worker must stop cleanly'
    print('PASS: actual threaded Matrix pipeline and all six DSP filters preserve independent partner tones and recover after a 240ms processing stall, without hardware or real sockets.')


def test_mix_headroom():
    waveform=(np.sin(2*np.pi*np.arange(960)*400/48000)*30000).astype('<i2')
    ordinary=np.frombuffer(main.mix(waveform.tobytes()),dtype='<i2')
    assert np.max(abs(ordinary-waveform*.7))<1.1
    loud=np.frombuffer(main.mix(waveform.tobytes(),waveform.tobytes()),dtype='<i2').astype(float)
    expected=waveform.astype(float)*32767/np.max(abs(waveform.astype(float)))
    assert np.max(abs(loud-expected))<1.1
    assert np.max(abs(loud))<=32767 and np.count_nonzero(abs(loud)==32767)<50
    print('PASS: simultaneous loud voices retain their waveform instead of hard clipping; normal volume is unchanged.')


def test_decoder_gap_recovery():
    from unittest.mock import Mock
    from discord.ext.voice_recv import rtp
    main.install_decoder_drain()
    sink=SimpleNamespace(wants_opus=lambda:False)
    router=SimpleNamespace(sink=sink,waiter=SimpleNamespace(register=Mock(),unregister=Mock()))
    encoder=main.discord.opus.Encoder()
    tone=np.repeat((np.sin(np.arange(960)*.05)*2000).astype('<i2'),2).tobytes()
    opus=encoder.encode(tone,960)
    def packet(seq):
        value=rtp.decode_rtp(struct.pack('!BBHII',0x80,120,seq,seq*960,42)+opus)
        value.decrypted_data=opus
        return value
    decoder=main.PacketDecoder(router,42)
    decoder._last_seq=10;decoder._last_ts=9600
    decoder._nekto_pending=deque([packet(12),packet(13)])
    seen=[]
    original=decoder._decoder.decode
    decoder._decoder.decode=Mock(wraps=original)
    for _ in range(3):
        value=decoder._get_next_packet(0);decoder._flag_ready_state()
        decoded,pcm=decoder._decode_packet(value)
        assert len(pcm)==3840
        seen.append(decoded.sequence)
        decoder._last_seq=decoded.sequence;decoder._last_ts=decoded.timestamp
    assert seen==[11,12,13] and decoder._nekto_missing_packets==1
    assert decoder._decoder.decode.call_args_list[0].kwargs=={'fec':True}
    assert decoder._get_next_packet(0) is None
    decoder._nekto_pending=deque([packet(13),packet(12),packet(100)])
    assert decoder._get_next_packet(0).sequence==100,'Duplicates/late packets must be discarded; large gaps must not create a long synthetic backlog'
    decoder._last_seq=65535;decoder._last_ts=1234;decoder._nekto_held=packet(1)
    assert decoder._get_next_packet(0).sequence==0
    decoder.reset()
    assert decoder._nekto_held is None and not decoder._nekto_pending
    decoder.destroy()
    print('PASS: actual Opus decoder fills short RTP gaps with FEC/PLC, preserves all received packets, drops duplicates, handles sequence wrap and bounds large-gap latency.')


def filter_signal(signal):
    filter = main.NotificationFilter.load()
    result = b''.join(filter.process(signal[i:i+960].astype('<i2').tobytes()) for i in range(0, len(signal), 960))
    return filter, np.frombuffer(result, dtype='<i2').astype(float)


def test_filter():
    reference = main.NotificationFilter.load().reference
    for offset in (0, 17, 997, 5000):
        signal = np.concatenate((np.zeros(offset), reference * .6, np.zeros(12000)))
        filter, result = filter_signal(signal)
        assert filter.detected == 1 and abs(result).max() < 5
    tone = np.sin(2*np.pi*437*np.arange(60000)/48000) * 3500
    filter, result = filter_signal(tone)
    assert filter.detected == 0
    assert np.max(abs(result - tone[:len(result)])) <= 1
    rng = np.random.default_rng(0)
    noise = rng.normal(0, 2500, 60000)
    filter, result = filter_signal(noise)
    assert filter.detected == 0 and np.max(abs(result - noise[:len(result)])) <= 1
    mixed = np.concatenate((np.zeros(997), reference*.6, np.zeros(12000)))
    voice = np.sin(2*np.pi*437*np.arange(len(mixed))/48000)*100
    filter, result = filter_signal(mixed + voice)
    assert filter.detected == 1
    end=997+len(reference)+4800
    assert np.max(abs(result[997:min(end,len(result))])) == 0
    assert np.max(abs(result[end:] - voice[end:len(result)])) <= 1
    print('PASS: recognised notification and quiet tails fully muted; ordinary audio outside notification unchanged.')


def test_quiet_notification_and_backlog():
    reference = main.NotificationFilter.load().reference
    for gain in (.002, .005, .015, .6):
        signal = np.concatenate((np.zeros(997), reference * gain, np.zeros(12000)))
        filtered, output = filter_signal(signal)
        assert filtered.detected == 1, (gain, filtered.detected)
        assert not np.any(output), (gain, np.max(abs(output)))
    manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
    manager.running = manager.audio_ready = True
    manager.mixer = SimpleNamespace(received=deque(), outputs=[main.SampleQueue(), main.SampleQueue()])
    sound_filter = manager.notification_filters[0]
    for offset in range(0, 5760, 960):
        manager.mixer.received.append((0, (reference[offset:offset + 960] * .6).astype('<i2').tobytes()))
        manager._audio_tick()
    assert sound_filter.detected == 1 and len(sound_filter.remaining)
    manager.mixer.received.extend((0, (reference[offset:offset + 960] * .6).astype('<i2').tobytes())
                                  for offset in range(5760, 13440, 960))
    manager._audio_tick()
    assert len(sound_filter.remaining) and sound_filter.detected == 1
    for offset in range(13440, len(reference), 960):
        manager.mixer.received.append((0, (reference[offset:offset + 960] * .6).astype('<i2').tobytes()))
        manager._audio_tick()
        assert not np.any(manager.mixer.outputs[1].take(960)), 'Notification tail escaped after a CPU backlog'
        assert not any(manager.router.read_monitor()), 'Discord heard the notification tail'
    print('PASS: very quiet known notifications are fully muted, including after a dropped audio backlog; recognition state survives without exposing the tail to the other partner or Discord.')


def test_single_voicemeeter_clock_pipeline():
    import ctypes
    manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
    manager.running = manager.audio_ready = True
    engine = manager.mixer
    engine.registered = True
    engine.set_audio_callback(manager._audio_tick)
    engine.start_audio_worker()
    received = [[], []]
    total = 0
    sizes = (480, 512, 256, 1024)
    beginning = time.perf_counter()
    try:
        for sequence in range(150):
            size = sizes[sequence % len(sizes)]
            phase = (np.arange(size) + total) / 48000
            reads = [np.zeros(size, dtype=np.float32) for _ in range(22)]
            writes = [np.ones(size, dtype=np.float32) for _ in range(40)]
            buffer = main.NativeAudioBuffer(sr=48000, frames=size, inputs=22, outputs=40)
            for i, samples in enumerate(reads):
                buffer.read[i] = samples.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            for i, samples in enumerate(writes):
                buffer.write[i] = samples.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            for index, (_, _, channel, output) in enumerate(engine.channels):
                reads[channel][:] = reads[channel + 1][:] = np.sin(2 * np.pi * (410, 650)[index] * phase) * .1
            engine.process_buffer(buffer)
            for index, (_, _, channel, output) in enumerate(engine.channels):
                received[index].append(writes[output].copy())
                assert np.array_equal(writes[output], writes[output + 1])
            total += size
            time.sleep(max(0, beginning + total / 48000 - time.perf_counter()))
        assert engine.audio_ticks == total // 960 and engine.audio_samples == total % 960
        assert not engine.error, engine.error
        for index, parts in enumerate(received):
            samples = np.concatenate(parts)[24000:]
            levels = main.SharedNativeMixer.probe_levels(samples * 32768, (410, 650))
            assert levels[index ^ 1] > 1800, levels
            assert levels[index] < 200, levels
        assert engine.audio_thread.is_alive()
    finally:
        engine.set_audio_callback(None)
        engine.stop_audio_worker()
        assert engine.audio_thread is None
    print('PASS: one-bot Banana uses actual driver sample count across 256/480/512/1024-sample buffers; threaded DSP forwards each partner to the opposite microphone without self-echo; worker stops cleanly.')


def test_single_bot_mixer_selection():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)), \
            patch.dict(main.os.environ, {'ProgramFiles(x86)': directory}):
        matrix = Path(directory) / 'VB' / 'VBAudioMatrix' / 'VBAudioMatrixCoconut_x64.exe'
        for installed in (False, True):
            if installed:
                matrix.parent.mkdir(parents=True)
                matrix.touch()
            manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
            bot = SimpleNamespace(manager=manager, slot=1, primary=True)
            fleet = main.BotFleet([(bot, 'qa-placeholder')])
            if installed:
                assert isinstance(fleet.native_mixer, main.SharedMatrixMixer)
                assert len(fleet.native_mixer.engine.channels) == 2
                assert manager.routes.channels == fleet.native_mixer.engine.channels
                assert manager.mixer is fleet.native_mixer.pairs[0]
            else:
                assert fleet.native_mixer is None and isinstance(manager.mixer, main.SystemMixer)
        try:
            main.SharedMatrixMixer(0)
            raise AssertionError('Empty Matrix configuration must not open')
        except RuntimeError:
            pass
    print('PASS: a single bot reuses installed Matrix with exactly two isolated channels; Banana remains available without Matrix; zero bots are rejected.')


def test_routes():
    choice = main.BrowserChoice('QA', 'qa-firefox.exe', [11,22])
    devices = [{'Type':'Application','Device State':'Active','Process ID':'22'}]
    state = {(pid,direction,role):'target' if pid==11 else 'wrong' for pid in (11,22) for direction in ('Render','Capture') for role in range(3)}
    policy = SimpleNamespace(get=lambda pid,direction,role:state[(pid,direction,role)],
                             set=lambda pid,direction,role,value:state.__setitem__((pid,direction,role),value),close=lambda:None)
    with patch.object(main,'find_browsers',return_value=[choice]),patch.object(main,'AudioPolicy',return_value=policy),tempfile.TemporaryDirectory() as directory:
        routes = main.WindowsAudioRoutes((choice,))
        routes.state = Path(directory)/'restore.json'
        routes.devices=lambda:devices
        routes.assigned=[{'path':choice.path,'pid':pid,'direction':direction,'role':role,'new':'target','old':None}
                         for pid in (11,22) for direction in ('Render','Capture') for role in range(3)]
        assert routes.browser_pid(choice.path,policy,devices)==22
        assert not routes.is_assigned(0), 'Stale parent route must not mask wrong active audio-process route'
        for key in state:
            state[key]='target' if key[0]==22 else 'wrong'
        devices.append({'Type':'Application','Device State':'Active','Process ID':'11'})
        assert routes.browser_pids(choice.path,policy,devices)==[22,11]
        assert not routes.is_assigned(0), 'Every active render/capture process must be routed'
        for key in state:
            state[key]='target'
        assert routes.is_assigned(0)
        routes.restore()
        assert all(value is None for value in state.values()) and not routes.assigned
    print('PASS: active browser audio PID preferred, lost route detected, every saved process route restored.')


def test_partial_restore():
    choices=[main.BrowserChoice(f'QA {i}',f'qa-{i}-firefox.exe',[i]) for i in (1,2)]
    state={(i,flow,role):'target' for i in (1,2) for flow in ('Render','Capture') for role in range(3)}
    policy=SimpleNamespace(get=lambda pid,flow,role:state[(pid,flow,role)],
                           set=lambda pid,flow,role,value:state.__setitem__((pid,flow,role),value),close=lambda:None)
    with tempfile.TemporaryDirectory() as directory,patch.object(main,'find_browsers',return_value=choices),patch.object(main,'AudioPolicy',return_value=policy):
        routes=main.WindowsAudioRoutes(choices)
        routes.state=Path(directory)/'routes.json'
        routes.session_started=True
        routes.active_paths={choice.path for choice in choices}
        routes.assigned=[dict(path=choice.path,pid=choice.pids[0],direction=flow,role=role,new='target',old=None)
                         for choice in choices for flow in ('Render','Capture') for role in range(3)]
        routes.restore([0])
        assert all(value is None if pid==1 else value=='target' for (pid,_,_),value in state.items())
        assert routes.session_started and routes.active_paths=={choices[1].path}
        assert len(routes.assigned)==6 and all(row['pid']==2 for row in routes.assigned)
        routes.restore()
        assert not routes.assigned
    print('PASS: failed-browser rollback preserves the other browser and its saved routes.')


def test_route_checks_coalesced():
    main.WindowsAudioRoutes.browser_cache=None
    choices=[main.BrowserChoice(f'QA {i}',f'qa-{i}.exe',[i]) for i in range(1,7)]
    policy=SimpleNamespace(get=lambda *args:None)
    clock=[100.0]
    with patch.object(main,'find_browsers',return_value=choices) as inventory,patch.object(main.time,'monotonic',side_effect=lambda:clock[0]):
        for choice in choices:
            routes=main.WindowsAudioRoutes((choice,))
            assert routes.browser_pids(choice.path,policy)==list(choice.pids)
        assert inventory.call_count==1
        clock[0]+=2.1
        routes.browser_pids(choices[-1].path,policy)
        assert inventory.call_count==2
    with tempfile.TemporaryDirectory() as directory:
        choice=choices[0]
        routes=main.WindowsAudioRoutes((choice,))
        routes.state=Path(directory)/'restore.json'
        routes.tool=Path(directory)/'tool.exe';routes.tool.touch()
        devices=[{'Type':'Device','Direction':flow,'Name':name,'Device State':'Active','Item ID':flow}
                 for flow,name in (('Render',routes.channels[0][0]),('Capture',routes.channels[0][1]))]
        state={};changes=[]
        def set_route(pid,flow,role,target):state[(pid,flow,role)]=target;changes.append(target)
        policy=SimpleNamespace(get=lambda pid,flow,role:state.get((pid,flow,role)),set=set_route,close=lambda:None)
        with patch.object(main,'find_browsers',return_value=[choice]),patch.object(main,'AudioPolicy',return_value=policy),patch.object(routes,'cached_devices',return_value=devices):
            routes.assign()
            assert len(changes)==6
            routes.assign()
            assert len(changes)==6, 'Repeated connect must not reset already-correct Windows audio endpoints'
            assert routes.is_assigned(0)
    print('PASS: six route checks share one process inventory; unchanged Windows render/capture endpoints are never reapplied.')


def test_quiet_packets():
    class Voice(main.BridgeVoiceClient):
        def __init__(self):
            self.sequence=self.timestamp=0
            self._monitor_active=None
            self._monitor_last_sound=-float('inf')
            self.packets=[]
            self._player=SimpleNamespace(source=main.MonitorSource(main.AudioRouter()),_speak=lambda _:None)
            self.encoder=SimpleNamespace(encode=lambda pcm,_:pcm,SAMPLES_PER_FRAME=960)
            self._connection=SimpleNamespace(send_packet=self.packets.append)
        def _get_voice_packet(self,data):
            return data
    voice=Voice()
    quiet=(np.ones(1920)*10).astype('<i2').tobytes()
    voice.send_audio_packet(bytes(3840))
    assert not voice.packets
    voice.send_audio_packet(quiet)
    assert voice.packets==[quiet] and voice._monitor_active
    print('PASS: quiet partner PCM is transmitted; only actual digital silence is suppressed.')


def test_transport_keys():
    from nacl.secret import Aead
    from discord.ext.voice_recv.reader import PacketDecryptor
    mode='aead_xchacha20_poly1305_rtpsize'
    first,second=bytes(range(32)),bytes(range(32,64))
    vc=SimpleNamespace(secret_key=list(first),mode=mode)
    reader=SimpleNamespace(voice_client=vc,decryptor=PacketDecryptor(mode,first),
                           _is_ip_discovery_packet=lambda data:len(data)==74 and data[1]==2)
    payload=b'authenticated opus fixture'
    def packet(key,cc=False,extended=False):
        header=struct.pack('>BBHII',0x80+(1 if cc else 0)+(0x10 if extended else 0),120,1,960,55)
        if cc:
            header+=struct.pack('>I',77)
        data=payload
        if extended:
            header+=b'\xbe\xde\x00\x01'
            data=b'\x10\x01\x00\x00'+data
        nonce=b'\x00\x00\x00\x03'+bytes(20)
        return header+Aead(key).encrypt(data,header,nonce).ciphertext+nonce[:4]
    with patch.object(main.time,'monotonic',return_value=100):
        assert main.decode_voice_transport(reader,packet(first)).decrypted_data==payload
        vc.secret_key=list(second)
        # The voice gateway also calls update_secret_key; never mutate the old decryptor in place.
        main.install_voice_key_sync()
        from discord.ext.voice_recv.reader import AudioReader
        AudioReader.update_secret_key(reader,second)
        assert main.decode_voice_transport(reader,packet(second,cc=True,extended=True)).decrypted_data==payload
        assert main.decode_voice_transport(reader,packet(first,extended=True)).decrypted_data==payload
    with patch.object(main.time,'monotonic',return_value=103):
        assert main.decode_voice_transport(reader,packet(first)) is None
        assert not reader._nekto_crypto_recover
        assert main.decode_voice_transport(reader,packet(second)).decrypted_data==payload
        bad=bytearray(packet(second));bad[15]^=1
        with patch.object(main.log,'error') as report:
            for _ in range(10):
                assert main.decode_voice_transport(reader,bytes(bad)) is None
            assert reader._nekto_crypto_recover and report.call_count==1
        assert main.decode_voice_transport(reader,packet(second)).decrypted_data==payload
        assert not reader._nekto_crypto_recover
        assert main.decode_voice_transport(reader,b'\x00\x02'+bytes(72)) is None
    print('PASS: authenticated key rotation, late old-key packets within bounded grace, CSRC/extensions; damaged packets rejected and sustained failures trigger recovery without secrets.')


def test_transport_control_packets():
    from nacl.secret import Aead
    from discord.ext.voice_recv.reader import AudioReader
    from unittest.mock import Mock
    main.install_voice_key_sync()
    key = bytes(range(32))
    voice = SimpleNamespace(mode='aead_xchacha20_poly1305_rtpsize', secret_key=list(key), _ssrc_to_id={55:123})
    reader = AudioReader(main.DiscordInputSink(SimpleNamespace()), voice)
    reader.packet_router = SimpleNamespace(feed_rtp=Mock(), feed_rtcp=Mock())
    reader.speaking_timer = SimpleNamespace(notify=Mock())

    def control(kind, damaged=False):
        payload = b'' if kind == 201 else struct.pack('>II', 123, 456)
        header = struct.pack('>BBHI', 0x80, kind, (8+len(payload))//4-1, 99)
        nonce = b'\x00\x00\x00\x03'+bytes(20)
        result = bytearray(header+Aead(key).encrypt(payload, header, nonce).ciphertext+nonce[:4])
        if damaged:
            result[9] ^= 1
        return bytes(result)

    def audio(damaged=False, marker=False):
        header = struct.pack('>BBHII', 0x80, 120+(128 if marker else 0), 1, 960, 55)
        nonce = b'\x00\x00\x00\x04'+bytes(20)
        result = bytearray(header+Aead(key).encrypt(b'opus fixture', header, nonce).ciphertext+nonce[:4])
        if damaged:
            result[13] ^= 1
        return bytes(result)

    with patch.object(main.log, 'error') as report:
        for _ in range(10):
            for kind in (192, 193, 199, 205, 206, 207, 208, 223):
                reader.callback(control(kind))
        assert not getattr(reader, '_nekto_crypto_recover', False) and not reader.error
        assert not report.called and not reader.packet_router.feed_rtp.called
        assert not reader.packet_router.feed_rtcp.called
        reader.callback(audio(marker=True))
        assert reader.packet_router.feed_rtp.call_count == 1
        assert reader.packet_router.feed_rtp.call_args.args[0].decrypted_data == b'opus fixture'
        reader.callback(control(201))
        assert reader.packet_router.feed_rtcp.call_count == 1
        for _ in range(9):
            reader.callback(audio(damaged=True))
        assert reader._nekto_crypto_failures == 9
        for _ in range(12):
            reader.callback(control(201))
            reader.callback(control(205, damaged=True))
        assert reader._nekto_crypto_failures == 9 and not reader._nekto_crypto_recover
        # A good control report cannot conceal a broken voice stream.
        reader.callback(audio(damaged=True))
        assert reader._nekto_crypto_recover and report.call_count == 1
        reader.callback(control(201))
        assert reader._nekto_crypto_recover
        reader.callback(audio())
        assert not reader._nekto_crypto_recover and reader._nekto_crypto_failures == 0
        for data in (bytes(8), b'\x00\x02'+bytes(72), b'\x80', b'\x80\x78'+bytes(9)):
            reader.callback(data)
        assert reader.error is None and reader.packet_router.feed_rtp.call_count == 2
    print('PASS: authenticated RTCP feedback never triggers false voice recovery or enters the Opus decoder; control reports cannot conceal damaged voice; marked RTP, invalid packets and genuine recovery detection checked.')


def test_transport_first_rotation_and_threads():
    import threading
    from nacl.secret import Aead
    from discord.ext.voice_recv.reader import AudioReader
    main.install_voice_key_sync()
    first, second = bytes(range(32)), bytes(range(32, 64))
    voice = SimpleNamespace(mode='aead_xchacha20_poly1305_rtpsize', secret_key=list(first))
    reader = AudioReader(main.DiscordInputSink(SimpleNamespace()), voice)

    def audio(key):
        header = struct.pack('>BBHII', 0x80, 120, 1, 960, 55)
        nonce = b'\x00\x00\x00\x05'+bytes(20)
        return header+Aead(key).encrypt(b'opus fixture', header, nonce).ciphertext+nonce[:4]

    # The gateway may rotate the key before the reader receives its first packet.
    with patch.object(main.time, 'monotonic', return_value=100):
        voice.secret_key = list(second)
        reader.update_secret_key(second)
        assert main.decode_voice_transport(reader, audio(first)).decrypted_data == b'opus fixture'
        assert main.decode_voice_transport(reader, audio(second)).decrypted_data == b'opus fixture'
    with patch.object(main.time, 'monotonic', return_value=103):
        assert main.decode_voice_transport(reader, audio(first)) is None
        assert main.decode_voice_transport(reader, audio(second)).decrypted_data == b'opus fixture'

    entered, release, updating, updated = (threading.Event() for _ in range(4))
    decrypt = reader.decryptor.decrypt_rtp
    results, failures = [], []
    def blocked_decrypt(packet):
        entered.set()
        assert release.wait(3)
        return decrypt(packet)
    reader.decryptor.decrypt_rtp = blocked_decrypt
    def receive():
        try:
            results.append(main.decode_voice_transport(reader, audio(second)).decrypted_data)
        except Exception as exc:
            failures.append(exc)
    def rotate():
        updating.set()
        try:
            reader.update_secret_key(first)
        except Exception as exc:
            failures.append(exc)
        finally:
            updated.set()
    receiving = threading.Thread(target=receive)
    rotating = threading.Thread(target=rotate)
    try:
        receiving.start()
        assert entered.wait(3)
        voice.secret_key = list(first)
        rotating.start()
        assert updating.wait(3)
        assert not updated.wait(.05), 'Gateway key update must not replace state inside a packet decryption'
    finally:
        release.set()
        receiving.join(3)
        if rotating.ident is not None:
            rotating.join(3)
    assert not receiving.is_alive() and not rotating.is_alive() and not failures
    assert results == [b'opus fixture'] and updated.is_set()
    assert main.decode_voice_transport(reader, audio(first)).decrypted_data == b'opus fixture'
    assert main.decode_voice_transport(reader, audio(second)).decrypted_data == b'opus fixture'
    print('PASS: key rotation before first UDP packet retains bounded authenticated grace; concurrent gateway/UDP threads cannot replace a decryptor mid-packet and both keys work during transition.')


def test_recording():
    with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
        recorder=main.ConversationRecording(7,directory)
        cleanup.callback(recorder.close)
        router=main.AudioRouter()
        router.recording=recorder
        sink=main.DiscordInputSink(SimpleNamespace(router=router,owner_bot=SimpleNamespace(authorized_speakers=frozenset({1})),
                                                  feed_discord=router.feed_discord))
        for frame in range(100):
            t=(np.arange(960)+frame*960)/48000
            remote=[(2000*np.sin(2*np.pi*hz*t)).astype('<i2').tobytes() for hz in (550,850)]
            human=(2000*np.sin(2*np.pi*1100*t)).astype('<i2').tobytes()
            stereo=np.repeat(np.frombuffer(human,dtype='<i2'),2).astype('<i2').tobytes()
            for index in range(2):
                router.feed_remote(index,remote[index])
            # Unauthorised human is recorded, but must never reach the browser microphones.
            sink.write(SimpleNamespace(id=2,bot=False),SimpleNamespace(pcm=stereo))
            browser=router.tick()
            assert browser[0]==main.mix(remote[1])
        path=recorder.close()
        data=path.read_bytes()
        assert path.name.startswith('bot-7_') and path.suffix=='.opus'
        assert len(data)<20000 and recorder.samples>=96000
        offset=0;pages=[];packets=[];partial=bytearray()
        while offset<len(data):
            assert data[offset:offset+4]==b'OggS'
            count=data[offset+26]
            lace=data[offset+27:offset+27+count]
            length=27+count+sum(lace)
            page=bytearray(data[offset:offset+length])
            stored=struct.unpack_from('<I',page,22)[0]
            page[22:26]=bytes(4)
            crc=0
            for value in page:
                crc=((crc<<8)^recorder.crc_table[((crc>>24)^value)&255])&0xffffffff
            assert crc==stored
            cursor=offset+27+count
            for size in lace:
                partial.extend(data[cursor:cursor+size]);cursor+=size
                if size<255:
                    packets.append(bytes(partial));partial.clear()
            pages.append((page[5],struct.unpack_from('<Q',page,6)[0]))
            offset+=length
        assert packets[0].startswith(b'OpusHead') and packets[0][9]==1 and packets[1].startswith(b'OpusTags')
        assert pages[0][0]==2 and pages[-1][0]==4 and pages[-1][1]==96000+recorder.pre_skip
        decoded=bytearray()
        decoder=main.discord.opus.Decoder()
        for packet in packets[2:]:
            decoded.extend(decoder.decode(packet))
        mono=np.frombuffer(decoded,dtype='<i2')[::2][recorder.pre_skip:recorder.pre_skip+96000]
        from native_firefox import amplitudes
        values=amplitudes(mono/32768)
        assert min(values)>30,values
        router.recording=None
        sink.cleanup()
    print('PASS: one small valid Ogg Opus file, CRC/EOS/exact duration, both partners + Discord; recording all humans does not bypass voice-role forwarding.')


async def test_voice_access():
    class Member:
        def __init__(self,voice):
            self.voice=voice
    guild=SimpleNamespace(id=1)
    voice=SimpleNamespace(guild=guild,channel=SimpleNamespace(id=2),is_connected=lambda:True)
    bot=SimpleNamespace(track_control=lambda:None,stopping=False,bridge_guild_id=1,voice_clients=[voice],voice_reconnecting=False)
    with patch.object(main.discord,'Member',Member),patch.object(main,'control_allowed',return_value=True):
        for state in (None,SimpleNamespace(channel=None),SimpleNamespace(channel=SimpleNamespace(id=3))):
            interaction=SimpleNamespace(guild=guild,user=Member(state))
            assert 'не в голосовом канале' in main.BridgeBot.check_voice(bot,interaction,connected=True,public_panel=True)
            assert main.BridgeBot.check_voice(bot,interaction,connected=False) is None, 'Admin /join retains remote access'
        interaction=SimpleNamespace(guild=guild,user=Member(SimpleNamespace(channel=voice.channel)))
        assert main.BridgeBot.check_voice(bot,interaction,connected=True,public_panel=True) is None
        bot.voice_clients=[]
        assert main.BridgeBot.check_voice(bot,interaction,connected=True,public_panel=True)
    print('PASS: ordinary buttons require the selected bot voice channel, including admins; administrative join retains access.')


async def test_voice_access_notice_daily():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        settings = main.AdminSettings()
        guild_id, user_id, voice_channel_id = 1, 50, 2
        voice_channel = SimpleNamespace(id=voice_channel_id)
        voice = SimpleNamespace(guild=SimpleNamespace(id=guild_id), channel=voice_channel,
                                is_connected=lambda: True)
        member = SimpleNamespace(id=user_id, bot=False, guild=voice.guild, roles=[],
                                 send=AsyncMock())
        fleet = SimpleNamespace(settings=settings,
                                 voice_guides_pending=set(),
                                 trials=SimpleNamespace(config=lambda _: {'blocks': {}}))
        bot = SimpleNamespace(fleet=fleet, voice_clients=[voice],
                              speaker_roles=lambda _: {100}, authorized_speakers=frozenset())
        await main.BridgeBot.notify_voice_join(bot, member, voice_channel)
        assert member.send.await_count == 1
        embed = member.send.await_args.kwargs['embed']
        assert 'не передаётся' in embed.description
        assert f'/channels/{guild_id}/{main.ACCESS_GUIDE_CHANNEL_ID}' in embed.fields[0].value
        await main.BridgeBot.notify_voice_join(bot, member, voice_channel)
        assert member.send.await_count == 1, 'A user should receive at most one access notice per day.'
        reloaded = main.AdminSettings()
        restarted_fleet = SimpleNamespace(settings=reloaded,
                                          voice_guides_pending=set(),
                                          trials=SimpleNamespace(config=lambda _: {'blocks': {}}))
        restarted_bot = SimpleNamespace(fleet=restarted_fleet, voice_clients=[voice],
                                        speaker_roles=lambda _: {100}, authorized_speakers=frozenset())
        await main.BridgeBot.notify_voice_join(restarted_bot, member, voice_channel)
        assert member.send.await_count == 1, 'The daily notice limit must survive a bot restart.'
        eligible = SimpleNamespace(id=user_id + 1, bot=False, guild=voice.guild,
                                   roles=[SimpleNamespace(id=100)], send=AsyncMock())
        restarted_bot.slot = 1
        restarted_bot.manager = SimpleNamespace(browser_count=2)
        restarted_bot.panels = {guild_id: SimpleNamespace(message=SimpleNamespace(jump_url='https://discord.com/channels/1/2/3'))}
        restarted_bot.send_voice_guide = lambda member, gid: main.BridgeBot.send_voice_guide(restarted_bot, member, gid)
        entered, release = asyncio.Event(), asyncio.Event()

        async def send(**kwargs):
            entered.set()
            await release.wait()

        eligible.send.side_effect = send
        first = asyncio.create_task(main.BridgeBot.notify_voice_join(restarted_bot, eligible, voice_channel))
        await asyncio.wait_for(entered.wait(), 1)
        await main.BridgeBot.notify_voice_join(restarted_bot, eligible, voice_channel)
        release.set()
        await first
        restarted_fleet.settings = main.AdminSettings()
        await main.BridgeBot.notify_voice_join(restarted_bot, eligible, voice_channel)
        eligible.send.assert_awaited_once()
        guide = eligible.send.await_args.kwargs['embed']
        assert restarted_bot.panels[guild_id].message.jump_url in guide.description
        assert all(label in guide.fields[0].value for label in ('Поиск', 'Skip', 'Отключить', 'Настройки', 'Автопоиск', 'Наушники'))
    print('PASS: daily no-access notice and one-time voice guide survive restart; simultaneous events send only one guide.')


async def test_voice_handshake_diagnostic():
    from discord.voice_state import VoiceConnectionState, ConnectionFlowState
    state = object.__new__(main.DiagnosticVoiceConnectionState)
    state.voice_client = SimpleNamespace(client=SimpleNamespace(slot=3),
                                         guild=SimpleNamespace(id=10),
                                         channel=SimpleNamespace(id=20))
    state._state = ConnectionFlowState.got_voice_state_update
    state.session_id = 'not-recorded'
    state.endpoint = None
    state.ip = None
    state.ws = SimpleNamespace(secret_key=None)
    captured = []
    observed = []
    async def timeout(*args, **kwargs):
        raise TimeoutError('voice handshake timed out')
    with patch.object(VoiceConnectionState, '_connect', new=timeout), \
            patch.object(main, 'diagnostic_error', side_effect=lambda event, exc, **fields: captured.append((event, fields))):
        try:
            await main.DiagnosticVoiceConnectionState._connect(state, False, 60, False, False, False)
        except TimeoutError as exc:
            observed.append(getattr(exc, 'voice_handshake_diagnostics', None))
        else:
            raise AssertionError('The simulated voice handshake should time out.')
    assert len(captured) == 1 and captured[0][0] == 'discord.voice_handshake_failed'
    fields = captured[0][1]
    assert fields['bot_slot'] == 3 and fields['state'] == 'got_voice_state_update'
    assert fields['gateway_voice_state_received'] and not fields['gateway_voice_server_received']
    assert not fields['udp_discovery_received'] and not fields['voice_key_received']
    assert fields['waiting_for'] == 'gateway_voice_server'
    assert 'session_id' not in fields and 'endpoint' not in fields and 'secret_key' not in fields
    assert observed == [{key: fields[key] for key in observed[0]}], 'TimeoutError must carry redacted handshake flags into the console warning.'
    import discord.ext.voice_recv.gateway as voice_gateway
    hook = object()
    bridge_voice = object.__new__(main.BridgeVoiceClient)
    with patch.object(voice_gateway, 'hook', hook), patch.object(main, 'DiagnosticVoiceConnectionState') as state_type:
        main.BridgeVoiceClient.create_connection_state(bridge_voice)
    state_type.assert_called_once_with(bridge_voice, hook=hook)
    print('PASS: voice handshake timeout diagnostic identifies the waiting stage without recording session tokens or voice keys.')


async def test_fleet_single_bot_failure_does_not_stop_others():
    class FakeBot:
        def __init__(self, slot, *, primary=False, failure=None):
            self.slot, self.primary, self.failure = slot, primary, failure
            self.stopping = False
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.finished = False
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_):
            return False
        async def start(self, token):
            self.started.set()
            if self.failure:
                raise self.failure
            await self.release.wait()
            self.finished = True
            self.stopping = True

    failed_bot = FakeBot(1, primary=True, failure=TimeoutError())
    healthy_bot = FakeBot(2)
    fleet = SimpleNamespace(entries=[(failed_bot, 'one'), (healthy_bot, 'two')],
                            controller=None, controller_token='', failures=set(), tasks=[])
    task = asyncio.create_task(main.BotFleet.run(fleet))
    await asyncio.wait_for(healthy_bot.started.wait(), timeout=1)
    await asyncio.sleep(.02)
    assert not task.done(), 'A failed first bot must not cancel the healthy bot task.'
    assert not healthy_bot.finished
    healthy_bot.release.set()
    await asyncio.wait_for(task, timeout=1)
    assert healthy_bot.finished and fleet.failures == {1}
    print('PASS: one Discord bot startup failure does not cancel the remaining voice bots.')


async def test_voice_restore_retry():
    with tempfile.TemporaryDirectory() as directory, patch.object(main,'ROOT',Path(directory)):
        manager=main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),)*2)
        bot=main.create_bot(manager)
        ready_gateway(bot)
        settings=main.AdminSettings()
        settings.bot(1,1)['voice_channel_id']=2
        bot.fleet=SimpleNamespace(settings=settings)
        guild=SimpleNamespace(id=1,me=SimpleNamespace(voice=None),voice_client=None)
        permissions=SimpleNamespace(view_channel=True,connect=True,speak=True,deafen_members=False)
        calls=[]
        class Channel:
            id=2;name='QA voice'
            def permissions_for(self,_):return permissions
            async def connect(self,**kwargs):
                calls.append(kwargs)
                if len(calls)==1:raise TimeoutError()
                voice=SimpleNamespace(guild=guild,channel=self,is_connected=lambda:True)
                guild.voice_client=voice
                bot._connection._voice_clients[1]=voice
                return voice
        channel=Channel()
        guild.get_channel=lambda _:channel
        bot._connection._guilds[1]=guild
        bot._connection.user=SimpleNamespace(id=99)
        audio_order=[]
        bot.refresh_speakers=AsyncMock(side_effect=lambda:audio_order.append('roles'))
        bot.ensure_voice_audio=lambda _:audio_order.append('audio')
        cleaned=[]
        def cleanup():
            cleaned.append(True)
            guild.voice_client=None
            bot._connection._voice_clients.clear()
        stale=SimpleNamespace(is_connected=lambda:False,disconnect=AsyncMock(),cleanup=cleanup)
        guild.voice_client=stale;bot._connection._voice_clients[1]=stale
        manager.running=True
        try:
            with patch.object(main.discord,'VoiceChannel',Channel):
                await bot.restore_voice()
                assert cleaned and bot.voice_reconnecting and bot.voice_failures==1
                retry_delay=bot.voice_retry_at-main.time.monotonic()
                assert 4.9<=retry_delay<=6.25 and manager.running
                await bot.restore_voice()
                assert len(calls)==2 and all(call['timeout']==main.VOICE_CONNECT_TIMEOUT for call in calls)
                assert audio_order==['audio','roles'], 'Voice playback/receive must start before member REST checks'
                assert not bot.voice_reconnecting and not bot.voice_failures
                bot.bridge_guild_id=1
                manager.stop=AsyncMock()
                await bot.on_voice_state_update(SimpleNamespace(id=99,guild=guild),SimpleNamespace(channel=channel),SimpleNamespace(channel=None))
                manager.stop.assert_not_awaited()
                assert manager.running and bot.voice_reconnecting and bot.bridge_guild_id==1
        finally:
            bot._connection._voice_clients.clear()
            bot._connection._guilds.clear()
            manager.running=False
            await bot.close()
    print('PASS: stale Discord client removed, timed-out voice retried successfully; temporary gateway disconnect preserves browser/audio sessions and shows recovery.')


async def test_voice_sdk_recovery():
    import logging
    import threading
    from discord.voice_state import VoiceConnectionState, ConnectionFlowState
    from unittest.mock import Mock
    with tempfile.TemporaryDirectory() as directory, patch.object(main,'ROOT',Path(directory)):
        manager=main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),)*2)
        manager.running=True
        manager.stop=AsyncMock()
        bot=main.create_bot(manager)
        ready_gateway(bot)
        settings=main.AdminSettings();settings.bot(1,1).update(voice_channel_id=2,empty_voice_protection=True)
        bot.fleet=SimpleNamespace(settings=settings)
        bot.bridge_guild_id=1
        guild=SimpleNamespace(id=1,me=SimpleNamespace(voice=None),voice_client=None)
        permissions=SimpleNamespace(view_channel=True,connect=True,speak=True,deafen_members=False)
        class Channel:
            id=2;name='SDK recovery fixture'
            def permissions_for(self,_):return permissions
            async def connect(self,**kwargs):
                voice=SimpleNamespace(guild=guild,channel=self,is_connected=lambda:True)
                guild.voice_client=voice;bot._connection._voice_clients[1]=voice
                return voice
        channel=Channel();channel.connect=AsyncMock(side_effect=channel.connect)
        channel.user_limit=0;channel.members=[SimpleNamespace(bot=False)]
        guild.get_channel=lambda _:channel
        bot._connection._guilds[1]=guild
        bot.refresh_speakers=AsyncMock();bot.ensure_voice_audio=Mock()
        entered,finish=asyncio.Event(),asyncio.Event()
        state=object.__new__(VoiceConnectionState)
        state._state=ConnectionFlowState.disconnected
        state._state_event=asyncio.Event();state._connected=threading.Event()
        state._connector=None;state.timeout=60;state.reconnect=True
        state._expecting_disconnect=False;state.self_deaf=state.self_mute=False
        socket=SimpleNamespace(closed=True,close_code=1006)
        async def poll():
            if not entered.is_set():raise main.discord.ConnectionClosed(socket,shard_id=None,code=1006)
            await asyncio.Event().wait()
        state.ws=SimpleNamespace(socket=socket,poll_event=poll)
        stale=SimpleNamespace(guild=guild,channel=channel,_connection=state,
                              is_connected=lambda:state.state is ConnectionFlowState.connected,
                              disconnect=AsyncMock())
        state.voice_client=stale
        def cleanup():
            if guild.voice_client is stale:guild.voice_client=None
            if bot._connection._voice_clients.get(1) is stale:bot._connection._voice_clients.clear()
        stale.cleanup=Mock(side_effect=cleanup)
        state.disconnect=AsyncMock()
        async def reconnect(**kwargs):
            entered.set();await finish.wait()
            socket.closed=False;state.state=ConnectionFlowState.connected
        state._connect=AsyncMock(side_effect=reconnect)
        guild.voice_client=stale;bot._connection._voice_clients[1]=stale
        sdk_task=None
        try:
            with patch.object(main.discord,'VoiceChannel',Channel),patch('discord.voice_state.ExponentialBackoff') as backoff,patch('discord.voice_state._log.exception'):
                backoff.return_value.delay.return_value=0
                sdk_task=state._runner=asyncio.create_task(state._poll_voice_ws(True))
                await asyncio.wait_for(entered.wait(),timeout=1)
                with patch.object(main.time,'monotonic',return_value=100):
                    await bot.restore_voice()
                    assert bot.voice_reconnecting and bot.voice_recovery_started==100
                    assert not bot.empty_voice_protected(1), 'A temporary disconnect must not count as an empty channel'
                    with patch.object(manager,'disconnect_partner',AsyncMock()) as end_call:
                        for leg in manager.legs:leg.auto_search=True
                        await bot.enforce_empty_voice_protection(1)
                        end_call.assert_not_awaited()
                        assert all(leg.auto_search for leg in manager.legs)
                    channel.members=[]
                    assert bot.empty_voice_protected(1), 'Actual empty channels must remain protected during recovery'
                    channel.members=[SimpleNamespace(bot=False)]
                    bot.check_voice=Mock(return_value=None)
                    interaction=SimpleNamespace(guild=guild,user=SimpleNamespace(id=7))
                    try:
                        await bot.join_voice(interaction,2)
                        raise AssertionError('A manual join interrupted SDK recovery')
                    except RuntimeError as exc:assert 'уже восстанавливает' in str(exc)
                    channel.connect.assert_not_awaited();stale.disconnect.assert_not_awaited()
                    with patch.object(bot,'play_monitor') as monitor:
                        main.BridgeBot.ensure_voice_audio(bot,stale)
                        monitor.assert_not_called()
                with patch.object(main.time,'monotonic',return_value=169):
                    await bot.restore_voice()
                    channel.connect.assert_not_awaited();stale.disconnect.assert_not_awaited()
                finish.set()
                for _ in range(10):
                    if main.voice_transport_ready(stale):break
                    await asyncio.sleep(0)
                assert main.voice_transport_ready(stale)
                await bot.restore_voice()
                assert not bot.voice_reconnecting and bot.voice_recovery_started is None
                channel.connect.assert_not_awaited();bot.ensure_voice_audio.assert_not_called()
                # A second recovery that exceeds the bound must cancel the old SDK loop before replacement.
                socket.closed=True;state._state=ConnectionFlowState.disconnected
                with patch.object(main.time,'monotonic',return_value=200):await bot.restore_voice()
                with patch.object(main.time,'monotonic',return_value=270):await bot.restore_voice()
                assert sdk_task.done() and channel.connect.await_count==1 and stale.disconnect.await_count==1
                assert not bot.voice_reconnecting and manager.running
                manager.stop.assert_not_awaited()
                bot.ensure_voice_audio.assert_called_once()
        finally:
            if sdk_task and not sdk_task.done():sdk_task.cancel()
            if sdk_task:await asyncio.gather(sdk_task,return_exceptions=True)
            bot._connection._voice_clients.clear();bot._connection._guilds.clear()
            manager.running=False;await bot.close()
    filter=main.VoiceReconnectLogFilter()
    error=main.discord.ConnectionClosed(SimpleNamespace(close_code=1006),shard_id=None,code=1006)
    record=logging.LogRecord('discord.voice_state',logging.ERROR,'qa',1,'Disconnected from voice... Reconnecting in %.2fs.',(1.86,),(type(error),error,None))
    assert filter.filter(record) and record.levelno==logging.WARNING and record.exc_info is None
    assert '1006' in record.getMessage() and '1.86' in record.getMessage()
    def closed_record(code=1006):
        error=main.discord.ConnectionClosed(SimpleNamespace(close_code=code),shard_id=None,code=code)
        return logging.LogRecord('discord.voice_state',logging.ERROR,'qa',1,'Disconnected from voice... Reconnecting in %.2fs.',(0.65,),(type(error),error,None))
    limiter=main.VoiceReconnectLogFilter()
    with patch.object(main.time,'monotonic',return_value=100):
        assert limiter.filter(closed_record())
        for _ in range(8):assert not limiter.filter(closed_record())
        unaffected=closed_record(4014)
        assert limiter.filter(unaffected) and unaffected.exc_info
    with patch.object(main.time,'monotonic',return_value=159.99):
        assert not limiter.filter(closed_record())
    with patch.object(main.time,'monotonic',return_value=160):
        summary=closed_record()
        assert limiter.filter(summary) and 'Повторных обрывов за паузу: 9' in summary.getMessage()
        assert '0.65' in summary.getMessage() and summary.exc_info is None
    print('PASS: repeated 1006 warnings coalesce for sixty seconds with an accurate repeat count; other closure codes/errors remain visible.')
    error=RuntimeError('unexpected voice bug')
    record=logging.LogRecord('discord.voice_state',logging.ERROR,'qa',1,'Disconnected from voice... Reconnecting in %.2fs.',(1.86,),(type(error),error,None))
    assert filter.filter(record) and record.levelno==logging.ERROR and record.exc_info
    print('PASS: actual SDK voice loop recovering from 1006 is not interrupted by the bot watchdog; hung recovery is cancelled before one replacement, browser/audio bridge preserved; expected network errors remain visible without a traceback.')


async def test_persistent_voice_crypto_recovery():
    from unittest.mock import Mock
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),)*2)
        manager.running = True
        manager.stop = AsyncMock()
        bot = main.create_bot(manager)
        ready_gateway(bot)
        settings = main.AdminSettings()
        settings.bot(1,1)['voice_channel_id'] = 999  # An external move need not match the saved startup channel.
        bot.fleet = SimpleNamespace(settings=settings)
        guild = SimpleNamespace(id=1, me=SimpleNamespace(voice=None), voice_client=None)
        bot._connection._guilds[1] = guild
        bot._connection.user = SimpleNamespace(id=99)
        bot.ensure_voice_audio = Mock()
        bot.refresh_speakers = AsyncMock()
        permissions = SimpleNamespace(view_channel=True, connect=True, speak=True, deafen_members=False)
        original = None
        class Channel:
            id=2; name='QA fresh keys'
            def permissions_for(self, _):
                return permissions
            async def connect(self, **kwargs):
                assert original._connection._runner.done(), 'Old SDK recovery must finish before a fresh handshake'
                fresh = SimpleNamespace(guild=guild, channel=self, is_connected=lambda:True,
                                        _reader=SimpleNamespace(_nekto_crypto_recover=False))
                guild.voice_client = fresh
                bot._connection._voice_clients[1] = fresh
                return fresh
        channel = Channel()
        channel.connect = AsyncMock(side_effect=channel.connect)
        guild.get_channel = lambda channel_id:channel if channel_id == 2 else None
        runner = asyncio.create_task(asyncio.Event().wait())
        await asyncio.sleep(0)
        def cleanup():
            guild.voice_client = None
            bot._connection._voice_clients.clear()
        original = SimpleNamespace(guild=guild, channel=channel, is_connected=lambda:True,
                                   _reader=SimpleNamespace(_nekto_crypto_recover=True),
                                   _connection=SimpleNamespace(ws=SimpleNamespace(socket=SimpleNamespace(closed=False)),
                                                               _runner=runner),
                                   _nekto_crypto_failed_since=100.0,
                                   disconnect=AsyncMock(), cleanup=cleanup)
        guild.voice_client = original
        bot._connection._voice_clients[1] = original
        try:
            with patch.object(main.discord, 'VoiceChannel', Channel):
                with patch.object(main.time, 'monotonic', return_value=114.9):
                    assert not await bot.recover_voice_crypto(original)
                with patch.object(main.time, 'monotonic', return_value=115):
                    async with bot.operation_lock:
                        assert not await bot.recover_voice_crypto(original)
                    original._nekto_crypto_failed_since = None
                    assert not await bot.recover_voice_crypto(original), 'Authenticated audio cancels pending recovery'
                    original._nekto_crypto_failed_since = 100.0
                    assert await bot.recover_voice_crypto(original)
                original.disconnect.assert_awaited_once_with(force=True)
                channel.connect.assert_awaited_once()
                fresh = guild.voice_client
                assert fresh is not original and not bot.voice_reconnecting
                bot.ensure_voice_audio.assert_called_once_with(fresh)
                assert runner.done() and manager.running
                manager.stop.assert_not_awaited()
                fresh._reader._nekto_crypto_recover = True
                fresh._nekto_crypto_failed_since = 116
                with patch.object(main.time, 'monotonic', return_value=140):
                    assert not await bot.recover_voice_crypto(fresh), 'Fresh connections must not be retried in a loop'
                channel.connect.assert_awaited_once()
                fresh._nekto_crypto_failed_since = None
                with patch.object(main.time, 'monotonic', return_value=176):
                    assert not await bot.recover_voice_crypto(fresh)
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
            bot._connection._voice_clients.clear()
            bot._connection._guilds.clear()
            manager.running = False
            await bot.close()
    print('PASS: sustained voice authentication failure requests one fresh Discord handshake in the current channel, cancels old SDK tasks, preserves browser/audio resources; valid audio and shared operation lock prevent stale recovery; retry cooldown prevents loops.')


async def test_matrix_warmup():
    engine=main.MatrixMixer(6)
    engine.process=SimpleNamespace(poll=lambda:None)
    clock=[0.0]
    original_sleep=asyncio.sleep
    async def warmup(delay):
        clock[0]+=delay
        if clock[0]>=45:engine.last_frame=clock[0]
        await original_sleep(0)
    with patch.object(main.time,'monotonic',side_effect=lambda:clock[0]),patch.object(main.asyncio,'sleep',side_effect=warmup):
        await engine.wait_for_audio()
    assert engine.registered and 45<=clock[0]<46
    engine.last_frame=0;engine.registered=False;clock[0]=0
    async def silent(delay):clock[0]+=delay;await original_sleep(0)
    with patch.object(main.time,'monotonic',side_effect=lambda:clock[0]),patch.object(main.asyncio,'sleep',side_effect=silent):
        try:await engine.wait_for_audio();raise AssertionError('An empty audio stream cannot be ready')
        except RuntimeError as exc:assert '90 секунд' in str(exc)
    assert not engine.registered and 90<=clock[0]<91
    engine.error='fixture driver failure';engine.last_frame=1
    try:await engine.wait_for_audio();raise AssertionError('A failed driver cannot be ready')
    except RuntimeError as exc:assert str(exc)=='fixture driver failure'
    print('PASS: slow Matrix warmup succeeds after 45 seconds without restart; silence stays bounded at 90 seconds and driver/process failures are never marked ready.')


async def test_ready_initialization():
    from unittest.mock import Mock
    for failed_stage in ('sync', 'admin'):
        with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
            manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
            manager.running = True
            bot = main.create_bot(manager)
            guild = SimpleNamespace(id=1)
            bot._connection._guilds[1] = guild
            bot._connection.user = SimpleNamespace(id=99, display_name='QA')
            failure = main.discord.HTTPException(SimpleNamespace(status=503, reason='Unavailable'), {'message':'Temporary outage'})
            bot.sync_server = AsyncMock(side_effect=[failure, None] if failed_stage == 'sync' else None)
            bot.restore_panels = AsyncMock()
            bot.restore_voice = AsyncMock()
            bot.fleet = SimpleNamespace(settings=SimpleNamespace(panel_destination=lambda *args:None),
                                        restore_admin=AsyncMock(side_effect=[failure, None] if failed_stage == 'admin' else None),
                                        announce_ready=Mock())
            watch_gate = asyncio.Event()
            async def watch():
                await watch_gate.wait()
            bot.watch_speakers = AsyncMock(side_effect=watch)
            retry_started, retry_gate = asyncio.Event(), asyncio.Event()
            async def retry_pause(delay):
                assert delay == 5
                retry_started.set()
                await retry_gate.wait()
            preparation = None
            try:
                with patch.object(main.asyncio, 'sleep', side_effect=retry_pause):
                    preparation = asyncio.create_task(bot.on_ready())
                    await asyncio.wait_for(retry_started.wait(), timeout=2)
                    assert not bot.startup_done and not bot.control_ready
                    assert bot.ready_task is preparation
                    calls = bot.sync_server.await_count
                    await bot.on_ready()
                    assert bot.sync_server.await_count == calls, 'Concurrent READY must not start another initializer'
                    retry_gate.set()
                    await asyncio.wait_for(preparation, timeout=2)
                assert bot.startup_done and bot.control_ready and bot.ready_task is None
                bot.restore_panels.assert_awaited_once()
                bot.restore_voice.assert_awaited_once()
                bot.watch_speakers.assert_called_once()
                bot.fleet.announce_ready.assert_called_once()
                if failed_stage == 'sync':
                    assert bot.sync_server.await_count == 2
                    bot.fleet.restore_admin.assert_awaited_once()
                else:
                    assert bot.fleet.restore_admin.await_count == 2
                await bot.on_ready()
                bot.restore_panels.assert_awaited_once()
                bot.watch_speakers.assert_called_once()
                bot.fleet.announce_ready.assert_called_once()
            finally:
                if preparation and not preparation.done():
                    preparation.cancel()
                    await asyncio.gather(preparation, return_exceptions=True)
                manager.running = False
                bot._connection._guilds.clear()
                await bot.close()
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
        manager.running = True
        manager.stop = AsyncMock()
        bot = main.create_bot(manager)
        bot._connection.user = SimpleNamespace(id=99, display_name='QA')
        bot._connection._guilds[1] = SimpleNamespace(id=1)
        bot.sync_server = AsyncMock(side_effect=RuntimeError('QA unavailable'))
        retry_started, never = asyncio.Event(), asyncio.Event()
        async def pause(_):
            retry_started.set()
            await never.wait()
        with patch.object(main.asyncio, 'sleep', side_effect=pause):
            preparation = asyncio.create_task(bot.on_ready())
            await asyncio.wait_for(retry_started.wait(), timeout=2)
            await asyncio.wait_for(bot.close(), timeout=2)
        assert preparation.cancelled() and bot.ready_task is None and bot.stopping
        assert not bot.startup_done and not bot.control_ready
        manager.stop.assert_awaited_once()
    print('PASS: temporary command sync/admin restore failures retry initialization; repeated READY cannot duplicate panels/watchers/announcements, and shutdown cancels pending retries cleanly.')


async def test_bot_shutdown_idempotency():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
        stop_started, stop_gate = asyncio.Event(), asyncio.Event()
        async def stop():
            stop_started.set()
            await stop_gate.wait()
        manager.stop = AsyncMock(side_effect=stop)
        bot = main.create_bot(manager)
        bot.stopping = True  # main.main sets this before calling close.
        bot.stop_recording = AsyncMock()
        voice = SimpleNamespace(is_playing=lambda:False, is_paused=lambda:False, disconnect=AsyncMock())
        bot._connection._voice_clients[1] = voice
        voice.disconnect.side_effect = lambda **kwargs:bot._connection._voice_clients.clear()
        bot.ready_task = asyncio.create_task(asyncio.Event().wait())
        bot.speaker_task = asyncio.create_task(asyncio.Event().wait())
        control = asyncio.create_task(asyncio.Event().wait())
        bot.active_controls.add(control)
        async def close_from_control():
            bot.track_control()
            await bot.close()
        first = asyncio.create_task(close_from_control())
        await asyncio.wait_for(stop_started.wait(), timeout=2)
        second = asyncio.create_task(bot.close())
        await asyncio.sleep(0)
        stop_gate.set()
        await asyncio.wait_for(asyncio.gather(first, second), timeout=2)
        await bot.close()
        manager.stop.assert_awaited_once()
        bot.stop_recording.assert_awaited_once()
        voice.disconnect.assert_awaited_once_with(force=True)
        assert control.cancelled() and not first.cancelled()
        assert bot.shutdown_complete and bot.is_closed() and not bot.active_controls
        assert bot.ready_task is None and bot.speaker_task is None
    print('PASS: sequential/concurrent fleet shutdown closes browser/audio/voice/recording once, even when stopping is already set or close originates from an active control.')


async def test_recovery():
    class Manager(main.BridgeManager):
        async def start(self):
            self.running=True
        async def _pump(self):
            await asyncio.Event().wait()
        async def _watch(self):
            await asyncio.Event().wait()
        async def _route_audio(self):
            await asyncio.Event().wait()
    choices=(main.BrowserChoice('QA 1','qa-1.exe',[]),main.BrowserChoice('QA 2','qa-2.exe',[]))
    manager=Manager(choices)
    starts=[];closed=[];restored=[];assigned=set();attempts=[]
    async def start_mixer():
        starts.append(True)
        manager.mixer.last_frame=main.time.monotonic()
        manager.mixer.error=''
    manager.mixer=SimpleNamespace(start=start_mixer,close=lambda:closed.append(True),last_frame=0,error='',enabled=[True,True])
    manager.audio_ready=True
    def assign(indices):
        if indices==[0]:
            attempts.append(True)
            if len(attempts)<=3:
                raise RuntimeError('First browser unavailable')
        assigned.update(indices)
    manager.routes=SimpleNamespace(assign=assign,restore=lambda indices:restored.append(indices),is_assigned=lambda index:index in assigned)
    try:
        try:
            await manager.connect_audio()
            raise AssertionError('Partial error must be reported')
        except RuntimeError as exc:
            assert 'Браузер 1' in str(exc)
        assert starts==[True] and closed==[True] and restored==[], 'A failed reconnect must never route browser audio back to physical speakers'
        assert manager.routed==[False,True] and assigned=={1}
        task=manager.tasks[0]
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
        await manager.connect_audio()
        assert manager.routed==[True,True] and not any(task.done() for task in manager.tasks)
        assert not any(leg.audio_error for leg in manager.legs)
        assert len(starts)==1, 'Healthy mixer must not restart on repeated connect'
        voice=SimpleNamespace(is_connected=lambda:True)
        owner=SimpleNamespace(slot=1,operation_lock=asyncio.Lock(),voice_clients=[voice],manager=manager,
                              refresh_speakers=AsyncMock(),ensure_voice_audio=lambda vc:restored.append('voice'))
        fleet=SimpleNamespace()
        assert not await main.BotFleet.reconnect(fleet,[owner])
        assert restored[-1]=='voice'
        manager.mixer.outputs=[deque(),deque()]
        await manager.set_leg_enabled(0,False)
        await manager.connect_audio(preserve_enabled=True)
        assert not manager.legs[0].enabled and not manager.mixer.enabled[0]
        assert manager.legs[1].enabled and manager.mixer.enabled[1]
    finally:
        for task in manager.tasks:
            task.cancel()
        await asyncio.gather(*manager.tasks,return_exceptions=True)
    print('PASS: dead mixer/pump restored, partial failure keeps virtual destinations, repeated connect verifies both routes and Discord audio.')


async def test_deleted_panel():
    settings={'admin_panel':{'message_id':10}}
    saves=[]
    bot=SimpleNamespace(slot=1,stopping=False)
    fleet=SimpleNamespace(entries=[(bot,'')],admin_panels={},settings=SimpleNamespace(guild=lambda _:settings,save=lambda:saves.append(True)))
    async def edit(**kwargs):
        raise main.discord.NotFound(SimpleNamespace(status=404,reason='Not Found'),{'code':10008,'message':'Unknown Message'})
    with patch.object(main.AdminPanel,'update_options'):
        view=main.AdminPanel(fleet,1)
        view.embed=AsyncMock(return_value=main.discord.Embed(title='QA'))
        view.message=SimpleNamespace(edit=edit,id=10)
        fleet.admin_panels[1]=view
        await view.refresh()
        assert view.message is None and 'admin_panel' not in settings and 1 not in fleet.admin_panels and saves
        await view.refresh()
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        from unittest.mock import Mock
        admin_settings = main.AdminSettings()
        admin_settings.bot(1, 1).update(role_ids=[101], hidden_role_ids=[201], voice_channel_id=301)
        admin_settings.guild(1)['error_channel_id'] = 501
        guild = SimpleNamespace(id=1, get_role=lambda _:None, get_channel=lambda _:SimpleNamespace(id=5))
        channel = SimpleNamespace(id=5, guild=guild)
        deleted = main.discord.NotFound(SimpleNamespace(status=404, reason='Not Found'), {'code':10008, 'message':'Unknown Message'})
        message = SimpleNamespace(id=6, channel=channel, author=SimpleNamespace(id=99),
                                  embeds=[main.discord.Embed(title='KapiToshka')], edit=AsyncMock(side_effect=deleted))
        admin_bot = SimpleNamespace(slot=1, primary=True, stopping=False, user=SimpleNamespace(id=99, display_name='QA'),
                                    get_guild=lambda _:guild, get_channel=lambda _:channel, add_view=Mock(),
                                    manager=SimpleNamespace(router=main.AudioRouter()))
        restored_fleet = SimpleNamespace(entries=[(admin_bot, '')], settings=admin_settings, admin_panels={})
        for missing_at_fetch in (False, True):
            admin_settings.guild(1)['admin_panel'] = {'channel_id':5, 'message_id':6}
            channel.fetch_message = AsyncMock(side_effect=deleted) if missing_at_fetch else AsyncMock(return_value=message)
            with patch.object(main.AdminPanel, 'embed', AsyncMock(return_value=main.discord.Embed(title='QA'))), patch.object(main.PanelEditPacer, 'wait', AsyncMock()):
                await main.BotFleet._restore_admin(restored_fleet, admin_bot, guild)
                if restored_fleet.admin_panels:
                    await asyncio.wait_for(restored_fleet.admin_panels[1].task, timeout=1)
            assert not restored_fleet.admin_panels and 'admin_panel' not in admin_settings.guild(1)
            assert main.AdminSettings().bot(1,1)['voice_channel_id'] == 301
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
        bot = main.create_bot(manager)
        bot._connection.user = SimpleNamespace(id=99, display_name='QA')
        bot._connection._guilds[1] = guild
        bot.get_channel = lambda _:channel
        bot.saved_panels = {'1':{'channel_id':5, 'message_id':6}}
        bot.deafened = True
        manager.set_paired_search(True)
        channel.fetch_message = AsyncMock(return_value=message)
        try:
            with patch.object(main.ControlPanel, 'embed', AsyncMock(return_value=main.discord.Embed(title='QA'))):
                await bot.restore_panels()
            assert not bot.panels and not bot.saved_panels
            restored = main.create_bot(main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2))
            try:
                assert restored.deafened and restored.manager.paired_search and all(leg.auto_search for leg in restored.manager.legs)
                assert main.AdminSettings().bot(1,1)['role_ids'] == [101]
                assert main.AdminSettings().bot(1,1)['hidden_role_ids'] == [201]
            finally:
                await restored.close()
        finally:
            bot._connection._guilds.clear()
            await bot.close()
    print('PASS: deleted admin message is detached without failing successful audio operations or retrying a stale message.')


async def test_voice_player_recovery():
    from native_firefox import CapturedVoice
    voice=CapturedVoice()
    manager=SimpleNamespace(router=main.AudioRouter(),audio_source=lambda:main.MonitorSource(manager.router))
    owner=SimpleNamespace(manager=manager)
    owner.play_monitor=lambda vc:main.BridgeBot.play_monitor(owner,vc)
    reader_stops=[]
    voice._reader=SimpleNamespace(sink=main.DiscordInputSink(manager),is_listening=lambda:True,stop=lambda:reader_stops.append(True))
    try:
        voice.play(main.MonitorSource(main.AudioRouter()))
        await asyncio.sleep(.05)
        main.BridgeBot.ensure_voice_audio(owner,voice)
        assert not reader_stops and voice.is_listening(), 'Replacing playback must never stop the Discord voice receiver'
        assert voice.source.router is manager.router
        voice.pause()
        main.BridgeBot.ensure_voice_audio(owner,voice)
        assert voice.is_playing()
        voice.stop_playing()
        main.BridgeBot.ensure_voice_audio(owner,voice)
        assert voice.is_playing() and not reader_stops
        voice._reader=None
        with patch.object(main.voice_recv.VoiceRecvClient,'listen',lambda vc,sink:setattr(vc,'_reader',SimpleNamespace(sink=sink,is_listening=lambda:True))):
            main.BridgeBot.ensure_voice_audio(owner,voice)
            assert voice.is_listening() and voice.sink.manager is manager
        voice._reader._nekto_crypto_recover=True
        voice._reader.stop=lambda:reader_stops.append(True)
        with patch.object(main.voice_recv.VoiceRecvClient,'listen',lambda vc,sink:setattr(vc,'_reader',SimpleNamespace(sink=sink,is_listening=lambda:True))):
            main.BridgeBot.ensure_voice_audio(owner,voice)
        assert len(reader_stops)==1 and voice.is_playing() and voice.is_listening()
    finally:
        await voice.finish()
    print('PASS: real audio player resumes/restarts, wrong playback source replaced without stopping receiver, stopped input sink restored.')


async def test_voice_audio_rebind_after_reconnect():
    from native_firefox import CapturedVoice
    voice = CapturedVoice()
    manager = SimpleNamespace(router=main.AudioRouter(), audio_source=lambda:main.MonitorSource(manager.router))
    owner = SimpleNamespace(manager=manager)
    owner.play_monitor = lambda vc:main.BridgeBot.play_monitor(owner, vc)
    stops = []
    def reader(sink):
        return SimpleNamespace(sink=sink, is_listening=lambda:True, stop=lambda:stops.append(sink))
    voice._reader = reader(main.DiscordInputSink(manager))
    voice._connection.socket = object()
    try:
        with patch.object(main.voice_recv.VoiceRecvClient, 'listen', lambda vc,sink:setattr(vc,'_reader',reader(sink))):
            main.BridgeBot.ensure_voice_audio(owner, voice)
            old_reader, old_source = voice._reader, voice.source
            main.BridgeBot.ensure_voice_audio(owner, voice)
            assert voice._reader is old_reader and voice.source is old_source and not stops
            voice._connection.ws = SimpleNamespace(speak=AsyncMock())
            voice._connection.socket = object()
            main.BridgeBot.ensure_voice_audio(owner, voice)
            await asyncio.sleep(.05)
            assert voice._reader is not old_reader, 'SDK reconnect must replace the receiver tied to the previous transport'
            assert old_source.closed and voice.source is not old_source and voice.is_playing()
            assert len(stops) == 1
            new_reader, new_source = voice._reader, voice.source
            main.BridgeBot.ensure_voice_audio(owner, voice)
            assert voice._reader is new_reader and voice.source is new_source and len(stops) == 1
    finally:
        await voice.finish()
    print('PASS: an SDK transport change rebinds input and playback once; ordinary health checks preserve active audio.')


async def test_voice_watchdog_while_roles_stalled():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),)*2)
        bot = main.create_bot(manager)
        ready_gateway(bot)
        bot.control_ready = True
        connected = [True]
        voice = SimpleNamespace(is_connected=lambda:connected[0])
        bot._connection._voice_clients[1] = voice
        roles_entered, recovery_entered = asyncio.Event(), asyncio.Event()
        async def stalled_roles():
            roles_entered.set()
            await asyncio.Event().wait()
        async def recover():
            recovery_entered.set()
            connected[0] = True
        bot.refresh_speakers = AsyncMock(side_effect=stalled_roles)
        bot.enforce_empty_voice_protection = AsyncMock()
        bot.restore_voice = AsyncMock(side_effect=recover)
        bot.ensure_voice_audio = Mock()
        task = asyncio.create_task(bot.watch_speakers())
        try:
            await asyncio.wait_for(roles_entered.wait(), 1)
            connected[0] = False
            await asyncio.wait_for(recovery_entered.wait(), 2)
            assert bot.restore_voice.await_count == 1
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            bot._connection._voice_clients.clear()
            await bot.close()
    print('PASS: a stalled member-role REST request cannot block voice reconnection; cancellation also stops the independent watchdog.')


async def test_admin_configuration():
    with tempfile.TemporaryDirectory() as directory,patch.object(main,'ROOT',Path(directory)):
        settings=main.AdminSettings()
        for slot in (1,2):
            settings.bot(1,slot).update(role_ids=[100+slot],hidden_role_ids=[200+slot],voice_channel_id=300+slot,
                                        panel_channel_id=400+slot,panel_channel_configured=True,empty_voice_protection=slot==1)
        settings.guild(1)['error_channel_id']=500
        settings.save()
        restored=main.AdminSettings()
        assert restored.data==settings.data
        guild=SimpleNamespace(id=1,get_role=lambda value:SimpleNamespace(id=value),get_channel=lambda value:SimpleNamespace(id=value))
        bots=[SimpleNamespace(slot=slot,primary=slot==1,user=SimpleNamespace(display_name=f'QA {slot}'),get_guild=lambda _:guild,
                              manager=SimpleNamespace(router=main.AudioRouter()))
              for slot in (1,2)]
        fleet=SimpleNamespace(entries=[(bot,'') for bot in bots],settings=restored)
        panel=main.AdminPanel(fleet,1)
        try:
            for slot in (1,2,1):
                panel.selected_slot=slot
                panel.update_options()
                assert [value.id for value in panel.voice_channel.default_values]==[300+slot]
                assert [value.id for value in panel.panel_channel.default_values]==[400+slot]
                assert [value.id for value in panel.roles.default_values]==[100+slot]
                assert panel.record.label=='Начать запись'
                assert panel.protection.label==('Выключить защиту' if slot==1 else 'Включить защиту')
                row=panel.to_components()[-1]['components']
                assert len(row)==5 and any('защиту' in component.get('label','') for component in row)
            bots[0].manager.paired_search=True
            bots[0].manager.router.recording=SimpleNamespace(active=True)
            panel.update_options()
            assert panel.record.label=='Остановить запись'
            bots[0].manager.router.recording=None
            interaction=SimpleNamespace(user=SimpleNamespace(id=99),guild=guild,guild_id=1)
            picker=main.ErrorChannelPicker(panel,interaction)
            assert [value.id for value in picker.choose.default_values]==[500]
            assert [value.id for value in picker.hidden_roles.default_values]==[201]
            assert picker.profile.label.endswith('вкл')
            checks=picker.to_components()[-1]['components']
            assert [item['label'] for item in checks]==['Проверить бота','Проверить всех']
            assert all(item['type']==2 for item in checks) and picker.bot is bots[0]
            picker.stop()
        finally:
            panel.stop()
    content,mentions=main.ConsoleErrorRelay.message('[ERROR] QA failure',1234567)
    assert content.startswith('@everyone') and '**Ошибка**' in content and '<t:1234567:F>' in content
    assert mentions.everyone and not mentions.roles and not mentions.users
    content,mentions=main.ConsoleErrorRelay.message('[WARNING] QA warning',1234567)
    assert '**Предупреждение**' in content and not mentions.everyone
    print('PASS: admin roles/voice/panel/error channels survive disk reload and bot switches; error notification has everyone + original timestamp.')


async def test_admin_publication():
    with tempfile.TemporaryDirectory() as directory,patch.object(main,'ROOT',Path(directory)):
        settings=main.AdminSettings()
        guild=SimpleNamespace(id=1,get_role=lambda value:None,get_channel=lambda value:SimpleNamespace(id=value))
        channel=SimpleNamespace(id=5)
        message=SimpleNamespace(id=6,channel=channel)
        channel.send=AsyncMock(return_value=message)
        bot=SimpleNamespace(slot=1,primary=True,stopping=False,user=None,get_guild=lambda _:guild,get_channel=lambda _:channel,
                            manager=SimpleNamespace(router=main.AudioRouter()))
        fleet=SimpleNamespace(entries=[(bot,'')],settings=settings,admin_panels={})
        interaction=SimpleNamespace(guild=guild,channel_id=5,response=SimpleNamespace(defer=AsyncMock()),delete_original_response=AsyncMock())
        with patch.object(main.AdminPanel,'embed',AsyncMock(return_value=main.discord.Embed(title='KapiToshka · Admin'))):
            await main.BotFleet.publish_admin(fleet,interaction)
        panel=fleet.admin_panels[1]
        try:
            interaction.response.defer.assert_awaited_once_with(ephemeral=True)
            interaction.delete_original_response.assert_awaited_once()
            channel.send.assert_awaited_once()
            assert settings.guild(1)['admin_panel']=={'channel_id':5,'message_id':6}
            assert panel.message is message
        finally:
            panel.stop_updates()
            await asyncio.gather(panel.task,return_exceptions=True)
        interaction.delete_original_response.side_effect=main.discord.Forbidden(SimpleNamespace(status=403,reason='Forbidden'),{'code':50001,'message':'Missing Access'})
        created=[];message.delete=AsyncMock()
        async def send_panel(**kwargs):
            await asyncio.sleep(0)
            published=SimpleNamespace(id=7+len(created),channel=channel,delete=AsyncMock())
            created.append(kwargs['view'])
            return published
        channel.send=send_panel
        with patch.object(main.AdminPanel,'embed',AsyncMock(return_value=main.discord.Embed(title='KapiToshka · Admin'))):
            await asyncio.gather(main.BotFleet.publish_admin(fleet,interaction),main.BotFleet.publish_admin(fleet,interaction))
        try:
            await asyncio.sleep(0)
            assert len(created)==2 and created[0].is_finished() and created[0].task.done()
            assert not created[1].is_finished() and not created[1].task.done()
            assert fleet.admin_panels[1] is created[1]
            assert settings.guild(1)['admin_panel']['message_id']==8
            created[0].message.delete.assert_awaited_once()
        finally:
            for item in created:item.stop_updates()
            await asyncio.gather(*(item.task for item in created),return_exceptions=True)
        managers=[main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe',[]),)*2) for _ in range(2)]
        original=main.BridgeBot(managers[0])
        original.manager.set_paired_search(True)
        original.save_state()
        restored=main.BridgeBot(managers[1])
        assert restored.manager.paired_search and all(leg.auto_search for leg in restored.manager.legs)
        await original.close()
        await restored.close()
    print('PASS: concurrent admin publication leaves one updater, expired response cleanup cannot orphan a panel; persisted paired profile restored.')


async def test_recording_notification_failure():
    with tempfile.TemporaryDirectory() as directory,patch.object(main,'ROOT',Path(directory)):
        settings=main.AdminSettings();path=Path(directory)/'recordings'/'bot-1.opus'
        path.parent.mkdir();path.write_bytes(b'OggS fixture')
        router=main.AudioRouter();router.recording=SimpleNamespace(active=True)
        bot=SimpleNamespace(slot=1,primary=True,user=None,get_guild=lambda _:None,
                            manager=SimpleNamespace(router=router),operation_lock=asyncio.Lock(),
                            stop_recording=AsyncMock(return_value=path),start_recording=AsyncMock(return_value=path))
        panel=main.AdminPanel(SimpleNamespace(entries=[(bot,'')],settings=settings),1)
        failure=main.discord.HTTPException(SimpleNamespace(status=400,reason='Bad Request'),{'message':'Attachment failed'})
        expired=main.discord.NotFound(SimpleNamespace(status=404,reason='Not Found'),{'code':10015,'message':'Unknown Webhook'})
        interaction=SimpleNamespace(guild=SimpleNamespace(filesize_limit=10000),response=SimpleNamespace(defer=AsyncMock()),
                                    followup=SimpleNamespace(send=AsyncMock(side_effect=[failure,None])))
        try:
            with patch.object(main,'accept_panel_action',AsyncMock(return_value=True)),patch.object(main,'reject_deferred_action',AsyncMock(return_value=False)),patch.object(main.log,'error') as errors:
                await panel.record.callback(interaction)
                bot.stop_recording.assert_awaited_once();bot.start_recording.assert_not_awaited()
                assert path.read_bytes()==b'OggS fixture' and interaction.followup.send.await_count==2
                fallback=interaction.followup.send.await_args.args[0]
                assert 'Запись сохранена' in fallback and 'recordings' in fallback and 'Ошибка записи' not in fallback
                errors.assert_not_called()
                router.recording=None;interaction.followup.send=AsyncMock(side_effect=expired)
                await panel.record.callback(interaction)
                bot.start_recording.assert_awaited_once();interaction.followup.send.assert_awaited_once()
                errors.assert_not_called()
                bot.start_recording.side_effect=RuntimeError('Encoder unavailable')
                await panel.record.callback(interaction)
                errors.assert_called_once()
        finally:panel.stop()
    print('PASS: failed attachment or expired interaction cannot mislabel a saved/started recording, repeat the operation or lose its file; genuine writer failures still report.')


async def test_cancel_recording_start():
    import threading
    with tempfile.TemporaryDirectory() as directory,patch.object(main,'ROOT',Path(directory)):
        entered,released=threading.Event(),threading.Event()
        constructor=main.ConversationRecording
        def delayed(slot):
            entered.set()
            assert released.wait(2)
            return constructor(slot)
        router=main.AudioRouter()
        owner=SimpleNamespace(slot=1,manager=SimpleNamespace(router=router,connect_audio=AsyncMock()),
                              voice_clients=[SimpleNamespace(is_connected=lambda:True)],ensure_voice_audio=lambda _:None)
        with patch.object(main,'ConversationRecording',delayed):
            task=asyncio.create_task(main.BridgeBot.start_recording(owner))
            assert await asyncio.to_thread(entered.wait,2)
            task.cancel();released.set()
            try:
                await task
                raise AssertionError('Cancelled recording start was not cancelled')
            except asyncio.CancelledError:
                pass
        assert router.recording is None and not list((Path(directory)/'recordings').glob('*.opus'))
    print('PASS: cancelled recording startup closes the writer and removes unused file, without leaving a recording thread behind.')


async def test_recording_restart():
    with tempfile.TemporaryDirectory() as directory,patch.object(main,'ROOT',Path(directory)):
        router=main.AudioRouter()
        manager=SimpleNamespace(router=router,connect_audio=AsyncMock(),audio_healthy=lambda:True,routed=[True,True])
        owner=SimpleNamespace(slot=8,manager=manager,voice_clients=[SimpleNamespace(is_connected=lambda:True)],ensure_voice_audio=lambda _:None)
        owner.stop_recording=lambda:main.BridgeBot.stop_recording(owner)
        async def pump():
            while True:
                router.feed_remote(0,(np.sin(2*np.pi*550*np.arange(960)/48000)*2000).astype('<i2').tobytes())
                router.tick()
                await asyncio.sleep(.02)
        task=asyncio.create_task(pump())
        try:
            first=await main.BridgeBot.start_recording(owner)
            assert first.exists() and router.recording.samples>0
            assert await main.BridgeBot.start_recording(owner)==first
            failed=router.recording
            failed.error='QA writer failure'
            failed.finished.set()
            second=await main.BridgeBot.start_recording(owner)
            assert second!=first and router.recording.active and router.recording.samples>0
            await asyncio.sleep(.1)
            assert await owner.stop_recording()==second
            assert router.recording is None and second.read_bytes().startswith(b'OggS') and second.stat().st_size>100
            manager.connect_audio.assert_not_awaited()
            assert not failed.thread.is_alive()
        finally:
            task.cancel();await asyncio.gather(task,return_exceptions=True)
            if router.recording:
                await owner.stop_recording()
    print('PASS: recording waits for real encoded frames; healthy routes preserved; failed writer can restart into a new valid Opus file.')


async def test_mixer_lifecycle_nonblocking():
    import threading,time
    hub=main.SharedMatrixMixer(2)
    hub.verified=True;hub.active={0}
    hub.engine.registered=True;hub.engine.last_frame=time.monotonic()
    entered=threading.Event()
    def close():
        entered.set();time.sleep(.2);hub.engine.registered=False
    async def start():
        hub.engine.registered=True;hub.engine.last_frame=time.monotonic()
    hub.engine.close=close;hub.engine.start=AsyncMock(side_effect=start)
    releasing=asyncio.create_task(asyncio.to_thread(hub.release,hub.pairs[0]))
    assert await asyncio.to_thread(entered.wait,1)
    reacquire=asyncio.create_task(hub.acquire(hub.pairs[1]))
    marks=[time.monotonic()]
    for _ in range(30):
        await asyncio.sleep(.01);marks.append(time.monotonic())
    await asyncio.gather(releasing,reacquire)
    assert max(np.diff(marks))<.08, 'Mixer shutdown lock must never block bot heartbeats'
    assert hub.active=={1} and hub.engine.start.await_count==1
    await asyncio.to_thread(hub.release,hub.pairs[1])
    async def failure():raise RuntimeError('QA startup failure')
    hub.engine.start=AsyncMock(side_effect=failure)
    recovering=asyncio.create_task(hub.acquire(hub.pairs[0]))
    marks=[time.monotonic()]
    for _ in range(30):
        await asyncio.sleep(.01);marks.append(time.monotonic())
    result=await asyncio.gather(recovering,return_exceptions=True)
    assert isinstance(result[0],RuntimeError) and not hub.active
    assert max(np.diff(marks))<.08, 'Failed startup cleanup must also run outside the bot loop'
    print('PASS: shared mixer shutdown/restart and failed startup cleanup leave bot heartbeats responsive.')


async def test_firefox_shutdown_routes():
    for broken_control in (False,True):
        manager=main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),)*2)
        state={'open':True};events=[]
        async def command(method):
            assert method=='browser.close'
            if broken_control:
                raise RuntimeError('Browser connection lost')
            state['open']=False;events.append('browser closed')
        def wait(timeout):
            if state['open']:
                raise main.subprocess.TimeoutExpired('owned QA browser',timeout)
        def terminate():state['open']=False;events.append('owned browser terminated')
        def restore():
            assert not state['open'], 'Windows routes must never revert while Firefox still produces sound'
            events.append('routes restored')
        manager.pages=[SimpleNamespace(command=command,close=AsyncMock())]
        manager.owned_browsers=[SimpleNamespace(poll=lambda:None if state['open'] else 0,wait=wait,terminate=terminate)]
        manager.routes=SimpleNamespace(restore=restore)
        manager.mixer=SimpleNamespace(close=lambda:events.append('mixer closed'))
        await manager.stop()
        assert events==(['owned browser terminated'] if broken_control else ['browser closed'])+['routes restored','mixer closed']
        assert not manager.owned_browsers and not manager.pages
    print('PASS: native shutdown closes owned Firefox before restoring Windows audio; lost browser control has a bounded process fallback.')


async def test_restart_modes():
    manager=main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe',[]),)*2)
    manager.set_paired_search(True)
    manager._paired_restarting=True
    async def stop():
        for leg in manager.legs:
            leg.auto_search=False
            leg.enabled=False
    async def enable(index,value):
        manager.legs[index].enabled=value
    manager.stop=AsyncMock(side_effect=stop)
    manager.connect_audio=AsyncMock()
    manager.set_leg_enabled=enable
    states=[]
    bot=SimpleNamespace(slot=1,operation_lock=asyncio.Lock(),voice_clients=[],manager=manager,
                        refresh_speakers=AsyncMock(),save_state=lambda:states.append([leg.auto_search for leg in manager.legs]))
    assert await main.BotFleet.reconnect(SimpleNamespace(),[bot],restart=True)==[]
    assert manager.paired_search and all(leg.auto_search and leg.enabled for leg in manager.legs)
    assert not manager._paired_restarting and states==[[True,True]]
    manager.stop.assert_not_awaited()
    print('PASS: native recovery preserves browser windows and auto/profile/enabled modes; no new launch or Enter prompt.')


async def test_settings_timeout():
    choices=(main.BrowserChoice('QA','qa.exe',[]),)*2
    manager=main.NativeFirefoxBridgeManager(choices)
    manager.legs[0].settings_editing=True
    manager.legs[0].state='Настройка'
    bot=SimpleNamespace(manager=manager,panels={})
    groups={key:[dict(label='Некто' if key=='my_gender' else 'Любой',selected=True)]
            for key in ('my_gender','peer_gender','my_age','peer_age')}
    view=main.PartnerSettings(bot,0,1,groups)
    await view.on_timeout()
    assert not manager.legs[0].settings_editing and manager.legs[0].state=='Ожидание звонка'
    manager.legs[0].settings_editing=True
    manager.legs[0].settings_revision+=1
    await view.release()
    assert manager.legs[0].settings_editing, 'Stale settings menu cannot release a newer menu'
    view.stop()
    bot.operation_lock=asyncio.Lock()
    bot.check_voice=lambda *args, **kwargs:None
    view=main.PartnerSettings(bot,0,1,groups)
    response=SimpleNamespace(defer=AsyncMock())
    interaction=SimpleNamespace(response=response,
                                edit_original_response=AsyncMock(side_effect=RuntimeError('Expired message')),
                                followup=SimpleNamespace(send=AsyncMock()))
    with patch.object(manager,'apply_settings',AsyncMock(return_value=True)) as apply:
        await view.confirm.callback(interaction)
        apply.assert_awaited_once()
    assert not manager.legs[0].settings_editing and view.is_finished(), 'Applied settings must unlock even if Discord message expired'
    manager.legs[0].settings_editing=True
    manager.legs[0].state='Настройка'
    view=main.PartnerSettings(bot,0,1,groups)
    interaction.edit_original_response=AsyncMock()
    await view.cancel.callback(interaction)
    assert not manager.legs[0].settings_editing and view.is_finished()
    interaction.edit_original_response.assert_awaited_once()
    print('PASS: settings timeout/cancel/success release status even if message expired; an old menu cannot unlock a newer session.')


async def test_empty_voice_protection():
    with tempfile.TemporaryDirectory() as directory, patch.object(main,'ROOT',Path(directory)):
        choices=(main.BrowserChoice('QA','qa.exe'),)*2
        bots=[main.BridgeBot(main.NativeFirefoxBridgeManager(choices),slot=slot,primary=slot==1) for slot in (1,2)]
        settings=main.AdminSettings()
        settings.bot(1,1)['empty_voice_protection']=True
        settings.bot(1,2)['empty_voice_protection']=False
        settings.save()
        assert main.AdminSettings().bot(1,1)['empty_voice_protection']
        human=SimpleNamespace(id=10,bot=False)
        channel=SimpleNamespace(members=[human,SimpleNamespace(bot=True)])
        voice=SimpleNamespace(guild=SimpleNamespace(id=1),channel=channel,is_connected=lambda:True)
        try:
            for bot in bots:
                bot.fleet=SimpleNamespace(settings=settings)
                bot._connection._voice_clients[1]=voice
                bot.manager.running=True
                bot.manager.disconnect_partner=AsyncMock()
                for leg in bot.manager.legs:leg.auto_search=True
            assert not bots[0].empty_voice_protected()
            # A human without a forwarding role still counts as someone in the voice channel.
            await bots[0].enforce_empty_voice_protection()
            assert all(leg.auto_search for leg in bots[0].manager.legs)
            channel.members=[SimpleNamespace(bot=True)]
            async def end_call(index):
                bots[0].manager.legs[index].started_at = None
                bots[0].manager.legs[index].state = 'ожидание звонка'
            bots[0].manager.disconnect_partner.side_effect = end_call
            for leg in bots[0].manager.legs:
                leg.started_at = 1
                leg.state = 'В разговоре'
            await bots[0].enforce_empty_voice_protection()
            assert not any(leg.auto_search or leg.next_at for leg in bots[0].manager.legs)
            assert bots[0].manager.disconnect_partner.await_count==2
            assert all(leg.auto_search for leg in bots[1].manager.legs)
            await bots[0].enforce_empty_voice_protection()
            assert bots[0].manager.disconnect_partner.await_count==2
            try:
                bots[0].manager.set_auto_search(0,True)
                raise AssertionError('Empty protected voice must refuse automatic search')
            except RuntimeError:pass
            channel.members=[human]
            assert not bots[0].empty_voice_protected()
            assert not any(leg.auto_search for leg in bots[0].manager.legs), 'A returning human must not automatically resume search'
            bots[0].manager.set_auto_search(0,True)
            assert bots[0].manager.legs[0].auto_search
        finally:
            for bot in bots:
                bot._connection._voice_clients.clear()
                bot.manager.running=False
                await bot.close()
    print('PASS: persisted per-bot protection stops both searches/calls when only bots remain; humans count regardless of role; no automatic resume or repeated stopping.')


def test_matrix_packets():
    import xml.etree.ElementTree as ET
    hub=main.SharedMatrixMixer(3)
    engine=hub.engine
    engine.enabled[:]=[True]*6
    samples=119
    original=np.tile(np.arange(1,7,dtype='<i2')*1000,(samples,1))
    for i in range(6):engine.outputs[i].put(np.full(samples,2000+i*100,dtype='<i2').tobytes())
    packet=struct.pack('<4sBBBB16sI',b'VBAN',3,samples-1,5,1,b'KapiOutput',1)+original.tobytes()
    result=engine.accept_packet(packet)
    assert len(result)==len(packet) and struct.unpack('<4sBBBB16sI',result[:28])[5].rstrip(b'\0')==b'KapiInput'
    for number,pair in enumerate(hub.pairs):
        assert [local for local,_ in pair.received]==[0,1]
        for local,pcm in pair.received:
            assert np.all(np.frombuffer(pcm,dtype='<i2')==1000*(number*2+local+1))
    assert np.max(abs(np.frombuffer(result[28:],dtype='<i2').reshape(samples,6)[0]-(2000+np.arange(6)*100)))<=1
    assert engine.accept_packet(packet) is None
    assert engine.accept_packet(packet[:-1]) is None
    assert engine.accept_packet(b'bad') is None
    root=engine.configuration(18000,18001).getroot()
    points=root.findall('./VBAudioMatrixGridConfiguration/Point')
    assert len(points)==24 and all(int(point.get('in'))>0 and int(point.get('out'))>0 for point in points)
    assert len(root.findall('./VBAudioMatrixDeviceConfiguration/VAIOSlot'))==6
    assert all(row.get('ip')=='127.0.0.1' for row in root.findall('./VBANConfiguration/*') if 'ip' in row.attrib)
    assert not root.findall('./VBAudioMatrixDeviceConfiguration/WINDOWSSlot')
    print('PASS: six Matrix audio channels stay isolated, duplex PCM headers/size/sequences validated, one-based local-only routing, no physical microphone/speaker route.')


async def test_matrix_clock():
    import threading, time
    hub = main.SharedMatrixMixer(3)
    engine = hub.engine
    managers = [main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),)*2) for _ in range(3)]
    for i, manager in enumerate(managers):
        manager.mixer = hub.pairs[i]
        manager.running = manager.audio_ready = True
        manager.notification_filters = [None, None]
    engine.enabled[:] = [True]*6
    pumps = [asyncio.create_task(manager._pump()) for manager in managers]
    await asyncio.sleep(.01)
    output = []
    def generate():
        for sequence in range(120):
            values = np.tile(np.arange(1,7,dtype='<i2')*1000, (119,1))
            packet = struct.pack('<4sBBBB16sI',b'VBAN',3,118,5,1,b'KapiOutput',sequence)+values.tobytes()
            output.append(engine.accept_packet(packet))
            time.sleep(.001)
    worker = threading.Thread(target=generate)
    worker.start()
    # A blocked UI/event loop must not stop the three audio callbacks.
    time.sleep(.3)
    worker.join()
    try:
        assert engine.audio_ticks == (120*119)//960 and len(engine.audio_callbacks)==3
        samples = np.concatenate([np.frombuffer(p[28:],dtype='<i2').reshape(119,6) for p in output])[1920:]
        expected = np.array([2000,1000,4000,3000,6000,5000])*.7
        assert np.max(abs(samples-expected))<=1, np.unique(samples,axis=0)
        assert all(len(pair.received)<20 for pair in hub.pairs)
        assert all(len(queue.frames)<3 for queue in engine.outputs), 'Output backlog must remain bounded'
    finally:
        for manager in managers:manager.running=False
        for pump in pumps:pump.cancel()
        await asyncio.gather(*pumps,return_exceptions=True)
    assert not engine.audio_callbacks
    print('PASS: all three pairs preserve continuous samples while the UI loop is blocked; audio clock and bounded queues survive independently.')


def test_mixer_probe_isolation():
    import sounddevice as sd
    hub=main.SharedMatrixMixer(3)
    channel=2
    phase=np.arange(24000)/48000
    marker=sum(1300*np.sin(2*np.pi*frequency*phase) for frequency in (1100,3300))
    capture=sum(1500*np.sin(2*np.pi*frequency*phase) for frequency in (2500,4300))
    unrelated=sum(2500*np.sin(2*np.pi*frequency*phase) for frequency in (550,850,1700))
    mode=['unrelated']
    class Stream:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,frames):
            own,local=hub.engine.receivers[channel]
            heard=unrelated if mode[0]=='missing' else marker+unrelated
            own.append((local,heard.astype('<i2').tobytes()))
            other,local=hub.engine.receivers[4]
            heard=unrelated+marker*.4 if mode[0]=='leak' else unrelated
            other.append((local,heard.astype('<i2').tobytes()))
            return np.repeat((capture/32768)[:,None],2,axis=1).astype('float32'),False
    devices=[]
    for render,capture_name,*_ in hub.engine.channels:
        devices.extend([{'hostapi':0,'name':render+' (QA)','max_input_channels':0,'max_output_channels':2},
                        {'hostapi':0,'name':capture_name+' (QA)','max_input_channels':2,'max_output_channels':0}])
    with patch.object(sd,'query_hostapis',return_value=[{'name':'Windows WASAPI'}]),patch.object(sd,'query_devices',return_value=devices),\
         patch.object(sd,'InputStream',side_effect=lambda **_:Stream()),patch.object(sd,'OutputStream',side_effect=lambda **_:Stream()):
        hub._probe_channel(channel)
        assert not hub.engine.error, 'Ordinary audio in another browser must not be mistaken for a leaked marker'
        mode[0]='missing'
        try:hub._probe_channel(channel)
        except RuntimeError as exc:assert 'не передают звук' in str(exc)
        else:raise AssertionError('Unrelated audio must not make an inactive channel pass')
        mode[0]='leak'
        try:hub._probe_channel(channel)
        except RuntimeError as exc:assert 'смешивает независимые' in str(exc)
        else:raise AssertionError('Real marker leakage must stop the bridge')
        hub.engine.error=''
        flags=hub.engine.enabled[:]
        callback=lambda:None
        hub.engine.audio_callbacks[0]=callback
        def probe(index):
            assert not hub.engine.audio_callbacks, 'Bridge callbacks must not forward a calibration marker during verification'
            if index==1:raise RuntimeError('QA channel unavailable')
        with patch.object(hub,'probe_channel',side_effect=probe):hub.verify_channels()
        assert hub.engine.audio_callbacks=={0:callback} and hub.engine.enabled==flags
        assert hub.channel_errors=={1:'QA channel unavailable'}
    assert main.SharedNativeMixer.probe_levels([], (1100,3300)).tolist()==[0,0]
    drifted=sum(1300*np.sin(2*np.pi*frequency*1.0002*phase) for frequency in (1100,3300))
    assert np.min(hub.probe_levels(drifted,(1100,3300)))>1200
    print('PASS: other-browser audio cannot trigger mixer crosstalk; both control tones must arrive on the right channels; actual leakage still stops the bridge; calibration callbacks restored.')


async def test_multi_mixer():
    import ctypes
    hub=main.SharedNativeMixer(3,potato=True)
    assert len({row[0] for row in hub.engine.channels})==6
    assert len({row[1] for row in hub.engine.channels})==6
    assert len({id(queue) for pair in hub.pairs for queue in pair.outputs})==6
    buffer=main.NativeAudioBuffer(sr=48000,frames=960,inputs=34,outputs=64)
    reads=[np.zeros(960,dtype=np.float32) for _ in range(34)]
    writes=[np.ones(960,dtype=np.float32) for _ in range(64)]
    for channel,array in enumerate(reads):buffer.read[channel]=array.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
    for channel,array in enumerate(writes):buffer.write[channel]=array.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
    for index,(_,_,offset,output) in enumerate(hub.engine.channels):
        reads[offset].fill(.05*(index+1));reads[offset+1].fill(.05*(index+1))
        hub.engine.outputs[index].put(np.full(960,1000*(index+1),dtype='<i2').tobytes())
        hub.engine.enabled[index]=True
    hub.engine.process_buffer(buffer)
    assert not hub.engine.error
    for number,pair in enumerate(hub.pairs):
        assert [index for index,_ in pair.received]==[0,1]
        for local,pcm in pair.received:
            index=number*2+local
            assert np.max(np.abs(np.frombuffer(pcm,dtype='<i2')-.05*(index+1)*32767))<1
            offset=hub.engine.channels[index][3]
            assert np.allclose(writes[offset],1000*(index+1)/32768)
            assert np.allclose(writes[offset+1],1000*(index+1)/32768)
    banana=main.SharedNativeMixer(3,potato=False)
    assert banana.engine.channels==main.BANANA_CHANNELS and not banana.engine.potato
    assert isinstance(banana.pairs[2],main.UnavailableMixer)
    def probe(channel):
        if channel>=2:raise RuntimeError('QA inactive extension')
    with patch.object(banana,'probe_channel',side_effect=probe):
        banana.verify_channels()
    assert banana.pairs[0].error=='' and banana.pairs[1].error=='QA inactive extension'
    banana.engine.registered=True;banana.engine.last_frame=main.time.monotonic()
    banana.active.add(0)
    try:
        await banana.pairs[1].start()
        raise AssertionError('Unavailable channels must never be reported as connected')
    except RuntimeError:
        pass
    assert banana.active=={0} and not banana.engine.error
    banana.engine.registered=False
    for pair in banana.pairs:pair.close()
    print('PASS: six distinct queues/input/output offsets; inactive extension isolated, first pair preserved; Banana and Potato capacities differ.')


async def test_system_mixer_failure_cleanup():
    import os,threading
    from unittest.mock import Mock
    real_sleep=asyncio.sleep
    loop_thread=threading.get_ident()
    cleanup_threads=[]
    async def quick_sleep(_):await real_sleep(0)
    with tempfile.TemporaryDirectory(prefix='mixer-failure-cleanup-') as temporary:
        directory=Path(temporary)/'VB'/'Voicemeeter'
        directory.mkdir(parents=True)
        for name in ('VoicemeeterRemote64.dll','voicemeeterpro_x64.exe'):(directory/name).touch()
        dll=SimpleNamespace(**{name:Mock(return_value=0) for name in (
            'VBVMR_SetParameterFloat','VBVMR_SetParameterStringW','VBVMR_GetVoicemeeterType',
            'VBVMR_AudioCallbackRegister','VBVMR_Login','VBVMR_IsParametersDirty')})
        process=Mock()
        process.poll.return_value=1
        mixer=main.SystemMixer()
        with patch.dict(os.environ,{'ProgramFiles(x86)':temporary}),patch.object(main.ctypes,'WinDLL',return_value=dll),\
             patch.object(main.subprocess,'run',return_value=SimpleNamespace(stdout='')),\
             patch.object(main.subprocess,'Popen',return_value=process),patch.object(main.asyncio,'sleep',side_effect=quick_sleep),\
             patch.object(mixer,'close',side_effect=lambda:cleanup_threads.append(threading.get_ident())):
            try:await mixer.start()
            except RuntimeError as exc:assert 'завершился' in str(exc)
            else:raise AssertionError('Failed mixer process must not start successfully')
        assert len(cleanup_threads)==1 and cleanup_threads[0]!=loop_thread, 'Failed Voicemeeter cleanup must not block the Discord event loop'
    print('PASS: failed native mixer startup cleans up in a worker thread without blocking Discord.')


def test_system_mixer_terminate_wait():
    from unittest.mock import Mock,call
    mixer=main.SystemMixer()
    process=Mock()
    process.wait.side_effect=[main.subprocess.TimeoutExpired('QA Voicemeeter',3),None]
    mixer.process=process
    mixer.close()
    assert process.terminate.call_count==1
    assert process.wait.call_args_list==[call(timeout=3),call(timeout=3)], 'Termination must finish before another bot can reopen the mixer'
    assert mixer.process is None and not mixer.registered
    print('PASS: native mixer termination is reaped before a new engine can start.')


async def test_mixer_pair_flags():
    from unittest.mock import Mock
    hub=main.SharedMatrixMixer(3)
    hub.verified=True
    hub.engine.registered=True
    hub.engine.last_frame=main.time.monotonic()
    hub.active.add(0)
    hub.pairs[0].enabled[0]=False
    hub.pairs[0].enabled[1]=True
    await hub.pairs[1].start()
    assert hub.engine.enabled==[False,True,True,True,False,False], 'Connecting another bot must preserve disabled audio channels'
    hub.pairs[1].enabled[1]=False
    hub.engine.last_frame=0
    def close():
        hub.engine.registered=False
    async def start():
        hub.engine.registered=True
        hub.engine.error=''
        hub.engine.last_frame=main.time.monotonic()
    with patch.object(hub.engine,'close',side_effect=close) as closed,patch.object(hub.engine,'start',side_effect=start) as started:
        await hub.pairs[2].start()
        assert closed.call_count==1 and started.await_count==1
        assert hub.engine.enabled==[False,True,True,False,True,True], 'A shared engine recovery must preserve other bots disabled channels'
        await hub.pairs[0].start()
        assert hub.engine.enabled==[False,True,True,False,True,True]
        hub.engine.last_frame=0
        await hub.pairs[0].start()
        assert closed.call_count==2 and started.await_count==2
        assert hub.engine.enabled==[False,True,True,False,True,True], 'An existing disabled channel must stay disabled even when that pair initiates recovery'
    print('PASS: healthy pair attachment and stalled-engine recovery preserve disabled channels of other bots.')


def test_audio_route_endpoint_rotation():
    with tempfile.TemporaryDirectory(prefix='audio-routes-rotation-') as directory:
        path='C:/qa/firefox.exe'
        routes=main.WindowsAudioRoutes((main.BrowserChoice('QA',path),))
        routes.tool=Path(directory)/'fake.exe'
        routes.tool.touch()
        routes.state=Path(directory)/'routes.json'
        routes.session_started=True
        values={}
        endpoint=['initial']
        class Policy:
            def get(self,pid,direction,role):return values.get((pid,direction,role))
            def set(self,pid,direction,role,value):values[pid,direction,role]=value
            def close(self):pass
        routes.cached_devices=lambda:[dict(Type='Device',Direction=direction,Name=name,**{'Device State':'Active','Item ID':direction+'-'+endpoint[0]})
                                      for direction,name in [('Render',routes.channels[0][0]),('Capture',routes.channels[0][1])]]
        routes.browser_pids=lambda *args:[123]
        routes.cached_browsers=lambda:[main.BrowserChoice('QA',path,(123,))]
        for direction in ('Render','Capture'):
            for role in range(3):
                values[(123,direction,role)]='physical-'+direction
        with patch.object(main,'AudioPolicy',Policy):
            routes.assign([0])
            assert routes.is_assigned(0)
            assert len(routes.assigned)==6
            endpoint[0]='new'
            routes.assign([0])
            assert routes.is_assigned(0)
            assert len(routes.assigned)==12, 'Retain route history until original physical endpoints can be restored'
            endpoint[0]='initial'
            routes.assign([0])
            assert routes.is_assigned(0)
            assert len(routes.assigned)==18, 'Returning to an older endpoint ID must record the newest transition'
            routes.assign([0])
            assert len(routes.assigned)==18, 'An unchanged assignment must not duplicate history'
            routes.restore()
        assert not routes.assigned and all(value=='physical-'+direction for (_,direction,_),value in values.items())
    print('PASS: changed Windows endpoint IDs use latest assignments for verification and restore the original endpoints in order.')


async def test_responsive_panel():
    main.PanelEditPacer.channels.clear()
    bot=SimpleNamespace(bridge_guild_id=1,is_closed=lambda:False,stopping=False)
    panel=main.ControlPanel(bot,1)
    panel.message=SimpleNamespace(id=1,edit=AsyncMock())
    state={'title':'First'}
    async def embed():return main.discord.Embed(title=state['title'])
    panel.embed=embed
    clock=[100.0]
    delays=[]
    async def sleep(delay):
        delays.append(delay);clock[0]+=delay;state['title']='Newest'
    with patch.object(main.time,'monotonic',side_effect=lambda:clock[0]),patch.object(main.asyncio,'sleep',side_effect=sleep):
        await panel.refresh()
        await panel.refresh()
        assert panel.message.edit.await_count==1 and delays==[]
        state['title']='Ended'
        await panel.refresh()
        assert len(delays)==1 and abs(delays[0]-1)<.001
        assert panel.message.edit.call_args.kwargs['embed'].title=='Newest'
        await panel.refresh()
        assert panel.message.edit.await_count==2
    state['title']='Wake'
    delivered=asyncio.Event()
    async def edit(**kwargs):delivered.set()
    panel.message.edit=edit
    task=asyncio.create_task(panel.update_loop())
    try:
        panel.changed.set()
        await asyncio.wait_for(delivered.wait(),timeout=.3)
    finally:
        task.cancel();await asyncio.gather(task,return_exceptions=True);panel.stop()
    print('PASS: immediate status wakeup, latest change coalesced at one second, unchanged panels send no edits.')


async def test_panel_rate_limits():
    main.PanelEditPacer.channels.clear()
    bot=SimpleNamespace(bridge_guild_id=1,is_closed=lambda:False,stopping=False)
    panel=main.ControlPanel(bot,1)
    panel.message=SimpleNamespace(id=1,channel=SimpleNamespace(id=123),author=SimpleNamespace(id=456),edit=AsyncMock())
    state={'title':'First'}
    async def embed():return main.discord.Embed(title=state['title'])
    panel.embed=embed
    pacer=main.PanelEditPacer.for_message(panel.message)
    sibling=SimpleNamespace(id=2,channel=panel.message.channel,author=panel.message.author)
    assert main.PanelEditPacer.for_message(sibling) is pacer
    other=SimpleNamespace(id=3,channel=panel.message.channel,author=SimpleNamespace(id=789))
    other_pacer=main.PanelEditPacer.for_message(other)
    assert other_pacer is not pacer
    clock=[100.0];delays=[]
    async def sleep(delay):
        delays.append(delay);clock[0]+=delay;state['title']='Latest'
    with patch.object(main.time,'monotonic',side_effect=lambda:clock[0]),patch.object(main.asyncio,'sleep',side_effect=sleep):
        await panel.refresh()
        pacer.defer(4.2)
        assert pacer.blocked_until==106 and other_pacer.blocked_until==0
        state['title']='Outdated'
        await asyncio.gather(panel.refresh(),panel.refresh(),panel.refresh())
        assert len(delays)==1 and abs(delays[0]-6)<.001
        assert panel.message.edit.await_count==2
        assert panel.message.edit.call_args.kwargs['embed'].title=='Latest'
        assert 'view' not in panel.message.edit.call_args.kwargs
        clock[0]+=61
        await pacer.wait()
        assert pacer.interval==6, 'Time without confirmed successes must not reset the cooldown'
        pacer.succeeded();pacer.succeeded()
        assert pacer.interval==3
        from yarl import URL
        guard=main.PanelHTTPGuard(SimpleNamespace(user=panel.message.author))
        starts=[]
        async def gate():
            starts.append(clock[0])
            if len(starts)==1:guard.global_until=clock[0]+5
        with patch.object(pacer,'wait',side_effect=gate):
            before=clock[0]
            await guard.request_start(None,None,SimpleNamespace(method='PATCH',url=URL('https://discord.com/api/v10/channels/123/messages/1')))
            assert clock[0]>=before+5 and len(starts)==2
    panel.stop()
    print('PASS: concurrent edits coalesced; adaptive 429 cooldown isolated by bot/channel; unchanged buttons not sent; recovery requires successful updates.')


async def test_panel_header_budget():
    pacer=main.PanelEditPacer(123)
    clock=[100.0];delays=[]
    async def sleep(delay):
        delays.append(delay);clock[0]+=delay
    with patch.object(main.time,'monotonic',side_effect=lambda:clock[0]),patch.object(main.asyncio,'sleep',side_effect=sleep):
        reset=110.0
        for remaining in range(4,0,-1):
            pacer.last_sent=clock[0]
            pacer.observe_headers({'X-RateLimit-Remaining':str(remaining),'X-RateLimit-Reset-After':str(max(0,reset-clock[0]))})
            await pacer.wait()
        assert clock[0]>=reset+.1-.001, 'The final remaining allowance must be paced through the reset, not spent early'
        assert len(delays)==4
        pacer.observe_headers({'X-RateLimit-Remaining':'0','X-RateLimit-Reset-After':'5'})
        before=clock[0]
        await pacer.wait()
        assert clock[0]>=before+5.25
        saved=(pacer.blocked_until,pacer.quota_interval)
        for headers in ({'X-RateLimit-Remaining':'bad'}, {'X-RateLimit-Remaining':'1','X-RateLimit-Reset-After':'nan'}):
            pacer.observe_headers(headers)
            assert (pacer.blocked_until,pacer.quota_interval)==saved
        pacer.defer(2)
        floor=pacer.safe_interval
        assert floor>1
        for _ in range(8):
            clock[0]+=21
            pacer.succeeded();pacer.succeeded()
        assert pacer.interval==floor, 'Successful recovery must retain the safer learned cadence'
        pacer.defer(2)
        assert pacer.safe_interval>floor
        clock[0] += 301
        for _ in range(4):
            clock[0] += 21
            for _ in range(8):
                pacer.succeeded()
        assert pacer.interval == pacer.safe_interval == 1
    print('PASS: response headers use remaining future requests; depleted and malformed quotas handled; adaptive recovery retains a safer cadence after 429.')


async def test_rate_limit_relay():
    import io
    fleet=SimpleNamespace(entries=[(SimpleNamespace(is_ready=lambda:False),'secret-token')], controller_token='controller-secret-token')
    stream=io.StringIO()
    with patch.object(main.sys,'stdout',stream),patch.object(main.sys,'stderr',stream), patch.dict(main.os.environ, {'KAPITOSHKA_BRIDGE_SECRET': 'bridge-secret-token'}):
        relay=main.ConsoleErrorRelay(fleet)
        try:
            relay.write('[WARNING] We are being rate limited. PATCH https://discord.com/api/v10/channels/123/messages/1 responded with 429. Retrying in 4.20 seconds.\n')
            relay.write('[WARNING] Панель 123: Discord ограничил обновления; последнее состояние будет отправлено после паузы.\n')
            relay.write('- Панель 123: Discord ограничил обновления; последнее состояние будет отправлено после паузы.\n')
            relay.write('[ERROR] Genuine failure secret-token controller-secret-token bridge-secret-token\n')
            await asyncio.sleep(0)
            assert relay.queue.qsize()==1
            text,_=relay.queue.get_nowait()
            assert 'Genuine failure [TOKEN]' in text
            assert text.count('[TOKEN]') == 3 and 'controller-' not in text and 'bridge-' not in text
            assert 'responded with 429' in stream.getvalue()
        finally:
            await relay.close()
    print('PASS: SDK and handled panel throttle notices do not generate recursive Discord messages; genuine errors still relay with secrets removed.')


async def test_panel_http_guard():
    from aiohttp import web
    from discord.http import HTTPClient, Route
    main.PanelEditPacer.channels.clear()
    mode=['quota'];quota=[3];patches=[];globals_seen=[];responses=[]
    slow_started=asyncio.Event();slow_release=asyncio.Event();global_started=asyncio.Event()
    def json_response(data, **kwargs):
        headers=kwargs.setdefault('headers',{})
        headers['Content-Type']='application/json'
        return web.Response(body=main.json.dumps(data).encode(),**kwargs)
    async def serve(request):
        if request.method=='PATCH':
            payload=await request.json();patches.append(payload)
            if mode[0]=='slow':
                response=web.StreamResponse(status=429,headers={'Via':'fixture','Content-Type':'application/json'})
                await response.prepare(request);slow_started.set()
                await slow_release.wait()
                try:await response.write(b'{"retry_after":1.8,"global":false}');await response.write_eof()
                except ConnectionError:pass
                return response
            if mode[0]=='quota' and quota[0]:
                quota[0]-=1
                return json_response({'retry_after':1.7,'global':False},status=429,
                    headers={'Via':'fixture','X-RateLimit-Scope':'user','X-RateLimit-Remaining':'4','X-RateLimit-Reset-After':'.02','X-RateLimit-Limit':'5'})
            return json_response({'id':'1'},headers={'X-RateLimit-Remaining':'0','X-RateLimit-Reset-After':'.02','X-RateLimit-Limit':'5'})
        if request.path.endswith('/global-probe'):
            globals_seen.append(main.time.monotonic())
            if len(globals_seen)==1:
                global_started.set()
                return json_response({'retry_after':.02,'global':True},status=429,headers={'Via':'fixture'})
        return json_response({'id':'456'},headers={'X-RateLimit-Remaining':'99','X-RateLimit-Limit':'100','X-RateLimit-Reset-After':'0'})
    app=web.Application();app.router.add_route('*','/{tail:.*}',serve)
    runner=web.AppRunner(app);await runner.setup()
    site=web.TCPSite(runner,'127.0.0.1',0);await site.start()
    origin=f'http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}'
    owner=SimpleNamespace(user=SimpleNamespace(id=456))
    guard=main.PanelHTTPGuard(owner);guard.origin=origin
    async def observe(session,context,params):responses.append(params.response)
    guard.trace.on_request_end.insert(0,observe)
    http=HTTPClient(asyncio.get_running_loop(),http_trace=guard.trace)
    peer_guard=main.PanelHTTPGuard(SimpleNamespace(user=SimpleNamespace(id=789)));peer_guard.origin=origin
    peer=HTTPClient(asyncio.get_running_loop(),http_trace=peer_guard.trace)
    panel=None
    def expire(pacer):pacer.last_sent=-float('inf');pacer.blocked_until=0
    try:
        with patch.object(Route,'BASE',origin+'/api/v10'):
            await http.static_login('fixture-only');await peer.static_login('fixture-only')
            bot=SimpleNamespace(bridge_guild_id=1,is_closed=lambda:False,stopping=False)
            panel=main.ControlPanel(bot,1)
            state={'title':'Old'}
            async def embed():return main.discord.Embed(title=state['title'])
            panel.embed=embed
            async def edit(**kwargs):
                payload={}
                if 'embed' in kwargs:payload['embeds']=[kwargs['embed'].to_dict()]
                if 'view' in kwargs:payload['components']=kwargs['view'].to_components()
                return await http.request(Route('PATCH','/channels/{channel_id}/messages/{message_id}',channel_id=123,message_id=1),json=payload)
            panel.message=SimpleNamespace(id=1,channel=SimpleNamespace(id=123),author=owner.user,edit=edit)
            pacer=main.PanelEditPacer.for_message(panel.message)
            foreign=main.PanelEditPacer.for_message(SimpleNamespace(id=2,channel=panel.message.channel,author=peer_guard.owner.user))
            for expected in (6,12,24):
                expire(pacer);before=len(patches)
                await panel.refresh()
                assert len(patches)==before+1,'The real SDK retried a deferred PATCH'
                assert pacer.interval==expected and panel.last_signature is None and not pacer.applied
                assert pacer.blocked_until>main.time.monotonic()+expected-.2
                assert foreign.interval==1 and foreign.blocked_until==0
            mode[0]='success';state['title']='Newest';expire(pacer)
            await panel.refresh()
            assert patches[-1]['embeds'][0]['title']=='Newest' and panel.last_signature
            assert pacer.blocked_until>main.time.monotonic(),'Exhausted response headers did not pause edits'
            state['title']='Only status changed';expire(pacer)
            await panel.refresh()
            assert 'components' not in patches[-1]
            before=len(patches);await panel.refresh();assert len(patches)==before
            # Global responses remain inside the SDK and also gate the same bot's other routes.
            global_task=asyncio.create_task(http.request(Route('GET','/global-probe')))
            await global_started.wait();await asyncio.sleep(.01)
            peer_start=main.time.monotonic();await peer.request(Route('GET','/peer-probe'))
            assert main.time.monotonic()-peer_start<.4 and peer_guard.global_until==0
            await asyncio.wait_for(global_task,timeout=2)
            assert len(globals_seen)==2 and globals_seen[1]-globals_seen[0]>=.49
            assert http._global_over.is_set()
            # Cancellation before the 429 body arrives must close the response and free the bucket.
            mode[0]='slow'
            slow_pacer=main.PanelEditPacer.for_message(SimpleNamespace(id=1,channel=SimpleNamespace(id=321),author=owner.user))
            task=asyncio.create_task(http.request(Route('PATCH','/channels/{channel_id}/messages/{message_id}',channel_id=321,message_id=1),json={}))
            await slow_started.wait();await asyncio.sleep(.05)
            response=responses[-1];task.cancel()
            result=await asyncio.gather(task,return_exceptions=True)
            assert isinstance(result[0],asyncio.CancelledError) and response.closed
            slow_release.set();mode[0]='success';expire(slow_pacer)
            await asyncio.wait_for(http.request(Route('PATCH','/channels/{channel_id}/messages/{message_id}',channel_id=321,message_id=1),json={}),timeout=2)
            assert all(bucket.outgoing==0 and not bucket._pending_requests for bucket in http._buckets.values())
            assert all(response.closed for response in responses)
    finally:
        slow_release.set()
        if panel:panel.stop()
        await http.close();await peer.close();await runner.cleanup()
    print('PASS: real discord.py + loopback HTTP: one attempt per 429, 6/12/24s backoff, newest payload, embed-only updates, server headers, global SDK recovery, cancelled response cleanup and free buckets.')


async def test_firefox_poll_recovery():
    phase=[0];clock=[100.0];snapshots=[]
    legs=[SimpleNamespace(state='В разговоре',error='',audio_error='',started_unix=123) for _ in range(2)]
    pages=[SimpleNamespace(websocket=SimpleNamespace(closed=False),select_microphone=AsyncMock()) for _ in range(2)]
    async def update(page,index,active):
        if index==0 and phase[0]!=3:
            raise RuntimeError('Temporary document realm unavailable')
        if index==0:
            legs[index].error='Пройдите капчу'
    async def microphone(*args):
        if phase[0]<3:
            raise RuntimeError('Permission popup closed during command')
        return 'idle'
    pages[1].select_microphone.side_effect=microphone
    manager=SimpleNamespace(running=True,audio_ready=False,legs=legs,pages=pages,
        routes=SimpleNamespace(channels=[('in1','out1'),('in2','out2')]),
        routed=[False,False],last_error='',microphone_origin='https://nekto.me',
        _button=AsyncMock(return_value=False),_update_call_state=update,_update_paired_search=AsyncMock(),notify_status=lambda:None)
    failures=[None,None];microphone_failures=[None,None]
    with patch.object(main.time,'monotonic',side_effect=lambda:clock[0]):
        for stage in range(5):
            phase[0]=stage;clock[0]=100+6*stage
            if stage==4:pages[0].websocket.closed=True
            await asyncio.gather(*(main.NativeFirefoxBridgeManager._poll_browser_status(manager,index,page,failures) for index,page in enumerate(pages)),
                *(main.NativeFirefoxBridgeManager._poll_microphone(manager,index,page,microphone_failures) for index,page in enumerate(pages)))
            snapshots.append([(leg.error,leg.audio_error,leg.started_unix) for leg in legs])
    assert snapshots[0]==snapshots[1]==[('','',123),('','',123)]
    assert snapshots[2][0]==('Вкладка недоступна','',123)
    assert snapshots[2][1]==('','Не удалось проверить выбор микрофона Firefox',123)
    assert snapshots[3]==[('Пройдите капчу','',123),('','',123)]
    assert snapshots[4][0][0]=='Браузер закрыт или связь потеряна'
    assert pages[0].select_microphone.await_count==4
    print('PASS: transient Firefox reads preserve call state; microphone popup errors isolated; sustained failures reported; recovery and closed-tab detection work.')

async def test_firefox_context_repair():
    pages=[]
    for index in range(6):
        page=object.__new__(main.FirefoxPage)
        page.context_id=f'old-{index}'
        page.context_lock=asyncio.Lock()
        page.last_context_repair=-float('inf')
        page.websocket=SimpleNamespace(closed=False)
        page.select_microphone=AsyncMock(return_value='idle')
        page.command=AsyncMock(return_value={'contexts':[{'context':f'new-{index}','url':main.URL}]})
        pages.append(page)
    choice=main.BrowserChoice('QA','qa-firefox.exe')
    manager=main.NativeFirefoxBridgeManager((choice,choice))
    manager.pages=pages[2:4];manager.routed=[True,True]
    calls=[]
    async def update(page,index,active):
        calls.append((index,page.context_id))
        if page.context_id.startswith('old'):raise RuntimeError('No such browsing context')
        manager.legs[index].error='';manager.legs[index].state='В разговоре'
    manager._update_call_state=update
    manager._status_checked=[-float('inf')]*2
    failures=[None,None]
    await asyncio.gather(*(manager._poll_browser_status(index,page,failures) for index,page in enumerate(manager.pages)))
    assert [page.context_id for page in manager.pages]==['new-2','new-3'] and failures==[None,None]
    assert all(leg.state=='В разговоре' for leg in manager.legs)
    assert all(count==2 for count in [sum(i==index for i,_ in calls) for index in range(2)])
    assert all(page.command.call_args.args[0]=='browsingContext.getTree' for page in manager.pages)
    duplicate=pages[0]
    duplicate.command.return_value={'contexts':[{'context':'a','url':main.URL},{'context':'b','url':main.URL}]}
    try:await duplicate.recover_context(main.URL)
    except RuntimeError:pass
    else:raise AssertionError('Ambiguous tabs must never be guessed or opened')
    assert duplicate.context_id=='old-0'
    print('PASS: browser 3/4 stale tab bindings recover independently without navigation, injection or extra clicks; ambiguous tabs remain untouched.')

async def test_auto_feedback():
    from unittest.mock import Mock
    choice=main.BrowserChoice('QA','qa-firefox.exe')
    manager=main.NativeFirefoxBridgeManager((choice,choice))
    manager.running=True;manager.pages=[SimpleNamespace(websocket=SimpleNamespace(closed=False)) for _ in range(2)]
    manager._attention = AsyncMock(return_value='')
    manager.start=AsyncMock(side_effect=AssertionError('Auto toggle must not relaunch browsers'))
    bot=SimpleNamespace(manager=manager,slot=1,bridge_guild_id=1,operation_lock=asyncio.Lock(),check_voice=lambda *args,**kwargs:None,save_state=Mock())
    panel=main.ControlPanel(bot,1)
    panel.refresh=AsyncMock(side_effect=AssertionError('Waited for a throttled status PATCH'))
    interaction=SimpleNamespace(response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: True),followup=SimpleNamespace(send=AsyncMock()))
    with patch.object(main.time,'monotonic',return_value=100):await panel.execute(interaction,'auto_all')
    assert all(leg.auto_search for leg in manager.legs) and panel.changed.is_set()
    assert 'включён' in interaction.followup.send.call_args.args[0]
    with patch.object(main.time,'monotonic',return_value=104):await panel.execute(interaction,'auto_all')
    assert not any(leg.auto_search for leg in manager.legs)
    manager.pages[1].websocket.closed=True
    with patch.object(main.time,'monotonic',return_value=108):await panel.execute(interaction,'auto_all')
    assert not any(leg.auto_search for leg in manager.legs) and interaction.followup.send.call_args.args[0] == main.PANEL_ACTION_FAILED
    manager.start.assert_not_awaited();panel.refresh.assert_not_awaited();panel.stop()
    print('PASS: auto-search toggle acknowledges immediately without browser startup or waiting for a public PATCH; a missing partner prevents partial activation.')

async def test_static_admin_recording():
    from datetime import datetime,timezone
    with tempfile.TemporaryDirectory() as directory,patch.object(main,'ROOT',Path(directory)):
        choice=main.BrowserChoice('QA','qa-firefox.exe')
        manager=main.NativeFirefoxBridgeManager((choice,choice))
        bot=SimpleNamespace(slot=1,primary=True,user=None,get_guild=lambda _:None,is_ready=lambda:True,is_closed=lambda:False,
                            voice_clients=[],manager=manager,deafened=False,authorized_speakers=frozenset())
        fleet=SimpleNamespace(entries=[(bot,'')],settings=main.AdminSettings())
        panel=main.AdminPanel(fleet,1)
        try:
            recording=SimpleNamespace(active=True,started=datetime(2026,10,7,tzinfo=timezone.utc),samples=48000)
            manager.router.recording=recording
            first=(await panel.embed()).to_dict()
            recording.samples+=48000*65
            assert (await panel.embed()).to_dict()==first,'Recording elapsed time must not consume message edit quota'
            assert '<t:' not in first['fields'][0]['value']
            panel.perform=AsyncMock()
            interaction=SimpleNamespace()
            await panel.audio.callback(interaction)
            panel.perform.assert_awaited_with(interaction,'check')
            await panel.all_audio.callback(interaction)
            panel.perform.assert_awaited_with(interaction,'check_all')
        finally:panel.stop()
    print('PASS: admin recording state needs no periodic PATCH; visible health buttons check the selected bot or all browser/audio pairs.')


async def test_independent_status_workers():
    choice=main.BrowserChoice('QA','qa-firefox.exe')
    manager=main.NativeFirefoxBridgeManager((choice,choice));manager.running=True
    manager.pages=[SimpleNamespace(websocket=SimpleNamespace(closed=False),select_microphone=AsyncMock(return_value='idle')) for _ in range(2)]
    blocked=asyncio.Event();release=asyncio.Event();second=asyncio.Event();counts=[0,0]
    public=asyncio.Event();admin=asyncio.Event()
    manager.owner_bot=SimpleNamespace(panels={1:SimpleNamespace(changed=public)},fleet=SimpleNamespace(admin_panels={1:SimpleNamespace(changed=admin)}))
    async def update(page,index,active):
        counts[index]+=1
        if index==0:blocked.set();await release.wait()
        if index==1 and counts[index]>=2:second.set()
        manager.legs[index].state='Поиск' if counts[index]==1 else 'В разговоре'
    manager._update_call_state=update;manager._button=AsyncMock(return_value=False)
    paired=AsyncMock(side_effect=[RuntimeError('Temporary state failure'),None,None,None,None])
    manager._update_paired_search=paired
    task=asyncio.create_task(manager._watch())
    try:
        await asyncio.wait_for(blocked.wait(),2);await asyncio.wait_for(second.wait(),2)
        assert counts[0]==1 and counts[1]>=2 and public.is_set() and admin.is_set()
        assert paired.await_count==0,'Paired actions must not use stale status from the blocked browser'
        release.set()
        deadline=asyncio.get_running_loop().time()+3
        while paired.await_count<2 and asyncio.get_running_loop().time()<deadline:await asyncio.sleep(.05)
        assert paired.await_count>=2 and not task.done(),'A transient paired failure must not kill the status watchers'
    finally:
        manager.running=False;task.cancel();await asyncio.gather(task,return_exceptions=True)
    print('PASS: blocked first browser cannot freeze second status or either panel; paired actions pause on stale reads, recover after an exception, and all child watchers cancel cleanly.')


def test_status_notification_coalescing():
    choice = main.BrowserChoice('QA', 'qa-firefox.exe')
    manager = main.NativeFirefoxBridgeManager((choice, choice))
    public, admin = Mock(), Mock()
    manager.owner_bot = SimpleNamespace(panels={1: SimpleNamespace(changed=public)},
        fleet=SimpleNamespace(admin_panels={1: SimpleNamespace(changed=admin)}))
    for _ in range(600):
        manager.notify_status()
    assert public.set.call_count == admin.set.call_count == 1
    leg = manager.legs[0]
    for field, value in (('state', 'В разговоре'), ('started_at', 10), ('started_unix', 100),
                         ('auto_search', True), ('next_at', 15), ('error', 'Вкладка недоступна'),
                         ('audio_error', 'Звук недоступен'), ('settings_editing', True),
                         ('settings_revision', 1), ('enabled', False),
                         ('peer_preferences', {'gender': ['Женский'], 'age': ['18-25 лет']})):
        before = public.set.call_count
        setattr(leg, field, value)
        manager.notify_status()
        manager.notify_status()
        assert public.set.call_count == admin.set.call_count == before + 1, field
    before = public.set.call_count
    leg.peer_preferences['age'].append('26-35 лет')
    manager.notify_status()
    assert public.set.call_count == admin.set.call_count == before + 1
    for field, value in (('running', True), ('audio_ready', True), ('last_error', 'Аудиомикшер перестал отвечать'),
                         ('routed', [True, True])):
        before = public.set.call_count
        setattr(manager, field, value)
        manager.notify_status()
        assert public.set.call_count == admin.set.call_count == before + 1, field
    print('PASS: 600 identical browser polls wake each panel once; status, audio, preferences and control changes still wake both panels immediately.')


def test_silent_filter_work():
    sound_filter = main.NotificationFilter(np.sin(np.arange(12000) * .13) * 5000)
    with patch.object(np.fft, 'rfft', wraps=np.fft.rfft) as transform:
        output = b''.join(sound_filter.process(bytes(1920)) for _ in range(200))
        assert not transform.called and not any(output) and len(output) > 0
        assert len(sound_filter.pending) <= len(sound_filter.prefix) + sound_filter.LOOKAHEAD
        sound_filter.process(np.ones(960, dtype='<i2').tobytes())
        assert transform.called
        transform.reset_mock()
        sound_filter.process(bytes(1920))
        assert transform.called
        for _ in range(10):
            sound_filter.process(bytes(1920))
        transform.reset_mock()
        sound_filter.process(bytes(1920))
        assert not transform.called
    print('PASS: digital silence skips FFT work without losing lookahead; even one-unit quiet audio and its buffered tail still receive normal processing.')


async def test_short_panel_messages():
    manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
    bot = SimpleNamespace(slot=1, manager=manager, operation_lock=asyncio.Lock(),
                          bridge_guild_id=1, voice_clients=[])
    response = SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock())
    response.is_done = lambda: response.defer.await_count > 0
    interaction = SimpleNamespace(response=response, followup=SimpleNamespace(send=AsyncMock()))
    with patch.object(main.time, 'monotonic', return_value=100):
        manager.button_deadlines['search_0'] = 101
        assert not await main.accept_panel_action(bot, interaction, 'search_0')
        assert interaction.response.send_message.call_args.args[0] == 'Подождите и повторите попытку.'
        async with bot.operation_lock:
            assert not await main.accept_panel_action(bot, interaction, 'search_0')
            assert interaction.response.send_message.call_args.args[0] == main.PANEL_ACTION_PENDING
            assert await main.reject_deferred_action(bot, interaction)
            assert interaction.followup.send.call_args.args[0] == main.PANEL_ACTION_PENDING
    bot.check_voice = lambda *a, **k: None
    manager.start = AsyncMock(side_effect=RuntimeError('Playwright: locator button not found'))
    holder = SimpleNamespace(bot=bot, accept_button=AsyncMock(return_value=True), changed=asyncio.Event())
    with patch.object(main.log, 'warning') as warning:
        await main.ControlPanel.execute(holder, interaction, 'search_0')
        assert interaction.followup.send.call_args.args[0] == main.PANEL_ACTION_FAILED
        assert 'Playwright' in str(warning.call_args)
    async def deferred(**kwargs):
        await bot.operation_lock.acquire()
    interaction.response.defer = deferred
    holder = SimpleNamespace(bot=bot, accept_button=AsyncMock(return_value=True))
    try:
        await main.ControlPanel.open_settings(holder, interaction, 0)
        assert interaction.followup.send.call_args.args[0] == main.PANEL_ACTION_PENDING
    finally:
        bot.operation_lock.release()
    print('PASS: cooldown/busy/error replies stay short and private, technical details remain logged, settings cannot queue behind an action begun during Discord acknowledgement.')


async def test_panel_loop_recovery():
    with tempfile.TemporaryDirectory() as directory,patch.object(main,'ROOT',Path(directory)):
        settings=main.AdminSettings()
        bot=SimpleNamespace(slot=1,primary=True,user=None,get_guild=lambda _:None,stopping=False,is_closed=lambda:False,
                            bridge_guild_id=1,manager=SimpleNamespace(router=main.AudioRouter()))
        panels=[main.ControlPanel(bot,1),main.AdminPanel(SimpleNamespace(entries=[(bot,'')],settings=settings),1)]
        calls=[0,0]
        tasks=[]
        for index,panel in enumerate(panels):
            panel.message=SimpleNamespace(id=index+1)
            async def refresh(index=index,panel=panel):
                calls[index]+=1
                if calls[index]==1:
                    panel.changed.set()
                    raise RuntimeError('Temporary embed/status failure')
                panel.message=None
            panel.refresh=refresh;panel.changed.set()
            tasks.append(asyncio.create_task(panel.update_loop()))
        try:
            await asyncio.wait_for(asyncio.gather(*tasks),timeout=4)
            assert calls==[2,2]
        finally:
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            for panel in panels:panel.stop()
    print('PASS: public and admin update loops survive unexpected status errors and retry without requiring a new /panel or /admin.')


async def test_role_refresh_http_failure():
    member=SimpleNamespace(id=1,bot=False,roles=[SimpleNamespace(id=100)])
    other=SimpleNamespace(id=2,bot=False,roles=[SimpleNamespace(id=200)])
    errors=(main.discord.HTTPException(SimpleNamespace(status=503,reason='Unavailable'),{'message':'Temporary failure'}),
            main.aiohttp.ClientOSError(10054,'Connection reset'),TimeoutError('Member request stalled'))
    guild=SimpleNamespace(id=1,fetch_member=AsyncMock())
    voice=SimpleNamespace(is_connected=lambda:True,guild=guild,channel=SimpleNamespace(members=[member,other]))
    router=main.AudioRouter();output=SimpleNamespace(clear=lambda:None)
    bot=SimpleNamespace(voice_clients=[voice],speaker_roles=lambda _: {100},authorized_speakers=frozenset({1}),
                        manager=SimpleNamespace(router=router,mixer=SimpleNamespace(outputs=[output])))
    for error in errors:
        guild.fetch_member.side_effect=error
        member.roles=[SimpleNamespace(id=100)]
        bot.authorized_speakers=frozenset({1})
        await main.BridgeBot.refresh_speakers(bot)
        assert bot.authorized_speakers==frozenset({1})
        member.roles=[]
        await main.BridgeBot.refresh_speakers(bot)
        assert not bot.authorized_speakers
    print('PASS: member HTTP/connection/timeout failures preserve valid cached role access, while cached revocations still stop voice forwarding immediately.')


async def test_panel_restore_transient_http():
    from unittest.mock import Mock
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        unavailable = main.discord.HTTPException(SimpleNamespace(status=503, reason='Unavailable'), {'message':'Temporary failure'})
        missing = main.discord.NotFound(SimpleNamespace(status=404, reason='Not Found'), {'code':10008,'message':'Unknown Message'})
        async def history(**kwargs):
            raise unavailable
            yield
        guild = SimpleNamespace(id=1, me=SimpleNamespace(id=99))
        channel = SimpleNamespace(id=5, guild=guild, history=history,
                                  permissions_for=lambda _:SimpleNamespace(view_channel=True, read_message_history=True))
        guild.get_channel = lambda _:channel
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),) * 2)
        manager.stop = AsyncMock()
        bot = main.create_bot(manager)
        bot._connection.user = SimpleNamespace(id=99, display_name='QA')
        bot._connection._guilds[1] = guild
        bot.get_channel = lambda _:channel
        saved = {'1':{'channel_id':5,'message_id':6}}
        try:
            for failure in (unavailable, missing):
                bot.saved_panels = dict(saved)
                channel.fetch_message = AsyncMock(side_effect=failure)
                try:
                    await bot.restore_panels()
                except main.discord.HTTPException as exc:
                    assert exc.status == 503
                else:
                    raise AssertionError('Temporary panel fetch/history failure must reach startup retry')
                assert bot.saved_panels == saved, 'A network failure must not erase the persisted panel link'
            settings = main.AdminSettings()
            settings.guild(1)['admin_panel'] = saved['1'].copy()
            fleet = SimpleNamespace(entries=[(bot,'')], settings=settings, admin_panels={})
            channel.fetch_message = AsyncMock(side_effect=unavailable)
            bot.add_view = Mock()
            try:
                await main.BotFleet._restore_admin(fleet, bot, guild)
            except main.discord.HTTPException as exc:
                assert exc.status == 503
            else:
                raise AssertionError('Temporary admin fetch failure must reach startup retry')
            assert settings.guild(1)['admin_panel'] == saved['1'] and not fleet.admin_panels
            bot.add_view.assert_not_called()
        finally:
            bot._connection._guilds.clear()
            await bot.close()
    print('PASS: transient public/admin fetch and history failures preserve message links and reach startup retry instead of being marked restored.')


async def test_speaker_refresh_stale_results():
    roles = {100}
    member = SimpleNamespace(id=1, bot=False, roles=[SimpleNamespace(id=100)])
    guild = SimpleNamespace(id=1, fetch_member=AsyncMock(side_effect=AssertionError('Role refresh must use the gateway cache')))
    old_channel = SimpleNamespace(id=10, members=[member])
    voice = SimpleNamespace(is_connected=lambda:True, guild=guild, channel=old_channel)
    owner = SimpleNamespace(voice_clients=[voice], speaker_roles=lambda _:set(roles), authorized_speakers=frozenset(),
                            manager=SimpleNamespace(router=main.AudioRouter(), mixer=SimpleNamespace(outputs=[])))
    await main.BridgeBot.refresh_speakers(owner)
    assert owner.authorized_speakers == frozenset({1})
    member.roles.clear()
    await main.BridgeBot.refresh_speakers(owner)
    assert not owner.authorized_speakers
    member.roles.append(SimpleNamespace(id=100))
    voice.channel = SimpleNamespace(id=20, members=[])
    await main.BridgeBot.refresh_speakers(owner)
    assert not owner.authorized_speakers, 'A moved voice connection must not forward members from the previous channel'
    voice.channel = old_channel
    await main.BridgeBot.refresh_speakers(owner)
    assert owner.authorized_speakers == frozenset({1})
    owner.gateway_disconnected = True
    await main.BridgeBot.refresh_speakers(owner)
    assert not owner.authorized_speakers, 'Gateway outage must clear stale voice permissions'
    guild.fetch_member.assert_not_awaited()
    print('PASS: cached role revocation, voice channel changes and gateway outages immediately revoke voice forwarding without REST requests.')


async def test_stopped_panel_refresh():
    main.PanelEditPacer.channels.clear()
    bot = SimpleNamespace(slot=1, bridge_guild_id=1, is_closed=lambda:False, stopping=False)
    fleet = SimpleNamespace(entries=[(bot,'')], admin_panels={})
    for panel_type in (main.ControlPanel, main.AdminPanel):
        for stop_after_wait in (False, True):
            with patch.object(main.AdminPanel, 'update_options'):
                panel = panel_type(bot if panel_type is main.ControlPanel else fleet, 1)
            message = SimpleNamespace(id=10 + stop_after_wait, author=SimpleNamespace(id=id(panel)),
                                      channel=SimpleNamespace(id=5), edit=AsyncMock())
            panel.message = message
            panel.embed = AsyncMock(return_value=main.discord.Embed(title='QA'))
            pacer = main.PanelEditPacer.for_message(message)
            entered, release = asyncio.Event(), asyncio.Event()
            async def wait():
                entered.set()
                await release.wait()
            pending = None
            try:
                with patch.object(pacer, 'wait', side_effect=wait), patch.object(main.AdminPanel, 'update_options'):
                    if stop_after_wait:
                        pending = asyncio.create_task(panel.refresh())
                        await asyncio.wait_for(entered.wait(), 1)
                        panel.stop_updates()
                        release.set()
                        await asyncio.wait_for(pending, 1)
                    else:
                        panel.stop_updates()
                        release.set()
                        await panel.refresh()
                message.edit.assert_not_awaited()
                assert panel.message is message, 'Replacement still needs the old message reference for deletion'
            finally:
                if pending and not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
                panel.stop_updates()
    print('PASS: stopped public/admin panels issue no PATCH, including stop during pacing; old message remains available for deletion.')


async def test_error_relay_controller():
    relay = object.__new__(main.ConsoleErrorRelay)
    channel = SimpleNamespace(guild=SimpleNamespace(id=1), send=AsyncMock())
    controller = SimpleNamespace(is_ready=lambda: True, gateway_disconnected=True, get_channel=Mock(return_value=channel))
    voice_bot = SimpleNamespace(is_ready=lambda: True, get_channel=Mock(side_effect=AssertionError('Voice bot must not deliver controller errors')))
    settings_data = {'1': {'error_channel_id': 5}}
    relay.fleet = SimpleNamespace(controller=controller, entries=[(voice_bot, '')], settings=SimpleNamespace(data=settings_data, guild=lambda key: settings_data[str(key)]))
    relay.queue, relay.pending = asyncio.Queue(), deque(maxlen=100)
    await relay.queue.put(('[ERROR] QA controller', 123))
    task = asyncio.create_task(relay.run())
    try:
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        channel.send.assert_not_awaited()
        voice_bot.get_channel.assert_not_called()
        controller.gateway_disconnected = False
        for _ in range(45):
            if channel.send.await_count:
                break
            await asyncio.sleep(0.1)
        channel.send.assert_awaited_once()
        assert '<t:123:F>' in channel.send.call_args.kwargs['content'] and not relay.pending
        voice_bot.get_channel.assert_not_called()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    print('PASS: error notifications use the main controller only, wait through its outage, preserve original time, and never fall back to a voice bot.')


async def test_error_relay_network_recovery():
    relay = object.__new__(main.ConsoleErrorRelay)
    delivered = asyncio.Event()
    sends = 0
    async def send(**kwargs):
        nonlocal sends
        sends += 1
        if sends == 1:
            raise main.aiohttp.ServerDisconnectedError('QA network drop')
        if sends >= 3:
            delivered.set()
    channel = SimpleNamespace(guild=SimpleNamespace(id=1), send=send)
    settings_data = {'1':{'error_channel_id':5}}
    primary = SimpleNamespace(is_ready=lambda:True, get_channel=lambda _:channel)
    relay.fleet = SimpleNamespace(entries=[(primary,'')], settings=SimpleNamespace(data=settings_data, guild=lambda key:settings_data[str(key)]))
    relay.queue = asyncio.Queue()
    relay.pending = deque(maxlen=100)
    await relay.queue.put(('[ERROR] QA first', 123))
    await relay.queue.put(('[WARNING] QA second', 124))
    task = asyncio.create_task(relay.run())
    delivery = asyncio.create_task(delivered.wait())
    try:
        completed, _ = await asyncio.wait({task, delivery}, timeout=4, return_when=asyncio.FIRST_COMPLETED)
        if task in completed:
            raise AssertionError(f'Network error killed error relay: {type(task.exception()).__name__}')
        assert delivery in completed and not task.done() and sends == 3 and not relay.pending
    finally:
        task.cancel(); delivery.cancel()
        await asyncio.gather(task, delivery, return_exceptions=True)
    print('PASS: transient network disconnect cannot kill error notifications; queued entries are retried and delivered once.')


async def test_error_relay_deleted_channel():
    relay = object.__new__(main.ConsoleErrorRelay)
    delivered = asyncio.Event()
    async def send(**kwargs):
        delivered.set()
    channel = SimpleNamespace(guild=SimpleNamespace(id=2), send=AsyncMock(side_effect=send))
    missing = main.discord.NotFound(SimpleNamespace(status=404, reason='Not Found'),
                                    {'code': 10003, 'message': 'Unknown Channel'})
    primary = SimpleNamespace(is_ready=lambda: True, get_channel=lambda channel_id: channel if channel_id == 6 else None,
                              fetch_channel=AsyncMock(side_effect=missing))
    settings = {'1': {'error_channel_id': 5}, '2': {'error_channel_id': 6}}
    relay.fleet = SimpleNamespace(entries=[(primary, '')], settings=SimpleNamespace(data=settings, guild=settings.__getitem__))
    relay.queue = asyncio.Queue()
    relay.pending = deque(maxlen=100)
    relay.pending.append(['[WARNING] QA', {'1', '2'}, 123])
    await relay.queue.put(('[WARNING] tick', 124))
    task = asyncio.create_task(relay.run())
    try:
        await asyncio.wait_for(delivered.wait(), timeout=2)
        assert not relay.pending and channel.send.await_count == 2
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    print('PASS: a deleted error channel cannot retain old notifications or block delivery to another server.')


async def test_settings_interaction_acknowledgement():
    manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),) * 2)
    manager.legs[0].settings_editing = True
    manager.legs[0].started_at = 100
    manager.legs[1].auto_search = True
    bot = SimpleNamespace(manager=manager, panels={}, operation_lock=asyncio.Lock(), check_voice=lambda *args, **kwargs:None)
    groups = {key:[{'label':'Некто' if key == 'my_gender' else 'Любой','selected':True}]
              for key in ('my_gender','peer_gender','my_age','peer_age')}
    acknowledged = False
    async def defer(**kwargs):
        nonlocal acknowledged
        acknowledged = True
    interaction = SimpleNamespace(user=SimpleNamespace(id=1), response=SimpleNamespace(defer=defer, send_message=AsyncMock()),
                                  followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock())
    reason = 'Идёт разговор и включён автопоиск. Выключите автопоиск и завершите звонок, тогда сможете настроить.'
    view = main.PartnerSettings(bot, 0, 1, groups)
    try:
        with patch.object(manager, 'settings_block_reason', AsyncMock(return_value=reason)) as live:
            assert await view.interaction_check(interaction)
            live.assert_not_awaited()
            await view.cancel.callback(interaction)
            live.assert_not_awaited()
            assert not manager.legs[0].settings_editing and view.is_finished()
        manager.legs[0].settings_editing = True
        view = main.PartnerSettings(bot, 0, 1, groups)
        acknowledged = False
        async def blocked(index):
            assert index == 0 and acknowledged, 'Firefox checks must happen after Discord acknowledgement'
            assert bot.operation_lock.locked(), 'Applying settings must remain serialized with voice/control operations'
            return reason
        with patch.object(manager, 'settings_block_reason', AsyncMock(side_effect=blocked)) as live, patch.object(manager, '_apply_settings', AsyncMock()) as apply:
            assert await view.interaction_check(interaction)
            live.assert_not_awaited()
            await view.confirm.callback(interaction)
            live.assert_awaited_once_with(0)
            apply.assert_not_awaited()
            assert interaction.followup.send.call_args.args[0] == main.PANEL_ACTION_FAILED
            assert manager.legs[0].settings_editing and not view.is_finished()
    finally:
        view.stop()
    print('PASS: settings menu checks acknowledge without browser I/O, cancellation remains possible, and confirmation rechecks call/auto state under lock after ACK.')


async def test_closed_worker_reconnect():
    manager = SimpleNamespace(connect_audio=AsyncMock(), restart_audio=AsyncMock(), page_audio=False, legs=[])
    worker = SimpleNamespace(slot=2, stopping=True, is_closed=lambda:True, operation_lock=asyncio.Lock(),
                             voice_clients=[], manager=manager, refresh_speakers=AsyncMock())
    for restart in (False, True):
        failures = await main.BotFleet.reconnect(SimpleNamespace(), [worker], restart=restart)
        assert len(failures) == 1 and '2' in failures[0], 'A closed worker must not report successful recovery'
        manager.connect_audio.assert_not_awaited()
        manager.restart_audio.assert_not_awaited()
        worker.refresh_speakers.assert_not_awaited()
    print('PASS: reconnect/restart cannot reopen browsers or audio after a worker has closed; offline recovery reports an error.')


async def test_deleted_public_panel_saved_state():
    import json
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),) * 2)
        manager.stop = AsyncMock()
        bot = main.create_bot(manager)
        bot._connection.user = SimpleNamespace(id=99, display_name='QA')
        missing = main.discord.NotFound(SimpleNamespace(status=404,reason='Not Found'), {'code':10008,'message':'Unknown Message'})
        message = SimpleNamespace(id=6, channel=SimpleNamespace(id=5), author=SimpleNamespace(id=99), edit=AsyncMock(side_effect=missing))
        panel = main.ControlPanel(bot, 1)
        panel.message = message
        bot.panels[1] = panel
        bot.saved_panels = {'1':{'channel_id':5,'message_id':6}, '2':{'channel_id':20,'message_id':26}}
        try:
            await panel.refresh()
            assert panel.message is None and 1 not in bot.panels
            assert '1' not in bot.saved_panels and '2' in bot.saved_panels
            persisted = json.loads(bot.state_path.read_text(encoding='utf-8'))
            assert '1' not in persisted['panels'] and persisted['panels']['2'] == {'channel_id':20,'message_id':26}
        finally:
            await bot.close()
    print('PASS: deleted live public panel drops only its saved link; unrelated pending panel links remain persisted.')


async def test_partial_public_restore_retry():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        guilds = [SimpleNamespace(id=index, me=SimpleNamespace(id=99)) for index in (1,2)]
        channels = [SimpleNamespace(id=index * 10, guild=guild) for index,guild in zip((1,2), guilds)]
        messages = [SimpleNamespace(id=index * 10 + 6, channel=channel, author=SimpleNamespace(id=99),
                                    embeds=[main.discord.Embed(title='KapiToshka')], edit=AsyncMock())
                    for index,channel in zip((1,2), channels)]
        unavailable = main.discord.HTTPException(SimpleNamespace(status=503, reason='Unavailable'), {'message':'QA temporary failure'})
        for index,guild in enumerate(guilds):
            guild.get_channel = lambda value,index=index:channels[index]
        channels[0].fetch_message = AsyncMock(return_value=messages[0])
        channels[1].fetch_message = AsyncMock(side_effect=[unavailable, messages[1]])
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA','qa.exe'),) * 2)
        manager.stop = AsyncMock()
        bot = main.create_bot(manager)
        bot._connection.user = SimpleNamespace(id=99, display_name='QA')
        bot._connection._guilds = {guild.id:guild for guild in guilds}
        bot.get_channel = lambda value:next(channel for channel in channels if channel.id == value)
        bot.saved_panels = {str(guild.id):{'channel_id':channel.id,'message_id':message.id}
                            for guild,channel,message in zip(guilds,channels,messages)}
        try:
            with patch.object(main.ControlPanel, 'embed', AsyncMock(return_value=main.discord.Embed(title='QA'))):
                try:
                    await bot.restore_panels()
                except main.discord.HTTPException as exc:
                    assert exc.status == 503
                else:
                    raise AssertionError('The second server transient failure must trigger startup retry')
                first = bot.panels[1]
                first_task = first.update_task
                bot.save_state()
                assert len(bot.saved_panels) == 2
                await bot.restore_panels()
                assert bot.panels[1] is first and first.update_task is first_task and len(bot.panels) == 2
                assert channels[0].fetch_message.await_count == 1, 'Retry must not replace an already restored view/updater'
        finally:
            bot._connection._guilds.clear()
            await bot.close()
    print('PASS: partial multi-server restoration preserves pending links and reuses the first view/updater after retry.')


async def test_panel():
    choice=main.BrowserChoice('QA','qa-firefox.exe',[])
    manager=main.NativeFirefoxBridgeManager((choice,choice))
    filter=manager.notification_filters[0]
    filter.process((filter.reference[:8000]*.6).astype('<i2').tobytes())
    assert len(filter.remaining)
    await manager.set_leg_enabled(0,False)
    await manager.set_leg_enabled(0,True)
    assert not len(filter.remaining) and not len(filter.pending), 'Old notification must never be subtracted from a new call'
    bot=SimpleNamespace(manager=manager,user=None,slot=1,bridge_guild_id=1,voice_clients=[],deafened=False,voice_reconnecting=False,
                        check_voice=lambda *args, **kwargs:None,
                        operation_lock=asyncio.Lock(),fleet=SimpleNamespace(settings=SimpleNamespace(bot=lambda *_:{'role_ids':[123,456],'hidden_role_ids':[789]})))
    panel=main.ControlPanel(bot,1)
    embed=await panel.embed()
    assert '<@&123>' in embed.description and '<@&456>' in embed.description
    assert '<@&789>' not in embed.description and '/admin' not in embed.description
    assert len(embed.description)<170 and 'ваш голос не передаётся' in embed.description
    messages=[]
    async def send(text,**kwargs):
        messages.append(text)
    interaction=SimpleNamespace(user=SimpleNamespace(id=1),response=SimpleNamespace(send_message=send))
    other_user=SimpleNamespace(user=SimpleNamespace(id=2),response=SimpleNamespace(send_message=send))
    other_panel=main.ControlPanel(bot,1)
    with patch.object(main.time,'monotonic',return_value=100):
        for action,duration in [('search_0',8),('search_all',8),('skip_0',8),('skip_all',8.5),('disconnect_all',8),('monitor',4),('auto_all',4),('settings_0',6),('confirm_settings_0',6),('admin_audio',6)]:
            assert await panel.accept_button(interaction,action)
            assert manager.button_deadlines[action]==100+duration
            assert not await other_panel.accept_button(other_user,action)
    assert len(messages)==10
    with patch.object(main.time,'monotonic',return_value=108):
        assert await other_panel.accept_button(other_user,'search_0')
        assert not await panel.accept_button(interaction,'search_0')
        accepted=await asyncio.gather(panel.accept_button(interaction,'search_1'),other_panel.accept_button(other_user,'search_1'))
        assert accepted==[True,False], 'Concurrent users must share one cooldown, including across panel instances'
    other_panel.stop()
    panel.stop()
    manager.running=True
    manager.legs[0].started_at=123
    await panel.embed()
    assert not panel.settings_one.disabled and not panel.settings_two.disabled
    manager.legs[0].started_at=None
    manager.legs[1].auto_search=True
    await panel.embed()
    assert not panel.settings_one.disabled and not panel.settings_two.disabled
    manager.legs[1].auto_search=False
    manager.legs[0].settings_editing=True
    embed=await panel.embed()
    assert '⚙️ Настройка' in embed.fields[0].value and not panel.settings_one.disabled
    assert [field.name for field in embed.fields]==['Собеседник 1','Собеседник 2','Статус:']
    manager.legs[0].audio_error='device unavailable'
    embed=await panel.embed()
    assert 'CMD' not in embed.description and 'Voicemeeter' not in embed.description and 'KapiToshka: вкл' not in embed.description
    print('PASS: every button cooldown increased by one second and shared across users/panels, including concurrent clicks; settings buttons remain clickable for explanation; public panel has no technical setup or profile information.')


async def test_call_timer_and_preferences():
    choice = main.BrowserChoice('QA', 'qa-firefox.exe')
    manager = main.NativeFirefoxBridgeManager((choice, choice))
    manager.running = True
    manager.pages = [SimpleNamespace(websocket=SimpleNamespace(closed=False)) for _ in range(2)]
    bot = SimpleNamespace(manager=manager, user=None, slot=1, bridge_guild_id=1, voice_clients=[],
                          deafened=False, voice_reconnecting=False, fleet=None, stopping=False)
    panel = main.ControlPanel(bot, 1)
    panel.message = SimpleNamespace(id=721, edit=AsyncMock())
    pacer = main.PanelEditPacer(123)
    pacer.wait = AsyncMock()
    clock = [200.0]
    manager.legs[0].started_at = 139
    manager.legs[0].state = 'В разговоре'
    main.SiteControls._remember_peer_preferences(manager, 0, {'age': ['до 17', '18–25'], 'gender': ['Женский']})
    with patch.object(main.time, 'monotonic', side_effect=lambda: clock[0]):
        assert main.conversation_timer(manager.legs[0]) == '`01:01`'
        await panel._refresh_paced(pacer)
        assert panel.message.edit.await_count == 1
        rendered = panel.message.edit.call_args.kwargs['embed']
        assert 'Пол/Возраст собеседника: Женский [до 17 лет, 18–25 лет]' in rendered.fields[0].value
        assert '`01:01`' in rendered.fields[0].value and '<t:' not in str(rendered.to_dict())
        clock[0] += .5
        await panel._refresh_paced(pacer)
        assert panel.message.edit.await_count == 1, 'Timer must not edit twice in half a second'
        clock[0] += .5
        await panel._refresh_paced(pacer)
        assert panel.message.edit.await_count == 2, 'Timer must update after one second'
        manager.legs[1].state = 'Поиск'
        await panel._refresh_paced(pacer)
        assert panel.message.edit.await_count == 3, 'State changes must remain eligible immediately'
        clock[0] += .5
        await panel._refresh_paced(pacer)
        assert panel.message.edit.await_count == 3
        clock[0] += .5
        await panel._refresh_paced(pacer)
        assert panel.message.edit.await_count == 4
        assert '`01:03`' in panel.message.edit.call_args.kwargs['embed'].fields[0].value
        main.SiteControls._remember_peer_preferences(manager, 0, {'age': None, 'gender': None})
        assert manager.legs[0].peer_preferences['age'] == ['до 17', '18–25']
        main.SiteControls._remember_peer_preferences(manager, 0, {'age': ['26–35'], 'gender': []})
        await panel._refresh_paced(pacer)
        assert panel.message.edit.await_count == 5
        assert 'Пол/Возраст собеседника: Некто [26–35 лет]' in panel.message.edit.call_args.kwargs['embed'].fields[0].value
        manager.legs[0].error = 'Пройдите капчу'
        assert main.conversation_timer(manager.legs[0]) == '`00:00`'
        await panel._refresh_paced(pacer)
        assert panel.message.edit.await_count == 6
        manager.legs[0].error = ''
        manager.legs[0].started_at = None
        manager.legs[0].state = 'Разговор завершён'
        assert main.conversation_timer(manager.legs[0]) == '`00:00`'
        assert main.peer_preference_text(manager.legs[1]) == 'Пол/Возраст собеседника: Некто'
        manager.legs[1].peer_preferences = {'gender': ['Женский'], 'age': ['до 17']}
        assert main.peer_preference_text(manager.legs[1]) == 'Пол/Возраст собеседника: Женский [до 17 лет]'
        manager.legs[1].peer_preferences = {'gender': [], 'age': []}
        assert main.peer_preference_text(manager.legs[1]) == 'Пол/Возраст собеседника: Некто'
        manager.legs[1].peer_preferences = {'gender': ['Любой'], 'age': ['Любой возраст']}
        assert main.peer_preference_text(manager.legs[1]) == 'Пол/Возраст собеседника: Некто'
        manager.legs[1].peer_preferences = {'gender': ['Мужской'], 'age': ['до 17 лет']}
        assert main.peer_preference_text(manager.legs[1]) == 'Пол/Возраст собеседника: Мужской [до 17 лет]'
    panel.stop()
    print('PASS: Python elapsed timer, one-second timer-only edits, immediate state/filter requests, safe unknown criteria, retained call-time preferences, and zero timer on end/error.')


async def test_recording_call_pause():
    choice = main.BrowserChoice('QA', 'qa-firefox.exe')
    manager = main.NativeFirefoxBridgeManager((choice, choice))
    manager.running = True
    manager.audio_healthy = lambda: True
    manager.routed = [True, True]
    manager.pages = [SimpleNamespace(websocket=SimpleNamespace(closed=False)) for _ in range(2)]
    owner = SimpleNamespace(slot=9, manager=manager, voice_clients=[SimpleNamespace(is_connected=lambda: True)], ensure_voice_audio=lambda _: None)
    owner.stop_recording = lambda: main.BridgeBot.stop_recording(owner)
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        path = await main.BridgeBot.start_recording(owner)
        recorder = manager.router.recording
        assert recorder.active and recorder.paused and recorder.samples == 0 and path.exists()
        tone = (np.sin(2*np.pi*550*np.arange(960)/48000)*2000).astype('<i2').tobytes()
        stereo = np.repeat(np.frombuffer(tone, dtype='<i2'), 2).astype('<i2').tobytes()
        for _ in range(40):
            manager.router.feed_record_discord(1, stereo)
            manager.router.feed_remote(0, tone)
            manager.router.tick()
        await asyncio.sleep(.15)
        assert recorder.samples == 0 and not manager.router.record_members
        assert await main.BridgeBot.start_recording(owner) == path
        manager.legs[0].state, manager.legs[0].started_at = 'В разговоре', time.monotonic()
        for _ in range(40):
            manager.router.feed_remote(0, tone)
            manager.router.feed_record_discord(1, stereo)
            manager.router.tick()
        for _ in range(100):
            if recorder.samples == 40*960:
                break
            await asyncio.sleep(.01)
        assert recorder.samples == 40*960 and not recorder.paused
        manager.legs[0].state, manager.legs[0].started_at = 'Разговор завершён', None
        for _ in range(40):
            manager.router.feed_record_discord(1, stereo)
            manager.router.tick()
        await asyncio.sleep(.15)
        assert recorder.samples == 40*960 and recorder.paused and not manager.router.record_members
        # A silent but confirmed second call is still a conversation, not an idle pause.
        manager.legs[1].state, manager.legs[1].started_at = 'В разговоре', time.monotonic()
        assert manager.recording_leg_mask() == (False, True)
        submitted = []
        original_submit = recorder.submit
        def capture(pcm):
            submitted.append(pcm)
            original_submit(pcm)
        recorder.submit = capture
        manager.router.clear()
        for _ in range(40):
            manager.router.feed_remote(0, tone)  # Idle browser tone must not enter the file.
            manager.router.tick()
        for _ in range(100):
            if recorder.samples == 80*960:
                break
            await asyncio.sleep(.01)
        assert recorder.samples == 80*960 and all(pcm == main.SILENCE for pcm in submitted)
        assert manager.router.recording is recorder and recorder.path == path
        manager.pages[1].websocket.closed = True
        manager.router.tick()
        assert recorder.paused and manager.recording_leg_mask() == (False, False)
        manager.pages[1].websocket.closed = False
        manager._status_checked = [time.monotonic()-4, time.monotonic()-4]
        assert manager.recording_leg_mask() == (False, False), 'Stale status cannot keep recording idle audio'
        saved = await owner.stop_recording()
        assert saved == path and len(list(path.parent.glob('*.opus'))) == 1
        data = path.read_bytes()
        pos, last_flags, last_granule = 0, None, None
        while pos < len(data):
            assert data[pos:pos+4] == b'OggS'
            count = data[pos+26]
            length = 27 + count + sum(data[pos+27:pos+27+count])
            last_flags = data[pos+5]
            last_granule = struct.unpack_from('<Q', data, pos+6)[0]
            pos += length
        assert last_flags == 4 and last_granule == 80*960 + recorder.pre_skip
    print('PASS: idle recording starts paused, no idle/Discord-only growth, resumes same file, excludes inactive browser, preserves call silence, pauses on closed/stale tab, and writes only active duration.')


class FixtureVoice(main.BridgeVoiceClient):
    def __init__(self):
        self._reader = None
        self._ssrc_to_id = {}
        self._id_to_ssrc = {}
        self._event_listeners = {}
        self._connection = SimpleNamespace(
            mode='aead_xchacha20_poly1305_rtpsize', secret_key=bytes(32),
            add_socket_listener=Mock(), remove_socket_listener=Mock(),
        )
        self.channel = SimpleNamespace(guild=SimpleNamespace(get_member=lambda user_id: None))
        self.client = SimpleNamespace(get_user=lambda user_id: None, dispatch=Mock())

    def is_connected(self):
        return True

    def _get_id_from_ssrc(self, ssrc):
        return self._ssrc_to_id.get(ssrc)


def test_reader_restart_does_not_stop_new_reader():
    main.install_voice_key_sync()
    voice = FixtureVoice()
    manager = SimpleNamespace(router=main.AudioRouter())
    entered, release = threading.Event(), threading.Event()
    readers = []
    with patch.object(UDPKeepAlive, 'start'), patch.object(UDPKeepAlive, 'stop'):
        old = AudioReader(main.DiscordInputSink(manager), voice)
        readers.append(old)

        def blocked_router():
            entered.set()
            assert release.wait(3), 'Fixture release timed out'

        old.packet_router._do_run = blocked_router
        voice._reader = old
        old.start()
        try:
            assert entered.wait(2), 'Old router did not start'
            voice.stop_listening()
            voice.listen(main.DiscordInputSink(manager))
            new = voice._reader
            readers.append(new)
            assert new is not old and new.is_listening()
            release.set()
            old.packet_router.join(2)
            assert not old.packet_router.is_alive()
            assert voice._reader is new and new.is_listening(), (
                'The old PacketRouter finally stopped the newly installed receiver'
            )
        finally:
            release.set()
            voice.stop_listening()
            for reader in readers:
                reader.stop()
                reader.speaking_timer.stop()
                reader.speaking_timer.speaking_timer_event.set()
                for worker in (reader.packet_router, reader.event_router, reader.speaking_timer):
                    if worker.ident is not None:
                        worker.join(2)
                        assert not worker.is_alive(), worker.name
            deadline = time.monotonic() + 2
            while any(thread.name.startswith('audioreader-stopper-') for thread in threading.enumerate()):
                assert time.monotonic() < deadline, 'SDK stopper threads did not finish'
                time.sleep(.01)
    print('PASS: a delayed old SDK router cannot stop the replacement voice receiver.')


def test_udp_keepalive_is_interruptible():
    sent = threading.Event()
    sends = []

    def sendto(packet, target):
        sends.append((packet, target))
        sent.set()

    voice = SimpleNamespace(
        wait_until_connected=lambda: True, is_connected=lambda: True,
        _connection=SimpleNamespace(socket=SimpleNamespace(sendto=sendto),
                                    endpoint_ip='127.0.0.1', voice_port=1),
    )
    keepalive = UDPKeepAlive(voice)
    # A bounded accelerated interval exercises the real SDK run loop without IO.
    keepalive.delay = .05
    keepalive.start()
    try:
        assert sent.wait(1)
        time.sleep(.12)
        assert len(sends) >= 2, 'Keepalive interval is interpreted in milliseconds'
        keepalive.stop()
        keepalive.join(.1)
        assert not keepalive.is_alive(), 'Stopping the receiver must interrupt keepalive sleep'
        assert UDPKeepAlive.delay <= 5, 'SDK delay=5000 is passed to time.sleep as seconds'
    finally:
        keepalive.stop()
        keepalive.join(1)
    print('PASS: UDP keepalives use seconds and stop promptly without lingering threads.')


def test_retired_event_router_error_does_not_stop_new_reader():
    main.install_voice_key_sync()
    voice = FixtureVoice()
    manager = SimpleNamespace(router=main.AudioRouter())
    entered, release = threading.Event(), threading.Event()
    readers = []
    with patch.object(UDPKeepAlive, 'start'), patch.object(UDPKeepAlive, 'stop'), \
            patch('discord.ext.voice_recv.router.log.exception'):
        old = AudioReader(main.DiscordInputSink(manager), voice)
        readers.append(old)

        def failing_event_router():
            entered.set()
            assert release.wait(3), 'Fixture release timed out'
            raise RuntimeError('Retired event fixture')

        old.event_router._do_run = failing_event_router
        voice._reader = old
        old.start()
        try:
            assert entered.wait(2)
            voice.stop_listening()
            voice.listen(main.DiscordInputSink(manager))
            new = voice._reader
            readers.append(new)
            release.set()
            old.event_router.join(2)
            assert not old.event_router.is_alive()
            assert isinstance(old.error, RuntimeError)
            assert voice._reader is new and new.is_listening(), (
                'The retired event router error stopped the replacement receiver'
            )
        finally:
            release.set()
            voice.stop_listening()
            for reader in readers:
                reader.stop()
                reader.speaking_timer.stop()
                reader.speaking_timer.speaking_timer_event.set()
                for worker in (reader.packet_router, reader.event_router, reader.speaking_timer):
                    if worker.ident is not None:
                        worker.join(2)
                        assert not worker.is_alive(), worker.name
    print('PASS: errors in a retired SDK event router cannot terminate its replacement receiver.')


def test_active_event_router_error_stops_current_reader():
    main.install_voice_key_sync()
    voice = FixtureVoice()
    manager = SimpleNamespace(router=main.AudioRouter())
    original = AudioReader.__init__
    readers = []

    def initialized(reader, *args, **kwargs):
        original(reader, *args, **kwargs)
        readers.append(reader)
        reader.event_router._do_run = Mock(side_effect=RuntimeError('Current event fixture'))

    with patch.object(UDPKeepAlive, 'start'), patch.object(UDPKeepAlive, 'stop'), \
            patch.object(AudioReader, '__init__', initialized), \
            patch('discord.ext.voice_recv.router.log.exception'):
        voice.listen(main.DiscordInputSink(manager))
        reader = readers[0]
        try:
            reader.event_router.join(2)
            assert isinstance(reader.error, RuntimeError)
            assert not voice.is_listening(), 'An active reader error must still stop reception'
            assert not reader.active, 'A startup error must not leave an orphan active reader'
        finally:
            voice.stop_listening()
            reader.stop()
            reader.speaking_timer.stop()
            for worker in (reader.packet_router, reader.event_router, reader.speaking_timer):
                worker.join(2)
                assert not worker.is_alive(), worker.name
    print('PASS: an active event router failure still stops and cleans up its current receiver.')


def test_speaking_timer_stop_before_start():
    main.install_voice_key_sync()
    voice = SimpleNamespace()
    timer = SpeakingTimer(SimpleNamespace(voice_client=voice))
    timer.stop()
    timer.notify()
    timer.start()
    try:
        timer.join(.5)
        assert not timer.is_alive(), 'Stopping before the initial wait must not lose its wake'
    finally:
        timer._end_thread.set()
        timer.speaking_timer_event.set()
        timer.join(1)
    print('PASS: a speaking timer stopped before its first wait cannot become an orphan thread.')


async def test_member_disconnect_before_receiver_start():
    from discord.ext.voice_recv.gateway import hook
    from discord.gateway import DiscordVoiceWebSocket
    main.install_voice_key_sync()
    voice = FixtureVoice()
    voice._connection.voice_client = voice
    websocket = DiscordVoiceWebSocket.__new__(DiscordVoiceWebSocket)
    websocket._connection = voice._connection
    voice._add_ssrc(101, 42)
    await hook(websocket, {'op': 13, 'd': {'user_id': '101'}})
    assert 101 not in voice._id_to_ssrc and 42 not in voice._ssrc_to_id
    assert not voice.is_listening()
    # RTP allows SSRC zero; disconnect must clean it up too.
    voice._add_ssrc(101, 0)
    await hook(websocket, {'op': 13, 'd': {'user_id': '101'}})
    assert 101 not in voice._id_to_ssrc and 0 not in voice._ssrc_to_id
    print('PASS: SDK member-disconnect events before receiver initialization safely remove SSRC mappings, including zero.')


async def test_dead_gateway_poller_is_not_voice_ready():
    runner = asyncio.create_task(asyncio.sleep(0))
    await runner
    voice = SimpleNamespace(
        is_connected=lambda: True,
        _connection=SimpleNamespace(
            ws=SimpleNamespace(socket=SimpleNamespace(closed=False)), _runner=runner,
        ),
    )
    assert not main.voice_transport_ready(voice), 'A terminated gateway poller must not appear healthy forever'
    voice._connection._runner = asyncio.create_task(asyncio.sleep(.1))
    try:
        assert main.voice_transport_ready(voice), 'A running gateway poller must remain ready'
    finally:
        voice._connection._runner.cancel()
        await asyncio.gather(voice._connection._runner, return_exceptions=True)
    print('PASS: a dead SDK gateway poller is eligible for recovery even if its socket still appears open.')


async def test_dave_authorized_transition_passthrough():
    from discord.voice_state import VoiceConnectionState
    from discord.ext.voice_recv import rtp
    import struct

    # The pinned discord.py SDK explicitly allows a bounded legacy transition
    # window when upgrading to DAVE. Its per-user gate remains authoritative.
    session = Mock()
    session.can_passthrough.return_value = False
    session.set_passthrough_mode.side_effect = (
        lambda enabled, expiry: setattr(session.can_passthrough, 'return_value', enabled)
    )
    session.decrypt.side_effect = lambda user_id, media_type, payload: payload
    connection = SimpleNamespace(
        dave_protocol_version=0, dave_downgraded=True,
        dave_pending_transitions={1: 1}, dave_session=session,
    )
    await VoiceConnectionState._execute_transition(connection, 1)
    session.set_passthrough_mode.assert_called_once_with(True, 10)
    voice = SimpleNamespace(_connection=connection, _get_id_from_ssrc=lambda ssrc: 101)
    decoder = SimpleNamespace(sink=SimpleNamespace(voice_client=voice), ssrc=42, set_user_id=Mock())
    packet = rtp.decode_rtp(struct.pack('!BBHII', 0x80, 120, 1, 960, 42) + rtp.OPUS_SILENCE)
    packet.decrypted_data = rtp.OPUS_SILENCE
    assert main._decrypt_for_decoder(decoder, packet), (
        'A legitimate SDK-authorized DAVE transition packet was rejected'
    )
    session.can_passthrough.return_value = False
    assert not main._decrypt_for_decoder(decoder, packet), 'Unauthorized plaintext must remain rejected'
    print('PASS: SDK-authorized DAVE upgrade passthrough is accepted; unauthorized plaintext is rejected.')


async def test_main_gateway_outage_recovery():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
        manager.running = True
        manager.stop = AsyncMock()
        bot = main.create_bot(manager)
        ready_gateway(bot)
        bot._connection.user = SimpleNamespace(id=99)
        retry_pacer = main.PanelEditPacer(991)
        retry_pacer.network_failures = 2
        retry_pacer.network_until = 999999
        retry_pacer.blocked_until = 777
        main.PanelEditPacer.channels[(99, 991)] = retry_pacer
        settings = main.AdminSettings()
        settings.bot(1, 1).update(voice_channel_id=2, empty_voice_protection=True)
        bot.fleet = SimpleNamespace(settings=settings, admin_panels={})
        bot.bridge_guild_id = 1
        guild = SimpleNamespace(id=1, me=SimpleNamespace(voice=None), voice_client=None)
        permissions = SimpleNamespace(view_channel=True, connect=True, speak=True, deafen_members=False)
        class Channel:
            id=2; name='Recovered main gateway'; members=[]
            def permissions_for(self, member):
                return permissions
            async def connect(self, **kwargs):
                voice = SimpleNamespace(guild=guild, channel=self, is_connected=lambda:True)
                guild.voice_client = voice
                bot._connection._voice_clients[1] = voice
                return voice
        channel = Channel()
        channel.connect = AsyncMock(side_effect=channel.connect)
        guild.get_channel = lambda channel_id:channel if channel_id == 2 else None
        bot._connection._guilds[1] = guild
        def cleanup():
            guild.voice_client = None
            bot._connection._voice_clients.clear()
        stale = SimpleNamespace(is_connected=lambda:False, disconnect=AsyncMock(), cleanup=Mock(side_effect=cleanup))
        guild.voice_client = stale
        bot._connection._voice_clients[1] = stale
        bot.refresh_speakers = AsyncMock()
        bot.ensure_voice_audio = Mock()
        manager.disconnect_partner = AsyncMock()
        for leg in manager.legs:
            leg.auto_search = True
            leg.started_at = 1
        try:
            with patch.object(main.discord, 'VoiceChannel', Channel):
                # Closing transport is detected before the asynchronous disconnect event arrives.
                bot.ws.socket._writer = SimpleNamespace(transport=SimpleNamespace(is_closing=lambda:True))
                assert not main.discord_gateway_ready(bot)
                await bot.restore_voice(force_voice=stale)
                stale.disconnect.assert_not_awaited()
                channel.connect.assert_not_awaited()
                bot.ws.socket._writer.transport.is_closing = lambda:False
                bot.authorized_speakers = frozenset({7})
                manager.router.members[7] = main.FrameBuffer()
                await bot.on_disconnect()
                assert bot.gateway_disconnected and not bot.authorized_speakers and not manager.router.members
                bot.voice_failures = 3
                bot.voice_retry_at = 999999
                for _ in range(3):
                    await bot.restore_voice()
                    await bot.enforce_empty_voice_protection(1)
                assert bot.voice_failures == 3 and manager.running
                stale.disconnect.assert_not_awaited()
                channel.connect.assert_not_awaited()
                manager.disconnect_partner.assert_not_awaited()
                assert all(leg.auto_search for leg in manager.legs), 'Stale empty membership must not end calls during an outage'
                await bot.on_resumed()
                assert not bot.gateway_disconnected and bot.voice_retry_at == 999999
                assert not retry_pacer.network_until and retry_pacer.blocked_until == 777
                await bot.restore_voice()
                assert channel.connect.await_count == 1 and stale.disconnect.await_count == 1
                await bot.restore_voice()
                assert channel.connect.await_count == 1
                assert not bot.voice_reconnecting and not bot.voice_failures
                manager.stop.assert_not_awaited()
        finally:
            main.PanelEditPacer.channels.pop((99, 991), None)
            bot._connection._voice_clients.clear()
            bot._connection._guilds.clear()
            manager.running = False
            await bot.close()
    print('PASS: a main gateway outage or closing transport cannot trigger voice handshakes or empty-channel actions; RESUMED enables one recovery without closing browser/audio resources.')


async def test_protection_retry_and_attention():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
        manager.running = True
        bot = main.BridgeBot(manager)
        settings = main.AdminSettings()
        settings.bot(1, 1)['empty_voice_protection'] = True
        bot.fleet = SimpleNamespace(settings=settings)
        voice = SimpleNamespace(guild=SimpleNamespace(id=1), channel=SimpleNamespace(members=[]), is_connected=lambda:True)
        bot._connection._voice_clients[1] = voice
        async def end_call(index):
            if index == 1:
                raise main.BrowserClickUnavailable('Blocked by another window')
            manager.legs[index].started_at = None
            manager.legs[index].state = 'Ожидание звонка'
        manager.disconnect_partner = AsyncMock(side_effect=end_call)
        try:
            # Enabling auto on a CAPTCHA/idle page is stopped without trying an end-call button.
            manager.legs[0].state = 'Пройдите капчу'
            manager.legs[0].auto_search = True
            manager.legs[1].state = 'Ожидание звонка'
            await bot.enforce_empty_voice_protection()
            manager.disconnect_partner.assert_not_awaited()
            assert not manager.legs[0].auto_search
            for leg in manager.legs:
                leg.state = 'В разговоре'
                leg.started_at = 1
            with patch.object(main.time, 'monotonic', return_value=100):
                await bot.enforce_empty_voice_protection()
            assert manager.disconnect_partner.await_count == 2 and bot.protection_stop_pending
            with patch.object(main.time, 'monotonic', return_value=104):
                await bot.enforce_empty_voice_protection()
            assert manager.disconnect_partner.await_count == 2
            with patch.object(main.time, 'monotonic', return_value=105):
                await bot.enforce_empty_voice_protection()
            assert manager.disconnect_partner.await_count == 3
            assert manager.disconnect_partner.await_args.args == (1,), 'A finished partner must not be disconnected repeatedly'
            assert bot.protection_retries[1][1] == 115
            manager.legs[1].state = 'Пройдите капчу'
            manager.legs[1].error = 'Пройдите капчу'
            with patch.object(main.time, 'monotonic', return_value=115):
                await bot.enforce_empty_voice_protection()
            assert manager.disconnect_partner.await_count == 3 and not bot.protection_stop_pending
            assert not bot.protection_retries
        finally:
            bot._connection._voice_clients.clear()
            manager.running = False
            await bot.close()
    print('PASS: empty-voice protection leaves idle/CAPTCHA pages alone, retries only the failed active partner with backoff, and clears obsolete attempts.')


async def test_panel_lost_acknowledgement():
    bot = SimpleNamespace(slot=1, stopping=False, gateway_disconnected=False)
    fleet = SimpleNamespace(entries=[(bot, '')], admin_panels={})
    with patch.object(main.AdminPanel, 'update_options'):
        panels = [main.ControlPanel(bot, 1), main.AdminPanel(fleet, 1)]
    clock = [100.0]
    async def sleep(delay):
        clock[0] += delay
    try:
        for panel in panels:
            remote = {}
            lose_ack = [False]
            async def edit(**kwargs):
                if 'embed' in kwargs:
                    remote['title'] = kwargs['embed'].title
                if lose_ack[0]:
                    lose_ack[0] = False
                    raise main.aiohttp.ClientOSError(10054, 'Lost response after server commit')
            panel.embed = AsyncMock(return_value=main.discord.Embed(title='Idle'))
            panel.message = SimpleNamespace(id=2, channel=SimpleNamespace(id=902), author=SimpleNamespace(id=990),
                                            edit=AsyncMock(side_effect=edit))
            pacer = main.PanelEditPacer(902)
            with patch.object(main.time, 'monotonic', side_effect=lambda:clock[0]), \
                    patch.object(main.asyncio, 'sleep', side_effect=sleep), \
                    patch.object(main.PanelEditPacer, 'for_message', return_value=pacer), \
                    patch.object(main.AdminPanel, 'update_options'):
                await panel.refresh()
                assert remote['title'] == 'Idle'
                panel.embed.return_value = main.discord.Embed(title='Searching')
                lose_ack[0] = True
                await panel.refresh()
                assert pacer.network_failures == 1 and remote['title'] == 'Searching'
                panel.embed.return_value = main.discord.Embed(title='Idle')
                await panel.refresh()
                assert remote['title'] == 'Idle', 'Lost acknowledgements must not leave stale remote state after a local reversion'
                assert not pacer.network_failures and panel.message.edit.await_count == 3
                await panel.refresh()
                assert panel.message.edit.await_count == 3
    finally:
        for panel in panels:
            panel.stop()
    print('PASS: public/admin panels resend the latest full state after a lost edit acknowledgement, including a reversion to the previously cached state, without duplicate successful updates.')


async def test_panel_network_outage():
    bot = SimpleNamespace(slot=1, stopping=False, gateway_disconnected=True)
    fleet = SimpleNamespace(entries=[(bot, '')], admin_panels={})
    with patch.object(main.AdminPanel, 'update_options'):
        panels = [main.ControlPanel(bot, 1), main.AdminPanel(fleet, 1)]
    clock = [100.0]
    async def sleep(delay):
        clock[0] += delay
    try:
        for panel in panels:
            panel.embed = AsyncMock(return_value=main.discord.Embed(title='First state'))
            panel.message = SimpleNamespace(id=1, channel=SimpleNamespace(id=901), author=SimpleNamespace(id=990),
                                            edit=AsyncMock(side_effect=[main.aiohttp.ClientConnectionResetError('Network down'), None]))
            pacer = main.PanelEditPacer(901)
            with patch.object(main.time, 'monotonic', side_effect=lambda:clock[0]), \
                    patch.object(main.asyncio, 'sleep', side_effect=sleep), \
                    patch.object(main.PanelEditPacer, 'for_message', return_value=pacer), \
                    patch.object(main.AdminPanel, 'update_options'):
                bot.gateway_disconnected = True
                await panel.refresh()
                panel.message.edit.assert_not_awaited()
                panel.embed.assert_not_awaited()
                bot.gateway_disconnected = False
                await panel.refresh()
                assert pacer.network_failures == 1 and pacer.network_until == clock[0] + 5
                assert not pacer.applied, 'Failed edits must not mark a state delivered'
                assert panel.message is not None and not panel.is_finished()
                panel.embed.return_value = main.discord.Embed(title='Latest state')
                await panel.refresh()
                assert panel.message.edit.await_count == 2 and not pacer.network_failures
                assert panel.message.edit.await_args.kwargs['embed'].title == 'Latest state'
                assert clock[0] >= 105
                await panel.refresh()
                assert panel.message.edit.await_count == 2, 'Unchanged recovered state must not be resent'
    finally:
        for panel in panels:
            panel.stop()
    import logging, socket
    reconnect_filter = main.VoiceReconnectLogFilter()
    error = socket.gaierror(11002, 'getaddrinfo failed')
    with patch.object(main.time, 'monotonic', return_value=100):
        for index in range(2):
            record = logging.LogRecord('discord.client', logging.ERROR, 'qa', 1,
                                       'Attempting a reconnect in %.2fs', (7.5,), (type(error), error, None))
            assert reconnect_filter.filter(record) == (index == 0)
            if index == 0:
                assert 'DNS' in record.getMessage() and not record.exc_info and record.levelno == logging.WARNING
    error = RuntimeError('Unexpected SDK bug')
    record = logging.LogRecord('discord.client', logging.ERROR, 'qa', 1,
                               'Attempting a reconnect in %.2fs', (7.5,), (type(error), error, None))
    assert reconnect_filter.filter(record) and record.exc_info
    print('PASS: public/admin panels pause during gateway outage; network failures back off without losing their messages, latest state is sent once; DNS failures stay visible and unexpected SDK bugs keep diagnostics.')


def test_windows_audio_session_readiness():
    choice = main.BrowserChoice('Firefox 5', 'qa-firefox.exe', (11, 22))
    devices = [{'Type': 'Application', 'Device State': 'Inactive', 'Process ID': '22'}]
    def query(pid, flow, role):
        if pid == 22:
            raise RuntimeError('QA: active child policy failure')
        return 'parent-route'
    policy = SimpleNamespace(get=query, close=lambda: None)
    with patch.object(main, 'find_browsers', return_value=[choice]), patch.object(main, 'AudioPolicy', return_value=policy):
        routes = main.WindowsAudioRoutes((choice,))
        routes.assigned = [dict(path=choice.path, pid=pid, direction=flow, role=role, new='parent-route', old=None)
                           for pid in choice.pids for flow in ('Render', 'Capture') for role in range(3)]
        with patch.object(routes, 'cached_devices', return_value=devices):
            assert routes.browser_pids(choice.path, policy, devices) == [22]
            assert not routes.is_assigned(0), 'A failing real audio process must not be replaced by its parent'
        manager = main.BridgeManager((choice,))
        manager.routes = routes
        with patch.object(main, 'AudioPolicy', return_value=policy), patch.object(routes, 'cached_devices', return_value=devices):
            assert manager.browser_ready(choice), 'Readiness must use the same real audio PID as assignment'
        policy.get = Mock(side_effect=RuntimeError('No audio session yet'))
        try:
            routes.browser_pids(choice.path, policy, [])
            raise AssertionError('A browser without an audio session cannot be routed yet')
        except main.BrowserAudioPending:
            pass
    with patch.object(main, 'find_browsers', return_value=[]):
        try:
            routes.browser_pids(choice.path, policy, [])
            raise AssertionError('A closed browser cannot be pending')
        except main.BrowserAudioPending:
            raise
        except RuntimeError as exc:
            assert 'Откройте его окно' in str(exc)
    print('PASS: silent Firefox audio sessions retain their actual PID; failed child policy queries cannot silently route a parent; a live browser awaiting its first audio session is distinct from a closed window.')


def test_windows_console_quickedit():
    import ctypes
    modes = {-10: 0x40 | 0x20 | 0x1 | 0x2 | 0x4, -11: 1, -12: 1}
    def get_mode(handle, output):
        output._obj.value = modes[handle]
        return 1
    def set_mode(handle, value):
        modes[handle] = value
        return 1
    kernel = SimpleNamespace(GetStdHandle=Mock(side_effect=lambda value: value),
                             GetConsoleMode=Mock(side_effect=get_mode), SetConsoleMode=Mock(side_effect=set_mode))
    stdout, stderr = Mock(), Mock()
    stdout.isatty.return_value = stderr.isatty.return_value = True
    with patch.object(main, 'IS_LINUX', False), patch.object(main.ctypes, 'windll', SimpleNamespace(kernel32=kernel), create=True), \
            patch.object(main.sys, 'stdout', stdout), patch.object(main.sys, 'stderr', stderr):
        main.configure_console()
        assert isinstance(main.sys.stdout, main.ColoredConsole)
    assert modes[-10] & 0x80 and not modes[-10] & 0x40
    assert modes[-10] & 0x7 == 0x7, 'Enter, echo and Ctrl+C must keep working'
    assert modes[-11] & 4 and modes[-12] & 4
    print('PASS: CMD QuickEdit cannot pause bot output; Enter, echo, Ctrl+C and status colours remain enabled.')


def test_audio_scheduling_priority():
    calls, observed = [], []
    priorities = {}
    def set_priority(kind, tid, value):
        priorities[tid] = value
        calls.append((kind, tid, value))
    def work():
        with main.AudioThreadPriority() as priority:
            observed.append(priority.details.copy())
    with patch.object(main, 'IS_LINUX', True), patch.object(main.os, 'PRIO_PROCESS', 0, create=True), \
            patch.object(main.os, 'getpriority', side_effect=lambda kind, tid: priorities.get(tid, -10), create=True), \
            patch.object(main.os, 'setpriority', side_effect=set_priority, create=True):
        thread = threading.Thread(target=work)
        thread.start(); thread.join(2)
    assert not thread.is_alive() and observed == [dict(enabled=True, backend='nice', value=-12)]
    assert [value[2] for value in calls] == [-12, -10] and calls[0][1] == thread.native_id
    observed.clear()
    with patch.object(main, 'IS_LINUX', True), patch.object(main.os, 'PRIO_PROCESS', 0, create=True), \
            patch.object(main.os, 'getpriority', return_value=0, create=True), \
            patch.object(main.os, 'setpriority', side_effect=PermissionError('fixture'), create=True):
        thread = threading.Thread(target=work)
        thread.start(); thread.join(2)
    assert not thread.is_alive() and observed == [dict(enabled=False, reason='PermissionError')]
    avrt = SimpleNamespace(AvSetMmThreadCharacteristicsW=Mock(return_value=42),
        AvSetMmThreadPriority=Mock(return_value=1), AvRevertMmThreadCharacteristics=Mock(return_value=1))
    kernel = SimpleNamespace(GetCurrentProcess=Mock(return_value=7), SetPriorityClass=Mock(return_value=1))
    observed.clear()
    with patch.object(main, 'IS_LINUX', False), patch.object(main.os, 'name', 'nt'), \
            patch.object(main.ctypes, 'WinDLL', side_effect=lambda name, **kwargs: avrt if name == 'avrt' else kernel, create=True):
        main.configure_audio_priority()
        thread = threading.Thread(target=work)
        thread.start(); thread.join(2)
    kernel.SetPriorityClass.assert_called_once_with(7, 0x80)
    avrt.AvSetMmThreadPriority.assert_called_once_with(42, 1)
    avrt.AvRevertMmThreadCharacteristics.assert_called_once_with(42)
    assert observed == [dict(enabled=True, backend='MMCSS', task='Audio', priority='high')]
    print('PASS: Linux audio worker uses its native TID at nice=-12 then restores it; Windows requests actual HIGH process class and MMCSS Audio/HIGH with same-thread cleanup.')


async def test_slow_native_driver_nonblocking():
    import os, threading
    loop_thread = threading.get_ident()
    entered = threading.Event()
    release = threading.Event()
    calls = []
    def driver_call(name, *args):
        assert threading.get_ident() != loop_thread, f'{name} blocked the Discord event loop'
        calls.append(name)
        if name == 'VBVMR_Login':
            entered.set()
            assert release.wait(3), 'Fixture event loop did not continue during login'
        if name == 'VBVMR_GetVoicemeeterType':
            args[0]._obj.value = 2
        if name == 'VBVMR_AudioCallbackStart':
            mixer.last_frame = main.time.monotonic()
        return 0
    dll = SimpleNamespace(**{name: Mock(side_effect=lambda *args, name=name: driver_call(name, *args)) for name in (
        'VBVMR_SetParameterFloat', 'VBVMR_SetParameterStringW', 'VBVMR_GetVoicemeeterType',
        'VBVMR_AudioCallbackRegister', 'VBVMR_AudioCallbackStart', 'VBVMR_Login', 'VBVMR_IsParametersDirty')})
    original_sleep = asyncio.sleep
    async def quick_sleep(_):
        await original_sleep(0)
    with tempfile.TemporaryDirectory() as directory:
        tools = Path(directory) / 'VB' / 'Voicemeeter'
        tools.mkdir(parents=True)
        for name in ('VoicemeeterRemote64.dll', 'voicemeeterpro_x64.exe'):
            (tools / name).touch()
        mixer = main.SystemMixer()
        with patch.dict(os.environ, {'ProgramFiles(x86)': directory}), patch.object(main.ctypes, 'WinDLL', return_value=dll), \
                patch.object(main.subprocess, 'run', return_value=SimpleNamespace(stdout='')), \
                patch.object(main.subprocess, 'Popen', return_value=SimpleNamespace(poll=lambda: None)), \
                patch.object(main.asyncio, 'sleep', side_effect=quick_sleep):
            task = asyncio.create_task(mixer.start())
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                for _ in range(5):
                    await original_sleep(.01)  # Heartbeat/UI tasks remain runnable during driver login.
                assert not task.done()
                release.set()
                await asyncio.wait_for(task, 3)
                assert mixer.registered and mixer.last_frame and 'VBVMR_AudioCallbackStart' in calls
            finally:
                release.set()
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                mixer.stop_audio_worker()
    print('PASS: slow Voicemeeter login, endpoint configuration, registration and callback start all run outside the Discord loop; heartbeat/UI tasks continue while the driver is blocked.')


async def test_native_driver_cancel_cleanup():
    import os, threading
    entered, release = threading.Event(), threading.Event()
    def login():
        entered.set()
        assert release.wait(3)
        return 0
    dll = SimpleNamespace(**{name: Mock(return_value=0) for name in (
        'VBVMR_SetParameterFloat', 'VBVMR_SetParameterStringW', 'VBVMR_GetVoicemeeterType',
        'VBVMR_AudioCallbackRegister')})
    dll.VBVMR_Login = login
    def close():
        assert release.is_set(), 'Driver cleanup raced a native call still in progress'
        assert threading.get_ident() != loop_thread
    loop_thread = threading.get_ident()
    with tempfile.TemporaryDirectory() as directory:
        tools = Path(directory) / 'VB' / 'Voicemeeter'
        tools.mkdir(parents=True)
        for name in ('VoicemeeterRemote64.dll', 'voicemeeterpro_x64.exe'):
            (tools / name).touch()
        mixer = main.SystemMixer()
        with patch.dict(os.environ, {'ProgramFiles(x86)': directory}), patch.object(main.ctypes, 'WinDLL', return_value=dll), \
                patch.object(main.subprocess, 'run', return_value=SimpleNamespace(stdout='')), \
                patch.object(main.subprocess, 'Popen') as launch, patch.object(mixer, 'close', side_effect=close) as cleanup:
            task = asyncio.create_task(mixer.start())
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                task.cancel()
                await asyncio.sleep(.02)
                assert not task.done() and not cleanup.called
                release.set()
                result = await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 2)
                assert isinstance(result[0], asyncio.CancelledError)
                cleanup.assert_called_once()
                launch.assert_not_called()
            finally:
                release.set()
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    print('PASS: cancelled mixer startup waits for the outstanding native driver call before one cleanup, keeps cancellation intact and opens no mixer process.')


async def test_pending_browser_audio_retries():
    import threading
    manager = main.BridgeManager((main.BrowserChoice('Firefox 5', 'qa-five.exe'),))
    manager.running = manager.audio_ready = True
    manager.audio_healthy = lambda: True
    pending = True
    entered, release = threading.Event(), threading.Event()
    assigned = []
    def ready(choice):
        return True
    def assign(indices):
        if pending:
            raise main.BrowserAudioPending('Waiting for the first browser stream')
        assert threading.get_ident() != loop_thread
        entered.set()
        assert release.wait(3), 'Browser routing blocked the Discord loop'
        assigned.extend(indices)
    manager.browser_ready = ready
    manager.routes.assign = assign
    manager.routes.is_assigned = lambda index: index in assigned
    loop_thread = threading.get_ident()
    original_sleep = asyncio.sleep
    sleep_count = 0
    async def retry_sleep(_):
        nonlocal pending, sleep_count
        sleep_count += 1
        if sleep_count == 1:
            assert not manager.routed[0] and not manager.legs[0].audio_error
            pending = False
        else:
            manager.running = False
        await original_sleep(0)
    with patch.object(main.asyncio, 'sleep', side_effect=retry_sleep), patch('builtins.print') as output:
        worker = asyncio.create_task(manager._route_audio())
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            for _ in range(3):
                await original_sleep(.01)
            assert not worker.done()
            release.set()
            await asyncio.wait_for(worker, 2)
        finally:
            release.set()
            if not worker.done():
                worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
    assert manager.routed[0] and not manager.legs[0].audio_error and assigned == [0]
    assert len(output.call_args_list) == 1 and output.call_args.args[0].startswith('[OK]')
    print('PASS: a pending Windows audio session retries quietly and connects once it becomes available; a slow route assignment leaves heartbeat tasks runnable.')


async def test_audio_clock_executor_isolation():
    import threading
    from concurrent.futures import ThreadPoolExecutor
    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    entered, release = threading.Event(), threading.Event()
    def slow_inventory():
        entered.set()
        assert release.wait(3)
    manager = main.BridgeManager(())
    manager.running = manager.audio_ready = True
    pcm = np.full(main.SAMPLES, 1000, dtype='<i2').tobytes()
    manager.mixer = SimpleNamespace(received=deque([(0, pcm)]), outputs=[main.SampleQueue(), main.SampleQueue()])
    tick = manager._audio_tick
    def one_frame():
        assert threading.get_ident() != loop_thread
        tick()
        manager.running = False
    manager._audio_tick = one_frame
    executor = ThreadPoolExecutor(max_workers=1)
    loop.set_default_executor(executor)
    inventory = loop.run_in_executor(None, slow_inventory)
    try:
        for _ in range(100):
            if entered.is_set():
                break
            await asyncio.sleep(.005)
        assert entered.is_set()
        await asyncio.wait_for(manager._pump(), 1)
        assert not inventory.done(), 'Fixture inventory must still occupy the default worker'
        assert not np.any(manager.mixer.outputs[0].take(main.SAMPLES)), 'A partner must not receive its own voice'
        heard = manager.mixer.outputs[1].take(main.SAMPLES)
        assert np.all(heard > .01), 'The opposite partner must receive audio despite a blocked process inventory'
        assert any(manager.router.read_monitor()), 'Discord must receive the same partner audio'
    finally:
        release.set()
        await inventory
    print('PASS: audio mixing/partner forwarding/Discord monitor continue on their own worker while the entire process-inventory executor is blocked; no self-echo or event-loop DSP work.')


def test_windows_audio_policy_versions():
    import ctypes, uuid
    for supported in (main.AudioPolicy.INTERFACE_IDS[0], main.AudioPolicy.INTERFACE_IDS[1], None):
        attempts = []
        def create_string(value, size, output):
            output._obj.value = 42
            return 0
        def activate(name, guid, output):
            interface = str(uuid.UUID(bytes_le=bytes(guid)))
            attempts.append(interface)
            if interface == supported:
                output._obj.value = 123
                return 0
            return -2147467262  # E_NOINTERFACE
        api = SimpleNamespace(RoInitialize=Mock(return_value=0), RoUninitialize=Mock(),
                              WindowsCreateString=Mock(side_effect=create_string), WindowsGetStringRawBuffer=Mock(),
                              WindowsDeleteString=Mock(), RoGetActivationFactory=Mock(side_effect=activate))
        release = Mock(return_value=0)
        with patch.object(ctypes, 'WinDLL', return_value=api, create=True), patch.object(main.AudioPolicy, 'method', return_value=release):
            if supported is None:
                try:
                    main.AudioPolicy()
                    raise AssertionError('Unsupported interfaces must not report success')
                except RuntimeError as exc:
                    assert '0x80004002' in str(exc) and 'виртуального кабеля' in str(exc)
                release.assert_not_called()
            else:
                policy = main.AudioPolicy()
                assert policy.interface_id == supported and policy.pointer.value == 123
                policy.close(); policy.close()
                release.assert_called_once()
            api.RoUninitialize.assert_called_once()
            api.WindowsDeleteString.assert_called_once()
            assert attempts == list(main.AudioPolicy.INTERFACE_IDS[:1 if supported == main.AudioPolicy.INTERFACE_IDS[0] else 2])
    print('PASS: Windows 10 downlevel and Windows 11 audio interfaces use verified identical vtables; fallback works, unsupported HRESULT stays visible, COM handles are released once.')


async def test_slow_firefox_startup():
    clock = [0.0]
    async def sleep(delay):
        clock[0] += delay
    async def bounded(awaitable, timeout):
        assert 0 < timeout <= 90
        return await awaitable
    session = SimpleNamespace(ws_connect=AsyncMock(side_effect=[main.aiohttp.ClientConnectionError('Starting')] * 100 + [SimpleNamespace(closed=False)]))
    process = SimpleNamespace(poll=Mock(return_value=None))
    with patch.object(main.asyncio, 'get_running_loop', return_value=SimpleNamespace(time=lambda:clock[0])), \
            patch.object(main.asyncio, 'sleep', side_effect=sleep), patch.object(main.asyncio, 'wait_for', side_effect=bounded):
        websocket = await main.connect_firefox(session, process, 1234, 'QA slow Firefox')
        assert not websocket.closed and clock[0] == 50 and session.ws_connect.await_count == 101
        process.poll.return_value = 0
        session.ws_connect.side_effect = None
        session.ws_connect.return_value = websocket
        assert await main.connect_firefox(session, process, 1234, 'QA launcher handoff') is websocket
        process.poll.return_value = None
        page = SimpleNamespace(command=AsyncMock(side_effect=[{'contexts': []}] * 40 + [{'contexts': [{'context':'qa-window', 'url':'chrome://browser/content/browser.xhtml'}]}]))
        assert await main.wait_firefox_context(page, chrome=True) == 'qa-window'
        assert clock[0] == 70
        process.poll.return_value = 1
        before = session.ws_connect.await_count
        try:
            await main.connect_firefox(session, process, 1234, 'QA exited Firefox')
            raise AssertionError('An exited process must not be retried for three minutes')
        except RuntimeError as exc:
            assert 'код 1' in str(exc)
        assert session.ws_connect.await_count == before
        process.poll.return_value = None
        session.ws_connect.side_effect = main.aiohttp.ClientConnectionError('Starting')
        start = clock[0]
        try:
            await main.connect_firefox(session, process, 1234, 'QA bounded Firefox', timeout=2)
            raise AssertionError('Browser startup must remain bounded')
        except RuntimeError as exc:
            assert '2 секунд' in str(exc)
        assert clock[0] == start + 2
    session.ws_connect = AsyncMock(side_effect=asyncio.CancelledError)
    try:
        await main.connect_firefox(session, process, 1234, 'QA cancelled Firefox')
        raise AssertionError('Cancellation must propagate')
    except asyncio.CancelledError:
        pass
    print('PASS: slow Firefox handshake after 50 seconds and late window after 20 seconds succeed; exited processes fail promptly; startup timeout and cancellation remain bounded.')


async def test_audio_before_firefox():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
        manager.mixer.start = AsyncMock(side_effect=RuntimeError('QA audio unavailable'))
        manager.mixer.close = Mock()
        manager.routes.restore = Mock()
        if main.IS_LINUX:
            manager.mixer.prepare = AsyncMock()
        with patch.object(main.subprocess, 'Popen') as launch:
            try:
                await manager.start()
                raise AssertionError('No browser should launch with failed audio preparation')
            except RuntimeError as exc:
                assert str(exc) == 'QA audio unavailable'
            launch.assert_not_called()
        assert not manager.running and not manager.pages and not manager.owned_browsers
        manager.mixer.start.assert_awaited_once()
        manager.mixer.close.assert_called_once()
    print('PASS: native Firefox waits for virtual audio before any browser process; failed audio preparation cleans up without opening windows or reporting readiness.')


async def test_missing_firefox_startup_tab():
    clock = [100.0]
    original_sleep = asyncio.sleep
    async def sleep(delay):
        clock[0] += delay
        await original_sleep(0)
    for mode in ('existing', 'create', 'lost_ack', 'failed', 'cancelled', 'no_window'):
        calls, contexts = [], []
        if mode == 'existing':
            contexts = [{'context': 'original-tab', 'url': 'about:blank'}]
        async def command(method, params):
            calls.append((method, params))
            if method == 'browsingContext.getTree':
                return {'contexts': list(contexts)}
            assert method == 'browsingContext.create' and params == {'type': 'tab'}
            if mode == 'cancelled':
                raise asyncio.CancelledError
            if mode != 'failed':
                contexts.append({'context': 'created-tab', 'url': 'about:blank'})
            if mode in ('failed', 'lost_ack'):
                raise RuntimeError('No creation acknowledgement')
            return {'context': 'created-tab'}
        page = SimpleNamespace(command=command, chrome_context_id=None if mode == 'no_window' else 'browser-window')
        with patch.object(main.time, 'monotonic', side_effect=lambda: clock[0]), patch.object(main.asyncio, 'sleep', new=sleep):
            try:
                result = await main.wait_firefox_context(page, timeout=18, create_missing=True)
                assert mode in ('existing', 'create', 'lost_ack')
                assert result == ('original-tab' if mode == 'existing' else 'created-tab')
            except RuntimeError:
                assert mode in ('failed', 'no_window')
            except asyncio.CancelledError:
                assert mode == 'cancelled'
        assert sum(method == 'browsingContext.create' for method, _ in calls) == (0 if mode in ('existing', 'no_window') else 1)
    print('PASS: confirmed Firefox window without tabs creates one blank startup tab, preserves existing tabs, tolerates lost acknowledgements, never repeats creation, and honours timeout/cancellation.')


def test_windows_installers():
    import os, subprocess, shutil
    if os.name != 'nt':
        print('SKIP: Windows batch execution requires Windows.')
        return
    compiler = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319' / 'csc.exe'
    if not compiler.is_file():
        raise AssertionError('Windows batch fixture needs the .NET Framework compiler')
    # Compile an isolated interpreter stub. No package/driver installation or real .env access.
    source = r'''
using System;
using System.IO;
using System.Reflection;
class Stub {
  static int Main(string[] args) {
    string root = Environment.GetEnvironmentVariable("NEKTO_QA_ROOT");
    string command = string.Join(" ", args);
    File.AppendAllText(Path.Combine(root,"calls.log"), command + Environment.NewLine);
    string executable = Assembly.GetExecutingAssembly().Location;
    string target = Path.Combine(root,".venv","Scripts","python.exe");
    if(command.Contains("-m venv")) {
      Directory.CreateDirectory(Path.GetDirectoryName(target));
      File.Copy(executable,target,true);
    }
    if(command.Contains("-c ") && executable == target && File.Exists(Path.Combine(root,".venv","bad-abi"))) return 1;
    return 0;
  }
}
'''
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        code = base / 'stub.cs'
        code.write_text(source, encoding='utf-8')
        binary = base / 'py.exe'
        result = subprocess.run([str(compiler), '/nologo', '/target:exe', '/out:' + str(binary), str(code)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stdout + result.stderr
        for scenario in ('new', 'copied', 'healthy'):
            root = base / scenario
            root.mkdir()
            for name in ('setup.bat', 'start.bat'):
                shutil.copy2(main.ROOT / name, root / name)
            (root / '.env').write_text('DISCORD_TOKEN=qa-placeholder\n', encoding='utf-8')
            (root / 'profiles').mkdir()
            (root / 'profiles' / 'keep').write_text('saved data', encoding='utf-8')
            if scenario != 'new':
                scripts = root / '.venv' / 'Scripts'
                scripts.mkdir(parents=True)
                shutil.copy2(binary, scripts / 'python.exe')
                if scenario == 'copied':
                    (root / '.venv' / 'bad-abi').write_text('cp314 copied into cp313', encoding='utf-8')
            env = dict(os.environ, NEKTO_QA_ROOT=str(root), PATH=str(base) + os.pathsep + os.environ['PATH'])
            entry = 'start.bat' if scenario == 'copied' else 'setup.bat'
            result = subprocess.run([os.environ['COMSPEC'], '/d', '/c', entry], cwd=root, env=env, input='\n', capture_output=True, text=True, timeout=30)
            assert result.returncode == 0, result.stdout + result.stderr
            calls = (root / 'calls.log').read_text()
            assert '-m pip check' in calls and 'main.py --install-audio' in calls
            backups = list(root.glob('.venv-backup-*'))
            assert len(backups) == (1 if scenario == 'copied' else 0)
            if backups:
                assert (backups[0] / 'bad-abi').is_file()
            assert (root / '.env').read_text() == 'DISCORD_TOKEN=qa-placeholder\n'
            assert (root / 'profiles' / 'keep').read_text() == 'saved data'
            result = subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'start.bat'], cwd=root, env=env, input='\n', capture_output=True, text=True, timeout=30)
            assert result.returncode == 0, result.stdout + result.stderr
            assert (root / 'calls.log').read_text().splitlines()[-1] == 'main.py'
    print('PASS: actual CMD setup/start execution creates a fresh environment, preserves a healthy environment, backs up incompatible copied ABI, leaves tokens/profiles intact, and launches the bot after dependency checks.')


if __name__=='__main__':
    test_discord_outgoing_jitter()
    test_call_boundary_discards_old_audio()
    sys.stdout.reconfigure(encoding='utf-8')
    test_filter()
    test_quiet_notification_and_backlog()
    test_single_voicemeeter_clock_pipeline()
    test_single_bot_mixer_selection()
    test_live_audio_backlog()
    test_matrix_worker_backlog()
    test_matrix_threaded_pipeline()
    test_mix_headroom()
    test_decoder_gap_recovery()
    test_routes()
    test_partial_restore()
    test_route_checks_coalesced()
    test_quiet_packets()
    test_transport_keys()
    test_transport_control_packets()
    test_transport_first_rotation_and_threads()
    test_recording()
    test_matrix_packets()
    asyncio.run(test_matrix_clock())
    asyncio.run(test_empty_voice_protection())
    test_mixer_probe_isolation()
    asyncio.run(test_multi_mixer())
    asyncio.run(test_responsive_panel())
    asyncio.run(test_panel_rate_limits())
    asyncio.run(test_panel_header_budget())
    asyncio.run(test_rate_limit_relay())
    asyncio.run(test_panel_http_guard())
    asyncio.run(test_firefox_poll_recovery())
    asyncio.run(test_firefox_context_repair())
    asyncio.run(test_auto_feedback())
    asyncio.run(test_static_admin_recording())
    asyncio.run(test_independent_status_workers())
    test_status_notification_coalescing()
    test_silent_filter_work()
    asyncio.run(test_short_panel_messages())
    asyncio.run(test_panel_loop_recovery())
    asyncio.run(test_role_refresh_http_failure())
    asyncio.run(test_panel())
    asyncio.run(test_call_timer_and_preferences())
    asyncio.run(test_recording_call_pause())
    asyncio.run(test_voice_access())
    asyncio.run(test_voice_access_notice_daily())
    asyncio.run(test_voice_handshake_diagnostic())
    asyncio.run(test_fleet_single_bot_failure_does_not_stop_others())
    asyncio.run(test_voice_restore_retry())
    asyncio.run(test_voice_sdk_recovery())
    asyncio.run(test_persistent_voice_crypto_recovery())
    asyncio.run(test_matrix_warmup())
    asyncio.run(test_ready_initialization())
    asyncio.run(test_bot_shutdown_idempotency())
    asyncio.run(test_recovery())
    asyncio.run(test_deleted_panel())
    asyncio.run(test_voice_player_recovery())
    asyncio.run(test_voice_audio_rebind_after_reconnect())
    asyncio.run(test_voice_watchdog_while_roles_stalled())
    asyncio.run(test_admin_configuration())
    asyncio.run(test_admin_publication())
    asyncio.run(test_recording_notification_failure())
    asyncio.run(test_cancel_recording_start())
    asyncio.run(test_recording_restart())
    asyncio.run(test_mixer_lifecycle_nonblocking())
    asyncio.run(test_firefox_shutdown_routes())
    asyncio.run(test_restart_modes())
    asyncio.run(test_settings_timeout())
    asyncio.run(test_system_mixer_failure_cleanup())
    test_system_mixer_terminate_wait()
    asyncio.run(test_mixer_pair_flags())
    test_audio_route_endpoint_rotation()
    asyncio.run(test_panel_restore_transient_http())
    asyncio.run(test_speaker_refresh_stale_results())
    asyncio.run(test_stopped_panel_refresh())
    asyncio.run(test_error_relay_network_recovery())
    asyncio.run(test_error_relay_deleted_channel())
    asyncio.run(test_error_relay_controller())
    asyncio.run(test_settings_interaction_acknowledgement())
    asyncio.run(test_closed_worker_reconnect())
    asyncio.run(test_deleted_public_panel_saved_state())
    asyncio.run(test_partial_public_restore_retry())
    test_reader_restart_does_not_stop_new_reader()
    test_udp_keepalive_is_interruptible()
    test_retired_event_router_error_does_not_stop_new_reader()
    test_active_event_router_error_stops_current_reader()
    test_speaking_timer_stop_before_start()
    asyncio.run(test_member_disconnect_before_receiver_start())
    asyncio.run(test_dead_gateway_poller_is_not_voice_ready())
    asyncio.run(test_dave_authorized_transition_passthrough())
    asyncio.run(test_main_gateway_outage_recovery())
    asyncio.run(test_protection_retry_and_attention())
    asyncio.run(test_panel_lost_acknowledgement())
    asyncio.run(test_panel_network_outage())
    test_windows_audio_policy_versions()
    test_windows_audio_session_readiness()
    test_windows_console_quickedit()
    test_audio_scheduling_priority()
    asyncio.run(test_slow_native_driver_nonblocking())
    asyncio.run(test_native_driver_cancel_cleanup())
    asyncio.run(test_pending_browser_audio_retries())
    asyncio.run(test_audio_clock_executor_isolation())
    asyncio.run(test_slow_firefox_startup())
    asyncio.run(test_audio_before_firefox())
    asyncio.run(test_missing_firefox_startup_tab())
    test_windows_installers()
