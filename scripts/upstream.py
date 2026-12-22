"""Pin verified stable releases; fail closed rather than guess a new release format."""

import argparse
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path


OFFICIAL = 'Mag1cFall/AIStudio2API'
BROWSER_REPOS = {'daijro/camoufox', 'Mag1cFall/camoufox'}
BROWSER_VERSION = r'[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:-[a-z]+\.[0-9]+)*'
VERSION = r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'


def version_tuple(value):
    match = re.fullmatch(VERSION, str(value))
    if not match:
        raise RuntimeError('invalid stable release version')
    return tuple(map(int, match.groups()))


def fetch(url):
    headers = {'User-Agent': 'maritime-upstream-sync'}
    token = os.environ.get('GITHUB_TOKEN', '').strip()
    if url.startswith('https://api.github.com/') and token:
        headers['Authorization'] = 'Bearer ' + token
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f'upstream metadata HTTP {error.code}: {url}') from None
    except (urllib.error.URLError, TimeoutError):
        raise RuntimeError('upstream metadata network failure') from None
    if len(raw) > 2 * 1024 * 1024:
        raise RuntimeError('upstream metadata exceeds size limit')
    return raw.decode('utf-8')


def emit(values):
    values = {key: str(value).lower() if isinstance(value, bool) else str(value) for key, value in values.items()}
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            for key, value in values.items():
                output.write(f'{key}={value}\n')
    print(json.dumps(values))


def asset(release, repo, tag, filename):
    assets = release.get('assets')
    if not isinstance(assets, list):
        raise RuntimeError('invalid release assets')
    matches = [item for item in assets if isinstance(item, dict) and item.get('name') == filename]
    url = f'https://github.com/{repo}/releases/download/{tag}/{filename}'
    if len(matches) != 1 or matches[0].get('browser_download_url') != url:
        raise RuntimeError('missing or untrusted Linux amd64 release asset')
    digest = matches[0].get('digest')
    if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise RuntimeError('missing or invalid official asset SHA-256 digest')
    return url, digest.removeprefix('sha256:')


def check():
    dockerfile = Path('Dockerfile')
    source = dockerfile.read_text()
    pins = {}
    for name in ('AISTUDIO_VERSION', 'AISTUDIO_SHA256', 'CAMOUFOX_URL', 'CAMOUFOX_SHA256'):
        lines = re.findall(rf'(?m)^ARG {name}=(.*)$', source)
        if len(lines) != 1:
            raise RuntimeError('Dockerfile must have exactly one version/checksum pin')
        pins[name] = lines[0]
    previous = pins['AISTUDIO_VERSION']
    version_tuple(previous)
    if not all(re.fullmatch(r'[0-9a-f]{64}', pins[name]) for name in ('AISTUDIO_SHA256', 'CAMOUFOX_SHA256')):
        raise RuntimeError('invalid current SHA-256 pin')
    release = json.loads(fetch(f'https://api.github.com/repos/{OFFICIAL}/releases/latest'))
    if not isinstance(release, dict) or release.get('draft') is not False or release.get('prerelease') is not False:
        raise RuntimeError('latest release must be stable and published')
    version = release.get('tag_name')
    if version_tuple(version) < version_tuple(previous):
        raise RuntimeError('refusing upstream version downgrade')
    _, checksum = asset(release, OFFICIAL, version, f'aistudio2api-{version}-linux-amd64.tar.gz')
    changed = version != previous
    if not changed and checksum != pins['AISTUDIO_SHA256']:
        raise RuntimeError('same-version asset changed; manual review required')
    if changed:
        upstream_source = fetch(f'https://raw.githubusercontent.com/{OFFICIAL}/{version}/internal/camoufoxnative/download.go')
        required = re.findall(r'(?m)^const camoufoxRelease = "([^"]+)"$', upstream_source)
        legacy_repos = re.findall(r'"https://github\.com/([^"]+)/releases/download/v%s/%s"', upstream_source)
        legacy_archives = re.findall(r'(?m)^\s*return fmt\.Sprintf\("camoufox-%s-%s\.%s\.(zip|tar\.zst)",\s*camoufoxRelease,\s*platform,\s*architecture\), nil$', upstream_source)
        current_repos = re.findall(r'(?m)^var camoufoxDownloadBaseURL = "https://github\.com/([^"]+)/releases/download"$', upstream_source)
        current_archives = re.findall(r'(?m)^\s*(?:asset :=|assetName:)\s*fmt\.Sprintf\("camoufox-%s-%s\.(tar\.zst)",\s*camoufoxRelease,\s*target\),?$', upstream_source)
        current_addresses = re.findall(r'(?m)^\s*address := fmt\.Sprintf\("%s/v%s/%s",\s*camoufoxDownloadBaseURL,\s*camoufoxRelease,\s*asset\)$', upstream_source)
        helper_addresses = re.findall(r'(?m)^\s*address\s*(?::=|:)\s*camoufoxBrowserDownloadURL\(target\),?$', upstream_source)
        helper_tags = re.findall(r'(?m)^func camoufoxReleaseTag\(\) string \{\s*return "v" \+ camoufoxRelease\s*\}', upstream_source)
        helper_urls = re.findall(r'(?m)^func camoufoxBrowserDownloadURL\(target string\) string \{\s*return fmt\.Sprintf\("%s/%s/camoufox-%s-%s\.(tar\.zst)",\s*camoufoxDownloadBaseURL,\s*camoufoxReleaseTag\(\),\s*camoufoxRelease,\s*target\)\s*\}', upstream_source)
        helper_format = (len(current_repos) == 1 and len(current_archives) == 1
                         and len(helper_addresses) == len(helper_tags) == len(helper_urls) == 1
                         and not current_addresses)
        legacy_format = len(legacy_repos) == 1 and len(legacy_archives) == 1
        current_format = (len(current_repos) == 1 and len(current_archives) == 1
                          and len(current_addresses) == 1 and not (helper_addresses or helper_tags or helper_urls))
        mixed_format = ((legacy_repos or legacy_archives) and (current_repos or current_archives or current_addresses
                                                              or helper_addresses or helper_tags or helper_urls))
        if (len(required) != 1 or not re.fullmatch(BROWSER_VERSION, required[0])
                or sum((legacy_format, current_format, helper_format)) != 1 or mixed_format):
            raise RuntimeError('unrecognized Camoufox requirement; manual review required')
        repos = legacy_repos if legacy_format else current_repos
        archives = legacy_archives if legacy_format else current_archives
        if len(repos) != 1 or repos[0] not in BROWSER_REPOS or len(archives) != 1:
            raise RuntimeError('unrecognized Camoufox requirement; manual review required')
        browser = required[0]
        repo = repos[0]
        tag = f'v{browser}'
        browser_release = json.loads(fetch(f'https://api.github.com/repos/{repo}/releases/tags/{tag}'))
        if not isinstance(browser_release, dict) or browser_release.get('tag_name') != tag or browser_release.get('draft') is not False:
            raise RuntimeError('Camoufox release does not match the required tag')
        url, browser_checksum = asset(browser_release, repo, tag, f'camoufox-{browser}-lin.x86_64.{archives[0]}')
        if url == pins['CAMOUFOX_URL'] and browser_checksum != pins['CAMOUFOX_SHA256']:
            raise RuntimeError('same-version Camoufox asset changed; manual review required')
        for name, value in zip(pins, (version, checksum, url, browser_checksum)):
            source = source.replace(f'ARG {name}={pins[name]}\n', f'ARG {name}={value}\n')
        dockerfile.write_text(source)
    emit({'changed': changed, 'version': version, 'previous_version': previous})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check',))
    parser.parse_args()
    check()


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError, OSError) as error:
        raise SystemExit(str(error)) from None
