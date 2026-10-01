"""ImageIntelligenceService: everything CampusPulse derives from a cleaned photo.

    ImageIntelligenceService
      ├── embed()    -> the existing app.ai.get_image_provider() vector (unchanged)
      └── analyze()  -> ImageAnalysis
            ├── colours     (always on, deterministic, Pillow)
            ├── OCR         (none | fake | tesseract) -> safety filter -> safe terms + HMACs
            └── attributes  (none | clip zero-shot labels)

Callers must pass bytes already produced by app.ai.sanitize_uploaded_image (or the
stored upload, which is that output). Raw OCR text exists only inside analyze().
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.ai import get_image_provider
from app.config import settings
from app.vision.attributes import SENSITIVE_OBJECTS, get_attribute_backend
from app.vision.colors import COLOR_VERSION, dominant_colors
from app.vision.ocr import OcrUnavailable, get_ocr_backend
from app.vision.safety import SAFETY_VERSION, classify_ocr_text, identifier_hash


@dataclass
class ImageAnalysis:
    status: str  # "done" or "failed"
    analyzer_version: str
    error_code: str | None = None
    colors: dict = field(default_factory=dict)
    labels: list = field(default_factory=list)
    ocr_terms: list = field(default_factory=list)
    identifier_hashes: list = field(default_factory=list)
    sensitive_text_detected: bool = False
    text_token_count: int = 0

    def __repr__(self) -> str:  # hashes and terms stay out of logs and tracebacks
        return (f"ImageAnalysis(status={self.status!r}, error_code={self.error_code!r}, colors={len(self.colors)}, "
                f"labels={len(self.labels)}, terms={len(self.ocr_terms)}, identifiers={len(self.identifier_hashes)}, "
                f"sensitive={self.sensitive_text_detected})")


class ImageIntelligenceService:
    def __init__(self, ocr=None, attributes=None):
        self.ocr = ocr or get_ocr_backend()
        self.attributes = attributes or get_attribute_backend()

    @property
    def analyzer_version(self) -> str:
        return f"vision-v1;{COLOR_VERSION};ocr={self.ocr.name};{SAFETY_VERSION};attr={self.attributes.name}"

    @staticmethod
    def embed(clean_bytes: bytes) -> tuple[list[float], dict, str]:
        """The existing embedding path, unchanged: vector, provider metadata and provider id."""
        provider = get_image_provider()
        vector, metadata = provider.inspect(clean_bytes)
        provider_id = (metadata.get("embedding_provider") or getattr(provider, "image_provider_id", None)
                       or provider.provider_id)
        return vector, metadata, provider_id

    def analyze(self, clean_bytes: bytes, college_id: int, include_text: bool = True) -> ImageAnalysis:
        """Never raises for OCR or label problems; only an unreadable image fails the analysis.

        include_text=False (resolved items) skips OCR entirely.
        """
        result = ImageAnalysis(status="done", analyzer_version=self.analyzer_version)
        try:
            result.colors = dominant_colors(clean_bytes)
        except Exception:
            result.status, result.error_code = "failed", "image_unreadable"
            return result

        try:
            result.labels = self.attributes.labels(clean_bytes)
        except Exception:
            result.error_code = "attributes_unavailable"
        if any(label.get("kind") == "object" and label.get("label") in SENSITIVE_OBJECTS for label in result.labels):
            result.sensitive_text_detected = True

        if not include_text:
            return result
        try:
            raw_text = self.ocr.extract_text(clean_bytes)
        except OcrUnavailable:
            raw_text, result.error_code = "", "ocr_unavailable"
        except Exception:
            raw_text, result.error_code = "", "ocr_failed"
        classified = classify_ocr_text(raw_text)
        del raw_text
        result.ocr_terms = classified.terms
        result.text_token_count = classified.token_count
        result.sensitive_text_detected = result.sensitive_text_detected or classified.sensitive_detected
        hashes = (identifier_hash(settings.image_identifier_hash_secret, college_id, value)
                  for value in classified.identifiers)
        result.identifier_hashes = list(dict.fromkeys(h for h in hashes if h))
        return result
