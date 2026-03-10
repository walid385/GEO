"""Flask routes."""

import json
import threading
import time
import uuid

from flask import Blueprint, Response, render_template, request

from app import exporter

bp = Blueprint("main", __name__)

_INDEX = "index.html"
_jobs: dict[str, dict] = {}  # job_id → {total, done, zip, error}


def _lines(field: str) -> list[str]:
    return [l.strip() for l in request.form.get(field, "").splitlines() if l.strip()]


@bp.route("/", methods=["GET"])
def index():
    return render_template(_INDEX)


@bp.route("/fetch", methods=["POST"])
def fetch():
    space_ids = _lines("spaces")
    collection_ids = _lines("collections")

    if not space_ids and not collection_ids:
        return {"error": "Please enter at least one Space or Collection ID."}, 400

    job_id = str(uuid.uuid4())
    progress = {"total": 0, "done": 0, "zip": None, "error": None}
    _jobs[job_id] = progress

    def run():
        try:
            zip_buf = exporter.build_zip(space_ids, collection_ids, progress)
            progress["zip"] = zip_buf.read()
        except Exception as exc:
            progress["error"] = str(exc)

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job_id}


@bp.route("/stream/<job_id>", methods=["GET"])
def stream(job_id: str):
    def generate():
        while True:
            job = _jobs.get(job_id)
            if not job:
                yield f"data: {json.dumps({'error': 'Job not found'})}\n\n"
                return

            payload: dict = {"total": job["total"], "done": job["done"]}

            if job["error"]:
                payload["error"] = job["error"]
                yield f"data: {json.dumps(payload)}\n\n"
                return

            if job["zip"] is not None:
                payload["ready"] = True
                yield f"data: {json.dumps(payload)}\n\n"
                return

            yield f"data: {json.dumps(payload)}\n\n"
            time.sleep(0.4)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@bp.route("/download/<job_id>", methods=["GET"])
def download(job_id: str):
    job = _jobs.pop(job_id, None)
    if not job or not job["zip"]:
        return render_template(_INDEX, error="Export not ready or already downloaded.")
    return Response(
        job["zip"],
        mimetype="application/zip",
        headers={"Content-Disposition": "attachment; filename=gitbook-export.zip"},
    )
