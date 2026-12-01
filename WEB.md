# NektoBridge Web — панель без Discord

Часть проекта [Forgotten-2](https://github.com/FurBro-ai/Forgotten-2).

Веб-приложение, которое заменяет Discord-бота и панель управления. Вход,
управление собеседниками, звук и записи работают в обычном браузере. Discord
не используется: нет Discord-логина, ботов, серверов, каналов и голоса.

Старые файлы проекта (`main.py`, `access_applications.py`, `admin_tools.py`,
`extension/`, `stand/`, `.env` с Discord-токенами) оставлены как есть, но
веб-приложение их не требует. В боевом режиме переиспользуется только движок
браузеров и аудио из `main.py`.

## Быстрый старт (демо)

```bash
git clone https://github.com/FurBro-ai/Forgotten-2.git
cd Forgotten-2
cp .env.web.example .env.web
.venv-linux/bin/python -m pip install -r requirements-web.txt
.venv-linux/bin/python run_web.py
```

Если окружение ещё не создано, сначала выполните `./setup.sh`.

Откройте <http://127.0.0.1:3000> (или `http://IP-сервера:3000` из локальной сети). При первом запуске создаётся администратор.
Если пароль не задан через `WEB_ADMIN_PASSWORD`, он генерируется и печатается в
консоль, а также сохраняется в `data/web/initial-admin.txt`.

Демо-режим не запускает браузеры, не открывает сайты и не трогает
аудиоустройства. Он нужен, чтобы безопасно посмотреть интерфейс, роли, заявки
и записи. Звук в демо-режиме беззвучный.

## Боевой режим (настоящий Nekto.me)

```bash
.venv-linux/bin/python -m pip install -r requirements-web-real.txt
WEB_MODE=real .venv-linux/bin/python run_web.py
```

Что нужно:

- Linux с графическим сеансом (RDP/VNC) либо настроенный headless-браузер;
- установленный Google Chrome и Playwright-браузеры проекта;
- виртуальные аудиоустройства, которые использует старый движок
  (`sounddevice`, PulseAudio/PipeWire);
- `WEB_BROWSER_COUNT` от 1 до 5.

`WEB_MODE=auto` пытается создать боевой движок и при ошибке инициализации
откатывается в демо-режим. Ошибки запуска видны в журнале панели.

> `main.py` импортирует `discord`, `davey` и `discord.ext.voice_recv`, поэтому
> боевой режим тянет эти библиотеки. Они нужны только для импорта старого
> движка; веб-панель не выполняет вход в Discord и не подключается к голосовым
> каналам.

## Переменные окружения

Скопируйте `.env.web.example` в `.env.web`. `run_web.py` читает `.env.web`, а
затем legacy `.env`, не переопределяя уже заданные переменные.

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `WEB_MODE` | `demo` | `demo`, `real` или `auto` |
| `WEB_HOST` | `0.0.0.0` | Адрес прослушивания (все интерфейсы) |
| `WEB_PORT` | `3000` | Порт |
| `WEB_BROWSER_COUNT` | `2` | Число собеседников, 1–5 |
| `WEB_DATA_DIR` | `data/web` | Пользователи, сессии, заявки, журнал |
| `WEB_RECORDINGS_DIR` | `recordings/web` | WAV-записи веб-панели |
| `WEB_ADMIN_LOGIN` | `admin` | Логин первого администратора |
| `WEB_ADMIN_PASSWORD` | — | Пароль первого администратора |
| `WEB_OPEN_REGISTRATION` | `false` | Регистрация без приглашения |
| `WEB_SECURE_COOKIES` | `false` | Cookie только по HTTPS |
| `WEB_PUBLIC_ORIGIN` | — | Внешний origin за прокси |
| `WEB_TRUST_PROXY` | `false` | Доверять `X-Forwarded-For/Host/Proto` |
| `WEB_SESSION_TTL` | `43200` | Время жизни сессии, секунд |
| `WEB_START_TIMEOUT` | `600` | Таймаут запуска браузеров |
| `WEB_PRIVATE_BROWSERS` | `true` | Приватные профили браузеров |
| `WEB_OPEN_SITES` | `true` | Открывать Nekto.me при старте |

## Роли и доступ

- **admin** — всё: пользователи, приглашения, заявки, настройки сайта, аудит.
- **operator** — запуск моста, собеседники, фильтры, звук, микрофон, запись.
- **viewer** — просмотр состояния и прослушивание; без управления и микрофона.

Поток выдачи доступа:

1. Гость оставляет заявку на публичной странице.
2. Администратор одобряет её — создаётся одноразовое приглашение.
3. Пользователь регистрируется по коду приглашения.
4. Администратор может приостановить доступ, сменить роль или удалить аккаунт.

Пароли хранятся как PBKDF2-HMAC-SHA256 с солью. Сессии — серверные, в
HttpOnly-cookie; небезопасные запросы требуют CSRF-заголовок. Есть ограничение
попыток входа и регистрации по IP.

## Звук

- Сервер читает микс собеседников из аудио-роутера и отправляет моно PCM
  48 кГц по WebSocket `/api/audio`.
- Браузер проигрывает поток через Web Audio и показывает уровень.
- Микрофон браузера оцифровывается, переводится в стерео и отдаётся в тот же
  роутер, который использует старый движок.
- Запись пишется в WAV (моно, 48 кГц) в `recordings/web`. Старые `.opus`
  записи Discord в панели не показываются.
- Для микрофона на внешнем адресе нужен HTTPS (или `localhost`): браузеры
  блокируют `getUserMedia` на обычном HTTP.

## Данные

```
data/web/
  users.json          учётные записи
  invites.json        приглашения
  applications.json   заявки на доступ
  settings.json       тексты сайта и флаги
  audit.jsonl         аудит действий
  events.jsonl        журнал моста
  initial-admin.txt   пароль первого администратора (если сгенерирован)
recordings/web/
  *.wav
```

Файлы пишутся атомарно (временный файл + `os.replace`).

## API (кратко)

Публичные: `GET /health`, `GET /api/public`, `POST /api/applications`,
`POST /api/auth/login`, `POST /api/auth/register`.

После входа: `GET /api/state`, `GET /api/logs`, `GET /api/recordings`,
`GET/DELETE /api/recordings/{name}`, `POST /api/bridge/{start|stop|restart|monitor|microphone}`,
`GET/POST /api/legs/{n}/settings`, `POST /api/legs/{n}/{enable|search|next|disconnect}`,
`POST /api/recording/{start|stop}`, `GET /api/my/applications`,
`GET /api/auth/me`, `POST /api/auth/logout`, `POST /api/auth/password`.

Администратор: `/api/admin/users`, `/api/admin/invites`,
`/api/admin/applications`, `/api/admin/audit`, `/api/admin/settings`.

WebSocket: `/api/ws` (состояние и журнал), `/api/audio` (PCM).

## Проверка

```bash
.venv-linux/bin/python -m unittest tests.test_webapp -v
```

Тесты поднимают настоящее aiohttp-приложение через `TestServer` во временной
папке и проверяют вход, CSRF, роли, заявки, приглашения, мост, записи и
WebSocket-каналы.

## Внешний доступ и reverse proxy

По умолчанию сервер слушает `0.0.0.0:3000`, поэтому панель доступна из
локальной сети. Для интернета поставьте её за HTTPS-прокси:

1. Настройте Caddy/nginx на домен и HTTPS.
2. Проксируйте и HTTP, и WebSocket (`Upgrade`/`Connection`) на `127.0.0.1:3000`.
3. Включите `WEB_TRUST_PROXY=true`, чтобы панель принимала `X-Forwarded-For`,
   `X-Forwarded-Host` и `X-Forwarded-Proto` от прокси.
4. Укажите `WEB_PUBLIC_ORIGIN=https://ваш-домен` — он добавится к разрешённым
   Origin для API и WebSocket.
5. Включите `WEB_SECURE_COOKIES=true` (или доверяйте `X-Forwarded-Proto=https`).

Пример nginx:

```nginx
server {
    listen 443 ssl http2;
    server_name bridge.example.com;

    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 3600s;
    }
}
```

Пример Caddy:

```caddy
bridge.example.com {
    reverse_proxy 127.0.0.1:3000
}
```

Не включайте `WEB_TRUST_PROXY`, если сервер доступен напрямую: иначе клиент
сможет подделать IP и заголовки Origin.

Записи содержат голоса людей — храните папку записей с ограниченными правами.
