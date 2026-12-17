"""File type detection by magic bytes (never trust the extension or client MIME)."""
from pathlib import Path

from .types import UnsupportedFileError

OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy .xls container


def detect_kind(path: Path) -> tuple[str, str]:
    """Return (file_type, subtype). file_type: pdf|image|spreadsheet."""
    with open(path, "rb") as f:
        head = f.read(16)
    if not head:
        raise UnsupportedFileError("empty file")
    if head.startswith(b"%PDF"):
        return "pdf", "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "jpg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "image", "tiff"
    if head.startswith(OLE2):
        return "spreadsheet", "xls"
    if head.startswith(b"PK\x03\x04") and path.suffix.lower() == ".xlsx":
        return "spreadsheet", "xlsx"
    if path.suffix.lower() == ".csv" and _looks_like_text(path):
        return "spreadsheet", "csv"
    raise UnsupportedFileError(f"unsupported or unrecognised file type: {path.name}")


def _looks_like_text(path: Path) -> bool:
    with open(path, "rb") as f:
        sample = f.read(4096)
    return b"\x00" not in sample
