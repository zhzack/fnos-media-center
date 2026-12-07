"""Thin compatibility facade re-exporting shared media asset helpers from `packages/media_asset`."""

from __future__ import annotations

from media_asset import (
    BROWSER_INCOMPATIBLE_AUDIO_CODECS,
    IMAGE_EXTS,
    LIVE_VIDEO_EXTS,
    RAW_EXTS,
    VIDEO_EXTS,
    WEB_NATIVE_VIDEO_MIMES,
    convert_to_jpeg_bytes,
    decode_image_rgb_with_exif,
    extract_raw_embedded_jpeg,
    get_or_build_live_mp4,
    get_or_build_thumbnail,
    get_or_build_video_stream,
    get_or_build_view_image,
    iter_live_remux_mp4,
    probe_image_exif_summary,
    probe_video_summary,
    sniff_image_kind as _sniff_image_kind,
)

__all__ = [
    "BROWSER_INCOMPATIBLE_AUDIO_CODECS",
    "IMAGE_EXTS",
    "LIVE_VIDEO_EXTS",
    "RAW_EXTS",
    "VIDEO_EXTS",
    "WEB_NATIVE_VIDEO_MIMES",
    "_sniff_image_kind",
    "convert_to_jpeg_bytes",
    "decode_image_rgb_with_exif",
    "extract_raw_embedded_jpeg",
    "get_or_build_live_mp4",
    "get_or_build_thumbnail",
    "get_or_build_video_stream",
    "get_or_build_view_image",
    "iter_live_remux_mp4",
    "probe_image_exif_summary",
    "probe_video_summary",
]
