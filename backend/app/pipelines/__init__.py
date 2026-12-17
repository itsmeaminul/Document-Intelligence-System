from pathlib import Path

from .detect import detect_kind
from .image import extract_image
from .pdf import extract_pdf
from .spreadsheet import extract_spreadsheet
from .types import (
    CorruptFileError,
    ExtractedContent,
    PageContent,
    ProcessingError,
    UnsupportedFileError,
)


def process_file(path: str | Path) -> ExtractedContent:
    """Detect the file type and run the matching pipeline."""
    path = Path(path)
    file_type, subtype = detect_kind(path)
    if file_type == "pdf":
        return extract_pdf(path)
    if file_type == "image":
        return extract_image(path)
    return extract_spreadsheet(path, subtype)


__all__ = [
    "process_file",
    "detect_kind",
    "ExtractedContent",
    "PageContent",
    "ProcessingError",
    "CorruptFileError",
    "UnsupportedFileError",
]
