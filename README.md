# Liuqin Linux Kit

面向 **小米平板 6 Pro（liuqin，SM8475）** 的 Linux 构建、设备适配与 Android/Linux 安装工具。默认从官方 Fedora 45 ARM64 基础系统构建 KDE Plasma，也可选择 Arch Linux ARM 或 Debian testing（forky）的 Plasma 配方。目标内核为 Linux 7.3.6。

[安装助手](docs/INSTALLER-GUI.md) · [构建指南](docs/BUILD.md) · [内核适配清单](docs/HARDWARE.md) · [文档索引](docs/README.md)

本项目衍生自 **[yzddmr6/xiaomipad-6pro-mainline](https://github.com/yzddmr6/xiaomipad-6pro-mainline)**。原作者及第三方来源、署名和许可见 [CREDITS](CREDITS.md)、[LICENSE](LICENSE) 和 [NOTICE](NOTICE)。

## 支持范围

| 内容 | 当前实现 |
| --- | --- |
| 设备 | 仅 liuqin |
| 系统 | 一个 Android 加多个 Linux，可只装其中一种 |
| 目标内核 | Linux 7.3.6 + 板级适配 |
| 安装环境 | 自带内核的原生 Rec，通过 USB ADB 与电脑 GUI 配合 |
| 安装器 | 先读真实分区，再选系统材料；统一备份、方案确认、限定写入和回读 |
| 引导管理 | 电脑或具备相应能力的 Rec 切换默认系统；支持中断检查与重复引导快照回收 |
| 固定 Rec | A 槽固定、冷启动及恢复已验证。镜像按设备与固件匹配，跨 ROM 保护核对安装后的启动链 |
| 内核升级 | Fedora、Arch Linux ARM 和 Debian 分别提供版本化 RPM、pacman 包和 deb，系统内自动写引导默认停用 |

## 使用安装器

电脑准备 uv、包含 ADB/Fastboot 的 Platform-Tools 和 USB 数据线。平板需已解锁；从 Bootloader Fastboot 临时启动配套 Rec，或先进入包内可验证的已固定 Rec。

```sh
uv run --project installer installer/install-gui.py
```

源码模式自动查找 `out/releases/native-recovery-flash/recovery.img` 等配套镜像；也可用 `--recovery-image /path/to/recovery.img` 明确选择。Windows 10/11 x64 可运行 `installer/start-windows.cmd`，只需相应 Fastboot/ADB 驱动，无需配置 USB 网卡。

安装 Android 时选择 userdata 和完整 ROM ZIP，安装 Linux 时选择 rootfs 分区及配套的 `boot.img`、`rootfs.tar.gz`。向导先预览分区和系统安装方案，确认后才写盘。

**重装、删除和格式化会清除相应数据，工具的设备/引导备份不包含个人文件。** 完成后留在 Rec；首次启动由用户在平板确认。操作与恢复见[安装助手](docs/INSTALLER-GUI.md)和[安装要求与恢复](docs/FLASHING.md)。

![当前安装器的方案确认页](docs/assets/installer-plan.png)

## 构建 Linux 系统

在 Linux 主机准备 Devbox/Nix：

```sh
git clone https://github.com/wkai343/liuqin-linux-kit.git
cd liuqin-linux-kit
devbox install
devbox run doctor
devbox run init
# 核对 build.json 中的内核、ROM 路径和 rootfs_config 后继续
devbox run fetch-rom
devbox run plan
devbox run build -- --export-dir out/releases/my-fedora-build
```

首次开机通过 Plasma Setup 创建账号。要另建 Arch 或 Debian 镜像，可从现有构建配置切换配方。[Arch Linux ARM 构建方法](docs/BUILD.md#构建-arch-linux-arm) · [Debian testing 构建方法](docs/BUILD.md#构建-debian-testing)

导出目录须尚不存在。构建完成后可用 `uv run --project installer installer/install-gui.py --bundle out/releases/my-fedora-build` 打开这组配套文件。安装所需的 [Rec 镜像](docs/NATIVE-RECOVERY.md#构建与交付)单独构建。

rootfs 装配默认使用 Podman 用户命名空间，具备完整 subuid/subgid 等依赖后无需 sudo 密码。已有系统升级见[内核更新](docs/KERNEL-UPDATES.md)，更换源码或配置后需使用同批 Image、模块和 boot。

## 项目目录

目录职责和各类输出见[项目结构](docs/STRUCTURE.md)。安装器源码包由 `python3 installer/package.py` 生成，内置 Rec 时还需提供镜像和对应的源码、许可材料。开发与反馈见 [CI 工作流](docs/CI.md)、[贡献说明](CONTRIBUTING.md)和[问题反馈](https://github.com/wkai343/liuqin-linux-kit/issues)。
