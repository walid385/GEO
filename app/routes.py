"""Flask routes — unified doc fetcher UI."""

import json
import logging
import os
import threading
import time
import uuid

from flask import Blueprint, Response, render_template, request, jsonify

from app import exporter
from app.importer import import_zip
from app.web_fetcher import load_web_sources

bp = Blueprint("main", __name__)
log = logging.getLogger("routes")

_INDEX = "index.html"
_jobs: dict[str, dict] = {}  # job_id → {total, done, zip, error, saved, mode}


def _lines(field: str) -> list[str]:
    return [l.strip() for l in request.form.get(field, "").splitlines() if l.strip()]


@bp.route("/", methods=["GET"])
def index():
    sources = load_web_sources()
    return render_template(_INDEX, web_sources=sources)


# ---------------------------------------------------------------------------
# GitBook — ZIP download (existing)
# ---------------------------------------------------------------------------

@bp.route("/fetch", methods=["POST"])
def fetch():
    space_ids = _lines("spaces")
    collection_ids = _lines("collections")
    save_to_vault = request.form.get("save_to_vault") == "on"

    if not space_ids and not collection_ids:
        return {"error": "Please enter at least one Space or Collection ID."}, 400

    job_id = str(uuid.uuid4())
    progress = {"total": 0, "done": 0, "zip": None, "error": None, "saved": None, "mode": "vault" if save_to_vault else "zip"}
    _jobs[job_id] = progress

    def run():
        try:
            if save_to_vault:
                saved = exporter.save_to_vault(space_ids, collection_ids, progress)
                progress["saved"] = saved
            else:
                zip_buf = exporter.build_zip(space_ids, collection_ids, progress)
                progress["zip"] = zip_buf.read()
        except Exception as exc:
            log.error("GitBook fetch error: %s", exc)
            progress["error"] = str(exc)

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job_id}


# ---------------------------------------------------------------------------
# Web URLs — fetch specific pages
# ---------------------------------------------------------------------------

@bp.route("/fetch-web", methods=["POST"])
def fetch_web():
    source_name = request.form.get("source_name", "").strip()
    urls = _lines("urls")
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "").strip()

    if not source_name:
        return {"error": "Please select a source."}, 400
    if not urls:
        return {"error": "Please enter at least one URL."}, 400
    if not username or not password:
        # Try environment variables
        prefix = f"DOC_FETCHER_{source_name.upper().replace('-', '_')}"
        username = username or os.environ.get(f"{prefix}_USER", "")
        password = password or os.environ.get(f"{prefix}_PASS", "")

    job_id = str(uuid.uuid4())
    progress = {"total": 0, "done": 0, "zip": None, "error": None, "saved": None, "mode": "web"}
    _jobs[job_id] = progress

    def run():
        try:
            from app.web_fetcher import fetch_urls
            saved = fetch_urls(
                source_name=source_name,
                urls=urls,
                username=username,
                password=password,
                progress=progress,
            )
            progress["saved"] = saved
        except Exception as exc:
            log.error("Web fetch error: %s", exc)
            progress["error"] = str(exc)

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job_id}


# ---------------------------------------------------------------------------
# ZIP Import
# ---------------------------------------------------------------------------

@bp.route("/import-zip", methods=["POST"])
def import_zip_route():
    name = request.form.get("import_name", "").strip()
    file = request.files.get("zip_file")

    if not name:
        return {"error": "Please enter a name for this import."}, 400
    if not file or not file.filename:
        return {"error": "Please upload a ZIP file."}, 400

    zip_data = file.read()

    job_id = str(uuid.uuid4())
    progress = {"total": 0, "done": 0, "zip": None, "error": None, "saved": None, "mode": "import"}
    _jobs[job_id] = progress

    def run():
        try:
            saved = import_zip(zip_data, name, progress)
            progress["saved"] = saved
        except Exception as exc:
            log.error("Import error: %s", exc)
            progress["error"] = str(exc)

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job_id}


# ---------------------------------------------------------------------------
# API: list web sources
# ---------------------------------------------------------------------------

@bp.route("/sources", methods=["GET"])
def list_sources():
    sources = load_web_sources()
    return jsonify([{"name": s["name"], "base_url": s.get("base_url", "")} for s in sources])


# ---------------------------------------------------------------------------
# SSE progress stream (shared by all job types)
# ---------------------------------------------------------------------------

@bp.route("/stream/<job_id>", methods=["GET"])
def stream(job_id: str):
    def generate():
        while True:
            job = _jobs.get(job_id)
            if not job:
                yield f"data: {json.dumps({'error': 'Job not found'})}\n\n"
                return

            payload: dict = {"total": job["total"], "done": job["done"], "mode": job.get("mode", "zip")}

            if job["error"]:
                payload["error"] = job["error"]
                yield f"data: {json.dumps(payload)}\n\n"
                return

            if job["zip"] is not None or job["saved"] is not None:
                payload["ready"] = True
                if job["saved"]:
                    payload["saved_count"] = len(job["saved"])
                yield f"data: {json.dumps(payload)}\n\n"
                return

            yield f"data: {json.dumps(payload)}\n\n"
            time.sleep(0.4)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# ZIP download (for GitBook ZIP mode only)
# ---------------------------------------------------------------------------

@bp.route("/download/<job_id>", methods=["GET"])
def download(job_id: str):
    job = _jobs.pop(job_id, None)
    if not job or not job["zip"]:
        return render_template(_INDEX, error="Export not ready or already downloaded.", web_sources=load_web_sources())
    return Response(
        job["zip"],
        mimetype="application/zip",
        headers={"Content-Disposition": "attachment; filename=gitbook-export.zip"},
    )
