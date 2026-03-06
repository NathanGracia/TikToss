"""
Diarization via pyannote.audio — détection des locuteurs.
Retourne [{start, end, speaker}] trié par start.

Prérequis :
  - HF_TOKEN dans .env (token Hugging Face)
  - Avoir accepté les conditions du modèle sur huggingface.co/pyannote/speaker-diarization-3.1
"""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Couleurs par locuteur — format ASS &HAABBGGRR
# SPEAKER_00 → blanc, SPEAKER_01 → jaune, SPEAKER_02 → cyan, SPEAKER_03 → vert clair
SPEAKER_COLORS = [
    "&H00FFFFFF",  # blanc
    "&H0000FFFF",  # jaune   (R=FF G=FF B=00)
    "&H00FFFF00",  # cyan    (R=00 G=FF B=FF)
    "&H0000FF80",  # vert    (R=80 G=FF B=00)
]

_pipeline = None


def _get_pipeline():
    global _pipeline
    if _pipeline is not None:
        return _pipeline

    token = os.environ.get("HF_TOKEN")
    if not token:
        raise RuntimeError(
            "HF_TOKEN absent du .env — "
            "créer un token sur huggingface.co et accepter les conditions de "
            "pyannote/speaker-diarization-3.1"
        )

    import torch
    from pyannote.audio import Pipeline

    _pipeline = Pipeline.from_pretrained(
        "pyannote/speaker-diarization-3.1",
        token=token,
    )
    _pipeline.to(torch.device("cuda"))
    return _pipeline


def diarize(audio_path: Path) -> list[dict]:
    """
    Diarise un fichier audio/vidéo.
    Retourne [{start: float, end: float, speaker: str}] trié par start.
    Lève RuntimeError si HF_TOKEN absent ou modèle non disponible.
    """
    import subprocess, tempfile

    pipe = _get_pipeline()

    # torchcodec ne fonctionne pas avec PyTorch nightly — on extrait l'audio
    # en WAV 16kHz mono via FFmpeg et on charge avec torchaudio.
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = tmp.name

    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(audio_path),
             "-ac", "1", "-ar", "16000", "-vn", wav_path],
            check=True, capture_output=True,
        )
        import soundfile as sf
        import torch
        data, sample_rate = sf.read(wav_path, dtype="float32")
        waveform = torch.from_numpy(data).unsqueeze(0)  # (1, T)
        audio_dict = {"waveform": waveform, "sample_rate": sample_rate}
        output = pipe(audio_dict)
    finally:
        Path(wav_path).unlink(missing_ok=True)

    # pyannote 3.3+ retourne DiarizeOutput ; l'annotation est dans .speaker_diarization
    diarization = getattr(output, "speaker_diarization", output)

    result = []
    for turn, _, speaker in diarization.itertracks(yield_label=True):
        result.append({
            "start": turn.start,
            "end": turn.end,
            "speaker": speaker,
        })
    return sorted(result, key=lambda x: x["start"])


def speaker_at(t_start: float, t_end: float, speaker_segs: list[dict]) -> str | None:
    """
    Retourne le locuteur dominant dans l'intervalle [t_start, t_end].
    """
    if not speaker_segs:
        return None
    best_speaker = None
    best_overlap = 0.0
    for seg in speaker_segs:
        overlap = min(t_end, seg["end"]) - max(t_start, seg["start"])
        if overlap > best_overlap:
            best_overlap = overlap
            best_speaker = seg["speaker"]
    return best_speaker


def speaker_color(speaker: str | None, speaker_index: dict) -> str:
    """
    Retourne la couleur ASS associée à un locuteur.
    speaker_index est un dict {speaker_id: int} maintenu par l'appelant.
    """
    if speaker is None:
        return SPEAKER_COLORS[0]
    if speaker not in speaker_index:
        speaker_index[speaker] = len(speaker_index) % len(SPEAKER_COLORS)
    return SPEAKER_COLORS[speaker_index[speaker]]
