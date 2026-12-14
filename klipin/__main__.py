"""Command line:
  python -m klipin web                 -> start dashboard at http://127.0.0.1:8000
  python -m klipin run <link|file>     -> make clips without the dashboard
"""
from __future__ import annotations

import argparse
import sys


def main() -> None:
    ap = argparse.ArgumentParser(prog="klipin")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("web", help="start the web dashboard")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8000)
    w.add_argument("--no-browser", action="store_true", help="(reserved) do not open a browser")
    r = sub.add_parser("run", help="process one video from the terminal")
    r.add_argument("source")
    r.add_argument("--clips", type=int, default=0)
    r.add_argument("--layout", choices=["blur", "crop", "split"], default="")
    a = ap.parse_args()

    if a.cmd == "web":
        import uvicorn
        uvicorn.run("klipin.web:app", host=a.host, port=a.port)
        return

    from . import db
    from .config import load
    from .pipeline import job_dir, process_job

    cfg = load()
    db.init(cfg["general"]["data_dir"])
    job_id = db.add_job(a.source, {"clips": a.clips, "layout": a.layout})
    process_job(job_id)
    job = db.get_job(job_id)
    if job["status"] == "error":
        print("Gagal:", job["error"])
        sys.exit(1)
    for c in db.q("SELECT * FROM clips WHERE job_id=? ORDER BY score DESC", (job_id,)):
        print(f"{c['score']:.2f}  {c['start']:.0f}-{c['end']:.0f}s  {c['path']}")
    print("Folder:", job_dir(cfg, job_id))


if __name__ == "__main__":
    main()
