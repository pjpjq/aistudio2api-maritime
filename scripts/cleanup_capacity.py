"""Remove one verified obsolete browser cache while retaining the live rollback cache."""

import json

from deploy import AGENT, TERMINAL, history, request


CLEANUP = r'''import json, os, re, shlex, shutil
from pathlib import Path


def abort(reason):
    print(json.dumps({'failure': reason}), flush=True)
    raise SystemExit(1)


def matches(directory, version):
    ini = directory / 'application.ini'
    return (os.access(directory / 'camoufox-bin', os.X_OK) and ini.is_file()
            and f'Version={version}' in ini.read_text().splitlines())


def verify_app(directory, current):
    if os.readlink(directory / 'ns/pid') != os.readlink('/proc/self/ns/pid'):
        abort('The running app is outside the inspected PID namespace')
    if directory.joinpath('cmdline').read_bytes().split(b'\0')[0] != b'/app/aistudio2api':
        abort('The verified app process changed before cleanup')
    environment = dict(item.decode().split('=', 1) for item in directory.joinpath('environ').read_bytes().split(b'\0') if b'=' in item)
    expected_url = 'https://github.com/Mag1cFall/camoufox/releases/download/v158.0.1-clock.2/camoufox-158.0.1-clock.2-lin.x86_64.zip'
    if (environment.get('CAMOUFOX_PATH') != str(current / 'camoufox-bin')
            or environment.get('CAMOUFOX_URL') != expected_url):
        abort('The running app does not use the retained clock.2 pin and cache')


root = Path('/data/aistudio2api/runtime')
target = Path('/data/aistudio2api/runtime/camoufox-158.0.1-beta.41-3f2eb1d0451fa58e45e43e55f5e6181565069791ae60c0574f0ceb1f01341c33')
current = Path('/data/aistudio2api/runtime/camoufox-158.0.1-clock.2-950f305a0750083505752c3d0b5d78f93f83b04908a38dc740087f4610161f29')
if root.resolve() != root or target.resolve() != target or target.parent != root:
    abort('Cache path resolution does not match the absolute allowlist')
if target.is_symlink() or current.is_symlink() or not matches(current, '158.0.1-clock.2'):
    abort('The live rollback cache is not verified')
if target.exists() and (not target.is_dir() or not matches(target, '158.0.1-beta.41')):
    abort('Obsolete cache version or executable verification failed')
original_stat = target.lstat() if target.exists() else None
for line in Path('/proc/self/mountinfo').read_text().splitlines():
    mount = Path(re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), line.split()[4]))
    if mount == target or target in mount.parents:
        abort('The obsolete cache contains a mount or bind mount')
apps = []
for directory in Path('/proc').iterdir():
    if not directory.name.isdigit() or int(directory.name) == os.getpid():
        continue
    try:
        command = directory.joinpath('cmdline').read_bytes().split(b'\0')
        process_environment = directory.joinpath('environ').read_bytes().split(b'\0')
        for variable in process_environment:
            if variable.startswith(b'CAMOUFOX_PATH='):
                reference = variable.split(b'=', 1)[1].decode()
                if reference == str(target) or reference.startswith(str(target) + '/'):
                    abort('The obsolete cache is referenced by a process environment')
        if command[0] == b'/app/aistudio2api':
            verify_app(directory, current)
            apps.append(directory)
        arguments = [argument.decode() for argument in command if argument]
        if arguments and Path(arguments[0]).name in {'sh', 'bash', 'dash', 'zsh'} and '-c' in arguments:
            arguments.extend(shlex.split(arguments[arguments.index('-c') + 1]))
        if any(argument.rsplit('/', 1)[-1] == 'prepare_camoufox.py' for argument in arguments):
            abort('A browser download or extraction is in progress')
        for argument in arguments:
            reference = argument.split('=', 1)[-1] if argument.startswith('-') else argument
            if reference == str(target) or reference.startswith(str(target) + '/'):
                abort('The obsolete cache is referenced by a process command')
        links = [directory / 'exe', directory / 'cwd', *directory.joinpath('fd').iterdir()]
        for link in links:
            try:
                reference = os.readlink(link)
            except FileNotFoundError:
                continue
            if reference == str(target) or reference.startswith(str(target) + '/'):
                abort('The obsolete cache is referenced by a live process')
        if str(target) in directory.joinpath('maps').read_text():
            abort('The obsolete cache has a live memory mapping')
    except (FileNotFoundError, ProcessLookupError):
        continue
    except PermissionError:
        abort('Unable to verify all process references')
if len(apps) != 1:
    abort('Expected exactly one running AIStudio2API process')
before = os.statvfs('/data')
before_kib = before.f_bavail * before.f_frsize // 1024
if original_stat is not None:
    verify_app(apps[0], current)
    if not matches(current, '158.0.1-clock.2'):
        abort('The live rollback cache changed before cleanup')
    if not shutil.rmtree.avoids_symlink_attacks:
        abort('The runtime lacks descriptor-based safe directory deletion')
    anchor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        final_stat = os.stat(target.name, dir_fd=anchor, follow_symlinks=False)
        if (final_stat.st_dev, final_stat.st_ino) != (original_stat.st_dev, original_stat.st_ino):
            abort('The obsolete cache inode changed before cleanup')
        print(json.dumps({'validated_cleanup_target': str(target), 'retained_rollback_cache': str(current), 'available_before_kib': before_kib}), flush=True)
        shutil.rmtree(target.name, dir_fd=anchor)
    finally:
        os.close(anchor)
after = os.statvfs('/data')
after_kib = after.f_bavail * after.f_frsize // 1024
if not matches(current, '158.0.1-clock.2'):
    abort('Retained rollback cache verification failed after cleanup')
print(json.dumps({'removed': not target.exists(), 'available_after_kib': after_kib, 'retained_rollback_cache_verified': True}), flush=True)
if after_kib < 1376580:
    abort('Capacity remains insufficient for the validated candidate')
'''


def main():
    if any(deployment['status'] not in TERMINAL for deployment in history()):
        raise SystemExit('An in-flight deployment prevents cache cleanup')
    result = request('POST', f'/api/agents/{AGENT}/exec', {'command': ['python3', '-c', CLEANUP]})
    for line in result.get('stdout', '').splitlines():
        print(json.dumps(json.loads(line)), flush=True)
    if result.get('exitCode') != 0:
        raise SystemExit('Guarded cache cleanup failed; remote stderr suppressed')


if __name__ == '__main__':
    main()
