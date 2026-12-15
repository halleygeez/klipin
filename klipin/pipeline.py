"""The full flow: source -> audio -> transcript -> highlights -> rendered clips."""
from __future__ import annotations

import json
import queue
import threading
import traceback
from pathlib import Path

import numpy as np

from . import campaigns, db, research, highlights, hooks, proc, render, source, transcribe
from .captions import build_ass
from .config import apply_style, load, match_campaign

SECTION_PAD = 15.0  # seconds of extra video kept around each clip so small edits need no re-download


def job_dir(cfg: dict, job_id: int) -> Path:
    return cfg["general"]["data_dir"] / "jobs" / str(job_id)


def _apply_options(cfg: dict, job: dict) -> dict:
    opts = json.loads(job["options"] or "{}")
    apply_style(cfg, opts.get("style") or db.get_setting("clip_style", "tiktok"))
    camp = campaigns.get(int(job.get("campaign_id") or 0)) if job.get("campaign_id") else None
    if camp:
        campaigns.apply_to_cfg(cfg, camp)
    # length that works for viral Shorts in this niche (from the "Riset Viral" page)
    research.apply_to_cfg(cfg, research.get_profile(camp["id"] if camp else None))
    if opts.get("clips"):
        cfg["general"]["clips_per_video"] = int(opts["clips"])
    if opts.get("layout"):
        cfg["render"]["layout"] = opts["layout"]  # the user's own choice wins
    return cfg


def _set_credit(cfg: dict, meta: dict) -> None:
    if cfg["captions"].get("credit") and meta.get("uploader"):
        cfg["captions"]["credit_text"] = "@" + meta["uploader"]


def _limit_to_range(score: np.ndarray, rng) -> np.ndarray:
    """Campaign allows only part of the VOD: everything outside it can never be picked."""
    if not rng:
        return score
    a, b = int(rng[0]), int(np.ceil(rng[1]))
    s = score.copy()
    low = float(np.min(score)) - 1000.0
    s[:a] = low
    s[b:] = low
    return s


def _is_long(cfg: dict, meta: dict) -> bool:
    """Long URL videos use 'sections' mode: audio first, then only the needed video parts."""
    return bool(meta["url"]) and meta["duration"] > cfg["general"]["full_download_max_minutes"] * 60


def _clip_source(cfg: dict, meta: dict, jd: Path, cdir: Path, start: float, end: float,
                 old: dict | None, report) -> tuple[Path, float]:
    """Return (video file, offset of that file in the original video) covering start..end."""
    if not _is_long(cfg, meta):
        return source.download_full(meta, jd, cfg["general"]["max_download_height"], report), 0.0
    if old and old.get("src_path") and Path(old["src_path"]).exists():
        off = float(old["src_offset"] or 0)
        length = source.probe_duration(Path(old["src_path"]))
        if off <= start and end <= off + length - 0.2:
            return Path(old["src_path"]), off
    a = max(0.0, start - SECTION_PAD)
    b = min(meta["duration"], end + SECTION_PAD)
    path = source.download_section(meta, cdir, a, b, cfg["general"]["max_download_height"], report)
    return path, a


def _cold_open(cfg: dict, start: float, end: float, peak: float | None) -> tuple[float, float] | None:
    """Short flash of the best moment shown first, so the first seconds already grab attention."""
    sec = float(cfg["clip"].get("cold_open_seconds", 0) or 0)
    if sec <= 0 or peak is None or peak < 0:
        return None
    if peak - start < sec + 4:  # the moment is already right at the start
        return None
    if (end - start) + sec > cfg["clip"]["max_seconds"] + 0.5:
        return None
    a = max(start, peak - sec * 0.75)
    return a, min(end, a + sec)


def render_one(cfg: dict, src: Path, offset: float, segments: list[dict], cdir: Path, clip_id: int,
               start: float, end: float, hook: str, peak: float | None = None) -> Path:
    words = transcribe.words_in(segments, start, end)
    ass = build_ass(words, start, end, hook, cfg, cdir / "subs.ass")
    out = render.render_clip(src, start - offset, end - offset, ass, cdir / f"clip_{clip_id}.mp4", cfg)
    co = _cold_open(cfg, start, end, peak)
    if co:
        a, b = co
        tass = build_ass(transcribe.words_in(segments, a, b), a, b, hook, cfg, cdir / "teaser.ass")
        teaser = render.render_clip(src, a - offset, b - offset, tass, cdir / "teaser.mp4", cfg)
        body = out.with_name("body.mp4")
        out.replace(body)
        render.concat([teaser, body], out)
        teaser.unlink(missing_ok=True)
        body.unlink(missing_ok=True)
    render.thumbnail(out)
    return out


def _judge(cfg: dict, chosen: list[dict], meta: dict, n: int, stage) -> list[dict]:
    """Rank candidate moments and write hooks: with local AI if available, else templates."""
    model = hooks.ollama_model(cfg) if cfg.get("ai", {}).get("enabled", True) else None
    lang = cfg["transcribe"].get("language") or meta.get("lang") or "id"
    top = max(c["score"] for c in chosen) or 1.0
    for i, c in enumerate(chosen, 1):
        c["hook"] = hooks.template_hook(c["transcript"], meta["uploader"], lang)
        c["title"] = ""
        c["final"] = c["score"] / top * 10
        if model:
            stage(f"AI lokal menilai momen {i}/{len(chosen)}")
            r = hooks.ai_judge(cfg, model, meta["uploader"], meta["title"], c["transcript"], lang,
                              (cfg.get("style") or {}).get("hook_examples"))
            if r:
                c["final"] = 0.4 * c["final"] + 0.6 * r["score"] * 1.0
                c["hook"] = r["hook"] or c["hook"]
                c["title"] = r["title"]
    chosen.sort(key=lambda c: -c["final"])
    best = chosen[:n]
    for c in best:
        c["score"] = round(c["final"], 2)
    return best


def process_job(job_id: int, log=print) -> None:
    def stage(s):
        proc.check(job_id)  # stops the job here when the user pressed "Batalkan"
        log(f"[job {job_id}] {s}")
        db.update_job(job_id, stage=s)

    proc.clear(job_id)
    db.update_job(job_id, status="running", error="", stage="Mulai")
    try:
        job = db.get_job(job_id)
        opts = json.loads(job["options"] or "{}")
        cfg = _apply_options(load(), job)
        jd = job_dir(cfg, job_id)

        stage("Ambil info video")
        meta = source.get_meta(job["source"], jd)
        # which campaign is this for? chosen by the user, or found from the campaign's sources/channels
        camp = campaigns.get(int(job.get("campaign_id") or 0)) if job.get("campaign_id") else None
        if not camp:
            camp = campaigns.match(meta["uploader"], meta["channel_url"], job["source"])
            if camp:
                db.update_job(job_id, campaign_id=camp["id"])
                cfg = _apply_options(load(), db.get_job(job_id))
        rng = None
        if camp:
            rng = tuple(opts["range"]) if opts.get("range") else campaigns.range_for(camp, job["source"])
            camp_name = camp["name"]
        else:
            old = match_campaign(cfg, meta["uploader"], meta["channel_url"])
            if old:
                for k in ("min_seconds", "max_seconds"):
                    if k in old:
                        cfg["clip"][k] = old[k]
                c = cfg["clip"]
                c["target_seconds"] = min(max(c["target_seconds"], c["min_seconds"]), c["max_seconds"])
                camp_name = old["name"]
            else:
                from .autopilot import allowed_name
                name = allowed_name(meta["uploader"], meta["channel_url"])
                camp_name = f"Diizinkan: {name}" if name else ""
        long_mode = _is_long(cfg, meta)
        _set_credit(cfg, meta)
        db.update_job(job_id, title=meta["title"], uploader=meta["uploader"], duration=meta["duration"],
                      mode="sections" if long_mode else "full", campaign=camp_name)

        if long_mode:
            # long VOD: audio only (fast), video parts are fetched later per clip
            audio_src = source.download_audio(meta, jd, stage)
        else:
            audio_src = source.download_full(meta, jd, cfg["general"]["max_download_height"], stage)
        if not meta["duration"]:
            meta["duration"] = source.probe_duration(audio_src)
            source.save_meta(jd, meta)

        stage("Ubah audio untuk analisis")
        wav = source.extract_audio(audio_src, jd)
        stage("Analisis volume + grafik 'Most replayed'")
        loud = highlights.loudness_per_second(wav)
        T = len(loud)
        heat = highlights.heatmap_per_second(meta.get("heatmap", []), T)
        score = _limit_to_range(highlights.base_score(cfg, loud, heat), rng)

        n = int(cfg["general"]["clips_per_video"])
        if rng and rng[1] - rng[0] <= cfg["transcribe"]["full_transcribe_max_minutes"] * 60:
            ranges = [(float(rng[0]), float(min(rng[1], meta["duration"])))]
        elif meta["duration"] <= cfg["transcribe"]["full_transcribe_max_minutes"] * 60:
            ranges = [(0.0, float(meta["duration"]))]
        else:
            ranges = highlights.candidate_ranges(score, int(n * cfg["transcribe"]["candidates_per_clip"]))
        stage(f"Transkrip {len(ranges)} bagian")
        segments = transcribe.transcribe_ranges(wav, ranges, cfg, jd / "transcript.json", stage)
        meta["lang"] = transcribe.detected_language(jd / "transcript.json")
        score = _limit_to_range(score + highlights.transcript_score(cfg, segments, T), rng)
        np.save(jd / "score.npy", score)

        stage("Pilih momen terbaik")
        chosen = highlights.choose_clips(cfg, score, segments, meta["duration"], n=n * 2, bounds=rng)
        if not chosen:
            raise RuntimeError("Tidak ada momen yang cocok ditemukan.")
        chosen = _judge(cfg, chosen, meta, n, stage)

        db.ex("DELETE FROM clips WHERE job_id=?", (job_id,))  # a retry starts clean
        for i, c in enumerate(chosen, 1):
            label = f"Klip {i}/{len(chosen)}"
            clip_id = db.add_clip(job_id, start=c["start"], end=c["end"], score=c["score"],
                                  hook=c["hook"], title=c.get("title", ""), transcript=c["transcript"],
                                  peak=c.get("peak", -1), status="rendering")
            cdir = jd / "clips" / str(clip_id)
            cdir.mkdir(parents=True, exist_ok=True)
            src, off = _clip_source(cfg, meta, jd, cdir, c["start"], c["end"], None,
                                    lambda m: stage(f"{label}: {m}"))
            stage(f"{label}: render 9:16 + subtitle")
            out = render_one(cfg, src, off, segments, cdir, clip_id, c["start"], c["end"], c["hook"], c.get("peak"))
            db.update_clip(clip_id, path=str(out), src_path=str(src), src_offset=off, status="new")
        db.update_job(job_id, status="done", stage="Selesai")
    except proc.Cancelled:
        db.ex("DELETE FROM clips WHERE job_id=? AND status='rendering'", (job_id,))
        db.update_job(job_id, status="cancelled", stage="Dibatalkan")
    except Exception as e:  # noqa: BLE001
        if proc.is_cancelled(job_id):
            db.ex("DELETE FROM clips WHERE job_id=? AND status='rendering'", (job_id,))
            db.update_job(job_id, status="cancelled", stage="Dibatalkan")
            return
        traceback.print_exc()
        db.update_job(job_id, status="error", error=f"{type(e).__name__}: {e}")


def rerender(clip_id: int, start: float, end: float, hook: str) -> None:
    clip = db.get_clip(clip_id)
    job = db.get_job(clip["job_id"])
    cfg = _apply_options(load(), job)
    jd = job_dir(cfg, job["id"])
    meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
    _set_credit(cfg, meta)
    start, end = max(0.0, start), min(end, meta["duration"] or end)
    wav = jd / "audio.wav"
    # make sure the new range has a transcript (already-transcribed ranges are reused)
    segments = transcribe.transcribe_ranges(wav, [(max(0.0, start - 2), min(meta["duration"], end + 2))],
                                            cfg, jd / "transcript.json")
    cdir = jd / "clips" / str(clip_id)
    src, off = _clip_source(cfg, meta, jd, cdir, start, end, clip, lambda m: None)
    words = transcribe.words_in(segments, start, end)
    transcript = " ".join(w["word"].strip() for w in words)
    peak = clip.get("peak")
    peak = peak if peak is not None and start <= peak <= end else None
    out = render_one(cfg, src, off, segments, cdir, clip_id, start, end, hook, peak)
    db.update_clip(clip_id, start=start, end=end, hook=hook, transcript=transcript,
                   path=str(out), src_path=str(src), src_offset=off, status="new")


class Worker:
    """Runs one job at a time in the background."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.current: int | None = None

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
                    job = db.get_job(arg)
                    if not job or job["status"] != "queued":
                        continue  # deleted or cancelled while waiting
                    self.current = arg
                    process_job(arg)
                else:
                    rerender(*arg)
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                if kind == "rerender":
                    db.update_clip(arg[0], status="new")
                else:
                    db.update_job(arg, status="error", error=f"{type(e).__name__}: {e}")
            finally:
                self.current = None
