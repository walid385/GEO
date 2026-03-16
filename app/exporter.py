"""Markdown + ZIP exporter — supports ZIP download and save-to-vault."""

import io
import logging
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

from app import gitbook

log = logging.getLogger("exporter")

_MAX_WORKERS = 10
BRAIN_ROOT = Path(__file__).resolve().parent.parent.parent.parent  # tools/geo/app -> Brain


def _safe_name(name: str) -> str:
    name = name.strip().lower()
    name = re.sub(r"[^\w\s-]", "", name)
    name = re.sub(r"[\s_]+", "-", name)
    return name or "untitled"


def _front_matter(title: str, page_id: str) -> str:
    return f"---\ntitle: {title}\nid: {page_id}\n---\n\n"


def _collect_group(page: dict, base_path: str) -> list[tuple[str, str, str]]:
    children = page.get("pages", [])
    if not children:
        return []
    folder = base_path + _safe_name(page.get("title", "group")) + "/"
    return _collect_pages(children, folder)


def _collect_page(page: dict, base_path: str) -> list[tuple[str, str, str]]:
    title = page.get("title", "Untitled")
    slug = _safe_name(page.get("slug") or title)
    entry = (page.get("id", ""), title, base_path + slug + ".md")
    children = page.get("pages", [])
    sub = _collect_pages(children, base_path + slug + "/") if children else []
    return [entry, *sub]


def _collect_pages(pages: list[dict], base_path: str) -> list[tuple[str, str, str]]:
    """Walk the page tree; return flat list of (page_id, title, zip_path)."""
    result = []
    for page in pages:
        if page.get("type") == "group":
            result.extend(_collect_group(page, base_path))
        else:
            result.extend(_collect_page(page, base_path))
    return result


def build_zip(
    space_ids: list[str],
    collection_ids: list[str],
    progress: dict | None = None,
) -> io.BytesIO:
    """Fetch all spaces/collections and pack into a ZIP.

    progress dict (optional): {"total": int, "done": int}
    Updated in-place as pages are fetched.
    """
    # Collect all (space_id, page_id, title, zip_path) in one pass
    # so we know the total before we start fetching.
    all_items: list[tuple[str, str, str, str]] = []

    buf = io.BytesIO()
    with gitbook.make_client() as client:
        # ── direct spaces ────────────────────────────────────────────────────
        for sid in space_ids:
            space = gitbook.get_space(client, sid)
            folder = _safe_name(space.get("title", sid)) + "/"
            pages = gitbook.get_space_content(client, sid).get("pages", [])
            for pid, title, zip_path in _collect_pages(pages, folder):
                all_items.append((sid, pid, title, zip_path))

        # ── collections ──────────────────────────────────────────────────────
        for cid in collection_ids:
            col = gitbook.get_collection(client, cid)
            col_folder = _safe_name(col.get("title", cid)) + "/"
            for space in gitbook.get_collection_spaces(client, cid):
                sid = space["id"]
                folder = col_folder + _safe_name(space.get("title", sid)) + "/"
                pages = gitbook.get_space_content(client, sid).get("pages", [])
                for pid, title, zip_path in _collect_pages(pages, folder):
                    all_items.append((sid, pid, title, zip_path))

        if progress is not None:
            progress["total"] = len(all_items)

        def _fetch(item: tuple[str, str, str, str]) -> tuple[str, str]:
            sid, pid, title, zip_path = item
            try:
                page_data = gitbook.get_page(client, sid, pid)
                markdown = page_data.get("markdown") or ""
                if not markdown:
                    keys = list(page_data.keys())
                    markdown = f"<!-- No markdown field. Keys: {keys} -->\n"
            except Exception as exc:
                markdown = f"<!-- Error: {exc} -->\n"
            return zip_path, _front_matter(title, pid) + markdown

        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as pool:
                for zip_path, content in pool.map(_fetch, all_items):
                    zf.writestr(zip_path, content)
                    if progress is not None:
                        progress["done"] += 1

    buf.seek(0)
    return buf


# ---------------------------------------------------------------------------
# Save to vault (knowledge/)
# ---------------------------------------------------------------------------

def _vault_frontmatter(title: str, page_id: str, space_id: str, source_name: str) -> str:
    today = date.today().isoformat()
    slug = _safe_name(source_name)
    return (
        f"---\n"
        f'title: "{title}"\n'
        f"date: {today}\n"
        f"tags: [source-{slug}, space-{space_id}]\n"
        f"status: draft\n"
        f'source: "{source_name}"\n'
        f"gitbook-page-id: {page_id}\n"
        f"---\n\n"
    )


def save_to_vault(
    space_ids: list[str],
    collection_ids: list[str],
    progress: dict | None = None,
) -> list[dict]:
    """Fetch GitBook spaces/collections and save directly to knowledge/.

    Returns list of {"title", "filename", "path"} for each saved page.
    """
    all_items: list[tuple[str, str, str, str, str]] = []  # (space_id, page_id, title, rel_path, source_name)
    saved: list[dict] = []

    with gitbook.make_client() as client:
        # Direct spaces
        for sid in space_ids:
            space = gitbook.get_space(client, sid)
            source_name = _safe_name(space.get("title", sid))
            folder = source_name + "/"
            pages = gitbook.get_space_content(client, sid).get("pages", [])
            for pid, title, rel_path in _collect_pages(pages, folder):
                all_items.append((sid, pid, title, rel_path, source_name))

        # Collections
        for cid in collection_ids:
            col = gitbook.get_collection(client, cid)
            col_name = _safe_name(col.get("title", cid))
            col_folder = col_name + "/"
            for space in gitbook.get_collection_spaces(client, cid):
                sid = space["id"]
                source_name = col_name
                folder = col_folder + _safe_name(space.get("title", sid)) + "/"
                pages = gitbook.get_space_content(client, sid).get("pages", [])
                for pid, title, rel_path in _collect_pages(pages, folder):
                    all_items.append((sid, pid, title, rel_path, source_name))

        if progress is not None:
            progress["total"] = len(all_items)

        knowledge_dir = BRAIN_ROOT / "knowledge"

        def _fetch_and_save(item: tuple[str, str, str, str, str]) -> dict | None:
            sid, pid, title, rel_path, source_name = item
            try:
                page_data = gitbook.get_page(client, sid, pid)
                markdown = page_data.get("markdown") or ""
                if not markdown:
                    return None

                frontmatter = _vault_frontmatter(title, pid, sid, source_name)
                content = frontmatter + f"# {title}\n\n{markdown}\n"

                target = knowledge_dir / rel_path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                log.info("Saved: %s", rel_path)

                return {
                    "title": title,
                    "filename": Path(rel_path).name,
                    "path": f"knowledge/{rel_path}",
                }
            except Exception as exc:
                log.error("Error saving %s/%s: %s", sid, pid, exc)
                return None

        with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as pool:
            for result in pool.map(_fetch_and_save, all_items):
                if result:
                    saved.append(result)
                if progress is not None:
                    progress["done"] += 1

    # Generate index files per space folder
    _write_vault_indexes(knowledge_dir, saved)

    return saved


def _write_vault_indexes(knowledge_dir: Path, pages: list[dict]) -> None:
    """Generate _index.md per directory in the knowledge vault."""
    today = date.today().isoformat()
    dirs: dict[str, list[dict]] = {}

    for page in pages:
        parent = str(Path(page["path"]).parent)
        if parent not in dirs:
            dirs[parent] = []
        dirs[parent].append(page)

    for dir_path_str, dir_pages in dirs.items():
        dir_path = BRAIN_ROOT / dir_path_str if not Path(dir_path_str).is_absolute() else Path(dir_path_str)
        dir_name = dir_path.name

        lines = [
            "---",
            f'title: "{dir_name}"',
            f"date: {today}",
            f"tags: [index]",
            "status: draft",
            "---",
            "",
            f"# {dir_name}",
            "",
            f"Last updated: {today}",
            "",
            "## Pages",
            "",
        ]

        for p in sorted(dir_pages, key=lambda x: x["title"]):
            stem = Path(p["filename"]).stem
            lines.append(f"- [[{stem}|{p['title']}]]")

        lines.append("")
        index_path = dir_path / "_index.md"
        index_path.write_text("\n".join(lines), encoding="utf-8")
        log.info("Index: %s", index_path)
