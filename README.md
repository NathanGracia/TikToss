# TikToss

Paste a YouTube URL, get TikTok-ready clips.

TikToss is a local pipeline that automatically extracts the most engaging moments from a YouTube video, reformats them to 9:16, adds AI-generated titles, styled subtitles with speaker colors, and packages everything in a zip ready to post.

---

## Features

- **Smart clip detection** — hysteresis algorithm on YouTube's "Most Replayed" heatmap (trigger + sustain thresholds)
- **SponsorBlock filtering** — auto-removes sponsor segments, outros, and self-promo
- **9:16 reformatting** — source video centered on a gaussian-blurred background, no aggressive crop
- **Subtitles** — faster-whisper transcription, grouped by logical phrases (3-5 words), TikTok-style ASS rendering
- **Speaker colors** — pyannote diarization assigns a distinct color per speaker in the subtitles
- **AI titles** — Claude Haiku generates 3 title suggestions per clip based on the transcript and video context
- **Human review UI** — preview clips, pick a title, adjust clip duration with semantic snap (no mid-sentence cuts), number parts
- **TikTok captions** — ready-to-copy description + hashtags + source credit generated per clip
- **Job history** — localStorage-based history with resume support

---

## Stack

| Layer | Technology |
|---|---|
| Backend | FastAPI |
| Frontend | Vanilla HTML/JS |
| Download | yt-dlp |
| Editing | FFmpeg |
| Transcription | faster-whisper (GPU, float16) |
| Diarization | pyannote.audio 3.x (GPU) |
| Subtitles | pysubs2 (.ASS) |
| Title generation | Claude API (claude-haiku-4-5) |
| Overlay rendering | Pillow |
| Sponsor filtering | SponsorBlock API |

---

## Requirements

- Python 3.11+
- CUDA GPU (developed on RTX 5070 — PyTorch nightly required for Blackwell sm_120, see below)
- FFmpeg in PATH
- [Anthropic API key](https://console.anthropic.com/)
- [Hugging Face token](https://huggingface.co/settings/tokens) with access to gated models

---

## Installation

```bash
git clone https://github.com/NathanGracia/TikToss
cd TikToss

python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # Linux / macOS
```

**PyTorch — install before requirements.txt:**

```bash
# RTX 50xx (Blackwell sm_120) — requires nightly
pip install --pre torch torchvision torchaudio --index-url https://download.pytorch.org/whl/nightly/cu128

# RTX 30xx / 40xx — stable
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu126
```

```bash
pip install -r requirements.txt
```

---

## Configuration

Copy `.env.example` to `.env` and fill in your keys:

```
ANTHROPIC_API_KEY=sk-ant-...
HF_TOKEN=hf_...
```

**Hugging Face — accept model terms** (one-time, required for speaker diarization):
- [pyannote/speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)
- [pyannote/speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1)

> If `HF_TOKEN` is absent or models unavailable, diarization is silently skipped and subtitles default to white.

**Custom font (optional):** drop `Montserrat-ExtraBold.ttf` in `fonts/`. Falls back to Impact.

---

## Usage

```bash
uvicorn main:app --reload
```

Open [http://localhost:8000](http://localhost:8000).

1. **Paste a YouTube URL** and adjust detection thresholds
2. **Wait** — the pipeline runs fully locally on your GPU (~5-15 min depending on video length)
3. **Review clips** — pick titles, trim/extend duration, enable part numbering
4. **Apply changes** if needed, then **download the zip**
5. **Copy captions** — per-clip TikTok descriptions with hashtags and source credit, ready to paste

---

## Project Structure

```
tiktoss/
├── main.py                  # FastAPI entry point + API routes
├── pipeline/
│   ├── downloader.py        # yt-dlp: download + heatmap + metadata
│   ├── cutter.py            # Hysteresis peak detection + FFmpeg cut + semantic snap
│   ├── cropper.py           # 9:16 reformat with gaussian blur background
│   ├── transcriber.py       # faster-whisper GPU transcription (word timestamps)
│   ├── subtitler.py         # .ASS generation, phrase grouping, speaker colors
│   ├── diarizer.py          # pyannote speaker diarization
│   ├── titler.py            # Claude Haiku title + caption generation + Pillow overlay
│   ├── sponsorblock.py      # SponsorBlock API filter
│   └── runner.py            # Pipeline orchestrator + per-clip reprocessing
├── static/
│   └── index.html           # 3-phase UI: form / progress / review
├── fonts/                   # Optional custom fonts (Montserrat-ExtraBold.ttf)
├── .env.example
└── requirements.txt
```

---

## Detection Tuning

| Parameter | Default | Effect |
|---|---|---|
| Trigger | 0.80 | Minimum heatmap score to open a segment. Lower = more clips. |
| Sustain | 0.40 | Minimum score to keep the segment open. Lower = longer clips. |

For videos without a "Most Replayed" heatmap, the pipeline falls back to 5 uniform segments.

Clips are always snapped to natural sentence boundaries after transcription — no mid-sentence cuts.

---

## Notes

- French language only for transcription and AI generation (configurable in `transcriber.py` and `titler.py`)
- No auto-posting — clips are exported as local files only
- Processes one URL at a time
- DMCA/ContentID risk on source content is known and accepted
