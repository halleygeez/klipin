"""Web dashboard: paste a link, watch progress, review and download clips."""
from __future__ import annotations

import os
import threading
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import autopilot, campaigns, db, hooks, posting, proc, research, updater
from .config import load
from .pipeline import Worker
from .transcribe import has_cuda

HERE = Path(__file__).resolve().parent
cfg = load()
db.init(cfg["general"]["data_dir"])
worker = Worker()
worker.start()
autopilot.start(worker.submit_job)

app = FastAPI(title="Klipin")
templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.globals["version"] = updater.local_version()


def _later(fn, delay: float = 0.8):
    threading.Timer(delay, fn).start()


def _message(request: Request, title: str, body: str, back: bool = True):
    return templates.TemplateResponse(request, "message.html", {"title": title, "body": body, "back": back})


@app.post("/shutdown")
def shutdown(request: Request):
    def stop():
        proc.kill_all()
        os._exit(0)
    _later(stop)
    return _message(request, "Klipin sudah berhenti",
                    "Jendela ini boleh ditutup. Untuk membuka lagi, klik dua kali ikon <b>Klipin</b> di Desktop.",
                    back=False)


@app.post("/job/{job_id}/cancel")
def cancel_job(job_id: int):
    job = db.get_job(job_id)
    if job and job["status"] == "queued":
        db.update_job(job_id, status="cancelled", stage="Dibatalkan")
    elif job and job["status"] == "running":
        db.update_job(job_id, stage="Membatalkan...")
        proc.request_cancel(job_id)
    return RedirectResponse(f"/job/{job_id}", status_code=303)


@app.get("/update")
def update_page(request: Request):
    avail, remote, err = updater.update_available()
    return templates.TemplateResponse(request, "update.html", {
        "local": updater.local_version(), "remote": remote, "avail": avail, "err": err,
    })


@app.post("/update")
def do_update(request: Request):
    if worker.current is not None:
        return _message(request, "Tunggu dulu", "Masih ada video yang sedang diproses. Update setelah selesai, atau batalkan dulu.")
    try:
        updater.apply_update()
    except Exception as e:  # noqa: BLE001
        return _message(request, "Update gagal", f"{type(e).__name__}: {e}")
    _later(updater.restart, 1.0)
    return HTMLResponse("""<meta http-equiv="refresh" content="6;url=/"><body style="font:16px system-ui;background:#0f1115;color:#e8eaf0;padding:40px">
      <h2>Update terpasang</h2><p>Klipin sedang dimulai ulang, halaman ini kembali sendiri dalam beberapa detik...</p></body>""")


@app.get("/")
def index(request: Request):
    jobs = db.q("SELECT * FROM jobs ORDER BY id DESC LIMIT 50")
    for j in jobs:
        j["n_clips"] = db.q("SELECT COUNT(*) n FROM clips WHERE job_id=?", (j["id"],))[0]["n"]
    running = any(j["status"] in ("queued", "running") for j in jobs)
    return templates.TemplateResponse(request, "index.html", {
        "jobs": jobs, "running": running, "cuda": has_cuda(), "cfg": load(),
        "ai_model": hooks.ollama_model(load()), "camps": campaigns.all(active_only=True),
        "clip_style": db.get_setting("clip_style", "tiktok"),
    })


@app.post("/style")
def set_style(style: str = Form(...)):
    if style in ("tiktok", "headline"):
        db.set_setting("clip_style", style)
    return RedirectResponse("/", status_code=303)


def _new_job(source: str, clips: int, layout: str, campaign_id: int = 0, rng=None) -> int:
    opts = {"clips": clips}
    if layout in ("blur", "crop", "split", "fit"):
        opts["layout"] = layout
    if rng:
        opts["range"] = list(rng)
    job_id = db.add_job(source.strip(), opts)
    if campaign_id:
        camp = campaigns.get(campaign_id)
        db.update_job(job_id, campaign_id=campaign_id, campaign=camp["name"] if camp else "")
    worker.submit_job(job_id)
    return job_id


@app.post("/jobs")
def create_job(source: str = Form(...), clips: int = Form(6), layout: str = Form(""),
               campaign_id: int = Form(0)):
    camp = campaigns.get(campaign_id) if campaign_id else None
    rng = campaigns.range_for(camp, source.strip()) if camp else None
    job_id = _new_job(source, clips, layout, campaign_id, rng)
    return RedirectResponse(f"/job/{job_id}", status_code=303)


@app.get("/job/{job_id}")
def job_page(request: Request, job_id: int):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404)
    clips = db.q("SELECT * FROM clips WHERE job_id=? ORDER BY score DESC", (job_id,))
    busy = job["status"] in ("queued", "running") or any(c["status"] == "rendering" for c in clips)
    ahead = 0
    if job["status"] == "queued":
        ahead = db.q("SELECT COUNT(*) n FROM jobs WHERE status IN ('queued','running') AND id<?",
                     (job_id,))[0]["n"]
    return templates.TemplateResponse(request, "job.html", {
        "job": job, "clips": clips, "busy": busy, "ahead": ahead, "hours": (job.get("duration") or 0) / 3600,
    })


@app.post("/job/{job_id}/delete")
def delete_job(job_id: int):
    job = db.get_job(job_id)
    if job and job["status"] != "running":
        db.ex("DELETE FROM clips WHERE job_id=?", (job_id,))
        db.ex("DELETE FROM jobs WHERE id=?", (job_id,))
    return RedirectResponse("/", status_code=303)


@app.post("/job/{job_id}/retry")
def retry(job_id: int):
    db.update_job(job_id, status="queued", error="")
    worker.submit_job(job_id)
    return RedirectResponse(f"/job/{job_id}", status_code=303)


@app.post("/clip/{clip_id}/status")
def set_status(clip_id: int, status: str = Form(...)):
    clip = db.get_clip(clip_id)
    if not clip or status not in ("new", "approved", "rejected"):
        raise HTTPException(400)
    db.update_clip(clip_id, status=status)
    return RedirectResponse(f"/job/{clip['job_id']}#clip{clip_id}", status_code=303)


@app.post("/clip/{clip_id}/edit")
def edit_clip(clip_id: int, start: float = Form(...), end: float = Form(...), hook: str = Form(""),
              title: str = Form("")):
    clip = db.get_clip(clip_id)
    if not clip or end <= start:
        raise HTTPException(400)
    db.update_clip(clip_id, status="rendering", title=title.strip())
    worker.submit_rerender(clip_id, start, end, hook)
    return RedirectResponse(f"/job/{clip['job_id']}#clip{clip_id}", status_code=303)


def _clip_file(clip_id: int, suffix: str) -> Path:
    clip = db.get_clip(clip_id)
    if not clip or not clip["path"]:
        raise HTTPException(404)
    p = Path(clip["path"]).with_suffix(suffix)
    if not p.exists():
        raise HTTPException(404)
    return p


@app.get("/clip/{clip_id}/video")
def clip_video(clip_id: int):
    return FileResponse(_clip_file(clip_id, ".mp4"), media_type="video/mp4")


@app.get("/clip/{clip_id}/thumb")
def clip_thumb(clip_id: int):
    return FileResponse(_clip_file(clip_id, ".jpg"), media_type="image/jpeg")


@app.get("/clip/{clip_id}/download")
def clip_download(clip_id: int):
    p = _clip_file(clip_id, ".mp4")
    return FileResponse(p, media_type="video/mp4", filename=p.name)


# ---------- Autopilot ----------

def _lines(text: str) -> list[str]:
    return [x.strip() for x in text.splitlines() if x.strip()]


@app.get("/autopilot")
def autopilot_page(request: Request):
    s = autopilot.settings()
    found = db.q("SELECT * FROM found ORDER BY found_at DESC, score DESC LIMIT 60")
    searching = autopilot._lock.locked() or (s["enabled"] and not s["last_run"])
    return templates.TemplateResponse(request, "autopilot.html", {
        "s": s, "found": found, "now": __import__("time").time(), "searching": searching})


@app.post("/autopilot")
def autopilot_save(enabled: str = Form(""), interval_hours: float = Form(3), max_videos_per_day: int = Form(4),
                   clips_per_video: int = Form(3), max_age_days: float = Form(3), min_views: int = Form(5000),
                   min_minutes: float = Form(3), max_hours: float = Form(8), only_allowed: str = Form(""),
                   layout: str = Form(""), watch: str = Form(""), allowed: str = Form("")):
    s = autopilot.settings()
    was_on = s["enabled"]
    s.update(enabled=bool(enabled), interval_hours=max(0.5, interval_hours),
             max_videos_per_day=max(0, max_videos_per_day), clips_per_video=max(1, min(10, clips_per_video)),
             max_age_days=max_age_days, min_views=max(0, min_views), min_minutes=min_minutes, max_hours=max_hours,
             only_allowed=bool(only_allowed), layout=layout if layout in ("blur", "crop", "split", "fit") else "", layout_v2=True,
             watch=_lines(watch), allowed=_lines(allowed))
    if s["enabled"] and not was_on:
        s["last_run"] = 0  # run right away when switched on
    autopilot.save(s)
    return RedirectResponse("/autopilot", status_code=303)


@app.post("/autopilot/run")
def autopilot_run():
    threading.Thread(target=autopilot.run_now, daemon=True).start()
    return RedirectResponse("/autopilot", status_code=303)


# ---------- Campaign ----------

@app.get("/campaigns")
def campaigns_page(request: Request):
    camps = campaigns.all()
    for c in camps:
        c["n_jobs"] = db.q("SELECT COUNT(*) n FROM jobs WHERE campaign_id=?", (c["id"],))[0]["n"]
        c["n_clips"] = db.q("SELECT COUNT(*) n FROM clips JOIN jobs ON jobs.id=clips.job_id "
                            "WHERE jobs.campaign_id=? AND clips.status!='rejected'", (c["id"],))[0]["n"]
        c["src"] = campaigns.parse_sources(c["sources"])
    return templates.TemplateResponse(request, "campaigns.html", {"camps": camps, "presets": campaigns.PRESETS})


@app.get("/campaign/new")
def campaign_new(request: Request, preset: str = ""):
    c = dict(campaigns.PRESETS.get(preset) or {"post_to": "yt,tt,ig", "language": "id",
                                                "min_seconds": 15, "max_seconds": 60})
    c.setdefault("active", 1)
    return templates.TemplateResponse(request, "campaign_edit.html", {"c": c, "cid": 0})


@app.get("/campaign/{cid}")
def campaign_edit(request: Request, cid: int):
    c = campaigns.get(cid)
    if not c:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "campaign_edit.html", {"c": c, "cid": cid})


@app.post("/campaign/save")
async def campaign_save(request: Request):
    form = await request.form()
    data = {k: str(form.get(k, "")).strip() for k in campaigns.FIELDS}
    data["post_to"] = ",".join(p for p in ("yt", "tt", "ig") if form.get(f"pt_{p}"))
    data["active"] = 1 if form.get("active") else 0
    if not data["name"]:
        return _message(request, "Nama campaign kosong", "Isi nama campaign dulu.")
    cid = campaigns.save(data, int(form.get("cid") or 0) or None)
    return RedirectResponse(f"/campaigns#camp{cid}", status_code=303)


@app.post("/campaign/{cid}/delete")
def campaign_delete(cid: int):
    campaigns.delete(cid)
    return RedirectResponse("/campaigns", status_code=303)


@app.post("/campaign/{cid}/run")
def campaign_run(request: Request, cid: int, clips: int = Form(3), source: str = Form("")):
    camp = campaigns.get(cid)
    if not camp:
        raise HTTPException(404)
    srcs = campaigns.parse_sources(camp["sources"])
    if source.strip():
        srcs = [s for s in srcs if s["url"] == source.strip()] or [{"url": source.strip(), "range": None}]
    if not srcs:
        return _message(request, "Belum ada video sumber",
                        "Tambahkan link video sumber di campaign ini (tombol <b>Ubah</b>), lalu coba lagi.")
    last = 0
    for s_ in srcs:
        last = _new_job(s_["url"], clips, "", cid, s_["range"])
    return RedirectResponse(f"/job/{last}" if len(srcs) == 1 else "/", status_code=303)


# ---------- Riset Viral ----------

def _default_query(camp: dict | None) -> str:
    if not camp:
        return "GTA 6 funny moments"
    chans = campaigns.lines(camp["channels"])
    base = chans[0].lstrip("@") if chans else camp["name"].split("(")[0].strip()
    return base


@app.get("/riset")
def riset_page(request: Request, camp: int = 0):
    c = campaigns.get(camp) if camp else None
    key = research.key_for(camp or None)
    prof = db.get_setting("style:" + key)
    rows = db.q("SELECT * FROM viral WHERE profile=? ORDER BY per_day DESC LIMIT 30", (key,))
    st = research.status()
    return templates.TemplateResponse(request, "riset.html", {
        "camps": campaigns.all(active_only=True), "camp": c, "cid": camp, "prof": prof, "rows": rows,
        "st": st, "refresh": st.get("running"), "query": (prof or {}).get("query") or _default_query(c),
        "now": __import__("time").time()})


@app.post("/riset")
def riset_run(query: str = Form(...), campaign_id: int = Form(0)):
    threading.Thread(target=research.run, args=(query.strip(), campaign_id or None, load()), daemon=True).start()
    return RedirectResponse(f"/riset?camp={campaign_id}", status_code=303)


@app.post("/riset/clear")
def riset_clear(campaign_id: int = Form(0)):
    key = research.key_for(campaign_id or None)
    db.ex("DELETE FROM settings WHERE key=?", ("style:" + key,))
    db.ex("DELETE FROM viral WHERE profile=?", (key,))
    return RedirectResponse(f"/riset?camp={campaign_id}", status_code=303)


# ---------- Siap Posting ----------

@app.get("/posting")
def posting_page(request: Request, show: str = "todo"):
    rows = db.q("SELECT c.*, j.title AS job_title, j.uploader, j.source, j.campaign, j.campaign_id FROM clips c "
                "JOIN jobs j ON j.id=c.job_id WHERE c.status IN ('new','approved') AND c.path!='' "
                "ORDER BY c.status='approved' DESC, c.created DESC LIMIT 80")
    items, camp_cache = [], {}
    short = db.get_setting("clip_style", "tiktok") == "tiktok"
    for r in rows:
        cid = r.get("campaign_id") or 0
        if cid and cid not in camp_cache:
            camp_cache[cid] = campaigns.get(cid)
        camp = camp_cache.get(cid)
        plats = [p for p in posting.PLATFORMS if not camp or p in campaigns.platforms(camp)] or list(posting.PLATFORMS)
        done = set(filter(None, (r.get("posted") or "").split(",")))
        if show == "todo" and done >= set(plats):
            continue
        job = {"title": r["job_title"], "uploader": r["uploader"], "source": r["source"]}
        style = research.get_profile(cid or None)
        items.append({"c": r, "done": done, "t": posting.texts(r, job, camp, style, short), "camp": camp, "plats": plats})
    return templates.TemplateResponse(request, "posting.html", {
        "items": items, "platforms": posting.PLATFORMS, "pages": posting.UPLOAD_PAGES, "show": show})


@app.post("/clip/{clip_id}/posted")
def mark_posted(clip_id: int, platform: str = Form(...)):
    clip = db.get_clip(clip_id)
    if not clip or platform not in posting.PLATFORMS:
        raise HTTPException(400)
    done = set(filter(None, (clip.get("posted") or "").split(",")))
    done ^= {platform}  # toggle
    db.update_clip(clip_id, posted=",".join(sorted(done)))
    return RedirectResponse(f"/posting#clip{clip_id}", status_code=303)
