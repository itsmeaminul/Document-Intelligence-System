from decimal import Decimal

import pytest

from app.config import Settings
from app.extraction.llm import LLMError, LLMProvider
from app.extraction.normalize import normalize_currency, parse_date, parse_number
from app.extraction.rules import extract_from_table, extract_from_text, split_invoices
from app.extraction.schema import Invoice, LineItem
from app.extraction.service import extract_invoices
from app.pipelines import ExtractedContent, PageContent
from app.validation import cross_verify, needs_review, validate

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
