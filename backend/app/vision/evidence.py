"""Plain-language evidence for a match. Explains; never changes the score.

Statements say *that* something agrees, never *what* it is: no OCR words, serials or
asset tags, and nothing from the private verification question.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.matching import category_similarity
from app.models import Item, ItemImageAnalysis
from app.vision.colors import sorted_colors

MOSTLY_SHARE = 0.40
SHARED_COLOR_SHARE = 0.15


def analyses_for(db: Session, college_id: int, items: list[Item]) -> dict[int, ItemImageAnalysis]:
    """Finished analyses describing each item's *current* photo, from one college only."""
    ids = [item.id for item in items]
    if not ids:
        return {}
    rows = db.scalars(select(ItemImageAnalysis).where(ItemImageAnalysis.college_id == college_id,
                                                      ItemImageAnalysis.item_id.in_(ids),
                                                      ItemImageAnalysis.status == "done")).all()
    photos = {item.id: item.image_path for item in items}
    return {row.item_id: row for row in rows if row.image_path and row.image_path == photos.get(row.item_id)}


def _object_label(row: ItemImageAnalysis) -> str | None:
    for label in (row.attributes or {}).get("labels", []):
        if isinstance(label, dict) and label.get("kind") == "object" and label.get("label"):
            return str(label["label"])
    return None


def match_evidence(item: Item, other: Item, analyses: dict[int, ItemImageAnalysis]) -> list[str]:
    evidence: list[str] = []
    mine, theirs = analyses.get(item.id), analyses.get(other.id)
    if mine is not None and theirs is not None:
        my_colors, their_colors = sorted_colors(mine.colors), sorted_colors(theirs.colors)
        if (my_colors and their_colors and my_colors[0][0] == their_colors[0][0]
                and my_colors[0][1] >= MOSTLY_SHARE and their_colors[0][1] >= MOSTLY_SHARE):
            evidence.append(f"Both photos are mostly {my_colors[0][0]}")
        else:
            theirs_by_name = dict(their_colors)
            shared = [name for name, share in my_colors
                      if share >= SHARED_COLOR_SHARE and theirs_by_name.get(name, 0) >= SHARED_COLOR_SHARE]
            if shared:
                evidence.append(f"Both photos include {shared[0]}")
        label = _object_label(mine)
        if label and label == _object_label(theirs):
            evidence.append(f"Both photos look like a {label}")
        if set(mine.ocr_terms or []) & set(theirs.ocr_terms or []):
            evidence.append("Both photos show matching visible text")
        if set(mine.identifier_hashes or []) & set(theirs.identifier_hashes or []):
            evidence.append("Both photos show the same identifying code")
    if category_similarity(item.category, other.category) == 1.0:
        evidence.append("Both items have the same category")
    return evidence
