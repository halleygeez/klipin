"""Autopilot: find fresh, fast-growing videos on YouTube and turn them into clips automatically.

Watch list entries:
  * a search, e.g. "Windah Basudara GTA 6" or "GTA 6 funny moments"
  * a channel, e.g. "@WindahBasudara" or a channel URL
Every few hours Klipin looks for new videos, ranks them by views per hour since upload,
and queues the best ones (within the daily limit).
"""
from __future__ import annotations

import threading
import time
import traceback

from . import campaigns, db

DEFAULTS = {
    "enabled": False,
    "interval_hours": 3,
    "max_videos_per_day": 4,
    "clips_per_video": 3,
    "max_age_days": 3,
    "min_views": 5000,
    "min_minutes": 3,
    "max_hours": 8,
    "only_allowed": False,
    "layout": "",  # "" = follow the clip style chosen on the dashboard
    "watch": ["GTA 6 funny moments"],
    "allowed": [],
    "last_run": 0,
    "last_result": "",
}


def settings() -> dict:
    s = dict(DEFAULTS)
    s.update(db.get_setting("autopilot", {}) or {})
    if not s.get("layout_v2"):  # v0.8: layout now follows the clip style unless chosen again
        s["layout"], s["layout_v2"] = "", True
    return s


def save(s: dict) -> None:
    db.set_setting("autopilot", s)


def allowed_name(uploader: str, channel_url: str, s: dict | None = None) -> str:
    s = s or settings()
    hay = f"{uploader} {channel_url}".lower().replace(" ", "")
    for a in s["allowed"]:
        key = a.lower().strip("@/ ").replace(" ", "")
        if key and key in hay:
            return a
    return ""


def _source_url(entry: str, n: int) -> str:
    e = entry.strip()
    if e.startswith("http"):
        base = e.rstrip("/")
        return base if base.endswith(("/videos", "/streams")) else base + "/videos"
    if e.startswith("@"):
        return f"https://www.youtube.com/{e}/videos"
    from urllib.parse import quote_plus
    # YouTube search, filtered to videos uploaded this week (sp=EgQIAxAB)
    return f"https://www.youtube.com/results?search_query={quote_plus(e)}&sp=EgQIAxAB"


def _list(url: str, n: int) -> list[dict]:
    import yt_dlp

    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
            "playlistend": n, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return [e for e in (info.get("entries") or []) if e and e.get("id")]


def _details(video_id: str) -> dict:
    import yt_dlp

    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
        return ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)


def _today_count() -> int:
    start = time.time() - 24 * 3600
    return db.q("SELECT COUNT(*) n FROM found WHERE status='queued' AND found_at>=?", (start,))[0]["n"]


def run_once(log=print) -> str:
    """One discovery round. Returns a short summary for the dashboard."""
    from .config import load, match_campaign

    s = settings()
    cfg = load()
    budget = int(s["max_videos_per_day"]) - _today_count()
    if budget <= 0:
        return "Batas video per hari sudah tercapai."
    now = time.time()
    candidates, errors, listed = [], [], 0
    # channels listed in active campaigns are always watched too
    watch = list(s["watch"])
    for c in campaigns.all(active_only=True):
        for ch in campaigns.lines(c["channels"]):
            if ch not in watch:
                watch.append(ch)
    for entry in watch:
        if not entry.strip():
            continue
        try:
            try:
                items = _list(_source_url(entry, 15), 15)
            except Exception:  # noqa: BLE001
                if entry.strip().startswith(("http", "@")):
                    raise
                items = _list(f"ytsearch15:{entry.strip()}", 15)  # plain search as a fallback
        except Exception as e:  # noqa: BLE001
            log(f"[autopilot] gagal cari '{entry}': {e}")
            errors.append(f"gagal cari '{entry}': {str(e)[:200]}")
            continue
        listed += len(items)
        for it in items:
            vid = it["id"]
            if db.q("SELECT 1 FROM found WHERE video_id=?", (vid,)):
                continue
            dur = float(it.get("duration") or 0)
            if it.get("live_status") in ("is_live", "is_upcoming"):
                continue
            if dur and (dur < s["min_minutes"] * 60 or dur > s["max_hours"] * 3600):
                continue
            candidates.append((entry, vid))

    picked, checked = [], 0
    for entry, vid in candidates:
        if checked >= 25:
            break
        checked += 1
        try:
            d = _details(vid)
        except Exception as e:  # noqa: BLE001
            log(f"[autopilot] skip {vid}: {e}")
            if len(errors) < 3:
                errors.append(f"gagal buka video {vid}: {str(e)[:200]}")
            continue
        up = float(d.get("timestamp") or 0)
        if not up and d.get("upload_date"):
            up = time.mktime(time.strptime(d["upload_date"], "%Y%m%d"))
        views = int(d.get("view_count") or 0)
        dur = float(d.get("duration") or 0)
        age_h = max(1.0, (now - up) / 3600) if up else 9999
        uploader = d.get("uploader") or d.get("channel") or ""
        ch_url = d.get("channel_url") or ""
        row = dict(video_id=vid, url=d.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}",
                   title=d.get("title") or "", channel=uploader, channel_url=ch_url, views=views,
                   duration=dur, uploaded=up, score=views / age_h, source=entry, found_at=now)
        reason = ""
        if d.get("is_live") or d.get("live_status") in ("is_live", "is_upcoming"):
            reason = "masih live"
        elif age_h > s["max_age_days"] * 24:
            reason = f"terlalu lama ({age_h / 24:.0f} hari)"
        elif views < s["min_views"]:
            reason = f"views masih sedikit ({views:,})"
        elif dur and (dur < s["min_minutes"] * 60 or dur > s["max_hours"] * 3600):
            reason = "durasi tidak cocok"
        elif s["only_allowed"] and not (allowed_name(uploader, ch_url, s) or match_campaign(cfg, uploader, ch_url)
                                        or campaigns.match(uploader, ch_url, row["url"])):
            reason = "bukan kreator campaign / daftar izin"
        row["status"], row["reason"] = ("skipped", reason) if reason else ("candidate", "")
        keys = ", ".join(row)
        db.ex(f"INSERT OR REPLACE INTO found ({keys}) VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))
        if not reason:
            picked.append(row)

    picked.sort(key=lambda r: -r["score"])
    queued = 0
    for r in picked:
        if queued < budget:
            camp = campaigns.match(r["channel"], r["channel_url"], r["url"])
            opts = {"clips": s["clips_per_video"], "auto": True}
            if s["layout"] and not (camp and camp["layout"]):
                opts["layout"] = s["layout"]
            job_id = db.add_job(r["url"], opts)
            if camp:
                db.update_job(job_id, campaign_id=camp["id"], campaign=camp["name"])
            db.ex("UPDATE found SET status='queued', job_id=? WHERE video_id=?", (job_id, r["video_id"]))
            if _on_new_job:
                _on_new_job(job_id)
            queued += 1
        else:
            db.ex("UPDATE found SET status='skipped', reason='batas harian' WHERE video_id=?", (r["video_id"],))
    msg = f"Hasil pencarian {listed} video, {checked} dicek, {queued} masuk antrean."
    if errors:
        msg += " Masalah: " + " | ".join(errors)
    return msg


_on_new_job = None
_lock = threading.Lock()


def run_now(log=print) -> None:
    if not _lock.acquire(blocking=False):
        return
    try:
        s = settings()
        try:
            msg = run_once(log)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            msg = f"Error: {e}"
        s = settings()
        s["last_run"], s["last_result"] = time.time(), msg
        save(s)
        log(f"[autopilot] {msg}")
    finally:
        _lock.release()


def start(on_new_job) -> None:
    """Background loop: runs a discovery round whenever the interval has passed and autopilot is ON."""
    global _on_new_job
    _on_new_job = on_new_job

    def loop():
        while True:
            try:
                s = settings()
                if s["enabled"] and time.time() - s["last_run"] >= float(s["interval_hours"]) * 3600:
                    run_now()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(60)

    threading.Thread(target=loop, daemon=True).start()
