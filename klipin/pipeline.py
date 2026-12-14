"""The full flow: source -> audio -> transcript -> highlights -> rendered clips."""
from __future__ import annotations

import json
import queue
import threading
import traceback
from pathlib import Path

import numpy as np

from . import db, highlights, render, source, transcribe
from .captions import build_ass
from .config import load, match_campaign


def job_dir(cfg: dict, job_id: int) -> Path:
    return cfg["general"]["data_dir"] / "jobs" / str(job_id)


def _segments(cfg, jd: Path, wav: Path, ranges) -> list[dict]:
    return transcribe.transcribe_ranges(wav, ranges, cfg, jd / "transcript.json")


def render_one(cfg: dict, jd: Path, src: Path, segments: list[dict], clip_id: int,
               start: float, end: float, hook: str) -> Path:
    cdir = jd / "clips" / str(clip_id)
    cdir.mkdir(parents=True, exist_ok=True)
    words = transcribe.words_in(segments, start, end)
    ass = build_ass(words, start, end, hook, cfg, cdir / "subs.ass")
    out = render.render_clip(src, start, end, ass, cdir / f"clip_{clip_id}.mp4", cfg)
    render.thumbnail(out)
    return out


def process_job(job_id: int, log=print) -> None:
    cfg = load()
    job = db.get_job(job_id)
    opts = json.loads(job["options"] or "{}")
    if opts.get("clips"):
        cfg["general"]["clips_per_video"] = int(opts["clips"])
    if opts.get("layout"):
        cfg["render"]["layout"] = opts["layout"]
    jd = job_dir(cfg, job_id)

    def stage(s):
        log(f"[job {job_id}] {s}")
        db.update_job(job_id, stage=s)

    db.update_job(job_id, status="running", error="")
    try:
        stage("Download video")
        meta = source.fetch(job["source"], jd, cfg["general"]["max_download_height"])
        camp = match_campaign(cfg, meta["uploader"], meta["channel_url"])
        db.update_job(job_id, title=meta["title"], uploader=meta["uploader"],
                      campaign=camp["name"] if camp else "")
        if camp:
            for k in ("min_seconds", "max_seconds"):
                if k in camp:
                    cfg["clip"][k] = camp[k]
            cfg["clip"]["target_seconds"] = min(max(cfg["clip"]["target_seconds"], cfg["clip"]["min_seconds"]),
                                                cfg["clip"]["max_seconds"])
        src = Path(meta["path"])

        stage("Analisis audio")
        wav = source.extract_audio(src, jd)
        loud = highlights.loudness_per_second(wav)
        T = len(loud)
        heat = highlights.heatmap_per_second(meta.get("heatmap", []), T)
        score = highlights.base_score(cfg, loud, heat)

        n = int(cfg["general"]["clips_per_video"])
        if meta["duration"] <= cfg["transcribe"]["full_transcribe_max_minutes"] * 60:
            ranges = [(0.0, float(meta["duration"]))]
        else:
            ranges = highlights.candidate_ranges(score, n * 3)
        stage(f"Transkrip ({len(ranges)} bagian, bisa agak lama)")
        segments = _segments(cfg, jd, wav, ranges)
        score = score + highlights.transcript_score(cfg, segments, T)
        np.save(jd / "score.npy", score)

        stage("Pilih momen terbaik")
        chosen = highlights.choose_clips(cfg, score, segments, meta["duration"])
        if not chosen:
            raise RuntimeError("Tidak ada momen yang cocok ditemukan.")

        for i, c in enumerate(chosen, 1):
            stage(f"Render klip {i}/{len(chosen)}")
            clip_id = db.add_clip(job_id, start=c["start"], end=c["end"], score=c["score"],
                                  hook=c["hook"], transcript=c["transcript"])
            out = render_one(cfg, jd, src, segments, clip_id, c["start"], c["end"], c["hook"])
            db.update_clip(clip_id, path=str(out))
        db.update_job(job_id, status="done", stage="Selesai")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        db.update_job(job_id, status="error", error=f"{type(e).__name__}: {e}")


def rerender(clip_id: int, start: float, end: float, hook: str) -> None:
    cfg = load()
    clip = db.get_clip(clip_id)
    job = db.get_job(clip["job_id"])
    opts = json.loads(job["options"] or "{}")
    if opts.get("layout"):
        cfg["render"]["layout"] = opts["layout"]
    jd = job_dir(cfg, job["id"])
    meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
    wav = jd / "audio.wav"
    # make sure the new range has a transcript (cached ranges are reused)
    segments = _segments(cfg, jd, wav, [(max(0.0, start - 2), min(meta["duration"], end + 2))])
    words = transcribe.words_in(segments, start, end)
    transcript = " ".join(w["word"].strip() for w in words)
    out = render_one(cfg, jd, Path(meta["path"]), segments, clip_id, start, end, hook)
    db.update_clip(clip_id, start=start, end=end, hook=hook, transcript=transcript,
                   path=str(out), status="new")


class Worker:
    """Runs one job at a time in the background."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.t = threading.Thread(target=self._run, daemon=True)

    def start(self):
        for j in db.q("SELECT id FROM jobs WHERE status='queued' ORDER BY id"):
            self.q.put(("job", j["id"]))
        self.t.start()

    def submit_job(self, job_id: int):
        self.q.put(("job", job_id))

    def submit_rerender(self, clip_id: int, start: float, end: float, hook: str):
        self.q.put(("rerender", (clip_id, start, end, hook)))

    def _run(self):
        while True:
            kind, arg = self.q.get()
            try:
                if kind == "job":
                    process_job(arg)
                else:
                    rerender(*arg)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
