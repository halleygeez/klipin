"""Local speech-to-text with faster-whisper (word-level timestamps)."""
from __future__ import annotations

import json
import time
import wave
from pathlib import Path

import numpy as np

_model = None
_model_key = None


def has_cuda() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def load_wav(path: Path) -> np.ndarray:
    """Memory-mapped int16 samples of a 16 kHz mono WAV."""
    with wave.open(str(path), "rb") as w:
        n = w.getnframes()
    # find where the 'data' chunk starts (ffmpeg may add a LIST chunk before it)
    with open(path, "rb") as f:
        head = f.read(4096)
    idx = head.find(b"data")
    offset = idx + 8 if idx >= 0 else 44
    return np.memmap(path, dtype=np.int16, mode="r", offset=offset, shape=(n,))


def _get_model(cfg: dict):
    global _model, _model_key
    from faster_whisper import WhisperModel

    cuda = has_cuda()
    name = cfg["transcribe"]["model"]
    if name == "auto":
        name = "large-v3" if cuda else "small"
    key = (name, cuda)
    if _model is None or _model_key != key:
        _model = WhisperModel(name, device="cuda" if cuda else "cpu",
                              compute_type="float16" if cuda else "int8")
        _model_key = key
    return _model


def transcribe_ranges(wav_path: Path, ranges: list[tuple[float, float]], cfg: dict,
                      cache: Path, report=None) -> list[dict]:
    """Transcribe only the given (start, end) ranges in seconds.

    Returns a list of segments: {start, end, text, words: [{start, end, word}]}
    with times relative to the full video. Results are cached per range.
    """
    done: dict = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    audio = load_wav(wav_path)
    sr = 16000
    lang = cfg["transcribe"]["language"] or None
    def is_covered(a, b):
        return any(float(k.split("-")[0]) <= a and b <= float(k.split("-")[1]) for k in done)

    todo = [(a, b) for a, b in ranges if not is_covered(a, b)]
    total = sum(b - a for a, b in todo) or 1.0
    processed, t0 = 0.0, None
    say = report or (lambda m: None)
    for i, (a, b) in enumerate(todo, 1):
        if _model is None:
            say("Siapkan model Whisper (pertama kali download ±500 MB, sekali saja)")
        model = _get_model(cfg)
        if t0 is None:
            t0 = time.time()
        chunk = audio[int(a * sr): int(b * sr)].astype(np.float32) / 32768.0
        segs, info = model.transcribe(chunk, language=lang, word_timestamps=True,
                                      vad_filter=True, beam_size=5)
        if getattr(info, "language", None):
            cache.with_name("language.txt").write_text(str(info.language), encoding="utf-8")
        out = []
        for s in segs:
            words = [{"start": round(w.start + a, 2), "end": round(w.end + a, 2), "word": w.word,
                      "p": round(float(getattr(w, "probability", 1.0)), 2)}
                     for w in (s.words or [])]
            out.append({"start": round(s.start + a, 2), "end": round(s.end + a, 2),
                        "text": s.text.strip(), "words": words})
            pct = (processed + s.end) / total
            elapsed = time.time() - t0
            eta = elapsed / pct * (1 - pct) if pct > 0.02 else None
            say(f"Transkrip bagian {i}/{len(todo)} · {pct * 100:.0f}%"
                + (f" · sisa ±{int(eta // 60)}m{int(eta % 60):02d}d" if eta else ""))
        processed += b - a
        done[f"{a:.1f}-{b:.1f}"] = out
        cache.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
    segments = [s for k in done for s in done[k]]
    segments.sort(key=lambda s: s["start"])
    # drop duplicates from overlapping ranges
    dedup, last_end = [], -1.0
    for s in segments:
        if s["start"] >= last_end - 0.05:
            dedup.append(s)
            last_end = s["end"]
    return dedup


def detected_language(cache: Path) -> str:
    f = cache.with_name("language.txt")
    return f.read_text(encoding="utf-8").strip() if f.exists() else ""


def words_in(segments: list[dict], start: float, end: float) -> list[dict]:
    return [w for s in segments for w in s["words"] if w["start"] >= start - 0.05 and w["end"] <= end + 0.05]
