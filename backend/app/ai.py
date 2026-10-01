"""Local-first image and text representations with an optional local CLIP backend."""
from __future__ import annotations

from hashlib import blake2b
from io import BytesIO
import re
from math import sqrt

from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import settings

VECTOR_SIZE = 512
MAX_IMAGE_PIXELS = 20_000_000
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_SYNONYMS = {
    "notebook": "laptop", "computer": "laptop", "pc": "laptop",
    "rucksack": "backpack", "purse": "bag", "handbag": "bag",
    "mobile": "phone", "cellphone": "phone", "smartphone": "phone",
    "spectacles": "glasses", "eyeglasses": "glasses", "sneakers": "shoes",
    "trainers": "shoes", "wallets": "wallet", "keys": "key",
}


def normalized_text(text: str) -> list[str]:
    """Tokenize report text and map common campus-item synonyms to one term."""
    return [_SYNONYMS.get(token, token) for token in _TOKEN_RE.findall(text.lower())
            if token not in {"the", "a", "an", "and", "or", "of", "to", "for", "in", "on", "at", "with", "by", "is", "was"}]


def text_vector(text: str) -> list[float]:
    """Stable signed feature-hash vector; lightweight, deterministic and fully offline."""
    vector = [0.0] * VECTOR_SIZE
    tokens = normalized_text(text)
    features = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]
    for feature in features:
        digest = blake2b(feature.encode("utf-8"), digest_size=8).digest()
        slot = int.from_bytes(digest[:4], "little") % VECTOR_SIZE
        vector[slot] += 1.0 if digest[4] & 1 else -1.0
    norm = sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def sanitize_uploaded_image(content: bytes, supplied_mime: str) -> tuple[bytes, str, dict]:
    """Validate and re-encode a photo, stripping metadata and limiting stored dimensions."""
    allowed = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
    expected_format = allowed.get(supplied_mime)
    if not expected_format:
        raise ValueError("unsupported image type")
    try:
        with Image.open(BytesIO(content)) as source:
            detected_format = source.format
            if detected_format != expected_format:
                raise ValueError("image data does not match its declared type")
            original_size = source.size
            if original_size[0] * original_size[1] > MAX_IMAGE_PIXELS:
                raise ValueError("image dimensions are too large")
            image = ImageOps.exif_transpose(source)
            image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            has_alpha = "A" in image.getbands() or "transparency" in image.info
            if has_alpha:
                image = image.convert("RGBA")
                output_format, output_mime = "PNG", "image/png"
            else:
                image = image.convert("RGB")
                output_format, output_mime = "JPEG", "image/jpeg"
            buffer = BytesIO()
            if output_format == "JPEG":
                image.save(buffer, format=output_format, quality=88, optimize=True)
            else:
                image.save(buffer, format=output_format, optimize=True)
            return buffer.getvalue(), output_mime, {
                "width": image.width, "height": image.height,
                "original_width": original_size[0], "original_height": original_size[1],
                "format": output_format.lower(),
            }
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("invalid image data") from exc


class OfflineImageProvider:
    """A local color, spatial, and edge descriptor; no key or model download required."""
    name = "offline-visual-v1"
    provider_id = name

    def embed_text(self, text: str) -> list[float]:
        return text_vector(text)

    def inspect(self, content: bytes) -> tuple[list[float], dict]:
        with Image.open(BytesIO(content)) as source:
            image = source.convert("RGB")
            width, height = image.size
            image.thumbnail((64, 64), Image.Resampling.BILINEAR)

        values: list[float] = []

        def append_histogram(pixels, channel, bins: int, low: int = 0, high: int = 256):
            counts = [0.0] * bins
            for pixel in pixels:
                slot = min(bins - 1, max(0, (int(pixel[channel]) - low) * bins // (high - low)))
                counts[slot] += 1.0
            total = max(1.0, float(len(pixels)))
            values.extend(count / total for count in counts)

        # Global RGB histogram (96), 2x2 regional RGB histograms (192).
        pixels = list(image.getdata())
        for channel in range(3):
            append_histogram(pixels, channel, 32)
        w, h = image.size
        for row in range(2):
            for col in range(2):
                crop = image.crop((col * w // 2, row * h // 2, (col + 1) * w // 2, (row + 1) * h // 2))
                region = list(crop.getdata())
                for channel in range(3):
                    append_histogram(region, channel, 16)
                for channel in range(3):
                    mean = sum(pixel[channel] for pixel in region) / max(1, len(region))
                    variance = sum((pixel[channel] - mean) ** 2 for pixel in region) / max(1, len(region))
                    values.extend((mean / 255.0, sqrt(variance) / 255.0))

        gray = image.convert("L")
        # Coarse luminance layout (64) and local edge profiles (112).
        coarse = gray.resize((8, 8), Image.Resampling.BILINEAR)
        values.extend(pixel / 255.0 for pixel in coarse.getdata())
        grid = list(coarse.getdata())
        values.extend(abs(grid[row * 8 + col + 1] - grid[row * 8 + col]) / 255.0
                      for row in range(8) for col in range(7))
        values.extend(abs(grid[(row + 1) * 8 + col] - grid[row * 8 + col]) / 255.0
                      for row in range(7) for col in range(8))
        # HSV global histograms (24); total descriptor width is exactly 512.
        hsv_pixels = list(image.convert("HSV").getdata())
        for channel, bins, upper in ((0, 8, 256), (1, 8, 256), (2, 8, 256)):
            append_histogram(hsv_pixels, channel, bins, 0, upper)

        if len(values) != VECTOR_SIZE:
            raise RuntimeError("offline image descriptor width is invalid")
        norm = sqrt(sum(value * value for value in values))
        vector = [value / norm for value in values] if norm else values
        return vector, {"width": width, "height": height, "provider": self.name, "embedding_provider": self.provider_id}


class CLIPImageProvider:
    """Optional 512-dimensional local CLIP image and text embeddings."""
    name = "clip"
    _processor = None
    _model = None

    @property
    def provider_id(self) -> str:
        return f"clip:{settings.clip_model}"

    @classmethod
    def _ensure_model(cls):
        if cls._processor is None or cls._model is None:
            try:
                from transformers import CLIPModel, CLIPProcessor
            except ImportError as exc:
                raise RuntimeError("CLIP mode requires: pip install -r requirements-ai.txt") from exc
            cls._processor = CLIPProcessor.from_pretrained(settings.clip_model)
            cls._model = CLIPModel.from_pretrained(settings.clip_model).eval()
        return cls._processor, cls._model

    def embed_text(self, text: str) -> list[float]:
        import torch
        processor, model = self._ensure_model()
        inputs = processor(text=[text or "item"], return_tensors="pt", padding=True, truncation=True)
        with torch.no_grad():
            vector = model.get_text_features(**inputs)
            if not isinstance(vector, torch.Tensor):
                vector = vector.pooler_output
            vector = torch.nn.functional.normalize(vector, dim=-1)[0].cpu().tolist()
        if len(vector) != VECTOR_SIZE:
            raise ValueError("configured CLIP model must produce 512-dimensional text vectors")
        return vector

    def inspect(self, content: bytes) -> tuple[list[float], dict]:
        import torch
        processor, model = self._ensure_model()
        with Image.open(BytesIO(content)) as source:
            image = source.convert("RGB")
            width, height = image.size
        inputs = processor(images=image, return_tensors="pt")
        with torch.no_grad():
            vector = model.get_image_features(**inputs)
            if not isinstance(vector, torch.Tensor):
                vector = vector.pooler_output
            vector = torch.nn.functional.normalize(vector, dim=-1)[0].cpu().tolist()
        if len(vector) != VECTOR_SIZE:
            raise ValueError("configured CLIP model must produce 512-dimensional image vectors")
        return vector, {"width": width, "height": height, "provider": self.name,
                        "embedding_provider": self.provider_id, "model": model.config._name_or_path}


class ResilientImageProvider:
    """Use the configured provider when healthy and transparently fall back offline."""
    def __init__(self, primary):
        self.primary = primary
        self.fallback = OfflineImageProvider()
        self.text_provider_id = None
        self.image_provider_id = None

    def embed_text(self, text: str) -> list[float]:
        try:
            vector = self.primary.embed_text(text)
            self.text_provider_id = self.primary.provider_id
            return vector
        except Exception:
            self.text_provider_id = self.fallback.provider_id
            return self.fallback.embed_text(text)

    def inspect(self, content: bytes) -> tuple[list[float], dict]:
        try:
            vector, metadata = self.primary.inspect(content)
            if len(vector) != VECTOR_SIZE:
                raise ValueError("configured provider returned the wrong vector width")
            self.image_provider_id = self.primary.provider_id
            return vector, {**metadata, "embedding_provider": self.image_provider_id}
        except Exception:
            vector, metadata = self.fallback.inspect(content)
            self.image_provider_id = self.fallback.provider_id
            return vector, {**metadata, "embedding_provider": self.image_provider_id, "fallback_from": "clip"}


def get_image_provider() -> OfflineImageProvider | CLIPImageProvider | ResilientImageProvider:
    if settings.ai_provider.lower() == "clip":
        return ResilientImageProvider(CLIPImageProvider())
    if settings.ai_provider.lower() in {"offline", "mock"}:
        return OfflineImageProvider()
    raise ValueError("AI_PROVIDER must be offline, mock, or clip")
