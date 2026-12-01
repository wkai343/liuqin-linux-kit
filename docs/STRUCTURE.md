# 项目结构

[项目首页](../README.md) ｜ [构建指南](BUILD.md) ｜ [安装助手](INSTALLER-GUI.md)

构建与安装在同一仓库分目录维护；素材、缓存、成品和设备私有数据分别保存。

```text
build/
  scripts/          构建与素材准备入口
  lib/              镜像、归档和装配工具
  devbox/           主机环境、构建编排与配置示例
  kernel/           内核来源、配置与补丁
  rootfs/           Fedora、Arch Linux ARM 与 Debian 基础系统来源、软件配方与 overlay
  arch-packages/     Arch 板级软件包的 PKGBUILD 和来源锁
  debian-packages/   Debian 源包与 libclc 来源锁、板级插件构建脚本
  plasma-setup/     从 KDE 发布源码构建首次启动向导的 Arch 和 Debian 打包文件
  ffmpeg/           固定 Fedora SRPM、Iris V4L2 补丁和播放器默认设置
  firefox/          系统 FFmpeg 启动适配与已验证兼容名单
  obs-v4l2/         独立 OBS 硬件编码器、CMake 构建与本地化资源
  runtime/          Rec Buildroot/musl 来源、配置与说明
  recovery/         原生 Rec、ADB/LVGL、固定封装与离线启动链验证
  data/             工具与 ROM 版本数据
installer/          GUI、CLI、备份管理和源码打包
  liuqin_gui/       QML 界面、Qt 桥接、独立后端
  pyproject.toml    uv 环境配置，配合 uv.lock 和 .python-version
device/
  board-overlay/    公共板级服务、硬件策略与兼容组件
  installer/        安装、分区和校准导入脚本
  recovery/         原生 Rec 状态、UI 服务、受控写入与引导维护
  boot/             系统启动、initramfs、引导更新与恢复
  …                 固件及其他设备组件
shared/             不依赖 Qt 的安装包接口、布局与项目标识
docs/               中文文档
tests/              按被测功能分组的离线回归与设备测试
  fixtures/         固定测试数据
inputs/             本机素材、ROM 与下载缓存
sources/            外部源码检出
out/                中间文件、成品和报告
```

`inputs/`、`sources/`、`out/` 和本机 `build.json` 不提交 Git。
各测试目录的职责和运行命令见[测试说明](../tests/README.md#按功能查找)。
组件自身的 `tools/` 目录包含实际构建工具，仍需保留。

## 构建与安装的依赖

- [构建端](../build/README.md)生成配套的 boot/rootfs。[电脑安装器](../installer/README.md)使用独立 Rec，运行时无需编译器或 Devbox。
- 原生 Rec 的内核、DTB、ADB、LVGL 与运行载荷独立封装，默认镜像目录见下表。
- Fedora 构建器使用 [rootfs_common.py](../build/lib/rootfs_common.py) 装配用户态，再嵌入目标内核包及模块。[pack-liuqin-rootfs.py](../build/scripts/pack-liuqin-rootfs.py) 将已适配的根系统打包成发布文件。更换内核不必重新装配桌面。
- Arch 和 Debian 通过 [archive_flow.py](../build/lib/archive_flow.py) 共用传感器构建与 rootfs 打包步骤。打包时装入相应发行版的内核包，再核对 boot 与 rootfs 的内核契约。
- 构建端和安装器共用[数据格式与接口](../shared/README.md)，确认计划后由[设备侧安装脚本](../device/installer/README.md)执行。

各阶段命令及产物见[构建指南](BUILD.md#当前构建产物)。
内核升级包见 [内核更新](KERNEL-UPDATES.md)。

### 板级与桌面 overlay

`device/board-overlay` 保存睡眠、RTC、背光、CABC、显示恢复、启动方向、Wi-Fi MAC、
蓝牙、充电认证、音频、存储保护和救援等板级文件。面板告警与 Plasma 按键唤醒服务分别判断恢复条件，
通过同一份 [KScreen 适配代码](../device/board-overlay/usr/local/libexec/liuqin_display_kscreen.py) 查询会话输出和请求亮灭屏。按键唤醒服务随可选 RPM 安装，仅随 Plasma Wayland 会话启动。

Fedora 的 `liuqin-device-support` 还安装 [设备配置](../device/rootfs-overlay)，包括内屏默认方向与缩放、环境光参考曲线、SensorProxy 激活、相机校准、音频和磁吸键盘映射。
[Plasma 配置](../build/rootfs/plasma-overlay)提供 PowerDevil 合盖策略、登录服务和托盘入口。装配时先安装设备配置，再应用配方的桌面 overlay。
默认系统构建 Fedora RPM。Debian 配方用 APT 安装板级包和版本化内核包。[DEB 设备包脚本](../build/scripts/build-liuqin-debs.sh) · [内核打包工具](../build/scripts/build-liuqin-kernel-packages.py)

Arch Linux ARM 桌面使用 pacman 装配，共用的板级文件和原生传感器组件由构建器装入根系统。
RPM 和 DEB 通过 [device_overlay.py](../build/lib/device_overlay.py) 装配 `board-overlay`，
复制前检查已有目标文件与异常父路径。DEB 可用 `BOARD_OVERLAY` 指定来源；
Fedora 设备包缓存跟踪板级目录及装配代码，服务激活链接由打包入口生成。
旧 GNOME 设置面板、会话 overlay、Snap 与 flash-kernel 集成已移除。
`liuqin-storage-guard.service` 由 `basic.target` 强制启动，在桌面登录前复核内置 UFS 的读写状态。

## 输出与私有数据

| 位置 | 内容 |
| --- | --- |
| `out/build/from-source/` | 完成阶段缓存与 `.attempt-*` 失败目录 |
| `--export-dir` 指定的新目录 | 本次系统构建的 `boot.img`、`rootfs.tar.gz`、启动契约与校验文件 |
| `out/releases/native-recovery-flash/` | 当前默认临时 Rec 及匹配的清单/状态 |
| `out/releases/fixed-installers/<SHA256>/` | 设备绑定的固定安装版校验镜像与资格文件 |
| `out/reports/` | 构建报告 |
| 桌面缓存中的 `assembled/login.txt` | 仅预置账号模式生成的登录信息，权限 0600 |
| 安装器 state-dir | 安装运行记录；设备备份使用单独选择的目录 |

`python3 installer/package.py` 默认将安装器、公共模块、设备脚本和说明打包到 `out/releases/liuqin-linux-kit-installer-source.zip`。源码包排除构建环境、`installer/.venv`、系统镜像和设备备份。使用 `--native-recovery`、`--fixed-installer` 等选项时另附所选镜像、清单及相应的验收与许可材料。镜像声明见[原生 Rec 分发说明](../build/recovery/NATIVE-NOTICE.md)和[历史 TWRP 配套版说明](../build/recovery/NOTICE.md)。

原作者与第三方来源见 [CREDITS](../CREDITS.md)，原 LICENSE/NOTICE 及文件级许可保留。
