"""Linux backend regressions; --audio-smoke tests real virtual devices on Debian."""
import asyncio
from collections import deque
import io
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
import linux_backend as linux
import numpy as np


def test_audio_server_recovery():
    refused = SimpleNamespace(returncode=1, stdout='', stderr='Connection failure: Connection refused')
    ready = SimpleNamespace(returncode=0, stdout='', stderr='')
    inventory = SimpleNamespace(returncode=0, stdout='[]', stderr='')
    with patch.dict(os.environ, {}, clear=True), patch.object(linux, '_audio_recovery_after', 0), \
         patch.object(linux.shutil, 'which', return_value='/usr/bin/pulseaudio'), \
         patch.object(linux.subprocess, 'run', side_effect=[refused, refused, ready, ready, inventory]) as run:
        assert linux.pulse('list', 'modules', json_output=True) == []
        assert sum(call.args[0][0] == 'pulseaudio' for call in run.call_args_list) == 1
    with patch.dict(os.environ, {'PULSE_SERVER':'unix:/tmp/custom-audio/native'}), \
         patch.object(linux.subprocess, 'run', return_value=refused) as run:
        try:
            linux.pulse('info')
            raise AssertionError('Custom server failure was hidden')
        except RuntimeError:
            pass
        assert run.call_count == 1
    with patch.object(linux.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['pactl'], 8)), \
         patch.object(linux, 'recover_user_audio') as recover:
        try:
            linux.pulse('load-module', 'module-null-sink')
            raise AssertionError('Unconfirmed mutation was replayed')
        except RuntimeError:
            pass
        recover.assert_not_called()
    print('PASS: refused default audio server is restarted and checked once; custom servers and unconfirmed commands are never replaced or replayed.')


class PulseFixture:
    def __init__(self):
        self.sinks = {'physical': 1}
        self.sources = {'physical-mic': 2}
        self.modules = {99: ('unrelated', (), None)}
        self.playback = []
        self.recording = []
        self.operations = []
        self.sequence = 100
        self.fail_at = None
        self.unrelated_module_arguments = ''

    def command(self, *args, json_output=False):
        self.operations.append(args)
        if args[0] == 'list':
            rows = {'sinks': self.sinks, 'sources': self.sources}
            if args[1] in rows:
                return [{'name': name, 'index': index} for name, index in rows[args[1]].items()]
            if args[1] == 'modules':
                assert not json_output
                return '\n\n'.join(
                    f'Module #{index}\n\tName: {value[1][1] if value[1] else "unrelated"}\n'
                    f'\tArgument: {" ".join(value[1][2:]) if value[1] else self.unrelated_module_arguments}\n'
                    '\tUsage counter: n/a\n\tProperties:\n\t\tmodule.description = "Fixture"'
                    for index, value in self.modules.items())
            return self.playback if args[1] == 'sink-inputs' else self.recording
        if args[0] == 'load-module':
            self.sequence += 1
            if self.sequence == self.fail_at:
                raise RuntimeError('QA module failure')
            options = dict(value.split('=', 1) for value in args[2:])
            name = options.get('sink_name') or options.get('source_name')
            target = self.sinks if args[1] == 'module-null-sink' else self.sources
            target[name] = self.sequence
            if target is self.sinks:
                self.sources[name + '.monitor'] = self.sequence + 1000
            self.modules[self.sequence] = (name, args, target)
            return str(self.sequence)
        if args[0] == 'unload-module':
            name, _, target = self.modules.pop(int(args[1]))
            if target is not None:
                target.pop(name, None)
                self.sources.pop(name + '.monitor', None)
            return ''
        if args[0].startswith('move-'):
            recording = args[0] == 'move-source-output'
            rows = self.recording if recording else self.playback
            target = self.sources if recording else self.sinks
            for row in rows:
                if row['index'] == int(args[1]):
                    row['source' if recording else 'sink'] = target[args[2]]
            return ''
        if args == ('info',):
            return 'PulseAudio (on PipeWire)'
        raise AssertionError(args)


def mixer(root=Path('.'), slot=1):
    return linux.LinuxMixer(root, slot, main.SampleQueue)


def test_devices_and_recovery():
    server = PulseFixture()
    bridge = mixer()
    with patch.object(linux, 'pulse', server.command):
        asyncio.run(bridge.prepare())
        assert bridge.devices_ready() and len(bridge.modules) == 6
        modules = tuple(bridge.modules)
        bridge.close()
        asyncio.run(bridge.prepare())
        assert tuple(bridge.modules) == modules, 'Recovery must retain sinks so Firefox cannot fall back to speakers'
        env = bridge.environment(1)
        assert env['PULSE_SINK'] == bridge.channels[1][0] and env['PULSE_SOURCE'] == bridge.sources[1]
        bridge.close(final=True)
        assert server.modules.keys() == {99} and server.sinks == {'physical': 1}
        assert server.sources == {'physical-mic': 2}
        assert not any('default' in operation[0] for operation in server.operations)
    print('PASS: six private modules, startup environment, recovery without speaker fallback and owned-only cleanup.')


def test_failed_device_creation():
    server = PulseFixture()
    server.fail_at = 104
    bridge = mixer()
    with patch.object(linux, 'pulse', server.command):
        try:
            asyncio.run(bridge.prepare())
        except RuntimeError as exc:
            assert str(exc) == 'QA module failure'
        else:
            raise AssertionError('Partial failure was hidden')
        assert server.modules.keys() == {99} and not bridge.modules
        assert server.sinks == {'physical': 1} and server.sources == {'physical-mic': 2}
    print('PASS: failed channel creation rolls back only its own modules and preserves the original error.')


def test_pipewire_multiline_module_inventory():
    server = PulseFixture()
    server.unrelated_module_arguments = '{\n\tnode.description = "System module"\n}'
    bridge = mixer()
    with patch.object(linux, 'pulse', side_effect=server.command):
        assert linux.module_inventory()[99]['argument'] == server.unrelated_module_arguments
        asyncio.run(bridge.prepare())
        assert len(bridge.modules) == 6
        bridge.close(final=True)
    assert list(server.modules) == [99]
    assert ('list', 'short', 'modules') not in server.operations
    with patch.object(linux, 'pulse', return_value=''):
        assert linux.module_inventory() == {}
    print('PASS: multiline PipeWire module arguments preserve numeric IDs and startup/cleanup leave system modules intact.')


def test_stale_project_audio_cleanup():
    server = PulseFixture()
    bridge = mixer()
    old = f'kapi_{bridge.project}_987654321_1_1'
    active = f'kapi_{bridge.project}_{os.getpid()}_2_1'
    with patch.object(linux, 'pulse', side_effect=server.command):
        dead = int(server.command('load-module', 'module-null-sink', f'sink_name={old}_mic'))
        dead_source = int(server.command('load-module', 'module-remap-source', f'source_name={old}_source', f'master={old}_mic.monitor'))
        keep = int(server.command('load-module', 'module-null-sink', f'sink_name={active}_out'))
        live = int(server.command('load-module', 'module-null-sink', f'sink_name=kapi_{bridge.project}_987654320_3_1_out'))
        foreign = int(server.command('load-module', 'module-null-sink', 'sink_name=kapi_other_987654321_1_1_out'))
        wrong = int(server.command('load-module', 'module-remap-source', f'source_name={old}_source', 'master=physical-mic'))
        with patch.object(linux.Path, 'exists', autospec=True, side_effect=lambda path: path.name == '987654320'):
            bridge._remove_stale_modules()
    assert dead not in server.modules and dead_source not in server.modules
    assert set(server.modules) == {99, keep, live, foreign, wrong}
    print('PASS: abandoned project sinks/sources from a dead process are reclaimed; active owners, other projects, unrelated modules and mismatched remaps remain untouched.')


def test_reused_module_ids():
    server = PulseFixture()
    bridge = mixer()
    with patch.object(linux, 'pulse', server.command):
        asyncio.run(bridge.prepare())
        # A restarted audio daemon can reuse module IDs for somebody else's devices.
        server.modules[bridge.modules[-1]] = ('physical', (), None)
        bridge.close(final=True)
        assert len(server.modules) == 2 and 99 in server.modules
    print('PASS: reused module IDs after audio-daemon restart cannot unload unrelated devices.')


def test_routes():
    server = PulseFixture()
    bridge = mixer()
    choices = (main.BrowserChoice('A', '/a/firefox'), main.BrowserChoice('B', '/b/firefox'))
    routes = linux.LinuxAudioRoutes(choices)
    routes.mixer, routes.channels = bridge, bridge.channels
    process = SimpleNamespace(pid=100, poll=lambda: None)
    routes.register(choices[0], process)
    routes.register(choices[1], SimpleNamespace(pid=200, poll=lambda: None))
    server.playback = [{'index': index, 'sink': 1, 'properties': {'application.process.id': str(pid)}}
                       for index, pid in enumerate((100, 101, 200, 300), 1)]
    server.recording = [{'index': index, 'source': 2, 'properties': {'application.process.id': str(pid)}}
                        for index, pid in enumerate((101, 200, 300), 10)]
    with patch.object(linux, 'pulse', server.command), patch.object(linux, 'descendants', side_effect=lambda pid: {pid, pid + 1}):
        asyncio.run(bridge.prepare())
        assert not routes.is_assigned(0)
        routes.assign([0])
        assert routes.is_assigned(0) and not routes.is_assigned(1)
        assert routes.is_assigned(0, require_streams=True)
        assert server.playback[2]['sink'] == server.playback[3]['sink'] == 1
        assert server.recording[1]['source'] == server.recording[2]['source'] == 2
        routes.assign([1])
        assert routes.is_assigned(1)
        process.poll = lambda: 0
        assert not routes.browser_ready(choices[0])
        try:
            routes.is_assigned(0)
        except RuntimeError:
            pass
        else:
            raise AssertionError('A closed browser was marked ready')
        routes.restore()
    print('PASS: playback/microphone route only owned Firefox descendants; other bots/apps remain untouched; closed browser is rejected.')


def test_fleet_and_profiles():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)), patch.object(main, 'IS_LINUX', True), patch.object(linux, 'firefox_binary', return_value='/usr/lib/firefox-esr/firefox-esr'):
        entries = []
        profile_paths = set()
        for slot in (1, 2, 3):
            choices = main.private_firefox_copies(slot - 1)
            manager = main.NativeFirefoxBridgeManager(choices, separate_profiles=True, private=True)
            for choice in choices:
                assert Path(choice.path).read_text(encoding='utf-8').startswith('#!/bin/sh\nexec ')
                command = manager.browser_command(choice, 'about:blank')
                assert '-private-window' in command and '-no-remote' in command
                assert '--incognito' not in command and not any('user-data-dir' in arg for arg in command)
                profile_paths.add(command[command.index('-profile') + 1])
            entries.append((SimpleNamespace(slot=slot, primary=slot == 1, manager=manager), 'QA'))
        fleet = main.BotFleet(entries)
        channels = [row[0] for bot, _ in entries for row in bot.manager.mixer.channels]
        assert len(set(channels)) == len(profile_paths) == 6
        assert all(bot.manager.capacity_pool is None for bot, _ in entries)
        original = [bot.manager.mixer for bot, _ in entries]
        fleet.configure_native_audio()
        assert original == [bot.manager.mixer for bot, _ in entries]
        entries[0][0].manager.private = False
        assert '-private-window' not in entries[0][0].manager.browser_command(entries[0][0].manager.choices[0], 'about:blank')
    print('PASS: 3 bots have 6 distinct profiles/audio channels; repeated fleet setup preserves mixers; normal/private Firefox flags are correct.')


def test_duplex_and_bounded_latency():
    bridge = mixer()
    bridge.enabled[:] = [True, True]
    router = main.AudioRouter()
    frames = [(np.ones(960) * level).astype('<i2').tobytes() for level in (900, 2100, 600)]
    def callback():
        while bridge.received:
            index, pcm = bridge.received.popleft()
            router.feed_remote(index, pcm)
        for index, frame in enumerate(router.tick((True, True))):
            bridge.outputs[index].put(frame)
    bridge.set_audio_callback(callback)
    router.feed_discord(123, np.repeat(np.frombuffer(frames[2], dtype='<i2'), 2).astype('<i2').tobytes())
    bridge.received.extend([(0, frames[0]), (1, frames[1])])
    bridge.process_audio()
    actual = [bridge.playback[index].get_nowait() for index in (0, 1)]
    expected = [main.mix(frames[1], frames[2]), main.mix(frames[0], frames[2])]
    for output, value in zip(actual, expected):
        assert np.max(abs(np.frombuffer(output, dtype='<i2').astype(int) - np.frombuffer(value, dtype='<i2'))) <= 1
    bridge.set_audio_callback(None)
    for number in range(20):
        bridge.outputs[0].put(frames[0])
        bridge.process_audio()
    assert bridge.playback[0].qsize() == 6 and bridge.playback[1].qsize() == 6
    bridge.enabled[0] = False
    bridge.process_audio()
    values = [bridge.playback[0].get_nowait() for _ in range(6)]
    assert values[-1] == linux.SILENCE
    print('PASS: partners hear each other plus Discord without own-voice echo; PCM queues stay bounded and disabled channels send silence.')


def test_partial_pcm_reads_and_writes():
    bridge = mixer()
    bridge.enabled[:] = [True, True]
    expected = bytes(range(256)) * 15
    class Input:
        def __init__(self): self.position = 0
        def read(self, _):
            result = expected[self.position:self.position + 137]
            self.position += len(result)
            return result
    bridge._capture(0, SimpleNamespace(stdout=Input()))
    assert b''.join(frame for _, frame in bridge.received) == expected
    bridge.stopped.clear()
    result = bytearray()
    class Output:
        def write(self, value):
            size = min(127, len(value))
            result.extend(value[:size])
            if len(result) == len(linux.SILENCE): bridge.stopped.set()
            return size
    frame = expected[:1920]
    bridge.playback[0].put(frame)
    bridge._write(0, SimpleNamespace(stdin=Output()))
    assert bytes(result) == frame
    print('PASS: partial pipe reads/writes preserve every PCM byte; EOF stops reception instead of falsely reporting health.')


def test_playback_does_not_restore_discarded_frames():
    bridge = mixer()
    bridge.enabled[:] = [True, True]
    original = bridge.outputs[0]
    old = np.full(linux.SAMPLES, 0.5, dtype=np.float32)

    def take_during_switch(_):
        bridge.discard_call_playback()
        return old

    bridge.outputs[0] = Mock(take=Mock(side_effect=take_during_switch))
    bridge.process_audio()
    assert all(pending.empty() for pending in bridge.playback)

    bridge.outputs[0] = original
    original.put(np.full(linux.SAMPLES, 4096, dtype='<i2').tobytes())
    bridge.process_audio()
    fresh = np.frombuffer(bridge.playback[0].get_nowait(), dtype='<i2')
    assert np.all(fresh == 4095)
    print('PASS: a call switch during playback preparation drops stale audio and accepts the next frame.')


def test_preflight_errors():
    with patch.object(linux.os, 'geteuid', return_value=1000, create=True), patch.object(linux.shutil, 'which', return_value='/usr/bin/qa'), patch.object(linux, 'chrome_binary', return_value='/chrome'), patch.object(linux, 'firefox_binary', return_value='/firefox'), patch.object(linux, 'pulse', return_value='OK'), patch.object(linux.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='Google Chrome 142.0.0.0', stderr='')), patch.dict(os.environ, {'DISPLAY': ':0'}):
        assert linux.preflight() == '/chrome'
        with patch.object(linux.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='Mozilla Firefox 140.16.0esr', stderr='')):
            assert linux.preflight(browser='firefox') == '/firefox'
        with patch.object(linux.os, 'geteuid', return_value=0):
            assert linux.preflight() == '/chrome'
            with patch.dict(os.environ, {'DISPLAY': '', 'WAYLAND_DISPLAY': ''}):
                try:
                    linux.preflight()
                except RuntimeError as exc:
                    assert 'экран' in str(exc)
                else:
                    raise AssertionError('Root must still have a working desktop session')
        with patch.object(linux.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='Mozilla Firefox 128.0esr', stderr='')):
            try: linux.preflight(browser='firefox')
            except RuntimeError as exc: assert '140' in str(exc)
            else: raise AssertionError('Unsupported Firefox must not start')
        with patch.object(linux, 'pulse', side_effect=RuntimeError('Connection refused')) as pulse:
            assert linux.preflight(audio=False) == '/chrome'
            pulse.assert_not_called()
            try:
                linux.preflight()
            except RuntimeError as exc:
                assert str(exc) == 'Connection refused'
            else:
                raise AssertionError('Normal startup must still require working audio')
            pulse.assert_called_once_with('info')
    print('PASS: root and ordinary users pass valid Chrome checks; missing desktop and old Firefox still fail before opening windows.')
    print('PASS: browser-only setup works before audio startup; normal preflight still rejects an unavailable audio server.')


def test_ubuntu_setup_and_browser():
    with tempfile.TemporaryDirectory() as directory:
        executable = Path(directory) / 'chrome'
        executable.write_text('fixture', encoding='utf-8')
        executable.chmod(0o700)
        with patch.object(linux.shutil, 'which', return_value=str(executable)), patch.dict(os.environ, {'NEKTO_CHROME': ''}):
            assert linux.chrome_binary() == str(executable.resolve())
        with patch.object(linux, 'chrome_candidates', return_value=()), patch('browser_ipc.runtime_paths', return_value=(Path('node'), Path('package'))), patch.object(linux.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=str(executable), stderr='')), patch.dict(os.environ, {'NEKTO_CHROME': ''}):
            assert linux.chrome_binary() == str(executable.resolve())
        with patch.dict(os.environ, {'NEKTO_CHROME': '/nonexistent-kapi-fixture/chrome'}):
            try:
                linux.chrome_binary()
            except linux.BrowserConfigurationError:
                pass
            else:
                raise AssertionError('Missing explicit browser cannot silently switch to another one')
        with patch.object(linux.shutil, 'which', return_value=str(executable)), patch.dict(os.environ, {'NEKTO_CHROME': r'C:\OldWindows\chrome.exe'}):
            assert linux.chrome_binary() == str(executable.resolve())
        def incomplete_path(name):
            return str(Path(directory) / 'missing') if name == 'google-chrome' else str(executable)
        with patch.object(linux.shutil, 'which', side_effect=incomplete_path), patch.dict(os.environ, {'NEKTO_CHROME': ''}):
            assert linux.chrome_binary() == str(executable.resolve())
        with patch.object(main, 'IS_LINUX', True), patch.object(main, 'ROOT', Path(directory)), patch.object(linux, 'chrome_binary', return_value=str(executable)):
            choices = main.playwright_chrome_choices()
            assert choices[0].path != choices[1].path
            assert all(Path(c.path).read_text(encoding='utf-8').startswith('#!/bin/sh\nexec ') for c in choices)
    setup = (main.ROOT / 'setup.sh').read_bytes()
    start = (main.ROOT / 'start.sh').read_bytes()
    assert b'\r' not in setup + start
    assert b'managed_python=3.12' in setup and b'managed_python=3.14' in setup
    assert b'uv" python install "$managed_python"' in setup and b'--only-binary=:all:' in setup
    assert b'firefox-esr' not in setup and b'google-chrome-stable_current_amd64.deb' in setup
    assert b"audio_package='pipewire pipewire-pulse wireplumber'" in setup and b'--no-remove' in setup
    assert b'--profile=policy' in start and b'/etc/os-release' in setup and b'/etc/os-release' in start
    assert b'--check-browser-worker' in setup and b'linux-requirements.sha256' in start
    assert b'linux_backend.py --check-browser' in setup and b'linux_backend.py --check-browser' in start
    assert b'browser_status' in setup and b'browser_status' in start
    assert b'run_admin apt-get' in setup
    assert b'env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l "$@"' in setup
    assert b'sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l "$@"' in setup
    assert b'run_admin .venv-linux/bin/python -m playwright install-deps chromium' in setup
    assert b'hostnamectl' not in setup and b'systemctl restart' not in setup
    assert 'Запустите bash setup.sh от обычного'.encode('utf-8') not in setup
    assert b'--exit-idle-time=-1' in start
    assert b'sh ./start.sh --audio-smoke' in setup and b'systemctl --user start' not in setup
    assert b'xvfb xauth x11-utils' in setup
    assert b'--check-browser-launch' in setup and b'KAPITOSHKA_SELF_TEST' in setup
    assert b'KAPITOSHKA_XVFB_ACTIVE=1' in start and b'-nolisten tcp' in start
    if sys.platform.startswith('linux'):
        for name in ('setup.sh', 'start.sh'):
            subprocess.run(['sh', '-n', str(main.ROOT / name)], check=True)
    print('PASS: Ubuntu setup selects Resolute dependencies and Python 3.14 fallback, retains support for older releases, and verifies browser launchers and LF scripts.')


def test_private_audio_supervision():
    import shutil
    shell = shutil.which('sh')
    if not shell:
        git = shutil.which('git')
        if git:
            candidate = Path(git).resolve().parent.parent / 'usr' / 'bin' / 'sh.exe'
            if candidate.is_file():
                shell = str(candidate)
    if not shell:
        print('SKIP: private audio supervisor needs a POSIX shell.')
        return
    start = (main.ROOT / 'start.sh').read_text(encoding='utf-8')
    functions = start[start.index('audio_ready() {'):start.index('case "${1:-}" in')]
    simulation = '''
tick=0
births=0
stops=0
mktemp() { printf '%s\n' /tmp/test-audio-supervisor; }
rm() { :; }
start_audio_bus() { audio_bus_pid=111; }
start_audio_backend() {
    births=$((births + 1))
    if [ "$births" -eq 1 ]; then initial_server="$PULSE_SERVER"; fi
    [ "$PULSE_SERVER" = "$initial_server" ]
}
audio_processes_alive() { :; }
audio_ready() { [ "$births" -ge 2 ]; }
stop_audio_processes() { stops=$((stops + 1)); }
kill() { [ "$tick" -lt 4 ]; }
sleep() { tick=$((tick + 1)); }
private_audio pulseaudio true 3<&0
[ "$births" -eq 2 ]
[ "$stops" -eq 1 ]
'''
    result = subprocess.run([shell, '-se'], input=functions + simulation, encoding='utf-8',
                            capture_output=True, timeout=10)
    assert result.returncode == 0 and 'восстановлен' in result.stdout, result.stdout + result.stderr
    print('PASS: private audio restarts once after repeated refusals and keeps the bot PulseAudio endpoint.')


def test_package_restart_environment():
    if os.name != 'posix':
        print('SKIP: actual root/sudo package environment checks require a POSIX shell.')
        return
    setup = (main.ROOT / 'setup.sh').read_text(encoding='utf-8')
    helper = setup.split('run_admin() {\n', 1)[1].split('\n}\n', 1)[0]
    script = ('set -eu\nid() { printf "%s\\n" "$TEST_UID"; }\n'
              'sudo() { env -i PATH="$PATH" "$@"; }\n'
              'run_admin() {\n' + helper + '\n}\n')
    environment = dict(os.environ, DEBIAN_FRONTEND='dialog', NEEDRESTART_MODE='a')
    check = 'test "$DEBIAN_FRONTEND" = noninteractive && test "$NEEDRESTART_MODE" = l'
    for uid in ('0', '1000'):
        environment['TEST_UID'] = uid
        subprocess.run(['sh', '-c', script + "run_admin sh -c '" + check + "'\n"],
                       env=environment, check=True)
        result = subprocess.run(['sh', '-c', script + "run_admin sh -c 'exit 7'\n"], env=environment)
        assert result.returncode == 7
    print('PASS: package operations force noninteractive/list-only mode for root and sudo with a cleared environment; package failures keep their exit status.')


def test_display_detection():
    with patch.dict(os.environ, {'DISPLAY': '', 'WAYLAND_DISPLAY': '', 'XDG_RUNTIME_DIR': ''}):
        assert not linux.display_available()
    with patch.dict(os.environ, {'DISPLAY': ':1'}), patch.object(linux.shutil, 'which', return_value='/usr/bin/xdpyinfo'), patch.object(linux.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as check:
        assert linux.display_available()
        assert check.call_args.args[0] == ['/usr/bin/xdpyinfo', '-display', ':1']
        check.return_value.returncode = 1
        assert not linux.display_available()
        check.side_effect = subprocess.TimeoutExpired('xdpyinfo', 5)
        assert not linux.display_available()
    with patch.dict(os.environ, {'DISPLAY': ':99'}), patch.object(linux.shutil, 'which', return_value=None):
        assert not linux.display_available()
    with patch.dict(os.environ, {'DISPLAY': ':99', 'WAYLAND_DISPLAY': '/run/user/1000/wayland-0',
                                 'XDG_RUNTIME_DIR': '', 'KAPITOSHKA_OZONE_PLATFORM': 'wayland'}), \
            patch.object(linux.Path, 'is_socket', autospec=True, return_value=True) as socket, \
            patch.object(linux.subprocess, 'run') as x11:
        assert linux.display_available()
        assert socket.call_args.args == (Path('/run/user/1000/wayland-0'),)
        x11.assert_not_called()
        socket.return_value = False
        assert not linux.display_available()
    print('PASS: reachable VNC/X11 display is reused; missing, stale, unauthorized or hung display checks select the VPS virtual-screen path.')


def test_executable_permissions_and_priority():
    with tempfile.TemporaryDirectory() as directory:
        denied = Path(directory) / 'denied'
        bundled = Path(directory) / 'bundled'
        system = Path(directory) / 'system'
        for file in (denied, bundled, system):
            file.write_text('fixture', encoding='utf-8')
            file.chmod(0o700)
        def executable(path, mode):
            return str(path) != str(denied)
        with patch.dict(os.environ, {'NEKTO_CHROME': ''}), patch.object(linux.os, 'access', side_effect=executable), patch.object(linux, 'chrome_candidates', return_value=(str(denied), str(system))), patch('browser_ipc.runtime_paths') as runtime:
            assert linux.chrome_binary() == str(system.resolve())
            runtime.assert_not_called()
        with patch.dict(os.environ, {'NEKTO_CHROME': ''}), patch.object(linux.os, 'access', side_effect=executable), patch.object(linux, 'chrome_candidates', return_value=(str(denied),)), patch('browser_ipc.runtime_paths', return_value=(Path('node'), Path('package'))), patch.object(linux.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=str(bundled), stderr='')):
            assert linux.chrome_binary() == str(bundled.resolve())
        with patch.dict(os.environ, {'NEKTO_CHROME': str(denied) if sys.platform.startswith('linux') else '/denied-linux-fixture'}), patch.object(linux.os, 'access', side_effect=executable):
            try:
                linux.chrome_binary()
            except linux.BrowserConfigurationError:
                pass
            else:
                raise AssertionError('Non-executable explicit path must be rejected')
    print('PASS: executable permission is checked on every candidate; denied files cannot shadow an installed browser, bundled fallback is isolated from host Chrome.')


def test_route_inventory():
    server = PulseFixture()
    bridge = mixer()
    choices = (main.BrowserChoice('A', '/a/chrome'), main.BrowserChoice('B', '/b/chrome'))
    routes = linux.LinuxAudioRoutes(choices)
    routes.mixer, routes.channels = bridge, bridge.channels
    for number, choice in enumerate(choices):
        routes.register(choice, SimpleNamespace(pid=100 + number, poll=lambda: None))
    clock = [1.0]
    with patch.object(linux, 'pulse', server.command), patch.object(linux, 'descendants', side_effect=lambda pid: {pid}), patch.object(linux.time, 'monotonic', side_effect=lambda: clock[0]):
        asyncio.run(bridge.prepare())
        server.operations.clear()
        assert routes.is_assigned(0) and routes.is_assigned(1)
        assert not routes.is_assigned(0, require_streams=True)
        assert len(server.operations) == 4
        clock[0] += .3
        assert routes.is_assigned(0)
        assert len(server.operations) == 8
        server.operations.clear()
        routes.assign()
        assert not any(op[0].startswith('move-') for op in server.operations)
        shared = linux.LinuxAudioInventory()
        peer_routes = linux.LinuxAudioRoutes(choices)
        routes.shared_inventory = peer_routes.shared_inventory = shared
        server.operations.clear()
        assert routes._inventory() is peer_routes._inventory()
        assert len(server.operations) == 4
        clock[0] += 1
        with patch.object(linux, 'pulse', side_effect=linux.AudioServerUnavailable('Connection refused')) as unavailable:
            for routing in (routes, peer_routes):
                try:
                    routing._inventory()
                except linux.AudioServerUnavailable:
                    pass
                else:
                    raise AssertionError('A failed snapshot must not look healthy')
            unavailable.assert_called_once()
        bridge.close(final=True)
    print('PASS: both browser routes share four PulseAudio snapshots; cache expires in 250ms, correct streams are never moved again, physical devices remain untouched.')


def test_stalled_stream_and_cleanup():
    bridge = mixer()
    bridge.registered = True
    bridge.capture_times[:] = bridge.write_times[:] = [time.monotonic() - 4] * 2
    bridge.process_audio = Mock()
    bridge._clock()
    assert not bridge.registered and bridge.stopped.is_set() and bridge.error
    bridge.process_audio.assert_not_called()
    process = SimpleNamespace(poll=lambda: None, terminate=Mock(), kill=Mock(),
                              wait=Mock(side_effect=[subprocess.TimeoutExpired('pacat', 1), 0]),
                              stdin=Mock(), stdout=Mock())
    bridge.processes.append(process)
    bridge.close()
    process.terminate.assert_called_once()
    process.kill.assert_called_once()
    assert process.wait.call_count == 2 and not bridge.processes
    process.stdin.close.assert_called_once()
    process.stdout.close.assert_called_once()
    print('PASS: stalled data is unhealthy even with live processes; failed audio workers are terminated/reaped and pipes closed.')


def test_audio_clock_and_priority():
    bridge = mixer()
    bridge.capture_times[:] = bridge.write_times[:] = [time.monotonic()] * 2
    bridge.pending_ticks = 9
    bridge.capture_pending[:] = [9, 9]
    bridge.process_audio = Mock(side_effect=bridge.stopped.set)
    with patch.object(bridge.stopped, 'wait', side_effect=AssertionError('The PCM clock must not sleep after processing')):
        bridge._clock()
    assert bridge.process_audio.call_count == 1 and bridge.pending_ticks == 2
    assert bridge.skipped_ticks == 6 and bridge.max_lateness_ms == 160
    with patch.object(main, 'IS_LINUX', True), patch.object(main.os, 'PRIO_PROCESS', 0, create=True), \
            patch.object(main.os, 'getpriority', side_effect=[0, -10, 0], create=True), \
            patch.object(main.os, 'setpriority', create=True) as priority:
        main.configure_audio_priority()
        priority.assert_called_once_with(0, 0, -10)
        priority.side_effect = PermissionError('fixture')
        main.configure_audio_priority()
    bridge = mixer()
    process = SimpleNamespace(poll=lambda: None, stdin=Mock(), stdout=Mock())
    with patch.object(bridge, 'close'), patch.object(bridge, '_devices'), \
            patch.object(linux.subprocess, 'Popen', return_value=process) as spawn, patch.object(linux.threading, 'Thread'):
        bridge._start()
    assert spawn.call_count == 4
    assert all('--latency-msec=60' in call.args[0] and '--process-time-msec=20' in call.args[0] for call in spawn.call_args_list)
    print('PASS: overdue Linux PCM ticks stay bounded without added timer sleeps; Pulse buffers tolerate scheduler jitter and priority denial is nonfatal.')


def test_batched_capture_pacing():
    bridge = mixer()
    clock = [100.]
    bridge.capture_times[:] = bridge.write_times[:] = [clock[0]] * 2
    bridge.pending_ticks = 6
    bridge.capture_pending[:] = [6, 6]
    emitted = []
    def process():
        emitted.append(clock[0])
        if len(emitted) == 6:
            bridge.stopped.set()
    delays = iter([.012, 0, 0, 0, 0])
    def wait(timeout=None):
        clock[0] += timeout + next(delays, 0)
    bridge.process_audio = process
    with patch.object(linux.time, 'monotonic', side_effect=lambda: clock[0]), patch.object(bridge.clock_condition, 'wait', side_effect=wait):
        bridge._clock_loop()
    assert len(emitted) == 6
    assert emitted[-1] - emitted[0] >= .09, emitted
    assert min(np.diff(emitted)) >= .015 - 1e-9, emitted
    print('PASS: six captured frames arriving together are emitted at 20ms cadence instead of draining Discord voice in a burst.')


def test_capture_clock_continuity(order=(1, 0)):
    bridge = mixer()
    manager = main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2)
    manager.mixer = bridge
    manager.router = main.AudioRouter(jitter_frames=2)
    manager.running = manager.audio_ready = True
    bridge.enabled[:] = [True, True]
    bridge.capture_times[:] = bridge.write_times[:] = [time.monotonic()] * 2
    bridge.set_audio_callback(manager._audio_tick)
    pipes, outputs, threads = [], [bytearray(), bytearray()], []
    count = 72
    total = count + 8
    class Output:
        def __init__(self, index): self.index = index
        def write(self, data):
            outputs[self.index].extend(data)
            return len(data)
    try:
        for index in range(2):
            read_fd, write_fd = os.pipe()
            reader = os.fdopen(read_fd, 'rb', buffering=0)
            pipes.append((reader, write_fd))
            for target, process in ((bridge._capture, SimpleNamespace(stdout=reader)),
                                    (bridge._write, SimpleNamespace(stdin=Output(index)))):
                thread = threading.Thread(target=target, args=(index, process), daemon=True)
                threads.append(thread)
                thread.start()
        clock = threading.Thread(target=bridge._clock, daemon=True)
        threads.append(clock)
        clock.start()
        time.sleep(.03)
        assert bridge.audio_ticks == 0, 'No PCM received: the bridge must not manufacture clock ticks'
        def produce():
            offset = 0
            for batch in [6, 1, 5, 2, 4] * 4 + [2] * 4:
                for index in order:
                    payload = b''.join(np.full(960, (1000 + index * 4000 + frame * 10)
                        if frame < count else 0, dtype='<i2').tobytes() for frame in range(offset, offset + batch))
                    view = memoryview(payload)
                    while view:
                        view = view[os.write(pipes[index][1], view):]
                offset += batch
                deadline = time.monotonic() + 1
                while bridge.audio_ticks < offset and not bridge.stopped.is_set() and time.monotonic() < deadline:
                    time.sleep(.005)
                if bridge.audio_ticks < offset:
                    return
        producer = threading.Thread(target=produce, daemon=True)
        threads.append(producer)
        producer.start()
        time.sleep(.25)
        producer.join(4)
        assert not producer.is_alive()
        due = time.monotonic() + 2
        while min(len(value) for value in outputs) < total * 1920 and time.monotonic() < due:
            time.sleep(.005)
        assert not bridge.error, bridge.error
        assert bridge.audio_ticks == total and bridge.skipped_ticks == 0
        assert bridge.capture_frames == [total, total]
        for index, value in enumerate(outputs):
            frames = np.frombuffer(bytes(value), dtype='<i2').reshape(-1, 960)
            levels = frames.mean(axis=1)
            active = np.flatnonzero(levels > 100)
            assert len(active) == count, (index, len(active))
            assert np.all(np.diff(active) == 1), 'Silence was inserted inside continuous speech'
            expected = (1000 + (1 - index) * 4000 + np.arange(count) * 10) * .7 * 32767 / 32768
            assert np.max(abs(levels[active] - expected)) <= 2
        print(f'PASS: real pipe capture order {order}, Linux sample clock, production DSP/router and microphone writers preserve all 72 voice frames in both directions across 1-6-frame bursts; no inserted silence, missing syllables or self-echo.')
    finally:
        bridge.stopped.set()
        with bridge.clock_condition:
            bridge.clock_condition.notify_all()
        for reader, write_fd in pipes:
            os.close(write_fd)
        for thread in threads:
            thread.join(2)
        for reader, write_fd in pipes:
            reader.close()
        assert not any(thread.is_alive() for thread in threads)


def test_linux_burst_routing():
    router = main.AudioRouter(jitter_frames=2)
    frame = lambda level: np.full(960, level, dtype='<i2').tobytes()
    first = [frame(800 + index * 30) for index in range(6)]
    second = [frame(1800 + index * 30) for index in range(6)]
    discord = [frame(400 + index * 30) for index in range(6)]
    router.feed_remote(0, b''.join(first))
    router.feed_remote(1, b''.join(second))
    for value in discord:
        router.feed_discord(10, np.repeat(np.frombuffer(value, dtype='<i2'), 2).astype('<i2').tobytes())
    for index in range(6):
        left, right = router.tick()
        assert left == main.mix(second[index], discord[index])
        assert right == main.mix(first[index], discord[index])
    for index in range(6):
        expected = np.repeat(np.frombuffer(main.mix(first[index], second[index]), dtype='<i2'), 2).astype('<i2').tobytes()
        assert router.read_monitor() == expected, 'The Discord monitor dropped part of a valid burst'
    router.clear()
    assert not router.monitor and not router.members
    assert router.remote[0].prefill == router.remote[1].prefill == 2
    assert router.read_monitor() == bytes(3840)
    print('PASS: a six-frame Linux burst preserves both partners plus Discord in sequence, including the independent Discord monitor; clear retains jitter settings and emits silence.')


async def test_linux_startup_paths():
    import runpy
    suite = runpy.run_path(str(main.ROOT / 'tests' / 'native_firefox.py'))
    with patch.object(main, 'IS_LINUX', True):
        await suite['startup_lifecycle_check']()
        await suite['startup_lifecycle_check'](multi=True)
    print('PASS: actual Linux main branch covers existing startup and 4 voice bots with 11 browsers.')


async def test_terminal_and_locks():
    if not sys.platform.startswith('linux'):
        print('SKIP: actual POSIX terminal/signals/file-lock checks require Linux.')
        return
    with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'XDG_RUNTIME_DIR': directory}):
        lock, handle = linux.instance_lock('fake QA token', Path(directory))
        try:
            try: linux.instance_lock('fake QA token', Path(directory))
            except SystemExit: pass
            else: raise AssertionError('Duplicate token lock was accepted')
        finally:
            lock.CloseHandle(handle)
        second, handle = linux.instance_lock('fake QA token', Path(directory))
        second.CloseHandle(handle)
    read, write = os.pipe()
    try:
        with patch.object(sys, 'stdin', SimpleNamespace(fileno=lambda: read)):
            os.write(write, b'one\ntwo\n')
            assert await linux.terminal_input('') == 'one'
            assert await linux.terminal_input('') == 'two'
            task = asyncio.create_task(linux.terminal_input(''))
            await asyncio.sleep(.01)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            try: asyncio.get_running_loop()._selector.get_key(read)
            except KeyError: pass
            else: raise AssertionError('Cancelled input left a reader behind')
    finally:
        os.close(read); os.close(write)
    import signal
    saved = signal.getsignal(signal.SIGHUP)
    target = SimpleNamespace(cancel=Mock())
    shutdown = main.ConsoleShutdown(asyncio.get_running_loop(), target)
    try:
        os.kill(os.getpid(), signal.SIGHUP)
        for _ in range(100):
            if target.cancel.called: break
            await asyncio.sleep(.01)
        target.cancel.assert_called_once()
    finally:
        shutdown.close()
    assert signal.getsignal(signal.SIGHUP) == saved
    print('PASS: duplicate token locking/release, cancellable Enter and terminal-close signals work without orphan input threads.')


async def audio_smoke():
    linux.preflight(display=False)
    bridges, processes, threads = [], [], []
    stopped = threading.Event()
    buffers = [deque(maxlen=100) for _ in range(6)]
    try:
        for slot in range(1, 4):
            bridge = mixer(main.ROOT, slot)
            bridges.append(bridge)
            bridge.enabled[:] = [True, True]
            router = main.AudioRouter(jitter_frames=2)
            def callback(bridge=bridge, router=router):
                while bridge.received:
                    index, pcm = bridge.received.popleft()
                    router.feed_remote(index, pcm)
                for index, frame in enumerate(router.tick((True, True))):
                    bridge.outputs[index].put(frame)
            bridge.set_audio_callback(callback)
            await bridge.start()
            for index, source in enumerate(bridge.sources):
                process = subprocess.Popen(['parec', '--raw', '--format=s16le', '--rate=48000', '--channels=1',
                                            '--latency-msec=20', f'--device={source}'], stdout=subprocess.PIPE,
                                           stderr=subprocess.DEVNULL, bufsize=0)
                processes.append(process)
                target = buffers[(slot - 1) * 2 + index]
                def collect(process=process, target=target):
                    while not stopped.is_set():
                        data = process.stdout.read(1920)
                        if not data: return
                        target.append(data)
                thread = threading.Thread(target=collect, daemon=True)
                threads.append(thread)
                thread.start()
        await asyncio.sleep(.5)
        assert all(process.poll() is None for process in processes), 'Не запустилась проверка виртуальных микрофонов.'
        for number in range(6):
            for target in buffers: target.clear()
            rate = 340 + number * 170
            tone = (np.sin(2 * np.pi * rate * np.arange(24000) / 48000) * 6000).astype('<i2').tobytes()
            bridge = bridges[number // 2]
            process = subprocess.Popen(['pacat', '--raw', '--format=s16le', '--rate=48000', '--channels=1',
                                        '--latency-msec=20', f'--device={bridge.channels[number % 2][0]}'],
                                       stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            processes.append(process)
            await asyncio.to_thread(process.communicate, tone, timeout=5)
            if process.returncode:
                raise RuntimeError('Контрольный сигнал не передан виртуальному каналу.')
            other = number ^ 1
            due = time.monotonic() + 3
            while True:
                levels = []
                for target in buffers:
                    pcm = b''.join(tuple(target))
                    samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype='<i2').astype(float)
                    levels.append(float(np.sqrt(np.mean(samples * samples))) if samples.size else 0)
                if levels[other] > 100 or time.monotonic() >= due:
                    break
                await asyncio.sleep(.05)
            print(f'- Канал {number + 1}: RMS={[round(value, 1) for value in levels]}; '
                  f'capture={getattr(bridge, "capture_frames", None)}; ticks={getattr(bridge, "audio_ticks", None)}; '
                  f'pending={getattr(bridge, "pending_ticks", None)}; '
                  f'input_peak={getattr(bridge, "capture_peak", None)}; output_peak={getattr(bridge, "playback_peak", None)}; '
                  f'dropped={getattr(bridge, "playback_dropped", None)}; error={bridge.error!r}', flush=True)
            assert levels[other] > 100, f'Канал {number + 1}: звук не дошёл до микрофона собеседника.'
            assert all(level < max(10, levels[other] * .08) for index, level in enumerate(levels) if index != other), f'Канал {number + 1}: смешиваются независимые разговоры.'
            assert all(bridge.registered and not bridge.error for bridge in bridges)
            await asyncio.sleep(.2)
        print('PASS: REAL Debian audio: 6 channels/3 independent conversations transmit to the opposite microphone with no self-echo or cross-pair leakage.')
    finally:
        primary_error = sys.exc_info()[1]
        stopped.set()
        for process in processes:
            if process.poll() is None: process.terminate()
        for process in processes:
            try: process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(timeout=2)
        for thread in threads: thread.join(1)
        for process in processes:
            for stream in (process.stdin, process.stdout):
                if stream and not stream.closed: stream.close()
        results = await asyncio.gather(*(asyncio.to_thread(bridge.close, final=True) for bridge in bridges), return_exceptions=True)
        failures = [result for result in results if isinstance(result, BaseException)]
        for failure in failures:
            print(f'[WARNING] Очистка тестовых каналов: {type(failure).__name__}: {failure}', file=sys.stderr)
        if failures and primary_error is None:
            raise RuntimeError('Очистка тестовых аудиоканалов не завершена.') from failures[0]


async def browser_microphone_smoke():
    from aiohttp import web
    from playwright.async_api import async_playwright
    linux.preflight(display=False)
    bridge = linux.LinuxMixer(main.ROOT, 97, main.SampleQueue)
    router = main.AudioRouter(discord_jitter_frames=2)
    stopped = threading.Event()
    producer = None
    routing = None
    def tick():
        for index, frame in enumerate(router.tick()):
            bridge.outputs[index].put(frame)
    def provide():
        start = time.monotonic()
        number = 0
        while not stopped.is_set():
            t = (np.arange(960) + number * 960) / 48000
            signal = sum(np.sin(2 * np.pi * 137 * harmonic * t) / harmonic for harmonic in range(1, 9))
            envelope = .5 + .5 * np.sin(2 * np.pi * 3 * t) ** 2
            pcm = (signal * envelope * 5500).astype('<i2')
            router.feed_discord(1, np.repeat(pcm, 2).tobytes())
            number += 1
            stopped.wait(max(0, start + number * .02 - time.monotonic()))
    app = web.Application()
    app.router.add_get('/', lambda _: web.Response(text='<title>Local virtual microphone diagnostic</title>', content_type='text/html'))
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner, '127.0.0.1', 0)
    await server.start()
    origin = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}'
    try:
        await bridge.start()
        bridge.enabled[:] = [True, True]
        bridge.set_audio_callback(tick)
        producer = threading.Thread(target=provide, daemon=True)
        producer.start()
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(executable_path=linux.chrome_binary(), headless='--headed' not in sys.argv,
                env=bridge.environment(0), args=['--autoplay-policy=no-user-gesture-required'] +
                    (['--disable-features=AudioServiceOutOfProcess'] if '--in-process-audio' in sys.argv else []))
            try:
                cdp = await browser.new_browser_cdp_session()
                processes = (await cdp.send('SystemInfo.getProcessInfo'))['processInfo']
                await cdp.detach()
                pid = next(row['id'] for row in processes if row['type'] == 'browser')
                choice = main.BrowserChoice('Local diagnostic Chrome', 'diagnostic-chrome')
                routes = linux.LinuxAudioRoutes((choice, choice))
                routes.mixer, routes.channels = bridge, bridge.channels
                routes.register(choice, SimpleNamespace(pid=pid, poll=lambda: None))
                async def route():
                    while True:
                        if '--no-routing' not in sys.argv:
                            await asyncio.to_thread(routes.assign, [0])
                        await asyncio.sleep(.1)
                routing = asyncio.create_task(route())
                context = await browser.new_context()
                await context.grant_permissions(['microphone'], origin=origin)
                page = await context.new_page()
                await page.goto(origin)
                async def capture_started():
                    if '--no-routing' not in sys.argv:
                        await asyncio.to_thread(routes.assign, [0])
                    rows = await asyncio.to_thread(linux.pulse, 'list', 'source-outputs', json_output=True)
                    owned = {str(value) for value in linux.descendants(pid)}
                    captures = [row for row in rows if str(row.get('properties', {}).get('application.process.id')) in owned]
                    print('CHROME_CAPTURE_STREAMS', len(captures), 'route_assigned=', routes.is_assigned(0))
                await page.expose_function('captureStarted', capture_started)
                for raw in (False, True):
                    await asyncio.sleep(.5)
                    result = await page.evaluate('''async ({raw,loopback}) => {
                        const stream = await navigator.mediaDevices.getUserMedia({audio: raw ?
                          {echoCancellation:false,noiseSuppression:false,autoGainControl:false} : true});
                        const track = stream.getAudioTracks()[0];
                        await window.captureStarted();
                        const allSettings = track.getSettings();
                        const settings = Object.fromEntries(['echoCancellation','noiseSuppression','autoGainControl','sampleRate','channelCount']
                          .map(key=>[key,allSettings[key]]));
                        let capture=stream, sender, receiver, player;
                        if(loopback){
                            sender=new RTCPeerConnection({iceServers:[]});receiver=new RTCPeerConnection({iceServers:[]});
                            const pendingSender=[],pendingReceiver=[];
                            sender.onicecandidate=e=>{if(e.candidate){if(receiver.remoteDescription)receiver.addIceCandidate(e.candidate);else pendingReceiver.push(e.candidate);}};
                            receiver.onicecandidate=e=>{if(e.candidate){if(sender.remoteDescription)sender.addIceCandidate(e.candidate);else pendingSender.push(e.candidate);}};
                            const received=new Promise(resolve=>receiver.ontrack=e=>resolve(e.streams[0]));
                            stream.getTracks().forEach(t=>sender.addTrack(t,stream));
                            await sender.setLocalDescription(await sender.createOffer());
                            await receiver.setRemoteDescription(sender.localDescription);
                            for(const c of pendingReceiver)await receiver.addIceCandidate(c);
                            await receiver.setLocalDescription(await receiver.createAnswer());
                            await sender.setRemoteDescription(receiver.localDescription);
                            for(const c of pendingSender)await sender.addIceCandidate(c);
                            capture=await Promise.race([received,new Promise((_,reject)=>setTimeout(()=>reject(Error('Local WebRTC track timeout')),5000))]);
                            player=new Audio();player.srcObject=capture;player.volume=0;
                            await player.play();
                        }
                        const audio = new AudioContext({sampleRate:48000});
                        await audio.resume();
                        const source = audio.createMediaStreamSource(capture);
                        const processor = audio.createScriptProcessor(1024,1,1);
                        const mute = audio.createGain(); mute.gain.value=0;
                        const blocks=[];
                        processor.onaudioprocess=e=>blocks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
                        source.connect(processor);processor.connect(mute);mute.connect(audio.destination);
                        await new Promise(resolve=>setTimeout(resolve,3500));
                        let rtc=null;
                        if(loopback){
                            const stats=await receiver.getStats();
                            stats.forEach(s=>{if(s.type==='inbound-rtp'&&s.kind==='audio')rtc={packetsReceived:s.packetsReceived,packetsLost:s.packetsLost,
                              concealedSamples:s.concealedSamples,totalSamplesReceived:s.totalSamplesReceived,jitter:s.jitter};});
                            sender.close();receiver.close();
                            player.pause();player.srcObject=null;
                        }
                        processor.disconnect();source.disconnect();stream.getTracks().forEach(t=>t.stop());
                        await audio.close();
                        const samples=new Float32Array(blocks.length*1024);
                        blocks.forEach((block,i)=>samples.set(block,i*1024));
                        const rms=[];
                        for(let i=24000;i+960<=samples.length;i+=960){
                            let energy=0;for(let j=0;j<960;j++)energy+=samples[i+j]**2;
                            rms.push(Math.sqrt(energy/960)*32768);
                        }
                        return {label:track.label,settings,rms,rtc};
                    }''', dict(raw=raw,loopback='--webrtc-loopback' in sys.argv))
                    levels = np.array(result.pop('rms'))
                    print('BROWSER_MIC', 'raw' if raw else 'default', result,
                          'median_rms=',round(float(np.median(levels)),1),
                          'silent_frames=',int(np.sum(levels < 10)), 'total_frames=',len(levels),
                          'discord_gaps=',router.discord_short_gaps, 'dropped=',bridge.playback_dropped)
                    if routing.done():
                        await routing
                    assert np.median(levels) > 300, 'Signal did not reach Chrome'
                    assert np.mean(levels < 10) < .05, 'Chrome capture contains repeated silent gaps'
                    if '--webrtc-loopback' in sys.argv:
                        assert result['rtc'] and result['rtc']['packetsReceived'] > 100, 'WebRTC audio was not received'
                        assert result['rtc']['packetsLost'] == 0, 'Local WebRTC lost packets'
            finally:
                await browser.close()
    finally:
        if routing:
            routing.cancel()
            await asyncio.gather(routing, return_exceptions=True)
        stopped.set()
        if producer:
            await asyncio.to_thread(producer.join, 2)
        await asyncio.to_thread(bridge.close, final=True)
        await runner.cleanup()


async def test_multi_voice_layout():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    with tempfile.TemporaryDirectory() as directory:
        mixer = linux.LinuxMixer(Path(directory), 4, main.SampleQueue, count=5)
        router = main.AudioRouter(channels=5)
        frame = np.full(main.SAMPLES, 1000, dtype='<i2').tobytes()
        router.feed_remote(4, frame)
        outputs = router.tick()
        assert len(outputs) == len(mixer.channels) == len(mixer.outputs) == len(mixer.sources) == 5
        assert all(output != main.SILENCE for output in outputs[:4]) and outputs[4] == main.SILENCE
        router.clear()
        assert router.tick() == (main.SILENCE,) * 5
        choices = tuple(main.BrowserChoice(f'Chrome {i}', f'/fixture/chrome-{i}/chrome') for i in range(5))
        manager = main.PlaywrightIPCBridgeManager(choices, browser_count=5)
        bot = SimpleNamespace(bridge_guild_id=1, manager=manager, fleet=None, user=None, ws=None,
                              speaker_roles=lambda _: {97}, voice_clients=[], voice_reconnecting=False, deafened=False)
        view = main.ControlPanel(bot, 1)
        try:
            layout = view.message_view
            rows = [item for item in layout.children if isinstance(item, main.discord.ui.ActionRow)]
            buttons = [button for row in rows for button in row.children]
            assert layout.is_persistent() and layout.has_components_v2()
            assert sorted(len(row.children) for row in rows) == [3, 4, 5, 5, 5, 5]
            assert len(buttons) == 27 and all(isinstance(item, main.discord.ui.Button) and item.emoji for item in buttons)
            assert any(item.custom_id == 'nekto:multi:skip_4' for item in buttons)
            view.execute = AsyncMock()
            await view.multi_buttons['skip_4'].callback(None)
            view.execute.assert_awaited_once_with(None, 'skip_4')
            embed = await view.embed()
            assert len([field for field in embed.fields if field.name.startswith('Собеседник')]) == 5
            message = SimpleNamespace(id=1, edit=AsyncMock())
            pacer = main.PanelEditPacer(1)
            assert await pacer.edit(message, None, layout)
            assert message.edit.call_args.kwargs['embeds'] == []
            from discord.http import handle_message_parameters
            with handle_message_parameters(**message.edit.call_args.kwargs) as params:
                assert params.payload['flags'] & (1 << 15)
                assert params.payload['content'] is None and not params.payload['embeds']
            assert await pacer.edit(message, None, layout)
            message.edit.assert_awaited_once()
            assert len(manager.action_locks) == len(manager.router.remote) == len(manager.routed) == 5

            bot.user = SimpleNamespace(id=17, display_name='Fixture')
            bot.slot = 4
            bot.stopping = False
            bot.guilds = [SimpleNamespace(id=1)]
            bot.panels = {}
            bot.saved_panels = {'1': {'channel_id': 77, 'message_id': 1}}
            bot.save_state = Mock()
            bot.add_view = Mock()
            bot.is_closed = lambda: True
            text = main.discord.TextDisplay({'type': 10, 'id': 1, 'content': view.status_text.content})
            for embeds, components in (([embed], []), ([], [text])):
                restored_message = SimpleNamespace(id=1, author=bot.user, embeds=embeds, components=components,
                                                   channel=SimpleNamespace(id=77), edit=AsyncMock())
                channel = SimpleNamespace(guild=bot.guilds[0], fetch_message=AsyncMock(return_value=restored_message))
                bot.get_channel = lambda _: channel
                await main.BridgeBot.restore_panels(bot)
                restored = bot.panels.pop(1)
                try:
                    bot.add_view.assert_called_with(restored.message_view, message_id=1)
                    assert isinstance(restored.message_view, main.discord.ui.LayoutView)
                finally:
                    restored.stop_updates()
                    await asyncio.gather(restored.update_task, return_exceptions=True)
                    main.PanelEditPacer.channels.pop((17, 77), None)
        finally:
            view.stop()
    print('PASS: five independent Linux audio routes, no self-loop, five statuses and persistent per-partner controls.')


if __name__ == '__main__':
    if '--browser-mic-smoke' in sys.argv:
        asyncio.run(browser_microphone_smoke())
    elif '--audio-smoke' in sys.argv:
        try:
            asyncio.run(audio_smoke())
        except Exception as exc:
            print(f'[ERROR] Проверка Linux-аудио: {exc}', file=sys.stderr)
            sys.exit(1)
    else:
        test_audio_server_recovery()
        test_private_audio_supervision()
        asyncio.run(test_multi_voice_layout())
        for test in (test_devices_and_recovery, test_failed_device_creation, test_pipewire_multiline_module_inventory, test_stale_project_audio_cleanup, test_reused_module_ids, test_routes, test_fleet_and_profiles,
                     test_duplex_and_bounded_latency, test_partial_pcm_reads_and_writes,
                     test_playback_does_not_restore_discarded_frames, test_preflight_errors,
                     test_stalled_stream_and_cleanup, test_audio_clock_and_priority, test_capture_clock_continuity, test_linux_burst_routing, test_ubuntu_setup_and_browser, test_route_inventory, test_display_detection,
                     test_executable_permissions_and_priority, test_package_restart_environment):
            test()
        test_batched_capture_pacing()
        test_capture_clock_continuity((0, 1))
        asyncio.run(test_linux_startup_paths())
        asyncio.run(test_terminal_and_locks())
