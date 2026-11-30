# SPDX-License-Identifier: MIT
"""Install an optional Firefox launcher without changing distribution files."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import fedora_ffmpeg
from source_build import PROJECT

SOURCE = PROJECT/'build/firefox'


def build_filter(output):
    prefix = os.environ.get('CROSS_COMPILE', 'aarch64-unknown-linux-musl-')
    with tempfile.TemporaryDirectory() as directory:
        obj = Path(directory)/'filter.o'
        dependency = Path(directory)/'original.so'
        subprocess.run([prefix+'gcc', '-Os', '-Wall', '-Wextra', '-Werror', '-fPIC', '-c',
                        SOURCE/'vp9-filter.c', '-o', obj], check=True)
        # Only the SONAME of this link-time stub is used. The runtime dependency
        # is the browser's own library, mounted next to the filter by bwrap.
        subprocess.run([prefix+'ld', '-shared', '-soname', '$ORIGIN/liuqin-ffvpx.so',
                        '-o', dependency, obj], check=True)
        linked = Path(directory)/'vp9-filter.so'
        subprocess.run([prefix+'ld', '-shared', '-z', 'relro', '-z', 'now', '-z', 'noexecstack',
                        '-o', linked, obj, '--no-as-needed', '-L', directory, '-l:original.so'], check=True)
        dynamic = subprocess.check_output(['readelf', '-d', linked], text=True,
                                          env=dict(os.environ, LC_ALL='C'))
        if ('(RPATH)' in dynamic or '(RUNPATH)' in dynamic or
                re.findall(r'\(NEEDED\).*?\[(.*?)\]', dynamic) != ['$ORIGIN/liuqin-ffvpx.so']):
            raise ValueError('unexpected Firefox filter dependencies or library search path')
        shutil.copyfile(linked, output)
        output.chmod(0o644)


def install(root):
    root = Path(root)
    arch = (root/'etc/arch-release').is_file()
    lib = 'usr/lib' if arch else 'usr/lib64'
    if not all((root/name).is_file() for name in
               ('usr/bin/firefox', 'usr/bin/bwrap', lib+'/libavcodec.so.63', lib+'/libavutil.so.61')):
        return False
    files = (
        ('liuqin-firefox', 'usr/local/libexec/liuqin-firefox', 0o755),
        ('check-vp9.py', 'usr/local/share/liuqin-firefox/check-vp9.py', 0o644),
        ('compatibility-arch.json' if arch else 'compatibility.json', 'usr/local/share/liuqin-firefox/compatibility.json', 0o644),
        ('README.md', 'usr/local/share/liuqin-firefox/README.md', 0o644),
    )
    entries = ('usr/local/bin/firefox', 'usr/local/bin/liuqin-firefox')
    # An overlay may deliberately supply another launcher. Do not replace it.
    targets = [root/name for _, name, _ in files] + [root/name for name in entries]
    filter_file = root/'usr/local/share/liuqin-firefox/vp9-filter.so'
    original_mount = root/lib/'firefox/liuqin-ffvpx.so'
    targets.extend((filter_file, original_mount))
    if any(path.exists() or path.is_symlink() for path in targets):
        return False
    vendor_entry = root/'usr/share/applications/firefox.desktop'
    local_entry = root/'usr/local/share/applications/firefox.desktop'
    desktop = None
    if arch and vendor_entry.is_file() and not (local_entry.exists() or local_entry.is_symlink()):
        # Arch's Plasma menu, URL handlers and actions use an absolute Exec path.
        contents = vendor_entry.read_text()
        desktop, changed = re.subn(r'^Exec=/(?:usr/lib/firefox/firefox|usr/bin/firefox)(?=\s|$)',
                                   'Exec=/usr/local/bin/firefox', contents, flags=re.MULTILINE)
        if changed:
            if not re.search(r'^TryExec=', desktop, re.MULTILINE):
                desktop = desktop.replace('[Desktop Entry]\n', '[Desktop Entry]\nTryExec=/usr/bin/firefox\n', 1)
            targets.append(local_entry)
        else:
            desktop = None
    mounts = [root/'usr/local/libexec/liuqin-firefox-host'/name for name in ('bin', 'firefox')]
    if any(not path.resolve().is_relative_to(root.resolve()) for path in targets + mounts):
        raise ValueError('Firefox media installation path escapes root')
    filter_file.parent.mkdir(parents=True, exist_ok=True)
    build_filter(filter_file)
    original_mount.parent.mkdir(parents=True, exist_ok=True)
    original_mount.touch()
    for source, destination, mode in files:
        target = root/destination
        target.parent.mkdir(parents=True, exist_ok=True)
        if source == 'compatibility.json':
            manifest = json.loads((SOURCE/source).read_text())
            manifest['vp9_ffmpeg_release'] = fedora_ffmpeg.release(fedora_ffmpeg.record())
            target.write_text(json.dumps(manifest, indent=2)+'\n')
        else:
            shutil.copyfile(SOURCE/source, target)
        target.chmod(mode)
    for path in mounts:
        path.mkdir(parents=True, exist_ok=True)
    for name in entries:
        path = root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to('../libexec/liuqin-firefox')
    if desktop is not None:
        local_entry.parent.mkdir(parents=True, exist_ok=True)
        local_entry.write_text(desktop)
    return True
