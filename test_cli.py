"""Test CLI du pipeline complet"""
import sys
from pathlib import Path
from pipeline.downloader import get_video_info, extract_heatmap, download_video
from pipeline.cutter import detect_peaks, cut_all_clips
from pipeline.cropper import to_vertical_blur_bg
from pipeline.transcriber import transcribe, segments_to_plain_text
from pipeline.titler import generate_title, overlay_title
from pipeline.subtitler import build_ass, burn_subtitles
from pipeline.sponsorblock import get_blocked_segments, filter_peaks

URL = sys.argv[1] if len(sys.argv) > 1 else "https://www.youtube.com/watch?v=827UKoFqrhQ"
JOB_DIR = Path("outputs/test")
RAW_DIR = JOB_DIR / "raw"
CLIPS_DIR = JOB_DIR / "clips"
WORK_DIR = JOB_DIR / "work"   # clips après crop, avant sous-titres
FINAL_DIR = JOB_DIR / "final"

for d in [RAW_DIR, CLIPS_DIR, WORK_DIR, FINAL_DIR]:
    d.mkdir(parents=True, exist_ok=True)

print("=== 1. Metadonnees ===")
info = get_video_info(URL)
print(f"Titre : {info['title']}")
print(f"Duree : {info['duration']}s")

print("\n=== 2. Heatmap + Detection pics ===")
heatmap = extract_heatmap(URL)
peaks = detect_peaks(heatmap)
print(f"Pics bruts : {len(peaks)}")

print("\n=== 2b. SponsorBlock ===")
blocked = get_blocked_segments(info["id"])
print(f"Segments bloques : {len(blocked)}")
for s in blocked:
    print(f"  [{s['category']}] {s['start']:.1f}s -> {s['end']:.1f}s")
peaks = filter_peaks(peaks, blocked)
print(f"Pics apres filtrage : {len(peaks)}")
for i, p in enumerate(peaks):
    print(f"  Clip {i+1}: {p['start']:.1f}s -> {p['end']:.1f}s (score={p['score']:.2f})")

# Cherche le fichier deja telecharge
existing = list(RAW_DIR.glob("*.mp4"))
if existing:
    video_path = existing[0]
    print(f"\n=== 3. Fichier existant : {video_path.name} ===")
else:
    print("\n=== 3. Telechargement ===")
    video_path = download_video(URL, RAW_DIR)

print("\n=== 4. Decoupe ===")
raw_clips = cut_all_clips(video_path, peaks, CLIPS_DIR)
print(f"Clips bruts : {[c.name for c in raw_clips]}")

print("\n=== 5. Crop 9:16 + fond flou ===")
cropped_clips = []
for i, clip in enumerate(raw_clips):
    out = WORK_DIR / f"clip_{i+1:02d}_cropped.mp4"
    print(f"  Clip {i+1}...", end=" ", flush=True)
    to_vertical_blur_bg(clip, out)
    cropped_clips.append(out)
    print("OK")

print("\n=== 6. Transcription + Titre + Sous-titres ===")
for i, clip in enumerate(cropped_clips):
    print(f"\n  -- Clip {i+1} --")

    # Transcription
    print("  Transcription...", end=" ", flush=True)
    segments = transcribe(clip)
    plain_text = segments_to_plain_text(segments)
    print(f"OK ({len(plain_text)} chars)")
    print(f"  Texte : {plain_text[:120]}...")

    # Titre
    print("  Titre Claude...", end=" ", flush=True)
    title = generate_title(
        transcript=plain_text,
        video_title=info.get("title", ""),
        video_description=info.get("description", ""),
        uploader=info.get("uploader", ""),
    )
    print(f"OK -> '{title}'")

    # Sous-titres .ASS
    ass_path = WORK_DIR / f"clip_{i+1:02d}.ass"
    build_ass(segments, ass_path)
    print(f"  ASS genere : {ass_path.name}")

    # Overlay titre sur le clip croppé
    titled_path = WORK_DIR / f"clip_{i+1:02d}_titled.mp4"
    overlay_title(clip, title, titled_path)

    # Burn sous-titres sur le clip avec titre
    final_path = FINAL_DIR / f"clip_{i+1:02d}.mp4"
    burn_subtitles(titled_path, ass_path, final_path)
    print(f"  Final : {final_path.name} ({final_path.stat().st_size // 1024}KB)")

print(f"\n=== DONE : {FINAL_DIR} ===")
