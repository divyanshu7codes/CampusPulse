"""Explainable multimodal retrieval and match scoring."""
from datetime import timezone
from math import asin, cos, radians, sin, sqrt

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.ai import normalized_text
from app.models import Item, ItemStatus

WEIGHTS = {"image": 0.32, "category": 0.18, "text": 0.18, "location": 0.17, "time": 0.15}
VECTOR_CANDIDATE_LIMIT = 100
FALLBACK_CANDIDATE_LIMIT = 500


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
        return 1.0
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


def _opposite_status(item: Item) -> ItemStatus:
    return ItemStatus.found if item.status == ItemStatus.lost else ItemStatus.lost


def _require_college(item: Item) -> int:
    college_id = getattr(item, "college_id", None)
    if college_id is None:
        # Never fall back to an unscoped, cross-college candidate search.
        raise ValueError("Matching requires an item that belongs to a college")
    return college_id


def retrieve_candidates(db: Session, item: Item) -> list[Item]:
    """Union visual/text ANN neighbors and a bounded recency fallback pool.

    PostgreSQL uses pgvector cosine-distance ordering plus PostGIS radius retrieval.
    SQLite/local runs use a wider portable pool and rank it in Python.
    Every candidate query is restricted to the source item's college.
    """
    if item.status == ItemStatus.resolved:
        return []
    college_id = _require_college(item)
    status = _opposite_status(item)
    base = select(Item).where(Item.college_id == college_id, Item.status == status, Item.id != item.id)
    found: dict[int, Item] = {}

    def add(rows):
        for row in rows:
            if row.status != ItemStatus.resolved and row.college_id == college_id:
                found[row.id] = row

    def load(ids):
        return db.scalars(select(Item).where(Item.college_id == college_id, Item.id.in_(ids))).all()

    if db.bind and db.bind.dialect.name == "postgresql":
        if _vector_is_present(item.embedding) and item.image_embedding_provider:
            query = text("""
                SELECT id FROM items
                WHERE college_id = :college_id AND status = CAST(:status AS itemstatus) AND id <> :item_id
                  AND embedding IS NOT NULL AND image_embedding_provider = :provider
                ORDER BY embedding <=> CAST(:vector AS vector)
                LIMIT :limit
            """)
            ids = db.execute(query, {"college_id": college_id, "status": status.value, "item_id": item.id,
                                     "vector": "[" + ",".join(map(str, item.embedding)) + "]",
                                     "provider": item.image_embedding_provider,
                                     "limit": VECTOR_CANDIDATE_LIMIT}).scalars().all()
            if ids:
                add(load(ids))
        if _vector_is_present(item.text_embedding) and item.text_embedding_provider:
            query = text("""
                SELECT id FROM items
                WHERE college_id = :college_id AND status = CAST(:status AS itemstatus) AND id <> :item_id
                  AND text_embedding IS NOT NULL AND text_embedding_provider = :provider
                ORDER BY text_embedding <=> CAST(:vector AS vector)
                LIMIT :limit
            """)
            ids = db.execute(query, {"college_id": college_id, "status": status.value, "item_id": item.id,
                                     "vector": "[" + ",".join(map(str, item.text_embedding)) + "]",
                                     "provider": item.text_embedding_provider,
                                     "limit": VECTOR_CANDIDATE_LIMIT}).scalars().all()
            if ids:
                add(load(ids))
        if item.latitude is not None and item.longitude is not None:
            spatial_ids = db.execute(text("""
                SELECT id FROM items
                WHERE college_id = :college_id AND status = CAST(:status AS itemstatus) AND id <> :item_id
                  AND location IS NOT NULL
                  AND ST_DWithin(location, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography, 50000)
                ORDER BY created_at DESC
                LIMIT 250
            """), {"college_id": college_id, "status": status.value, "item_id": item.id,
                   "lng": item.longitude, "lat": item.latitude}).scalars().all()
            if spatial_ids:
                add(load(spatial_ids))
        # A recent pool also covers older rows without embeddings during migration.
        add(db.scalars(base.order_by(Item.created_at.desc()).limit(VECTOR_CANDIDATE_LIMIT)).all())
    else:
        add(db.scalars(base.order_by(Item.created_at.desc()).limit(FALLBACK_CANDIDATE_LIMIT)).all())
    return list(found.values())


def score_candidate(item: Item, other: Item) -> dict:
    meters = distance_m(item, other)
    hours = time_difference_hours(item.occurred_at, other.occurred_at)
    signals = {
        "image": cosine(item.embedding, other.embedding)
        if (item.image_embedding_provider == other.image_embedding_provider
            or (item.image_embedding_provider is None and other.image_embedding_provider is None)) else None,
        "category": category_similarity(item.category, other.category),
        "text": text_similarity(item, other),
        "location": location_score(meters),
        "time": time_score(hours),
    }
    active_weights = {name: weight for name, weight in WEIGHTS.items() if signals[name] is not None}
    weight_total = sum(active_weights.values())
    normalized_weights = {name: weight / weight_total for name, weight in active_weights.items()} if weight_total else {}
    score = sum((signals[name] or 0.0) * weight for name, weight in normalized_weights.items())
    confidence = "high" if score >= 0.72 else "medium" if score >= 0.48 else "low"
    return {
        "item": other,
        "score": round(score, 4),
        "distance_meters": round(meters, 1),
        "time_difference_hours": round(hours, 1),
        "signals": {name: round(value, 4) if value is not None else None for name, value in signals.items()},
        "weights": {name: round(weight, 4) for name, weight in normalized_weights.items()},
        "confidence": confidence,
    }


def matches_for(db: Session, item: Item) -> list[dict]:
    college_id = _require_college(item)
    results = [score_candidate(item, other) for other in retrieve_candidates(db, item)]
    results = [row for row in results if row["score"] >= 0.18 and row["item"].college_id == college_id]
    return sorted(results, key=lambda row: row["score"], reverse=True)[:10]
