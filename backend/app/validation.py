"""Validation rules for extracted invoices + cross-document verification."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Callable

from app.extraction.normalize import ISO_CURRENCIES
from app.extraction.schema import Invoice

TOL = Decimal("0.02")          # absolute tolerance for rounding differences
LOW_CONFIDENCE = 0.6
# Warnings that still mean "a human should look": the extraction is incomplete or implausible.
REVIEW_RULES = {"low_confidence", "unknown_currency", "missing_line_items", "llm_unavailable"}
REQUIRED = ["invoice_number", "invoice_date", "supplier_name", "total", "currency"]


@dataclass
class Issue:
    rule: str
    severity: str              # error | warning
    field: str | None
    message: str

    def as_dict(self):
        return self.__dict__.copy()


def _close(a: Decimal, b: Decimal, tol: Decimal = TOL) -> bool:
    return abs(a - b) <= tol


def validate(inv: Invoice, is_duplicate: Callable[[Invoice], str | None] | None = None,
             today: date | None = None) -> list[Issue]:
    today = today or date.today()
    out: list[Issue] = []
    add = lambda *a: out.append(Issue(*a))  # noqa: E731

    for f in REQUIRED:
        if getattr(inv, f) in (None, ""):
            add("missing_field", "error", f, f"{f} is missing")
    if not inv.customer_name:
        add("missing_field", "warning", "customer_name", "customer_name is missing")
    if not inv.line_items:
        add("missing_line_items", "warning", "line_items", "no line items were extracted")

    for f in ("subtotal", "tax", "total"):
        v = getattr(inv, f)
        if v is not None and v < 0:
            add("negative_amount", "error", f, f"{f} is negative ({v})")

    if inv.invoice_date:
        try:
            d = datetime.strptime(inv.invoice_date, "%Y-%m-%d").date()
            if d > today:
                add("future_date", "warning", "invoice_date", f"invoice date {d} is in the future")
            elif d.year < 2000:
                add("implausible_date", "warning", "invoice_date", f"invoice date {d} looks too old")
        except ValueError:
            add("invalid_date", "error", "invoice_date", f"'{inv.invoice_date}' is not a valid ISO date")

    if inv.currency and inv.currency not in ISO_CURRENCIES:
        add("unknown_currency", "warning", "currency", f"'{inv.currency}' is not a recognised ISO 4217 code")

    # line-level arithmetic
    line_sum = Decimal(0)
    line_sum_ok = bool(inv.line_items)
    for i, li in enumerate(inv.line_items, start=1):
        if li.quantity is not None and li.unit_price is not None and li.amount is not None:
            if not _close(li.quantity * li.unit_price, li.amount):
                add("line_amount_mismatch", "error", f"line_items[{i}]",
                    f"line {i}: {li.quantity} x {li.unit_price} = {li.quantity * li.unit_price}, "
                    f"but amount is {li.amount}")
        if li.amount is None:
            line_sum_ok = False
        else:
            line_sum += li.amount

    if inv.subtotal is not None and line_sum_ok and not _close(line_sum, inv.subtotal):
        add("subtotal_mismatch", "error", "subtotal",
            f"line items sum to {line_sum}, but subtotal is {inv.subtotal}")
    if inv.subtotal is not None and inv.total is not None:
        tax = inv.tax if inv.tax is not None else Decimal(0)
        if inv.tax is None:
            add("tax_missing", "warning", "tax", "tax not found; assumed 0 for the total check")
        if not _close(inv.subtotal + tax, inv.total):
            add("total_mismatch", "error", "total",
                f"subtotal {inv.subtotal} + tax {tax} = {inv.subtotal + tax}, but total is {inv.total}")
        if inv.subtotal > 0 and inv.tax is not None and inv.tax / inv.subtotal > Decimal("0.30"):
            add("implausible_tax_rate", "warning", "tax",
                f"tax is {inv.tax / inv.subtotal:.0%} of subtotal")
    elif inv.subtotal is None and inv.total is not None and line_sum_ok:
        tax = inv.tax or Decimal(0)
        if not _close(line_sum + tax, inv.total):
            add("total_mismatch", "error", "total",
                f"line items ({line_sum}) + tax ({tax}) != total ({inv.total})")

    if is_duplicate:
        other = is_duplicate(inv)
        if other:
            add("duplicate_invoice", "error", "invoice_number",
                f"same supplier and invoice number already exist in document {other}")

    for f, c in inv.confidences.items():
        if c < LOW_CONFIDENCE:
            add("low_confidence", "warning", f, f"{f} extracted with low confidence ({c:.2f})")
    for n in inv.notes:
        add("llm_unavailable" if n.startswith("LLM unavailable") else "extraction_note", "warning", None, n)
    return out


def needs_review(issues: list[Issue]) -> bool:
    return any(i.severity == "error" or i.rule in REVIEW_RULES for i in issues)


# ------------------------------------------------------------ cross-verification


def compare_invoices(a: list[Invoice], b: list[Invoice]) -> list[dict]:
    """Row-per-invoice comparison of two sets, matched by invoice number.

    status: match | mismatch | only_a | only_b; diffs: [{field, a, b, severity}].
    """
    key = lambda i: (i.invoice_number or "").strip().upper()  # noqa: E731
    ma = {key(i): i for i in a if key(i)}
    mb = {key(i): i for i in b if key(i)}
    rows: list[dict] = []
    for k in sorted(ma.keys() | mb.keys()):
        x, y = ma.get(k), mb.get(k)
        if x is None or y is None:
            rows.append({"invoice_number": k, "status": "only_b" if x is None else "only_a", "diffs": []})
            continue
        diffs = []
        for f in ("invoice_date", "currency"):
            if getattr(x, f) and getattr(y, f) and getattr(x, f) != getattr(y, f):
                diffs.append({"field": f, "a": str(getattr(x, f)), "b": str(getattr(y, f)), "severity": "error"})
        for f in ("subtotal", "tax", "total"):
            vx, vy = getattr(x, f), getattr(y, f)
            if vx is not None and vy is not None and not _close(vx, vy):
                diffs.append({"field": f, "a": str(vx), "b": str(vy), "severity": "error"})
        if x.line_items and y.line_items and len(x.line_items) != len(y.line_items):
            diffs.append({"field": "line_items", "a": str(len(x.line_items)), "b": str(len(y.line_items)),
                          "severity": "warning"})
        rows.append({"invoice_number": k, "status": "mismatch" if diffs else "match", "diffs": diffs})
    return rows


def cross_verify(a: list[Invoice], b: list[Invoice], label_a="A", label_b="B") -> list[Issue]:
    """Compare two sets of invoices (PDF vs PDF, or PDF vs spreadsheet) by invoice number."""
    out: list[Issue] = []
    for r in compare_invoices(a, b):
        k = r["invoice_number"]
        if r["status"] == "only_a":
            out.append(Issue("cross_missing", "error", "invoice_number", f"{k} is in {label_a} but not in {label_b}"))
        elif r["status"] == "only_b":
            out.append(Issue("cross_missing", "error", "invoice_number", f"{k} is in {label_b} but not in {label_a}"))
        for d in r["diffs"]:
            if d["field"] == "line_items":
                msg = f"{k}: {d['a']} line items ({label_a}) vs {d['b']} ({label_b})"
            else:
                msg = f"{k}: {d['field']} {d['a']} ({label_a}) vs {d['b']} ({label_b})"
            out.append(Issue("cross_mismatch", d["severity"], d["field"], msg))
    return out
