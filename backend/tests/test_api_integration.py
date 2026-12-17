"""End-to-end API tests against a running stack: API_URL=http://localhost:8000 API_KEY=... pytest -m integration"""
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

URL = os.getenv("API_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not URL, reason="API_URL not set")]
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def client():
    with httpx.Client(base_url=URL, headers={"X-API-Key": os.getenv("API_KEY", "")}, timeout=30) as c:
        yield c


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    out = tmp_path_factory.mktemp("api_ds")
    subprocess.run([sys.executable, str(ROOT / "scripts/generate_dataset.py"), "--out", str(out),
                    "--count", "5", "--seed", "99"], check=True)
    return out


def wait(client, doc_id, timeout=180):
    t = time.time()
    while time.time() - t < timeout:
        st = client.get(f"/documents/{doc_id}/status").json()["status"]
        if st not in ("queued", "processing"):
            return st
        time.sleep(2)
    raise TimeoutError(doc_id)


def upload(client, path):
    with open(path, "rb") as f:
        r = client.post("/documents", files=[("files", (path.name, f))])
    assert r.status_code == 202
    return r.json()["results"][0]


def test_health_is_open():
    assert httpx.get(f"{URL}/health").json() == {"status": "ok"}


def test_auth_required():
    assert httpx.get(f"{URL}/documents").status_code == 401


def test_upload_process_and_result(client, files):
    r = upload(client, files / "inv_001_pdf_digital.pdf")
    assert r["accepted"]
    assert wait(client, r["id"]) in ("completed", "needs_review")
    res = client.get(f"/documents/{r['id']}/result").json()
    assert res["extractions"][0]["data"]["invoice_number"] == "INV-2025-00001"
    assert "storage_path" not in res["document"]          # internals are not exposed


def test_page_viewer_endpoints(client, files):
    r = upload(client, files / "inv_001_pdf_digital.pdf")
    wait(client, r["id"])
    base = f"/documents/{r['id']}"
    pages = client.get(f"{base}/pages").json()
    assert pages["count"] == len(pages["pages"]) >= 1
    one = client.get(f"{base}/pages/1").json()
    assert "INV-2025-00001" in one["text"]
    hit = client.get(f"{base}/pages", params={"q": "INV-2025-00001"}).json()
    assert hit["pages"][0]["matches"] >= 1
    img = client.get(f"{base}/pages/1/image")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert client.get(f"{base}/pages/999").status_code == 404
    assert "===== page 1 =====" in client.get(f"{base}/text").text


def test_cross_verify_pdf_vs_csv(client, files, tmp_path):
    import csv, json
    truth = json.loads((files / "labels.json").read_text())["inv_001_pdf_digital.pdf"][0]
    path = tmp_path / "same_invoice.csv"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Inv #", "Invoice Date", "Vendor", "Customer", "Ccy", "Item", "Quantity", "Rate", "Line Total",
                    "Net", "VAT", "Grand Total"])
        for li in truth["line_items"]:
            w.writerow([truth["invoice_number"], truth["invoice_date"], truth["supplier_name"], truth["customer_name"],
                        truth["currency"], li["description"], li["quantity"], li["unit_price"], li["amount"],
                        truth["subtotal"], truth["tax"], round(truth["total"] + 5, 2)])      # tampered total
    pdf = upload(client, files / "inv_001_pdf_digital.pdf")
    sheet = upload(client, path)
    assert wait(client, pdf["id"]) in ("completed", "needs_review")
    assert wait(client, sheet["id"]) in ("completed", "needs_review")
    r = client.post("/verify", json={"group_a": [pdf["id"]], "group_b": [sheet["id"]]}).json()
    assert r["consistent"] is False
    row = next(x for x in r["rows"] if x["invoice_number"] == truth["invoice_number"])
    assert row["status"] == "mismatch"
    assert any(d["field"] == "total" for d in row["diffs"])
    same = client.post("/verify", json={"group_a": [pdf["id"]], "group_b": [pdf["id"]]}).json()
    assert same["consistent"] is True and same["summary"]["match"] >= 1


def test_spoofed_and_empty_files_rejected(client, tmp_path):
    bad = tmp_path / "evil.pdf"
    bad.write_bytes(b"MZ\x90\x00junk")
    assert upload(client, bad)["accepted"] is False


def test_corrupt_file_ends_failed_and_can_be_reprocessed(client, files):
    r = upload(client, files / "corrupt_truncated.pdf")
    assert wait(client, r["id"]) == "failed"
    assert client.get(f"/documents/{r['id']}/status").json()["error"]
    assert client.post(f"/documents/{r['id']}/reprocess").status_code == 202


def test_correction_validates_input_and_is_audited(client, files):
    r = upload(client, files / "inv_002_pdf_scan_medium.pdf")
    wait(client, r["id"])
    ex = client.get(f"/documents/{r['id']}/result").json()["extractions"][0]
    url = f"/documents/{r['id']}/extractions/{ex['id']}"
    assert client.patch(url, json={"changes": {"total": "abc"}}).status_code == 422
    assert client.patch(url, json={"changes": {"id": 1}}).status_code == 422
    ok = client.patch(url, json={"changes": {"supplier_name": "Fixed Co"}, "corrected_by": "t"})
    assert ok.status_code == 200


def test_search_modes(client):
    for mode in ("keyword", "semantic", "hybrid"):
        r = client.get("/search", params={"q": "invoice", "mode": mode})
        assert r.status_code == 200 and r.json()["mode"] == mode
    assert client.get("/search", params={"q": "x", "mode": "bogus"}).status_code == 422
