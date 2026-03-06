"""
Détection des moments forts via hystérésis + découpe FFmpeg.

Algorithme :
  1. TRIGGER  : un point dépasse le seuil d'activation → ouvre un segment
  2. SUSTAIN  : on continue tant que l'engagement reste au-dessus du seuil de maintien
  3. CONTEXT  : 5s avant le trigger + jusqu'à 10s après la fin du sustain
  4. MERGE    : segments trop proches fusionnés
  5. SEMANTIC : après transcription, le end est snapé sur une fin de phrase
"""
import subprocess
from pathlib import Path


MIN_CLIP_DURATION = 30     # secondes
MAX_CLIP_DURATION = 90     # secondes
MIN_GAP_BETWEEN_PEAKS = 20 # secondes entre deux segments distincts
PRE_CONTEXT = 5.0          # secondes de contexte avant le trigger
POST_CONTEXT = 10.0        # secondes de buffer après la fin du sustain


def detect_peaks(
    heatmap: list[dict],
    trigger_threshold: float = 0.8,
    sustain_threshold: float = 0.4,
) -> list[dict]:
    """
    Détection par hystérésis à deux seuils.

    trigger_threshold : seuil d'activation (ex: 0.8 = top 20%)
    sustain_threshold : seuil de maintien (ex: 0.4 = top 60%)
    """
    if not heatmap:
        return []

    segments = []
    i = 0

    while i < len(heatmap):
        point = heatmap[i]

        # Attente d'un trigger
        if point["value"] < trigger_threshold:
            i += 1
            continue

        # Trigger trouvé — ouvre un segment
        seg_start = max(0, point["start_time"] - PRE_CONTEXT)
        seg_end = point["end_time"]
        score = point["value"]
        max_end = seg_start + MAX_CLIP_DURATION

        # Phase SUSTAIN : avance tant que l'engagement tient
        j = i + 1
        while j < len(heatmap):
            nxt = heatmap[j]
            if nxt["start_time"] >= max_end:
                break
            if nxt["value"] < sustain_threshold:
                break
            seg_end = nxt["end_time"]
            score = max(score, nxt["value"])
            j += 1

        # POST_CONTEXT : buffer après la fin du sustain
        seg_end = min(seg_end + POST_CONTEXT, max_end)

        segments.append({"start": seg_start, "end": seg_end, "score": score})
        i = j  # reprend après le segment traité

    if not segments:
        return []

    # Fusion des segments trop proches
    merged = [dict(segments[0])]
    for seg in segments[1:]:
        prev = merged[-1]
        if seg["start"] <= prev["end"] + MIN_GAP_BETWEEN_PEAKS:
            prev["end"] = max(prev["end"], seg["end"])
            prev["score"] = max(prev["score"], seg["score"])
        else:
            merged.append(dict(seg))

    # Durée minimale garantie
    result = []
    for seg in merged:
        dur = seg["end"] - seg["start"]
        if dur < MIN_CLIP_DURATION:
            extra = (MIN_CLIP_DURATION - dur) / 2
            seg["start"] = max(0, seg["start"] - extra)
            seg["end"] = seg["end"] + extra
        result.append(seg)

    return result[:5]


def snap_to_sentence(
    clip_start: float,
    clip_end: float,
    transcription_segments: list[dict],
    tolerance: float = 8.0,
) -> float:
    """
    Ajuste le end du clip sur la fin de phrase la plus proche dans ±tolerance secondes.
    Retourne le end ajusté (en secondes absolues dans la vidéo source).

    Les timestamps de transcription sont relatifs au clip ; on les convertit.
    Priorité : ponctuation forte (. ! ?) puis silences (gap > 0.4s entre mots).
    """
    if not transcription_segments:
        return clip_end

    # Convertit les timestamps relatifs (clip) en absolus (vidéo source)
    candidates = []

    for seg in transcription_segments:
        text = seg["text"].strip()
        seg_end_abs = clip_start + seg["end"]

        # Fin de phrase forte
        if text.endswith((".", "!", "?", "...")):
            candidates.append((seg_end_abs, 0))  # priorité haute

        # Fin de clause (virgule, point-virgule)
        elif text.endswith((",", ";", ":")):
            candidates.append((seg_end_abs, 1))  # priorité basse

        # Silence prolongé entre segments (gap > 0.4s)
        idx = transcription_segments.index(seg)
        if idx + 1 < len(transcription_segments):
            nxt = transcription_segments[idx + 1]
            gap = nxt["start"] - seg["end"]
            if gap > 0.4:
                candidates.append((seg_end_abs, 1))

    if not candidates:
        return clip_end

    # Cherche le meilleur candidat dans la fenêtre [clip_end - tolerance, clip_end + tolerance]
    window = [
        (t, p) for t, p in candidates
        if clip_end - tolerance <= t <= clip_end + tolerance
    ]

    if not window:
        return clip_end

    # Préfère les fins de phrase fortes, puis la plus proche du end original
    window.sort(key=lambda x: (x[1], abs(x[0] - clip_end)))
    return window[0][0]


def snap_start_to_sentence(
    new_start: float,
    original_start: float,
    transcription_segments: list[dict],
) -> float:
    """
    Ajuste le début du clip sur le début de phrase le plus naturel dans la zone
    étendue [new_start, original_start].

    Les timestamps des segments sont relatifs au clip dont le premier point correspond
    à new_start (clip_base = new_start).

    Priorité : début juste après une fin de phrase forte (. ! ?) > début après silence
    > premier segment > n'importe quel début de segment dans la zone.
    """
    if not transcription_segments:
        return new_start

    candidates = []
    for i, seg in enumerate(transcription_segments):
        seg_start_abs = new_start + seg["start"]
        if seg_start_abs > original_start:
            break

        if i == 0:
            priority = 1
        else:
            prev = transcription_segments[i - 1]
            prev_text = prev["text"].strip()
            gap = seg["start"] - prev["end"]
            if prev_text.endswith((".", "!", "?")):
                priority = 0   # début de phrase forte
            elif gap > 0.5:
                priority = 1   # après silence
            else:
                priority = 2   # milieu de phrase

        candidates.append((seg_start_abs, priority))

    if not candidates:
        return new_start

    # Préfère début de phrase forte, puis le plus proche de new_start
    candidates.sort(key=lambda x: (x[1], abs(x[0] - new_start)))
    best = candidates[0][0]
    # Ne snap que si le gain est significatif (> 1s), sinon garde new_start
    return best if abs(best - new_start) < (original_start - new_start) else new_start


def cut_clip(video_path: Path, start: float, end: float, output_path: Path) -> Path:
    """Découpe un segment via FFmpeg sans ré-encodage."""
    duration = max(end - start, 1.0)
    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start),
        "-i", str(video_path),
        "-t", str(duration),
        "-c", "copy",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return output_path


def cut_all_clips(video_path: Path, peaks: list[dict], output_dir: Path) -> list[Path]:
    """Découpe tous les clips. Retourne la liste des fichiers créés."""
    output_dir.mkdir(parents=True, exist_ok=True)
    clips = []
    for i, peak in enumerate(peaks):
        out = output_dir / f"clip_{i+1:02d}_raw.mp4"
        cut_clip(video_path, peak["start"], peak["end"], out)
        clips.append(out)
    return clips
