"""Get the source video: download a URL with yt-dlp, or use a local file."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def fetch(source: str, job_dir: Path, max_height: int = 1080) -> dict:
    """Return {path, title, uploader, channel_url, duration, heatmap}."""
    job_dir.mkdir(parents=True, exist_ok=True)
    meta_path = job_dir / "meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if Path(meta["path"]).exists():
            return meta

    local = Path(source.strip().strip('"'))
    if local.exists():
        dest = job_dir / ("source" + local.suffix.lower())
        if not dest.exists():
            shutil.copy2(local, dest)
        meta = {
            "path": str(dest), "title": local.stem, "uploader": "", "channel_url": "",
            "duration": probe_duration(dest), "heatmap": [],
        }
    else:
        import yt_dlp

        opts = {
            "format": f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/b[height<={max_height}]/bv*+ba/b",
            "merge_output_format": "mp4",
            "outtmpl": str(job_dir / "source.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(source, download=True)
            path = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
            if not path.exists():
                path = next(job_dir.glob("source.*"))
        meta = {
            "path": str(path),
            "title": info.get("title") or "",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "channel_url": info.get("channel_url") or info.get("uploader_url") or "",
            "duration": float(info.get("duration") or probe_duration(path)),
            # YouTube "Most replayed" graph: list of {start_time, end_time, value 0..1}
            "heatmap": info.get("heatmap") or [],
        }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def extract_audio(video: Path, job_dir: Path) -> Path:
    """16 kHz mono WAV, used for both loudness analysis and Whisper."""
    wav = job_dir / "audio.wav"
    if not wav.exists():
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
             "-c:a", "pcm_s16le", str(wav)],
            check=True,
        )
    return wav
