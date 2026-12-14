"""Check for and install a newer Klipin from GitHub, from inside the dashboard."""
from __future__ import annotations

import io
import os
import shutil
import ssl
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from .config import HOME, ROOT

REPO = "halleygeez/klipin"
BRANCH = "main"
KEEP = {"config.toml", "data", "tools", ".venv", "venv", ".git"}


def _ctx() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        return ssl.create_default_context()


def _get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "klipin-updater"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
        return r.read()


def local_version() -> str:
    f = ROOT / "VERSION"
    return f.read_text().strip() if f.exists() else "?"


def remote_version() -> tuple[str | None, str]:
    """(version, error message)."""
    try:
        return _get(f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/VERSION", 10).decode().strip(), ""
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None, "Repo GitHub masih private, jadi Klipin tidak bisa cek update sendiri."
        return None, f"GitHub error {e.code}"
    except Exception as e:  # noqa: BLE001
        return None, f"Tidak bisa terhubung ke GitHub ({e})"


def _newer(a: str, b: str) -> bool:
    def t(v):
        return tuple(int(x) for x in v.split(".") if x.isdigit())
    try:
        return t(a) > t(b)
    except ValueError:
        return a != b


def update_available() -> tuple[bool, str | None, str]:
    rv, err = remote_version()
    return (rv is not None and _newer(rv, local_version())), rv, err


def apply_update() -> None:
    """Download the latest code and copy it over this folder (keeps config, data and tools)."""
    data = _get(f"https://codeload.github.com/{REPO}/zip/refs/heads/{BRANCH}", 120)
    old_req = (ROOT / "requirements.txt").read_bytes() if (ROOT / "requirements.txt").exists() else b""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        top = z.namelist()[0].split("/")[0]
        for info in z.infolist():
            rel = info.filename[len(top) + 1:]
            if not rel or rel.split("/")[0] in KEEP:
                continue
            dest = ROOT / rel
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            mode = (info.external_attr >> 16) & 0o777
            if mode:
                os.chmod(dest, mode)
    if (ROOT / "requirements.txt").read_bytes() != old_req:
        uv = HOME / "tools" / "bin" / "uv"
        cmd = ([str(uv), "pip", "install", "--python", sys.executable, "-q", "-r", "requirements.txt"]
               if uv.exists() else [sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"])
        subprocess.run(cmd, cwd=ROOT, check=True)


def restart() -> None:
    os.chdir(ROOT)
    os.execv(sys.executable, [sys.executable, "-m", "klipin", "web", "--no-browser"])
