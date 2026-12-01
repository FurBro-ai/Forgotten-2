import asyncio
import json
from pathlib import Path
import sys
import tempfile

from aiohttp import web
from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from session_diagnostics import SessionJournal, PlaywrightObserver


async def run():
    async def index(request):
        response=web.Response(text='''<!doctype html><title>Local session QA</title>
        <script>
        window.done=false;
        const socket=new WebSocket('ws://'+location.host+'/socket?token=PRIVATE_QA');
        socket.onopen=()=>socket.send('PRIVATE_QA_FRAME');
        socket.onclose=()=>{window.done=true;};
        fetch('/failure?secret=PRIVATE_QA');
        </script>''',content_type='text/html')
        response.set_cookie('qa','LOCAL_QA_COOKIE',max_age=3600)
        return response
    async def socket(request):
        ws=web.WebSocketResponse()
        await ws.prepare(request)
        await ws.receive()
        await ws.send_str('PRIVATE_QA_RESPONSE')
        await ws.close(code=1000)
        return ws
    app=web.Application()
    app.router.add_get('/',index)
    app.router.add_get('/socket',socket)
    app.router.add_get('/failure',lambda request:web.Response(status=429))
    runner=web.AppRunner(app)
    await runner.setup()
    site=web.TCPSite(runner,'127.0.0.1',0)
    await site.start()
    port=site._server.sockets[0].getsockname()[1]
    url=f'http://127.0.0.1:{port}/'
    try:
        with tempfile.TemporaryDirectory() as directory:
            journal=SessionJournal(directory,mode='qa')
            try:
                async with async_playwright() as playwright:
                    profile=str(Path(directory)/'chrome-profile')
                    context=await playwright.chromium.launch_persistent_context(profile,channel='chrome',headless=True)
                    try:
                        observer=PlaywrightObserver(journal,'local-qa')
                        for page in context.pages:
                            observer.attach(page)
                        page=context.pages[0]
                        await page.goto(url)
                        await page.wait_for_function('window.done === true')
                        await page.wait_for_timeout(200)
                        assert not observer.sockets
                    finally:
                        await context.close()
                    context=await playwright.chromium.launch_persistent_context(profile,channel='chrome',headless=True)
                    try:
                        cookies=await context.cookies(url)
                        assert any(cookie['name']=='qa' and cookie['value']=='LOCAL_QA_COOKIE' for cookie in cookies)
                    finally:
                        await context.close()
            finally:
                journal.close()
            text=journal.path.read_text(encoding='utf-8')
            data=[json.loads(line) for line in text.splitlines()]
            assert any(item['event']=='http.error_status' and item['status']==429 for item in data)
            closed=next(item for item in data if item['event']=='site.websocket_close')
            assert closed['sent_frames']==closed['received_frames']==1 and closed['close_code'] is None
            assert 'PRIVATE_QA' not in text and 'LOCAL_QA_COOKIE' not in text
            print('PASS: actual installed Chrome and stock Playwright observe a local HTTP 429 and WebSocket lifetime; persisted cookies survive restart; payloads/cookies stay out of logs; all QA browsers close.')
    finally:
        await runner.cleanup()


if __name__=='__main__':
    asyncio.run(run())
