"""OCR backends. They return raw text that only app.vision.safety may look at.

- none: OCR disabled.
- fake: deterministic text for tests (set FakeOcrBackend.text / .error).
- tesseract: the local `tesseract` binary on the cleaned photo, with a timeout. No
  network, no Python wrapper package. If the binary is missing the analysis carries
  on without text and records error_code "ocr_unavailable".
"""
from __future__ import annotations

from io import BytesIO
import re
import shutil
import subprocess

from PIL import Image, ImageOps

from app.config import settings

_LANGUAGES_RE = re.compile(r"^[a-z_]{3,}(?:\+[a-z_]{3,})*$")


class OcrUnavailable(Exception):
    """The OCR engine cannot run in this environment."""


class OcrFailed(Exception):
    """The OCR engine ran but did not produce a usable result."""


class NoOcrBackend:
    name = "none"

    def extract_text(self, content: bytes) -> str:
        return ""


class FakeOcrBackend:
    name = "fake"
    text = ""
    error: Exception | None = None

    def extract_text(self, content: bytes) -> str:
        if FakeOcrBackend.error is not None:
            raise FakeOcrBackend.error
        return FakeOcrBackend.text


class TesseractOcrBackend:
    name = "tesseract"

    @staticmethod
    def binary() -> str | None:
        return shutil.which("tesseract")

    def extract_text(self, content: bytes) -> str:
        binary = self.binary()
        if not binary:
            raise OcrUnavailable("tesseract binary not found")
        languages = settings.ocr_languages.strip().lower()
        if not _LANGUAGES_RE.match(languages):
            raise OcrUnavailable("invalid OCR_LANGUAGES")
        with Image.open(BytesIO(content)) as source:
            gray = ImageOps.grayscale(source)
        buffer = BytesIO()
        gray.save(buffer, format="PNG")
        try:
            # --psm 11: sparse text, which suits labels on objects better than page layout.
            completed = subprocess.run([binary, "stdin", "stdout", "-l", languages, "--psm", "11"],
                                       input=buffer.getvalue(), capture_output=True,
                                       timeout=settings.ocr_timeout_seconds, check=False)
        except subprocess.TimeoutExpired:
            raise OcrFailed("timeout") from None
        except OSError:
            raise OcrUnavailable("tesseract could not start") from None
        if completed.returncode != 0:
            raise OcrFailed(f"exit status {completed.returncode}")
        return completed.stdout.decode("utf-8", errors="replace")


def get_ocr_backend():
    backend = settings.ocr_backend
    if backend == "tesseract":
        return TesseractOcrBackend()
    if backend == "fake":
        return FakeOcrBackend()
    return NoOcrBackend()
