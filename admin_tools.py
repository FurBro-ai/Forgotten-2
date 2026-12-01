import discord
from functools import partial

from main import AdminPanel, PANEL_ACTION_FAILED, log, require_control


def owner_allowed(interaction):
    owner_id = getattr(interaction.guild, 'owner_id', None)
    return bool(owner_id and interaction.user.id == owner_id)


async def respond(interaction, message=None, **kwargs):
    target = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
    await target(message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(), **kwargs)


class SettingsModal(discord.ui.Modal):
    def __init__(self, panel, interaction, title, widget, callback, *, selected=True):
        super().__init__(title=title, timeout=300)
        self.panel, self.owner, self.guild_id = panel, interaction.user.id, interaction.guild.id
        self.slot = panel.selected_slot if selected else None
        self.widget, self.apply = widget, callback
        self.add_item(discord.ui.Label(text=title, component=widget))

    async def on_submit(self, interaction):
        if interaction.user.id != self.owner or interaction.guild_id != self.guild_id or not owner_allowed(interaction):
            await respond(interaction, 'Настройки доступны только владельцу этого сервера.')
            return
        if self.slot is not None and self.panel.selected_slot != self.slot:
            await respond(interaction, 'В панели выбран другой бот. Откройте настройку заново.')
            return
        try:
            await self.apply(interaction, self.widget)
        except Exception as exc:
            log.warning('Admin: сохранение настройки: %s', str(exc) or type(exc).__name__)
            await respond(interaction, PANEL_ACTION_FAILED)


class UnifiedAdminPanel(AdminPanel):
    def __init__(self, fleet, guild_id):
        super().__init__(fleet, guild_id)
        self.clear_items()
        self.choose_bot.row = 0
        self.add_item(self.choose_bot)
        self.settings_buttons = []
        for action, label in [('voice', '🔊 Голосовой канал'), ('roles', '🎙 Роли голоса'), ('hidden', '🔒 Скрытые роли'),
                              ('panel', '💬 Канал панели'), ('errors', '📋 Канал ошибок')]:
            async def callback(interaction, setting=action):
                await self.open_setting(interaction, setting)
            button = self.button(label, 'setting:' + action, 1, callback)
            self.settings_buttons.append((button, action))
        self.audio.row, self.all_audio.row = 2, 2
        self.add_item(self.audio)
        self.add_item(self.all_audio)
        self.button('Перезапустить мост', 'restart', 2, lambda i: self.perform(i, 'restart'))
        self.button('Отправить панель', 'publish', 2, lambda i: self.perform(i, 'publish'))
        self.profile_button = self.button('Профиль KapiToshka', 'profile', 2, self.profile)
        self.record.row, self.protection.row = 3, 3
        self.add_item(self.record)
        self.add_item(self.protection)
        self.button('Доступ и заявки', 'access', 3, self.trial_message, style=discord.ButtonStyle.success)
        self.button('Отправить доступ', 'offer', 3, self.publish_access)
        self.button('Роли модерации', 'moderators', 4, lambda i: self.open_setting(i, 'moderators'))
        self.button('Ссылки и роли доступа', 'access_config', 4, self.access_config)
        self.button('Обновить панель', 'refresh', 4, self.manual_refresh)
        self.update_options()

    def button(self, label, action, row, callback, *, style=discord.ButtonStyle.secondary):
        item = discord.ui.Button(label=label, style=style, custom_id=f'kapi:admin:{action}', row=row)
        item.callback = callback
        self.add_item(item)
        return item

    def update_options(self):
        super().update_options()
        for button, action in getattr(self, 'settings_buttons', []):
            button.custom_id = f'kapi:admin:setting:{action}:{self.selected_slot}'
        if hasattr(self, 'profile_button'):
            self.profile_button.label = 'Профиль: ' + ('вкл' if getattr(self.selected().manager, 'paired_search', False) else 'выкл')

    async def interaction_check(self, interaction):
        if not await super().interaction_check(interaction):
            return False
        custom_id = (interaction.data or {}).get('custom_id', '')
        if custom_id.startswith('kapi:admin:setting:') and custom_id.rsplit(':', 1)[-1] != str(self.selected_slot):
            await respond(interaction, 'В панели выбран другой бот. Используйте обновлённые кнопки.')
            return False
        return True

    async def embed(self):
        embed = await super().embed()
        embed.title = '⚙️ KapiToshka · Админ-панель'
        return embed

    async def open_setting(self, interaction, action):
        settings = self.fleet.settings.bot(self.guild_id, self.selected_slot)
        title, role_ids, channel_id = '', None, None
        if action == 'roles':
            title, role_ids = 'Роли передачи голоса', settings.get('role_ids', [])
            apply = partial(AdminPanel.roles, self)
        elif action == 'hidden':
            title, role_ids = 'Скрытые роли передачи голоса', settings.get('hidden_role_ids', [])
            apply = self.apply_hidden
        elif action == 'voice':
            title, channel_id, apply = 'Голосовой канал', settings.get('voice_channel_id'), partial(AdminPanel.voice_channel, self)
        elif action == 'panel':
            title, channel_id, apply = 'Канал панели', self.fleet.settings.panel_destination(self.guild_id, self.selected_slot, self.selected().primary), partial(AdminPanel.panel_channel, self)
        elif action == 'errors':
            title, channel_id, apply = 'Канал ошибок', self.fleet.settings.guild(self.guild_id).get('error_channel_id'), self.apply_errors
        elif action == 'moderators':
            title, role_ids, apply = 'Роли рассмотрения заявок', self.fleet.trials.config(self.guild_id)['moderator_role_ids'], self.apply_moderators
        else:
            raise RuntimeError('Неизвестная настройка.')
        if role_ids is not None:
            widget = discord.ui.RoleSelect(min_values=0, max_values=10)
            widget.default_values = [discord.SelectDefaultValue(id=value, type=discord.SelectDefaultValueType.role) for value in role_ids if interaction.guild.get_role(value)]
        else:
            widget = discord.ui.ChannelSelect(channel_types=[discord.ChannelType.voice] if action == 'voice' else [discord.ChannelType.text])
            if channel_id and interaction.guild.get_channel(channel_id):
                widget.default_values = [discord.SelectDefaultValue(id=channel_id, type=discord.SelectDefaultValueType.channel)]
        await interaction.response.send_modal(SettingsModal(self, interaction, title, widget, apply, selected=action in ('roles', 'hidden', 'voice', 'panel')))

    async def apply_hidden(self, interaction, select):
        bot = self.selected()
        self.fleet.settings.bot(self.guild_id, bot.slot)['hidden_role_ids'] = [r.id for r in select.values if r.id != self.guild_id]
        self.fleet.settings.save()
        bot.authorized_speakers = frozenset()
        with bot.manager.router.lock:
            bot.manager.router.members.clear()
        for output in getattr(bot.manager.mixer, 'outputs', ()):
            output.clear()
        await interaction.response.defer(ephemeral=True)
        await bot.refresh_speakers()
        await self.refresh()
        await respond(interaction, '✅ Скрытые роли сохранены.')

    async def apply_errors(self, interaction, select):
        channel = interaction.guild.get_channel(select.values[0].id)
        if not channel:
            raise RuntimeError('Канал не найден.')
        actor = getattr(self.fleet, 'controller', None) or self.fleet.entries[0][0]
        guild = actor.get_guild(self.guild_id)
        permissions = channel.permissions_for(guild.me)
        if not (permissions.view_channel and permissions.send_messages):
            raise RuntimeError('Основной бот не может отправлять сообщения в выбранный канал.')
        self.fleet.settings.guild(self.guild_id)['error_channel_id'] = channel.id
        self.fleet.settings.save()
        await interaction.response.defer(ephemeral=True)
        await self.refresh()
        await respond(interaction, '✅ Канал ошибок сохранён.')

    async def apply_moderators(self, interaction, select):
        self.fleet.trials.config(self.guild_id)['moderator_role_ids'] = [r.id for r in select.values if r.id != self.guild_id]
        self.fleet.settings.save()
        await respond(interaction, '✅ Роли модерации заявок сохранены. Команды остаются доступны только владельцу сервера.')

    async def publish_access(self, interaction):
        from trial_subscription import TrialPublishView
        await interaction.response.send_message('Выберите канал и роль доступа.', view=TrialPublishView(self.fleet.trials, interaction), ephemeral=True)

    async def access_config(self, interaction):
        from access_applications import AccessConfig
        await interaction.response.send_modal(AccessConfig(self.fleet.trials, self.guild_id, interaction.user.id))

    async def manual_refresh(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        self.start_updates()
        await self.refresh()
        await respond(interaction, '✅ Панель обновлена.')


class OwnerAdminMenu(discord.ui.View):
    def __init__(self, fleet, interaction):
        super().__init__(timeout=300)
        self.fleet, self.owner, self.guild_id = fleet, interaction.user.id, interaction.guild.id

    async def interaction_check(self, interaction):
        if interaction.guild_id != self.guild_id or interaction.user.id != self.owner or not owner_allowed(interaction):
            await respond(interaction, 'Меню доступно только владельцу сервера.')
            return False
        return True

    @discord.ui.button(label='Отправить админ-панель', emoji='⚙️', style=discord.ButtonStyle.primary)
    async def publish(self, interaction, button):
        if not await self.interaction_check(interaction):
            return
        await self.fleet.publish_admin(interaction)
        self.stop()


def register_admin_command(bot, fleet_provider):
    @bot.tree.command(name='admin', description='Владелец сервера: опубликовать общую админ-панель')
    @discord.app_commands.guild_only()
    @discord.app_commands.default_permissions(administrator=True)
    async def admin(interaction):
        if not await require_control(interaction):
            return
        await interaction.response.send_message('⚙️ Отправьте админ-панель в этот канал. Управлять ей сможет только владелец сервера.',
                                                view=OwnerAdminMenu(fleet_provider(), interaction), ephemeral=True)
