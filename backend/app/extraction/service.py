"""Hybrid extraction: rules first, LLM only for gaps, then a grounding check against the source."""
import re
from decimal import Decimal

from app.config import Settings, get_settings
from app.pipelines import ExtractedContent

from .llm import LLMError, LLMProvider, get_provider
from .normalize import normalize_currency, parse_date, parse_number
from .rules import extract_from_table, extract_from_text, split_invoices
from .schema import CORE_FIELDS, Invoice, LineItem

# fields whose absence triggers an LLM call
KEY_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "total", "currency"]
LLM_CONFIDENCE = 0.7


_UNSET = object()


def extract_invoices(content: ExtractedContent, settings: Settings | None = None,
                     provider: LLMProvider | None = _UNSET) -> list[Invoice]:
    """provider: omit = use the .env default; None = rules only; or an explicit provider."""
    settings = settings or get_settings()
    if content.file_type == "spreadsheet":
        invs = []
        for rows in content.tables.values():
            invs.extend(extract_from_table(rows))
        return invs  # structured data needs no LLM

    provider = get_provider(settings) if provider is _UNSET else provider
    invoices, calls = [], 0
    for pages, text in split_invoices(content.pages):
        inv = extract_from_text(text)
        inv.source_pages = pages
        if _needs_llm(inv) and provider is not None and calls >= settings.llm_max_calls_per_doc:
            # deterministic, so not retried; flagged for review via the llm_unavailable rule
            inv.notes.append(f"LLM unavailable (per-document budget of {settings.llm_max_calls_per_doc} calls used up)")
        elif _needs_llm(inv) and provider is not None:
            calls += 1
            _fill_with_llm(inv, text, provider, settings)
        elif _needs_llm(inv):
            inv.notes.append("some fields missing and no LLM available; left empty")
        invoices.append(inv)
    return invoices


def _needs_llm(inv: Invoice) -> bool:
    if any(getattr(inv, f) is None for f in KEY_FIELDS) or inv.customer_name is None:
        return True
    return not inv.line_items


def _fill_with_llm(inv: Invoice, text: str, provider: LLMProvider, s: Settings) -> None:
    try:
        raw = provider.extract(text[: s.llm_max_chars])
    except LLMError as e:
        inv.notes.append(f"LLM unavailable ({provider.name}): {str(e)[:160]}")
        inv.llm_failed = True
        return

    haystack = _squash(text)
    for f in CORE_FIELDS:
        cand = _coerce(f, raw.get(f))
        if cand is None:
            continue
        if not _grounded(f, cand, haystack):
            inv.notes.append(f"LLM value for {f} was not found in the document and was discarded")
            continue
        cur = getattr(inv, f)
        if cur is None:
            setattr(inv, f, cand)
            inv.confidences[f] = LLM_CONFIDENCE
            inv.sources[f] = provider.name
        elif cur != cand:
            inv.confidences[f] = min(inv.confidences.get(f, 1.0), 0.5)
            inv.notes.append(f"{f}: rules read '{cur}', {provider.name} read '{cand}'")

    if not inv.line_items:
        items = []
        for li in raw.get("line_items") or []:
            item = LineItem(description=li.get("description"), quantity=parse_number(li.get("quantity")),
                            unit_price=parse_number(li.get("unit_price")), amount=parse_number(li.get("amount")))
            if item.amount is None or _grounded("amount", item.amount, haystack):
                items.append(item)
        if items:
            inv.line_items = items
            inv.confidences["line_items"] = LLM_CONFIDENCE
            inv.sources["line_items"] = provider.name


def _coerce(field: str, v):
    if v is None or v == "":
        return None
    if field in ("subtotal", "tax", "total"):
        return parse_number(v)
    if field == "invoice_date":
        return parse_date(v)
    if field == "currency":
        return normalize_currency(v)
    return str(v).strip() or None


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).lower()


def _grounded(field: str, value, haystack: str) -> bool:
    """A value must literally occur in the source text, otherwise it may be invented."""
    if field in ("subtotal", "tax", "total", "amount"):
        v: Decimal = value
        forms = {f"{v:.2f}", f"{v:,.2f}", str(v.normalize()) if v == v.to_integral() else f"{v}"}
        forms |= {x.replace(",", ".") for x in forms}
        return any(f in haystack for f in forms)
    if field == "invoice_date":
        return value[:4] in haystack          # the year must appear
    if field == "currency":
        return value.lower() in haystack or any(
            sym in haystack for sym, code in (("$", "USD"), ("€", "EUR"), ("£", "GBP"), ("৳", "BDT")) if code == value)
    return _squash(str(value)) in haystack
