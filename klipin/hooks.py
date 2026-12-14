"""Hook text (big text on top of the clip) and post title.

Good clipper hooks are short headlines about the SITUATION, not a random sentence from
the transcript. Examples from popular Shorts:
  "WINDAH BASUDARA N NYA NABRAK", "CUMA ORANG BIKIN SANDWICH", "OLD BUT GOLD",
  "TOP 5 MOMEN LUCU WINDAH KENA JUMPSCARE", "HAD NO IDEA WHO SHE WAS".

If a local AI (Ollama, free) is running on this computer, it judges each candidate
moment and writes the hook. Otherwise simple templates based on the transcript are used.
"""
from __future__ import annotations

import json
import re
import urllib.request

OLLAMA = "http://127.0.0.1:11434"

LAUGH = ("wkwk", "haha", "hahaha", "ngakak", "kocak", "lucu", "lol")
SHOCK = ("anjir", "anjay", "bjir", "astaga", "buset", "waduh", "kaget", "what", "no way", "oh my god",
         "wtf", "holy", "anjing", "mampus", "aduh")
ACTIONS = {
    "nabrak": "NABRAK", "tabrak": "NABRAK", "mati": "MATI KONYOL", "jatuh": "JATUH", "kabur": "KABUR",
    "polisi": "DIKEJAR POLISI", "dikejar": "DIKEJAR", "meledak": "MELEDAK", "ledak": "MELEDAK",
    "nyasar": "NYASAR", "kalah": "KALAH", "menang": "MENANG", "dibunuh": "DIBUNUH", "ditembak": "DITEMBAK",
    "jumpscare": "KENA JUMPSCARE", "hantu": "KETEMU HANTU", "crash": "CRASH", "dead": "MATI KONYOL",
    "police": "DIKEJAR POLISI", "cops": "DIKEJAR POLISI",
}


def short_creator(uploader: str) -> str:
    """'Windah Basudara' -> 'WINDAH'; channel names like 'Windah Clips' -> 'WINDAH'."""
    words = [w for w in re.split(r"[\s_|-]+", uploader or "") if w]
    return words[0].upper() if words else ""


ACTIONS_EN = {
    "crash": "CRASHED", "jumpscare": "GOT JUMPSCARED", "scared": "GOT JUMPSCARED", "police": "VS THE COPS",
    "cops": "VS THE COPS", "died": "DIED INSTANTLY", "dead": "DIED INSTANTLY", "killed": "GOT DESTROYED",
    "won": "ACTUALLY WON", "victory": "ACTUALLY WON", "win": "ACTUALLY WON", "lost": "LOST IT",
    "rage": "RAGED", "mad": "RAGED", "explode": "BLEW UP", "fell": "FELL OFF",
}


def template_hook(transcript: str, uploader: str, lang: str = "id") -> str:
    t = transcript.lower()
    if lang == "en":
        who = short_creator(uploader) or "HE"
        for k, v in ACTIONS_EN.items():
            if re.search(r"\b" + re.escape(k), t):
                return f"{who} {v}"
        if any(k in t for k in ("haha", "lol", "lmao", "funny")):
            return f"{who} COULD NOT STOP LAUGHING"
        if any(re.search(r"\b" + re.escape(k) + r"\b", t) for k in ("what", "no way", "oh my god", "wtf", "holy", "bro")):
            return f"{who} DID NOT EXPECT THIS"
        return f"{who} CAN'T BELIEVE THIS"
    who = short_creator(uploader) or "DIA"
    for k, v in ACTIONS.items():
        if re.search(r"\b" + re.escape(k), t):
            return f"{who} {v}"
    if any(k in t for k in LAUGH):
        return f"{who} NGAKAK PARAH"
    if any(re.search(r"\b" + re.escape(k) + r"\b", t) for k in SHOCK):
        return f"{who} KAGET PARAH"
    return f"{who} GAK NYANGKA INI"


# ---------- optional local AI (Ollama) ----------

def _post(path: str, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(OLLAMA + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def ollama_model(cfg: dict) -> str | None:
    """Name of a usable local model, or None if Ollama is not running."""
    try:
        with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=2) as r:
            models = [m["name"] for m in json.loads(r.read()).get("models", [])]
    except Exception:  # noqa: BLE001
        return None
    want = cfg.get("ai", {}).get("model", "")
    if want and any(m.startswith(want) for m in models):
        return next(m for m in models if m.startswith(want))
    for pref in ("qwen2.5", "qwen3", "llama3.2", "gemma"):
        for m in models:
            if m.startswith(pref):
                return m
    return models[0] if models else None


PROMPT = """Kamu editor klip YouTube Shorts / TikTok Indonesia yang jago bikin video viral.
Ini transkrip satu potongan stream/video dari kreator "{creator}" (judul video: "{title}").

TRANSKRIP:
{transcript}

Tugas:
1. Nilai seberapa berpotensi viral potongan ini (1-10). Viral = ada kejadian jelas
   (kaget, lucu, gagal, menang, marah, momen absurd) dengan payoff. Obrolan biasa / tidak jelas = 1-3.
2. Tulis HOOK: teks besar di atas video, HURUF BESAR, maksimal 6 kata, menjelaskan situasinya
   seperti judul berita singkat. Contoh gaya: "WINDAH BASUDARA N NYA NABRAK", "CUMA ORANG BIKIN SANDWICH",
   "OLD BUT GOLD", "WINDAH KENA JUMPSCARE". Jangan kutip kalimat transkrip mentah-mentah.
3. Tulis TITLE untuk upload: maksimal 70 karakter, menarik, sebut nama kreator.

Jawab HANYA JSON: {{"score": 7, "hook": "...", "title": "..."}}"""


PROMPT_EN = """You edit viral YouTube Shorts / TikTok clips for an English-speaking audience.
This is the transcript of one part of a stream/video by "{creator}" (video title: "{title}").

TRANSCRIPT:
{transcript}

Tasks:
1. Rate how likely this part is to go viral (1-10). Viral = a clear event (shock, funny, fail,
   win, rage, absurd moment) with a payoff. Normal chatting / unclear = 1-3.
2. Write a HOOK: big on-screen text, ALL CAPS, max 6 words, describing the situation like a short
   headline. Style examples: "HE DID NOT EXPECT THIS", "JYNXZI MEETS POST MALONE", "OLD BUT GOLD".
   Do not just quote the transcript.
3. Write a TITLE for upload: max 70 characters, catchy, mention the creator.

Answer ONLY JSON: {{"score": 7, "hook": "...", "title": "..."}}"""


def _with_examples(prompt: str, examples: list[str] | None, lang: str) -> str:
    """Add hooks of Shorts that are going viral right now in this niche (from Riset Viral)."""
    if not examples:
        return prompt
    head = ("Hooks/titles of Shorts going viral right now in this niche (copy their STYLE, not their words):"
            if lang == "en" else
            "Hook/judul Shorts yang sedang viral di niche ini (tiru GAYA-nya, jangan kata-katanya):")
    ex = "\n".join(f"- {e}" for e in examples[:8])
    marker = "Answer ONLY JSON" if lang == "en" else "Jawab HANYA JSON"
    return prompt.replace(marker, f"{head}\n{ex}\n\n{marker}")


def ai_judge(cfg: dict, model: str, creator: str, title: str, transcript: str, lang: str = "id",
             examples: list[str] | None = None) -> dict | None:
    if not transcript.strip():
        return None
    try:
        res = _post("/api/generate", {
            "model": model, "stream": False, "format": "json",
            "prompt": _with_examples((PROMPT_EN if lang == "en" else PROMPT).format(
                creator=creator or "-", title=title or "-", transcript=transcript[:2500]), examples, lang),
            "options": {"temperature": 0.6, "num_predict": 120},
        }, timeout=180)
        data = json.loads(res.get("response", "{}"))
        hook = str(data.get("hook", "")).strip().upper()[:60]
        return {"score": float(data.get("score", 5)), "hook": hook,
                "title": str(data.get("title", "")).strip()[:90]}
    except Exception:  # noqa: BLE001
        return None
