#!/bin/sh
set -eu
CDPATH=''
cd -- "$(dirname -- "$0")"
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
installer_file=''
chrome_package=''
cleanup() {
    [ -z "$installer_file" ] || rm -f -- "$installer_file"
    [ -z "$chrome_package" ] || rm -f -- "$chrome_package"
}
trap cleanup EXIT
trap 'printf "\n[ERROR] Установка прервана.\n" >&2; exit 1' HUP INT TERM
run_admin() {
    if [ "$(id -u)" -eq 0 ]; then
        env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l "$@"
    else
        sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l "$@"
    fi
}
rdp_port_available() {
    command -v ss >/dev/null 2>&1 || return 1
    listening="$(ss -ltnH 2>/dev/null)" || return 1
    printf '%s\n' "$listening" | awk '$4 ~ /:3389$/ { found=1 } END { exit found }'
}
if ! command -v apt-get >/dev/null 2>&1; then
    printf '[ERROR] Нужны Ubuntu 22.04 LTS или новее / Debian 12+.\n' >&2
    exit 1
fi
if [ "$(id -u)" -ne 0 ] && ! command -v sudo >/dev/null 2>&1; then
    printf '[ERROR] Для установки пакетов обычному пользователю нужен sudo.\n' >&2
    exit 1
fi
managed_python=3.12
ubuntu_resolute=0
if [ -r /etc/os-release ]; then
    . /etc/os-release
    case "$ID" in
        ubuntu) if ! dpkg --compare-versions "$VERSION_ID" ge 22.04; then exit 1; fi ;;
        debian) if ! dpkg --compare-versions "$VERSION_ID" ge 12; then exit 1; fi ;;
        *) printf '[ERROR] Поддерживаются Ubuntu 22.04+ и Debian 12+.\n' >&2; exit 1 ;;
    esac
    if [ "$ID" = ubuntu ] && [ "$VERSION_ID" = 26.04 ]; then
        ubuntu_resolute=1
        managed_python=3.14
        printf '%s\n' '- Ubuntu 26.04 LTS: используем Python 3.14 для нового окружения.'
    fi
fi
case "$(uname -m)" in
    x86_64) linux_arch=amd64 ;;
    aarch64) linux_arch=arm64 ;;
    *) printf '[ERROR] Поддерживаются только amd64 и arm64.\n' >&2; exit 1 ;;
esac
if [ ! -w . ]; then
    printf '[ERROR] Перенесите проект в доступную для записи папку своего пользователя.\n' >&2
    exit 1
fi
printf '%s\n' '- Устанавливаем зависимости Ubuntu/Debian...'
printf '%s\n' '- Проверка устаревших библиотек: только отчёт, без выбора и перезапуска служб через needrestart.'
audio_package=''
if ! command -v pulseaudio >/dev/null 2>&1; then
    if [ "$ubuntu_resolute" = 1 ]; then
        if ! command -v pipewire >/dev/null 2>&1 || ! command -v pipewire-pulse >/dev/null 2>&1 || ! command -v wireplumber >/dev/null 2>&1; then
            audio_package='pipewire pipewire-pulse wireplumber'
        fi
    elif ! command -v pipewire-pulse >/dev/null 2>&1; then
        audio_package=pulseaudio
    fi
fi
desktop_packages=''
install_xrdp=0
install_xfce=0
if [ "${KAPITOSHKA_INSTALL_DESKTOP:-1}" = 1 ]; then
    if ! command -v startxfce4 >/dev/null 2>&1 && ! command -v gnome-session >/dev/null 2>&1 && ! command -v startplasma-x11 >/dev/null 2>&1; then
        desktop_packages='xfce4-session xfce4-panel xfce4-terminal xfwm4 dbus-x11'
        install_xfce=1
    fi
    if command -v xrdp >/dev/null 2>&1; then
        install_xrdp=1
    elif rdp_port_available; then
        desktop_packages="$desktop_packages xrdp xorgxrdp"
        install_xrdp=1
    else
        printf '%s\n' '[WARNING] Порт RDP 3389 уже занят другим процессом. XRDP не устанавливаем, чтобы не перехватить существующее удалённое подключение.'
    fi
fi
if [ "$(id -u)" -ne 0 ]; then sudo -v; fi
run_admin apt-get update
run_admin apt-get install --no-remove -y python3 python3-venv python3-pip curl ca-certificates pulseaudio-utils libopus0 libportaudio2 libpulse0 dbus-user-session libatomic1 xvfb xauth x11-utils $audio_package $desktop_packages
if [ "${KAPITOSHKA_INSTALL_DESKTOP:-1}" = 1 ] && [ "$install_xrdp" = 1 ] && command -v xrdp >/dev/null 2>&1; then
    target_user="${SUDO_USER:-$(id -un)}"
    target_entry="$(getent passwd "$target_user" || true)"
    target_home="$(printf '%s' "$target_entry" | cut -d: -f6)"
    if [ -n "$target_home" ] && [ -d "$target_home" ] && [ ! -e "$target_home/.xsession" ] && command -v startxfce4 >/dev/null 2>&1; then
        printf '%s\n' 'exec startxfce4' | run_admin tee "$target_home/.xsession" >/dev/null
        run_admin chown "$target_user:$(id -gn "$target_user")" "$target_home/.xsession"
        run_admin chmod 700 "$target_home/.xsession"
    fi
    if getent group ssl-cert >/dev/null 2>&1; then
        run_admin adduser xrdp ssl-cert >/dev/null
    fi
    if command -v systemctl >/dev/null 2>&1; then
        if systemctl is-active --quiet xrdp.service; then
            run_admin systemctl enable xrdp.service
        elif rdp_port_available; then
            run_admin systemctl enable xrdp.service
            run_admin systemctl start xrdp.service
        else
            printf '%s\n' '[WARNING] Порт RDP 3389 занят другим процессом. XRDP не включён и не запущен.'
        fi
    fi
    if command -v startxfce4 >/dev/null 2>&1; then
        printf '%s\n' '[OK] Рабочий стол XFCE доступен для RDP-сеанса.'
    elif command -v gnome-session >/dev/null 2>&1; then
        printf '%s\n' '[OK] Существующий рабочий стол GNOME сохранён.'
    elif command -v startplasma-x11 >/dev/null 2>&1; then
        printf '%s\n' '[OK] Существующий рабочий стол KDE сохранён.'
    elif [ "$install_xfce" = 1 ]; then
        printf '%s\n' '[ERROR] XFCE не установился. Проверьте вывод apt-get.' >&2
        exit 1
    fi
    if command -v xrdp >/dev/null 2>&1; then
        printf '%s\n' '[OK] Служба XRDP настроена без изменения правил firewall.'
    fi
fi
project_root="$(pwd -P)"
if [ -L .venv-linux ]; then
    printf '[ERROR] .venv-linux не должна быть символической ссылкой.\n' >&2
    exit 1
fi
if [ -e .venv-linux ] && [ ! -f .venv-linux/pyvenv.cfg ]; then
    printf '[ERROR] .venv-linux не похожа на виртуальное окружение. Проверьте содержимое этой папки.\n' >&2
    exit 1
fi
if ! NEKTO_EXPECTED_PYTHON="$managed_python" .venv-linux/bin/python -c 'import os,sys; assert sys.version_info[:2] == tuple(map(int, os.environ["NEKTO_EXPECTED_PYTHON"].split("."))); assert sys.prefix != sys.base_prefix' >/dev/null 2>&1; then
    if python3 -c 'import sys; assert (3,11) <= sys.version_info < (3,15)' >/dev/null 2>&1; then
        python3 -m venv --clear .venv-linux
    else
        export UV_INSTALL_DIR="$project_root/.tools/uv" UV_NO_MODIFY_PATH=1
        export UV_PYTHON_INSTALL_DIR="$project_root/.tools/python" UV_PYTHON_BIN_DIR="$project_root/.tools/python-bin"
        if [ ! -x "$UV_INSTALL_DIR/uv" ]; then
            installer_file="$(mktemp /tmp/kapitoshka-uv-XXXXXX)"
            curl --proto '=https' --tlsv1.2 --fail --location --silent --show-error --retry 3 https://astral.sh/uv/install.sh -o "$installer_file"
            sh "$installer_file"
        fi
        printf '%s\n' "- Подготавливаем Python $managed_python внутри проекта..."
        "$UV_INSTALL_DIR/uv" python install "$managed_python"
        "$UV_INSTALL_DIR/uv" venv --managed-python --python "$managed_python" --seed --clear .venv-linux
    fi
fi
.venv-linux/bin/python -m pip install --upgrade pip
.venv-linux/bin/python -m pip install --only-binary=:all: --retries 5 -r requirements.txt
.venv-linux/bin/python -m pip check
run_admin .venv-linux/bin/python -m playwright install-deps chromium
browser_status=0
.venv-linux/bin/python linux_backend.py --check-browser >/dev/null 2>&1 || browser_status=$?
if [ "$browser_status" -eq 2 ]; then
    .venv-linux/bin/python linux_backend.py --check-browser
    exit 2
fi
if [ "$browser_status" -ne 0 ]; then
    printf '%s\n' '- Устанавливаем браузер...'
    if [ "$linux_arch" = amd64 ]; then
        chrome_package="$(mktemp --suffix=.deb /tmp/kapitoshka-chrome-XXXXXX)"
        curl --proto '=https' --tlsv1.2 --fail --location --silent --show-error --retry 3 https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb -o "$chrome_package"
        chmod 644 "$chrome_package"
        run_admin apt-get install -y "$chrome_package"
    else
        .venv-linux/bin/python -m playwright install chromium
    fi
fi
.venv-linux/bin/python linux_backend.py --check-browser
if .venv-linux/bin/python -c 'from pathlib import Path; from browser_ipc import unpacked_extension_dirs; raise SystemExit(not unpacked_extension_dirs(Path("extension")))'; then
    .venv-linux/bin/python -m playwright install chromium --no-shell
fi
if [ ! -f .env ]; then
    (umask 077; set -C; printf '%s\n' 'DISCORD_TOKEN=PASTE_DISCORD_BOT_TOKEN_HERE' > .env)
fi
mkdir -p recordings
chmod u+x setup.sh start.sh
.venv-linux/bin/python main.py --check-browser-worker
if .venv-linux/bin/python linux_backend.py --check-display; then
    .venv-linux/bin/python main.py --check-browser-launch
else
    printf '%s\n' '- Проверяем браузер на виртуальном экране VPS...'
    xvfb-run -a -s '-screen 0 1280x720x24 -nolisten tcp' env WAYLAND_DISPLAY= XDG_SESSION_TYPE=x11 .venv-linux/bin/python main.py --check-browser-launch
fi
if [ "${KAPITOSHKA_SELF_TEST:-0}" = 1 ]; then
    .venv-linux/bin/python tests/linux_support.py
fi
if [ "${KAPITOSHKA_AUDIO_SMOKE:-0}" = 1 ]; then
    sh ./start.sh --audio-smoke
fi
.venv-linux/bin/python -c 'import hashlib; from pathlib import Path; p=Path(".tools/linux-requirements.sha256"); p.parent.mkdir(parents=True,exist_ok=True); p.write_text(hashlib.sha256(b"\n".join(Path(name).read_bytes() for name in ("setup.sh", "requirements.txt", "/etc/os-release"))).hexdigest())'
printf '%s\n' '[OK] Ubuntu/Debian готовы. Токены Discord — в .env. Запуск: bash start.sh'
