# Firefox 的系统 FFmpeg 启动适配

Fedora Firefox 159/160 和 Arch Linux ARM Firefox 161 的 VP9 优先进入内置 FFVPX。该库没有 V4L2 VP9 wrapper，
会在模块内回退软件解码；已修好的系统 FFmpeg 因此没有获得解码机会。
H.264/H.265 已能通过系统 FFmpeg 的 V4L2/Iris、DRM PRIME 路径播放，
不需要额外实现 VA-API。

启动器通过 Bubblewrap 为当前 Firefox 进程创建私有挂载视图。已完整验证的组合沿用系统 `libavcodec` 和 `libavutil` 映射。浏览器升级后，启动器会尝试只让内置 FFVPX 跳过两个 VP9 软件解码器。Firefox 随后可以通过自己的系统 FFmpeg 模块选择 Iris，Opus、其他编解码器和 WebAudio 继续使用发行版原库。两种路径都保留 Firefox 的沙箱设置。

## 入口与默认构建

Fedora、Arch Linux ARM 和 Debian 的默认配方都安装 `bubblewrap`。选用了修订版 FFmpeg，且 Firefox 和所需库
均已安装时，构建器安装以下内容：

- `/usr/local/bin/firefox`、`/usr/local/bin/liuqin-firefox`：指向独立启动器；
- `/usr/local/libexec/liuqin-firefox`：兼容检查与私有挂载逻辑；
- `/usr/local/share/liuqin-firefox/compatibility.json`：已验证的组合；
- `/usr/local/share/liuqin-firefox/{vp9-filter.so,check-vp9.py}` 提供 VP9 筛选和接口检查。
- `/usr/local/libexec/liuqin-firefox-host/{bin,firefox}` 与 Firefox 库目录中的空文件 `liuqin-ffvpx.so` 提供私有挂载点。

Arch Linux ARM 的 `compatibility-arch.json` 收录 Firefox `161.0-1-aarch64` 与 FFmpeg `2:9.1-2.1` 的组合。两个系统媒体库由同一个 pacman 包提供。加入新组合前需在实机上验证解码、重播、回退、浏览器重启及沙箱状态。

Debian testing 的 `firefox-esr.desktop` 同样从菜单进入适配启动器。`compatibility-debian.json` 记录板级 FFmpeg 的 deb 版本。每次启动都用 dpkg-query 检查 `libavcodec63` 和 `libavutil61`，从 Debian 的 arm64 多架构目录探测 VP9 接口；兼容性检查失败时启动发行版原始 Firefox ESR。

Fedora 桌面文件中的 `Exec=firefox` 沿用，Plasma 的 PATH 优先找到 `/usr/local/bin`。
Arch 和 Debian 的桌面文件使用绝对路径。构建器在 `/usr/local/share/applications/` 下生成同 ID 的桌面文件，Arch 使用 `firefox.desktop`，Debian 使用 `firefox-esr.desktop`，让菜单、默认浏览器和隐私窗口动作进入适配启动器。
已有本地桌面文件优先，发行版提供的翻译、URL 参数与窗口动作均予保留。
显式调用 `/usr/bin/firefox` 或其他直接调用浏览器二进制的入口，在适配环境外仍走原版。
新配置需要关闭已有 Firefox 进程后再启动；向旧进程转发 URL 不会替换其已加载的库。

可从终端检查实际选择：

```sh
LIUQIN_FIREFOX_MEDIA_DEBUG=1 MOZ_LOG='PlatformDecoderModule:5,FFmpegVideo:5' firefox
```

VP9 应出现 `V4L2 codec vp9_v4l2m2m`、`IsHardwareAccelerated=true` 和实际帧输出。
仅出现 `FFVPX` 日志前缀不能判定软件解码，因为该名称标识 Firefox 的调用模块，
私有视图中该模块已加载系统库。

## 更新与回退

Firefox 继续通过发行版的包管理器更新。Fedora 使用 DNF，Arch 使用 pacman，Debian 的 `firefox-esr` 使用 APT。完全退出 Firefox 后从 Plasma 菜单或 `firefox` 重新启动，启动器会检查新版本。

- 只有浏览器四个 ELF 的 GNU build ID、启动脚本摘要与精确 FFmpeg 包版本均命中完整验证记录时，才使用两项系统库映射。
- 对于新浏览器和配方配套的 FFmpeg，启动器在私有视图内加载实际库，检查系统 `vp9_v4l2m2m`、原有 Opus 和 VP9 解码器选择。筛选库仅对原库的 `vp9`、`libvpx-vp9` 软件解码器返回不可选。它使用不透明的编解码器指针，其他接口直接解析到同一 Firefox 构建的原库。
- 接口检查失败、系统 FFmpeg 与配方不匹配或命名空间不可用时，自动启动发行版原版。若 Firefox 内置库已经提供 `vp9_v4l2m2m`，也交由浏览器自行选择。硬件解码开关和驱动状态仍由 Firefox 在播放时判断。

调试输出 `system FFmpeg for VP9` 表示接口检查通过。播放时再用上面的 RDD 日志核对硬解和出帧。检查在临时子进程中执行，日常浏览器不会继承检查用的库搜索路径。

Debian Firefox ESR 的 FFVPX 也可能只提供 Opus 等解码器。调试输出 `FFVPX has no vp9 or libvpx-vp9 software decoder to filter` 时，启动器保留 ESR 的原始库布局。此时 ESR 可以直接从 Debian 的系统 FFmpeg 选择 `vp9_v4l2m2m`。升级 ESR 后可用同一段 VP9 视频检查 RDD 日志，确认持续收到 V4L2 输出帧。

Fedora 的完整库映射记录覆盖 Firefox 159.0.1、160.0 与 FFmpeg `9.0.2-3.liuqin3.fc45`。构建时还从 Fedora FFmpeg 配方读取当前修订号，供 VP9 专用路径使用。Arch 的配套版本由 `compatibility-arch.json` 记录。

单次关闭适配：

```sh
LIUQIN_FIREFOX_SYSTEM_FFMPEG=0 firefox
```

撤销日常入口时，先关闭浏览器。Arch 和 Debian 需移除由本适配生成的本地桌面文件，保留用户自建的入口。各发行版再移除本适配创建的 `/usr/local/bin/firefox` 和 `/usr/local/bin/liuqin-firefox` 符号链接。

## 验证与维护

新组合应先校验发行版软件包的签名，解包至 `out/`，在隔离视图和独立 profile 中
测试后再加入名单。至少覆盖 VP9 播放与重播、H.264/H.265 回归、Opus/AAC 音轨、
AV1 软件解码、WebAudio FFT、主动禁用硬解、新浏览器的 VP9 筛选、接口不兼容时回退及适配内再次启动。
核对真实解码器、帧输出、画面、沙箱状态和测试区间的内核日志。
没有验证的 10-bit/HDR、网站 MSE/DRM、WebRTC 和长片播放不包含在短测结论中。

`python3 tests/video/firefox-media.py` 用合成 ELF 和临时根目录检查兼容识别、升级后筛选与失败回退、
参数传递、嵌套回退路径和安装时保留用户配置，不启动浏览器或访问视频设备。

## 来源

- [Firefox 159 的解码器选择](https://github.com/mozilla-firefox/firefox/blob/FIREFOX_159_0_1_RELEASE/dom/media/platforms/PDMFactory.cpp)。
- [Firefox 的软件解码器枚举](https://github.com/mozilla-firefox/firefox/blob/FIREFOX_161_0_RELEASE/dom/media/platforms/ffmpeg/FFmpegDataDecoder.cpp)。
- [Firefox 161 的解码器优先级](https://github.com/mozilla-firefox/firefox/blob/FIREFOX_161_0_RELEASE/dom/media/platforms/PDMFactory.cpp)。
- [Firefox 160 的解码器选择](https://github.com/mozilla-firefox/firefox/blob/FIREFOX_160_0_RELEASE/dom/media/platforms/PDMFactory.cpp)。
- [Firefox 的 FFVPX 版本和定制项](https://github.com/mozilla-firefox/firefox/blob/FIREFOX_159_0_1_RELEASE/media/ffvpx/README_MOZILLA)。
- [Bubblewrap 挂载选项](https://github.com/containers/bubblewrap/blob/main/bwrap.xml)。

长期修复应在 Firefox 中让有可用 V4L2 硬件接口的系统模块获得机会，保留正常软件回退；
本入口不替代上游的解码器选择修复。
