# SPDX-License-Identifier: MIT
"""Build board-specific pacman packages in disposable Arch ARM64 roots."""
import fcntl
import json
import re
import shutil
import subprocess
from pathlib import Path

from source_build import PROJECT, download, sha, tree_identity

RECIPES = PROJECT/'build/arch-packages'
BUILD = PROJECT/'build'
INPUTS = PROJECT/'inputs'
# Build the board camera library before its PipeWire backend.
GROUPS = {
    'paru': ('paru',), 'liuqin-folio-fw': ('liuqin-folio-fw',),
    'liuqin-fingerprint': ('liuqin-fingerprint',), 'liuqin-ksystemstats-gpu': ('liuqin-ksystemstats-gpu',),
    'libcamera': ('libcamera', 'libcamera-ipa', 'libcamera-tools', 'gst-plugin-libcamera'),
    'liuqin-pipewire-libcamera': ('liuqin-pipewire-libcamera',), 'kamoso': ('kamoso',),
    'ffmpeg': ('ffmpeg',),
    'obs-studio-plugin-liuqin-v4l2': ('obs-studio-plugin-liuqin-v4l2',),
}
DEPENDS = {'liuqin-pipewire-libcamera': ('libcamera',)}


def read(path):
    return json.loads(path.read_text())


def inputs(group):
    result = {}
    extra = {'paru': ['paru.tar.zst'], 'ffmpeg': ['ffmpeg-9.1.tar.xz', 'PKGBUILD.arch', 'chromium.patch'],
             'obs-studio-plugin-liuqin-v4l2': ['obs.tar.gz']}
    for file in extra.get(group, []):
        url, digest = read(RECIPES/'sources.json')[file]
        result[file] = download(url, INPUTS/'arch-packages'/file, digest)
    if group in ('libcamera', 'kamoso', 'ffmpeg'):
        directory = BUILD/group
        info = read(directory/'source.json')
        result['series.json'] = directory/'source.json'
        for patch in info['patches']:
            result[patch] = (directory if group == 'kamoso' else directory/'patches')/patch
        if group != 'ffmpeg':
            result['source.rpm'] = download(info['url'], INPUTS/('libcamera-rpm' if group == 'libcamera' else group)/info['srpm'], info['sha256'])
        if group == 'kamoso':
            for name in ('liuqin-camera-focus', 'liuqin-flashlight-service', 'org.liuqin.Flashlight.service'):
                result[name] = directory/name
    if group == 'liuqin-pipewire-libcamera':
        directory = BUILD/'pipewire-libcamera'
        info = read(directory/'source.json')
        result['pipewire.tar.gz'] = download(info['url'], INPUTS/'pipewire-libcamera'/info['archive'], info['sha256'])
        for name in ('0001-libcamera-preferred-size.patch', '60-liuqin-camera-format.conf', 'liuqin-camera-focus'):
            result[name] = (directory/name).resolve()
    if group == 'liuqin-fingerprint':
        for name, info in read(PROJECT/'device/fingerprint/oem/SOURCE_LOCK.json').items():
            if name in ('fprintd', 'libfprint'):
                result[name] = download(info['source_url'], INPUTS/'fingerprint-src'/info['source_url'].rsplit('/', 1)[1], info['orig_sha256'])
    if group == 'liuqin-ksystemstats-gpu':
        info = read(BUILD/'rootfs/fedora-stats-source.json')
        result['ksystemstats.tar.xz'] = download(info['url'], INPUTS/'ksystemstats'/info['archive'], info['sha256'])
        result['adreno'] = PROJECT/'device/ksystemstats'
    if group == 'liuqin-folio-fw':
        result['folio'] = PROJECT/'device/folio-firmware'
    if group == 'obs-studio-plugin-liuqin-v4l2':
        result['obs-v4l2'] = BUILD/'obs-v4l2'
        result['obs-v4l2-packets.c'] = PROJECT/'tests/video/obs-v4l2-packets.c'
    return result


def identity(path):
    return tree_identity(path) if path.is_dir() else sha(path)


def outputs(directory):
    result = sorted(directory.glob('*.pkg.tar.zst'))
    if not result:
        raise ValueError('Arch 本地包目录为空：'+str(directory))
    return result


def bundles(flow, base, groups):
    built = {}
    def stage(group):
        if group in built:
            return
        previous = []
        for dep in DEPENDS.get(group, ()):
            stage(dep)
            previous.extend(outputs(built[dep]))
        files = inputs(group)
        fingerprint = group == 'liuqin-fingerprint'
        if fingerprint:
            from source_flow import load_module
            extractor = BUILD/'scripts/extract-liuqin-fingerprint-firmware.py'
            modem = flow.resolve(flow.data['rom_images'])/'NON-HLOS.bin'
            files['modem'] = load_module('fpc_arch_image', extractor).verify_image(modem)
        hashes = {n:identity(p) for n,p in files.items()}
        key = dict(recipe=sha(RECIPES/group/'PKGBUILD'), sources=hashes, base=sha(base),
                   dependencies=[sha(p) for p in previous], refresh=flow.refresh,
                   builder=sha(Path(__file__)), driver=sha(BUILD/'scripts/build-archlinuxarm-root.py'))
        if fingerprint:
            key.update(oem=tree_identity(PROJECT/'device/fingerprint/oem'), adapter=sha(BUILD/'lib/fedora_fingerprint.py'),
                       extractor=sha(extractor), kernel=sha(PROJECT/'shared/liuqin_kernel.py'))
        def build(out):
            spec = out/'inputs.json'
            spec.write_text(json.dumps(dict(group=group, files={n:str(p) for n,p in files.items()},
                                             hashes=hashes, previous=list(map(str, previous)))))
            flow.assemble('package', base, out/'assembled', package_spec=spec, jobs=flow.data['jobs'])
        with (flow.cache.root/('.arch-pkg-'+group+'.lock')).open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            dest = flow.stage('arch-pkg-'+group, key, build, ['assembled/packages'])/'assembled/packages'
        built[group] = dest
    for group in groups:
        stage(group)
    return built


def build_package(root, output, spec, jobs, install, install_local):
    from rootfs_common import chroot
    spec = read(spec)
    group = spec['group']
    work = root/'home/pkgbuild'
    guest = '/home/pkgbuild'
    chroot(root, ['useradd', '-m', '-s', '/bin/bash', 'pkgbuild'])
    folder = work/'input'
    folder.mkdir()
    previous = []
    for file in map(Path, spec['previous']):
        shutil.copyfile(file, root/'tmp'/file.name)
        previous.append('/tmp/'+file.name)
    if previous:
        install_local(root, '-U', *previous)
    files = {n:Path(p) for n,p in spec['files'].items()}
    if {n:identity(p) for n,p in files.items()} != spec['hashes']:
        raise ValueError('Arch 包输入与构建计划不符。')
    for name, path in files.items():
        if name in ('modem','fprintd','libfprint'):
            continue
        if name == 'series.json':
            (folder/'series').write_text('\n'.join(read(path)['patches'])+'\n')
        elif name == 'source.rpm':
            archive = {'kamoso':'./kamoso-26.08.3.tar.xz','libcamera':'./libcamera-v0.7.2.tar.bz2'}[group]
            with (folder/'source.tar').open('wb') as dest:
                with subprocess.Popen(['rpm2cpio', str(path)], stdout=subprocess.PIPE) as rpm:
                    subprocess.run(['cpio','-i','--quiet','--to-stdout',archive], stdin=rpm.stdout, stdout=dest, check=True)
                    if rpm.wait(): raise ValueError('读取相机源码 RPM 失败。')
        elif path.is_dir():
            shutil.copytree(path, folder/name, ignore=shutil.ignore_patterns('__pycache__','.git'))
        else:
            shutil.copyfile(path, folder/name)
    if group == 'liuqin-fingerprint':
        import fedora_fingerprint as fpc
        from source_flow import load_module
        install(root, 'base-devel','meson','ninja','glib2-devel','libgusb','libgudev','polkit',
                'systemd','dbus','gettext','openssl','python','git','gtk-doc','fprintd')
        payload = fpc.build(root, {n:files[n] for n in ('libfprint','fprintd')}, folder, jobs, chroot, None,
                            distribution='archlinuxarm')
        fpc.check_payload(payload)
        extractor = load_module('fpc_arch_extract', BUILD/'scripts/extract-liuqin-fingerprint-firmware.py')
        extractor.install(files['modem'], payload)
    if group == 'obs-studio-plugin-liuqin-v4l2':
        tests = work/'tests/video'
        tests.mkdir(parents=True)
        (work/'build').symlink_to('input', target_is_directory=True)
        shutil.copyfile(folder/'obs-v4l2-packets.c', tests/'obs-v4l2-packets.c')
    shutil.copyfile(RECIPES/group/'PKGBUILD', work/'PKGBUILD')
    install(root, 'base-devel')
    chroot(root, ['chown','-hR','pkgbuild:pkgbuild',guest])
    runner = ['runuser','-u','pkgbuild','--','env','HOME='+guest,'LIUQIN_JOBS='+str(jobs),
              'MAKEFLAGS=-j'+str(jobs),'CMAKE_BUILD_PARALLEL_LEVEL='+str(jobs),'bash','-c']
    metadata = chroot(root, runner+['cd "$HOME" && makepkg --printsrcinfo'], capture_output=True, text=True).stdout
    dependencies = set(re.findall(r'^\s*(?:depends|makedepends) = (.+)$', metadata, re.M))
    # Split packages can depend on sibling packages generated by this build.
    deps = sorted(d for d in dependencies if re.split(r'[=<>]',d)[0] not in GROUPS[group])
    if deps:
        try:
            chroot(root, ['pacman','-T',*deps], capture_output=True, text=True)
        except subprocess.CalledProcessError as error:
            if error.returncode != 127 or not error.stdout.strip():
                raise
            install(root, *error.stdout.splitlines())
    config = (root/'etc/makepkg.conf').read_text()
    (root/'tmp/liuqin-makepkg.conf').write_text(config + "\nPKGEXT='.pkg.tar.zst'\nOPTIONS+=('!debug')\n")
    chroot(root, runner+['cd "$HOME" && makepkg --noconfirm --cleanbuild --config /tmp/liuqin-makepkg.conf'])
    dest = output/'packages'
    dest.mkdir()
    found = set()
    for pkg in sorted(work.glob('*.pkg.tar.zst')):
        pkgname = chroot(root, ['pacman','-Qpq',guest+'/'+pkg.name],capture_output=True,text=True).stdout.strip()
        if pkgname in GROUPS[group]:
            found.add(pkgname)
            shutil.copyfile(pkg,dest/pkg.name)
    if found != set(GROUPS[group]):
        raise ValueError('makepkg 未生成全部配套包：'+str(found))
