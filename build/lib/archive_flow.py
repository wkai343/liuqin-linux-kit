# SPDX-License-Identifier: MIT
"""Shared assembly of a distribution archive and matching unbound update image."""
import sys

from source_build import PROJECT, sha, tree_identity
from source_flow import Flow


class ArchiveFlow(Flow):
    def assemble(self, action, archive, output, **options):
        args = [sys.executable, str(self.builder), action, '--archive', str(archive), '--sha256', sha(archive),
                '--out', str(output)]
        for key, value in options.items():
            args.append('--'+key.replace('_', '-'))
            if value is not True:
                args.append(str(value))
        self.run(args, root=True)

    def board_inputs(self):
        return dict(super().board_inputs(), CHARGER_RUNTIME=str(self.runtime()/'charger'))

    def sensors(self, base, board):
        sources = board/'sensors'
        inputs = dict(base=sha(base), board=tree_identity(sources), builder=self.assembly_inputs(),
                      adapter=sha(PROJECT/'build/scripts/build-liuqin-sensors-stack.sh'),
                      sources=tree_identity(PROJECT/'device/sensors'),
                      overlay=tree_identity(PROJECT/'device/sensors-overlay'),
                      integration_test=sha(PROJECT/'tests/input/ssc-accel-integration.py'))
        return self.stage(self.distribution+'-sensors', inputs,
            lambda out: self.assemble('sensors', base, out/'assembled', rom_sensors=sources,
                                      jobs=self.data['jobs']),
            ['assembled/sensor-stack.tar'])/'assembled/sensor-stack.tar'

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
            self.run([sys.executable, str(self.builder), 'kernel-files', '--existing-root', str(out/'root'),
                      '--kernel-packages', str(packages)], root=True)
            self.run([sys.executable, str(packer), '--root', str(out/'root'), '--kernel-out', str(kernel),
                      '--modules-dir', str(modules), '--out', str(out/'packed')], root=True)
            if (out/'packed/native-root.contract').read_bytes() != contract.read_bytes():
                raise ValueError(self.distribution+' 的 boot/rootfs 内核契约不一致。')
        result = self.stage(self.distribution+'-rootfs', dict(apps=sha(apps/'root.tar.gz'), contract=sha(contract),
            kernel_packages=tree_identity(packages), packer=sha(packer), builder=self.assembly_inputs(), interfaces=tree_identity(PROJECT/'shared')),
            build, ['packed/rootfs.tar.gz', 'packed/native-root.contract'])
        if not self.recipe['first_boot_setup']:
            print(self.distribution+' 登录凭据：'+str(apps/'login.txt'), flush=True)
        return result/'packed'
