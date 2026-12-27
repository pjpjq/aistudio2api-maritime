import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

from scripts import deploy


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for name, filename in (('BASELINE', 'baseline.json'), ('STARTED', 'started')):
            patched = patch.object(deploy, name, Path(self.temp.name) / filename)
            patched.start()
            self.addCleanup(patched.stop)
        self.before = {'version': 'v0.2.13', 'ready': True, 'settings': {'proxy_key_sha256': 'hash'}, 'probes': []}
        self.after = dict(self.before, version='v0.2.14')

    def test_remote_probe_is_valid_python(self):
        compile('EXPECTED="v0.2.13"\nMODEL=None\nPUBLIC="https://api.maritime.sh/a/test"\n' + deploy.PROBE, '<remote>', 'exec')

    def test_remote_probe_classifies_keepalive_error_body_as_http(self):
        proc = Path(self.temp.name) / 'proc'
        pid = proc / '123'
        pid.mkdir(parents=True)
        (pid / 'cmdline').write_bytes(b'/app/aistudio2api\0--open-ui=false\0')
        (pid / 'environ').write_bytes(b'PROXY_API_KEY=secret-key\0')
        cases = (
            (b'\n\n{"error":{"code":"rate_limit_exceeded","type":"requests","message":"All accounts cooling. Please try again in 55673s."}}',
             {'failure': 'http', 'http': 429, 'retry_after': 55673}),
            (b'\n{"error":{"code":"account_unavailable","type":"server_error","message":"sensitive@example.com"}}',
             {'failure': 'http', 'http': 503, 'retry_after': None}),
            (b'\n{"error":{"code":"upstream_error","type":"server_error","message":"upstream failed"}}',
             {'failure': 'http', 'http': 502, 'retry_after': None}),
        )
        orig_path = Path
        for raw, expected in cases:
            with self.subTest(expected=expected):
                response = io.BytesIO(raw)
                with patch('pathlib.Path', side_effect=lambda arg, *rest: proc if arg == '/proc' and not rest else orig_path(arg, *rest)), \
                     patch('urllib.request.urlopen', return_value=response), \
                     redirect_stdout(io.StringIO()) as output:
                    with self.assertRaises(SystemExit) as exited:
                        exec('EXPECTED="v0.4.2"\nMODEL="gemini-flash-lite-latest"\nPUBLIC="https://api.maritime.sh/a/test"\n' + deploy.PROBE, {})
                self.assertEqual(exited.exception.code, 1)
                self.assertEqual(json.loads(output.getvalue()), expected)
                self.assertNotIn('sensitive@example.com', output.getvalue())

    @patch.object(deploy, 'request')
    def test_capacity_checks_measured_size_plus_headroom(self, request):
        version = '159.0-beta.43-stealth.1'
        browser = f'/data/aistudio2api/runtime/camoufox-{version}-' + 'a' * 64 + '/camoufox-bin'
        required = 200000 + deploy.CAPACITY_HEADROOM_KIB
        request.return_value = {'exitCode': 0, 'stdout': json.dumps({'available_kib': required - 1})}
        with self.assertRaisesRegex(RuntimeError, 'Insufficient Maritime /data.*main not modified'):
            deploy.check_browser_capacity(browser, '200000')
        self.assertFalse(deploy.STARTED.exists())
        request.assert_called_once_with('POST', f'/api/agents/{deploy.AGENT}/exec', {
            'command': ['python3', '-c', deploy.CAPACITY, browser, version],
        })
        for result in ({'available_kib': required}, {'cached': True}):
            request.return_value = {'exitCode': 0, 'stdout': json.dumps(result)}
            with redirect_stdout(io.StringIO()):
                deploy.check_browser_capacity(browser, '200000')

    @patch.object(deploy, 'request')
    def test_capacity_rejects_invalid_inputs_and_exec_results(self, request):
        browser = '/data/aistudio2api/runtime/camoufox-158.0.1-beta.41-' + 'a' * 64 + '/camoufox-bin'
        for path, size in ((browser + '\nfoo=bar', '1'), (browser, '0'), (browser, '200 KiB')):
            with self.subTest(path=path, size=size), self.assertRaisesRegex(ValueError, 'Invalid Camoufox'):
                deploy.check_browser_capacity(path, size)
        request.assert_not_called()
        for result in ({'exitCode': 1, 'stdout': '{"cached":true}', 'stderr': 'sensitive'},
                       {'stdout': '{"cached":true}'}, {'exitCode': 0, 'stdout': '{"available_kib":true}'}):
            with self.subTest(result=result), self.assertRaisesRegex(RuntimeError, '^Unable to verify Camoufox capacity on Maritime /data$'):
                request.return_value = result
                deploy.check_browser_capacity(browser, '1')

    def test_remote_capacity_recognizes_exact_executable_cache(self):
        root = Path(self.temp.name)
        browser = root / 'camoufox-158.0.1-beta.41-hash' / 'camoufox-bin'
        for name, version, mode, cached in (('camoufox', '158.0.1-beta.41', 0o755, True),
                                            (browser.parent.name, '158.0.1-beta.41', 0o644, False),
                                            (browser.parent.name, '158.0.1-beta.40', 0o755, False),
                                            (browser.parent.name, '158.0.1-beta.41', 0o755, True)):
            with self.subTest(name=name, version=version, mode=mode), tempfile.TemporaryDirectory(dir=root) as tmp:
                cache = Path(tmp) / name
                cache.mkdir()
                executable = cache / browser.name
                executable.touch()
                executable.chmod(mode)
                (cache / 'application.ini').write_text(f'[App]\nVersion={version}\n')
                fs = SimpleNamespace(f_bavail=3, f_frsize=4096)
                with patch('sys.argv', ['-c', str(Path(tmp) / browser.parent.name / browser.name), '158.0.1-beta.41']), \
                     patch.object(deploy.os, 'statvfs', return_value=fs) as statvfs, redirect_stdout(io.StringIO()) as output:
                    exec(deploy.CAPACITY, {})
                self.assertEqual(json.loads(output.getvalue()), {'cached': True} if cached else {'available_kib': 12})
                if cached:
                    statvfs.assert_not_called()
                else:
                    statvfs.assert_called_once_with('/data')

    @patch.object(deploy, 'request')
    def test_failed_exec_does_not_log_secrets(self, request):
        request.return_value = {'exitCode': 1, 'stderr': 'secret-runtime-key', 'stdout': '{"failure":"secret"}'}
        with self.assertRaisesRegex(RuntimeError, '^runtime: exec$'):
            deploy.probe('v0.2.13')

    @patch.object(deploy.time, 'sleep')
    @patch.object(deploy, 'remote_probe')
    def test_short_quota_and_service_errors_retry_within_bound(self, check, sleep):
        flash, hydrogen = deploy.MODELS
        flash_ok = {'model': flash, 'status': 'completed', 'marker': True}
        hydrogen_ok = dict(flash_ok, model=hydrogen)
        check.side_effect = [self.before, deploy.ProbeFailure(flash, {'failure': 'http', 'http': 429, 'retry_after': 8}),
                             deploy.ProbeFailure(flash, {'failure': 'http', 'http': 503}), flash_ok, hydrogen_ok]
        self.assertEqual(deploy.probe('v0.2.13')['probes'], [flash_ok, hydrogen_ok])
        self.assertEqual(sleep.call_args_list, [call(8), call(15)])

    @patch.dict(deploy.os.environ, {'MARITIME_FLASH_ONLY': 'true'})
    @patch.object(deploy, 'remote_probe')
    def test_manual_flash_only_still_checks_runtime_and_flash(self, check):
        flash = 'gemini-flash-lite-latest'
        flash_ok = {'model': flash, 'status': 'completed', 'marker': True}
        check.side_effect = [self.after, flash_ok]
        self.assertEqual(deploy.probe('v0.2.14')['probes'], [flash_ok])
        self.assertEqual(check.call_args_list, [call('v0.2.14'), call('v0.2.14', flash)])

    @patch.dict(deploy.os.environ, {'MARITIME_HYDROGEN_ONLY': 'true'})
    @patch.object(deploy, 'remote_probe')
    def test_manual_hydrogen_only_still_checks_runtime_and_hydrogen(self, check):
        hydrogen = 'gemini-4-hydrogen'
        hydrogen_ok = {'model': hydrogen, 'status': 'completed', 'marker': True}
        check.side_effect = [self.after, hydrogen_ok]
        self.assertEqual(deploy.probe('v0.2.14')['probes'], [hydrogen_ok])
        self.assertEqual(check.call_args_list, [call('v0.2.14'), call('v0.2.14', hydrogen)])

    @patch.dict(deploy.os.environ, {'MARITIME_FLASH_ONLY': 'true', 'MARITIME_HYDROGEN_ONLY': 'true'})
    @patch.object(deploy, 'remote_probe')
    def test_flash_only_and_hydrogen_only_cannot_both_be_enabled(self, check):
        with self.assertRaisesRegex(ValueError, 'cannot both be enabled'):
            deploy.probe('v0.2.14')
        check.assert_not_called()

    @patch.object(deploy.time, 'sleep')
    @patch.object(deploy, 'remote_probe')
    def test_initial_invalid_response_retries_once_but_never_passes_as_a_marker(self, check, sleep):
        flash, hydrogen = deploy.MODELS
        flash_ok = {'model': flash, 'status': 'completed', 'marker': True}
        hydrogen_ok = dict(flash_ok, model=hydrogen)
        invalid = deploy.ProbeFailure(flash, {'failure': 'invalid_response'})
        for again in (flash_ok, invalid):
            with self.subTest(second=again):
                sleep.reset_mock()
                check.reset_mock()
                check.side_effect = [dict(self.before, probes=[]), invalid, again, hydrogen_ok]
                if again is invalid:
                    with self.assertRaisesRegex(RuntimeError, 'gemini-flash-lite-latest: invalid_response'):
                        deploy.probe('v0.2.13')
                else:
                    self.assertEqual(deploy.probe('v0.2.13')['probes'], [flash_ok, hydrogen_ok])
                sleep.assert_called_once_with(5)
                self.assertEqual(check.call_args_list,
                                 [call('v0.2.13'), call('v0.2.13', flash), call('v0.2.13', flash), call('v0.2.13', hydrogen)])

    @patch.object(deploy.time, 'sleep')
    @patch.object(deploy, 'remote_probe')
    def test_long_quota_and_marker_failure_still_reject_both_models(self, check, sleep):
        flash, hydrogen = deploy.MODELS
        check.side_effect = [self.before, deploy.ProbeFailure(flash, {'failure': 'http', 'http': 429, 'retry_after': 66000}),
                             deploy.ProbeFailure(hydrogen, {'failure': 'marker'})]
        with self.assertRaisesRegex(RuntimeError, 'gemini-flash-lite-latest: http.*429.*gemini-4-hydrogen: marker'):
            deploy.probe('v0.2.13')
        sleep.assert_not_called()
        self.assertEqual(check.call_args_list, [call('v0.2.13'), call('v0.2.13', flash), call('v0.2.13', hydrogen)])

    @patch.object(deploy, 'history')
    def test_wait_rejects_failure(self, history):
        history.return_value = [{'id': 'candidate', 'status': 'failed'}]
        with self.assertRaisesRegex(RuntimeError, 'failed'):
            deploy.wait_deployment('candidate')

    @patch.object(deploy.time, 'sleep')
    @patch.object(deploy, 'history')
    def test_wait_matches_exact_deployment(self, history, sleep):
        history.side_effect = [
            [{'id': 'other', 'status': 'success'}, {'id': 'candidate', 'status': 'building'}],
            [{'id': 'candidate', 'status': 'success'}],
        ]
        deploy.wait_deployment('candidate')
        sleep.assert_called_once_with(15)

    @patch.object(deploy, 'wait_deployment')
    @patch.object(deploy, 'request', return_value={'id': 'candidate'})
    @patch.object(deploy, 'probe')
    def test_deploy_preserves_baseline_and_configuration(self, probe, request, wait):
        probe.side_effect = [self.before, self.after, self.after]
        deploy.deploy('v0.2.14', 'v0.2.13')
        self.assertEqual(json.loads(deploy.BASELINE.read_text()), self.before)
        self.assertTrue(deploy.STARTED.exists())
        self.assertEqual(request.call_args.args[2]['branch'], 'main')
        self.assertEqual(probe.call_args_list[0], call('v0.2.13', inference=True))

    @patch.object(deploy, 'wait_deployment')
    @patch.object(deploy, 'request', return_value={'id': 'candidate'})
    @patch.object(deploy, 'probe')
    def test_manual_release_skips_only_old_inference(self, probe, request, wait):
        probe.side_effect = [self.before, self.after, self.after]
        deploy.deploy('v0.2.14', 'v0.2.13', skip_baseline_inference=True)
        self.assertEqual(probe.call_args_list, [call('v0.2.13', inference=False),
                                               call('v0.2.14', inference=False), call('v0.2.14')])
        self.assertEqual(json.loads(deploy.BASELINE.read_text()), self.before)

    @patch.object(deploy, 'wait_deployment')
    @patch.object(deploy, 'request', side_effect=RuntimeError('network failure'))
    @patch.object(deploy, 'probe')
    def test_ambiguous_post_is_marked_and_not_retried(self, probe, request, wait):
        probe.return_value = self.before
        with self.assertRaisesRegex(RuntimeError, 'network failure'):
            deploy.deploy('v0.2.14', 'v0.2.13')
        self.assertTrue(deploy.STARTED.exists())
        request.assert_called_once()

    @patch.object(deploy, 'wait_deployment')
    @patch.object(deploy, 'request', return_value={'id': 'rollback'})
    @patch.object(deploy, 'probe')
    def test_rollback_does_not_require_healthy_candidate(self, probe, request, wait):
        deploy.BASELINE.write_text(json.dumps(self.before))
        probe.return_value = self.before
        deploy.deploy('v0.2.13', 'v0.2.14', rollback=True)
        self.assertEqual(probe.call_count, 2)
        self.assertEqual(probe.call_args.args, ('v0.2.13',))

    @patch.object(deploy, 'wait_deployment')
    @patch.object(deploy, 'request', return_value={'id': 'candidate'})
    @patch.object(deploy, 'probe')
    def test_capture_and_reuse_baseline_avoid_duplicate_old_probe(self, probe, request, wait):
        probe.side_effect = [self.before, self.after, self.after]
        deploy.capture_baseline('v0.2.13')
        self.assertEqual(json.loads(deploy.BASELINE.read_text()), self.before)
        self.assertFalse(deploy.STARTED.exists())
        deploy.deploy('v0.2.14', 'v0.2.13', reuse_baseline=True)
        self.assertTrue(deploy.STARTED.exists())
        self.assertEqual(probe.call_args_list, [call('v0.2.13', inference=True),
                                                call('v0.2.14', inference=False), call('v0.2.14')])

    @patch.object(deploy, 'wait_deployment')
    @patch.object(deploy, 'request', return_value={'id': 'candidate'})
    @patch.object(deploy, 'probe')
    def test_configuration_change_fails_acceptance(self, probe, request, wait):
        probe.side_effect = [self.before, self.after, dict(self.after, settings={'proxy_key_sha256': 'changed'})]
        with self.assertRaisesRegex(RuntimeError, 'configuration changed'):
            deploy.deploy('v0.2.14', 'v0.2.13')


if __name__ == '__main__':
    unittest.main()
