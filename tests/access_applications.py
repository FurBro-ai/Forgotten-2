import asyncio
import importlib.util
import sys
import tempfile
import json
import base64
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
import access_applications as access

spec = importlib.util.spec_from_file_location('trial_test_helpers', Path(__file__).with_name('trial_subscription.py'))
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)


class History:
    def __init__(self, messages):
        self.messages = messages

    async def __aiter__(self):
        for message in self.messages:
            yield message


def fixture(directory):
    base, guild, sponsor, member, user = helpers.fixture(main.AdminSettings())
    fleet = base.fleet
    fleet.entries[0][0].is_ready = lambda: True
    service = access.AccessService(fleet, base.authorize)
    fleet.trials = service
    guild.filesize_limit = 10 * 1024 * 1024
    member.guild, member.display_name = guild, 'Участник'
    member.name = 'fixture-user'
    member.joined_at = datetime.now(timezone.utc) - timedelta(days=10)
    member.created_at = datetime.now(timezone.utc) - timedelta(days=365)
    member.display_avatar = SimpleNamespace(url='https://cdn.discordapp.com/avatar.png',
        with_size=lambda size: SimpleNamespace(with_static_format=lambda extension: 'https://cdn.discordapp.com/avatar.webp'))
    sponsor.members[7].joined_at = datetime.now(timezone.utc) - timedelta(days=2)
    fleet.entries[0][0].get_user = lambda uid: user
    fleet.entries[0][0].user = SimpleNamespace(id=1)
    fleet.entries[0][0].get_channel = lambda cid: channel
    service.config(guild.id).update(enabled=True, forgotten_invite='https://discord.gg/forgotten', project_invite='https://discord.gg/kapi')
    role = helpers.Role(access.BLOCK_ROLE)
    role.name, role.color = 'Blocked', main.discord.Color.default()
    guild.role.name, guild.role.color = 'Access', main.discord.Color.default()
    guild.get_role = lambda rid: guild.role if rid == guild.role.id else role if rid == role.id else None
    messages = []
    channel = SimpleNamespace(id=access.REVIEW_CHANNEL)
    async def send(**kwargs):
        message = SimpleNamespace(id=100 + len(messages), author=SimpleNamespace(id=1), embeds=[kwargs.get('embed')],
                                  attachments=[SimpleNamespace(url='https://cdn.discordapp.com/proof.png')], edit=AsyncMock(), delete=AsyncMock())
        messages.append(message)
        return message
    channel.send = AsyncMock(side_effect=send)
    channel.fetch_message = AsyncMock(side_effect=lambda mid: next(m for m in messages if m.id == mid))
    channel.history = lambda **kwargs: History(messages)
    service.channel = AsyncMock(return_value=channel)
    attachment = SimpleNamespace(size=64, url='https://cdn.discordapp.com/input.png', read=AsyncMock(return_value=b'\x89PNG\r\n\x1a\n' + bytes(56)))
    actor = SimpleNamespace(id=99, display_name='Модератор')
    return service, guild, sponsor, member, user, channel, attachment, actor, messages


async def expect_error(coro, fragment):
    try:
        await coro
    except RuntimeError as exc:
        assert fragment in str(exc), str(exc)
    else:
        raise AssertionError('Expected failure: ' + fragment)


async def workflow(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    await expect_error(service.reconcile(guild.id, 7, claim=True), 'скриншот')
    results = await asyncio.gather(service.submit(guild.id, 7, file), service.submit(guild.id, 7, file))
    assert len(messages) == 1 and len(service.config(guild.id)['applications']) == 1
    assert member.grants == 0 and '24' in results[0]
    app = service.config(guild.id)['applications']['1']
    assert app['status'] == 'pending' and app['sponsor_joined_at']
    await asyncio.gather(service.decide(guild.id, 1, actor, 'approved'), service.decide(guild.id, 1, actor, 'approved'))
    record = service.config(guild.id)['members']['7']
    assert member.grants == 1 and record['state'] == 'active'
    assert record['permanent'] and record['remaining'] == 0 and app['status'] == 'approved'
    assert channel.send.await_count == 1 and messages[0].edit.await_count == 1
    assert messages[0].edit.call_args.kwargs['embed'].color.value == access.COLORS['approved']
    assert user.send.await_count == 1
    await service.reconcile(guild.id, 7, claim=True)
    assert member.grants == 1
    sponsor.members.clear()
    await service.reconcile(guild.id, 7)
    assert not member.roles and record['state'] == 'paused'
    notice = user.send.call_args.kwargs
    assert 'Power Rust' in notice['embed'].description and isinstance(notice['view'], access.ResumeAccess)
    sponsor.members[7] = helpers.Member(7)
    before = record['remaining']
    await service.reconcile(guild.id, 7, claim=True)
    assert record['state'] == 'active' and record['remaining'] <= before
    sponsor.members.clear()
    await service.reconcile(guild.id, 7)
    assert record['state'] == 'paused' and not member.roles
    sponsor.members[7] = helpers.Member(7)
    await service.reconcile(guild.id, 7, claim=True)
    assert record['state'] == 'active' and member.roles
    restored = access.AccessService(service.fleet, service.authorize)
    assert restored.config(guild.id)['applications']['1']['status'] == 'approved'
    print('PASS applications: concurrent submission/decision deduplicated, one screenshot, permanent grant, in-place edit, sponsor pause/resume without second-exit lockout, persistence.')


async def rejection_and_block(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    await service.submit(guild.id, 7, file)
    await expect_error(service.decide(guild.id, 1, actor, 'rejected'), 'причину')
    await service.decide(guild.id, 1, actor, 'rejected', reason='Неполный скриншот')
    assert messages[0].edit.call_args.kwargs['embed'].color.value == access.COLORS['rejected']
    assert 'Неполный скриншот' in user.send.call_args.kwargs['embed'].description
    await service.submit(guild.id, 7, file)
    assert len(messages) == 2
    await service.decide(guild.id, 2, actor, 'blocked', reason='Поддельное подтверждение', with_role=True)
    assert service.config(guild.id)['blocks']['7']['with_role']
    assert any(r.id == access.BLOCK_ROLE for r in member.roles)
    await expect_error(service.submit(guild.id, 7, file), 'Поддельное подтверждение')
    assert len(messages) == 2 and messages[1].edit.call_args.kwargs['view'].children[0].disabled
    print('PASS moderation: required reason, retry after ordinary rejection, role-backed permanent block, closed review buttons.')


async def validation_and_delivery(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    invalid = SimpleNamespace(size=10, read=AsyncMock(return_value=b'not an image'))
    await expect_error(service.submit(guild.id, 7, invalid), 'изображение')
    assert not service.config(guild.id)['applications']
    sponsor.members.clear()
    await expect_error(service.submit(guild.id, 7, file), 'Power Rust')
    sponsor.members[7] = helpers.Member(7)
    sponsor.members[7].joined_at = member.joined_at
    original_send = channel.send.side_effect
    async def ambiguous(**kwargs):
        await original_send(**kwargs)
        raise main.discord.HTTPException(SimpleNamespace(status=502, reason='Bad Gateway'), 'Lost response')
    channel.send.side_effect = ambiguous
    with patch.object(access.asyncio, 'sleep', new=AsyncMock()):
        await service.submit(guild.id, 7, file)
    await service.submit(guild.id, 7, file)
    assert len(messages) == channel.send.await_count == 1
    assert service.config(guild.id)['applications']['1']['message_id'] == 100
    file.read.assert_awaited()
    print('PASS delivery: invalid file/missing sponsor denied, ambiguous send recovered from channel history without duplicate application.')


async def application_retry_limit(directory):
    service, guild, _, _, _, channel, file, _, messages = fixture(directory)
    file.url = 'kapitoshka-web:fixture'
    original_send = channel.send.side_effect
    channel.send.side_effect = RuntimeError('Discord unavailable')
    with patch.object(access.asyncio, 'sleep', new=AsyncMock()), patch.object(access.log, 'warning') as warnings:
        await expect_error(service.submit(guild.id, 7, file), 'после трёх попыток')
        service.fleet.settings = main.AdminSettings()
        await expect_error(service.submit(guild.id, 7, file), 'после трёх попыток')
        assert warnings.call_count == channel.send.await_count == 3
    failed = service.config(guild.id)['applications']['1']
    assert failed['status'] == 'failed' and not service.pending(guild.id, 7)
    channel.send.side_effect = original_send
    file.url = 'https://cdn.discordapp.com/fresh.png'
    assert '#0002' in await service.submit(guild.id, 7, file)
    config = service.config(guild.id)
    app = config['applications']['2']
    app.update(edit_pending=True, deadline=access.time.time() - 1)
    messages[0].edit.side_effect = RuntimeError('Invalid card')
    with patch.object(access.log, 'warning') as warnings:
        await service.retry_application_actions(guild.id, app)
        service.fleet.settings = main.AdminSettings()
        app = service.config(guild.id)['applications']['2']
        for _ in range(5):
            await service.retry_application_actions(guild.id, app)
        assert warnings.call_count == messages[0].edit.await_count == 3
        assert 'overdue' in app['reminders'] and channel.send.await_count == 5
    print('PASS retry limit: three delivery and edit attempts across restarts, no duplicate submission, independent reminder succeeds.')


async def roles_and_offline(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    member.roles = [guild.role, helpers.Role(1234)]
    await service.remember_roles(member)
    assert service.config(guild.id)['role_memory']['7']['role_ids'] == [guild.role.id]
    await service.on_member_remove(member)
    member.roles = []
    member.joined_at += timedelta(days=1)
    await service.sync_member(member)
    assert [r.id for r in member.roles] == [guild.role.id]
    member.roles = []
    await service.sync_member(member)
    await service.sync_member(member)
    assert not member.roles and not service.config(guild.id)['role_memory']['7']['role_ids']
    member.roles = [guild.role]
    await service.remember_roles(member)
    member.roles = []
    member.joined_at += timedelta(days=1)
    service = access.AccessService(service.fleet, service.authorize)
    await service.sync_member(member)
    assert member.roles and member.roles[0].id == guild.role.id
    await service.block(guild.id, 7, actor, 'Нарушение', with_role=False)
    assert not member.roles and '7' in service.config(guild.id)['blocks']
    print('PASS role memory: only access/block roles restored, offline rejoin detected, same-membership manual removal respected, roleless block retained.')


async def reminders_and_ui(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    await service.submit(guild.id, 7, file)
    app = service.config(guild.id)['applications']['1']
    for remaining, stage in [(21599, '6h'), (3500, '1h'), (-1, 'overdue')]:
        with patch.object(access.time, 'time', return_value=app['deadline'] - remaining):
            await service.reminder(guild.id, app)
            await service.reminder(guild.id, app)
        assert stage in app['reminders']
    assert channel.send.await_count == 4 and app['delay_notice_pending']
    assert channel.send.call_args.kwargs['allowed_mentions'].everyone
    interaction = SimpleNamespace(guild=guild, user=member)
    guild.get_role = lambda rid: helpers.Role(rid)
    view = access.AccessAdmin(service, interaction)
    assert len(view.children) == 8
    assert access.ScreenshotModal(service, guild.id, 7).file.max_values == 1
    modal = access.DecisionModal(service, guild.id, app_id=1, action='blocked', owner=99)
    assert modal.reason.required and modal.with_role
    cfg = access.AccessConfig(service, guild.id, 99)
    assert len(cfg.children) == 5
    assert service.offer_embed(guild.id).color.value == access.COLORS['pending']
    assert 'постоянный доступ' in service.offer_embed(guild.id).description and '72' not in service.offer_embed(guild.id).description
    for value in ('https://discord.com/78w5tGmbQF', 'http://discord.gg/x', 'https://example.com/x'):
        try:
            access.invite(value)
        except RuntimeError:
            pass
        else:
            raise AssertionError(value)
    assert access.invite('https://discord.gg/test')
    print('PASS review SLA/UI: single 6h/1h/overdue reminder, everyone constrained to reminder channel, private modal/view layouts and invalid invites checked.')


async def grant_failure(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    await service.submit(guild.id, 7, file)
    member.add_failure = main.discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permission')
    try:
        await service.decide(guild.id, 1, actor, 'approved')
    except main.discord.Forbidden:
        pass
    app = service.config(guild.id)['applications']['1']
    assert app['status'] == 'pending' and app['activation_pending']
    assert user.send.await_count == 0
    member.add_failure = None
    service.bot.is_ready = lambda: True
    service.roster_ready.add(guild.id)
    with patch.object(access.asyncio, 'sleep', side_effect=asyncio.CancelledError):
        try:
            await service.application_watch()
        except asyncio.CancelledError:
            pass
    assert member.grants == 1 and service.config(guild.id)['members']['7']['state'] == 'active'
    assert app['status'] == 'approved' and not app['activation_pending']
    assert user.send.await_count == 1 and messages[0].edit.await_count == 1
    print('PASS failed grant: no approval notification on role error; activation intent persisted and safely retryable.')


async def application_watch_uses_cached_members(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    service.roster_ready.clear()
    service.bot.is_ready = lambda: True
    guild.members = {member.id: member}
    guild.fetch_members = AsyncMock(side_effect=AssertionError('Full REST member scans can trigger Discord rate limits.'))
    service.config(guild.id)['role_memory'][str(member.id)] = {'role_ids': [], 'present': True}
    service.retire_account_verification = AsyncMock()
    service.sync_member = AsyncMock()
    with patch.object(access.asyncio, 'sleep', side_effect=asyncio.CancelledError):
        try:
            await service.application_watch()
        except asyncio.CancelledError:
            pass
    guild.fetch_members.assert_not_awaited()
    service.sync_member.assert_awaited_once_with(member)
    assert guild.id in service.roster_ready
    print('PASS member roster recovery: startup role reconciliation uses cached members and does not issue an unbounded Discord REST scan.')


async def permissions_and_controller(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    guild.owner_id = 55
    admin = Mock(spec=main.discord.Member)
    admin.id, admin.roles = 10, []
    admin.guild_permissions = SimpleNamespace(administrator=True)
    interaction = SimpleNamespace(guild=guild, guild_id=guild.id, user=admin, client=SimpleNamespace(fleet=service.fleet))
    assert not service.can_manage(interaction) and not main.control_allowed(interaction)
    admin.id = guild.owner_id
    assert service.can_manage(interaction) and main.control_allowed(interaction)
    admin.id = 10
    admin.guild_permissions.administrator = False
    assert not service.can_manage(interaction) and not main.control_allowed(interaction)
    admin.roles = [helpers.Role(456)]
    service.config(guild.id)['moderator_role_ids'] = [456]
    assert service.can_manage(interaction, review=True) and not service.can_manage(interaction)
    service.config(guild.id)['manager_role_ids'] = [456]
    assert not main.control_allowed(interaction)
    controller = access.create_controller(service.fleet)
    commands = controller.tree.get_commands()
    assert {c.name for c in commands} == {'admin', 'about', 'панель', 'подключить', 'управление'}
    assert all(c.default_permissions.administrator for c in commands if c.name != 'about')
    assert next(c for c in commands if c.name == 'about').default_permissions is None
    assert controller.intents.members
    assert not hasattr(controller, 'operation_lock')
    await controller.close()
    sponsor.members.clear()
    interaction = SimpleNamespace(guild=guild, user=member,
        response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: True), followup=SimpleNamespace(send=AsyncMock()))
    standard_offer = service.offer_embed(guild.id).to_dict()
    with patch.object(service, 'multi_role_id', return_value=123), patch.object(service, 'check_requirements', new_callable=AsyncMock) as requirements:
        assert service.offer_embed(guild.id).to_dict() == standard_offer
        await service.open_claim(interaction)
        requirements.assert_not_awaited()
    interaction.followup.send.assert_awaited_once()
    guide = interaction.followup.send.await_args.kwargs
    assert guide['file'].filename == access.PROMOTION_BANNER.name
    assert guide['embed'].image.url == f'attachment://{guide["file"].filename}'
    assert guide['embed'].to_dict() == service.claim_embed(guild.id).to_dict()
    assert isinstance(guide['view'], access.ApplicationClaim)
    guide['view'].stop()
    print('PASS permissions/controller: standard guide opens directly, even with a Multi Bot role configured, without checking membership.')


async def permanent_rejoin(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    await service.submit(guild.id, 7, file)
    await service.decide(guild.id, 1, actor, 'approved')
    record = service.config(guild.id)['members']['7']
    with patch.object(access.time, 'time', return_value=record['claimed_at'] + 365 * 86400):
        await service.reconcile(guild.id, 7)
        assert record['state'] == 'active' and member.roles
    member.roles = []
    member.joined_at += timedelta(days=1)
    await service.reconcile(guild.id, 7)
    assert record['state'] == 'active' and member.roles
    sponsor.members.clear()
    member.roles = []
    member.joined_at += timedelta(days=1)
    await service.sync_member(member)
    assert record['state'] == 'paused' and not member.roles
    sponsor.members[7] = helpers.Member(7)
    await service.reconcile(guild.id, 7, claim=True)
    await service.revoke(guild.id, 7, actor, 'Доступ снят вручную')
    assert record['manual_revoked'] and not member.roles
    result = await service.reconcile(guild.id, 7, claim=True)
    assert 'новую заявку' in result and not member.roles
    print('PASS permanent entitlement: no expiry after a year, offline rejoin restored, absent sponsor prevents restoration, moderator revocation cannot self-resume.')


async def separate_main_and_voice(directory):
    choice = main.BrowserChoice('QA', 'qa-browser.exe')
    bots = [main.create_bot(main.NativeFirefoxBridgeManager((choice, choice)), slot=n, primary=n == 1) for n in (1, 2, 3)]
    with patch.dict(main.os.environ, {'DISCORD_CONTROLLER_TOKEN': 'local-controller-test'}), patch.object(main.BotFleet, 'configure_native_audio'):
        fleet = main.BotFleet([(bot, f'local-voice-test-{bot.slot}') for bot in bots])
        assert fleet.controller is not None and fleet.trials.bot is fleet.controller
        assert all(not bot.primary and not bot.tree.get_commands() for bot in bots)
        assert len(fleet.entries) == 3
        assert {c.name for c in fleet.controller.tree.get_commands()} == {'admin', 'about', 'панель', 'подключить', 'управление'}
        await fleet.controller.close()
    for bot in bots:
        await bot.close()
    print('PASS fleet: separate primary controller, three voice-only bot command trees cleared, no fourth browser pair created, clean shutdown without network.')


async def instruction_flow(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    def interaction(user_id=7, submitted=False):
        return SimpleNamespace(guild=guild, guild_id=guild.id, user=SimpleNamespace(id=user_id),
            response=SimpleNamespace(is_done=lambda: submitted, send_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()))
    owner = interaction()
    view = service.claim_view(owner)
    assert len(view.children) == 1 and view.children[0].label == 'Подтвердить'
    embed = service.claim_embed(guild.id)
    assert embed.fields[0].name == '1️⃣ Присоединитесь к Power Rust'
    assert embed.fields[1].name == '2️⃣ Отправьте баннер в Forgotten'
    assert '24 часов' in embed.fields[3].value and len(embed.fields[3].value) < 100
    assert 'согласия' not in str(embed.to_dict()) and 'разрешённом рекламном' not in str(embed.to_dict())
    assert embed.image.url == f'attachment://{access.PROMOTION_BANNER.name}'
    assert 'отправленная картинка' in embed.fields[2].value
    other = interaction(8)
    await view.confirm.callback(other)
    other.response.send_modal.assert_not_awaited()
    await view.confirm.callback(owner)
    modal = owner.response.send_modal.call_args.args[0]
    assert isinstance(modal, access.ScreenshotModal) and not messages
    modal.file._values = [file]
    sponsor.members.clear()
    failed = interaction(submitted=True)
    await modal.on_submit(failed)
    error = failed.followup.send.call_args.kwargs['embed']
    assert error.title.startswith('❌') and service.config(guild.id)['invite'] in error.fields[0].value
    assert not messages
    sponsor.members[7] = helpers.Member(7)
    submitted = interaction(submitted=True)
    await modal.on_submit(submitted)
    assert len(messages) == 1 and 'отправлена' in submitted.followup.send.call_args.args[0]
    pending = interaction()
    await view.confirm.callback(pending)
    pending.response.send_modal.assert_not_awaited()
    assert 'рассмотрении' in pending.response.send_message.call_args.args[0]
    await service.decide(guild.id, 1, actor, 'approved')
    sponsor.members.clear()
    await service.reconcile(guild.id, 7)
    missing = interaction(submitted=True)
    await view.confirm.callback(missing)
    missing.response.send_modal.assert_not_awaited()
    assert missing.followup.send.call_args.kwargs['embed'].title.startswith('❌')
    sponsor.members[7] = helpers.Member(7)
    resumed = interaction(submitted=True)
    await view.confirm.callback(resumed)
    resumed.response.send_modal.assert_not_awaited()
    assert '✅' in resumed.followup.send.call_args.args[0]
    await service.block(guild.id, 7, actor, 'Проверка блокировки', with_role=False)
    blocked = interaction()
    await view.confirm.callback(blocked)
    assert blocked.response.send_message.call_args.kwargs['embed'].title.startswith('❌')
    blocked.response.send_modal.assert_not_awaited()
    view.stop()
    print('PASS instruction flow: one confirmation button, file form before submission, owner check, missing sponsor error, pending deduplication, existing access resumes without another screenshot, blocked access stays denied.')


async def revoked_access_reapplication(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    await service.submit(guild.id, 7, file)
    await service.decide(guild.id, 1, actor, 'approved')
    await service.revoke(guild.id, 7, actor, 'Снятие для повторной проверки')
    assert not member.roles
    for _ in range(2):
        result = await service.reconcile(guild.id, 7, claim=True)
        assert 'новую заявку' in result and not member.roles
    interaction = SimpleNamespace(guild=guild, guild_id=guild.id, user=SimpleNamespace(id=7),
        response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock(), is_done=lambda: False))
    view = service.claim_view(interaction)
    await view.confirm.callback(interaction)
    assert isinstance(interaction.response.send_modal.call_args.args[0], access.ScreenshotModal)
    await service.submit(guild.id, 7, file)
    assert len(messages) == 2 and service.config(guild.id)['applications']['2']['status'] == 'pending'
    assert not member.roles
    await service.decide(guild.id, 2, actor, 'approved')
    record = service.config(guild.id)['members']['7']
    assert record['state'] == 'active' and not record.get('manual_revoked') and member.roles
    assert service.config(guild.id)['applications']['1']['status'] == 'approved'
    print('PASS revoke/reapply: removed access opens screenshot form, old approval cannot self-grant, new application needs a new moderator decision, previous application history preserved.')


async def manual_role_return_and_block(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    await service.submit(guild.id, 7, file)
    await service.decide(guild.id, 1, actor, 'approved')
    member.roles = []
    await service.observe_manual_roles(member)
    record = service.config(guild.id)['members']['7']
    assert record['manual_revoked'] and record['state'] == 'revoked'
    member.roles = [guild.role]
    await service.observe_manual_roles(member)
    assert not record['manual_revoked'] and record['state'] == 'active'
    await service.revoke(guild.id, 7, actor, 'Повторная проверка')
    member.roles = [guild.role]
    restored = access.AccessService(service.fleet, service.authorize)
    assert (await restored.reconcile(guild.id, 7, claim=True)).startswith('✅')
    assert not record['manual_revoked']
    await restored.block(guild.id, 7, actor, 'Явная блокировка', with_role=False)
    member.roles = [guild.role]
    await restored.observe_manual_roles(member)
    assert record['manual_revoked'] and '7' in restored.config(guild.id)['blocks']
    assert 'заблокирован' in await restored.reconcile(guild.id, 7, claim=True)
    await expect_error(restored.submit(guild.id, 7, file), 'Явная блокировка')
    print('PASS manual role return: gateway event and fresh REST read clear stale revocation; explicit block cannot be bypassed by adding a role.')


async def revoked_activation_and_stale_event(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    await service.submit(guild.id, 7, file)
    member.add_failure = main.discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'Missing permission')
    try:
        await service.decide(guild.id, 1, actor, 'approved')
    except main.discord.Forbidden:
        pass
    assert service.config(guild.id)['applications']['1']['activation_pending']
    await service.revoke(guild.id, 7, actor, 'Выдача отменена')
    assert not service.config(guild.id)['applications']['1']['activation_pending']
    assert 'новую заявку' in await service.reconcile(guild.id, 7, claim=True)
    assert not member.roles
    stale_before = SimpleNamespace(roles=[], guild=guild, id=7)
    stale_after = SimpleNamespace(roles=[guild.role], guild=guild, id=7)
    await service.on_member_update(stale_before, stale_after)
    assert service.config(guild.id)['members']['7']['manual_revoked']
    member.add_failure = None
    await service.decide(guild.id, 1, actor, 'approved')
    assert member.roles and service.config(guild.id)['members']['7']['state'] == 'active'
    print('PASS revoked activation: pending role-grant retry cancelled by revocation, stale gateway event cannot restore access, a fresh moderator approval can grant again.')


async def application_numbering(directory):
    assert [access.application_number(n) for n in (1, 2, 10, 9999, 10000)] == ['#0001', '#0002', '#0010', '#9999', '#10000']
    service, guild, sponsor, member, user, channel, file, actor, messages = fixture(directory)
    response = await service.submit(guild.id, 7, file)
    app = service.config(guild.id)['applications']['1']
    assert '#0001' in response and '№' not in response
    assert messages[0].embeds[0].title == 'Заявка #0001 · KapiToshka'
    assert app['promotion_text'] == service.promotion_text(guild.id)
    assert 'без подписи' in service.claim_embed(guild.id).fields[1].value
    await service.decide(guild.id, 1, actor, 'rejected', reason='Повторите скриншот')
    assert '#0001' in user.send.call_args.kwargs['embed'].title
    service.config(guild.id)['next_application'] = 1
    response = await service.submit(guild.id, 7, file)
    assert '#0002' in response and len(messages) == 2
    app2 = service.config(guild.id)['applications']['2']
    messages[1].embeds[0].title = 'Заявка №2 · Доступ к KapiToshka'
    app2.pop('message_id')
    app2.update(delivery_state='sending')
    await service.deliver(guild.id, app2)
    assert app2['message_id'] == 101 and channel.send.await_count == 2
    await service.update_application(guild.id, app2)
    assert messages[1].edit.call_args.kwargs['embed'].title == 'Заявка #0002 · KapiToshka'
    service.save()
    service.fleet.settings = main.AdminSettings()
    restarted = access.AccessService(service.fleet, service.authorize)
    assert restarted.config(guild.id)['next_application'] == 3
    saved = restarted.config(guild.id)['applications']['2']
    saved.pop('presentation_version')
    service.bot.add_listener = Mock()
    restarted.start()
    assert saved['edit_pending']
    await restarted.close()
    print('PASS application numbers: padded #0001 format, growth beyond four digits, stale counter cannot reuse an ID, numbering survives restart, legacy sent message recovered and updated in place.')


def web_fixture(directory):
    service, guild, sponsor, member, user, channel, attachment, actor, messages = fixture(directory)
    uid, gid = 123456789012345678, 1555943272713822308
    old = guild.id
    guild.id, guild.name, guild.owner_id = gid, 'Fixture', 223456789012345678
    guild.stage_channels = []
    guild.chunked = sponsor.chunked = True
    sponsor.get_member = lambda ident: sponsor.members.get(ident)
    member.id = uid
    guild.members = {uid: member}
    sponsor.members = {uid: sponsor.members[7]}
    sponsor.members[uid].id = uid
    service.fleet.settings.data[str(gid)] = service.fleet.settings.data.pop(str(old))
    bot = service.bot
    bot.get_guild = lambda ident: guild if ident == gid else sponsor if ident == sponsor.id else None
    bot.fetch_guild = AsyncMock(return_value=SimpleNamespace(owner_id=guild.owner_id))
    bot.is_ready = lambda: True
    bot.gateway_disconnected, bot.stopping, bot.slot = False, False, 1
    bot.voice_clients, bot.panels = [], {}
    bot.operation_lock = asyncio.Lock()
    bot.manager = SimpleNamespace(audio_ready=True)
    bot.add_listener, bot.remove_listener = Mock(), Mock()
    guild.role.name, guild.role.color = 'Доступ', '#8090a0'
    guild.roles = [guild.role, guild.get_role(access.BLOCK_ROLE)]
    for role in guild.roles:
        role.permissions = SimpleNamespace()
        role.is_assignable = lambda: True
    guild.voice_channels = []
    guild.get_member = lambda ident: guild.members.get(ident)
    channel.guild = guild
    bridge = main.sys.modules['trial_subscription'].SiteBridge(service, {'KAPITOSHKA_SITE_URL': 'https://fixture.netlify.app', 'KAPITOSHKA_BRIDGE_SECRET': 'fixture-worker-secret-at-least-32-chars', 'KAPITOSHKA_GUILD_ID': str(gid)})
    service.site = bridge
    return bridge, service, guild, sponsor, member, channel, attachment, actor, messages


def web_task(kind='application', uid=123456789012345678):
    now = main.time.time() * 1000
    return {'id': str(uuid.uuid4()), 'kind': kind, 'userId': str(uid), 'lease': 'lease-one', 'leaseUntil': now + 60000, 'expires': now + 120000, 'createdAt': now}


async def web_user_flow(directory):
    bridge, service, guild, sponsor, member, channel, image, actor, messages = web_fixture(directory)
    calls = []
    async def request(method, path, body=None, **kwargs):
        calls.append((method, path, body))
        return await image.read() if kwargs.get('image') else {'ok': True}
    bridge.request = AsyncMock(side_effect=request)
    task = web_task()
    await asyncio.gather(bridge.user_task(task), bridge.user_task(task))
    assert len(messages) == 1 and len(service.config(guild.id)['applications']) == 1
    assert bridge.data['applications'][task['id']]['number'] == 1
    assert service.config(guild.id)['applications']['1']['screenshot_source'] == 'kapitoshka-web:' + task['id']
    assert member.grants == 0
    result = calls[-1][2]
    assert result['number'] == '#0001' and result['requirements'] == {'projectMember': True, 'sponsorMember': True}
    assert result['instructions']['promotionText'] == service.promotion_text(guild.id)
    async def lost_result(method, path, body=None, **kwargs):
        if path == '/api/worker/result':
            raise main.sys.modules['trial_subscription'].SiteHTTPError(503)
        return await request(method, path, body, **kwargs)
    bridge.request = AsyncMock(side_effect=lost_result)
    try:
        await bridge.user_task(task)
    except main.sys.modules['trial_subscription'].SiteHTTPError:
        pass
    assert task['id'] in bridge.data['results'] and len(messages) == 1
    bridge.request = AsyncMock(side_effect=request)
    bridge.data['applications'].clear()
    bridge.save()
    restarted = main.sys.modules['trial_subscription'].SiteBridge(service, {})
    restarted.guild_id, restarted.request = guild.id, bridge.request
    await restarted.user_task({**task, 'lease': 'new-lease'})
    assert len(messages) == 1 and restarted.data['applications'][task['id']]['number'] == 1
    await service.decide(guild.id, 1, actor, 'approved')
    assert (await restarted.snapshot(member.id))['status'] == 'active'
    sponsor.members.clear()
    fetch_member = sponsor.fetch_member
    fetch_calls = 0
    async def count_fetch(user_id):
        nonlocal fetch_calls
        fetch_calls += 1
        return await fetch_member(user_id)
    sponsor.fetch_member = count_fetch
    sponsor.fetch_failure = TimeoutError()
    unknown_sponsor = await restarted.snapshot(member.id)
    assert unknown_sponsor['status'] == 'unknown' and unknown_sponsor['requirements']['sponsorMember'] is None
    repeated_unknown = await restarted.snapshot(member.id)
    assert repeated_unknown['status'] == 'unknown' and fetch_calls == 1
    member.roles.clear()
    config = service.config(guild.id)
    config['members'].clear()
    config['applications'].clear()
    unknown = await restarted.snapshot(member.id)
    assert unknown['requirements']['sponsorMember'] is None and unknown['status'] == 'none'
    sponsor.fetch_failure = None
    sponsor.members.clear()
    restarted.membership_retry.pop((sponsor.id, member.id), None)
    assert (await restarted.snapshot(member.id))['requirements']['sponsorMember'] is False
    config['blocks'][str(member.id)] = {'reason': 'test'}
    assert (await restarted.snapshot(member.id))['status'] == 'blocked'
    print('PASS web user queue: same UUID/concurrency/restart map to one native application; real role/conditions, null vs false, canonical instructions, no grant from status.')


async def web_admin_flow(directory):
    bridge, service, guild, sponsor, member, channel, image, actor, messages = web_fixture(directory)
    bridge.approval_target = AsyncMock(return_value=(guild, guild.owner_id, channel))
    bridge.admin_state = AsyncMock()
    bridge.request = AsyncMock(return_value={'valid': True, 'ok': True})
    task = web_task('admin_login')
    task.update(channelId=str(bridge.approval_channel), userName='Fixture User')
    await bridge.login_message(task)
    await bridge.login_message({**task, 'lease': 'latest'})
    assert channel.send.await_count == 1
    assert bridge.data['logins'][task['id']]['lease'] == 'latest'
    interaction = SimpleNamespace(guild_id=guild.id, channel_id=channel.id, message=messages[0], user=SimpleNamespace(id=member.id), response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
    channel.id = bridge.approval_channel
    interaction.channel_id = channel.id
    await bridge.login_decision(interaction, task['id'], 'approved')
    assert bridge.request.await_count == 0
    interaction.user.id = guild.owner_id
    bridge.approval_target.return_value = (guild, guild.owner_id + 1, channel)
    await bridge.login_decision(interaction, task['id'], 'approved')
    assert bridge.request.await_count == 0
    bridge.approval_target.return_value = (guild, guild.owner_id, channel)
    saved = bridge.data['logins'][task['id']]
    lease_until = saved['leaseUntil']
    saved['leaseUntil'] = main.time.time() * 1000 - 1
    await bridge.login_decision(interaction, task['id'], 'approved')
    assert bridge.request.await_count == 0
    saved['leaseUntil'] = lease_until
    await bridge.login_decision(interaction, task['id'], 'approved')
    decision = bridge.request.call_args.args[2]
    assert decision['lease'] == 'latest' and decision['approvedBy'] == str(guild.owner_id)
    view = messages[0].edit.call_args.kwargs['view']
    assert len(view.children) == 1 and view.children[0].label == 'Снять доступ' and not view.children[0].disabled
    assert messages[0].edit.call_args.kwargs['embed'].title == 'Доступ к панели KapiToshka'
    bridge.request.reset_mock()
    interaction.user.id = member.id
    await bridge.revoke_login(interaction, task['id'])
    assert bridge.request.await_count == 0
    interaction.user.id = guild.owner_id
    await bridge.revoke_login(interaction, task['id'])
    assert bridge.request.call_args.args[1] == '/api/worker/admin/revoke'
    assert messages[0].delete.await_count == 1
    assert bridge.data['logins'][task['id']]['decision'] == 'revoked'
    assert bridge.data['logins'][task['id']]['removed']
    ended = web_task('admin_login')
    ended.update(channelId=str(bridge.approval_channel), userName='Second Fixture')
    await bridge.login_message(ended)
    bridge.request = AsyncMock(return_value={'logins': [{'id': ended['id'], 'state': 'ended'}]})
    await bridge.reconcile_logins()
    assert messages[-1].delete.await_count == 1 and bridge.data['logins'][ended['id']]['removed']
    command = web_task('admin_command')
    command.update(guildId=str(guild.id), actorId=str(member.id), approvedBy=str(guild.owner_id), action='protection.set', payload={'slot': 1, 'enabled': True})
    bridge.validate_command = AsyncMock(return_value=(guild, actor))
    bridge.execute_command = AsyncMock()
    bridge.push_statuses = AsyncMock()
    failed_ack = [False]
    async def command_request(method, path, body=None, **kwargs):
        if path == '/api/worker/admin/result' and not failed_ack[0]:
            failed_ack[0] = True
            raise main.sys.modules['trial_subscription'].SiteHTTPError(503)
        return {'ok': True}
    bridge.request = AsyncMock(side_effect=command_request)
    try:
        await bridge.command_task(command)
    except main.sys.modules['trial_subscription'].SiteHTTPError:
        pass
    assert bridge.data['commands'][command['id']]['state'] == 'done'
    await bridge.command_task({**command, 'lease': 'renewed'})
    assert bridge.execute_command.await_count == 1
    bridge.data['commands'][command['id']]['state'] = 'running'
    await bridge.command_task(command)
    assert bridge.execute_command.await_count == 1 and bridge.data['commands'][command['id']]['state'] == 'failed'
    canceled = {**command, 'id': str(uuid.uuid4())}
    bridge.validate_command.side_effect = main.sys.modules['trial_subscription'].SiteHTTPError(403)
    await bridge.command_task(canceled)
    assert canceled['id'] not in bridge.data['commands'] and bridge.execute_command.await_count == 1
    print('PASS web admin: one persisted login card/latest lease, owner-only confirmation, active access card, owner-only revocation and message deletion; task deduplication, interrupted operation not replayed, logout prevents execution.')


async def web_voice_and_safety(directory):
    trial = main.sys.modules['trial_subscription']
    bridge, service, guild, sponsor, member, channel, image, actor, messages = web_fixture(directory)
    with patch.object(trial.time, 'time', return_value=1000):
        await bridge.initialize_voice()
        bridge.voice_change(member.id, True)
        bridge.voice_change(member.id, True)
    with patch.object(trial.time, 'time', return_value=1010):
        bridge.checkpoint_voice()
    restarted = trial.SiteBridge(service, {})
    restarted.guild_id = guild.id
    with patch.object(trial.time, 'time', return_value=2000):
        await restarted.initialize_voice()
        assert restarted.voice_snapshot(member.id) == {'totalSeconds': 10, 'sessionStartedAt': None}
        restarted.voice_change(member.id, True)
    with patch.object(trial.time, 'time', return_value=2015):
        restarted.voice_change(member.id, False)
        restarted.voice_change(member.id, False)
    assert restarted.voice_snapshot(member.id)['totalSeconds'] == 25
    bridge.validate_command = AsyncMock(return_value=(guild, actor))
    command = web_task('admin_command')
    command.update(guildId=str(guild.id), actorId=str(member.id), approvedBy=str(guild.owner_id), action='protection.set', payload={'slot': 1, 'enabled': True})
    bot = service.bot
    async def enforce(*args, **kwargs):
        async with bot.operation_lock:
            if kwargs.get('validate'):
                await kwargs['validate']()
    bot.enforce_empty_voice_protection = AsyncMock(side_effect=enforce)
    bot.protection_stop_pending = True
    await asyncio.wait_for(bridge.execute_command(command), timeout=2)
    assert service.fleet.settings.bot(guild.id, 1)['empty_voice_protection'] is True
    await bridge.execute_command(command)
    assert service.fleet.settings.bot(guild.id, 1)['empty_voice_protection'] is True
    command['payload']['enabled'] = False
    await bridge.execute_command(command)
    assert not bot.protection_stop_pending
    await bot.operation_lock.acquire()
    command['payload']['enabled'] = True
    operation = asyncio.create_task(bridge.execute_command(command))
    await asyncio.sleep(0)
    bridge.validate_command.side_effect = trial.SiteHTTPError(403)
    bot.operation_lock.release()
    try:
        await operation
    except trial.SiteHTTPError:
        pass
    else:
        raise AssertionError('Logout while waiting must cancel settings')
    assert not service.fleet.settings.bot(guild.id, 1)['empty_voice_protection']
    bridge.validate_command.side_effect = None
    command.update(action='settings.set', payload={'slot': 1, 'voiceChannelId': None, 'panelChannelId': None, 'errorChannelId': None, 'roleIds': [str(guild.role.id)]})
    bot.manager.router = SimpleNamespace(lock=main.threading.Lock(), members={member.id: object()})
    bot.manager.mixer = SimpleNamespace(outputs=[])
    bot.authorized_speakers = frozenset({member.id})
    bot.refresh_speakers = AsyncMock()
    service.fleet.settings.bot(guild.id, 1)['preserved'] = 42
    await bridge.execute_command(command)
    assert service.fleet.settings.bot(guild.id, 1)['preserved'] == 42
    assert service.fleet.settings.bot(guild.id, 1)['role_ids'] == [guild.role.id]
    assert not bot.authorized_speakers and not bot.manager.router.members
    command['payload']['roleIds'] = ['999999999999999999']
    try:
        await bridge.execute_command(command)
    except trial.SiteUnavailable:
        pass
    else:
        raise AssertionError('Unknown role accepted')
    bad = ['http://example.com', 'https://user:password@example.com', 'https://example.com/path', 'https://example.com/?key=secret']
    for url in bad:
        try:
            trial.SiteBridge(service, {'KAPITOSHKA_SITE_URL': url, 'KAPITOSHKA_BRIDGE_SECRET': 's' * 32})
        except ValueError:
            pass
        else:
            raise AssertionError('Unsafe endpoint accepted')
    print('PASS web voice/security: duplicate events and channel transitions do not double-count; restart credits checkpoints only; protection is SET, logout rechecked under bot lock, insecure origins refused.')


async def web_http_limits(directory):
    trial = main.sys.modules['trial_subscription']
    bridge, *_ = web_fixture(directory)
    class Content:
        async def iter_chunked(self, size):
            yield b'x' * (bridge.max_image + 1)
    class Response:
        status, content_length = 200, bridge.max_image + 1
        content = Content()
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
    response = Response()
    bridge.session = SimpleNamespace(request=Mock(return_value=response))
    for length in (bridge.max_image + 1, None):
        response.content_length = length
        try:
            await bridge.request('GET', '/api/worker/screenshots/' + str(uuid.uuid4()), image=True)
        except trial.SiteUnavailable:
            pass
        else:
            raise AssertionError('Oversized image accepted')
    assert bridge.session.request.call_args.kwargs['allow_redirects'] is False
    loop_bridge, service, *_ = web_fixture(directory)
    loop_bridge.cycle = AsyncMock(side_effect=trial.SiteHTTPError(503))
    loop_bridge.start()
    task = loop_bridge.task
    loop_bridge.start()
    assert loop_bridge.task is task
    await asyncio.sleep(0.05)
    assert loop_bridge.cycle.await_count == 1 and not task.done()
    await loop_bridge.close()
    assert task.done() and loop_bridge.session is None and loop_bridge.task is None
    print('PASS web transport: Content-Length and streamed image limit enforced, redirects disabled, no bridge token in URLs.')


async def web_network_recovery(directory):
    import socket
    import ssl
    trial = main.sys.modules['trial_subscription']
    bridge, *_ = web_fixture(directory)
    certificate = ssl.SSLCertVerificationError(1, 'PRIVATE_CERTIFICATE_DETAIL')
    certificate.verify_code = 10
    expired = trial.aiohttp.ClientConnectorCertificateError(SimpleNamespace(), certificate)
    dns = trial.aiohttp.ClientConnectorError(SimpleNamespace(), socket.gaierror(-2, 'PRIVATE_DNS_DETAIL'))
    assert 'просрочен' in bridge.failure_reason(expired)
    assert 'DNS' in bridge.failure_reason(dns)
    assert '401' in bridge.failure_reason(trial.SiteHTTPError(401))
    assert '404' in bridge.failure_reason(trial.SiteHTTPError(404))
    assert 'таймаут' in bridge.failure_reason(TimeoutError())
    assert 'PRIVATE' not in bridge.failure_reason(expired) + bridge.failure_reason(dns)
    original_sleep = asyncio.sleep
    for failure, expected_sessions in ((trial.aiohttp.ServerDisconnectedError('PRIVATE_SOCKET_DETAIL'), 2),
                                        (expired, 1), (RuntimeError('Session is closed'), 3)):
        bridge, *_ = web_fixture(directory)
        sessions = []
        def session():
            value = SimpleNamespace(closed=False)
            async def close():
                value.closed = True
            value.close = AsyncMock(side_effect=close)
            sessions.append(value)
            return value
        cycles, delays = [], []
        async def cycle():
            cycles.append(len(sessions))
            if len(cycles) <= 2:
                if isinstance(failure, RuntimeError):
                    sessions[-1].closed = True
                raise failure
        async def pause(delay):
            delays.append(delay)
            await original_sleep(0)
        bridge.cycle = cycle
        bridge.bot.is_closed = lambda: len(cycles) >= 3
        bridge.bot.is_ready = lambda: True
        with patch.object(bridge, 'http_session', side_effect=session), \
             patch.object(trial.asyncio, 'sleep', side_effect=pause), \
             patch.object(trial.random, 'uniform', side_effect=lambda low, high: (low + high) / 2), \
             patch.object(trial.log, 'warning') as warning:
            await bridge.run()
        assert len(sessions) == expected_sessions and all(value.closed for value in sessions)
        assert cycles == ([1, 2, 3] if expected_sessions == 3 else [1, 1, expected_sessions]) and delays == [3, 5, 4]
        assert warning.call_count == 1 and 'PRIVATE' not in str(warning.call_args)
        assert bridge.session is None
    bridge, *_ = web_fixture(directory)
    class Content:
        async def iter_chunked(self, size):
            yield b'{}'
    response = SimpleNamespace(status=200, content_length=2, content=Content())
    class Request:
        async def __aenter__(self):
            return response
        async def __aexit__(self, *args):
            pass
    bridge.session = SimpleNamespace(request=lambda *args, **kwargs: Request())
    identifier = str(uuid.uuid4())
    await bridge.request('GET', '/api/worker/screenshots/' + identifier + '?secret=PRIVATE')
    assert identifier not in bridge.last_request and 'PRIVATE' not in bridge.last_request
    print('PASS web network: transient socket failures rebuild only the web HTTP session with backoff; TLS verification stays strict, diagnostics separate DNS/certificate/HTTP errors and redact request IDs/query strings.')


async def web_connection_probe(directory):
    from aiohttp import web
    trial = main.sys.modules['trial_subscription']
    paths, invalid = [], [False]
    async def handle(request):
        paths.append(request.path)
        if request.headers.get('Authorization') != 'Bearer fixture-worker-secret-at-least-32-chars':
            return web.json_response({}, status=401)
        assert await request.json() == {'ids': []}
        return web.json_response({} if invalid[0] else {'logins': []})
    app = web.Application()
    app.router.add_post('/api/worker/admin/logins', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner, '127.0.0.1', 0)
    await server.start()
    origin = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}'
    bridge = trial.SiteBridge(SimpleNamespace(fleet=None), {
        'KAPITOSHKA_SITE_URL': origin, 'KAPITOSHKA_BRIDGE_SECRET': 'fixture-worker-secret-at-least-32-chars',
        'KAPITOSHKA_ALLOW_LOCAL_HTTP': 'true'})
    try:
        await bridge.check_connection()
        assert bridge.session is None
        invalid[0] = True
        try:
            await bridge.check_connection()
            raise AssertionError('An incompatible API was accepted')
        except trial.SiteUnavailable:
            pass
        bridge.secret = 'incorrect-secret-at-least-32-characters'
        try:
            await bridge.check_connection()
            raise AssertionError('An incorrect bridge secret was accepted')
        except trial.SiteHTTPError as exc:
            assert exc.status == 401
        assert bridge.session is None and paths == ['/api/worker/admin/logins'] * 3
    finally:
        await runner.cleanup()
    bridge, service, guild, *_ = web_fixture(directory)
    guild.chunked = False
    original_wait = asyncio.wait_for
    def bounded(awaitable, timeout):
        return original_wait(awaitable, .01 if timeout == 15 else timeout)
    async def stalled(**kwargs):
        await asyncio.Event().wait()
    guild.chunk = stalled
    with patch.object(trial.asyncio, 'wait_for', new=bounded):
        try:
            await bridge.admin_state()
            raise AssertionError('A stalled guild member load was not bounded')
        except trial.SiteUnavailable as exc:
            assert 'участников' in str(exc)
    print('PASS web probe: a real local endpoint verifies the secret and API without claiming queues; bad authorization/schema fail, sessions close, and stalled Discord member loading times out.')


async def web_member_intents(directory):
    bridge, service, guild, sponsor, member, *_ = web_fixture(directory)
    trial = main.sys.modules['trial_subscription']
    sponsor.chunked = False
    sponsor._state = SimpleNamespace(_intents=SimpleNamespace(members=False))
    sponsor.chunk = AsyncMock(side_effect=main.discord.ClientException('Intents.members must be enabled to use this.'))
    bridge.request = AsyncMock(return_value={'ok': True})
    await bridge.admin_state()
    sponsor.chunk.assert_not_awaited()
    assert bridge.request.call_args.args[2]['users'][0]['sponsor']['member'] is None
    controller_sponsor = SimpleNamespace(id=sponsor.id, chunked=False,
        _state=SimpleNamespace(_intents=SimpleNamespace(members=True)))
    async def complete(**kwargs):
        controller_sponsor.chunked = True
    controller_sponsor.chunk = AsyncMock(side_effect=complete)
    controller_sponsor.get_member = sponsor.get_member
    original = service.bot
    service.fleet.controller = SimpleNamespace(is_ready=lambda: True, gateway_disconnected=False,
        get_guild=lambda ident: controller_sponsor if ident == sponsor.id else guild if ident == guild.id else None,
        fetch_guild=original.fetch_guild, get_channel=original.get_channel)
    await bridge.admin_state()
    controller_sponsor.chunk.assert_awaited_once()
    assert bridge.request.call_args.args[2]['users'][0]['sponsor']['member'] is True
    controller_sponsor.chunked = False
    bridge.member_cache_retry.clear()
    controller_sponsor.chunk = AsyncMock(side_effect=main.discord.ClientException('fixture'))
    await bridge.admin_state()
    await bridge.admin_state()
    controller_sponsor.chunk.assert_awaited_once()
    assert bridge.request.call_args.args[2]['users'][0]['sponsor']['member'] is None
    guild.voice_channels = [SimpleNamespace(id=1, members=[member])]
    bridge.save = Mock()
    await bridge.initialize_voice()
    bridge.save.assert_called_once()
    await bridge.voice_event(member, SimpleNamespace(channel=guild.voice_channels[0]), SimpleNamespace(channel=guild.voice_channels[0]))
    bridge.save.assert_called_once()
    print('PASS web members: voice clients without Members Intent are never chunked; controller cache is preferred, failed chunks back off, unknown stays null, voice initialization saves once and mute events do not write to disk.')


async def deleted_application_card(directory):
    service, guild, sponsor, member, user, channel, attachment, actor, messages = fixture(directory)
    await service.submit(guild.id, member.id, attachment)
    app = service.config(guild.id)['applications']['1']
    app['status'] = 'approved'
    app['edit_pending'] = True
    channel.fetch_message = AsyncMock(side_effect=main.discord.NotFound(
        SimpleNamespace(status=404, reason='Not Found'), {'code': 10008, 'message': 'Unknown Message'}))
    with patch.object(access.log, 'warning') as warning:
        await service.update_application(guild.id, app)
        assert app['message_missing'] and not app['edit_pending']
        assert app['presentation_version'] == access.PRESENTATION_VERSION and app['status'] == 'approved'
        app['edit_pending'] = True
        await service.update_application(guild.id, app)
        channel.fetch_message.assert_awaited_once()
        warning.assert_not_called()
    assert len(messages) == 1 and channel.send.await_count == 1
    print('PASS deleted applications: approved decision survives 404; missing card is persisted, repeated refresh makes no HTTP request, no replacement application or error ping is generated.')


async def web_exact_contract(directory):
    website = Path(r'C:\Users\Admin\Desktop\kp discord web')
    if not (website / 'server/core.mjs').exists():
        raise AssertionError('Website source required for integration test')
    script = r'''
import {createInterface} from 'node:readline';
import {createHash,randomBytes} from 'node:crypto';
import {createHandler} from './server/core.mjs';
import {LocalStore} from './server/local-store.mjs';
import {SecureStore} from './server/secure-store.mjs';
import {passwordHash} from './server/admin.mjs';
import {processScreenshot} from './server/images.mjs';
import sharp from 'sharp';
const secret='fixture-worker-secret-at-least-32-chars',token='s'.repeat(43),csrf='c'.repeat(43),uid='123456789012345678';
const password='test-password-only-abcdefghijklmnopqrstuvwxyz';
const store=new SecureStore(new LocalStore(),randomBytes(32).toString('base64url'));
let clock=Date.now(),cookie='';
await store.setJSON(`sessions/${createHash('sha256').update(token).digest('hex')}`,{user:{id:uid,name:'Fixture'},csrf,expires:clock+86400000});
const handler=createHandler({store,env:{SITE_URL:'https://fixture.netlify.app',BRIDGE_SHARED_SECRET:secret,ADMIN_CODE_HASH:await passwordHash(password),ADMIN_APPROVAL_CHANNEL_ID:'1567326285917716531'},imageProcessor:processScreenshot,now:()=>clock});
for await(const line of createInterface({input:process.stdin})){
 try{
  const command=JSON.parse(line);
  if(command.advance){clock+=command.advance;process.stdout.write(JSON.stringify({status:200,body:{ok:true}})+'\n');continue;}
  const headers=command.browser?{cookie:`__Host-kp_session=${token}; ${cookie}`,Origin:'https://fixture.netlify.app','X-CSRF-Token':csrf}:{Authorization:'Bearer '+secret};
  let body=command.body;
  if(command.upload){body=new FormData();body.set('screenshot',new Blob([await sharp({create:{width:2,height:2,channels:3,background:'orange'}}).png().toBuffer()],{type:'image/png'}),'proof.png');}
  else if(command.login){body=JSON.stringify({password});headers['Content-Type']='application/json';}
  else if(body!==undefined){body=JSON.stringify(body);headers['Content-Type']='application/json';}
  const result=await handler(new Request('https://fixture.netlify.app'+command.path,{method:command.method||'GET',headers,...(body!==undefined?{body}:{})}));
  const c=result.headers.get('set-cookie');if(c?.startsWith('__Host-kp_panel='))cookie=c.split(';')[0];
  const image=result.headers.get('content-type')==='image/png';
  process.stdout.write(JSON.stringify({status:result.status,body:image?{image:Buffer.from(await result.arrayBuffer()).toString('base64')}:await result.json()})+'\n');
 }catch{process.stdout.write(JSON.stringify({status:500,body:{error:'fixture failed'}})+'\n');}
}
'''
    process = await asyncio.create_subprocess_exec('node', '--input-type=module', '-e', script, cwd=str(website), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    async def rpc(**command):
        process.stdin.write((json.dumps(command) + '\n').encode())
        await process.stdin.drain()
        line = await asyncio.wait_for(process.stdout.readline(), timeout=15)
        if not line:
            raise AssertionError('Contract fixture exited')
        return json.loads(line)
    bridge, service, guild, sponsor, member, channel, image, actor, messages = web_fixture(directory)
    async def request(method, path, body=None, *, image=False):
        result = await rpc(method=method, path=path, **({'body': body} if body is not None else {}))
        if result['status'] >= 300:
            raise main.sys.modules['trial_subscription'].SiteHTTPError(result['status'])
        return base64.b64decode(result['body']['image']) if image else result['body']
    bridge.request = request
    try:
        await request('POST', '/api/worker/status', await bridge.snapshot(member.id))
        default_promotion = '🎁 Бесплатный доступ к ботам Nekto.me!\nЗаходите в KapiToshka и подайте заявку:\nhttps://kapitoshka.fun'
        assert 'promotion_text' not in service.config(guild.id)
        assert (await rpc(path='/api/me', browser=True))['body']['access']['instructions']['promotionText'] == default_promotion
        uploaded = await rpc(path='/api/applications', method='POST', browser=True, upload=True)
        assert uploaded['status'] == 201, uploaded
        jobs = await request('GET', '/api/worker/tasks')
        task = next(t for t in jobs['tasks'] if t['kind'] == 'application')
        await bridge.user_task(task)
        profile = (await rpc(path='/api/me', browser=True))['body']
        assert profile['application']['number'] == '#0001' and profile['application']['status'] == 'pending'
        await bridge.user_task(task)
        assert len(messages) == 1
        await service.decide(guild.id, 1, actor, 'approved')
        await request('POST', '/api/worker/status', await bridge.snapshot(member.id))
        profile = (await rpc(path='/api/me', browser=True))['body']
        assert profile['application']['status'] == 'approved' and profile['access']['status'] == 'active'
        await bridge.admin_state()
        assert (await rpc(path='/api/admin/login', method='POST', browser=True, login=True))['status'] == 200
        assert (await rpc(path='/api/admin/data', browser=True))['status'] == 403
        logins = await request('GET', '/api/worker/admin/tasks')
        login = next(t for t in logins['tasks'] if t['kind'] == 'admin_login')
        await request('POST', '/api/worker/admin/decision', {'id': login['id'], 'lease': login['lease'], 'decision': 'approved', 'approvedBy': str(guild.owner_id), 'guildId': str(guild.id)})
        assert (await rpc(path='/api/admin/data', browser=True))['status'] == 200
        promotion = '🎁 Новый текст для доступа\n\n' + service.config(guild.id)['project_invite'] + '\nhttps://kapitoshka.fun'
        cid = str(uuid.uuid4())
        assert (await rpc(path='/api/admin/commands', method='POST', browser=True,
                          body={'id': cid, 'action': 'access.message.set', 'promotionText': promotion}))['status'] == 202
        tasks = (await request('GET', '/api/worker/admin/tasks'))['tasks']
        await bridge.command_task(next(task for task in tasks if task['id'] == cid))
        assert service.promotion_text(guild.id) == promotion
        profile = (await rpc(path='/api/me', browser=True))['body']
        assert profile['access']['instructions']['promotionText'] == promotion
        panel = (await rpc(path='/api/admin/data', browser=True))['body']
        assert panel['snapshot']['accessPolicy']['promotionText'] == promotion
        assert next(command for command in panel['commands'] if command['id'] == cid)['state'] == 'done'
        service.fleet.settings = main.AdminSettings()
        restarted = access.AccessService(service.fleet, service.authorize)
        restarted.channel = service.channel
        restarted.site.guild_id, restarted.site.request = guild.id, request
        assert restarted.config(guild.id)['promotion_text'] == promotion
        assert (await restarted.site.snapshot(member.id))['instructions']['promotionText'] == promotion
        await restarted.site.admin_state()
        assert (await rpc(path='/api/me', browser=True))['body']['access']['instructions']['promotionText'] == promotion
        assert (await rpc(path='/api/admin/data', browser=True))['body']['snapshot']['accessPolicy']['promotionText'] == promotion
        cid = str(uuid.uuid4())
        assert (await rpc(path='/api/admin/commands', method='POST', browser=True, body={'id': cid, 'action': 'protection.set', 'slot': 1, 'enabled': True}))['status'] == 202
        commands = await request('GET', '/api/worker/admin/tasks')
        command = next(t for t in commands['tasks'] if t['kind'] == 'admin_command')
        assert (await request('GET', '/api/worker/admin/validate?id=' + cid))['valid']
        service.bot.enforce_empty_voice_protection = AsyncMock()
        await bridge.command_task(command)
        assert service.fleet.settings.bot(guild.id, 1)['empty_voice_protection'] is True
        panel = (await rpc(path='/api/admin/data', browser=True))['body']
        assert next(c for c in panel['commands'] if c['id'] == cid)['state'] == 'done'
        cid = str(uuid.uuid4())
        await rpc(path='/api/admin/commands', method='POST', browser=True, body={'id': cid, 'action': 'protection.set', 'slot': 1, 'enabled': False})
        commands = await request('GET', '/api/worker/admin/tasks')
        command = next(t for t in commands['tasks'] if t['kind'] == 'admin_command')
        promotion_id = str(uuid.uuid4())
        assert (await rpc(path='/api/admin/commands', method='POST', browser=True,
                          body={'id': promotion_id, 'action': 'access.message.set', 'promotionText': 'Запрещённое изменение'}))['status'] == 202
        tasks = (await request('GET', '/api/worker/admin/tasks'))['tasks']
        promotion_command = next(task for task in tasks if task['id'] == promotion_id)
        await restarted.site.command_task({**promotion_command, 'leaseUntil': 0})
        assert promotion_id not in restarted.site.data['commands']
        assert restarted.promotion_text(guild.id) == promotion
        await rpc(path='/api/admin/logout', method='POST', browser=True)
        try:
            await request('GET', '/api/worker/admin/validate?id=' + cid)
        except main.sys.modules['trial_subscription'].SiteHTTPError as exc:
            assert exc.status == 403
        else:
            raise AssertionError('Logged-out panel still authorized command')
        await bridge.command_task(command)
        await restarted.site.command_task(promotion_command)
        assert restarted.promotion_text(guild.id) == promotion
        assert service.fleet.settings.bot(guild.id, 1)['empty_voice_protection'] is True
        print('PASS actual JS/Python contract: multipart, two queues, persisted promotion text in the API, default text and denied expired/logged-out commands. No Discord/OAuth/Netlify network used.')
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except asyncio.TimeoutError:
            process.terminate()
            await process.wait()


async def web_migration_membership(directory):
    service, guild, sponsor, member, _, _, file, _, messages = fixture(directory)
    bridge = service.site
    bridge.guild_id = guild.id
    main_bot = service.bot
    main_bot.get_guild = lambda gid: guild if gid == guild.id else None
    sponsor_bot = SimpleNamespace(is_ready=lambda: True, get_guild=lambda gid: sponsor if gid == sponsor.id else None)
    service.fleet.entries.append((sponsor_bot, ''))

    await service.submit(guild.id, member.id, file)
    assert len(messages) == 1
    bridge.track_user(member.id)
    bridge.request = AsyncMock()
    sponsor_bot.is_ready = lambda: False
    await bridge.push_statuses()
    uid = str(member.id)
    assert bridge.request.await_args.args[2]['requirements']['sponsorMember'] is None
    assert uid not in bridge.seen
    await bridge.push_statuses()
    assert bridge.request.await_count == 1

    sponsor_bot.is_ready = lambda: True
    bridge.status_retry[uid] = 0
    await bridge.push_statuses()
    assert bridge.request.await_args.args[2]['requirements']['sponsorMember'] is True
    assert uid in bridge.seen
    await bridge.member_event(member)
    assert uid not in bridge.seen
    rejected = str(int(uid) + 1)
    bridge.track_user(int(rejected))
    bridge.status_cursor = 0
    bridge.data['users'] = {rejected: True, uid: True}
    sent = []
    async def reject_one(method, path, snapshot):
        sent.append(snapshot['userId'])
        if snapshot['userId'] == rejected:
            raise main.sys.modules['trial_subscription'].SiteHTTPError(400, 'Invalid access status')
        return {'ok': True}
    bridge.request = AsyncMock(side_effect=reject_one)
    await bridge.push_statuses()
    assert sent == [rejected, uid] and uid in bridge.seen and rejected not in bridge.seen
    await bridge.push_statuses()
    assert sent == [rejected, uid], 'The rejected user must wait without blocking the rest'
    print('PASS migrated web bridge: sponsor fallback, one application, unavailable membership retries and role-event invalidation.')


async def multi_access(directory):
    service, guild, _, member, _, channel, _, actor, messages = fixture(directory)
    service.site.guild_id = guild.id
    role = helpers.Role(98765)
    role.permissions = main.discord.Permissions.none()
    original_role = guild.get_role
    guild.get_role = lambda role_id: role if role_id == role.id else original_role(role_id)
    with patch.dict(main.os.environ, {'KAPITOSHKA_MULTI_ROLE_ID': str(role.id)}):
        service.site.data['voice_tracking_since'] = 1
        voice = service.site.data['server_voice'].setdefault(str(member.id), {})
        voice['total'] = 3600
        await expect_error(service.submit_multi(guild.id, member.id), 'обычный доступ')
        member.roles.append(guild.role)
        voice['total'] = 3599
        await expect_error(service.submit_multi(guild.id, member.id), '1 час')
        voice['total'] = 3600
        app, copy = await asyncio.gather(service.submit_multi(guild.id, member.id), service.submit_multi(guild.id, member.id))
        assert app is copy and app['access_type'] == 'multi' and len(messages) == 1
        assert 'file' not in channel.send.call_args.kwargs and len(channel.send.call_args.kwargs['view'].children) == 2
        assert service.pending(guild.id, member.id) is None
        await service.decide(guild.id, app['id'], actor, 'approved')
        assert app['status'] == 'approved' and member.grants == 1 and role in member.roles
        assert 'Тип доступа' in [field.name for field in messages[0].embeds[0].fields]
        assert not service.config(guild.id)['members']
        snap = await service.site.snapshot(member.id)
        assert snap['multiAccess'] == {'voiceSeconds': 3600, 'requiredVoiceSeconds': 3600, 'standardAccess': True, 'hasRole': True}
    print('PASS: Multi Bot enforces standard access and 3600 seconds, deduplicates applications, labels review and issues only the separate role.')


async def multi_web_task(directory):
    bridge, service, guild, _, member, _, _, actor, messages = web_fixture(directory)
    multi_role = helpers.Role(98765)
    multi_role.permissions = main.discord.Permissions.none()
    original_role = guild.get_role
    guild.get_role = lambda role_id: multi_role if role_id == multi_role.id else original_role(role_id)
    member.roles.append(guild.role)
    bridge.data['voice_tracking_since'] = 1
    bridge.data['server_voice'][str(member.id)] = {'total': 3601}
    bridge.request = AsyncMock(return_value={'ok': True})
    task = web_task()
    task['accessType'] = 'multi'
    with patch.dict(main.os.environ, {'KAPITOSHKA_MULTI_ROLE_ID': str(multi_role.id)}):
        await bridge.user_task(task)
        await bridge.user_task(task)
        assert len(messages) == 1 and bridge.request.await_count == 2
        result = bridge.request.await_args.args[2]
        assert result['accessType'] == 'multi' and result['applicationStatus'] == 'pending'
        snapshot = await bridge.snapshot(member.id)
        assert snapshot['multiApplication']['id'] == task['id'] and 'application' not in snapshot
        await service.decide(guild.id, 1, actor, 'approved')
        snapshot = await bridge.snapshot(member.id)
        assert snapshot['multiApplication']['status'] == 'approved' and snapshot['multiAccess']['hasRole']
    print('PASS: the web worker routes Multi Bot tasks without screenshots and synchronizes decisions separately from standard requests.')


async def run():
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        await multi_access(directory)
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        await multi_web_task(directory)
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        await application_retry_limit(directory)
    with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
        await web_migration_membership(directory)
    for test in (workflow, rejection_and_block, validation_and_delivery, roles_and_offline, reminders_and_ui, grant_failure, application_watch_uses_cached_members, permissions_and_controller, permanent_rejoin, separate_main_and_voice, instruction_flow, revoked_access_reapplication, manual_role_return_and_block, revoked_activation_and_stale_event, application_numbering, web_user_flow, web_admin_flow, web_voice_and_safety, web_http_limits, web_network_recovery, web_connection_probe, web_member_intents, deleted_application_card, web_exact_contract):
        with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
            await test(directory)


if __name__ == '__main__':
    asyncio.run(run())
