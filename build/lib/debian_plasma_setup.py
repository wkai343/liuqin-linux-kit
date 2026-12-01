# SPDX-License-Identifier: MIT
"""Build KDE's first-run wizard against the selected Debian ARM64 userspace."""
import shutil
import tarfile

from source_build import PROJECT, download, sha

PACKAGING = PROJECT/'build/plasma-setup/debian'
VERSION = (PACKAGING/'changelog').read_text().split('(', 1)[1].split(')', 1)[0]
UPSTREAM = VERSION.rsplit('-', 1)[0]
FILENAME = f'plasma-setup_{VERSION}_arm64.deb'
DIGEST = 'd8d761c78c4ea51eb7e2b9342f10fbe0b46d4cedfeeeb5150c9d387b2eb79d03'


def archive():
    name = f'plasma-setup-{UPSTREAM}.tar.xz'
    return download(f'https://download.kde.org/stable/plasma/{UPSTREAM}/{name}',
                    PROJECT/'inputs/plasma-setup'/name, DIGEST)


def build(root, source, output, jobs, apt, chroot):
    if sha(source) != DIGEST:
        raise ValueError('KDE Plasma Setup 源码校验失败。')
    directory = f'plasma-setup-{UPSTREAM}'
    with tarfile.open(source) as tar:
        tar.extractall(root/'tmp', filter='data')
    shutil.copytree(PACKAGING, root/'tmp'/directory/'debian')
    apt(root, 'install', 'build-essential', 'dpkg-dev')
    apt(root, 'build-dep', '/tmp/'+directory)
    chroot(root, ['env', 'DEB_BUILD_OPTIONS=nocheck noautodbgsym parallel='+str(jobs),
                  'sh', '-ec', 'cd "$1" && dpkg-buildpackage -b -us -uc', 'sh', '/tmp/'+directory])
    shutil.copyfile(root/'tmp'/FILENAME, output/FILENAME)
