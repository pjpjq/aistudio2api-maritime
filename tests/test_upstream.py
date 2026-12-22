import contextlib
import copy
import io
import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/upstream.py'
OLD_BROWSER = '152.0.4-beta.29'
NEW_BROWSER = '158.0.1-beta.41'
NEW_CAMOUFOX = '159.0-beta.43-stealth.1'
BROWSER_URL = 'https://github.com/daijro/camoufox/releases/download/v{0}/camoufox-{0}-lin.x86_64.zip'
DOCKERFILE = '''FROM debian:bookworm-slim
ARG AISTUDIO_VERSION=v0.2.13
ARG AISTUDIO_SHA256=31c5b16e5a2e84e932dcbc13364f04e58b7bd0c6a699cc1465c5d7443d4e6e51
''' + f'ARG CAMOUFOX_URL={BROWSER_URL.format(OLD_BROWSER)}\nARG CAMOUFOX_SHA256={"c" * 64}\n'


class Response(io.BytesIO):
    status = 200


class UpstreamTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.original_cwd = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.original_cwd)
        self.docker = self.root / 'Dockerfile'
        self.docker.write_text(DOCKERFILE)
        self.output = self.root / 'output'
        self.calls = []
        self.browser = OLD_BROWSER
        self.browser_repo = 'daijro/camoufox'
        self.browser_archive = 'zip'
        self.browser_template = 'legacy'
        self.browser_digest = 'sha256:' + 'c' * 64
        self.release = {
            'tag_name': 'v0.2.14', 'draft': False, 'prerelease': False,
            'assets': [{
                'name': 'aistudio2api-v0.2.14-linux-amd64.tar.gz',
                'browser_download_url': 'https://github.com/Mag1cFall/AIStudio2API/releases/download/v0.2.14/aistudio2api-v0.2.14-linux-amd64.tar.gz',
                'digest': 'sha256:' + 'b' * 64,
            }],
        }

    def fetch(self, request, **kwargs):
        url = request if isinstance(request, str) else request.full_url
        headers = {} if isinstance(request, str) else {key.lower(): value for key, value in request.header_items()}
        self.calls.append((url, headers))
        if url == 'https://api.github.com/repos/Mag1cFall/AIStudio2API/releases/latest':
            return Response(json.dumps(self.release).encode())
        if url.startswith('https://raw.githubusercontent.com/Mag1cFall/AIStudio2API/'):
            if self.browser_template == 'current':
                source = (
                    f'const camoufoxRelease = "{self.browser}"\n'
                    f'var camoufoxDownloadBaseURL = "https://github.com/{self.browser_repo}/releases/download"\n'
                    f'asset := fmt.Sprintf("camoufox-%s-%s.{self.browser_archive}", camoufoxRelease, target)\n'
                    'address := fmt.Sprintf("%s/v%s/%s", camoufoxDownloadBaseURL, camoufoxRelease, asset)\n'
                )
            elif self.browser_template in ('helper', 'install_spec'):
                asset = f'fmt.Sprintf("camoufox-%s-%s.{self.browser_archive}", camoufoxRelease, target)'
                installation = f'asset := {asset}\naddress := camoufoxBrowserDownloadURL(target)\n'
                if self.browser_template == 'install_spec':
                    installation = (
                        'return installCamoufoxSpec(ctx, installSpec{\n'
                        f'\tassetName:       {asset},\n'
                        '\taddress:         camoufoxBrowserDownloadURL(target),\n'
                        '})\n'
                    )
                source = (
                    f'const camoufoxRelease = "{self.browser}"\n'
                    f'var camoufoxDownloadBaseURL = "https://github.com/{self.browser_repo}/releases/download"\n'
                ) + installation + (
                    'func camoufoxReleaseTag() string {\n'
                    '\treturn "v" + camoufoxRelease\n}\n'
                    'func camoufoxBrowserDownloadURL(target string) string {\n'
                    f'\treturn fmt.Sprintf("%s/%s/camoufox-%s-%s.{self.browser_archive}", camoufoxDownloadBaseURL, camoufoxReleaseTag(), camoufoxRelease, target)\n'
                    '}\n'
                )
            else:
                source = (
                    f'const camoufoxRelease = "{self.browser}"\n'
                    f'address := fmt.Sprintf("https://github.com/{self.browser_repo}/releases/download/v%s/%s", camoufoxRelease, asset)\n'
                    f'return fmt.Sprintf("camoufox-%s-%s.%s.{self.browser_archive}", camoufoxRelease, platform, architecture), nil'
                )
            return Response(source.encode())
        if url == f'https://api.github.com/repos/{self.browser_repo}/releases/tags/v{self.browser}':
            filename = f'camoufox-{self.browser}-lin.x86_64.{self.browser_archive}'
            browser_url = f'https://github.com/{self.browser_repo}/releases/download/v{self.browser}/{filename}'
            return Response(json.dumps({
                'tag_name': 'v' + self.browser, 'draft': False, 'prerelease': True,
                'assets': [{'name': filename, 'browser_download_url': browser_url, 'digest': self.browser_digest}],
            }).encode())
        raise AssertionError('Unexpected URL: ' + url)

    def command(self, *args):
        self.output.write_text('')
        opener = Mock()
        opener.open.side_effect = self.fetch
        with patch.dict(os.environ, {'GITHUB_OUTPUT': str(self.output), 'GITHUB_TOKEN': 'unit-test-token'}), \
             patch('sys.argv', [str(SCRIPT), *args]), \
             patch('urllib.request.urlopen', side_effect=self.fetch), \
             patch('urllib.request.build_opener', return_value=opener), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                runpy.run_path(str(SCRIPT), run_name='__main__')
            except SystemExit as error:
                if error.code not in (None, 0):
                    raise RuntimeError('upstream command rejected input') from error
        return dict(line.split('=', 1) for line in self.output.read_text().splitlines())

    def test_new_release_updates_only_two_pins(self):
        result = self.command('check')
        expected = DOCKERFILE.replace('ARG AISTUDIO_VERSION=v0.2.13', 'ARG AISTUDIO_VERSION=v0.2.14').replace(
            'ARG AISTUDIO_SHA256=31c5b16e5a2e84e932dcbc13364f04e58b7bd0c6a699cc1465c5d7443d4e6e51',
            'ARG AISTUDIO_SHA256=' + 'b' * 64,
        )
        self.assertEqual(self.docker.read_text(), expected)
        self.assertEqual(result['changed'], 'true')
        self.assertEqual(result['version'], 'v0.2.14')
        self.assertEqual(result['previous_version'], 'v0.2.13')
        for url, headers in self.calls:
            if 'raw.githubusercontent.com' in url:
                self.assertNotIn('authorization', headers)

    def test_same_release_is_noop(self):
        self.release['tag_name'] = 'v0.2.13'
        asset = self.release['assets'][0]
        asset['name'] = asset['name'].replace('v0.2.14', 'v0.2.13')
        asset['browser_download_url'] = asset['browser_download_url'].replace('v0.2.14', 'v0.2.13')
        asset['digest'] = 'sha256:31c5b16e5a2e84e932dcbc13364f04e58b7bd0c6a699cc1465c5d7443d4e6e51'
        self.assertEqual(self.command('check')['changed'], 'false')
        self.assertEqual(self.docker.read_text(), DOCKERFILE)

    def test_invalid_release_fails_without_editing(self):
        original = copy.deepcopy(self.release)
        cases = [
            ('prerelease', True), ('draft', True), ('tag_name', 'v1.0.0;touch /tmp/x'),
            ('assets', []),
        ]
        for field, value in cases:
            with self.subTest(field=field):
                self.release = dict(copy.deepcopy(original), **{field: value})
                with self.assertRaises((RuntimeError, ValueError)):
                    self.command('check')
                self.assertEqual(self.docker.read_text(), DOCKERFILE)

    def test_invalid_asset_fails_without_editing(self):
        original = copy.deepcopy(self.release)
        for field, value in (
            ('digest', None), ('digest', 'sha256:bad'), ('digest', 'a' * 64),
            ('browser_download_url', 'https://attacker.invalid/payload'),
        ):
            with self.subTest(field=field, value=value):
                self.release = copy.deepcopy(original)
                self.release['assets'][0][field] = value
                with self.assertRaises((RuntimeError, ValueError)):
                    self.command('check')
                self.assertEqual(self.docker.read_text(), DOCKERFILE)

    def test_browser_change_fails_closed(self):
        self.browser = '159.0-beta.43-stealth'
        with self.assertRaises((RuntimeError, ValueError)):
            self.command('check')
        self.assertEqual(self.docker.read_text(), DOCKERFILE)

    def test_unknown_browser_archive_fails_before_release_fetch(self):
        for archive in ('tar.gz', 'tar.bz2', 'zip;touch /tmp/x'):
            with self.subTest(archive=archive):
                self.browser_archive = archive
                self.calls.clear()
                with self.assertRaises(RuntimeError):
                    self.command('check')
                self.assertEqual(self.docker.read_text(), DOCKERFILE)
                self.assertEqual(len(self.calls), 2)

    def test_valid_browser_change_updates_url_and_digest(self):
        self.browser = NEW_BROWSER
        self.browser_digest = 'sha256:' + 'd' * 64
        self.assertEqual(self.command('check')['changed'], 'true')
        pins = self.docker.read_text()
        self.assertIn('ARG AISTUDIO_VERSION=v0.2.14\n', pins)
        self.assertIn(f'ARG CAMOUFOX_URL={BROWSER_URL.format(NEW_BROWSER)}\n', pins)
        self.assertIn('ARG CAMOUFOX_SHA256=' + 'd' * 64 + '\n', pins)

    def test_upstream_browser_fork_updates_url_and_digest(self):
        self.browser = '158.0.1-clock.2'
        self.browser_repo = 'Mag1cFall/camoufox'
        self.browser_digest = 'sha256:' + 'd' * 64
        self.assertEqual(self.command('check')['changed'], 'true')
        url = BROWSER_URL.format(self.browser).replace('daijro/camoufox', self.browser_repo)
        self.assertIn(f'ARG CAMOUFOX_URL={url}\n', self.docker.read_text())
        self.assertIn('ARG CAMOUFOX_SHA256=' + 'd' * 64 + '\n', self.docker.read_text())

    def test_v0318_browser_change_uses_tar_zst_asset(self):
        self.browser = NEW_CAMOUFOX
        self.browser_repo = 'Mag1cFall/camoufox'
        self.browser_archive = 'tar.zst'
        self.browser_digest = 'sha256:' + 'd' * 64
        self.release['tag_name'] = 'v0.3.18'
        upstream_asset = self.release['assets'][0]
        upstream_asset['name'] = 'aistudio2api-v0.3.18-linux-amd64.tar.gz'
        upstream_asset['browser_download_url'] = (
            'https://github.com/Mag1cFall/AIStudio2API/releases/download/v0.3.18/'
            'aistudio2api-v0.3.18-linux-amd64.tar.gz'
        )
        upstream_asset['digest'] = 'sha256:' + 'e' * 64

        result = self.command('check')

        self.assertEqual(result['version'], 'v0.3.18')
        pins = self.docker.read_text()
        self.assertIn('ARG AISTUDIO_VERSION=v0.3.18\n', pins)
        self.assertIn('ARG AISTUDIO_SHA256=' + 'e' * 64 + '\n', pins)
        self.assertIn(
            'ARG CAMOUFOX_URL=https://github.com/Mag1cFall/camoufox/releases/download/'
            f'v{NEW_CAMOUFOX}/camoufox-{NEW_CAMOUFOX}-lin.x86_64.tar.zst\n',
            pins,
        )
        self.assertIn('ARG CAMOUFOX_SHA256=' + 'd' * 64 + '\n', pins)

    def test_v0319_browser_change_uses_current_tar_zst_template(self):
        self.browser = '159.0-beta.44-stealth.1'
        self.browser_repo = 'Mag1cFall/camoufox'
        self.browser_archive = 'tar.zst'
        self.browser_template = 'current'
        self.browser_digest = 'sha256:' + 'd' * 64
        self.release['tag_name'] = 'v0.3.19'
        upstream_asset = self.release['assets'][0]
        upstream_asset['name'] = 'aistudio2api-v0.3.19-linux-amd64.tar.gz'
        upstream_asset['browser_download_url'] = (
            'https://github.com/Mag1cFall/AIStudio2API/releases/download/v0.3.19/'
            'aistudio2api-v0.3.19-linux-amd64.tar.gz'
        )
        upstream_asset['digest'] = 'sha256:' + 'e' * 64

        result = self.command('check')

        self.assertEqual(result['version'], 'v0.3.19')
        pins = self.docker.read_text()
        self.assertIn('ARG AISTUDIO_VERSION=v0.3.19\n', pins)
        self.assertIn('ARG AISTUDIO_SHA256=' + 'e' * 64 + '\n', pins)
        self.assertIn(
            'ARG CAMOUFOX_URL=https://github.com/Mag1cFall/camoufox/releases/download/'
            f'v{self.browser}/camoufox-{self.browser}-lin.x86_64.tar.zst\n',
            pins,
        )
        self.assertIn('ARG CAMOUFOX_SHA256=' + 'd' * 64 + '\n', pins)

    def test_browser_change_uses_download_helper(self):
        self.browser = '159.0-beta.44-stealth.2'
        self.browser_repo = 'Mag1cFall/camoufox'
        self.browser_archive = 'tar.zst'
        self.browser_digest = 'sha256:' + 'd' * 64
        for version, template in (('v0.4.0', 'helper'), ('v0.4.2', 'install_spec')):
            with self.subTest(version=version, template=template):
                self.docker.write_text(DOCKERFILE)
                self.browser_template = template
                self.release['tag_name'] = version
                upstream_asset = self.release['assets'][0]
                upstream_asset['name'] = f'aistudio2api-{version}-linux-amd64.tar.gz'
                upstream_asset['browser_download_url'] = (
                    f'https://github.com/Mag1cFall/AIStudio2API/releases/download/{version}/'
                    f'aistudio2api-{version}-linux-amd64.tar.gz'
                )

                result = self.command('check')

                self.assertEqual(result['version'], version)
                self.assertEqual(result['changed'], 'true')
                self.assertIn(f'ARG AISTUDIO_VERSION={version}\n', self.docker.read_text())
                self.assertIn('ARG AISTUDIO_SHA256=' + 'b' * 64 + '\n', self.docker.read_text())
                self.assertIn(
                    'ARG CAMOUFOX_URL=https://github.com/Mag1cFall/camoufox/releases/download/'
                    f'v{self.browser}/camoufox-{self.browser}-lin.x86_64.tar.zst\n',
                    self.docker.read_text(),
                )
                self.assertIn('ARG CAMOUFOX_SHA256=' + 'd' * 64 + '\n', self.docker.read_text())

    def test_helper_template_rejects_untrusted_repository_and_archive(self):
        for template in ('helper', 'install_spec'):
            for repository, archive in (('untrusted/camoufox', 'tar.zst'), ('Mag1cFall/camoufox', 'zip')):
                with self.subTest(template=template, repository=repository, archive=archive):
                    self.browser_template = template
                    self.browser_repo = repository
                    self.browser_archive = archive
                    self.calls.clear()
                    with self.assertRaises(RuntimeError):
                        self.command('check')
                    self.assertEqual(self.docker.read_text(), DOCKERFILE)
                    self.assertEqual(len(self.calls), 2)

    def test_current_template_untrusted_repository_is_rejected_before_fetch(self):
        self.browser_template = 'current'
        self.browser_repo = 'untrusted/camoufox'
        with self.assertRaises(RuntimeError):
            self.command('check')
        self.assertEqual(self.docker.read_text(), DOCKERFILE)
        self.assertEqual(len(self.calls), 2)

    def test_current_template_zip_archive_is_rejected_before_fetch(self):
        self.browser_template = 'current'
        self.browser_archive = 'zip'
        with self.assertRaises(RuntimeError):
            self.command('check')
        self.assertEqual(self.docker.read_text(), DOCKERFILE)
        self.assertEqual(len(self.calls), 2)

    def test_untrusted_browser_repository_is_rejected_before_fetch(self):
        self.browser_repo = 'untrusted/camoufox'
        with self.assertRaises(RuntimeError):
            self.command('check')
        self.assertEqual(self.docker.read_text(), DOCKERFILE)
        self.assertEqual(len(self.calls), 2)

    def test_browser_digest_missing_or_changed_in_place_rejects_all_updates(self):
        for digest in (None, 'sha256:' + 'd' * 64):
            self.browser_digest = digest
            with self.assertRaises(RuntimeError):
                self.command('check')
            self.assertEqual(self.docker.read_text(), DOCKERFILE)

    def test_same_version_changed_digest_is_rejected(self):
        self.release['tag_name'] = 'v0.2.13'
        asset = self.release['assets'][0]
        asset['name'] = asset['name'].replace('v0.2.14', 'v0.2.13')
        asset['browser_download_url'] = asset['browser_download_url'].replace('v0.2.14', 'v0.2.13')
        with self.assertRaises((RuntimeError, ValueError)):
            self.command('check')
        self.assertEqual(self.docker.read_text(), DOCKERFILE)

    def test_downgrade_never_edits_pins(self):
        self.release['tag_name'] = 'v0.2.12'
        asset = self.release['assets'][0]
        asset['name'] = asset['name'].replace('v0.2.14', 'v0.2.12')
        asset['browser_download_url'] = asset['browser_download_url'].replace('v0.2.14', 'v0.2.12')
        with self.assertRaises((RuntimeError, ValueError)):
            self.command('check')
        self.assertEqual(self.docker.read_text(), DOCKERFILE)

if __name__ == '__main__':
    unittest.main()
