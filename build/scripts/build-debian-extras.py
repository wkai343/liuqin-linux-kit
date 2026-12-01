#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build board-specific debs in a disposable, native Debian arm64 build root."""
import argparse
import os
from pathlib import Path
import shutil
import sys

PROJECT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT/'build/lib'), str(PROJECT/'shared')]
import debian_native
from rootfs_common import chroot, extract
from source_build import mounted_root


def apt(root, *args):
    chroot(root, ['env', 'DEBIAN_FRONTEND=noninteractive', 'apt-get', '-y', '--no-install-recommends',
                  '-o', 'Acquire::Retries=3', *args])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--group', required=True)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--jobs', type=int, required=True)
    parser.add_argument('--modem', type=Path)
    args = parser.parse_args()
    if os.geteuid() or os.environ.get('LIUQIN_SOURCE_ROOT_NS') != '1' or PROJECT/'out' not in args.out.resolve().parents:
        parser.error('Use the isolated rootfs build namespace and a destination under out/.')
    args.out.mkdir(parents=True)
    root = args.out.parent/'build-root'
    extract(args.archive, args.sha256, root)
    (root/'etc/apt/sources.list.d/debian.sources').write_text(debian_native.APT_SOURCES)
    (root/'usr/sbin/policy-rc.d').unlink(missing_ok=True)
    # These are disposable build dependencies. The installed desktop keeps
    # Debian's standard Recommends policy.
    with mounted_root(root):
        apt(root, 'update', '--error-on=any')
        if args.group in debian_native.RUNTIME:
            debian_native.build(args.group, root, args.out, args.jobs, apt, chroot)
        else:
            import debian_extensions
            debian_extensions.build(args.group, root, args.out, args.jobs, args.modem, apt, chroot)
    shutil.rmtree(root)


if __name__ == '__main__':
    main()
