"""Fetch specific web URLs via Playwright with authentication.

Authenticates once per source, then fetches each provided URL individually.
Converts HTML to Obsidian-compatible Markdown and saves to the knowledge/ vault.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from markdownify import markdownify as md
from playwright.sync_api import sync_playwright, Page, Browser

log = logging.getLogger("web-fetcher")

BRAIN_ROOT = Path(__file__).resolve().parent.parent.parent.parent  # tools/geo/app -> Brain
SOURCES_FILE = BRAIN_ROOT / ".claude" / "skills" / "doc-fetcher" / "references" / "sources.json"


# ---------------------------------------------------------------------------
# Markdown conversion (self-contained, no cross-import needed)
# ---------------------------------------------------------------------------

def _slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[-\s]+", "-", text)
    return text.strip("-")[:80]


def _html_to_markdown(html: str) -> str:
    markdown = md(html, heading_style="ATX", bullets="-", strip=["script", "style", "nav", "footer"])
    return re.sub(r"\n{3,}", "\n\n", markdown).strip()


def _build_frontmatter(title: str, source_url: str, source_name: str) -> str:
    today = date.today().isoformat()
    return (
        f"---\n"
        f'title: "{title}"\n'
        f"date: {today}\n"
        f"tags: [source-{_slugify(source_name)}]\n"
        f"status: draft\n"
        f'source-url: "{source_url}"\n'
        f'source: "{source_name}"\n'
        f"---\n"
    )


def _generate_filename(title: str) -> str:
    today = date.today().isoformat()
    slug = _slugify(title) or "untitled"
    return f"{today}-{slug}.md"


# ---------------------------------------------------------------------------
# Source config
# ---------------------------------------------------------------------------

def load_web_sources() -> list[dict]:
    """Load web-type sources from sources.json."""
    if not SOURCES_FILE.exists():
        return []
    with open(SOURCES_FILE, encoding="utf-8") as f:
        data = json.load(f)
    return [s for s in data.get("sources", []) if s.get("type", "web") == "web" and "name" in s]


def get_web_source(name: str) -> dict | None:
    for s in load_web_sources():
        if s["name"] == name:
            return s
    return None


# ---------------------------------------------------------------------------
# Auth + Fetch
# ---------------------------------------------------------------------------

def _authenticate(page: Page, auth_config: dict, username: str, password: str) -> None:
    """Authenticate via the configured login page."""
    log.info("Navigating to login: %s", auth_config["login_url"])
    page.goto(auth_config["login_url"], wait_until="domcontentloaded", timeout=30000)
    page.wait_for_load_state("networkidle", timeout=15000)

    page.fill(auth_config["username_selector"], username)
    page.fill(auth_config["password_selector"], password)
    page.click(auth_config["submit_selector"])

    wait_ms = auth_config.get("wait_after_login", 3000)
    page.wait_for_timeout(wait_ms)
    page.wait_for_load_state("networkidle")
    log.info("Authentication complete.")


def _extract_content(page: Page, source: dict) -> tuple[str, str]:
    """Extract title and HTML content from a page."""
    crawl = source.get("crawl", {})
    content_selector = crawl.get("content_selector", "main, article, .body, .document, [role='main']")
    exclude_selectors = crawl.get("exclude_selectors", ["nav", "footer", "header", ".sidebar", "script", "style"])

    for selector in exclude_selectors:
        page.evaluate(f"document.querySelectorAll('{selector}').forEach(el => el.remove())")

    title = page.title() or "Untitled"
    title = title.split("|")[0].split(" - ")[0].split("–")[0].strip()

    try:
        content_html = page.inner_html(content_selector)
    except Exception:
        log.warning("Content selector '%s' not found, using body", content_selector)
        content_html = page.inner_html("body")

    return title, content_html


def fetch_urls(
    source_name: str,
    urls: list[str],
    username: str,
    password: str,
    progress: dict | None = None,
    headed: bool = False,
) -> list[dict]:
    """Fetch specific URLs from an authenticated web source.

    Args:
        source_name: Name of the source (from sources.json)
        urls: List of exact URLs to fetch
        username: Login username
        password: Login password
        progress: Optional dict {"total": int, "done": int} updated in-place
        headed: Show browser window for debugging

    Returns:
        List of {"title", "filename", "url"} for each fetched page
    """
    source = get_web_source(source_name)
    if not source:
        raise ValueError(f"Web source '{source_name}' not found in sources.json")

    output_dir = BRAIN_ROOT / "knowledge" / _slugify(source_name)
    output_dir.mkdir(parents=True, exist_ok=True)

    if progress is not None:
        progress["total"] = len(urls)

    fetched: list[dict] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed)
        page = browser.new_page()

        # Authenticate once
        if source.get("auth"):
            _authenticate(page, source["auth"], username, password)

        # Fetch each URL
        for url in urls:
            url = url.strip()
            if not url:
                continue

            log.info("Fetching: %s", url)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                time.sleep(0.5)  # JS rendering delay

                title, html = _extract_content(page, source)
                body = _html_to_markdown(html)
                frontmatter = _build_frontmatter(title, url, source_name)
                content = f"{frontmatter}\n# {title}\n\n{body}\n"
                filename = _generate_filename(title)

                output_path = output_dir / filename
                # Avoid filename collisions
                counter = 1
                while output_path.exists():
                    stem = _slugify(title) or "untitled"
                    filename = f"{date.today().isoformat()}-{stem}-{counter}.md"
                    output_path = output_dir / filename
                    counter += 1

                output_path.write_text(content, encoding="utf-8")
                log.info("  Saved: %s", filename)
                fetched.append({"title": title, "filename": filename, "url": url})

            except Exception as e:
                log.error("  Error fetching %s: %s", url, e)

            if progress is not None:
                progress["done"] += 1

        page.close()
        browser.close()

    # Build index
    if fetched:
        _write_index(output_dir, source_name, fetched)

    return fetched


def _write_index(output_dir: Path, source_name: str, pages: list[dict]) -> None:
    """Write or update _index.md with wikilinks to all pages."""
    today = date.today().isoformat()
    slug = _slugify(source_name)
    lines = [
        "---",
        f'title: "{source_name} — Documentation Index"',
        f"date: {today}",
        f"tags: [source-{slug}, index]",
        "status: draft",
        "---",
        "",
        f"# {source_name} — Documentation Index",
        "",
        f"Last updated: {today}",
        "",
        "## Pages",
        "",
    ]

    # Include existing pages from index if present
    existing_pages = []
    index_path = output_dir / "_index.md"
    if index_path.exists():
        existing_content = index_path.read_text(encoding="utf-8")
        for line in existing_content.splitlines():
            if line.startswith("- [["):
                existing_pages.append(line)

    # Merge: add new pages, keep existing
    new_links = set()
    for page in sorted(pages, key=lambda p: p["title"]):
        stem = Path(page["filename"]).stem
        link = f"- [[{stem}|{page['title']}]]"
        new_links.add(link)
        lines.append(link)

    # Add existing pages that aren't being replaced
    for existing in existing_pages:
        if existing not in new_links:
            lines.append(existing)

    lines.append("")
    index_path.write_text("\n".join(lines), encoding="utf-8")
    log.info("Index updated: %s", index_path)
