import asyncio
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
import trial_subscription as trial


def missing_member():
    return main.discord.NotFound(SimpleNamespace(status=404, reason='Not Found'), {'code': 10007, 'message': 'Unknown Member'})


class Role:
    def __init__(self, role_id, position=1):
        self.id, self.position, self.managed = role_id, position, False

    def __lt__(self, other):
        return self.position < other.position

    def is_default(self):
        return False


class Member:
    bot = False

    def __init__(self, user_id):
        self.id, self.roles = user_id, []
        self.grants, self.removals = 0, 0
        self.add_failure = None

    async def add_roles(self, role, **kwargs):
        if self.add_failure:
            raise self.add_failure
        self.grants += 1
        if not any(value.id == role.id for value in self.roles):
            self.roles.append(role)

    async def remove_roles(self, role, **kwargs):
        self.removals += 1
        self.roles = [value for value in self.roles if value.id != role.id]


class Guild:
    def __init__(self, guild_id):
        self.id, self.members, self.channels = guild_id, {}, {}
        self.role = Role(trial.TRIAL_ROLE_ID)
        self.me = SimpleNamespace(top_role=Role(99, 100), guild_permissions=SimpleNamespace(manage_roles=True))
        self.fetch_failure = None

    def get_role(self, role_id):
        return self.role if role_id == self.role.id else None

    async def fetch_member(self, user_id):
        if self.fetch_failure:
            raise self.fetch_failure
        if user_id not in self.members:
            raise missing_member()
        return self.members[user_id]

    def get_channel(self, channel_id):
        return self.channels.get(channel_id)


def fixture(settings):
    guild, official = Guild(111), Guild(trial.OFFICIAL_GUILD_ID)
    member = Member(7)
    guild.members[7], official.members[7] = member, Member(7)
    user = SimpleNamespace(primary_guild=SimpleNamespace(id=guild.id, tag='Kapi', identity_enabled=True), send=AsyncMock())
    bot = SimpleNamespace(get_guild=lambda value: {guild.id: guild, official.id: official}.get(value),
                          fetch_user=AsyncMock(return_value=user), add_view=Mock(), is_closed=lambda: False,
                          is_ready=lambda: False)
    fleet = SimpleNamespace(entries=[(bot, '')], settings=settings)
    service = trial.TrialService(fleet, AsyncMock(return_value=True))
    service.config(guild.id)['enabled'] = True
    return service, guild, official, member, user


async def periods():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        settings = main.AdminSettings()
        service, guild, official, member, user = fixture(settings)
        clock = [1000.0]
        with patch.object(trial.time, 'time', side_effect=lambda: clock[0]):
            await asyncio.gather(*(service.reconcile(guild.id, member.id, claim=True) for _ in range(4)))
            record = service.config(guild.id)['members']['7']
            assert member.grants == 1 and record['remaining'] == trial.TRIAL_SECONDS
            clock[0] += 3600
            await service.reconcile(guild.id, member.id)
            assert record['remaining'] == trial.TRIAL_SECONDS - 3600
            official.members.clear()
            clock[0] += 10
            text = await service.reconcile(guild.id, member.id)
            assert 'на паузе' in text and record['state'] == 'paused' and not member.roles
            assert record['remaining'] == trial.TRIAL_SECONDS - 3610
            user.send.assert_awaited_once()
            clock[0] += 10 * 86400
            await service.reconcile(guild.id, member.id)
            assert record['remaining'] == trial.TRIAL_SECONDS - 3610
            user.send.assert_awaited_once()
            # Recreate both the settings loader and service, as on another process start.
            reloaded = main.AdminSettings()
            service.fleet.settings = reloaded
            restored = trial.TrialService(service.fleet, service.authorize)
            official.members[7] = Member(7)
            text = await restored.reconcile(guild.id, member.id, claim=True)
            saved = restored.config(guild.id)['members']['7']
            assert 'активен' in text and member.grants == 2
            assert saved['remaining'] == trial.TRIAL_SECONDS - 3610 and saved['state'] == 'active'
            clock[0] += saved['remaining']
            await restored.reconcile(guild.id, member.id)
            assert saved['state'] == 'expired' and saved['remaining'] == 0 and not member.roles
            assert not saved['role_owned']
            text = await restored.reconcile(guild.id, member.id, claim=True)
            assert 'повторно нельзя' in text and member.grants == 2
            again = main.AdminSettings().guild(guild.id)['trial']['members']['7']
            assert again['state'] == 'expired'
    print('PASS: one 48-hour entitlement, concurrent claims grant once, exit pauses and removes role, one notice, restart/rejoin preserves time, expiry removes role permanently.')


async def eligibility():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        service, guild, official, member, user = fixture(main.AdminSettings())
        for value in (SimpleNamespace(id=999, tag='Kapi', identity_enabled=True),
                      SimpleNamespace(id=guild.id, tag='Kapi', identity_enabled=False),
                      SimpleNamespace(id=guild.id, tag='Nope', identity_enabled=True)):
            user.primary_guild = value
            assert 'Добавьте тег' in await service.reconcile(guild.id, member.id, claim=True)
            assert not service.config(guild.id)['members'] and member.grants == 0
        user.primary_guild = SimpleNamespace(id=guild.id, tag='Kapi', identity_enabled=True)
        official.members.clear()
        assert 'Вступите' in await service.reconcile(guild.id, member.id, claim=True)
        assert not service.config(guild.id)['members']
        official.members[7] = Member(7)
        guild.me.guild_permissions.manage_roles = False
        try:
            await service.reconcile(guild.id, member.id, claim=True)
            raise AssertionError('Missing role permission was accepted')
        except RuntimeError as exc:
            assert 'Управлять ролями' in str(exc)
        guild.me.guild_permissions.manage_roles = True
        member.roles.append(guild.role)
        assert 'уже есть роль' in await service.reconcile(guild.id, member.id, claim=True)
        assert not service.config(guild.id)['members'] and member.removals == 0
        member.roles.clear()
        await service.reconcile(guild.id, member.id, claim=True)
        record = service.config(guild.id)['members']['7']
        before = dict(record)
        official.fetch_failure = main.discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Access denied')
        try:
            await service.reconcile(guild.id, member.id)
            raise AssertionError('API failure was treated as a non-member')
        except main.discord.Forbidden:
            pass
        assert record == before and member.roles and member.removals == 0
        official.fetch_failure = None
        user.primary_guild.identity_enabled = False
        await service.reconcile(guild.id, member.id)
        assert record['state'] == 'paused' and not member.roles
    print('PASS: enabled tag and guild ID verified, missing membership denied, role permissions enforced, existing access preserved, API failure cannot masquerade as leaving, removed tag pauses.')


async def grant_retry_and_ui():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        service, guild, official, member, user = fixture(main.AdminSettings())
        failure = main.discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Role denied')
        member.add_failure = failure
        try:
            await service.reconcile(guild.id, member.id, claim=True)
            raise AssertionError('Failed grant was reported active')
        except main.discord.Forbidden:
            pass
        record = service.config(guild.id)['members']['7']
        assert record['state'] == 'paused' and record['remaining'] == trial.TRIAL_SECONDS
        member.add_failure = None
        await service.reconcile(guild.id, member.id, claim=True)
        assert record['state'] == 'active' and member.grants == 1
        offer = trial.TrialOfferView(service)
        assert offer.is_persistent()
        assert offer.claim.label == 'Получить'
        response = SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(), edit_message=AsyncMock())
        interaction = SimpleNamespace(guild=guild, user=SimpleNamespace(id=7), response=response,
                                      followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock())
        await offer.claim.callback(interaction)
        await offer.claim.callback(interaction)
        assert response.send_message.await_count == 2
        claims = [call.kwargs['view'] for call in response.send_message.call_args_list]
        assert all(isinstance(view,trial.TrialClaimView) and call.kwargs['ephemeral'] for view,call in zip(claims,response.send_message.call_args_list))
        for view in claims:
            view.stop()
        offer.stop()
        publisher = trial.TrialPublishView(service, interaction)
        assert await publisher.interaction_check(interaction)
        stranger = SimpleNamespace(guild=guild, user=SimpleNamespace(id=8), response=SimpleNamespace(send_message=AsyncMock()))
        assert not await publisher.interaction_check(stranger)
        await publisher.confirm.callback(interaction)
        assert 'выберите канал' in response.send_message.call_args.args[0].lower()
        class Channel:
            id = 555
            def permissions_for(self, me):
                return SimpleNamespace(view_channel=True, send_messages=True, embed_links=True)
            async def send(self, **kwargs):
                await asyncio.sleep(.02)
                self.sent.append(kwargs)
                return SimpleNamespace(id=999, jump_url='https://discord.com/channels/111/555/999')
        channel = Channel()
        channel.sent = []
        guild.channels[channel.id] = channel
        publisher.channel_id = channel.id
        with patch.object(trial.discord, 'TextChannel', Channel):
            await asyncio.gather(publisher.confirm.callback(interaction), publisher.confirm.callback(interaction))
        assert len(channel.sent) == 1 and publisher.sent
        assert service.config(guild.id)['last_message']['message_id'] == 999
        assert len(publisher.to_components()) <= 5
        embed = service.offer_embed(guild.id)
        assert 'один раз' in embed.description.lower() and '48 часов' in embed.description
        assert not embed.fields and not embed.footer.text and 'Nitro' not in str(embed.to_dict())
        publisher.stop()
        service.start()
        first_task = service.task
        service.start()
        assert service.task is first_task and service.bot.add_view.call_count == 1
        await service.close()
        assert first_task.done() and service.task is None
        choice = main.BrowserChoice('QA', 'qa-firefox.exe')
        service.bot.manager = main.NativeFirefoxBridgeManager((choice, choice))
        service.bot.slot, service.bot.primary, service.bot.user = 1, True, None
        service.bot.voice_clients, service.bot.deafened, service.bot.authorized_speakers = [], False, frozenset()
        service.bot.bridge_guild_id = guild.id
        service.bot.operation_lock = asyncio.Lock()
        from access_applications import AccessService, AccessAdmin
        service.fleet.trials = AccessService(service.fleet, service.authorize)
        service.fleet.trials.require_manager = AsyncMock(return_value=True)
        admin = main.AdminPanel(service.fleet, guild.id)
        assert any(item.label == 'Доступ и заявки' for item in admin.children if isinstance(item, main.discord.ui.Button))
        assert len(admin.to_components()) == 5 and len(admin.to_components()[-1]['components']) == 5
        sent_before = len(channel.sent)
        await admin.trial_message(interaction)
        message = response.send_message.call_args.kwargs
        assert message['ephemeral'] and isinstance(message['view'], AccessAdmin)
        assert len(channel.sent) == sent_before
        message['view'].stop()
        admin.stop()
    print('PASS: failed grant retries same entitlement, persistent offer opens private conditions, confirmed publication sends once, settings saved, worker startup/shutdown idempotent.')


async def run():
    await periods()
    await eligibility()
    await grant_retry_and_ui()
    await confirmation_and_revocation()
    await migration_and_refresh()
    await pause_cleanup_retry()


async def confirmation_and_revocation():
    with tempfile.TemporaryDirectory() as directory, patch.object(main,'ROOT',Path(directory)):
        service,guild,official,member,user = fixture(main.AdminSettings())
        interaction = SimpleNamespace(guild=guild,user=SimpleNamespace(id=7),channel_id=555,
            message=SimpleNamespace(id=999,channel=SimpleNamespace(id=555)),
            response=SimpleNamespace(send_message=AsyncMock(),defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),edit_original_response=AsyncMock())
        offer = trial.TrialOfferView(service)
        await offer.claim.callback(interaction)
        view = interaction.response.send_message.call_args.kwargs['view']
        assert not service.config(guild.id)['members'] and member.grants == 0
        official.members.clear()
        await view.confirm.callback(interaction)
        assert not view.completed and member.grants == 0
        service.last_claim.clear()
        official.members[7] = Member(7)
        await asyncio.gather(view.confirm.callback(interaction),view.confirm.callback(interaction))
        record = service.config(guild.id)['members']['7']
        assert view.completed and member.grants == 1 and record['remaining'] == 172800
        assert record['offer_message'] == dict(channel_id=555,message_id=999)
        clock = [record['last_check']+30]
        with patch.object(trial.time,'time',side_effect=lambda:clock[0]):
            official.members.clear()
            await service.reconcile(guild.id,7)
            assert record['violations'] == 1 and record['state'] == 'paused' and not member.roles
            assert record['remaining'] == 172770
            notice = user.send.call_args.args[0]
            assert 'https://discord.com/channels/111/555/999' in notice and 'повторном' in notice
            official.members[7] = Member(7)
            clock[0] += 86400
            await service.reconcile(guild.id,7)
            assert record['state'] == 'paused' and record['remaining'] == 172770 and member.grants == 1
            await service.reconcile(guild.id,7,claim=True)
            assert record['state'] == 'active' and member.grants == 2
            user.primary_guild.identity_enabled = False
            clock[0] += 10
            await service.reconcile(guild.id,7)
            assert record['state'] == 'revoked' and record['remaining'] == 0 and not member.roles
            assert record['violations'] == 2 and user.send.await_count == 2
            user.primary_guild.identity_enabled = True
            await service.reconcile(guild.id,7,claim=True)
            assert member.grants == 2 and record['violations'] == 2
            loaded = main.AdminSettings().guild(guild.id)['trial']['members']['7']
            assert loaded['state'] == 'revoked'
        offer.stop()
        view.stop()
    print('PASS: private confirmation required; one concurrent grant; original offer linked in DM; first violation pauses until explicit resume, second revokes permanently across restarts.')


async def migration_and_refresh():
    with tempfile.TemporaryDirectory() as directory, patch.object(main,'ROOT',Path(directory)):
        service,guild,official,member,user = fixture(main.AdminSettings())
        config = service.config(guild.id)
        record = dict(state='active',remaining=trial.LEGACY_TRIAL_SECONDS-3600,
                      last_check=1000,role_id=guild.role.id,role_owned=True,claimed_at=-2600)
        config['members']['7'] = record
        member.roles.append(guild.role)
        with patch.object(trial.time,'time',return_value=1010):
            await service.reconcile(guild.id,7)
        assert record['remaining'] == 172800-3610 and member.grants == 0 and record['policy_version'] == 2
        service.migrate_record(record)
        assert record['remaining'] == 172800-3610
        message = SimpleNamespace(edit=AsyncMock())
        channel = SimpleNamespace(fetch_message=AsyncMock(return_value=message))
        guild.channels[555] = channel
        config['last_message'] = dict(channel_id=555,message_id=999)
        await service.refresh_offers()
        await service.refresh_offers()
        message.edit.assert_awaited_once()
        assert '48 часов' in message.edit.call_args.kwargs['embed'].description
        message.edit.call_args.kwargs['view'].stop()
        user.send.side_effect = main.discord.Forbidden(SimpleNamespace(status=403,reason='Forbidden'),'Closed DM')
        official.members.clear()
        with patch.object(trial.time,'time',return_value=1020):
            await service.reconcile(guild.id,7)
        assert record['state'] == 'paused' and not record['pause_notice'] and not member.roles
    print('PASS: legacy three-day trials migrate without resetting used time; saved public offer refreshed once; closed DMs do not prevent role cleanup.')


async def pause_cleanup_retry():
    with tempfile.TemporaryDirectory() as directory, patch.object(main,'ROOT',Path(directory)):
        service,guild,official,member,user = fixture(main.AdminSettings())
        await service.reconcile(guild.id,7,claim=True)
        record = service.config(guild.id)['members']['7']
        official.members.clear()
        removal = member.remove_roles
        member.remove_roles = AsyncMock(side_effect=main.discord.Forbidden(SimpleNamespace(status=403,reason='Forbidden'),'Temporary role error'))
        try:
            await service.reconcile(guild.id,7)
            raise AssertionError('Failed cleanup was reported successful')
        except main.discord.Forbidden:
            pass
        assert record['state'] == 'paused' and record['violations'] == 1 and record['role_owned']
        member.remove_roles = removal
        await service.reconcile(guild.id,7)
        await service.reconcile(guild.id,7)
        assert record['violations'] == 1 and not member.roles and not record['role_owned']
        user.send.assert_awaited_once()
        record.update(state='active',remaining=100,last_check=1000,role_owned=True)
        member.roles.append(guild.role)
        official.members[7] = Member(7)
        with patch.object(trial.time,'time',side_effect=[1010,1012]):
            await service.reconcile(guild.id,7)
        assert record['remaining'] == 88 and record['last_check'] == 1012
    print('PASS: role-removal retries preserve the first violation and send one notice; successful checks cannot reset the trial clock.')


if __name__ == '__main__':
    asyncio.run(run())
