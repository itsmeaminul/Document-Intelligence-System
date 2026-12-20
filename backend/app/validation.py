"""Validation rules for extracted invoices + cross-document verification."""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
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
# Two sets of documents describing the same invoices (PDF vs PDF, PDF vs Excel/CSV) are matched by
# invoice number and compared field by field.

SHOWN_FIELDS = ("invoice_number", "invoice_date", "supplier_name", "currency", "subtotal", "tax", "total")


def invoice_key(number: str | None) -> str:
    """Match key: letters and digits only, upper case, so 'inv-001', 'INV 001' and 'INV001' match."""
    return re.sub(r"[^0-9A-Z]", "", (number or "").upper())


def _name_key(name: str | None) -> str:
    return re.sub(r"[^0-9a-z]", "", (name or "").lower())


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _s(v) -> str | None:
    return None if v is None or v == "" else str(v)


def pair_values(x: Invoice, y: Invoice) -> dict:
    """Every compared field of both invoices, for a side-by-side view."""
    out = {f: {"a": _s(getattr(x, f)), "b": _s(getattr(y, f))} for f in SHOWN_FIELDS}
    out["line_items"] = {"a": str(len(x.line_items)) if x.line_items else None,
                         "b": str(len(y.line_items)) if y.line_items else None}
    return out


def pair_diffs(x: Invoice, y: Invoice) -> list[dict]:
    """Differences between two invoices that should be the same one. Money/date/currency are errors;
    supplier spelling and line-item count are warnings (OCR and spreadsheets often differ there)."""
    diffs = []
    for f in ("invoice_date", "currency"):
        vx, vy = getattr(x, f), getattr(y, f)
        if vx and vy and vx != vy:
            diffs.append({"field": f, "a": str(vx), "b": str(vy), "severity": "error"})
    for f in ("subtotal", "tax", "total"):
        vx, vy = getattr(x, f), getattr(y, f)
        if vx is not None and vy is not None and not _close(vx, vy):
            diffs.append({"field": f, "a": str(vx), "b": str(vy), "severity": "error"})
    if x.supplier_name and y.supplier_name and _name_key(x.supplier_name) != _name_key(y.supplier_name):
        diffs.append({"field": "supplier_name", "a": x.supplier_name, "b": y.supplier_name, "severity": "warning"})
    if x.line_items and y.line_items and len(x.line_items) != len(y.line_items):
        diffs.append({"field": "line_items", "a": str(len(x.line_items)), "b": str(len(y.line_items)),
                      "severity": "warning"})
    return diffs


def _row(number, status, x, y, ra, rb, diffs=None, reason=None) -> dict:
    return {"invoice_number": number, "status": status, "diffs": diffs or [], "a": ra, "b": rb,
            "values": pair_values(x, y) if x is not None and y is not None else None,
            **({"reason": reason} if reason else {})}


def _same_supplier(x: Invoice, y: Invoice) -> bool | None:
    """True/False when both names are known (spelling and OCR slips tolerated), None when one is missing."""
    a, b = _name_key(x.supplier_name), _name_key(y.supplier_name)
    if not a or not b:
        return None
    return a == b or SequenceMatcher(None, a, b).ratio() >= 0.8


def _possible_pair(x: Invoice, y: Invoice) -> tuple[int, str] | None:
    """Why two unmatched invoices are probably the same one, with a score (higher = surer), or None.

    Invoice numbers are often sequential (INV-001, INV-002), so a one-character difference alone proves nothing:
    it counts only when the money or the supplier and date agree too, as with an OCR slip.
    """
    kx, ky = invoice_key(x.invoice_number), invoice_key(y.invoice_number)
    same_total = x.total is not None and y.total is not None and _close(x.total, y.total)
    same_date = bool(x.invoice_date) and x.invoice_date == y.invoice_date
    same_supplier = _same_supplier(x, y) is True
    near = min(len(kx), len(ky)) >= 4 and _edit_distance(kx, ky) == 1
    if near and same_total:
        return 3, "invoice numbers differ by one character (often an OCR slip); the total is the same"
    if near and same_supplier and same_date and (x.total is None or y.total is None):   # totals known and different
        return 2, "invoice numbers differ by one character; supplier and date are the same"  # = two invoices that day
    if same_total and same_date and same_supplier:
        return 1, "different invoice number, but the same supplier, date and total"
    return None


def _status(x: Invoice, y: Invoice, diffs: list[dict]) -> str:
    """match | mismatch | number_reused (same number, but clearly two different invoices: other supplier and total)."""
    if not any(d["severity"] == "error" for d in diffs):
        return "match"
    if _same_supplier(x, y) is False and any(d["field"] == "total" for d in diffs):
        return "number_reused"
    return "mismatch"


def compare_invoices(a: list[Invoice], b: list[Invoice], refs_a: list | None = None,
                     refs_b: list | None = None) -> list[dict]:
    """Row-per-invoice comparison of two sets, matched by invoice number.

    status: match | mismatch | possible_match | number_reused | only_a | only_b | unmatched
      possible_match: no number match, but a one-character difference in the number (OCR slip) or the same
                      supplier + date + total; compared anyway, a human confirms.
      number_reused:  same number but another supplier and total: two different invoices, not a contradiction.
      unmatched:      the invoice has no invoice number at all.
    diffs:  [{field, a, b, severity}]; errors for money/date/currency, warnings for supplier spelling,
            line-item count and an invoice number that occurs more than once on one side.
    values: both invoices' fields side by side (matched rows only).
    refs_*: optional per-invoice references (e.g. document id + file name), returned as row["a"] / row["b"].
    """
    refs_a = refs_a or [None] * len(a)
    refs_b = refs_b or [None] * len(b)
    ga: dict[str, list] = {}
    gb: dict[str, list] = {}
    tail: list[dict] = []
    for side, invs, refs, groups in (("a", a, refs_a, ga), ("b", b, refs_b, gb)):
        for inv, ref in zip(invs, refs):
            k = invoice_key(inv.invoice_number)
            if k:
                groups.setdefault(k, []).append((inv, ref))
            else:
                tail.append({**_row(None, "unmatched", None, None, ref if side == "a" else None,
                                    ref if side == "b" else None), "side": side})
    rows: list[dict] = []
    only_a, only_b = [], []
    for k in sorted(ga.keys() | gb.keys()):
        xs, ys = ga.get(k, []), gb.get(k, [])
        if not ys:
            only_a.append(xs[0]); continue
        if not xs:
            only_b.append(ys[0]); continue
        (x, ra), (y, rb) = xs[0], ys[0]
        diffs = pair_diffs(x, y)
        if len(xs) > 1 or len(ys) > 1:
            diffs.append({"field": "occurrences", "a": str(len(xs)), "b": str(len(ys)), "severity": "warning"})
        rows.append(_row(x.invoice_number, _status(x, y, diffs), x, y, ra, rb, diffs))
    # left-overs on both sides: pair the most convincing look-alikes first, each invoice at most once
    cands = sorted(((hit[0], i, j, hit[1]) for i, (x, _) in enumerate(only_a) for j, (y, _) in enumerate(only_b)
                    if (hit := _possible_pair(x, y))), key=lambda c: (-c[0], c[1], c[2]))
    pair_of: dict[int, tuple[int, str]] = {}
    used: set[int] = set()
    for _, i, j, why in cands:
        if i not in pair_of and j not in used:
            pair_of[i] = (j, why); used.add(j)
    for i, (x, ra) in enumerate(only_a):
        if i not in pair_of:
            rows.append(_row(x.invoice_number, "only_a", None, None, ra, None))
            continue
        j, why = pair_of[i]
        y, rb = only_b[j]
        diffs = pair_diffs(x, y)
        if invoice_key(x.invoice_number) != invoice_key(y.invoice_number):
            diffs.insert(0, {"field": "invoice_number", "a": x.invoice_number, "b": y.invoice_number,
                             "severity": "warning"})
        rows.append(_row(x.invoice_number, "possible_match", x, y, ra, rb, diffs, reason=why))
    rows += [_row(y.invoice_number, "only_b", None, None, None, rb) for j, (y, rb) in enumerate(only_b) if j not in used]
    return rows + tail


def summarize(rows: list[dict]) -> dict:
    out = {k: sum(r["status"] == k for r in rows)
           for k in ("match", "mismatch", "possible_match", "number_reused", "only_a", "only_b", "unmatched")}
    out["warnings"] = sum(1 for r in rows if r["status"] == "match" and r["diffs"])
    return out


def cross_verify(a: list[Invoice], b: list[Invoice], label_a="A", label_b="B") -> list[Issue]:
    """Compare two sets of invoices (PDF vs PDF, or PDF vs spreadsheet) by invoice number, as Issues."""
    out: list[Issue] = []
    for r in compare_invoices(a, b):
        k = r["invoice_number"]
        if r["status"] == "only_a":
            out.append(Issue("cross_missing", "error", "invoice_number", f"{k} is in {label_a} but not in {label_b}"))
        elif r["status"] == "only_b":
            out.append(Issue("cross_missing", "error", "invoice_number", f"{k} is in {label_b} but not in {label_a}"))
        elif r["status"] == "unmatched":
            side = label_a if r["side"] == "a" else label_b
            out.append(Issue("cross_unmatched", "warning", "invoice_number",
                             f"an invoice in {side} has no invoice number and cannot be matched"))
        elif r["status"] == "number_reused":
            out.append(Issue("cross_number_reused", "warning", "invoice_number",
                             f"{k}: the same number is used for two different invoices (other supplier and total)"))
            continue
        elif r["status"] == "possible_match":
            out.append(Issue("cross_possible_match", "warning", "invoice_number",
                             f"{k} ({label_a}) is probably {r['values']['invoice_number']['b']} ({label_b}): {r['reason']}"))
        for d in r["diffs"]:
            if d["field"] == "line_items":
                msg = f"{k}: {d['a']} line items ({label_a}) vs {d['b']} ({label_b})"
            elif d["field"] == "occurrences":
                msg = f"{k}: appears {d['a']} times in {label_a} and {d['b']} times in {label_b}"
            else:
                msg = f"{k}: {d['field']} {d['a']} ({label_a}) vs {d['b']} ({label_b})"
            out.append(Issue("cross_mismatch", d["severity"], d["field"], msg))
    return out


def auto_groups(items: list[tuple[Invoice, dict]]) -> list[dict]:
    """Check everything: find invoice numbers that occur in more than one different file and compare them.

    items: (invoice, ref) where ref has document_id, sha256 and file_type. Identical files (same sha256, i.e. a
    re-upload) are compared only once. PDFs/images are preferred as side A and spreadsheets as side B.
    """
    groups: dict[str, dict[str, tuple[Invoice, dict]]] = {}
    for inv, ref in items:
        k = invoice_key(inv.invoice_number)
        if k:
            groups.setdefault(k, {}).setdefault(ref["sha256"], (inv, ref))   # one per distinct file
    rows = []
    for k in sorted(groups):
        files = list(groups[k].values())
        if len(files) < 2:
            continue
        files.sort(key=lambda t: t[1].get("file_type") == "spreadsheet")      # documents first, registers last
        x, ra = files[0]
        for y, rb in files[1:]:
            diffs = pair_diffs(x, y)
            rows.append(_row(x.invoice_number, _status(x, y, diffs), x, y, ra, rb, diffs))
    return rows
