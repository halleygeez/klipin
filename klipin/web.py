"""Web dashboard: paste a link, watch progress, review and download clips."""
from __future__ import annotations

import os
import threading
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import db, proc, updater
from .config import load
from .pipeline import Worker
from .transcribe import has_cuda

HERE = Path(__file__).resolve().parent
cfg = load()
db.init(cfg["general"]["data_dir"])
worker = Worker()
worker.start()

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
    })


@app.post("/jobs")
def create_job(source: str = Form(...), clips: int = Form(6), layout: str = Form("blur")):
    job_id = db.add_job(source.strip(), {"clips": clips, "layout": layout})
    worker.submit_job(job_id)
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
def edit_clip(clip_id: int, start: float = Form(...), end: float = Form(...), hook: str = Form("")):
    clip = db.get_clip(clip_id)
    if not clip or end <= start:
        raise HTTPException(400)
    db.update_clip(clip_id, status="rendering")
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
