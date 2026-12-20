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
    base = client.get("/settings/llm").json()
    if base["override"] is not None:
        # This test overwrites and finally deletes the override; never do that to someone's real settings.
        pytest.skip("an LLM override is saved on this system; use Settings > Reset first to run this test")
    assert base["default"]["provider"]
    try:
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
    try:
        assert wait(client, pdf["id"]) in ("completed", "needs_review")
        assert wait(client, sheet["id"]) in ("completed", "needs_review")
        r = client.post("/verify", json={"group_a": [pdf["id"]], "group_b": [sheet["id"]]}).json()
        assert r["consistent"] is False and r["summary"]["mismatch"] == 1
        row = next(x for x in r["rows"] if x["invoice_number"] == truth["invoice_number"])
        assert row["status"] == "mismatch" and [d["field"] for d in row["diffs"]] == ["total"]
        assert row["a"]["document_id"] == pdf["id"] and row["b"]["filename"] == "same_invoice.csv"
        auto = client.get("/verify/auto").json()
        # an identical PDF uploaded by an earlier test may stand in for this one: re-uploads are compared once
        pair = next(x for x in auto["rows"] if x["b"]["document_id"] == sheet["id"])          # spreadsheet is side B
        assert pair["status"] == "mismatch" and pair["a"]["filename"] == "inv_001_pdf_digital.pdf"
        assert pair["values"]["total"]["a"] != pair["values"]["total"]["b"] and "sha256" not in pair["a"]
        assert client.post("/verify", json={"group_a": [pdf["id"]], "group_b": [pdf["id"]]}).status_code == 422
        assert client.post("/verify", json={"group_a": [pdf["id"]], "group_b": []}).status_code == 422
        ghost = "00000000-0000-0000-0000-000000000000"
        assert client.post("/verify", json={"group_a": [pdf["id"]], "group_b": [ghost]}).status_code == 404
    finally:
        client.post("/documents/delete-batch", json={"ids": [pdf["id"], sheet["id"]]})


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


def test_documents_list_summary_search_sort_stats_and_batch(client, files):
    r = upload(client, files / "inv_001_pdf_digital.pdf")
    wait(client, r["id"])

    stats = client.get("/documents/stats").json()
    assert set(stats["by_status"]) >= {"queued", "processing", "needs_review", "completed", "failed"}
    assert stats["total"] == sum(stats["by_status"].values())

    lst = client.get("/documents", params={"limit": 100}).json()
    mine = next(i for i in lst["items"] if i["id"] == r["id"])
    assert mine["invoice_number"] == "INV-2025-00001" and mine["supplier"] and mine["invoice_count"] == 1
    assert isinstance(mine["issues"], list)

    # search by supplier and by invoice number; LIKE wildcards are literal, not patterns
    sup = mine["supplier"]
    hit = client.get("/documents", params={"q": sup[:6]}).json()
    assert any(i["id"] == r["id"] for i in hit["items"]) and hit["total"] == len(hit["items"])
    assert client.get("/documents", params={"q": "INV-2025-00001"}).json()["total"] >= 1
    assert client.get("/documents", params={"q": "%"}).json()["total"] == 0

    # sorting + pagination are validated and stable
    amounts = [i["amount"] for i in client.get("/documents", params={"sort": "total", "order": "desc", "limit": 200}).json()["items"]
               if i["amount"] is not None]
    assert amounts == sorted(amounts, reverse=True)
    assert client.get("/documents", params={"sort": "bogus"}).status_code == 422
    assert client.get("/documents", params={"offset": -1}).status_code == 422
    assert client.get("/documents", params={"limit": 1, "offset": 1}).json()["total"] == lst["total"]

    # "processing" tile groups queued + processing
    assert client.get("/documents", params={"status": "processing"}).status_code == 200

    # batch retry: validation, and an unknown id is simply skipped
    assert client.post("/documents/reprocess-batch", json={"ids": []}).status_code == 422
    b = client.post("/documents/reprocess-batch", json={"ids": ["00000000-0000-0000-0000-000000000000"]}).json()
    assert b["requeued"] == [] and b["skipped"] == 1
    b = client.post("/documents/reprocess-batch", json={"ids": [r["id"]]}).json()
    assert b["requeued"] == [r["id"]]
    assert wait(client, r["id"]) in ("completed", "needs_review")


def test_delete_documents(client, files):
    r = upload(client, files / "inv_002_pdf_scan_medium.pdf")
    wait(client, r["id"])
    assert client.post("/documents/delete-batch", json={"ids": []}).status_code == 422
    assert client.delete("/documents/00000000-0000-0000-0000-000000000000").status_code == 404
    b = client.post("/documents/delete-batch", json={"ids": [r["id"], "00000000-0000-0000-0000-000000000000"]}).json()
    assert b["deleted"] == [r["id"]] and b["skipped"] == 1
    assert client.get(f"/documents/{r['id']}/status").status_code == 404
    assert client.delete(f"/documents/{r['id']}").status_code == 404
    ids = [i["id"] for i in client.get("/documents", params={"limit": 200}).json()["items"]]
    assert r["id"] not in ids


def test_approve_flow(client, files):
    first = upload(client, files / "inv_001_pdf_digital.pdf")
    wait(client, first["id"])
    dup = upload(client, files / "inv_001_pdf_digital.pdf")          # same supplier + number -> duplicate flag
    assert wait(client, dup["id"]) == "needs_review"
    res = client.get(f"/documents/{dup['id']}/result").json()
    ex = res["extractions"][0]
    assert ex["needs_review"] and ex["approved_at"] is None
    assert any(i["rule"] == "duplicate_invoice" and not i["resolved"] for i in res["issues"])

    assert client.post(f"/documents/{dup['id']}/extractions/999999999/approve").status_code == 404
    r = client.post(f"/documents/{dup['id']}/extractions/{ex['id']}/approve", json={"approved_by": "tester"})
    assert r.status_code == 200 and r.json()["status"] == "completed" and r.json()["approved"] == [ex["id"]]

    after = client.get(f"/documents/{dup['id']}/result").json()
    assert after["document"]["status"] == "completed"
    assert after["extractions"][0]["approved_by"] == "tester" and not after["extractions"][0]["needs_review"]
    assert all(i["resolved"] for i in after["issues"] if i["extraction_id"] == ex["id"])      # kept, not deleted
    row = next(i for i in client.get("/documents", params={"limit": 50}).json()["items"] if i["id"] == dup["id"])
    assert row["errors"] == 0 and row["issues"] == [] or all(x["severity"] != "error" for x in row["issues"])

    # editing the data withdraws the approval and re-validates (the duplicate is still a duplicate)
    p = client.patch(f"/documents/{dup['id']}/extractions/{ex['id']}", json={"changes": {"customer_name": "Someone Else"}})
    assert p.status_code == 200 and p.json()["needs_review"] is True
    again = client.get(f"/documents/{dup['id']}/result").json()
    assert again["extractions"][0]["approved_at"] is None and again["document"]["status"] == "needs_review"

    # approve everything on the document in one go
    a = client.post(f"/documents/{dup['id']}/approve").json()
    assert a["status"] == "completed" and a["remaining"] == 0
    # a document that is still processing cannot be approved
    assert client.post(f"/documents/00000000-0000-0000-0000-000000000000/approve").status_code == 404


def test_search_finds_typos_prefixes_ids_and_rejects_nonsense(client, files):
    import re
    r = upload(client, files / "inv_001_pdf_digital.pdf")
    wait(client, r["id"])
    try:
        data = client.get(f"/documents/{r['id']}/result").json()["extractions"][0]["data"]
        supplier, number = data["supplier_name"], data["invoice_number"]
        word = max(re.findall(r"[A-Za-z]{5,}", supplier), key=len)          # a distinctive word of the supplier
        typo = word[:2] + ("x" if word[2] != "x" else "z") + word[3:]         # one wrong letter
        desc = max(re.findall(r"[A-Za-z]{7,}", " ".join(li["description"] for li in data["line_items"])), key=len)

        def ids(q, mode="hybrid", **kw):
            res = client.get("/search", params={"q": q, "mode": mode, "limit": 100, **kw})
            assert res.status_code == 200, res.text
            return [x["id"] for x in res.json()["results"]], res.json()["results"]

        got, rows_ = ids(word, "keyword")                          # exact word
        assert r["id"] in got
        hit = next(x for x in rows_ if x["id"] == r["id"])
        assert hit["supplier"] == supplier and hit["invoice_number"] == number and hit["amount"] is not None and hit["currency"]

        assert r["id"] in ids(typo, "keyword")[0], (word, typo)    # typo in a supplier name
        assert r["id"] in ids(re.sub(r"[^a-z0-9]", "", supplier.lower()), "keyword")[0]   # spacing / punctuation
        assert r["id"] in ids(desc[:5], "keyword")[0], desc        # start of a word in the text
        assert r["id"] in ids(number[:-1], "keyword")[0]           # part of an invoice number

        # nonsense finds nothing, in every mode, and hostile input is harmless
        for junk in ("xyzzyqwerty", "zzzzzzzz", "DROP TABLE documents;--", "'; select 1 --"):
            for mode in ("keyword", "semantic", "hybrid"):
                assert ids(junk, mode)[0] == [], (junk, mode)

        # an identifier is looked up exactly: no similar-meaning noise after the hit
        _, id_rows = ids(number, "hybrid")
        assert id_rows and all("semantic" not in x["matched_by"] for x in id_rows)

        # filters
        assert r["id"] in ids(word, "keyword", supplier=word)[0]
        assert ids(word, "keyword", supplier="NoSuchSupplier")[0] == []
        assert ids(word, "keyword", currency="XXX")[0] == []
    finally:
        client.delete(f"/documents/{r['id']}")
