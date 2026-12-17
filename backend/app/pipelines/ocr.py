"""Image preprocessing + Tesseract OCR."""
import cv2
import numpy as np
import pytesseract
from PIL import Image


def preprocess(img: np.ndarray) -> np.ndarray:
    """Grayscale, upscale small images, light blur, deskew, Otsu binarise.

    Measured: minAreaRect deskew and adaptive thresholding both destroyed OCR on
    clean images, so deskew uses a projection-profile search and binarisation is Otsu.
    """
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    h, w = gray.shape[:2]
    if max(h, w) < 2000:
        scale = 2000 / max(h, w)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    gray = _deskew(gray)
    return cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]


def _skew_score(bw: np.ndarray, angle: float) -> float:
    h, w = bw.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    rot = cv2.warpAffine(bw, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
    return float(np.var(rot.sum(axis=1, dtype=np.float64)))


def _deskew(gray: np.ndarray) -> np.ndarray:
    """Pick the rotation in [-10, 10] degrees that maximises row-profile variance."""
    small = cv2.resize(gray, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    bw = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    coarse = max(np.arange(-10, 10.1, 1.0), key=lambda a: _skew_score(bw, a))
    best = max(np.arange(coarse - 1, coarse + 1.01, 0.25), key=lambda a: _skew_score(bw, a))
    if abs(best) < 0.3:
        return gray
    h, w = gray.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), best, 1.0)
    return cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)


def ocr_image(img: np.ndarray) -> tuple[str, float]:
    """Return (text, mean word confidence 0-100)."""
    proc = preprocess(img)
    data = pytesseract.image_to_data(
        Image.fromarray(proc), config="--oem 1 --psm 6", output_type=pytesseract.Output.DICT
    )
    words, confs = [], []
    for txt, conf in zip(data["text"], data["conf"]):
        try:
            c = float(conf)
        except ValueError:
            continue
        if txt.strip() and c >= 0:
            words.append(txt)
            confs.append(c)
    text = pytesseract.image_to_string(Image.fromarray(proc), config="--oem 1 --psm 6")
    mean = float(np.mean(confs)) if confs else 0.0
    return text.strip(), mean
