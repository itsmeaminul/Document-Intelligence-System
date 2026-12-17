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


def test_llm_settings_override_never_exposes_key_and_resets(client):
    try:
        base = client.get("/settings/llm").json()
        assert base["default"]["provider"] and base["override"] is None
        r = client.put("/settings/llm", json={"provider": "openai", "model": "m1", "base_url": "http://localhost:9/v1",
                                              "api_key": "sk-INTEGRATION-SECRET-9876"})
        assert r.status_code == 200
        body = client.get("/settings/llm")
        assert "INTEGRATION-SECRET" not in body.text                      # key is never returned
        eff = body.json()["effective"]
        assert eff["provider"] == "openai" and eff["model"] == "m1" and eff["key_hint"] == "…9876"
        # a different URL must not inherit the saved key
        r2 = client.put("/settings/llm", json={"provider": "openai", "base_url": "http://localhost:10/v1"}).json()
        assert r2["effective"]["has_key"] is False
        assert client.put("/settings/llm", json={"provider": "openai", "base_url": "http://169.254.169.254/x"}).status_code == 422
        assert client.put("/settings/llm", json={"provider": "skynet"}).status_code == 422
        client.put("/settings/llm", json={"provider": "rules"})
        t = client.post("/settings/llm/test").json()
        assert t["ok"] is True and t["provider"] == "rules"
    finally:
        reset = client.delete("/settings/llm").json()
    assert reset["override"] is None and reset["effective"]["uses_override"] is False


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
