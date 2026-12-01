# 测试说明

[参与贡献](../CONTRIBUTING.md) ｜ [构建指南](../docs/BUILD.md) ｜ [硬件支持与限制](../docs/HARDWARE.md)

在仓库根目录使用 Devbox，避免宿主编译器、BusyBox 或 Python 依赖不一致：

```sh
devbox run test
devbox run -- sh tests/boot/persistent-root.sh
devbox run -- python3 tests/build/docs-links.py
```

`devbox run test` 覆盖构建、安装器、引导更新、存储保护、显示服务等离线回归。
测试使用临时目录、合成镜像或模拟设备，不刷写平板；QML、源码阶段验证和真机验收另行执行。
CI 的实际测试列表以 `.github/workflows/` 为准，不能把本地入口通过等同于全部 CI 作业通过。

## 按功能查找

下表中的目录相对于 `tests/`。端侧工具、C/C++ 模拟程序和调用它们的测试放在同一功能目录。

| 目录 | 检查范围 |
| --- | --- |
| [build/](build/) | 构建编排、rootfs、打包、仓库结构和文档链接 |
| [installer/](installer/) | 安装流程、GUI、Windows 主机和 worker |
| [android/](android/) | Android ROM、OTA、镜像兼容性与写入流程 |
| [recovery/](recovery/) | 原生 Rec、固件、ADB、触控和维护界面 |
| [boot/](boot/) | 引导目标、多系统、内核更新、initramfs 和启动画面 |
| [storage/](storage/) | GPT、文件系统、块设备身份和写入保护 |
| [kernel/](kernel/) | 公共内核适配、跨驱动生命周期和设备树 |
| [display/](display/) | 面板、背光、刷新率、DisplayPort 和触控唤醒 |
| [camera/](camera/) | 传感器、ISP、ICP、HDR 和 Kamoso |
| [audio/](audio/) | 麦克风、扬声器、SoundWire 和 DP 音频 |
| [video/](video/) | Iris 编解码、FFmpeg、OBS 和 Firefox 播放 |
| [gpu/](gpu/) | Adreno、Mesa、OpenCL 和 GPU 统计 |
| [power/](power/) | 电池、充电、温控和 RTC |
| [usb/](usb/) | Type-C 方向、PHY、UCSI 和连接恢复 |
| [wireless/](wireless/) | Wi-Fi、蓝牙供电和 WLAN 地址 |
| [input/](input/) | 磁吸键盘、姿态和传感器 |
| [fingerprint/](fingerprint/) | 指纹固件、服务、录入和识别 |
| [desktop/](desktop/) | 桌面启动、登录就绪和 KWin 平板模式 |

`kernel_test.py` 和 `kernel_fixtures.py` 供多个功能组导入，固定测试数据在 [fixtures/](fixtures/)。

## 板级驱动与充电

`LIUQIN_KERNEL_SOURCE=/path/to/assembled/source devbox run test` 会从已应用补丁的源码编译并检查 Q6 时钟注册、DSP 就绪与重试、M81 电量刷新、四组 USB 行为及 GLINK 充电日志生命周期，也覆盖蓝牙 UART 的中断屏蔽计数及 HCI 空闲、请求完成和响应超时时的挂起顺序、DPU 投票失败时的开钟顺序、面板复位电平及 20 个充电类型的 sysfs/uevent 输出。缺少源码时会明确列出跳过项。Rec 会话故障注入使用内置夹具，默认在 Devbox 和 CI 中运行。
WCN6855 掉电回归覆盖六种收发睡眠状态组合，模拟清理期间到达的 UART 指示、仍会启动定时器的工作项，以及重新上电后首条普通 HCI 命令的唤醒握手。
WCN6855 供电回归覆盖独立的蓝牙和 WLAN 启动请求、固件就绪后释放下限、保持使能、热启动重新申请及逐路故障回滚。提供量产 M81 的基础 DTB 可同时核对 PMIC 初值、供电连接、消费者范围及保持标志。

```sh
devbox run -- python3 tests/wireless/wcn6855-power.py --source /path/to/assembled/source \
  --stock-dtb /path/to/stock/dtbs/dtb-02.dtb
```

`audio/mdp-speaker-power.py` 从设备树解析 RPMh 域和 OPP 引用，核对 MDP 五档的双域请求、
两条扬声器 I²C 总线的活动档位和四颗功放的连接。设置 `LIUQIN_KERNEL_SOURCE` 后，
`devbox run test` 会编译板级设备树并执行这项检查，也可用 `--dtb` 直接检查发布产物。

要与量产 ROM 比对，可将解编译的 `dtbo.img` 第 15 项传给面板测试。
`--baseline-source` 可同时核对 Pipa、Yudi 的复位和初始化函数。

```sh
devbox run -- python3 tests/display/display-panel-resx.py --source /path/to/assembled/source \
  --oem-panel /path/to/entry-15.dts --baseline-source /path/to/previous/source
```

`display/display-panel-power.py` 执行实际供电函数，核对五路启停顺序、逐路等待、引导器画面接管、缺失电源时的探测失败及启停错误回退。加上量产 DTBO 第 15 项可核对两款 M81 面板共用的电源表，传入发布 DTB 可核对面板、背光和 Recovery simplefb 的供电归属。

```sh
devbox run -- python3 tests/display/display-panel-power.py --source /path/to/assembled/source \
  --stock-overlay /path/to/dtbo/entry.15 --dtb /path/to/desktop.dtb --dtb /path/to/recovery.dtb
```

`power/charger-mode.py` 用模拟电源、时钟和系统调用验证断电防抖、重插、读取失败、关机与重启，以及日志中选中的 USB 协议。它还检查 UFS 封存后启动认证与温控、拔线取消、凭据清理及有限重试。模拟 DRM 配合 ASan/UBSan 覆盖内屏与模式选择、绘图缓冲区边界及释放。该项在 Devbox 和 CI 离线执行，实机复测见[关机充电](../docs/FASTCHARGE.md#关机充电)。

`kernel/kernel73-ufs-dsi-rpc-gmu.py --source /path/to/assembled/source` 编译并执行实际驱动函数，
检查 UFS 的 lane 时钟引用、双 DSI 的电源回退、FastRPC 用户冻结与内核等待、HFI 屏蔽和状态清除顺序。
`power/mipps-startup.py` 覆盖启动子进程时 Type-C 连接被替换，以及桌面与 initramfs 各自的就绪重试。
传感器构建执行 hexagonrpc 的 Meson 测试，长请求覆盖 256 字节边界、64 KiB 载荷、续取失败和总长度变化。

## GPU 与多媒体

`gpu/fedora-stats.py` 用真实 ARM64 共享库生成 GPU 独立 RPM，检查文件清单只包含私有插件、
服务 drop-in 和许可/源码记录，不占用官方守护进程或标准插件路径；同时检查共享库与 Qt/KDE
版本依赖、错误架构和符号链接拒绝，以及构建流程的独立包产物路由。需要 ARM64 C 编译器、
RPM 工具和 pyelftools，已接入 Devbox 测试与 CI。
`gpu/adreno-stats.py` 另用 Qt6Core 编译真实 sysfs 读取函数，并在固定源码归档存在时验证补丁。
这两项离线检查不代替设备上的插件加载、实际 GPU 负载和睡眠恢复测试。

`gpu/gpu-sm8475.py --source /path/to/kernel` 执行实际 GMU CX 电源等级转换和 HFI 性能表
C 函数，覆盖旧平台兼容、完整/不完整 OPP 表、命令数据库错误及协议布局。
可用 `--dtb` 和 `--stock-base` 分别核对编译后的 13 档 GPU/GMU 表和固定原厂 DTB。
`gpu/opencl-smoke.py` 在真机的 FD730 GPU 上编译、运行并回读校验向量运算、局部内存、
barrier 和 libclc 数学函数；它是设备检查，不加入无 GPU 的离线入口，也不代表 CTS。
参数来源与验收方法见 [GPU 与 OpenCL](../docs/GPU.md)。

`gpu/gpu-reglist.py --source /path/to/kernel` 执行实际 A7xx 寄存器列表构造函数，检查
A730 的 SP/TPL1 恢复项、其他 GPU 的既有布局、固件计数字段及动态三元组边界。

`gpu/mesa-libclc.py` 检查所有固定输入的篡改拒绝、符号链接拒绝、Mesa SPIR-V 标记、
发布文件字节保留，以及实际 RPM 的路径、版本和 Fedora 精确依赖兼容能力；已接入
Devbox 与 CI。

`video/fedora-ffmpeg.py` 使用真实的合成 ARM64 RPM/SRPM 检查默认构建路由、运行库整组校验、
补丁变化导致缓存失效、缺失/篡改/错误架构拒绝，以及镜像版本锁和对应源码保留。
此测试不访问网络或视频设备，已纳入 Devbox 和 CI 的离线入口。

`video/fedora-obs.py` 用真实 ARM64 ELF/RPM 检查 OBS 插件的独立安装布局、共享库依赖、
源码保留、镜像校验、缓存失效和默认/单独构建路由；同时检查 FFmpeg 开发包只进入
构建根。已纳入 Devbox 和 CI，不启动 OBS 或访问视频设备。

`video/firefox-media.py` 检查 Firefox/FFmpeg 兼容组合、异常清单和命名空间不可用时的回退、
启动参数保留、嵌套启动时恢复原版库，以及安装时保留 RPM 文件和用户入口。
已纳入 Devbox 与 CI；实际播放、音频、沙箱及版本维护流程见
[Firefox 启动适配](../build/firefox/README.md)。

`video/ffmpeg-v4l2.py --source /path/to/configured-ffmpeg` 直接编译 FFmpeg 的 V4L2 缓冲区函数，
用 ASan/UBSan 检查 NV12/NV21 的可见高度、存储高度、UV 偏移、独立及负行间距和容量边界。
还检查解码可见区域及保留编码 packet 时的硬件缓冲区归还。
DRM 回归检查导出 FD、帧引用生命周期、平面布局和重排/负值 PTS。
需要配置好的主机 FFmpeg 源码、静态 libavutil、`libavcodec/packet.o` 和 libdrm 开发头文件，
独立于默认离线入口；头文件可通过 `--drm-include` 指定。
配方和运行要求见 [Fedora FFmpeg](../build/ffmpeg/README.md)；实机帧数和画质另行检查。

`video/ffmpeg-v4l2-playback.py` 是需要真机、mpv 和已解锁桌面的短测，不加入离线 CI。
它禁止软件回退，检查真实 DRM PRIME 显示以及播完后连续两次跳回开头；保存日志、
截图和播放位置到新建的输出目录。使用 PTS/DTS 正确的约两秒素材，在桌面终端运行：

```sh
python3 tests/video/ffmpeg-v4l2-playback.py --output out/video-playback \
  --sample h264=/path/to/h264.mp4 --sample hevc=/path/to/hevc.mp4 \
  --sample vp9=/path/to/vp9.webm
```

可用 `--library-path` 指定候选 FFmpeg 运行库目录；不传时检查系统安装版本。
截图会主动回读图像，只作画面核对，不用于零拷贝性能测量。

`video/obs-v4l2-packets.c` 通过插件的 CMake `BUILD_TESTING` 选项构建，检查真实包适配代码的
独立/合并参数集、重复头信息、首帧时间戳和短缓冲区；可启用 ASan/UBSan。
`video/obs-v4l2-record.py` 需要 ARM64 真机 Wayland 会话和插件，用合成图片与静音轨执行
约两秒的标准 OBS 录像，检查停止时间之前的连续视频包和重新录像。
MKV/MP4/TS 文件的实际帧数和尺寸还须在另一台机器上独立软件解码验证。
两者独立于默认离线 CI，构建、依赖与命令见 [OBS V4L2 插件](../build/obs-v4l2/README.md)。

OpenCL CTS 须在平板执行，不加入无 GPU 的离线入口。按问题选择
[图像和复制定向回归](../docs/GPU.md#图像和复制定向回归)或
[长计算与故障恢复](../docs/GPU.md#长计算与故障恢复)；单个用例保持原始规模。
完整兼容性验收另用[上游 full 清单](../docs/GPU.md#完整-opencl-cts)。
运行时调整超时的对照、修复内核的复现验证与完整 CTS 要分别记录，不能相互替代。
实际镜像、软件包、环境、错误及结果记录保存在忽略的 `out/` 目录。

## 温控、设备包与输入

`power/thermal-cooling.py --dtb <编译后的 DTB>` 检查 CPU 温区到频率域的完整绑定和保护阈值。
`power/thermal-device.py` 在真机上临时降低一个被动阈值，以有界负载验证实际限频和自然降温恢复，
结束后恢复阈值；GPU 使用配套 `power/thermal-gpu-load.py`。它们不加入离线默认入口，
操作方法及充电热限流的验证边界见[温控](../docs/THERMAL.md)。

`build/device-overlays.py` 检查通用板级文件、缺失来源、已有目标文件与父路径保护。
`build/debian-build.py` 检查 forky 配方、原生 deb 构建目标、桌面必需软件、首次账号设置、SSH 主机密钥配置、KWin 亮度曲线和板级软件的 APT 优先级。可运行 `devbox run -- python3 tests/build/debian-build.py` 单独复测。
`build/source-build.py` 另覆盖通用 DEB 打包，以及 Fedora 包的板级内容和装配代码缓存失效；补丁合并回归检查最终源码树相同，但生成新来源缓存与派生提交，再次构建可复用新缓存。
`build/busybox-runtime.py --busybox /path/to/busybox` 使用 QEMU 执行真实 ARM64 BusyBox，检查静态链接、
启动所需命令和归档/权限/状态读取行为；仅操作临时普通文件。

`input/nanosic-folio.py` 按默认构建配方重建驱动并执行实际 C 函数，以模拟 GPIO/HID 检查
连接、背折与合盖组合、修饰键/鼠标/三触点释放、独立防抖、拆下后的残留报告、恢复采样和异常帧。
使用 ASan/UBSan；`--source /path/to/kernel` 可检查准备好的内核源码。
这不替代真实 HID/libinput、霍尔电平和 Plasma 合盖动作的设备验收。

`fingerprint/fingerprint-release.py` 以合成 ROM 和模拟 `mcopy` 检查默认 Fedora rootfs 的指纹固件装配：
十个文件进入归档、root/0600 权限、首次启动复用缓存，以及原厂镜像或分段损坏时停止。
测试不需要原厂固件或平板；与其余 root 文件所有权测试一样，在 root 或映射为 root 的隔离环境执行。

## 内核更新与引导存储

以下测试使用普通临时文件执行真实绑定与事务逻辑，不访问真实块设备。
`boot/kernel-updates.py` 和 `boot/boot-update-store.py` 已接入 Devbox 与 CI；它们不代替系统内刷写验收。

| 测试 | 检查范围 |
| --- | --- |
| `boot/kernel-updates.py` | RPM/DEB 打包、版本共存、旧单根布局、更新/回读、确认、回退、备份损坏与模块保护 |
| `boot/boot-update-store.py` | 多系统默认项、设备与单设备 Btrfs 身份、绑定镜像、登记提交、中断恢复、重复安装跳过、共享操作锁、校验清单、卸载失败保护与旧内核保留格式 |
| `boot/multiboot.py`、`boot/boot-store.py`、`boot/boot-retention.py` | 多系统绑定、引导存储结构、默认切换和当前/上一版材料的保留与清理 |

更新器真机 `plan` 只检查计划；Fastboot 固定引导不能替代 `apply`/`rollback` 的验收。
支持范围和验收限制见[系统内更新与自动写入](../docs/KERNEL-UPDATES.md#系统内更新与自动写入)。

## Rec 用户态

[Rec runtime 验证](../build/runtime/README.md#验证与排查)覆盖真实 Buildroot/musl ARM64 工具执行。`tests/recovery/rec-runtime.py --runtime /path/to/runtime` 需要已构建的工具集、QEMU 和用户命名空间，使用临时普通磁盘文件检查 GPT/ext4/Btrfs/F2FS，以及 rootfs 权限、ACL、扩展属性和 capabilities，不访问平板。该测试与默认合成夹具测试分开执行。

## 显示与启动回归

| 测试 | 检查范围 |
| --- | --- |
| `desktop/login-ready.py` | 内屏、渲染节点、触摸、电源键和背光的就绪条件；动态编号、缺失设备、错误机型、设备号不符、udev 失败和检查期间设备消失；只等待必要设备完成初始化 |
| `display/display-clock.py` | 补丁中的时钟取整、频率边界和 CCF 约束 |
| `display/display-refresh-rates.py` | 从默认 7.3 配方重建并执行模式枚举、面板扫描命令与命令扫描行计算。可追加在线切换、主机时钟及固定 ROM 检查 |
| `display/display-live-refresh.py` | 执行四档在线切换的实际 C 函数；双面板 24 个有向切换及 57 项故障、范围和回退检查。指定 `--source` 时追加 32 种 DPU 残留请求与关闭超时复现 |
| `display/display-single-flush.py --source /path/to/kernel` | 执行视频使能和 CTL 提交函数；14 种版本/拓扑组合、主从接口位、单次提交与完成计数、禁用接口跳过，以及旧逻辑重复提交的负向对照 |
| `display/display-brightness-minimum.py` | 当前 7.3 内核的最低非零亮度、原厂曲线其余档位、直接写零与关屏后的恢复 |
| `display/ambient-light-reference.py --stock-overlay <原厂 APK> --aapt2 <aapt2>` | 固定 OS2.0.6.0 vendor 资源摘要及 lux/亮度完整数组；Plasma 默认曲线与已有用户配置保留另由 `build/fedora-build.py` 检查 |
| `input/ssc-accel-integration.py <上游 ssc-test.py>` | 构建器启动专用 libssc mock server 并传入 `LIUQIN_SSC_TEST_SERVER_PID`；六项实际 D-Bus 测试覆盖光感/加速度采样、提前请求、提前释放、重取及共用，不接受跳过 |
| `display/display-oem-backlight.py` | 执行指定源码中的背光初始化与亮灭逻辑：默认亮度、单/双芯片 I2C 故障、失败清理与重试；需候选和基线源码 |
| `display/display-policy.py`、`display/display-recovery.py` | CABC 配置、活动会话、恢复限流、失败与退出处理 |
| `display/resume-display.py` | 可选唤醒补偿服务的输出晚于恢复、单次请求、合盖/会话取消、超时、后台来源过滤与外屏连接拒绝 |
| `display/backlight-default.py`、`boot/boot-splash.py` | 亮度量程、初始化等待、背光/显示时钟装载顺序、充电与动画退出；动画与 UFS 并行、准入前等待完成，以及动画/存储分别失败时的处理 |
| `boot/splash-handoff.py`、`boot/splash-logo.py`、`boot/splash-orientation.py` | 帧缓冲边界、绘制进程隔离与回退、四向特征识别、关机方向缓存及 systemd 直接入口 |
| `storage/storage-seal.py`、`storage/storage-ready.py`、`storage/storage-paths.py` | 批量只读设置、UFS/GPT 就绪证明、原厂 LUN 3/5 备份头兼容边界、路径替换及回退 |
| `wireless/wlan-mac.py` | 目标网卡 udev 初始化、命名竞态与设备身份 |
| `power/rtc.py` | 真实 helper 的离线时间推算、计数器重置/停走、过期和损坏校准、chrony 只读协议的响应身份/长度/时间和同步判定、原子保存与 RPM 板级载荷；不改变主机时间，不代替关机/重启验收 |
| `desktop/fedora-startup.py` | 登录界面 Powerdevil 仅在合成器和 Wayland 套接字就绪时启动、退出后拒绝再激活；普通桌面不受该条件限制。检查播放 PCM 探测前的静音、保护 DSP 和 DRE 准备，以及四颗功放启用时的数字与模拟增益、噪声门和停用时的恢复值 |
| `audio/speaker-tuning.py` | 检查通话路由、重叠通话、四颗 DSP 的更新顺序、部分失败恢复，以及原厂均衡器系数和增益块的组合与校验 |
| `audio/speaker-playback-device.py` | 实机用四路板载麦克风检查双向通话接通前、通话中和挂断后的实际出声。`--check-dsp` 调用 `audio/speaker-tuning-device.py` 核对四颗功放的增益、均衡器和运行状态，见[音频说明](../docs/AUDIO.md#扬声器音乐与免提通话调音) |
| `power/mipps-startup.py` | 原厂命令轮询预算、慢应答与传输失败区分、7 → 6 失败收尾、有限角色/电芯/就绪重试、处理标志清理、每次连接一次握手与新连接恢复、断线凭据清理、PDO 数据能力保护及功率提示；完成后的读取失败不撤销认证，缺失摘要不置位 PD 门控，就绪读取恢复不被旧缓存阻挡，执行期间事件保留待处理标记 |
| `power/mipps-events.py` | 使用真实 systemd 用户级 path / 常驻单元、inotify 与模拟充电接口，验证认证中重插及事务返回后的事件不会丢失、重复通知复用同一进程且不重放握手、空闲时释放认证锁；无需平板，没有可用用户级 systemd 时跳过 |
| `power/charge-status.py` | 使用隔离 sysfs 文件验证双电荷泵及混合通路汇总、单位换算、普通 USB、拔线/source 清零、通路读取失败、无效值及连接变化拒绝；不修改设备或充电策略 |
| `power/charge-logs.py` | 诊断通道的驱动所有权、默认端点复用、协议完整性、超时／断连及异常退出；确认关闭采集文件不解绑驱动或销毁通信端点 |
| `power/charge-logs-kernel.py --source <完整适配源码>` | 执行真实 GLINK 函数，验证刘琴／ADSP／日志名称边界、100 次解绑重绑不重复打开或累加缓冲、回调撤销、重复占用拒绝、打开失败引用计数、远端关闭及整个传输清理 |
| `power/charge-thermal.py` | 原厂加权温度、亮灭屏档位、升降温回差、服务重启、传感器失败保持／最大限制及完整采样恢复 |
| `power/charge-thermal-kernel.py --source <完整适配源码>` | 编译执行 M81 控制请求与应答函数，检查档位边界、完整应答匹配、USB `0x204` 错误不覆盖成功投票、SDP／PD 类型边界、服务代次及恢复重放预算 |
| `power/charge-thermal-dt.py --dtb <编译 DTB> --stock-overlay <原厂 DTBO 条目>` | 对照锁定量产 DTBO 核验八路 ADC7 通道、上拉、比例校准、稳定时间和预缩放 |
| `power/charge-thermal-device.py --mode limits/cycle` | 平板上检查实际充电电流、输入限额及低温阈值下真实升温限流和自然降温恢复；要求停止生产温控服务并保留外部电源，结束后恢复服务，见[温控说明](../docs/THERMAL.md) |
| `usb/ucsi-source-pdos.py --source <完整适配源码>` | 编译执行真实 UCSI PDO 读取与失败清理函数；验证 ABL 改写后的板型判断、版本/供电方向限定、命令编码、响应长度、认证后能力刷新、短响应尾部残留隔离、无变化时不重建、失败清理重试和 PD 对象稳定性 |
| `usb/ucsi-power-supply.py --source <完整适配源码>` | 使用真实 PD 定义编译执行电源属性函数；验证 PPS 单位与所选档位范围、固定 PD、无效请求、拔线及供电角色、协商变化通知和 PDO 缓存发布 |
| `usb/ucsi-lifecycle.py --source <完整适配源码>` | 编译执行实际 UCSI 初始化、注册、注销、GLINK 工作及读写应答函数。覆盖有限重试、上下线合并、旧请求结果隔离、异步预算重置、末尾 CCI 失败清理、通知派发、卸载及 1.x/2.x 应答长度校验 |
| `usb/usb-cc-orientation.py --source <完整适配源码>` | 编译执行电池 CC 查询与 UCSI 方向回调；覆盖两面映射、拔线、有限重试、失败不猜测通道、服务生命周期、初始 USB 通道顺序及既有伙伴、替代模式和其他板型的保留路径 |
| `usb/usb-initial-role.py --source <完整适配源码>` | 编译执行 DWC3 初始角色与 Qualcomm probe 的实际选择代码；验证 Liuqin 等待首次 UCSI 角色、后续主机回退、其他板型和固定角色不变 |
| `usb/usb-phy-oem.py --source <完整适配源码>` | 编译执行 USB PHY 初始化表和真实寄存器写入函数，对照固定原厂 DTBO 的 173 个地址和值，覆盖两个高速通道并拒绝遗漏、重复和额外写入 |
| `usb/usb-connection-retry.py --source <完整适配源码>` | 执行实际 UCSI 注册和事件处理代码，验证方向准备失败阻止角色启动、已确认事件的重试、重试时重新读取拔线状态、预算上限和挂起/退出后的任务取消 |
| `recovery/recovery-usb-session.py` | 执行 Rec 方向任务，在断开、方向、通道和重新连接四个步骤注入失败，验证返回旧方向仍会恢复，以及无效读数、拔线和服务离线处理 |
| `power/battmgr-recovery.py --source <完整适配源码>` | 编译执行电源通知订阅、状态回调和停止函数；覆盖确认后发布、暂时失败恢复、重试耗尽、上下线与在途请求竞态、卸载和探测回滚的客户端生命周期 |
| `storage/storage-scope.py` | 运行真实 C 选择/封存与批量只读复查；验证完整快照、只读标志、节点替换/消失/别名、设备号与控制器变化、外接盘权限和救援封存、移动 `/dev`/`/sys` 后核验；ARM64 musl/QEMU 覆盖 glob 内存归属和批量复查，升级清理保留修改文件和符号链接 |
| `boot/persistent-root.sh`、`storage/storage-guard.sh` | 完整根系统准入与桌面存储保护；逐一注入四个独立复查时点和回退复查失败，确认拒绝交接、重新封存或保持不安全回退状态；桌面批处理失败仍尝试根系统只读重挂载 |

### 刷新率模式

`display/display-refresh-rates.py` 已加入 `devbox run test` 和 CI。默认入口无需内核检出或 ROM，直接从补丁重建面板 C 函数，
使用 UBSan 检查驱动未传参时的 90/120/144 Hz、天马和华星独立启用 60 Hz、全组低频诊断档位、
双路档位不一致、分配失败和部分传输后禁止重发。还检查显示和触控共用的主屏识别及笔坐标范围。
默认桌面镜像通过 `device/native-bootargs.txt` 为天马和华星启用四档在线切换，
两种面板均以 120 Hz 为首选；未传启动参数的驱动默认值与桌面构建策略分别检查。

`--source` 接受应用了当前 `source.json` 全部补丁的源码。该入口还检查双 DSI/DSC 时钟、
在线切换的双主机能力标记、闲置显示控制器筛选，以及错过帧窗口或读回不一致时的回退。
可追加原厂 DTBO 和显示模块对照。

```sh
devbox run -- python3 tests/display/display-refresh-rates.py \
  --source /path/to/assembled-kernel-source \
  --rom-dtbo /path/to/OS2.0.6.0.VMYCNXM/images/dtbo.img \
  --oem-module /path/to/msm_drm.ko
```

`--oem-module` 需要 pyelftools，核对固定模块内的 M81 专用时序跳转表和常量。
ROM 校验限定 SHA256 `5e0377c7781e57f65c474f20edf3d7fb61f03f6030ca170e4edc29467a7993dd`。
真机的帧率、画面、手指和笔输入单独验收，见[四档在线切换](../docs/DISPLAY.md#四档在线切换)。

`display/display-live-refresh.py` 同样加入默认测试和 CI。无需内核检出时，按补丁行号及已知上下文重建新增及后续修改的函数；合并补丁产生行号偏移时，只接受完整上下文的唯一匹配。
`--source` 还核对完整源码中的函数与配方一致。覆盖四档全部双向转换、正常 120/60 路径省略扫描命令、
开关与面板状态准入、双路硬件/缓存不一致、帧或 flush 超时、DSI/DPU 读回错误、部分命令失败禁止重发，
以及实测重复时钟取整偏差、实际时钟与缓存不一致、亚 ppm 误差边界，拒绝日志包含具体时钟/寄存器数值、所有退出路径释放锁。
命令发送必须早于锁存等待，发送时保持旧主机缓存；命令失败不得提交新缓存。
扩展路径的两路 DSI 必须各等待至少 2 ms 才关闭时序双缓冲，已编程的失败清理也须等待。
此测试不证明硬件双缓冲的实际锁存行为或视觉连续性。

```sh
devbox run -- python3 tests/display/display-live-refresh.py --source /path/to/assembled-kernel-source
```

### Plymouth 主题运行检查

`tests/boot/splash-theme.py` 加载目标发行版的 Plymouth script 插件、图片和文字库，在内存中模拟显示。每个方向和尺寸使用独立进程。Fedora 环境需要 `plymouth-plugin-script` 和 `plymouth-theme-spinner`。

```sh
python3 tests/boot/splash-theme.py --width 900 --angle 90
```

Debian ARM64 镜像包含 `plymouth` 和 `plymouth-themes`。在该环境用生成的四向主题和 Debian 的插件路径逐一检查，例如：

```sh
python3 tests/boot/splash-theme.py --width 900 --angle 90 \
  --plugin /usr/lib/aarch64-linux-gnu/plymouth/script.so \
  --template /usr/share/plymouth/themes/liuqin-rotate-90/theme.script
```

覆盖宽度 `900`、`1800` 和方向 `0`、`90`、`180`、`270`，检查缩放、像素旋转、提示与密码遮罩。
这项组件测试需要目标发行版的 Plymouth 插件和素材，需在默认的 `devbox run test` 之外单独执行。
方向识别测试只包含固定 ROM 的 224 点分类样本，不包含完整图像或设备截图。
用 `build/scripts/generate-boot-logo-signature.py --help` 查看从已校验 `imagefv.elf` 重建特征表的方法。

## 内核源码阶段验证

`kernel/oem-device-tree.py` 对照 `0036` 前后使用 `dtc -@` 编译的板级 DTB，
读取固定 OS2.0.6.0 的 `dtb-02.dtb`、`entry.15` 和小米公开 `cape.dtsi`，
校验 CPU 能耗参数、PSCI 电源域链、BWMON 带宽表与寄存器区间，以及既有属性未变。
脚本校验三个原厂输入的固定摘要，不访问设备；需要先准备源码阶段和原厂材料，
不属于普通离线入口。对照范围见[设备树说明](../docs/DEVICE-TREE.md)。

```sh
devbox run -- python3 tests/kernel/oem-device-tree.py \
  --before /path/to/before.dtb --after /path/to/after.dtb \
  --stock-base /path/to/dtb-02.dtb --stock-overlay /path/to/entry.15 \
  --oem-source /path/to/cape.dtsi --report out/test-reports/oem-device-tree.json
```

其余 `display/display-*.py` 多数执行从指定内核源码提取的 C 函数，检查单项补丁前后行为。
它们需要对应阶段的 `--source`、`--baseline`（部分脚本为 `--baseline-source`），
部分还需要固定 ROM 提取的命令或时序证明 JSON。先用 `--help` 查看所需参数。

基线与候选应是应用对应补丁前后的独立源码快照；可用 `build/lib/kernel_adaptation.py`
的 `assemble()` 按来源清单构造，不能用最终源码代替所有阶段，也不要修改正在使用的构建缓存。
ROM 证明文件及具体调用记录由开发者保存在本机 `out/`；这些测试不属于当前 CI 的开箱即用入口。
公开可再生的素材准备流程仍是待办，现有开发记录需与源码、补丁及 ROM 校验值一起保留。

电池单位修正的验证示例：

```sh
mkdir -p out/test-reports
devbox run -- python3 tests/power/battery-readings.py \
  --source /path/to/assembled-kernel-source \
  --report out/test-reports/battery-readings.json
```

该测试执行当前源码中的 getter，覆盖四种平台、单位、溢出、传输选择及错误返回；
不修改输入源码。它验证软件换算，不证明电量计刷新及时或待机测量准确。
同一入口还执行缓存包装函数，
覆盖 0–100% 真实电量及八类传输故障、首次无有效读数、恢复后的新读数、未知充电状态，
以及其他平台和充电控制错误不被缓存隐藏。UPower 与 Plasma 的实际表现仍需实机观察。

首帧背光另用
`tests/display/kernel73-first-frame.py --source /path/to/kernel-7.3 --report out/test-reports/first-frame.json`，
检查新版 DRM follower 锁、回调、延迟背光和取消竞态。
`tests/kernel/kernel73-probe.py --source /path/to/kernel-7.3` 执行 GPIO 元数据与相机电源域选择代码，
检查 GPIO 分类及所有父域均属于待注册集合；可用 `--baseline` 指向首版失败源码，验证反例。
`tests/display/kernel73-pll-bias.py --source /path/to/fixed-kernel --baseline /path/to/before-fix`
执行 PHY 偏置引用与 MMIO 代码，覆盖嵌套时钟查询、开关循环及旧版状态不一致的反例。
`tests/kernel/kernel73-device-lifecycle.py` 使用相同的 `--source`、`--baseline` 参数，
检查扬声器格式约束、USB 独立电源循环和共享时钟的失败清理，以及新版工作队列声明。
`tests/display/kernel73-dp-lifecycle.py` 使用相同参数，检查未连接端口、PHY 初始化失败和已被其他路径
使用时的探测清理，以及 DP 上电失败后的状态；旧版反例需复现。包含 `0045` 的源码另覆盖
Type-C 申请与生效状态、接收端通道数限制，以及分配变化后拒绝四通道上电。
`tests/input/nanosic-caps-led.py` 使用相同参数，执行键盘 LED 报文转换、合并状态、有限重试及
接回、睡眠、复位、移除路径，检查原有描述符和只读请求接口保持一致。
`devbox run -- python3 tests/input/nanosic-folio.py` 从默认补丁配方重建驱动，执行实际 C 函数，
检查 GPIO46 常开状态中断的接管与失败清理、唤醒开关、睡眠边界上的双中断、
总线休眠时不访问 I2C、恢复后的待处理帧，以及反复睡眠的唤醒引用配对。
可用 `--source /path/to/assembled-kernel-source` 指定已装配源码；实际唤醒仍需硬件验证。

`devbox run -- python3 tests/video/iris-video.py --source /path/to/assembled-kernel-source`
编译执行 Iris 的实际 CAPTURE 响应函数，覆盖未标记空帧、隐藏帧、随后同时间戳的可见帧、
停止期间返回、EOS、分辨率变化、真实错误、重新排队失败和无效缓冲区。
实机帧内容、固件行为和卸载生命周期仍按[视频短测](../docs/VIDEO.md#可复现短测)单独验证。

`devbox run -- python3 tests/video/iris-encoder.py --source /path/to/assembled-kernel-source`
执行 Iris 安全 ARP 分配和 SMMU 页表管理的实际 C 函数，覆盖多会话隔离、物理段部分授权失败、
权限回收失败时保留内存、IOVA 边界、页表授权范围及原子上下文的延迟释放。
还执行编码排空回复函数，验证 Iris2 零标志确认、其他平台/解码的严格检查及真实错误处理。
主机测试不能代替实机编码、码流解码和画质比较。

`tests/display/display-panel-margins.py --source /path/to/candidate --baseline-source /path/to/before`
执行面板 prepare 与复位函数，覆盖三个等待开关、机型与身份限制及失败清理；
同时检查原厂命令表和其他面板代码未变；默认引导通过三个独立参数省去额外等待。
这些测试需要实际源码，不在普通离线入口中。

### 音频源码检查

按功能运行以下四组测试，均执行指定内核中的实际 C 函数，使用 UBSan 和故障注入。
共同参数为 `--source /path/to/assembled-kernel-source`，可加
`--report out/test-reports/<name>.json` 保存汇总结果。`kernel_test.py` 只提供共享的
函数提取、编译执行和报告辅助，不单独运行。检查按功能维护，不再为每个内部函数另建脚本。

| 测试 | 保留的回归覆盖 |
| --- | --- |
| `audio/dp-audio.py` | DP 音频与 ALSA 并发、关链路前停止后端、首帧后恢复、拔线取消恢复、CPU DAI 与 DP 引擎关闭顺序；断开显示器时的前端探测与失败清理 |
| `audio/microphones.py` | 四路 ADC 接线与通道映射、TX mixer/mute、声卡重建后的路由初始化；360 种 ADC 子集和关闭顺序、共享时钟、静音占位、离线收尾及高通滤波延时与任务竞态 |
| `audio/soundwire.py` | WCD TX 中断归属、延迟 IRQ 与停钟顺序；1.3/1.7/2.0 FIFO 和完成中断、真实错误保留；ADSP 恢复后的引脚配置、重新枚举、codec 复位和失败重试 |
| `audio/audio-recovery.py` | APR/APM/PRM 服务恢复、端口和播放队列、声卡清理、恢复代次、macro 复位及离线 graph；覆盖采集只准备就关闭、START 和首批 READ 失败重试、睡眠后重开，以及 TX/RX/VA 的时钟顺序、逐级失败和共享引用回滚 |

`audio/microphones.py` 可追加 `--baseline /path/to/old-source` 复现 ADC 主端口冲突；
`--stock-overlay /path/to/entry.15` 从固定摘要的原厂 DTBO 读取实际传输参数。
`audio/soundwire.py` 同时追加 `--dtb /path/to/sm8475-xiaomi-liuqin.dtb` 和
`--stock-overlay /path/to/entry.15` 时，还比较编译后两条总线的工作/休眠引脚状态与原厂配置。

离线检查不能替代四路实际录音、DP 出声、播放中刷新率切换与热插拔，或全系统睡眠和
ADSP 重启后的实际数据推进。对应实机验收方法见[音频](../docs/AUDIO.md)与[显示](../docs/DISPLAY.md)。

### 显示与触摸初始化

`display/tddi-initial-wake.py` 从当前配方提取触控和面板驱动的 C 函数，在宿主机上用 UBSan 执行 84 项检查。
触控检查覆盖校准稳定门限、限次恢复、关屏或挂起时取消、锁顺序、笔命令失败后手指继续工作，以及 FD/FE 看门狗帧与输入事件的隔离。
面板检查覆盖首次显示就绪、原厂唤醒报文、部分传输失败后禁止重发，以及恢复期间已有告警的保留。

```sh
mkdir -p out/test-reports
devbox run -- python3 tests/display/tddi-initial-wake.py \
  --source /path/to/assembled-kernel-source \
  --report out/test-reports/initial-wake.json
```

脚本自带桩代码，不依赖私有日志、固件或旧诊断脚本，也不修改输入源码。
这些源码阶段检查不属于普通 `devbox run test` 的自动构建入口；真机结果见
[显示验证](../docs/DISPLAY.md#验证结论)。

真机测试分别记录临时启动、固定引导后的重启、拔线冷启动及睡眠唤醒；
故障后自动恢复必须单独记录，不能写成“首次显示正常”。

## 多系统安装与引导

`boot/multiboot.py` 检查容量/UUID、真实 boot 重打包、准备与提交边界、文件/方案变更拦截和默认引导失败恢复；`boot/multiboot-device.py` 在稀疏普通文件上运行真实 sgdisk，执行设备端分区脚本并验证保留原厂前缀、userdata 身份及错误输入拒绝；`boot/multiboot-store.py` 验证实际 ext4 镜像格式化、引导存储校验及默认项提交。它们均不访问真实块设备。

`boot/boot-store.py` 对普通文件注入引导切换写入前、半写入、登记前后断电，检查恢复旧引导、补交目标登记、重复快照回收及再次中断后的重试。`installer/transaction-recovery.py` 使用真实暂存算法与文件系统格式化，检查 Android/Linux 安装回读后的登记续接、损坏材料拒绝及不重复写入系统分区。`installer/gui-boot-store.py` 在实际 QML 中检查维护入口、事务选择和独立确认。维护范围、失败会话接管和载荷哈希分别由 `recovery/native-installer.py`、`recovery/native-recovery.py` 覆盖；均不访问真实设备。

`installer/install-root-single.py` 另覆盖绑定 ext4/Btrfs 的安装与错 UUID 拒绝；`boot/persistent-root.sh` 覆盖绑定定位、文件系统 UUID、系统 ID、重复分区和错误绑定拒绝。QML 验证单独执行：

```sh
uv run --project installer python tests/installer/gui-combined-install.py
```

这些检查不替代真实分区重建、冷启动与断电恢复验收。

## Android 管理

`android/android-installer.py` 检查保留/重装、独立清除确认、受保护分区、源文件变更与失败阻断；`android/android-device.py` 对普通文件执行真实设备端算法和 F2FS/ext4 格式化，比较所有受保护 Linux 文件与引导存储，并注入错误目标、身份变化和中断。`android/android-rom.py` 覆盖完整 ROM 选择性导入、错误成员与 sparse/零填充；`android/android-runtime.py` 用 ARM64 ELF 样本核对 Python/标准库/扩展动态依赖打包，不执行目标程序。

```sh
uv run --project installer python tests/installer/gui-full-rom.py
```

完整系统构建的 rootfs 阶段默认使用用户命名空间；Android 首次启动和加密初始化仍须真机验收。

## 分区与系统分步安装

`installer/staged-install.py` 验证同一设备先分区、只装 Android、没有 userdata 时分次装 Linux，以及 Android 后再装 Linux；检查旧备份拒绝、已安装目标拒绝、方案篡改和安装失败不登记。
`installer/managed-linux-device.py` 用普通文件执行实际设备端引导事务，检查旧 Android/其他 Linux/镜像保护、未完成根安装拒绝提交和默认项回退。
`boot/multiboot-device.py` 也覆盖只有 userdata 与只有 rootfs 的真实 GPT 生成；`installer/install-root-single.py` 检查根分区起始位置变化在格式化前停止。

```sh
python3 tests/installer/staged-install.py
python3 tests/installer/managed-linux-device.py
uv run --project installer python tests/installer/gui-device-first.py
```

最后一项使用当前 QML、controller 和 worker 检查分区方案、选定 rootfs 安装、重装取消及默认引导切换确认，不访问硬件。以上不替代完整安装环境构建及真机启动验收。

## 读取实际分区与保留追加

`storage/partition-discovery.py` 检查实际 GPT 的空闲区、原厂满盘拒绝、userdata 锁定、未知布局只读、已有布局追加、晚于 rootfs 创建 userdata 和方案变更拒绝。
`storage/partition-device.py` 在普通稀疏文件上执行真实 sgdisk 追加，并在已有 userdata 的首部、中间和尾部放置数据哨兵，验证连续两次追加后内容、所有旧 GPT 属性、旧引导文件和默认引导保留；也覆盖写入中断后拒绝自动接管。
`installer/gui-device-first.py` 使用当前 QML/controller/worker 检查先读分区、容量边界、使用全部未分配空间、统一确认与再次读取。

```sh
devbox run -- python3 tests/storage/partition-discovery.py
devbox run -- python3 tests/storage/partition-device.py
uv run --project installer python tests/installer/gui-device-first.py
```

## 设备优先向导与 Recovery

`recovery/recovery-startup.py` 运行实际 init 片段，验证显示和触控准备先于存储检查结束、
独立最终校验与触控完成后才开放维护，以及校验失败时保持关闭；同时编译真实电量读取
代码，覆盖未知值、无效数据、0% 和刷新间隔。`recovery/native-touch-service.py` 与
`recovery/native-ui-service.py` 覆盖早期 RAM 载荷校验及过期启动凭据拒绝。

`installer/workflow.py` 覆盖先读设备、删除/新建后安装 Linux、重装已安装 rootfs、单 Android 无引导存储安装、受保护目标拒绝、材料与计划变化拒绝，以及移除所有 rootfs 后删除引导存储。
`storage/partition-editor-device.py` 使用真实 sgdisk/mkfs 普通文件夹具验证删除与格式化事务、UUID 更新和保留数据；不访问块设备。
`recovery/recovery-installer.py` 验证 v3/v4 结构、机型拒绝、gzip/LZ4、临时启动零 flash、仅固定 Recovery 两槽写入和部分写入回退。Recovery 镜像为合成夹具，不证明第三方镜像实际可启动。

```sh
uv run --project installer python tests/installer/gui-device-first.py
uv run --project installer python tests/recovery/recovery-installer.py
devbox run -- python3 tests/storage/partition-editor-device.py
```

所有 GUI 回归均加载产品正在使用的 `installer/liuqin_gui/qml/Main.qml`。`installer/gui-qml.py` 覆盖确认按钮、已准备方案冻结、真实模拟任务期间的 Ctrl+C/关闭保护、报告脱敏和准备状态下取消后退出。`installer/gui-device-first.py` 覆盖无需 OS 材料的扫描、分区选择路由、统一确认执行和重装取消；组合、完整 ROM、ROM 预览及引导维护分别由对应的当前 GUI 测试覆盖。兼容 worker 协议由引擎与设备端测试验证。

`recovery/paired-recovery.py` 覆盖配套 Recovery 的身份/完整性检查、ADB 通道与一体打包；不代替真机启动及分区写入验收。

`recovery/recovery-compatibility.py` 覆盖系统识别、vendor 指纹与内核精确匹配、多镜像选择、未知固件/镜像不重启、短期运行依据绑定与过期、Android 目标固件拦截、返回 Android 的诊断。`installer/gui-device-first.py` 还验证连接只识别、点击后才读分区。适配测试中的验收项均为合成夹具，不会写入生产适配目录，也不代表真机支持。

`recovery/native-recovery.py` 检查原生镜像的内核/DTB/启动与状态程序身份、篡改拒绝、只读传输限制、串号/槽位/解锁/存储保护核验、状态屏幕的数据生成，以及独立原生测试包。使用合成文件和模拟传输，不操作平板；真实屏幕和 RNDIS 仍需真机验收。

`recovery/native-ui-service.py` 覆盖固定操作集合、一次性电源确认、过期/会话变化/忙碌拒绝、亮度边界和 RAM 日志导出范围。`recovery/native-ui-events.c` 使用真实 LVGL 的离线显示检查页面导航、确认窗口焦点隔离及默认取消，可在 UI 的 CMake 构建中启用 `UI_EVENT_TESTS`，并配合 ASan/UBSan。测试的电源调用使用替身，不会重启测试电脑或平板。

`recovery/native-bcb.py` 使用普通文件验证启动快照、仅消费无参数请求、OTA/清除数据与阶段请求保留、未完成安装拒绝清理，
以及部分写入、回读损坏和中断后的原扇区恢复及只读复位。

`recovery/recovery-bootstrap.py` 执行实际网关的 RAM 检查；设置 `LIUQIN_TEST_RECOVERY_IMAGE` 并在含 qemu-aarch64 的 Devbox 中运行，会验证镜像内 BusyBox 的真实路径、applet 和运行时解包。`storage/block-identity.py` 验证 GPT 信息与内核边界匹配、每次读取的缓存和带连字符固件分区的保护。

`storage/partition-reread.py` 验证磁盘忙时在 GPT 写入前停止、清理错误不覆盖原始错误，以及动态设备号变化后的受限节点刷新。`recovery/recovery-session.py` 覆盖 qseecomd 精确服务识别、仅卸载内部 UFS 的日志映射、未知占用拒绝；不访问真实磁盘。`storage/partition-editor-device.py` 还验证从精确匹配且全部未格式化的新 Linux 布局继续初始化，并拒绝重复执行。`installer/staged-install.py` 验证默认引导失败只恢复仍保留且镜像匹配的旧系统。

`android/miku-rom.py` 覆盖完整 OTA 导入与动态分区镜像生成，`installer/miku-workflow.py` 覆盖单 Android / 多系统安装路径的 Miku 适配选择与确认绑定。

`storage/partition-names.py` 检查 16/17 ASCII 字节边界、旧 20 字符标签拒绝、设备写入前拦截、旧布局只读且不自动重启，以及已知旧 boot 解析器的定点更新。`installer/workflow.py` 还覆盖中断记录续接、篡改拒绝和重复初始化拒绝；这些都是离线测试，不操作真实设备。

`recovery/native-touch-service.py` 检查触控衔接的只读环境、simplefb、模块/固件哈希门槛、模块失败处理及延迟看门狗故障拒绝，不允许用户态重绑驱动。`recovery/recovery-touch-startup.py` 编译 Rec 补丁中的实际固件健康检查代码，覆盖正常启动、延迟看门狗、单次恢复、持续故障、瞬态数据、SPI 失败、面板取消及重载失败。`recovery/native-touch-input.c` 覆盖快速点击、非零触点槽、多指隔离、事件丢失、启动时已按住及手写笔悬停；可独立编译或通过 UI 的 `UI_EVENT_TESTS` 运行，不接触真实输入设备。

`recovery/recovery-kernel-components.py` 用主机 C 夹具执行内核 GPT 兼容谓词，拒绝其他磁盘和不一致的镜像表；有本地基线镜像及 DTC 时检查电池传输、USB 角色、触控面板及原版显示时钟/电源依赖的保留。有 Unicorn 和 ARM64 工具链时，在四种装载地址执行对齐入口，验证重叠复制及 FDT 参数。缺少可选构建输入时只跳过对应项目，不代替真机启动验收。

`recovery/recovery-source.py` 从本地 Git 夹具执行官方基线加补丁的完整装配，检查最终源码树；拒绝非 kernel.org 来源、修改过的补丁/配置/源码、公共补丁顺序分叉、功能配置变化、混用基础镜像和内核组件、遗漏对应源码及组件篡改。默认也核对仓库当前公共补丁清单与 Rec 摘要绑定，拒绝遗漏补丁文件；即使源码树不变，补丁重新打包后也不能沿用旧组件身份。还检查 Rec 触控补丁只修改选定的构建副本，分发包保留完整公共/专用来源记录。设置 `LIUQIN_RECOVERY_COMPONENTS` 可检查真实组件、必要内置驱动及 DTB 的显示/触控、USB peripheral、ADSP 电池依赖；再设置 `LIUQIN_RECOVERY_BASELINE_DTB` 可比较候选与参考 DTB 的全部节点、属性与保留内存范围。构建步骤见[Rec 内核配方](../build/recovery/kernel/README.md)。

`kernel/kernel-common-fixes.py` 检查共享补丁是否绕过兼容 ABL 的刘琴设备判断函数，同时检查正式内核 Image 对齐封装的完整性、重复发布与无效布局，并模拟执行四种装载地址。传入 `--source <已适配的 7.3 源码>` 时，另外编译执行真实 CPU/GPT/OF/触控/键盘函数，验证板型和元数据边界、活跃设备依赖、有限重试及超时日志；音频夹具覆盖 APM 回调未注册、probe 失败、错误/短回包、保留其他板型耳机检测等情况。时钟夹具在注册过程中同步准备和释放新父时钟，覆盖速率与投票两类回调及注册失败；恢复旧的数据发布顺序会实际触发空指针检查。

`build/rootless-build.py` 检查完整 UID/GID 映射要求、映射中间缺口、普通阶段不提权、rootfs 阶段默认选择用户命名空间，以及仅显式选择 sudo 时才进入原有 rootful 路径。测试不挂载文件系统；真实 rootless 的 DNF、ARM64、ACL/capability 和数值所有权另作集成验收。

`recovery/fixed-recovery.py` 用临时 RSA2048 密钥构造离线镜像，核验 v0 / gzip-DTB 边界、AVB 自签名与载荷哈希、禁用验证标志拒绝、候选角色，以及现有 GUI 仍不接受固定候选镜像。不会连接设备；需要 OpenSSL。实际 ABL 的设备树和 AVB 链模拟证据见固定 Recovery 调查文档。

`recovery/native-firmware.py` 检查 A/B 固件只读采集、节点替换/启动会话变化拒绝、DTBO 边界、未知/部分匹配、精确镜像选择、槽位验收范围、固定候选拒绝及主机记录权限。测试不连接设备。

`recovery/universal-recovery.py` 检查 v2 内嵌 DTBO、AVB 自签名、偏移与载荷篡改、MIUI/HyperOS/Miku 条件矩阵、缺失校验元数据、未知 ABL 及候选镜像与自动启动/安装入口的隔离。`recovery/native-firmware.py` 另检查 AVB 元数据读取上限、会话帧长度和分区摘要变化。两者均不连接设备；镜像测试需要 OpenSSL。原始 ABL 的离线验证范围见 [固定启动条件](../docs/RECOVERY-FIRMWARE-PROFILES.md#固定启动条件)。

`android/rom-preview.py` 检查 ROM 目录/TAR/完整 OTA 的身份和完整性、AVB 元数据冲突、修改 flags 的观测、材料变化、未知 ABL、安装后固件组合、只读后端和取消。预览不创建可执行 plan_id；`installer/gui-worker.py` 验证预览结果不能提交给刷写入口。使用 `uv run --project installer python tests/installer/gui-rom-preview.py` 验证 GUI 的三个 ROM、两种固件策略、禁止执行及旧结果失效，可加 `--screenshots /path/to/output` 保存界面。

`recovery/native-installer.py` 检查安装候选与只读版的隔离、作用范围与启动会话绑定、GPT/分区 UUID 核对、防回滚观测缺失、失败后封存、旧/新引导存储的编辑范围、boot 全量传输后再写入和回读，以及模拟设备上的分区、Android、Linux/default-boot 完整流程。真实写入上下文用模拟 ioctl 检查异常时恢复只读；boot 写入测试只使用临时普通文件。测试禁止安装流程调用 Fastboot/网络，不接触真实平板。范围见 [原生安装候选](../docs/NATIVE-RECOVERY-INSTALLER.md)。

`recovery/fixed-recovery-preserve.py` 检查设备绑定的冷启动资格与签名镜像、底层固件基线、安装后的 ABL/AVB 条件、同一固定镜像对新 ROM 元数据的适配、旧运行时拒绝、仅 recovery_a 的确认范围、RAM 传输损坏、恢复回读及失败回退。普通文件替代块设备，另验证 Android 写入器跳过 ROM Recovery、完成记录保存实际固定 Rec 摘要、恢复后不丢失 write_started 记录，以及读取 ROM 时不额外要求安装令牌。全部不访问 USB 或真实分区。

`recovery/native-adb.py` 检查 FunctionFS 启动前的存储/设备门槛、USB-only 环境、ADB 镜像身份、boot ID 绑定及禁止回退 USB 网络。真实 ARM64 adbd 的主机环回测试使用独立 ADB server，隐藏 USB 节点与用户密钥；与平板 USB 枚举分开验收。实现与回归见 [原生 ADB Rec](../docs/NATIVE-RECOVERY-INSTALLER.md#adb-连接与传输)。

`tests/android/generic-ota.py` 验证通用 OTA 的分区边界、固件/DTBO/回滚索引拒绝、super 空白区域与会话材料绑定；不连接设备。

`installer/gui-combined-install.py` 使用当前 QML/controller/worker，验证一个 Android + 两个 Linux 的多选、每个 rootfs 独立材料、统一确认与执行、最后切换默认引导，以及无 ROM 的多个 Linux 计划。`installer/workflow.py` 与 `recovery/native-installer.py` 还验证全部材料在编辑前检查、失败保留已完成子任务、新旧 Rec 能力隔离、每个归档摘要和目标绑定；`android/full-rom.py` 验证完整 ROM + Linux 默认引导的范围及越界拒绝。全部使用临时文件和模拟设备，不访问平板。

`boot/boot-retention.py` 用普通文件验证三个现用系统保护、连续 12 次替换后版本数量有界、删除系统的孤立引导回收、仅保留一个可核验的旧 Linux 内核、未完成事务阻止清理，以及移动/删除/完成记录阶段断电后的续接。清理失败不把已提交系统标为失败；中断清理阻止新安装。`installer/workflow.py` 还检查仅删除当前默认系统时先要求切换默认。

当前面板五路供电的源码与量产 ROM 检查见[板级驱动与充电](#板级驱动与充电)。`display/display-retained-power.py` 用于复核早期三路保电方案引入前后的源码快照。

构建路由回归检查 `build --target` 的统一流程、旧命令/隐藏参数/旧配置拒绝，以及 `outputs` 配套选择。配置检查不自动迁移旧路径或加载素材清单。`build/project-structure.py` 检查项目标识与来源声明、Rec RAM 装配独立性，以及安装器源码包的文件边界和随包许可。

`--export-dir` 回归覆盖本次构建配套选择、文件缺失/损坏、同名内核的不同载荷、导出失败不发布目录，以及不附带登录信息或其他缓存。

指纹录入提供者使用假 TA 和临时私有目录检查多账号隔离、同账号凭据复用、UID 重分配拒绝及取消清理。`devbox run test` 在用户命名空间中运行该检查；CI 另用 Node 执行 Polkit 授权规则。测试不访问传感器、TEE 或真实指纹数据。

`fingerprint/fingerprint-gallery.py` 用假 TA 与真实私有文件检查多指追加、旧单指格式拒绝、删除/未发布引用失效、ID 复用隔离及取消/提交恢复；`fingerprint/fingerprint-gallery-client.py` 执行实际 C 协议和匹配代码，检查精确删除、单次采集、HAT 和返回 ID 验证。两者均不访问硬件。

`fingerprint/fingerprint-abi.py` 从锁定的公开源码构建 libfprint/TOD SDK，在真实 Enroll/Verify/Identify/序列化 API 上运行合成进程测试，并编译修改后的 fprintd。CI 安装开发依赖后运行；它只启动测试设备类和假助手，不运行系统守护进程或访问传感器、TEE。源码构建依赖与测试输入见脚本 `--help`。
