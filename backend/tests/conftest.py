"""Shared test configuration, loaded before any test module imports the app."""
import os

import pytest

# Tests never send real email: verification messages go to app.email.MEMORY_OUTBOX.
os.environ["EMAIL_BACKEND"] = "memory"
# Tests never need Tesseract or CLIP: OCR text comes from FakeOcrBackend, labels are off.
os.environ["OCR_BACKEND"] = "fake"
os.environ["ATTRIBUTE_BACKEND"] = "none"
# Test-only HMAC key for identifier fingerprints (never a real secret).
os.environ["IMAGE_IDENTIFIER_HASH_SECRET"] = "test-only-identifier-key"


@pytest.fixture(autouse=True)
def reset_fake_ocr():
    from app.vision.ocr import FakeOcrBackend
    FakeOcrBackend.text, FakeOcrBackend.error = "", None
    yield
    FakeOcrBackend.text, FakeOcrBackend.error = "", None
