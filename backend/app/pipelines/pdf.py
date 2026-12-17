"""PDF pipeline: use the text layer when present, OCR only the pages that need it."""
import cv2
import fitz  # PyMuPDF
import numpy as np

from .ocr import ocr_image
from .types import CorruptFileError, ExtractedContent, PageContent

MIN_TEXT_CHARS = 30      # below this a page is treated as scanned
OCR_DPI = 200


def extract_pdf(path) -> ExtractedContent:
    try:
        doc = fitz.open(path)
    except Exception as e:  # fitz raises various errors for broken files
        raise CorruptFileError("cannot open PDF: file is damaged or not a valid PDF") from e  # no raw message: it contains server paths
    if doc.needs_pass:
        raise CorruptFileError("PDF is password protected")
    if doc.page_count == 0:
        raise CorruptFileError("PDF has no pages")

    out = ExtractedContent(file_type="pdf")
    for i, page in enumerate(doc, start=1):
        try:
            text = _layout_text(page)
            if len(text) >= MIN_TEXT_CHARS:
                out.pages.append(PageContent(page=i, text=text, method="text_layer"))
                continue
            pix = page.get_pixmap(dpi=OCR_DPI)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            if pix.n == 4:
                arr = cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)
            elif pix.n == 3:
                arr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
            ocr_text, conf = ocr_image(arr)
            out.pages.append(
                PageContent(page=i, text=ocr_text, method="ocr", ocr_confidence=conf)
            )
            if conf < 60:
                out.warnings.append(f"page {i}: low OCR confidence ({conf:.0f})")
        except Exception as e:
            # one bad page must not kill a 1000-page document
            out.warnings.append(f"page {i}: failed ({e})")
            out.pages.append(PageContent(page=i, text="", method="failed"))
    doc.close()
    if not any(p.text.strip() for p in out.pages):
        raise CorruptFileError("no text could be extracted from any page")
    return out


def _layout_text(page) -> str:
    """Rebuild visual lines from word boxes so 'Total   9245.17' stays on one line.

    PyMuPDF's plain text mode emits table cells and label/value pairs on separate
    lines, which breaks label-based extraction.
    """
    words = page.get_text("words")  # x0, y0, x1, y1, word, block, line, wno
    if not words:
        return ""
    words.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines, cur, cur_y, cur_h = [], [], None, 0.0
    for w in words:
        yc, h = (w[1] + w[3]) / 2, w[3] - w[1]
        if cur and abs(yc - cur_y) > max(cur_h, h) * 0.5:
            lines.append(cur)
            cur = []
        if not cur:
            cur_y, cur_h = yc, h
        cur.append(w)
    lines.append(cur)
    out = []
    for ln in lines:
        ln.sort(key=lambda w: w[0])
        parts = [ln[0][4]]
        for prev, w in zip(ln, ln[1:]):
            parts.append(("   " if w[0] - prev[2] > 12 else " ") + w[4])
        out.append("".join(parts))
    return "\n".join(out).strip()
