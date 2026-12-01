from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_ipc


class ChromiumInstallTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.executable = Path(self.directory.name) / 'Chromium with spaces' / 'chrome'

    def create_browser(self):
        self.executable.parent.mkdir(parents=True, exist_ok=True)
        self.executable.write_bytes(b'fixture')
        self.executable.chmod(0o700)

    def test_existing_browser_does_not_install(self):
        self.create_browser()
        with patch.object(browser_ipc, 'chromium_executable', return_value=self.executable), \
                patch.object(browser_ipc.subprocess, 'run') as run:
            self.assertEqual(browser_ipc.ensure_extension_chromium(), str(self.executable))
        run.assert_not_called()

    def test_missing_browser_is_installed_with_current_interpreter(self):
        with patch.object(browser_ipc, 'chromium_executable', return_value=self.executable) as resolve, \
                patch.object(browser_ipc.subprocess, 'run', side_effect=lambda *a, **kw: self.create_browser()) as run:
            self.assertEqual(browser_ipc.ensure_extension_chromium(), str(self.executable))
        run.assert_called_once_with(
            [sys.executable, '-m', 'playwright', 'install', 'chromium', '--no-shell'],
            check=True, timeout=300)
        self.assertEqual(resolve.call_count, 2)

    def test_install_failure_stops_without_selecting_another_browser(self):
        for failure in (subprocess.CalledProcessError(1, ['playwright']),
                        subprocess.TimeoutExpired(['playwright'], 300), OSError('cannot start')):
            with self.subTest(failure=type(failure).__name__), \
                    patch.object(browser_ipc, 'chromium_executable', return_value=self.executable) as resolve, \
                    patch.object(browser_ipc.subprocess, 'run', side_effect=failure) as run:
                with self.assertRaisesRegex(RuntimeError, 'Не удалось установить Chromium'):
                    browser_ipc.ensure_extension_chromium()
                run.assert_called_once()
                resolve.assert_called_once()

    def test_success_exit_without_browser_is_rejected(self):
        with patch.object(browser_ipc, 'chromium_executable', return_value=self.executable), \
                patch.object(browser_ipc.subprocess, 'run'):
            with self.assertRaisesRegex(RuntimeError, 'Chromium не найден'):
                browser_ipc.ensure_extension_chromium()

    def test_directory_is_not_a_browser(self):
        self.executable.mkdir(parents=True)
        with patch.object(browser_ipc, 'chromium_executable', return_value=self.executable), \
                patch.object(browser_ipc.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'Chromium не найден'):
                browser_ipc.ensure_extension_chromium()
        run.assert_called_once()

    def test_linux_checks_executable_permission(self):
        self.create_browser()
        with patch.object(browser_ipc, 'chromium_executable', return_value=self.executable), \
                patch.object(browser_ipc.os, 'name', 'posix'), \
                patch.object(browser_ipc.os, 'access', return_value=False), \
                patch.object(browser_ipc.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'недоступен для запуска'):
                browser_ipc.ensure_extension_chromium()
        run.assert_not_called()

    def test_resolver_uses_the_same_runtime_as_browser_worker(self):
        node = Path(self.directory.name) / 'driver' / 'node'
        package = node.parent / 'package'
        result = Mock(stdout=str(self.executable))
        with patch.object(browser_ipc, 'runtime_paths', return_value=(node, package)), \
                patch.object(browser_ipc.subprocess, 'run', return_value=result) as run:
            self.assertEqual(browser_ipc.chromium_executable(), self.executable)
        self.assertEqual(run.call_args.args[0][0], str(node))
        self.assertEqual(run.call_args.args[0][-1], str(package))
        self.assertTrue(run.call_args.kwargs['check'])
        self.assertEqual(run.call_args.kwargs['timeout'], 30)

    def test_resolver_rejects_empty_or_relative_paths(self):
        for output in ('', 'chrome'):
            with self.subTest(output=output), \
                    patch.object(browser_ipc, 'runtime_paths', return_value=('node', 'package')), \
                    patch.object(browser_ipc.subprocess, 'run', return_value=Mock(stdout=output)):
                with self.assertRaisesRegex(RuntimeError, 'некорректный путь'):
                    browser_ipc.chromium_executable()

    def test_resolver_failure_reports_runtime_problem(self):
        with patch.object(browser_ipc, 'runtime_paths', return_value=('node', 'package')), \
                patch.object(browser_ipc.subprocess, 'run', side_effect=subprocess.TimeoutExpired('node', 30)):
            with self.assertRaisesRegex(RuntimeError, 'runtime Playwright'):
                browser_ipc.chromium_executable()

    def test_main_passes_prepared_browser_to_existing_launchers(self):
        import main
        choices = object()
        with patch.object(browser_ipc, 'ensure_extension_chromium', return_value=str(self.executable)), \
                patch.object(main, 'playwright_chrome_choices', return_value=choices) as launchers:
            self.assertIs(main.extension_chromium_choices(2, count=6), choices)
        launchers.assert_called_once_with(
            2, executable=str(self.executable), prefix='sounddlib-chromium', label='Chromium', count=6)


if __name__ == '__main__':
    unittest.main(verbosity=2)
