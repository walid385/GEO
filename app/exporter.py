"""Markdown + ZIP exporter."""

import io
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed

from app import gitbook

_MAX_WORKERS = 10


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
