# 文档索引

[项目首页](../README.md)

## 使用与构建

| 任务 | 文档 |
| --- | --- |
| 安装 Android、Linux 或组合 | [安装助手](INSTALLER-GUI.md) |
| 备份、写入范围与恢复 | [安装要求与恢复](FLASHING.md) |
| ROM 格式和安装预览 | [Android ROM 安装](FULL-ROM-FLASH.md) |
| 构建、内核配置和发行版适配 | [构建指南](BUILD.md) · [Arch Linux ARM](BUILD.md#构建-arch-linux-arm) · [Debian testing](BUILD.md#构建-debian-testing) |
| 内核升级与回退 | [内核更新](KERNEL-UPDATES.md) |
| 内核实现、验证范围与待解决项 | [内核适配总清单](HARDWARE.md) |

## 安装器与 Recovery 开发

| 主题 | 文档 |
| --- | --- |
| 分区、系统身份与引导存储 | [多系统设计](MULTIBOOT-DESIGN.md) |
| Rec 架构、镜像角色、构建与功能限制 | [原生 Recovery](NATIVE-RECOVERY.md) |
| ADB、安装、切换、BCB 与中断恢复 | [Rec 安装后端](NATIVE-RECOVERY-INSTALLER.md) |
| 平板界面与触屏 | [图形界面](RECOVERY-LVGL.md) |
| 固件识别、固定启动与 ROM 适配 | [固件匹配](RECOVERY-FIRMWARE-PROFILES.md) |
| worker、打包和回归 | [安装器开发](../installer/README.md)、[测试说明](../tests/README.md) |
| 目录与发布 | [项目结构](STRUCTURE.md)、[CI](CI.md)、[贡献要求](../CONTRIBUTING.md) |

## 硬件专题

| 主题 | 文档 |
| --- | --- |
| 板级配置与电源 | [设备树与原厂对照](DEVICE-TREE.md) · [温控](THERMAL.md) · [充电](FASTCHARGE.md) · [充电原厂依据](FASTCHARGE-SOURCES.md) · [RTC](RTC.md) |
| 图形、音频与视频 | [GPU 与 OpenCL](GPU.md) · [显示与 DP 音频](DISPLAY.md) · [音频与麦克风](AUDIO.md) · [视频编解码与播放](VIDEO.md) · [OBS 插件构建与安装](../build/obs-v4l2/README.md) |
| 相机 | [支持范围与使用](CAMERA.md) · [libcamera 适配](LIBCAMERA.md) · [硬件 ISP](CAMERA-ISP.md) · [ICP 与图像后处理](CAMERA-ICP.md) |
| 输入与传感器 | [键盘与睡眠](HARDWARE.md#键盘状态中断与睡眠) · [指纹](FINGERPRINT.md) · [环境光与自动亮度](SENSORS.md) |

来源和许可证见 [CREDITS](../CREDITS.md)、[NOTICE](../NOTICE)。
