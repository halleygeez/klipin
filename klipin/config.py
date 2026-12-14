"""Load settings from config.toml (falls back to defaults if the file is missing)."""
from __future__ import annotations

import tomllib
from copy import deepcopy
from pathlib import Path

import os

ROOT = Path(__file__).resolve().parent.parent
# Where user files live (config, data). mac.sh sets KLIPIN_HOME=~/Klipin so that
# replacing the app folder with a new version never deletes your clips or settings.
HOME = Path(os.environ.get("KLIPIN_HOME") or ROOT)
CONFIG_PATH = HOME / "config.toml"

DEFAULTS: dict = {
    "general": {
        "data_dir": "data",
        "clips_per_video": 6,
        "max_download_height": 1080,
        # URL videos longer than this: download audio first, then only the video parts that become clips
        "full_download_max_minutes": 30,
    },
    "clip": {
        "min_seconds": 20,
        "max_seconds": 59,
        "target_seconds": 40,
        "lead_in_seconds": 18,  # how much context before the peak moment
    },
    "transcribe": {
        "model": "auto",  # auto = large-v3 on NVIDIA GPU, small on CPU
        "language": "",  # "" = auto detect, or "id" / "en"
        "full_transcribe_max_minutes": 25,
        "candidates_per_clip": 2.5,  # long videos: how many candidate moments to transcribe per wanted clip
    },
    "highlight": {
        "weight_heatmap": 3.0,
        "weight_loudness": 1.5,
        "weight_keywords": 1.0,
        "weight_speech": 0.5,
        "keywords": [
            "anjir", "anjay", "bjir", "gila", "wkwk", "astaga", "buset", "waduh",
            "parah", "gokil", "mampus", "kocak", "sumpah", "anjing", "woi", "hah",
            "what", "no way", "oh my god", "bro", "insane", "crazy", "let's go",
            "wtf", "holy", "dude",
        ],
    },
    "render": {
        "layout": "blur",  # blur | crop | split
        "fg_zoom": 1.25,  # for blur layout: >1 makes the gameplay bigger
        "crop_x": 0.5,  # for crop layout: 0 = left, 0.5 = centre, 1 = right
        "facecam": [0.0, 0.0, 0.3, 0.3],  # split layout: x, y, w, h as fractions of the source
        "encoder": "libx264",  # or h264_nvenc on NVIDIA
        "crf": 20,
        "fps": 30,
        "loudnorm": True,
    },
    "captions": {
        "font": "Arial Black",
        "size": 86,
        "uppercase": True,
        "words_per_line": 3,
        "color": "#FFFFFF",
        "highlight_color": "#FFE600",
        "outline": 7,
        "margin_bottom": 560,
        "hook_font_size": 62,
        "hook_seconds": 0,  # 0 = show hook for the whole clip
    },
    "campaigns": [],
}


def _merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    cfg = DEFAULTS
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "rb") as f:
            cfg = _merge(DEFAULTS, tomllib.load(f))
    else:
        cfg = deepcopy(DEFAULTS)
    data_dir = Path(cfg["general"]["data_dir"])
    if not data_dir.is_absolute():
        data_dir = HOME / data_dir
    cfg["general"]["data_dir"] = data_dir
    return cfg


def match_campaign(cfg: dict, uploader: str, channel_url: str) -> dict | None:
    """Return the campaign whose channel matches this video's uploader, if any."""
    hay = f"{uploader} {channel_url}".lower()
    for c in cfg.get("campaigns", []):
        for ch in c.get("channels", []):
            if ch.lower().strip("@/ ") and ch.lower().strip("@/ ") in hay:
                return c
    return None
