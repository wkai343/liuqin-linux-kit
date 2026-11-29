# SPDX-License-Identifier: MIT
"""Build the on-demand WN8030 power module against the selected kernel OUT."""
import hashlib
from pathlib import Path
import os
import subprocess
import sys

SOURCE = Path(__file__).resolve().parents[2] / 'device/folio-firmware'
MODULE = 'liuqin_folio_power'


def inputs():
    paths = (Path(__file__), SOURCE / 'Makefile', SOURCE / (MODULE + '.c'))
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}


def install(make, kernel_out, work, prefix, env):
    # MO keeps generated Kbuild files out of both the kit and the kernel tree.
    work.mkdir(parents=True, exist_ok=True)
    maps = ' '.join(f'-ffile-prefix-map={path}={name}' for path, name in (
        (SOURCE, '/build/folio-src'), (work, '/build/folio-out'), (kernel_out, '/build/kernel')))
    cmd = [*make, 'M=' + str(SOURCE), 'MO=' + str(work), 'KCFLAGS=' + maps]
    subprocess.run([*cmd, 'modules'], check=True, env=env)
    subprocess.run([*cmd, 'INSTALL_MOD_DIR=extra', 'INSTALL_MOD_STRIP=1',
                    'INSTALL_MOD_PATH=' + str(prefix), 'modules_install'], check=True, env=env)


if __name__ == '__main__':
    # Standalone packaging also accepts a completed kernel built outside the kit.
    source, out, work, prefix = (Path(value).resolve() for value in sys.argv[1:])
    install(['make', '-C', str(source), 'O=' + str(out)], out, work, prefix, os.environ)
