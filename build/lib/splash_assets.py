# SPDX-License-Identifier: MIT
"""Generate the four fixed-orientation themes and select firmware-splash bootargs."""
from pathlib import Path
import argparse
import json

PROJECT = Path(__file__).resolve().parents[2]
ANGLES = (0, 90, 180, 270)


def theme_files(brand='Fedora'):
    template = (PROJECT/'device/boot/splash/theme.script.in').read_text()
    if template.count('@ROTATION@') != 1:
        raise ValueError('invalid oriented splash template')
    if brand == 'Debian':
        # Debian ships its 121×150 swirl beside the themes directory. Fit it
        # into the 43-pixel logo row before the common scale and rotation.
        template = template.replace('Image("watermark.png")', 'Image("../../debian-logo.png").Scale(35, 43)')
    result = {}
    for angle in ANGLES:
        name = f'liuqin-rotate-{angle}'
        base = 'usr/share/plymouth/themes/' + name
        result[base+'/theme.script'] = template.replace('@ROTATION@', str(angle))
        result[base+'/'+name+'.plymouth'] = (
            f'[Plymouth Theme]\nName={brand}\nDescription={brand} boot and shutdown screen\n'
            'ModuleName=script\n\n[script]\n'
            'ImageDir=/usr/share/plymouth/themes/spinner\n'
            'ScriptFile=/' + base + '/theme.script\n')
    return result


def install_themes(root, brand='Fedora'):
    root = Path(root).resolve()
    for name, content in theme_files(brand).items():
        path = root/name
        if any(parent.is_symlink() for parent in [path, *path.parents] if parent.is_relative_to(root)):
            raise ValueError('splash destination traverses a symlink: '+name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        path.chmod(0o644)


def boot_splash_files(daemon="/usr/bin/plymouthd"):
    files={
        'etc/plymouth/plymouthd.conf':'[Daemon]\nTheme=spinner\nShowDelay=0\nDeviceTimeout=5\n',
        'usr/libexec/liuqin-plymouth-guard':
            (PROJECT/'device/boot/splash/plymouth-guard.py').read_text(),
        # The initramfs may already own the display. Bound every root-stage
        # client, including read-write, which otherwise blocks sysinit forever.
        'etc/systemd/system/plymouth-start.service.d/10-liuqin.conf':
            '[Service]\nExecStart=\n'
            'ExecStart=/usr/bin/python3 /usr/libexec/liuqin-plymouth-guard start\n'
            'ExecStartPost=\n'
            'ExecStartPost=-/usr/bin/python3 /usr/libexec/liuqin-plymouth-guard show\n'
            'TimeoutStartSec=20\n',
        'etc/systemd/system/plymouth-read-write.service.d/10-liuqin.conf':
            '[Unit]\nAfter=plymouth-start.service\n'
            '[Service]\nExecStart=\n'
            'ExecStart=-/usr/bin/python3 /usr/libexec/liuqin-plymouth-guard read-write\n'
            'TimeoutStartSec=10\n',
        'etc/systemd/system/plymouth-quit.service.d/10-liuqin.conf':
            '[Service]\nExecStart=\n'
            'ExecStart=-/usr/bin/python3 /usr/libexec/liuqin-plymouth-guard quit\n'
            'TimeoutStartSec=8\n',
        'etc/systemd/system/plymouth-quit-wait.service.d/10-liuqin.conf':
            '[Service]\nExecStart=\n'
            'ExecStart=-/usr/bin/python3 /usr/libexec/liuqin-plymouth-guard wait\n'
            'TimeoutStartSec=8\n',
    }
    for name,mode in (('poweroff','shutdown'),('halt','shutdown'),('reboot','reboot')):
        files['etc/systemd/system/plymouth-'+name+'.service.d/30-liuqin-orientation.conf']=(
            '[Service]\nEnvironment="LIUQIN_PLYMOUTH_CMDLINE=rhgb quiet"\n'
            'EnvironmentFile=-/run/liuqin-splash-orientation/plymouth.env\n'
            'ExecStartPre=-/usr/bin/python3 /usr/libexec/liuqin-splash-orientation prepare\n'
            'ExecStart=\nExecStart='+daemon+' --mode='+mode+' --attach-to-session '
            '--kernel-command-line=${LIUQIN_PLYMOUTH_CMDLINE}\n')
    return files


def configure_splash(root, brand='Fedora'):
    from rootfs_common import write_config

    install_themes(root, brand)
    daemon = '/usr/sbin/plymouthd' if (root/'usr/sbin/plymouthd').is_file() and not (root/'usr/bin/plymouthd').is_file() else '/usr/bin/plymouthd'
    for name, content in boot_splash_files(daemon).items():
        write_config(root, name, content)
    units = root/'etc/systemd/system'
    links = {'graphical.target.wants/liuqin-splash-orientation.service': '../liuqin-splash-orientation.service'}
    for target, name in (('sysinit', 'start'), ('multi-user', 'quit'), ('multi-user', 'quit-wait')):
        unit = 'plymouth-'+name+'.service'
        links[target+'.target.wants/'+unit] = '/usr/lib/systemd/system/'+unit
    for name, target in links.items():
        link = units/name
        link.parent.mkdir(parents=True, exist_ok=True)
        link.unlink(missing_ok=True)
        link.symlink_to(target)


def read_runtime_manifest(runtime):
    manifest = json.loads((Path(runtime)/'runtime.json').read_text())
    if not isinstance(manifest, dict) or not isinstance(manifest.get('firmware_splash'), bool):
        raise ValueError('runtime.json must explicitly set firmware_splash to true or false')
    return manifest


def supports_firmware(runtime, kernel_config):
    if runtime is None:
        return False
    manifest = read_runtime_manifest(runtime)
    config = Path(kernel_config).read_text().splitlines()
    return manifest['firmware_splash'] and 'CONFIG_BACKLIGHT_KTZ8866=m' in config


def bootargs(text, enabled):
    if not enabled:
        return text.strip()
    words = text.split()
    output = []
    for word in words:
        if word.startswith('initcall_blacklist='):
            names = [n for n in word.split('=', 1)[1].split(',') if n != 'simplefb_driver_init']
            if names:
                output.append('initcall_blacklist='+','.join(names))
        elif word.startswith('fbcon='):
            if word != 'fbcon=map:9':
                raise ValueError('firmware splash requires fbcon=map:9')
            if word not in output:
                output.append(word)
        else:
            output.append(word)
    if 'fbcon=map:9' not in output:
        output.append('fbcon=map:9')
    for option in ('liuqin.firmware_splash=1', 'liuqin.splash_orientation=1'):
        key = option.split('=', 1)[0]
        if any(w.startswith(key+'=') and w != option for w in output):
            raise ValueError('conflicting splash boot option: '+key)
        if option not in output:
            output.append(option)
    return ' '.join(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--runtime', type=Path)
    parser.add_argument('--kernel-config', type=Path)
    parser.add_argument('--bootargs')
    args = parser.parse_args()
    if args.root is not None:
        install_themes(args.root)
    else:
        if args.kernel_config is None or args.bootargs is None:
            parser.error('bootargs selection needs --kernel-config and --bootargs')
        print(bootargs(args.bootargs, supports_firmware(args.runtime, args.kernel_config)))
