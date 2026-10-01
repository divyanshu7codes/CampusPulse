"""Local image intelligence: colours, privacy-filtered OCR and optional labels.

Nothing here calls a hosted service; student photos stay on this server.
See intelligence.py for the overview.
"""
from app.vision.intelligence import ImageAnalysis, ImageIntelligenceService

__all__ = ["ImageAnalysis", "ImageIntelligenceService"]
