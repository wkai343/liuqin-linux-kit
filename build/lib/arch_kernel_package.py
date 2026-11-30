# SPDX-License-Identifier: MIT
"""Package the shared, verified kernel payloads for libalpm."""
import gzip
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile


def mtree_name(value):
    return ''.join(chr(c) if 33 <= c <= 126 and c not in b'#=\\' else '\\%03o' % c
                   for c in os.fsencode(value))


def archive(root, output, name, version, dependencies):
    if not re.fullmatch(r'[0-9][A-Za-z0-9._+]*', version):
        raise ValueError('Arch pkgver 不支持该版本。')
    files = sorted(root.rglob('*'))
    size = sum(path.lstat().st_size for path in files if path.is_file() and not path.is_symlink())
    info = root/'.PKGINFO'
    info.write_text(f'pkgname = {name}\npkgbase = {name}\npkgver = {version}-1\n'
                    f'pkgdesc = Liuqin versioned kernel support\narch = aarch64\nsize = {size}\n'
                    'packager = Liuqin Linux Kit\nbuilddate = 0\nlicense = GPL-2.0-only\n'
                    + ''.join('depend = '+dep+'\n' for dep in dependencies))
    entries = []
    for path in [info, *files]:
        mode = path.lstat().st_mode
        attrs = f'uid=0 gid=0 mode={stat.S_IMODE(mode):o} time=0'
        if path.is_symlink():
            entry = 'type=link link='+mtree_name(os.readlink(path))
        elif path.is_dir():
            entry = 'type=dir'
        else:
            with path.open('rb') as f:
                digest = hashlib.file_digest(f, 'sha256').hexdigest()
            entry = f'type=file size={path.stat().st_size} sha256digest={digest}'
        entries.append('./'+mtree_name(path.relative_to(root))+' '+attrs+' '+entry)
    mtree = root/'.MTREE'
    mtree.write_bytes(gzip.compress(('#mtree\n'+'\n'.join(entries)+'\n').encode(), mtime=0))
    target = output/f'{name}-{version}-1-aarch64.pkg.tar.zst'
    def normalize(member):
        member.uid = member.gid = member.mtime = 0
        member.uname = member.gname = 'root'
        return member
    with target.open('xb') as dest:
        with subprocess.Popen(['zstd','-q','-T2','-c'],stdin=subprocess.PIPE,stdout=dest) as compressor:
            with tarfile.open(fileobj=compressor.stdin, mode='w|') as tar:
                for path in [info, mtree, *files]:
                    tar.add(path, arcname=str(path.relative_to(root)), recursive=False, filter=normalize)
            compressor.stdin.close()
            if compressor.wait():
                raise ValueError('压缩 Arch 内核软件包失败。')


def hook(root, name, operation, target, when, command):
    path = root/'usr/share/libalpm/hooks'/(name+'.hook')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[Trigger]\n'+''.join('Operation = '+op+'\n' for op in operation)+
                    'Type = Package\nTarget = '+target+'\n[Action]\nWhen = '+when+
                    '\nExec = /usr/lib/liuqin/alpm-kernel '+command+'\nNeedsTargets\n'+
                    ('AbortOnFail\n' if when == 'PreTransaction' else ''))


def build(root, name, version, output, *, release, identity, tools_version, helper):
    shutil.rmtree(root/'DEBIAN')
    # The package name carries the contract so the pre-transaction hook can
    # check new images before libalpm extracts anything into /usr/lib/modules.
    suffix = '.'+identity['image_sha256']+'.'+identity['modules_sha256']
    image = 'liuqin-kernel-image-'+release+suffix
    modules = 'liuqin-kernel-modules-'+release+suffix
    if name == 'liuqin-boot-tools':
        shutil.rmtree(root/'etc/apt')
        shutil.rmtree(root/'etc/kernel')
        (root/'usr/sbin').rename(root/'usr/bin')
        shutil.copyfile(helper,root/'usr/lib/liuqin/alpm-kernel')
        (root/'usr/lib/liuqin/alpm-kernel').chmod(0o755)
        hook(root,'10-liuqin-kernel-identity',('Install','Upgrade'),'liuqin-kernel-image-*','PreTransaction','check')
        hook(root,'11-liuqin-modules-identity',('Install','Upgrade'),'liuqin-kernel-modules-*','PreTransaction','check')
        for kind in ('image','modules'):
            hook(root,'12-liuqin-protect-'+kind,('Remove',),'liuqin-kernel-'+kind+'-*','PreTransaction','remove')
        hook(root,'92-liuqin-boot-update',('Install','Upgrade'),'liuqin-kernel-image-*','PostTransaction','apply')
        deps = ['python>=3.11','python-zstandard','util-linux']
    elif name.startswith('liuqin-kernel-modules-'):
        name = modules
        deps = ['liuqin-boot-tools>='+tools_version,'kmod']
    elif name.startswith('liuqin-kernel-image-'):
        name = image
        deps = [modules+'='+version+'-1','liuqin-boot-tools>='+tools_version]
    else:
        deps = [image+'='+version+'-1']
    archive(root, output, name, version, deps)
