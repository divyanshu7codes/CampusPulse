"""Deterministic dominant-colour names for a cleaned photo, using Pillow only.

Each pixel of a small thumbnail is named from a fixed palette by hue, saturation and
brightness. Pixels near the centre weigh up to five times more than the corners, so a
plain table or floor behind an item does not completely dominate. This is a centre
weighting, not object segmentation: a busy background still shows up.
"""
from __future__ import annotations

from colorsys import rgb_to_hsv
from io import BytesIO
from math import hypot

from PIL import Image

COLOR_VERSION = "colors-v1"
SAMPLE_SIZE = 64
MIN_SHARE = 0.05
MAX_COLORS = 5
PALETTE = ("black", "white", "gray", "brown", "beige", "red", "orange", "yellow", "green", "teal", "blue", "navy",
           "purple", "pink")


def color_name(red: int, green: int, blue: int) -> str:
    hue, saturation, value = rgb_to_hsv(red / 255, green / 255, blue / 255)
    hue *= 360
    if value < 0.18:
        return "black"
    if saturation < 0.15:
        if value >= 0.82:
            return "white"
        return "black" if value < 0.30 else "gray"
    if 12 <= hue < 50:
        if value < 0.55:
            return "brown"
        if saturation < 0.35:
            return "beige"
    if saturation < 0.25 and value < 0.45:
        return "gray"
    if hue < 12 or hue >= 345:
        return "pink" if saturation < 0.45 and value > 0.70 else "red"
    if hue < 40:
        return "orange"
    if hue < 68:
        return "yellow"
    if hue < 165:
        return "green"
    if hue < 195:
        return "teal"
    if hue < 255:
        return "navy" if value < 0.45 else "blue"
    if hue < 290:
        return "purple"
    return "pink"


def dominant_colors(content: bytes) -> dict[str, float]:
    """Named colours with their centre-weighted share of the photo, largest first."""
    with Image.open(BytesIO(content)) as source:
        image = source.convert("RGB")
    image.thumbnail((SAMPLE_SIZE, SAMPLE_SIZE), Image.Resampling.BILINEAR)
    width, height = image.size
    max_distance = hypot(0.5, 0.5)
    totals: dict[str, float] = {}
    total_weight = 0.0
    for index, (red, green, blue) in enumerate(image.getdata()):
        x, y = index % width, index // width
        distance = hypot((x + 0.5) / width - 0.5, (y + 0.5) / height - 0.5) / max_distance
        weight = 1.0 - 0.8 * distance  # 1.0 at the centre, 0.2 in the corners
        name = color_name(red, green, blue)
        totals[name] = totals.get(name, 0.0) + weight
        total_weight += weight
    if not total_weight:
        return {}
    shares = sorted(((name, value / total_weight) for name, value in totals.items()),
                    key=lambda pair: (-pair[1], PALETTE.index(pair[0])))
    return {name: round(share, 2) for name, share in shares[:MAX_COLORS] if share >= MIN_SHARE}


def sorted_colors(colors: dict | None) -> list[tuple[str, float]]:
    """Stored colours in a stable order (JSON object order is not relied on)."""
    items = [(str(name), float(share)) for name, share in (colors or {}).items() if name in PALETTE]
    return sorted(items, key=lambda pair: (-pair[1], PALETTE.index(pair[0])))
