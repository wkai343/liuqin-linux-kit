#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble an official Fedora ARM64 system in a private mount namespace."""
import argparse
import json
import os
import re
import signal
import time
from pathlib import Path
import shutil
import subprocess
import sys

PROJECT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(PROJECT/'build/lib'))
from source_build import mounted_root, sha, arm64_execution
from fedora_oci import extract as extract_oci
from device_overlay import SENSOR_CLAIM_RULE, stage_sensor_policy
from shell_defaults import check_skeleton, ensure as ensure_shell_defaults
from splash_assets import install_themes
import fedora_libcamera
import fedora_pipewire_libcamera
import fedora_kamoso
import fedora_ffmpeg
import fedora_obs
import firefox_media
import rootfs_common as common

RUNTIME_PACKAGES=['systemd','systemd-udev','systemd-pam','dbus-broker','dbus-daemon','python3','kmod','gdisk','e2fsprogs',
                  'libcap','tar','gzip','coreutils','which','ca-certificates','glib2','alsa-lib',
                  'glibc-langpack-en','glibc-langpack-zh']
DEVICE_PACKAGES=['btrfs-progs','NetworkManager','NetworkManager-wifi','wpa_supplicant','wireless-regdb','iw','iproute',
                 'bluez','chrony','sudo','systemd-resolved','polkit','upower','qrtr-libs','libqrtr-glib','protobuf-c',
                 'libqmi','libgudev','iio-sensor-proxy','pipewire','pipewire-pulseaudio',
                 'pipewire-alsa','wireplumber','alsa-ucm','alsa-utils','libcanberra',
                 'python3-gobject-base','python3-dbus','selinux-policy-targeted','policycoreutils']
# Fedora keeps KWin's upstream licenses in -doc; retain it explicitly.
PLASMA_PACKAGES=['plasma-desktop','plasma-workspace','kwin','kwin-doc','plasma-login-manager','plasma-nm',
                 'plasma-pa','polkit-kde','powerdevil','kscreen','bluedevil','xdg-desktop-portal-kde',
                 'ksystemstats','plasma-keyboard','qt6-qtvirtualkeyboard','qt6-qtwayland','mesa-dri-drivers',
                 'mesa-vulkan-drivers','konsole','dolphin','qt6-qtlocation','qt6-qtpositioning',
                 'kf6-kirigami','kf6-kirigami-addons','kf6-kitemmodels','kf6-kcmutils','kf6-ksvg',
                 'zram-generator','zram-generator-defaults','ocean-sound-theme','sound-theme-freedesktop']
FIRST_BOOT_PACKAGES=['plasma-setup','shadow-utils']
MANUAL_PACKAGES=['bash','coreutils','coreutils-common','systemd','util-linux','util-linux-core',
                'shadow-utils','procps-ng','psmisc','openssh','openssh-clients','openssh-server',
                'iproute','iputils','curl','wget','rsync','nano','less','fastfetch','man-db','mandoc']


def enable_documentation(root):
    # The official container base omits docs. A desktop should retain manuals
    # during this build and future on-device DNF transactions.
    path=root/'etc/dnf/dnf.conf'
    text=path.read_text() if path.exists() else '[main]\n'
    def flags(match):
        remaining=[flag for flag in re.split(r'[,\s]+',match[2].strip()) if flag and flag!='nodocs']
        comment=(' '+match[3]) if match[3] else ''
        return match[1]+','.join(remaining)+comment
    text=re.sub(r'^([ \t]*tsflags[ \t]*=[ \t]*)([^#;\n]*)([^\n]*)$',flags,text,flags=re.M|re.I)
    common.write_config(root,'etc/dnf/dnf.conf',text)
    common.write_config(root,'etc/rpm/macros.liuqin','%_install_langs all\n%_excludedocs 0\n')


def restore_core_manpages(root):
    installed=set(chroot(root,['rpm','-qa','--qf','%{NAME}\n'],capture_output=True,text=True).stdout.splitlines())
    names=[name for name in MANUAL_PACKAGES if name in installed]
    def missing():
        if not names:return []
        listing=chroot(root,['rpm','-q','--qf','[%{=NAME}\t%{FILENAMES}\t%{FILEFLAGS}\n]',*names],capture_output=True,text=True).stdout
        absent=set()
        for line in listing.splitlines():
            name,path,file_flags=line.split('\t')
            # RPM ghost entries describe runtime-generated/optional files;
            # mandoc's makewhatis alias is one, not a missing payload page.
            if int(file_flags)&64:continue
            if path.startswith('/usr/share/man/') and not os.path.lexists(root/path.lstrip('/')):absent.add(name)
        return sorted(absent)
    absent=missing()
    if absent:
        # A pinned OCI base can contain an older update no longer in repo
        # metadata. Upgrade first, then reinstall only still-missing manuals.
        dnf(root,'upgrade',*absent)
        remaining=missing()
        if remaining:dnf(root,'reinstall',*remaining)
        if missing():raise ValueError('基础命令手册恢复不完整。')
        print('已补齐基础命令手册：'+', '.join(absent),flush=True)


def clean_ssh_identity(root):
    # Keys belong to an installed tablet, never to a reusable rootfs image.
    for path in (root/'etc/ssh').glob('ssh_host_*'):
        if path.is_file() or path.is_symlink():path.unlink()


def configure_flatpak(root):
    if not (root/'usr/bin/flatpak').is_file():return
    try:
        chroot(root,['flatpak','--system','remote-add','--if-not-exists','--from',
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


def configure_firefox_languages(root):
    # Expose the distro's existing Chinese XPIs through Firefox's system
    # extension directory. No network download or profile rewrite is needed.
    base=root/'usr/lib64/firefox'
    if not (base/'firefox').is_file():return
    directory=base/'browser/extensions'
    if not directory.resolve().is_relative_to(root.resolve()):
        raise ValueError('Firefox 语言目录离开根文件系统。')
    for locale in ('zh-CN','zh-TW'):
        name='langpack-'+locale+'@firefox.mozilla.org.xpi'
        source=base/'langpacks'/name
        if not source.is_file():continue
        if not source.resolve().is_relative_to(root.resolve()):
            raise ValueError('Firefox 语言包离开根文件系统。')
        directory.mkdir(parents=True,exist_ok=True)
        target=directory/name
        if not target.exists() and not target.is_symlink():
            target.symlink_to('../../langpacks/'+name)


def compile_snapshot_schema(root):
    # The overlay is copied after RPM's GLib schema trigger has run.
    schemas = root/'usr/share/glib-2.0/schemas'
    if ((schemas/'org.gnome.Snapshot.gschema.xml').is_file()
            and (schemas/'90-liuqin-snapshot.gschema.override').is_file()):
        chroot(root, ['glib-compile-schemas', '/usr/share/glib-2.0/schemas'])


def configure_login_output(root):
    # KWin returns to the manual transform when tablet-mode rotation stops.
    # The DSI panel is natively portrait; the pogo keyboard sits on its right.
    # Supply a greeter-only fallback, keeping user-saved output settings first.
    defaults=[dict(name='outputs',data=[dict(connectorName='DSI-1',
        transform='Rotated270',autoRotation='InTabletMode',scale=2)]),
        dict(name='setups',data=[])]
    common.write_config(root,'usr/share/liuqin/plasma-login/kwinoutputconfig.json',
                        json.dumps(defaults,indent=2)+'\n')
    # Official Plasma Setup and new desktop accounts use the same static
    # panel default. Seed KWin's otherwise flat 100% light curve from the
    # stock vendor resource. Existing per-user configurations take precedence.
    reference=json.loads((PROJECT/'build/rootfs/liuqin-auto-brightness.json').read_text())
    levels=[0]+reference['config_autoBrightnessLevels']
    values=reference['config_autoBrightnessLcdBacklightValues']
    if (len(levels)!=len(values) or len(values)<2 or
        any(not isinstance(v,int) or isinstance(v,bool) for v in levels+values) or
        any(a>=b for a,b in zip(levels,levels[1:])) or
        any(a>b for a,b in zip(values,values[1:])) or
        not 0<values[0]<=values[-1]<=255):
        raise ValueError('Invalid liuqin ambient-light reference curve')
    defaults[0]['data'][0].update(automaticBrightness=True,
        autoBrightnessCurve=[[lux,value/255] for lux,value in zip(levels,values)])
    common.write_config(root,'etc/xdg/kwinoutputconfig.json',json.dumps(defaults,indent=2)+'\n')
    common.write_config(root,'usr/share/liuqin/auto-brightness-reference.json',
                        json.dumps(reference,indent=2)+'\n')
    common.write_config(root,'usr/lib/systemd/user/plasma-login-kwin_wayland.service.d/10-liuqin-display.conf',
        '[Service]\nEnvironment="XDG_CONFIG_DIRS=/usr/share/liuqin/plasma-login:%h/.config/kdedefaults:/etc/xdg"\n')


def configure_input(root):
    common.write_config(root,'etc/xdg/kwinrc',
        '[Wayland]\nInputMethod=/usr/share/applications/org.kde.plasma.keyboard.desktop\nVirtualKeyboardEnabled=true\n')
    if not (root/'usr/bin/fcitx5').is_file():return
    common.write_config(root,'etc/xdg/fcitx5/profile',
        '[Groups/0]\nName=Default\nDefault Layout=us\nDefaultIM=pinyin\n'
        '[Groups/0/Items/0]\nName=keyboard-us\nLayout=\n'
        '[Groups/0/Items/1]\nName=pinyin\nLayout=\n[GroupOrder]\n0=Default\n')
    env=(PROJECT/'build/rootfs/fedora-input-env.sh').read_text()
    common.write_config(root,'etc/xdg/plasma-workspace/env/90-liuqin-fcitx5.sh',env)
    (root/'etc/xdg/plasma-workspace/env/90-liuqin-fcitx5.sh').chmod(0o755)
    common.write_config(root,'etc/profile.d/90-liuqin-fcitx5.sh',env)
    # Native Wayland Fcitx must be started by KWin when selected, rather than
    # racing the touch keyboard for the compositor's input-method socket.
    common.write_config(root,'usr/libexec/liuqin-fcitx5-autostart',
        '#!/bin/sh\n[ "${XDG_SESSION_TYPE:-}" = x11 ] || exit 0\nexec /usr/bin/fcitx5\n')
    (root/'usr/libexec/liuqin-fcitx5-autostart').chmod(0o755)
    common.write_config(root,'etc/xdg/autostart/org.fcitx.Fcitx5.desktop',
        '[Desktop Entry]\nType=Application\nName=Fcitx 5 (X11)\n'
        'Exec=/usr/libexec/liuqin-fcitx5-autostart\nTryExec=fcitx5\nNoDisplay=true\nOnlyShowIn=KDE;\n')
    # GTK's Wayland backend prefers its native text-input module; these
    # template settings select Fcitx for legacy GTK applications on X11.
    common.write_config(root,'etc/skel/.gtkrc-2.0','gtk-im-module="fcitx"\n')
    common.write_config(root,'etc/skel/.config/gtk-3.0/settings.ini','[Settings]\ngtk-im-module=fcitx\n')
    common.write_config(root,'etc/skel/.config/gtk-4.0/settings.ini','[Settings]\ngtk-im-module=fcitx\n')


def chroot(root, command, **kwargs):
    env=dict(os.environ,PATH='/usr/sbin:/usr/bin:/sbin:/bin',LC_ALL='C.UTF-8')
    variables=['PATH=/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL=C.UTF-8','HOME=/root']
    for name in ('http_proxy','https_proxy','no_proxy','HTTP_PROXY','HTTPS_PROXY','NO_PROXY'):
        if os.environ.get(name):variables.append(name+'='+os.environ[name])
    return subprocess.run([shutil.which('chroot'),str(root),'/usr/bin/env','-i',
        *variables,*command],env=env,check=True,**kwargs)


def dnf(root, *args, weak_deps=False, weak_excludes=()):
    # Keep build downloads off slow automatically selected mirrors. These
    # command-line overrides never replace the installed system's repo files
    # or disable the repositories' package signature checks.
    options=['--setopt=install_weak_deps='+str(weak_deps),
             '--setopt=localpkg_gpgcheck=False','--setopt=optional_metadata_types=',
             '--setopt=zchunk=False',
             '--setopt=fedora.metalink=','--setopt=fedora.mirrorlist=',
             '--setopt=fedora.baseurl=https://dl.fedoraproject.org/pub/fedora/linux/releases/$releasever/Everything/$basearch/os/',
             '--setopt=updates.metalink=','--setopt=updates.mirrorlist=',
             '--setopt=updates.baseurl=https://dl.fedoraproject.org/pub/fedora/linux/updates/$releasever/Everything/$basearch/']
    if weak_deps and weak_excludes:
        options.append('--setopt=exclude_from_weak='+','.join(weak_excludes))
    return chroot(root,['dnf','-y',*options,*args])


def check_systemd_runtime(root):
    # Some container bases only contain systemd-libs until the runtime step.
    if not (root/'usr/bin/systemctl').is_file():return
    try:
        chroot(root,['systemctl','--global','--no-pager','--no-legend','list-unit-files'],
               stdout=subprocess.DEVNULL,timeout=30)
    except (subprocess.CalledProcessError,subprocess.TimeoutExpired) as error:
        raise ValueError('ARM64 systemctl 运行检查失败；请运行 devbox run doctor，确认 QEMU 已包含 64 位挂载标识修复。') from error


def desktop_dnf(root, data, *args):
    # Desktop applications need their recommended integrations. Avoid pulling
    # deliberately removed packages back through Recommends or Supplements;
    # this does not filter strong dependencies or explicit install requests.
    return dnf(root,*args,weak_deps=True,weak_excludes=data.get('remove',[]))


def install_kernel_packages(root, packages):
    # Cached desktops may predate new boot-tool dependencies (e.g. zstandard).
    # Keep the offline RPM path when the entire transaction is satisfiable;
    # otherwise let DNF resolve the local packages' declared dependencies.
    try:
        chroot(root,['rpm','-Uvh','--replacepkgs','--test',*packages],
               capture_output=True,text=True)
    except subprocess.CalledProcessError:
        print('内核包预检未通过，使用 DNF 解析并补齐所需依赖……',flush=True)
        dnf(root,'install',*packages)
    else:
        chroot(root,['rpm','-Uvh','--replacepkgs',*packages])


def install_desktop_packages(root, data, local_packages=()):
    desktop_dnf(root,data,'install',*DEVICE_PACKAGES,*PLASMA_PACKAGES,*data.get('packages',[]),
        *(FIRST_BOOT_PACKAGES if data['first_boot_setup'] else []),
        *(['dnf5-plugins'] if fedora_ffmpeg.selected(data) or fedora_libcamera.selected(data) or 'kamoso' in data.get('packages', []) else []),*local_packages)
    desktop_dnf(root,data,'install','--allowerasing','fedora-release-kde','fedora-release-identity-kde')


def check_desktop_runtime(root, *, first_boot_setup=False):
    # A successful package transaction alone does not verify the login session.
    # Probe the actual ARM64 session bus and PAM
    # loader before publishing; the Wi-Fi identity helper also needs iproute.
    # PowerDevil talks to UPower over D-Bus, so shared-library dependencies
    # alone do not guarantee that battery reporting is available.
    required=['usr/bin/dbus-run-session','usr/lib64/security/pam_systemd.so',
                 'usr/sbin/ip','usr/bin/startplasma-wayland','usr/bin/startplasma-login-wayland',
                 'usr/bin/ksystemstats',
                 'usr/lib64/liuqin/qt6/plugins/ksystemstats/ksystemstats_plugin_gpu.so',
                 'usr/lib/systemd/user/plasma-ksystemstats.service.d/50-liuqin-gpu.conf',
                 'usr/bin/upower','usr/libexec/upowerd','usr/lib/systemd/system/upower.service',
                 'usr/share/dbus-1/system-services/org.freedesktop.UPower.service']
    if first_boot_setup:
        required += ['usr/libexec/plasma-setup','usr/libexec/plasma-setup-bootutil',
                     'usr/lib/systemd/system/plasma-setup.service']
    for name in required:
        path=root/name
        if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError('Fedora 桌面运行组件缺失：'+name)
    chroot(root,['/usr/bin/dbus-run-session','--','/usr/bin/true'],timeout=30)
    chroot(root,['/usr/bin/python3','-c',
        'import ctypes; ctypes.CDLL("/usr/lib64/security/pam_systemd.so")'],timeout=30)
    chroot(root,['/usr/bin/python3','-c',
        'import ctypes; ctypes.CDLL("/usr/lib64/liuqin/qt6/plugins/ksystemstats/ksystemstats_plugin_gpu.so")'],timeout=30)
    chroot(root,['/usr/sbin/ip','-Version'],timeout=30)
    # --version prints both client and daemon versions, requiring a live
    # system bus. The image assembly namespace deliberately has none.
    # --help still checks each executable's loader and libraries without
    # starting UPower or inspecting the build host's power devices.
    for binary in ('/usr/bin/upower','/usr/libexec/upowerd'):
        chroot(root,[binary,'--help'],timeout=30,stdout=subprocess.DEVNULL)

    if any((root/'usr/bin'/app).is_file() for app in ('kamoso', 'snapshot')):
        # Inspect the target plugin without a camera, session bus or registry cache.
        info = chroot(root, ['/usr/bin/env', 'GST_PLUGIN_SYSTEM_PATH_1_0=', 'GST_REGISTRY=/dev/null',
                            '/usr/bin/gst-inspect-1.0', '/usr/lib64/gstreamer-1.0/libgstpipewire.so'],
                      timeout=30, capture_output=True, text=True)
        features = {line.partition(':')[0].strip() for line in info.stdout.splitlines()}
        missing = {'pipewiresrc', 'pipewiredeviceprovider'} - features
        if missing:
            raise ValueError('桌面相机缺少 GStreamer PipeWire 组件 ' + ', '.join(sorted(missing)))


def boot_splash_files():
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
            'ExecStart=\nExecStart=/usr/bin/plymouthd --mode='+mode+' --attach-to-session '
            '--kernel-command-line=${LIUQIN_PLYMOUTH_CMDLINE}\n')
    return files


def configure(root, data, output):
    check_skeleton(root/'etc/skel')
    configure_flatpak(root)
    configure_input(root)
    configure_login_output(root)
    configure_firefox_languages(root)
    if fedora_ffmpeg.selected(data):firefox_media.install(root)
    compile_snapshot_schema(root)
    common.write_config(root,'etc/hostname',data['hostname']+'\n')
    common.write_config(root,'etc/hosts','127.0.0.1 localhost\n127.0.1.1 '+data['hostname']+'\n::1 localhost\n')
    common.write_config(root,'etc/locale.conf','LANG=en_US.UTF-8\n')
    common.write_config(root,'etc/liuqin-native-root','liuqin-native-root-v1\n')
    units=root/'etc/systemd/system';units.mkdir(parents=True,exist_ok=True)
    def link(name, value):
        path=units/name;path.parent.mkdir(parents=True,exist_ok=True)
        if path.exists() or path.is_symlink():path.unlink()
        path.symlink_to(value)
    link('basic.target.requires/liuqin-storage-guard.service','../liuqin-storage-guard.service')
    common.remove_desktop_rescue_activation(root)
    # Factory data is created by the distro-neutral RAM installer. Label that
    # narrow data set in Fedora before any service consumes it; installer.img
    # remains independent of the target distribution and its SELinux policy.
    common.write_config(root,'etc/systemd/system/liuqin-private-labels.service',
        '[Unit]\nDescription=Label Liuqin factory data with the Fedora policy\n'
        'DefaultDependencies=no\nRequires=liuqin-storage-guard.service\n'
        'After=local-fs.target liuqin-storage-guard.service\nBefore=basic.target\n'
        '[Service]\nType=oneshot\nRemainAfterExit=yes\n'
        'ExecStart=/usr/sbin/setfiles -F /etc/selinux/targeted/contexts/files/file_contexts '
        '/usr/lib/firmware/cirrus /var/lib/liuqin-private /var/lib/liuqin-sensors\n')
    link('basic.target.requires/liuqin-private-labels.service','../liuqin-private-labels.service')
    link('multi-user.target.wants/liuqin-slpi.service','../liuqin-slpi.service')
    link('multi-user.target.wants/iio-sensor-proxy.service','/usr/lib/systemd/system/iio-sensor-proxy.service')
    link('graphical.target.wants/liuqin-backlight-default.service','../liuqin-backlight-default.service')
    link('multi-user.target.wants/liuqin-display-policy.service','../liuqin-display-policy.service')
    if (root/'usr/lib/systemd/system/liuqin-front-calibration.service').is_file():
        link('multi-user.target.wants/liuqin-front-calibration.service',
             '/usr/lib/systemd/system/liuqin-front-calibration.service')
    if (root/'usr/lib/systemd/system/liuqin-rear-calibration.service').is_file():
        link('multi-user.target.wants/liuqin-rear-calibration.service',
             '/usr/lib/systemd/system/liuqin-rear-calibration.service')
    link('display-manager.service','/usr/lib/systemd/system/plasmalogin.service')
    link('graphical.target.wants/plasmalogin.service','/usr/lib/systemd/system/plasmalogin.service')
    link('default.target','/usr/lib/systemd/system/graphical.target')
    if 'plymouth' in data.get('packages',[]):
        install_themes(root)
        for name,content in boot_splash_files().items():common.write_config(root,name,content)
        link('graphical.target.wants/liuqin-splash-orientation.service',
             '../liuqin-splash-orientation.service')
        for target,name in (('sysinit','start'),('multi-user','quit'),('multi-user','quit-wait')):
            link(target+'.target.wants/plymouth-'+name+'.service','/usr/lib/systemd/system/plymouth-'+name+'.service')
    for name in ('NetworkManager','bluetooth','chronyd','systemd-resolved'):
        link('multi-user.target.wants/'+name+'.service','/usr/lib/systemd/system/'+name+'.service')
    if (root/'usr/lib/systemd/system/sshd.service').is_file():
        services=['sshd.service']
        if (root/'usr/lib/systemd/system/sshd.socket').is_file():services.append('sshd.socket')
        chroot(root,['systemctl','--no-reload','disable',*services])
    common.write_config(root,'etc/systemd/logind.conf.d/90-liuqin.conf','[Login]\nHandlePowerKey=suspend\n')
    chroot(root,['systemd-sysusers'])
    if data['first_boot_setup']:
        regular=[line.split(':')[0] for line in (root/'etc/passwd').read_text().splitlines()
                 if 1000<=int(line.split(':')[2])<=60000]
        if regular or (root/'etc/plasma-setup-done').exists():raise ValueError('首次初始化镜像已有普通账号或完成标记。')
        common.write_config(root,'etc/xdg/plasmasetuprc','[Accounts]\nUserGroups=wheel\n')
        chroot(root,['usermod','--lock','root']);chroot(root,['useradd','-D','-s','/bin/bash'])
        link('multi-user.target.wants/plasma-setup.service','/usr/lib/systemd/system/plasma-setup.service')
    else:
        original=common.chroot;common.chroot=chroot
        try:common.configure_account(root,data,output,admin_group='wheel')
        finally:common.chroot=original
        entry=next(line.split(':') for line in (root/'etc/passwd').read_text().splitlines()
                   if line.split(':',1)[0]==data['user'])
        ensure_shell_defaults(root/entry[5].lstrip('/'),root/'etc/skel',int(entry[2]),int(entry[3]))
        common.write_config(root,'etc/plasma-setup-done','preconfigured\n')
    # Require a supported SELinux policy, rather than silently disabling Fedora's MAC.
    common.write_config(root,'etc/selinux/config','SELINUX=enforcing\nSELINUXTYPE=targeted\n')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('runtime','apps','extract','sensors','kernel-files','stats','fingerprint','splash','charger','ffmpeg','obs-v4l2','libcamera','pipewire-libcamera','kamoso'))
    parser.add_argument('--archive',type=Path,required=True);parser.add_argument('--archive-sha256',required=True)
    parser.add_argument('--out',type=Path,required=True);parser.add_argument('--recipe',type=Path)
    parser.add_argument('--rpms',type=Path);parser.add_argument('--rom-sensors',type=Path)
    parser.add_argument('--jobs',type=int,default=12)
    parser.add_argument('--stats-source',type=Path)
    parser.add_argument('--kamoso-source',type=Path)
    parser.add_argument('--kamoso-bundle',type=Path)
    parser.add_argument('--libcamera-source',type=Path)
    parser.add_argument('--libcamera-bundle',type=Path)
    parser.add_argument('--require-libcamera',action='store_true')
    parser.add_argument('--pipewire-libcamera-source',type=Path)
    parser.add_argument('--pipewire-libcamera-bundle',type=Path)
    parser.add_argument('--require-pipewire-libcamera',action='store_true')
    parser.add_argument('--ffmpeg-source',type=Path)
    parser.add_argument('--ffmpeg-bundle',type=Path)
    parser.add_argument('--require-ffmpeg',action='store_true')
    parser.add_argument('--obs-bundle',type=Path)
    parser.add_argument('--require-obs',action='store_true')
    parser.add_argument('--fingerprint-libfprint-source',type=Path)
    parser.add_argument('--fingerprint-fprintd-source',type=Path)
    args=parser.parse_args()
    if os.geteuid()!=0:parser.error('Fedora 装配需要 root 或完整 UID/GID 映射的用户命名空间。')
    if os.environ.get('LIUQIN_SOURCE_ROOT_NS')!='1':
        subprocess.run(['unshare','--mount','--propagation','private','--pid','--fork',sys.executable,
            str(Path(__file__).resolve()),*sys.argv[1:]],check=True,env=dict(os.environ,LIUQIN_SOURCE_ROOT_NS='1'));return
    output=args.out.resolve()
    if not output.is_relative_to(PROJECT/'out') or output==PROJECT/'out' or output.exists():parser.error('需要 out/ 下的新目录。')
    output.mkdir(parents=True);root=output/'rootfs'
    if args.action=='runtime':extract_oci(args.archive,args.archive_sha256,root)
    else:common.extract(args.archive,args.archive_sha256,root)
    if args.action=='extract':return
    if args.action=='charger':
        from charger_runtime import collect
        with mounted_root(root):
            collect(root, output/'runtime', chroot)
        shutil.rmtree(root)
        return
    with mounted_root(root):check_systemd_runtime(root)
    if args.action=='splash':
        with mounted_root(root):
            enable_documentation(root)
            dnf(root,'install','plymouth','plymouth-theme-spinner','plymouth-plugin-script','fontconfig','systemd-udev')
            install_themes(root)
            collector=root/'tmp/liuqin-plymouth-runtime.py'
            shutil.copyfile(PROJECT/'build/lib/plymouth_runtime.py',collector)
            chroot(root,['python3','/tmp/liuqin-plymouth-runtime.py','--out','/tmp/liuqin-splash-runtime'])
            for name in ('runtime.tar.gz','runtime.json'):
                shutil.copyfile(root/'tmp/liuqin-splash-runtime'/name,output/name)
            from charger_runtime import collect
            collect(root, output/'charger-runtime', chroot)
        shutil.rmtree(root)
        return
    if args.action=='sensors':
        if not args.rom_sensors:parser.error('需要原厂传感器配置。')
        with arm64_execution():
            subprocess.run(['sh',str(PROJECT/'build/scripts/build-liuqin-sensors-stack.sh')],check=True,
                env=dict(os.environ,ROOTFS=str(root),ROM_SENSORS=str(args.rom_sensors),
                         OUT_DIR=str(output/'sensors'),JOBS=str(args.jobs)))
        shutil.copyfile(output/'sensors/artifacts/sensor-stack.tar',output/'sensor-stack.tar');return
    with mounted_root(root):
        enable_documentation(root)
        if args.action=='runtime':
            dnf(root,'install',*RUNTIME_PACKAGES)
            check_systemd_runtime(root)
        elif args.action=='stats':
            if not args.stats_source:parser.error('需要 KSystemStats 源码。')
            from fedora_stats import build
            build(root,args.stats_source,output,args.jobs,chroot,dnf);return
        elif args.action=='kamoso':
            if not args.kamoso_source:parser.error('需要 Fedora Kamoso 源码包。')
            fedora_kamoso.build(root,args.kamoso_source,output,args.jobs,chroot,dnf);return
        elif args.action=='libcamera':
            if not args.libcamera_source:parser.error('需要固定的 Fedora libcamera 源码包。')
            fedora_libcamera.build(root,args.libcamera_source,output,args.jobs,chroot,dnf);return
        elif args.action=='pipewire-libcamera':
            if not args.pipewire_libcamera_source or not args.libcamera_bundle:
                parser.error('摄像头插件需要固定的 PipeWire 源码和配套 libcamera 构建包。')
            fedora_pipewire_libcamera.build(root,args.pipewire_libcamera_source,args.libcamera_bundle,
                                           output,args.jobs,chroot,dnf)
            return
        elif args.action=='ffmpeg':
            if not args.ffmpeg_source:parser.error('需要固定的 Fedora FFmpeg 源码包。')
            fedora_ffmpeg.build(root,args.ffmpeg_source,output,args.jobs,chroot,dnf);return
        elif args.action=='obs-v4l2':
            if not args.ffmpeg_bundle:parser.error('OBS 插件构建需要匹配的 FFmpeg 运行库和开发包。')
            fedora_obs.build(root,args.ffmpeg_bundle,output,args.jobs,chroot,dnf);return
        elif args.action=='fingerprint':
            if not args.fingerprint_libfprint_source or not args.fingerprint_fprintd_source:
                parser.error('需要固定的 libfprint/TOD 与 fprintd 源码。')
            from fedora_fingerprint import build,pack
            payload=build(root,dict(libfprint=args.fingerprint_libfprint_source,
                fprintd=args.fingerprint_fprintd_source),output,args.jobs,chroot,dnf)
            versions=chroot(root,['rpm','-q','--qf','%{NAME} >= %{VERSION}\n',
                'glibc','glib2','libgusb','libgudev','polkit-libs','systemd-libs','openssl-libs'],
                capture_output=True,text=True).stdout.splitlines()
            pack(payload,output,versions);return
        elif args.action in ('apps','kernel-files'):
            if not args.rpms or not args.rpms.is_dir():parser.error('需要已构建的 RPM 目录。')
            if args.action=='apps':
                data=common.recipe(args.recipe,'fedora')
                if fedora_libcamera.selected(data) and not args.libcamera_bundle:
                    parser.error('相机配方需要包含对焦支持的 libcamera 构建包。')
                if fedora_ffmpeg.selected(data) and not args.ffmpeg_bundle:
                    parser.error('含 ffmpeg-free 的配方需要修订版 FFmpeg 构建包。')
                if fedora_obs.selected(data) and not args.obs_bundle:
                    parser.error('含 obs-studio 的配方需要独立 V4L2 插件构建包。')
            staging=root/'tmp/liuqin-packages';staging.mkdir()
            for file in sorted(args.rpms.glob('*.rpm')):shutil.copyfile(file,staging/file.name)
            if args.action=='apps' and 'kamoso' in data['packages']:
                if not args.kamoso_bundle:parser.error('含 Kamoso 的桌面配方需要后摄快门构建包。')
                name=fedora_kamoso.nvr()+'.aarch64.rpm'
                shutil.copyfile(args.kamoso_bundle/name,staging/name)
            if args.action=='apps' and fedora_libcamera.selected(data):
                fedora_libcamera.stage(args.libcamera_bundle,staging,extras=fedora_libcamera.requested_extras(data))
            if args.action=='apps' and fedora_pipewire_libcamera.NAME in data['packages']:
                if not args.pipewire_libcamera_bundle:parser.error('桌面配方需要 PipeWire 摄像头插件构建包。')
                name=fedora_pipewire_libcamera.nvr()+'.aarch64.rpm'
                shutil.copyfile(args.pipewire_libcamera_bundle/name,staging/name)
            if args.action=='apps' and fedora_ffmpeg.selected(data):
                fedora_ffmpeg.stage(args.ffmpeg_bundle,staging)
            if args.action=='apps' and fedora_obs.selected(data):
                fedora_obs.stage(args.obs_bundle,staging)
            packages=['/tmp/liuqin-packages/'+p.name for p in sorted(staging.glob('*.rpm'))]
            if args.action=='kernel-files':
                install_kernel_packages(root,packages)
            else:
                # Resolve the desktop and its exact local libraries together.
                install_desktop_packages(root,data,packages)
            shutil.rmtree(staging)
            if args.action=='apps':
                if data.get('remove'):desktop_dnf(root,data,'remove',*data['remove'])
                if 'kamoso' in data['packages']:
                    chroot(root,['dnf','-y','--disable-repo=*','versionlock','add','kamoso'])
                    fedora_kamoso.check_image(root,chroot)
                    source=fedora_kamoso.nvr()+'.src.rpm'
                    shutil.copyfile(args.kamoso_bundle/source,root/'usr/share/licenses/kamoso'/source)
                restore_core_manpages(root)
                # The standalone builder also accepts previously built sensor RPMs.
                if (root/SENSOR_CLAIM_RULE).is_file():
                    stage_sensor_policy(root)
                if data.get('overlay'):
                    common.overlay(data['overlay'],root)
                    if (Path(data['overlay'])/'usr/share/icons/hicolor').is_dir():
                        chroot(root,['gtk-update-icon-cache','-f','/usr/share/icons/hicolor'])
                configure(root,data,output)
                if fedora_ffmpeg.selected(data):fedora_ffmpeg.configure(root,args.ffmpeg_bundle,chroot)
                if fedora_obs.selected(data):fedora_obs.check_image(root,chroot)
                if fedora_libcamera.selected(data):fedora_libcamera.configure(root,args.libcamera_bundle,chroot,fedora_libcamera.requested_extras(data))
                if fedora_pipewire_libcamera.NAME in data['packages']:
                    source=fedora_pipewire_libcamera.nvr()+'.src.rpm'
                    shutil.copyfile(args.pipewire_libcamera_bundle/source,root/fedora_pipewire_libcamera.LICENSE_DIR/source)
                    fedora_pipewire_libcamera.check_image(root,chroot)
                check_desktop_runtime(root,first_boot_setup=data['first_boot_setup'])
            elif args.require_ffmpeg or (root/fedora_ffmpeg.LICENSE_DIR).exists():
                fedora_ffmpeg.check_image(root,chroot)
            if args.action=='kernel-files' and any((root/'usr/share/licenses/kamoso').glob('kamoso-*.liuqin*.src.rpm')):
                fedora_kamoso.check_image(root,chroot)
            if args.action=='kernel-files' and (args.require_libcamera or (root/fedora_libcamera.LICENSE_DIR).exists()):
                fedora_libcamera.check_image(root,chroot)
            if args.action=='kernel-files' and (args.require_pipewire_libcamera or (root/fedora_pipewire_libcamera.LICENSE_DIR).exists()):
                fedora_pipewire_libcamera.check_image(root,chroot)
            if args.action=='kernel-files' and (args.require_obs or (root/fedora_obs.LICENSE).exists()):
                fedora_obs.check_image(root,chroot)
        inventory=chroot(root,['rpm','-qa','--qf','%{NAME}\t%{VERSION}-%{RELEASE}\t%{ARCH}\n'],capture_output=True).stdout
        (output/'packages.tsv').write_bytes(inventory)
        dnf(root,'clean','all')
    common.write_config(root,'etc/machine-id','');(root/'var/lib/dbus/machine-id').unlink(missing_ok=True)
    clean_ssh_identity(root)
    for directory in (root/'tmp',root/'var/cache/libdnf5'):
        if directory.is_dir():
            for path in directory.iterdir():
                if path.is_dir() and not path.is_symlink():shutil.rmtree(path)
                else:path.unlink()
    if args.action=='kernel-files':return
    subprocess.run(['sh',str(PROJECT/'build/lib/rootfs-archive.sh'),'pack',str(root),str(output/'root.tar.gz')],check=True)
    print('Fedora ARM64 系统装配完成：'+str(output/'root.tar.gz'),flush=True)


if __name__=='__main__':main()
