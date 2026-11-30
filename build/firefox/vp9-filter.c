// SPDX-License-Identifier: MIT
#define _GNU_SOURCE
#include <dlfcn.h>

// Keep all codec objects and their ownership in the Firefox build that made
// them. Compare opaque pointers so no FFmpeg struct layout is required.
typedef struct AVCodec AVCodec;
static int (*is_decoder)(const AVCodec *);
static const AVCodec *vp9, *libvpx_vp9;

__attribute__((constructor))
static void load_vendor_functions(void)
{
    const AVCodec *(*find)(const char *) = dlsym(RTLD_NEXT, "avcodec_find_decoder_by_name");
    is_decoder = dlsym(RTLD_NEXT, "av_codec_is_decoder");
    if (find) {
        vp9 = find("vp9");
        libvpx_vp9 = find("libvpx-vp9");
    }
}

int av_codec_is_decoder(const AVCodec *codec)
{
    return codec && codec != vp9 && codec != libvpx_vp9 && is_decoder && is_decoder(codec);
}
