"""Clipping campaigns: paid programs (Clippo, Content Rewards, Clipster, ...) that pay per views.

Each campaign has its own rules. Klipin stores them here and follows them when making clips:
  * only cut from the allowed source videos (optionally only a time range of a VOD)
  * clip length limits, layout and caption language
  * required hashtags / caption text are put first in the ready-to-post text
"""
from __future__ import annotations

import re
import time

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  site TEXT DEFAULT '',          -- Clippo, Content Rewards, ...
  url TEXT DEFAULT '',           -- campaign page (where you join + submit)
  rate TEXT DEFAULT '',          -- e.g. "Rp3.500 / 1rb views" or "$1 / 1K views"
  post_to TEXT DEFAULT 'yt,tt,ig',
  sources TEXT DEFAULT '',       -- one per line: URL  or  URL | 02:42:00-04:50:00
  channels TEXT DEFAULT '',      -- one per line: @channel or name; new videos from these are allowed
  hashtags TEXT DEFAULT '',
  caption TEXT DEFAULT '',
  language TEXT DEFAULT '',      -- '' auto, 'id', 'en'
  min_seconds REAL DEFAULT 0,
  max_seconds REAL DEFAULT 0,
  layout TEXT DEFAULT '',
  keywords TEXT DEFAULT '',
  notes TEXT DEFAULT '',
  active INTEGER DEFAULT 1,
  created REAL
);
"""

FIELDS = ("name", "site", "url", "rate", "post_to", "sources", "channels", "hashtags", "caption",
          "language", "min_seconds", "max_seconds", "layout", "keywords", "notes", "active")

# Ready-made rules for campaigns we checked. The user can change everything after adding.
PRESETS = {
    "jynxzi": {
        "name": "Jynxzi (Fortnite stream 11 Des)", "site": "Content Rewards",
        "url": "https://reachclipping.com/Jynxzi", "rate": "$1 / 1K views (min 10K views per klip)",
        "post_to": "yt,tt,ig",
        "sources": "https://www.twitch.tv/videos/2955962691 | 02:42:00-04:50:00",
        "channels": "", "hashtags": "#PostMalone #Jynxzi", "caption": "",
        "language": "en", "min_seconds": 15, "max_seconds": 60, "layout": "split",
        "keywords": "post malone, fortnite, no way, bro, let's go",
        "notes": "Hanya dari stream 11 Des, menit 02:42:00 sampai 04:50:00.\n"
                 "Wajib hashtag #PostMalone dan #Jynxzi. Caption bahasa Inggris.\n"
                 "Akun khusus clipping, minimal 50% penonton berbahasa Inggris.\n"
                 "Tanpa logo/watermark, tanpa konten buatan AI.\n"
                 "Submit link postingan di Content Rewards maks 30 menit setelah upload.",
    },
    "clippo": {
        "name": "Campaign Clippo (isi sesuai aturan)", "site": "Clippo",
        "url": "https://app.clippo.id/campaigns", "rate": "Rp... / 1rb views", "post_to": "yt,tt,ig",
        "sources": "", "channels": "", "hashtags": "", "caption": "", "language": "id",
        "min_seconds": 15, "max_seconds": 60, "layout": "", "keywords": "",
        "notes": "Salin aturan dari halaman campaign di Clippo ke sini (hashtag wajib, platform, durasi).",
    },
}


def init() -> None:
    db.ex(SCHEMA)


def all(active_only: bool = False) -> list[dict]:  # noqa: A001
    sql = "SELECT * FROM campaigns" + (" WHERE active=1" if active_only else "") + " ORDER BY active DESC, id DESC"
    return db.q(sql)


def get(cid: int) -> dict | None:
    rows = db.q("SELECT * FROM campaigns WHERE id=?", (cid,))
    return rows[0] if rows else None


def save(data: dict, cid: int | None = None) -> int:
    vals = {k: data.get(k, "") for k in FIELDS}
    for k in ("min_seconds", "max_seconds"):
        try:
            vals[k] = float(vals[k] or 0)
        except ValueError:
            vals[k] = 0.0
    vals["active"] = 1 if vals["active"] in (1, True, "1", "on") else 0
    if cid:
        db.ex(f"UPDATE campaigns SET {', '.join(f'{k}=?' for k in vals)} WHERE id=?", (*vals.values(), cid))
        return cid
    vals["created"] = time.time()
    return db.ex(f"INSERT INTO campaigns ({', '.join(vals)}) VALUES ({', '.join('?' for _ in vals)})",
                 tuple(vals.values()))


def delete(cid: int) -> None:
    db.ex("DELETE FROM campaigns WHERE id=?", (cid,))


def lines(text: str) -> list[str]:
    return [x.strip() for x in (text or "").splitlines() if x.strip()]


def to_seconds(t: str) -> float:
    parts = [float(p) for p in t.strip().split(":")]
    s = 0.0
    for p in parts:
        s = s * 60 + p
    return s


def parse_sources(text: str) -> list[dict]:
    """'URL | 02:42:00-04:50:00' -> {'url': URL, 'range': (9720, 17400)}"""
    out = []
    for ln in lines(text):
        url, _, rng = ln.partition("|")
        item = {"url": url.strip(), "range": None}
        m = re.match(r"\s*([\d:.]+)\s*-\s*([\d:.]+)\s*$", rng)
        if m:
            a, b = to_seconds(m.group(1)), to_seconds(m.group(2))
            if b > a:
                item["range"] = (a, b)
        if item["url"]:
            out.append(item)
    return out


def range_for(camp: dict, url: str) -> tuple[float, float] | None:
    """Allowed time range of this source in the campaign, if the rules give one."""
    key = _vid(url)
    for s in parse_sources(camp.get("sources", "")):
        if s["range"] and (s["url"] == url or (key and _vid(s["url"]) == key)):
            return s["range"]
    return None


def _vid(url: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|shorts/|videos/|live/)([\w-]{6,})", url or "")
    return m.group(1) if m else ""


def match(uploader: str, channel_url: str, url: str = "") -> dict | None:
    """Active campaign that allows this video (by source link or by channel)."""
    hay = f"{uploader} {channel_url}".lower().replace(" ", "")
    key = _vid(url)
    for c in all(active_only=True):
        for s in parse_sources(c["sources"]):
            if url and (s["url"] == url or (key and _vid(s["url"]) == key)):
                return c
        for ch in lines(c["channels"]):
            k = ch.lower().strip("@/ ").replace(" ", "")
            if k and k in hay:
                return c
    return None


def hashtag_list(camp: dict) -> list[str]:
    tags = re.findall(r"#?[\w]+", camp.get("hashtags", "") or "")
    return ["#" + t.lstrip("#") for t in tags]


def platforms(camp: dict) -> list[str]:
    return [p.strip() for p in (camp.get("post_to") or "").split(",") if p.strip()]


def apply_to_cfg(cfg: dict, camp: dict) -> dict:
    """Make the clip settings follow the campaign rules."""
    c = cfg["clip"]
    if camp.get("min_seconds"):
        c["min_seconds"] = float(camp["min_seconds"])
    if camp.get("max_seconds"):
        c["max_seconds"] = float(camp["max_seconds"])
    if c["min_seconds"] > c["max_seconds"]:
        c["min_seconds"] = c["max_seconds"]
    c["target_seconds"] = min(max(c["target_seconds"], c["min_seconds"]), c["max_seconds"])
    if camp.get("layout") in ("blur", "crop", "split", "fit"):
        cfg["render"]["layout"] = camp["layout"]
    if camp.get("language") in ("id", "en"):
        cfg["transcribe"]["language"] = camp["language"]
    extra = [k.strip().lower() for k in (camp.get("keywords") or "").split(",") if k.strip()]
    if extra:
        cfg["highlight"]["keywords"] = list(dict.fromkeys(cfg["highlight"]["keywords"] + extra))
    return cfg
