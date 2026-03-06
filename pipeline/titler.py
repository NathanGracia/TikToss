"""
Génération d'un titre accrocheur via Claude Haiku + incrustation Pillow/FFmpeg.

Deux boxes superposées en un seul pass :
  - Titre    : rectangle rouge arrondi, texte blanc, 15% depuis le haut
  - Partie   : rectangle blanc arrondi, texte noir, 9% depuis le bas  (optionnel)
"""
import os
import subprocess
import tempfile
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFont

load_dotenv()

TARGET_W = 1080
TARGET_H = 1920

FONT_PATH     = Path("fonts/Montserrat-ExtraBold.ttf")
FONT_FALLBACK = Path("C:/Windows/Fonts/impact.ttf")

# ── TITRE (haut, rouge) ───────────────────────────────────────
TITLE_FONT_SIZE  = 68
TITLE_PADDING_X  = 36
TITLE_PADDING_Y  = 20
TITLE_CORNER_R   = 22
TITLE_BG_COLOR   = (220, 30, 30, 230)       # rouge semi-transparent
TITLE_TEXT_COLOR = (255, 255, 255, 255)
TITLE_CENTER_Y   = int(TARGET_H * 0.15)     # 15% depuis le haut

# ── PARTIE (bas, blanc) ───────────────────────────────────────
PART_FONT_SIZE   = 52
PART_PADDING_X   = 32
PART_PADDING_Y   = 16
PART_CORNER_R    = 18
PART_BG_COLOR    = (255, 255, 255, 235)     # blanc semi-transparent
PART_TEXT_COLOR  = (0, 0, 0, 255)
PART_CENTER_Y    = int(TARGET_H * 0.91)     # 9% depuis le bas (sous les sous-titres)

WRAP_CHARS   = 25
LINE_SPACING = 10


def _get_font(size: int) -> ImageFont.FreeTypeFont:
    path = FONT_PATH if FONT_PATH.exists() else FONT_FALLBACK
    return ImageFont.truetype(str(path), size)


def _wrap(text: str) -> list[str]:
    """Wrap sur espaces, respecte les \\n explicites."""
    import textwrap
    lines = []
    for part in text.split("\n"):
        part = part.strip()
        if part:
            lines.extend(textwrap.wrap(part, width=WRAP_CHARS) or [part])
    return lines or [text]


def _draw_box(
    draw: ImageDraw.ImageDraw,
    canvas_w: int,
    text: str,
    center_y: int,
    font: ImageFont.FreeTypeFont,
    bg_color: tuple,
    text_color: tuple,
    padding_x: int,
    padding_y: int,
    corner_r: int,
) -> None:
    """Dessine un rectangle arrondi centré horizontalement à center_y."""
    lines = _wrap(text)

    dummy = Image.new("RGBA", (1, 1))
    dummy_draw = ImageDraw.Draw(dummy)
    bboxes  = [dummy_draw.textbbox((0, 0), l, font=font) for l in lines]
    widths  = [b[2] - b[0] for b in bboxes]
    heights = [b[3] - b[1] for b in bboxes]

    text_w = max(widths)
    text_h = sum(heights) + LINE_SPACING * (len(lines) - 1)

    rect_w = text_w + padding_x * 2
    rect_h = text_h + padding_y * 2
    rect_x = (canvas_w - rect_w) // 2
    rect_y = center_y - rect_h // 2

    draw.rounded_rectangle(
        [rect_x, rect_y, rect_x + rect_w, rect_y + rect_h],
        radius=corner_r,
        fill=bg_color,
    )

    cursor_y = rect_y + padding_y
    for line, bbox, lw, lh in zip(lines, bboxes, widths, heights):
        tx = rect_x + padding_x + (text_w - lw) // 2 - bbox[0]
        ty = cursor_y - bbox[1]
        draw.text((tx, ty), line, font=font, fill=text_color)
        cursor_y += lh + LINE_SPACING


def _render_overlays(title: str, part_label: str, canvas_w: int, canvas_h: int) -> Image.Image:
    """Génère un canvas RGBA transparent avec titre (haut) et, si fourni, partie (bas)."""
    img  = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    _draw_box(
        draw, canvas_w, title, TITLE_CENTER_Y,
        _get_font(TITLE_FONT_SIZE),
        TITLE_BG_COLOR, TITLE_TEXT_COLOR,
        TITLE_PADDING_X, TITLE_PADDING_Y, TITLE_CORNER_R,
    )

    if part_label:
        _draw_box(
            draw, canvas_w, part_label, PART_CENTER_Y,
            _get_font(PART_FONT_SIZE),
            PART_BG_COLOR, PART_TEXT_COLOR,
            PART_PADDING_X, PART_PADDING_Y, PART_CORNER_R,
        )

    return img


def overlay_title(
    clip_path: Path,
    title: str,
    output_path: Path,
    part_label: str = "",
) -> Path:
    """
    Incruste titre (+ partie optionnelle) sur le clip en un seul pass FFmpeg.
    """
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        overlay_path = f.name

    try:
        img = _render_overlays(title, part_label, TARGET_W, TARGET_H)
        img.save(overlay_path, "PNG")

        cmd = [
            "ffmpeg", "-y",
            "-i", str(clip_path),
            "-i", overlay_path,
            "-filter_complex", "[0:v][1:v]overlay=0:0[out]",
            "-map", "[out]",
            "-map", "0:a",
            "-c:v", "libx264", "-crf", "18", "-preset", "fast",
            "-c:a", "copy",
            str(output_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True)
    finally:
        Path(overlay_path).unlink(missing_ok=True)

    return output_path


# ── GÉNÉRATION DE TITRE (Claude) ─────────────────────────────

def generate_title(
    transcript: str,
    video_title: str = "",
    video_description: str = "",
    uploader: str = "",
    n_suggestions: int = 3,
) -> dict:
    """
    Appelle Claude Haiku pour générer titres + caption TikTok.
    Retourne {"titles": list[str], "caption": str}
    """
    import re
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    context_block = ""
    if video_title:
        context_block += f"- Titre YouTube : {video_title}\n"
    if uploader:
        context_block += f"- Chaîne : {uploader}\n"
    if video_description:
        context_block += f"- Description : {video_description[:400]}\n"

    credit_line = ""
    if video_title and uploader:
        credit_line = f"Extrait de \"{video_title}\" - {uploader}"
    elif video_title:
        credit_line = f"Extrait de \"{video_title}\""

    prompt = "Tu es un expert en création de contenu TikTok viral francophone.\n\n"
    if context_block:
        prompt += f"Contexte de la vidéo source :\n{context_block}\n"

    prompt += (
        f"Transcription exacte de CE clip spécifique :\n\"{transcript}\"\n\n"
        f"Ta mission : générer {n_suggestions} titres ET une description TikTok pour ce clip.\n\n"
        f"FORMAT DE RÉPONSE (respecte exactement cette structure) :\n"
        f"TITRES:\n"
        f"[titre 1]\n"
        f"[titre 2]\n"
        f"[titre 3]\n"
        f"CAPTION:\n"
        f"[description 2-3 lignes accrocheuses sur CE clip]\n"
        f"[hashtags pertinents]\n\n"
        "Règles TITRES :\n"
        "- Parle de CE QUI SE PASSE dans ce clip précis\n"
        "- Maximum 35 caractères\n"
        "- Crée curiosité ou émotion\n"
        "- Pas de hashtags, pas d'emojis, pas de ponctuation finale\n\n"
        "Règles CAPTION :\n"
        "- 2-3 lignes max, accrocheur, en français\n"
        "- Termine avec 10-15 hashtags pertinents (français + anglais)\n"
        "- Inclure #fyp #pourtoi parmi les hashtags\n"
        "- Pas de crédit dans la caption (il sera ajouté automatiquement)"
    )

    message = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=400,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = message.content[0].text.strip()
    emoji_re = re.compile(r"[\U00002600-\U000027BF\U0001F000-\U0001FFFF]")

    # Parse titres
    titles = []
    caption_lines = []
    section = None
    for line in raw.splitlines():
        line_stripped = line.strip()
        if line_stripped.upper().startswith("TITRES"):
            section = "titles"
            continue
        if line_stripped.upper().startswith("CAPTION"):
            section = "caption"
            continue
        if section == "titles" and line_stripped:
            t = re.sub(r"^[\d]+[.)]\s*", "", line_stripped)
            t = re.sub(r"^[-*]\s*", "", t)
            t = emoji_re.sub("", t).strip().upper()
            if t:
                titles.append(t)
        elif section == "caption" and line_stripped:
            caption_lines.append(line_stripped)

    titles = (titles or ["CLIP VIRAL"])[:n_suggestions]

    # Assemble caption : description + crédit + hashtags
    # On sépare les lignes hashtags des lignes description
    desc_lines = [l for l in caption_lines if not l.startswith("#")]
    hashtag_lines = [l for l in caption_lines if l.startswith("#")]
    caption_parts = []
    if desc_lines:
        caption_parts.append("\n".join(desc_lines))
    if credit_line:
        caption_parts.append(f"📺 {credit_line}")
    if hashtag_lines:
        caption_parts.append(" ".join(hashtag_lines))
    else:
        caption_parts.append("#fyp #pourtoi #viral")

    caption = "\n\n".join(caption_parts)

    return {"titles": titles, "caption": caption}
