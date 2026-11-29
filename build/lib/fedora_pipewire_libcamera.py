# SPDX-License-Identifier: MIT
"""Build the board's PipeWire SPA plugin against the image's libcamera RPMs."""
import json
from pathlib import Path
import shutil

import fedora_libcamera
from source_build import PROJECT, sha, tree_identity

NAME = 'liuqin-pipewire-libcamera'
RECIPE = PROJECT / 'build/pipewire-libcamera'
RULE = Path('usr/share/wireplumber/wireplumber.conf.d/60-liuqin-camera-format.conf')
PLUGIN = 'usr/lib64/spa-0.2/libcamera/libspa-liuqin-libcamera.so'
LICENSE_DIR = Path('usr/share/licenses') / NAME


def record():
    return json.loads((RECIPE / 'source.json').read_text())


def nvr():
    info = record()
    return f"{NAME}-{info['version']}-{info['release']}.{info['dist']}"


def inputs():
    # tree_identity records the symlink, while rpmbuild consumes its contents.
    return dict(recipe=tree_identity(RECIPE), focus=sha(RECIPE / 'liuqin-camera-focus'),
                builder=sha(Path(__file__)))


def build(root, archive, camera, output, jobs, chroot, dnf):
    info = record()
    if jobs < 1 or sha(archive) != info['sha256']:
        raise ValueError('PipeWire 源码校验失败或构建并行数无效。')
    guest = '/tmp/liuqin-pipewire-libcamera'
    work = root / guest.lstrip('/')
    sources = work / 'SOURCES'
    sources.mkdir(parents=True)
    for path in (RECIPE / RULE.name, RECIPE / 'liuqin-camera-focus', *sorted(RECIPE.glob('*.patch'))):
        shutil.copyfile(path, sources / path.name)
    shutil.copyfile(archive, sources / info['archive'])
    spec = NAME + '.spec'
    (work / 'SPECS').mkdir()
    shutil.copyfile(RECIPE / spec, work / 'SPECS' / spec)

    staging = work / 'rpms'
    staging.mkdir()
    fedora_libcamera.stage(camera, staging, runtime=('libcamera',), extras=('libcamera-devel',))
    dnf(root, 'install', 'rpm-build', 'redhat-rpm-config', 'dnf5-plugins',
        *(guest + '/rpms/' + path.name for path in sorted(staging.iterdir())))
    guest_spec = guest + '/SPECS/' + spec
    dnf(root, 'builddep', guest_spec)
    fedora_libcamera.check_versions(root, chroot, ('libcamera', 'libcamera-devel'))
    chroot(root, ['rpmbuild', '-ba', '--define', '_topdir ' + guest,
                  '--define', '_smp_mflags -j' + str(jobs), guest_spec])
    for directory, suffix in [('RPMS/aarch64', '.aarch64.rpm'), ('SRPMS', '.src.rpm')]:
        filename = nvr() + suffix
        shutil.copyfile(work / directory / filename, output / filename)


def check_image(root, chroot):
    installed = chroot(root, ['rpm', '-q', NAME], capture_output=True, text=True).stdout.strip()
    if installed != nvr() + '.aarch64':
        raise ValueError('镜像缺少配方指定的 PipeWire 摄像头插件 RPM。')
    if sha(root / RULE) != sha(RECIPE / RULE.name):
        raise ValueError('镜像 WirePlumber 摄像头尺寸规则与板级配方不一致。')
    if not (root / LICENSE_DIR / (nvr() + '.src.rpm')).is_file():
        raise ValueError('镜像缺少 PipeWire 摄像头插件对应的源码 RPM。')
    # Resolve ABI dependencies and the SPA entry point without opening a camera.
    chroot(root, ['python3', '-c', 'import ctypes, sys; ctypes.CDLL(sys.argv[1]).spa_handle_factory_enum',
                  '/' + PLUGIN], timeout=30)
