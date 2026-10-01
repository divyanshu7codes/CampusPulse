"""Optional structured labels for a photo (probable object type and material).

- none (default): no labels.
- clip: zero-shot CLIP labels, reusing the model loaded by app.ai.CLIPImageProvider.
  Needs the optional CLIP build (torch CPU + transformers) and the model weights;
  if either is missing the analysis carries on without labels. A label is kept only
  above a confidence floor, and it is a probability among a fixed list, not a
  detection: it can be wrong. Labels never change match scores in this phase.
"""
from __future__ import annotations

from io import BytesIO

from PIL import Image

from app.config import settings

OBJECT_LABELS = ("backpack", "handbag", "wallet", "laptop", "phone", "tablet", "earphones", "headphones",
                 "charger", "power bank", "smartwatch", "watch", "water bottle", "lunch box", "umbrella",
                 "glasses", "sunglasses", "keys", "id card", "book", "notebook", "pen", "calculator", "jacket",
                 "cap", "shoes", "helmet", "bicycle", "jewellery", "mouse")
MATERIAL_LABELS = ("leather", "metal", "plastic", "fabric", "glass", "rubber")
OBJECT_MIN_CONFIDENCE = 0.30
MATERIAL_MIN_CONFIDENCE = 0.45
# A probable ID card is treated as sensitive: the photo likely shows personal details.
SENSITIVE_OBJECTS = {"id card"}


class NoAttributeBackend:
    name = "none"

    def labels(self, content: bytes) -> list[dict]:
        return []


class ClipAttributeBackend:
    @property
    def name(self) -> str:
        return f"clip:{settings.clip_model}"

    def labels(self, content: bytes) -> list[dict]:
        import torch

        from app.ai import CLIPImageProvider
        processor, model = CLIPImageProvider._ensure_model()
        with Image.open(BytesIO(content)) as source:
            image = source.convert("RGB")
        results = []
        for kind, labels, floor, prompt in (
            ("object", OBJECT_LABELS, OBJECT_MIN_CONFIDENCE, "a photo of a {}"),
            ("material", MATERIAL_LABELS, MATERIAL_MIN_CONFIDENCE, "a photo of an object made of {}"),
        ):
            inputs = processor(text=[prompt.format(label) for label in labels], images=image,
                               return_tensors="pt", padding=True)
            with torch.no_grad():
                probabilities = model(**inputs).logits_per_image.softmax(dim=-1)[0].tolist()
            best = max(range(len(labels)), key=probabilities.__getitem__)
            if probabilities[best] >= floor:
                results.append({"kind": kind, "label": labels[best], "confidence": round(probabilities[best], 3),
                                "provider": self.name})
        return results


def get_attribute_backend():
    return ClipAttributeBackend() if settings.attribute_backend == "clip" else NoAttributeBackend()
