import asyncio
import importlib.util
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main
from admin_tools import UnifiedAdminPanel, SettingsModal, OwnerAdminMenu

spec = importlib.util.spec_from_file_location('access_test_helpers', Path(__file__).with_name('access_applications.py'))
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)


def fixture(directory):
    service, guild, sponsor, member, user, channel, file, actor, messages = helpers.fixture(directory)
    guild.owner_id = 99
    channel.guild = guild
    return service, guild, member, channel, messages


def interaction(guild, user_id=99):
    user = SimpleNamespace(id=user_id, roles=[], guild_permissions=SimpleNamespace(administrator=True))
    return SimpleNamespace(guild=guild, guild_id=guild.id, user=user, channel_id=5, data={},
        response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock(), is_done=lambda: True),
        followup=SimpleNamespace(send=AsyncMock()))


async def panel_and_owner(directory):
    service, guild, member, channel, messages = fixture(directory)
    choice = main.BrowserChoice('QA', 'qa-browser.exe')
    bot = main.create_bot(main.NativeFirefoxBridgeManager((choice, choice)))
    bot._connection.user = SimpleNamespace(id=123, display_name='QA')
    bot.fleet = service.fleet
    bot.get_guild = lambda _: guild
    service.fleet.entries = [(bot, '')]
    panel = UnifiedAdminPanel(service.fleet, guild.id)
    try:
        components = panel.to_components()
        assert len(components) == 5 and len(panel.children) == 18
        assert all(len(row['components']) <= 5 for row in components)
        labels = [c.get('label', '') for row in components for c in row['components']]
        assert not any('Доп.' in label for label in labels)
        assert not any('верифика' in label.lower() for label in labels)
        admin = interaction(guild, 7)
        admin.client = bot
        assert not main.control_allowed(admin)
        assert not await panel.interaction_check(admin)
        owner = interaction(guild)
        owner.client = bot
        assert main.control_allowed(owner) and await panel.interaction_check(owner)
        assert '64 дней' not in str((await panel.embed()).to_dict())
        assert not hasattr(service.fleet, 'verification')
        bot.authorized_speakers = frozenset({7})
        bot.manager.router.members[7] = object()
        async def acknowledged(**kwargs):
            assert not bot.authorized_speakers and not bot.manager.router.members
        owner.response.defer.side_effect = acknowledged
        await panel.apply_hidden(owner, SimpleNamespace(values=[]))
        await panel.open_setting(owner, 'roles')
        modal = owner.response.send_modal.call_args.args[0]
        assert isinstance(modal, SettingsModal)
        assert modal.slot == 1
        modal.panel.selected_slot = 2
        await modal.on_submit(owner)
        assert 'другой бот' in owner.followup.send.call_args.args[0]
        panel.selected_slot = 1
        owner.response.defer.side_effect = None
        panel.refresh = AsyncMock()
        bot.join_voice = AsyncMock()
        for action, setting, channel_id in (('voice', 'voice_channel_id', 8123), ('panel', 'panel_channel_id', 8124)):
            await panel.open_setting(owner, action)
            channel_modal = owner.response.send_modal.call_args.args[0]
            channel_modal.widget._values = [SimpleNamespace(id=channel_id)]
            await channel_modal.on_submit(owner)
            assert service.fleet.settings.bot(guild.id, 1)[setting] == channel_id
            assert owner.followup.send.call_args.args[0].startswith('✅')
        bot.join_voice.assert_awaited_once_with(owner, 8123)
        modal.widget._values = [SimpleNamespace(id=8125)]
        bot.refresh_speakers = AsyncMock()
        await modal.on_submit(owner)
        assert service.fleet.settings.bot(guild.id, 1)['role_ids'] == [8125]
        modal.apply = AsyncMock(side_effect=RuntimeError('Playwright: internal locator failure'))
        with patch.object(main.log, 'warning') as warning:
            await modal.on_submit(owner)
            assert owner.followup.send.call_args.args[0] == main.PANEL_ACTION_FAILED
            assert 'Playwright' in str(warning.call_args)
        modal.apply.side_effect = TypeError('Unexpected configuration failure')
        with patch.object(main.log, 'warning'):
            await modal.on_submit(owner)
            assert owner.followup.send.call_args.args[0] == main.PANEL_ACTION_FAILED
        commands = bot.tree.get_commands()
        assert {c.name for c in commands} == {'admin', 'about', 'панель', 'подключить', 'управление'}
        for command in commands:
            if command.name == 'about':
                continue
            denied = interaction(guild, 7)
            denied.client = bot
            await command.callback(denied)
            assert 'владельцу' in denied.followup.send.call_args.args[0]
        menu = OwnerAdminMenu(service.fleet, owner)
        service.fleet.publish_admin = AsyncMock()
        await menu.publish.callback(admin)
        service.fleet.publish_admin.assert_not_awaited()
        await menu.publish.callback(owner)
        service.fleet.publish_admin.assert_awaited_once_with(owner)
        menu.stop()
    finally:
        panel.stop_updates()
        await bot.close()
    print('PASS unified admin: one message with 17 buttons + bot select, no extra-settings button, owner-only commands/control, stale modal blocked, account verification absent.')

async def restored_dispatch(directory):
    service, guild, member, channel, messages = fixture(directory)
    bot = main.create_bot(main.NativeFirefoxBridgeManager((main.BrowserChoice('QA', 'qa.exe'),) * 2))
    bot._connection.user = SimpleNamespace(id=123, display_name='QA')
    bot.get_guild = lambda _: guild
    bot.get_channel = lambda _: channel
    fleet = service.fleet
    fleet.entries, fleet.admin_panels = [(bot, '')], {}
    channel.id = 6970
    message = SimpleNamespace(id=6971, author=bot.user, channel=channel, components=[], edit=AsyncMock())
    channel.fetch_message = AsyncMock(return_value=message)
    fleet.settings.guild(guild.id)['admin_panel'] = {'channel_id': channel.id, 'message_id': message.id}
    blocked, release, delivered = asyncio.Event(), asyncio.Event(), asyncio.Event()
    async def embed(view):
        blocked.set()
        await release.wait()
        return main.discord.Embed(title='Restored')
    try:
        with patch.object(main.AdminPanel, 'embed', embed):
            await asyncio.wait_for(main.BotFleet._restore_admin(fleet, bot, guild), timeout=.5)
            view = fleet.admin_panels[guild.id]
            await asyncio.wait_for(blocked.wait(), timeout=.5)
            assert view in bot.persistent_views
            async def perform(*args, **kwargs):
                delivered.set()
            view.perform = AsyncMock(side_effect=perform)
            owner = interaction(guild)
            owner.client, owner.message = bot, message
            owner.data = {'custom_id': view.audio.custom_id, 'component_type': 2}
            bot._connection._view_store.dispatch_view(2, view.audio.custom_id, owner)
            await asyncio.wait_for(delivered.wait(), timeout=.5)
            view.perform.assert_awaited_once_with(owner, 'check')
            release.set()
            await asyncio.sleep(.01)
            original = view.task
            view.start_updates()
            assert view.task is original
    finally:
        release.set()
        for view in fleet.admin_panels.values():
            view.stop_updates()
            await asyncio.gather(view.task, return_exceptions=True)
        await bot.close()
    print('PASS restored admin: real Discord ViewStore dispatch works while the initial HTTP refresh is blocked; updater starts once and closes cleanly.')


async def controller_restore_retry(directory):
    import access_applications
    reached = asyncio.Event()
    calls = []
    async def restore():
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError('Temporary Discord failure')
        reached.set()
    fleet = SimpleNamespace(restore_admin=restore, trials=SimpleNamespace(close=AsyncMock()))
    bot = access_applications.create_controller(fleet)
    bot.is_ready = lambda: True
    original_sleep = asyncio.sleep
    async def pause(_):
        await original_sleep(.01)
    try:
        with patch.object(access_applications.asyncio, 'sleep', pause):
            bot.start_admin_restore()
            first = bot.admin_restore_task
            bot.start_admin_restore()
            assert bot.admin_restore_task is first
            await asyncio.wait_for(reached.wait(), timeout=1)
            started = asyncio.Event()
            async def control():
                bot.track_control()
                started.set()
                await asyncio.Event().wait()
            pending = asyncio.create_task(control())
            await started.wait()
            await bot.close()
            assert first.done() and bot.admin_restore_task is None
            assert pending.cancelled() and not bot.active_controls
    finally:
        await bot.close()
    print('PASS controller: a failed admin restoration retries independently of startup; repeated READY cannot duplicate its task and shutdown cancels it.')


async def controller_panel_rate_limit(directory):
    from aiohttp import web
    from discord.http import Route
    import access_applications
    attempts = []
    async def serve(request):
        if request.method == 'PATCH':
            attempts.append(True)
            return web.json_response({'retry_after': .1, 'global': False}, status=429,
                headers={'Via': 'fixture', 'X-RateLimit-Scope': 'user'})
        return web.json_response({'id': '456'})
    app = web.Application()
    app.router.add_route('*', '/{path:.*}', serve)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner, '127.0.0.1', 0)
    await server.start()
    origin = f'http://127.0.0.1:{server._server.sockets[0].getsockname()[1]}'
    fleet = SimpleNamespace(trials=SimpleNamespace(close=AsyncMock()))
    bot = access_applications.create_controller(fleet)
    bot._connection.user = SimpleNamespace(id=456)
    bot.panel_http_guard.origin = origin
    message = SimpleNamespace(id=12, channel=SimpleNamespace(id=11), author=bot.user)
    pacer = main.PanelEditPacer.for_message(message)
    try:
        with patch.object(Route, 'BASE', origin + '/api/v10'):
            await bot.http.static_login('fixture-only')
            try:
                await asyncio.wait_for(bot.http.request(Route('PATCH', '/channels/{channel_id}/messages/{message_id}',
                    channel_id=11, message_id=12), json={'embeds': []}), timeout=1)
                raise AssertionError('Controller did not defer its rate-limited panel edit')
            except main.PanelUpdateDeferred:
                pass
        assert len(attempts) == 1 and pacer.blocked_until > main.time.monotonic()
    finally:
        await bot.close()
        await runner.cleanup()
        main.PanelEditPacer.channels.pop((456, 11), None)
    print('PASS controller panel: real Discord HTTP client and loopback 429 produce one PATCH, activate the shared panel cooldown and return without an SDK retry storm.')


async def retirement(directory):
    service, guild, member, channel, messages = fixture(directory)
    message = await channel.send(embed=main.discord.Embed(title='Old account verification'))
    config = service.fleet.settings.guild(guild.id)
    config['verification'] = {'last_message': {'channel_id': channel.id, 'message_id': message.id}, 'members': {'7': {'verified_at': 1}}}
    await service.retire_account_verification(guild.id)
    assert 'verification' not in config
    assert message.edit.call_args.kwargs['view'] is None
    assert member.grants == 0 and member.removals == 0
    await service.retire_account_verification(guild.id)
    assert message.edit.await_count == 1
    config['verification'] = {'last_message': {'channel_id': channel.id, 'message_id': message.id}}
    service._verification_retire_retry.clear()
    message.edit.side_effect = main.discord.HTTPException(SimpleNamespace(status=503, reason='Unavailable'), 'Retry')
    try:
        await service.retire_account_verification(guild.id)
    except main.discord.HTTPException:
        pass
    assert 'verification' in config
    service._verification_retire_retry.clear()
    message.edit.side_effect = None
    await service.retire_account_verification(guild.id)
    assert 'verification' not in config
    print('PASS retired verification: old message loses its button, obsolete state removed, role assignments unchanged, transient edit failure remains retryable.')


async def settings_recovery(directory):
    path = Path(directory) / '.tools' / 'admin-settings.json'
    path.parent.mkdir()
    path.write_text('{"1": null, "2": {"bots": []}, "3": {"bots": {"1": null, "2": {"voice_channel_id": 7}}}}',
                    encoding='utf-8')
    settings = main.AdminSettings(background=True)
    assert settings.guild(1) == {} and settings.bot(2, 1) == {} and settings.bot(3, 1) == {}
    assert settings.bot(3, 2)['voice_channel_id'] == 7
    settings.bot(3, 2)['voice_channel_id'] = 8
    settings.save()
    controller = SimpleNamespace(slot=0, close=AsyncMock(side_effect=RuntimeError('QA close failure')))
    participant = SimpleNamespace(slot=1, close=AsyncMock())
    relay = SimpleNamespace(close=AsyncMock())
    with patch.object(main.log, 'warning') as warning:
        fleet = SimpleNamespace(controller=controller, settings=settings, admin_panels={}, error_relay=relay)
        await main.close_bot_resources([(participant, '')], fleet)
        warning.assert_called_once()
    participant.close.assert_awaited_once()
    relay.close.assert_awaited_once()
    assert main.AdminSettings().bot(3, 2)['voice_channel_id'] == 8
    print('PASS: malformed settings recover without replacing valid channels; a controller close error still flushes edits and stops the relay.')


async def run():
    for test in (panel_and_owner, restored_dispatch, controller_restore_retry, controller_panel_rate_limit, retirement, settings_recovery):
        with tempfile.TemporaryDirectory() as directory, patch.object(main, 'ROOT', Path(directory)):
            await test(directory)


if __name__ == '__main__':
    asyncio.run(run())
