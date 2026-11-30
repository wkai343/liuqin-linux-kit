#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check Fedora routing, OCI rejection and the actual cross-architecture RPM format."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

PROJECT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(PROJECT/'build/lib'),str(PROJECT/'shared')]
import fedora_oci
from fedora_flow import FedoraFlow
from rpm_package import build as rpm
spec=importlib.util.spec_from_file_location('fedora_root_builder',PROJECT/'build/scripts/build-fedora-root.py')
root_builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(root_builder)
spec=importlib.util.spec_from_file_location('board_payload_test',PROJECT/'build/scripts/build-liuqin-rpms.py')
board=importlib.util.module_from_spec(spec);spec.loader.exec_module(board)


class FedoraTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.work=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()

    @unittest.skipUnless(shutil.which('rpmbuild') and shutil.which('rpm'), 'RPM tools unavailable')
    def test_folio_rpm_contains_both_default_images_and_no_install_scripts(self):
        root = self.work / 'payload'
        package = board.folio_rpm(root, '1.0', self.work / 'rpms')
        listing = subprocess.check_output(['rpm', '-qpl', package], text=True).splitlines()
        command = '/usr/local/bin/liuqin-folio-fw'
        self.assertIn(command, listing)
        self.assertTrue(os.access(root / command.lstrip('/'), os.X_OK))
        tool = runpy.run_path(str(root / command.lstrip('/')))
        for key in ('STOCK', 'CUSTOM'):
            path = tool[key]
            self.assertIn(str(path), listing)
            source = PROJECT / 'device/folio-firmware/images' / path.name
            self.assertEqual((root / path.relative_to('/')).read_bytes(), source.read_bytes())
        self.assertEqual(subprocess.check_output(['rpm', '-qp', '--scripts', package]), b'')

    def test_plasma_light_curve_is_desktop_only_and_preserves_user_configuration(self):
        root=self.work/'root';root.mkdir()
        user=root/'home/wk/.config/kwinoutputconfig.json'
        user.parent.mkdir(parents=True)
        saved='[{"name":"outputs","data":[{"connectorName":"DSI-1","automaticBrightness":false}]}]\n'
        user.write_text(saved)
        shutil.copytree(PROJECT/'device/rootfs-overlay',root,dirs_exist_ok=True)
        root_builder.configure_login_output(root)
        self.assertEqual(user.read_text(),saved)
        desktop=json.loads((root/'etc/xdg/kwinoutputconfig.json').read_text())[0]['data'][0]
        greeter=json.loads((root/'usr/share/liuqin/plasma-login/kwinoutputconfig.json').read_text())[0]['data'][0]
        self.assertTrue(desktop['automaticBrightness'])
        self.assertNotIn('automaticBrightness',greeter)
        self.assertNotIn('autoBrightnessCurve',greeter)
        self.assertEqual(desktop['connectorName'],'DSI-1')
        for output in (desktop, greeter):
            self.assertEqual((output['transform'], output['scale'], output['autoRotation']),
                             ('Rotated270', 2, 'InTabletMode'))
        curve=desktop['autoBrightnessCurve']
        self.assertEqual(len(curve),29)
        self.assertEqual(curve[0],[0,4/255])
        self.assertEqual(curve[-1],[4000,1])
        self.assertEqual(dict(curve)[30],46/255)
        self.assertTrue(all(a[0]<b[0] and 0<a[1]<=b[1]<=1 for a,b in zip(curve,curve[1:])))
        reference=json.loads((root/'usr/share/liuqin/auto-brightness-reference.json').read_text())
        self.assertEqual(reference['source']['rom'],'OS2.0.6.0.VMYCNXM')

    def image(self, architecture='arm64', member='etc/test'):
        layer=io.BytesIO()
        with tarfile.open(fileobj=layer,mode='w') as tar:
            entry=tarfile.TarInfo(member);data=b'test';entry.size=len(data)
            entry.uid=os.getuid();entry.gid=os.getgid();entry.mode=0o644
            tar.addfile(entry,io.BytesIO(data))
        blobs={}
        def add(data,media):
            digest=hashlib.sha256(data).hexdigest();blobs['blobs/sha256/'+digest]=data
            return dict(mediaType=media,digest='sha256:'+digest,size=len(data))
        config=add(json.dumps(dict(architecture=architecture,os='linux')).encode(),'application/vnd.oci.image.config.v1+json')
        descriptor=add(layer.getvalue(),'application/vnd.oci.image.layer.v1.tar')
        manifest=add(json.dumps(dict(schemaVersion=2,config=config,layers=[descriptor])).encode(),'application/vnd.oci.image.manifest.v1+json')
        blobs['index.json']=json.dumps(dict(schemaVersion=2,manifests=[manifest])).encode()
        target=self.work/'image.tar'
        with tarfile.open(target,'w') as tar:
            for name,data in blobs.items():
                entry=tarfile.TarInfo(name);entry.size=len(data);tar.addfile(entry,io.BytesIO(data))
        return target,hashlib.sha256(target.read_bytes()).hexdigest()

    def test_oci_valid_layer_uses_numeric_owners(self):
        archive,digest=self.image();root=self.work/'root';fedora_oci.extract(archive,digest,root)
        self.assertEqual((root/'etc/test').read_bytes(),b'test')
        self.assertEqual((root/'etc/test').stat().st_uid,os.getuid())

    def test_oci_wrong_architecture_stops_before_creating_root(self):
        archive,digest=self.image(architecture='amd64');root=self.work/'root'
        with self.assertRaisesRegex(ValueError,'ARM64'):fedora_oci.extract(archive,digest,root)
        self.assertFalse(root.exists())

    def test_oci_traversal_stops_before_creating_root(self):
        archive,digest=self.image(member='../escape');root=self.work/'root'
        with self.assertRaisesRegex(ValueError,'越界'):fedora_oci.extract(archive,digest,root)
        self.assertFalse(root.exists());self.assertFalse((self.work/'escape').exists())

    def test_display_recovery_user_unit_is_activated_in_board_payload(self):
        busybox=self.work/'busybox';busybox.write_bytes(b'fixture');busybox.chmod(0o755)
        root=self.work/'board';root.mkdir()
        storage_fixture=self.work/'storage-helper';storage_fixture.write_bytes(b'fixture');storage_fixture.chmod(0o755)
        board.board_overlay(root,busybox,storage_fixture)
        for source in (PROJECT/'device/rootfs-overlay').rglob('*'):
            if source.is_file():
                rel = source.relative_to(PROJECT/'device/rootfs-overlay')
                self.assertEqual((root/rel).read_bytes(), source.read_bytes(), rel)
                self.assertFalse((PROJECT/'build/rootfs/plasma-overlay'/rel).exists(), rel)
        self.assertTrue((root/'usr/local/libexec/liuqin_display_kscreen.py').is_file())
        guard = root/'etc/systemd/system/basic.target.requires/liuqin-storage-guard.service'
        self.assertEqual(guard.readlink(), Path('../liuqin-storage-guard.service'))
        self.assertIn('ExecStart=/usr/local/sbin/liuqin-storage-guard', guard.read_text().splitlines())
        self.assertFalse((root/'etc/chrony/conf.d/90-liuqin-no-rtc-bootstrap.conf').exists())
        unit=root/'etc/systemd/user/liuqin-display-recovery.service'
        link=root/'etc/systemd/user/default.target.wants/liuqin-display-recovery.service'
        helper=root/'usr/local/libexec/liuqin-display-recovery'
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(),unit)
        self.assertTrue(helper.stat().st_mode & 0o111)
        self.assertEqual(helper.read_bytes(),(PROJECT/'device/board-overlay/usr/local/libexec/liuqin-display-recovery').read_bytes())
        observer=root/'usr/libexec/liuqin-splash-output-observer'
        self.assertTrue(observer.stat().st_mode & 0o111)
        self.assertEqual(observer.read_bytes(),(PROJECT/'device/board-overlay/usr/libexec/liuqin-splash-output-observer').read_bytes())
        self.assertTrue((root/'etc/systemd/system/liuqin-splash-orientation.service').is_file())
        self.assertEqual((root/'usr/libexec/liuqin-storage-seal').read_bytes(),storage_fixture.read_bytes())
        self.assertFalse((root/'etc/systemd/system/liuqin-boot-usb-storage.service').exists())
        battery=root/'etc/systemd/system/multi-user.target.wants/liuqin-mipps-battery-auth.service'
        self.assertTrue(battery.is_symlink())
        self.assertEqual(battery.resolve(),root/'etc/systemd/system/liuqin-mipps-battery-auth.service')
        watcher=root/'etc/systemd/system/multi-user.target.wants/liuqin-mipps-auth.path'
        self.assertTrue(watcher.is_symlink())
        self.assertEqual(watcher.resolve(),root/'etc/systemd/system/liuqin-mipps-auth.path')
        self.assertFalse((root/'etc/systemd/system/liuqin-mipps-auth.service.d/10-allow-unverified-adapter.conf').exists())
        charger=(root/'etc/systemd/system/liuqin-mipps-auth.service').read_text()
        self.assertIn('After=liuqin-mipps-battery-auth.service',charger)
        self.assertIn('--role-first',charger)
        self.assertIn('--watch',charger)
        observer=root/'usr/local/bin/liuqin-charge-status'
        self.assertTrue(observer.stat().st_mode & 0o111)
        self.assertEqual(observer.read_bytes(),(PROJECT/'device/board-overlay/usr/local/bin/liuqin-charge-status').read_bytes())
        thermal=root/'etc/systemd/system/multi-user.target.wants/liuqin-charge-thermal.service'
        self.assertTrue(thermal.is_symlink())
        self.assertEqual(thermal.resolve(),root/'etc/systemd/system/liuqin-charge-thermal.service')
        self.assertTrue((root/'usr/local/libexec/liuqin-charge-thermal').stat().st_mode & 0o111)
        self.assertTrue((root/'usr/share/liuqin/charge-thermal.json').is_file())
        for name in ('usr/local/sbin/liuqin-gnome-usb-rescue','usr/local/sbin/liuqin-rescue',
                     'usr/local/bin/liuqin-shell','etc/systemd/system/liuqin-gnome-usb-rescue.service'):
            self.assertFalse((root/name).exists(),name)
        self.assertIn('ConditionUser=!root',unit.read_text())
        self.assertIn('NoNewPrivileges=yes',unit.read_text())

    def test_plasma_filters_gnome_refresh_even_from_old_sensor_bundles(self):
        archive = self.work/'sensors.tar'
        overlay = PROJECT/'device/sensors-overlay'
        rule = Path('etc/polkit-1/rules.d/49-liuqin-sensorproxy.rules')
        self.assertEqual(list(overlay.rglob('*refresh*')), [])
        with tarfile.open(archive, 'w') as tar:
            tar.add(overlay, arcname='.')
            stale_policy = b'// legacy org.freedesktop.systemd1.manage-units grant'
            for name in ['etc/systemd/system/liuqin-sensor-proxy-refresh.service',
                         'etc/systemd/user/liuqin-sensor-proxy-session-refresh.service',
                         'usr/local/sbin/liuqin-sensor-proxy-refresh',
                         'usr/local/sbin/liuqin-sensor-proxy-session-refresh',
                         'etc/polkit-1/rules.d/50-liuqin-gnome-sensor-refresh.rules']:
                tar.addfile(tarfile.TarInfo(name))
            for prefix, target, unit in [('system','graphical','liuqin-sensor-proxy-refresh.service'),
                                         ('user','graphical-session','liuqin-sensor-proxy-session-refresh.service')]:
                link = tarfile.TarInfo(f'etc/systemd/{prefix}/{target}.target.wants/{unit}')
                link.type = tarfile.SYMTYPE
                link.linkname = '../' + unit
                tar.addfile(link)
            elf = b'\x7fELF\x02\x01' + bytes(12) + b'\xb7\x00'
            for name, data in [(str(rule), stale_policy), ('usr/lib/python3.15/site-packages/ssc_server/ssc.py', b'mock'),
                               ('usr/lib/python3.15/site-packages/keep/ssc.py', b'other module'), ('usr/bin/hexagonrpcd', elf),
                               ('usr/bin/ssccli', elf), ('usr/local/libexec/liuqin-iio-sensor-proxy', elf)]:
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                tar.addfile(entry, io.BytesIO(data))
        project = self.work/'project'
        project.mkdir()
        for component in ('hexagonrpc','libssc','iio-sensor-proxy'):
            directory = project/'inputs/sensor-stack-src'/component
            directory.mkdir(parents=True)
            (directory/'COPYING').write_text('test fixture')
        root = self.work/'payload'
        with patch('device_payload.PROJECT', project):
            board.sensor_payload(archive, root)
        self.assertEqual((root/rule).read_bytes(), (overlay/rule).read_bytes())
        self.assertIn('claim-sensor', (root/rule).read_text())
        self.assertNotIn('manage-units', (root/rule).read_text())
        self.assertEqual(list(root.rglob('*refresh*')), [])
        self.assertFalse((root/'usr/lib/python3.15/site-packages/ssc_server').exists())
        self.assertEqual((root/'usr/lib/python3.15/site-packages/keep/ssc.py').read_bytes(), b'other module')
        self.assertTrue((root/'etc/systemd/system/iio-sensor-proxy.service.d/90-liuqin-ssc.conf').is_file())

    def test_root_builder_prunes_expected_retired_desktop_rescue_activation(self):
        root=self.work/'root';path=root/'etc/systemd/system/multi-user.target.wants/liuqin-gnome-usb-rescue.service'
        path.parent.mkdir(parents=True);path.symlink_to('../liuqin-gnome-usb-rescue.service')
        root_builder.common.remove_desktop_rescue_activation(root)
        self.assertFalse(path.is_symlink())
        path.symlink_to('../custom.service')
        with self.assertRaisesRegex(ValueError,'modified retired'):
            root_builder.common.remove_desktop_rescue_activation(root)

    def test_fedora_target_uses_fedora_base_and_keeps_kernel_defaults(self):
        original=dict(rootfs_config=str(PROJECT/'build/rootfs/fedora-plasma.json'),kernel_fragments=[],
            kernel_localversion='-liuqin-test',kernel_source='sources/test',package_version='0.1.0',jobs=2)
        flow=FedoraFlow(original,lambda *_a,**_k:self.fail('unexpected build'))
        self.assertEqual(original['kernel_fragments'],[])
        self.assertIn('build/kernel/configs/fedora.config',flow.data['kernel_fragments'])
        self.assertIn('CONFIG_PM_DEBUG=y',(PROJECT/'build/kernel/configs/fedora.config').read_text().splitlines())
        self.assertIn('build/kernel/configs/firmware-splash.config',flow.data['kernel_fragments'])
        from source_flow import kernel_fragments
        self.assertIn('-fedora',flow.data['kernel_localversion'])
        self.assertEqual(flow.source['release'],'45')
        with patch('fedora_flow.download',return_value=self.work/'fedora-base') as download:
            self.assertEqual(flow.target_base(),self.work/'fedora-base')
        self.assertEqual(download.call_args.args[0],flow.source['url'])
        self.assertIn('fedora-base',str(download.call_args.args[1]))
        self.assertNotIn('runtime_base',flow.plan())
        self.assertIn('out/build/from-source',flow.plan()['output'])
        self.assertEqual(flow.plan()['steps'][0],'官方 Fedora 45 ARM64 基础系统')
        flow.source=dict(flow.source,release='test-release')
        self.assertEqual(flow.plan()['steps'][0],'官方 Fedora test-release ARM64 基础系统')

    def test_firmware_splash_default_precedes_explicit_custom_fragments(self):
        from source_flow import kernel_fragments
        config=dict(rootfs_config=str(PROJECT/'build/rootfs/fedora-plasma.json'),
                    kernel_fragments=['custom-display.config'],kernel_localversion='-liuqin-test',kernel_source='sources/test')
        flow=FedoraFlow(config,lambda *_a,**_k:self.fail('unexpected build'))
        fragments=kernel_fragments(flow.data)
        self.assertLess(fragments.index('build/kernel/configs/native-display.config'),
                        fragments.index('build/kernel/configs/firmware-splash.config'))
        self.assertLess(fragments.index('build/kernel/configs/firmware-splash.config'),
                        fragments.index('custom-display.config'))

    def test_fedora_without_splash_keeps_builtin_backlight_default(self):
        recipe=json.loads((PROJECT/'build/rootfs/fedora-plasma.json').read_text())
        recipe['packages'].remove('plymouth')
        path=self.work/'no-splash.json';path.write_text(json.dumps(recipe))
        config=dict(rootfs_config=str(path),kernel_fragments=[],kernel_localversion='-liuqin-test',kernel_source='sources/test')
        flow=FedoraFlow(config,lambda *_a,**_k:self.fail('unexpected build'))
        self.assertNotIn('build/kernel/configs/firmware-splash.config',flow.data['kernel_fragments'])
        self.assertIsNone(flow.boot_splash_runtime())

    def test_v2_root_accepts_only_the_known_fedora_sbin_merge(self):
        sys.path.insert(0,str(PROJECT/'tests'))
        from kernel_fixtures import kernel_fixture,install_fixture,archive_root
        from liuqin_artifacts import inspect_root,contract_hashes,ArtifactError
        from liuqin_kernel import verify_installed
        fixture=kernel_fixture(self.work/'kernel','6.17.0-liuqin-fedora')
        root=self.work/'root';root.mkdir();install_fixture(root,'6.17.0-liuqin-fedora',fixture)
        directory=root/'usr/local/sbin';directory.rename(root/'usr/local/bin');directory.symlink_to('bin')
        archive=self.work/'root.tar.gz';archive_root(root,archive)
        inspect_root(archive,contract_hashes(fixture[3]),profile='native-updatable')
        verify_installed(root,fixture[3])
        directory.unlink();directory.symlink_to('/other/bin');archive_root(root,archive)
        with self.assertRaises(ValueError):verify_installed(root,fixture[3])
        with self.assertRaisesRegex(ArtifactError,'存储保护'):
            inspect_root(archive,contract_hashes(fixture[3]),profile='native-updatable')

    def test_installed_fedora_guard_alias_keeps_owner_and_executable_checks(self):
        sys.path.insert(0,str(PROJECT/'tests'))
        from kernel_fixtures import kernel_fixture,install_fixture
        from liuqin_kernel import verify_installed
        fixture=kernel_fixture(self.work/'kernel','6.17.0-liuqin-fedora')
        root=self.work/'root';root.mkdir();install_fixture(root,'6.17.0-liuqin-fedora',fixture)
        directory=root/'usr/local/sbin';directory.rename(root/'usr/local/bin');directory.symlink_to('bin')
        guard=root/'usr/local/bin/liuqin-storage-guard'
        guard.chmod(0o777)
        with self.assertRaisesRegex(ValueError,'权限'):verify_installed(root,fixture[3])
        guard.chmod(0o755);guard.rename(guard.with_name('real-guard'));guard.symlink_to('real-guard')
        with self.assertRaisesRegex(ValueError,'普通文件'):verify_installed(root,fixture[3])

    def test_input_environment_preserves_native_wayland_and_enables_x11_modules(self):
        script=PROJECT/'build/rootfs/fedora-input-env.sh'
        shell='GTK_IM_MODULE=ibus; QT_IM_MODULE=ibus; QT_IM_MODULES="wayland;fcitx"; SDL_IM_MODULE=ibus; . "$1"; printf "%s\\n" "$XMODIFIERS" "${QT_IM_MODULES-unset}" "${GTK_IM_MODULE-unset}" "${QT_IM_MODULE-unset}" "${SDL_IM_MODULE-unset}"'
        for session,expected in [('wayland',['@im=fcitx','unset','unset','unset','unset']),
                                 ('x11',['@im=fcitx','unset','fcitx','fcitx','fcitx'])]:
            result=subprocess.run(['sh','-c',shell,'sh',str(script)],env=dict(os.environ,XDG_SESSION_TYPE=session),capture_output=True,text=True,check=True)
            self.assertEqual(result.stdout.splitlines(),expected)

    def test_fedora_can_replace_maliit_but_keeps_the_first_setup_keyboard(self):
        recipe=json.loads((PROJECT/'build/rootfs/fedora-plasma.json').read_text())
        path=self.work/'recipe.json';path.write_text(json.dumps(recipe))
        root_builder.common.recipe(path,'fedora')
        recipe['remove'].append('plasma-keyboard');path.write_text(json.dumps(recipe))
        with self.assertRaisesRegex(ValueError,'首次初始化'):
            root_builder.common.recipe(path,'fedora')

    def test_fcitx_profile_does_not_start_a_second_wayland_input_method(self):
        root=self.work/'root';binary=root/'usr/bin/fcitx5';binary.parent.mkdir(parents=True);binary.touch()
        root_builder.configure_input(root)
        self.assertIn('org.kde.plasma.keyboard.desktop',(root/'etc/xdg/kwinrc').read_text())
        self.assertIn('DefaultIM=pinyin',(root/'etc/xdg/fcitx5/profile').read_text())
        self.assertEqual((root/'etc/xdg/plasma-workspace/env/90-liuqin-fcitx5.sh').stat().st_mode&0o777,0o755)
        script=root/'usr/libexec/liuqin-fcitx5-autostart'
        self.assertEqual(script.stat().st_mode&0o777,0o755)
        subprocess.run(['sh',str(script)],env=dict(os.environ,XDG_SESSION_TYPE='wayland'),check=True)

    def test_default_camera_apps_and_snapshot_menu_entry(self):
        recipe = root_builder.common.recipe(PROJECT/'build/rootfs/fedora-plasma.json')
        packages = set(recipe['packages'])
        self.assertTrue({'kamoso', 'snapshot', 'libcamera-gstreamer', 'pipewire-plugin-libcamera', 'pipewire-gstreamer',
                         'gstreamer1-plugin-openh264'} <= packages)
        self.assertTrue(packages.isdisjoint({'plasma-camera', 'plasma-camera-liuqin-test', 'qrca'}))

        desktop = 'share/applications/org.gnome.Snapshot.desktop'
        source = self.work/'usr'/desktop
        launcher = self.work/'usr/local'/desktop
        source.parent.mkdir(parents=True)
        original = '[Desktop Entry]\nName[zh_CN]=相机\nExec=snapshot %U\nDBusActivatable=true\n'
        source.write_text(original)
        schemas = Path('usr/share/glib-2.0/schemas')
        override = schemas/'90-liuqin-snapshot.gschema.override'
        (self.work/schemas).mkdir(parents=True)
        shutil.copyfile(PROJECT/recipe['overlay']/override, self.work/override)
        self.assertEqual((self.work/override).read_text().splitlines(),
                         ['[org.gnome.Snapshot]', 'enable-hardware-encoding=true'])
        with patch.object(root_builder, 'chroot') as chroot:
            root_builder.compile_snapshot_schema(self.work)
            chroot.assert_not_called()
            (self.work/schemas/'org.gnome.Snapshot.gschema.xml').touch()
            root_builder.compile_snapshot_schema(self.work)
        chroot.assert_called_once_with(self.work, ['glib-compile-schemas', '/' + str(schemas)])
        self.assertFalse(launcher.exists())
        self.assertEqual(source.read_text(), original)

    def test_firefox_chinese_registration_uses_local_packs_and_preserves_existing_files(self):
        root=self.work/'root';base=root/'usr/lib64/firefox';(base/'langpacks').mkdir(parents=True)
        (base/'firefox').touch()
        for locale in ('zh-CN','zh-TW'):
            (base/'langpacks'/('langpack-'+locale+'@firefox.mozilla.org.xpi')).write_bytes(b'package-managed XPI')
        root_builder.configure_firefox_languages(root)
        for locale in ('zh-CN','zh-TW'):
            link=base/'browser/extensions'/('langpack-'+locale+'@firefox.mozilla.org.xpi')
            self.assertEqual(link.read_bytes(),b'package-managed XPI')
            self.assertTrue(link.is_symlink())
        existing=base/'browser/extensions/langpack-zh-CN@firefox.mozilla.org.xpi'
        existing.unlink();existing.write_bytes(b'existing distribution registration')
        root_builder.configure_firefox_languages(root)
        self.assertEqual(existing.read_bytes(),b'existing distribution registration')
        self.assertFalse((root/'home').exists())

    def test_firefox_language_registration_cannot_write_outside_root(self):
        root=self.work/'root';base=root/'usr/lib64/firefox';(base/'langpacks').mkdir(parents=True)
        (base/'firefox').touch();(base/'langpacks/langpack-zh-CN@firefox.mozilla.org.xpi').touch()
        outside=self.work/'outside';outside.mkdir();(base/'browser').symlink_to(outside,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'离开根文件系统'):
            root_builder.configure_firefox_languages(root)
        self.assertEqual(list(outside.iterdir()),[])

    def test_flathub_configuration_preserves_remote_signature_verification(self):
        root=self.work/'root';binary=root/'usr/bin/flatpak';binary.parent.mkdir(parents=True);binary.touch()
        with patch.object(root_builder,'chroot') as command:root_builder.configure_flatpak(root)
        self.assertEqual(command.call_args.args[1],['flatpak','--system','remote-add','--if-not-exists','--from','flathub','https://dl.flathub.org/repo/flathub.flatpakrepo'])

    def test_flatpak_cleanup_only_stops_ostree_agents_in_private_pid_namespace(self):
        root=self.work/'root'
        for pid,home in [(42,b'/tmp/ostree-gpg-test'),(43,b'/root/.gnupg')]:
            process=root/'proc'/str(pid);process.mkdir(parents=True)
            (process/'cmdline').write_bytes(b'qemu-aarch64\0/usr/bin/gpg-agent\0--homedir\0'+home+b'\0')
            (process/'status').write_text('State:\tZ (zombie)\n')
        with patch.object(root_builder.os,'getpid',return_value=1),patch.object(root_builder.os,'kill') as terminate:
            root_builder.stop_flatpak_agents(root)
        terminate.assert_called_once_with(42,root_builder.signal.SIGTERM)
        with patch.object(root_builder.os,'getpid',return_value=999),patch.object(root_builder.os,'kill') as terminate:
            with self.assertRaisesRegex(RuntimeError,'PID 命名空间'):root_builder.stop_flatpak_agents(root)
        terminate.assert_not_called()

    def test_missing_battery_service_prevents_desktop_publication(self):
        root=self.desktop_fixture()
        # A working Plasma session and a CLI alone are insufficient: the
        # on-demand system service must be present even without weak deps.
        (root/'usr/lib/systemd/system/upower.service').unlink()
        with patch.object(root_builder,'chroot',side_effect=AssertionError('must not run')):
            with self.assertRaisesRegex(ValueError,'upower.service'):
                root_builder.check_desktop_runtime(root)

    def test_empty_shell_template_stops_before_account_or_system_configuration(self):
        root=self.work/'root';skel=root/'etc/skel';skel.mkdir(parents=True)
        (skel/'.bashrc').write_text('');(skel/'.bash_profile').write_text('. ~/.bashrc\n')
        with patch.object(root_builder,'chroot',side_effect=AssertionError('must not run')):
            with self.assertRaisesRegex(ValueError,'模板为空'):
                root_builder.configure(root,{'hostname':'liuqin','first_boot_setup':True},self.work)
        self.assertFalse((root/'etc/hostname').exists())

    def desktop_fixture(self):
        root=self.work/'root'
        for name in ('usr/bin/dbus-run-session','usr/lib64/security/pam_systemd.so',
                     'usr/sbin/ip','usr/bin/startplasma-wayland','usr/bin/startplasma-login-wayland',
                     'usr/bin/ksystemstats',
                     'usr/lib64/liuqin/qt6/plugins/ksystemstats/ksystemstats_plugin_gpu.so',
                     'usr/lib/systemd/user/plasma-ksystemstats.service.d/50-liuqin-gpu.conf',
                     'usr/bin/upower','usr/libexec/upowerd','usr/lib/systemd/system/upower.service',
                     'usr/share/dbus-1/system-services/org.freedesktop.UPower.service'):
            path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.touch()
        return root

    def test_desktop_probe_does_not_require_a_live_power_daemon(self):
        root=self.desktop_fixture();probed=[]
        def chroot(_root,command,**_kwargs):
            if command[0] in ('/usr/bin/upower','/usr/libexec/upowerd'):
                if command[1:]!=['--help']:
                    raise subprocess.CalledProcessError(1,command,stderr='No system bus in image assembly')
                probed.append(command[0])
        with patch.object(root_builder,'chroot',side_effect=chroot):
            root_builder.check_desktop_runtime(root)
        self.assertEqual(set(probed),{'/usr/bin/upower','/usr/libexec/upowerd'})

    def test_power_daemon_loader_failure_still_stops_image_publication(self):
        root=self.desktop_fixture()
        def chroot(_root,command,**_kwargs):
            if command[0]=='/usr/libexec/upowerd':
                raise subprocess.CalledProcessError(127,command,stderr='missing shared library')
        with patch.object(root_builder,'chroot',side_effect=chroot),self.assertRaises(subprocess.CalledProcessError):
            root_builder.check_desktop_runtime(root)

    def test_each_camera_app_requires_the_pipewire_device_provider_and_source(self):
        root = self.desktop_fixture()
        for app in ('kamoso', 'snapshot'):
            binary = root/'usr/bin'/app
            binary.touch()
            for absent in ('pipewiredeviceprovider', 'pipewiresrc', None):
                with self.subTest(app=app, absent=absent), patch.object(root_builder, 'chroot') as chroot:
                    chroot.return_value.stdout = '\n'.join(
                        '  ' + name + ': PipeWire' for name in ('pipewiredeviceprovider', 'pipewiresrc')
                        if name != absent)
                    if absent:
                        with self.assertRaisesRegex(ValueError, absent):
                            root_builder.check_desktop_runtime(root)
                    else:
                        root_builder.check_desktop_runtime(root)
                    probes = [call.args[1] for call in chroot.call_args_list if '/usr/bin/gst-inspect-1.0' in call.args[1]]
                    self.assertEqual([probe[-1] for probe in probes], ['/usr/lib64/gstreamer-1.0/libgstpipewire.so'])
            binary.unlink()

    def test_gpu_plugin_loader_failure_stops_image_publication(self):
        root=self.desktop_fixture()
        def chroot(_root,command,**_kwargs):
            if command[0]=='/usr/bin/python3' and 'ksystemstats_plugin_gpu.so' in command[-1]:
                raise subprocess.CalledProcessError(1,command,stderr='missing GPU plugin ABI')
        with patch.object(root_builder,'chroot',side_effect=chroot),self.assertRaises(subprocess.CalledProcessError):
            root_builder.check_desktop_runtime(root)

    def test_preconfigured_account_also_repairs_incomplete_skeleton_copy(self):
        root=self.work/'root';skel=root/'etc/skel';skel.mkdir(parents=True)
        for name in ('.bashrc','.bash_profile'):(skel/name).write_text('# official default '+name+'\n')
        shutil.copytree(PROJECT/'device/rootfs-overlay',root,dirs_exist_ok=True)
        def create_account(*_args,**_kwargs):
            home=root/'home/pad';home.mkdir(parents=True);(home/'.bashrc').touch()
            (root/'etc/passwd').write_text(f'pad:x:{os.getuid()}:{os.getgid()}::/home/pad:/bin/bash\n')
        with patch.object(root_builder,'chroot'),patch.object(root_builder.common,'configure_account',side_effect=create_account):
            root_builder.configure(root,{'hostname':'liuqin','first_boot_setup':False,'user':'pad'},self.work)
        for name in ('.bashrc','.bash_profile'):
            self.assertEqual((root/'home/pad'/name).read_bytes(),(skel/name).read_bytes())
        self.assertEqual((root/'etc/plasma-setup-done').read_text(),'preconfigured\n')

    def test_first_boot_uses_repository_package_without_a_setup_compilation_stage(self):
        data=dict(rootfs_config=str(PROJECT/'build/rootfs/fedora-plasma.json'),kernel_fragments=[],
            kernel_localversion='-liuqin-test',kernel_source='sources/test',package_version='0.1.0')
        flow=FedoraFlow(data,lambda *_a,**_k:self.fail('unexpected build'))
        archive=self.work/'base.tar';archive.write_bytes(b'base')
        devices=self.work/'device-rpms';devices.mkdir();(devices/'liuqin-device.rpm').write_bytes(b'device')
        stats=self.work/'liuqin-ksystemstats-gpu.rpm';stats.write_bytes(b'stats')
        fingerprint=self.work/'liuqin-fingerprint.rpm';fingerprint.write_bytes(b'fingerprint')
        libclc=self.work/'libclc22-spirv.rpm';libclc.write_bytes(b'libclc')
        ffmpeg=self.work/'ffmpeg';(ffmpeg/'rpms').mkdir(parents=True)
        (ffmpeg/'manifest.json').write_text('{}')
        (ffmpeg/root_builder.fedora_ffmpeg.source_filename(root_builder.fedora_ffmpeg.record())).touch()
        obs=self.work/'obs';obs.mkdir()
        (obs/'manifest.json').write_text('{}')
        (obs/root_builder.fedora_obs.filename()).write_bytes(b'obs plugin')
        camera=self.work/'libcamera';(camera/'rpms').mkdir(parents=True)
        (camera/'manifest.json').write_text('{}')
        spa=self.work/'spa';spa.mkdir()
        kamoso=self.work/'kamoso';kamoso.mkdir()
        for suffix in ('.aarch64.rpm','.src.rpm'):
            (spa/(root_builder.fedora_pipewire_libcamera.nvr()+suffix)).write_bytes(b'spa')
            (kamoso/(root_builder.fedora_kamoso.nvr()+suffix)).write_bytes(b'kamoso')
        def stage(_name,_inputs,build,_artifacts):
            output=self.work/'stage';output.mkdir();build(output);return output
        with patch.object(flow,'target_runtime_root',return_value=archive), \
             patch.object(flow,'device_rpms',return_value=devices), \
             patch.object(flow,'stats_rpm',return_value=stats), \
             patch.object(flow,'fingerprint_rpm',return_value=fingerprint), \
             patch.object(flow,'libclc_rpm',return_value=libclc), \
             patch.object(flow,'ffmpeg_rpms',return_value=ffmpeg), \
             patch.object(flow,'obs_v4l2_rpm',return_value=obs), \
             patch.object(flow,'libcamera_rpms',return_value=camera), \
             patch.object(flow,'pipewire_libcamera_bundle',return_value=spa), \
             patch.object(flow,'kamoso_bundle',return_value=kamoso), \
             patch.object(flow,'stage',side_effect=stage),patch.object(flow,'target_action') as action:
            flow.apps()
        self.assertEqual(action.call_args.args[0],'apps')
        self.assertEqual(action.call_args.kwargs['ffmpeg_bundle'],ffmpeg)
        self.assertEqual(action.call_args.kwargs['obs_bundle'],obs)
        self.assertEqual(action.call_args.kwargs['kamoso_bundle'],kamoso)
        self.assertEqual(action.call_args.kwargs['pipewire_libcamera_bundle'],spa)
        rpms=action.call_args.kwargs['rpms']
        self.assertEqual(sorted(p.name for p in rpms.iterdir()),['libclc22-spirv.rpm','liuqin-device.rpm','liuqin-fingerprint.rpm','liuqin-ksystemstats-gpu.rpm'])
        self.assertIn('Fedora 官方 plasma-setup 软件包',flow.plan()['steps'])

    def test_pipewire_camera_plugin_build_uses_matching_libcamera_only_when_selected(self):
        flow=object.__new__(FedoraFlow)
        flow.recipe={'packages':['pipewire-plugin-libcamera']}
        with patch('fedora_flow.download') as download:
            self.assertIsNone(flow.pipewire_libcamera_bundle())
            download.assert_not_called()
        spa=root_builder.fedora_pipewire_libcamera
        flow.recipe=json.loads((PROJECT/'build/rootfs/fedora-plasma.json').read_text())
        self.assertIn(spa.NAME,flow.recipe['packages'])
        self.assertTrue(root_builder.fedora_libcamera.selected({'packages':[spa.NAME]}))
        flow.data={'jobs':2}
        flow.refresh=None
        source=self.work/'pipewire.tar.gz';source.touch()
        base=self.work/'runtime.tar';base.touch()
        camera=self.work/'libcamera';camera.mkdir();(camera/'manifest.json').touch()
        def stage(name,inputs,build,artifacts):
            self.assertEqual(name,'fedora-pipewire-libcamera')
            self.assertEqual(inputs['libcamera_manifest'],root_builder.sha(camera/'manifest.json'))
            self.assertEqual(inputs['recipe']['focus'],root_builder.sha(PROJECT/'build/kamoso/liuqin-camera-focus'))
            self.assertEqual(set(artifacts),{'assembled/'+spa.nvr()+suffix for suffix in ('.aarch64.rpm','.src.rpm')})
            build(self.work)
            return self.work
        with patch.object(flow,'pipewire_libcamera_archive',return_value=source), \
             patch.object(flow,'target_runtime_root',return_value=base), \
             patch.object(flow,'libcamera_rpms',return_value=camera), \
             patch.object(flow,'stage',side_effect=stage),patch.object(flow,'target_action') as action:
            self.assertEqual(flow.pipewire_libcamera_bundle(),self.work/'assembled')
        action.assert_called_once_with('pipewire-libcamera',base,self.work/'assembled',
                                      pipewire_libcamera_source=source,libcamera_bundle=camera,jobs=2)

    def test_camera_image_rejects_a_wrong_rear_preference(self):
        spa=root_builder.fedora_pipewire_libcamera
        rule=self.work/spa.RULE
        rule.parent.mkdir(parents=True)
        original=(spa.RECIPE/spa.RULE.name).read_text()
        self.assertIn('api.libcamera.preferred-size = "4080x3060"',original)
        rule.write_text(original.replace('4080x3060','3840x2160'))
        def chroot(root, command, **kwargs):
            self.assertEqual(command,['rpm','-q',spa.NAME])
            return subprocess.CompletedProcess(command,0,stdout=spa.nvr()+'.aarch64\n')
        with self.assertRaisesRegex(ValueError,'尺寸规则'):
            spa.check_image(self.work,chroot)

    def test_official_setup_installation_follows_first_boot_recipe(self):
        for enabled in (False,True):
            with self.subTest(enabled=enabled),patch.object(root_builder,'dnf') as dnf:
                root_builder.install_desktop_packages(self.work,dict(first_boot_setup=enabled,packages=['kate']))
                requested=dnf.call_args_list[0].args
                self.assertEqual('plasma-setup' in requested,enabled)
                self.assertIn('plasma-keyboard',requested)
                self.assertIn('ksystemstats',requested)
                self.assertIn('kate',requested)
                self.assertIn('plasma-desktop',requested)

    def test_default_desktop_installs_the_comps_group_with_tablet_packages(self):
        data=root_builder.common.recipe(PROJECT/'build/rootfs/fedora-plasma.json')
        with patch.object(root_builder,'chroot') as chroot:
            root_builder.install_desktop_packages(self.work,data,['/tmp/board.rpm'])
        command=chroot.call_args_list[0].args[1]
        self.assertTrue({'@kde-desktop','--setopt=optional_metadata_types=comps','/tmp/board.rpm',
                         'plasma-keyboard','kwin-doc','plasma-setup','obs-studio'} <= set(command))
        self.assertTrue({'plasma-desktop','kwin','dolphin','plasma-welcome'}.isdisjoint(command))
        path=self.work/'recipe.json'
        path.write_text(json.dumps(dict(data,remove=['@kde-desktop'])))
        with self.assertRaises(ValueError):
            root_builder.common.recipe(path)

    def test_ffmpeg_obs_plugin_and_desktop_share_one_dependency_transaction(self):
        packages=['/tmp/liuqin-packages/ffmpeg-free-local.rpm','/tmp/liuqin-packages/libavcodec-free-local.rpm',
                  '/tmp/liuqin-packages/obs-studio-plugin-liuqin-v4l2-local.rpm']
        with patch.object(root_builder,'dnf') as dnf:
            root_builder.install_desktop_packages(self.work,
                dict(first_boot_setup=True,packages=['ffmpeg-free','mpv','obs-studio']),packages)
        requested=dnf.call_args_list[0].args
        self.assertIn('dnf5-plugins',requested)
        self.assertIn('mpv',requested)
        self.assertIn('obs-studio',requested)
        self.assertTrue(set(packages).issubset(requested))

    def test_kernel_install_with_satisfied_dependencies_stays_offline(self):
        packages=['/tmp/liuqin-packages/liuqin-boot-tools.rpm']
        with patch.object(root_builder,'chroot') as chroot, \
             patch.object(root_builder,'dnf',side_effect=AssertionError('unexpected online transaction')):
            root_builder.install_kernel_packages(self.work,packages)
        self.assertEqual(len(chroot.call_args_list),2)
        self.assertIn('--test',chroot.call_args_list[0].args[1])
        self.assertEqual(chroot.call_args_list[1].args[1],['rpm','-Uvh','--replacepkgs',*packages])

    def test_cached_desktop_missing_boot_dependency_uses_dnf(self):
        packages=['/tmp/liuqin-packages/liuqin-boot-tools.rpm','/tmp/liuqin-packages/liuqin-kernel-image.rpm']
        missing=subprocess.CalledProcessError(4,['rpm'],stderr='python3-zstandard >= 0.23 is needed')
        with patch.object(root_builder,'chroot',side_effect=missing) as chroot, \
             patch.object(root_builder,'dnf') as dnf:
            root_builder.install_kernel_packages(self.work,packages)
        self.assertEqual(chroot.call_count,1)
        dnf.assert_called_once_with(self.work,'install',*packages)

    def test_unresolvable_kernel_dependencies_stop_installation(self):
        packages=['/tmp/liuqin-packages/liuqin-boot-tools.rpm']
        missing=subprocess.CalledProcessError(4,['rpm'])
        failed=subprocess.CalledProcessError(1,['dnf'])
        with patch.object(root_builder,'chroot',side_effect=missing) as chroot, \
             patch.object(root_builder,'dnf',side_effect=failed):
            with self.assertRaises(subprocess.CalledProcessError) as caught:
                root_builder.install_kernel_packages(self.work,packages)
        self.assertIs(caught.exception,failed)
        self.assertEqual(chroot.call_count,1)

    def test_kernel_transaction_failure_is_not_retried_as_dependency_resolution(self):
        failed=subprocess.CalledProcessError(1,['rpm'],stderr='write failed')
        with patch.object(root_builder,'chroot',side_effect=[subprocess.CompletedProcess(['rpm'],0),failed]), \
             patch.object(root_builder,'dnf',side_effect=AssertionError('must preserve transaction failure')):
            with self.assertRaises(subprocess.CalledProcessError) as caught:
                root_builder.install_kernel_packages(self.work,['/tmp/liuqin-packages/kernel.rpm'])
        self.assertIs(caught.exception,failed)

    def test_documentation_filter_preserves_other_transaction_flags_and_settings(self):
        root=self.work/'root';config=root/'etc/dnf/dnf.conf';config.parent.mkdir(parents=True)
        config.write_text('[main]\ntsflags = nodocs,nocontexts # keep this comment\ngpgcheck=True\n')
        root_builder.enable_documentation(root)
        self.assertEqual(config.read_text(),'[main]\ntsflags = nocontexts # keep this comment\ngpgcheck=True\n')
        self.assertIn('%_excludedocs 0',(root/'etc/rpm/macros.liuqin').read_text())
        original=config.read_bytes();root_builder.enable_documentation(root)
        self.assertEqual(config.read_bytes(),original)

    def test_missing_base_manual_is_reinstalled_without_repeating_existing_manuals(self):
        root=self.work/'root';present=root/'usr/share/man/man1/ls.1.gz';present.parent.mkdir(parents=True);present.write_bytes(b'page')
        missing=root/'usr/share/man/man1/bash.1.gz';transactions=[]
        def chroot(_root,args,**_kw):
            text='bash\ncoreutils\n' if args[1]=='-qa' else 'bash\t/usr/share/man/man1/bash.1.gz\t2\ncoreutils\t/usr/share/man/man1/ls.1.gz\t2\ncoreutils\t/usr/share/man/man1/optional.1.gz\t66\n'
            return subprocess.CompletedProcess(args,0,stdout=text)
        def dnf(_root,*args):
            transactions.append(args)
            if args[0]=='reinstall':missing.write_bytes(b'restored page')
        with patch.object(root_builder,'chroot',side_effect=chroot),patch.object(root_builder,'dnf',side_effect=dnf):
            root_builder.restore_core_manpages(root)
            root_builder.restore_core_manpages(root)
        self.assertEqual(transactions,[('upgrade','bash'),('reinstall','bash')])

    def test_image_cleanup_removes_host_keys_without_touching_ssh_configuration_or_link_targets(self):
        root=self.work/'root';ssh=root/'etc/ssh';ssh.mkdir(parents=True)
        config=ssh/'sshd_config';config.write_text('configuration')
        (ssh/'ssh_host_ed25519_key').write_text('image-only key')
        outside=self.work/'outside';outside.write_text('must remain')
        (ssh/'ssh_host_ed25519_key.pub').symlink_to(outside)
        root_builder.clean_ssh_identity(root)
        self.assertEqual([p.name for p in ssh.iterdir()],['sshd_config'])
        self.assertEqual(config.read_text(),'configuration');self.assertEqual(outside.read_text(),'must remain')

    @unittest.skipUnless(shutil.which('rpmbuild') and shutil.which('rpm'),'RPM tools unavailable')
    def test_real_rpm_has_aarch64_header_dependencies_and_paths(self):
        payload=self.work/'payload';binary=payload/'usr/libexec/liuqin-test'
        binary.parent.mkdir(parents=True);binary.write_text('#!/bin/sh\nexit 0\n');binary.chmod(0o755)
        package=rpm(payload,'liuqin-format-test','0.1.0',self.work/'packages',requires=['python3 >= 3.11'])
        arch=subprocess.check_output(['rpm','-qp','--qf','%{ARCH}',str(package)],text=True)
        dependencies=subprocess.check_output(['rpm','-qp','--requires',str(package)],text=True)
        provides=subprocess.check_output(['rpm','-qp','--provides',str(package)],text=True)
        files=subprocess.check_output(['rpm','-qpl',str(package)],text=True)
        self.assertEqual(arch,'aarch64');self.assertIn('python3 >= 3.11',dependencies)
        self.assertIn('liuqin-format-test(aarch-64) = 0.1.0-1.liuqin',provides)
        self.assertIn('/usr/libexec/liuqin-test',files);self.assertNotIn('/etc/apt',files)

    @unittest.skipUnless(shutil.which('rpmbuild') and shutil.which('rpm'),'RPM tools unavailable')
    def test_arch_qualified_consumer_accepts_native_provider_and_rejects_noarch(self):
        payload=self.work/'payload';file=payload/'usr/share/liuqin-test/payload'
        file.parent.mkdir(parents=True);file.write_text('test data\n')
        native=rpm(payload,'liuqin-provider','1.0',self.work/'native')
        noarch=rpm(payload,'liuqin-provider','1.0',self.work/'noarch',architecture='noarch')
        consumer=rpm(payload,'liuqin-consumer','1.0',self.work/'consumer',
                     requires=['liuqin-provider(aarch-64) >= 1.0'])
        db=self.work/'rpmdb';db.mkdir()
        # Locally generated fixtures are unsigned; verify dependency resolution
        # even on RPM versions which require package signatures by default.
        command=['rpm','--dbpath',str(db),'--test','--nosignature','--ignorearch','-U',str(consumer)]
        accepted=subprocess.run([*command,str(native)],text=True,capture_output=True)
        self.assertEqual(accepted.returncode,0,accepted.stdout+accepted.stderr)
        rejected=subprocess.run([*command,str(noarch)],text=True,capture_output=True)
        self.assertNotEqual(rejected.returncode,0)
        self.assertIn('liuqin-provider(aarch-64)',rejected.stdout+rejected.stderr)
        self.assertEqual(subprocess.check_output(['rpm','--dbpath',str(db),'-qa'],text=True),'')


if __name__=='__main__':unittest.main(verbosity=2)
