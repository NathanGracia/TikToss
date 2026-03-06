"""
Téléchargement vidéo YouTube + extraction heatmap "Most Replayed"
"""
import json
import subprocess
import sys
from pathlib import Path

# yt-dlp via le module Python du venv (évite les problèmes de PATH sur Windows)
YT_DLP = [sys.executable, "-m", "yt_dlp"]


def download_video(url: str, output_dir: Path) -> Path:
    """Télécharge la vidéo en 1080p max. Retourne le chemin du fichier."""
    output_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(output_dir / "%(id)s.%(ext)s")

    cmd = [
        *YT_DLP,
        "--format", "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best",
        "--merge-output-format", "mp4",
        "--output", output_template,
        "--no-playlist",
        url,
    ]
    subprocess.run(cmd, check=True)

    # Trouve le fichier téléchargé
    mp4_files = list(output_dir.glob("*.mp4"))
    if not mp4_files:
        raise RuntimeError("Aucun fichier mp4 trouvé après téléchargement")
    return mp4_files[0]


def extract_heatmap(url: str) -> list[dict]:
    """
    Extrait les données 'Most Replayed' via yt-dlp.
    Retourne une liste de {start_time, end_time, value} normalisés 0-1.
    """
    cmd = [
        *YT_DLP,
        "--dump-json",
        "--no-download",
        url,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    info = json.loads(result.stdout)

    heatmap_raw = info.get("heatmap")
    if not heatmap_raw:
        return []

    # Normalise les valeurs entre 0 et 1
    max_val = max(h["value"] for h in heatmap_raw)
    if max_val == 0:
        return []

    return [
        {
            "start_time": h["start_time"],
            "end_time": h["end_time"],
            "value": h["value"] / max_val,
        }
        for h in heatmap_raw
    ]


def get_video_info(url: str) -> dict:
    """Retourne les métadonnées de base (titre, durée, id, description)."""
    cmd = [*YT_DLP, "--dump-json", "--no-download", url]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    info = json.loads(result.stdout)
    return {
        "id": info.get("id"),
        "title": info.get("title"),
        "duration": info.get("duration"),
        "uploader": info.get("uploader"),
        "description": info.get("description", ""),
    }
