# GEO — Gitbook Export Orchestrator

Python + Flask web app that exports Gitbook Spaces and Collections to Markdown files,
packaged as a downloadable ZIP.

---

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Set your API key
cp .env.example .env
# Edit .env and set GITBOOK_API_KEY=<your key>

# 3. Run
python run.py
# → http://localhost:5000
```

Upload a `.txt` or `.json` file with Space/Collection IDs and click **Export**.

---

## Architecture

```
app/
├── __init__.py      Flask app factory (loads .env, registers blueprint)
├── routes.py        HTTP routes: GET / and POST /fetch
├── gitbook.py       Gitbook REST API client (all API calls live here)
├── exporter.py      Builds in-memory ZIP of Markdown files
└── templates/
    └── index.html   Single-page upload UI
run.py               Entry point
```

---

## Key Files

| File | Purpose |
|------|---------|
| `app/gitbook.py` | All Gitbook API calls. Add new endpoints here. |
| `app/exporter.py` | `build_zip()` orchestrates the export. `export_space()` handles one space. |
| `app/routes.py` | `_parse_ids()` parses the uploaded file. `fetch()` is the main handler. |
| `app/templates/index.html` | Self-contained upload UI (no JS framework). |

---

## Input File Formats

**`ids.txt`** — one ID per line:
```
space:ABC123
collection:XYZ456
space:DEF789
# lines starting with # are ignored
```

**`ids.json`**:
```json
{ "spaces": ["ABC123", "DEF789"], "collections": ["XYZ456"] }
```

Lines without a prefix in `.txt` files are treated as Space IDs.

---

## Gitbook API

- **Base URL**: `https://api.gitbook.com/v1`
- **Auth**: `Authorization: Bearer <GITBOOK_API_KEY>`
- **Key endpoints** (see `app/gitbook.py`):
  - `GET /spaces/{id}` — space metadata
  - `GET /spaces/{id}/content` — page tree
  - `GET /spaces/{id}/content/page/{pageId}` — single page with markdown
  - `GET /collections/{id}` — collection metadata
  - `GET /collections/{id}/spaces` — paginated list of spaces in collection
- **Docs**: https://gitbook.com/docs/developers/gitbook-api/overview

---

## Extension Points

### Add a new output format (e.g. JSON)
Use `/add-exporter` or manually:
1. Add a function in `app/exporter.py` alongside `build_zip()`
2. Add a `?format=json` query param check in `app/routes.py`'s `fetch()` route
3. Update `index.html` to expose the format selector

### Add a new API method
1. Add the function to `app/gitbook.py` following the existing `_get()` pattern
2. The `_get()` helper handles auth, retries, and 429 backoff automatically

### Add a new input format (e.g. CSV)
1. Extend `_parse_ids()` in `app/routes.py`
2. Add the new extension to the `accept` attribute in `index.html`

---

## Available Slash Commands

- `/fetch` — run a fetch from the terminal without the web UI
- `/add-exporter` — scaffold a new output format

---

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `GITBOOK_API_KEY` | Yes | Personal API token from Gitbook Developer settings |
