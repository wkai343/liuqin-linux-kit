# SPDX-License-Identifier: MIT
"""Debian testing ARM64 stages and native update packages for Liuqin."""
import copy
import json
import sys

from archive_flow import ArchiveFlow
from charger_runtime import SERVICES
import debian_packages
import debian_plasma_setup as setup
from rootfs_common import recipe
from source_build import PROJECT, download, sha, tree_identity
from storage_scope import inputs as storage_inputs


class DebianFlow(ArchiveFlow):
    builder = PROJECT/'build/scripts/build-debian-root.py'

    def __init__(self, data, run, *, refresh=False):
        data = copy.deepcopy(data)
        fragments = data['kernel_fragments']
        fragment = 'build/kernel/configs/debian.config'
        native = 'build/kernel/configs/native-display.config'
        if fragment not in fragments:
            fragments.insert(fragments.index(native) + 1 if native in fragments else 0, fragment)
        suffix = data['kernel_localversion'].removesuffix('-fedora')
        data['kernel_localversion'] = suffix if suffix.endswith('-debian') else suffix+'-debian'
        super().__init__(data, run, refresh=refresh, distribution='debian')
        splash = 'build/kernel/configs/firmware-splash.config'
        if 'plymouth' in self.recipe['packages']:
            if {'plymouth', 'plymouth-themes', 'python3-dbus'}.intersection(self.recipe.get('remove', [])):
                raise ValueError('Debian 的 Plymouth 动画需要 plymouth、plymouth-themes 和 python3-dbus。')
            if splash not in fragments:
                fragments.insert(fragments.index(fragment) + 1, splash)

    def plan(self):
        return dict(super().plan(), package_format='deb', kernel_localversion=self.data['kernel_localversion'])

    def target_base(self):
        return download(self.source['url'], PROJECT/'inputs/debian-base'/self.source['archive'], self.source['sha256'])

    def assembly_inputs(self):
        return {name: sha(PROJECT/name) for name in (
            'build/scripts/build-debian-root.py', 'build/lib/debian_flow.py', 'build/lib/archive_flow.py',
            'build/lib/rootfs_common.py', 'build/lib/rootfs-archive.sh', 'build/lib/rootless_build.py',
            'build/lib/device_overlay.py', 'build/lib/debian_native.py')}

    def runtime(self):
        archive = self.target_base()
        inputs = dict(base=self.source['sha256'], builder=self.assembly_inputs(), refresh=self.refresh,
                      collector=sha(PROJECT/'build/lib/charger_runtime.py'),
                      resolver=sha(PROJECT/'build/lib/plymouth_runtime.py'), services={p.name:sha(p) for p in SERVICES})
        splash = 'plymouth' in self.recipe['packages']
        inputs.update(plymouth=splash, themes=sha(PROJECT/'build/lib/splash_assets.py'),
                      assets=tree_identity(PROJECT/'device/boot/splash'))
        return self.stage('debian-runtime', inputs,
                          lambda out: self.assemble('runtime', archive, out/'assembled',
                                                    **({'plymouth':True} if splash else {})),
                          ['assembled/root.tar.gz', 'assembled/charger']+(['assembled/splash'] if splash else []))/'assembled'

    def boot_splash_runtime(self):
        if 'plymouth' in self.recipe['packages']:
            return self.runtime()/'splash'
        return None

    def setup_package(self, base):
        archive = setup.archive()
        inputs = dict(base=sha(base), archive=sha(archive), packaging=tree_identity(setup.PACKAGING),
                      helper=sha(PROJECT/'build/lib/debian_plasma_setup.py'), builder=self.assembly_inputs())
        artifact = 'assembled/'+setup.FILENAME
        return self.stage('debian-plasma-setup', inputs,
            lambda out: self.assemble('plasma-setup', base, out/'assembled', setup_source=archive,
                                      jobs=self.data['jobs']), [artifact])/artifact

    def device_packages(self, base):
        board = self.board()
        sensors = self.sensors(base, board)
        busybox = self.tools()['BUSYBOX']
        storage = storage_inputs()
        inputs = dict(sensors=sha(sensors), busybox=sha(busybox), storage=storage, version=self.version,
                      speakers=tree_identity(board/'speaker-firmware'),
                      trees={n:tree_identity(PROJECT/n) for n in ('device/board-overlay', 'device/firmware', 'device/sensors-overlay')},
                      files={n:sha(PROJECT/n) for n in ('build/scripts/build-liuqin-debs.sh', 'build/lib/device_overlay.py',
                             'build/lib/speaker_firmware.py', 'build/lib/storage_scope.py', 'LICENSE', 'NOTICE', 'CREDITS.md')})
        def build(out):
            self.run(['sh', 'build/scripts/build-liuqin-debs.sh', 'all'], env=dict(
                OUT_DIR=str(out/'debs'), DEVICE_DESKTOP='generic', DEVICE_DISTRIBUTION='debian', LIUQIN_DEB_VERSION=self.version,
                SENSOR_STACK_TAR=str(sensors), SENSOR_STACK_SHA256=inputs['sensors'], BUSYBOX=busybox,
                BUSYBOX_SHA256=inputs['busybox'], SPEAKER_FIRMWARE_DIR=str(board/'speaker-firmware'),
                STORAGE_SCOPE_CC=storage['compiler'], KERNEL_MODULES_DIR=''))
        return self.stage('debian-device-packages', inputs, build, ['debs'])/'debs'

    def apps(self):
        base = self.runtime()/'root.tar.gz'
        setup_package = None
        if self.recipe['first_boot_setup'] or 'plasma-setup' in self.recipe['packages']:
            setup_package = self.setup_package(base)
        device = self.device_packages(base)
        inputs = dict(base=sha(base), recipe=self.recipe, builder=self.assembly_inputs(), refresh=self.refresh,
                      device=tree_identity(device), desktop=tree_identity(PROJECT/'device/rootfs-overlay'),
                      input_env=sha(PROJECT/'build/rootfs/fedora-input-env.sh'),
                      setup=sha(setup_package) if setup_package else None)
        def custom_inputs():
            return dict(overlay=tree_identity(self.recipe['overlay']) if self.recipe.get('overlay') else None,
                        password=sha(self.recipe['password_file']) if self.recipe.get('password_file') else None)
        local = {}
        for group, names in debian_packages.selected_groups(self.recipe['packages']).items():
            for package in debian_packages.bundle(self, group).glob('*.deb'):
                name = package.name.split('_', 1)[0]
                if name in names:
                    local[name] = str(package)
            if missing := set(names).difference(local):
                raise ValueError(f'Debian package build {group} is missing {sorted(missing)}')
        inputs['local'] = {name:sha(path) for name,path in local.items()}
        inputs['firefox'] = dict(source=tree_identity(PROJECT/'build/firefox'),
                                installer=sha(PROJECT/'build/lib/firefox_media.py'))
        inputs['custom'] = custom_inputs()
        def build(out):
            manifest = out/'desktop-packages.json'
            manifest.write_text(json.dumps(local))
            self.assemble('desktop', base, out/'assembled', recipe=self.recipe_path, device_packages=device,
                          local_packages=manifest,
                          **({'setup_package':setup_package} if setup_package else {}))
            if recipe(self.recipe_path, 'debian') != self.recipe or custom_inputs() != inputs['custom']:
                raise ValueError('装配期间 Debian 配方、overlay 或密码文件已更改。')
        artifacts = ['assembled/root.tar.gz', 'assembled/packages.tsv']
        if not self.recipe['first_boot_setup']:
            artifacts.append('assembled/login.txt')
        return self.stage('debian-apps', inputs, build, artifacts)/'assembled'

    def kernel_packages(self):
        source, kernel = self.kernel()
        boot, modules = self.boot(), self.modules()
        builder = PROJECT/'build/scripts/build-liuqin-kernel-packages.py'
        inputs = dict(version=self.version, boot=sha(boot), modules=sha(modules/'kernel.build.json'),
                      builder=sha(builder), interfaces=tree_identity(PROJECT/'shared'), tools=tree_identity(PROJECT/'device/boot'))
        def build(out):
            self.run([sys.executable, str(builder), '--kernel-source', str(source), '--kernel-out', str(kernel),
                      '--modules-dir', str(modules), '--boot-image', str(boot), '--version', self.version,
                      '--format', 'deb', '--out', str(out/'packages')])
        return self.stage('debian-kernel-packages', inputs, build, ['packages'])/'packages'
