"""
Reformatage 9:16 (1080x1920) avec fond flou gaussien.

Technique :
  - Background : vidéo source scalée pour remplir 1080x1920 + gblur fort
  - Foreground : vidéo source letterboxée (ratio conservé) centrée par-dessus
  Résultat : pas de bandes noires, les couleurs de la vidéo remplissent le cadre.
"""
import subprocess
from pathlib import Path


TARGET_W = 1080
TARGET_H = 1920
BLUR_SIGMA = 30       # intensité du flou gaussien du fond
FG_SCALE = 1.5       # légère marge sur les bords du foreground (dezoom)


def to_vertical_blur_bg(clip_path: Path, output_path: Path) -> Path:
    """
    Convertit un clip 16:9 en 9:16 avec fond flou.
    Une seule passe FFmpeg via filter_complex.
    """
    # Background : scale pour remplir 1080x1920 (crop si nécessaire) + blur
    # Foreground : scale pour tenir dans 1080 de large en conservant le ratio
    fg_w = int(TARGET_W * FG_SCALE)
    # force fg_w pair (requis par libx264)
    fg_w = fg_w if fg_w % 2 == 0 else fg_w - 1

    filter_complex = (
        # BG : remplit tout le cadre puis flou
        f"[0:v]scale={TARGET_W}:{TARGET_H}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_W}:{TARGET_H},"
        f"gblur=sigma={BLUR_SIGMA}[bg];"
        # FG : scale à fg_w de large, hauteur auto (ratio conservé), toujours pair
        f"[0:v]scale={fg_w}:trunc(ow/a/2)*2[fg];"
        # Overlay centré
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2[out]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-i", str(clip_path),
        "-filter_complex", filter_complex,
        "-map", "[out]",
        "-map", "0:a",
        "-c:v", "libx264", "-crf", "18", "-preset", "fast",
        "-c:a", "aac", "-b:a", "192k",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return output_path
