#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the Arch recipe and its build routing without network or device access."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT/'build/lib'))
from archlinuxarm_flow import ArchLinuxArmFlow
import arch_packages
import arch_plasma_setup
from rootfs_common import recipe, require_fresh_setup
from source_flow import execute, kernel_fragments

spec = importlib.util.spec_from_file_location('arch_root', PROJECT/'build/scripts/build-archlinuxarm-root.py')
arch_root = importlib.util.module_from_spec(spec)
spec.loader.exec_module(arch_root)


class ArchTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((PROJECT/'build/devbox/build.example.json').read_text())
        self.data['rootfs_config'] = 'build/rootfs/archlinuxarm-plasma.json'
        self.flow = ArchLinuxArmFlow(self.data, Mock())

    def test_plan_uses_pinned_generic_base_and_independent_kernel(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            execute(self.data, 'plan', Mock(side_effect=AssertionError('plan executed a build')))
        plan = json.loads(stream.getvalue())
        self.assertEqual(plan['package_format'], 'pacman')
        self.assertIn('从 KDE 源码构建 plasma-setup ARM64 软件包', plan['steps'])
        self.assertEqual(plan['official_base']['architecture'], 'aarch64')
        self.assertTrue(plan['official_base']['url'].endswith('/'+plan['official_base']['archive']))
        self.assertNotIn('latest', plan['official_base']['url'])
        self.assertRegex(plan['official_base']['sha256'], r'^[a-f0-9]{64}$')
        self.assertEqual(plan['kernel_localversion'], '-liuqin-archlinuxarm')
        self.assertEqual(self.data['kernel_localversion'], '-liuqin-fedora')
        self.assertNotIn('build/kernel/configs/fedora.config', self.flow.data['kernel_fragments'])

    def test_default_desktop_builds_the_device_packages_and_shutdown_dependency(self):
        selected = set(self.flow.recipe['packages'])
        self.assertTrue(all(set(names) <= selected for names in arch_packages.GROUPS.values()))
        self.assertTrue({'python-dbus', 'base-devel', 'git', 'fprintd', 'zram-generator'} <= selected)
        self.assertIn('plasma-meta', selected)
        self.assertTrue({'plasma-desktop', 'plasma-login-manager', 'discover'}.isdisjoint(selected))
        self.assertNotIn('obs-studio', selected)
        self.assertNotIn('obs-studio', arch_packages.GROUPS)
        self.assertFalse(arch_packages.DEPENDS.get('obs-studio-plugin-liuqin-v4l2'))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'arch.json'
            path.write_text(json.dumps(dict(self.flow.recipe, remove=['python-dbus'])))
            with self.assertRaises(ValueError):
                recipe(path, 'archlinuxarm')
            path.write_text(json.dumps(dict(self.flow.recipe, packages=['@kde-desktop'])))
            with self.assertRaises(ValueError):
                recipe(path, 'archlinuxarm')

    def test_plymouth_selects_matching_kernel_and_arch_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'recipe.json'
            for enabled in (True, False):
                with self.subTest(enabled=enabled):
                    packages = self.flow.recipe['packages'].copy()
                    if not enabled:
                        packages.remove('plymouth')
                    path.write_text(json.dumps(dict(self.flow.recipe, packages=packages)))
                    flow = ArchLinuxArmFlow(dict(self.data, rootfs_config=str(path)), Mock())
                    settings = {}
                    base = json.loads(flow.kernel_source_lock().read_text())['config_fragments']
                    for name in [*base, *kernel_fragments(flow.data)]:
                        for line in (PROJECT/name).read_text().splitlines():
                            if line.startswith('CONFIG_'):
                                key, value = line.split('=', 1)
                                settings[key] = value
                    self.assertIn('landlock', settings['CONFIG_LSM'].strip('"').split(','))
                    self.assertEqual(settings['CONFIG_SECURITY_LANDLOCK'], 'y')
                    self.assertEqual(settings['CONFIG_BACKLIGHT_KTZ8866'], 'm' if enabled else 'y')
                    self.assertEqual(settings['CONFIG_SM_DISPCC_8450'], 'm' if enabled else 'y')
                    if enabled:
                        self.assertEqual(settings['CONFIG_FB_SIMPLE'], 'y')
                    with patch.object(flow, 'runtime', return_value=Path(tmp)) as runtime:
                        self.assertEqual(flow.boot_splash_runtime(), Path(tmp)/'splash' if enabled else None)
                        self.assertEqual(runtime.called, enabled)

    @patch('source_flow.fcntl.flock')
    def test_arch_targets_build_native_pacman_artifacts(self, lock):
        for action,group in [('libcamera','libcamera'),('obs-v4l2','obs-studio-plugin-liuqin-v4l2')]:
            with self.subTest(action=action), patch.object(ArchLinuxArmFlow, 'runtime', return_value=Path('/base')), \
                    patch('arch_packages.bundles', return_value={group:Path('/packages')}) as packages:
                execute(self.data, action, self.flow.run)
                self.assertEqual(packages.call_args.args[1:], (Path('/base/root.tar.gz'),[group]))
        with patch.object(ArchLinuxArmFlow,'board'), patch.object(ArchLinuxArmFlow,'kernel_packages') as packages:
            execute(self.data, 'kernel-rpms', self.flow.run)
            packages.assert_called_once()

    def test_account_and_required_system_components_are_validated(self):
        settings = self.flow.recipe
        self.assertTrue(settings['first_boot_setup'])
        for change in ({'user': 'pad'}, {'password_file': 'password'}, {'first_boot_setup': False},
                       {'first_boot_setup': False, 'user': 'root'}, {'remove': ['plasma-setup']},
                       {'remove': ['plymouth']}, {'remove': ['shadow']}, {'remove': ['pacman']}, {'remove': ['networkmanager']}):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)/'recipe.json'
                path.write_text(json.dumps(dict(settings, **change)))
                with self.assertRaises(ValueError):
                    recipe(path, 'archlinuxarm')

    def test_wizard_and_preconfigured_images_have_distinct_account_state(self):
        for wizard in (True, False):
            with self.subTest(wizard=wizard), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)/'root'
                (root/'etc').mkdir(parents=True)
                (root/'etc/passwd').write_text('root:x:0:0:root:/root:/bin/bash\n')
                settings = dict(self.flow.recipe)
                if not wizard:
                    settings.update(first_boot_setup=False, user='pad')
                with patch.object(arch_root.common, 'chroot') as chroot, \
                     patch.object(arch_root.common, 'configure_input'), patch.object(arch_root.common, 'configure_login_output'), \
                     patch.object(arch_root.common, 'configure_account') as account:
                    arch_root.configure(root, settings, Path(tmp))
                theme = root/'usr/share/plymouth/themes/liuqin-rotate-90/liuqin-rotate-90.plymouth'
                self.assertIn('Name=Arch Linux ARM', theme.read_text())
                quit_link = root/'etc/systemd/system/multi-user.target.wants/plymouth-quit.service'
                self.assertEqual(quit_link.readlink(), Path('/usr/lib/systemd/system/plymouth-quit.service'))
                if wizard:
                    account.assert_not_called()
                    chroot.assert_any_call(root, ['systemctl', 'enable', 'plasma-setup.service'])
                    self.assertIn('UserGroups=wheel', (root/'etc/xdg/plasmasetuprc').read_text())
                    self.assertFalse((root/'etc/plasma-setup-done').exists())
                else:
                    account.assert_called_once()
                    self.assertEqual((root/'etc/plasma-setup-done').read_text(), 'preconfigured\n')

    def test_local_package_probe_uses_pacman_for_version_and_supported_gui_option(self):
        # Plasma Setup 6.8.3 accepts --help but has no --version option.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'root'
            (root/'tmp').mkdir(parents=True)
            package = Path(tmp)/'plasma-setup.pkg.tar.xz'
            package.write_bytes(b'local package')
            args = SimpleNamespace(recipe=self.flow.recipe_path, setup_package=package)
            with patch.object(arch_root, 'pacman_root', return_value=contextlib.nullcontext()), \
                 patch.object(arch_root, 'initialize_keyring'), patch.object(arch_root, 'packages'), \
                 patch.object(arch_root, 'pacman_install') as install, \
                 patch.object(arch_root.common, 'chroot', side_effect=[None, None, StopIteration]) as chroot:
                with self.assertRaises(StopIteration):
                    arch_root.desktop(root, Path(tmp), args)
            install.assert_called_once_with(root, '-U', '/tmp/'+package.name)
            self.assertEqual(chroot.call_args_list[:2], [
                call(root, ['pacman', '-Q', 'plasma-setup']),
                call(root, ['env', 'QT_QPA_PLATFORM=offscreen', '/usr/lib/plasma-setup', '--help'])])

    def test_wizard_rejects_a_preconfigured_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'etc').mkdir()
            (root/'etc/passwd').write_text('alarm:x:1000:1000::/home/alarm:/bin/bash\n')
            with self.assertRaisesRegex(ValueError, 'alarm'):
                require_fresh_setup(root)
            (root/'etc/passwd').write_text('plasma-setup:x:970:970::/run/plasma-setup:/bin/sh\n')
            require_fresh_setup(root)
            (root/'etc/plasma-setup-done').touch()
            with self.assertRaisesRegex(ValueError, '完成标记'):
                require_fresh_setup(root)

    def test_source_and_package_are_pinned_for_aarch64(self):
        url, digest, filename, deps = arch_plasma_setup.package_info()
        self.assertRegex(url, r'^https://download\.kde\.org/stable/plasma/([0-9.]+)/plasma-setup-\1\.tar\.xz$')
        self.assertRegex(digest, r'^[0-9a-f]{64}$')
        self.assertTrue(filename.endswith('-aarch64.pkg.tar.xz'))
        self.assertIn('shadow', deps)

    def test_runtime_uses_verified_arch_archive_and_no_fedora_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            archive = cache/'base.tar.gz'
            archive.write_bytes(b'base fixture')
            def stage(name, inputs, build, artifacts):
                self.assertEqual(name, 'archlinuxarm-runtime')
                self.assertEqual(inputs['base'], self.flow.source['sha256'])
                self.assertIn('assembled/charger', artifacts)
                self.assertIn('assembled/splash', artifacts)
                build(cache)
                return cache
            with patch('archlinuxarm_flow.download', return_value=archive) as download, \
                 patch.object(self.flow, 'stage', side_effect=stage):
                self.assertEqual(self.flow.runtime(), cache/'assembled')
            self.assertEqual(download.call_args.args[-1], self.flow.source['sha256'])
            command, = self.flow.run.call_args.args
            self.assertEqual(command[2:5], ['runtime', '--archive', str(archive)])
            self.assertIn('--plymouth', command)
            self.assertTrue(self.flow.run.call_args.kwargs['root'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
