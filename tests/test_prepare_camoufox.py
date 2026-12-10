import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import prepare_camoufox as prepare


@contextmanager
def chdir(directory):
    previous = os.getcwd()
    os.chdir(directory)
    try:
        yield
    finally:
        os.chdir(previous)


def write_font_tree(root):
    root.mkdir(parents=True, exist_ok=True)
    groups = ['LMW', 'LW', 'MW', 'W']
    (root / 'groups.json').write_text(json.dumps({'groups': groups, 'readBy': {'win': groups}}))
    (root / 'TwemojiMozilla.ttf').write_text('emoji')
    for group in groups:
        (root / group).mkdir()
        (root / group / f'{group}.ttf').write_text('font')


def write_browser(root, version):
    root.mkdir(parents=True, exist_ok=True)
    executable = root / 'camoufox-bin'
    executable.write_text('browser')
    executable.chmod(0o755)
    (root / 'application.ini').write_text(f'[App]\nVersion={version}\n')


class PrepareCamoufoxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_windows_fonts_ready_requires_nonempty_win_groups(self):
        fonts = self.root / 'fonts'
        fonts.mkdir()
        self.assertFalse(prepare.windows_fonts_ready(fonts))
        (fonts / 'groups.json').write_text(json.dumps({'readBy': {'win': []}}))
        self.assertFalse(prepare.windows_fonts_ready(fonts))
        (fonts / 'groups.json').write_text(json.dumps({'readBy': {'win': {'win11': []}}}))
        self.assertFalse(prepare.windows_fonts_ready(fonts))
        (fonts / 'groups.json').write_text(json.dumps({'readBy': {'win': ['win11']}}))
        self.assertFalse(prepare.windows_fonts_ready(fonts))
        (fonts / 'win11').mkdir()
        self.assertFalse(prepare.windows_fonts_ready(fonts))
        (fonts / 'win11' / 'SegoeUI.ttf').write_text('font')
        self.assertTrue(prepare.windows_fonts_ready(fonts))

    def test_shared_fonts_also_require_twemoji(self):
        shared = self.root / 'shared'
        write_font_tree(shared)
        self.assertTrue(prepare.shared_fonts_ready(shared))
        (shared / 'TwemojiMozilla.ttf').unlink()
        self.assertFalse(prepare.shared_fonts_ready(shared))

    def test_link_windows_fonts_populates_browser_layout(self):
        shared = self.root / 'shared'
        target = self.root / 'browser'
        write_font_tree(shared)
        (target / 'fonts').mkdir(parents=True)
        (target / 'fonts' / 'TwemojiMozilla.ttf').write_text('browser-emoji')

        prepare.link_windows_fonts(shared, target)

        fonts = target / 'fonts'
        self.assertEqual((fonts / 'groups.json').read_text(), (shared / 'groups.json').read_text())
        self.assertEqual((fonts / 'TwemojiMozilla.ttf').read_text(), 'browser-emoji')
        self.assertEqual((fonts / 'LMW' / 'LMW.ttf').read_text(), 'font')
        self.assertTrue(prepare.windows_fonts_ready(fonts))

    def test_link_windows_fonts_writes_groups_last(self):
        shared = self.root / 'shared'
        target = self.root / 'browser'
        write_font_tree(shared)
        target.mkdir()
        original = prepare.link_or_copy_file
        copies = []

        def record_copy(source, destination):
            copies.append(destination.relative_to(target / 'fonts'))
            original(source, destination)

        with patch.object(prepare, 'link_or_copy_file', side_effect=record_copy):
            prepare.link_windows_fonts(shared, target)

        self.assertEqual(copies[-1], Path('groups.json'))
        self.assertNotIn(Path('groups.json'), copies[:-1])

    def test_install_windows_fonts_extracts_once_and_reuses_shared_cache(self):
        runtime = self.root / 'runtime'
        target = runtime / 'camoufox-test'
        runtime.mkdir()
        target.mkdir()
        calls = []

        def extract(url, checksum, stage):
            calls.append((url, checksum))
            write_font_tree(stage)

        env = {'CAMOUFOX_WIN_FONTS_URL': 'fonts-url', 'CAMOUFOX_WIN_FONTS_SHA256': 'f' * 64}
        with patch.dict(os.environ, env), patch.object(prepare, 'extract_verified', side_effect=extract):
            prepare.install_windows_fonts(target, runtime)
            shutil.rmtree(target / 'fonts')
            prepare.install_windows_fonts(target, runtime)

        self.assertEqual(calls, [('fonts-url', 'f' * 64)])
        self.assertTrue(prepare.shared_fonts_ready(runtime / 'camoufox-win-fonts' / prepare.WIN_FONTS_RELEASE))
        self.assertTrue(prepare.windows_fonts_ready(target / 'fonts'))

    def test_main_backfills_fonts_for_matching_browser_cache(self):
        version = '159.0-beta.44-stealth.1'
        checksum = 'a' * 64
        browser_url = f'https://example.invalid/v{version}/camoufox.tar.zst'
        runtime = self.root / 'runtime'
        target = runtime / f'camoufox-{version}-{checksum}'
        write_browser(target, version)
        calls = []

        def extract(url, actual_checksum, stage):
            calls.append(url)
            write_font_tree(stage)

        env = {
            'CAMOUFOX_URL': browser_url,
            'CAMOUFOX_SHA256': checksum,
            'CAMOUFOX_WIN_FONTS_URL': 'fonts-url',
            'CAMOUFOX_WIN_FONTS_SHA256': 'f' * 64,
        }
        with chdir(self.root), patch.dict(os.environ, env), \
             patch.object(prepare, 'extract_verified', side_effect=extract):
            prepare.main()

        self.assertEqual(calls, ['fonts-url'])
        self.assertTrue(prepare.windows_fonts_ready(target / 'fonts'))

    def test_new_browser_is_staged_with_fonts_before_rename(self):
        version = '1.0'
        checksum = 'a' * 64
        browser_url = f'https://example.invalid/v{version}/camoufox.tar.zst'
        (self.root / 'runtime').mkdir()
        calls = []

        def extract(url, actual_checksum, stage):
            calls.append(url)
            if url == browser_url:
                write_browser(stage, version)
                (stage / 'camoufox-bin').chmod(0o644)
            else:
                write_font_tree(stage)

        env = {
            'CAMOUFOX_URL': browser_url,
            'CAMOUFOX_SHA256': checksum,
            'CAMOUFOX_WIN_FONTS_URL': 'fonts-url',
            'CAMOUFOX_WIN_FONTS_SHA256': 'f' * 64,
        }
        with chdir(self.root), patch.dict(os.environ, env), \
             patch.object(prepare, 'extract_verified', side_effect=extract):
            prepare.main()

        target = self.root / 'runtime' / f'camoufox-{version}-{checksum}'
        self.assertEqual(calls, [browser_url, 'fonts-url'])
        self.assertTrue(prepare.matches(target, version))
        self.assertTrue(prepare.windows_fonts_ready(target / 'fonts'))

    def test_path_mode_does_not_prepare_fonts(self):
        version = '1.0'
        checksum = 'a' * 64
        env = {
            'CAMOUFOX_URL': f'https://example.invalid/v{version}/camoufox.tar.zst',
            'CAMOUFOX_SHA256': checksum,
        }
        expected = self.root.resolve() / 'runtime' / f'camoufox-{version}-{checksum}' / 'camoufox-bin'
        with chdir(self.root), patch.dict(os.environ, env), \
             patch.object(prepare.sys, 'argv', ['prepare_camoufox.py', '--path']), \
             patch.object(prepare, 'extract_verified') as extract, \
             redirect_stdout(io.StringIO()) as output:
            prepare.main()

        self.assertEqual(output.getvalue(), str(expected) + '\n')
        extract.assert_not_called()
        self.assertFalse((self.root / 'runtime' / 'camoufox-win-fonts').exists())


if __name__ == '__main__':
    unittest.main()
