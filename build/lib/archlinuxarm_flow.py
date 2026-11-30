# SPDX-License-Identifier: MIT
"""Arch Linux ARM stages for the shared, unbound Liuqin boot/rootfs format."""
import copy
import json
from pathlib import Path
import sys

import arch_plasma_setup
import arch_packages
from charger_runtime import SERVICES
from source_build import PROJECT, download, sha, tree_identity
from source_flow import Flow
from storage_scope import inputs as storage_inputs

BUILDER = PROJECT/'build/scripts/build-archlinuxarm-root.py'


class ArchLinuxArmFlow(Flow):
    def __init__(self, data, run, *, refresh=False):
        data = copy.deepcopy(data)
        fragment = 'build/kernel/configs/archlinuxarm.config'
        if fragment not in data['kernel_fragments']:
            fragments = data['kernel_fragments']
            native = 'build/kernel/configs/native-display.config'
            fragments.insert(fragments.index(native) + 1 if native in fragments else 0, fragment)
        suffix = data['kernel_localversion'].removesuffix('-fedora')
        if not suffix.endswith('-archlinuxarm'):
            suffix += '-archlinuxarm'
        data['kernel_localversion'] = suffix
        super().__init__(data, run, refresh=refresh, distribution='archlinuxarm')
        splash = 'build/kernel/configs/firmware-splash.config'
        if 'plymouth' in self.recipe['packages'] and splash not in data['kernel_fragments']:
            data['kernel_fragments'].insert(data['kernel_fragments'].index(fragment) + 1, splash)

    def plan(self):
        result = super().plan()
        result.update(package_format='pacman', kernel_localversion=self.data['kernel_localversion'])
        return result

    def target_base(self):
        return download(self.source['url'], PROJECT/'inputs/archlinuxarm-base'/self.source['archive'],
                        self.source['sha256'])

    def assemble(self, action, archive, output, **options):
        args = [sys.executable, str(BUILDER), action, '--archive', str(archive), '--sha256', sha(archive),
                '--out', str(output)]
        for key, value in options.items():
            args.append('--'+key.replace('_', '-'))
            if value is not True:
                args.append(str(value))
        self.run(args, root=True)

    def assembly_inputs(self):
        return {name: sha(PROJECT/name) for name in (
            'build/scripts/build-archlinuxarm-root.py', 'build/lib/archlinuxarm_flow.py',
            'build/lib/rootfs_common.py', 'build/lib/rootfs-archive.sh', 'build/lib/device_payload.py',
            'build/lib/device_overlay.py', 'build/lib/rootless_build.py')}

    def runtime(self):
        archive = self.target_base()
        inputs = dict(base=self.source['sha256'], builder=self.assembly_inputs(), refresh=self.refresh,
                      collector=sha(PROJECT/'build/lib/charger_runtime.py'),
                      resolver=sha(PROJECT/'build/lib/plymouth_runtime.py'),
                      services={p.name: sha(p) for p in SERVICES})
        splash = 'plymouth' in self.recipe['packages']
        inputs['plymouth'] = splash
        artifacts = ['assembled/root.tar.gz', 'assembled/charger']
        options = {}
        if splash:
            inputs.update(splash_assets=sha(PROJECT/'build/lib/splash_assets.py'),
                          theme=tree_identity(PROJECT/'device/boot/splash'))
            artifacts.append('assembled/splash')
            options['plymouth'] = True
        return self.stage('archlinuxarm-runtime', inputs,
            lambda out: self.assemble('runtime', archive, out/'assembled', **options), artifacts)/'assembled'

    def boot_splash_runtime(self):
        if 'plymouth' in self.recipe['packages']:
            return self.runtime()/'splash'
        return None

    def board_inputs(self):
        return dict(super().board_inputs(), CHARGER_RUNTIME=str(self.runtime()/'charger'))

    def sensors(self, base, board):
        sources = board/'sensors'
        inputs = dict(base=sha(base), board=tree_identity(sources), builder=self.assembly_inputs(),
                      adapter=sha(PROJECT/'build/scripts/build-liuqin-sensors-stack.sh'),
                      sources=tree_identity(PROJECT/'device/sensors'),
                      overlay=tree_identity(PROJECT/'device/sensors-overlay'),
                      integration_test=sha(PROJECT/'tests/input/ssc-accel-integration.py'))
        return self.stage('archlinuxarm-sensors', inputs,
            lambda out: self.assemble('sensors', base, out/'assembled', rom_sensors=sources,
                                      jobs=self.data['jobs']),
            ['assembled/sensor-stack.tar'])/'assembled/sensor-stack.tar'

    def setup_package(self, base):
        source = arch_plasma_setup.archive()
        _, _, filename, _ = arch_plasma_setup.package_info()
        inputs = dict(base=sha(base), source=sha(source), pkgbuild=sha(arch_plasma_setup.PKGBUILD),
                      helper=sha(PROJECT/'build/lib/arch_plasma_setup.py'), builder=self.assembly_inputs(),
                      refresh=self.refresh)
        artifact = 'assembled/'+filename
        return self.stage('archlinuxarm-plasma-setup', inputs,
            lambda out: self.assemble('plasma-setup', base, out/'assembled', setup_source=source,
                                      jobs=self.data['jobs']), [artifact])/artifact

    def apps(self):
        base = self.runtime()/'root.tar.gz'
        setup_package = None
        if self.recipe['first_boot_setup'] or 'plasma-setup' in self.recipe['packages']:
            setup_package = self.setup_package(base)
        board = self.board()
        sensors = self.sensors(base, board)
        busybox = self.tools()['BUSYBOX']
        inputs = dict(base=sha(base), sensors=sha(sensors), busybox=sha(busybox), builder=self.assembly_inputs(),
                      firefox=tree_identity(PROJECT/'build/firefox'), firefox_installer=sha(PROJECT/'build/lib/firefox_media.py'),
                      storage=storage_inputs(), storage_builder=sha(PROJECT/'build/lib/storage_scope.py'),
                      speakers=tree_identity(board/'speaker-firmware'),
                      speaker_builder=sha(PROJECT/'build/lib/speaker_firmware.py'),
                      trees={name: tree_identity(PROJECT/name) for name in
                             ('device/firmware', 'device/rootfs-overlay', 'device/board-overlay')},
                      files={name: sha(PROJECT/name) for name in
                             ('build/rootfs/fedora-input-env.sh', 'NOTICE', 'CREDITS.md', 'LICENSE')},
                      recipe=self.recipe, setup_package=sha(setup_package) if setup_package else None,
                      refresh=self.refresh)
        if self.recipe.get('overlay'):
            inputs['overlay'] = tree_identity(self.recipe['overlay'])
        if self.recipe.get('password_file'):
            inputs['password_sha256'] = sha(self.recipe['password_file'])

        groups = [group for group, names in arch_packages.GROUPS.items() if set(names) & set(self.recipe['packages'])]
        local = {}
        for group, directory in arch_packages.bundles(self, base, groups).items():
            for path in arch_packages.outputs(directory):
                name = path.name.rsplit('-', 3)[0]
                local[name] = str(path)
        inputs['local_packages'] = {n:sha(p) for n,p in local.items()}
        def build(out):
            manifest = out/'local-packages.json'
            manifest.write_text(json.dumps(local))
            self.assemble('desktop', base, out/'assembled', recipe=self.recipe_path,
                          sensors=sensors, speakers=board/'speaker-firmware', busybox=busybox, local_packages=manifest,
                          **({'setup_package': setup_package} if setup_package else {}))
            from rootfs_common import recipe
            if (recipe(self.recipe_path, self.distribution) != self.recipe
                    or (self.recipe.get('overlay') and tree_identity(self.recipe['overlay']) != inputs['overlay'])
                    or (self.recipe.get('password_file') and sha(self.recipe['password_file']) != inputs['password_sha256'])):
                raise ValueError('装配期间配方、overlay 或密码文件已更改。')

        artifacts = ['assembled/root.tar.gz', 'assembled/packages.tsv']
        if not self.recipe['first_boot_setup']:
            artifacts.append('assembled/login.txt')
        return self.stage('archlinuxarm-apps', inputs, build, artifacts)/'assembled'

    def kernel_packages(self):
        source,kernel = self.kernel()
        modules,boot = self.modules(),self.boot()
        builder = PROJECT/'build/scripts/build-liuqin-kernel-packages.py'
        def build(out):
            self.run([sys.executable,str(builder),'--kernel-source',str(source),'--kernel-out',str(kernel),
                      '--modules-dir',str(modules),'--boot-image',str(boot),'--out',str(out/'packages'),
                      '--version',self.version,'--format','pacman'])
        key = dict(boot=sha(boot), modules=sha(modules/'kernel.build.json'), version=self.version,
                   builder=sha(builder), packager=sha(PROJECT/'build/lib/arch_kernel_package.py'),
                   tools=sha(PROJECT/'device/boot/boot-update.py'), hook=sha(PROJECT/'device/boot/alpm-kernel'),
                   interfaces=tree_identity(PROJECT/'shared'))
        return self.stage('arch-kernel-packages',key,build,['packages'])/'packages'

    def rootfs(self):
        apps = self.apps()
        boot = self.boot()
        _, kernel = self.kernel()
        modules = self.modules()
        contract = boot.parent/'native-root.contract'
        packages = self.kernel_packages()
        packer = PROJECT/'build/scripts/pack-liuqin-rootfs.py'

        def build(out):
            self.run(['sh', str(PROJECT/'build/lib/rootfs-archive.sh'), 'extract',
                      str(out/'root'), str(apps/'root.tar.gz')], root=True)
            self.run([sys.executable, str(BUILDER), 'kernel-files', '--existing-root', str(out/'root'),
                      '--kernel-packages', str(packages)], root=True)
            self.run([sys.executable, str(packer), '--root', str(out/'root'), '--kernel-out', str(kernel),
                      '--modules-dir', str(modules), '--out', str(out/'packed')], root=True)
            if (out/'packed/native-root.contract').read_bytes() != contract.read_bytes():
                raise ValueError('Arch Linux ARM 的 boot/rootfs 内核契约不一致。')
        result = self.stage('archlinuxarm-rootfs', dict(apps=sha(apps/'root.tar.gz'), contract=sha(contract),
            kernel_packages=tree_identity(packages), packer=sha(packer), builder=self.assembly_inputs(), interfaces=tree_identity(PROJECT/'shared')),
            build, ['packed/rootfs.tar.gz', 'packed/native-root.contract'])
        if not self.recipe['first_boot_setup']:
            print('本次 Arch Linux ARM 登录凭据：'+str(apps/'login.txt'), flush=True)
        return result/'packed'
