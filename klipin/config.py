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
        "min_seconds": 15,
        "max_seconds": 45,
        "target_seconds": 28,
        "lead_in_seconds": 14,  # build-up before the peak moment
        "tail_seconds": 6,  # reaction/payoff after the peak, then the clip ends
        # "win the first seconds": open with a short flash of the best moment, then the build-up
        "cold_open_seconds": 2.0,  # 0 = off
    },
    "ai": {
        "enabled": True,  # use Ollama (free local AI) if it is running on this computer
        "model": "",  # "" = pick automatically (prefers qwen2.5)
    },
    "transcribe": {
        "model": "auto",  # auto = large-v3 on NVIDIA GPU, small on CPU
        "language": "",  # "" = auto detect, or "id" / "en"
        "full_transcribe_max_minutes": 25,
        "candidates_per_clip": 2.5,  # long videos: how many candidate moments to transcribe per wanted clip
    },
    "highlight": {
        "weight_heatmap": 3.0,
        "weight_loudness": 1.0,
        "weight_reaction": 2.5,  # sudden jump from calm to loud (scream, laugh, crash)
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
        "size": 76,
        "uppercase": True,
        "words_per_line": 2,
        "min_word_confidence": 0.35,  # hide words Whisper is unsure about (usually noise)
        "hook_max_words": 6,
        "color": "#FFFFFF",
        "highlight_color": "#FFE600",
        "outline": 7,
        "margin_bottom": 700,
        "hook_font_size": 70,
        "hook_seconds": 0,  # 0 = show hook for the whole clip
    },
    "campaigns": [],
}


# Clip styles the user can pick on the dashboard.
#  tiktok:   like popular Indonesian TikTok clippers (e.g. Bigmo clips): the whole video full width
#            with black bars, 1-3 big words in the middle with the spoken word in pink,
#            a small hook line above the video, @creator credit below it, short clips (8-30 s).
#  headline: big hook box on top, blurred background, longer clips (YouTube Shorts style).
STYLES = {
    "tiktok": {
        "clip": {"min_seconds": 8, "max_seconds": 30, "target_seconds": 15, "lead_in_seconds": 8,
                 "tail_seconds": 3, "cold_open_seconds": 0},
        "render": {"layout": "fit"},
        "captions": {"size": 96, "words_per_line": 2, "highlight_color": "#FF3FA4", "outline": 6,
                     "margin_bottom": 690, "hook_style": "small", "hook_small_size": 46,
                     "hook_small_margin": 1290, "credit": True, "credit_margin": 1285},
    },
    "headline": {},
}


def apply_style(cfg: dict, name: str) -> dict:
    for sec, vals in STYLES.get(name, {}).items():
        cfg[sec].update(vals)
    cfg["style_name"] = name
    return cfg


def _merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


# Values that older versions wrote into config.toml. If a user's file still has exactly
# these, they were never changed by the user, so the newer defaults are used instead.
_OLD_EXAMPLE = {
    "clip": {"min_seconds": 20, "max_seconds": 59, "target_seconds": 40, "lead_in_seconds": 18},
    "highlight": {"weight_loudness": 1.5},
    "captions": {"size": 86, "words_per_line": 3, "margin_bottom": 560, "hook_font_size": 62},
}


def _drop_old_defaults(user: dict) -> dict:
    for sec, vals in _OLD_EXAMPLE.items():
        if isinstance(user.get(sec), dict):
            for k, v in vals.items():
                if user[sec].get(k) == v:
                    del user[sec][k]
    return user


def load() -> dict:
    cfg = DEFAULTS
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "rb") as f:
            cfg = _merge(DEFAULTS, _drop_old_defaults(tomllib.load(f)))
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
