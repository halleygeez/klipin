"""Ready-to-post text for each clip: title, caption and hashtags per platform."""
from __future__ import annotations

import re

PLATFORMS = {"yt": "YouTube Shorts", "tt": "TikTok", "ig": "Instagram Reels"}
UPLOAD_PAGES = {
    "yt": "https://studio.youtube.com/",
    "tt": "https://www.tiktok.com/tiktokstudio/upload",
    "ig": "https://www.instagram.com/",
}


def _tag(s: str) -> str:
    return "#" + re.sub(r"[^0-9a-zA-Z]", "", s).lower()


def hashtags(job: dict, platform: str) -> list[str]:
    text = f"{job.get('title', '')} {job.get('source', '')}".lower()
    tags = []
    if job.get("uploader"):
        tags.append(_tag(job["uploader"]))
    if "gta" in text:
        tags += ["#gta6", "#gtavi", "#gta"]
    if "podcast" in text:
        tags += ["#podcast", "#podcastindonesia"]
    if any(w in text for w in ("funny", "lucu", "kocak", "ngakak")):
        tags.append("#funnymoments")
    tags += {"yt": ["#shorts"], "tt": ["#fyp", "#viral"], "ig": ["#reels", "#viral"]}[platform]
    out = []
    for t in tags:
        if len(t) > 1 and t not in out:
            out.append(t)
    return out[:6]


def make_title(clip: dict, job: dict) -> str:
    if clip.get("title"):
        return clip["title"][:90]
    base = (clip.get("hook") or job.get("title") or "Momen seru").strip().rstrip(".")
    if job.get("uploader") and job["uploader"].split()[0].lower() not in base.lower():
        base = f"{base} - Momen {job['uploader']}"
    base = base[0].upper() + base[1:] if base else base
    return base[:90]


def texts(clip: dict, job: dict) -> dict:
    title = make_title(clip, job)
    credit = f"Sumber: {job['uploader']}" if job.get("uploader") else ""
    out = {}
    for p in PLATFORMS:
        tags = " ".join(hashtags(job, p))
        if p == "yt":
            out[p] = {"title": f"{title} {tags}"[:100],
                      "caption": "\n".join(x for x in (title, credit, job.get("source", ""), tags) if x)}
        else:
            out[p] = {"title": "", "caption": "\n\n".join(x for x in (title, credit, tags) if x)}
    return out
