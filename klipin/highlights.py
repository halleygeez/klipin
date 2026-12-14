"""Find moments that are likely to go viral.

Signals, per second of video:
  * heatmap  - YouTube "Most replayed" graph (strongest signal when present)
  * loudness - sudden loud audio: screaming, laughing, explosions
  * keywords - reaction words in the transcript ("anjir", "no way", ...)
  * speech   - how fast people are talking (energy)
"""
from __future__ import annotations

import re

import numpy as np

from .transcribe import load_wav


def loudness_per_second(wav_path) -> np.ndarray:
    audio = load_wav(wav_path)
    sr = 16000
    n = len(audio) // sr
    out = np.empty(n, dtype=np.float32)
    for i in range(n):
        chunk = audio[i * sr:(i + 1) * sr].astype(np.float32)
        rms = np.sqrt(np.mean(chunk * chunk)) + 1e-6
        out[i] = 20 * np.log10(rms / 32768.0)
    return out


def heatmap_per_second(heatmap: list[dict], T: int) -> np.ndarray:
    out = np.zeros(T, dtype=np.float32)
    for h in heatmap:
        a, b = int(h.get("start_time", 0)), int(np.ceil(h.get("end_time", 0)))
        out[max(a, 0):min(b, T)] = float(h.get("value", 0))
    return out


def robust_z(x: np.ndarray) -> np.ndarray:
    if len(x) == 0 or np.all(x == x[0]):
        return np.zeros_like(x, dtype=np.float32)
    med = np.median(x)
    mad = np.median(np.abs(x - med)) * 1.4826 + 1e-6
    return np.clip((x - med) / mad, 0, 4).astype(np.float32)


def smooth(x: np.ndarray, width: int) -> np.ndarray:
    if width <= 1 or len(x) == 0:
        return x
    k = np.ones(width, dtype=np.float32) / width
    return np.convolve(x, k, mode="same")


def base_score(cfg: dict, loud: np.ndarray, heat: np.ndarray) -> np.ndarray:
    h = cfg["highlight"]
    T = len(loud)
    score = h["weight_loudness"] * robust_z(smooth(loud, 3))
    if heat.any():
        hz = (heat - heat.mean()) / (heat.std() + 1e-6)
        score = score + h["weight_heatmap"] * np.clip(hz, 0, 4)[:T]
    return score.astype(np.float32)


def transcript_score(cfg: dict, segments: list[dict], T: int) -> np.ndarray:
    h = cfg["highlight"]
    kw = np.zeros(T, dtype=np.float32)
    speech = np.zeros(T, dtype=np.float32)
    patterns = [re.compile(r"\b" + re.escape(k.lower()) + r"\b") for k in h["keywords"]]
    for s in segments:
        text = s["text"].lower()
        hits = sum(len(p.findall(text)) for p in patterns) + text.count("!")
        a, b = int(s["start"]), max(int(s["start"]) + 1, int(np.ceil(s["end"])))
        if hits:
            kw[a:min(b, T)] += hits
        for w in s["words"]:
            i = int(w["start"])
            if 0 <= i < T:
                speech[i] += 1
    return (h["weight_keywords"] * np.clip(kw, 0, 4)
            + h["weight_speech"] * robust_z(smooth(speech, 5))).astype(np.float32)


def pick_peaks(score: np.ndarray, n: int, min_gap: int) -> list[int]:
    s = score.copy()
    peaks = []
    for _ in range(n):
        if len(s) == 0:
            break
        i = int(np.argmax(s))
        if s[i] <= 0 and peaks:
            break
        peaks.append(i)
        s[max(0, i - min_gap):i + min_gap] = -np.inf
    return peaks


def candidate_ranges(score: np.ndarray, n: int, before: int = 45, after: int = 35) -> list[tuple[float, float]]:
    """Regions worth transcribing for long videos (merged when they overlap)."""
    T = len(score)
    peaks = pick_peaks(smooth(score, 15), n, min_gap=60)
    ranges = sorted((max(0, p - before), min(T, p + after)) for p in peaks)
    merged: list[list[float]] = []
    for a, b in ranges:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(float(a), float(b)) for a, b in merged]


def _snap_start(segments: list[dict], t: float) -> float:
    best = t
    for s in segments:
        if s["start"] <= t + 0.5 and t - s["start"] < 6:
            best = s["start"]
    return best


def _snap_end(segments: list[dict], t: float) -> float:
    for s in segments:
        if s["end"] >= t and s["end"] - t < 6:
            return s["end"]
    return t


def make_hook(segments: list[dict], start: float, end: float, keywords: list[str]) -> str:
    """Pick the most 'reactive' sentence inside the clip as the on-screen hook."""
    inside = [s for s in segments if s["start"] >= start and s["end"] <= end and s["text"]]
    if not inside:
        return ""
    kws = [k.lower() for k in keywords]

    def rate(s):
        t = s["text"].lower()
        return sum(t.count(k) for k in kws) * 2 + t.count("!") + t.count("?") + min(len(t.split()), 8) / 8

    best = max(inside, key=rate)
    words = best["text"].split()
    return " ".join(words[:9]) + ("..." if len(words) > 9 else "")


def choose_clips(cfg: dict, score: np.ndarray, segments: list[dict], duration: float) -> list[dict]:
    c = cfg["clip"]
    n = int(cfg["general"]["clips_per_video"])
    target, lo, hi = c["target_seconds"], c["min_seconds"], c["max_seconds"]
    window = smooth(score, max(5, int(target / 3)))
    peaks = pick_peaks(window, n * 3, min_gap=int(hi))
    clips: list[dict] = []
    for p in peaks:
        start = max(0.0, p - c["lead_in_seconds"])
        start = _snap_start(segments, start)
        end = _snap_end(segments, min(duration, start + target))
        end = min(end, start + hi, duration)
        if end - start < lo:
            end = min(duration, start + lo)
        if end - start < lo:
            continue
        if any(not (end <= x["start"] or start >= x["end"]) for x in clips):
            continue
        a, b = int(start), int(np.ceil(end))
        clips.append({
            "start": round(start, 2), "end": round(end, 2),
            "score": round(float(window[a:b].mean()) if b > a else 0.0, 3),
            "hook": make_hook(segments, start, end, cfg["highlight"]["keywords"]),
            "transcript": " ".join(s["text"] for s in segments
                                   if s["start"] >= start - 0.5 and s["end"] <= end + 0.5),
        })
        if len(clips) >= n:
            break
    clips.sort(key=lambda x: -x["score"])
    return clips
