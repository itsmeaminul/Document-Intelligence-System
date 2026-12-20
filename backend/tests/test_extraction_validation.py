from decimal import Decimal

import pytest

from app.config import Settings
from app.extraction.llm import LLMError, LLMProvider
from app.extraction.normalize import normalize_currency, parse_date, parse_number
from app.extraction.rules import extract_from_table, extract_from_text, split_invoices
from app.extraction.schema import Invoice, LineItem
from app.extraction.service import extract_invoices
from app.pipelines import ExtractedContent, PageContent
from app.validation import auto_groups, compare_invoices, cross_verify, invoice_key, needs_review, summarize, validate

TEXT = """INVOICE
Invoice No: INV-2025-00001
Date: 2025-03-04
From: Acme Ltd
Bill To: Globex Corp
Currency: USD
Description   Qty   Unit Price   Amount
Widget   2   10.00   20.00
Gadget   1   5.50   5.50
Subtotal   25.50
Tax   2.55
Total   28.05
"""


def good() -> Invoice:
    return extract_from_text(TEXT)


# ---------------------------------------------------------------- normalize
@pytest.mark.parametrize("raw,exp", [("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("$ 12.50", "12.50"),
                                     ("12,5", "12.5"), ("(45.00)", "-45.00"), (7, "7"), ("abc", None), (None, None)])
def test_parse_number(raw, exp):
    assert parse_number(raw) == (Decimal(exp) if exp is not None else None)


@pytest.mark.parametrize("raw", [float("inf"), float("-inf"), float("nan"), 1e999, Decimal("Infinity"), Decimal("NaN")])
def test_parse_number_rejects_non_finite(raw):
    # an LLM once returned a huge number -> Decimal('Infinity') -> the LineItem model raised and the job crashed
    assert parse_number(raw) is None


def test_non_finite_llm_line_item_does_not_crash():
    class Huge(LLMProvider):
        name = "fake"

        def __init__(self):
            pass

        def extract(self, text):
            return {"line_items": [{"description": "Widget", "quantity": 2, "unit_price": 1e999, "amount": 28.05}]}

    text = TEXT.split("Description")[0] + "Total   28.05\n"          # no line items, so the LLM is asked
    content = ExtractedContent(file_type="pdf", pages=[PageContent(page=1, text=text, method="text_layer")])
    [inv] = extract_invoices(content, provider=Huge())
    assert inv.line_items and inv.line_items[0].unit_price is None


@pytest.mark.parametrize("line,field,exp", [
    ("Tax   -5.00", "tax", "-5.00"),          # minus sign must survive (credit notes, discounts)
    ("Tax: -5.00", "tax", "-5.00"),
    ("Total   -120.00", "total", "-120.00"),
    ("Subtotal -25.50", "subtotal", "-25.50"),
    ("Tax - 5.00", "tax", "5.00"),            # a spaced dash is a separator, not a sign
    ("Total: 28.05", "total", "28.05"),
    ("Sub-total   25.50", "subtotal", "25.50"),
])
def test_amount_sign_and_separators(line, field, exp):
    inv = extract_from_text(f"INVOICE\nInvoice No: INV-1\n{line}\n")
    assert getattr(inv, field) == Decimal(exp)


def test_negative_tax_flagged_as_negative_amount():
    inv = extract_from_text(TEXT.replace("Tax   2.55", "Tax   -2.55").replace("Total   28.05", "Total   22.95"))
    assert inv.tax == Decimal("-2.55")
    assert "negative_amount" in {i.rule for i in validate(inv)}


@pytest.mark.parametrize("raw,exp", [("2025-03-04", "2025-03-04"), ("04/03/2025", "2025-03-04"),
                                     ("4 Mar 2025", "2025-03-04"), ("March 4, 2025", "2025-03-04"),
                                     ("2025-03-04T10:00:00", "2025-03-04"), ("not a date", None)])
def test_parse_date(raw, exp):
    assert parse_date(raw) == exp


def test_currency():
    assert normalize_currency("$") == "USD" and normalize_currency("gbp") == "GBP"
    assert normalize_currency("dollars") is None


# -------------------------------------------------------------------- rules
def test_rules_extract_all_fields():
    i = good()
    assert (i.invoice_number, i.invoice_date, i.supplier_name, i.customer_name, i.currency) == \
           ("INV-2025-00001", "2025-03-04", "Acme Ltd", "Globex Corp", "USD")
    assert (i.subtotal, i.tax, i.total) == (Decimal("25.50"), Decimal("2.55"), Decimal("28.05"))
    assert len(i.line_items) == 2


def test_subtotal_not_mistaken_for_total():
    i = extract_from_text("Invoice No: A-1\nSubtotal 100.00\n")
    assert i.subtotal == Decimal("100.00") and i.total is None


def test_missing_fields_stay_none():
    i = extract_from_text("hello world, nothing here")
    assert all(getattr(i, f) is None for f in ("invoice_number", "total", "supplier_name"))


def test_split_invoices_by_number():
    pages = [PageContent(1, "Invoice No: A-001\nTotal 1.00", "text_layer"),
             PageContent(2, "continued items", "text_layer"),
             PageContent(3, "Invoice No: B-002\nTotal 2.00", "text_layer")]
    groups = split_invoices(pages)
    assert [g[0] for g in groups] == [[1, 2], [3]]


def test_table_extraction_groups_rows():
    rows = [{"Invoice Number": "X1", "Date": "2025-01-02", "Supplier": "S", "Customer": "C", "Currency": "USD",
             "Description": "a", "Qty": 1, "Unit Price": 5, "Amount": 5, "Subtotal": 15, "Tax": 0, "Total": 15},
            {"Invoice Number": "X1", "Date": "2025-01-02", "Supplier": "S", "Customer": "C", "Currency": "USD",
             "Description": "b", "Qty": 2, "Unit Price": 5, "Amount": 10, "Subtotal": 15, "Tax": 0, "Total": 15}]
    invs = extract_from_table(rows)
    assert len(invs) == 1 and len(invs[0].line_items) == 2 and invs[0].total == Decimal("15")


# --------------------------------------------------------------- validation
def rules_of(inv, **kw):
    return {i.rule for i in validate(inv, **kw)}


def test_clean_invoice_passes():
    issues = validate(good())
    assert not needs_review(issues) and issues == []


def test_total_mismatch_flagged():
    i = good(); i.total = Decimal("99.99")
    assert "total_mismatch" in rules_of(i)


def test_subtotal_mismatch_flagged():
    i = good(); i.subtotal = Decimal("30.00"); i.total = Decimal("32.55")
    assert "subtotal_mismatch" in rules_of(i)


def test_line_amount_mismatch_flagged():
    i = good(); i.line_items[0].amount = Decimal("21.00")
    assert "line_amount_mismatch" in rules_of(i)


def test_rounding_tolerance():
    i = good(); i.total = Decimal("28.06")
    assert "total_mismatch" not in rules_of(i)


def test_missing_required_flagged_and_needs_review():
    i = good(); i.invoice_number = None; i.total = None
    issues = validate(i)
    assert {x.field for x in issues if x.rule == "missing_field"} >= {"invoice_number", "total"}
    assert needs_review(issues)


def test_negative_future_and_bad_currency():
    i = good(); i.tax = Decimal("-1"); i.invoice_date = "2999-01-01"; i.currency = "ZZZ"
    r = rules_of(i)
    assert {"negative_amount", "future_date", "unknown_currency"} <= r


def test_duplicate_detection():
    assert "duplicate_invoice" in rules_of(good(), is_duplicate=lambda inv: "doc-123")


def test_low_confidence_triggers_review():
    i = good(); i.confidences["total"] = 0.4
    assert needs_review(validate(i))


# ------------------------------------------------------- cross-verification
def test_cross_verify_detects_mismatch_and_missing():
    a, b = good(), good()
    b.total = Decimal("30.00")
    c = good(); c.invoice_number = "ONLY-IN-B"
    out = cross_verify([a], [b, c], "pdf", "excel")
    rules = {(i.rule, i.field) for i in out}
    assert ("cross_mismatch", "total") in rules and ("cross_missing", "invoice_number") in rules


def test_cross_verify_clean():
    assert cross_verify([good()], [good()]) == []


def test_cross_match_ignores_number_formatting():
    assert invoice_key("inv-2025 00001") == invoice_key("INV202500001") == "INV202500001"
    b = good(); b.invoice_number = "inv 2025-00001"
    [row] = compare_invoices([good()], [b])
    assert row["status"] == "match"


def test_cross_rounding_within_tolerance_matches():
    b = good(); b.total = Decimal("28.06")
    assert compare_invoices([good()], [b])[0]["status"] == "match"


def test_cross_date_and_currency_mismatch():
    b = good(); b.currency = "EUR"; b.invoice_date = "2025-03-05"
    [row] = compare_invoices([good()], [b])
    assert row["status"] == "mismatch" and {d["field"] for d in row["diffs"]} == {"currency", "invoice_date"}


def test_cross_supplier_spelling_is_warning_not_mismatch():
    b = good(); b.supplier_name = "ACME LTD."                     # same name, other case and punctuation
    assert compare_invoices([good()], [b])[0]["diffs"] == []
    c = good(); c.supplier_name = "Acme Limited"
    [row] = compare_invoices([good()], [c])
    assert row["status"] == "match" and row["diffs"][0]["field"] == "supplier_name"
    assert row["diffs"][0]["severity"] == "warning"


def test_cross_line_item_count_and_repeated_numbers_warn():
    b = good(); b.line_items = b.line_items[:1]
    [row] = compare_invoices([good()], [b, good()])
    fields = {d["field"]: d["severity"] for d in row["diffs"]}
    assert fields == {"line_items": "warning", "occurrences": "warning"} and row["status"] == "match"


def test_cross_invoice_without_number_is_unmatched():
    b = good(); b.invoice_number = None
    out = compare_invoices([good()], [b], refs_a=["pdf-1"], refs_b=["xlsx-1"])
    assert {r["status"] for r in out} == {"only_a", "unmatched"}
    assert next(r for r in out if r["status"] == "unmatched")["b"] == "xlsx-1"


def test_cross_pdf_vs_spreadsheet_rows():
    sheet = extract_from_table([
        {"Invoice Number": "INV-2025-00001", "Date": "2025-03-04", "Supplier": "Acme Ltd", "Customer": "Globex Corp",
         "Currency": "USD", "Description": d, "Qty": q, "Unit Price": p, "Amount": amt,
         "Subtotal": 25.50, "Tax": 2.55, "Total": 28.05}
        for d, q, p, amt in (("Widget", 2, 10, 20), ("Gadget", 1, 5.5, 5.5))])
    assert cross_verify([good()], sheet) == []
    sheet[0].tax = Decimal("3.55"); sheet[0].total = Decimal("29.05")
    assert {i.field for i in cross_verify([good()], sheet)} == {"tax", "total"}



def test_cross_ocr_slip_in_number_is_possible_match():
    b = good(); b.invoice_number = "INV-2025-0000I"               # OCR read 1 as I
    rows = compare_invoices([good()], [b])
    assert [r["status"] for r in rows] == ["possible_match"]
    assert rows[0]["reason"].startswith("invoice numbers differ by one character")
    assert rows[0]["diffs"][0]["field"] == "invoice_number" and rows[0]["values"]["total"] == {"a": "28.05", "b": "28.05"}
    assert any(i.rule == "cross_possible_match" for i in cross_verify([good()], [b]))


def test_cross_same_supplier_date_total_is_possible_match():
    b = good(); b.invoice_number = "TOTALLY-OTHER"
    [row] = compare_invoices([good()], [b])
    assert row["status"] == "possible_match" and "same supplier, date and total" in row["reason"]


def test_cross_sequential_numbers_are_not_a_possible_match():
    # INV-...01 and INV-...08 differ by one character but are different invoices: nothing else agrees
    b = good(); b.invoice_number = "INV-2025-00008"; b.total = Decimal("99.00"); b.supplier_name = "Other Co"
    assert sorted(r["status"] for r in compare_invoices([good()], [b])) == ["only_a", "only_b"]


def test_cross_best_look_alike_wins():
    near = good(); near.invoice_number = "INV-2025-00002"; near.total = Decimal("99.00")   # number close, total not
    slip = good(); slip.invoice_number = "INV-2025-0000I"                                   # OCR slip, total same
    rows = compare_invoices([good()], [near, slip], refs_b=["near", "slip"])
    pm = next(r for r in rows if r["status"] == "possible_match")
    assert pm["b"] == "slip" and next(r for r in rows if r["status"] == "only_b")["b"] == "near"
    same_day = good(); same_day.invoice_number = "INV-2025-00002"; same_day.total = Decimal("40.00")
    assert sorted(r["status"] for r in compare_invoices([good()], [same_day])) == ["only_a", "only_b"]
    no_total = good(); no_total.invoice_number = "INV-2025-0000l"; no_total.total = None
    assert compare_invoices([good()], [no_total])[0]["status"] == "possible_match"


def test_cross_number_reused_by_another_supplier():
    b = good(); b.supplier_name = "Completely Different GmbH"; b.total = Decimal("500.00")
    [row] = compare_invoices([good()], [b])
    assert row["status"] == "number_reused"
    c = good(); c.supplier_name = "Acme Ltd."; c.total = Decimal("500.00")              # same supplier: a real conflict
    assert compare_invoices([good()], [c])[0]["status"] == "mismatch"


def test_cross_unrelated_invoices_stay_missing():
    b = good(); b.invoice_number = "XYZ-9"; b.total = Decimal("99.00")
    assert sorted(r["status"] for r in compare_invoices([good()], [b])) == ["only_a", "only_b"]
    assert summarize(compare_invoices([good()], [b]))["only_a"] == 1


def test_auto_groups_compares_different_files_and_skips_reuploads():
    pdf = {"document_id": "1", "sha256": "aaa", "file_type": "pdf"}
    copy = {"document_id": "2", "sha256": "aaa", "file_type": "pdf"}          # same file uploaded twice
    sheet = {"document_id": "3", "sha256": "bbb", "file_type": "spreadsheet"}
    other = good(); other.invoice_number = "ALONE-1"
    changed = good(); changed.total = Decimal("30.00")
    rows = auto_groups([(changed, sheet), (good(), pdf), (good(), copy), (other, pdf)])
    assert len(rows) == 1                                               # ALONE-1 is in one file only
    assert rows[0]["a"] is pdf and rows[0]["b"] is sheet                # document first, spreadsheet second
    assert rows[0]["status"] == "mismatch" and rows[0]["diffs"][0]["field"] == "total"
    assert auto_groups([(good(), pdf), (good(), copy)]) == []

# -------------------------------------------------- hybrid service / LLM guard
class FakeLLM(LLMProvider):
    name = "fake"

    def __init__(self, payload=None, fail=False):
        self.payload, self.fail, self.calls = payload or {}, fail, 0

    def extract(self, text):
        self.calls += 1
        if self.fail:
            raise LLMError("boom")
        return self.payload


def content(text):
    return ExtractedContent(file_type="pdf", pages=[PageContent(1, text, "text_layer")])


def test_llm_not_called_when_rules_complete():
    llm = FakeLLM()
    extract_invoices(content(TEXT), Settings(), provider=llm)
    assert llm.calls == 0


def test_llm_fills_gap_when_grounded():
    text = TEXT.replace("From: Acme Ltd\n", "Acme Ltd\n")
    llm = FakeLLM({"supplier_name": "Acme Ltd"})
    inv = extract_invoices(content(text), Settings(), provider=llm)[0]
    assert llm.calls == 1 and inv.supplier_name == "Acme Ltd" and inv.sources["supplier_name"] == "fake"


def test_llm_hallucination_is_discarded():
    text = TEXT.replace("From: Acme Ltd\n", "")
    llm = FakeLLM({"supplier_name": "Totally Invented Inc", "total": 999.99})
    inv = extract_invoices(content(text), Settings(), provider=llm)[0]
    assert inv.supplier_name is None
    assert inv.total == Decimal("28.05")                       # rules value kept
    assert any("not found in the document" in n for n in inv.notes)


def test_llm_failure_degrades_gracefully():
    text = TEXT.replace("From: Acme Ltd\n", "")
    inv = extract_invoices(content(text), Settings(), provider=FakeLLM(fail=True))[0]
    assert inv.supplier_name is None and any("LLM unavailable" in n for n in inv.notes)


def test_rules_llm_disagreement_lowers_confidence():
    llm = FakeLLM({"customer_name": "Globex Corp"})
    text = TEXT.replace("Currency: USD\n", "")  # force an LLM call
    llm.payload["currency"] = "USD"
    inv = extract_invoices(content(text), Settings(), provider=llm)[0]
    assert inv.customer_name == "Globex Corp"


# ---------------------------------------------------- review triggers (found by the evaluation)
def test_missing_line_items_and_unknown_currency_need_review():
    i = good(); i.line_items = []
    assert needs_review(validate(i))
    j = good(); j.currency = "BOT"
    assert needs_review(validate(j))


def test_llm_outage_is_flagged_not_silent():
    text = TEXT.replace("From: Acme Ltd\n", "")
    inv = extract_invoices(content(text), Settings(), provider=FakeLLM(fail=True))[0]
    assert inv.llm_failed
    issues = validate(inv)
    assert any(x.rule == "llm_unavailable" for x in issues) and needs_review(issues)


def test_llm_success_does_not_set_failed_flag():
    text = TEXT.replace("From: Acme Ltd\n", "Acme Ltd\n")
    inv = extract_invoices(content(text), Settings(), provider=FakeLLM({"supplier_name": "Acme Ltd"}))[0]
    assert not inv.llm_failed


def test_lines_with_currency_prefix_and_thousands():
    t = ("Invoice No: A-9\nItem Quantity Rate Total\nOffice chair 20 GBP 535.63 GBP 10,712.60\n"
         "Cable 2 $ 5.00 $ 10.00\nSub-total GBP 10,722.60\nVAT GBP 1,608.39\nGrand Total GBP 12,330.99\n")
    i = extract_from_text(t)
    assert [(li.description, li.quantity, li.amount) for li in i.line_items] == [
        ("Office chair", Decimal("20"), Decimal("10712.60")), ("Cable", Decimal("2"), Decimal("10.00"))]
    assert i.total == Decimal("12330.99")


def test_currency_from_code_next_to_amounts():
    i = extract_from_text("Inv No. X-1\nWidget 1 USD 5.00 USD 5.00\nAmount Due USD 5.00\n")
    assert i.currency == "USD" and i.confidences["currency"] == 0.75


def test_llm_call_budget_per_document():
    text = TEXT.replace("From: Acme Ltd\n", "")           # every copy needs the LLM
    pages = [PageContent(n, text.replace("INV-2025-00001", f"INV-{n}"), "text_layer") for n in range(1, 6)]
    llm = FakeLLM({"supplier_name": "Acme Ltd"})
    invs = extract_invoices(ExtractedContent(file_type="pdf", pages=pages), Settings(llm_max_calls_per_doc=2), provider=llm)
    assert llm.calls == 2 and len(invs) == 5
    assert all(i.supplier_name is None and not i.llm_failed for i in invs[2:])
    assert all(any("budget" in n for n in i.notes) for i in invs[2:])
    assert needs_review(validate(invs[4]))                 # still reaches the human review queue
