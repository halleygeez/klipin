"""Run external programs (ffmpeg) so they can be stopped, and cancel running jobs."""
from __future__ import annotations

import subprocess
import threading

_lock = threading.Lock()
_procs: set[subprocess.Popen] = set()
_cancel: set[int] = set()


class Cancelled(Exception):
    pass


def run(cmd: list[str], cwd=None) -> None:
    p = subprocess.Popen(cmd, cwd=cwd, stderr=subprocess.PIPE, text=True)
    with _lock:
        _procs.add(p)
    try:
        _, err = p.communicate()
    finally:
        with _lock:
            _procs.discard(p)
    if p.returncode != 0:
        raise RuntimeError(f"{cmd[0]} gagal (kode {p.returncode}): {(err or '').strip()[-500:]}")


def kill_all() -> None:
    with _lock:
        for p in list(_procs):
            try:
                p.terminate()
            except Exception:  # noqa: BLE001
                pass


def request_cancel(job_id: int) -> None:
    _cancel.add(job_id)
    kill_all()


def check(job_id: int) -> None:
    if job_id in _cancel:
        raise Cancelled()


def clear(job_id: int) -> None:
    _cancel.discard(job_id)


def is_cancelled(job_id: int) -> bool:
    return job_id in _cancel
