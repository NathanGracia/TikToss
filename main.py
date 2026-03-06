"""
TikToss — Backend FastAPI
"""
import shutil
import time
import uuid
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import re as _re
from pipeline.runner import run_pipeline, reprocess_clip, WORK_DIR
from pipeline.titler import overlay_title
from pipeline.subtitler import burn_subtitles

app = FastAPI(title="TikToss")
app.mount("/static", StaticFiles(directory="static"), name="static")

jobs: dict[str, dict] = {}


class ProcessRequest(BaseModel):
    url: str
    trigger_threshold: float = 0.8
    sustain_threshold: float = 0.4


class BatchChange(BaseModel):
    clip_id: str
    title: str
    delta_start: float = 0.0
    delta_end: float = 0.0
    part_label: str = ""     # ex: "PARTIE 1/3", vide si pas de numérotation


class BatchApplyRequest(BaseModel):
    changes: list[BatchChange]


class FinalizeRequest(BaseModel):
    selections: list[dict]     # [{"clip_id": "clip_01", "title": "MON TITRE"}]
    add_parts: bool = False


@app.get("/")
def index():
    return FileResponse("static/index.html")


@app.post("/process")
def process(req: ProcessRequest, background_tasks: BackgroundTasks):
    job_id = str(uuid.uuid4())[:8]
    jobs[job_id] = {
        "status": "pending",
        "message": "En attente...",
        "progress": 0,
        "clips": [],
        "start_time": time.time(),
        "log": [],
    }

    def run():
        try:
            jobs[job_id]["status"] = "running"

            def on_progress(msg: str, pct: int):
                jobs[job_id]["message"] = msg
                jobs[job_id]["progress"] = pct
                jobs[job_id]["log"].append({
                    "msg": msg,
                    "pct": pct,
                    "t": round(time.time() - jobs[job_id]["start_time"]),
                })

            clips_meta, video_title = run_pipeline(
                job_id, req.url,
                trigger_threshold=req.trigger_threshold,
                sustain_threshold=req.sustain_threshold,
                progress_callback=on_progress,
            )
            jobs[job_id]["clips"] = clips_meta
            jobs[job_id]["video_title"] = video_title
            jobs[job_id]["status"] = "review"
            jobs[job_id]["message"] = "Clips prêts pour revue !"
            jobs[job_id]["progress"] = 100
        except Exception as e:
            jobs[job_id]["status"] = "error"
            jobs[job_id]["message"] = str(e)

    background_tasks.add_task(run)
    return {"job_id": job_id}


@app.get("/status/{job_id}")
def status(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, "Job introuvable")
    job = jobs[job_id]
    return {
        "status": job["status"],
        "message": job["message"],
        "progress": job["progress"],
        "clips": job.get("clips", []),
        "elapsed": round(time.time() - job["start_time"]),
        "log": job.get("log", []),
    }


@app.get("/preview/{job_id}/{filename}")
def preview(
    job_id: str,
    filename: str,
    download: bool = Query(False),
):
    if job_id not in jobs:
        raise HTTPException(404, "Job introuvable")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(400, "Nom de fichier invalide")
    final_path = WORK_DIR / job_id / "final" / filename
    if not final_path.exists():
        raise HTTPException(404, "Fichier introuvable")
    headers = {}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return FileResponse(str(final_path), media_type="video/mp4", headers=headers)


@app.post("/apply-batch/{job_id}")
def apply_batch(job_id: str, req: BatchApplyRequest, background_tasks: BackgroundTasks):
    """Lance le retraitement en arrière-plan. Poller /apply-status/{job_id}."""
    if job_id not in jobs:
        raise HTTPException(404, "Job introuvable")
    job = jobs[job_id]
    if job["status"] not in ("review", "done"):
        raise HTTPException(400, "Clips pas encore prêts")

    n = len(req.changes)
    job["apply"] = {
        "status": "running",
        "progress": 0,
        "message": f"0 / {n} clip(s) traité(s)",
        "log": [],
        "results": [],
        "total": n,
        "done_count": 0,
        "start_time": time.time(),
    }

    def run():
        meta_list  = job["clips"]
        meta_by_id = {c["clip_id"]: c for c in meta_list}
        results    = []

        for i, change in enumerate(req.changes):
            cid  = change.clip_id
            meta = meta_by_id.get(cid)
            if not meta:
                continue

            new_title = change.title.strip().upper() or meta["rendered_title"]
            fast = (change.delta_start == 0.0 and change.delta_end == 0.0)
            job["apply"]["message"] = (
                f"Clip {i+1}/{n} — {'Titre seul' if fast else 'Re-découpe complète'}"
            )

            def on_step(msg, _i=i):
                entry = {
                    "msg": f"[clip {_i+1}/{n}] {msg}",
                    "t": round(time.time() - job["apply"]["start_time"]),
                }
                job["apply"]["log"].append(entry)
                job["apply"]["message"] = entry["msg"]

            try:
                updated = reprocess_clip(
                    clip_id=cid,
                    meta=meta,
                    delta_start=change.delta_start,
                    delta_end=change.delta_end,
                    new_title=new_title,
                    part_label=change.part_label,
                    progress_callback=on_step,
                )
            except Exception as e:
                job["apply"]["status"] = "error"
                job["apply"]["message"] = f"Erreur clip {cid} : {e}"
                return

            meta_by_id[cid] = updated
            results.append({
                "clip_id": cid,
                "rendered_title": updated["rendered_title"],
                "clip_start": updated["clip_start"],
                "clip_end": updated["clip_end"],
            })
            job["apply"]["done_count"] = i + 1
            job["apply"]["progress"]   = int((i + 1) / n * 100)

        job["clips"]           = [meta_by_id.get(c["clip_id"], c) for c in meta_list]
        job["apply"]["status"] = "done"
        job["apply"]["results"] = results
        job["apply"]["progress"] = 100
        job["apply"]["message"] = f"{n} clip(s) traité(s)."

    background_tasks.add_task(run)
    return {"status": "started"}


@app.get("/apply-status/{job_id}")
def apply_status(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, "Job introuvable")
    apply = jobs[job_id].get("apply", {"status": "idle"})
    elapsed = 0
    if "start_time" in apply:
        elapsed = round(time.time() - apply["start_time"])
    return {**apply, "elapsed": elapsed}


@app.post("/finalize/{job_id}")
def finalize(job_id: str, req: FinalizeRequest):
    if job_id not in jobs:
        raise HTTPException(404, "Job introuvable")
    job = jobs[job_id]
    if job["status"] not in ("review", "done"):
        raise HTTPException(400, "Clips pas encore prêts")

    work_dir = WORK_DIR / job_id / "work"
    final_dir = WORK_DIR / job_id / "final"
    export_dir = WORK_DIR / job_id / "export"
    export_dir.mkdir(exist_ok=True)

    meta_by_id = {c["clip_id"]: c for c in job["clips"]}
    n = len(req.selections)

    for i, sel in enumerate(req.selections):
        clip_id = sel["clip_id"]
        new_title = sel.get("title", "").strip().upper()
        meta = meta_by_id.get(clip_id)
        if not meta:
            continue

        rendered_title = meta.get("rendered_title", "")
        final_src = final_dir / meta["filename"]
        export_path = export_dir / meta["filename"]

        if req.add_parts:
            effective_title = f"{new_title}\nP.{i+1}/{n}"
        else:
            effective_title = new_title

        needs_rerender = req.add_parts or (new_title != rendered_title)

        if needs_rerender:
            from pathlib import Path as _Path
            cropped_path = _Path(meta["cropped_path"])
            ass_path = _Path(meta["ass_path"])
            titled_path = work_dir / f"{clip_id}_final_titled.mp4"
            overlay_title(cropped_path, effective_title, titled_path)
            burn_subtitles(titled_path, ass_path, export_path)
        else:
            shutil.copy2(str(final_src), str(export_path))

    raw_title = job.get("video_title", "")
    safe_title = _re.sub(r"[^\w\s-]", "", raw_title).strip()[:40].replace(" ", "_")
    zip_name = f"tiktoss_{safe_title}_{job_id}" if safe_title else f"tiktoss_{job_id}"
    zip_base = str(WORK_DIR / job_id / zip_name)
    archive = shutil.make_archive(zip_base, "zip", str(export_dir))
    jobs[job_id]["status"] = "done"
    jobs[job_id]["archive"] = archive
    jobs[job_id]["zip_name"] = zip_name + ".zip"
    return {"download_url": f"/download/{job_id}"}


@app.get("/download/{job_id}")
def download(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, "Job introuvable")
    job = jobs[job_id]
    archive = job.get("archive")
    if not archive or not Path(archive).exists():
        raise HTTPException(400, "Archive pas encore générée — finalisez d'abord")
    filename = job.get("zip_name", f"tiktoss_{job_id}.zip")
    return FileResponse(archive, filename=filename, media_type="application/zip")
