"""Canonical readers for the director statement stored in episode documents."""
from __future__ import annotations

import json


def segment_director_statement(segment: dict) -> str:
    """Return the canonical per-segment statement with legacy fallback.

    `director_description` and `director_fields` are written by the current
    director workflow. The older names are read only when both canonical fields
    are absent, so stale legacy data can never override a newer statement.
    """
    description = str(segment.get("director_description") or "").strip()
    fields = segment.get("director_fields") if isinstance(segment.get("director_fields"), dict) else {}
    field_text = json.dumps(fields, ensure_ascii=False, separators=(",", "：")) if fields else ""
    canonical = "\n".join(part for part in (description, field_text) if part)
    if canonical:
        return canonical
    return str(segment.get("director_statement") or segment.get("director_notes") or "").strip()


def episode_director_context(episode_data: dict, *, max_chars: int = 6000) -> str:
    overview = str((episode_data.get("episode") or {}).get("director_overview") or "").strip()
    segment_lines = []
    for segment in episode_data.get("segments", []):
        statement = segment_director_statement(segment)
        if statement:
            segment_lines.append(f"{segment.get('segment_id', '')}：{statement}")
    return "\n\n".join(part for part in (overview, "\n".join(segment_lines)) if part)[:max_chars]
