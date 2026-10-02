"""Explainable two-group match scoring and college-scoped candidate retrieval.

    FINAL = 0.65 * ITEM_SIMILARITY + 0.35 * CONTEXT

ITEM_SIMILARITY: photo 0.35, text 0.25, OCR/brand text 0.15, colour 0.10, attributes 0.05.
CONTEXT:         category 0.40, location 0.35, time 0.25.

These are INITIAL HEURISTIC WEIGHTS chosen by reasoning about the signals. They are not
trained, calibrated or statistically validated: there is no labelled evaluation data yet.

- A signal that cannot be measured is None and is left out; weights are renormalised
  only within its group. Missing information is never scored as a mismatch.
- An exact identifier fingerprint match (same college, both photos analysed, not a code
  shared by 3+ items) lifts ITEM_SIMILARITY to at least 0.90. It is not a weighted signal
  and not a gate; different or one-sided fingerprints change nothing.
- "high" confidence (and match notifications) need score >= 0.72 AND item similarity
  >= 0.60 or an identifier match, so category/place/time alone cannot make a strong match.
"""
from dataclasses import dataclass, field
from datetime import timezone
from math import asin, cos, radians, sin, sqrt

from sqlalchemy import exists, func, literal, or_, select, text
from sqlalchemy.orm import Session

from app.ai import normalized_text
from app.models import Item, ItemImageAnalysis, ItemStatus, ModerationStatus
from app.vision.evidence import match_evidence
from app.vision.similarity import (COMMON_FINGERPRINT_ITEMS, TextEvidence, attribute_similarity, color_similarity,
                                   identifier_match, is_brand_or_model, ocr_similarity, safe_report_words)

ACTIVE_LISTING = ModerationStatus.active.value  # hidden listings are never match candidates
HIDDEN_LISTING = ModerationStatus.hidden.value

GROUP_WEIGHTS = {"item": 0.65, "context": 0.35}
ITEM_WEIGHTS = {"image": 0.35, "text": 0.25, "ocr": 0.15, "color": 0.10, "attributes": 0.05}
CONTEXT_WEIGHTS = {"category": 0.40, "location": 0.35, "time": 0.25}
SIGNAL_LABELS = {"image": "Photo similarity", "text": "Description", "ocr": "Brand/model text", "color": "Colour",
                 "attributes": "Object type", "category": "Category", "location": "Location", "time": "Time"}
GROUP_LABELS = {"item": "Item similarity", "context": "Context"}
IDENTIFIER_ITEM_FLOOR = 0.90
HIGH_SCORE, MEDIUM_SCORE, LIST_MIN_SCORE = 0.72, 0.48, 0.18
HIGH_ITEM_SIMILARITY = 0.60
OTHER_CATEGORY_SCORE = 0.5
VECTOR_CANDIDATE_LIMIT = 100
FALLBACK_CANDIDATE_LIMIT = 500
EVIDENCE_CANDIDATE_LIMIT = 100
MAX_BRAND_CANDIDATE_WORDS = 8
HNSW_EF_SEARCH = 100
TOP_MATCHES = 10


def strength(value: float | None) -> str | None:
    if value is None:
        return None
    return "strong" if value >= 0.75 else "moderate" if value >= 0.50 else "weak"


def _vector_is_present(vector) -> bool:
    """Check vector presence without invoking array truth-value semantics."""
    return vector is not None and len(vector) > 0


def distance_m(a: Item, b: Item) -> float:
    lat1, lat2 = radians(a.latitude), radians(b.latitude)
    dlat, dlon = lat2 - lat1, radians(b.longitude - a.longitude)
    h = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    return 6_371_000 * 2 * asin(sqrt(min(1.0, h)))


def cosine(a: list[float] | None, b: list[float] | None) -> float | None:
    if not _vector_is_present(a) or not _vector_is_present(b) or len(a) != len(b):
        return None
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = sqrt(sum(x * x for x in a)), sqrt(sum(y * y for y in b))
    if not na or not nb:
        return None
    return max(0.0, min(1.0, dot / (na * nb)))


def category_similarity(a: str, b: str) -> float:
    left = " ".join(normalized_text(a))
    right = " ".join(normalized_text(b))
    if left == right:
        # "Other" says almost nothing about the item, so two "Other" reports only half-agree.
        return OTHER_CATEGORY_SCORE if left == "other" else 1.0
    left_terms, right_terms = set(left.split()), set(right.split())
    if not left_terms or not right_terms:
        return 0.0
    overlap = len(left_terms & right_terms) / len(left_terms | right_terms)
    return round(overlap * 0.7, 4)


def location_score(meters: float, radius_m: float = 5000.0) -> float:
    return max(0.0, 1.0 - meters / radius_m)


def time_difference_hours(a, b) -> float:
    if a.tzinfo is None:
        a = a.replace(tzinfo=timezone.utc)
    if b.tzinfo is None:
        b = b.replace(tzinfo=timezone.utc)
    return abs((a - b).total_seconds()) / 3600


def time_score(hours: float, window_hours: float = 24 * 14) -> float:
    return max(0.0, 1.0 - hours / window_hours)


def text_similarity(a: Item, b: Item) -> float | None:
    compatible = (a.text_embedding_provider == b.text_embedding_provider
                  or (a.text_embedding_provider is None and b.text_embedding_provider is None))
    embedded = cosine(a.text_embedding, b.text_embedding) if compatible else None
    if embedded is not None:
        return embedded
    text_a = set(normalized_text(f"{a.title} {a.description} {a.category}"))
    text_b = set(normalized_text(f"{b.title} {b.description} {b.category}"))
    if not text_a or not text_b:
        return None
    return len(text_a & text_b) / len(text_a | text_b)


def _image_similarity(a: Item, b: Item) -> float | None:
    compatible = (a.image_embedding_provider == b.image_embedding_provider
                  or (a.image_embedding_provider is None and b.image_embedding_provider is None))
    return cosine(a.embedding, b.embedding) if compatible else None


# --- photo analysis context --------------------------------------------------------------------------------

@dataclass
class MatchContext:
    """Finished analyses of current photos (by item id) and fingerprints too common to trust."""
    analyses: dict = field(default_factory=dict)
    common_fingerprints: set = field(default_factory=set)


def load_analyses(db: Session, college_id: int, items: list[Item]) -> dict[int, ItemImageAnalysis]:
    ids = [item.id for item in items]
    if not ids:
        return {}
    rows = db.scalars(select(ItemImageAnalysis).where(ItemImageAnalysis.college_id == college_id,
                                                      ItemImageAnalysis.item_id.in_(ids),
                                                      ItemImageAnalysis.status == "done")).all()
    photos = {item.id: item.image_path for item in items}
    return {row.item_id: row for row in rows if row.image_path and row.image_path == photos.get(row.item_id)}


def common_fingerprints(db: Session, college_id: int) -> set[str]:
    """Fingerprints on the current photos of 3+ items in one college: a shared code, not a unique one."""
    rows = db.execute(select(ItemImageAnalysis.item_id, ItemImageAnalysis.identifier_hashes)
                      .join(Item, (Item.id == ItemImageAnalysis.item_id) & (Item.college_id == ItemImageAnalysis.college_id))
                      .where(ItemImageAnalysis.college_id == college_id, ItemImageAnalysis.status == "done",
                             ItemImageAnalysis.image_path == Item.image_path,
                             func.json_array_length(ItemImageAnalysis.identifier_hashes) > 0)).all()
    items_by_hash: dict[str, set[int]] = {}
    for item_id, hashes in rows:
        for value in hashes or []:
            items_by_hash.setdefault(value, set()).add(item_id)
    return {value for value, items in items_by_hash.items() if len(items) >= COMMON_FINGERPRINT_ITEMS}


# --- scoring --------------------------------------------------------------------------------------------------

def _group_score(signals: dict, weights: dict) -> tuple[float | None, dict]:
    available = {name: weight for name, weight in weights.items() if signals.get(name) is not None}
    total = sum(available.values())
    if not total:
        return None, {}
    normalized = {name: weight / total for name, weight in available.items()}
    return sum(signals[name] * weight for name, weight in normalized.items()), normalized


def score_candidate(item: Item, other: Item, context: MatchContext | None = None) -> dict:
    context = context or MatchContext()
    mine, theirs = context.analyses.get(item.id), context.analyses.get(other.id)
    meters = distance_m(item, other)
    hours = time_difference_hours(item.occurred_at, other.occurred_at)

    text_evidence = TextEvidence()
    if mine is not None or theirs is not None:
        text_evidence = ocr_similarity(mine.ocr_terms if mine else None, theirs.ocr_terms if theirs else None,
                                       safe_report_words(item.title, item.description, item.category),
                                       safe_report_words(other.title, other.description, other.category))
    attributes, shared_object = (attribute_similarity(mine.attributes, theirs.attributes)
                                 if mine is not None and theirs is not None else (None, None))
    signals = {
        "image": _image_similarity(item, other),
        "text": text_similarity(item, other),
        "ocr": text_evidence.score,
        "color": color_similarity(mine.colors, theirs.colors) if mine is not None and theirs is not None else None,
        "attributes": attributes,
        "category": category_similarity(item.category, other.category),
        "location": location_score(meters),
        "time": time_score(hours),
    }
    identifier = (mine is not None and theirs is not None
                  and identifier_match(mine.identifier_hashes, theirs.identifier_hashes, context.common_fingerprints))

    item_similarity, item_weights = _group_score(signals, ITEM_WEIGHTS)
    if identifier:
        item_similarity = max(item_similarity or 0.0, IDENTIFIER_ITEM_FLOOR)
    context_similarity, context_weights = _group_score(signals, CONTEXT_WEIGHTS)
    groups = {"item": item_similarity, "context": context_similarity}
    present = {name: GROUP_WEIGHTS[name] for name, value in groups.items() if value is not None}
    present_total = sum(present.values()) or 1.0
    group_share = {name: weight / present_total for name, weight in present.items()}
    score = sum(groups[name] * share for name, share in group_share.items())
    effective = {**{name: group_share.get("item", 0) * w for name, w in item_weights.items()},
                 **{name: group_share.get("context", 0) * w for name, w in context_weights.items()}}

    strong_item_evidence = identifier or (item_similarity or 0.0) >= HIGH_ITEM_SIMILARITY
    confidence = "high" if score >= HIGH_SCORE and strong_item_evidence else "medium" if score >= MEDIUM_SCORE else "low"
    row = {
        "item": other,
        # float(): pgvector returns numpy values; the API always gets plain floats.
        "score": round(float(score), 4),
        "distance_meters": round(float(meters), 1),
        "time_difference_hours": round(float(hours), 1),
        "item_similarity": round(float(item_similarity), 4) if item_similarity is not None else None,
        "context_similarity": round(float(context_similarity), 4),
        "exact_identifier_match": bool(identifier),
        "signals": {name: round(float(value), 4) if value is not None else None for name, value in signals.items()},
        "weights": {name: round(float(weight), 4) for name, weight in effective.items()},
        "confidence": confidence,
        "notify_eligible": confidence == "high",
    }
    row["signal_details"] = [
        {"key": name, "label": SIGNAL_LABELS[name], "group": group, "value": row["signals"][name],
         "weight": row["weights"].get(name, 0.0), "strength": strength(row["signals"][name])}
        for group, weights in (("item", ITEM_WEIGHTS), ("context", CONTEXT_WEIGHTS)) for name in weights]
    row["groups"] = [{"key": name, "label": GROUP_LABELS[name], "score": row[f"{name}_similarity"],
                      "strength": strength(row[f"{name}_similarity"]), "weight": round(group_share.get(name, 0.0), 4)}
                     for name in ("item", "context")]
    row["evidence"] = match_evidence(row, mine, theirs, text_evidence, shared_object)
    return row


# --- candidate retrieval -------------------------------------------------------------------------------------

def _opposite_status(item: Item) -> ItemStatus:
    return ItemStatus.found if item.status == ItemStatus.lost else ItemStatus.lost


def _require_college(item: Item) -> int:
    college_id = getattr(item, "college_id", None)
    if college_id is None:
        # Never fall back to an unscoped, cross-college candidate search.
        raise ValueError("Matching requires an item that belongs to a college")
    return college_id


_PGVECTOR_VERSION: dict = {}


def _pgvector_version(db: Session) -> tuple[int, ...]:
    key = str(db.bind.url)
    if key not in _PGVECTOR_VERSION:
        raw = db.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar() or "0"
        _PGVECTOR_VERSION[key] = tuple(int(part) for part in raw.split(".") if part.isdigit())
    return _PGVECTOR_VERSION[key]


def tune_hnsw(db: Session) -> bool:
    """pgvector >= 0.8: keep scanning the HNSW graph until enough rows pass the college/status/provider
    filters (without it, only ~ef_search rows are examined before filtering and valid candidates can be
    missed). SET LOCAL scopes the settings to the current transaction. Returns whether it was applied.
    """
    try:
        if _pgvector_version(db) < (0, 8):
            return False
        with db.begin_nested():
            db.execute(text(f"SET LOCAL hnsw.ef_search = {HNSW_EF_SEARCH}"))
            db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        return True
    except Exception:
        return False  # the plain query below still runs; it just may examine fewer rows


def vector_neighbours(db: Session, item: Item, column: str, provider_column: str, vector, provider: str,
                      status: ItemStatus, limit: int = VECTOR_CANDIDATE_LIMIT) -> list[int]:
    """Nearest same-college, opposite-status reports in one vector space (PostgreSQL only)."""
    query = text(f"""
        SELECT id FROM items
        WHERE college_id = :college_id AND status = CAST(:status AS itemstatus) AND id <> :item_id
          AND moderation_status = 'active'
          AND {column} IS NOT NULL AND {provider_column} = :provider
        ORDER BY {column} <=> CAST(:vector AS vector)
        LIMIT :limit
    """)
    return db.execute(query, {"college_id": item.college_id, "status": status.value, "item_id": item.id,
                              "vector": "[" + ",".join(map(str, vector)) + "]", "provider": provider,
                              "limit": limit}).scalars().all()


def fingerprint_candidates(db: Session, item: Item, source: ItemImageAnalysis | None, common: set[str],
                           status: ItemStatus) -> list[int]:
    """Reports whose current, finished photo analysis shares a trusted fingerprint. Server-side only."""
    hashes = sorted(set(source.identifier_hashes or []) - common) if source is not None else []
    if not hashes:
        return []
    base = (select(ItemImageAnalysis.item_id, ItemImageAnalysis.identifier_hashes)
            .join(Item, (Item.id == ItemImageAnalysis.item_id) & (Item.college_id == ItemImageAnalysis.college_id))
            .where(ItemImageAnalysis.college_id == item.college_id, Item.college_id == item.college_id,
                   Item.status == status, Item.id != item.id, Item.moderation_status == ACTIVE_LISTING,
                   ItemImageAnalysis.status == "done", ItemImageAnalysis.image_path == Item.image_path))
    if db.bind.dialect.name == "postgresql":
        rows = db.execute(base.where(text("item_image_analyses.identifier_hashes::jsonb ?| CAST(:hashes AS text[])"))
                          .limit(EVIDENCE_CANDIDATE_LIMIT), {"hashes": hashes}).all()
        return [item_id for item_id, _ in rows]
    rows = db.execute(base.where(func.json_array_length(ItemImageAnalysis.identifier_hashes) > 0)).all()
    wanted = set(hashes)
    return [item_id for item_id, values in rows if wanted & set(values or [])][:EVIDENCE_CANDIDATE_LIMIT]


def brand_words(item: Item, source: ItemImageAnalysis | None) -> list[str]:
    """Brand/model words from the report's own text and its photo's safe OCR terms (never identifiers)."""
    words = {w for w in safe_report_words(item.title, item.description, item.category) if is_brand_or_model(w)}
    if source is not None:
        words |= {str(t) for t in source.ocr_terms or [] if is_brand_or_model(str(t))}
    return sorted(words)[:MAX_BRAND_CANDIDATE_WORDS]


def brand_candidates(db: Session, item: Item, source: ItemImageAnalysis | None, status: ItemStatus) -> list[int]:
    """Reports mentioning the same brand/model word in their text or their photo's safe search text."""
    words = brand_words(item, source)
    if not words:
        return []
    conditions = []
    for word in words:  # safe vocabulary or [a-z0-9] model codes only: no LIKE wildcards can be injected
        pattern = f"%{word}%"
        photo = exists().where(ItemImageAnalysis.item_id == Item.id, ItemImageAnalysis.college_id == Item.college_id,
                               ItemImageAnalysis.status == "done", ItemImageAnalysis.image_path == Item.image_path,
                               (literal(" ") + ItemImageAnalysis.search_text + literal(" ")).like(f"% {word} %"))
        conditions.append(or_(Item.title.ilike(pattern), Item.description.ilike(pattern), photo))
    query = (select(Item.id).where(Item.college_id == item.college_id, Item.status == status, Item.id != item.id,
                                   Item.moderation_status == ACTIVE_LISTING, or_(*conditions))
             .order_by(Item.created_at.desc(), Item.id.desc()).limit(EVIDENCE_CANDIDATE_LIMIT))
    return db.scalars(query).all()


def retrieve_candidates(db: Session, item: Item, context: MatchContext | None = None) -> list[Item]:
    """Union of vector, spatial, recency, fingerprint and brand-word candidates.

    Every source is restricted to the source item's college, the opposite open status, listings
    not hidden by moderation and (for photo evidence) analyses of current photos. A hidden listing
    has no candidates. Hiding deletes nothing, so a restored listing matches again as before.
    """
    if item.status == ItemStatus.resolved:
        return []
    college_id = _require_college(item)
    if getattr(item, "moderation_status", None) == HIDDEN_LISTING:
        return []
    status = _opposite_status(item)
    base = select(Item).where(Item.college_id == college_id, Item.status == status, Item.id != item.id,
                              Item.moderation_status == ACTIVE_LISTING)
    if context is None:
        context = MatchContext(analyses=load_analyses(db, college_id, [item]), common_fingerprints=common_fingerprints(db, college_id))
    source = context.analyses.get(item.id)
    found: dict[int, Item] = {}

    def add(rows):
        for row in rows:
            if row.status != ItemStatus.resolved and row.college_id == college_id and row.moderation_status != HIDDEN_LISTING:
                found[row.id] = row

    def load(ids):
        ids = [i for i in ids if i not in found]
        return db.scalars(select(Item).where(Item.college_id == college_id, Item.id.in_(ids))).all() if ids else []

    if db.bind and db.bind.dialect.name == "postgresql":
        tune_hnsw(db)
        if _vector_is_present(item.embedding) and item.image_embedding_provider:
            add(load(vector_neighbours(db, item, "embedding", "image_embedding_provider", item.embedding,
                                       item.image_embedding_provider, status)))
        if _vector_is_present(item.text_embedding) and item.text_embedding_provider:
            add(load(vector_neighbours(db, item, "text_embedding", "text_embedding_provider", item.text_embedding,
                                       item.text_embedding_provider, status)))
        if item.latitude is not None and item.longitude is not None:
            spatial_ids = db.execute(text("""
                SELECT id FROM items
                WHERE college_id = :college_id AND status = CAST(:status AS itemstatus) AND id <> :item_id
                  AND moderation_status = 'active' AND location IS NOT NULL
                  AND ST_DWithin(location, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography, 50000)
                ORDER BY created_at DESC
                LIMIT 250
            """), {"college_id": college_id, "status": status.value, "item_id": item.id,
                   "lng": item.longitude, "lat": item.latitude}).scalars().all()
            add(load(spatial_ids))
        # A recent pool also covers older rows without embeddings during migration.
        add(db.scalars(base.order_by(Item.created_at.desc()).limit(VECTOR_CANDIDATE_LIMIT)).all())
    else:
        add(db.scalars(base.order_by(Item.created_at.desc()).limit(FALLBACK_CANDIDATE_LIMIT)).all())
    # Exact evidence sources, so a shared serial or brand is never missed because vectors disagree.
    add(load(fingerprint_candidates(db, item, source, context.common_fingerprints, status)))
    add(load(brand_candidates(db, item, source, status)))
    return list(found.values())


def matches_for(db: Session, item: Item) -> list[dict]:
    college_id = _require_college(item)
    context = MatchContext(analyses=load_analyses(db, college_id, [item]),
                           common_fingerprints=common_fingerprints(db, college_id))
    candidates = retrieve_candidates(db, item, context)
    context.analyses.update(load_analyses(db, college_id, candidates))
    results = [score_candidate(item, other, context) for other in candidates]
    results = [row for row in results if row["score"] >= LIST_MIN_SCORE and row["item"].college_id == college_id]
    # Deterministic ranking: score, then distance, then id.
    results.sort(key=lambda row: (-row["score"], row["distance_meters"], row["item"].id))
    return results[:TOP_MATCHES]
