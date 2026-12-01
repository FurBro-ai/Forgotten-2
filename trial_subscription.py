import asyncio
import logging
import time
import os
import re
import json
import random
import hashlib
import math
import socket
from datetime import timedelta
from contextvars import ContextVar
from types import SimpleNamespace
from urllib.parse import urlsplit

import aiohttp

import discord


TRIAL_SECONDS = 2 * 24 * 60 * 60
LEGACY_TRIAL_SECONDS = 3 * 24 * 60 * 60
TRIAL_ROLE_ID = 1556257922172977222
OFFICIAL_GUILD_ID = 1309974606525894726
OFFICIAL_INVITE = 'https://discord.gg/qtFQgwKuzr'
PROJECT_GUILD_ID = 1555943272713822308
PROJECT_ACCESS_USER_ID = 1104462095963127878
log = logging.getLogger(__name__)
site_command_guard = ContextVar('site_command_guard', default=None)


def has_project_access(guild_id, user_id):
    return guild_id == PROJECT_GUILD_ID and user_id == PROJECT_ACCESS_USER_ID


def valid_promotion_text(value):
    return (isinstance(value, str) and bool(value.strip()) and '\0' not in value and '```' not in value
            and len(value.encode('utf-16-le', errors='surrogatepass')) <= 2032
            and not any(0xD800 <= ord(char) <= 0xDFFF for char in value))


async def guard_site_command():
    guard = site_command_guard.get()
    if guard:
        await guard()


def remaining_text(seconds):
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, seconds = divmod(rest, 60)
    return f'{days} д. {hours:02d}:{minutes:02d}:{seconds:02d}'


class TrialService:
    def __init__(self, fleet, authorize):
        self.fleet, self.authorize = fleet, authorize
        self.locks = {}
        self.task = None
        self.registered = False
        self.last_error = {}
        self.last_claim = {}
        self.check_slots = asyncio.Semaphore(3)
        self.refreshed_offers = set()

    @property
    def bot(self):
        return self.fleet.entries[0][0]

    def config(self, guild_id):
        return self.fleet.settings.guild(guild_id).setdefault('trial', {
            'role_id': TRIAL_ROLE_ID, 'tag_guild_id': int(guild_id), 'tag': 'Kapi',
            'required_guild_id': OFFICIAL_GUILD_ID, 'invite': OFFICIAL_INVITE,
            'members': {}, 'enabled': False})

    def configured_guilds(self):
        return [int(key) for key, value in list(self.fleet.settings.data.items())
                if key.isdecimal() and isinstance(value, dict) and isinstance(value.get('trial'), dict)]

    def start(self):
        if not self.registered:
            self.bot.add_view(TrialOfferView(self))
            self.registered = True
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._watch(), name='trial-subscriptions')

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    def role(self, guild, role_id):
        role = guild.get_role(int(role_id))
        if role is None:
            raise RuntimeError('Роль доступа не найдена. Выберите её в настройках сообщения.')
        me = guild.me
        if me is None or not me.guild_permissions.manage_roles:
            raise RuntimeError('Основному боту требуется право «Управлять ролями».')
        if role.is_default() or role.managed or not role < me.top_role:
            raise RuntimeError('Роль доступа должна быть обычной ролью ниже роли основного бота.')
        return role

    async def member(self, guild, user_id):
        cached = guild.get_member(user_id) if guild is not None and callable(getattr(guild, 'get_member', None)) else None
        if cached is not None:
            return cached
        try:
            return await guild.fetch_member(user_id)
        except discord.NotFound as error:
            if error.code == 10007:
                return None
            raise

    async def check_requirements(self, guild_id, user_id):
        config = self.config(guild_id)
        guild = self.bot.get_guild(guild_id)
        official = self.bot.get_guild(int(config['required_guild_id']))
        if guild is None or official is None:
            raise RuntimeError('Основной бот должен находиться на обоих серверах для проверки участия.')
        member = await self.member(guild, user_id)
        if member is None:
            return guild, None, 'Вы больше не участник сервера с пробной подпиской.'
        if await self.member(official, user_id) is None:
            return guild, member, 'Вы не состоите на официальном сервере. Вступите по ссылке из условий.'
        user = await self.bot.fetch_user(user_id)
        tag = user.primary_guild
        if not (tag.identity_enabled is True and tag.id == int(config['tag_guild_id']) and tag.tag == config['tag']):
            return guild, member, f'Добавьте тег **{config["tag"]}** этого сервера в профиль.'
        return guild, member, ''

    def save(self):
        self.fleet.settings.save()

    def migrate_record(self, record):
        if record.get('policy_version') == 2:
            return
        previous_duration = float(record.get('duration_seconds', LEGACY_TRIAL_SECONDS))
        used = max(0, previous_duration - float(record['remaining']))
        record['remaining'] = max(0, TRIAL_SECONDS - used)
        record['duration_seconds'] = TRIAL_SECONDS
        record['violations'] = int(record.get('violations', bool(record.get('pause_reason'))))
        if record['state'] == 'paused' and record.get('pause_reason'):
            record['pause_notice'] = True
        record['policy_version'] = 2
        self.save()

    def consume_time(self, record, now):
        if record['state'] == 'active':
            record['remaining'] = max(0, record['remaining'] - max(0, now-record['last_check']))
            record['last_check'] = now

    def offer_link(self, guild_id, record):
        reference = record.get('offer_message') or self.config(guild_id).get('last_message')
        if reference:
            return f'https://discord.com/channels/{int(guild_id)}/{int(reference["channel_id"])}/{int(reference["message_id"])}'
        return ''

    async def finish_record(self, guild, user_id, record):
        if record.get('role_owned'):
            member = await self.member(guild, user_id)
            await self.remove_trial_role(guild, member, record)
        await self.pause_notice(guild.id, user_id, self.config(guild.id), record)
        if record['state'] == 'revoked':
            return 'Пробный доступ отозван окончательно за повторное нарушение условий. Восстановить или получить его заново нельзя.'
        return 'Пробный период завершён. Получить его повторно нельзя.'

    async def remove_trial_role(self, guild, member, record):
        if not record.get('role_owned'):
            return
        role = guild.get_role(int(record['role_id']))
        if member is not None and role is not None and any(value.id == role.id for value in member.roles):
            await member.remove_roles(role, reason='KapiToshka: пробный период на паузе или завершён')
        record['role_owned'] = False
        self.save()

    async def pause_notice(self, guild_id, user_id, config, record):
        if not record.get('pause_notice'):
            return
        if record['state'] not in ('paused','revoked'):
            record['pause_notice'] = False
            self.save()
            return
        try:
            user = await self.bot.fetch_user(user_id)
            if record['state'] == 'revoked':
                message = ('🛑 **Пробный доступ KapiToshka отозван.**\n'
                           'Вы повторно убрали тег сервера или вышли с официального сервера. '
                           'Пробный период завершён окончательно; повторная активация недоступна.')
            else:
                link = self.offer_link(guild_id, record)
                action = f'[Откройте сообщение о доступе]({link})' if link else 'Откройте сообщение о пробном доступе на сервере'
                message = (f'⏸ **Ваш пробный доступ KapiToshka приостановлен.**\n'
                           f'Вы убрали тег **{config["tag"]}** или вышли с официального сервера.\n'
                           f'Осталось: **{remaining_text(record["remaining"])}**.\n\n'
                           f'Верните тег и [участие на официальном сервере]({config["invite"]}). '
                           f'{action} и нажмите **Получить → Проверить и подтвердить**.\n\n'
                           '**При повторном нарушении пробный доступ будет отозван окончательно.**')
            await user.send(message, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.NotFound):
            pass
        except discord.HTTPException:
            return
        record['pause_notice'] = False
        self.save()

    async def reconcile(self, guild_id, user_id, *, claim=False, offer_ref=None):
        async with self.locks.setdefault((guild_id, user_id), asyncio.Lock()):
            config = self.config(guild_id)
            record = config['members'].get(str(user_id))
            if not config.get('enabled') and record is None:
                raise RuntimeError('Пробный период пока не опубликован администратором.')
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                raise RuntimeError('Основной бот не видит сервер пробной подписки.')
            if record:
                self.migrate_record(record)
                if offer_ref and claim:
                    record['offer_message'] = dict(offer_ref)
                    self.save()
                if record['state'] in ('expired', 'revoked'):
                    return await self.finish_record(guild, user_id, record)
                if record['remaining'] <= 0 or record['state'] == 'active' and record['remaining'] <= max(0,time.time()-record['last_check']):
                    self.consume_time(record,time.time())
                    record['state'] = 'expired'
                    self.save()
                    return await self.finish_record(guild,user_id,record)
                if record['state'] == 'paused' and not claim:
                    if record.get('role_owned'):
                        await self.remove_trial_role(guild,await self.member(guild,user_id),record)
                    await self.pause_notice(guild_id,user_id,config,record)
                    return f'⏸ Пробный период на паузе. Осталось {remaining_text(record["remaining"])}. Нажмите «Получить» и подтвердите проверку условий.'
            guild, member, problem = await self.check_requirements(guild_id, user_id)
            now = time.time()
            if record:
                self.consume_time(record,now)
                if record['remaining'] <= 0:
                    record['state'] = 'expired'
                    self.save()
                    return await self.finish_record(guild,user_id,record)
            if problem:
                if record:
                    if record['state'] == 'active':
                        record['violations'] += 1
                        record['pause_notice'] = True
                    record['state'] = 'revoked' if record['violations'] >= 2 else 'paused'
                    if record['state'] == 'revoked':
                        record['remaining'] = 0
                    record['pause_reason'] = problem
                    self.save()
                    await self.remove_trial_role(guild, member, record)
                    await self.pause_notice(guild_id, user_id, config, record)
                    if record['state'] == 'revoked':
                        return 'Пробный доступ отозван окончательно за повторное нарушение условий. Получить его повторно нельзя.'
                    return f'⏸ Пробный период на паузе. Осталось {remaining_text(record["remaining"])}.\n{problem}'
                return problem
            if member.bot:
                raise RuntimeError('Пробный период доступен только людям.')
            if record is None:
                if not claim:
                    return ''
                role = self.role(guild, config['role_id'])
                if any(value.id == role.id for value in member.roles):
                    return 'У вас уже есть роль доступа. Она не будет заменена пробным периодом.'
                record = {'state': 'paused', 'remaining': TRIAL_SECONDS, 'last_check': now,
                          'role_id': role.id, 'role_owned': True, 'claimed_at': now,
                          'duration_seconds': TRIAL_SECONDS, 'policy_version': 2, 'violations': 0}
                if offer_ref:
                    record['offer_message'] = dict(offer_ref)
                config['members'][str(user_id)] = record
                # Persist entitlement before the request, making retries/restarts idempotent.
                self.save()
            activation = record['state'] != 'active'
            record['last_check'] = now
            if record['remaining'] <= 0:
                record['state'] = 'expired'
                self.save()
                await self.remove_trial_role(guild, member, record)
                return 'Пробный период завершён. Получить его повторно нельзя.'
            role = self.role(guild, record['role_id'])
            if not record.get('role_owned') and any(value.id == role.id for value in member.roles):
                self.save()
                return 'У вас уже есть роль доступа. Она не будет заменена пробным периодом.'
            if not any(value.id == role.id for value in member.roles):
                activation = True
                record['state'] = 'paused'
                record['role_owned'] = True
                self.save()
                await member.add_roles(role, reason='KapiToshka: однократный пробный период на 48 часов')
            record['state'] = 'active'
            record['pause_reason'] = ''
            record['pause_notice'] = False
            if activation:
                record['last_check'] = time.time()
            self.save()
            return f'✅ Пробный доступ активен. Осталось {remaining_text(record["remaining"])}.'

    async def _check_record(self, guild_id, user_id):
        async with self.check_slots:
            try:
                await self.reconcile(guild_id, user_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                key = guild_id, type(exc).__name__
                if time.monotonic() - self.last_error.get(key, -float('inf')) >= 60:
                    log.warning('Пробный период: проверка сервера %s будет повторена (%s).', guild_id, type(exc).__name__)
                    self.last_error[key] = time.monotonic()

    async def _watch(self):
        while not self.bot.is_closed():
            if self.bot.is_ready() and not getattr(self.bot, 'gateway_disconnected', False):
                await self.refresh_offers()
                jobs = [(guild_id, int(user_id)) for guild_id in self.configured_guilds()
                        for user_id, record in list(self.config(guild_id)['members'].items())
                        if record['state'] == 'active' or record.get('role_owned') or record.get('pause_notice') or record.get('policy_version') != 2]
                for offset in range(0, len(jobs), 3):
                    await asyncio.gather(*(self._check_record(*job) for job in jobs[offset:offset+3]))
            now = time.time()
            deadlines = [max(.1, record['remaining']-max(0,now-record['last_check']))
                         for guild_id in self.configured_guilds()
                         for record in self.config(guild_id)['members'].values() if record['state']=='active']
            await asyncio.sleep(min([30,*deadlines]))

    async def refresh_offers(self):
        for guild_id in self.configured_guilds():
            if guild_id in self.refreshed_offers:
                continue
            reference = self.config(guild_id).get('last_message')
            if not reference:
                self.refreshed_offers.add(guild_id)
                continue
            try:
                guild = self.bot.get_guild(guild_id)
                channel = guild.get_channel(int(reference['channel_id'])) if guild else None
                if channel is None:
                    continue
                message = await channel.fetch_message(int(reference['message_id']))
                if getattr(getattr(message, 'author', None), 'id', None) not in (None, getattr(getattr(self.bot, 'user', None), 'id', None)):
                    self.refreshed_offers.add(guild_id)
                    log.warning('Доступ: прежнее сообщение сервера %s принадлежит другому боту. Опубликуйте новое через /панель.', guild_id)
                    continue
                await message.edit(embed=self.offer_embed(guild_id),view=TrialOfferView(self),allowed_mentions=discord.AllowedMentions.none())
                self.refreshed_offers.add(guild_id)
            except discord.NotFound:
                self.refreshed_offers.add(guild_id)
            except discord.HTTPException as exc:
                key = guild_id,'offer'
                if time.monotonic()-self.last_error.get(key,-float('inf')) >= 60:
                    log.warning('Пробный доступ: сообщение сервера %s не обновлено (%s).',guild_id,type(exc).__name__)
                    self.last_error[key] = time.monotonic()

    def offer_embed(self, guild_id):
        embed = discord.Embed(title='🎁 Пробный доступ KapiToshka', color=0x57F287,
                              description=('**Два дня бесплатно — один раз для каждого участника.**\n\n'
                                           'Нажмите **Получить**, выполните условия и подтвердите проверку. '
                                           'После активации вам будет выдана роль доступа на **48 часов**.'))
        return embed

    def claim_embed(self, guild_id, status=None):
        config = self.config(guild_id)
        embed = discord.Embed(title='🎁 Получить пробный доступ', color=0x57F287,
                              description='**Выполните два условия:**')
        embed.add_field(name='🏷 Тег сервера',value=f'Добавьте тег **{config["tag"]}** этого сервера в свой профиль.',inline=False)
        embed.add_field(name='👥 Официальный сервер',value=f'[Вступите на сервер]({config["invite"]}) и оставайтесь на нём.',inline=False)
        embed.add_field(name='✅ Всё готово?',value='Нажмите **Проверить и подтвердить**. После успешной проверки вы получите 48 часов доступа. '
                        'Пробный период выдаётся один раз; продолжение сохраняет оставшееся время.',inline=False)
        embed.add_field(name='Условия доступа',value='Первое нарушение приостанавливает доступ. После повторного снятия тега или выхода с сервера доступ отзывается окончательно.',inline=False)
        if status:
            embed.add_field(name='Результат проверки',value=status[:1024],inline=False)
        return embed


class SiteUnavailable(RuntimeError):
    pass


class SiteHTTPError(RuntimeError):
    snapshot_errors = {
        'Invalid access status': 'некорректный статус доступа',
        'Invalid instructions': 'некорректные ссылки или текст инструкции',
        'Invalid membership requirements': 'некорректные данные об участии в серверах',
        'Invalid voice statistics': 'некорректная голосовая статистика',
    }

    def __init__(self, status, reason=None):
        self.status = status
        self.public_reason = self.snapshot_errors.get(reason) if isinstance(reason, str) else None
        super().__init__(f'HTTP {status}')


class SiteBridge:
    approval_channel = 1567326285917716531
    max_image = 4 * 1024 * 1024
    actions = {'bot.check', 'protection.set', 'settings.set', 'guild.settings', 'access.message.set', 'user.grant', 'user.revoke', 'user.block', 'user.unblock', 'application.approve', 'application.reject'}

    def __init__(self, service, environment=None):
        self.service = service
        self.fleet = service.fleet
        env = os.environ if environment is None else environment
        self.url = env.get('KAPITOSHKA_SITE_URL', '').strip().rstrip('/')
        self.secret = env.get('KAPITOSHKA_BRIDGE_SECRET', '').strip()
        self.guild_id = int(env.get('KAPITOSHKA_GUILD_ID', '') or PROJECT_GUILD_ID)
        self.enabled = bool(self.url and self.secret)
        if self.enabled:
            parsed = urlsplit(self.url)
            local = env.get('KAPITOSHKA_ALLOW_LOCAL_HTTP', '').lower() == 'true' and parsed.hostname in ('127.0.0.1', 'localhost', '::1')
            if parsed.scheme not in ('https', 'http') or parsed.scheme != 'https' and not local or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment or len(self.secret) < 32:
                raise ValueError('Нужен HTTPS origin сайта и отдельный секрет моста от 32 символов. HTTP разрешён только явно настроенному localhost.')
        self.task = None
        self.session = None
        self.changed = asyncio.Event()
        self.slots = asyncio.Semaphore(2)
        self.request_slots = asyncio.Semaphore(2)
        self.login_locks = {}
        self.command_lock = asyncio.Lock()
        self.seen = {}
        self.voice_initialized = False
        self.listeners = False
        self.last_state = 0
        self.last_voice = 0
        self.last_warning = -float('inf')
        self.status_cursor = 0
        self.status_retry = {}
        self.last_status_rejection = -float('inf')
        self.last_request = None
        self.member_cache_retry = {}
        self.membership_retry = {}

    @property
    def bot(self):
        return self.service.bot

    @property
    def data(self):
        data = self.fleet.settings.guild(self.guild_id).setdefault('site_bridge', {})
        for key in ('applications', 'commands', 'logins', 'users', 'voice', 'server_voice'):
            data.setdefault(key, {})
        return data

    def save(self):
        self.fleet.settings.save()

    def start(self):
        if not self.enabled and not getattr(self.service, 'multi_role_id', lambda _: 0)(self.guild_id):
            return
        if not self.listeners:
            self.bot.add_listener(self.voice_event, 'on_voice_state_update')
            self.bot.add_listener(self.member_event, 'on_member_join')
            self.bot.add_listener(self.member_event, 'on_member_remove')
            self.bot.add_listener(self.member_update, 'on_member_update')
            self.bot.add_listener(self.disconnected, 'on_disconnect')
            self.listeners = True
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run(), name='kapitoshka-site-bridge')

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        self.checkpoint_voice(final=True)
        self.voice_initialized = False
        if self.session:
            await self.session.close()
            self.session = None
        if self.listeners:
            for listener, name in ((self.voice_event, 'on_voice_state_update'), (self.member_event, 'on_member_join'),
                                   (self.member_event, 'on_member_remove'), (self.member_update, 'on_member_update'), (self.disconnected, 'on_disconnect')):
                self.bot.remove_listener(listener, name)
            self.listeners = False

    async def request(self, method, path, body=None, *, image=False):
        async with self.request_slots:
            self.last_request = method + ' ' + re.sub(r'[0-9a-f-]{16,}', '[id]', path.split('?', 1)[0], flags=re.I)
            async with self.session.request(method, self.url + path, json=body, allow_redirects=False) as response:
                if response.status >= 300:
                    reason = None
                    if response.status == 400 and path in ('/api/worker/status', '/api/worker/result'):
                        try:
                            raw = await response.content.read(1024)
                            data = json.loads(raw)
                            if isinstance(data, dict):
                                reason = data.get('error')
                        except (ValueError, aiohttp.ClientPayloadError):
                            pass
                    raise SiteHTTPError(response.status, reason)
                limit = self.max_image if image else 1024 * 1024
                if response.content_length is not None and response.content_length > limit:
                    raise SiteUnavailable('Ответ сайта превышает лимит.')
                chunks = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    chunks.extend(chunk)
                    if len(chunks) > limit:
                        raise SiteUnavailable('Ответ сайта превышает лимит.')
                if image:
                    if not chunks.startswith(b'\x89PNG\r\n\x1a\n'):
                        raise SiteUnavailable('Сайт не вернул PNG.')
                    return bytes(chunks)
                return json.loads(chunks)

    def fresh_task(self, task, kind=None):
        now = time.time() * 1000
        return (isinstance(task, dict) and (kind is None or task.get('kind') == kind)
                and isinstance(task.get('id'), str) and isinstance(task.get('lease'), str)
                and isinstance(task.get('expires'), (int, float)) and task['expires'] > now
                and isinstance(task.get('leaseUntil'), (int, float)) and task['leaseUntil'] > now)

    def task_fingerprint(self, task):
        body = {key: task.get(key) for key in ('id', 'guildId', 'action', 'payload', 'actorId', 'approvedBy')}
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    async def project(self, *, owner=False):
        guild = self.bot.get_guild(self.guild_id)
        if guild is None or not self.bot.is_ready() or getattr(self.bot, 'gateway_disconnected', False):
            raise SiteUnavailable('Нет подтверждённого соединения с Discord.')
        if owner:
            current = await self.bot.fetch_guild(self.guild_id)
            if not current.owner_id:
                raise SiteUnavailable('Владелец сервера не подтверждён.')
            return guild, current.owner_id
        return guild

    async def membership(self, guild, user_id):
        if guild is None or not self.bot.is_ready() or getattr(self.bot, 'gateway_disconnected', False):
            return None, None
        key = guild.id, user_id
        if time.monotonic() < self.membership_retry.get(key, 0):
            return None, None
        try:
            member = await self.service.member(guild, user_id)
            self.membership_retry.pop(key, None)
            return member is not None, member
        except (discord.HTTPException, OSError, TimeoutError):
            now = time.monotonic()
            if len(self.membership_retry) >= 2048:
                self.membership_retry = {entry: retry_at for entry, retry_at in self.membership_retry.items() if retry_at > now}
            self.membership_retry[key] = now + 60
            return None, None

    def sponsor_guild(self, guild_id):
        clients = [self.bot] + [candidate for candidate, _ in self.fleet.entries if candidate is not self.bot]
        found = [client.get_guild(guild_id) for client in clients if client.is_ready()
                 and not getattr(client, 'gateway_disconnected', False) and client.get_guild(guild_id) is not None]
        return next((guild for guild in found if getattr(guild, 'chunked', False)),
                    next((guild for guild in found if self.members_intent(guild)), found[0] if found else None))

    @staticmethod
    def members_intent(guild):
        intents = getattr(getattr(guild, '_state', None), '_intents', None)
        return bool(getattr(intents, 'members', True))

    async def member_cache(self, guild, *, required=False):
        if getattr(guild, 'chunked', True):
            return True
        ready = False
        if self.members_intent(guild) and time.monotonic() >= self.member_cache_retry.get(guild.id, 0):
            self.member_cache_retry[guild.id] = time.monotonic() + 60
            try:
                await asyncio.wait_for(guild.chunk(cache=True), timeout=15)
                ready = bool(guild.chunked)
            except (discord.ClientException, discord.HTTPException, asyncio.TimeoutError, OSError):
                pass
        if not ready and required:
            raise SiteUnavailable('Не удалось загрузить участников основного сервера Discord; проверьте Members Intent основного бота.')
        return ready

    async def snapshot(self, user_id):
        config = self.service.config(self.guild_id)
        guild = self.bot.get_guild(self.guild_id)
        sponsor = self.sponsor_guild(int(config['required_guild_id']))
        (project_member, member), (sponsor_member, _) = await asyncio.gather(self.membership(guild, user_id), self.membership(sponsor, user_id))
        record = config['members'].get(str(user_id), {})
        apps = sorted((a for a in config['applications'].values()
                       if a['user_id'] == user_id and a.get('access_type', 'standard') == 'standard'), key=lambda a: a['id'])
        latest = apps[-1] if apps else {}
        if has_project_access(self.guild_id, user_id):
            status = 'active'
        elif str(user_id) in config['blocks']:
            status = 'blocked'
        elif project_member is None:
            status = 'unknown'
        elif record.get('manual_revoked') or str(user_id) in config['revocations']:
            status = 'manual_revoked'
        elif project_member is False:
            status = 'paused' if record else 'none'
        elif any(r.id == int(record.get('role_id') or config['role_id']) for r in member.roles):
            if sponsor_member is None:
                status = 'unknown'
            else:
                status = 'active' if sponsor_member else 'paused'
        elif latest.get('activation_pending'):
            status = 'activation_pending'
        elif latest.get('status') == 'pending':
            status = 'pending'
        elif record.get('state') == 'paused':
            status = 'paused'
        elif record.get('state') in ('revoked', 'expired', 'active'):
            status = 'manual_revoked'
        elif latest.get('status') == 'approved':
            status = 'approved'
        elif latest.get('status') == 'rejected':
            status = 'rejected'
        else:
            status = 'none'
        result = {'userId': str(user_id), 'status': status,
                  'requirements': {'projectMember': project_member, 'sponsorMember': sponsor_member},
                  'instructions': {'projectInvite': config['project_invite'], 'sponsorInvite': config['invite'],
                                   'targetInvite': config['forgotten_invite'], 'promotionText': self.service.promotion_text(self.guild_id)},
                  'voice': self.voice_snapshot(user_id)}
        multi_role = getattr(self.service, 'multi_role_id', lambda _: 0)(self.guild_id)
        if multi_role:
            seconds = self.server_voice_snapshot(member)['totalSeconds'] if member else None
            result['multiAccess'] = {
                'voiceSeconds': seconds, 'requiredVoiceSeconds': 3600,
                'standardAccess': None if project_member is None else bool(
                    status != 'blocked' and member and (has_project_access(self.guild_id, user_id)
                    or any(role.id == int(config['role_id']) for role in member.roles))),
                'hasRole': None if project_member is None else bool(member and any(role.id == multi_role for role in member.roles)),
            }
        self.data.setdefault('snapshots', {})[str(user_id)] = {'status': status, 'at': time.time()}
        matches = [(wid, app) for wid, app in self.data['applications'].items() if app['user_id'] == user_id]
        for wid, link in sorted(matches, key=lambda item: item[1]['number'], reverse=True):
            app = config['applications'].get(str(link['number']))
            if app:
                access_type = app.get('access_type', 'standard')
                key = 'multiApplication' if access_type == 'multi' else 'application'
                result.setdefault(key, {'id': wid, 'status': app['status'], 'reason': app.get('reason') or None,
                                        'decidedAt': int(app['decided_at'] * 1000) if app.get('decided_at') else None,
                                        **({'accessType': 'multi'} if access_type == 'multi' else {})})
        return result

    def tracked_channels(self):
        result = {int(s['voice_channel_id']) for s in self.fleet.settings.guild(self.guild_id).get('bots', {}).values() if s.get('voice_channel_id')}
        for bot, _ in self.fleet.entries:
            result.update(vc.channel.id for vc in bot.voice_clients if vc.guild.id == self.guild_id and vc.channel)
        return result

    def track_user(self, user_id):
        self.data['users'][str(user_id)] = True
        self.changed.set()

    def voice_snapshot(self, user_id):
        value = self.data['voice'].get(str(user_id), {})
        return {'totalSeconds': max(0, int(value.get('total', 0))), 'sessionStartedAt': int(value['started'] * 1000) if value.get('started') else None}

    def voice_change(self, user_id, active, *, now=None, persist=True):
        now = time.time() if now is None else now
        value = self.data['voice'].setdefault(str(user_id), {'total': 0, 'started': None})
        if active and value.get('started') is None:
            value.update(started=now, checkpoint=now)
        elif not active and value.get('started') is not None:
            value['total'] += max(0, now - value['started'])
            value.update(started=None, checkpoint=now)
        self.track_user(user_id)
        if persist:
            self.save()

    def server_voice_snapshot(self, member):
        value = self.data['server_voice'].get(str(member.id), {})
        started = value.get('started')
        total = float(value.get('total', 0)) + (max(0, time.time() - started) if started else 0)
        channel = getattr(getattr(member, 'voice', None), 'channel', None)
        since = self.data.get('voice_tracking_since')
        return {'totalSeconds': max(0, int(total)) if since else None,
                'sessionStartedAt': int(started * 1000) if started else None,
                'inVoice': channel is not None, 'channelName': channel.name if channel else None,
                'trackedSince': int(since * 1000) if since else None}

    def server_voice_change(self, user_id, active, *, now=None, persist=True):
        now = time.time() if now is None else now
        value = self.data['server_voice'].setdefault(str(user_id), {'total': 0, 'started': None})
        if active and value.get('started') is None:
            value.update(started=now, checkpoint=now)
        elif not active and value.get('started') is not None:
            value['total'] += max(0, now - value['started'])
            value.update(started=None, checkpoint=now)
        if persist:
            self.save()

    async def initialize_voice(self):
        guild = await self.project()
        now = time.time()
        for value in list(self.data['voice'].values()) + list(self.data['server_voice'].values()):
            if value.get('started'):
                value['total'] += max(0, value.get('checkpoint', value['started']) - value['started'])
                value['started'] = None
        self.data.setdefault('voice_tracking_since', now)
        for channel in list(guild.voice_channels) + list(guild.stage_channels):
            for member in channel.members:
                if not member.bot:
                    self.server_voice_change(member.id, True, now=now, persist=False)
            if channel.id in self.tracked_channels():
                for member in channel.members:
                    if not member.bot:
                        self.voice_change(member.id, True, now=now, persist=False)
        self.voice_initialized = True
        self.save()

    async def disconnected(self):
        if self.voice_initialized:
            for value in list(self.data['voice'].values()) + list(self.data['server_voice'].values()):
                if value.get('started'):
                    value['total'] += max(0, value.get('checkpoint', value['started']) - value['started'])
                    value['started'] = None
            self.voice_initialized = False
            self.save()
        self.seen.clear()
        self.status_retry.clear()

    def checkpoint_voice(self, *, final=False):
        if not self.voice_initialized:
            return
        now = time.time()
        for value in list(self.data['voice'].values()) + list(self.data['server_voice'].values()):
            if value.get('started'):
                if final:
                    value['total'] += max(0, now - value['started'])
                    value['started'] = None
                value['checkpoint'] = now
        self.save()

    async def voice_event(self, member, before, after):
        if member.guild.id != self.guild_id or member.bot or not self.voice_initialized:
            return
        channels = self.tracked_channels()
        if before.channel == after.channel:
            return
        self.server_voice_change(member.id, after.channel is not None, persist=False)
        self.voice_change(member.id, bool(after.channel and after.channel.id in channels))

    async def member_event(self, member):
        config = self.service.config(self.guild_id)
        if member.guild.id in (self.guild_id, int(config['required_guild_id'])):
            self.membership_retry.pop((member.guild.id, member.id), None)
            self.seen.pop(str(member.id), None)
            self.status_retry.pop(str(member.id), None)
            self.track_user(member.id)

    async def member_update(self, before, after):
        if before.roles != after.roles:
            await self.member_event(after)

    async def user_task(self, task):
        if not self.fresh_task(task) or task.get('kind') not in ('sync', 'application') or not re.fullmatch(r'\d{16,22}', str(task.get('userId', ''))):
            return
        uid = int(task['userId'])
        self.track_user(uid)
        self.save()
        extra = {}
        if task['kind'] == 'application':
            if not re.fullmatch(r'[a-f0-9-]{36}', task['id']):
                return
            access_type = task.get('accessType', 'standard')
            if access_type not in ('standard', 'multi'):
                return
            previous = self.data.get('results', {}).get(task['id'])
            if previous and previous.get('applicationStatus') == 'failed':
                result = await self.snapshot(uid)
                result.pop('application', None)
                result.pop('multiApplication', None)
                result.update({key: previous.get(key) for key in ('applicationStatus', 'number', 'reason')}, id=task['id'], lease=task['lease'])
                if access_type == 'multi':
                    result['accessType'] = 'multi'
                await self.request('POST', '/api/worker/result', result)
                self.data['results'].pop(task['id'], None)
                self.save()
                return
            config = self.service.config(self.guild_id)
            marker = 'kapitoshka-web:' + task['id']
            app = next((a for a in config['applications'].values() if a.get('screenshot_source') == marker), None)
            link = self.data['applications'].get(task['id'])
            if link:
                if link['user_id'] != uid:
                    raise SiteUnavailable('Несовпадение владельца заявки.')
                app = config['applications'].get(str(link['number']))
            try:
                if app and app['user_id'] != uid:
                    raise SiteUnavailable('Несовпадение владельца заявки.')
                if app and app.get('access_type', 'standard') != access_type:
                    raise SiteUnavailable('Несовпадение типа заявки.')
                if access_type == 'multi':
                    if not app or app['status'] == 'pending' and not app.get('message_id'):
                        app = await self.service.submit_multi(self.guild_id, uid, source=marker)
                elif not app or app['status'] == 'pending' and not app.get('message_id'):
                    image = await self.request('GET', '/api/worker/screenshots/' + task['id'], image=True)
                    attachment = SimpleNamespace(size=len(image), url=marker)
                    async def read():
                        return image
                    attachment.read = read
                    await self.service.submit(self.guild_id, uid, attachment)
                    app = next((a for a in config['applications'].values() if a.get('screenshot_source') == marker), None) or self.service.pending(self.guild_id, uid)
                if not app:
                    raise SiteUnavailable('Заявка ещё не сохранена.')
                self.data['applications'][task['id']] = {'user_id': uid, 'number': app['id']}
                self.save()
                extra = {'applicationStatus': app['status'], 'number': f'#{app["id"]:04d}', 'reason': (app.get('reason') or '')[:500] or None}
                if app.get('decided_at'):
                    extra['decidedAt'] = int(app['decided_at'] * 1000)
            except RuntimeError as exc:
                if isinstance(exc, (SiteUnavailable, SiteHTTPError)):
                    raise
                extra = {'applicationStatus': 'failed', 'reason': str(exc)[:500], 'number': None}
        result = await self.snapshot(uid)
        result.pop('application', None)
        result.pop('multiApplication', None)
        if task.get('accessType') == 'multi':
            result['accessType'] = 'multi'
        result.update(extra, id=task['id'], lease=task['lease'])
        self.data.setdefault('results', {})[task['id']] = result
        self.save()
        await self.request('POST', '/api/worker/result', result)
        self.data.setdefault('results', {}).pop(task['id'], None)
        self.save()

    async def push_statuses(self):
        config = self.service.config(self.guild_id)
        ids = list(self.data['users'])
        if not ids:
            return
        offset = self.status_cursor % len(ids)
        ids = ids[offset:] + ids[:offset]
        attempted = 0
        for uid in ids:
            self.status_cursor += 1
            if self.status_retry.get(uid, 0) > time.monotonic():
                continue
            local = {'record': config['members'].get(uid), 'block': config['blocks'].get(uid),
                     'revocation': config['revocations'].get(uid), 'roles': config['role_memory'].get(uid),
                     'apps': [a for a in config['applications'].values() if str(a['user_id']) == uid],
                     'voice': self.data['voice'].get(uid), 'instructions': [config['invite'], config['forgotten_invite'], config['project_invite'], self.service.promotion_text(self.guild_id)]}
            if getattr(self.service, 'multi_role_id', lambda _: 0)(self.guild_id):
                voice = self.data['server_voice'].get(uid, {})
                local['multi_voice'] = [voice.get('total'), voice.get('started'), voice.get('checkpoint')]
            signature = hashlib.sha256(json.dumps(local, sort_keys=True).encode()).hexdigest()
            if self.seen.get(uid) == signature:
                continue
            if attempted >= 4:
                self.status_cursor -= 1
                break
            attempted += 1
            try:
                snapshot = await self.snapshot(int(uid))
                await self.request('POST', '/api/worker/status', snapshot)
                if None not in snapshot['requirements'].values():
                    self.seen[uid] = signature
                    self.status_retry.pop(uid, None)
                else:
                    self.status_retry[uid] = time.monotonic() + 15
            except SiteHTTPError as exc:
                if exc.status != 400:
                    raise
                now = time.monotonic()
                self.status_retry[uid] = now + 60
                if now - self.last_status_rejection >= 60:
                    log.warning('Сайт KapiToshka: один статус отклонён (POST /api/worker/status): %s. Остальные статусы продолжат обновляться.',
                                self.failure_reason(exc))
                    self.last_status_rejection = now
            except SiteUnavailable:
                continue

    async def approval_target(self):
        guild, owner_id = await self.project(owner=True)
        channel = await self.service.channel(guild.id, self.approval_channel)
        if channel.guild.id != guild.id:
            raise SiteUnavailable('Канал подтверждения принадлежит другому серверу.')
        return guild, owner_id, channel

    async def admin_state(self):
        guild, owner_id, _ = await self.approval_target()
        settings = self.fleet.settings.guild(guild.id)
        bots = []
        for bot, _ in self.fleet.entries[:50]:
            config = self.fleet.settings.bot(guild.id, bot.slot)
            bots.append({'slot': bot.slot, 'name': getattr(getattr(bot, 'user', None), 'display_name', f'Бот {bot.slot}'),
                         'online': bot.is_ready() and not bot.gateway_disconnected and not bot.stopping,
                         'protection': bool(config.get('empty_voice_protection', False)), 'audioReady': bool(bot.manager.audio_ready),
                         'latencyMs': round(bot.latency * 1000) if isinstance(getattr(bot, 'latency', None), (int, float)) and math.isfinite(bot.latency) and bot.latency >= 0 else None,
                         'voiceChannelId': str(config['voice_channel_id']) if config.get('voice_channel_id') else None,
                         'panelChannelId': str(config['panel_channel_id']) if config.get('panel_channel_id') else None,
                         'roleIds': [str(r) for r in config.get('role_ids', [])]})
        config = self.service.config(guild.id)
        users = []
        sponsor = self.sponsor_guild(int(config['required_guild_id']))
        if sponsor is not None and not await self.member_cache(sponsor):
            sponsor = None
        await self.member_cache(guild, required=True)
        members = getattr(guild, 'members', None)
        if isinstance(members, dict):
            members = members.values()
        ids = {str(member.id) for member in members if not member.bot} if members is not None else set(self.data['users']) | set(config['members']) | set(config['blocks'])
        pending_ids = {str(app['user_id']) for app in config['applications'].values()
                       if app['status'] == 'pending' and app.get('access_type', 'standard') == 'standard'}
        for position, uid in enumerate(sorted(ids)[:5000]):
            if position % 100 == 0:
                await asyncio.sleep(0)
            member = guild.get_member(int(uid))
            if member is None or member.bot:
                continue
            sponsor_member = sponsor.get_member(int(uid)) if sponsor is not None and sponsor.chunked else None
            sponsor_known = sponsor is not None and sponsor.chunked
            snapshot = self.data.get('snapshots', {}).get(uid, {})
            status = snapshot.get('status', 'unknown') if snapshot.get('at', 0) > time.time() - 90 else 'unknown'
            if status == 'unknown' and uid in pending_ids:
                status = 'pending'
            elif status == 'unknown' and member is not None and not any(role.id == int(config['role_id']) for role in member.roles):
                status = 'none'
            if uid in config['blocks']:
                status = 'blocked'
            if status in ('approved', 'activation_pending', 'revoked'):
                status = 'pending' if status != 'revoked' else 'manual_revoked'
            users.append({'id': uid, 'name': member.display_name if member else uid, 'status': status,
                          'username': member.name if member else None, 'globalName': getattr(member, 'global_name', None),
                          'nickname': getattr(member, 'nick', None),
                          'avatar': str(member.display_avatar.with_size(64).with_static_format('webp')) if member else None,
                          'voice': self.server_voice_snapshot(member),
                          'sponsor': {'member': sponsor_member is not None if sponsor_known else None,
                                      'joinedAt': int(sponsor_member.joined_at.timestamp() * 1000) if getattr(sponsor_member, 'joined_at', None) else None,
                                      'checkedAt': int(time.time() * 1000)},
                          'bot': bool(getattr(member, 'bot', False)),
                          'joinedAt': int(member.joined_at.timestamp() * 1000) if getattr(member, 'joined_at', None) else None,
                          'roles': [{'id': str(role.id), 'name': role.name, 'color': str(role.color)} for role in getattr(member, 'roles', ()) if role.id != guild.id]})
        links = {v['number']: k for k, v in self.data['applications'].items()}
        apps = [{'userId': str(a['user_id']), 'name': a['display_name'], 'number': f'#{a["id"]:04d}',
                 'accessType': a.get('access_type', 'standard'),
                 'status': a['status'], 'reason': a.get('reason', '')[:500], 'webId': links.get(a['id']),
                 'imageUrl': (a.get('image_url') or a.get('screenshot_source')) if a.get('access_type') != 'multi' else None,
                 'createdAt': int(a['submitted_at'] * 1000) if a.get('submitted_at') else None,
                 'accountCreatedAt': int(a['account_created_at'] * 1000) if a.get('account_created_at') else None}
                for a in sorted(config['applications'].values(), key=lambda a: (a['status'] != 'pending', -a['id']))[:100]]
        dangerous = ('administrator', 'manage_guild', 'manage_roles', 'manage_channels', 'kick_members', 'ban_members', 'manage_webhooks', 'moderate_members')
        roles = [{'id': str(role.id), 'name': role.name, 'color': str(role.color), 'managed': role.managed,
                  'assignable': role.is_assignable() and not any(getattr(role.permissions, flag, False) for flag in dangerous)} for role in reversed(guild.roles)]
        channels = [{'id': str(channel.id), 'name': channel.name, 'type': 'voice' if isinstance(channel, discord.VoiceChannel) else 'stage' if isinstance(channel, discord.StageChannel) else 'text'}
                    for channel in guild.channels if isinstance(channel, (discord.VoiceChannel, discord.StageChannel, discord.TextChannel))]
        body = {'bridgeVersion': 3, 'roles': roles, 'channels': channels,
                'accessPolicy': {'roleId': str(config['role_id']), 'sponsorGuildId': str(config['required_guild_id']),
                                 'sponsorInvite': config['invite'], 'projectInvite': config.get('project_invite'), 'targetInvite': config.get('forgotten_invite')}, 'guildId': str(guild.id), 'guildName': guild.name, 'ownerId': str(owner_id),
                'approvalChannelId': str(self.approval_channel), 'errorChannelId': str(settings['error_channel_id']) if settings.get('error_channel_id') else None,
                'bots': bots, 'users': users, 'applications': apps}
        body['accessPolicy']['promotionText'] = self.service.promotion_text(guild.id)
        await self.request('POST', '/api/worker/admin/state', body)
        self.last_state = time.monotonic()

    def login_view(self, task_id, disabled=False, approved=False):
        view = discord.ui.View(timeout=None)
        choices = [('revoked', 'Снять доступ', discord.ButtonStyle.danger)] if approved else [('approved', 'Подтвердить', discord.ButtonStyle.success), ('rejected', 'Отказать', discord.ButtonStyle.danger)]
        for decision, label, style in choices:
            button = discord.ui.Button(label=label, style=style, custom_id=f'kapi:web:{decision}:{task_id}', disabled=disabled)
            async def callback(interaction, decision=decision):
                if decision == 'revoked':
                    await self.revoke_login(interaction, task_id)
                else:
                    await self.login_decision(interaction, task_id, decision)
            button.callback = callback
            view.add_item(button)
        return view

    async def login_message(self, task):
        if not self.fresh_task(task, 'admin_login') or task.get('channelId') != str(self.approval_channel) or not re.fullmatch(r'[a-f0-9-]{36}', task['id']):
            return
        guild, _, channel = await self.approval_target()
        lock = self.login_locks.setdefault(task['id'], asyncio.Lock())
        async with lock:
            saved = self.data['logins'].setdefault(task['id'], {})
            if saved.get('decision'):
                return
            saved.update({key: task[key] for key in ('id', 'userId', 'userName', 'userEmail', 'createdAt', 'expires', 'lease', 'leaseUntil', 'client') if key in task})
            saved['disabled'] = False
            saved['guildId'], saved['channelId'] = str(guild.id), str(channel.id)
            self.save()
            view = self.login_view(task['id'])
            if saved.get('message_id'):
                try:
                    message = await channel.fetch_message(saved['message_id'])
                    await message.edit(embed=self.login_embed(saved), view=view, allowed_mentions=discord.AllowedMentions.none())
                except discord.NotFound:
                    saved['decision'] = 'message_deleted'
                    self.save()
                    return
                self.bot.add_view(view, message_id=saved['message_id'])
                return
            if saved.get('sending'):
                async for message in channel.history(limit=None, after=discord.utils.utcnow() - timedelta(minutes=15)):
                    if message.author.id == self.bot.user.id and any(e.footer.text == task['id'] for e in message.embeds):
                        saved['message_id'] = message.id
                        self.save()
                        self.bot.add_view(view, message_id=message.id)
                        await message.edit(embed=self.login_embed(saved), view=view, allowed_mentions=discord.AllowedMentions.none())
                        return
            embed = self.login_embed(saved)
            saved['sending'] = True
            self.save()
            message = await channel.send(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
            saved.update(message_id=message.id, sending=False)
            self.save()

    def login_embed(self, saved):
        approved = saved.get('decision') == 'approved'
        embed = discord.Embed(title='Доступ к панели KapiToshka' if approved else 'Подтвердить вход в панель KapiToshka?',
                              color=0x80B58C if approved else 0xDCA666,
                              description=f'**Пользователь:** {discord.utils.escape_mentions(str(saved.get("userName", "")))[:150]}\n**Discord ID:** `{saved["userId"]}`')
        client = saved.get('client') or {}
        embed.add_field(name='Email', value=discord.utils.escape_mentions(discord.utils.escape_markdown(str(saved.get('userEmail') or 'Не предоставлен')))[:254], inline=False)
        embed.add_field(name='IP соединения', value=str(client.get('ip') or 'Недоступен')[:100])
        embed.add_field(name='Источник', value=discord.utils.escape_markdown(str(client.get('source') or 'Прямой вход'))[:180])
        embed.add_field(name='Браузер', value=discord.utils.escape_markdown(str(client.get('userAgent') or 'Не передан'))[:180], inline=False)
        if approved:
            embed.add_field(name='Доступ подтверждён', value=f'<t:{int(saved.get("approvedAt", saved["createdAt"]) / 1000)}:f>')
        else:
            embed.add_field(name='Запрос создан', value=f'<t:{int(saved["createdAt"] / 1000)}:f>')
        embed.add_field(name='Действует до', value=f'<t:{int(saved["expires"] / 1000)}:f>')
        embed.set_footer(text=saved['id'])
        return embed

    async def disable_login(self, task_id):
        saved = self.data['logins'][task_id]
        if saved.get('message_id') and not saved.get('removed'):
            channel = await self.service.channel(self.guild_id, self.approval_channel)
            try:
                message = await channel.fetch_message(saved['message_id'])
                await message.delete()
            except discord.NotFound:
                pass
            saved.update(disabled=True, removed=True)
            self.save()

    async def update_login_message(self, task_id):
        saved = self.data['logins'][task_id]
        channel = await self.service.channel(self.guild_id, self.approval_channel)
        try:
            message = await channel.fetch_message(saved['message_id'])
            view = self.login_view(task_id, approved=True)
            await message.edit(embed=self.login_embed(saved), view=view, allowed_mentions=discord.AllowedMentions.none())
            self.bot.add_view(view, message_id=message.id)
            saved['active_view'] = True
            self.save()
        except discord.NotFound:
            saved['removed'] = True
            self.save()

    async def reconcile_logins(self):
        ids = [tid for tid, saved in self.data['logins'].items() if saved.get('message_id') and not saved.get('removed')][:100]
        if not ids:
            return
        result = await self.request('POST', '/api/worker/admin/logins', {'ids': ids})
        for item in result.get('logins', []):
            tid = item.get('id')
            if tid not in ids:
                continue
            saved = self.data['logins'][tid]
            if item['state'] == 'approved':
                changed = saved.get('decision') != 'approved' or not saved.get('active_view')
                saved.update(decision='approved', approvedAt=item.get('approvedAt') or saved.get('createdAt'), expires=item['expires'])
                self.save()
                if changed:
                    await self.update_login_message(tid)
            elif item['state'] != 'pending':
                await self.disable_login(tid)

    async def revoke_login(self, interaction, task_id):
        await interaction.response.defer(ephemeral=True)
        lock = self.login_locks.setdefault(task_id, asyncio.Lock())
        async with lock:
            try:
                saved = self.data['logins'].get(task_id)
                guild, owner_id, channel = await self.approval_target()
                if not saved or saved.get('decision') != 'approved' or interaction.guild_id != guild.id or interaction.channel_id != channel.id or interaction.user.id != owner_id or getattr(interaction.message, 'id', None) != saved.get('message_id'):
                    await interaction.followup.send('Снять доступ может только владелец сервера.', ephemeral=True)
                    return
                await self.admin_state()
                await self.request('POST', '/api/worker/admin/revoke', {'id': task_id, 'guildId': str(guild.id), 'approvedBy': str(owner_id)})
                saved['decision'] = 'revoked'
                self.save()
                await self.disable_login(task_id)
                await interaction.followup.send('Доступ к панели снят.', ephemeral=True)
            except (SiteUnavailable, SiteHTTPError, aiohttp.ClientError, discord.HTTPException, OSError, TimeoutError):
                await interaction.followup.send('Не удалось завершить действие. Проверьте связь с сайтом.', ephemeral=True)

    async def login_decision(self, interaction, task_id, decision):
        await interaction.response.defer(ephemeral=True)
        lock = self.login_locks.setdefault(task_id, asyncio.Lock())
        async with lock:
            saved = self.data['logins'].get(task_id)
            try:
                guild, owner_id, channel = await self.approval_target()
                if (not saved or saved.get('decision') or not self.fresh_task(saved)
                        or interaction.guild_id != guild.id or interaction.channel_id != channel.id
                        or str(guild.id) != saved['guildId'] or interaction.user.id != owner_id
                        or getattr(interaction.message, 'id', None) != saved.get('message_id')):
                    await interaction.followup.send('Запрос устарел или у вас нет права подтверждения.', ephemeral=True)
                    return
                await self.admin_state()
                result = await self.request('POST', '/api/worker/admin/decision', {'id': task_id, 'lease': saved['lease'],
                                   'decision': decision, 'approvedBy': str(owner_id), 'guildId': str(guild.id)})
                saved['decision'] = decision
                self.save()
                if decision == 'approved':
                    saved.update(approvedAt=result.get('approvedAt') or int(time.time() * 1000), expires=result.get('expires', saved['expires']))
                    self.save()
                    await self.update_login_message(task_id)
                else:
                    await self.disable_login(task_id)
                await interaction.followup.send('Вход подтверждён.' if decision == 'approved' else 'Во входе отказано.', ephemeral=True)
            except SiteHTTPError as exc:
                if exc.status in (403, 409):
                    if saved:
                        saved['decision'] = 'expired'
                        self.save()
                        await self.disable_login(task_id)
                    message = 'Запрос отменён, истёк или уже рассмотрен. Создайте новый на сайте.'
                else:
                    message = 'Сайт временно недоступен. Подтверждение не выполнено.'
                await interaction.followup.send(message, ephemeral=True)
            except (SiteUnavailable, aiohttp.ClientError, discord.HTTPException, OSError, TimeoutError):
                await interaction.followup.send('Проверка временно недоступна. Доступ к панели не выдан.', ephemeral=True)

    async def validate_command(self, task):
        if not self.fresh_task(task, 'admin_command') or task.get('guildId') != str(self.guild_id):
            raise SiteUnavailable('Команда истекла или относится к другому серверу.')
        guild, owner_id, _ = await self.approval_target()
        if task.get('approvedBy') != str(owner_id):
            raise SiteUnavailable('Владелец сервера изменился.')
        await self.admin_state()
        result = await self.request('GET', '/api/worker/admin/validate?id=' + task['id'])
        if result.get('valid') is not True:
            raise SiteUnavailable('Подтверждение панели больше не действует.')
        actor = await self.service.member(guild, int(task['actorId']))
        if actor is None:
            raise SiteUnavailable('Пользователь панели покинул сервер.')
        return guild, actor

    async def execute_command(self, task):
        guild, actor = await self.validate_command(task)
        action, payload = task['action'], task['payload']
        if action not in self.actions or not isinstance(payload, dict):
            raise SiteUnavailable('Неизвестная команда.')
        if action.startswith(('user.', 'application.')):
            reason = payload.get('reason')
            if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
                raise SiteUnavailable('Укажите причину от 3 до 500 символов.')
            if action.startswith('user.'):
                if not re.fullmatch(r'\d{16,22}', str(payload.get('userId', ''))):
                    raise SiteUnavailable('Неверный ID пользователя.')
                uid = int(payload['userId'])
                self.track_user(uid)
                if action == 'user.grant':
                    await self.service.grant_access(guild.id, uid, actor, reason)
                    result = await self.snapshot(uid)
                    if result['status'] != 'active':
                        raise SiteUnavailable('Доступ не активирован. Проверьте условия и решение заявки.')
                elif action == 'user.revoke':
                    await self.service.revoke(guild.id, uid, actor, reason)
                elif action == 'user.block':
                    await self.service.block(guild.id, uid, actor, reason)
                else:
                    await self.service.unblock_access(guild.id, uid, actor, reason)
            else:
                if not re.fullmatch(r'#\d{4,}', str(payload.get('number', ''))):
                    raise SiteUnavailable('Неверный номер заявки.')
                number = int(payload['number'][1:])
                app = self.service.config(guild.id)['applications'].get(str(number))
                if not app:
                    raise SiteUnavailable('Заявка не найдена на этом сервере.')
                self.track_user(app['user_id'])
                decision = 'approved' if action.endswith('approve') else 'rejected'
                if app['status'] not in ('pending', decision):
                    raise SiteUnavailable('Заявка уже рассмотрена с другим решением.')
                await self.service.decide(guild.id, number, actor, decision, reason=reason)
                if app['status'] != decision:
                    raise SiteUnavailable('Решение ещё не завершено. Проверьте заявку в Discord.')
            return
        if action == 'access.message.set':
            value = payload.get('promotionText')
            if not valid_promotion_text(value):
                raise SiteUnavailable('Введи текст до 1016 символов без тройных обратных кавычек.')
            await self.validate_command(task)
            config = self.service.config(guild.id)
            previous = config.get('promotion_text')
            config['promotion_text'] = value
            try:
                self.service.save()
            except OSError:
                if previous is None:
                    config.pop('promotion_text', None)
                else:
                    config['promotion_text'] = previous
                raise
            return
        if action == 'guild.settings':
            cid = payload.get('errorChannelId')
            if cid is not None and not re.fullmatch(r'\d{16,22}', str(cid)):
                raise SiteUnavailable('Некорректный ID канала ошибок.')
            channel = guild.get_channel(int(cid)) if cid else None
            if cid and (not isinstance(channel, discord.TextChannel) or channel.guild.id != guild.id):
                raise SiteUnavailable('Канал ошибок не найден на сервере.')
            config = self.service.config(guild.id)
            updates = {}
            if 'accessRoleId' in payload:
                role = self.service.role(guild, payload['accessRoleId'])
                dangerous = ('administrator', 'manage_guild', 'manage_roles', 'manage_channels', 'kick_members', 'ban_members', 'manage_webhooks', 'moderate_members')
                if any(getattr(role.permissions, flag, False) for flag in dangerous):
                    raise SiteUnavailable('Для доступа нельзя выбирать административную роль.')
                updates['role_id'] = role.id
            if 'sponsorGuildId' in payload:
                sponsor_id = str(payload['sponsorGuildId'])
                if not re.fullmatch(r'\d{16,22}', sponsor_id) or int(sponsor_id) == guild.id:
                    raise SiteUnavailable('Некорректный сервер спонсора.')
                available = any(candidate.is_ready() and not getattr(candidate, 'gateway_disconnected', False) and candidate.get_guild(int(sponsor_id)) is not None for candidate, _ in self.fleet.entries)
                if int(sponsor_id) != int(config['required_guild_id']) and not available:
                    raise SiteUnavailable('Бот не подключён к этому серверу спонсора.')
                updates['required_guild_id'] = int(sponsor_id)
            for field, key in (('sponsorInvite', 'invite'), ('projectInvite', 'project_invite'), ('targetInvite', 'forgotten_invite')):
                if field in payload:
                    value = payload[field]
                    if not isinstance(value, str) or not re.fullmatch(r'https://(?:discord\.gg/[A-Za-z0-9-]+|discord\.com/invite/[A-Za-z0-9-]+)', value):
                        raise SiteUnavailable('Некорректное приглашение Discord.')
                    updates[key] = value
            await self.validate_command(task)
            self.fleet.settings.guild(guild.id)['error_channel_id'] = int(cid) if cid else None
            config.update(updates)
            if 'role_id' in updates or 'required_guild_id' in updates:
                self.data['snapshots'] = {}
                self.seen.clear()
                self.status_retry.clear()
                self.changed.set()
            self.save()
            return
        slot = payload.get('slot')
        if type(slot) is not int:
            raise SiteUnavailable('Неверный номер бота.')
        bot = next((b for b, _ in self.fleet.entries if b.slot == slot), None)
        if bot is None or bot.get_guild(guild.id) is None or not bot.is_ready() or bot.gateway_disconnected or bot.stopping:
            raise SiteUnavailable('Выбранный бот выключен или не подключён к серверу.')
        if action == 'bot.check':
            failures = await self.fleet.recheck([bot], validate=lambda: self.validate_command(task))
            if failures:
                raise SiteUnavailable('Проверка выявила проблему. Откройте Discord-панель и журнал бота.')
            return
        if action == 'protection.set':
            if type(payload.get('enabled')) is not bool:
                raise SiteUnavailable('Неверное состояние защиты.')
            async with bot.operation_lock:
                await self.validate_command(task)
                self.fleet.settings.bot(guild.id, slot)['empty_voice_protection'] = payload['enabled']
                self.save()
                if not payload['enabled']:
                    bot.protection_stop_pending = False
            if payload['enabled']:
                await bot.enforce_empty_voice_protection(guild.id, validate=lambda: self.validate_command(task))
            return
        await self.apply_settings(task, guild, actor, bot)

    async def apply_settings(self, task, guild, actor, bot):
        payload = task['payload']
        channels = {}
        for key in ('voiceChannelId', 'panelChannelId', 'errorChannelId'):
            cid = payload.get(key) if key != 'errorChannelId' or key in payload else self.fleet.settings.guild(guild.id).get('error_channel_id')
            if cid is not None and not re.fullmatch(r'\d{16,22}', str(cid)):
                raise SiteUnavailable('Некорректный ID канала.')
            channel = guild.get_channel(int(cid)) if cid else None
            allowed = (discord.VoiceChannel,) if key == 'voiceChannelId' else (discord.TextChannel,) if key == 'errorChannelId' else (discord.TextChannel, discord.VoiceChannel)
            if cid and (channel is None or channel.guild.id != guild.id or not isinstance(channel, allowed)):
                raise SiteUnavailable('Канал не найден на этом сервере или имеет неверный тип.')
            channels[key] = channel
        roles = payload.get('roleIds')
        if not isinstance(roles, list) or len(roles) > 20 or any(not isinstance(r, str) or not re.fullmatch(r'\d{16,22}', r) or guild.get_role(int(r)) is None or int(r) == guild.id for r in roles):
            raise SiteUnavailable('Роли должны принадлежать этому серверу; максимум 20.')
        if 'protection' in payload and type(payload['protection']) is not bool:
            raise SiteUnavailable('Неверное состояние защиты.')
        channel = channels['voiceChannelId']
        if channel:
            _, owner_id, _ = await self.approval_target()
            owner = await self.service.member(guild, owner_id)
            if owner is None:
                raise SiteUnavailable('Владелец сервера недоступен для применения настроек.')
            interaction = SimpleNamespace(guild=guild, user=owner)
            await bot.join_voice(interaction, channel.id, validate=lambda: self.validate_command(task))
        async with bot.operation_lock:
            await self.validate_command(task)
            config = self.fleet.settings.bot(guild.id, bot.slot)
            config.update(voice_channel_id=channel.id if channel else None,
                          panel_channel_id=channels['panelChannelId'].id if channels['panelChannelId'] else None,
                          panel_channel_configured=True, role_ids=[int(r) for r in dict.fromkeys(roles)])
            if 'protection' in payload:
                config['empty_voice_protection'] = payload['protection']
                if not payload['protection']:
                    bot.protection_stop_pending = False
            self.fleet.settings.guild(guild.id)['error_channel_id'] = channels['errorChannelId'].id if channels['errorChannelId'] else None
            self.save()
            bot.authorized_speakers = frozenset()
            with bot.manager.router.lock:
                bot.manager.router.members.clear()
            for output in getattr(bot.manager.mixer, 'outputs', ()):
                output.clear()
            await bot.refresh_speakers()
            for panel in bot.panels.values():
                panel.changed.set()
        if payload.get('protection'):
            await bot.enforce_empty_voice_protection(guild.id, validate=lambda: self.validate_command(task))

    async def command_task(self, task):
        if not self.fresh_task(task, 'admin_command') or not re.fullmatch(r'[a-f0-9-]{36}', task.get('id', '')):
            return
        async with self.command_lock:
            saved = self.data['commands'].get(task['id'])
            fingerprint = self.task_fingerprint(task)
            if saved and saved.get('fingerprint') != fingerprint:
                raise SiteUnavailable('Повторный ID команды содержит другие данные.')
            if saved is None:
                try:
                    await self.validate_command(task)
                except (SiteUnavailable, SiteHTTPError):
                    return
                saved = {'state': 'running', 'guildId': task['guildId'], 'at': time.time(), 'fingerprint': fingerprint}
                self.data['commands'][task['id']] = saved
                self.save()
                token = site_command_guard.set(lambda: self.validate_command(task))
                try:
                    await self.execute_command(task)
                    saved.update(state='done', message='Готово. Изменения применены ботом.')
                except SiteUnavailable as exc:
                    saved.update(state='failed', message=str(exc)[:300])
                except (RuntimeError, discord.HTTPException, aiohttp.ClientError, OSError, TimeoutError, ValueError, KeyError):
                    saved.update(state='failed', message='Команда не завершена. Проверьте условия, права и фактическое состояние в Discord.')
                finally:
                    site_command_guard.reset(token)
                    self.save()
            elif saved['state'] == 'running':
                saved.update(state='failed', message='Выполнение прервано перезапуском. Повтор автоматически не выполняется; проверьте состояние в Discord.')
                self.save()
            if saved['guildId'] != task.get('guildId'):
                return
            await self.request('POST', '/api/worker/admin/result', {'id': task['id'], 'lease': task['lease'],
                               'guildId': saved['guildId'], 'state': saved['state'], 'message': saved['message']})
            self.seen.clear()
            await self.admin_state()
            await self.push_statuses()

    async def process(self, task, admin=False):
        async with self.slots:
            try:
                if admin:
                    if task.get('kind') == 'admin_login':
                        await self.login_message(task)
                    elif task.get('kind') == 'admin_command':
                        await self.command_task(task)
                else:
                    await self.user_task(task)
            except SiteHTTPError as exc:
                if exc.status not in (403, 409):
                    raise

    async def cycle(self):
        await self.project()
        if not self.voice_initialized:
            await self.initialize_voice()
            for tid, saved in self.data['logins'].items():
                if saved.get('message_id') and not saved.get('removed') and saved.get('decision') in (None, 'approved'):
                    self.bot.add_view(self.login_view(tid, approved=saved.get('decision') == 'approved'), message_id=saved['message_id'])
        if time.monotonic() - self.last_voice >= 30:
            guild = await self.project()
            present = {member.id for channel in guild.voice_channels if channel.id in self.tracked_channels() for member in channel.members if not member.bot}
            for uid, value in list(self.data['voice'].items()):
                if value.get('started') and int(uid) not in present:
                    self.voice_change(int(uid), False, persist=False)
            for uid in present:
                if not self.data['voice'].get(str(uid), {}).get('started'):
                    self.voice_change(uid, True, persist=False)
            all_present = {member.id for channel in list(guild.voice_channels) + list(guild.stage_channels)
                           for member in channel.members if not member.bot}
            for uid, value in list(self.data['server_voice'].items()):
                if value.get('started') and int(uid) not in all_present:
                    self.server_voice_change(int(uid), False, persist=False)
            for uid in all_present:
                if not self.data['server_voice'].get(str(uid), {}).get('started'):
                    self.server_voice_change(uid, True, persist=False)
            self.checkpoint_voice()
            self.last_voice = time.monotonic()
        if not self.enabled:
            return
        admin_ready = True
        if time.monotonic() - self.last_state >= 20:
            try:
                await self.admin_state()
            except (SiteUnavailable, discord.HTTPException):
                admin_ready = False
        users = await self.request('GET', '/api/worker/tasks')
        admin = await self.request('GET', '/api/worker/admin/tasks') if admin_ready else {'tasks': []}
        batch = asyncio.gather(*(self.process(task, is_admin) for tasks, is_admin in ((users.get('tasks', [])[:5], False), (admin.get('tasks', [])[:10], True)) for task in tasks), return_exceptions=True)
        try:
            while not batch.done():
                done, _ = await asyncio.wait({batch}, timeout=20)
                if not done:
                    await self.project()
                    self.checkpoint_voice()
                    try:
                        await self.admin_state()
                    except (SiteUnavailable, discord.HTTPException):
                        pass
            outcomes = await batch
        finally:
            if not batch.done():
                batch.cancel()
                await asyncio.gather(batch, return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                if isinstance(outcome, asyncio.CancelledError):
                    raise outcome
                if not isinstance(outcome, (SiteUnavailable, discord.HTTPException)):
                    raise outcome
        await self.reconcile_logins()
        await self.push_statuses()

    def http_session(self):
        timeout = aiohttp.ClientTimeout(total=12, connect=5, sock_read=8)
        return aiohttp.ClientSession(headers={'Authorization': 'Bearer ' + self.secret}, timeout=timeout,
                                     connector=aiohttp.TCPConnector(limit=2, ttl_dns_cache=10), trust_env=False)

    async def check_connection(self):
        if not self.enabled:
            missing = [name for name, value in (('KAPITOSHKA_SITE_URL', self.url), ('KAPITOSHKA_BRIDGE_SECRET', self.secret)) if not value]
            raise ValueError('Не настроены: ' + ', '.join(missing))
        if self.session is not None:
            raise RuntimeError('Диагностику нужно запускать отдельно от работающего веб-моста.')
        self.session = self.http_session()
        try:
            result = await self.request('POST', '/api/worker/admin/logins', {'ids': []})
            if not isinstance(result, dict) or result.get('logins') != []:
                raise SiteUnavailable('Ответ не соответствует API веб-панели KapiToshka.')
        finally:
            await self.session.close()
            self.session = None

    def failure_reason(self, exc):
        if isinstance(exc, aiohttp.ClientConnectorCertificateError):
            code = getattr(exc.certificate_error, 'verify_code', None)
            if code == 10:
                return 'HTTPS-сертификат просрочен или часы VPS неверны; проверьте время Ubuntu и сертификат веб-панели'
            if code == 9:
                return 'HTTPS-сертификат ещё не действует; проверьте время Ubuntu и сертификат веб-панели'
            return 'сертификат HTTPS не прошёл проверку; проверьте сертификат веб-панели и системные CA'
        if isinstance(exc, aiohttp.ClientSSLError):
            return 'ошибка защищённого HTTPS-соединения с веб-панелью'
        if isinstance(exc, SiteHTTPError):
            if exc.public_reason:
                return f'HTTP {exc.status}: {exc.public_reason}'
            if exc.status in (401, 403):
                return f'HTTP {exc.status}: проверьте KAPITOSHKA_SITE_URL и совпадение секрета моста на боте и сайте'
            if exc.status == 404:
                return 'HTTP 404: API веб-панели не найден; проверьте адрес сайта и публикацию Netlify Functions'
            if exc.status == 429:
                return 'HTTP 429: веб-панель ограничила запросы'
            return f'веб-панель ответила HTTP {exc.status}'
        if isinstance(exc, aiohttp.ClientConnectorError):
            if isinstance(exc.os_error, socket.gaierror):
                return 'DNS не разрешил адрес веб-панели; проверьте DNS и сеть VPS'
            return f'нет соединения с веб-панелью; код ОС: {getattr(exc.os_error, "errno", None)}'
        if isinstance(exc, TimeoutError):
            return 'истёк таймаут ответа веб-панели'
        if isinstance(exc, aiohttp.ClientConnectionError):
            return 'сетевое соединение с веб-панелью оборвалось'
        if isinstance(exc, SiteUnavailable):
            return str(exc)
        if isinstance(exc, discord.ClientException):
            return 'Discord отклонил локальную операцию клиента; проверьте Members Intent основного бота'
        if isinstance(exc, (ValueError, aiohttp.ClientPayloadError)):
            return 'веб-панель вернула неполный или некорректный ответ'
        if getattr(self.session, 'closed', False):
            return 'HTTP-сессия веб-панели закрыта; создаём новое соединение'
        return 'ошибка обработки синхронизации веб-панели'

    async def run(self):
        failures = 0
        self.session = self.http_session() if self.enabled else None
        try:
            while not self.bot.is_closed():
                try:
                    if self.bot.is_ready() and not getattr(self.bot, 'gateway_disconnected', False):
                        await self.cycle()
                        if failures:
                            log.info('Сайт KapiToshka: связь восстановлена.')
                    failures = 0
                    delay = random.uniform(3, 5)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    failures = min(failures + 1, 6)
                    delay = min(60, 2 ** failures + random.uniform(0, 2))
                    if time.monotonic() - self.last_warning > 60:
                        log.warning('Сайт KapiToshka: синхронизация отложена (%s): %s. Последний запрос: %s. Повтор через %.0f с. Голосовой мост продолжает работу.',
                                    type(exc).__name__, self.failure_reason(exc), self.last_request or 'подготовка синхронизации', delay)
                        self.last_warning = time.monotonic()
                    transient = isinstance(exc, (aiohttp.ClientConnectionError, TimeoutError)) and not isinstance(exc, aiohttp.ClientSSLError)
                    if self.session and (getattr(self.session, 'closed', False) or transient and failures >= 2):
                        await self.session.close()
                        self.session = self.http_session()
                await asyncio.sleep(delay)
        finally:
            if self.session:
                await self.session.close()
            self.session = None


class TrialOfferView(discord.ui.View):
    def __init__(self, service):
        super().__init__(timeout=None)
        self.service = service

    @discord.ui.button(label='Получить', emoji='🎁', style=discord.ButtonStyle.success,
                       custom_id='kapitoshka:trial:claim')
    async def claim(self, interaction, button):
        if interaction.guild is None:
            await interaction.response.send_message('Откройте сообщение на сервере.', ephemeral=True)
            return
        if hasattr(self.service, 'open_claim'):
            await self.service.open_claim(interaction)
            return
        view = self.service.claim_view(interaction) if hasattr(self.service, 'claim_view') else TrialClaimView(self.service,interaction)
        await interaction.response.send_message(embed=self.service.claim_embed(interaction.guild.id),view=view,ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())


class TrialClaimView(discord.ui.View):
    def __init__(self, service, interaction):
        super().__init__(timeout=600)
        self.service, self.guild_id, self.owner = service, interaction.guild.id, interaction.user.id
        self.checking = asyncio.Lock()
        self.completed = False
        source = getattr(interaction,'message',None)
        channel_id = getattr(getattr(source,'channel',None),'id',None) or getattr(interaction,'channel_id',None)
        message_id = getattr(source,'id',None)
        self.offer_ref = {'channel_id':int(channel_id),'message_id':int(message_id)} if channel_id and message_id else service.config(self.guild_id).get('last_message')

    async def interaction_check(self, interaction):
        if interaction.guild is None or interaction.guild.id != self.guild_id or interaction.user.id != self.owner:
            await interaction.response.send_message('Это личное окно другого участника.',ephemeral=True)
            return False
        return True

    @discord.ui.button(label='Проверить и подтвердить',emoji='✅',style=discord.ButtonStyle.success)
    async def confirm(self, interaction, button):
        if not await self.interaction_check(interaction):
            return
        if self.completed or self.checking.locked():
            await interaction.response.send_message('Проверка уже выполнена или выполняется.',ephemeral=True)
            return
        key = self.guild_id, self.owner
        now = time.monotonic()
        remaining = self.service.last_claim.get(key, -float('inf')) + 6 - now
        if remaining > 0:
            await interaction.response.send_message(f'Повторите проверку через {remaining:.1f} с.', ephemeral=True)
            return
        self.service.last_claim[key] = now
        await interaction.response.defer(ephemeral=True)
        async with self.checking:
            if self.completed:
                await interaction.followup.send('Проверка уже выполнена.',ephemeral=True)
                return
            try:
                async with self.service.check_slots:
                    message = await self.service.reconcile(self.guild_id,self.owner,claim=True,offer_ref=self.offer_ref)
                record = self.service.config(self.guild_id)['members'].get(str(self.owner))
                self.completed = bool(record and record['state'] in ('active','expired','revoked'))
            except (discord.HTTPException, OSError, TimeoutError):
                message = 'Не удалось проверить условия или выдать роль. Повторите позже; время пробного доступа не начнётся заново.'
            except RuntimeError as exc:
                message = str(exc)
            await interaction.edit_original_response(embed=self.service.claim_embed(self.guild_id,message),
                                                     view=None if self.completed else self,allowed_mentions=discord.AllowedMentions.none())
            if self.completed:
                self.stop()


class TrialPublishView(discord.ui.View):
    def __init__(self, service, interaction):
        super().__init__(timeout=180)
        self.service, self.owner, self.guild_id = service, interaction.user.id, interaction.guild.id
        self.channel_id = None
        self.role_id = service.config(self.guild_id)['role_id']
        self.sending = asyncio.Lock()
        self.sent = False
        self.roles.default_values = [discord.SelectDefaultValue(id=self.role_id, type=discord.SelectDefaultValueType.role)] if interaction.guild.get_role(self.role_id) else []

    async def interaction_check(self, interaction):
        if interaction.guild is None or interaction.guild.id != self.guild_id or interaction.user.id != self.owner:
            await interaction.response.send_message('Это меню принадлежит другому пользователю.', ephemeral=True)
            return False
        if self.sent or self.sending.locked():
            await interaction.response.send_message('Сообщение уже отправлено или отправляется.', ephemeral=True)
            return False
        return await self.service.authorize(interaction)

    @discord.ui.select(cls=discord.ui.ChannelSelect, placeholder='Канал для сообщения о доступе',
                       channel_types=[discord.ChannelType.text], row=0)
    async def channel(self, interaction, select):
        self.channel_id = select.values[0].id
        await interaction.response.send_message(f'Канал выбран: <#{self.channel_id}>. Нажмите «Подтвердить отправку».', ephemeral=True)

    @discord.ui.select(cls=discord.ui.RoleSelect, placeholder='Роль доступа — можно изменить', row=1)
    async def roles(self, interaction, select):
        self.role_id = select.values[0].id
        self.roles.default_values = [discord.SelectDefaultValue(id=self.role_id, type=discord.SelectDefaultValueType.role)]
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label='Подтвердить отправку', style=discord.ButtonStyle.success, row=2)
    async def confirm(self, interaction, button):
        if self.sent or self.sending.locked():
            await interaction.response.send_message('Сообщение уже отправлено или отправляется.', ephemeral=True)
            return
        if not self.channel_id:
            await interaction.response.send_message('Сначала выберите канал.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        async with self.sending:
            if self.sent:
                await interaction.followup.send('Сообщение уже отправлено.', ephemeral=True)
                return
            try:
                guild = self.service.bot.get_guild(self.guild_id)
                if guild is None:
                    raise RuntimeError('Основной бот не видит этот сервер.')
                self.service.role(guild, self.role_id)
                required_guild = int(self.service.config(self.guild_id)['required_guild_id'])
                if self.service.bot.get_guild(required_guild) is None:
                    raise RuntimeError(f'Добавьте основного бота на сервер спонсора {required_guild}.')
                channel = guild.get_channel(self.channel_id)
                if not isinstance(channel, discord.TextChannel):
                    raise RuntimeError('Выберите текстовый канал этого сервера.')
                permissions = channel.permissions_for(guild.me)
                if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
                    raise RuntimeError('Боту нужны права просмотра канала, отправки сообщений и вставки ссылок.')
                config = self.service.config(self.guild_id)
                config['role_id'], config['enabled'] = self.role_id, True
                self.service.save()
                message = await channel.send(embed=self.service.offer_embed(self.guild_id), view=TrialOfferView(self.service),
                                             allowed_mentions=discord.AllowedMentions.none())
                self.sent = True
                config['last_message'] = {'channel_id': channel.id, 'message_id': message.id}
                self.service.save()
                self.stop()
                await interaction.edit_original_response(content=f'✅ Сообщение отправлено: {message.jump_url}', view=None)
            except (discord.HTTPException, RuntimeError) as exc:
                await interaction.followup.send(str(exc) if isinstance(exc, RuntimeError) else 'Discord не подтвердил отправку. Проверьте канал перед повторной отправкой.', ephemeral=True)

    @discord.ui.button(label='Сохранить роль', style=discord.ButtonStyle.secondary, row=2)
    async def save_role(self, interaction, button):
        guild = self.service.bot.get_guild(self.guild_id)
        try:
            if guild is None:
                raise RuntimeError('Основной бот не видит этот сервер.')
            self.service.role(guild, self.role_id)
            self.service.config(self.guild_id)['role_id'] = self.role_id
            self.service.save()
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message('Роль сохранена для новых выдач доступа. Уже выданный доступ сохраняет прежнюю роль.', ephemeral=True)

    @discord.ui.button(label='Отмена', style=discord.ButtonStyle.secondary, row=2)
    async def cancel(self, interaction, button):
        self.stop()
        await interaction.response.edit_message(content='Отправка отменена.', view=None)
