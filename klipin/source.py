"""Get the source video.

Short videos and local files: use the whole video.
Long videos from a URL (e.g. a 6-hour stream VOD): download only the audio first
(small and fast), find the best moments, then download only those video sections.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

from .proc import run

Report = Callable[[str], None]


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def fmt_time(sec: float) -> str:
    sec = int(max(0, sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _progress_hook(label: str, report: Report):
    last = [0.0]

    def hook(d):
        if d.get("status") != "downloading" or time.time() - last[0] < 2:
            return
        last[0] = time.time()
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        done = d.get("downloaded_bytes") or 0
        eta = d.get("eta")
        msg = label
        if total:
            msg += f" {done / total * 100:.0f}% ({done / 1e6:.0f}/{total / 1e6:.0f} MB)"
        else:
            msg += f" {done / 1e6:.0f} MB"
        if eta:
            msg += f", sisa ±{fmt_time(eta)}"
        report(msg)

    return hook


def _video_format(max_height: int) -> str:
    return (f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/b[height<={max_height}]"
            f"/bv*[height<={max_height}]+ba/bv*+ba/b")


def get_meta(source: str, job_dir: Path) -> dict:
    """Metadata only, no download: title, uploader, duration, YouTube heatmap."""
    job_dir.mkdir(parents=True, exist_ok=True)
    meta_path = job_dir / "meta.json"
    if meta_path.exists():
        return json.loads(meta_path.read_text(encoding="utf-8"))

    local = Path(source.strip().strip('"'))
    if local.exists():
        meta = {"local": str(local), "url": "", "title": local.stem, "uploader": "",
                "channel_url": "", "duration": probe_duration(local), "heatmap": []}
    else:
        import yt_dlp

        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True}) as ydl:
            info = ydl.extract_info(source, download=False)
        meta = {
            "local": "", "url": info.get("webpage_url") or source,
            "title": info.get("title") or "",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "channel_url": info.get("channel_url") or info.get("uploader_url") or "",
            "duration": float(info.get("duration") or 0),
            # YouTube "Most replayed" graph: list of {start_time, end_time, value 0..1}
            "heatmap": info.get("heatmap") or [],
        }
    save_meta(job_dir, meta)
    return meta


def save_meta(job_dir: Path, meta: dict) -> None:
    (job_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def download_full(meta: dict, job_dir: Path, max_height: int, report: Report) -> Path:
    """Whole video file (local files are copied)."""
    if meta.get("path") and Path(meta["path"]).exists():
        return Path(meta["path"])
    if meta["local"]:
        src = Path(meta["local"])
        dest = job_dir / ("source" + src.suffix.lower())
        if not dest.exists():
            report("Salin file video")
            shutil.copy2(src, dest)
    else:
        import yt_dlp

        opts = {
            "format": _video_format(max_height), "merge_output_format": "mp4",
            "outtmpl": str(job_dir / "source.%(ext)s"), "noplaylist": True,
            "quiet": True, "no_warnings": True,
            "progress_hooks": [_progress_hook("Download video", report)],
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([meta["url"]])
        dest = next(p for p in job_dir.glob("source.*") if p.suffix not in (".part", ".ytdl"))
    meta["path"] = str(dest)
    save_meta(job_dir, meta)
    return dest


def download_audio(meta: dict, job_dir: Path, report: Report) -> Path:
    """Audio only, lowest decent quality. A 6-hour stream is roughly 100-150 MB."""
    found = [p for p in job_dir.glob("audio_src.*") if p.suffix not in (".part", ".ytdl")]
    if found:
        return found[0]
    import yt_dlp

    opts = {
        "format": "249/139/250/wa[acodec!=none]/ba/b",
        "outtmpl": str(job_dir / "audio_src.%(ext)s"), "noplaylist": True,
        "quiet": True, "no_warnings": True,
        "progress_hooks": [_progress_hook("Download audio", report)],
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([meta["url"]])
    return next(p for p in job_dir.glob("audio_src.*") if p.suffix not in (".part", ".ytdl"))


def download_section(meta: dict, out_dir: Path, start: float, end: float, max_height: int,
                     report: Report) -> Path:
    """Only the part of the video between start and end (seconds)."""
    import yt_dlp
    from yt_dlp.utils import download_range_func

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("section.*"):
        old.unlink()
    opts = {
        "format": _video_format(max_height), "merge_output_format": "mp4",
        "outtmpl": str(out_dir / "section.%(ext)s"), "noplaylist": True,
        "quiet": True, "no_warnings": True,
        "download_ranges": download_range_func(None, [(start, end)]),
        "progress_hooks": [_progress_hook("Download potongan video", report)],
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([meta["url"]])
    return next(p for p in out_dir.glob("section.*") if p.suffix not in (".part", ".ytdl"))


def extract_audio(src: Path, job_dir: Path) -> Path:
    """16 kHz mono WAV, used for both loudness analysis and Whisper."""
    wav = job_dir / "audio.wav"
    if not wav.exists():
        tmp = job_dir / "audio.tmp.wav"
        run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
             "-c:a", "pcm_s16le", str(tmp)])
        tmp.rename(wav)
    return wav
