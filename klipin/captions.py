"""Build an .ass subtitle file in the typical clipper style:
big bold words, 2-3 words at a time, the spoken word highlighted, a small pop
animation, plus a hook title box at the top."""
from __future__ import annotations

import re
from pathlib import Path


def _ass_color(hex_rgb: str) -> str:
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b}{g}{r}".upper()


def _ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


FILLERS = {"eh", "ee", "eee", "em", "emm", "hmm", "hm", "uh", "um", "umm", "ah", "eh,", "anu", "uhm"}


def clean_words(words: list[dict], min_conf: float) -> list[dict]:
    """Drop filler sounds and words Whisper is unsure about, so only meaningful text shows."""
    out = []
    for w in words:
        t = w["word"].strip()
        bare = re.sub(r"[^\w]", "", t.lower())
        if not bare or bare in FILLERS:
            continue
        if w.get("p", 1.0) < min_conf:
            continue
        out.append(w)
    return out


def group_words(words: list[dict], per_line: int) -> list[list[dict]]:
    groups, cur = [], []
    for w in words:
        if cur and (len(cur) >= per_line or w["start"] - cur[-1]["end"] > 0.6):
            groups.append(cur)
            cur = []
        cur.append(w)
        if w["word"].strip().endswith((".", "?", "!", ",")):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def build_ass(words: list[dict], clip_start: float, clip_end: float, hook: str,
              cfg: dict, out: Path) -> Path:
    c = cfg["captions"]
    white, yellow = _ass_color(c["color"]), _ass_color(c["highlight_color"])
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{c['font']},{c['size']},{white},{white},&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{c['outline']},3,2,60,60,{c['margin_bottom']},1
Style: Hook,{c['font']},{c['hook_font_size']},&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,18,0,8,80,80,210,1
Style: HookSmall,{c['font']},{c.get('hook_small_size', 46)},{white},{white},&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,3,0,2,70,70,{c.get('hook_small_margin', 1290)},1
Style: Credit,{c['font']},30,&H00E0E0E0,&H00E0E0E0,&H00000000,&H00000000,-1,0,0,0,100,100,1,0,1,2,0,8,60,60,{c.get('credit_margin', 1285)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    dur = clip_end - clip_start
    if hook:
        hook_end = dur if not c["hook_seconds"] else min(dur, c["hook_seconds"])
        text = hook.upper() if c["uppercase"] else hook
        words_h = text.split()
        if len(words_h) > c.get("hook_max_words", 6):
            text = " ".join(words_h[:c.get("hook_max_words", 6)])
        if c.get("hook_style") == "small":
            # TikTok clipper style: small one-line text in the black bar above the video
            lines.append(f"Dialogue: 1,{_ts(0)},{_ts(hook_end)},HookSmall,,0,0,0,,{_esc(text)}")
        else:
            lines.append(f"Dialogue: 1,{_ts(0)},{_ts(hook_end)},Hook,,0,0,0,,{_esc(text)}")
    if c.get("credit_text"):
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(dur)},Credit,,0,0,0,,{_esc(c['credit_text'])}")

    words = clean_words(words, c.get("min_word_confidence", 0.35))
    rel = [{"start": w["start"] - clip_start, "end": w["end"] - clip_start,
            "word": w["word"].strip()} for w in words if w["word"].strip()]
    for g in group_words(rel, int(c["words_per_line"])):
        for i, w in enumerate(g):
            a = w["start"]
            b = g[i + 1]["start"] if i + 1 < len(g) else max(w["end"], a + 0.25)
            parts = []
            for j, x in enumerate(g):
                t = x["word"].upper() if c["uppercase"] else x["word"]
                t = _esc(t)
                if j == i:
                    parts.append(f"{{\\c{yellow}\\fscx112\\fscy112\\t(0,90,\\fscx100\\fscy100)}}{t}{{\\c{white}}}")
                else:
                    parts.append(t)
            lines.append(f"Dialogue: 0,{_ts(a)},{_ts(min(b, dur))},Cap,,0,0,0,,{' '.join(parts)}")
    out.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return out
