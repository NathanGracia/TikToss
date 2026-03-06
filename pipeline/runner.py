"""
Orchestrateur du pipeline complet.
"""
import json
from pathlib import Path
from typing import Callable

from .downloader import download_video, extract_heatmap, get_video_info
from .cutter import detect_peaks, cut_clip, cut_all_clips, snap_to_sentence, snap_start_to_sentence
from .cropper import to_vertical_blur_bg
from .sponsorblock import get_blocked_segments, filter_peaks
from .transcriber import transcribe, segments_to_plain_text
from .titler import generate_title, overlay_title
from .subtitler import build_ass, burn_subtitles
from .diarizer import diarize as _diarize


def _try_diarize(clip_path, log=None):
    """Tente une diarization ; retourne None si non disponible (token absent, erreur)."""
    try:
        return _diarize(clip_path)
    except Exception as e:
        if log:
            log(f"  Diarization ignorée : {e}")
        return None


WORK_DIR = Path("outputs")
EXTEND_SNAP_TOLERANCE = 4.0   # ±4s pour snapper la fin après extension


def run_pipeline(
    job_id: str,
    url: str,
    trigger_threshold: float = 0.8,
    sustain_threshold: float = 0.4,
    progress_callback: Callable[[str, int], None] | None = None,
) -> list[dict]:
    def log(msg: str, pct: int = 0):
        print(f"[{job_id}] {msg}")
        if progress_callback:
            progress_callback(msg, pct)

    job_dir = WORK_DIR / job_id
    raw_dir = job_dir / "raw"
    clips_dir = job_dir / "clips"
    work_dir = job_dir / "work"
    final_dir = job_dir / "final"

    for d in [raw_dir, clips_dir, work_dir, final_dir]:
        d.mkdir(parents=True, exist_ok=True)

    # 1. Métadonnées
    log("Récupération des métadonnées...", 5)
    info = get_video_info(url)
    log(f"Vidéo : {info['title']} ({info['duration']}s)", 8)

    # 2. Heatmap + hystérésis
    log("Extraction de la courbe d'engagement...", 10)
    heatmap = extract_heatmap(url)
    if not heatmap:
        log("Pas de heatmap disponible, fallback sur découpe uniforme", 12)
        peaks = _uniform_peaks(info["duration"])
    else:
        peaks = detect_peaks(heatmap, trigger_threshold=trigger_threshold, sustain_threshold=sustain_threshold)
        log(f"{len(peaks)} pics détectés (trigger={trigger_threshold}, sustain={sustain_threshold})", 15)

    # 3. SponsorBlock
    log("Vérification SponsorBlock...", 17)
    blocked = get_blocked_segments(info["id"])
    if blocked:
        before = len(peaks)
        peaks = filter_peaks(peaks, blocked)
        removed = before - len(peaks)
        if removed:
            log(f"SponsorBlock : {removed} clip(s) rejeté(s)", 18)
        else:
            log(f"SponsorBlock : aucun clip affecté", 18)
    else:
        log("SponsorBlock : aucun segment commercial trouvé", 18)

    if not peaks:
        raise RuntimeError("Aucun segment exploitable trouvé après filtrage SponsorBlock")

    # 4. Téléchargement
    log("Téléchargement de la vidéo...", 20)
    video_path = download_video(url, raw_dir)
    log(f"Téléchargé : {video_path.name}", 40)

    # 5. Découpe brute
    log("Découpe des clips...", 42)
    raw_clips = cut_all_clips(video_path, peaks, clips_dir)
    log(f"{len(raw_clips)} clips découpés", 44)

    # 6. Validation sémantique : snap sur fin de phrase
    snapped_clips = []  # (clip_path, segments, clip_start, clip_end)
    for i, (clip, peak) in enumerate(zip(raw_clips, peaks)):
        log(f"Validation sémantique clip {i+1}/{len(raw_clips)}...", 45 + i)
        segments = transcribe(clip)
        snapped_end = snap_to_sentence(peak["start"], peak["end"], segments)

        if abs(snapped_end - peak["end"]) > 0.5:
            log(f"  Clip {i+1} : end ajusté {peak['end']:.1f}s -> {snapped_end:.1f}s", 45 + i)
            snapped_path = clips_dir / f"clip_{i+1:02d}_snapped.mp4"
            cut_clip(video_path, peak["start"], snapped_end, snapped_path)
            snapped_clips.append((snapped_path, segments, peak["start"], snapped_end))
        else:
            snapped_clips.append((clip, segments, peak["start"], peak["end"]))

    # 7. Crop 9:16 + fond flou
    cropped = []  # (clip_path, segments, clip_start, clip_end)
    for i, (clip, segments, clip_start, clip_end) in enumerate(snapped_clips):
        log(f"Reformatage 9:16 clip {i+1}/{len(snapped_clips)}...", 50 + i * 2)
        out = work_dir / f"clip_{i+1:02d}_cropped.mp4"
        to_vertical_blur_bg(clip, out)
        cropped.append((out, segments, clip_start, clip_end))

    # 8. Titre + Sous-titres
    n = len(cropped)
    clips_meta = []
    for i, (clip, segments, clip_start, clip_end) in enumerate(cropped):
        base_pct = 60 + int(i / n * 35)
        plain_text = segments_to_plain_text(segments)

        log(f"Génération titres clip {i+1}/{n}...", base_pct)
        gen = generate_title(
            transcript=plain_text,
            video_title=info.get("title", ""),
            video_description=info.get("description", ""),
            uploader=info.get("uploader", ""),
            n_suggestions=3,
        )
        titles  = gen["titles"]
        caption = gen["caption"]
        log(f"Titre clip {i+1} : {titles[0]}", base_pct + 2)

        log(f"Diarization clip {i+1}/{n}...", base_pct + 3)
        speaker_segs = _try_diarize(clip, log)

        ass_path = work_dir / f"clip_{i+1:02d}.ass"
        build_ass(segments, ass_path, speaker_segs=speaker_segs)

        titled_path = work_dir / f"clip_{i+1:02d}_titled.mp4"
        overlay_title(clip, titles[0], titled_path)

        log(f"Incrustation sous-titres clip {i+1}/{n}...", base_pct + 5)
        clip_filename = f"clip_{i+1:02d}.mp4"
        final_path = final_dir / clip_filename
        burn_subtitles(titled_path, ass_path, final_path)

        clip_id = f"clip_{i+1:02d}"
        meta = {
            "clip_id": clip_id,
            "filename": clip_filename,
            "titles": titles,
            "rendered_title": titles[0],
            "caption": caption,
            "clip_start": clip_start,
            "clip_end": clip_end,
            "raw_video_path": str(video_path),
            "cropped_path": str(clip),
            "ass_path": str(ass_path),
            "titled_path": str(titled_path),
        }
        meta_path = work_dir / f"{clip_id}_meta.json"
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        clips_meta.append(meta)

    log(f"Pipeline terminé. {n} clips prêts.", 99)
    return clips_meta, info.get("title", "")


def reprocess_clip(
    clip_id: str,
    meta: dict,
    delta_start: float,
    delta_end: float,
    new_title: str,
    part_label: str = "",
    progress_callback=None,
) -> dict:
    """
    Re-découpe, re-transcrit, re-crop et re-rend un seul clip.

    Si delta_start == 0 et delta_end == 0 : chemin rapide (re-render titre seul,
    pas de re-découpe ni re-transcription).
    """
    def log(msg: str):
        if progress_callback:
            progress_callback(msg)

    # ── CHEMIN RAPIDE : seul le titre change ──────────────────
    if delta_start == 0.0 and delta_end == 0.0:
        work_dir = Path(meta["ass_path"]).parent
        final_dir = work_dir.parent / "final"
        cropped_path = Path(meta["cropped_path"])
        ass_path = Path(meta["ass_path"])
        titled_path = work_dir / f"{clip_id}_retitled.mp4"
        log("Rendu du nouveau titre...")
        overlay_title(cropped_path, new_title, titled_path, part_label=part_label)
        log("Incrustation des sous-titres...")
        final_path = final_dir / meta["filename"]
        burn_subtitles(titled_path, ass_path, final_path)
        log("Terminé.")
        return {**meta, "rendered_title": new_title, "titled_path": str(titled_path)}
    # (les sous-titres du chemin rapide conservent la diarization du fichier .ass existant)

    # ── CHEMIN COMPLET : re-découpe + re-transcription ────────
    raw_video = Path(meta["raw_video_path"])
    old_start = meta["clip_start"]
    old_end = meta["clip_end"]

    new_start = max(0.0, old_start - delta_start)
    intended_end = old_end + delta_end

    work_dir = Path(meta["ass_path"]).parent
    final_dir = work_dir.parent / "final"
    clips_dir = work_dir.parent / "clips"

    log(f"Re-découpe ({new_start:.1f}s → {intended_end:.1f}s)...")
    raw_clip = clips_dir / f"{clip_id}_recut_raw.mp4"
    cut_clip(raw_video, new_start, intended_end + 6.0, raw_clip)

    log("Transcription audio...")
    segments = transcribe(raw_clip)

    log("Snap sémantique sur fin de phrase...")
    # Tolérance dynamique : couvre toujours la plage d'extension + marge
    end_tolerance = max(EXTEND_SNAP_TOLERANCE, delta_end + 2.0)
    snapped_end = snap_to_sentence(
        new_start, intended_end, segments, tolerance=end_tolerance
    )

    # Snap du début sur un début de phrase si extension vers l'arrière
    if delta_start > 0:
        snapped_start = snap_start_to_sentence(new_start, old_start, segments)
        if snapped_start != new_start:
            log(f"Début ajusté : {new_start:.1f}s → {snapped_start:.1f}s")
            new_start = snapped_start

    if abs(snapped_end - intended_end) > 0.3:
        log(f"Fin ajustée : {intended_end:.1f}s → {snapped_end:.1f}s")
        final_cut = clips_dir / f"{clip_id}_recut_snapped.mp4"
        cut_clip(raw_video, new_start, snapped_end, final_cut)
    else:
        snapped_end = intended_end
        final_cut = raw_clip

    log("Reformatage 9:16 + fond flou...")
    cropped_path = work_dir / f"{clip_id}_recut_cropped.mp4"
    to_vertical_blur_bg(final_cut, cropped_path)

    log("Rendu du titre...")
    ass_path = work_dir / f"{clip_id}_recut.ass"
    speaker_segs = _try_diarize(final_cut)
    build_ass(segments, ass_path, speaker_segs=speaker_segs)

    titled_path = work_dir / f"{clip_id}_recut_titled.mp4"
    overlay_title(cropped_path, new_title, titled_path, part_label=part_label)

    log("Incrustation des sous-titres...")
    final_path = final_dir / meta["filename"]
    burn_subtitles(titled_path, ass_path, final_path)
    log("Terminé.")

    return {
        **meta,
        "clip_start": new_start,
        "clip_end": snapped_end,
        "rendered_title": new_title,
        "cropped_path": str(cropped_path),
        "ass_path": str(ass_path),
        "titled_path": str(titled_path),
    }


def _uniform_peaks(duration: float) -> list[dict]:
    segment = min(60, duration / 5)
    peaks = []
    for i in range(5):
        start = (duration / 5) * i + (duration / 5 - segment) / 2
        peaks.append({"start": start, "end": start + segment, "score": 0.5})
    return peaks
