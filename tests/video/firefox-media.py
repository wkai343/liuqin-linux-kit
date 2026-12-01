#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check Firefox media compatibility gates and reversible launcher installation."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT/'build/lib'))
import firefox_media

loader = importlib.machinery.SourceFileLoader('firefox_launcher', str(PROJECT/'build/firefox/liuqin-firefox'))
spec = importlib.util.spec_from_loader(loader.name, loader)
launcher = importlib.util.module_from_spec(spec)
loader.exec_module(launcher)
Mode = launcher.Mode


def elf(digest=b'compatible-build'):
    header = bytearray(64)
    header[:6] = b'\x7fELF\x02\x01'
    struct.pack_into('<H', header, 18, 183)
    struct.pack_into('<Q', header, 32, 64)
    struct.pack_into('<HH', header, 54, 56, 1)
    note = struct.pack('<III', 4, len(digest), 3)+b'GNU\0'+digest
    entry = bytearray(56)
    struct.pack_into('<I', entry, 0, 4)
    struct.pack_into('<Q', entry, 8, 120)
    struct.pack_into('<Q', entry, 32, len(note))
    return bytes(header+entry)+note


class FirefoxMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = self.root/'usr/lib64/firefox'
        self.lib.mkdir(parents=True)
        for name in ('firefox', 'libxul.so', 'libmozavcodec.so', 'libmozavutil.so'):
            (self.lib/name).write_bytes(elf())
        self.bin = self.root/'usr/bin'
        self.bin.mkdir(parents=True)
        (self.bin/'firefox').write_text('#!/bin/sh\nexec firefox-bin "$@"\n')
        self.manifest = dict(schema=1, ffmpeg_release='tested', firefox=[dict(
            identity=launcher.identity(self.lib, self.bin/'firefox'))])

    def test_only_complete_tested_pair_is_accepted(self):
        args = (self.lib, self.bin/'firefox', self.manifest)
        self.assertEqual(launcher.compatible(*args, ['tested', 'tested'])[0], Mode.MATCHED)
        self.assertEqual(launcher.compatible(*args, ['tested', 'updated'])[0], Mode.VENDOR)
        (self.lib/'libxul.so').write_bytes(elf(b'new-firefox-build'))
        self.assertEqual(launcher.compatible(*args, ['tested', 'tested'])[0], Mode.VP9)

    def test_current_fedora_recipe_can_only_use_selective_filter(self):
        self.manifest['vp9_ffmpeg_release'] = 'rebuilt'
        args = self.lib, self.bin/'firefox', self.manifest
        self.assertEqual(launcher.compatible(*args, ['rebuilt', 'rebuilt'])[0], Mode.VP9)
        self.assertEqual(launcher.compatible(*args, ['tested', 'rebuilt'])[0], Mode.VENDOR)

    def test_arch_uses_pacman_and_runs_filter_probe_for_an_updated_browser(self):
        data = self.root/'data'
        data.mkdir()
        manifest = (PROJECT/'build/firefox/compatibility-arch.json').read_text()
        (data/'compatibility.json').write_text(manifest)
        version = json.loads(manifest)['ffmpeg_release']
        with patch.object(launcher, 'ARCH', True), patch.object(launcher, 'DATA', data), \
             patch.object(launcher, 'LIB', self.lib), patch.object(launcher, 'BIN', self.bin), \
             patch.object(launcher.subprocess, 'check_output', return_value='ffmpeg '+version+'\n') as query, \
             patch.object(launcher.subprocess, 'run') as probe, \
             patch.object(launcher.os, 'execv') as execute, patch.dict(os.environ, {}, clear=True), \
             patch.object(sys, 'argv', ['firefox', '--version']):
            launcher.main()
        query.assert_called_once_with(['/usr/bin/pacman', '-Q', 'ffmpeg'], text=True, timeout=5)
        self.assertIn(str(data/'check-vp9.py'), probe.call_args.args[0])
        cmd = execute.call_args.args[1]
        self.assertIn(str(data/'vp9-filter.so'), cmd)
        self.assertNotIn(str(launcher.SYSTEM_LIB/'libavutil.so.61'), cmd)
        self.assertNotIn('LD_LIBRARY_PATH', cmd)
        self.assertEqual(cmd[-1], '--version')

    def test_changed_vendor_library_or_launcher_requires_filter_probe(self):
        args = (self.lib, self.bin/'firefox', self.manifest, ['tested', 'tested'])
        (self.bin/'firefox').write_text('# new distribution launcher\n')
        self.assertEqual(launcher.compatible(*args)[0], Mode.VP9)
        self.manifest['firefox'][0]['identity'] = launcher.identity(self.lib, self.bin/'firefox')
        (self.lib/'libmozavutil.so').write_bytes(elf(b'changed-abi'))
        self.assertEqual(launcher.compatible(*args)[0], Mode.VP9)

    def test_bad_or_wrong_architecture_elf_is_rejected(self):
        for data in (b'not ELF', elf()[:65], elf()[:-3]):
            (self.lib/'firefox').write_bytes(data)
            with self.assertRaises(ValueError):launcher.build_id(self.lib/'firefox')
        data=bytearray(elf());struct.pack_into('<H', data, 18, 62)
        (self.lib/'firefox').write_bytes(data)
        with self.assertRaises(ValueError):launcher.build_id(self.lib/'firefox')

    def test_arguments_and_private_window_are_preserved(self):
        arguments=['--private-window', 'https://example.invalid/a?x=1&y=two words']
        cmd=launcher.command(Mode.MATCHED, launcher.LIB, launcher.BIN, arguments)
        self.assertEqual(cmd[-2:], arguments)
        self.assertNotIn('--disable-seccomp-filter-sandbox', cmd)
        self.assertIn(str(launcher.HELPER), cmd)

    def test_arch_direct_restart_keeps_browser_elf_and_libxul_with_the_codecs(self):
        with patch.object(launcher, 'ARCH', True):
            active = launcher.command(Mode.MATCHED, launcher.HOST/'firefox', launcher.HOST/'bin', [])
            fresh = launcher.command(Mode.MATCHED, launcher.LIB, launcher.BIN, [])
            fallback = launcher.command(Mode.VENDOR, launcher.HOST/'firefox', launcher.HOST/'bin', [])
        for name in ('firefox', 'libxul.so'):
            source = str(launcher.HOST/'firefox'/name)
            index = active.index(source)
            self.assertEqual(active[index-1:index+2], ['--ro-bind', source, str(launcher.LIB/name)])
            original = str(launcher.LIB/name)
            index = fresh.index(original)
            self.assertEqual(fresh[index-1:index+2], ['--ro-bind', original, original])
            self.assertNotIn(source, fallback)

    def test_nested_fallback_restores_original_libraries_and_launcher(self):
        cmd=launcher.command(Mode.VENDOR, launcher.HOST/'firefox', launcher.HOST/'bin', ['--version'])
        self.assertIn(str(launcher.LIB), cmd)
        self.assertIn(str(launcher.BIN/'firefox'), cmd)
        self.assertIn('--unsetenv', cmd)
        self.assertNotIn('/usr/lib64/libavcodec.so.63', cmd)
        self.assertEqual(cmd[-2:], [str(launcher.HOST/'bin/firefox'), '--version'])
        self.assertEqual(launcher.command(Mode.VENDOR, launcher.LIB, launcher.BIN, ['--version']),
                         ['/usr/bin/firefox', '--version'])

    def test_unknown_manifest_reaches_unmodified_browser(self):
        data=self.root/'data';data.mkdir()
        for manifest in ('{}', '[]', '{"schema":1,"ffmpeg_release":"tested","firefox":null}', '{'):
            with self.subTest(manifest=manifest):
                (data/'compatibility.json').write_text(manifest)
                with patch.object(launcher, 'DATA', data), patch.dict(os.environ, {}, clear=True), \
                     patch.object(launcher.subprocess, 'check_output', return_value='tested\ntested\n'), \
                     patch.object(launcher.os, 'execv') as execute, patch.object(sys, 'argv', ['firefox','--version']):
                    launcher.main()
                execute.assert_called_once_with('/usr/bin/firefox', ['/usr/bin/firefox','--version'])

    def test_namespace_denied_still_launches_original_browser(self):
        data=self.root/'data';data.mkdir()
        (data/'compatibility.json').write_text(json.dumps(self.manifest))
        with patch.object(launcher, 'DATA', data), patch.dict(os.environ, {}, clear=True), \
             patch.object(launcher.subprocess, 'check_output', return_value='tested\ntested\n'), \
             patch.object(launcher, 'compatible', return_value=(Mode.MATCHED,'tested')), \
             patch.object(launcher.subprocess, 'run', side_effect=subprocess.CalledProcessError(1,['bwrap'])), \
             patch.object(launcher.os, 'execv') as execute, patch.object(sys, 'argv', ['firefox','about:blank']):
            launcher.main()
        execute.assert_called_once_with('/usr/bin/firefox', ['/usr/bin/firefox','about:blank'])

    def test_failed_filter_probe_restores_nested_distribution_view(self):
        data = self.root/'data'
        data.mkdir()
        (data/'compatibility.json').write_text(json.dumps(self.manifest))
        host = self.root/'host'
        host.mkdir()
        (host/'bin').symlink_to(self.bin)
        (host/'firefox').symlink_to(self.lib)
        (self.lib/'libxul.so').write_bytes(elf(b'updated'))
        with patch.object(launcher, 'HOST', host), patch.object(launcher, 'DATA', data), \
             patch.dict(os.environ, {launcher.MARKER:'1'}, clear=True), \
             patch.object(launcher.subprocess, 'check_output', return_value='tested\ntested\n'), \
             patch.object(launcher.subprocess, 'run', side_effect=subprocess.TimeoutExpired('probe', 5)), \
             patch.object(launcher.os, 'execv') as execute, patch.object(sys, 'argv', ['firefox','about:blank']):
            launcher.main()
        argv = execute.call_args.args[1]
        self.assertIn('--unsetenv', argv)
        self.assertNotIn(str(data/'vp9-filter.so'), argv)
        self.assertEqual(argv[-1], 'about:blank')

    def test_disable_bypasses_packages_and_unmatched_namespace_marker(self):
        with patch.dict(os.environ, {'LIUQIN_FIREFOX_SYSTEM_FFMPEG':'0',launcher.MARKER:'1'}, clear=True), \
             patch.object(launcher, 'HOST', self.root/'empty'), \
             patch.object(launcher.subprocess, 'check_output', side_effect=AssertionError('disabled')), \
             patch.object(launcher.os, 'execv') as execute, patch.object(sys, 'argv', ['firefox','--version']):
            launcher.main()
        execute.assert_called_once_with('/usr/bin/firefox', ['/usr/bin/firefox','--version'])

    def prerequisites(self):
        # The native fixture must have the same empty RUNPATH as the target
        # filter. Devbox adds a host-only library path to its native linker.
        compiler = patch.dict(os.environ, {'CROSS_COMPILE': '', 'NIX_LDFLAGS': ''})
        compiler.start()
        self.addCleanup(compiler.stop)
        for name in ('usr/bin/bwrap','usr/lib64/libavcodec.so.63','usr/lib64/libavutil.so.61'):
            path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True);path.touch()

    def test_install_preserves_rpm_files_and_adds_only_local_entry(self):
        self.prerequisites()
        original=(self.bin/'firefox').read_bytes()
        self.assertTrue(firefox_media.install(self.root))
        self.assertEqual((self.bin/'firefox').read_bytes(),original)
        self.assertEqual((self.root/'usr/local/bin/firefox').resolve(),
                         self.root/'usr/local/libexec/liuqin-firefox')
        self.assertTrue((self.root/'usr/local/libexec/liuqin-firefox').stat().st_mode & 0o111)
        self.assertEqual(list((self.root/'usr/local/libexec/liuqin-firefox-host/bin').iterdir()),[])
        self.assertEqual((self.lib/'liuqin-ffvpx.so').read_bytes(), b'')
        dynamic = subprocess.check_output(['readelf', '-d', self.root/'usr/local/share/liuqin-firefox/vp9-filter.so'], text=True)
        self.assertIn('[$ORIGIN/liuqin-ffvpx.so]', dynamic)
        self.assertNotIn('RUNPATH', dynamic)
        manifest = json.loads((self.root/'usr/local/share/liuqin-firefox/compatibility.json').read_text())
        self.assertEqual(manifest['vp9_ffmpeg_release'],
                         firefox_media.fedora_ffmpeg.release(firefox_media.fedora_ffmpeg.record()))

    def test_filter_declines_only_vendor_software_vp9(self):
        self.prerequisites()
        system = self.lib.parent/'libavcodec.so.63'
        original = self.lib/'liuqin-ffvpx.so'
        probe = [sys.executable, '-I', PROJECT/'build/firefox/check-vp9.py', self.lib]
        stub = '''
            #include <string.h>
            static int vp9, opus, hardware;
            void *avcodec_find_decoder_by_name(const char *name) {
                if (SOFTWARE_VP9 && !strcmp(name, "vp9")) return &vp9;
                if (!strcmp(name, "opus")) return &opus;
                if (NATIVE && !strcmp(name, "vp9_v4l2m2m")) return &hardware;
                return 0;
            }
            int av_codec_is_decoder(void *codec) { return codec != 0; }
            void *av_codec_iterate(void **opaque) { return 0; }
        '''
        def compile_stub(path, native, software_vp9=True):
            subprocess.run(['cc', '-shared', '-fPIC', '-DNATIVE='+str(native),
                            '-DSOFTWARE_VP9='+str(int(software_vp9)), '-x', 'c',
                            '-', '-o', path], input=stub, text=True, check=True)
        compile_stub(system, 1)
        compile_stub(original, 0)
        firefox_media.build_filter(self.lib/'libmozavcodec.so')
        subprocess.run(probe, check=True)
        compile_stub(original, 1)
        self.assertEqual(subprocess.run(probe).returncode, 1)
        compile_stub(original, 0, software_vp9=False)
        result = subprocess.run(probe, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('no vp9 or libvpx-vp9 software decoder to filter', result.stderr)
        compile_stub(original, 0)
        compile_stub(system, 0)
        self.assertEqual(subprocess.run(probe).returncode, 1)

    def test_arch_desktop_uses_launcher_for_urls_and_actions(self):
        self.prerequisites()
        (self.root/'usr/lib64').rename(self.root/'usr/lib')
        (self.root/'etc').mkdir()
        (self.root/'etc/arch-release').touch()
        vendor = self.root/'usr/share/applications/firefox.desktop'
        vendor.parent.mkdir(parents=True)
        original = ('[Desktop Entry]\nName[zh_CN]=Firefox 浏览器\n'
                    'Exec=/usr/lib/firefox/firefox %u\nActions=private;\n'
                    '[Desktop Action private]\nExec=/usr/lib/firefox/firefox --private-window %u\n')
        vendor.write_text(original)
        self.assertTrue(firefox_media.install(self.root))
        local = (self.root/'usr/local/share/applications/firefox.desktop').read_text()
        self.assertIn('TryExec=/usr/bin/firefox\n', local)
        self.assertEqual(local.replace('TryExec=/usr/bin/firefox\n', '').replace(
            '/usr/local/bin/firefox', '/usr/lib/firefox/firefox'), original)
        self.assertEqual(vendor.read_text(), original)

    def test_debian_esr_menu_and_multiarch_codec_probe(self):
        self.prerequisites()
        multiarch = self.root/'usr/lib/aarch64-linux-gnu'
        multiarch.parent.mkdir()
        (self.root/'usr/lib64').rename(multiarch)
        esr = multiarch.parent/'firefox-esr'
        (multiarch/'firefox').rename(esr)
        (esr/'firefox').rename(esr/'firefox-esr')
        vendor = self.root/'usr/share/applications/firefox-esr.desktop'
        vendor.parent.mkdir(parents=True)
        vendor.write_text('[Desktop Entry]\nExec=/usr/lib/firefox-esr/firefox-esr %u\n')
        self.assertTrue(firefox_media.install(self.root))
        local = self.root/'usr/local/share/applications/firefox-esr.desktop'
        self.assertIn('Exec=/usr/local/bin/firefox %u', local.read_text())
        data = self.root/'usr/local/share/liuqin-firefox'
        version = json.loads((data/'compatibility.json').read_text())['ffmpeg_release']
        with (patch.object(launcher, 'DEBIAN', True), patch.object(launcher, 'ELF', 'firefox-esr'),
              patch.object(launcher, 'LIB', esr), patch.object(launcher, 'BIN', self.bin),
              patch.object(launcher, 'SYSTEM_LIB', multiarch), patch.object(launcher, 'DATA', data),
              patch.object(launcher.subprocess, 'check_output', return_value=(version+'\n')*2) as query,
              patch.object(launcher.subprocess, 'run') as probe, patch.object(launcher.os, 'execv') as execute,
              patch.dict(os.environ, {}, clear=True), patch.object(sys, 'argv', ['firefox', '--version'])):
            launcher.main()
        self.assertEqual(query.call_args.args[0][-2:], ['libavcodec63', 'libavutil61'])
        self.assertEqual(probe.call_args.args[0][-1], str(multiarch/'libavcodec.so.63'))
        self.assertEqual(execute.call_args.args[1][-3:], ['--', str(esr/'firefox-esr'), '--version'])

    def test_existing_local_launcher_and_missing_dependency_are_preserved(self):
        self.assertFalse(firefox_media.install(self.root))
        self.prerequisites()
        path=self.root/'usr/local/bin/firefox';path.parent.mkdir(parents=True)
        path.write_text('custom launcher')
        self.assertFalse(firefox_media.install(self.root))
        self.assertEqual(path.read_text(),'custom launcher')
        self.assertFalse((self.root/'usr/local/libexec/liuqin-firefox').exists())

    def test_parent_path_escape_is_rejected(self):
        self.prerequisites()
        (self.root/'usr/local').symlink_to('/tmp')
        with self.assertRaisesRegex(ValueError,'escapes root'):firefox_media.install(self.root)


if __name__ == '__main__':
    unittest.main(verbosity=2)
