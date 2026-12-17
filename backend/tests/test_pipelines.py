import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.pipelines import CorruptFileError, UnsupportedFileError, process_file

ROOT = Path(__file__).resolve().parents[2]
HAS_TESSERACT = shutil.which("tesseract") is not None
needs_ocr = pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract not installed")


@pytest.fixture(scope="session")
def dataset(tmp_path_factory):
    out = tmp_path_factory.mktemp("ds")
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "generate_dataset.py"),
         "--out", str(out), "--count", "10", "--seed", "7"],
        check=True,
    )
    return out, json.loads((out / "labels.json").read_text())


def _first(labels, needle):
    return next(k for k in labels if needle in k)


def test_digital_pdf_uses_text_layer(dataset):
    out, labels = dataset
    name = _first(labels, "pdf_digital")
    res = process_file(out / name)
    inv = labels[name][0]
    assert res.pages[0].method == "text_layer"
    assert inv["invoice_number"] in res.full_text
    assert f"{inv['total']:.2f}" in res.full_text.replace(",", "")


@needs_ocr
def test_scanned_pdf_falls_back_to_ocr(dataset):
    out, labels = dataset
    name = _first(labels, "pdf_scan")
    res = process_file(out / name)
    assert res.pages[0].method == "ocr"
    assert res.pages[0].ocr_confidence is not None
    assert labels[name][0]["invoice_number"] in res.full_text


@needs_ocr
@pytest.mark.parametrize("kind", ["png", "jpg", "tiff"])
def test_image_ocr(dataset, kind):
    out, labels = dataset
    name = next(k for k in labels if k.endswith("." + kind))
    res = process_file(out / name)
    assert res.file_type == "image"
    inv = labels[name][0]
    assert inv["invoice_number"] in res.full_text
    assert f"{inv['total']:.2f}" in res.full_text.replace(",", "")


@pytest.mark.parametrize("fmt", ["xlsx", "csv", "xls"])
def test_spreadsheets(dataset, fmt):
    out, labels = dataset
    res = process_file(out / f"invoices_batch.{fmt}")
    assert res.file_type == "spreadsheet"
    rows = next(iter(res.tables.values()))
    assert len(rows) >= len(labels[f"invoices_batch.{fmt}"])
    assert "Invoice Number" in rows[0]


def test_xlsx_multi_sheet(dataset):
    out, _ = dataset
    res = process_file(out / "invoices_batch.xlsx")
    assert set(res.tables) == {"Invoices", "Notes"}


@pytest.mark.parametrize("name", ["corrupt_truncated.pdf", "corrupt_garbage.png"])
def test_corrupt_files_raise_cleanly(dataset, name):
    out, _ = dataset
    with pytest.raises(CorruptFileError):
        process_file(out / name)


def test_empty_file_rejected(dataset):
    out, _ = dataset
    with pytest.raises(UnsupportedFileError):
        process_file(out / "corrupt_empty.xlsx")


def test_unknown_type_rejected(tmp_path):
    p = tmp_path / "x.exe"
    p.write_bytes(b"MZ\x90\x00" + b"\x00" * 50)
    with pytest.raises(UnsupportedFileError):
        process_file(p)


def test_extension_spoof_detected(tmp_path):
    p = tmp_path / "fake.pdf"
    p.write_bytes(b"<html>not a pdf</html>")
    with pytest.raises(UnsupportedFileError):
        process_file(p)
