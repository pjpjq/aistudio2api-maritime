import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path


WIN_FONTS_RELEASE = 'fonts-win-v1'
WIN_FONTS_URL = ('https://github.com/Mag1cFall/camoufox/releases/download/'
                 'fonts-win-v1/camoufox-win-fonts-v1.tar.zst')
WIN_FONTS_SHA256 = 'b567a72274a91c42ca3f4ea9385797a83a41b529cc56913d2f01a12edcd2a43f'


def matches(directory, version):
    ini = directory / 'application.ini'
    return (os.access(directory / 'camoufox-bin', os.X_OK) and ini.is_file()
            and f'Version={version}' in ini.read_text().splitlines())


def extract_verified(url, checksum, stage):
    digest = hashlib.sha256()
    stage.mkdir()
    # Keep the archive off disk: the persistent volume only has room for the extracted browser.
    with subprocess.Popen(['curl', '--fail', '--location', '--silent', '--show-error',
                           '--connect-timeout', '15', '--max-time', '480', url], stdout=subprocess.PIPE) as download, \
         subprocess.Popen(['bsdtar', '-xf', '-', '-C', str(stage)], stdin=subprocess.PIPE) as extract:
        try:
            for chunk in iter(lambda: download.stdout.read(1024 * 1024), b''):
                digest.update(chunk)
                if not extract.stdin.closed:
                    try:
                        extract.stdin.write(chunk)
                    except BrokenPipeError:
                        # A stream reader can exit before the ZIP directory/trailer. Hash it anyway.
                        with suppress(BrokenPipeError):
                            extract.stdin.close()
            with suppress(BrokenPipeError):
                extract.stdin.close()
            download_status, extract_status = download.wait(), extract.wait()
            if download_status or extract_status:
                raise RuntimeError('Camoufox download or extraction failed')
        finally:
            for process in (download, extract):
                if process.poll() is None:
                    process.kill()
    if digest.hexdigest() != checksum:
        raise RuntimeError('Camoufox archive SHA-256 mismatch')


def windows_fonts_ready(fonts_dir):
    try:
        groups_data = json.loads((fonts_dir / 'groups.json').read_text())
    except (OSError, ValueError):
        return False
    read_by = groups_data.get('readBy')
    groups = read_by.get('win') if isinstance(read_by, dict) else None
    if not isinstance(groups, list) or not groups or not all(isinstance(group, str) for group in groups):
        return False
    for group in groups:
        directory = fonts_dir / group
        try:
            if not directory.is_dir() or not any(directory.iterdir()):
                return False
        except OSError:
            return False
    return True


def shared_fonts_ready(fonts_root):
    return (windows_fonts_ready(fonts_root)
            and (fonts_root / 'TwemojiMozilla.ttf').is_file())


def link_or_copy_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink() or destination.is_file():
        destination.unlink()
    elif destination.is_dir():
        shutil.rmtree(destination)
    try:
        os.link(source, destination)
    except OSError:
        try:
            shutil.copyfile(source, destination)
        except OSError:
            with suppress(FileNotFoundError):
                destination.unlink()
            raise


def link_windows_fonts(fonts_root, target):
    fonts_dir = target / 'fonts'
    groups_destination = fonts_dir / 'groups.json'
    if groups_destination.is_symlink() or groups_destination.is_file():
        groups_destination.unlink()
    elif groups_destination.is_dir():
        shutil.rmtree(groups_destination)
    for source in sorted(fonts_root.rglob('*')):
        if not source.is_file():
            continue
        relative = source.relative_to(fonts_root)
        if relative == Path('groups.json'):
            continue
        destination = fonts_dir / relative
        if relative == Path('TwemojiMozilla.ttf') and destination.exists():
            continue
        link_or_copy_file(source, destination)
    groups_source = fonts_root / 'groups.json'
    if groups_source.is_file():
        link_or_copy_file(groups_source, groups_destination)
    if not windows_fonts_ready(fonts_dir):
        raise RuntimeError('Camoufox Windows fonts layout mismatch')


def install_windows_fonts(target, runtime_dir):
    if windows_fonts_ready(target / 'fonts'):
        return
    url = os.environ.get('CAMOUFOX_WIN_FONTS_URL', WIN_FONTS_URL)
    checksum = os.environ.get('CAMOUFOX_WIN_FONTS_SHA256', WIN_FONTS_SHA256)
    fonts_root = runtime_dir / 'camoufox-win-fonts' / WIN_FONTS_RELEASE
    if not shared_fonts_ready(fonts_root):
        with tempfile.TemporaryDirectory(dir=runtime_dir) as temporary:
            stage = Path(temporary) / 'fonts'
            extract_verified(url, checksum, stage)
            if not shared_fonts_ready(stage):
                raise RuntimeError('Camoufox Windows fonts archive layout mismatch')
            fonts_root.parent.mkdir(parents=True, exist_ok=True)
            if fonts_root.exists():
                shutil.rmtree(fonts_root)
            try:
                stage.rename(fonts_root)
            except OSError:
                if not shared_fonts_ready(fonts_root):
                    raise
    link_windows_fonts(fonts_root, target)


def main():
    url = os.environ['CAMOUFOX_URL']
    checksum = os.environ['CAMOUFOX_SHA256']
    version = url.split('/')[-2].removeprefix('v')
    legacy = Path.cwd() / 'runtime/camoufox'
    # Upstream replaces its default install directory; never download into the rollback cache.
    target = legacy if matches(legacy, version) else legacy.with_name(f'camoufox-{version}-{checksum}')
    if sys.argv[1:] == ['--path']:
        print(target / 'camoufox-bin')
        return
    if not matches(target, version):
        with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
            stage = Path(temporary) / 'runtime'
            extract_verified(url, checksum, stage)
            (stage / 'camoufox-bin').chmod(0o755)
            if not matches(stage, version):
                raise RuntimeError('Camoufox archive version mismatch')
            install_windows_fonts(stage, target.parent)
            try:
                stage.rename(target)
            except OSError:
                if not matches(target, version):
                    raise
    install_windows_fonts(target, target.parent)


if __name__ == '__main__':
    main()
