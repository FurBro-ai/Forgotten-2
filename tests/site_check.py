import contextlib
import hashlib
import io
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import site_check as check


def run():
    html = '<link href=/audiochat/js/app.abc.js><script src="/audiochat/js/app.abc.js"></script><script src="https://other.invalid/app.js"></script>'
    urls = check.asset_urls(html)
    assert urls == ['https://nekto.me/audiochat/js/app.abc.js']
    assert not check.allowed_url('http://nekto.me/audiochat/')
    assert not check.allowed_url('https://nekto.me.example.com/audiochat/app.js')
    assert not check.allowed_url('https://nekto.me@other.invalid/audiochat/app.js')
    assert not check.allowed_url('https://nekto.me/account/')
    assert not check.allowed_url('https://nekto.me/audiochat/../account/')
    print('PASS: public asset URLs restricted to the requested HTTPS site; duplicates and external references excluded.')
    calls = []
    def fetch(url):
        calls.append(url)
        return html.encode() if url == check.SITE else b'searchCompanyBtn banPopup'
    first = check.collect_public(fetch)
    assert len(calls) == 2 and not first['errors']
    assert first['assets'][urls[0]]['sha256'] == hashlib.sha256(b'searchCompanyBtn banPopup').hexdigest()
    assert check.compare_public(None, first) is None
    assert not any(check.compare_public(first, first).values())
    second = check.collect_public(lambda url: html.encode() if url == check.SITE else b'updated source')
    assert check.compare_public(first, second)['changed'] == urls
    blocked_asset = check.collect_public(lambda url: html.encode() if url == check.SITE else b'<html>Access denied</html>')
    assert blocked_asset['errors'] and not check.compare_public(first, blocked_asset)['changed']
    try:
        check.collect_public(lambda _: b'<html>Access denied</html>')
        raise AssertionError('An error page was treated as a frontend update')
    except ValueError:
        pass
    print('PASS: initial baseline is not called an update, SHA changes are detected, unchanged sources pass, and error HTML cannot masquerade as a new release.')
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'snapshot.json'
        assert check.save_complete(first, path)
        previous = path.read_bytes()
        def failure(url):
            if url == check.SITE:
                return html.encode()
            raise TimeoutError('Offline fixture')
        incomplete = check.collect_public(failure)
        assert incomplete['errors'] and not check.save_complete(incomplete, path)
        assert path.read_bytes() == previous
        for name in ('main.py', 'trial_subscription.py', 'linux_backend.py'):
            (Path(directory) / name).write_text('value = 1\n', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            assert not check.check_offline(Path(directory))
            (Path(directory) / 'main.py').write_text('invalid = (', encoding='utf-8')
            assert check.check_offline(Path(directory))
    print('PASS: incomplete downloads cannot overwrite the known baseline; syntax errors detected without importing or running the project.')
    with patch.object(check, 'collect_public', side_effect=AssertionError('Default check accessed the network')), contextlib.redirect_stdout(io.StringIO()) as output:
        assert check.main([]) == 0
    assert 'Сетевых запросов не было' in output.getvalue()
    print('PASS: default diagnostics are offline and do not launch browsers, execute site scripts, access cookies, or connect Discord.')


if __name__ == '__main__':
    run()
