# SPDX-License-Identifier: MIT
"""Apply the board series to pinned Debian sources and retain Debian package metadata."""
import json
from pathlib import Path
import shutil
import subprocess

from source_build import PROJECT, download

APT_SOURCES = ('Types: deb\nURIs: http://deb.debian.org/debian\nSuites: forky\nComponents: main\n'
           'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp\n')

PACKAGING = PROJECT/'build/debian-packages'
LOCK = PACKAGING/'sources.json'
SOURCES = json.loads(LOCK.read_text())
# Only these runtime packages are selected for the desktop. Development packages
# are also exported so apt can install an ABI-matched SDK on an existing system.
RUNTIME = {
    'ffmpeg': ('ffmpeg', 'libavcodec63', 'libavdevice63', 'libavfilter12', 'libavformat63',
               'libavutil61', 'libswresample7', 'libswscale10'),
    'libcamera': ('libcamera0.7', 'libcamera-ipa', 'libcamera-tools', 'gstreamer1.0-libcamera'),
    'kamoso': ('kamoso',),
}


def source_files(group):
    entry = SOURCES[group]
    downloads = PROJECT/'inputs/debian-packages'
    return {name: download('https://deb.debian.org/debian/'+entry['directory']+'/'+name,
                           downloads/name, digest) for name, digest in entry['files'].items()}


def patches(group):
    if group == 'ksystemstats':
        return [PROJECT/'device/ksystemstats/0001-adreno-platform-gpu.patch']
    if group == 'pipewire':
        return [PROJECT/'build/pipewire-libcamera/0001-libcamera-preferred-size.patch']
    directory = PROJECT/'build'/group
    names = json.loads((directory/'source.json').read_text())['patches']
    return [(directory if group == 'kamoso' else directory/'patches')/name for name in names]


def prepare(group, destination):
    sources = source_files(group)
    dsc, = (path for name, path in sources.items() if name.endswith('.dsc'))
    subprocess.run(['dpkg-source', '--no-check', '-x', str(dsc), str(destination)], check=True)
    for patch in patches(group):
        subprocess.run(['patch', '--batch', '--forward', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=destination, check=True)
    if group not in RUNTIME:
        return
    version = SOURCES[group]['version']
    changelog = destination/'debian/changelog'
    original = changelog.read_text()
    if not original.startswith(f'{group} ({version}) '):
        raise ValueError('Debian source version differs from the lock: '+group)
    changelog.write_text(f'{group} ({version}+liuqin1) forky; urgency=medium\n\n'
                         '  * Apply the Liuqin tablet integration.\n\n'
                         ' -- Liuqin Linux Kit contributors <liuqin@localhost>  '
                         'Sun, 29 Nov 2026 00:00:00 +0000\n\n'+original)
    if group == 'kamoso':
        for name in ('liuqin-camera-focus', 'liuqin-flashlight-service', 'org.liuqin.Flashlight.service'):
            shutil.copy2(PROJECT/'build/kamoso'/name, destination/'debian'/name)
        rules = destination/'debian/rules'
        with rules.open('a') as script:
            script.write('\noverride_dh_auto_configure:\n'
                         '\tdh_auto_configure -- -DKDE_INSTALL_LIBEXECDIR=libexec\n'
                         '\nexecute_after_dh_auto_install:\n'
                         '\tinstall -Dm755 debian/liuqin-camera-focus debian/kamoso/usr/libexec/kamoso-liuqin-focus\n'
                         '\tinstall -Dm755 -t debian/kamoso/usr/libexec debian/liuqin-flashlight-service\n'
                         '\tinstall -Dm644 -t debian/kamoso/usr/share/dbus-1/services debian/org.liuqin.Flashlight.service\n')


def build(group, root, output, jobs, apt, chroot):
    work = root/'tmp/liuqin-build'
    work.mkdir()
    prepare(group, work/'source')
    profiles = 'nocheck,nodoc' + (',pkg.ffmpeg.noextra' if group == 'ffmpeg' else '')
    apt(root, 'install', 'build-essential', 'dpkg-dev', 'fakeroot')
    apt(root, 'build-dep', '--arch-only', '--build-profiles='+profiles, '/tmp/liuqin-build/source')
    chroot(root, ['env', f'DEB_BUILD_OPTIONS=nocheck nodoc noautodbgsym parallel={jobs}',
                  'sh', '-ec', 'cd /tmp/liuqin-build/source && exec dpkg-buildpackage -B -us -uc -P"$1"',
                  'sh', profiles])
    packages = {p.name.split('_', 1)[0]: p for p in work.glob('*.deb')}
    if set(RUNTIME[group]) - packages.keys():
        raise ValueError('Missing Debian runtime packages for '+group)
    for name, path in packages.items():
        shutil.copy2(path, output/path.name)
