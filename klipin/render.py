"""Cut a clip, convert it to 9:16 (1080x1920) and burn in subtitles with ffmpeg."""
from __future__ import annotations

import sys
from pathlib import Path

from .proc import run


def _fonts_dir(cfg: dict) -> str:
    d = cfg["captions"].get("fonts_dir", "")
    if not d and sys.platform == "darwin" and Path("/System/Library/Fonts/Supplemental").exists():
        d = "/System/Library/Fonts/Supplemental"  # Arial Black, Impact, etc. on macOS
    return d


def _video_filter(cfg: dict) -> str:
    r = cfg["render"]
    layout = r["layout"]
    if layout == "crop":
        x = float(r["crop_x"])
        return (f"[0:v]scale=-2:1920,crop=1080:1920:(iw-1080)*{x}:0,setsar=1[base]")
    if layout == "fit":
        # whole video, full width, black bars above and below (TikTok clipper style)
        return ("[0:v]scale=1080:1920:force_original_aspect_ratio=decrease,"
                "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,setsar=1[base]")
    if layout == "split":
        fx, fy, fw, fh = r["facecam"]
        return (
            "[0:v]split=2[a][b];"
            f"[a]crop=iw*{fw}:ih*{fh}:iw*{fx}:ih*{fy},scale=1080:640:force_original_aspect_ratio=increase,"
            "crop=1080:640[cam];"
            "[b]scale=-2:1280,crop=1080:1280[game];"
            "[cam][game]vstack,setsar=1[base]"
        )
    # default: blurred background + zoomed gameplay in the middle
    z = float(r["fg_zoom"])
    fg_w = int(round(1080 * z / 2) * 2)
    return (
        "[0:v]split=2[a][b];"
        "[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=10:2,"
        "scale=1080:1920,eq=brightness=-0.08[bg];"
        f"[b]scale={fg_w}:-2,crop=min(iw\\,1080):ih[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]"
    )


def render_clip(src: Path, start: float, end: float, ass_file: Path, out: Path, cfg: dict) -> Path:
    r = cfg["render"]
    fd = _fonts_dir(cfg)
    ass = f"ass={ass_file.name}" + (f":fontsdir='{fd}'" if fd else "")
    vf = _video_filter(cfg) + f";[base]fps={r['fps']},{ass}[v]"
    enc = r["encoder"]
    vcodec = ["-c:v", enc]
    if enc == "libx264":
        vcodec += ["-preset", "veryfast", "-crf", str(r["crf"])]
    elif "nvenc" in enc:
        vcodec += ["-preset", "p5", "-cq", str(r["crf"])]
    af = ["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"] if r["loudnorm"] else []
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(src.resolve()),
        "-filter_complex", vf, "-map", "[v]", "-map", "0:a?",
        *vcodec, "-pix_fmt", "yuv420p", *af, "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-movflags", "+faststart", out.name,
    ]
    # run inside the clip folder so the .ass path needs no escaping (Windows-safe)
    run(cmd, cwd=out.parent)
    return out


def thumbnail(video: Path, at: float = 1.0) -> Path:
    jpg = video.with_suffix(".jpg")
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at}", "-i", video.name,
         "-frames:v", "1", "-q:v", "4", "-vf", "scale=360:-2", jpg.name], cwd=video.parent)
    return jpg


def concat(parts: list[Path], out: Path) -> Path:
    """Join clips that were encoded with the same settings (no re-encode)."""
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    tmp = out.with_name("joined_" + out.name)
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst.name, "-c", "copy",
         "-movflags", "+faststart", tmp.name], cwd=out.parent)
    tmp.replace(out)
    lst.unlink(missing_ok=True)
    return out
