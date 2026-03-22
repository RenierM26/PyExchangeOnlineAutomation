"""Lightweight web research helpers used during reply generation."""

from __future__ import annotations

from typing import List, Tuple

import requests


def duckduckgo_search(query: str, max_results: int = 3, timeout_s: int = 8) -> List[Tuple[str, str]]:
    """Return lightweight web results as (title, url) tuples.

    Uses DuckDuckGo Instant Answer API (no API key).
    """
    if not query.strip():
        return []

    params = {
        "q": query,
        "format": "json",
        "no_redirect": "1",
        "no_html": "1",
        "skip_disambig": "1",
    }

    try:
        resp = requests.get("https://api.duckduckgo.com/", params=params, timeout=timeout_s)
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        return []

    results: List[Tuple[str, str]] = []

    abstract = (data.get("AbstractText") or "").strip()
    abstract_url = (data.get("AbstractURL") or "").strip()
    if abstract and abstract_url:
        results.append((abstract[:120], abstract_url))

    for item in data.get("RelatedTopics", []):
        if isinstance(item, dict) and item.get("FirstURL") and item.get("Text"):
            results.append((str(item["Text"])[:120], str(item["FirstURL"])))
        if len(results) >= max_results:
            break

    return results[:max_results]
