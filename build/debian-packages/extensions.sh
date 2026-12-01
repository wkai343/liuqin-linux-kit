#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
cd /tmp/liuqin-ext
dest=$PWD/payload
libdir=lib/aarch64-linux-gnu
case "$1" in
liuqin-folio-fw)
    cd folio
    sha256sum -c <<'SUMS'
cf3d55420c7825c4aca79280e2221e8da433415d88f7297787e7a5ad459986b5  images/stock.bin
a0859b976c6ecad71fd008f810cd6f5159f72a6312cf3a3592a76ec8a33b4158  images/custom.bin
SUMS
    install -Dm755 liuqin-folio-fw "$dest/usr/local/bin/liuqin-folio-fw"
    install -Dm644 -t "$dest/usr/local/share/liuqin-folio-fw" images/{stock,custom}.bin
    install -Dm644 -t "$dest/usr/share/doc/$1" README.md
    ;;
liuqin-pipewire-libcamera)
    install -Dm644 -t "$dest/usr/share/wireplumber/wireplumber.conf.d" 60-liuqin-camera-format.conf
    install -Dm755 -t "$dest/usr/bin" liuqin-camera-focus
    cd source
    plugin=spa/plugins/libcamera
    cc -O2 -fPIC -Ispa/include -c "$plugin/libcamera.c" -o libcamera.o
    for unit in libcamera-device libcamera-manager libcamera-source; do
        c++ -O2 -std=gnu++20 -fPIC -Ispa/include $(pkg-config --cflags libcamera) -c "$plugin/$unit.cpp" -o "$unit.o"
    done
    c++ -shared -Wl,-z,defs -o libspa-liuqin-libcamera.so libcamera{,-device,-manager,-source}.o $(pkg-config --libs libcamera) -pthread
    install -Dm755 -t "$dest/usr/$libdir/spa-0.2/libcamera" libspa-liuqin-libcamera.so
    install -Dm644 COPYING "$dest/usr/share/doc/$1/copyright"
    ;;
liuqin-ksystemstats-gpu)
    cmake -G Ninja -S source -B obj -DCMAKE_INSTALL_PREFIX=/usr -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON
    cmake --build obj --target ksystemstats_plugin_gpu -j "$2"
    install -Dm755 -t "$dest/usr/$libdir/liuqin/qt6/plugins/ksystemstats" obj/bin/ksystemstats_plugin_gpu.so
    install -Dm644 -t "$dest/usr/lib/systemd/user/plasma-ksystemstats.service.d" 50-liuqin-gpu.conf
    sed -i "s|/usr/lib64/|/usr/$libdir/|" "$dest/usr/lib/systemd/user/plasma-ksystemstats.service.d/50-liuqin-gpu.conf"
    install -Dm644 -t "$dest/usr/share/doc/$1" source/debian/copyright
    ;;
obs-studio-plugin-liuqin-v4l2)
    cmake -G Ninja -S build/obs-v4l2 -B obj -DCMAKE_INSTALL_PREFIX=/usr -DCMAKE_BUILD_TYPE=Release \
        -DOBS_INSTALL_SYSTEM=ON -DOBS_SYSTEM_LIBDIR="$libdir" -DBUILD_TESTING=ON
    cmake --build obj -j "$2"
    ctest --test-dir obj --output-on-failure
    DESTDIR="$dest" cmake --install obj
    ;;
*) exit 2 ;;
esac
