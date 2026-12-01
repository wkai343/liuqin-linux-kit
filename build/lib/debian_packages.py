# SPDX-License-Identifier: MIT
"""Select the Debian board packages and cache each source build independently."""
import fcntl
from pathlib import Path
import sys

import debian_native as native
from source_build import PROJECT, sha, tree_identity

BUILD = PROJECT/'build'
DRIVER = BUILD/'scripts/build-debian-extras.py'
GROUPS = {**native.RUNTIME,
          # Debian's libcamera-tools requires the V4L2 wrapper at the exact same version.
          'libcamera': (*native.RUNTIME['libcamera'], 'libcamera-v4l2'),
          'libclc-22': ('libclc-22',),
          'liuqin-pipewire-libcamera': ('liuqin-pipewire-libcamera',),
          'liuqin-ksystemstats-gpu': ('liuqin-ksystemstats-gpu',),
          'obs-studio-plugin-liuqin-v4l2': ('obs-studio-plugin-liuqin-v4l2',),
          'liuqin-fingerprint': ('liuqin-fingerprint',),
          'liuqin-folio-fw': ('liuqin-folio-fw',)}


def selected_groups(packages):
    wanted = set(packages)
    if 'mesa-opencl-icd' in wanted:
        wanted.add('libclc-22')
    if 'kamoso' in wanted:
        wanted.add('liuqin-pipewire-libcamera')
        wanted.add('ffmpeg')
    if 'liuqin-pipewire-libcamera' in wanted:
        wanted.add('libcamera0.7')
    if 'obs-studio-plugin-liuqin-v4l2' in wanted:
        wanted.add('libavcodec63')
    return {group: names for group, names in GROUPS.items() if wanted.intersection(names)}


def bundle(flow, group):
    if group == 'libclc-22':
        import debian_libclc
        return debian_libclc.bundle(flow)
    source = {'liuqin-pipewire-libcamera':'pipewire', 'liuqin-ksystemstats-gpu':'ksystemstats'}.get(group,group)
    files = [DRIVER, Path(native.__file__), BUILD/'lib/rootfs_common.py', BUILD/'lib/rootfs-archive.sh',
             BUILD/'lib/rootless_build.py']
    inputs = dict(base=flow.source['sha256'], refresh=flow.refresh)
    if source in native.SOURCES:
        native.source_files(source)
        inputs['source'] = native.SOURCES[source]
        files.extend(native.patches(source))
    if group not in native.RUNTIME:
        files.extend([BUILD/'lib/debian_extensions.py', native.PACKAGING/'extensions.sh'])
    if group == 'kamoso':
        files.extend((BUILD/'kamoso'/name for name in ('liuqin-camera-focus','liuqin-flashlight-service','org.liuqin.Flashlight.service')))
    options = []
    if group == 'liuqin-fingerprint':
        from source_flow import load_module
        import fedora_fingerprint as fpc
        files.extend([fpc.OEM, PROJECT/'device/fingerprint/fedora', Path(fpc.__file__),
                      PROJECT/'shared/liuqin_kernel.py', BUILD/'scripts/extract-liuqin-fingerprint-firmware.py',
                      *(PROJECT/name for name in ('CREDITS.md','NOTICE','LICENSE'))])
        modem = flow.resolve(flow.data['rom_images'])/'NON-HLOS.bin'
        extractor = load_module('debian_fpc_image', BUILD/'scripts/extract-liuqin-fingerprint-firmware.py')
        inputs['modem'] = sha(extractor.verify_image(modem))
        options = ['--modem',str(modem)]
    elif group == 'liuqin-folio-fw':
        files.append(PROJECT/'device/folio-firmware')
    elif group == 'liuqin-pipewire-libcamera':
        files.extend([BUILD/'pipewire-libcamera/60-liuqin-camera-format.conf', BUILD/'kamoso/liuqin-camera-focus'])
    elif group == 'liuqin-ksystemstats-gpu':
        files.append(PROJECT/'device/ksystemstats')
    elif group == 'obs-studio-plugin-liuqin-v4l2':
        files.extend([BUILD/'obs-v4l2', PROJECT/'tests/video/obs-v4l2-packets.c'])
    inputs['files'] = {str(p.relative_to(PROJECT)):tree_identity(p) if p.is_dir() else sha(p) for p in files}
    base = flow.target_base()
    def build(out):
        flow.run([sys.executable, str(DRIVER), '--group', group, '--archive', str(base),
                  '--sha256', flow.source['sha256'], '--out', str(out/'packages'),
                  '--jobs', str(flow.data['jobs']), *options], root=True)
    flow.cache.root.mkdir(parents=True,exist_ok=True)
    with (flow.cache.root/('.debian-pkg-'+group+'.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return flow.stage('debian-pkg-'+group, inputs, build, ['packages'])/'packages'
