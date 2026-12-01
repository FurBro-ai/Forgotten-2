# Forgotten-2

[![CI](https://github.com/FurBro-ai/Forgotten-2/actions/workflows/ci.yml/badge.svg)](https://github.com/FurBro-ai/Forgotten-2/actions/workflows/ci.yml)
[![License: F2CL 1.0](https://img.shields.io/badge/license-F2CL%201.0-blue.svg)](LICENSE)

**Forgotten-2** — Discord-бот и браузерный мост для голосового чата [Nekto.me](https://nekto.me).

Проект запускает один или несколько настоящих браузеров, передаёт их звук в голосовые каналы Discord и записывает разговоры. Все основные настройки и управление доступом выполняются через панели Discord. Дополнительно доступна веб-панель без Discord.

[Репозиторий](https://github.com/FurBro-ai/Forgotten-2) · [Issues](https://github.com/FurBro-ai/Forgotten-2/issues) · [Лицензия](LICENSE)

---

## Что умеет

- **Панель в Discord** — запуск и остановка поиска, смена собеседника, управление звуком, мониторинг состояния и проверка работоспособности каждого бота.
- **Браузерный мост** — Playwright/CDP-воркер (`browser_worker.cjs`) с отдельными профилями браузеров, захватом и передачей звука.
- **Управление доступом** — рассмотрение заявок, постоянный доступ, пробный период на 48 часов, блокировки и восстановление роли после повторного входа.
- **Прокси и отпечатки браузеров** — Cloudflare WARP / Zyte / Oxylabs, уникальные отпечатки для каждого браузера (UA, экран, WebGL, canvas, audio) и автоматический перезапуск при обнаружении бана.
- **Веб-панель** — отдельный интерфейс без Discord: вход, собеседники, звук, записи и заявки. Подробности в [WEB.md](WEB.md).
- **Консольный клиент** — лёгкий клиент `nekto-client/` для одного токена.
- **Расширение для капчи** — стороннее расширение Chrome в папке `extension/` (см. раздел «Сторонние компоненты»).
- **Диагностика** — журналы сессий, проверки сети, логи отпечатков браузеров и локальный тестовый стенд в `stand/`.

---

## Ссылка на проект в боте

В боте доступна команда `/about` со ссылкой на GitHub и Issues. Ссылка также добавлена в подвал панелей управления и админ-панели.

- Репозиторий: <https://github.com/FurBro-ai/Forgotten-2>
- Issues: <https://github.com/FurBro-ai/Forgotten-2/issues>

---

## Требования

- Python **3.11–3.14** (64-разрядная версия).
- Linux с графической сессией (X11/Wayland, RDP/VNC) **или** Windows 10/11.
- Поддерживается headless-режим через Xvfb в `start.sh`.
- Google Chrome (в Linux устанавливается через `setup.sh`) и браузеры Playwright.
- PulseAudio/PipeWire и виртуальные аудиоустройства для полноценного аудиомоста.
- Discord-приложение и токен бота, если нужна Discord-часть.
- Node.js не требуется отдельно: браузерный воркер запускается через Playwright.

Зависимости Python зафиксированы в `requirements.txt`.

---

## Быстрый старт: Linux

**1. Клонирование и установка:**

```bash
git clone https://github.com/FurBro-ai/Forgotten-2.git
cd Forgotten-2
cp .env.example .env
./setup.sh
```

Скрипт установит необходимые пакеты, создаст виртуальное окружение, установит Chrome и Playwright, а также подготовит окружение для запуска.

**2. Настройка:**

```bash
nano .env
```

Вставьте `DISCORD_TOKEN` и остальные необходимые переменные.

**3. Запуск:**

```bash
./start.sh
```

Запустятся Discord-бот и браузерный мост.

`setup.sh` рассчитан на Ubuntu 22.04+ / Debian 12+ и при необходимости запрашивает права `sudo`. Он создаёт `.env` с заглушкой `DISCORD_TOKEN`, если файла ещё нет.

### Проверка установки

Для проверки установки без запуска ботов:

```bash
KAPITOSHKA_SELF_TEST=1 ./setup.sh
```

---

## Быстрый старт: Windows

**1. Установка:**

```bat
setup.bat
```

**2. Настройка переменных окружения:**

```bat
copy .env.example .env
notepad .env
```

**3. Запуск проекта:**

```bat
start.bat
```

`setup.bat` создаёт виртуальное окружение `.venv`, устанавливает зависимости, Playwright Chromium и аудиоустройства.

После установки укажите токен Discord и необходимые переменные в `.env`.

---

## Настройка

Настройки читаются из файла `.env`.

Переменные окружения процесса имеют приоритет над значениями из файла.

### Шаблоны конфигурации

| Файл | Назначение |
|---|---|
| `.env.example` | Основной шаблон: Discord, браузеры, прокси, Linux-помощники |
| `.env.proxy.example` | Настройки прокси-провайдеров (`ZYTE_*`, `OXYLABS_*`, `NEKTO_PROXY_*`) |
| `.env.web.example` | Настройки веб-панели (`WEB_*`) |

> Внутренние переменные проекта исторически используют префикс `KAPITOSHKA_*`. Это совместимые имена; в публичной документации они сохранены как есть.

### Основные переменные

| Переменная | Назначение |
|---|---|
| `DISCORD_TOKEN`, `DISCORD_TOKEN_2`, `DISCORD_TOKEN_3` | Токены ботов (по одному на слот) |
| `DISCORD_CONTROLLER_TOKEN` | Токен управляющего бота |
| `DISCORD_OWNER_IDS` | ID пользователей Discord с правами администратора, через запятую |
| `KAPITOSHKA_GUILD_ID` | Discord-сервер, на котором работает бот |
| `KAPITOSHKA_MULTI_ROLE_ID` | Роль для доступа к Multi Bot |
| `KAPITOSHKA_ADMIN_ROLE_IDS` | Дополнительные роли для админ-панели, через запятую |
| `KAPITOSHKA_BROWSER_STARTUP` | `automatic` или `step` |
| `KAPITOSHKA_SITE_URL`, `KAPITOSHKA_BRIDGE_SECRET` | Необязательный мост к внешнему сайту |
| `KAPITOSHKA_INSTALL_DESKTOP` | `1` — установить XFCE/XRDP в `setup.sh` |
| `KAPITOSHKA_SELF_TEST` | `1` — запустить self-test после установки |

---

## Прокси

### Установка Cloudflare WARP (рекомендуемый прокси)

По умолчанию браузеры работают через локальный SOCKS5-прокси `127.0.0.1:4000`.

Для его использования установите Cloudflare WARP и включите режим прокси.

### Ubuntu / Debian

**1. Добавление ключа репозитория:**

```bash
curl -fsSL https://pkg.cloudflareclient.com/pubkey.gpg | sudo gpg --yes --dearmor --output /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg
```

**2. Добавление репозитория:**

```bash
echo "deb [signed-by=/usr/share/keyrings/cloudflare-warp-archive-keyring.gpg] https://pkg.cloudflareclient.com/ $(lsb_release -cs) main" | sudo tee /etc/apt/sources.list.d/cloudflare-client.list
```

**3. Установка Cloudflare WARP:**

```bash
sudo apt update
sudo apt install -y cloudflare-warp
```

**4. Регистрация и настройка прокси:**

```bash
warp-cli registration new
warp-cli mode proxy
warp-cli proxy port 4000
warp-cli connect
```

### Проверка подключения

```bash
curl --socks5 127.0.0.1:4000 https://www.cloudflare.com/cdn-cgi/trace
```

### Windows (PowerShell)

Установка:

```powershell
winget install --id Cloudflare.Warp
```

Настройка:

```powershell
warp-cli registration new
warp-cli mode proxy
warp-cli proxy port 4000
warp-cli connect
```

### Настройка Forgotten-2

После установки WARP добавьте следующие параметры в `.env`:

```dotenv
NEKTO_PROXY_ENABLED=true
NEKTO_PROXY_TYPE=socks5
NEKTO_PROXY_HOST=127.0.0.1
NEKTO_PROXY_PORT=4000
```

Если WARP не запущен, браузеры не стартуют — проект проверяет SOCKS5-ответ перед запуском.

### Дополнительные параметры прокси

По умолчанию браузеры запускаются через:

`socks5://127.0.0.1:4000`

Порт по умолчанию — `4000`. Адрес относится к машине или VPS, где запускается браузер.

Перед запуском проверяется соединение и ответ SOCKS5. Если проверка не проходит, браузер не запускается.

```dotenv
NEKTO_PROXY_ENABLED=true
NEKTO_PROXY_TYPE=socks5
NEKTO_PROXY_HOST=127.0.0.1
NEKTO_PROXY_PORT=4000
NEKTO_PROXY_USERNAME=
NEKTO_PROXY_PASSWORD=
```

Для другого прокси укажите адрес без протокола, пути и порта. Порт задаётся отдельно.

Поддерживаемые типы:

- `http`
- `https`
- `socks5`

Если авторизация не требуется, оставьте логин и пароль пустыми.

Значения с `#` и пробелами заключайте в одинарные кавычки согласно правилам `python-dotenv`.

Один прокси применяется ко всем браузерам проекта и их вкладкам. Разные прокси для отдельных вкладок не настраиваются.

Настройки Windows, VPN компьютера, обычные браузеры и Discord-бот не изменяются.

### Отключение прокси

Чтобы отключить прокси:

1. Установите `NEKTO_PROXY_ENABLED=false`.
2. Закройте браузеры проекта.
3. Перезапустите Forgotten-2.

Дополнительно поддерживаются Zyte и Oxylabs — заполните соответствующие переменные `ZYTE_*` и `OXYLABS_*` в `.env`.

Подробности находятся в `.env.proxy.example` и [PROXY.md](PROXY.md).

---

## Веб-панель без Discord

Проект также содержит веб-панель, которая не требует Discord-логина и голосовых каналов.

```bash
cp .env.web.example .env.web
.venv-linux/bin/python -m pip install -r requirements-web.txt
.venv-linux/bin/python run_web.py
```

Откройте <http://127.0.0.1:3000>.

Полная документация: [WEB.md](WEB.md).

---

## Консольный клиент `nekto-client`

Отдельный облегчённый клиент для одного токена.

Возможности:

- Просмотр входящих сообщений.
- Отправка сообщений.
- Смена собеседника.
- Управление поиском через команды.

Клиент не решает капчу.

### Установка

```powershell
cd nekto-client
python -m pip install -r requirements.txt
copy config.example.json config.json
python client.py
```

### Получение токена и User-Agent

Токен и User-Agent берутся из собственного браузера:

1. Откройте `https://nekto.me/chat/` в Chrome, дождитесь загрузки и пройдите капчу, если она появится.
2. Нажмите `F12` → **Application** (в Firefox — **Storage**) → **Local Storage** → `https://nekto.me` → ключ `storage_v2`.
3. Найдите в значении `authToken` — строку из 64 шестнадцатеричных символов внутри `user`.
4. В консоли браузера выполните `navigator.userAgent` и скопируйте результат целиком: токен привязан к User-Agent.
5. Впишите оба значения в `config.json`.

### Команды

| Команда | Действие |
|---|---|
| Любой текст | Отправить сообщение |
| `/next` | Найти нового собеседника |
| `/stop` | Выйти из поиска |
| `/status` | Показать состояние |
| `/quit` | Выйти из клиента |
| `Ctrl+C` | Завершить работу |

`config.json` добавлен в `.gitignore` и не попадёт в репозиторий.

---

## Ubuntu Desktop + удалённый рабочий стол (XRDP)

Forgotten-2 можно использовать на Ubuntu Server с полноценным графическим рабочим столом.

Для удалённого управления сервером предусмотрена установка XFCE и XRDP. После установки можно подключаться к Ubuntu через RDP с Windows или другого устройства.

> `setup.sh` уже умеет устанавливать XFCE и XRDP (`KAPITOSHKA_INSTALL_DESKTOP=1`). Отдельный скрипт ниже нужен, если требуется настроить только рабочий стол.

### Что устанавливается

- **XFCE4** — лёгкое графическое окружение рабочего стола.
- **XRDP** — сервер удалённого рабочего стола.
- **Xorg** — графический сервер.
- **Thunar** — файловый менеджер.
- **XFCE Terminal** — терминал.
- Автоматический запуск службы XRDP при загрузке системы.

### Требования

- Ubuntu Linux.
- Root-доступ или права sudo.
- Подключение к интернету.
- Рекомендуется минимум 2 GB оперативной памяти.
- RDP-клиент (Windows Remote Desktop, Remmina и т. д.).

### Быстрая установка

```bash
chmod +x install-desktop.sh
sudo ./install-desktop.sh
```

### Скрипт установки Ubuntu Desktop

Файл: [`install-desktop.sh`](install-desktop.sh)

<details>
<summary>Показать содержимое скрипта</summary>

```bash
#!/bin/bash
set -Eeuo pipefail

# Must run as root
if [[ "$(id -u)" -ne 0 ]]; then
    echo "Error: Run this script as root."
    exit 1
fi

# Ubuntu only
. /etc/os-release

if [[ "$ID" != "ubuntu" ]]; then
    echo "Error: This script is intended for Ubuntu."
    exit 1
fi

echo "=================================="
echo " UBUNTU DESKTOP INSTALLATION"
echo "=================================="

export DEBIAN_FRONTEND=noninteractive

echo "[1/7] Updating packages..."
apt-get update
apt-get upgrade -y

echo "[2/7] Installing XFCE..."
apt-get install -y \
    xfce4 \
    xfce4-goodies \
    xfce4-terminal \
    thunar \
    dbus-x11 \
    xorg

echo "[3/7] Installing XRDP..."
apt-get install -y \
    xrdp \
    xorgxrdp

echo "[4/7] Configuring root desktop..."
printf 'exec startxfce4\n' > /root/.xsession
chmod 644 /root/.xsession

echo "[5/7] Configuring XRDP..."

# Enable root login
if grep -q '^AllowRootLogin=' /etc/xrdp/sesman.ini; then
    sed -i 's/^AllowRootLogin=.*/AllowRootLogin=true/' \
        /etc/xrdp/sesman.ini
else
    sed -i '/^\[Security\]/a AllowRootLogin=true' \
        /etc/xrdp/sesman.ini
fi

# Configure XRDP port
if grep -q '^port=' /etc/xrdp/xrdp.ini; then
    sed -i '0,/^port=/s|^port=.*|port=3389|' \
        /etc/xrdp/xrdp.ini
else
    echo "Error: XRDP port configuration not found."
    exit 1
fi

# Allow XRDP to access SSL certificates
usermod -aG ssl-cert xrdp

echo "[6/7] Checking root password..."

ROOT_STATUS=$(passwd -S root | awk '{print $2}')

if [[ "$ROOT_STATUS" == "L" || "$ROOT_STATUS" == "NP" ]]; then
    echo "Root account has no active password."
    echo "Please set a strong root password:"
    passwd root
fi

echo "[7/7] Starting XRDP..."

systemctl enable xrdp
systemctl restart xrdp

echo
echo "=================================="
echo " INSTALLATION COMPLETED"
echo "=================================="
echo "OS: Ubuntu"
echo "Desktop: XFCE"
echo "Protocol: RDP"
echo "User: root"
echo "Listen address: 0.0.0.0"
echo "Port: 3389"
echo "Autostart: enabled"
echo "=================================="

echo
echo "XRDP listening configuration:"
ss -lntp | grep ':3389' || true

echo
systemctl status xrdp --no-pager
```

</details>

### Подключение к Ubuntu через RDP

После завершения установки:

1. Откройте «Подключение к удалённому рабочему столу» в Windows (`mstsc`).
2. Введите IP-адрес Ubuntu-сервера.
3. Подключитесь через порт `3389`.
4. Введите учётные данные пользователя `root`.
5. Если появится выбор графической сессии, выберите `Xorg`.
6. После подключения должен открыться рабочий стол XFCE.

Также можно использовать Remmina или любой другой RDP-клиент.

### Проверка XRDP

Проверка состояния службы:

```bash
sudo systemctl status xrdp
```

Проверка прослушивания порта 3389:

```bash
sudo ss -lntp | grep ':3389'
```

Перезапуск XRDP:

```bash
sudo systemctl restart xrdp
```

### Безопасность XRDP

**ВНИМАНИЕ:** Этот установочный скрипт разрешает удалённый вход под `root` и настраивает XRDP на прослушивание всех сетевых интерфейсов (`0.0.0.0`).

- Не открывайте порт `3389` напрямую в публичный интернет.
- Ограничьте входящие подключения с помощью Firewall или VPN.
- Используйте сложный и уникальный пароль.
- Для повседневной работы рекомендуется отдельная учётная запись вместо `root`.
- Регулярно обновляйте Ubuntu и XRDP.

Поддержка параметра `AllowRootLogin` может зависеть от версии XRDP. Проверьте конфигурацию и возможность входа на целевой версии Ubuntu.

Автор проекта не несёт ответственности за проблемы безопасности, возникшие вследствие неправильной настройки сервера.

**Примечание:** Этот установщик устанавливает только графическое окружение Ubuntu и XRDP. Для установки самого Forgotten-2 используйте `./setup.sh`, а для запуска проекта — `./start.sh`.

---

## Тесты

Большинство тестов — отдельные скрипты. Установка `pytest` не требуется.

```bash
python tests/access_applications.py
python tests/audio_processing.py
python tests/browser_ipc.py
python tests/linux_support.py

# Остальные тесты находятся в tests/
```

Веб-панель:

```bash
python -m unittest tests.test_webapp -v
```

Часть тестов импортирует `main.py`, поэтому нужны полные зависимости (`discord.py`, `davey`, `sounddevice`, Playwright).

Тесты браузеров и IPC можно запускать отдельно.

---

## Структура проекта

```text
main.py                     Discord-бот, аудиомост, панель, запись
access_applications.py      Заявки на доступ, роли, модерация
trial_subscription.py       Логика пробного периода и подписки
admin_tools.py              Помощники админ-панели
project_info.py             Название, ссылки и подпись проекта
browser_worker.cjs          Браузерный воркер Playwright/CDP
browser_ipc.py              Протокол Python <-> Node
browser_fingerprint.py/.cjs Генерация отпечатков браузеров
browser_network_diagnostics.cjs  Сетевая диагностика браузера
browser_proxy.py            Прокси для браузеров
browser_transport.cjs       Транспорт и навигация браузера
proxy_manager.py            Ротация WARP / Zyte / Oxylabs
linux_backend.py            Маршрутизация звука PulseAudio
system_audio_bridge.py      Захват системного звука
webapp/                     Веб-панель без Discord
extension/                  Стороннее расширение для капчи
nekto-client/               Отдельный консольный клиент
stand/                      Локальный стенд для проверки отпечатков
chrome-lite/                Сторонний помощник профилей Chrome (Windows)
tests/                      Тесты
```

Рабочие данные записываются в `data/`, `logs/`, `profiles/`, `recordings/` и `.tools/`.

**Все эти папки должны находиться в `.gitignore` и не должны попадать в репозиторий.**

---

## Безопасность

В локальных `.env`-файлах и старой документации раньше могли находиться настоящие секреты. Из отслеживаемых файлов они удалены и заменены заглушками.

Перед публикацией или передачей проекта обязательно перевыпустите:

- токены Discord (`DISCORD_TOKEN*`, `DISCORD_CONTROLLER_TOKEN`);
- ключи Zyte;
- ключи Oxylabs.

Правила безопасности:

1. Никогда не коммитьте `.env` и его копии.
2. Не публикуйте токены Discord, пароли, API-ключи и другие секретные данные.
3. Считайте `data/` (пользователи, хэши паролей, аудит) и `recordings/` приватными.
4. Ограничивайте доступ к серверу и файлам проекта.
5. Не запускайте удалённый рабочий стол с открытым доступом из публичного интернета.
6. Не отправляйте `.env`, `data/`, `profiles/` и записи в Issues или чаты поддержки.

Если вы случайно опубликовали секрет — сразу отзовите его у провайдера. Удаление файла из Git не делает старый коммит безопасным.

---

## Сторонние компоненты

Лицензия проекта покрывает только оригинальный код Forgotten-2. Следующие папки содержат сторонние или вендорные материалы и не обязательно покрываются лицензией проекта:

- `extension/` — расширение Chrome для капчи («CaptchaPlugin by Raptor»; происхождение и лицензия не указаны). Внутри также есть **onnxruntime-web** (MIT, Microsoft) и **SQLite в WebAssembly** (SQLite — public domain, обвязка MIT). Модели `*.onnx` и `db/captcha.sqlite` имеют неизвестное происхождение.
- `chrome-lite/` — отдельный набор PowerShell-скриптов для профилей Chrome и диагностики прокси; происхождение и лицензия не указаны.

Если вы перепубликуете репозиторий, проверьте право на распространение этих файлов. Если права нет — удалите `extension/` и `chrome-lite/` и установите расширение отдельно.

Зависимости Python и JavaScript устанавливаются из upstream-пакетов и сохраняют собственные лицензии.

---

## Лицензия

Проект распространяется под **Forgotten-2 Community License (F2CL) 1.0**.

Условия лицензии:

- Разрешено использовать, копировать и изменять проект.
- Разрешено коммерческое использование.
- Разрешено распространять оригинальные и изменённые версии.
- При распространении необходимо сохранить уведомления об авторских правах и текст лицензии.
- При распространении необходимо указать Forgotten-2 и добавить ссылку на оригинальный репозиторий: <https://github.com/FurBro-ai/Forgotten-2>
- Изменённые версии должны быть обозначены как изменённые и не должны выдаваться за оригинальный проект.
- Нет обязанности публиковать или раскрывать исходный код частных изменений, если они не распространяются.
- Использование названия и логотипа проекта не предоставляет права выдавать сторонний проект за официальный Forgotten-2.

Полный текст условий находится в файле [LICENSE](LICENSE).

F2CL — специальная лицензия проекта, а не стандартная лицензия MIT или другая одобренная OSI лицензия.

---

## Дисклеймер

Проект автоматизирует сторонний чат и записывает звук. Вы отвечаете за соблюдение правил Nekto.me, правил Discord, законов о записи и согласии, а также за конфиденциальность собеседников.

Записывайте разговоры только с согласия участников.

Авторы не дают никаких гарантий. Использование проекта осуществляется на ваш собственный риск.

---

Сделано с ❤️ для сообщества Forgotten-2.
