"""Import ZIP exports (e.g. from GitBook) into the knowledge/ vault.

Preserves folder structure, adds frontmatter to .md files that lack it,
and generates _index.md files with wikilinks per directory.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from datetime import date
from pathlib import Path

log = logging.getLogger("importer")

BRAIN_ROOT = Path(__file__).resolve().parent.parent.parent.parent  # tools/geo/app -> Brain


def _slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[-\s]+", "-", text)
    return text.strip("-")[:80]


def _has_frontmatter(content: str) -> bool:
    """Check if Markdown content already has YAML frontmatter."""
    return content.startswith("---\n")


def _add_frontmatter(content: str, title: str, source_name: str, rel_path: str) -> str:
    """Add YAML frontmatter to a Markdown file if missing."""
    if _has_frontmatter(content):
        return content

    today = date.today().isoformat()
    slug = _slugify(source_name)
    frontmatter = (
        f"---\n"
        f'title: "{title}"\n'
        f"date: {today}\n"
        f"tags: [source-{slug}]\n"
        f"status: draft\n"
        f'source: "{source_name}"\n'
        f'import-path: "{rel_path}"\n'
        f"---\n\n"
    )
    return frontmatter + content


def _extract_title(content: str, filename: str) -> str:
    """Extract title from Markdown content or filename."""
    # Try first heading
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip()
    # Try frontmatter title
    if _has_frontmatter(content):
        for line in content.split("---", 2)[1].splitlines():
            if line.strip().startswith("title:"):
                title = line.split(":", 1)[1].strip().strip('"').strip("'")
                if title:
                    return title
    # Fallback to filename
    return Path(filename).stem.replace("-", " ").replace("_", " ").title()


def _build_dir_index(dir_path: Path, source_name: str, files: list[str]) -> str:
    """Build _index.md for a directory with wikilinks to its files."""
    today = date.today().isoformat()
    slug = _slugify(source_name)
    dir_name = dir_path.name or source_name

    lines = [
        "---",
        f'title: "{dir_name}"',
        f"date: {today}",
        f"tags: [source-{slug}, index]",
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

    for f in sorted(files):
        stem = Path(f).stem
        display = stem.replace("-", " ").replace("_", " ")
        lines.append(f"- [[{stem}|{display}]]")

    lines.append("")
    return "\n".join(lines)


def import_zip(
    zip_data: bytes | io.BytesIO,
    name: str,
    progress: dict | None = None,
) -> list[dict]:
    """Import a ZIP export into knowledge/<name>/.

    Args:
        zip_data: ZIP file as bytes or BytesIO
        name: Target folder name under knowledge/
        progress: Optional dict {"total": int, "done": int} updated in-place

    Returns:
        List of {"title", "filename", "path"} for each imported file
    """
    if isinstance(zip_data, bytes):
        zip_data = io.BytesIO(zip_data)

    output_dir = BRAIN_ROOT / "knowledge" / _slugify(name)
    output_dir.mkdir(parents=True, exist_ok=True)

    imported: list[dict] = []
    dir_files: dict[str, list[str]] = {}  # dir_path -> [filenames]

    with zipfile.ZipFile(zip_data, "r") as zf:
        md_files = [f for f in zf.namelist() if f.endswith(".md") and not f.startswith("__MACOSX")]

        if progress is not None:
            progress["total"] = len(md_files)

        for zip_path in md_files:
            try:
                content = zf.read(zip_path).decode("utf-8")
            except (UnicodeDecodeError, KeyError) as e:
                log.warning("Skipping %s: %s", zip_path, e)
                if progress is not None:
                    progress["done"] += 1
                continue

            # Determine output path preserving folder structure
            # Strip common prefix (e.g. top-level folder in ZIP)
            parts = Path(zip_path).parts
            # Skip single top-level folder if all files share it
            if len(parts) > 1:
                rel_parts = parts[1:] if _all_share_prefix(md_files, parts[0]) else parts
            else:
                rel_parts = parts

            rel_path = Path(*rel_parts) if rel_parts else Path(parts[-1])
            target_path = output_dir / rel_path

            # Extract title and add frontmatter
            title = _extract_title(content, rel_path.name)
            content = _add_frontmatter(content, title, name, str(rel_path))

            # Write file
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_text(content, encoding="utf-8")
            log.info("Imported: %s", target_path.relative_to(BRAIN_ROOT))

            # Track files per directory for index generation
            dir_key = str(target_path.parent)
            if dir_key not in dir_files:
                dir_files[dir_key] = []
            dir_files[dir_key].append(target_path.name)

            imported.append({
                "title": title,
                "filename": target_path.name,
                "path": str(target_path.relative_to(BRAIN_ROOT)),
            })

            if progress is not None:
                progress["done"] += 1

    # Generate _index.md per directory
    for dir_path_str, files in dir_files.items():
        dir_path = Path(dir_path_str)
        index_content = _build_dir_index(dir_path, name, files)
        index_path = dir_path / "_index.md"
        index_path.write_text(index_content, encoding="utf-8")
        log.info("Index: %s", index_path.relative_to(BRAIN_ROOT))

    return imported


def _all_share_prefix(paths: list[str], prefix: str) -> bool:
    """Check if all ZIP paths share the same top-level folder."""
    return all(Path(p).parts[0] == prefix for p in paths if Path(p).parts)
