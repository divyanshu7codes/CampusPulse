"""Deterministic similarity functions over Phase 8 photo analysis.

Every function returns None when it has nothing to compare: missing information is
never treated as a mismatch. Inputs are the stored, already privacy-filtered values
(colour shares, safe OCR terms, CLIP labels, keyed identifier fingerprints); nothing
here returns or logs a term or fingerprint.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from app.ai import normalized_text
from app.vision.colors import PALETTE, sorted_colors
from app.vision.safety import BRANDS, SAFE_WORDS

# --- colour -----------------------------------------------------------------------------------------
# White and gray are usually the table, wall or floor behind an item, so they count half.
COLOR_WEIGHT = {name: 0.5 if name in ("white", "gray") else 1.0 for name in PALETTE}
# Partial credit for colours that lighting and cameras commonly swap.
COLOR_NEIGHBOURS = {
    frozenset(("navy", "blue")): 0.7,
    frozenset(("gray", "white")): 0.5,
    frozenset(("gray", "black")): 0.4,
    frozenset(("beige", "brown")): 0.5,
    frozenset(("beige", "white")): 0.5,
    frozenset(("pink", "red")): 0.5,
    frozenset(("teal", "blue")): 0.5,
    frozenset(("teal", "green")): 0.5,
}
BACKGROUND_COLORS = {"white", "gray"}
BACKGROUND_ONLY_CAP = 0.5


def color_similarity(colors_a: dict | None, colors_b: dict | None) -> float | None:
    """Weighted overlap  sum(min(a,b)*w) / sum(max(a,b)*w), plus neighbour credit.

    Exact shares are matched first; leftover shares of neighbouring colours are then
    matched with partial credit (counted once in the denominator, like a shared colour).
    Agreement made only of white/gray is capped at 0.5: it is most likely background.
    """
    a, b = dict(sorted_colors(colors_a)), dict(sorted_colors(colors_b))
    if not a or not b:
        return None
    numerator = denominator = 0.0
    exact_colors = set()
    left_a, left_b = dict(a), dict(b)
    for name in PALETTE:
        share_a, share_b = a.get(name, 0.0), b.get(name, 0.0)
        weight = COLOR_WEIGHT[name]
        denominator += max(share_a, share_b) * weight
        shared = min(share_a, share_b)
        if shared > 0:
            numerator += shared * weight
            exact_colors.add(name)
            left_a[name] -= shared
            left_b[name] -= shared
    neighbour_colors = set()
    pairs = sorted(COLOR_NEIGHBOURS.items(), key=lambda pair: (-pair[1], sorted(pair[0])))
    for pair, credit in pairs:
        first, second = sorted(pair)
        for x, y in ((first, second), (second, first)):
            matched = min(left_a.get(x, 0.0), left_b.get(y, 0.0))
            if matched <= 0:
                continue
            weight = (COLOR_WEIGHT[x] + COLOR_WEIGHT[y]) / 2
            numerator += matched * credit * weight
            denominator -= matched * weight  # the two leftovers now form one shared bucket
            left_a[x] -= matched
            left_b[y] -= matched
            neighbour_colors.update((x, y))
    if denominator <= 0:
        return None
    score = max(0.0, min(1.0, numerator / denominator))
    if (exact_colors | neighbour_colors) and (exact_colors | neighbour_colors) <= BACKGROUND_COLORS:
        score = min(score, BACKGROUND_ONLY_CAP)
    return round(score, 4)


# --- OCR / brand text ---------------------------------------------------------------------------------
# Brand words that are also everyday words: treated as general words, never as brand evidence.
AMBIGUOUS_BRAND_WORDS = {"campus", "nothing", "noise", "safari", "honor", "pilot", "american", "chase", "vincent", "ray",
                         "ban", "mi", "vip", "linc", "doms", "hydro", "flask", "galaxy", "surface", "pixel", "edge"}
BRAND_WEIGHT, GENERAL_WEIGHT = 1.0, 0.3
_SYNONYMS = {"notebook": "laptop", "computer": "laptop", "pc": "laptop", "rucksack": "backpack", "purse": "bag",
             "handbag": "bag", "mobile": "phone", "cellphone": "phone", "smartphone": "phone", "spectacles": "glasses",
             "eyeglasses": "glasses", "sneakers": "shoes", "trainers": "shoes", "keys": "key", "grey": "gray"}
_MODEL_CODE_RE = re.compile(r"^(?=.*[a-z])(?=.*\d)[a-z0-9]{2,20}$")


def canonical_term(term: str) -> str:
    term = str(term).lower()
    return _SYNONYMS.get(term, term)


def is_brand_or_model(term: str) -> bool:
    term = canonical_term(term)
    return (term in BRANDS and term not in AMBIGUOUS_BRAND_WORDS) or bool(_MODEL_CODE_RE.match(term))


def term_weight(term: str) -> float:
    return BRAND_WEIGHT if is_brand_or_model(term) else GENERAL_WEIGHT


def safe_report_words(*texts: str) -> set[str]:
    """Words of a report's own title/description/category that are in the safe vocabulary or look like model codes."""
    words = set()
    for word in normalized_text(" ".join(t or "" for t in texts)):
        word = canonical_term(word)
        if word in SAFE_WORDS or _MODEL_CODE_RE.match(word):
            words.add(word)
    return words


def _weighted_overlap(shared: set[str], left: set[str], right: set[str], symmetric: bool) -> float:
    """Shared weight over max(1, ...): generic words alone can never reach a strong score."""
    gained = sum(term_weight(t) for t in shared)
    if symmetric:
        basis = sum(term_weight(t) for t in left | right)
    else:
        basis = min(sum(term_weight(t) for t in left), sum(term_weight(t) for t in right))
    return min(1.0, gained / max(1.0, basis))


@dataclass
class TextEvidence:
    score: float | None = None
    photo_text_match: bool = False   # both photos show the same brand/model text
    report_text_match: bool = False  # one photo's brand/model text appears in the other report's text
    sources: set = field(default_factory=set)


def ocr_similarity(ocr_a: list | None, ocr_b: list | None, report_a: set[str], report_b: set[str]) -> TextEvidence:
    """Best of OCR-vs-OCR and OCR-vs-other-report overlap, over safe terms only.

    A report-text comparison counts only when that report names at least one brand or
    model: a report that simply does not mention a brand is not evidence against one.
    """
    a = {canonical_term(t) for t in ocr_a or []}
    b = {canonical_term(t) for t in ocr_b or []}
    result = TextEvidence()
    scores = []
    if a and b:
        shared = a & b
        scores.append(_weighted_overlap(shared, a, b, symmetric=True))
        result.photo_text_match = any(is_brand_or_model(t) for t in shared)
    for photo_terms, report_words in ((a, report_b), (b, report_a)):
        if photo_terms and any(is_brand_or_model(w) for w in report_words):
            shared = photo_terms & report_words
            scores.append(_weighted_overlap(shared, photo_terms, report_words, symmetric=False))
            result.report_text_match = result.report_text_match or any(is_brand_or_model(t) for t in shared)
    if scores:
        result.score = round(max(scores), 4)
    return result


# --- CLIP attributes ------------------------------------------------------------------------------------
MATERIAL_MIN_CONFIDENCE = 0.45
OBJECT_SHARE, MATERIAL_SHARE = 0.7, 0.3


def _label(labels: list | None, kind: str) -> dict | None:
    for label in labels or []:
        if isinstance(label, dict) and label.get("kind") == kind and label.get("label") and label.get("provider"):
            return label
    return None


def attribute_similarity(attributes_a: dict | None, attributes_b: dict | None) -> tuple[float | None, str | None]:
    """Same-provider CLIP labels only. Returns (score, shared object label)."""
    labels_a, labels_b = (attributes_a or {}).get("labels"), (attributes_b or {}).get("labels")
    parts: list[tuple[float, float]] = []
    shared_object = None
    obj_a, obj_b = _label(labels_a, "object"), _label(labels_b, "object")
    if obj_a and obj_b and obj_a["provider"] == obj_b["provider"]:
        same = obj_a["label"] == obj_b["label"]
        parts.append((OBJECT_SHARE, 1.0 if same else 0.0))
        shared_object = str(obj_a["label"]) if same else None
    mat_a, mat_b = _label(labels_a, "material"), _label(labels_b, "material")
    if (mat_a and mat_b and mat_a["provider"] == mat_b["provider"]
            and float(mat_a.get("confidence", 0)) >= MATERIAL_MIN_CONFIDENCE
            and float(mat_b.get("confidence", 0)) >= MATERIAL_MIN_CONFIDENCE):
        parts.append((MATERIAL_SHARE, 1.0 if mat_a["label"] == mat_b["label"] else 0.0))
    if not parts:
        return None, None
    total = sum(weight for weight, _ in parts)
    return round(sum(weight * value for weight, value in parts) / total, 4), shared_object


# --- identifier fingerprints --------------------------------------------------------------------------------
COMMON_FINGERPRINT_ITEMS = 3


def identifier_match(hashes_a: list | None, hashes_b: list | None, common: set[str]) -> bool:
    """Exact keyed-fingerprint equality, ignoring fingerprints shared by 3+ items in the college.

    Differences and one-sided fingerprints return False and are never a penalty.
    """
    shared = set(hashes_a or []) & set(hashes_b or [])
    return bool(shared - common)
