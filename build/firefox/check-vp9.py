# SPDX-License-Identifier: MIT
"""Check the installed FFVPX filter inside the browser's candidate mount view."""
import ctypes
from pathlib import Path
import sys


def codec_api(path):
    lib = ctypes.CDLL(str(path))
    lib.avcodec_find_decoder_by_name.argtypes = [ctypes.c_char_p]
    lib.avcodec_find_decoder_by_name.restype = ctypes.c_void_p
    lib.av_codec_is_decoder.argtypes = [ctypes.c_void_p]
    lib.av_codec_is_decoder.restype = ctypes.c_int
    return lib


def check(library, system_library=None):
    filtered = codec_api(library/'libmozavcodec.so')
    vendor = codec_api(library/'liuqin-ffvpx.so')
    system = codec_api(system_library or library.parent/'libavcodec.so.63')
    if not system.avcodec_find_decoder_by_name(b'vp9_v4l2m2m'):
        return False
    if vendor.avcodec_find_decoder_by_name(b'vp9_v4l2m2m'):
        return False  # Let a vendor build with its own V4L2 support handle VP9.
    # The filter must forward the entire codec registry, including Opus.
    if ctypes.cast(vendor.av_codec_iterate, ctypes.c_void_p).value != ctypes.cast(
            filtered.av_codec_iterate, ctypes.c_void_p).value:
        return False
    for names, allowed in (((b'vp9', b'libvpx-vp9'), False), ((b'opus', b'libopus'), True)):
        found = False
        for name in names:
            codec = vendor.avcodec_find_decoder_by_name(name)
            if codec:
                found = True
                if (not vendor.av_codec_is_decoder(codec) or
                        filtered.avcodec_find_decoder_by_name(name) != codec or
                        bool(filtered.av_codec_is_decoder(codec)) != allowed):
                    return False
        if not found:
            if not allowed:
                print('FFVPX has no vp9 or libvpx-vp9 software decoder to filter', file=sys.stderr)
            return False
    return True


if __name__ == '__main__':
    sys.exit(0 if check(*map(Path, sys.argv[1:])) else 1)
