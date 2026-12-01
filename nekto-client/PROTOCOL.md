# Протокол im.nekto.me

Всё ниже снято с живого сервера и с клиентских бандлов `https://nekto.me/chat/js/app.*.js`
и `chunk-*.js`. Где факт не подтверждён — это написано прямо, без догадок.

## 1. Транспорт

| Параметр | Значение | Откуда |
|---|---|---|
| Socket-сервер | `https://im.nekto.me` | строка `VUE_APP_API_URL` и живой handshake |
| Путь | `/socket.io` | `VUE_APP_PATH_SOCKET:"/socket.io"` |
| REST (не нужен клиенту) | `https://im.nekto.me/api/v1/`, заголовок `chat-token` | `Ze="https://im.nekto.me/api/v1/"`, интерцептор |
| Engine.IO | 4 | живой ответ handshake |

Живой handshake (проверено):

```
GET https://im.nekto.me/socket.io/?EIO=4&transport=polling
0{"sid":"...","upgrades":["websocket"],"pingInterval":20000,"pingTimeout":10000}
```

`pingInterval` 20 с, `pingTimeout` 10 с — значит любое ожидание дольше 30 с без событий
считается мёртвым соединением. `upgrades:["websocket"]` — websocket поддерживается.

## 2. Конверт

Исходящие идут одним событием `action`, внутри которого лежит поле `action`:

```js
_send: function (e) { Ge && Ge.emit("action", e) }
```

Входящие приходят в двух видах, и это важно:

1. **Конверт `notice`** — на большинство действий. Имя настоящего события лежит в поле
   `notice`, данные — в `data`:

   ```json
   {"notice": "search.success", "data": {}}
   {"notice": "search.out",     "data": {}}
   {"notice": "error.code",     "data": {"id": 424, "description": "Auth token not found"}}
   ```

   Проверено вживую на `search.run` и на неверном токене.

2. **Именованное событие** — например `auth.successToken` приходит именно так, без конверта,
   когда токен принят.

Поэтому клиент сначала смотрит на `data.notice`, и только если это не строка — на имя пакета.
Иначе поиск, диалог и сообщения неразличимы: всё приходит как `notice`.

## 3. Авторизация

Клиент при первом заходе:

```json
{
  "action": "auth.getToken",
  "deviceType": 2,
  "version": 14,
  "t": 1794600886000,
  "timeZone": "Europe/Moscow",
  "locale": "ru",
  "isTouch": false,
  "safari": false
}
```

Сервер отвечает событием `notice` (проверено вживую):

```json
{
  "notice": {
    "data": {
      "id": 90513040,
      "tokenInfo": {"authToken": "…", "createTime": 1794600886},
      "statusInfo": {},
      "user": {},
      "config": {"adultEnabled": true, "rulesTalk": "…", "rulesAdult": "…"}
    }
  }
}
```

Именно `notice`, а не `auth.successToken`: `auth.successToken` в бандле — это подписка
компонента на успешную авторизацию по уже известному токену.

Повторный вход с известным токеном:

```json
{"action": "auth.sendToken", "token": "<authToken>", "version": 14, "t": 1794600886000,
 "timeZone": "Europe/Moscow", "locale": "ru", "isTouch": false, "safari": false}
```

Токен хранится в браузере в `localStorage["storage_v2"]` → `user.authToken` и дублируется
в cookie `chat_token_user`. Токен привязан к User-Agent: при несовпадении UA сервер
считает клиента новым.

## 4. Действия (клиент → сервер)

| action | Поля | Статус |
|---|---|---|
| `auth.getToken` | `deviceType`, мета | проверено вживую |
| `auth.sendToken` | `token`, мета | из бандла |
| `auth.setFpt` | `token`, `fpt`, `infoData` | из бандла, клиенту не нужно |
| `auth.logout` | — | из бандла |
| `search.run` | параметры поиска, см. §6 | из бандла |
| `search.sendOut` | — | из бандла |
| `dialog.info` | `dialogId` | из бандла |
| `dialog.setTyping` | `dialogId`, флаг | из бандла |
| `anon.message` | `dialogId`, `message`, `randomId`, `fileId` | из бандла |
| `anon.readMessages` | `dialogId`, `lastMessageId` | из бандла |
| `anon.leaveDialog` | `dialogId` | из бандла |
| `captcha.verify` | `solution`, `captchaType: 6` — картинка; `solution`, `hard: true` — reCAPTCHA | из бандла |

`captchaType: 6` — собственная картинка сайта, не reCAPTCHA. Ответ на неё уходит тем же
сокетом, отдельного HTTP-эндпоинта нет.

## 5. События (сервер → клиент)

| Событие | Что означает | Статус |
|---|---|---|
| `notice` | служебное уведомление; при первом входе отдаёт `tokenInfo.authToken` | проверено вживую |
| `notice` с `"notice":"error.code"` | код ошибки в `data.id`, текст в `data.description` | проверено вживую |
| `auth.successToken` | токен принят | из бандла |
| `search.success` | поиск запущен, клиент переходит в состояние «ищу» | проверено вживую |
| `search.out` | клиент выведен из поиска | из бандла |
| `dialog.opened` | диалог начался | из бандла |
| `dialog.closed` | диалог завершён; поле `close` — id того, кто закрыл | из бандла |
| `dialog.typing` | собеседник печатает | из бандла |
| `dialog.paid` | платный диалог | из бандла |
| `messages.new` | новое сообщение | из бандла |
| `captcha.verify` | сервер требует/подтверждает капчу | из бандла |
| `error_205`, `error_602`, `error_606` | ошибки; `606` — «Вы забанены в чате» | из бандла |

Формат ошибки (проверено на несуществующем токене):

```json
{"notice": "error.code", "data": {"id": 424, "description": "Auth token not found"}}
```

Код `424` — токен не найден: это протухший или скопированный с ошибкой токен. По этому
событию клиент падает сразу, не дожидаясь таймаута авторизации.

Точные поля `dialog.opened` и `messages.new` в бандле вычисляются из общего стора и
однозначно не читаются, поэтому клиент разбирает их терпимо: сначала пробует известные
ключи (`dialogId`, `message`, `text`, `id`, `from`), при неудаче печатает событие целиком.
Это не догадка о схеме, а отказ падать на незнакомом поле.

## 6. Параметры поиска

Стор сайта хранит их так:

```js
searchParams: {
  topic: "talk",                 // talk | adult | roles
  mySex: "",
  myAge: { talk: "", adult: "", roles: "" },   // строки вида "22,25"
  wishSexes: [],
  wishAges: { talk: [], adult: [] },           // массив строк вида "18,21"
  wishSexAdult: "",
  wishSexRoles: ""
}
```

Но **на провод уходит не стор**. Пакет собирает `searchPrepare` и передаёт в
`socketActions.search(e)`, где `e.action = "search.run"`. Форма — из бандла:

| Поле | Значение |
|---|---|
| `isAdult` | `true`, если тема «Флирт»; иначе поля нет |
| `role` | `true`, если тема «Ролка»; иначе поля нет |
| `mySex` | `m` или `f`; для «Ролки» с отключённым полом поля нет |
| `myAge` | `[от, до]` — числа, а не строка |
| `wishSex` | одно значение; `null`, если выбрано несколько собеседников |
| `wishAge` | массив пар `[[от, до], …]`; пустой массив, если не выбрано |

**Поля `topic` в пакете нет.** Именно на этом ломался первый вариант клиента: сервер
отвечал `{"notice":"error.code","data":{"id":500,"description":"Internal server error"}}`,
потому что получал незнакомые поля и не находил `myAge` числом. После перехода на форму
выше сервер отвечает `search.success`.

Проверенный пакет:

```json
{"action": "search.run", "mySex": "m", "myAge": [22, 25], "wishSex": "f",
 "wishAge": [[18, 21]], "version": 14, "t": 1794791854463,
 "timeZone": "Europe/Moscow", "locale": "ru", "isTouch": false, "safari": false}
```

Темы сервер называет `communication`/`adult`/`role` (видно в его конфиге в `notice`),
а стор — `talk`/`adult`/`roles`. Клиент принимает оба варианта и переводит в серверные.
## 7. Ограничения

Документации по адресу `https://im.nekto.me/docs/` нет: сервер отвечает `HTTP 400` с пустым
телом на любой GET, включая `/docs/`. Схема выше восстановлена из бандлов и одного живого
подключения, а не из документации.

## 8. Что происходит после search.success

`search.success` — это подтверждение «запрос принят», а не «собеседник найден». Пару
подбирает сервер, и клиенту приходит отдельное `dialog.opened`.

Проверено: пакет принимается, `search.success` приходит, `online.track {on:true}` сервер
не отвергает. **Не проверено: момент подбора пары.** Два своих клиента с
взаимодополняющими фильтрами (m ищет f, f ищет m, одинаковые возрастные диапазоны) за
60 секунд друг друга не получили — сервер не свёл две сессии с одного IP, либо ждёт
подтверждения, которое в браузере делает капча.

Поэтому клиент не делает вид, что всё хорошо: если за `search_timeout` секунд
`dialog.opened` не пришёл, он прямо пишет, что поиск идёт, но пары нет, и что вероятная
причина — нерешённая капча.
