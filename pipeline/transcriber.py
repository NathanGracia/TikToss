"""
Transcription audio via faster-whisper (GPU).
Retourne les segments avec timestamps mot à mot.
"""
from pathlib import Path
from faster_whisper import WhisperModel

_model = None


def _get_model() -> WhisperModel:
    global _model
    if _model is None:
        # large-v3 pour la précision, GPU float16
        _model = WhisperModel("large-v3", device="cuda", compute_type="float16")
    return _model


def transcribe(audio_path: Path) -> list[dict]:
    """
    Transcrit un fichier audio/vidéo.
    Retourne une liste de segments :
      [{"start": float, "end": float, "text": str, "words": [{"start", "end", "word"}]}]
    """
    model = _get_model()
    segments, _ = model.transcribe(
        str(audio_path),
        language="fr",
        word_timestamps=True,
        vad_filter=True,          # ignore les silences
        vad_parameters={"min_silence_duration_ms": 500},
    )

    result = []
    for seg in segments:
        words = []
        if seg.words:
            words = [{"start": w.start, "end": w.end, "word": w.word} for w in seg.words]
        result.append({
            "start": seg.start,
            "end": seg.end,
            "text": seg.text.strip(),
            "words": words,
        })
    return result


def segments_to_plain_text(segments: list[dict]) -> str:
    return " ".join(s["text"] for s in segments).strip()
