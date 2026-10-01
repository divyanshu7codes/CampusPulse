"""Plain-language evidence for a scored match, built from the same signals as the score.

Statements say *that* something agrees, never *what* it is: no OCR words, serials,
fingerprints, or anything from the private verification question.
"""
from __future__ import annotations

from app.models import ItemImageAnalysis
from app.vision.colors import sorted_colors
from app.vision.similarity import BACKGROUND_COLORS, TextEvidence

MOSTLY_SHARE = 0.40
SHARED_COLOR_SHARE = 0.15
STRONG_VISUAL = 0.75


def describe_distance(meters: float) -> str:
    if meters < 25:
        return "Reported at the same spot"
    if meters < 1000:
        return f"About {int(round(meters, -1))} m apart"
    km = meters / 1000
    return f"About {km:.1f} km apart" if km < 10 else f"About {round(km)} km apart"


def describe_time(hours: float) -> str:
    if hours < 1:
        return "Reported within an hour of each other"
    if hours < 48:
        count = round(hours)
        return f"Reported about {count} hour{'s' if count != 1 else ''} apart"
    days = round(hours / 24)
    return f"Reported about {days} days apart"


def _color_evidence(mine: ItemImageAnalysis, theirs: ItemImageAnalysis) -> str | None:
    my_colors, their_colors = sorted_colors(mine.colors), sorted_colors(theirs.colors)
    if not my_colors or not their_colors:
        return None
    top_mine, top_theirs = my_colors[0], their_colors[0]
    # White/gray agreement is usually background, so it is never presented as colour evidence.
    if (top_mine[0] == top_theirs[0] and top_mine[0] not in BACKGROUND_COLORS
            and top_mine[1] >= MOSTLY_SHARE and top_theirs[1] >= MOSTLY_SHARE):
        return f"Both photos are mostly {top_mine[0]}"
    theirs_by_name = dict(their_colors)
    shared = [name for name, share in my_colors if name not in BACKGROUND_COLORS
              and share >= SHARED_COLOR_SHARE and theirs_by_name.get(name, 0) >= SHARED_COLOR_SHARE]
    return f"Both photos include {shared[0]}" if shared else None


def match_evidence(row: dict, mine: ItemImageAnalysis | None, theirs: ItemImageAnalysis | None,
                   text_evidence: TextEvidence, shared_object: str | None) -> list[str]:
    signals = row["signals"]
    evidence: list[str] = []
    if row["exact_identifier_match"]:
        evidence.append("Both photos show the same identifying code")
    if (signals.get("image") or 0) >= STRONG_VISUAL:
        evidence.append("Strong visual similarity")
    if mine is not None and theirs is not None:
        color = _color_evidence(mine, theirs)
        if color:
            evidence.append(color)
        if shared_object:
            evidence.append(f"Both photos look like a {shared_object}")
    if text_evidence.photo_text_match:
        evidence.append("Both photos show matching visible text")
    if text_evidence.report_text_match:
        evidence.append("Brand text matches the report")
    if (signals.get("category") or 0) >= 0.999:  # exact category agreement ("Other" scores 0.5)
        evidence.append("Both items have the same category")
    evidence.append(describe_distance(row["distance_meters"]))
    evidence.append(describe_time(row["time_difference_hours"]))
    return evidence
