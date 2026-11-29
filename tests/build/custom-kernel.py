#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise build orchestration with a mock compiler; does not compile a kernel."""
import hashlib
import importlib.util
import json
import os
import subprocess
import tarfile
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

project = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('kernel_builder', project / 'build/scripts/build-liuqin-kernel.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class KernelTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir='/tmp')
        self.root = Path(self.temporary.name)
        self.source = self.root / 'source'; self.source.mkdir()
        self.out = self.root / 'out'
        self.config = self.root / 'custom.config'; self.config.write_text('CONFIG_ZRAM=y\n')
        self.compiler = self.root / 'mock-compiler'; self.compiler.write_bytes(b'MOCK COMPILER ONLY\n')
        # Mock compiler outputs are not executable ARM64 Images. Real entry
        # publication is exercised by kernel-common-fixes.py with a toolchain.
        self.lock=self.root/'mock-source-lock.json'
        record=json.loads((project/'build/kernel/source.json').read_text())
        record.pop('load_alignment',None)
        self.lock.write_text(json.dumps(record))
        self.calls = []
        self.commit = '1' * 40

    def tearDown(self):
        self.temporary.cleanup()

    def output(self, *command):
        if 'rev-parse' in command: return self.commit
        if 'status' in command: return ''
        if '--version' in command: return 'mock compiler'
        if 'show' in command: return '2026-10-10T00:00:00+00:00'
        self.fail(str(command))

    def compiler_run(self, command, **kwargs):
        self.calls.append(command)
        if 'defconfig' in command:
            (self.out / '.config').write_text('CONFIG_MOCK=y\n')
        if 'Image' in command:
            for name in ('arch/arm64/boot/Image', 'arch/arm64/boot/dts/qcom/sm8475-xiaomi-liuqin.dtb', 'vmlinux', 'System.map'):
                path = self.out / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(b'MOCK ONLY')

    def invoke(self, *arguments):
        selected=[] if '--source-lock' in arguments else ['--source-lock',str(self.lock)]
        with patch.object(sys, 'argv', ['builder', '--source', str(self.source), '--out', str(self.out), *selected, *arguments]), \
             patch.object(builder, 'output', side_effect=self.output), \
             patch.object(builder.shutil, 'which', return_value=str(self.compiler)), \
             patch.object(builder.subprocess, 'run', side_effect=self.compiler_run):
            builder.main()

    def test_custom_source_and_config_record_actual_config_hash(self):
        self.invoke('--custom', '--config', str(self.config))
        info = json.loads((self.out / 'build-info.json').read_text())
        self.assertEqual(info['build_kind'], 'custom')
        self.assertEqual(info['commit'], self.commit)
        self.assertEqual(info['config_sha256'], hashlib.sha256(self.config.read_bytes()).hexdigest())
        self.assertFalse(any('defconfig' in command for command in self.calls))
        self.assertTrue(any('Image' in command for command in self.calls))

    def test_folio_power_is_built_for_the_image_and_installed_in_extra(self):
        self.invoke('--custom')
        module_arg = 'M=' + str(project / 'device/folio-firmware')
        module_build, install = [cmd for cmd in self.calls if module_arg in cmd]
        self.assertEqual(module_build[-1], 'modules')
        self.assertEqual(install[-1], 'modules_install')
        for command in (module_build, install):
            self.assertIn('O=' + str(self.out), command)
            self.assertIn('MO=' + str(self.out / 'folio-power'), command)
        self.assertIn('INSTALL_MOD_DIR=extra', install)
        self.assertIn('INSTALL_MOD_PATH=' + str(self.out / 'modules'), install)
        inputs = json.loads((self.out / 'build-info.json').read_text())['folio_power']
        for name in ('Makefile', 'liuqin_folio_power.c'):
            content = (project / 'device/folio-firmware' / name).read_bytes()
            self.assertEqual(inputs[name], hashlib.sha256(content).hexdigest())

    def test_packager_preserves_legacy_inventory_and_requires_declared_folio(self):
        subprocess.run(['git', 'init', '-q', self.source], check=True)
        subprocess.run(['git', '-C', self.source, '-c', 'user.name=test', '-c',
                        'user.email=test@example.org', '-c', 'commit.gpgsign=false', 'commit',
                        '-qm', 'fixture', '--allow-empty'], check=True)
        release = '7.3.6-liuqin-test'
        tree = 'lib/modules/' + release
        (self.source / 'Makefile').write_text('modules_install:\n\tinstall -Dm644 "$(O)/demo.ko" '
            f'"$(INSTALL_MOD_PATH)/{tree}/kernel/demo.ko"\n')
        for name, content in [('.config', 'CONFIG_MODULES=y'), ('arch/arm64/boot/Image', 'image'),
                              ('modules.order', 'demo.o\n'), ('demo.ko', 'in-tree'),
                              ('include/config/kernel.release', release)]:
            path = self.out / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        # The fixture stores its vermagic as plain text. The full RPM build uses kmod.
        modinfo = self.root / 'modinfo'
        modinfo.write_text('#!/bin/sh\ncat "$3"\n')
        modinfo.chmod(0o755)
        dest = self.root / 'package'
        env = dict(os.environ, KERNEL_DIR=str(self.source), KERNEL_OUT=str(self.out),
                   OUT_DIR=str(dest), OBJCOPY='true', DEPMOD='true', REBUILD_MODULES='0', KERNEL_COMMIT='',
                   PATH=str(self.root) + os.pathsep + os.environ['PATH'])
        def package():
            return subprocess.run(['sh', project / 'build/scripts/build-liuqin-kernel-modules.sh'],
                                  env=env, capture_output=True, text=True)
        item = tree + '/extra/liuqin_folio_power.ko'
        self.assertEqual(package().returncode, 0)
        self.assertNotIn(item, (dest / 'modules.manifest').read_text())
        (self.out / 'build-info.json').write_text(json.dumps({'folio_power': {}}))
        self.assertIn('missing compiled', package().stderr)
        binary = self.out / 'modules' / item
        binary.parent.mkdir(parents=True)
        binary.write_text('another-release SMP\n')
        self.assertIn('built for another kernel', package().stderr)
        binary.write_text(release + ' SMP\n')
        result = package()
        self.assertEqual(result.returncode, 0, result.stderr)
        with tarfile.open(dest / 'modules.tar') as archive:
            self.assertEqual(archive.extractfile('usr/' + item).read(), binary.read_bytes())
        self.assertIn(hashlib.sha256(binary.read_bytes()).hexdigest() + '  usr/' + item,
                      (dest / 'modules.manifest').read_text().splitlines())

    def test_explicit_source_record_supplies_its_own_fragments_and_identity(self):
        record=json.loads((project/'build/kernel/source.json').read_text())
        record.update(commit=self.commit,upstream_base='2'*40,config_fragments=[str(self.config)])
        lock=self.root/'source.json';lock.write_text(json.dumps(record))
        self.invoke('--custom','--source-lock',str(lock),'--configure-only')
        merge=next(command for command in self.calls if any(str(x).endswith('merge_config.sh') for x in command))
        self.assertIn(str(self.config),merge)
        identity=json.loads((self.out/'build-inputs.json').read_text())
        self.assertEqual(identity['upstream_base'],'2'*40)
        self.assertEqual(identity['source_lock_sha256'],hashlib.sha256(lock.read_bytes()).hexdigest())

    def test_locked_build_still_rejects_unlocked_source(self):
        with self.assertRaises(SystemExit): self.invoke('--configure-only')
        self.assertFalse(self.calls)

    def test_extra_fragment_is_applied_after_default_device_fragments(self):
        fragment = project / 'build/kernel/configs/custom-zram.config'
        self.invoke('--custom', '--config-fragment', str(fragment), '--configure-only')
        merge = next(command for command in self.calls if 'merge_config.sh' in ' '.join(command))
        self.assertEqual(merge[-1], str(fragment))
        self.assertFalse(any('Image' in command for command in self.calls))


if __name__ == '__main__':
    unittest.main(verbosity=2)
