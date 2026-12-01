import asyncio
from pathlib import Path
import sys
import time
from unittest.mock import patch, AsyncMock, Mock
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main


class Button:
    def __init__(self):
        self.clicks = 0

    async def click(self, **kwargs):
        self.clicks += 1


class Hidden:
    first = None

    def __init__(self):
        self.first = self

    async def is_visible(self):
        return False

    def filter(self, **kwargs):
        return self

    async def all(self):
        return []


class Page:
    searching = False
    finished = True
    connected = False

    async def evaluate(self, expression):
        if '.callScreen.callFinished' in expression:
            return self.finished
        if '.callScreen:not(.callFinished)' in expression:
            return self.connected
        raise AssertionError(expression)

    def locator(self, selector):
        return Hidden()


class Controls(main.SiteControls):
    def __init__(self):
        self.legs = [main.Leg(auto_search=True)]
        self.action_locks = [asyncio.Lock()]
        self.session_label = ''
        self.start, self.cancel = Button(), Button()

    async def _attention(self, page):
        return ''

    async def _searching(self, page):
        return page.searching

    async def _button(self, page, action, **kwargs):
        return self.cancel if action == 'cancel' and page.searching else self.start if action == 'start' and not page.searching and not page.connected else self.cancel if action=='end' and page.connected else None


async def test_independent_firefox_polling():
    choice = main.BrowserChoice('Polling fixture', 'fixture-firefox.exe')
    manager = main.NativeFirefoxBridgeManager((choice, choice))
    manager.running = True
    phase = [0]
    reads, attempts, cancelled = [0, 0], [0, 0], [0, 0]
    observed = [asyncio.Event(), asyncio.Event()]
    started = [asyncio.Event(), asyncio.Event()]
    paired_calls = []
    async def selection(index, *args):
        attempts[index] += 1
        started[index].set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled[index] += 1
    manager.pages = [SimpleNamespace(websocket=SimpleNamespace(closed=False)) for _ in range(2)]
    for index, page in enumerate(manager.pages):
        async def choose(*args, i=index):
            return await selection(i, *args)
        page.select_microphone = AsyncMock(side_effect=choose)
    async def update(page, index, active):
        reads[index] += 1
        manager.legs[index].state = 'В разговоре' if phase[0] else 'Ожидание звонка'
        if phase[0]:
            observed[index].set()
    async def paired():
        paired_calls.append((time.monotonic(), tuple(manager._status_checked)))
    manager._button = AsyncMock(return_value=False)
    manager._update_call_state = update
    manager._update_paired_search = paired
    manager.notify_status = Mock()
    baseline = asyncio.all_tasks()
    watch = asyncio.create_task(manager._watch())
    try:
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started)), timeout=.7)
        before = time.monotonic()
        phase[0] = 1
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in observed)), timeout=.7)
        assert time.monotonic() - before < .7 and all(count >= 2 for count in reads)
        assert not any(cancelled), 'State confirmation waited for the stalled microphone timeout'
        # Each blocked microphone times out independently and retries, while statuses and paired checks continue.
        await asyncio.sleep(1.8)
        assert all(count >= 7 for count in reads)
        assert all(count >= 2 for count in attempts) and all(count >= 1 for count in cancelled)
        assert len(paired_calls) >= 7
        assert all(all(now - checked < 1.5 for checked in stamps) for now, stamps in paired_calls)
        assert manager.notify_status.call_count >= sum(reads)
    finally:
        watch.cancel()
        await asyncio.gather(watch, return_exceptions=True)
        manager.running = False
    await asyncio.sleep(0)
    assert cancelled == attempts, 'A microphone command survived watcher shutdown'
    assert not (asyncio.all_tasks() - baseline), 'Status, microphone, or paired worker leaked after cancellation'
    page = manager.pages[0]
    page.websocket.closed = True
    previous = page.select_microphone.await_count
    await manager._poll_microphone(0, page, [None, None])
    await manager._poll_browser_status(0, page, [None, None])
    assert page.select_microphone.await_count == previous
    assert manager.legs[0].error == 'Браузер закрыт или связь потеряна'
    print('PASS: stalled microphone commands cannot delay call status or paired freshness; timed-out commands retry, closed tabs are guarded, and all watcher workers cancel cleanly.')


async def test_inactivity_recovery():
    class RecoveryPage(Page):
        def __init__(self):
            self.inactive = True
            self.ready = False
            self.reloads = 0
            self.searching = self.connected = False

        async def reload(self, **kwargs):
            self.reloads += 1
            self.inactive, self.ready = False, True

    class RecoveryControls(Controls):
        def __init__(self):
            super().__init__()
            self.page = RecoveryPage()
            self.pages = [self.page]
            self.router = SimpleNamespace(clear=Mock())
            self.notify_status = Mock()
            self.attention = ''
            self.yes_clicks = 0
            self.yes_works = True
            self.yes_missing = False
            self.unconfirmed = False
            self.dialog = SimpleNamespace(get_by_role=lambda *args, **kwargs: SimpleNamespace(all=self.buttons))

        async def buttons(self):
            return [] if self.yes_missing else [SimpleNamespace(click=self.click_yes,
                is_visible=AsyncMock(return_value=True), is_enabled=AsyncMock(return_value=True))]

        async def click_yes(self, **kwargs):
            self.yes_clicks += 1
            if self.yes_works:
                self.page.inactive, self.page.ready = False, True
            if self.unconfirmed:
                raise main.BrowserActionUnconfirmed('Acknowledgement lost')

        async def _attention(self, page):
            return self.attention

        async def _reconnect_dialog(self, page):
            return self.dialog if page.inactive else None

        async def _button(self, page, action, **kwargs):
            if action == 'start' and not page.ready:
                return None
            return await super()._button(page, action, **kwargs)

    controls = RecoveryControls()
    controls.legs[0].search_started_at = time.monotonic() - 50
    await controls.find_partner(0)
    assert controls.yes_clicks == 1 and controls.start.clicks == 1 and controls.page.reloads == 0
    assert controls.legs[0].search_started_at and not controls._site_recovering
    print('PASS: manual search restores an inactive connection with one Yes click before one search; stale pending search cannot block recovery.')

    controls = RecoveryControls()
    controls.unconfirmed = True
    await controls.find_partner(0)
    assert controls.yes_clicks == 1 and controls.start.clicks == 1 and controls.page.reloads == 0
    print('PASS: a delivered Yes click with a lost acknowledgement is verified before any reload or repeated action.')

    original_sleep = asyncio.sleep
    async def quick_sleep(delay):
        await original_sleep(0)
    for missing, works, inactive in ((True, False, True), (False, False, True)):
        controls = RecoveryControls()
        controls.yes_missing, controls.yes_works, controls.page.inactive = missing, works, inactive
        waiter = controls._wait_search_ready
        async def quick_wait(page, timeout):
            return await waiter(page, .01)
        with patch.object(main.asyncio, 'sleep', new=quick_sleep), patch.object(controls, '_wait_search_ready', new=quick_wait):
            await controls.find_partner(0)
        assert controls.page.reloads == 1 and controls.start.clicks == 1
        assert controls.yes_clicks == (0 if missing else 1) and not controls._site_recovering
    print('PASS: missing or failed Yes refreshes once, waits for readiness, then searches once.')

    controls = RecoveryControls()
    controls.page.inactive = False
    with patch.object(main.asyncio, 'sleep', new=quick_sleep):
        try:
            await controls.find_partner(0)
            raise AssertionError('Missing controls were reported as successful')
        except RuntimeError as exc:
            assert 'Кнопка поиска' in str(exc)
    assert controls.page.reloads == controls.yes_clicks == controls.start.clicks == 0
    print('PASS: an unknown or loading page is not refreshed merely because search controls are absent.')

    controls = RecoveryControls()
    controls.yes_missing = True
    controls.page.reload = AsyncMock()  # A permanently broken page must not refresh in a loop.
    waiter = controls._wait_search_ready
    async def quick_wait(page, timeout):
        return await waiter(page, .01)
    with patch.object(controls, '_wait_search_ready', new=quick_wait):
        try:
            await controls.find_partner(0)
            raise AssertionError('A broken reload was reported as successful')
        except RuntimeError as exc:
            assert 'После обновления' in str(exc)
        try:
            await controls.find_partner(0)
            raise AssertionError('A second reload ignored the cooldown')
        except RuntimeError as exc:
            assert 'через минуту' in str(exc)
    assert controls.page.reload.await_count == 1 and not controls._site_recovering

    controls = RecoveryControls()
    controls.page.reload = AsyncMock(side_effect=asyncio.CancelledError)
    controls.yes_missing = True
    try:
        await controls.find_partner(0)
        raise AssertionError('Reload cancellation was swallowed')
    except asyncio.CancelledError:
        pass
    assert not controls._site_recovering and not controls.action_locks[0].locked()
    print('PASS: failed recovery is bounded and rate limited; cancellation releases the browser lock and recovery state.')

    for blocked in ('Пройдите капчу', 'Бан'):
        controls = RecoveryControls()
        controls.attention = blocked
        try:
            await controls.find_partner(0)
            raise AssertionError('Security screen was dismissed')
        except RuntimeError as exc:
            assert str(exc) == blocked
        assert controls.yes_clicks == controls.page.reloads == controls.start.clicks == 0
    for connected, searching, editing in ((True, False, False), (False, True, False), (False, False, True)):
        controls = RecoveryControls()
        controls.page.inactive = False
        controls.page.connected, controls.page.searching = connected, searching
        controls.legs[0].settings_editing = editing
        try:
            await controls.find_partner(0)
        except RuntimeError:
            assert editing
        assert controls.yes_clicks == controls.page.reloads == controls.start.clicks == 0
    print('PASS: CAPTCHA, bans, ongoing calls/searches, and settings are preserved without reload or confirmation clicks.')

    for auto in (True, False):
        controls = RecoveryControls()
        controls.legs[0].auto_search = auto
        controls.legs[0].next_at = time.monotonic() - 1
        snapshot = dict(attention='', finished=False, connected=False, start=False, searching=False, end=False, reconnect=True)
        controls.page.read_call_status = AsyncMock(return_value=snapshot)
        await controls._update_call_state(controls.page, 0, False)
        assert controls.yes_clicks == int(auto) and controls.page.reloads == 0 and controls.start.clicks == 0
    print('PASS: enabled automatic search restores idle connections under the browser lock; disabled automatic search performs no recovery.')


async def test_finish_confirmation_scope():
    class Elements:
        def __init__(self, items):
            self.items = items
            self.first = items[0] if items else None

        def filter(self, **kwargs):
            return self

        async def all(self):
            return self.items

        async def count(self):
            return len(self.items)

    class VisibleButton(Button):
        async def is_visible(self):
            return True

        async def inner_text(self):
            return 'Да'

    class Dialog:
        async def is_visible(self):
            return True

        def get_by_role(self, *args, **kwargs):
            return Elements([scoped_yes])

    class FinishPage(Page):
        connected = True
        searching = False

        def __init__(self, has_confirmation):
            self.has_confirmation = has_confirmation
            self.global_reads = 0

        def locator(self, selector):
            if selector == 'button.go-idle-button':
                self.global_reads += 1
                return Elements([unrelated_yes])
            return Elements([Dialog()] if self.has_confirmation else [])

    # A security popup must prevent even the first end/cancel click.
    controls = Controls()
    controls._attention = AsyncMock(return_value='Бан')
    controls._button = AsyncMock()
    try:
        await controls._finish_call(Page())
    except RuntimeError as exc:
        assert str(exc) == 'Бан'
    else:
        raise AssertionError('Restriction did not prevent the end action')
    controls._button.assert_not_awaited()

    # An unrelated global Yes belongs to a different dialog and is never touched.
    unrelated_yes, scoped_yes = VisibleButton(), VisibleButton()
    page = FinishPage(False)
    controls = Controls()
    controls._attention = AsyncMock(side_effect=['', '', 'Пройдите капчу'])
    try:
        await controls._finish_call(page)
    except RuntimeError as exc:
        assert str(exc) == 'Пройдите капчу'
    else:
        raise AssertionError('The pending end action ignored the security popup')
    assert controls.cancel.clicks == 1
    assert unrelated_yes.clicks == page.global_reads == 0

    # A scoped end-call confirmation still completes normally, exactly once.
    page = FinishPage(True)
    controls = Controls()
    async def confirm(**kwargs):
        scoped_yes.clicks += 1
        page.connected = False
    scoped_yes.click = confirm
    await controls._finish_call(page)
    assert controls.cancel.clicks == scoped_yes.clicks == 1
    assert unrelated_yes.clicks == page.global_reads == 0
    print('PASS: ending a call never clicks an unrelated global Yes, refuses restrictions before acting, and confirms only the scoped end dialog once.')


async def test_search_timeout_confirmation():
    searching = dict(attention='', finished=False, connected=False, start=False, searching=True, end=False)
    idle = dict(searching, searching=False, start=True)
    connected = dict(searching, searching=False, connected=True, end=True)
    for changed in (connected, dict(searching, attention='Бан'), dict(searching, attention='Пройдите капчу')):
        controls = Controls()
        controls.legs[0].search_started_at = time.monotonic() - 61
        page = SimpleNamespace(read_call_status=AsyncMock(side_effect=[searching, changed]))
        await controls._update_call_state(page, 0, False)
        assert controls.cancel.clicks == 0 and controls.legs[0].auto_search
    controls = Controls()
    controls.legs[0].search_started_at = time.monotonic() - 61
    reads = []
    async def restarted_search():
        reads.append(True)
        if len(reads) == 2:
            controls.legs[0].search_started_at = time.monotonic()
        return searching
    await controls._update_call_state(SimpleNamespace(read_call_status=restarted_search), 0, False)
    assert controls.cancel.clicks == 0 and controls.legs[0].auto_search
    controls = Controls()
    controls.owner_bot = SimpleNamespace(operation_lock=asyncio.Lock(), save_state=Mock())
    controls.legs[0].search_started_at = time.monotonic() - 61
    page = SimpleNamespace(read_call_status=AsyncMock(side_effect=[searching, searching, idle, idle]))
    controls._button = AsyncMock(return_value=controls.cancel)
    await controls._update_call_state(page, 0, False)
    assert controls.cancel.clicks == 1 and not controls.legs[0].auto_search
    assert controls.legs[0].search_error.startswith('Поиск остановлен:')
    controls.owner_bot.save_state.assert_called_once()
    await controls._update_call_state(page, 0, False)
    assert controls.cancel.clicks == 1
    controls = Controls()
    controls.legs[0].search_started_at = time.monotonic() - 61
    controls.cancel.click = AsyncMock(side_effect=main.BrowserActionUnconfirmed('Acknowledgement lost'))
    controls._button = AsyncMock(return_value=controls.cancel)
    page = SimpleNamespace(read_call_status=AsyncMock(side_effect=[searching, searching, idle]))
    await controls._update_call_state(page, 0, False)
    controls.cancel.click.assert_awaited_once()
    assert controls.legs[0].search_error.startswith('Поиск остановлен:')
    controls = Controls()
    controls.legs[0].search_started_at = time.monotonic() - 61
    page = SimpleNamespace(read_call_status=AsyncMock(return_value=searching))
    controls._button = AsyncMock(return_value=controls.cancel)
    with patch.object(main.asyncio, 'sleep', AsyncMock()):
        await controls._update_call_state(page, 0, False)
        assert controls.cancel.clicks == 1 and not controls.legs[0].auto_search
        assert controls.legs[0].search_error.startswith('Поиск не завершился.')
        await controls._update_call_state(page, 0, False)
        assert controls.cancel.clicks == 1
    print('PASS: stale timeout cannot cancel a new call or touch a restriction; stopping search requires observed confirmation, persists auto-off and never repeats an uncertain cancellation.')


async def test_panel_response_failure():
    def not_found(code):
        return main.discord.NotFound(SimpleNamespace(status=404, reason='Not Found'), {'code': code, 'message': 'Test'})

    for panel in (main.AdminPanel, main.ControlPanel):
        for deferred in (False, True):
            response = SimpleNamespace(is_done=lambda: deferred, send_message=AsyncMock())
            followup = SimpleNamespace(send=AsyncMock())
            interaction = SimpleNamespace(response=response, followup=followup, data={})
            sender = followup.send if deferred else response.send_message
            item = SimpleNamespace(_refresh_state=Mock(), _run_checks=AsyncMock(return_value=True),
                                   callback=AsyncMock(side_effect=not_found(10015 if deferred else 10062)))
            view = SimpleNamespace(timeout=None, interaction_check=AsyncMock(return_value=True))
            view.on_error = panel.on_error.__get__(view)
            await asyncio.create_task(main.discord.ui.View._scheduled_task(view, item, interaction))
            sender.assert_not_awaited()
            item.callback.side_effect = RuntimeError('Original button failure')
            sender.side_effect = not_found(10015 if deferred else 10062)
            with patch.object(main.log, 'warning'), patch.object(main.log, 'error'):
                await asyncio.create_task(main.discord.ui.View._scheduled_task(view, item, interaction))
                sender.assert_awaited_once_with(main.PANEL_ACTION_FAILED, ephemeral=True)
    print('PASS: both Discord panel dispatch tasks finish when the interaction expires or reporting the original failure returns 404.')


async def test_reconnect_after_captcha():
    controls = Controls()
    status = dict(attention='Пройдите капчу', finished=False, connected=False, start=True, end=False, searching=False,
                  transport={'reconnect_due': True, 'outage_id': 4})
    page = SimpleNamespace(read_call_status=AsyncMock(return_value=status), recover_connection=AsyncMock())
    controls.pages = [page]
    leg = controls.legs[0]
    await controls._update_call_state(page, 0, False)
    assert leg.waiting_after_captcha and not leg.auto_search
    assert main.captcha_panel_status(leg) == main.CAPTCHA_WAITING
    leg.captcha_since -= 31
    await controls._update_call_state(page, 0, False)
    assert main.captcha_panel_status(leg) == main.CAPTCHA_STILL_WAITING
    status['attention'] = ''
    await controls._update_call_state(page, 0, False)
    await controls._automatic_reconnect(0, status['transport'])
    assert leg.state == main.SEARCH_SITE_DISCONNECTED and leg.next_at is None
    assert leg.error == '' and leg.captcha_since is None
    page.recover_connection.assert_not_awaited()
    assert not controls.start.clicks
    status['transport'] = {}
    await controls._update_call_state(page, 0, False)
    assert leg.state == main.SEARCH_AFTER_CAPTCHA
    await controls._start_search(0, controls.start)
    assert controls.start.clicks == 1 and not leg.waiting_after_captcha
    print('PASS: a stale transport outage cannot reload the page after CAPTCHA; manual search can start once.')


async def test_auto_rearms_after_confirmed_search_returns_to_idle():
    controls = Controls()
    leg = controls.legs[0]
    leg.search_started_at = time.monotonic() - 31
    searching = dict(attention='', connected=False, finished=False, start=False, searching=True, end=False)
    idle = dict(searching, start=True, searching=False)
    snapshot = AsyncMock(return_value=searching)
    page = Page()
    page.read_call_status = snapshot
    await controls._update_call_state(page, 0, False)
    assert leg.search_seen and leg.auto_search
    snapshot.return_value = dict(idle, searchRoute=True)
    # The route can still be leaving the search view. Do not treat that as a finished search.
    leg.search_started_at = time.monotonic()
    await controls._update_call_state(page, 0, False)
    assert leg.search_seen and not controls.start.clicks
    snapshot.return_value = idle
    leg.search_started_at = time.monotonic() - 31
    await controls._update_call_state(page, 0, False)
    assert leg.auto_search and leg.search_started_at is None and leg.next_at is not None
    leg.next_at = time.monotonic() - 1
    await controls._update_call_state(page, 0, False)
    await controls._update_call_state(page, 0, False)
    assert controls.start.clicks == 1 and not leg.search_seen and leg.search_started_at is not None


async def test_ipc_finish_after_lost_ack():
    controls = Controls()
    button = AsyncMock()
    button.click.side_effect = main.BrowserActionUnconfirmed('Lost ack')
    controls._attention = AsyncMock(return_value='')
    controls._button = AsyncMock(return_value=button)
    controls._stop_call_audio = Mock()
    page = main.IPCPage(SimpleNamespace(), 'end-call')
    page.read_call_status = AsyncMock(return_value=dict(attention='', connected=False, start=True, end=False, searching=False))
    await controls._finish_call(page)
    button.click.assert_awaited_once()
    page.read_call_status.assert_awaited_once()
    controls._stop_call_audio.assert_called_once_with(page)


async def test_settings_panel_buttons():
    manager = Controls()
    manager.legs = [main.Leg(), main.Leg()]
    manager.action_locks = [asyncio.Lock(), asyncio.Lock()]
    manager.site_controls = manager.running = True
    groups = {key: [{'label': 'Некто', 'selected': True, 'disabled': False}]
              for key in ('my_gender', 'peer_gender', 'my_age', 'peer_age')}
    worker = SimpleNamespace(closed=False, sessions_closed=set())
    opened = {'one'}

    async def call(method, args, **kwargs):
        page = args['session']
        if method == 'snapshot':
            return dict(attention='', searching=False, start=True, connected=False, end=False)
        if method == 'read':
            return groups if page in opened else None
        if method == 'locator' and args['operation'] == 'visible':
            return True
        if method == 'locator' and args['operation'] == 'click':
            opened.add(page)
            raise main.WorkerCommandError('Acknowledgement lost', 'ActionUnconfirmed')
        raise AssertionError((method, args))

    worker.call = AsyncMock(side_effect=call)
    manager.pages = [main.IPCPage(worker, name) for name in ('one', 'two')]
    bot = SimpleNamespace(manager=manager, operation_lock=asyncio.Lock(), slot=2, check_voice=Mock(return_value=None))
    panel = SimpleNamespace(bot=bot, accept_button=AsyncMock(return_value=True), changed=asyncio.Event())
    for index in range(2):
        interaction = SimpleNamespace(user=SimpleNamespace(id=1), response=SimpleNamespace(defer=AsyncMock()),
                                      followup=SimpleNamespace(send=AsyncMock()))
        worker.call.reset_mock()
        await main.ControlPanel.open_settings(panel, interaction, index)
        interaction.response.defer.assert_awaited_once_with(ephemeral=True)
        view = interaction.followup.send.call_args.kwargs['view']
        assert view.index == index and manager.legs[index].settings_editing
        assert view.revision == manager.legs[index].settings_revision and panel.changed.is_set()
        calls = [entry.args[0] for entry in worker.call.await_args_list]
        assert calls == (['snapshot', 'read'] if index == 0 else ['snapshot', 'read', 'locator', 'locator', 'read'])
        await view.release()
        view.stop()
    print('PASS: both settings buttons open the matching menu; a lost click acknowledgement never duplicates the click.')


async def run():
    await test_settings_panel_buttons()
    await test_panel_response_failure()
    await test_reconnect_after_captcha()
    await test_auto_rearms_after_confirmed_search_returns_to_idle()
    await test_ipc_finish_after_lost_ack()
    await test_search_timeout_confirmation()
    await test_finish_confirmation_scope()
    await test_inactivity_recovery()
    await test_independent_firefox_polling()
    blocked=Controls()
    blocked.owner_bot=SimpleNamespace(operation_lock=asyncio.Lock(),save_state=Mock())
    snapshot=dict(attention='Бан',finished=False,connected=False,start=True,end=False,searching=False)
    blocked_page=SimpleNamespace(read_call_status=AsyncMock(return_value=snapshot))
    blocked.legs[0].next_at=1
    await blocked._update_call_state(blocked_page,0,False)
    assert not blocked.legs[0].auto_search and blocked.legs[0].next_at is None
    blocked.owner_bot.save_state.assert_called_once()
    assert blocked.start.clicks==blocked.cancel.clicks==0 and blocked.legs[0].state=='Бан'
    blocked_page.read_call_status.return_value=dict(snapshot,attention='')
    await blocked._update_call_state(blocked_page,0,False)
    assert not blocked.legs[0].auto_search and blocked.start.clicks==0
    print('PASS: an IP-ban stops and persists automatic search; closing the ban dialog cannot silently resume requests.')

    for restriction in ('HTTP 403', 'HTTP 429', 'WebSocket policy/auth restriction'):
        limited = Controls()
        limited.owner_bot = SimpleNamespace(operation_lock=asyncio.Lock(), save_state=Mock())
        limited._automatic_reconnect = AsyncMock()
        limited._search_timeout_state = AsyncMock()
        limited.legs[0].search_started_at = time.monotonic() - 120
        page = SimpleNamespace(read_call_status=AsyncMock(return_value=dict(
            snapshot, attention='', start=False, searching=True, reconnect=True,
            transport={'restricted': restriction},
        )))
        await limited._update_call_state(page, 0, False)
        assert not limited.legs[0].auto_search
        limited.owner_bot.save_state.assert_called_once()
        limited._automatic_reconnect.assert_not_awaited()
        limited._search_timeout_state.assert_not_awaited()
        page.read_call_status.return_value = dict(snapshot, attention='')
        await limited._update_call_state(page, 0, False)
        assert not limited.legs[0].auto_search and limited.start.clicks == 0

    atomic=Controls();atomic.legs[0].auto_search=False
    snapshot=dict(attention='',finished=False,connected=True,start=False,end=True,searching=False)
    readonly=SimpleNamespace(read_call_status=AsyncMock(return_value=snapshot))
    atomic._button=AsyncMock(side_effect=AssertionError('Repeated DOM lookup'))
    atomic._attention=AsyncMock(side_effect=AssertionError('Repeated attention read'))
    await atomic._update_call_state(readonly,0,False)
    assert atomic.legs[0].state=='В разговоре' and atomic.legs[0].started_at
    original=(atomic.legs[0].state,atomic.legs[0].started_at,atomic.legs[0].error)
    readonly.read_call_status.return_value=dict(snapshot,start=1)
    try:
        await atomic._update_call_state(readonly,0,False)
        raise AssertionError('Invalid snapshot was committed')
    except RuntimeError:pass
    assert (atomic.legs[0].state,atomic.legs[0].started_at,atomic.legs[0].error)==original
    atomic._button.assert_not_awaited();atomic._attention.assert_not_awaited()
    finished=asyncio.Event()
    async def stalled():
        try:await asyncio.Event().wait()
        finally:finished.set()
    readonly.read_call_status=stalled
    try:
        await asyncio.wait_for(atomic._update_call_state(readonly,0,False),timeout=3)
        raise AssertionError('Stalled snapshot was not bounded')
    except asyncio.TimeoutError:pass
    assert finished.is_set() and (atomic.legs[0].state,atomic.legs[0].started_at,atomic.legs[0].error)==original
    print('PASS: one atomic read confirms the call state; invalid snapshots leave the previous state intact without repeated DOM reads or actions.')
    partial, unavailable = Controls(), Page()
    partial.legs[0].state='В разговоре'
    partial.legs[0].started_at=99
    partial.legs[0].error='Original state'
    with patch.object(partial,'_attention',new=AsyncMock(return_value='Пройдите капчу')),patch.object(unavailable,'evaluate',new=AsyncMock(side_effect=RuntimeError('Document is reloading'))):
        try:
            await partial._update_call_state(unavailable,0,True)
        except RuntimeError:
            pass
        else:
            raise AssertionError('The reload failure must be returned to the watcher')
    assert partial.legs[0].error=='Original state' and partial.legs[0].state=='В разговоре' and partial.legs[0].started_at==99
    assert partial.start.clicks==partial.cancel.clicks==0
    print('PASS: incomplete page reads cannot partially overwrite the confirmed call status or trigger a search.')
    controls, page = Controls(), Page()
    leg = controls.legs[0]
    leg.auto_search = False
    page.finished, page.connected = False, True
    with patch.object(main.time, 'monotonic', return_value=100):
        await controls._update_call_state(page, 0, True)
    page.finished, page.connected = True, False
    with patch.object(main.time, 'monotonic', return_value=101):
        await controls._update_call_state(page, 0, False)
        assert leg.state == 'Разговор завершён' and leg.finished_at == 101 and leg.started_at is None
    with patch.object(main.time, 'monotonic', return_value=103.99):
        await controls._update_call_state(page, 0, False)
        assert leg.state == 'Разговор завершён'
    with patch.object(main.time, 'monotonic', return_value=104):
        await controls._update_call_state(page, 0, False)
        assert leg.state == 'Разговора нет' and leg.finished_at == 101
    with patch.object(main.time, 'monotonic', return_value=300):
        await controls._update_call_state(page, 0, False)
        assert leg.state == 'Разговора нет'
    page.finished, page.connected = False, True
    with patch.object(main.time, 'monotonic', return_value=301):
        await controls._update_call_state(page, 0, True)
        assert leg.state == 'В разговоре' and leg.finished_at is None
    page.finished, page.connected = True, False
    with patch.object(main.time, 'monotonic', return_value=302):
        await controls._update_call_state(page, 0, False)
        assert leg.state == 'Разговор завершён' and leg.finished_at == 302
    print('PASS: ended status lasts exactly three seconds, stays idle afterwards, and resets for a new call.')

    controls, page = Controls(), Page()
    leg = controls.legs[0]
    leg.next_at = time.monotonic() - 1
    await controls._update_call_state(page, 0, False)
    assert controls.start.clicks == 1 and leg.search_started_at
    # The site has not acknowledged the click yet: its old finished view remains.
    leg.next_at = time.monotonic() - 1
    await controls._update_call_state(page, 0, False)
    assert controls.start.clicks == 1 and leg.search_started_at
    leg.search_started_at = time.monotonic() - 31
    await controls._update_call_state(page, 0, False)
    assert not leg.auto_search and leg.search_error and not leg.search_started_at
    assert controls.start.clicks == 1 and controls.cancel.clicks == 0
    # Long search is cancelled once, with no immediate automatic restart.
    page.searching, page.finished = True, False
    leg.search_error = ''
    leg.auto_search = True
    leg.search_started_at = time.monotonic() - 59
    await controls._update_call_state(page, 0, False)
    assert controls.cancel.clicks == 0 and leg.auto_search
    leg.search_started_at = time.monotonic() - 61
    await controls._update_call_state(page, 0, False)
    assert controls.cancel.clicks == 1 and not leg.auto_search and leg.search_error
    await controls._update_call_state(page, 0, False)
    assert controls.cancel.clicks == 1 and leg.search_started_at is None
    # A new, already connected call must never be cancelled by a stale timeout.
    page.searching, page.connected = False, True
    leg.search_started_at = time.monotonic() - 121
    await controls._update_call_state(page, 0, True)
    assert controls.cancel.clicks == 1 and not leg.search_error and leg.state == 'В разговоре'
    assert leg.started_at and leg.started_unix and leg.search_started_at is None
    async def failed_click(**kwargs):
        raise RuntimeError('Covered control')
    controls.cancel.click = failed_click
    page.connected, page.searching = False, True
    leg.auto_search = True
    leg.search_started_at = time.monotonic() - 121
    await controls._update_call_state(page, 0, False)
    assert not leg.auto_search and leg.search_error.startswith('Остановите поиск вручную:')
    await controls._update_call_state(page, 0, False)
    assert leg.search_started_at is None
    print('PASS: pending requests never repeated, stalled/long searches stop once, active calls never cancelled, timers preserved.')

    controls,page=Controls(),Page()
    controls.pages=[page]
    page.searching=page.connected=False
    leg=controls.legs[0]
    assert 'Выключите автопоиск' in await controls.settings_block_reason(0)
    leg.auto_search=False
    page.connected=True
    assert 'Идёт разговор' in await controls.settings_block_reason(0)
    leg.auto_search=True
    combined=await controls.settings_block_reason(0)
    assert 'Идёт разговор' in combined and 'включён автопоиск' in combined and 'завершите звонок' in combined
    leg.auto_search=False
    page.connected=False;page.searching=True
    assert 'Остановите поиск' in await controls.settings_block_reason(0)
    page.searching=False
    assert await controls.settings_block_reason(0) is None
    leg.settings_editing=True
    await controls._update_call_state(page,0,False)
    assert leg.state=='Настройка'
    try:
        controls.set_auto_search(0,True)
        raise AssertionError('Auto must not start while editing')
    except RuntimeError:
        pass
    assert not leg.auto_search
    page.connected=True
    page.finished=False
    await controls._update_call_state(page,0,True)
    assert not leg.settings_editing and leg.settings_revision==1 and leg.state=='В разговоре'
    page.connected=False
    leg.auto_search=True
    attempts=[]
    async def temporary_failure(**kwargs):
        attempts.append(True)
        if len(attempts)<3:
            raise RuntimeError('Covered control')
        controls.start.clicks+=1
    controls.start.click=temporary_failure
    for i in range(3):
        leg.next_at=time.monotonic()-1
        await controls._update_call_state(page,0,False)
        assert leg.auto_search and not leg.search_error
    assert len(attempts)==3 and controls.start.clicks==1 and leg.search_started_at
    await controls._update_call_state(page,0,False)
    assert len(attempts)==3
    print('PASS: settings prohibited during auto/search/call, stale menu invalidated on manual call; auto recovers transient click failure without duplicate requests.')

    class SettingsElement:
        def __init__(self, page, button=False):
            self.page, self.button, self.first = page, button, self
        async def count(self):
            return 1
        async def is_visible(self):
            return self.button or self.page.visible
        async def click(self, **kwargs):
            self.page.clicks += 1
            self.page.visible = True
            raise main.BrowserActionUnconfirmed('Acknowledgement lost after dispatched click')
    class SettingsPage:
        def __init__(self):
            self.visible, self.clicks = False, 0
            self.groups = {key: [{'label': 'Некто', 'selected': True, 'disabled': False}]
                           for key in ('my_gender', 'peer_gender', 'my_age', 'peer_age')}
        def locator(self, selector):
            return SettingsElement(self, button=selector == '.callScreen__settingsBtn')
        async def evaluate(self, expression):
            assert self.visible
            return self.groups
    settings_page = SettingsPage()
    settings_holder = Controls()
    settings_holder.pages = [settings_page]
    groups = await asyncio.wait_for(main.SiteControls.prepare_settings(settings_holder, 0), timeout=1)
    assert groups is settings_page.groups and settings_page.clicks == 1
    assert settings_holder.legs[0].settings_groups is groups
    print('PASS: a dispatched settings click with a lost acknowledgement is verified from the visible menu without clicking twice.')

    class PairControls(Controls):
        def __init__(self):
            super().__init__()
            self.legs=[main.Leg(),main.Leg()]
            self.pages=[Page(),Page()]
            self.action_locks=[asyncio.Lock(),asyncio.Lock()]
            self.router=main.AudioRouter()
            self.site_controls=True
            self.browser_count=2
            self.starts=[Button(),Button()]
            self.finishes=[]
        async def _button(self,page,action,**kwargs):
            index=self.pages.index(page)
            return self.starts[index] if action=='start' and not page.connected and not page.searching else self.cancel if action=='end' and page.connected else None
        async def _finish_call(self,page):
            self.finishes.append(self.pages.index(page))
            page.connected=page.searching=False
            page.finished=True

    raced = PairControls()
    raced._button = AsyncMock(wraps=raced._button)
    await raced.action_locks[0].acquire()
    pending = asyncio.create_task(raced.find_partner(0))
    await asyncio.sleep(0)
    assert raced._button.await_count == 0, 'Search must read the page only after acquiring its action lock'
    raced.pages[0].connected = True
    raced.pages[0].finished = False
    raced.action_locks[0].release()
    await asyncio.wait_for(pending, timeout=1)
    assert not raced.finishes and not any(button.clicks for button in raced.starts)
    raced.pages[0].connected = False
    await asyncio.wait_for(raced.find_partner(0), timeout=1)
    assert raced.starts[0].clicks == 1 and raced.legs[0].search_started_at is not None
    assert not raced.action_locks[0].locked()
    await asyncio.wait_for(raced.find_partner(0), timeout=1)
    assert raced.starts[0].clicks == 1
    print('PASS: search reads under the action lock, never skips a concurrently connected call, starts idle search once, and cannot deadlock or repeat a pending search.')

    delay = PairControls()
    delay.set_paired_search(True)
    delay.pages[1].connected = True
    delay.legs[1].started_at = time.monotonic()
    button = delay.starts[0]
    button.click = AsyncMock(side_effect=main.BrowserClickUnavailable('Не готово'))
    try:
        await delay.next_partner(0)
    except main.BrowserClickUnavailable:
        pass
    else:
        raise AssertionError('Expected initial browser overlay')
    assert delay._paired_start_pending == {0}
    button.click.side_effect = None
    delay._paired_next_at = time.monotonic() - 1
    await delay._update_paired_search()
    assert button.click.await_count == 2 and delay.starts[1].clicks == 0
    assert delay.legs[0].search_started_at is not None and not delay._paired_start_pending

    uncertain = PairControls()
    uncertain.set_paired_search(True)
    uncertain.legs[1].started_at = time.monotonic()
    uncertain.pages[1].connected = True
    first = uncertain.starts[0]
    first.click = AsyncMock(side_effect=main.BrowserActionUnconfirmed('No acknowledgement'))
    try:
        await uncertain.next_partner(0)
    except main.BrowserActionUnconfirmed:
        pass
    assert uncertain.legs[0].retry_skip_unconfirmed
    await uncertain._update_call_state(uncertain.pages[0], 0, False)
    assert first.click.await_count == 1 and uncertain.legs[0].search_started_at is not None
    uncertain.legs[0].search_started_at = time.monotonic() - 31
    await uncertain._update_call_state(uncertain.pages[0], 0, False)
    assert uncertain._paired_start_pending == {0} and not uncertain.legs[0].retry_skip_unconfirmed
    first.click.side_effect = None
    uncertain._paired_next_at = time.monotonic() - 1
    await uncertain._update_paired_search()
    assert first.click.await_count == 2 and uncertain.starts[1].clicks == 0

    for restriction in ('Бан', 'Пройдите капчу'):
        blocked_pair = PairControls()
        blocked_pair.set_paired_search(True)
        blocked_pair.owner_bot = SimpleNamespace(operation_lock=asyncio.Lock(), save_state=Mock())
        blocked_pair._attention = AsyncMock(return_value=restriction)
        leg = blocked_pair.legs[0]
        leg.search_started_at = time.monotonic()
        leg.search_error = 'Stale search timeout'
        await blocked_pair._update_call_state(blocked_pair.pages[0], 0, False)
        assert leg.error == restriction and not leg.search_error and leg.search_started_at is None
        assert not any(leg.auto_search for leg in blocked_pair.legs)
        assert not blocked_pair._paired_restarting and not blocked_pair._paired_start_pending
        blocked_pair.owner_bot.save_state.assert_called_once()
        blocked_pair._attention.return_value = ''
        await blocked_pair._update_paired_search()
        assert not blocked_pair.finishes and not any(button.clicks for button in blocked_pair.starts)
    print('PASS: a ban or CAPTCHA in a paired profile stops both automatic searches and prevents a restart when the prompt disappears.')
    pair=PairControls()
    for leg,page in zip(pair.legs,pair.pages):
        leg.started_at=99
        leg.state='В разговоре'
        page.connected=True;page.finished=False
    with patch.object(main.time,'monotonic',return_value=100):
        pair.set_paired_search(True)
        pair.pages[0].connected=False;pair.pages[0].finished=True
        await pair._update_call_state(pair.pages[0],0,False)
        await pair._update_call_state(pair.pages[1],1,True)
        await pair._update_paired_search()
    assert not pair.finishes and pair.starts[0].clicks==0
    with patch.object(main.time,'monotonic',return_value=105):
        await pair._update_paired_search()
    assert sorted(pair.finishes)==[0,1] and not any(leg.started_at for leg in pair.legs)
    assert not any(button.clicks for button in pair.starts)
    with patch.object(main.time,'monotonic',return_value=110):
        await pair._update_paired_search()
        await pair._update_paired_search()
    assert [button.clicks for button in pair.starts]==[1,1]
    assert all(leg.search_started_at is not None for leg in pair.legs)
    pair.set_auto_search(0,False)
    assert not any(leg.auto_search for leg in pair.legs), 'Paired mode must not appear auto-enabled when only one side is enabled'
    with patch.object(main.time,'monotonic',return_value=120):
        await pair._update_paired_search()
    assert [button.clicks for button in pair.starts]==[1,1]
    pair=PairControls()
    attempts=[]
    async def fail_once(**kwargs):
        attempts.append(True)
        if len(attempts)==1:
            raise RuntimeError('Covered')
        pair.starts[1].clicks+=1
    pair.starts[1].click=fail_once
    with patch.object(main.time,'monotonic',return_value=200):
        pair.set_paired_search(True)
        await pair._update_paired_search()
    with patch.object(main.time,'monotonic',return_value=205):
        await pair._update_paired_search()
    assert pair.starts[0].clicks==1 and pair._paired_start_pending=={1}
    with patch.object(main.time,'monotonic',return_value=210):
        await pair._update_paired_search()
        await pair._update_paired_search()
    assert [button.clicks for button in pair.starts]==[1,1] and not pair._paired_start_pending
    print('PASS: paired profile waits, finishes partner then searches both once; partial failure retries only failed browser; auto off pauses the profile.')

    controls, page = Controls(), Page()
    controls.pages = [page]
    leg = controls.legs[0]
    controls.start.click = AsyncMock(side_effect=main.BrowserClickUnavailable('Temporary overlay'))
    for _ in range(5):
        leg.next_at = time.monotonic() - 1
        await controls._update_call_state(page, 0, False)
        assert leg.auto_search and leg.search_started_at is None and not leg.search_error
    controls.start.click = AsyncMock()
    leg.next_at = time.monotonic() - 1
    await controls._update_call_state(page, 0, False)
    assert controls.start.click.await_count == 1 and leg.auto_failures == 0 and leg.search_started_at
    controls, page = Controls(), Page()
    controls.start.click = AsyncMock(side_effect=main.BrowserActionUnconfirmed('No acknowledgement'))
    leg = controls.legs[0]
    leg.next_at = time.monotonic() - 1
    await controls._update_call_state(page, 0, False)
    leg.next_at = time.monotonic() - 1
    await controls._update_call_state(page, 0, False)
    assert controls.start.click.await_count == 1 and leg.search_started_at and leg.auto_search
    print('PASS: temporary overlays do not disable auto; uncertain dispatched searches are never repeated.')

    pair = PairControls()
    async def blocked(**kwargs):
        raise main.BrowserClickUnavailable('Overlay')
    pair.starts[1].click = blocked
    pair.set_paired_search(True)
    for _ in range(5):
        pair._paired_next_at = time.monotonic() - 1
        await pair._update_paired_search()
    assert pair.starts[0].clicks == 1 and pair._paired_start_pending == {1}
    assert all(leg.auto_search for leg in pair.legs)
    pair.starts[1].click = AsyncMock()
    pair._paired_next_at = time.monotonic() - 1
    await pair._update_paired_search()
    assert pair.starts[0].clicks == 1 and pair.starts[1].click.await_count == 1 and not pair._paired_start_pending

    pair = PairControls()
    pair.legs[0].started_at = 101
    pair.legs[0].started_unix = 201
    pair.legs[0].search_started_at = 301
    pair._finish_call = AsyncMock(side_effect=RuntimeError('End not confirmed'))
    try:
        await pair.next_partner(0)
    except RuntimeError as exc:
        assert str(exc) == 'End not confirmed'
    else:
        raise AssertionError('Skip succeeded despite failed disconnect')
    assert pair.legs[0].started_at == 101 and pair.legs[0].started_unix == 201
    assert pair.legs[0].search_started_at == 301 and pair.starts[0].clicks == 0
    try:
        main.ControlPanel.check_outcomes([0, 1], [None, RuntimeError('Overlay')])
    except RuntimeError as exc:
        assert 'Собеседник 2: Overlay' in str(exc) and 'Выполнено для собеседника: 1' in str(exc)
    else:
        raise AssertionError('Partial failure hidden')
    print('PASS: paired recovery retries only the blocked side; unsuccessful end preserves call state; panel identifies partial success and actual error.')

    pair = PairControls()
    pair.set_paired_search(True)
    pair._paired_restarting = True
    pair._paired_next_at = time.monotonic() - 1
    pair._paired_seen_active = [True, True]
    pair._manual_transition(0)
    pair._manual_transition(1)
    for leg in pair.legs:
        leg.search_started_at = time.monotonic()
    await pair._update_paired_search()
    assert not pair.finishes and not pair._paired_restarting and pair._paired_revision == 2
    pair.owner_bot = SimpleNamespace(operation_lock=asyncio.Lock())
    for leg in pair.legs:
        leg.search_started_at = None
    pair._paired_next_at = time.monotonic() - 1
    async with pair.owner_bot.operation_lock:
        await pair._update_paired_search()
        assert pair.starts[0].clicks == pair.starts[1].clicks == 0
    controls, page = Controls(), Page()
    controls.owner_bot = SimpleNamespace(operation_lock=asyncio.Lock())
    controls.legs[0].next_at = time.monotonic() - 1
    async with controls.owner_bot.operation_lock:
        await controls._update_call_state(page, 0, False)
    assert controls.start.clicks == 0
    print('PASS: manual skip cancels stale paired restart; automatic actions never interfere with an admin check or manual panel action.')

    class ClickPage:
        native_click = main.FirefoxPage.native_click
        def __init__(self):
            self.context_id = 'fixture'
            self.input_lock = asyncio.Lock()
            self.positions = [None, {'scroll': 500, 'deltaX': 0, 'x': 20, 'y': 20}, {'x': 30, 'y': 30}]
            self.commands = []
        async def click_position(self, expression):
            return self.positions.pop(0)
        async def command(self, method, params):
            self.commands.append((method, params))
            if method == 'input.releaseActions':
                raise RuntimeError('Release failed after successful pointerUp')
    native = ClickPage()
    await native.native_click('button', timeout=1000)
    assert native.commands[0][0] == 'browsingContext.activate'
    actions = [params['actions'][0]['type'] for method, params in native.commands if method == 'input.performActions']
    assert actions == ['wheel', 'pointer']
    print('PASS: native click activates the tab, waits for overlays, scrolls, dispatches once; cleanup failure cannot repeat a successful click.')

    legs = [main.Leg(auto_search=True, enabled=False), main.Leg(auto_search=False, enabled=True)]
    mixer = SimpleNamespace(enabled=[False, True])
    manager = SimpleNamespace(running=True, browser_count=2, pages=[Page(), Page()], legs=legs,
        action_locks=[asyncio.Lock(), asyncio.Lock()], _attention=AsyncMock(return_value=''),
        _searching=AsyncMock(return_value=False), _button=AsyncMock(return_value=None),
        _update_call_state=AsyncMock(), audio_healthy=lambda:True, routed=[True, True],
        mixer=mixer, audio_ready=True)
    async def connect():
        for leg in legs:
            leg.enabled = True
        mixer.enabled[:] = [True, True]
    manager.connect_audio = connect
    voice = SimpleNamespace(is_connected=lambda:True)
    bot = SimpleNamespace(slot=1, manager=manager, operation_lock=asyncio.Lock(), voice_clients=[],
        refresh_speakers=AsyncMock(), ensure_voice_audio=lambda vc:None, panels={})
    async def restore():
        bot.voice_clients.append(voice)
    bot.restore_voice = AsyncMock(side_effect=restore)
    assert await main.BotFleet.recheck(SimpleNamespace(), [bot]) == []
    assert [(leg.auto_search, leg.enabled) for leg in legs] == [(True, False), (False, True)]
    assert mixer.enabled == [False, True] and bot.restore_voice.await_count == 1
    assert manager._update_call_state.await_count == 2
    transport_status = dict(attention='', connected=False, searching=False, end=False,
                            transport={'reconnect_due': True, 'outage_id': 7})
    manager.pages[0].read_call_status = AsyncMock(return_value=transport_status)
    manager.pages[0].recover_connection = AsyncMock(return_value='reloaded')
    assert await main.BotFleet.recheck(SimpleNamespace(), [bot]) == []
    manager.pages[0].recover_connection.assert_awaited_once_with(7)
    for flag in ('connected', 'searching', 'end'):
        manager.pages[0].read_call_status.return_value = dict(transport_status, **{flag: True})
        assert await main.BotFleet.recheck(SimpleNamespace(), [bot]) == []
        assert manager.pages[0].recover_connection.await_count == 1
    manager.pages[0].read_call_status.return_value = dict(transport_status, transport={})
    manager._attention = AsyncMock(return_value='Пройдите капчу')
    failures = await main.BotFleet.recheck(SimpleNamespace(), [bot])
    assert len(failures) == 2 and all('Пройдите капчу' in message for message in failures)
    assert not any(leg.auto_search for leg in legs)
    assert bot.restore_voice.await_count == 1 and mixer.enabled == [False, True]
    print('PASS: admin health check restores sound/voice without opening windows, preserves manual modes, reports CAPTCHA without touching it.')

    manager.paired_search = True
    for leg in legs:
        leg.auto_search = True
        leg.error = ''
    bot.save_state = Mock()
    manager._attention = AsyncMock(side_effect=['Бан', ''])
    failures = await main.BotFleet.recheck(SimpleNamespace(), [bot])
    assert len(failures) == 1 and 'Бан' in failures[0]
    assert not any(leg.auto_search for leg in legs)
    assert mixer.enabled == [False, True] and bot.save_state.call_count == 1
    print('PASS: a health check cannot resume paired auto search after detecting a ban; audio modes remain unchanged and stopped search is persisted.')

    manager.start=AsyncMock()
    holder=SimpleNamespace(bot=bot,accept_button=AsyncMock(return_value=True))
    messages=[]
    async def delayed_defer(**kwargs):
        await bot.operation_lock.acquire()
    async def followup(message,**kwargs):
        messages.append(message)
    interaction=SimpleNamespace(response=SimpleNamespace(defer=delayed_defer),followup=SimpleNamespace(send=followup))
    try:
        await main.ControlPanel.execute(holder,interaction,'skip_all')
    finally:
        bot.operation_lock.release()
    assert messages and messages[0] == main.PANEL_ACTION_PENDING and manager.start.await_count==0
    print('PASS: a delayed Discord acknowledgement cannot queue a second skip behind an already running operation.')

    # A successful browser operation must never be retried because a status PATCH failed.
    calls=[]
    manager.browser_count=2;manager.site_controls=True
    manager.next_partner=AsyncMock(side_effect=lambda index:calls.append(index))
    manager.legs[0].enabled=manager.legs[1].enabled=True
    bot.check_voice=lambda *args,**kwargs:None
    bot.bridge_guild_id=1;bot.ensure_voice_audio=lambda voice:None;bot.save_state=lambda:None
    holder.changed=asyncio.Event()
    holder.refresh=AsyncMock(side_effect=RuntimeError('Discord PATCH rate limited'))
    holder.check_outcomes=main.ControlPanel.check_outcomes
    interaction.response.defer=AsyncMock();interaction.guild=SimpleNamespace(id=1)
    before=len(messages)
    await main.ControlPanel.execute(holder,interaction,'skip_all')
    assert sorted(calls)==[0,1] and holder.changed.is_set()
    assert holder.refresh.await_count==0 and len(messages)==before
    manager.next_partner = AsyncMock(side_effect=[main.BrowserActionUnconfirmed('Lost ack'), TimeoutError()])
    before = len(messages)
    with patch.object(main.log, 'warning') as warn:
        await main.ControlPanel.execute(holder, interaction, 'skip_all')
        warn.assert_not_called()
    assert len(messages) == before + 1 and 'Нажатие уже отправлено' in messages[-1] and 'Браузер не подтвердил' in messages[-1]
    print('PASS: successful skip is acknowledged independently of a failing status PATCH; browser action executes exactly once.')


if __name__ == '__main__':
    asyncio.run(run())
