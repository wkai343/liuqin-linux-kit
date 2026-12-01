# SPDX-License-Identifier: MIT
"""Collect the target distribution's ARM64 Plymouth runtime.

Run inside the ARM64 build root, after installing Plymouth and its spinner theme.
The exported files contain no device data, root account data or kernel modules.
"""
from pathlib import Path, PurePosixPath
import argparse
import hashlib
import gzip
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile


def rooted(root, path):
    """Resolve usrmerge and absolute symlinks inside an exported filesystem."""
    root=Path(root)
    pending=list(PurePosixPath(path).parts);parts=[];links=0
    while pending:
        part=pending.pop(0)
        if part in ('','/','.'):continue
        if part=='..':
            if not parts:raise ValueError('runtime symlink escapes its root')
            parts.pop();continue
        candidate=root.joinpath(*parts,part)
        if candidate.is_symlink():
            links+=1
            if links>40:raise ValueError('runtime symlink loop')
            target=os.readlink(candidate)
            if target.startswith('/'):parts=[]
            pending=list(PurePosixPath(target).parts)+pending
        else:parts.append(part)
    result=root.joinpath(*parts)
    if not result.exists():raise ValueError('missing runtime link target: '+str(path))
    return result


def permitted(path):
    if path.startswith(('lib/','bin/')):path='usr/'+path
    exact={'etc/system-release','etc/os-release','usr/lib/os-release',
           'usr/lib/fedora-release',
           'etc/udev/rules.d/70-liuqin-splash.rules',
           'usr/bin/plymouth','usr/bin/plymouthd','usr/bin/udevadm','usr/bin/fc-match',
           'bin/plymouth','bin/plymouthd','bin/udevadm',
           'lib/ld-linux-aarch64.so.1','usr/lib/ld-linux-aarch64.so.1',
           'usr/lib/systemd/systemd-udevd','usr/libexec/plymouth/plymouthd-fd-escrow',
           'usr/share/xml/fontconfig/fonts.dtd'}
    prefixes=('etc/plymouth/','etc/fonts/','usr/share/plymouth/','usr/share/fonts/',
              'usr/share/fontconfig/','usr/share/pixmaps/','usr/share/licenses/',
              'usr/share/X11/','usr/share/xkeyboard-config-2/','usr/lib64/','lib64/','usr/lib/plymouth/')
    return (path in exact or path.startswith(prefixes) or
            bool(re.fullmatch(r'usr/lib/[\w.+-]+\.so(?:\.[\w.+-]+)*',path)) or
            bool(re.fullmatch(r'usr/lib/aarch64-linux-gnu/(?:[\w.+-]+\.so(?:\.[\w.+-]+)*|systemd/libsystemd-shared-[\w.+-]+\.so|plymouth/(?:renderers/)?[\w-]+\.so)',path)) or
            bool(re.fullmatch(r'usr/share/doc/[a-z0-9.+-]+/copyright',path)) or
            bool(re.fullmatch(r'usr/lib/systemd/libsystemd-shared-[A-Za-z0-9.+_-]+\.so',path)))


def materialize(raw, output):
    """Flatten usrmerge links without replacing the initramfs /bin or /lib."""
    output=Path(output);output.mkdir()
    records={};owners=set();total=0
    def visit(logical, ancestors):
        nonlocal total
        real=rooted(raw,logical)
        if real.is_dir():
            if real in ancestors:raise ValueError('recursive runtime directory')
            (output/logical).mkdir(parents=True,exist_ok=True)
            for child in sorted(real.iterdir()):visit(str(PurePosixPath(logical)/child.name),ancestors|{real})
            return
        if not real.is_file() or not permitted(logical):
            raise ValueError('unexpected runtime file: '+logical)
        content=real.read_bytes();total+=len(content)
        if total>128*1024*1024 or len(records)>=4096:raise ValueError('runtime exceeds its size limit')
        if content.startswith(b'\x7fELF'):
            if content[4:6]!=b'\x02\x01' or int.from_bytes(content[18:20],'little')!=183:
                raise ValueError('runtime contains non-AArch64 ELF: '+logical)
        mode=0o755 if real.stat().st_mode&0o111 else 0o644
        target=output/logical;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(content);target.chmod(mode)
        records[logical]={'sha256':hashlib.sha256(content).hexdigest(),'mode':mode,'size':len(content)}
        owners.add('/'+str(real.relative_to(raw)))
    for child in sorted(Path(raw).iterdir()):visit(child.name,set())
    return records,owners


def populate_native(raw, env, distribution):
    # Arch's mkinitcpio hook selects plugins and theme data explicitly. The
    # native dynamic loader also resolves private RUNPATHs (notably systemd).
    loader = '/lib/ld-linux-aarch64.so.1'
    debian = distribution == 'debian'
    libdir = '/usr/lib/aarch64-linux-gnu' if debian else '/usr/lib'
    lib = libdir+'/plymouth/'
    daemon = '/usr/sbin/plymouthd' if debian else '/usr/bin/plymouthd'
    escrow = '/usr/libexec/plymouth/plymouthd-fd-escrow' if debian else lib+'plymouthd-fd-escrow'
    programs = ['/usr/bin/plymouth', daemon, '/usr/bin/udevadm', '/usr/bin/fc-match',
                '/usr/lib/systemd/systemd-udevd', libdir+'/libkmod.so.2', escrow]
    programs.extend(lib+plugin+'.so' for plugin in
                    ('text', 'details', 'two-step', 'script', 'label-freetype', 'renderers/drm', 'renderers/frame-buffer'))
    paths = set(programs) | {loader, '/usr/lib/os-release', '/usr/share/plymouth/plymouthd.defaults'}
    if debian:
        paths.add('/usr/share/plymouth/debian-logo.png')
    for program in programs:
        output = subprocess.check_output([loader, '--list', program], env=env, text=True)
        for line in output.splitlines():
            if '=>' in line:
                name = line.split('=>', 1)[1].strip().split()[0]
                dependency = Path(name)
                if not dependency.is_absolute():
                    raise ValueError('unresolved Arch Plymouth dependency: '+line)
                paths.add(str(dependency.parent.resolve()/dependency.name))
    for font in ('Sans', 'Monospace', 'Monospace:style=Bold'):
        name = subprocess.check_output(['fc-match', '-f', '%{file}', font], env=env, text=True)
        if not name.startswith('/usr/share/fonts/'):
            raise ValueError('missing Arch Plymouth font: '+font)
        paths.add(name)
    for name in sorted(paths):
        destination = raw/('usr/bin/plymouthd' if name == daemon else name.lstrip('/'))
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(name, destination)
    for directory in ('usr/share/plymouth/themes/spinner', 'usr/share/plymouth/themes/text',
                      'usr/share/plymouth/themes/details', 'usr/share/xkeyboard-config-2', 'usr/share/X11/locale'):
        shutil.copytree('/'+directory, raw/directory)


def populate_fedora(raw, env):
    helper=next((p for p in (Path('/usr/lib/plymouth/plymouth-populate-initrd'),
                            Path('/usr/libexec/plymouth/plymouth-populate-initrd')) if p.is_file()),None)
    if helper is None:raise ValueError('Fedora Plymouth population helper is missing')
    subprocess.run([str(helper),'-t',str(raw)],env=env,check=True)
    subprocess.run(['/usr/lib/dracut/dracut-install','-D',str(raw),'-l','-a',
                    '/usr/bin/udevadm','/usr/lib/systemd/systemd-udevd',
                    # udev dlopens this optional library; ELF DT_NEEDED alone
                    # does not pull it into the initramfs. Include its closure.
                    '/usr/lib64/libkmod.so.2',
                    '/usr/lib64/plymouth/script.so','/usr/bin/fc-match'],env=env,check=True)


def collect(output, themes_dir=Path('/usr/share/plymouth/themes'), distribution='fedora'):
    output=Path(output)
    if output.exists():raise ValueError('runtime output already exists')
    output.mkdir(parents=True)
    raw=output/'raw';raw.mkdir()
    env=dict(os.environ,LC_ALL='C',PLYMOUTH_THEME_NAME='spinner',SYSTEMD_UNIT_DIR='/nonexistent',
             HOME='/nonexistent',XDG_CONFIG_HOME='/nonexistent',XDG_DATA_HOME='/nonexistent')
    if distribution in ('archlinuxarm','debian'):
        populate_native(raw, env, distribution)
        libdir = 'usr/lib/aarch64-linux-gnu' if distribution == 'debian' else 'usr/lib'
    else:
        populate_fedora(raw, env)
        libdir = 'usr/lib64'
    # The official script plugin supplies image/text rendering; include its
    # font configuration as well as the four generated project themes.
    for directory in ('etc/fonts','usr/share/fontconfig'):
        shutil.copytree(Path('/')/directory,raw/directory,symlinks=True,dirs_exist_ok=True)
    dtd=raw/'usr/share/xml/fontconfig/fonts.dtd';dtd.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile('/usr/share/xml/fontconfig/fonts.dtd',dtd)
    for angle in (0,90,180,270):
        name='liuqin-rotate-'+str(angle)
        for filename in ('theme.script',name+'.plymouth'):
            source=Path(themes_dir)/name/filename
            if source.is_symlink() or not source.is_file():
                raise ValueError('generated splash theme is missing: '+str(source))
            destination=raw/'usr/share/plymouth/themes'/name/filename
            destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,destination)
    conf=raw/'etc/plymouth/plymouthd.conf';conf.parent.mkdir(parents=True,exist_ok=True)
    conf.write_text('[Daemon]\nTheme=spinner\nShowDelay=0\nDeviceTimeout=5\n')
    # The early daemon needs graphics metadata only, never storage or custom
    # host rules. Modules are selected separately from the target kernel tree.
    rules=raw/'etc/udev/rules.d/70-liuqin-splash.rules';rules.parent.mkdir(parents=True,exist_ok=True)
    rules.write_text('SUBSYSTEM=="drm", KERNEL=="card[0-9]*", TAG+="seat", TAG+="master-of-seat"\n'
                     'SUBSYSTEM=="input", KERNEL=="event[0-9]*", TAG+="seat"\n')
    # This path is generated here, rather than copied from the source system.
    data=rules.read_bytes();rules.unlink()
    normalized=output/'runtime'
    records,sources=materialize(raw,normalized)
    target=normalized/'etc/udev/rules.d/70-liuqin-splash.rules';target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(data);target.chmod(0o644)
    records[str(target.relative_to(normalized))]={'sha256':hashlib.sha256(data).hexdigest(),'mode':0o644,'size':len(data)}
    if distribution == 'archlinuxarm':
        owned = sorted({str(Path(name).resolve()) for name in sources if Path(name).is_file()
                        and not name.startswith('/usr/share/plymouth/themes/liuqin-rotate-')
                        and name != '/etc/plymouth/plymouthd.conf'})
        packages = sorted(set(subprocess.check_output(['pacman', '-Qqo', *owned], env=env, text=True).splitlines()))
        metadata = subprocess.check_output(['pacman', '-Q', *packages], env=env, text=True)
    elif distribution == 'debian':
        # dpkg records the original paths, including the daemon in /usr/sbin.
        owners = {('/usr/sbin/plymouthd' if name == '/usr/bin/plymouthd' else str(Path(name).resolve()))
                  for name in sources if not name.startswith('/usr/share/plymouth/themes/liuqin-rotate-')}
        query = subprocess.run(['dpkg-query','-S',*sorted(owners)],capture_output=True,text=True,env=env)
        packages = sorted({line.split(': ',1)[0].split(':')[0] for line in query.stdout.splitlines()
                           if ': ' in line})
        if not {'plymouth','plymouth-themes','udev'} <= set(packages):
            raise ValueError('Debian Plymouth package ownership is incomplete')
        metadata = subprocess.check_output(['dpkg-query','-W','-f=${binary:Package}\t${Version}\n',*packages],
                                           env=env,text=True)
    else:
        query=subprocess.run(['rpm','-qf','--qf','%{NAME}\n',*sorted(sources)],env=env,text=True,capture_output=True)
        packages=sorted({line for line in query.stdout.splitlines() if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9+_.-]*',line)})
        metadata=subprocess.check_output(['rpm','-q','--qf','%{NEVRA}\t%{SOURCERPM}\n',*packages],env=env,text=True)
    # Retain licenses next to the runtime's package provenance.
    for package in packages:
        if distribution == 'debian':
            name='usr/share/doc/'+package+'/copyright'
            source=Path('/')/name
            if source.is_file():
                content=source.read_bytes();destination=normalized/name
                destination.parent.mkdir(parents=True,exist_ok=True);destination.write_bytes(content)
                records[name]={'sha256':hashlib.sha256(content).hexdigest(),'mode':0o644,'size':len(content)}
            continue
        for directory in sorted(Path('/usr/share/licenses').glob(package+'*')):
            for file in sorted(directory.rglob('*')):
                if not file.is_file():continue
                name=str(file.relative_to('/'));destination=normalized/name
                destination.parent.mkdir(parents=True,exist_ok=True);content=file.read_bytes()
                destination.write_bytes(content);destination.chmod(0o644)
                records[name]={'sha256':hashlib.sha256(content).hexdigest(),'mode':0o644,'size':len(content)}
    required=['usr/bin/plymouth','usr/bin/plymouthd','usr/bin/udevadm',
              'usr/lib/systemd/systemd-udevd','etc/plymouth/plymouthd.conf',
              libdir+'/libkmod.so.2',
              'usr/share/plymouth/themes/spinner/spinner.plymouth',
              libdir+'/plymouth/script.so','usr/bin/fc-match',
              libdir+'/plymouth/renderers/frame-buffer.so']
    for name in required:
        if name not in records:raise ValueError('required runtime file is missing: '+name)
    if not any(name.endswith('/renderers/drm.so') for name in records):
        raise ValueError('Plymouth DRM renderer is missing')
    manifest={'schema':1,'architecture':'aarch64','theme':'spinner','firmware_splash':True,
              'files':records,'packages':metadata.splitlines()}
    (output/'runtime.json').write_text(json.dumps(manifest,sort_keys=True,indent=2)+'\n')
    with (output/'runtime.tar.gz').open('wb') as file:
        with gzip.GzipFile(filename='',mode='wb',fileobj=file,mtime=0) as compressed:
            with tarfile.open(fileobj=compressed,mode='w',format=tarfile.PAX_FORMAT) as archive:
                for name in sorted(records):
                    path=normalized/name;info=archive.gettarinfo(str(path),arcname=name)
                    info.uid=info.gid=0;info.uname=info.gname='root';info.mtime=0
                    with path.open('rb') as stream:archive.addfile(info,stream)
    print(json.dumps({'files':len(records),'uncompressed_bytes':sum(v['size'] for v in records.values()),
                      'archive_bytes':(output/'runtime.tar.gz').stat().st_size,'output':str(output)},indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--themes-dir',type=Path,default=Path('/usr/share/plymouth/themes'))
    parser.add_argument('--distribution', choices=('fedora','archlinuxarm','debian'), default='fedora')
    args=parser.parse_args();collect(args.out,args.themes_dir,args.distribution)
