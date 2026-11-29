# Fedora 磁吸键盘固件工具

`liuqin-folio-fw` 支持 Xiaomi Pad 6 Pro（liuqin）的 WNF176 普通款磁吸键盘，硬件型号为 `0x02`，应用版本为 `0307`。Fedora 镜像预装同名 RPM，内含工具、原厂固件和自定义固件，接上键盘即可离线使用。只有运行 `flash` 或 `restore` 才会写入键盘。

| Fedora 命令 | 用途 |
| --- | --- |
| `sudo liuqin-folio-fw status` | 读取所接键盘的型号和版本 |
| `sudo liuqin-folio-fw check` | 读取实物型号和版本，并核对默认自定义文件 |
| `sudo liuqin-folio-fw flash` | 写入已安装的自定义应用 |
| `sudo liuqin-folio-fw check /路径/固件.bin` 或 `sudo liuqin-folio-fw flash /路径/固件.bin` | 检查或写入指定的同版本 0x02 固件 |
| `sudo liuqin-folio-fw restore` | 写回固定 SHA-256 的小米原厂应用 |
| `sudo journalctl -fu liuqin-folio-fw.service` | 在另一终端查看进度 |

使用时保持键盘吸附。维护期间键盘输入会暂停，操作结束后系统重新绑定 `hid-nanosic`。刷写由单独的 systemd 服务执行，SSH 断开后仍继续。服务在运行时阻止正常休眠和关机。退出码表示命令是否完成。若键盘已确认提交，随后重新识别失败，可重新接上键盘并运行 `status`。两份固件都报告 `0307`，可以用 `Fn + 3` 区分当前应用（自定义为 F3，原厂为数字 3）。回刷需要键盘还能响应型号查询。

## 实现与校验

原厂国行 ROM 的 `system_ext/framework/miui-services.jar` 中，`KeyboardUpgradeUtil.parseOtaFileFor176`、`getUpgradeInfo`、`getBinPackInfo`、`getUpEndInfo` 和 `getUpFlashInfo` 定义应用布局和传输格式。`IICProtocolDispatcher.parseKeyboardInfo` 与 `CommandWorkerList.onUpgradeInfo` 定义型号、版本和命令应答。原厂文件来自国行 ROM `OS2.0.6.0.VMYCNXM` 的 `/vendor/etc/Keyboard_Upgrade_0x02.bin`。自定义固件在此基础上将 `Fn + 3` 至 `Fn + 6` 设为 F3 至 F6，`Fn + Esc` 设为反引号，`Fn + Backspace` 设为 Delete。两个容器各 184,460 字节，打包时逐一核对 SHA-256。

```text
cf3d55420c7825c4aca79280e2221e8da433415d88f7297787e7a5ad459986b5  stock.bin
a0859b976c6ecad71fd008f810cd6f5159f72a6312cf3a3592a76ec8a33b4158  custom.bin
```

工具先核对原厂容器、双副本、目标型号、版本、长度、头校验和与应用校验和。应用的启动向量和设备配置前缀也须与原厂文件一致。它只向键盘逻辑地址 `0x38` 发送从 `0x21000` 提取的 49,292 字节应用。每个 52 字节数据包须收到匹配偏移和成功状态的应答，最后分别检查结束和提交应答，再重新上电查询型号和版本。遇到提交超时，工具保留错误结果，避免重复提交。这里的应用校验和是原厂协议的加和，文件 SHA-256 可在日志中核对。

## 安装与测试

项目的 Fedora 内核构建会同时编译维护模块。`devbox run build -- --target packages` 生成的 `liuqin-kernel-modules-<release>` RPM 会把它安装到 `/usr/lib/modules/<release>/extra/liuqin_folio_power.ko`。随项目内核切换版本时，刷写工具会加载运行内核对应的模块。模块仅在执行维护命令时加载，平时由 `hid-nanosic` 处理键盘输入。

Fedora rootfs 构建时从本目录打包 `/usr/local/bin/liuqin-folio-fw` 和 `/usr/local/share/liuqin-folio-fw/{stock,custom}.bin`。重装后可用 `rpm -V liuqin-folio-fw` 离线核对安装文件，再用 `sudo liuqin-folio-fw check` 核对所接键盘与默认自定义固件。

若要给旧内核单独补建模块，在构建机的 Devbox 环境中运行 `ARCH=arm64 python3 build/lib/folio_power.py 内核源码目录 内核输出目录 模块工作目录 安装暂存目录`，再将暂存目录中该内核版本的 `extra/liuqin_folio_power.ko` 安装到平板的对应位置，并对目标文件运行 `restorecon`。

在项目根目录运行 `python3 tests/input/folio-firmware.py` 可离线验证随包两份镜像的完整报文流与拒刷条件。也可依次传入同一对固件的其他文件路径。
