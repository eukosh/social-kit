"""Image or video from a file's first bytes, a URL's extension or a Content-Type. Formats are named by extension."""

import sys

IMAGES = ("jpg", "png", "webp", "gif")
VIDEOS = ("mp4", "mov", "m4v")
HEIC = "heic"
HEAD = 64
"""How many leading bytes a sniff reads."""

EXTENSIONS = {"jpg": "jpg", "jpeg": "jpg", "png": "png", "webp": "webp", "gif": "gif", "heic": HEIC}
EXTENSIONS.update({ext: ext for ext in VIDEOS})
CONTENT_TYPES = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/pjpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/heic": HEIC,
    "image/heif": HEIC,
    "image/heic-sequence": HEIC,
    "image/heif-sequence": HEIC,
    "video/mp4": "mp4",
    "video/quicktime": "mov",
    "video/x-m4v": "m4v",
}
MIME_TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "m4v": "video/x-m4v",
}
HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"hevm", b"hevs", b"mif1", b"msf1"}
# Old QuickTime files open with one of these atoms instead of `ftyp`.
QUICKTIME_ATOMS = {b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"}


def kind(ext: str) -> str:
    return "video" if ext in VIDEOS else "image"


def head(data: bytes) -> str | None:
    """The format whose magic bytes open `data`, or None."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    box = data[4:8]
    if box == b"ftyp":
        # HEIC and MP4 are both ISO media files: the major brand tells them apart.
        brand = data[8:12]
        if brand in HEIF_BRANDS:
            return HEIC
        if brand in (b"avif", b"avis"):
            return None
        if brand == b"qt  ":
            return "mov"
        return "m4v" if brand.startswith(b"M4V") else "mp4"
    return "mov" if box in QUICKTIME_ATOMS else None


def extension(path: str) -> str | None:
    """The format a URL path's extension names, or None."""
    _, dot, ext = path.rpartition("/")[2].rpartition(".")
    return EXTENSIONS.get(ext.lower()) if dot else None


def content_type(value: str | None) -> str | None:
    return CONTENT_TYPES.get((value or "").split(";")[0].strip().lower())


def heic_hint(local: bool) -> str:
    if not local:
        return "skit doesn't send HEIC: host a JPEG and pass its URL."
    if sys.platform == "darwin":
        return "Convert it to JPEG first: sips -s format jpeg IN.heic --out OUT.jpg"
    return "Convert it to JPEG first: magick IN.heic OUT.jpg"
