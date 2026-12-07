"""Shared media file extension & codec constants."""

from __future__ import annotations

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic", ".heif"}
RAW_EXTS = {".orf", ".dng", ".arw", ".cr2", ".cr3", ".nef", ".raf", ".rw2", ".pef"}
LIVE_VIDEO_EXTS = {".mov", ".mp4"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".mts", ".m2ts", ".flv", ".wmv"}
WEB_NATIVE_VIDEO_MIMES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/mp4",
    ".webm": "video/webm",
}
BROWSER_INCOMPATIBLE_AUDIO_CODECS = {
    "DTS",
    "DCA",
    "TRUEHD",
    "MLP",
    "AC3",
    "EAC3",
    "FLAC",
    "ALAC",
    "PCM_S16LE",
    "PCM_S24LE",
    "PCM_S16BE",
    "PCM_S24BE",
    "PCM_BLURAY",
}
