"""OCR privacy filter: decide what, if anything, from recognised text may be stored.

Raw OCR text never leaves this module. It is split three ways:

- safe descriptive terms: brand, product, material and colour words from a fixed
  vocabulary, plus short model codes such as "750ml" or "a52". Unknown words are
  dropped, which is what keeps names off ID cards and notebooks out of storage.
- identifier-like strings (serial numbers, asset tags, IMEIs, long letter+digit
  codes): returned only so the caller can HMAC them; never stored or logged in clear.
- sensitive personal information (emails, phone numbers, Aadhaar-style and card-like
  digit runs, roll/student/registration numbers, ID-card fields): discarded, and
  only the fact that something sensitive was seen is reported.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import hmac
import re
import unicodedata

SAFETY_VERSION = "safety-v2"  # v2: part/model numbers are model text, not unique identifiers
MAX_TERMS = 40
MAX_MODEL_CODE_CHARS = 20
MAX_IDENTIFIERS = 20
MAX_OCR_CHARS = 5000

# Fixed vocabulary of descriptive words worth keeping. Anything else is dropped.
BRANDS = {
    # phones, laptops, audio, accessories
    "apple", "iphone", "ipad", "macbook", "airpods", "samsung", "galaxy", "xiaomi", "redmi", "mi", "poco", "oneplus",
    "realme", "oppo", "vivo", "iqoo", "motorola", "moto", "nokia", "google", "pixel", "nothing", "infinix", "tecno",
    "lava", "hp", "dell", "lenovo", "thinkpad", "ideapad", "asus", "vivobook", "zenbook", "rog", "acer", "aspire",
    "nitro", "msi", "microsoft", "surface", "huawei", "honor", "sony", "bose", "jbl", "boat", "noise", "boult",
    "skullcandy", "sennheiser", "zebronics", "portronics", "anker", "ambrane", "mivi", "logitech", "sandisk",
    "kingston", "seagate", "wd", "casio", "titan", "fastrack", "fossil", "timex", "sonata", "fitbit", "amazfit",
    "garmin", "kindle", "canon", "nikon", "gopro",
    # bottles, lunch boxes, stationery
    "milton", "cello", "borosil", "tupperware", "signoraware", "nayasa", "pigeon", "prestige", "thermos", "hydro",
    "flask", "classmate", "parker", "reynolds", "camlin", "faber", "castell", "pilot", "uniball", "staedtler",
    "natraj", "apsara", "doms", "linc", "navneet",
    # bags, clothing, eyewear, shoes
    "skybags", "wildcraft", "american", "tourister", "safari", "vip", "aristocrat", "fastrack", "nike", "adidas",
    "puma", "reebok", "asics", "skechers", "bata", "campus", "woodland", "levis", "decathlon", "quechua", "kipsta",
    "domyos", "rayban", "ray", "ban", "lenskart", "vincent", "chase", "oakley", "titaneye", "hrx", "fila",
    "jansport", "herschel", "northface", "columbia",
}
ITEM_WORDS = {
    "phone", "mobile", "laptop", "notebook", "tablet", "charger", "adapter", "cable", "usb", "type", "earbuds",
    "earphones", "headphones", "headset", "buds", "pods", "speaker", "powerbank", "power", "bank", "mouse",
    "keyboard", "watch", "smartwatch", "band", "calculator", "scientific", "camera", "lens", "pendrive", "drive",
    "bottle", "flask", "tumbler", "mug", "lunch", "box", "tiffin", "bag", "backpack", "sling", "wallet", "purse",
    "pouch", "case", "cover", "umbrella", "jacket", "hoodie", "sweater", "cap", "helmet", "shoes", "sneakers",
    "glasses", "spectacles", "sunglasses", "goggles", "keys", "key", "keychain", "book", "diary", "pen", "pencil",
    "geometry", "instrument", "kit", "file", "folder", "bicycle", "cycle", "lock", "ring", "bracelet", "chain",
    "earring", "locket", "airpod",
}
DESCRIPTORS = {
    "stainless", "steel", "aluminium", "aluminum", "plastic", "leather", "fabric", "canvas", "nylon", "polyester",
    "denim", "glass", "metal", "wooden", "silicone", "rubber", "insulated", "thermosteel", "vacuum", "wireless",
    "bluetooth", "pro", "max", "mini", "plus", "ultra", "lite", "air", "edge", "neo", "series", "edition", "sport",
    "classic", "original", "gaming", "smart", "digital", "analog", "solar", "waterproof", "kids", "junior",
    "black", "white", "gray", "grey", "silver", "gold", "golden", "red", "maroon", "orange", "yellow", "green",
    "teal", "blue", "navy", "purple", "violet", "pink", "brown", "beige", "cream", "transparent",
}
SAFE_WORDS = BRANDS | ITEM_WORDS | DESCRIPTORS

# Words that mark an identity document; their presence alone sets the sensitive flag.
_DOCUMENT_RE = re.compile(
    r"\b(?:name|father|mother|guardian|d\.?o\.?b|date of birth|address|blood group|aadhaa?r|uidai|"
    r"identity card|id card|valid (?:upto|up to|till)|emergency contact)\b")
# Serials, asset tags and IMEIs introduced by a label: identifier (hashed), not sensitive.
_LABELLED_IDENTIFIER_RE = re.compile(
    r"\b(?:serial(?:\s*(?:no|num|number)\b)?|s\s*/\s*n|sn|imei\s*\d?|asset(?:\s*(?:tag|id|no|code)\b)?|tag\s*no|"
    r"service\s*tag)\b\s*[:#.\-]?\s*([a-z0-9](?:[a-z0-9\-/]{2,40}[a-z0-9])?)")
# Part and model numbers are printed on every unit of a model: model text, never a unique identifier.
_MODEL_NUMBER_RE = re.compile(
    r"\b(?:p\s*/\s*n|part\s*(?:no|num|number)?|model\s*(?:no|num|number)?|mfr\s*part(?:\s*no)?)\b\s*[:#.\-]?\s*"
    r"([a-z0-9](?:[a-z0-9\-/]{0,30}[a-z0-9])?)")
# Student and staff numbers introduced by a label: sensitive, dropped.
_PERSON_NUMBER_RE = re.compile(
    r"\b(?:roll|enrol(?:l)?ment|student\s*id|reg(?:istration)?|admission|scholar|emp(?:loyee)?\s*(?:id|code)|"
    r"id)\b\s*(?:(?:no|num|number)\b)?\s*[:#.\-]?\s*([a-z0-9](?:[a-z0-9\-/]{1,30}[a-z0-9])?)")
_EMAIL_RE = re.compile(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}")
# Ten or more digits, allowing separators: phone numbers, Aadhaar (12), cards (13-19).
_LONG_DIGITS_RE = re.compile(r"\+?\d(?:[\s\-.]?\d){9,}")
# Typical college roll numbers: 21ec042, 2021ucs1234.
_ROLL_LIKE_RE = re.compile(r"^(?:19|20)?\d{2}[a-z]{2,6}\d{2,5}$")
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[\-/][a-z0-9]+)*")


@dataclass
class OcrClassification:
    terms: list[str] = field(default_factory=list)
    # Normalised identifier values, held in memory only so the caller can hash them.
    identifiers: list[str] = field(default_factory=list)
    sensitive_detected: bool = False
    token_count: int = 0

    def __repr__(self) -> str:  # never show identifier values in tracebacks or logs
        return (f"OcrClassification(terms={len(self.terms)}, identifiers={len(self.identifiers)}, "
                f"sensitive_detected={self.sensitive_detected}, token_count={self.token_count})")


def normalize_text(raw: str) -> str:
    """Lowercase, unify Unicode forms, strip punctuation that never matters and collapse whitespace."""
    # Symbols (™, ®, ©, arrows...) become spaces first: NFKC would turn "™" into the letters "tm".
    text = "".join(" " if unicodedata.category(ch).startswith("S") and ch != "+" else ch for ch in raw or "")
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[^a-z0-9@.+\-/:#\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _compact(token: str) -> str:
    return re.sub(r"[^a-z0-9]", "", token)


def classify_ocr_text(raw: str) -> OcrClassification:
    result = OcrClassification()
    # Bounded input; whitespace is collapsed to single spaces, so the label patterns stay cheap.
    text = normalize_text((raw or "")[:MAX_OCR_CHARS])
    if not text:
        return result
    if _DOCUMENT_RE.search(text):
        result.sensitive_detected = True

    identifiers: list[str] = []

    def take_identifier(match: re.Match) -> str:
        value = _compact(match.group(1))
        if len(value) >= 4:
            identifiers.append(value)
        return " "

    def drop_sensitive(_match: re.Match) -> str:
        result.sensitive_detected = True
        return " "

    terms: list[str] = []

    def take_model_number(match: re.Match) -> str:
        value = _compact(match.group(1))
        if not (any(ch.isalpha() for ch in value) and any(ch.isdigit() for ch in value)):
            return match.group(0)  # "part of", "model railway": not a code, leave the words alone
        if 2 <= len(value) <= MAX_MODEL_CODE_CHARS:
            terms.append(value)  # shared by every unit of a model: safe model text, not an identifier
        return " "

    text = _EMAIL_RE.sub(drop_sensitive, text)
    text = _MODEL_NUMBER_RE.sub(take_model_number, text)
    text = _LABELLED_IDENTIFIER_RE.sub(take_identifier, text)
    text = _PERSON_NUMBER_RE.sub(drop_sensitive, text)
    text = _LONG_DIGITS_RE.sub(drop_sensitive, text)

    for token in _TOKEN_RE.findall(text):
        result.token_count += 1
        compact = _compact(token)
        has_digit = any(ch.isdigit() for ch in compact)
        has_alpha = any(ch.isalpha() for ch in compact)
        if has_digit and has_alpha:
            if _ROLL_LIKE_RE.match(compact):
                result.sensitive_detected = True
            elif len(compact) >= 8:
                identifiers.append(compact)
            elif len(compact) >= 2:
                terms.append(compact)  # short model code: "750ml", "a52", "x1"
        elif has_alpha and compact in SAFE_WORDS:
            terms.append(compact)
        # Bare numbers and unknown words (possibly names) are dropped.

    result.terms = list(dict.fromkeys(terms))[:MAX_TERMS]
    result.identifiers = list(dict.fromkeys(identifiers))[:MAX_IDENTIFIERS]
    return result


def identifier_hash(secret: str, college_id: int, value: str) -> str | None:
    """HMAC-SHA256 fingerprint of a normalised identifier, scoped to one college.

    Without a configured secret nothing is produced and the identifier is discarded.
    """
    if not secret:
        return None
    message = f"campuspulse:image-identifier:v1:{college_id}:{_compact(value.lower())}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
