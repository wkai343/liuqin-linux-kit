# SPDX-License-Identifier: MIT
"""Assemble the tablet extensions against Debian's arm64 libraries and SDKs."""
import json
from pathlib import Path
import shutil
import subprocess

import debian_native as native
from source_build import PROJECT, download
from source_flow import load_module

# Versions for the board integrations, independent of the kernel release.
PACKAGES = {
    'liuqin-fingerprint': ('0.1.0-12+liuqin1',
        'fprintd, libpam-fprintd, libglib2.0-0t64, libgusb2a, libgudev-1.0-0, libssl3t64, libpolkit-gobject-1-0, systemd, python3, kmod, util-linux',
        'FPC1264 fingerprint support for Liuqin'),
    'liuqin-folio-fw': ('1-1+liuqin1', 'python3, systemd, kmod', 'Offline Liuqin type 0x02 keyboard firmware tool'),
    'liuqin-pipewire-libcamera': ('1.6.11-2+liuqin1',
        'wireplumber, pipewire-libcamera, libcamera0.7 (= 0.7.2-1+liuqin1), python3',
        'Liuqin camera formats for the PipeWire libcamera monitor'),
    'liuqin-ksystemstats-gpu': ('6.7.4-1+liuqin1', 'ksystemstats, libksysguardsystemstats2',
        'Adreno utilization and frequency in Plasma System Monitor'),
    'obs-studio-plugin-liuqin-v4l2': ('0.1.0-2+liuqin1',
        'libobs0t64 (>= 32), libobs0t64 (<< 33), libavcodec63 (= 7:9.0.2-6+liuqin1), libavutil61',
        'Qualcomm Iris H.264 and HEVC encoders for OBS Studio'),
}


def pack(name, payload, output, extra_depends=''):
    version, depends, description = PACKAGES[name]
    control = payload/'DEBIAN'
    control.mkdir()
    (control/'control').write_text(f'Package: {name}\nVersion: {version}\nArchitecture: arm64\n'
        'Section: misc\nPriority: optional\nMaintainer: Liuqin Linux Kit contributors <liuqin@localhost>\n'
        f'Depends: {depends}{extra_depends}\nDescription: {description}\n')
    subprocess.run(['dpkg-deb','--root-owner-group','--build',str(payload),str(output)],check=True)


def build(group, root, output, jobs, modem, apt, chroot):
    work = root/'tmp/liuqin-ext'
    work.mkdir()
    payload = work/'payload'
    extra_depends = ''
    if group == 'liuqin-fingerprint':
        import fedora_fingerprint as fpc
        apt(root, 'install', 'build-essential', 'meson', 'ninja-build', 'pkgconf', 'libglib2.0-dev',
            'libgusb-dev','libgudev-1.0-dev','libpolkit-gobject-1-dev','libsystemd-dev','systemd-dev',
            'libudev-dev','libdbus-1-dev','gettext','libssl-dev','libpam0g-dev','git','python3','fprintd')
        sources = {}
        for name, entry in json.loads((fpc.OEM/'SOURCE_LOCK.json').read_text()).items():
            if name in ('libfprint','fprintd'):
                url = entry['source_url']
                sources[name] = download(url, PROJECT/'inputs/fingerprint-src'/url.rsplit('/',1)[1], entry['orig_sha256'])
        payload = fpc.build(root, sources, work, jobs, chroot, None, distribution='debian')
        fpc.check_payload(payload)
        load_module('debian_fpc_extract', PROJECT/'build/scripts/extract-liuqin-fingerprint-firmware.py').install(modem, payload)
    else:
        payload.mkdir()
        if group == 'liuqin-folio-fw':
            shutil.copytree(PROJECT/'device/folio-firmware',work/'folio')
        elif group == 'obs-studio-plugin-liuqin-v4l2':
            apt(root,'install','build-essential','cmake','ninja-build','pkgconf','libobs-dev','libsimde-dev',
                'libavcodec-dev','libavutil-dev')
            shutil.copytree(PROJECT/'build/obs-v4l2', work/'build/obs-v4l2')
            (work/'tests/video').mkdir(parents=True)
            shutil.copyfile(PROJECT/'tests/video/obs-v4l2-packets.c', work/'tests/video/obs-v4l2-packets.c')
        elif group == 'liuqin-pipewire-libcamera':
            native.prepare('pipewire', work/'source')
            apt(root,'install','build-essential','pkgconf','libcamera-dev')
            for name in ('liuqin-camera-focus','60-liuqin-camera-format.conf'):
                shutil.copy2(PROJECT/'build/pipewire-libcamera'/name,work/name)
        elif group == 'liuqin-ksystemstats-gpu':
            native.prepare('ksystemstats',work/'source')
            apt(root,'build-dep','--arch-only','--build-profiles=nocheck,nodoc','/tmp/liuqin-ext/source')
            apt(root,'install','build-essential','ninja-build','ksystemstats')
            for name in ('LinuxAdrenoGpu.cpp','LinuxAdrenoGpu.h','AdrenoSysfs.h'):
                shutil.copy2(PROJECT/'device/ksystemstats'/name, work/'source/plugins/gpu'/name)
            shutil.copy2(PROJECT/'device/ksystemstats/50-liuqin-gpu.conf',work/'50-liuqin-gpu.conf')
            version = chroot(root,['dpkg-query','-W','-f=${Version}','ksystemstats'],
                             capture_output=True,text=True).stdout
            if version.split('+b')[0] != native.SOURCES['ksystemstats']['version']:
                raise ValueError('KSystemStats SDK and Debian package version differ')
            extra_depends = ', ksystemstats (= '+version+')'
        else:
            raise ValueError('Unknown Debian board extension: '+group)
        shutil.copyfile(native.PACKAGING/'extensions.sh', work/'build.sh')
        chroot(root,['bash','/tmp/liuqin-ext/build.sh',group,str(jobs)])
    pack(group, payload, output, extra_depends)
