# SPDX-License-Identifier: MIT
"""Shared target rootfs assembly helpers (no distribution/tool-runtime CLI)."""
import json
import os
from bisect import bisect_left
from pathlib import Path
import re
import secrets
import signal
import time
import shutil
import stat
import subprocess

from source_build import sha
from device_overlay import display_defaults

PROJECT = Path(__file__).resolve().parents[2]


def recipe(path, distribution='fedora'):
    data = json.loads(Path(path).read_text())
    if not isinstance(data, dict) or data.get('distribution') != distribution or distribution not in ('fedora', 'archlinuxarm', 'debian') or data.get('desktop') != 'plasma':
        raise ValueError('需要受支持发行版的 Plasma 配方。')
    for field in ('packages','remove'):
        values = data.get(field, [])
        pattern = r'[A-Za-z0-9][A-Za-z0-9+._-]*(?:=[A-Za-z0-9.+:~_-]+)?'
        if distribution == 'fedora' and field == 'packages':
            pattern += r'|@[A-Za-z0-9][A-Za-z0-9_-]*'
        if not isinstance(values, list) or any(not isinstance(name,str) or not re.fullmatch(pattern,name) for name in values):
            raise ValueError(field + ' 必须是软件包名称列表。')
    if set(data.get('remove',[])) & {'systemd','systemd-sysv','systemd-udev','udev','sudo','python3','kmod','network-manager','NetworkManager'}:
        raise ValueError('不能移除必要的启动或管理组件。')
    if not isinstance(data.get('first_boot_setup'), bool):
        raise ValueError('配方必须显式设置 first_boot_setup 为 true 或 false。')
    if distribution == 'debian':
        if any('=' in name for name in data.get('remove', [])):
            raise ValueError('Debian remove 需要不含版本的软件包名称。')
        required = {'apt', 'dpkg', 'kde-plasma-desktop', 'plasma-desktop', 'plasma-workspace',
                    'plasma-login-manager', 'plasma-keyboard', 'kwin-wayland', 'qt6-virtualkeyboard-plugin',
                    'accountsservice', 'polkitd', 'passwd', 'iio-sensor-proxy', 'systemd-resolved',
                    'btrfs-progs', 'e2fsprogs', 'python3-zstandard', 'liuqin-firmware',
                    'liuqin-device-support', 'liuqin-sensors', 'liuqin-device-base'}
        if required.intersection(data.get('remove', [])):
            raise ValueError('不能移除 Debian 的系统、登录或设备组件。')
    if distribution == 'archlinuxarm':
        protected = {'base', 'systemd', 'pacman', 'archlinuxarm-keyring', 'sudo', 'python', 'kmod',
                     'networkmanager', 'btrfs-progs', 'plasma-desktop', 'plasma-workspace',
                     'plasma-login-manager', 'plasma-keyboard', 'iio-sensor-proxy'}
        if 'plymouth' in data.get('packages', []):
            protected.update(('plymouth', 'python-dbus'))
        if protected.intersection(data.get('remove', [])):
            raise ValueError('不能移除 Arch Linux ARM 的系统、登录或设备组件。')
    data.setdefault('hostname','liuqin')
    if data['first_boot_setup']:
        if data.get('user') is not None or data.get('password_file') is not None:
            raise ValueError('首次开机创建账号时，不要设置 user 或 password_file。')
        protected={'plasma-workspace','plasma-setup','plasma-login-manager','kwin','plasma-keyboard','qt6-qtvirtualkeyboard'}
        if distribution == 'archlinuxarm':
            protected.update(('qt6-virtualkeyboard', 'shadow', 'polkit'))
        if set(data.get('remove',[])) & protected:
            raise ValueError('不能移除首次初始化所需的组件。')
    elif not isinstance(data.get('user'),str) or not re.fullmatch(r'[a-z_][a-z0-9_-]{0,30}',data['user']) or data['user'] in ('root','fastrpc','plasma-setup'):
        raise ValueError('需要有效的普通用户名称。')
    if not isinstance(data['hostname'],str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}',data['hostname']): raise ValueError('主机名无效。')
    for name in ('overlay','password_file'):
        if data.get(name) is not None:
            if not isinstance(data[name],str) or not data[name]: raise ValueError(name + ' 必须是路径或 null。')
            path = Path(data[name]).expanduser()
            data[name] = str(path.resolve() if path.is_absolute() else (PROJECT/path).resolve())
    return data


def extract(archive, expected, root):
    archive, root = Path(archive), Path(root)
    if root.exists() or sha(archive) != expected: raise ValueError('基础归档校验失败或目标已存在。')
    root.parent.mkdir(parents=True,exist_ok=True)
    subprocess.run(['sh',str(PROJECT/'build/lib/rootfs-archive.sh'),'extract',str(root),str(archive)],check=True)


def kwin_brightness_curve(curve, *, fixed_brightness_steps=False):
    if not fixed_brightness_steps:
        return [[lux, value / 255] for lux, value in curve]

    # KWin 6.7 stores one lux threshold at each 10% brightness step.
    # Invert the panel reference using interpolation between its 8-bit values.
    values = [value for lux, value in curve]
    if not 0 < values[0] < 25.5 or values[-1] != 255:
        raise ValueError('Panel reference must cover the 10% to 100% brightness thresholds')
    thresholds = []
    for step in range(1, 11):
        target = 255 * step / 10
        index = bisect_left(values, target)
        low_lux, low = curve[index - 1]
        high_lux, high = curve[index]
        thresholds.append(low_lux + (high_lux - low_lux) * (target - low) / (high - low))
    # Anchor the first segment at the panel's nonzero minimum at 0 lux.
    zero_percent = -thresholds[0] * values[0] / (25.5 - values[0])
    return [zero_percent, *thresholds]


def configure_login_output(root, *, fixed_brightness_steps=False):
    panel, curve = display_defaults(root)
    degrees = panel['keyboard_rotation_degrees']
    output = dict(connectorName=panel['internal_connector'],
                  transform=f'Rotated{degrees}' if degrees else 'Normal',
                  autoRotation='InTabletMode', scale=panel['scale'])
    defaults = [dict(name='outputs', data=[output]), dict(name='setups', data=[])]
    write_config(root,'usr/share/liuqin/plasma-login/kwinoutputconfig.json',
                        json.dumps(defaults,indent=2)+'\n')
    # Only the setup and desktop sessions receive the learned-brightness seed.
    output.update(automaticBrightness=True,
                  autoBrightnessCurve=kwin_brightness_curve(curve, fixed_brightness_steps=fixed_brightness_steps))
    write_config(root,'etc/xdg/kwinoutputconfig.json',json.dumps(defaults,indent=2)+'\n')
    write_config(root,'usr/lib/systemd/user/plasma-login-kwin_wayland.service.d/10-liuqin-display.conf',
        '[Service]\nEnvironment="XDG_CONFIG_DIRS=/usr/share/liuqin/plasma-login:%h/.config/kdedefaults:/etc/xdg"\n')


def configure_input(root):
    write_config(root,'etc/xdg/kwinrc',
        '[Wayland]\nInputMethod=/usr/share/applications/org.kde.plasma.keyboard.desktop\nVirtualKeyboardEnabled=true\n')
    if not (root/'usr/bin/fcitx5').is_file():return
    write_config(root,'etc/xdg/fcitx5/profile',
        '[Groups/0]\nName=Default\nDefault Layout=us\nDefaultIM=pinyin\n'
        '[Groups/0/Items/0]\nName=keyboard-us\nLayout=\n'
        '[Groups/0/Items/1]\nName=pinyin\nLayout=\n[GroupOrder]\n0=Default\n')
    env=(PROJECT/'build/rootfs/fedora-input-env.sh').read_text()
    write_config(root,'etc/xdg/plasma-workspace/env/90-liuqin-fcitx5.sh',env)
    (root/'etc/xdg/plasma-workspace/env/90-liuqin-fcitx5.sh').chmod(0o755)
    write_config(root,'etc/profile.d/90-liuqin-fcitx5.sh',env)
    # Native Wayland Fcitx must be started by KWin when selected, rather than
    # racing the touch keyboard for the compositor's input-method socket.
    write_config(root,'usr/libexec/liuqin-fcitx5-autostart',
        '#!/bin/sh\n[ "${XDG_SESSION_TYPE:-}" = x11 ] || exit 0\nexec /usr/bin/fcitx5\n')
    (root/'usr/libexec/liuqin-fcitx5-autostart').chmod(0o755)
    write_config(root,'etc/xdg/autostart/org.fcitx.Fcitx5.desktop',
        '[Desktop Entry]\nType=Application\nName=Fcitx 5 (X11)\n'
        'Exec=/usr/libexec/liuqin-fcitx5-autostart\nTryExec=fcitx5\nNoDisplay=true\nOnlyShowIn=KDE;\n')
    # GTK's Wayland backend prefers its native text-input module; these
    # template settings select Fcitx for legacy GTK applications on X11.
    write_config(root,'etc/skel/.gtkrc-2.0','gtk-im-module="fcitx"\n')
    write_config(root,'etc/skel/.config/gtk-3.0/settings.ini','[Settings]\ngtk-im-module=fcitx\n')
    write_config(root,'etc/skel/.config/gtk-4.0/settings.ini','[Settings]\ngtk-im-module=fcitx\n')


def chroot(root, command, **kwargs):
    env=dict(os.environ,PATH='/usr/sbin:/usr/bin:/sbin:/bin',LC_ALL='C.UTF-8')
    variables=['PATH=/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL=C.UTF-8','HOME=/root']
    for name in ('http_proxy','https_proxy','no_proxy','HTTP_PROXY','HTTPS_PROXY','NO_PROXY'):
        if os.environ.get(name):variables.append(name+'='+os.environ[name])
    return subprocess.run([shutil.which('chroot'),str(root),'/usr/bin/env','-i',
        *variables,*command],env=env,check=True,**kwargs)


def overlay(source, root):
    source, root = Path(source), Path(root)
    if not source.is_dir(): raise ValueError('rootfs overlay 不存在。')
    # Copy only ordinary configuration files and links, refusing symlink parents.
    for path in sorted(source.rglob('*'),key=lambda p:(len(p.parts),str(p))):
        rel=path.relative_to(source); target=root/rel
        if rel.parts[0] in ('dev','proc','sys','run'): raise ValueError('overlay 不能写入运行时目录。')
        if any(parent.is_symlink() for parent in target.parents if parent != root and root in parent.parents):
            raise ValueError('overlay 目标的父目录含符号链接：'+str(rel))
        if target.is_symlink():
            if path.is_dir():raise ValueError('overlay 目录不能覆盖符号链接：'+str(rel))
            target.unlink()
        if path.is_symlink():
            link=os.readlink(path)
            normalized=os.path.normpath(str(rel.parent/link))
            if link.startswith('/') or normalized=='..' or normalized.startswith('../'):
                raise ValueError('overlay 链接不能离开目标根目录。')
            if target.exists(): raise ValueError('overlay 链接不能覆盖现有文件或目录。')
            target.parent.mkdir(parents=True,exist_ok=True);target.symlink_to(os.readlink(path))
        elif path.is_dir(): target.mkdir(parents=True,exist_ok=True)
        elif path.is_file():
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(path,target)
            target.chmod(stat.S_IMODE(path.stat().st_mode));os.chown(target,0,0)
        else: raise ValueError('overlay 含特殊文件。')


def write_config(root,name,content):
    path=root/name
    if path.is_symlink() or path.resolve()!=path or (path.exists() and not path.is_file()):
        raise ValueError('配置写入路径含链接或特殊文件：'+name)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(content);path.chmod(0o644)


def require_fresh_setup(root):
    marker = root/'etc/plasma-setup-done'
    for line in (root/'etc/passwd').read_text().splitlines():
        if 1000 <= int(line.split(':')[2]) <= 60000:
            raise ValueError('首次初始化镜像已有普通账号：' + line.split(':')[0])
    if marker.exists() or marker.is_symlink():
        raise ValueError('首次初始化镜像已有完成标记。')


def configure_account(root, data, output, admin_group='wheel'):
    user=data['user']; chroot(root,['useradd','-m','-s','/bin/bash','-G',admin_group,user])
    if data.get('password_file'):
        path=Path(data['password_file'])
        if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
            raise ValueError('密码文件必须是仅拥有者可访问的普通文件。')
        password=path.read_text().rstrip('\n')
        if '\n' in password or ':' in password or len(password)<8: raise ValueError('密码文件需要至少 8 字符的单行密码。')
    else:
        alphabet = 'abcdefghjkmnpqrstuvwxyz23456789'
        password = ''.join(secrets.choice(alphabet) for _ in range(8))
    chroot(root,['chpasswd'],input=(user+':'+password+'\n').encode())
    credentials=output/'login.txt'
    fd=os.open(credentials,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as stream:stream.write('user='+user+'\npassword='+password+'\n')
    os.chown(credentials,int(os.environ.get('SUDO_UID',os.getuid())),int(os.environ.get('SUDO_GID',os.getgid())))


def remove_desktop_rescue_activation(root):
    path=Path(root)/'etc/systemd/system/multi-user.target.wants/liuqin-gnome-usb-rescue.service'
    if path.parent.resolve()!=path.parent:
        raise ValueError('Retired USB rescue activation has a symlink parent.')
    if path.is_symlink() and os.readlink(path)=='../liuqin-gnome-usb-rescue.service':
        path.unlink()
    elif path.exists() or path.is_symlink():
        raise ValueError('Review the modified retired desktop USB rescue activation before building.')


def configure_flatpak(root, run):
    if not (root/'usr/bin/flatpak').is_file():return
    try:
        run(root,['flatpak','--system','remote-add','--if-not-exists','--from',
                     'flathub','https://dl.flathub.org/repo/flathub.flatpakrepo'],timeout=120)
    finally:stop_flatpak_agents(root)


def stop_flatpak_agents(root):
    # OSTree's temporary GPG import may leave agents holding /dev/null open.
    # Inspect the target's freshly mounted proc, never the host /proc view.
    proc=root/'proc'
    if not proc.is_dir():return
    stopped=[]
    for process in proc.iterdir():
        if not process.name.isdecimal():continue
        try:
            args=(process/'cmdline').read_bytes().split(b'\0')
            if not any(Path(os.fsdecode(arg)).name=='gpg-agent' for arg in args if arg):continue
            index=args.index(b'--homedir')
            if not args[index+1].startswith(b'/tmp/ostree-gpg-'):continue
            if os.getpid()!=1:raise RuntimeError('Flatpak 密钥导入清理需要独立 PID 命名空间。')
            os.kill(int(process.name),signal.SIGTERM);stopped.append(process)
        except (FileNotFoundError,ProcessLookupError,ValueError,IndexError):continue
    deadline=time.monotonic()+5
    for process in stopped:
        while process.exists():
            try:
                state=next(line for line in (process/'status').read_text().splitlines() if line.startswith('State:'))
                if state.split()[1]=='Z':break
            except FileNotFoundError:break
            if time.monotonic()>deadline:raise RuntimeError('Flatpak 临时签名进程未退出。')
            time.sleep(0.05)
