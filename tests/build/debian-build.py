#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check Debian recipe routing, account policy and native packages offline."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT/'build/lib'))
from debian_flow import DebianFlow
import debian_packages
import debian_plasma_setup as setup
from rootfs_common import configure_login_output, recipe
from source_flow import execute, load_module

builder = load_module('debian_root', PROJECT/'build/scripts/build-debian-root.py')


class DebianTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((PROJECT/'build/devbox/build.example.json').read_text())
        self.data['rootfs_config'] = 'build/rootfs/debian-plasma.json'

    def test_offline_plan_pins_forky_and_selects_deb(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            execute(self.data, 'plan', Mock(side_effect=AssertionError('plan attempted a build')))
        plan = json.loads(stream.getvalue())
        self.assertEqual(plan['package_format'], 'deb')
        self.assertEqual(plan['kernel_localversion'], '-liuqin-debian')
        self.assertEqual(self.data['kernel_localversion'], '-liuqin-fedora')
        base = plan['official_base']
        self.assertEqual((base['release'], base['architecture']), ('forky', 'arm64'))
        self.assertRegex(base['url'], r'/[0-9a-f]{40}/forky/oci/blobs/rootfs\.tar\.gz$')
        self.assertRegex(base['sha256'], r'^[0-9a-f]{64}$')
        self.assertIn('Suites: '+base['release']+'\n', builder.SOURCES)
        self.assertIn('Signed-By:', builder.SOURCES)
        self.assertIn('kde-standard', plan['recipe']['packages'])
        self.assertTrue({'pkexec', 'libnotify-bin'} <= set(builder.DESKTOP) | set(plan['recipe']['packages']))
        self.assertIn('从 KDE 源码构建 plasma-setup ARM64 软件包', plan['steps'])

    def test_account_modes_and_required_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'etc').mkdir()
            (root/'etc/passwd').write_text('root:x:0:0:root:/root:/bin/bash\n')
            path = root/'recipe.json'
            data = json.loads((PROJECT/self.data['rootfs_config']).read_text())
            for remove in ('sudo', 'plasma-setup', 'kwin-wayland', 'plasma-login-manager', 'iio-sensor-proxy'):
                path.write_text(json.dumps(dict(data, remove=[remove])))
                with self.subTest(remove=remove), self.assertRaises(ValueError):
                    recipe(path, 'debian')
            for wizard in (True, False):
                output = root/str(wizard)
                output.mkdir()
                (output/'etc').mkdir()
                (output/'etc/passwd').write_bytes((root/'etc/passwd').read_bytes())
                (output/'usr/sbin').mkdir(parents=True)
                (output/'usr/sbin/sshd').touch()
                (output/'etc/pam.d').mkdir()
                (output/'etc/pam.d/kde-fingerprint').write_text('auth required pam_fprintd.so\n')
                settings = dict(data, first_boot_setup=wizard, hostname='liuqin')
                if not wizard:
                    settings['user'] = 'pad'
                with (patch.object(builder.common, 'configure_input'),
                      patch.object(builder, 'configure_splash'),
                      patch.object(builder.common, 'configure_flatpak'),
                      patch.object(builder.firefox_media, 'install', return_value=True),
                      patch.object(builder.common, 'configure_login_output') as login,
                      patch.object(builder.common, 'chroot') as chroot,
                      patch.object(builder.common, 'configure_account') as account):
                    chroot.return_value.stdout = '4:6.7.4-2+b1' if wizard else '4:6.8.2-1'
                    builder.configure(output, settings, root)
                login.assert_called_once_with(output, fixed_brightness_steps=wizard)
                self.assertIn('zram-size = min(ram, 8192)', (output/'etc/systemd/zram-generator.conf').read_text())
                keygen = (output/'etc/systemd/system/sshd-keygen.service.d/10-liuqin.conf').read_text()
                self.assertIn('ConditionFirstBoot=\n', keygen)
                if wizard:
                    account.assert_not_called()
                    self.assertIn('UserGroups=sudo', (output/'etc/xdg/plasmasetuprc').read_text())
                    chroot.assert_any_call(output, ['systemctl', 'enable', 'plasma-setup.service'])
                    self.assertFalse((output/'etc/plasma-setup-done').exists())
                else:
                    account.assert_called_once_with(output, settings, root, admin_group='sudo')
                    self.assertTrue((output/'etc/plasma-setup-done').is_file())

    def test_kwin_67_lux_thresholds(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(PROJECT/'device/rootfs-overlay/usr/share/liuqin', root/'usr/share/liuqin')
            configure_login_output(root, fixed_brightness_steps=True)
            desktop = json.loads((root/'etc/xdg/kwinoutputconfig.json').read_text())[0]['data'][0]
            curve = desktop['autoBrightnessCurve']
            self.assertTrue(desktop['automaticBrightness'])
            self.assertEqual(len(curve), 11)
            self.assertTrue(all(a < b for a, b in zip(curve, curve[1:])))
            self.assertEqual(curve[-1], 4000)
            self.assertAlmostEqual((0 - curve[0]) / (curve[1] - curve[0]) / 10, 4 / 255)
            # The 10% point (25.5/255) lies just below the OEM 26/255 point at 17 lux.
            self.assertAlmostEqual(curve[1], 13 + (17 - 13) * (25.5 - 20) / (26 - 20))
            greeter = json.loads((root/'usr/share/liuqin/plasma-login/kwinoutputconfig.json').read_text())
            self.assertNotIn('autoBrightnessCurve', greeter[0]['data'][0])

    def test_debian_routes_native_update_packages(self):
        with patch.object(DebianFlow, 'board'), patch.object(DebianFlow, 'kernel_packages') as packages, \
             patch('source_flow.fcntl.flock'):
            execute(self.data, 'kernel-rpms', Mock())
            packages.assert_called_once()
        for action, group in [('libcamera', 'libcamera'), ('obs-v4l2', 'obs-studio-plugin-liuqin-v4l2')]:
            with (self.subTest(action=action), patch('source_flow.fcntl.flock'),
                  patch.object(debian_packages, 'bundle') as bundle):
                execute(self.data, action, Mock())
                flow, selected = bundle.call_args.args
                self.assertIsInstance(flow, DebianFlow)
                self.assertEqual(selected, group)

    def test_optional_desktop_packages_use_matching_board_dependencies(self):
        self.assertEqual(set(debian_packages.selected_groups(['obs-studio-plugin-liuqin-v4l2'])),
                         {'ffmpeg', 'obs-studio-plugin-liuqin-v4l2'})
        self.assertEqual(set(debian_packages.selected_groups(['kamoso'])),
                         {'ffmpeg', 'kamoso', 'libcamera', 'liuqin-pipewire-libcamera'})
        self.assertIn('libcamera-v4l2', debian_packages.selected_groups(['libcamera-tools'])['libcamera'])
        packages = recipe(PROJECT/self.data['rootfs_config'], 'debian')['packages']
        self.assertEqual(set(debian_packages.selected_groups(packages)), set(debian_packages.GROUPS))
        self.assertNotIn('obs-studio', packages)
        self.assertNotIn('liuqin-resume-display', packages)

    def test_setup_source_matches_native_package_version(self):
        with patch.object(setup, 'download') as download:
            setup.archive()
        url, path, digest = download.call_args.args
        self.assertTrue(url.endswith('/'+setup.UPSTREAM+'/'+path.name))
        self.assertEqual(path.name, 'plasma-setup-'+setup.UPSTREAM+'.tar.xz')
        self.assertRegex(digest, r'^[a-f0-9]{64}$')
        self.assertEqual(setup.FILENAME, 'plasma-setup_'+setup.VERSION+'_arm64.deb')

    def test_apt_keeps_local_board_abis_and_leaves_firefox_updatable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            builder.pin_board_packages(root, ['firefox-esr', 'ffmpeg', 'libclc-22', 'libcamera0.7', 'libcamera-v4l2'])
            text = (root/'etc/apt/preferences.d/liuqin-board').read_text()
            self.assertEqual(text, 'Package: ffmpeg libcamera-v4l2 libcamera0.7 libclc-22\n'
                                   'Pin: release o=Debian\nPin-Priority: 1\n')


if __name__ == '__main__':
    unittest.main(verbosity=2)
