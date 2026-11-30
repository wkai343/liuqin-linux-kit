#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble the Arch Linux ARM system inside a private mount and PID namespace."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT/'build/lib'))
import rootfs_common as common
import arch_plasma_setup
import arch_packages
import firefox_media
import json
from splash_assets import configure_splash, install_themes
from charger_runtime import collect
from device_payload import board_overlay, firmware_payload, sensor_payload
from source_build import arm64_execution, mounted_root
from storage_scope import build as storage_helper

RUNTIME = ('python', 'sudo', 'networkmanager', 'wireless-regdb', 'kmod', 'btrfs-progs',
           'e2fsprogs', 'gptfdisk', 'libgudev', 'libqmi', 'protobuf-c', 'iio-sensor-proxy')
MIRROR = 'https://mirrors.tuna.tsinghua.edu.cn/archlinuxarm/$arch/$repo'


@contextmanager
def pacman_root(root):
    # libalpm's CheckSpace needs a visible / mount in the chroot mount table.
    subprocess.run(['mount', '--bind', str(root), str(root)], check=True)
    try:
        with mounted_root(root):
            try:
                yield
            finally:
                common.chroot(root, ['gpgconf', '--homedir', '/etc/pacman.d/gnupg', '--kill', 'all'])
                if (root/'etc/pacman.d/gnupg').is_dir():
                    shutil.rmtree(root/'etc/pacman.d/gnupg')
    finally:
        subprocess.run(['umount', str(root)], check=True)


def initialize_keyring(root):
    common.chroot(root, ['pacman-key', '--init'])
    common.chroot(root, ['pacman-key', '--populate', 'archlinuxarm'])


def clean_root(root):
    for directory in ('var/cache/pacman/pkg', 'tmp'):
        for path in (root/directory).iterdir():
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    common.write_config(root, 'etc/machine-id', '')
    (root/'var/lib/systemd/random-seed').unlink(missing_ok=True)
    for path in (root/'etc/ssh').glob('ssh_host_*_key*'):
        path.unlink()


def pacman_install(root, operation, *names):
    # QEMU user mode does not implement Landlock/seccomp for the downloader.
    # Scope the switches to this transaction; the tablet uses pacman's defaults.
    emulation = ['--disable-sandbox'] if os.uname().machine != 'aarch64' else []
    common.chroot(root, ['pacman', operation, '--needed', '--noconfirm', *emulation, *names])


def packages(root, *names):
    pacman_install(root, '-Syu', *names)


def runtime(root, output, plymouth=False):
    common.write_config(root, 'etc/pacman.d/mirrorlist', 'Server = '+MIRROR+'\n')
    with pacman_root(root):
        # The generic bootstrap ships a kernel, two public passwords and sshd.
        common.chroot(root, ['userdel', '--remove', 'alarm'])
        common.chroot(root, ['usermod', '--password', '!', 'root'])
        common.chroot(root, ['systemctl', 'disable', 'sshd', 'systemd-networkd', 'systemd-timesyncd'])
        common.chroot(root, ['pacman', '-Rns', '--noconfirm', 'linux-aarch64', 'linux-firmware'])
        initialize_keyring(root)
        packages(root, *RUNTIME, *(['plymouth','python-dbus'] if plymouth else []))
        if plymouth:
            install_themes(root, 'Arch Linux ARM')
            shutil.copyfile(PROJECT/'build/lib/plymouth_runtime.py', root/'tmp/liuqin-plymouth-runtime.py')
            common.chroot(root, ['python3', '/tmp/liuqin-plymouth-runtime.py', '--distribution', 'archlinuxarm',
                                 '--out', '/tmp/liuqin-splash-runtime'])
            splash = output/'splash'
            splash.mkdir()
            for name in ('runtime.json', 'runtime.tar.gz'):
                shutil.copyfile(root/'tmp/liuqin-splash-runtime'/name, splash/name)
        collect(root, output/'charger', common.chroot, distribution='archlinuxarm')
        clean_root(root)
    pack(root, output)


def pack(root, output):
    subprocess.run(['sh', str(PROJECT/'build/lib/rootfs-archive.sh'), 'pack',
                    str(root), str(output/'root.tar.gz')], check=True)
    shutil.rmtree(root)


def desktop(root, output, args):
    data = common.recipe(args.recipe, 'archlinuxarm')
    with pacman_root(root):
        initialize_keyring(root)
        local = json.loads(args.local_packages.read_text()) if getattr(args, 'local_packages', None) else {}
        repo = [name for name in data['packages'] if name not in local and name != 'plasma-setup']
        packages(root, *repo)
        if local:
            paths = []
            for name, filename in local.items():
                package = Path(filename)
                shutil.copyfile(package, root/'tmp'/package.name)
                paths.append('/tmp/'+package.name)
            pacman_install(root, '-U', *paths)
            # Avoid replacing board-patched packages with vanilla rolling updates.
            pins = sorted(set(local) & {'ffmpeg','kamoso',*arch_packages.GROUPS['libcamera']})
            if pins:
                config = root/'etc/pacman.conf'
                text = config.read_text().replace('[options]','[options]\nIgnorePkg = '+' '.join(pins),1)
                config.write_text(text)
            if 'paru' in local:
                common.chroot(root, ['paru','--version'])
            if 'liuqin-fingerprint' in local:
                if 'pam_fprintd.so' not in (root/'usr/lib/pam.d/kde-fingerprint').read_text():
                    raise ValueError('Plasma 缺少指纹锁屏 PAM 接口。')
            if 'liuqin-pipewire-libcamera' in local:
                common.chroot(root, ['python','-c','import ctypes; ctypes.CDLL("/usr/lib/spa-0.2/libcamera/libspa-liuqin-libcamera.so").spa_handle_factory_enum'])

        if args.setup_package:
            local = root/'tmp'/args.setup_package.name
            shutil.copyfile(args.setup_package, local)
            pacman_install(root, '-U', '/tmp/'+local.name)
            common.chroot(root, ['pacman', '-Q', 'plasma-setup'])
            common.chroot(root, ['env', 'QT_QPA_PLATFORM=offscreen', '/usr/lib/plasma-setup', '--help'])
        installed = common.chroot(root, ['pacman', '-Qq'], capture_output=True, text=True)
        remove = sorted(set(data.get('remove', [])) & set(installed.stdout.splitlines()))
        if remove:
            common.chroot(root, ['pacman', '-R', '--noconfirm', *remove])
        # Build each board layer in a fresh tree. Keep pacman's libraries and
        # the patched SSC client libraries in their respective search paths.
        for name, stage in (
            ('firmware', lambda dest: firmware_payload(PROJECT/'device/firmware', args.speakers, dest)),
            ('board', lambda dest: board_overlay(dest, args.busybox, storage_helper(output/'storage-seal'))),
            ('sensors', lambda dest: sensor_payload(args.sensors, dest, libdir='lib')),
        ):
            layer = output/name
            stage(layer)
            subprocess.run(['cp', '-a', str(layer)+'/.', str(root)], check=True)
        for name in ('NOTICE', 'LICENSE', 'CREDITS.md'):
            target = root/'usr/share/licenses/liuqin-device-support'/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(PROJECT/name, target)
        # Arch installs the distribution proxy in /usr/lib. The early root
        # contract checks /usr/libexec and accepts a regular executable there.
        shutil.copy2(root/'usr/lib/iio-sensor-proxy', root/'usr/libexec/iio-sensor-proxy')
        common.chroot(root, ['ldconfig'])
        common.chroot(root, ['ssccli', '--version'])
        common.chroot(root, ['/usr/local/libexec/liuqin-iio-sensor-proxy', '--help'])
        if data.get('overlay'):
            common.overlay(data['overlay'], root)
        configure(root, data, output)
        inventory = common.chroot(root, ['pacman', '-Q'], capture_output=True, text=True)
        (output/'packages.tsv').write_text(inventory.stdout.replace(' ', '\t'))
        clean_root(root)
    pack(root, output)


def configure(root, data, output):
    common.configure_login_output(root)
    common.configure_input(root)
    if 'zram-generator' in data['packages']:
        common.write_config(root, 'etc/systemd/zram-generator.conf', '[zram0]\nzram-size = min(ram, 8192)\n')
    common.write_config(root, 'etc/systemd/logind.conf.d/90-liuqin.conf', '[Login]\nHandlePowerKey=suspend\n')
    if 'ffmpeg' in data['packages']:
        firefox_media.install(root)
    common.configure_flatpak(root, common.chroot)
    if (root/'usr/share/glib-2.0/schemas/org.gnome.Snapshot.gschema.xml').is_file():
        common.chroot(root, ['glib-compile-schemas','--strict','/usr/share/glib-2.0/schemas'])

    if 'plymouth' in data['packages']:
        configure_splash(root, 'Arch Linux ARM')
        common.chroot(root, ['python3','-c','import dbus; from dbus.mainloop.glib import DBusGMainLoop'])
    common.write_config(root, 'etc/hostname', data['hostname']+'\n')
    common.write_config(root, 'etc/locale.gen', 'en_US.UTF-8 UTF-8\nzh_CN.UTF-8 UTF-8\n')
    common.chroot(root, ['locale-gen'])
    common.write_config(root, 'etc/locale.conf', 'LANG=en_US.UTF-8\n')
    common.chroot(root, ['systemd-sysusers'])
    if data['first_boot_setup']:
        common.require_fresh_setup(root)
        common.chroot(root, ['id', 'plasma-setup'])
        common.chroot(root, ['useradd', '-D', '-s', '/bin/bash'])
        common.write_config(root, 'etc/xdg/plasmasetuprc', '[Accounts]\nUserGroups=wheel\n')
        common.chroot(root, ['systemctl', 'enable', 'plasma-setup.service'])
    else:
        common.configure_account(root, data, output)
        common.write_config(root, 'etc/plasma-setup-done', 'preconfigured\n')
    common.write_config(root, 'etc/sudoers.d/10-liuqin-wheel', '%wheel ALL=(ALL:ALL) ALL\n')
    (root/'etc/sudoers.d/10-liuqin-wheel').chmod(0o440)
    common.chroot(root, ['visudo', '-c'])
    common.write_config(root, 'etc/systemd/system/liuqin-pacman-keyring.service',
        '[Unit]\nDescription=Initialize the device pacman keyring\n'
        'ConditionPathExists=!/var/lib/pacman/liuqin-keyring-ready\nBefore=display-manager.service\n'
        '[Service]\nType=oneshot\nExecStart=/usr/bin/pacman-key --init\n'
        'ExecStart=/usr/bin/pacman-key --populate archlinuxarm\n'
        'ExecStart=/usr/bin/touch /var/lib/pacman/liuqin-keyring-ready\n[Install]\nWantedBy=multi-user.target\n')
    # Keep the canonical relative link used by stage-one root admission.
    link = root/'etc/systemd/system/graphical.target.wants/liuqin-backlight-default.service'
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to('../liuqin-backlight-default.service')
    common.chroot(root, ['systemctl', 'enable', 'NetworkManager', 'systemd-resolved', 'bluetooth',
                         'chronyd', 'plasmalogin', 'liuqin-pacman-keyring', 'liuqin-slpi',
                         'liuqin-display-policy', 'liuqin-front-calibration', 'liuqin-rear-calibration'])
    common.chroot(root, ['systemctl', 'set-default', 'graphical.target'])
    common.chroot(root, ['systemctl', 'is-enabled', 'plasmalogin', 'liuqin-storage-guard'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('runtime', 'sensors', 'plasma-setup', 'package', 'kernel-files', 'desktop'))
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--sha256')
    parser.add_argument('--out', type=Path)
    for option in ('recipe', 'rom-sensors', 'busybox', 'sensors', 'speakers', 'setup-source', 'setup-package', 'local-packages', 'package-spec', 'existing-root', 'kernel-packages'):
        parser.add_argument('--'+option, type=Path)
    parser.add_argument('--plymouth', action='store_true')
    parser.add_argument('--jobs', type=int, default=12)
    args = parser.parse_args()
    if os.geteuid() != 0 or PROJECT/'out' not in (args.existing_root if args.action == 'kernel-files' else args.out).resolve().parents:
        parser.error('装配需要映射的 root 和 out/ 下的新目录。')
    if os.environ.get('LIUQIN_SOURCE_ROOT_NS') != '1':
        os.execvpe('unshare', ['unshare', '--mount', '--propagation', 'private', '--pid', '--fork',
                   '--mount-proc', sys.executable, __file__, *sys.argv[1:]],
                   dict(os.environ, LIUQIN_SOURCE_ROOT_NS='1'))
    if args.action == 'kernel-files':
        root = args.existing_root.resolve()
        with pacman_root(root):
            initialize_keyring(root)
            pacman_install(root, '-S', 'python-zstandard')
            local = []
            for pkg in arch_packages.outputs(args.kernel_packages):
                shutil.copyfile(pkg, root/'tmp'/pkg.name)
                local.append('/tmp/'+pkg.name)
            pacman_install(root, '-U', *local)
            clean_root(root)
        return
    output = args.out.resolve()
    output.mkdir(parents=True)
    root = output/'rootfs'
    common.extract(args.archive, args.sha256, root)
    if args.action == 'runtime':
        runtime(root, output, args.plymouth)
    elif args.action == 'plasma-setup':
        with pacman_root(root):
            initialize_keyring(root)
            arch_plasma_setup.build(root, output, args.setup_source, args.jobs, packages)
        shutil.rmtree(root)
    elif args.action == 'package':
        with pacman_root(root):
            initialize_keyring(root)
            arch_packages.build_package(root, output, args.package_spec, args.jobs, packages, pacman_install)
        shutil.rmtree(root)
    elif args.action == 'sensors':
        with arm64_execution():
            subprocess.run(['sh', str(PROJECT/'build/scripts/build-liuqin-sensors-stack.sh')], check=True,
                env=dict(os.environ, ROOTFS=str(root), ROM_SENSORS=str(args.rom_sensors),
                         SENSOR_DISTRIBUTION='archlinuxarm', OUT_DIR=str(output/'build'), JOBS=str(args.jobs)))
        shutil.copyfile(output/'build/artifacts/sensor-stack.tar', output/'sensor-stack.tar')
        shutil.rmtree(root)
    else:
        desktop(root, output, args)


if __name__ == '__main__':
    main()
