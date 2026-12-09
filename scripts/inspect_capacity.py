"""Print only disk usage and browser cache metadata from the production runtime."""

import json

from deploy import AGENT, request


INSPECT = r'''import json, os, re, subprocess
from pathlib import Path


def size_kib(directory):
    output = subprocess.check_output(['du', '-sk', '--', str(directory)], text=True)
    return int(output.split(None, 1)[0])


root = Path('/data/aistudio2api/runtime')
volume = os.statvfs('/data')
result = {
    'total_kib': volume.f_blocks * volume.f_frsize // 1024,
    'available_kib': volume.f_bavail * volume.f_frsize // 1024,
    'data_kib': size_kib('/data'),
    'runtime_kib': size_kib(root),
    'entries': [],
    'active_browser_executables': [],
}
for index, directory in enumerate(sorted(root.iterdir())):
    safe_name = re.fullmatch(r'camoufox(?:-[0-9][0-9a-z.-]*)?|tmp[0-9a-z_]+', directory.name)
    entry = {
        'name': directory.name if safe_name else f'other_{index}',
        'size_kib': size_kib(directory),
        'is_symlink': directory.is_symlink(),
    }
    ini = directory / 'application.ini'
    if directory.is_dir() and not directory.is_symlink() and ini.is_file():
        entry['version'] = next((line.removeprefix('Version=') for line in ini.read_text().splitlines() if line.startswith('Version=')), None)
    result['entries'].append(entry)
active = set()
for directory in Path('/proc').iterdir():
    if not directory.name.isdigit():
        continue
    try:
        executable = os.readlink(directory / 'exe')
    except (FileNotFoundError, PermissionError, ProcessLookupError):
        continue
    if executable.startswith(str(root) + '/') and '/camoufox' in executable:
        active.add(executable)
result['active_browser_executables'] = sorted(active)
print(json.dumps(result))
'''


def main():
    result = request('POST', f'/api/agents/{AGENT}/exec', {'command': ['python3', '-c', INSPECT]})
    if result.get('exitCode') != 0:
        raise SystemExit('Read-only capacity inspection failed; remote stderr suppressed')
    payload = json.loads(result['stdout'])
    print(json.dumps(payload), flush=True)


if __name__ == '__main__':
    main()
