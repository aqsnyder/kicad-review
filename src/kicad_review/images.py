"""Pictures: how large KiCad shows them, and how they get into the page."""

from __future__ import annotations

import base64
import io
import mimetypes
import struct
from pathlib import Path

_MM_PER_INCH = 25.4
# KiCad takes a picture that doesn't state its resolution at 300 pixels per inch
_PIXELS_PER_INCH = 300


def picture_size(raw: bytes) -> tuple[float, float] | None:
    """Width and height in mm that KiCad gives a PNG or JPEG at scale 1; None for anything else."""
    found = _png(raw) if raw.startswith(b"\x89PNG\r\n\x1a\n") else _jpeg(raw) if raw.startswith(b"\xff\xd8") else None
    if not found or not found[0] or not found[1]:
        return None
    w, h, ppi = found
    return w * _MM_PER_INCH / ppi, h * _MM_PER_INCH / ppi


def _resolution(count: int, per_cm: bool) -> int:
    """KiCad keeps whole pixels per inch or per centimeter; up to 1 means that nothing is stated."""
    if count <= 1:
        return _PIXELS_PER_INCH
    return round(count * 2.54) if per_cm else count


def _png(raw: bytes) -> tuple[int, int, int] | None:
    w = h = 0
    ppi, i = _PIXELS_PER_INCH, 8
    while i + 8 <= len(raw):
        length, kind = struct.unpack(">I4s", raw[i : i + 8])
        body = raw[i + 8 : i + 8 + length]
        if kind == b"IHDR" and len(body) >= 8:
            w, h = struct.unpack(">II", body[:8])
        elif kind == b"pHYs" and len(body) >= 9:
            across, _, unit = struct.unpack(">IIB", body[:9])
            ppi = _resolution(across // 100, True) if unit == 1 else _resolution(across, False)
        elif kind == b"IDAT":
            break
        i += length + 12
    return (w, h, ppi) if w and h else None


def _jpeg(raw: bytes) -> tuple[int, int, int] | None:
    ppi, i = _PIXELS_PER_INCH, 2
    while i + 4 <= len(raw) and raw[i] == 0xFF:
        kind, length = raw[i + 1], struct.unpack(">H", raw[i + 2 : i + 4])[0]
        body = raw[i + 4 : i + 2 + length]
        if kind == 0xE0 and body.startswith(b"JFIF\0") and len(body) >= 12:
            ppi = _resolution(struct.unpack(">H", body[8:10])[0], body[7] == 2)
        elif 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC) and len(body) >= 5:
            h, w = struct.unpack(">HH", body[1:5])
            return w, h, ppi
        i += 2 + length
    return None


def _kind(raw: bytes) -> str:
    if raw.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if raw.startswith(b"GIF8"):
        return "image/gif"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def data_uri(raw: bytes, mime: str = "", max_dim: int = 1280, quality: int = 82) -> str:
    """A picture as a data URI: shrunk to WebP where Pillow is installed and that is smaller, else as it is."""
    mime = mime or _kind(raw)
    try:
        from PIL import Image  # type: ignore

        with Image.open(io.BytesIO(raw)) as im:
            w, h = im.size
            large = max(w, h) > max_dim
            if large:
                scale = max_dim / max(w, h)
                im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="WEBP", quality=quality, method=5)
        if large or len(buf.getvalue()) < len(raw):
            raw, mime = buf.getvalue(), "image/webp"
    except Exception:
        pass
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def encode_image_data_uri(path: Path, max_dim: int = 1280, quality: int = 82) -> str:
    """Encode an image file as a self-contained data URI, "" where there is none."""
    if not path.is_file():
        return ""
    return data_uri(path.read_bytes(), mimetypes.guess_type(path.name)[0] or "", max_dim, quality)
