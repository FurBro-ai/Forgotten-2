import asyncio
import io
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import discord

from trial_subscription import TrialService, TrialPublishView, remaining_text, SiteBridge, SiteUnavailable, guard_site_command, has_project_access, valid_promotion_text
from project_info import FOOTER as PROJECT_FOOTER


log = logging.getLogger(__name__)
REVIEW_CHANNEL = 1566523745374306365
REVIEW_ROLE = 1566524393562046644
REMINDER_CHANNEL = 1566525539282452560
BLOCK_ROLE = 1556259644249342033
APPEAL = 'Если вы не согласны с решением, обратитесь к модератору или администратору проекта.'
COLORS = {'pending': 0xE99B35, 'approved': 0x57F287, 'rejected': 0xED4245, 'blocked': 0xED4245, 'failed': 0xED4245}
STATUS = {'pending': '🟡 На рассмотрении', 'approved': '🟢 Принята', 'rejected': '🔴 Отклонена', 'blocked': '🔴 Отклонена · доступ заблокирован', 'failed': '🔴 Не доставлена'}
ACCESS_STATUS = {'active': 'выдан', 'paused': 'приостановлен', 'revoked': 'отозван', 'expired': 'прежний период завершён'}
PRESENTATION_VERSION = 2
APPLICATION_ATTEMPTS = 3
DELIVERY_FAILURE = 'Не удалось отправить заявку после трёх попыток. Чтобы попробовать снова, подайте новую заявку.'
PROMOTION_BANNER = Path(__file__).with_name('kapitoshka-promo.png')
MULTI_ACCESS = 'multi'
STANDARD_ACCESS = 'standard'
MULTI_TITLE = 'Nekto.me Multi Bot'
MULTI_VOICE_SECONDS = 3600


def application_number(value):
    number = int(value)
    if number < 1:
        raise ValueError('Application number must be positive')
    return f'#{number:04d}'


def text(value, limit=1000):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(str(value)))[:limit]


def stamp(value):
    if not value:
        return 'Нет данных'
    value = int(value.timestamp()) if isinstance(value, datetime) else int(value)
    return f'<t:{value}:f> (<t:{value}:R>)'


def joined(member):
    value = getattr(member, 'joined_at', None)
    return value.timestamp() if value else None


def invite(value):
    parsed = urlparse(value.strip())
    if parsed.scheme != 'https' or parsed.hostname not in ('discord.gg', 'discord.com'):
        raise RuntimeError('Укажите приглашение https://discord.gg/код или https://discord.com/invite/код.')
    if parsed.hostname == 'discord.com' and not parsed.path.startswith('/invite/'):
        raise RuntimeError('В ссылке discord.com должен быть путь /invite/код.')
    if not parsed.path.strip('/') or parsed.query or parsed.fragment:
        raise RuntimeError('Укажите прямое приглашение без дополнительных параметров.')
    return value.strip()


async def reply(interaction, message=None, **kwargs):
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(), **kwargs)
    else:
        await interaction.response.send_message(message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(), **kwargs)


class AccessService(TrialService):
    def __init__(self, fleet, authorize):
        super().__init__(fleet, authorize)
        self.application_task = None
        self.delivery_locks = {}
        self.role_operations = set()
        self.listeners_added = False
        self.roster_ready = set()
        try:
            self.site = SiteBridge(self)
        except ValueError:
            self.site = SiteBridge(self, {})
            log.warning('Мост сайта отключён: проверьте HTTPS-адрес, ID сервера и отдельный секрет. Голосовые боты продолжают работу.')

    def save(self):
        super().save()
        if getattr(self, 'site', None):
            self.site.changed.set()

    @property
    def bot(self):
        return getattr(self.fleet, 'controller', None) or super().bot

    def config(self, guild_id):
        config = super().config(guild_id)
        defaults = {'applications': {}, 'blocks': {}, 'role_memory': {}, 'next_application': 1,
                    'review_channel_id': REVIEW_CHANNEL, 'review_role_id': REVIEW_ROLE,
                    'reminder_channel_id': REMINDER_CHANNEL, 'block_role_id': BLOCK_ROLE,
                    'moderator_role_ids': [], 'manager_role_ids': [], 'revocations': {}, 'notices': [], 'sponsor_name': 'Power Rust',
                    'forgotten_invite': 'https://discord.gg/78w5tGmbQF', 'project_invite': 'https://discord.gg/bcsZbYVq5K', 'application_policy': 1}
        for key, value in defaults.items():
            config.setdefault(key, value)
        return config

    def multi_role_id(self, guild_id):
        if guild_id != self.site.guild_id:
            return 0
        value = os.getenv('KAPITOSHKA_MULTI_ROLE_ID', '').strip()
        role_id = int(value) if value.isascii() and value.isdecimal() and len(value) <= 22 else 0
        config = self.config(guild_id)
        return role_id if role_id not in (guild_id, config['role_id'], config['block_role_id']) else 0

    async def multi_requirements(self, guild_id, user_id):
        config = self.config(guild_id)
        guild = self.bot.get_guild(guild_id)
        present, member = await self.site.membership(guild, user_id)
        if not present or member is None or member.bot:
            raise RuntimeError('Вступите на сервер KapiToshka. Если вы уже на сервере, повторите проверку позже.')
        if str(user_id) in config['blocks']:
            raise RuntimeError('Участник заблокирован и не может получить доступ.')
        role_id = self.multi_role_id(guild_id)
        if not role_id:
            raise RuntimeError('Администратор ещё не настроил отдельную роль Multi Bot.')
        role = self.role(guild, role_id)
        if any(getattr(role.permissions, flag, False) for flag in
               ('administrator', 'manage_guild', 'manage_roles', 'manage_channels', 'kick_members', 'ban_members', 'manage_webhooks', 'moderate_members')):
            raise RuntimeError('Для Multi Bot нужна отдельная роль без административных разрешений.')
        roles = {item.id for item in member.roles}
        seconds = self.site.server_voice_snapshot(member)['totalSeconds']
        standard = config['role_id'] in roles or has_project_access(guild_id, user_id)
        return member, role, seconds, standard

    async def submit_multi(self, guild_id, user_id, *, source=None):
        async with self.locks.setdefault((guild_id, user_id), asyncio.Lock()):
            config = self.config(guild_id)
            if source:
                matched = next((app for app in config['applications'].values()
                                if app.get('screenshot_source') == source), None)
                if matched:
                    if matched['user_id'] != user_id or matched.get('access_type') != MULTI_ACCESS:
                        raise RuntimeError('Источник заявки не совпадает.')
                    if matched['status'] == 'pending':
                        await self.deliver(guild_id, matched)
                    return matched
            if not config.get('enabled'):
                raise RuntimeError('Приём заявок ещё не открыт.')
            existing = self.pending(guild_id, user_id, MULTI_ACCESS)
            if existing:
                await self.deliver(guild_id, existing)
                return existing
            member, role, seconds, standard = await self.multi_requirements(guild_id, user_id)
            if any(item.id == role.id for item in member.roles):
                raise RuntimeError('Роль Multi Bot у вас уже есть.')
            if not standard:
                raise RuntimeError('Сначала получите обычный доступ к Nekto.me.')
            if seconds is None or seconds < MULTI_VOICE_SECONDS:
                raise RuntimeError('Для заявки нужен 1 час в голосовых каналах KapiToshka.')
            channel = await self.channel(guild_id, config['review_channel_id'])
            number = max(1, int(config['next_application']), max((int(a['id']) for a in config['applications'].values()), default=0) + 1)
            now = time.time()
            app = {'id': number, 'access_type': MULTI_ACCESS, 'user_id': user_id, 'status': 'pending',
                   'voice_seconds': seconds, 'submitted_at': now, 'deadline': now + 86400, 'reminders': [],
                   'display_name': member.display_name, 'username': str(member), 'avatar': str(member.display_avatar.url),
                   'joined_at': joined(member), 'account_created_at': member.created_at.timestamp(),
                   'channel_id': channel.id, 'delivery_state': 'prepared'}
            if source:
                app['screenshot_source'] = source
            config['next_application'] = number + 1
            config['applications'][str(number)] = app
            self.save()
            await self.deliver(guild_id, app)
            return app

    def can_manage(self, interaction, *, review=False):
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return False
        user = interaction.user
        if user.id == interaction.guild.owner_id:
            return True
        if not review:
            return False
        config = self.config(interaction.guild.id)
        return user.guild_permissions.administrator or any(role.id in config['moderator_role_ids'] for role in user.roles)

    async def require_manager(self, interaction, *, review=False):
        if self.can_manage(interaction, review=review):
            return True
        await reply(interaction, 'Недостаточно прав для управления доступом.' if not review else 'Нет прав на рассмотрение заявок.')
        return False

    def start(self):
        self.site.start()
        if not self.registered:
            for gid in self.configured_guilds():
                for app in self.config(gid)['applications'].values():
                    if app.get('message_id') and not app.get('message_missing') and app.get('presentation_version') != PRESENTATION_VERSION:
                        app['edit_pending'] = True
                    if app.get('message_id') and not app.get('message_missing') and app['status'] == 'pending':
                        self.bot.add_view(ApplicationReview(self, gid, app['id']), message_id=app['message_id'])
            self.save()
            self.bot.add_view(ResumeAccess(self))
        if not self.listeners_added:
            self.bot.add_listener(self.on_member_join, 'on_member_join')
            self.bot.add_listener(self.on_member_remove, 'on_member_remove')
            self.bot.add_listener(self.on_member_update, 'on_member_update')
            self.listeners_added = True
        super().start()
        if self.application_task is None or self.application_task.done():
            self.application_task = asyncio.create_task(self.application_watch(), name='access-applications')

    async def close(self):
        await self.site.close()
        if self.application_task:
            self.application_task.cancel()
            await asyncio.gather(self.application_task, return_exceptions=True)
            self.application_task = None
        await super().close()

    async def check_requirements(self, guild_id, user_id):
        config = self.config(guild_id)
        guild = self.bot.get_guild(guild_id)
        present, member = await self.site.membership(guild, user_id)
        if present is None:
            raise SiteUnavailable('Бот пока не может проверить участие в KapiToshka. Попробуйте позже.')
        if not present:
            return guild, None, 'Вы больше не участник сервера KapiToshka.'
        if not await self.check_sponsor(config, user_id):
            return guild, member, 'Вы не состоите на сервере спонсора Power Rust. Вступите и оставайтесь на нём.'
        return guild, member, ''

    async def check_sponsor(self, config, user_id):
        sponsor = self.site.sponsor_guild(int(config['required_guild_id']))
        present, member = await self.site.membership(sponsor, user_id)
        if present is None:
            raise SiteUnavailable('Бот пока не может проверить участие в Power Rust. Попробуйте позже.')
        return member

    def migrate_record(self, record):
        if record['state'] in ('active', 'paused'):
            record.update(permanent=True, duration_seconds=None, policy_version=4)

    def cancel_activation(self, guild_id, user_id):
        for app in self.config(guild_id)['applications'].values():
            if app['user_id'] == user_id and app.get('activation_pending'):
                app['activation_pending'] = False
                app['activation_cancelled_at'] = time.time()

    async def reconcile(self, guild_id, user_id, *, claim=False, offer_ref=None):
        key = guild_id, user_id
        async with self.locks.setdefault(key, asyncio.Lock()):
            await guard_site_command()
            config = self.config(guild_id)
            record = config['members'].get(str(user_id))
            if str(user_id) in config['blocks']:
                return 'Доступ заблокирован. Причина: ' + text(config['blocks'][str(user_id)]['reason'])
            activating = any(app['user_id'] == user_id and app.get('activation_pending') for app in config['applications'].values())
            approved = activating or not (record and record.get('manual_revoked')) and any(app['user_id'] == user_id and app.get('access_type', STANDARD_ACCESS) == STANDARD_ACCESS and app['status'] == 'approved' for app in config['applications'].values())
            if claim and record is None and not approved:
                raise RuntimeError('Сначала отправьте скриншот и дождитесь принятия заявки модератором.')
            if not config.get('enabled') and record is None:
                raise RuntimeError('Приём заявок ещё не открыт.')
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                raise RuntimeError('Основной бот не видит сервер KapiToshka.')
            if record and record.get('manual_revoked') and not activating:
                current = await self.member(guild, user_id)
                if current and any(role.id == record['role_id'] for role in current.roles) and str(user_id) not in config['revocations']:
                    await self.observe_manual_roles(current)
                if record.get('manual_revoked'):
                    return 'Доступ снят. Для повторного получения откройте инструкцию и отправьте новую заявку на проверку.'
            if record and record['state'] in ('expired', 'revoked') and not approved:
                return 'Предыдущий пробный доступ завершён. Отправьте заявку по новым условиям.'
            guild, member, problem = await self.check_requirements(guild_id, user_id)
            if member is None:
                return problem
            await guard_site_command()
            self.role_operations.add(key)
            try:
                if record and record['state'] in ('active', 'paused'):
                    self.migrate_record(record)
                if problem:
                    if record and not record.get('manual_revoked'):
                        if record['state'] == 'active':
                            record['pause_notice'] = True
                        record.update(state='paused', pause_reason=problem)
                        self.save()
                        await self.remove_trial_role(guild, member, record)
                        if member:
                            await self.remember_roles(member)
                        await self.pause_notice(guild_id, user_id, config, record)
                    return problem
                if member.bot:
                    raise RuntimeError('Доступ предназначен только для участников, не ботов.')
                if record is None or record['state'] in ('expired', 'revoked'):
                    if not claim:
                        return ''
                    if not approved:
                        raise RuntimeError('Дождитесь принятия заявки модератором.')
                    role = self.role(guild, config['role_id'])
                    if any(r.id == role.id for r in member.roles):
                        return 'У вас уже есть роль доступа. Она не будет заменена заявкой.'
                    record = {'state': 'paused', 'permanent': True, 'remaining': 0, 'duration_seconds': None,
                              'last_check': time.time(), 'claimed_at': time.time(), 'role_id': role.id,
                              'role_owned': False, 'pause_notice': False, 'policy_version': 4}
                    config['members'][str(user_id)] = record
                    self.save()
                offer_changed = bool(offer_ref and record.get('offer_message') != offer_ref)
                if offer_ref:
                    record['offer_message'] = dict(offer_ref)
                if record['state'] == 'paused' and not claim:
                    await self.remove_trial_role(guild, member, record)
                    await self.pause_notice(guild_id, user_id, config, record)
                    return 'Доступ приостановлен. Вернитесь на Power Rust и нажмите «Проверить участие».'
                role = self.role(guild, record['role_id'])
                memory = config['role_memory'].get(str(user_id), {})
                rejoined = not memory.get('present', True) or (joined(member) and memory.get('joined_at') and joined(member) > memory['joined_at'] + 1)
                if record['state'] == 'active' and record.get('role_owned') and not any(r.id == role.id for r in member.roles) and not rejoined:
                    record.update(state='revoked', manual_revoked=True, role_owned=False, pause_notice=False)
                    self.cancel_activation(guild_id, user_id)
                    self.save()
                    await self.remember_roles(member)
                    return 'Роль доступа снята. Для повторного получения отправьте новую заявку на проверку.'
                if not any(r.id == role.id for r in member.roles):
                    record.update(state='paused', role_owned=True)
                    self.save()
                    await member.add_roles(role, reason='KapiToshka: постоянный доступ по принятой заявке')
                active = dict(state='active', permanent=True, pause_reason='', pause_notice=False)
                if offer_changed or any(record.get(name) != value for name, value in active.items()):
                    record.update(active, last_check=time.time())
                    self.save()
                await self.remember_roles(member)
                return '✅ Постоянный доступ активен. Оставайтесь на сервере спонсора Power Rust.'
            finally:
                self.role_operations.discard(key)

    async def _watch(self):
        while not self.bot.is_closed():
            try:
                if self.bot.is_ready() and not getattr(self.bot, 'gateway_disconnected', False):
                    await self.refresh_offers()
                    jobs = [(gid, int(uid)) for gid in self.configured_guilds()
                            for uid, record in list(self.config(gid)['members'].items())
                            if record['state'] in ('active', 'paused') or record.get('role_owned') or record.get('pause_notice')]
                    for offset in range(0, len(jobs), 3):
                        await asyncio.gather(*(self._check_record(*job) for job in jobs[offset:offset + 3]))
            except Exception as exc:
                log.warning('Доступ: проверка будет повторена (%s).', type(exc).__name__)
            await asyncio.sleep(30)

    def claim_view(self, interaction):
        return ApplicationClaim(self, interaction)

    def error_embed(self, guild_id, message):
        embed = discord.Embed(title='❌ Не удалось подтвердить доступ', color=COLORS['blocked'], description=text(message, 1800))
        if 'Power Rust' in message or 'спонсор' in message.lower():
            embed.add_field(name='Вступите на сервер спонсора', value='**Power Rust**\n' + self.config(guild_id)['invite'], inline=False)
            embed.set_footer(text='После вступления повторите проверку участия.')
        return embed

    async def open_claim(self, interaction):
        await interaction.response.defer(ephemeral=True)
        gid, uid = interaction.guild.id, interaction.user.id
        block = self.config(gid)['blocks'].get(str(uid))
        if block:
            await reply(interaction, embed=self.error_embed(gid, 'Вы больше не можете отправлять заявки. Причина: ' + block['reason']))
            return
        view = self.claim_view(interaction)
        try:
            banner = discord.File(PROMOTION_BANNER, filename=PROMOTION_BANNER.name)
        except OSError:
            log.warning('Баннер для заявки недоступен: %s.', PROMOTION_BANNER.name)
            await reply(interaction, embed=self.error_embed(gid, 'Баннер временно недоступен. Попробуйте позже.'))
            return
        try:
            await reply(interaction, embed=self.claim_embed(gid), view=view, file=banner)
        finally:
            banner.close()

    def offer_embed(self, guild_id):
        return discord.Embed(title='🎁 Получить доступ к KapiToshka', color=COLORS['pending'],
                             description='**Бесплатный доступ к ботам Nekto.me**\n\n'
                             'Два шага, один скриншот — и ваша заявка на проверке. '
                             'После принятия вы получите **постоянный доступ**.\n\n'
                             'Нажмите **«Получить»**, чтобы открыть инструкцию.')

    def promotion_text(self, guild_id):
        configured = self.config(guild_id).get('promotion_text')
        if valid_promotion_text(configured):
            return configured
        return '🎁 Бесплатный доступ к ботам Nekto.me!\nЗаходите в KapiToshka и подайте заявку:\nhttps://kapitoshka.fun'

    def claim_embed(self, guild_id, status=None):
        config = self.config(guild_id)
        embed = discord.Embed(title='🎁 Получите доступ бесплатно', color=COLORS['pending'],
                              description='**Два простых шага — постоянный доступ к ботам Nekto.me.**')
        embed.add_field(name='1️⃣ Присоединитесь к Power Rust',
                        value=f'Присоединитесь к Discord-серверу **Power Rust** и оставайтесь на нём.\n{config["invite"]}', inline=False)
        embed.add_field(name='2️⃣ Отправьте баннер в Forgotten', value='Скачайте картинку ниже и отправьте её одним вложением на Discord-сервере **Forgotten**:\n'
                        + (config['forgotten_invite'] or 'Приглашение Forgotten ещё не настроено администратором.')
                        + '\n\n**Отправьте только картинку, без подписи.**', inline=False)
        embed.set_image(url='attachment://' + PROMOTION_BANNER.name)
        embed.add_field(name='📷 Подтвердите публикацию', value='Сделайте **один полный скриншот** публикации в Forgotten: должны быть видны аватарка, имя и отправленная картинка. '
                        'Нажмите **«Подтвердить»**, прикрепите файл и отправьте форму.', inline=False)
        embed.add_field(name='⏳ Проверка заявки', value='Рассмотрим заявку в течение **24 часов**. Решение придёт в ЛС.', inline=False)
        embed.set_footer(text='Оставайтесь на Power Rust, чтобы сохранять доступ · Скриншот до 8 МБ')
        if status:
            embed.add_field(name='Статус', value=str(status)[:1024], inline=False)
        return embed

    def pending(self, guild_id, user_id, access_type=STANDARD_ACCESS):
        return next((app for app in self.config(guild_id)['applications'].values()
                     if app['user_id'] == user_id and app['status'] == 'pending'
                     and app.get('access_type', STANDARD_ACCESS) == access_type), None)

    async def channel(self, guild_id, channel_id):
        channel = self.bot.get_channel(int(channel_id)) or await self.bot.fetch_channel(int(channel_id))
        if getattr(getattr(channel, 'guild', None), 'id', None) != guild_id or not isinstance(channel, discord.TextChannel):
            raise RuntimeError('Выберите текстовый канал вашего сервера.')
        return channel

    async def submit(self, guild_id, user_id, attachment):
        if has_project_access(guild_id, user_id):
            raise RuntimeError('У вас уже есть доступ к Nekto.me.')
        async with self.locks.setdefault((guild_id, user_id), asyncio.Lock()):
            config = self.config(guild_id)
            source = getattr(attachment, 'url', '')
            if source.startswith('kapitoshka-web:'):
                matching = next((a for a in config['applications'].values() if a.get('screenshot_source') == source), None)
                if matching:
                    if matching['user_id'] != user_id:
                        raise RuntimeError('Заявка принадлежит другому пользователю.')
                    if matching['status'] == 'failed':
                        raise RuntimeError(matching['reason'])
                    if matching['status'] == 'pending' and not matching.get('message_id'):
                        await self.deliver(guild_id, matching, data=await attachment.read())
                    return f'Заявка {application_number(matching["id"])} уже сохранена.'
            if not config.get('enabled'):
                raise RuntimeError('Приём заявок ещё не открыт.')
            if str(user_id) in config['blocks']:
                raise RuntimeError('Вы больше не можете отправлять заявки. Причина: ' + text(config['blocks'][str(user_id)]['reason']))
            existing = self.pending(guild_id, user_id)
            if existing:
                if existing.get('message_id'):
                    return f'Ваша заявка **{application_number(existing["id"])}** уже отправлена модерации. Ожидайте решения в течение 24 часов.'
            record = config['members'].get(str(user_id))
            eligible = not (record and (record.get('manual_revoked') or record['state'] in ('revoked', 'expired')))
            if eligible and (record and record.get('permanent') or any(a['user_id'] == user_id and a.get('access_type', STANDARD_ACCESS) == STANDARD_ACCESS and a['status'] == 'approved' for a in config['applications'].values())):
                raise RuntimeError('Доступ уже получен. Для проверки участия нажмите «Подтвердить» в инструкции.')
            if not config['forgotten_invite'] or not config['project_invite']:
                raise RuntimeError('Администратор ещё не настроил приглашения Forgotten и KapiToshka.')
            guild, member, problem = await self.check_requirements(guild_id, user_id)
            if problem:
                raise RuntimeError(problem)
            if member.bot:
                raise RuntimeError('Заявки доступны только участникам, не ботам.')
            if any(r.id == config['role_id'] for r in member.roles):
                raise RuntimeError('У вас уже есть роль доступа. Заявка не требуется.')
            if attachment.size > min(8 * 1024 * 1024, guild.filesize_limit):
                raise RuntimeError('Скриншот слишком большой. Максимум 8 МБ или лимит сервера.')
            data = await attachment.read()
            if data.startswith(b'\x89PNG\r\n\x1a\n'):
                extension = 'png'
            elif data.startswith(b'\xff\xd8\xff'):
                extension = 'jpg'
            elif data[:4] == b'RIFF' and data[8:12] == b'WEBP':
                extension = 'webp'
            else:
                raise RuntimeError('Прикрепите изображение PNG, JPEG или WebP.')
            if len(data) != attachment.size or len(data) > min(8 * 1024 * 1024, guild.filesize_limit):
                raise RuntimeError('Размер скриншота не подтверждён.')
            channel = await self.channel(guild_id, config['review_channel_id'])
            self.role(guild, config['role_id'])
            sponsor_member = await self.check_sponsor(config, user_id)
            if sponsor_member is None:
                raise RuntimeError('Участие в Power Rust больше не подтверждено. Вступите и повторите отправку.')
            if existing:
                if source.startswith('kapitoshka-web:') and not existing['screenshot_source'].startswith('kapitoshka-web:'):
                    existing['screenshot_source'] = source
                await self.deliver(guild_id, existing, data=data)
                return f'✅ Скриншот заявки **{application_number(existing["id"])}** доставлен модерации.'
            number = max(1, int(config['next_application']), max((int(a['id']) for a in config['applications'].values()), default=0) + 1)
            now = time.time()
            app = {'id': number, 'access_type': STANDARD_ACCESS, 'user_id': user_id, 'status': 'pending', 'submitted_at': now,
                   'deadline': now + 86400, 'reminders': [], 'display_name': member.display_name,
                   'username': str(member), 'avatar': str(member.display_avatar.url),
                   'joined_at': joined(member), 'sponsor_joined_at': joined(sponsor_member),
                   'account_created_at': member.created_at.timestamp(), 'sponsor_present': True,
                   'channel_id': channel.id, 'screenshot_source': attachment.url,
                   'screenshot_name': f'application-{number}.{extension}', 'delivery_state': 'prepared',
                   'promotion_text': self.promotion_text(guild_id)}
            config['next_application'] = number + 1
            config['applications'][str(number)] = app
            self.save()
            await self.deliver(guild_id, app, data=data)
            return f'✅ Заявка **{application_number(number)}** отправлена модерации. Ожидайте рассмотрения в течение **24 часов**. О принятии или отклонении бот сообщит в ЛС.'

    def application_embed(self, guild_id, app):
        config = self.config(guild_id)
        multi = app.get('access_type') == MULTI_ACCESS
        embed = discord.Embed(title=f'Заявка {application_number(app["id"])} · KapiToshka', color=COLORS[app['status']],
                              description=f'**{STATUS[app["status"]]}**\n\n**{text(app["display_name"])}**\n{ text(app["username"]) } · ID `{app["user_id"]}`')
        embed.set_thumbnail(url=app['avatar'])
        embed.add_field(name='Тип доступа', value=MULTI_TITLE if multi else 'Nekto.me · обычный доступ', inline=False)
        if multi:
            embed.add_field(name='Выполненные условия', value=f'✅ Обычный доступ к Nekto.me\n✅ В голосовых каналах: {app["voice_seconds"] // 60} мин.', inline=False)
        else:
            embed.add_field(name='🤝 Power Rust', value=('✅ Участие подтверждено при отправке\n' if app.get('sponsor_present') else '❌ Участие не подтверждено\n') + stamp(app.get('sponsor_joined_at')), inline=False)
        embed.add_field(name='🏠 На сервере KapiToshka', value=stamp(app.get('joined_at')), inline=False)
        embed.add_field(name='📅 Аккаунт Discord создан', value=stamp(app.get('account_created_at')), inline=False)
        embed.add_field(name='📨 Заявка отправлена', value=stamp(app['submitted_at']), inline=True)
        embed.add_field(name='⏳ Срок рассмотрения', value=stamp(app['deadline']), inline=True)
        record = config['members'].get(str(app['user_id']))
        memory = config['role_memory'].get(str(app['user_id']), {})
        has_access = config['role_id'] in memory.get('role_ids', [])
        embed.add_field(name='🔑 Доступ к ботам', value=f'Nekto.me: {"есть" if has_access else "нет"}\nПодарок: {ACCESS_STATUS.get(record["state"], record["state"]) if record else "не получен"}', inline=False)
        if app.get('extended_deadline'):
            embed.add_field(name='⏳ Дополнительное время рассмотрения', value=stamp(app['extended_deadline']), inline=False)
        if app.get('reason'):
            embed.add_field(name='Причина', value=text(app['reason']), inline=False)
        if app.get('moderator_id'):
            embed.add_field(name='Рассмотрел', value=f'{text(app["moderator_name"])} · ID {app["moderator_id"]}\n{stamp(app["decided_at"])}', inline=False)
        if not multi:
            embed.set_image(url=app.get('image_url') or 'attachment://' + app['screenshot_name'])
        embed.set_footer(text='Роль Multi Bot выдаётся модератором' if multi else 'Одна заявка · один скриншот · Постоянный доступ после принятия')
        return embed

    async def application_attempt(self, app, action, operation):
        attempts = app.setdefault('action_attempts', {})
        count = attempts.get(action, 0) + 1
        if count > APPLICATION_ATTEMPTS:
            return False
        attempts[action] = count
        self.save()
        try:
            if await operation() is False:
                raise RuntimeError('Discord не подтвердил доставку.')
        except Exception as exc:
            outcome = 'будет повторено' if count < APPLICATION_ATTEMPTS else 'повторы остановлены'
            log.warning('Заявка %s: %s, попытка %s/%s, %s (%s).',
                        app['id'], action, count, APPLICATION_ATTEMPTS, outcome, type(exc).__name__)
            return False
        attempts.pop(action, None)
        self.save()
        return True

    async def recover_delivery(self, channel, guild_id, app):
        if app.get('delivery_state') != 'sending':
            return False
        titles = {f'Заявка {application_number(app["id"])} · KapiToshka', f'Заявка №{app["id"]} · Доступ к KapiToshka'}
        async for message in channel.history(limit=None, after=datetime.fromtimestamp(app['submitted_at'] - 5, timezone.utc)):
            if message.author.id == self.bot.user.id and any(e.title in titles for e in message.embeds):
                app['message_id'], app['delivery_state'] = message.id, 'sent'
                if message.attachments:
                    app['image_url'] = message.attachments[0].url
                self.save()
                self.bot.add_view(ApplicationReview(self, guild_id, app['id']), message_id=message.id)
                return True
        return False

    async def send_application(self, guild_id, app, data):
        if app.get('message_id'):
            return
        channel = await self.channel(guild_id, app['channel_id'])
        if await self.recover_delivery(channel, guild_id, app):
            return
        if data is None and app.get('access_type') != MULTI_ACCESS:
            raise RuntimeError('Скриншот не был доставлен. Повторно прикрепите его в своей заявке; новая заявка не создастся.')
        config = self.config(guild_id)
        app['delivery_state'] = 'sending'
        self.save()
        message = await channel.send(content=f'<@&{config["review_role_id"]}>',
                     embed=self.application_embed(guild_id, app), view=ApplicationReview(self, guild_id, app['id']),
                     **({'file': discord.File(io.BytesIO(data), filename=app['screenshot_name'])} if data is not None else {}),
                     allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=[discord.Object(config['review_role_id'])]))
        app['message_id'], app['delivery_state'] = message.id, 'sent'
        if message.attachments:
            app['image_url'] = message.attachments[0].url
        app['presentation_version'] = PRESENTATION_VERSION
        self.save()

    async def deliver(self, guild_id, app, *, data=None):
        async with self.delivery_locks.setdefault((guild_id, app['id']), asyncio.Lock()):
            if app.get('message_id'):
                return
            if app['status'] == 'failed':
                raise RuntimeError(app['reason'])
            if data is None and app.get('access_type') != MULTI_ACCESS:
                await self.send_application(guild_id, app, data)
                return
            action = 'отправка модерации'
            while app.get('action_attempts', {}).get(action, 0) < APPLICATION_ATTEMPTS:
                if await self.application_attempt(app, action, lambda: self.send_application(guild_id, app, data)):
                    return
                if app['action_attempts'][action] < APPLICATION_ATTEMPTS:
                    await asyncio.sleep(1)
            if app.get('delivery_state') == 'sending':
                try:
                    channel = await self.channel(guild_id, app['channel_id'])
                    if await self.recover_delivery(channel, guild_id, app):
                        return
                except (discord.HTTPException, RuntimeError, OSError):
                    if app.get('message_id'):
                        return
            app.update(status='failed', delivery_state='failed', reason=DELIVERY_FAILURE, edit_pending=False)
            self.save()
            raise RuntimeError(DELIVERY_FAILURE)

    async def update_application(self, guild_id, app):
        if app.get('message_missing'):
            if app.get('edit_pending'):
                app['edit_pending'] = False
                self.save()
            return
        channel = await self.channel(guild_id, app['channel_id'])
        if not app.get('message_id'):
            await self.deliver(guild_id, app)
        try:
            message = await channel.fetch_message(app['message_id'])
            await message.edit(embed=self.application_embed(guild_id, app), view=ApplicationReview(self, guild_id, app['id']),
                               allowed_mentions=discord.AllowedMentions.none())
        except discord.NotFound:
            app['edit_pending'], app['message_missing'] = False, True
            app['presentation_version'] = PRESENTATION_VERSION
            self.save()
            report = log.warning if app.get('status') == 'pending' else log.info
            report('Заявка %s: сообщение удалено из канала; заявка и решение сохранены.', app['id'])
            return
        app['edit_pending'] = False
        app['presentation_version'] = PRESENTATION_VERSION
        self.save()

    async def notify(self, user_id, embed, *, view=None):
        try:
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await user.send(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
            return True
        except (discord.Forbidden, discord.NotFound):
            log.warning('Доступ: личные сообщения участника %s закрыты.', user_id)
            return True
        except (discord.HTTPException, OSError, TimeoutError):
            return False

    async def admin_notice(self, guild_id, user_id, embed):
        notice = {'user_id': user_id, 'embed': embed.to_dict()}
        self.config(guild_id)['notices'].append(notice)
        self.save()
        if await self.notify(user_id, embed):
            self.config(guild_id)['notices'].remove(notice)
            self.save()

    async def decision_notice(self, app):
        if not app.get('notice_pending'):
            return
        description = ('Ваша заявка принята. **Постоянный доступ к ботам Nekto.me** выдан. Оставайтесь на сервере спонсора Power Rust.' if app['status'] == 'approved'
                       else f'Ваша заявка отклонена.\n\n**Причина:** {text(app["reason"])}\n\n{APPEAL}')
        if app.get('access_type') == MULTI_ACCESS:
            description = ('Роль **Nekto.me Multi Bot** выдана. Откройте панель бота №4 и подключитесь к его голосовому каналу.'
                           if app['status'] == 'approved' else f'Заявка на **{MULTI_TITLE}** отклонена.\n\n**Причина:** {text(app["reason"])}\n\n{APPEAL}')
        embed = discord.Embed(title=f'{STATUS[app["status"]]} · Заявка {application_number(app["id"])}', description=description, color=COLORS[app['status']])
        if not await self.notify(app['user_id'], embed):
            return False
        app['notice_pending'] = False
        self.save()

    async def decide(self, guild_id, app_id, moderator, decision, *, reason='', with_role=False):
        config = self.config(guild_id)
        async with self.delivery_locks.setdefault(('decision', guild_id, app_id), asyncio.Lock()):
            await guard_site_command()
            app = config['applications'][str(app_id)]
            if app.get('activation_pending'):
                return 'Выдача по решению модератора ещё выполняется. Повторная выдача не запущена.'
            if app['status'] != 'pending':
                return 'Заявка уже рассмотрена.'
            if decision not in ('approved', 'rejected', 'blocked'):
                raise RuntimeError('Неизвестное решение.')
            if decision != 'approved' and not reason.strip():
                raise RuntimeError('Укажите причину отказа.')
            if app.get('access_type') == MULTI_ACCESS and decision == 'approved':
                async with self.locks.setdefault((guild_id, app['user_id']), asyncio.Lock()):
                    member, role, seconds, standard = await self.multi_requirements(guild_id, app['user_id'])
                    if not standard or seconds is None or seconds < MULTI_VOICE_SECONDS:
                        raise RuntimeError('Участник больше не соответствует условиям Multi Bot.')
                    await guard_site_command()
                    if not any(item.id == role.id for item in member.roles):
                        await member.add_roles(role, reason='KapiToshka: одобрена заявка Multi Bot')
            elif app.get('access_type') == MULTI_ACCESS and decision == 'blocked':
                raise RuntimeError('Для заявки Multi Bot выберите «Отказать».')
            elif decision == 'approved':
                if str(app['user_id']) in config['blocks']:
                    raise RuntimeError('Участник заблокирован. Сначала снимите блокировку в панели доступа.')
                guild, member, problem = await self.check_requirements(guild_id, app['user_id'])
                if problem:
                    raise RuntimeError(problem)
                app.update(activation_pending=True, moderator_id=moderator.id,
                           moderator_name=f'{moderator.display_name} ({moderator})', decided_at=time.time(), reason='')
                app.setdefault('action_attempts', {})['выдача доступа'] = 1
                self.save()
                result = await self.reconcile(guild_id, app['user_id'], claim=True, offer_ref=config.get('last_message'))
                record = config['members'].get(str(app['user_id']))
                if not record or record['state'] != 'active':
                    app['activation_pending'] = False
                    self.save()
                    raise RuntimeError(result)
                app['activation_pending'] = False
                app['action_attempts'].pop('выдача доступа', None)
            elif decision == 'blocked':
                await self.block(guild_id, app['user_id'], moderator, reason, with_role=with_role, send_notice=False)
            app.update(status=decision, reason=reason.strip(), moderator_id=moderator.id,
                       moderator_name=f'{moderator.display_name} ({moderator})', decided_at=time.time(),
                       notice_pending=True, edit_pending=True)
            app.get('action_attempts', {}).pop('обновление карточки', None)
            self.save()
            updated = await self.application_attempt(app, 'обновление карточки', lambda: self.update_application(guild_id, app))
            notified = await self.application_attempt(app, 'уведомление о решении', lambda: self.decision_notice(app))
            if not updated or not notified:
                return '✅ Решение сохранено. Бот повторит действия, которые не удалось завершить.'
            return '✅ Решение сохранено.'

    async def pause_notice(self, guild_id, user_id, config, record):
        if not record.get('pause_notice') or record['state'] != 'paused':
            return
        embed = discord.Embed(title='⏸ Доступ к ботам приостановлен', color=COLORS['pending'],
                              description='**Причина:** ' + text(record.get('pause_reason') or 'Вы вышли с сервера спонсора Power Rust.')
                              + '\n\nВернитесь на **Power Rust**:\n' + config['invite']
                              + '\n\nПосле вступления нажмите **Проверить участие** — бот проверит условие и вернёт роль доступа.')
        link = self.offer_link(guild_id, record)
        if link:
            embed.add_field(name='Получить доступ', value=f'[Открыть сообщение]({link})', inline=False)
        if await self.notify(user_id, embed, view=ResumeAccess(self, guild_id)):
            record['pause_notice'] = False
            self.save()

    async def block(self, guild_id, user_id, moderator, reason, *, with_role=False, send_notice=True):
        if not reason.strip():
            raise RuntimeError('Причина обязательна.')
        config = self.config(guild_id)
        key = guild_id, user_id
        async with self.locks.setdefault(key, asyncio.Lock()):
            await guard_site_command()
            guild = self.bot.get_guild(guild_id)
            member = await self.member(guild, user_id)
            block_role = self.role(guild, config['block_role_id']) if with_role else None
            config['blocks'][str(user_id)] = {'reason': reason.strip(), 'moderator_id': moderator.id,
                'moderator_name': f'{moderator.display_name} ({moderator})', 'at': time.time(), 'with_role': with_role, 'sync_pending': True}
            self.cancel_activation(guild_id, user_id)
            record = config['members'].get(str(user_id))
            if record:
                record.update(state='revoked', remaining=0, pause_notice=False, manual_revoked=True,
                              revoked_at=time.time(), revocation_reason=reason, revoked_by=moderator.id)
            self.save()
            self.role_operations.add(key)
            try:
                access_role = guild.get_role(int(config['role_id']))
                if member:
                    if access_role and any(r.id == access_role.id for r in member.roles):
                        await member.remove_roles(access_role, reason='KapiToshka: блокировка доступа')
                    if block_role:
                        await member.add_roles(block_role, reason='KapiToshka: блокировка заявок')
                    await self.remember_roles(member)
                memory = config['role_memory'].setdefault(str(user_id), {})
                memory['role_ids'] = [config['block_role_id']] if with_role else []
                config['blocks'][str(user_id)]['sync_pending'] = False
                if record:
                    record['role_owned'] = False
                self.save()
            finally:
                self.role_operations.discard(key)
        if send_notice:
            await self.admin_notice(guild_id, user_id, discord.Embed(title='🛑 Доступ к ботам заблокирован', color=COLORS['blocked'],
                description=f'**Модератор:** {text(moderator.display_name)} ({text(str(moderator))})\n**Причина:** {text(reason)}\n\n{APPEAL}'))

    async def revoke(self, guild_id, user_id, moderator, reason):
        config = self.config(guild_id)
        async with self.locks.setdefault((guild_id, user_id), asyncio.Lock()):
            await guard_site_command()
            guild = self.bot.get_guild(guild_id)
            member = await self.member(guild, user_id)
            record = config['members'].get(str(user_id))
            if record:
                record.update(state='revoked', remaining=0, pause_notice=False, manual_revoked=True,
                              revoked_at=time.time(), revocation_reason=reason, revoked_by=moderator.id)
            self.cancel_activation(guild_id, user_id)
            config['revocations'][str(user_id)] = {'reason': reason, 'at': time.time()}
            self.save()
            self.role_operations.add((guild_id, user_id))
            try:
                role = guild.get_role(int(config['role_id']))
                if member and role and any(r.id == role.id for r in member.roles):
                    await member.remove_roles(role, reason='KapiToshka: доступ отозван модератором')
                if record:
                    record['role_owned'] = False
                if member:
                    await self.remember_roles(member)
                else:
                    memory = config['role_memory'].setdefault(str(user_id), {})
                    memory['role_ids'] = [v for v in memory.get('role_ids', []) if v != config['role_id']]
                self.save()
                config['revocations'].pop(str(user_id), None)
                self.save()
            finally:
                self.role_operations.discard((guild_id, user_id))
        await self.admin_notice(guild_id, user_id, discord.Embed(title='🔑 Доступ к боту отозван', color=COLORS['blocked'],
            description=f'**Модератор:** {text(moderator.display_name)} ({text(str(moderator))})\n**Причина:** {text(reason)}\n\n{APPEAL}'))

    async def unblock_access(self, guild_id, user_id, moderator, reason):
        async with self.locks.setdefault((guild_id, user_id), asyncio.Lock()):
            await guard_site_command()
            config = self.config(guild_id)
            guild = self.bot.get_guild(guild_id)
            member = await self.member(guild, user_id)
            role = guild.get_role(config['block_role_id'])
            self.role_operations.add((guild_id, user_id))
            try:
                if member and role and any(r.id == role.id for r in member.roles):
                    await member.remove_roles(role, reason='KapiToshka: блокировка снята администратором')
                config['blocks'].pop(str(user_id), None)
                memory = config['role_memory'].get(str(user_id), {})
                memory['role_ids'] = [r for r in memory.get('role_ids', []) if r != config['block_role_id']]
                config.setdefault('audit', []).append({'action': 'unblock', 'user_id': user_id, 'moderator_id': moderator.id, 'reason': reason, 'at': time.time()})
                self.save()
            finally:
                self.role_operations.discard((guild_id, user_id))

    async def grant_access(self, guild_id, user_id, moderator, reason):
        config = self.config(guild_id)
        if str(user_id) in config['blocks']:
            raise RuntimeError('Участник заблокирован. Сначала снимите блокировку.')
        pending = self.pending(guild_id, user_id)
        if pending:
            return await self.decide(guild_id, pending['id'], moderator, 'approved', reason=reason)
        result = await self.reconcile(guild_id, user_id, claim=True)
        config.setdefault('audit', []).append({'action': 'grant', 'user_id': user_id, 'moderator_id': moderator.id, 'reason': reason, 'at': time.time()})
        self.save()
        return result

    async def remember_roles(self, member, *, refresh=True):
        if refresh:
            current = await self.member(member.guild, member.id)
            if current is None:
                return
            member = current
        config = self.config(member.guild.id)
        value = {'role_ids': [r.id for r in member.roles if r.id in (config['role_id'], config['block_role_id'])],
                 'joined_at': joined(member), 'present': True}
        if not value['role_ids'] and str(member.id) not in config['role_memory'] and str(member.id) not in config['members']:
            return
        if config['role_memory'].get(str(member.id)) != value:
            config['role_memory'][str(member.id)] = value
            self.save()

    async def sync_member(self, member):
        if (member.guild.id, member.id) in self.role_operations:
            return
        config = self.config(member.guild.id)
        memory = config['role_memory'].get(str(member.id))
        if not memory:
            await self.observe_manual_roles(member)
            return
        new_join = not memory.get('present', True) or (joined(member) and memory.get('joined_at') and joined(member) > memory['joined_at'] + 1)
        if not new_join:
            await self.observe_manual_roles(member)
            return
        roles = set(memory.get('role_ids', []))
        record = config['members'].get(str(member.id))
        if record and record['state'] == 'active' and record.get('role_owned'):
            await self.reconcile(member.guild.id, member.id)
            return
        if record and record.get('role_owned'):
            if record['state'] != 'active':
                roles.discard(config['role_id'])
        if str(member.id) in config['blocks']:
            roles.discard(config['role_id'])
        if str(member.id) in config['revocations']:
            roles.discard(config['role_id'])
        self.role_operations.add((member.guild.id, member.id))
        try:
            for role_id in roles.intersection((config['role_id'], config['block_role_id'])):
                if not any(r.id == role_id for r in member.roles):
                    await member.add_roles(self.role(member.guild, role_id), reason='KapiToshka: восстановление сохранённой роли после входа')
            await self.remember_roles(member)
        finally:
            self.role_operations.discard((member.guild.id, member.id))

    async def observe_manual_roles(self, member):
        if (member.guild.id, member.id) in self.role_operations:
            return
        config = self.config(member.guild.id)
        previous = config['role_memory'].get(str(member.id))
        actual = {r.id for r in member.roles}
        record = config['members'].get(str(member.id))
        if record and record.get('manual_revoked') and record['role_id'] in actual and str(member.id) not in config['blocks'] and str(member.id) not in config['revocations']:
            record.update(state='active', manual_revoked=False, role_owned=True, permanent=True,
                          pause_notice=False, pause_reason='', restored_at=time.time())
            self.save()
        if previous and config['role_id'] not in previous.get('role_ids', []) and config['role_id'] in actual:
            record = config['members'].get(str(member.id))
            if record and record['state'] in ('expired', 'revoked', 'paused'):
                record['role_owned'] = False
        if previous and config['block_role_id'] in previous.get('role_ids', []) and config['block_role_id'] not in actual:
            block = config['blocks'].get(str(member.id))
            if block and block.get('with_role') and not block.get('sync_pending'):
                config['blocks'].pop(str(member.id), None)
        elif config['block_role_id'] in actual and str(member.id) not in config['blocks']:
            config['blocks'][str(member.id)] = {'reason': 'Роль блокировки выдана администратором.', 'with_role': True, 'at': time.time()}
        if previous and config['role_id'] in previous.get('role_ids', []) and config['role_id'] not in actual:
            record = config['members'].get(str(member.id))
            if record and record['state'] == 'active':
                record.update(state='revoked', remaining=0, role_owned=False, pause_notice=False, manual_revoked=True, pause_reason='Роль снята администратором.')
                self.cancel_activation(member.guild.id, member.id)
        await self.remember_roles(member, refresh=False)

    async def on_member_join(self, member):
        if member.guild.id in self.configured_guilds():
            try:
                await self.sync_member(member)
            except Exception as exc:
                log.warning('Доступ: восстановление ролей %s будет повторено (%s).', member.id, type(exc).__name__)

    async def on_member_remove(self, member):
        if member.guild.id in self.configured_guilds():
            memory = self.config(member.guild.id)['role_memory'].get(str(member.id))
            if memory:
                memory['present'] = False
                self.save()
        for gid in self.configured_guilds():
            if int(self.config(gid)['required_guild_id']) == member.guild.id and str(member.id) in self.config(gid)['members']:
                await self._check_record(gid, member.id)

    async def on_member_update(self, before, after):
        gid = after.guild.id
        if gid not in self.configured_guilds() or (gid, after.id) in self.role_operations:
            return
        config = self.config(gid)
        relevant = {config['role_id'], config['block_role_id']}
        if {r.id for r in before.roles}.intersection(relevant) != {r.id for r in after.roles}.intersection(relevant):
            current = await self.member(after.guild, after.id)
            if current:
                await self.observe_manual_roles(current)

    def reminder_stage(self, app):
        if app['status'] != 'pending' or not app.get('message_id') or app.get('message_missing'):
            return
        remaining = app['deadline'] - time.time()
        stage = 'overdue' if remaining <= 0 else '1h' if remaining <= 3600 else '6h' if remaining <= 21600 else None
        if stage and stage not in app['reminders']:
            return stage

    async def reminder(self, guild_id, app):
        stage = self.reminder_stage(app)
        if not stage:
            return
        remaining = app['deadline'] - time.time()
        config = self.config(guild_id)
        channel = await self.channel(guild_id, config['reminder_channel_id'])
        url = f'https://discord.com/channels/{guild_id}/{app["channel_id"]}/{app["message_id"]}'
        embed = discord.Embed(title=f'⏰ Заявка {application_number(app["id"])} · Требуется рассмотрение', color=COLORS['blocked'] if stage != '6h' else COLORS['pending'],
            description=f'[Открыть заявку]({url})\n' + ('Заявка не рассмотрена за 24 часа.' if stage == 'overdue' else f'До срока осталось **{remaining_text(remaining)}**.'))
        await channel.send(content='@everyone', embed=embed, allowed_mentions=discord.AllowedMentions(everyone=True, users=False, roles=False))
        app['reminders'].extend(s for s in ('6h', '1h', 'overdue') if s not in app['reminders'] and (s == stage or stage == 'overdue' or stage == '1h' and s == '6h'))
        self.save()
        if stage == 'overdue':
            app['extended_deadline'] = app['deadline'] + 86400
            app['edit_pending'] = True
            app['delay_notice_pending'] = True
            self.save()

    async def retire_account_verification(self, guild_id):
        settings = self.fleet.settings.guild(guild_id)
        legacy = settings.get('verification')
        if not isinstance(legacy, dict):
            return
        retries = getattr(self, '_verification_retire_retry', {})
        if retries.get(guild_id, 0) > time.monotonic():
            return
        self._verification_retire_retry = retries
        retries[guild_id] = time.monotonic() + 300
        reference = legacy.get('last_message')
        if reference:
            try:
                channel = await self.channel(guild_id, reference['channel_id'])
                message = await channel.fetch_message(reference['message_id'])
                if message.author.id == self.bot.user.id:
                    await message.edit(embed=discord.Embed(title='Верификация отключена',
                        description='Проверка возраста аккаунта больше не требуется.', color=0xE99B35),
                        view=None, allowed_mentions=discord.AllowedMentions.none())
            except discord.NotFound:
                pass
        settings.pop('verification', None)
        self.save()

    async def resume_activation(self, guild_id, app):
        result = await self.reconcile(guild_id, app['user_id'], claim=True)
        record = self.config(guild_id)['members'].get(str(app['user_id']))
        if not record or record['state'] != 'active':
            app['activation_pending'] = False
            self.save()
            raise RuntimeError(result)
        app.update(status='approved', activation_pending=False, notice_pending=True, edit_pending=True)
        app.get('action_attempts', {}).pop('обновление карточки', None)
        self.save()

    async def delay_notice(self, app):
        if not await self.notify(app['user_id'], discord.Embed(title=f'⏳ Заявка {application_number(app["id"])} ещё на рассмотрении', color=COLORS['pending'],
                                 description='Модерация не успела рассмотреть заявку за 24 часа. Приносим извинения. '
                                 'Ожидайте ещё до 24 часов — отправлять заявку повторно не нужно.')):
            return False
        app['delay_notice_pending'] = False
        self.save()

    async def retry_application_actions(self, guild_id, app):
        async with self.delivery_locks.setdefault(('decision', guild_id, app['id']), asyncio.Lock()):
            if app.get('activation_pending'):
                await self.application_attempt(app, 'выдача доступа', lambda: self.resume_activation(guild_id, app))
                if app.get('activation_pending') and app['action_attempts'].get('выдача доступа', 0) >= APPLICATION_ATTEMPTS:
                    app['activation_pending'] = False
                    self.save()
            if app.get('notice_pending'):
                await self.application_attempt(app, 'уведомление о решении', lambda: self.decision_notice(app))
            if app.get('edit_pending'):
                await self.application_attempt(app, 'обновление карточки', lambda: self.update_application(guild_id, app))
            if self.reminder_stage(app):
                await self.application_attempt(app, 'напоминание', lambda: self.reminder(guild_id, app))
            if app.get('delay_notice_pending'):
                await self.application_attempt(app, 'уведомление о задержке', lambda: self.delay_notice(app))

    async def application_watch(self):
        while not self.bot.is_closed():
            if self.bot.is_ready() and not getattr(self.bot, 'gateway_disconnected', False):
                for gid in self.configured_guilds():
                    try:
                        guild = self.bot.get_guild(gid)
                        if guild is None:
                            continue
                        try:
                            await self.retire_account_verification(gid)
                        except (discord.HTTPException, RuntimeError, OSError, TimeoutError):
                            pass
                        for notice in list(self.config(gid)['notices']):
                            if await self.notify(notice['user_id'], discord.Embed.from_dict(notice['embed'])):
                                self.config(gid)['notices'].remove(notice)
                                self.save()
                        for uid, block in list(self.config(gid)['blocks'].items()):
                            if block.get('sync_pending'):
                                actor = type('Actor', (), {'id': block['moderator_id'], 'display_name': block['moderator_name'], '__str__': lambda self: self.display_name})()
                                await self.block(gid, int(uid), actor, block['reason'], with_role=block.get('with_role', False), send_notice=False)
                        for uid, removal in list(self.config(gid)['revocations'].items()):
                            member = await self.member(guild, int(uid))
                            role = guild.get_role(self.config(gid)['role_id'])
                            if member and role and any(r.id == role.id for r in member.roles):
                                await member.remove_roles(role, reason='KapiToshka: повтор отзыва доступа')
                            self.config(gid)['revocations'].pop(uid, None)
                            memory = self.config(gid)['role_memory'].get(uid, {})
                            memory['role_ids'] = [r for r in memory.get('role_ids', []) if r != self.config(gid)['role_id']]
                            self.save()
                        if gid not in self.roster_ready:
                            cached_members = getattr(guild, 'members', ())
                            if isinstance(cached_members, dict):
                                cached_members = cached_members.values()
                            role_memory = self.config(gid)['role_memory']
                            for member in tuple(cached_members):
                                if str(member.id) in role_memory:
                                    await self.sync_member(member)
                            self.roster_ready.add(gid)
                        for app in list(self.config(gid)['applications'].values()):
                            await self.retry_application_actions(gid, app)
                    except Exception as exc:
                        log.warning('Доступ: проверка сервера %s будет повторена (%s).', gid, type(exc).__name__)
            await asyncio.sleep(60)


class ApplicationClaim(discord.ui.View):
    def __init__(self, service, interaction):
        super().__init__(timeout=600)
        self.service, self.guild_id, self.owner = service, interaction.guild.id, interaction.user.id

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner or not interaction.guild or interaction.guild.id != self.guild_id:
            await reply(interaction, 'Это личное окно другого участника.')
            return False
        return True

    @discord.ui.button(label='Подтвердить', emoji='✅', style=discord.ButtonStyle.success)
    async def confirm(self, interaction, button):
        if not await self.interaction_check(interaction):
            return
        config = self.service.config(self.guild_id)
        if str(self.owner) in config['blocks']:
            await reply(interaction, embed=self.service.error_embed(self.guild_id, 'Вы больше не можете отправлять заявки. Причина: ' + config['blocks'][str(self.owner)]['reason']))
            return
        pending = self.service.pending(self.guild_id, self.owner)
        if pending and pending.get('message_id'):
            await reply(interaction, f'Заявка **{application_number(pending["id"])}** уже на рассмотрении. Решение придёт в ЛС; повторная отправка не требуется.')
            return
        record = config['members'].get(str(self.owner))
        eligible = not (record and (record.get('manual_revoked') or record['state'] in ('revoked', 'expired')))
        has_access = bool(eligible and record and (record.get('permanent') or record['state'] in ('active', 'paused')))
        approved = any(app['user_id'] == self.owner and app.get('access_type', STANDARD_ACCESS) == STANDARD_ACCESS and (app.get('activation_pending') or eligible and app['status'] == 'approved') for app in config['applications'].values())
        if not has_access and not approved:
            await interaction.response.send_modal(ScreenshotModal(self.service, self.guild_id, self.owner))
            return
        await interaction.response.defer(ephemeral=True)
        try:
            result = await self.service.reconcile(self.guild_id, self.owner, claim=True)
            if result.startswith('✅'):
                await reply(interaction, result)
            else:
                await reply(interaction, embed=self.service.error_embed(self.guild_id, result))
        except (RuntimeError, discord.HTTPException) as exc:
            await reply(interaction, embed=self.service.error_embed(self.guild_id, str(exc)[:1800] if isinstance(exc, RuntimeError) else 'Discord недоступен. Повторите проверку позже.'))


class ScreenshotModal(discord.ui.Modal, title='Подтвердите заявку'):
    def __init__(self, service, guild_id, user_id):
        super().__init__(timeout=600)
        self.service, self.guild_id, self.owner = service, guild_id, user_id
        self.file = discord.ui.FileUpload(min_values=1, max_values=1, required=True)
        self.add_item(discord.ui.Label(text='Скриншот публикации в Forgotten', description='Один PNG, JPEG или WebP, до 8 МБ. Должны быть видны аватарка, имя и отправленный баннер.', component=self.file))

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True)
        if interaction.user.id != self.owner or interaction.guild_id != self.guild_id:
            await reply(interaction, 'Это чужая форма.')
            return
        try:
            if len(self.file.values) != 1:
                raise RuntimeError('Прикрепите ровно один скриншот.')
            result = await self.service.submit(self.guild_id, self.owner, self.file.values[0])
            await reply(interaction, result)
        except (RuntimeError, discord.HTTPException, OSError) as exc:
            if str(exc) != DELIVERY_FAILURE:
                log.warning('Заявка участника %s не доставлена (%s).', self.owner, type(exc).__name__)
            await reply(interaction, embed=self.service.error_embed(self.guild_id, str(exc)[:1800] if isinstance(exc, RuntimeError) else 'Discord не подтвердил доставку. Повторите отправку: повторная заявка не создастся.'))


class ApplicationReview(discord.ui.View):
    def __init__(self, service, guild_id, app_id):
        super().__init__(timeout=None)
        self.service, self.guild_id, self.app_id = service, guild_id, app_id
        for action, label, style in [('approved', 'Принять', discord.ButtonStyle.success), ('rejected', 'Отказать', discord.ButtonStyle.danger), ('blocked', 'Отказать с блокировкой', discord.ButtonStyle.danger)]:
            if action == 'blocked' and service.config(guild_id)['applications'][str(app_id)].get('access_type') == MULTI_ACCESS:
                continue
            button = discord.ui.Button(label=label, style=style, custom_id=f'kapi:application:{guild_id}:{app_id}:{action}')
            button.disabled = service.config(guild_id)['applications'][str(app_id)]['status'] != 'pending'
            async def callback(interaction, decision=action):
                if decision == 'approved':
                    await interaction.response.defer(ephemeral=True)
                    try:
                        await reply(interaction, await service.decide(guild_id, app_id, interaction.user, decision))
                    except (RuntimeError, discord.HTTPException) as exc:
                        await reply(interaction, str(exc)[:1800] if isinstance(exc, RuntimeError) else 'Выдача не завершена. Сохранённое действие будет проверено повторно.')
                else:
                    await interaction.response.send_modal(DecisionModal(service, guild_id, app_id=app_id, action=decision, owner=interaction.user.id))
            button.callback = callback
            self.add_item(button)

    async def interaction_check(self, interaction):
        return interaction.guild_id == self.guild_id and await self.service.require_manager(interaction, review=True)


class DecisionModal(discord.ui.Modal, title='Решение модератора'):
    def __init__(self, service, guild_id, *, app_id=None, user_id=None, action, owner):
        super().__init__(timeout=600)
        self.service, self.guild_id, self.app_id, self.user_id, self.action, self.owner = service, guild_id, app_id, user_id, action, owner
        self.reason = discord.ui.TextInput(label='Причина', style=discord.TextStyle.paragraph, required=True, max_length=800)
        self.add_item(self.reason)
        self.with_role = None
        if action == 'blocked':
            self.with_role = discord.ui.Select(options=[discord.SelectOption(label='Без роли: запрет заявок', value='no', default=True), discord.SelectOption(label='С ролью блокировки', value='yes')])
            self.add_item(discord.ui.Label(text='Выдать роль блокировки?', component=self.with_role))

    async def on_submit(self, interaction):
        if interaction.user.id != self.owner or interaction.guild_id != self.guild_id or not await self.service.require_manager(interaction, review=self.app_id is not None):
            return
        await interaction.response.defer(ephemeral=True)
        try:
            with_role = bool(self.with_role and self.with_role.values == ['yes'])
            if self.app_id is not None:
                result = await self.service.decide(self.guild_id, self.app_id, interaction.user, self.action, reason=str(self.reason), with_role=with_role)
            elif self.action == 'blocked':
                await self.service.block(self.guild_id, self.user_id, interaction.user, str(self.reason), with_role=with_role)
                result = '✅ Доступ и новые заявки заблокированы.'
            else:
                await self.service.revoke(self.guild_id, self.user_id, interaction.user, str(self.reason))
                result = '✅ Доступ отозван.'
            await reply(interaction, result)
        except (RuntimeError, discord.HTTPException) as exc:
            await reply(interaction, str(exc)[:1800] if isinstance(exc, RuntimeError) else 'Discord не подтвердил изменение роли. Действие сохранено; проверьте права бота.')


class ResumeAccess(discord.ui.View):
    def __init__(self, service, guild_id=None):
        super().__init__(timeout=None)
        self.service, self.guild_id = service, guild_id

    @discord.ui.button(label='Проверить участие', style=discord.ButtonStyle.success, custom_id='kapi:access:resume')
    async def confirm(self, interaction, button):
        await interaction.response.defer(ephemeral=True)
        gids = [self.guild_id] if self.guild_id else self.service.configured_guilds()
        messages = []
        for gid in gids:
            record = self.service.config(gid)['members'].get(str(interaction.user.id))
            if record:
                try:
                    result = await self.service.reconcile(gid, interaction.user.id, claim=True)
                    if not result.startswith('✅'):
                        await reply(interaction, embed=self.service.error_embed(gid, result))
                    else:
                        messages.append(result)
                except (RuntimeError, discord.HTTPException):
                    messages.append('Не удалось проверить участие. Повторите позже.')
        if messages:
            await reply(interaction, '\n'.join(messages)[:1800])
        elif not any(str(interaction.user.id) in self.service.config(gid)['members'] for gid in gids):
            await reply(interaction, 'Доступ не найден. Откройте сообщение «Получить доступ» на сервере.')


class AccessAdmin(discord.ui.View):
    def __init__(self, service, interaction):
        super().__init__(timeout=900)
        self.service, self.guild_id, self.owner = service, interaction.guild.id, interaction.user.id
        self.user_id = None
        self.remove_item(self.managers)
        config = service.config(self.guild_id)
        for widget, key in ((self.moderators, 'moderator_role_ids'), (self.managers, 'manager_role_ids')):
            widget.default_values = [discord.SelectDefaultValue(id=r, type=discord.SelectDefaultValueType.role) for r in config[key] if interaction.guild.get_role(r)]

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner or interaction.guild_id != self.guild_id:
            await reply(interaction, 'Это личная панель другого администратора.')
            return False
        return await self.service.require_manager(interaction)

    def embed(self):
        config = self.service.config(self.guild_id)
        embed = discord.Embed(title='🔑 KapiToshka · Управление доступом', color=COLORS['pending'], description='Заявки · постоянный доступ · модерация\nВыберите участника, чтобы проверить его доступ.')
        embed.set_footer(text=PROJECT_FOOTER)
        if self.user_id:
            uid = str(self.user_id)
            memory = config['role_memory'].get(uid, {})
            record = config['members'].get(uid)
            apps = [a for a in config['applications'].values() if a['user_id'] == self.user_id]
            embed.add_field(name=f'Участник · {self.user_id}', value=f'<@{self.user_id}>\nРоль доступа: **{"есть" if config["role_id"] in memory.get("role_ids", []) else "нет"}**\n'
                            f'Подарок: **{ACCESS_STATUS.get(record["state"], record["state"]) if record else "не получен"}**\n'
                            + ('Срок: постоянно\n' if record else '')
                            + f'Заявок: {len(apps)}\nБлокировка: **{"да" if uid in config["blocks"] else "нет"}**', inline=False)
            if uid in config['blocks']:
                embed.add_field(name='Причина блокировки', value=text(config['blocks'][uid]['reason']), inline=False)
        embed.add_field(name='Модерация', value=f'<#{config["review_channel_id"]}> · <@&{config["review_role_id"]}>\nНапоминания: <#{config["reminder_channel_id"]}>', inline=False)
        return embed

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder='Выберите участника', row=0)
    async def member(self, interaction, select):
        self.user_id = select.values[0].id
        await interaction.response.defer()
        guild = self.service.bot.get_guild(self.guild_id)
        member = await self.service.member(guild, self.user_id)
        if member:
            await self.service.sync_member(member)
        await interaction.edit_original_response(embed=self.embed(), view=self)

    @discord.ui.select(cls=discord.ui.RoleSelect, placeholder='Роли рассмотрения заявок', min_values=0, max_values=10, row=1)
    async def moderators(self, interaction, select):
        self.service.config(self.guild_id)['moderator_role_ids'] = [r.id for r in select.values]
        self.service.save()
        await interaction.response.send_message('✅ Роли модерации сохранены.', ephemeral=True)

    @discord.ui.select(cls=discord.ui.RoleSelect, placeholder='Роли доступа к административным командам', min_values=0, max_values=10, row=2)
    async def managers(self, interaction, select):
        if not (interaction.user.guild_permissions.administrator or interaction.user.id == interaction.guild.owner_id):
            await reply(interaction, 'Назначать роли управления может только владелец или администратор сервера.')
            return
        self.service.config(self.guild_id)['manager_role_ids'] = [r.id for r in select.values]
        self.service.save()
        await interaction.response.send_message('✅ Роли управления сохранены. Владелец и администраторы сохраняют доступ.', ephemeral=True)

    @discord.ui.button(label='Забрать доступ', style=discord.ButtonStyle.danger, row=3)
    async def revoke(self, interaction, button):
        await self.open_decision(interaction, 'revoke')

    @discord.ui.button(label='Заблокировать доступ', style=discord.ButtonStyle.danger, row=3)
    async def block(self, interaction, button):
        await self.open_decision(interaction, 'blocked')

    async def open_decision(self, interaction, action):
        if not self.user_id:
            await reply(interaction, 'Сначала выберите участника.')
            return
        await interaction.response.send_modal(DecisionModal(self.service, self.guild_id, user_id=self.user_id, action=action, owner=self.owner))

    @discord.ui.button(label='Снять блокировку', style=discord.ButtonStyle.secondary, row=3)
    async def unblock(self, interaction, button):
        if not self.user_id:
            await reply(interaction, 'Сначала выберите участника.')
            return
        await interaction.response.defer(ephemeral=True)
        await self.service.unblock_access(self.guild_id, self.user_id, interaction.user, 'Блокировка снята в панели Discord')
        await reply(interaction, '✅ Блокировка снята. Принятые заявки и история решений сохранены.')

    @discord.ui.button(label='Опубликовать доступ', style=discord.ButtonStyle.success, row=4)
    async def publish(self, interaction, button):
        await interaction.response.send_message('Выберите канал и роль доступа.', view=TrialPublishView(self.service, interaction), ephemeral=True)

    @discord.ui.button(label='Ссылки и каналы', style=discord.ButtonStyle.secondary, row=4)
    async def settings(self, interaction, button):
        await interaction.response.send_modal(AccessConfig(self.service, self.guild_id, self.owner))

    @discord.ui.button(label='Настройки ботов', style=discord.ButtonStyle.primary, row=4)
    async def voice_settings(self, interaction, button):
        from admin_tools import UnifiedAdminPanel
        view = UnifiedAdminPanel(self.service.fleet, self.guild_id)
        await interaction.response.send_message(embed=await view.embed(), view=view, ephemeral=True)
        view.message = await interaction.original_response()


class AccessConfig(discord.ui.Modal, title='Настройки доступа'):
    def __init__(self, service, guild_id, owner):
        super().__init__(timeout=600)
        self.service, self.guild_id, self.owner = service, guild_id, owner
        config = service.config(guild_id)
        self.sponsor = discord.ui.TextInput(label='Power Rust: приглашение', default=config['invite'], max_length=200)
        self.forgotten = discord.ui.TextInput(label='Forgotten: приглашение', default=config['forgotten_invite'], max_length=200)
        self.project = discord.ui.TextInput(label='KapiToshka: приглашение', default=config['project_invite'], max_length=200)
        self.ids = discord.ui.TextInput(label='ID: спонсор / заявки / напоминания', default=f'{config["required_guild_id"]}\n{config["review_channel_id"]}\n{config["reminder_channel_id"]}', style=discord.TextStyle.paragraph)
        self.roles = discord.ui.TextInput(label='ID ролей: доступ / пинг / блокировка', default=f'{config["role_id"]}\n{config["review_role_id"]}\n{config["block_role_id"]}', style=discord.TextStyle.paragraph)
        for widget in (self.sponsor, self.forgotten, self.project, self.ids, self.roles):
            self.add_item(widget)

    async def on_submit(self, interaction):
        if interaction.user.id != self.owner or interaction.guild_id != self.guild_id or not await self.service.require_manager(interaction):
            return
        try:
            links = [invite(str(w)) for w in (self.sponsor, self.forgotten, self.project)]
            ids = [int(v.strip()) for v in str(self.ids).splitlines()]
            roles = [int(v.strip()) for v in str(self.roles).splitlines()]
            if len(ids) != 3 or len(roles) != 3 or any(v <= 0 for v in ids + roles):
                raise ValueError
            config = self.service.config(self.guild_id)
            config.update(zip(('invite', 'forgotten_invite', 'project_invite'), links))
            config.update(zip(('required_guild_id', 'review_channel_id', 'reminder_channel_id'), ids))
            config.update(zip(('role_id', 'review_role_id', 'block_role_id'), roles))
            self.service.save()
            self.service.refreshed_offers.discard(self.guild_id)
            await reply(interaction, '✅ Настройки сохранены. Уже выданный доступ сохраняет свою роль.')
        except (ValueError, RuntimeError) as exc:
            await reply(interaction, str(exc) if isinstance(exc, RuntimeError) else 'Введите по три положительных ID, каждый с новой строки.')


def create_controller(fleet):
    from discord.ext import commands
    from main import BridgeBot, BotSelector, PanelHTTPGuard, require_control

    class Controller(commands.Bot):
        def __init__(self):
            intents = discord.Intents.default()
            intents.members = True
            intents.voice_states = True
            self.panel_http_guard = PanelHTTPGuard(self)
            super().__init__(command_prefix=(), help_command=None, intents=intents, http_trace=self.panel_http_guard.trace)
            self.fleet, self.primary, self.slot = fleet, True, 0
            self.stopping, self.gateway_disconnected = False, False
            self.synced_guilds, self.command_sync_lock = set(), asyncio.Lock()
            self.admin_restore_task = None
            self.active_controls = set()

        def track_control(self):
            BridgeBot.track_control(self)

        def start_admin_restore(self):
            if self.stopping:
                return
            if self.admin_restore_task is None or self.admin_restore_task.done():
                if self.admin_restore_task and not self.admin_restore_task.cancelled():
                    self.admin_restore_task.exception()
                self.admin_restore_task = asyncio.create_task(self.watch_admin_restore(), name='controller-admin-restore')

        async def watch_admin_restore(self):
            reported = -float('inf')
            while not self.is_closed() and not self.stopping:
                if self.is_ready() and not self.gateway_disconnected:
                    try:
                        await asyncio.wait_for(fleet.restore_admin(), timeout=30)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if time.monotonic() - reported >= 60:
                            log.warning('Основной бот: восстановление админ-панели будет повторено (%s).', type(exc).__name__)
                            reported = time.monotonic()
                await asyncio.sleep(10)

        async def setup_hook(self):
            if await self.tree.fetch_commands():
                commands = self.tree.get_commands()
                self.tree.clear_commands(guild=None)
                await self.tree.sync()
                for command in commands:
                    self.tree.add_command(command)

        async def sync_server(self, guild):
            await BridgeBot.sync_server(self, guild)

        async def on_ready(self):
            self.gateway_disconnected = False
            fleet.trials.start()
            self.start_admin_restore()
            for guild in self.guilds:
                try:
                    await self.sync_server(guild)
                except (discord.HTTPException, OSError, TimeoutError):
                    log.warning('Основной бот: обновление команд сервера отложено. Действующие сервисы продолжают работу.')
            try:
                await fleet.restore_admin()
            except (discord.HTTPException, OSError, TimeoutError):
                log.warning('Основной бот: сохранённая админ-панель пока не восстановлена. Используйте /admin для повторной публикации.')
            print('[OK] Основной бот: заявки, доступ и административные команды готовы.', flush=True)

        async def on_disconnect(self):
            self.gateway_disconnected = True

        async def on_resumed(self):
            self.gateway_disconnected = False
            self.start_admin_restore()

        async def on_guild_join(self, guild):
            await self.sync_server(guild)

        async def close(self):
            self.stopping = True
            controls = [task for task in self.active_controls if task is not asyncio.current_task() and not task.done()]
            for task in controls:
                task.cancel()
            await asyncio.gather(*controls, return_exceptions=True)
            self.active_controls.clear()
            if self.admin_restore_task:
                self.admin_restore_task.cancel()
                await asyncio.gather(self.admin_restore_task, return_exceptions=True)
                self.admin_restore_task = None
            await fleet.trials.close()
            await super().close()

    bot = Controller()
    from admin_tools import register_admin_command
    register_admin_command(bot, lambda: fleet)

    @bot.tree.command(name='панель', description='Личная панель администратора: доступ, заявки и настройки')
    @discord.app_commands.guild_only()
    @discord.app_commands.default_permissions(administrator=True)
    async def panel(interaction):
        if await require_control(interaction):
            view = AccessAdmin(fleet.trials, interaction)
            await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)

    @bot.tree.command(name='подключить', description='Подключить выбранного голосового бота')
    @discord.app_commands.guild_only()
    @discord.app_commands.default_permissions(administrator=True)
    async def connect(interaction):
        if await require_control(interaction):
            await interaction.response.send_message('Выберите голосового бота.', view=BotSelector(fleet, interaction, join_only=True), ephemeral=True)

    @bot.tree.command(name='управление', description='Опубликовать панель выбранного голосового бота')
    @discord.app_commands.guild_only()
    @discord.app_commands.default_permissions(administrator=True)
    async def controls(interaction):
        if await require_control(interaction):
            await interaction.response.send_message('Выберите голосового бота.', view=BotSelector(fleet, interaction), ephemeral=True)

    @bot.tree.error
    async def command_error(interaction, error):
        log.warning('Основной бот: команда не выполнена (%s).', type(error).__name__)
        await reply(interaction, 'Не удалось выполнить команду. Проверьте права основного бота.')

    return bot
