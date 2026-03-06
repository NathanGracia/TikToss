"""
Génération de sous-titres .ASS style TikTok + incrustation FFmpeg.
Logique : groupement par 3-5 mots ou à la ponctuation (pas mot à mot).
"""
import re
import subprocess
from pathlib import Path

import pysubs2

# Mots vulgaires à censurer (comparaison insensible à la casse)
_PROFANITY = [
    "putain", "pute", "merde", "connard", "connards", "connasse", "connasses",
    "salope", "salopes", "enculé", "enculée", "enculés", "enculées", "enculer",
    "foutre", "foutaise", "bite", "bites", "chier", "chie", "chiée",
    "con", "cons", "conne", "connes", "bordel", "couille", "couilles",
    "bâtard", "batard", "bâtards", "batards", "ostie", "câlice", "crisse",
    "tabarnak", "tabarnac", "cul", "culs", "niquer", "nique", "niqué",
    "baiser", "baisé", "baisée", "pénis", "vagin",
]
_PROFANITY_RE = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in _PROFANITY) + r")\b",
    re.IGNORECASE,
)


def _censor(text: str) -> str:
    """Remplace chaque mot vulgaire par sa première lettre + astérisques."""
    def _mask(m: re.Match) -> str:
        word = m.group(0)
        return word[0] + "*" * (len(word) - 1)
    return _PROFANITY_RE.sub(_mask, text)

WORDS_PER_GROUP = 5          # max mots par groupe
SPLIT_PUNCTUATION = ".!?,"   # ponctuation qui force une coupure

ASS_STYLE = {
    "Fontname": "Arial",
    "Fontsize": 38,
    "Bold": -1,
    "PrimaryColour": "&H00FFFFFF",
    "OutlineColour": "&H00000000",
    "BackColour": "&H00000000",
    "BorderStyle": 1,
    "Outline": 4,
    "Shadow": 0,
    "Alignment": 2,           # centré en bas
    "MarginL": 60,
    "MarginR": 60,
    "MarginV": 384,           # 20% de 1920 depuis le bas
    "Spacing": 2,
    "ScaleX": 100,
    "ScaleY": 100,
}


def _group_words(segments: list[dict]) -> list[dict]:
    """
    Regroupe les mots whisper en groupes de 3-5 mots.
    Coupe aussi à la ponctuation forte (.!?).
    Retourne [{start, end, text}]
    """
    # Aplatit tous les mots de tous les segments
    all_words = []
    for seg in segments:
        if seg.get("words"):
            all_words.extend(seg["words"])
        else:
            # Segment sans timestamps mot à mot — on le garde entier
            all_words.append({
                "start": seg["start"],
                "end": seg["end"],
                "word": seg["text"],
                "_force_break": True,
            })

    groups = []
    current = []

    for word in all_words:
        current.append(word)
        text = word["word"].strip()
        force_break = word.get("_force_break", False)
        ends_sentence = any(text.endswith(p) for p in ".!?")
        ends_clause = any(text.endswith(p) for p in ",;:")

        should_break = (
            force_break
            or ends_sentence
            or (ends_clause and len(current) >= 3)
            or len(current) >= WORDS_PER_GROUP
        )

        if should_break and current:
            groups.append(_make_group(current))
            current = []

    if current:
        groups.append(_make_group(current))

    return groups


def _make_group(words: list[dict]) -> dict:
    text = " ".join(w["word"].strip() for w in words).strip()
    text = _censor(text)
    return {
        "start": words[0]["start"],
        "end": words[-1]["end"],
        "text": text.upper(),
    }


def build_ass(
    segments: list[dict],
    output_path: Path,
    speaker_segs: list[dict] | None = None,
) -> Path:
    """
    Génère le fichier .ASS avec groupement phrase par phrase.
    Si speaker_segs est fourni, chaque locuteur obtient une couleur distincte.
    """
    from .diarizer import speaker_at, speaker_color

    subs = pysubs2.SSAFile()
    subs.info["PlayResX"] = "1080"
    subs.info["PlayResY"] = "1920"

    # Style de base
    def _make_style(primary_colour: str) -> pysubs2.SSAStyle:
        style = pysubs2.SSAStyle()
        for k, v in ASS_STYLE.items():
            key = k.lower()
            if hasattr(style, key):
                setattr(style, key, v)
        style.primarycolor = primary_colour
        return style

    subs.styles["TikTok"] = _make_style(ASS_STYLE["PrimaryColour"])

    groups = _group_words(segments)

    # Index des locuteurs rencontrés {speaker_id: int}
    speaker_index: dict[str, int] = {}

    for group in groups:
        start_ms = int(group["start"] * 1000)
        end_ms = int(group["end"] * 1000)
        if end_ms <= start_ms:
            continue

        if speaker_segs:
            spk = speaker_at(group["start"], group["end"], speaker_segs)
            color = speaker_color(spk, speaker_index)
            style_name = f"Spk_{spk}" if spk else "TikTok"
            if style_name not in subs.styles:
                subs.styles[style_name] = _make_style(color)
        else:
            style_name = "TikTok"

        event = pysubs2.SSAEvent(start=start_ms, end=end_ms, text=group["text"])
        event.style = style_name
        subs.append(event)

    subs.save(str(output_path))
    return output_path


def burn_subtitles(clip_path: Path, ass_path: Path, output_path: Path) -> Path:
    """Incruste le fichier .ASS dans la vidéo via FFmpeg."""
    ass_str = str(ass_path).replace("\\", "/").replace(":", "\\:")
    cmd = [
        "ffmpeg", "-y",
        "-i", str(clip_path),
        "-vf", f"ass='{ass_str}'",
        "-c:v", "libx264", "-crf", "18", "-preset", "fast",
        "-c:a", "copy",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return output_path
