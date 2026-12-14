"""Viral style research: find Shorts that are blowing up in a niche, and learn their style.

For a search (e.g. "Windah GTA 6" or "Jynxzi") Klipin looks at short videos uploaded this month,
ranks them by views per day, and measures what the winners have in common:
  * length (median, typical range) -> how long our clips should be
  * hook/title pattern: ALL CAPS?, how many words, numbers ("TOP 5"), the creator's name, common words
  * hashtags that the winners use
The result is a "style profile". It is saved per campaign (or as the general style) and used
automatically when clipping: clip length, example hooks for the local AI, and extra hashtags.
Runs fully on this computer (yt-dlp + optional Ollama); no paid service needed.
"""
from __future__ import annotations

import re
import statistics
import threading
import time
import traceback
from collections import Counter
from urllib.parse import quote_plus

from . import db

# YouTube search filters: uploaded this month + under 4 minutes / sort by views + under 4 minutes
SP_MONTH_SHORT = "EgQIBBgB"
SP_VIEWS_SHORT = "CAMSAhgB"

STOP = set("""yang dan di ke ini itu aja ada dari untuk dengan lagi pas jadi kok sih nih tuh deh ya gue lu kamu aku
dia mereka the a an of to in on for and is are be with this that it my your his her at by from or
shorts short viral fyp video full part""".split())

_lock = threading.Lock()
_status: dict = {"running": False, "msg": ""}


def key_for(campaign_id: int | None) -> str:
    return f"camp{campaign_id}" if campaign_id else "global"


def get_profile(campaign_id: int | None = None) -> dict | None:
    """Style for this campaign, falling back to the general style."""
    if campaign_id:
        p = db.get_setting("style:" + key_for(campaign_id))
        if p:
            return p
    return db.get_setting("style:global")


def status() -> dict:
    return dict(_status)


# ---------- collecting ----------

def _search(query: str, sp: str, n: int) -> list[dict]:
    from .autopilot import _list
    return _list(f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp={sp}", n)


def _details(video_id: str) -> dict:
    from .autopilot import _details as d
    return d(video_id)


def collect(query: str, n_detail: int = 12, report=lambda m: None) -> list[dict]:
    seen, items = set(), []
    for sp in (SP_MONTH_SHORT, SP_VIEWS_SHORT):
        try:
            for e in _search(query, sp, 30):
                if e["id"] in seen:
                    continue
                dur = float(e.get("duration") or 0)
                if dur and dur > 180:
                    continue
                seen.add(e["id"])
                items.append(e)
        except Exception as ex:  # noqa: BLE001
            report(f"pencarian gagal: {str(ex)[:150]}")
    items.sort(key=lambda e: -(e.get("view_count") or 0))
    now = time.time()
    out = []
    for i, e in enumerate(items[:n_detail * 2], 1):
        if len(out) >= n_detail:
            break
        report(f"Analisis video {len(out) + 1}/{n_detail}")
        try:
            d = _details(e["id"])
        except Exception:  # noqa: BLE001
            continue
        dur = float(d.get("duration") or 0)
        if not dur or dur > 180:
            continue
        up = float(d.get("timestamp") or 0)
        if not up and d.get("upload_date"):
            up = time.mktime(time.strptime(d["upload_date"], "%Y%m%d"))
        views = int(d.get("view_count") or 0)
        age_d = max(1.0, (now - up) / 86400) if up else 365.0
        out.append({
            "video_id": e["id"], "url": d.get("webpage_url") or f"https://www.youtube.com/shorts/{e['id']}",
            "title": d.get("title") or "", "channel": d.get("uploader") or d.get("channel") or "",
            "views": views, "duration": dur, "uploaded": up, "per_day": views / age_d,
            "tags": " ".join(_hashtags(d)),
        })
    out.sort(key=lambda r: -r["per_day"])
    return out


def _hashtags(d: dict) -> list[str]:
    text = f"{d.get('title', '')} {d.get('description', '')}"
    tags = re.findall(r"#(\w+)", text)
    tags += [t.replace(" ", "") for t in (d.get("tags") or [])[:10]]
    return ["#" + t.lower() for t in tags if 2 < len(t) < 30]


# ---------- analysing ----------

def _clean_title(t: str) -> str:
    t = re.sub(r"#\w+", "", t)
    t = re.sub(r"\s+", " ", t).strip(" -|•·")
    return t


def _words(t: str) -> list[str]:
    return [w for w in re.findall(r"[a-zA-Z0-9']+", t.lower())]


def analyse(rows: list[dict], query: str) -> dict:
    if not rows:
        return {}
    top = rows[: max(5, len(rows) * 2 // 3)]  # the better-performing part
    durs = sorted(r["duration"] for r in top)
    q = statistics.quantiles(durs, n=4) if len(durs) >= 4 else [durs[0], statistics.median(durs), durs[-1]]
    titles = [_clean_title(r["title"]) for r in top if _clean_title(r["title"])]
    letters = "".join(ch for t in titles for ch in t if ch.isalpha())
    caps = sum(ch.isupper() for ch in letters) / max(1, len(letters))
    wc = [len(t.split()) for t in titles] or [6]
    words = Counter(w for t in titles for w in set(_words(t)) if w not in STOP and len(w) > 2)
    tags = Counter(t for r in top for t in set(r["tags"].split()) if t not in ("#shorts", "#short", "#fyp", "#viral"))
    numbers = sum(bool(re.search(r"\d", t)) for t in titles) / max(1, len(titles))
    hooks: list[str] = []
    for t in titles:
        h = " ".join(t.split()[:8])
        h = h.upper() if caps > 0.5 else h
        if h.lower() not in [x.lower() for x in hooks]:
            hooks.append(h)
        if len(hooks) >= 8:
            break
    return {
        "query": query, "made": time.time(), "n": len(rows),
        "median_seconds": round(statistics.median(durs), 1),
        "p25_seconds": round(q[0], 1), "p75_seconds": round(q[-1], 1),
        "caps_ratio": round(caps, 2), "title_words": round(statistics.median(wc), 1),
        "numbers_ratio": round(numbers, 2),
        "common_words": [w for w, _ in words.most_common(12)],
        "hashtags": [t for t, c in tags.most_common(8) if c >= 2][:6],
        "hook_examples": hooks,
        "summary": "",
    }


def ai_summary(cfg: dict, prof: dict) -> str:
    """Optional: let the local AI describe the hook formula in one short paragraph."""
    from . import hooks
    model = hooks.ollama_model(cfg) if cfg.get("ai", {}).get("enabled", True) else None
    if not model or not prof.get("hook_examples"):
        return ""
    prompt = ("Ini judul/hook Shorts yang paling cepat viral untuk topik \"" + prof["query"] + "\":\n- "
              + "\n- ".join(prof["hook_examples"]) +
              "\n\nJelaskan rumus hook-nya dalam maksimal 3 kalimat bahasa Indonesia yang sederhana "
              "(pola kata, panjang, gaya). Jawab HANYA JSON: {\"rumus\": \"...\"}")
    try:
        import json
        res = hooks._post("/api/generate", {"model": model, "stream": False, "format": "json", "prompt": prompt,
                                            "options": {"temperature": 0.4, "num_predict": 160}}, timeout=180)
        return str(json.loads(res.get("response", "{}")).get("rumus", ""))[:500]
    except Exception:  # noqa: BLE001
        return ""


def run(query: str, campaign_id: int | None, cfg: dict) -> None:
    """Background job: collect, analyse, save the profile."""
    if not _lock.acquire(blocking=False):
        return
    key = key_for(campaign_id)
    try:
        _status.update(running=True, msg="Mencari Shorts viral...", key=key)
        rows = collect(query, report=lambda m: _status.update(msg=m))
        if not rows:
            _status.update(msg="Tidak menemukan Shorts untuk kata kunci ini. Coba kata kunci lain.")
            return
        db.ex("DELETE FROM viral WHERE profile=?", (key,))
        now = time.time()
        for r in rows:
            db.ex("INSERT OR REPLACE INTO viral (video_id, profile, url, title, channel, views, duration, uploaded, "
                  "per_day, tags, found_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (r["video_id"], key, r["url"], r["title"], r["channel"], r["views"], r["duration"],
                   r["uploaded"], r["per_day"], r["tags"], now))
        prof = analyse(rows, query)
        _status.update(msg="AI lokal merangkum rumus hook...")
        prof["summary"] = ai_summary(cfg, prof)
        db.set_setting("style:" + key, prof)
        _status.update(msg=f"Selesai: {len(rows)} Shorts dianalisis.")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        _status.update(msg=f"Error: {e}")
    finally:
        _status["running"] = False
        _lock.release()


# ---------- applying to clips ----------

def apply_to_cfg(cfg: dict, prof: dict | None) -> dict:
    """Clip length follows what works in the niche (inside the campaign's own limits)."""
    if not prof or not prof.get("median_seconds"):
        return cfg
    c = cfg["clip"]
    lo, hi = c["min_seconds"], c["max_seconds"]
    target = min(max(prof["median_seconds"], lo), hi)
    c["target_seconds"] = target
    c["max_seconds"] = min(hi, max(lo + 5, prof.get("p75_seconds", target) + 5, target))
    tail = c.get("tail_seconds", 6)
    c["lead_in_seconds"] = max(6.0, min(20.0, target - tail))
    cfg["style"] = prof
    return cfg
