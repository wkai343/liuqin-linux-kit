# SPDX-License-Identifier: MIT
"""Build the upstream Plasma wizard as a native pacman package in a disposable Arch root."""
import shutil
import subprocess

import rootfs_common as common
from source_build import PROJECT, download

PKGBUILD = PROJECT/'build/plasma-setup/PKGBUILD'


def package_info():
    # Read the same trusted repo recipe makepkg will use, including its expanded source URL.
    fields = subprocess.check_output(['bash', '-c',
        'source "$1"; printf "%s\\n" "${source[0]}" "${sha256sums[0]}" '
        '"$pkgname-$pkgver-$pkgrel-${arch[0]}.pkg.tar.xz" "${depends[@]}" "${makedepends[@]}"',
        'pkginfo', str(PKGBUILD)], text=True).splitlines()
    url, digest, filename, *dependencies = fields
    return url, digest, filename, dependencies


def archive():
    url, digest, _, _ = package_info()
    return download(url, PROJECT/'inputs/plasma-setup'/url.rsplit('/', 1)[1], digest)


def build(root, output, source, jobs, install_dependencies):
    url, _, filename, dependencies = package_info()
    install_dependencies(root, 'base-devel', *dependencies)
    # makepkg runs as a regular user; this whole build root is discarded.
    common.chroot(root, ['useradd', '-m', '-s', '/bin/bash', 'pkgbuild'])
    work = root/'home/pkgbuild'
    shutil.copyfile(PKGBUILD, work/'PKGBUILD')
    shutil.copyfile(source, work/url.rsplit('/', 1)[1])
    common.chroot(root, ['runuser', '-u', 'pkgbuild', '--', 'env', 'HOME=/home/pkgbuild',
                         'CMAKE_BUILD_PARALLEL_LEVEL='+str(jobs), 'bash', '-c',
                         'cd "$HOME" && makepkg --noconfirm --cleanbuild'])
    shutil.copyfile(work/filename, output/filename)
