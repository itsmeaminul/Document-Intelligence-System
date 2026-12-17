"""Image pipeline: JPG / PNG / multi-frame TIFF."""
import cv2
import numpy as np
from PIL import Image, ImageSequence, UnidentifiedImageError

from .ocr import ocr_image
from .types import CorruptFileError, ExtractedContent, PageContent

Image.MAX_IMAGE_PIXELS = 200_000_000  # decompression-bomb guard


def extract_image(path) -> ExtractedContent:
    try:
        im = Image.open(path)
        im.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise CorruptFileError("cannot decode image: file is damaged") from e

    out = ExtractedContent(file_type="image")
    for i, frame in enumerate(ImageSequence.Iterator(im), start=1):
        arr = cv2.cvtColor(np.array(frame.convert("RGB")), cv2.COLOR_RGB2BGR)
        text, conf = ocr_image(arr)
        out.pages.append(PageContent(page=i, text=text, method="ocr", ocr_confidence=conf))
        if conf < 60:
            out.warnings.append(f"frame {i}: low OCR confidence ({conf:.0f})")
    if not any(p.text.strip() for p in out.pages):
        raise CorruptFileError("OCR found no text in image")
    return out
