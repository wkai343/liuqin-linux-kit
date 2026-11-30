#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Package desktop-neutral firmware, board services and native Fedora SSC binaries."""
import argparse
from pathlib import Path
import shutil
import sys
import tempfile

PROJECT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(PROJECT/'build/lib'))
from rpm_package import build as rpm
from source_build import sha
from device_payload import board_overlay, firmware_payload, sensor_payload
from storage_scope import build as build_storage_helper, legacy_cleanup


def docs(root, name):
    target=root/'usr/share/licenses'/name;target.mkdir(parents=True,exist_ok=True)
    for document in ('LICENSE','NOTICE','CREDITS.md'):shutil.copyfile(PROJECT/document,target/document)


def folio_rpm(root, version, packages):
    name = 'liuqin-folio-fw'
    source = PROJECT / 'device/folio-firmware'
    command = root / 'usr/local/bin' / name
    command.parent.mkdir(parents=True)
    shutil.copyfile(source / name, command)
    command.chmod(0o755)
    data = root / 'usr/local/share' / name
    data.mkdir(parents=True)
    for filename, digest in (
        ('stock.bin', 'cf3d55420c7825c4aca79280e2221e8da433415d88f7297787e7a5ad459986b5'),
        ('custom.bin', 'a0859b976c6ecad71fd008f810cd6f5159f72a6312cf3a3592a76ec8a33b4158'),
    ):
        target = data / filename
        shutil.copyfile(source / 'images' / filename, target)
        target.chmod(0o644)
        if sha(target) != digest:
            raise ValueError('普通款键盘固件 SHA-256 不匹配：' + filename)
    docs(root, name)
    return rpm(root, name, version, packages, architecture='noarch',
               license='MIT AND LicenseRef-Proprietary', requires=['python3', 'systemd', 'kmod'],
               owned_directories=['usr/local/share/' + name],
               summary='Offline firmware updater and images for the Liuqin type 0x02 folio')


def build(firmware, speakers, sensors, busybox, output, version):
    output=Path(output).resolve()
    if output.exists():raise ValueError('RPM 输出已存在。')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.device-rpms-',dir=output.parent) as temp:
        work=Path(temp);packages=work/'packages';packages.mkdir()
        root=work/'firmware';firmware_payload(firmware, speakers, root)
        docs(root,'liuqin-firmware')
        rpm(root,'liuqin-firmware',version,packages,architecture='noarch',license='LicenseRef-Proprietary',
            requires=['wireless-regdb'],summary='Liuqin stock firmware and protected speaker tuning')
        folio_rpm(work/'folio', version, packages)
        helper=build_storage_helper(work/'liuqin-storage-seal')
        root=work/'board';board_overlay(root,busybox,helper);docs(root,'liuqin-device-support')
        rpm(root,'liuqin-device-support',version,packages,release='2.liuqin',requires=['systemd','systemd-udev','python3',
            'NetworkManager','bluez','glib2','iproute','chrony','alsa-utils','wireplumber-libs >= 0.5',
            'python3-gobject-base'],summary='Liuqin board services independent of the desktop',
            posttrans=legacy_cleanup(),provides=['liuqin-storage-policy-ufs = 2'])
        root=work/'sensors';root.mkdir();sensor_payload(sensors,root);docs(root,'liuqin-sensors')
        rpm(root,'liuqin-sensors',version,packages,requires=['glib2','libgudev','polkit-libs','libqmi',
            'libqrtr-glib','qrtr-libs','protobuf-c','iio-sensor-proxy','systemd'],
            license='GPL-3.0-or-later',summary='Native Fedora Liuqin SSC sensor stack',post='/sbin/ldconfig')
        output.mkdir()
        for path in packages.iterdir():shutil.copyfile(path,output/path.name)
    return output


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firmware',type=Path,required=True);parser.add_argument('--speakers',type=Path,required=True)
    parser.add_argument('--sensors',type=Path,required=True);parser.add_argument('--busybox',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True);parser.add_argument('--version',required=True)
    args=parser.parse_args();print(build(args.firmware,args.speakers,args.sensors,args.busybox,args.out,args.version))
