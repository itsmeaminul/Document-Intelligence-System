"""Number / date / currency normalisation shared by extractors and validators."""
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "৳": "BDT", "₹": "INR", "¥": "JPY"}
ISO_CURRENCIES = {
    "USD", "EUR", "GBP", "BDT", "INR", "JPY", "CNY", "AUD", "CAD", "CHF", "SGD", "AED",
    "SAR", "MYR", "PKR", "NZD", "SEK", "NOK", "DKK", "HKD", "KRW", "THB", "ZAR", "BRL", "MXN",
}
DATE_FORMATS = ["%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y",
                "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d-%b-%Y"]


def parse_number(raw) -> Decimal | None:
    """'1,234.56' / '1.234,56' / 'USD 12.50' / 1234.5 -> Decimal. None if unparseable."""
    if raw is None:
        return None
    if isinstance(raw, (int, float, Decimal)):
        try:
            d = Decimal(str(raw))
        except InvalidOperation:
            return None
        return d if d.is_finite() else None      # an LLM can send 1e999 -> inf; Decimal('Infinity') crashed the job
    s = re.sub(r"[^\d.,\-()]", "", str(raw))
    if not s or not re.search(r"\d", s):
        return None
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("()-")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".") if re.fullmatch(r"\d+,\d{1,2}", s) else s.replace(",", "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    if not d.is_finite():
        return None
    return -d if neg else d


def parse_date(raw) -> str | None:
    """Return ISO date or None. Ambiguous numeric dates are read as day-first."""
    if raw is None:
        return None
    if hasattr(raw, "date"):
        try:
            return raw.date().isoformat()
        except Exception:
            pass
    s = str(raw).strip()
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s)
    s = re.sub(r"\s+", " ", s)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ].*", s):
        s = s[:10]
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def normalize_currency(raw) -> str | None:
    if not raw:
        return None
    s = str(raw).strip()
    if s in CURRENCY_SYMBOLS:
        return CURRENCY_SYMBOLS[s]
    s = s.upper()
    return s if re.fullmatch(r"[A-Z]{3}", s) else None
