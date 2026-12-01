import asyncio
from collections import deque
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import main
from system_audio_bridge import ProjectAudioBridge, SystemAudioBridge, filter_audio, filter_health


def pcm(value):
    return np.clip(np.rint(value),-32768,32767).astype('<i2').tobytes()


def variants():
    reference = main.NotificationFilter.load().reference
    results = []
    for gain,offset in [(1,0),(-1,0),(.002,0),(-.002,0),(.6,700),(-.6,700)]:
        signal = np.concatenate((np.zeros(997),reference*gain,np.zeros(14000)))+offset
        sound_filter = main.NotificationFilter.load()
        output = np.frombuffer(b''.join(sound_filter.process(pcm(signal[index:index+960]))
                                       for index in range(0,len(signal),960)),dtype='<i2')
        assert sound_filter.detected==1,(gain,offset)
        assert not np.any(output[997:min(len(output),997+len(reference)+4800)])
        results.append(dict(gain=gain,dc_offset=offset,detected=1,residual_peak=0))
    rng = np.random.default_rng(42)
    for signal in [rng.normal(0,2000,120000),np.sin(2*np.pi*437*np.arange(120000)/48000)*5000+900]:
        sound_filter = main.NotificationFilter.load()
        output = np.frombuffer(b''.join(sound_filter.process(pcm(signal[index:index+960]))
                                       for index in range(0,len(signal),960)),dtype='<i2')
        assert sound_filter.detected==0
        assert np.array_equal(output,np.frombuffer(pcm(signal[:len(output)]),dtype='<i2'))
    print('PASS: known notification removed at normal/quiet gain, either polarity and DC offset; unrelated noise and tone remain sample-identical after the existing lookahead.')
    return results


def resampled_notifications():
    reference = main.NotificationFilter.load().reference
    for ratio in (.97, .98, 1.02, 1.03):
        sound_filter = main.NotificationFilter.load()
        signal = np.concatenate((np.zeros(997), np.interp(np.arange(0, len(reference), ratio),
            np.arange(len(reference)), reference) * .6, np.zeros(14000)))
        voice = np.sin(2 * np.pi * 437 * np.arange(len(signal)) / 48000) * 80
        output = np.frombuffer(b''.join(sound_filter.process(pcm((signal + voice)[index:index+960]))
            for index in range(0, len(signal), 960)), dtype='<i2')
        end = 997 + int(np.ceil(len(reference) / ratio))
        assert sound_filter.detected == 1, ratio
        assert not np.any(output[997:min(len(output), end)]), ratio
    print('PASS: resampled notifications at 97-103 percent speed are suppressed with overlapping quiet speech, without extending the 80 ms lookahead.')


def damaged_notification_onset():
    reference = main.NotificationFilter.load().reference.copy()
    reference[:1920] = np.random.default_rng(51).normal(0, 450, 1920)
    for frame_size in (240, 480, 960, 2880, 4800):
        sound_filter = main.NotificationFilter.load()
        signal = np.concatenate((np.zeros(997), reference, np.zeros(14000)))
        output = b''.join(sound_filter.process(pcm(signal[index:index + frame_size]))
                          for index in range(0, len(signal), frame_size))
        assert sound_filter.detected == 1 and output and not any(output), frame_size
    print('PASS: the second segment detects a damaged notification onset across capture frame sizes.')


def notification_crosses_call_boundary():
    choice = main.BrowserChoice('QA', 'chrome.exe')
    with patch.object(main, 'IS_LINUX', False):
        bridge = main.NativeFirefoxBridgeManager((choice, choice))
    bridge.running = bridge.audio_ready = True
    bridge.routed[:] = [True, True]
    bridge.router = main.AudioRouter()
    bridge.mixer = SimpleNamespace(received=deque(), outputs=[main.SampleQueue(), main.SampleQueue()])
    sound_filter = bridge.notification_filters[0]
    signal = np.concatenate((np.zeros(997), sound_filter.reference, np.zeros(14000)))
    boundary = 2880
    bridge.set_call_audio(0, False)
    for index in range(0, len(signal), 960):
        bridge.mixer.received.append((0, pcm(signal[index:index + 960])))
        if index + 960 == boundary:
            bridge.set_call_audio(0, True)
        bridge._audio_tick()
        assert not np.any(bridge.mixer.outputs[1].take(960))
        assert not any(bridge.router.read_monitor())
    assert sound_filter.detected == 1
    voice = pcm(np.full(960, 2400))
    forwarded = monitored = False
    for _ in range(8):
        bridge.mixer.received.append((0, voice))
        bridge._audio_tick()
        forwarded |= bool(np.any(bridge.mixer.outputs[1].take(960)))
        monitored |= any(bridge.router.read_monitor())
    assert forwarded and monitored
    print('PASS: a notification split across the call boundary is suppressed without forwarding pre-call audio.')


async def project_bridge():
    mixer = SimpleNamespace(received=deque(),outputs=[main.SampleQueue(),main.SampleQueue()],enabled=[True,True],close=Mock())
    journal = SimpleNamespace(emit=Mock())
    with patch.object(main,'IS_LINUX',False),patch.object(main,'SystemMixer',return_value=mixer),patch.object(main,'MatrixMixer',return_value=mixer):
        bridge = ProjectAudioBridge(journal)
    bridge.running = bridge.audio_ready = True
    reference = bridge.notification_filters[0].reference
    signal = np.concatenate((np.zeros(997),reference*-.6,np.zeros(14000)))
    for start in range(0,len(signal),960):
        frame = np.pad(signal[start:start+960],(0,max(0,960-len(signal[start:start+960]))))
        mixer.received.append((0,pcm(frame)))
        bridge._audio_tick()
        assert not np.any(mixer.outputs[1].take(960))
        assert not any(bridge.read_monitor())
    assert bridge.notification_filters[0].detected==1
    assert filter_health(bridge)[0]['lookahead_ms']==80
    await bridge.stop()
    assert not len(bridge.notification_filters[0].pending)
    print('PASS: project audio bridge suppresses the notification before both partner forwarding and Discord monitoring; filtering resets on shutdown.')


def standalone_bridge():
    devices = [dict(name=f'Virtual {index}',hostapi=0,max_input_channels=2 if index<2 else 0,
                    max_output_channels=2 if index>=2 else 0) for index in range(4)]
    sd = SimpleNamespace(query_devices=lambda:devices,query_hostapis=lambda:[dict(name='QA')])
    spec = lambda index:dict(name=f'Virtual {index}',hostapi='QA')
    config = dict(confirm_virtual_devices=True,legs=[dict(capture=spec(0),playback=spec(2)),dict(capture=spec(1),playback=spec(3))])
    bridge = SystemAudioBridge(config,SimpleNamespace(emit=Mock(),exception=Mock()),sd=sd)
    bridge.running = True
    bridge.worker = threading.Thread(target=bridge._run,daemon=True)
    bridge.worker.start()
    signal = np.concatenate((np.zeros(997),bridge.notification_filters[0].reference*.6,np.zeros(14000)))
    try:
        for start in range(0,len(signal),960):
            frame = np.pad(signal[start:start+960],(0,max(0,960-len(signal[start:start+960]))))
            data = np.repeat((frame/32768).astype(np.float32)[:,None],2,axis=1)
            previous = bridge.health()['ticks']
            bridge.input_callback(0,data,960,None,False)
            deadline = time.monotonic()+2
            while bridge.health()['ticks']==previous:
                assert time.monotonic()<deadline
                time.sleep(.001)
            output = np.zeros((960,2),np.float32)
            bridge.output_callback(1,output,960,None,False)
            assert not np.any(output) and not any(bridge.read_monitor())
        assert bridge.notification_filters[0].detected==1
    finally:
        bridge.stop()
    assert not bridge.worker.is_alive()
    failing = SimpleNamespace(notification_filters=[SimpleNamespace(process=Mock(side_effect=RuntimeError('QA')))],journal=SimpleNamespace(emit=Mock()))
    assert filter_audio(failing,0,b'\x01\x00')==b'\x01\x00' and failing.notification_filters==[None]
    print('PASS: standalone virtual-device bridge filters before routing; no physical devices opened; a DSP failure preserves original audio and emits a diagnostic error.')


if __name__=='__main__':
    resampled_notifications()
    damaged_notification_onset()
    notification_crosses_call_boundary()
    result = dict(variants=variants(),lookahead_ms=80,source='local synthetic signal based on existing notification-reference.wav',
                  limitation='Unknown or substantially changed site sounds are not guaranteed to match; recognized windows may also mute overlapping speech.')
    asyncio.run(project_bridge())
    standalone_bridge()
    if '--output' in sys.argv:
        path = Path(sys.argv[sys.argv.index('--output')+1])
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
