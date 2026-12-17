"""The document processing job: extract text -> embed -> extract fields -> validate -> persist."""
import json
import logging
import time
from contextlib import contextmanager
from decimal import Decimal

from sqlalchemy import text

from app import embeddings
from app.config import get_settings
from app.db import session
from app.extraction.schema import Invoice
from app.extraction.service import extract_invoices
from app.llm_config import resolve_provider
from app.pipelines import ProcessingError, process_file
from app.validation import Issue, needs_review, validate

log = logging.getLogger(__name__)


@contextmanager
def stage(_s, doc_id, name):
    """Record a processing_events row per stage. Uses its own short transaction so that
    progress is visible to the UI immediately, not only after the whole job commits."""
    t0 = time.perf_counter()
    _event(doc_id, name, "started", None)
    try:
        yield
    except Exception as e:
        _event(doc_id, name, "failed", t0, str(e)[:500])
        raise
    _event(doc_id, name, "ok", t0)


def _event(doc_id, name, status, t0, detail=None):
    ms = int((time.perf_counter() - t0) * 1000) if t0 else None
    with session() as s:
        s.execute(text("INSERT INTO processing_events(document_id,stage,status,duration_ms,detail) "
                       "VALUES (:d,:s,:st,:ms,:de)"),
                  {"d": doc_id, "s": name, "st": status, "ms": ms, "de": detail})


def run_document(doc_id: str, final: bool = True) -> str:
    """Process one document. Returns final status, or 'llm_retry' when the LLM was rate-limited/down and
    this is not the last attempt (the caller reschedules). ProcessingError -> status 'failed' (no retry)."""
    with session() as s:
        row = s.execute(text("SELECT storage_path, sha256 FROM documents WHERE id=:i"), {"i": doc_id}).first()
        if not row:
            return "missing"
        path, sha = row
        s.execute(text("UPDATE documents SET status='processing', error=NULL, attempts=attempts+1 WHERE id=:i"),
                  {"i": doc_id})
        # clean slate so reprocessing is idempotent
        for t in ("document_text", "extractions", "validation_issues"):
            s.execute(text(f"DELETE FROM {t} WHERE document_id=:i"), {"i": doc_id})

    try:
        with session() as s:
            with stage(s, doc_id, "extract_text"):
                content = process_file(path)
            s.execute(text("UPDATE documents SET file_type=:t, page_count=:n WHERE id=:i"),
                      {"t": content.file_type, "n": len(content.pages), "i": doc_id})
            with stage(s, doc_id, "index_text"):
                vecs = embeddings.embed([p.text for p in content.pages])
                for k, p in enumerate(content.pages):
                    s.execute(text(
                        "INSERT INTO document_text(document_id,page,label,text,method,ocr_confidence,embedding) "
                        "VALUES (:d,:p,:l,:t,:m,:c,CAST(:e AS vector))"),
                        {"d": doc_id, "p": p.page, "l": p.label, "t": p.text.replace("\x00", ""), "m": p.method,
                         "c": p.ocr_confidence, "e": embeddings.to_pg(vecs[k]) if vecs else None})
        with session() as s:
            with stage(s, doc_id, "extract_fields"):
                # the LLM choice can be overridden in the Settings page; read it per document so no restart is needed
                invoices = extract_invoices(content, provider=resolve_provider(get_settings()))
            if not final and any(i.llm_failed for i in invoices):
                s.execute(text("UPDATE documents SET status='queued' WHERE id=:i"), {"i": doc_id})
                return "llm_retry"
            with stage(s, doc_id, "validate"):
                final = persist_results(s, doc_id, sha, invoices, content.warnings)
            s.execute(text("UPDATE documents SET status=:st, completed_at=now() WHERE id=:i"),
                      {"st": final, "i": doc_id})
        return final
    except ProcessingError as e:
        with session() as s:
            s.execute(text("UPDATE documents SET status='failed', error=:e WHERE id=:i"), {"e": str(e), "i": doc_id})
        return "failed"
    except Exception as e:
        # unexpected: mark failed so the user sees it, then re-raise so Celery can retry
        with session() as s:
            s.execute(text("UPDATE documents SET status='failed', error=:e WHERE id=:i"),
                      {"e": f"internal error: {e}"[:500], "i": doc_id})
        raise


def duplicate_lookup(s, doc_id):
    def lookup(inv: Invoice):
        if not inv.invoice_number:
            return None
        r = s.execute(text(
            "SELECT document_id FROM extractions WHERE document_id<>:d AND lower(invoice_number)=lower(:n) "
            "AND coalesce(lower(supplier_name),'')=coalesce(lower(:s),'') LIMIT 1"),
            {"d": doc_id, "n": inv.invoice_number, "s": inv.supplier_name}).first()
        return str(r[0]) if r else None
    return lookup


def persist_results(s, doc_id, sha, invoices: list[Invoice], warnings: list[str]) -> str:
    any_review = False
    if not invoices:
        _issue(s, doc_id, None, Issue("no_invoice_found", "error", None, "no invoice data could be extracted"))
        any_review = True
    lookup = duplicate_lookup(s, doc_id)
    for idx, inv in enumerate(invoices):
        issues = validate(inv, is_duplicate=lookup)
        review = needs_review(issues)
        any_review |= review
        eid = save_extraction(s, doc_id, idx, inv, review)
        for i in issues:
            _issue(s, doc_id, eid, i)
    same_file = s.execute(text("SELECT id FROM documents WHERE sha256=:h AND id<>:d AND status<>'failed' LIMIT 1"),
                          {"h": sha, "d": doc_id}).first()
    if same_file:
        _issue(s, doc_id, None, Issue("duplicate_file", "warning", None,
                                      f"identical file already uploaded as document {same_file[0]}"))
    for w in warnings:
        _issue(s, doc_id, None, Issue("processing_warning", "warning", None, w))
    return "needs_review" if any_review else "completed"


def save_extraction(s, doc_id, idx, inv: Invoice, review: bool, eid: int | None = None) -> int:
    data = inv.model_dump(mode="json")
    params = {"d": doc_id, "ix": idx, "data": json.dumps(data), "conf": json.dumps(inv.confidences),
              "n": inv.invoice_number, "s": inv.supplier_name, "t": inv.total, "c": inv.currency, "r": review}
    if eid is None:
        eid = s.execute(text(
            "INSERT INTO extractions(document_id,invoice_index,data,confidences,model,invoice_number,supplier_name,"
            "total,currency,needs_review) VALUES (:d,:ix,CAST(:data AS jsonb),CAST(:conf AS jsonb),'hybrid',:n,:s,:t,:c,:r) "
            "RETURNING id"), params).scalar_one()
    else:
        params["e"] = eid
        s.execute(text("UPDATE extractions SET data=CAST(:data AS jsonb), confidences=CAST(:conf AS jsonb), "
                       "invoice_number=:n, supplier_name=:s, total=:t, currency=:c, needs_review=:r WHERE id=:e"), params)
        s.execute(text("DELETE FROM line_items WHERE extraction_id=:e"), {"e": eid})
    for li in inv.line_items:
        s.execute(text("INSERT INTO line_items(extraction_id,description,quantity,unit_price,amount) "
                       "VALUES (:e,:d,:q,:u,:a)"),
                  {"e": eid, "d": li.description, "q": li.quantity, "u": li.unit_price, "a": li.amount})
    return eid


def _issue(s, doc_id, eid, i: Issue):
    s.execute(text("INSERT INTO validation_issues(document_id,extraction_id,rule,severity,field,message) "
                   "VALUES (:d,:e,:r,:s,:f,:m)"),
              {"d": doc_id, "e": eid, "r": i.rule, "s": i.severity, "f": i.field, "m": i.message})
