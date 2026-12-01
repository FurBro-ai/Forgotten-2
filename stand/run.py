import argparse
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parent
FIELDS = ['webgl.vendor', 'webgl.renderer', 'canvas.hash', 'audio.hash', 'hardwareConcurrency', 'deviceMemory', 'languages', 'plugins', 'timezone', 'webdriver', 'userAgent']


class StandServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def __init__(self):
        super().__init__(('127.0.0.1', 0), StandHandler)
        self.origin = f'http://127.0.0.1:{self.server_port}'
        self.base = '/s/' + secrets.token_urlsafe(24) + '/'
        self.reports = {}
        self.lock = threading.Lock()
        self.results = ROOT / 'results'
        self.results.mkdir(exist_ok=True)


class StandHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    server_version = 'LocalQA'

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *_):
        pass

    def reply(self, status, body=b'', content_type='text/plain; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'

    def do_GET(self):
        if not self.valid_host():
            return self.reply(403)
        path = self.path.split('?', 1)[0]
        files = {
            self.server.base + 'index.html': ('index.html', 'text/html; charset=utf-8'),
            self.server.base + 'probe.js': ('probe.js', 'text/javascript; charset=utf-8')
        }
        if path not in files:
            return self.reply(404, b'Local QA route not found')
        name, mime = files[path]
        self.reply(200, (ROOT / name).read_bytes(), mime)

    def do_POST(self):
        if not self.valid_host() or self.headers.get('Origin') != self.server.origin:
            return self.reply(403)
        modes = {self.server.base + 'collect/' + mode: mode for mode in ('playwright', 'chrome')}
        if self.path not in modes:
            return self.reply(404)
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            return self.reply(415)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 131072:
                return self.reply(413)
            report = json.loads(self.rfile.read(size))
            mode = modes[self.path]
            if not isinstance(report, dict):
                raise ValueError('Invalid report object')
            if report.get('mode') != mode or report.get('schema') != 1:
                raise ValueError('Invalid report identity')
            for field in ('native', 'view', 'sources'):
                if not isinstance(report.get(field), dict) or set(report[field]) != set(FIELDS):
                    raise ValueError('Invalid report fields')
            report['received_at'] = datetime.now(timezone.utc).isoformat()
            with self.server.lock:
                (self.server.results / (mode + '.json')).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                self.server.reports[mode] = report
            self.reply(200, b'{"saved":true}', 'application/json')
        except (ValueError, TypeError, OSError, TimeoutError):
            self.reply(400, b'Invalid or incomplete report')


def runtime_paths():
    spec = importlib.util.find_spec('playwright')
    if spec is None:
        raise RuntimeError('Нужен установленный Playwright из окружения проекта.')
    driver = Path(spec.origin).parent / 'driver'
    return driver / ('node.exe' if os.name == 'nt' else 'node'), driver / 'package'


def chrome_path():
    for base in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        value = os.environ.get(base)
        if value:
            candidate = Path(value) / 'Google/Chrome/Application/chrome.exe'
            if candidate.is_file():
                return str(candidate)
    for name in ('google-chrome', 'google-chrome-stable', 'chrome'):
        candidate = shutil.which(name)
        if candidate:
            return candidate
    raise RuntimeError('Установленный Google Chrome не найден.')


def cell(value):
    return json.dumps(value, ensure_ascii=False).replace('|', '\\|').replace('\n', ' ')


def write_report(server, checks, manual_open):
    with server.lock:
        reports = dict(server.reports)
    automated = reports.get('playwright')
    ordinary = reports.get('chrome')
    lines = ['# Локальный стенд KapiToshka', '',
             'Дата проверки: ' + datetime.now(timezone(timedelta(hours=3))).strftime('%d.%m.%Y %H:%M:%S') + ' · Europe/Volgograd.', '',
             'Стенд доступен только на 127.0.0.1. Внешние сайты и боевой прогон не открывались; production-файлы не изменялись.', '',
             '## Как заданы синтетические значения', '',
             '`stand/config.json` содержит четыре явных QA-значения. `stand/capture.cjs` передаёт их через context.addInitScript в window.__LOCAL_STAND_FIXTURE__, только при точном совпадении origin и пути случайного локального стенда. Страница использует собственный тестовый provider и показывает источник каждого значения.', '',
             '**Это синтетические входные данные приложения, а не подмена WebGL/navigator. Нативные API, прототипы, canvas и AudioContext не изменяются. Реальные измерения сохранены отдельно в native; тестовое представление — в view. Другие сайты не получают эту fixture.**', '',
             '## Условия запусков', '',
             '- Playwright: штатный видимый Chrome, новый непостоянный контекст, без stealth и подмены user-agent. Значение webdriver остаётся штатным.',
             '- Chrome: ' + ('оператор открывает напечатанный URL вручную' if manual_open else 'запущен обычным вызовом chrome.exe с одним URL, без Playwright/CDP и без параметров автоматизации; ручные клики оператором не имитировались') + '.',
             '- Обычный Chrome использует свой текущий профиль. Это не полностью одинаковые условия с новым Playwright-контекстом; различия не доказывают причину блокировок.',
             '- Canvas: фиксированный рисунок 280×90, sans-serif, SHA-256 PNG data URL.',
             '- Audio: OfflineAudioContext, синус 440 Гц, 4096 mono samples, 44100 Гц, SHA-256 Float32. На колонки и микрофон звук не выводится.',
             '- Язык, плагины, timezone и аппаратные поля читаются только для этого локального отчёта. Cookies, токены, историю и содержимое профиля стенд не собирает.', '',
             '## Что увидела страница', '',
             '| Поле | Playwright: нативное | Playwright: тестовый provider | Обычный Chrome: нативное | Сравнение нативных |',
             '|---|---|---|---|---|']
    for field in FIELDS:
        a = automated['native'].get(field) if automated else 'нет измерения'
        v = automated['view'].get(field) if automated else 'нет измерения'
        b = ordinary['native'].get(field) if ordinary else 'нет измерения'
        source = ' [fixture]' if automated and automated['sources'].get(field) == 'fixture' else ''
        comparison = 'совпало' if automated and ordinary and a == b else 'различается' if automated and ordinary else 'не сравнивалось'
        lines.append('| ' + ' | '.join((field, cell(a), cell(v) + source, cell(b), comparison)) + ' |')
    lines += ['', '## Результат проверок', '', '```json', json.dumps(checks, ensure_ascii=False, indent=2), '```', '',
              '- Кнопка повторного измерения, keyboard focus, reload, 390px viewport, ошибка сохранения/повтор и область действия fixture проверены в локальном Chrome.',
              '- Каждый прогон ограничен ожиданием; ошибки canvas/audio сохраняются явно, без выдуманных значений.',
              '- Сохранение: stand/results/playwright.json и stand/results/chrome.json. При следующем запуске стенда эти два отчёта перезаписываются.',
              '- Сравнение показывает только различия измеренных значений. Оно не оценивает скрытность, уникальность или проходимость антибота.', '',
              '## Повторный запуск', '', 'Из корня проекта:', '', '```powershell', '.\\.venv\\Scripts\\python.exe -X utf8 stand\\run.py', '```', '',
              'Для открытия обычного Chrome оператором вручную:', '', '```powershell', '.\\.venv\\Scripts\\python.exe -X utf8 stand\\run.py --manual-open', '```', '',
              'По окончании сервер останавливается. Playwright закрывает своё окно. Вкладку обычного Chrome можно закрыть вручную; личный браузер не завершается.', '',
              '## Дизайн и проверка интерфейса', '',
              'Одноразовая диагностическая страница, ru-RU. Локальная таблица — единственный UI; существующие Discord-панели не менялись. Статус измерения и ошибки доступны через aria-live. CSS-токены страницы владеют палитрой и scrollbar, внешние шрифты и ресурсы отсутствуют. Отдельный DESIGN.md для этого одноразового стенда не создаётся.', '',
              '## Новые файлы', '',
              '- stand/config.json — синтетические входные данные.',
              '- stand/index.html — локальная страница.',
              '- stand/probe.js — нативные измерения и явно отделённое тестовое представление.',
              '- stand/capture.cjs — только локальный Playwright-прогон.',
              '- stand/run.py — локальный сервер, два запуска и этот отчёт.',
              '- stand/results/ — локальные измерения и результаты проверок.',
              '- STAND.md — сводный отчёт.',
              '- stand/stand.diff — diff новых исходников и отчёта по запросу.', '']
    for mode, report in reports.items():
        if report.get('errors'):
            lines += ['Ограничения ' + mode + ': ' + cell(report['errors']), '']
    if not ordinary:
        lines += ['**Обычный Chrome не передал измерение в отведённое время. Столбец не заполнен; результат не выдумывается.**', '']
    (ROOT.parent / 'STAND.md').write_text('\n'.join(lines), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manual-open', action='store_true')
    args = parser.parse_args()
    config = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))
    timeout = int(config['manual_timeout_seconds'])
    if not 10 <= timeout <= 600:
        raise ValueError('manual_timeout_seconds должен быть от 10 до 600.')
    server = StandServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    checks = {}
    try:
        request = urllib.request.Request(server.origin + server.base + 'collect/chrome', data=b'{}', headers={'Content-Type': 'application/json', 'Origin': 'http://outside.invalid'})
        try:
            urllib.request.urlopen(request, timeout=5)
            raise AssertionError('External Origin was accepted')
        except urllib.error.HTTPError as error:
            assert error.code == 403
        checks['foreign_origin_rejected'] = True
        malformed = urllib.request.Request(server.origin + server.base + 'collect/chrome', data=b'[]', headers={'Content-Type': 'application/json', 'Origin': server.origin})
        try:
            urllib.request.urlopen(malformed, timeout=5)
            raise AssertionError('Malformed report was accepted')
        except urllib.error.HTTPError as error:
            assert error.code == 400
        checks['malformed_report_rejected'] = True
        node, package = runtime_paths()
        result = subprocess.run([str(node), str(ROOT / 'capture.cjs'), str(package), server.origin, server.base,
                                 str(ROOT / 'config.json'), str(server.results / 'stand.png')],
                                capture_output=True, text=True, encoding='utf-8', timeout=240)
        if result.returncode:
            raise RuntimeError(result.stderr)
        checks['playwright'] = json.loads(result.stdout.strip())
        url = server.origin + server.base + 'index.html?mode=chrome'
        print('Обычный Chrome, локальный адрес: ' + url, flush=True)
        if not args.manual_open:
            subprocess.Popen([chrome_path(), url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with server.lock:
                if 'chrome' in server.reports:
                    break
            time.sleep(.2)
        with server.lock:
            checks['ordinary_chrome_report_received'] = 'chrome' in server.reports
            if 'chrome' in server.reports:
                checks['ordinary_webdriver'] = server.reports['chrome']['native']['webdriver']
        write_report(server, checks, args.manual_open)
        (server.results / 'checks.json').write_text(json.dumps(checks, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(checks, ensure_ascii=False, indent=2), flush=True)
        print('Отчёт: ' + str(ROOT.parent / 'STAND.md'), flush=True)
        return 0 if checks['ordinary_chrome_report_received'] else 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == '__main__':
    sys.exit(main())
