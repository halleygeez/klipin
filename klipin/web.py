"""Web dashboard: paste a link, watch progress, review and download clips."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import db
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
    return templates.TemplateResponse(request, "job.html", {"job": job, "clips": clips, "busy": busy})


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
