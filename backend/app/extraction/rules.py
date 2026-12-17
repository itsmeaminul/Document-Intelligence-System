"""Deterministic extractor: label-based regex for text, header aliasing for spreadsheets.

Fast and free; the LLM is only asked about what this leaves empty or doubtful.
"""
import re
from collections import OrderedDict

from app.pipelines import PageContent

from .normalize import ISO_CURRENCIES, normalize_currency, parse_date, parse_number
from .schema import Invoice, LineItem

# label/value separator: ":" or a dash used as punctuation. A dash directly before a digit is a minus sign
# ("Tax   -5.00" must stay -5.00), so it is left for NUM.
SEP = r"(?::|-(?!\d))?"
NUM = r"[-(]?\s*[A-Z$€£৳]{0,3}\s*\d[\d,]*(?:\.\d+)?\)?"

LABELS = {
    "invoice_number": r"(?:invoice|inv)\s*(?:no\.?|number|num|#|id)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9\-/_.]{2,})",
    "invoice_date": r"(?:invoice\s*)?date(?:\s*of\s*issue)?\s*[:\-]?\s*([0-9A-Za-z ,./\-]{6,24})",
    "supplier_name": r"(?:from|supplier|vendor|seller|sold\s*by|issued\s*by)\s*[:\-]\s*(.+)",
    "customer_name": r"(?:bill(?:ed)?\s*to|customer|buyer|sold\s*to|client)\s*[:\-]\s*(.+)",
    "currency": r"currency\s*[:\-]?\s*([A-Za-z]{3}|[$€£৳])\b",
    "subtotal": r"sub\s*-?\s*total\s*" + SEP + r"\s*(" + NUM + ")",
    "tax": r"(?:total\s*)?(?:tax|vat|gst)(?:\s*\(?[\d.]+\s*%\)?)?\s*" + SEP + r"\s*(" + NUM + ")",
    "total": r"(?:grand\s*total|total\s*due|amount\s*due|balance\s*due|total(?:\s*amount)?)\s*" + SEP + r"\s*(" + NUM + ")",
}

_CUR = r"(?:[A-Z]{3}\s?|[$€£৳]\s?)?"        # optional currency code/symbol before an amount: "EUR 535.63", "$12.00"
LINE_RE = re.compile(
    r"^(?P<desc>.*?[A-Za-z].*?)\s+(?P<qty>\d+(?:\.\d+)?)\s+" + _CUR + r"(?P<price>[\d,]+\.\d{2})\s+" + _CUR
    + r"(?P<amount>[\d,]+\.\d{2})\s*$"
)

COLUMN_ALIASES = {
    "invoice_number": ["invoice number", "invoice no", "invoice #", "invoice id", "inv no", "inv #", "inv", "invoice"],
    "invoice_date": ["invoice date", "date", "issue date"],
    "supplier_name": ["supplier", "vendor", "seller", "from"],
    "customer_name": ["customer", "bill to", "client", "buyer"],
    "currency": ["currency", "ccy", "cur"],
    "subtotal": ["subtotal", "sub total", "net amount", "net"],
    "tax": ["tax", "vat", "gst", "tax amount"],
    "total": ["total", "grand total", "invoice total", "total amount", "total due", "amount due"],
    "description": ["description", "item", "product", "details"],
    "quantity": ["qty", "quantity", "units"],
    "unit_price": ["unit price", "price", "rate", "unit cost"],
    "amount": ["amount", "line total", "line amount"],
}


# --------------------------------------------------------------------- text


def extract_from_text(text: str) -> Invoice:
    inv = Invoice()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    def first(field: str, flags=re.I):
        rx = re.compile(LABELS[field], flags)
        for ln in lines:
            m = rx.search(ln)
            if m:
                return m.group(1).strip(), ln
        return None, None

    def put(field, value, conf=0.9):
        if value not in (None, ""):
            setattr(inv, field, value)
            inv.confidences[field] = conf
            inv.sources[field] = "rules"

    raw, _ = first("invoice_number")
    put("invoice_number", raw.rstrip(".,;") if raw else None)

    raw, _ = first("invoice_date")
    if raw:
        d = parse_date(raw) or parse_date(raw.split("  ")[0]) or _scan_date(raw)
        put("invoice_date", d)

    for f in ("supplier_name", "customer_name"):
        raw, _ = first(f)
        put(f, _clean_name(raw), 0.85)

    raw, _ = first("currency")
    put("currency", normalize_currency(raw))
    if inv.currency is None:
        put("currency", _currency_from_codes(text), 0.75)
    if inv.currency is None:
        put("currency", _currency_from_symbols(text), 0.6)

    for f in ("subtotal", "tax", "total"):
        raw, ln = first(f)
        if f == "total" and ln and re.search(r"sub\s*-?\s*total", ln, re.I):
            raw = None  # don't mistake 'Subtotal' for 'Total'
        if f == "total" and raw is None:
            raw = _last_total(lines)
        put(f, parse_number(raw))

    inv.line_items = _parse_lines(lines)
    if inv.line_items:
        inv.confidences["line_items"] = 0.9
        inv.sources["line_items"] = "rules"
    return inv


def _clean_name(raw):
    if not raw:
        return None
    raw = re.split(r"\s{3,}|\s\|\s", raw)[0].strip(" .,:;")
    return raw if len(raw) >= 2 else None


def _scan_date(s: str):
    m = re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}", s)
    return parse_date(m.group(0)) if m else None


def _currency_from_codes(text: str):
    """A code directly before an amount ('GBP 1,234.56'): the most common one wins."""
    from collections import Counter
    codes = [m.group(1) for m in re.finditer(r"\b([A-Z]{3})\s?\d[\d,]*\.\d{2}\b", text) if m.group(1) in ISO_CURRENCIES]
    return Counter(codes).most_common(1)[0][0] if codes else None


def _currency_from_symbols(text: str):
    for sym, code in (("€", "EUR"), ("£", "GBP"), ("৳", "BDT"), ("$", "USD")):
        if sym in text:
            return code
    return None


def _last_total(lines):
    rx = re.compile(r"^\s*(?:grand\s*total|total(?:\s*amount)?)\b\s*" + SEP + r"\s*(" + NUM + ")", re.I)
    for ln in reversed(lines):
        m = rx.match(ln)
        if m:
            return m.group(1)
    return None


def _parse_lines(lines):
    items = []
    for ln in lines:
        if re.match(r"^(sub\s*-?\s*total|tax|vat|total|grand)", ln, re.I):
            continue
        m = LINE_RE.match(ln)
        if m:
            items.append(LineItem(
                description=m["desc"].strip(),
                quantity=parse_number(m["qty"]),
                unit_price=parse_number(m["price"]),
                amount=parse_number(m["amount"]),
            ))
    return items


# --------------------------------------------------------------------- split


def split_invoices(pages: list[PageContent]) -> list[tuple[list[int], str]]:
    """Group pages into invoices. A page with a new invoice number starts a new invoice."""
    rx = re.compile(LABELS["invoice_number"], re.I)
    groups: list[tuple[list[int], list[str], str | None]] = []
    for p in pages:
        if not p.text.strip():
            continue
        m = next((rx.search(ln) for ln in p.text.splitlines() if rx.search(ln)), None)
        num = m.group(1).rstrip(".,;") if m else None
        if groups and (num is None or num == groups[-1][2]):
            groups[-1][0].append(p.page)
            groups[-1][1].append(p.text)
        else:
            groups.append(([p.page], [p.text], num))
    return [(pg, "\n".join(tx)) for pg, tx, _ in groups]


# --------------------------------------------------------------- spreadsheet


def _map_columns(columns: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    norm = {c: re.sub(r"[^a-z0-9# ]", "", c.lower()).strip() for c in columns}
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:  # exact alias match first, in priority order
            hit = next((c for c, n in norm.items() if n == alias and c not in mapping.values()), None)
            if hit:
                mapping[field] = hit
                break
    return mapping


def extract_from_table(rows: list[dict]) -> list[Invoice]:
    """One Invoice per distinct invoice number; each row is a line item."""
    if not rows:
        return []
    cols = _map_columns(list(rows[0].keys()))
    if "invoice_number" not in cols:
        return []
    grouped: "OrderedDict[str, list[dict]]" = OrderedDict()
    for r in rows:
        num = r.get(cols["invoice_number"])
        if num in (None, ""):
            continue
        grouped.setdefault(str(num).strip(), []).append(r)

    out = []
    for num, grp in grouped.items():
        head = grp[0]
        inv = Invoice(invoice_number=num)
        inv.confidences["invoice_number"] = 1.0
        inv.sources["invoice_number"] = "spreadsheet"

        def put(field, value):
            if value not in (None, ""):
                setattr(inv, field, value)
                inv.confidences[field] = 1.0
                inv.sources[field] = "spreadsheet"

        if "invoice_date" in cols:
            put("invoice_date", parse_date(head.get(cols["invoice_date"])))
        for f in ("supplier_name", "customer_name"):
            if f in cols and head.get(cols[f]):
                put(f, str(head[cols[f]]).strip())
        if "currency" in cols:
            put("currency", normalize_currency(head.get(cols["currency"])))
        for f in ("subtotal", "tax", "total"):
            if f in cols:
                put(f, parse_number(head.get(cols[f])))
        for r in grp:
            inv.line_items.append(LineItem(
                description=str(r[cols["description"]]).strip() if r.get(cols.get("description", "")) else None,
                quantity=parse_number(r.get(cols.get("quantity", ""))),
                unit_price=parse_number(r.get(cols.get("unit_price", ""))),
                amount=parse_number(r.get(cols.get("amount", ""))),
            ))
        inv.sources["line_items"] = "spreadsheet"
        inv.confidences["line_items"] = 1.0
        out.append(inv)
    return out
