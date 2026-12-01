# SPDX-License-Identifier: MIT
"""Replace the two Rusticl builtins in the signed Debian libclc binary package."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

import mesa_libclc
from source_build import PROJECT, download, sha

LOCK = PROJECT/'build/debian-packages/libclc.json'


def bundle(flow):
    deb = json.loads(LOCK.read_text())
    source = download('https://deb.debian.org/debian/'+deb['filename'],
                      PROJECT/'inputs/debian-packages'/Path(deb['filename']).name, deb['sha256'])
    mesa = mesa_libclc.record()
    files = mesa_libclc.sources(mesa)
    inputs = dict(debian=deb, mesa=mesa, builder=sha(__file__), payload=sha(mesa_libclc.__file__),
                  rpm_helper=sha(PROJECT/'build/lib/rpm_package.py'))
    def build(out):
        packages = out/'packages'
        packages.mkdir()
        with tempfile.TemporaryDirectory(dir=out) as work:
            root = Path(work)/'root'
            subprocess.run(['dpkg-deb', '--raw-extract', source, root], check=True)
            metadata = subprocess.check_output(['dpkg-deb', '-f', source, 'Version'], text=True).strip()
            if metadata != deb['version']:
                raise ValueError('Unexpected Debian libclc version: '+metadata)
            additions = Path(work)/'mesa'
            mesa_libclc.payload(additions, mesa, files, libdir='usr/lib/clc')
            for name in mesa_libclc.SPIRV:
                target = root/'usr/lib/clc'/name
                if not target.is_file() or target.is_symlink():
                    raise ValueError('Debian libclc layout changed: '+name)
            shutil.copytree(additions, root, dirs_exist_ok=True)
            control = root/'DEBIAN/control'
            text = control.read_text()
            old = 'Version: '+metadata+'\n'
            if text.count(old) != 1:
                raise ValueError('Invalid libclc control record')
            control.write_text(text.replace(old, 'Version: '+metadata+'+liuqin1\n'))
            sums = root/'DEBIAN/md5sums'
            with sums.open('w') as inventory:
                for path in sorted((root/'usr').rglob('*')):
                    if path.is_file() and not path.is_symlink():
                        inventory.write(hashlib.md5(path.read_bytes()).hexdigest()+'  '+str(path.relative_to(root))+'\n')
            subprocess.run(['dpkg-deb','--root-owner-group','--build',root,packages], check=True)
    return flow.stage('debian-pkg-libclc-22', inputs, build, ['packages'])/'packages'
