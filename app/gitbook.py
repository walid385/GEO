"""Gitbook REST API client.

Base URL : https://api.gitbook.com/v1
Auth     : Authorization: Bearer <GITBOOK_API_KEY>
Docs     : https://gitbook.com/docs/developers/gitbook-api/overview
"""

import os
import time
import httpx

BASE_URL = "https://api.gitbook.com/v1"
MAX_RETRIES = 3


def make_client() -> httpx.Client:
    """Create a shared client (connection-pooled). Use as a context manager."""
    api_key = os.environ.get("GITBOOK_API_KEY", "")
    return httpx.Client(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=30.0,
    )


def _get(client: httpx.Client, path: str, params: dict | None = None) -> dict:
    """GET with exponential backoff on 429."""
    for attempt in range(MAX_RETRIES):
        response = client.get(path, params=params)
        if response.status_code == 429:
            time.sleep(2 ** attempt)
            continue
        response.raise_for_status()
        return response.json()
    response.raise_for_status()
    return {}


# ---------------------------------------------------------------------------
# Spaces
# ---------------------------------------------------------------------------

def get_space(client: httpx.Client, space_id: str) -> dict:
    return _get(client, f"/spaces/{space_id}")


def get_space_content(client: httpx.Client, space_id: str) -> dict:
    return _get(client, f"/spaces/{space_id}/content")


def get_page(client: httpx.Client, space_id: str, page_id: str) -> dict:
    return _get(client, f"/spaces/{space_id}/content/page/{page_id}", params={"format": "markdown"})


# ---------------------------------------------------------------------------
# Collections
# ---------------------------------------------------------------------------

def get_collection(client: httpx.Client, collection_id: str) -> dict:
    return _get(client, f"/collections/{collection_id}")


def get_collection_spaces(client: httpx.Client, collection_id: str) -> list[dict]:
    spaces: list[dict] = []
    cursor: str | None = None
    while True:
        params = {"page": cursor} if cursor else None
        data = _get(client, f"/collections/{collection_id}/spaces", params=params)
        spaces.extend(data.get("items", []))
        cursor = data.get("next", {}).get("page")
        if not cursor:
            break
    return spaces
