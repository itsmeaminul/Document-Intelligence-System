from decimal import Decimal

import pytest

from app.config import Settings
from app.extraction.llm import LLMError, LLMProvider
from app.extraction.normalize import normalize_currency, parse_date, parse_number
from app.extraction.rules import extract_from_table, extract_from_text, split_invoices
from app.extraction.schema import Invoice, LineItem
from app.extraction.service import extract_invoices
from app.pipelines import ExtractedContent, PageContent
from app.validation import needs_review, validate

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
