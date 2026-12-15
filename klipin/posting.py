"""Ready-to-post text for each clip: title, caption and hashtags per platform."""
from __future__ import annotations

import re

from .campaigns import hashtag_list

PLATFORMS = {"yt": "YouTube Shorts", "tt": "TikTok", "ig": "Instagram Reels"}
UPLOAD_PAGES = {
    "yt": "https://studio.youtube.com/",
    "tt": "https://www.tiktok.com/tiktokstudio/upload",
    "ig": "https://www.instagram.com/",
}


def _tag(s: str) -> str:
    return "#" + re.sub(r"[^0-9a-zA-Z]", "", s).lower()


def hashtags(job: dict, platform: str, camp: dict | None = None, style: dict | None = None) -> list[str]:
    text = f"{job.get('title', '')} {job.get('source', '')}".lower()
    required = hashtag_list(camp) if camp else []
    tags = list(required)
    if job.get("uploader"):
        tags.append(_tag(job["uploader"]))
    tags += (style or {}).get("hashtags", [])[:3]  # what viral Shorts in this niche use
    if "gta" in text:
        tags += ["#gta6", "#gtavi", "#gta"]
    if "podcast" in text:
        tags += ["#podcast", "#podcastindonesia"]
    if any(w in text for w in ("funny", "lucu", "kocak", "ngakak")):
        tags.append("#funnymoments")
    tags += {"yt": ["#shorts"], "tt": ["#fyp", "#viral"], "ig": ["#reels", "#viral"]}[platform]
    out = []
    for t in tags:
        if len(t) > 1 and t.lower() not in [o.lower() for o in out]:
            out.append(t)
    return out[:max(6, len(required))]  # required campaign hashtags are never cut


def make_title(clip: dict, job: dict) -> str:
    if clip.get("title"):
        return clip["title"][:90]
    base = (clip.get("hook") or job.get("title") or "Momen seru").strip().rstrip(".")
    if job.get("uploader") and job["uploader"].split()[0].lower() not in base.lower():
        base = f"{base} - Momen {job['uploader']}"
    base = base[0].upper() + base[1:] if base else base
    return base[:90]


def texts(clip: dict, job: dict, camp: dict | None = None, style: dict | None = None,
          short: bool = False) -> dict:
    title = make_title(clip, job)
    en = bool(camp and camp.get("language") == "en")
    if en and title.endswith(f"- Momen {job.get('uploader', '')}"):
        title = title.replace("- Momen", "-")
    credit = (f"{'Source' if en else 'Sumber'}: {job['uploader']}") if job.get("uploader") else ""
    extra = (camp or {}).get("caption", "").strip()
    required = hashtag_list(camp) if camp else []
    out = {}
    for p in PLATFORMS:
        tag_list = hashtags(job, p, camp, style)
        tags = " ".join(tag_list)
        if p == "yt":
            if required:  # required campaign hashtags must stay visible, so they go into the title
                need = " ".join(required)
                yt_title = f"{title[:100 - len(need) - 1]} {need}"
            else:
                yt_title = f"{title} {tags}"[:100]
            out[p] = {"title": yt_title,
                      "caption": "\n".join(x for x in (title, extra, credit, job.get("source", ""), tags) if x)}
        elif short:
            # TikTok clipper style: one short line + emoji, @creator and hashtags
            who = "@" + re.sub(r"\s+", "", job["uploader"]).lower() if job.get("uploader") else ""
            line = " ".join(x for x in (f"{clip.get('hook') or title} 😭".capitalize(), who) if x)
            out[p] = {"title": "", "caption": "\n".join(x for x in (line, extra, tags) if x)}
        else:
            out[p] = {"title": "", "caption": "\n\n".join(x for x in (title, extra, credit, tags) if x)}
    return out
