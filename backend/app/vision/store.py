"""Persistence and lifecycle of item_image_analyses.

- A new photo resets its item's row to "pending" in the same transaction as the photo.
- The background job analyses the stored (already cleaned) upload, then writes the
  result only if the row and the item still point at that exact photo, so a replaced
  photo can never receive stale results.
- Resolving an item clears OCR-derived fields (terms, identifier hashes, sensitive
  flag, text count) and rebuilds search_text from colours and labels only.
- Logs carry ids, status and error codes only: never OCR terms or hashes.
"""
from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import re

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Item, ItemImageAnalysis, ItemStatus
from app.vision.colors import sorted_colors
from app.vision.intelligence import ImageAnalysis, ImageIntelligenceService

logger = logging.getLogger(__name__)
_UPLOAD_PATH_RE = re.compile(r"^/uploads/([0-9a-f]{32}\.(?:jpg|png))$")
_SEARCH_TERM_RE = re.compile(r"[a-z0-9]+")
SEARCH_COLOR_MIN_SHARE = 0.10
MAX_SEARCH_TERMS = 6


def _now() -> datetime:
    return datetime.now(timezone.utc)


def current_analysis(db: Session, item: Item) -> ItemImageAnalysis | None:
    return db.scalar(select(ItemImageAnalysis).where(ItemImageAnalysis.item_id == item.id,
                                                     ItemImageAnalysis.college_id == item.college_id))


def _labels(attributes: dict | None) -> list[dict]:
    return [label for label in (attributes or {}).get("labels", []) if isinstance(label, dict) and label.get("label")]


def build_search_text(colors: dict | None, attributes: dict | None, terms: list | None) -> str:
    """Only safe words: colour names, attribute labels and allow-listed OCR terms."""
    words = [name for name, share in sorted_colors(colors) if share >= SEARCH_COLOR_MIN_SHARE]
    words += [str(label["label"]) for label in _labels(attributes)]
    words += [str(term) for term in terms or []]
    return " ".join(dict.fromkeys(word.lower() for word in words))


def _clear(row: ItemImageAnalysis) -> None:
    row.status, row.error_code = "pending", None
    row.colors, row.attributes, row.ocr_terms, row.identifier_hashes = {}, {}, [], []
    row.sensitive_text_detected, row.search_text = False, ""


def reset_for_new_photo(db: Session, item: Item, service: ImageIntelligenceService | None = None) -> ItemImageAnalysis:
    """Mark the item's analysis pending for its current photo. The caller commits."""
    row = current_analysis(db, item)
    if row is None:
        row = ItemImageAnalysis(item_id=item.id, college_id=item.college_id)
        db.add(row)
    _clear(row)
    row.image_path = item.image_path
    row.analyzer_version = (service or ImageIntelligenceService()).analyzer_version
    row.updated_at = _now()
    return row


def clear_text_evidence(db: Session, item: Item) -> None:
    """Privacy minimisation when an item is resolved. The caller commits."""
    row = current_analysis(db, item)
    if row is None:
        return
    row.ocr_terms, row.identifier_hashes, row.sensitive_text_detected = [], [], False
    row.attributes = {key: value for key, value in (row.attributes or {}).items() if key != "text_tokens"}
    row.search_text = build_search_text(row.colors, row.attributes, [])
    row.updated_at = _now()


def read_upload(image_path: str | None) -> bytes | None:
    """Bytes of a stored upload. Only names the API itself generates are accepted."""
    match = _UPLOAD_PATH_RE.match(image_path or "")
    if not match:
        return None
    path = Path(settings.upload_dir, match.group(1))
    try:
        return path.read_bytes()
    except OSError:
        return None


def _apply(row: ItemImageAnalysis, result: ImageAnalysis, include_text: bool) -> None:
    row.status, row.error_code, row.analyzer_version = result.status, result.error_code, result.analyzer_version
    row.colors = result.colors
    attributes: dict = {"labels": result.labels}
    if include_text:
        attributes["text_tokens"] = result.text_token_count
    row.attributes = attributes
    row.ocr_terms = result.ocr_terms if include_text else []
    row.identifier_hashes = result.identifier_hashes if include_text else []
    row.sensitive_text_detected = result.sensitive_text_detected if include_text else False
    row.search_text = build_search_text(row.colors, row.attributes, row.ocr_terms)
    row.updated_at = _now()


def run_analysis(db: Session, item_id: int, college_id: int, image_path: str,
                 service: ImageIntelligenceService | None = None) -> str:
    """Analyse one photo version and store the result. Returns the outcome; never raises."""
    service = service or ImageIntelligenceService()
    try:
        db.expire_all()  # sessions keep objects after commit; always decide on fresh rows
        content = read_upload(image_path)
        result = None
        if content is not None:
            item = db.scalar(select(Item).where(Item.id == item_id, Item.college_id == college_id))
            include_text = bool(item) and item.status != ItemStatus.resolved
            result = service.analyze(content, college_id, include_text=include_text)
        db.rollback()  # end the read transaction before locking for the write
        # Lock order matches claim review: item first, then its analysis row.
        item = db.scalar(select(Item).where(Item.id == item_id, Item.college_id == college_id).with_for_update())
        row = db.scalar(select(ItemImageAnalysis).where(ItemImageAnalysis.item_id == item_id,
                                                        ItemImageAnalysis.college_id == college_id).with_for_update())
        if item is None or row is None or item.image_path != image_path or row.image_path != image_path:
            db.rollback()
            return "superseded"
        if result is None:
            _clear(row)
            row.status, row.error_code, row.updated_at = "skipped", "image_missing", _now()
        else:
            # Re-check resolution under the lock: a claim may have been approved meanwhile.
            _apply(row, result, include_text=item.status != ItemStatus.resolved)
        db.commit()
        logger.info("Image analysis item_id=%s status=%s error_code=%s", item_id, row.status, row.error_code)
        return row.status
    except Exception as exc:
        db.rollback()
        logger.warning("Image analysis failed item_id=%s error=%s", item_id, type(exc).__name__)
        try:
            row = db.scalar(select(ItemImageAnalysis).where(ItemImageAnalysis.item_id == item_id,
                                                            ItemImageAnalysis.college_id == college_id))
            if row is not None and row.image_path == image_path:
                _clear(row)
                row.status, row.error_code, row.updated_at = "failed", "analysis_error", _now()
                db.commit()
        except Exception:
            db.rollback()
        return "failed"


def notify_after_analysis(db: Session, item_id: int, college_id: int, image_path: str) -> None:
    """Run match notifications once, for the photo version that was just analysed."""
    from app import notifications  # imported here: notifications -> matching -> vision
    item = db.scalar(select(Item).where(Item.id == item_id, Item.college_id == college_id))
    if item is not None and item.image_path == image_path:
        notifications.safe_notify_matches(db, item)  # never raises; duplicates are skipped by key


def analyze_in_background(db: Session, item_id: int, college_id: int, image_path: str) -> None:
    """BackgroundTasks entry point (runs in a worker thread after the response).

    Matching notifications run once the analysis has finished as done, failed or skipped, using
    whatever signals exist. BackgroundTasks live in the API process: a restart while a photo is
    pending leaves the row "pending" until `python -m app.cli images analyze --missing-only`.
    """
    try:
        outcome = run_analysis(db, item_id, college_id, image_path)
        if outcome in ("done", "failed", "skipped"):
            notify_after_analysis(db, item_id, college_id, image_path)
    except Exception as exc:
        logger.warning("Post-analysis matching failed item_id=%s error=%s", item_id, type(exc).__name__)
    finally:
        db.close()


def safe_view(item: Item, row: ItemImageAnalysis | None) -> dict:
    """What an owner or college admin may see. Never raw text, terms of resolved items or hashes."""
    current = row is not None and bool(item.image_path) and row.image_path == item.image_path
    resolved = item.status == ItemStatus.resolved
    view = {"item_id": item.id, "status": "none", "analyzer_version": None, "error_code": None, "colors": [],
            "labels": [], "text_terms": [], "visible_text_found": False, "identifier_count": 0,
            "sensitive_text_detected": False, "text_cleared": resolved, "updated_at": None}
    if not current:
        return view
    view.update(status=row.status, analyzer_version=row.analyzer_version, error_code=row.error_code,
                updated_at=row.updated_at)
    if row.status != "done":
        return view
    view["colors"] = [{"name": name, "share": share} for name, share in sorted_colors(row.colors)]
    view["labels"] = [{"kind": str(label.get("kind", "object")), "label": str(label["label"]),
                       "confidence": float(label.get("confidence", 0))} for label in _labels(row.attributes)]
    if not resolved:
        terms = list(row.ocr_terms or [])
        identifiers = len(row.identifier_hashes or [])
        view.update(text_terms=terms, identifier_count=identifiers,
                    sensitive_text_detected=bool(row.sensitive_text_detected),
                    visible_text_found=bool(terms or identifiers or row.sensitive_text_detected
                                            or (row.attributes or {}).get("text_tokens")))
    return view


def search_condition(q: str):
    """Every word must appear in the report text or the photo's safe search_text.

    Identifier hashes are never searched. The caller already restricts Item to one college;
    the analysis row must also be the same college and the same (current) photo.
    """
    conditions = []
    for word in list(dict.fromkeys(_SEARCH_TERM_RE.findall(q.lower())))[:MAX_SEARCH_TERMS]:
        pattern = f"%{word}%"  # words are [a-z0-9] only, so no LIKE wildcards can be injected
        photo_match = exists().where(ItemImageAnalysis.item_id == Item.id,
                                     ItemImageAnalysis.college_id == Item.college_id,
                                     ItemImageAnalysis.image_path == Item.image_path,
                                     ItemImageAnalysis.search_text.ilike(pattern))
        conditions.append(or_(Item.title.ilike(pattern), Item.description.ilike(pattern), Item.category.ilike(pattern),
                              Item.location_name.ilike(pattern), photo_match))
    return conditions


def backfill(db: Session, college_id: int | None = None, missing_only: bool = False,
             service: ImageIntelligenceService | None = None, notify: bool = False) -> list[tuple[int, str]]:
    """Analyse stored photos one item at a time. Safe to repeat: one row per item, upserted.

    Sends no match notifications unless notify=True (CLI --notify).
    """
    service = service or ImageIntelligenceService()
    query = select(Item.id, Item.college_id).where(Item.image_path.is_not(None)).order_by(Item.id)
    if college_id is not None:
        query = query.where(Item.college_id == college_id)
    outcomes = []
    for item_id, item_college in db.execute(query).all():
        item = db.scalar(select(Item).where(Item.id == item_id, Item.college_id == item_college))
        row = current_analysis(db, item)
        if missing_only and row is not None and row.image_path == item.image_path and row.status != "pending":
            outcomes.append((item_id, "unchanged"))
            continue
        reset_for_new_photo(db, item, service)
        db.commit()
        outcome = run_analysis(db, item.id, item.college_id, item.image_path, service)
        outcomes.append((item_id, outcome))
        if notify and outcome in ("done", "failed", "skipped"):
            notify_after_analysis(db, item.id, item.college_id, item.image_path)
    return outcomes
