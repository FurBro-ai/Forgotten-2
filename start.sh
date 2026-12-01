#!/bin/sh
set -eu
CDPATH=''
cd -- "$(dirname -- "$0")"
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
export WEB_PRIVATE_BROWSERS="${WEB_PRIVATE_BROWSERS:-false}"
# Proxy settings are taken from .env; keep static proxies enabled by default.
export NEKTO_PROXY_ENABLED="${NEKTO_PROXY_ENABLED:-true}"

if [ "${1:-}" = --manual-browser ] && [ "$#" -eq 1 ]; then
    exec .venv-linux/bin/python main.py --manual-browser
fi

audio_ready() {
    if [ -n "${audio_runtime:-}" ] && [ ! -S "$audio_runtime/native" ]; then
        return 1
    fi
    timeout "${1:-2}" pactl info >/dev/null 2>&1
}

wait_for_audio() {
    audio_attempt=0
    until audio_ready; do
        audio_attempt=$((audio_attempt + 1))
        [ "$audio_attempt" -lt 20 ] || return 1
        sleep 0.2
    done
}

x11_display_available() {
    [ -n "${DISPLAY:-}" ] && command -v xdpyinfo >/dev/null 2>&1 &&
        xdpyinfo -display "$DISPLAY" >/dev/null 2>&1
}

select_desktop_display() {
    case "${KAPITOSHKA_OZONE_PLATFORM:-}" in
        wayland)
            wayland_socket="${WAYLAND_DISPLAY:-}"
            case "$wayland_socket" in
                /*) ;;
                *) wayland_socket="${XDG_RUNTIME_DIR:-}/$wayland_socket" ;;
            esac
            [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$wayland_socket" ] && return 0
            unset KAPITOSHKA_OZONE_PLATFORM
            ;;
        x11)
            x11_display_available && return 0
            unset KAPITOSHKA_OZONE_PLATFORM
            ;;
        *) unset KAPITOSHKA_OZONE_PLATFORM ;;
    esac
    if [ "${XDG_SESSION_TYPE:-}" = wayland ] && [ -n "${WAYLAND_DISPLAY:-}" ]; then
        wayland_socket="$WAYLAND_DISPLAY"
        case "$wayland_socket" in
            /*) ;;
            *) wayland_socket="${XDG_RUNTIME_DIR:-}/$wayland_socket" ;;
        esac
        if [ -S "$wayland_socket" ]; then
            export KAPITOSHKA_OZONE_PLATFORM=wayland
            return 0
        fi
    fi
    case "${XAUTHORITY:-}" in
        /run/user/[0-9]*/.mutter-Xwaylandauth.*)
            [ -f "$XAUTHORITY" ] || return 0
            display_runtime=${XAUTHORITY%/*}
            desktop_socket=''
            for candidate in "$display_runtime"/wayland-*; do
                [ -S "$candidate" ] || continue
                [ -z "$desktop_socket" ] || return 0
                desktop_socket="$candidate"
            done
            if [ -n "$desktop_socket" ]; then
                export WAYLAND_DISPLAY="$desktop_socket" KAPITOSHKA_OZONE_PLATFORM=wayland
                export KAPITOSHKA_SOFTWARE_RENDERING="${KAPITOSHKA_SOFTWARE_RENDERING:-1}"
            fi
            ;;
    esac
    if x11_display_available; then
        export KAPITOSHKA_OZONE_PLATFORM=x11
    fi
    return 0
}

start_audio_bus() {
    setsid dbus-daemon --session --nofork --address="$audio_bus_address" \
        >"$audio_runtime/dbus.log" 2>&1 &
    audio_bus_pid=$!
    audio_attempt=0
    until [ -S "$audio_runtime/bus" ]; do
        audio_attempt=$((audio_attempt + 1))
        if [ "$audio_attempt" -ge 50 ] || ! kill -0 "$audio_bus_pid" 2>/dev/null; then
            printf '[ERROR] Не запустилась выделенная сессия D-Bus.\n' >&2
            tail -n 15 "$audio_runtime/dbus.log" >&2
            return 1
        fi
        sleep 0.1
    done
}

start_audio_backend() {
    if [ "$audio_backend" = pulseaudio ]; then
        setsid env DBUS_SESSION_BUS_ADDRESS="$audio_bus_address" \
            pulseaudio -n --daemonize=no --use-pid-file=no --exit-idle-time=-1 \
            --load="module-native-protocol-unix socket=$audio_runtime/native" \
            >"$audio_runtime/pulseaudio.log" 2>&1 &
        audio_pids="$audio_pids $!"
    else
        for audio_program in pipewire wireplumber pipewire-pulse; do
            audio_profile=''
            if [ "$audio_program" = wireplumber ] && wireplumber --help 2>&1 | grep -q -- '--profile'; then
                audio_profile='--profile=policy'
            fi
            setsid env DBUS_SESSION_BUS_ADDRESS="$audio_bus_address" \
                XDG_RUNTIME_DIR="$audio_runtime" XDG_STATE_HOME="$audio_runtime/state" GIO_USE_VFS=local \
                "$audio_program" ${audio_profile:+"$audio_profile"} >"$audio_runtime/$audio_program.log" 2>&1 &
            audio_pid=$!
            audio_pids="$audio_pids $audio_pid"
            if [ "$audio_program" = pipewire ]; then
                audio_attempt=0
                until [ -S "$audio_runtime/pipewire-0" ]; do
                    audio_attempt=$((audio_attempt + 1))
                    if [ "$audio_attempt" -ge 50 ] || ! kill -0 "$audio_pid" 2>/dev/null; then
                        printf '[ERROR] Локальный PipeWire не создал сокет.\n' >&2
                        tail -n 15 "$audio_runtime/pipewire.log" >&2
                        return 1
                    fi
                    sleep 0.1
                done
            fi
        done
    fi
    if ! wait_for_audio || ! audio_processes_alive; then
        printf '[ERROR] Не запустился выделенный аудиосервер %s.\n' "$audio_backend" >&2
        tail -n 15 "$audio_runtime/"*.log >&2
        return 1
    fi
}

audio_processes_alive() {
    for pid in "$audio_bus_pid" $audio_pids; do
        kill -0 "$pid" 2>/dev/null || return 1
    done
}

stop_audio_processes() {
    if [ -n "$audio_pids" ]; then
        kill $audio_pids 2>/dev/null || :
        wait $audio_pids 2>/dev/null || :
        audio_pids=''
    fi
    if [ -n "$audio_bus_pid" ]; then
        kill "$audio_bus_pid" 2>/dev/null || :
        wait "$audio_bus_pid" 2>/dev/null || :
        audio_bus_pid=''
    fi
}

private_audio() {
    audio_backend="$1"
    shift
    audio_runtime="$(mktemp -d /tmp/kapitoshka-audio.XXXXXXXX)"
    audio_pids=''
    audio_bus_pid=''
    app_pid=''
    trap 'stop_audio_processes; rm -rf -- "$audio_runtime"' EXIT
    trap 'trap "" HUP INT TERM; if [ -n "$app_pid" ]; then kill -TERM "$app_pid" 2>/dev/null || :; wait "$app_pid" 2>/dev/null || :; fi; exit 0' HUP INT TERM
    audio_bus_address="unix:path=$audio_runtime/bus"
    export PIPEWIRE_RUNTIME_DIR="$audio_runtime" PIPEWIRE_REMOTE=pipewire-0
    export PULSE_RUNTIME_PATH="$audio_runtime" PULSE_SERVER="unix:$audio_runtime/native"
    start_audio_bus && start_audio_backend || return 1
    printf '[OK] Выделенный аудиосервер %s готов.\n' "$audio_backend"
    export KAPITOSHKA_PRIVATE_AUDIO=1
    "$@" <&3 &
    app_pid=$!
    audio_failures=0
    audio_retry_delay=0
    while kill -0 "$app_pid" 2>/dev/null; do
        if [ "$audio_retry_delay" -gt 0 ]; then
            audio_retry_delay=$((audio_retry_delay - 1))
        elif audio_processes_alive && audio_ready 4; then
            audio_failures=0
        else
            audio_failures=$((audio_failures + 1))
            if [ "$audio_failures" -ge 3 ] || ! audio_processes_alive; then
                stop_audio_processes
                rm -f -- "$audio_runtime/bus" "$audio_runtime/native" "$audio_runtime/pipewire-0"
                if kill -0 "$app_pid" 2>/dev/null && start_audio_bus && start_audio_backend; then
                    printf '[OK] Выделенный аудиосервер %s восстановлен.\n' "$audio_backend"
                    audio_failures=0
                else
                    audio_retry_delay=4
                fi
            fi
        fi
        sleep 2
    done
    wait "$app_pid"
}

run_with_audio() {
    if [ -n "${PULSE_SERVER:-}" ]; then
        if audio_ready; then
            exec "$@"
        fi
        printf '[ERROR] Аудиосервер из PULSE_SERVER недоступен. Проверьте указанный сокет.\n' >&2
        return 1
    fi
    if ! command -v dbus-daemon >/dev/null 2>&1 || ! command -v setsid >/dev/null 2>&1; then
        printf '[ERROR] Для выделенного аудиосервера нужны dbus-daemon и setsid. Запустите setup.sh.\n' >&2
        return 1
    fi
    if command -v pulseaudio >/dev/null 2>&1; then
        audio_backend=pulseaudio
    elif command -v pipewire >/dev/null 2>&1 &&
        command -v pipewire-pulse >/dev/null 2>&1 && command -v wireplumber >/dev/null 2>&1; then
        audio_backend=pipewire
    else
        printf '[ERROR] Для выделенного аудиосервера нужен PulseAudio или комплект PipeWire, pipewire-pulse и WirePlumber.\n' >&2
        return 1
    fi
    private_audio "$audio_backend" "$@" 3<&0
}

case "${1:-}" in
    --audio-smoke) run_with_audio .venv-linux/bin/python tests/linux_support.py --audio-smoke; exit ;;
    --run-bot)
        shift
        .venv-linux/bin/python main.py --check-linux "$@"
        exec .venv-linux/bin/python main.py "$@"
        ;;
esac

select_desktop_display
if ! .venv-linux/bin/python -c 'import sys, hashlib; from pathlib import Path; assert (3,11) <= sys.version_info < (3,15); assert sys.prefix != sys.base_prefix; import main, sounddevice; from browser_ipc import runtime_paths; runtime_paths(); from importlib.metadata import version; assert version("discord-ext-voice-recv") == "0.5.2a179"; assert version("discord.py") == "2.7.1"; assert version("davey") == "0.1.6"; assert Path(".tools/linux-requirements.sha256").read_text() == hashlib.sha256(b"\n".join(Path(name).read_bytes() for name in ("setup.sh", "requirements.txt", "/etc/os-release"))).hexdigest()' >/dev/null 2>&1; then
    sh ./setup.sh
fi
browser_status=0
.venv-linux/bin/python linux_backend.py --check-browser >/dev/null 2>&1 || browser_status=$?
if [ "$browser_status" -eq 2 ]; then
    .venv-linux/bin/python linux_backend.py --check-browser
    exit 2
elif [ "$browser_status" -ne 0 ]; then
    printf '%s\n' '- Браузер не найден. Запускаем установку...'
    sh ./setup.sh
fi
if ! .venv-linux/bin/python linux_backend.py --check-display; then
    if [ "${KAPITOSHKA_XVFB_ACTIVE:-0}" = 1 ]; then
        printf '[ERROR] Виртуальный экран не отвечает. Проверьте установку xvfb и xauth.\n' >&2
        exit 1
    fi
    if [ "${KAPITOSHKA_ALLOW_XVFB:-0}" != 1 ]; then
        printf '[ERROR] Нет доступа к экрану рабочего стола. Откройте RDP/VNC-сеанс, запустите терминал в этом сеансе и выполните bash start.sh.\n' >&2
        printf '%s\n' 'Не включайте KAPITOSHKA_ALLOW_XVFB=1, если нужно видеть окна Chrome.' >&2
        exit 1
    fi
    if ! command -v xvfb-run >/dev/null 2>&1 || ! command -v xauth >/dev/null 2>&1; then
        sh ./setup.sh
    fi
    printf '%s\n' '[WARNING] Рабочий стол недоступен: браузеры откроются в Xvfb и не будут видны в RDP. Для ручного прохождения капчи запустите bash start.sh из терминала рабочего стола RDP/VNC.'
    exec env -u KAPITOSHKA_OZONE_PLATFORM KAPITOSHKA_XVFB_ACTIVE=1 WAYLAND_DISPLAY= XDG_SESSION_TYPE=x11 xvfb-run -a -s '-screen 0 1280x720x24 -nolisten tcp' sh ./start.sh "$@"
fi
if [ "${KAPITOSHKA_XVFB_ACTIVE:-0}" = 1 ]; then
    printf '%s\n' '- Chrome: виртуальный экран Xvfb. Окна в RDP/VNC не видны.'
elif [ "${KAPITOSHKA_OZONE_PLATFORM:-}" = wayland ] || [ -z "${DISPLAY:-}" ]; then
    printf '%s\n' '- Chrome: родной Wayland для текущего рабочего стола.'
else
    printf '%s\n' "- Chrome: рабочий стол X11 (DISPLAY=$DISPLAY)."
fi
run_with_audio sh ./start.sh --run-bot "$@"
