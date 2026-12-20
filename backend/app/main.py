import hashlib
import hmac
import io
import logging
import os
import re
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
import fitz  # PyMuPDF: renders PDF pages for the side-by-side viewer
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import text

from app import embeddings
from app.config import get_settings
from app.db import session
from app.extraction.normalize import normalize_currency, parse_date, parse_number
from app.extraction.schema import CORE_FIELDS, Invoice, LineItem
from app.pipelines import UnsupportedFileError, detect_kind
from app.settings_api import router as settings_router
from app.tasks import duplicate_lookup, save_extraction, _issue
from app.validation import auto_groups, compare_invoices, invoice_key, needs_review, summarize, validate
from app.worker import process_document

log = logging.getLogger(__name__)
settings = get_settings()


def require_key(request: Request, x_api_key: str | None = Header(default=None)):
    if request.url.path == "/health":
        return                                  # liveness probe stays open
    if settings.api_key and not (x_api_key and hmac.compare_digest(x_api_key, settings.api_key)):
        raise HTTPException(401, "invalid or missing API key")


app = FastAPI(title="Document Intelligence API", version="1.0", dependencies=[Depends(require_key)])
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:3000").split(","),
    allow_methods=["*"], allow_headers=["*"],
)

app.include_router(settings_router)

CHUNK = 1024 * 1024
FUZZY_MIN = 0.4            # trigram similarity for typo-tolerant names. Measured on 48 suppliers: 83% of one-letter typos found, unrelated words peak at 0.38


@app.on_event("startup")
def _migrate():
    """Columns added after the first release; idempotent so an existing database upgrades itself."""
    with session() as s:
        s.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))            # typo-tolerant name search
        s.execute(text("ALTER TABLE extractions ADD COLUMN IF NOT EXISTS approved_at timestamptz, "
                       "ADD COLUMN IF NOT EXISTS approved_by text"))
        s.execute(text("ALTER TABLE validation_issues ADD COLUMN IF NOT EXISTS resolved_at timestamptz, "
                       "ADD COLUMN IF NOT EXISTS resolved_by text"))


@app.on_event("startup")
def _warm_embeddings():
    """Load the embedding model at boot so the first semantic search is not a 30 s cold start."""
    if embeddings.enabled():
        embeddings.init_threads()
        embeddings.embed(["warm up"])


def rows(s, sql, **p):
    return [dict(r._mapping) for r in s.execute(text(sql), p)]


def jsonable(o: Any):
    if isinstance(o, dict):
        return {k: jsonable(v) for k, v in o.items()}
    if isinstance(o, list):
        return [jsonable(v) for v in o]
    if isinstance(o, Decimal):
        return float(o)
    if isinstance(o, (uuid.UUID, date)):
        return str(o)
    if hasattr(o, "isoformat"):
        return o.isoformat()
    return o


@app.get("/health")
def health():
    with session() as s:
        s.execute(text("SELECT 1"))
    return {"status": "ok"}


# ------------------------------------------------------------------ upload
@app.post("/documents", status_code=202)
async def upload(files: list[UploadFile] = File(...)):
    """Accept many files. Each is validated by content (magic bytes), stored, and queued."""
    if len(files) > 200:
        raise HTTPException(413, "too many files in one request (max 200)")
    limit = settings.max_upload_mb * 1024 * 1024
    updir = Path(settings.upload_dir)
    updir.mkdir(parents=True, exist_ok=True)
    results = []
    for f in files:
        name = Path(f.filename or "unnamed").name[:255]
        doc_id = str(uuid.uuid4())
        dest = updir / doc_id                      # server-chosen name: no path traversal
        h, size = hashlib.sha256(), 0
        try:
            with open(dest, "wb") as out:
                while chunk := await f.read(CHUNK):
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f"{name}: exceeds {settings.max_upload_mb} MB")
                    h.update(chunk)
                    out.write(chunk)
            dest_ext = dest.with_suffix(Path(name).suffix.lower()[:8])   # extension only helps CSV/XLSX detection
            dest.rename(dest_ext)
            dest = dest_ext
            file_type, _ = detect_kind(dest)
        except UnsupportedFileError as e:
            dest.unlink(missing_ok=True)
            results.append({"filename": name, "accepted": False, "error": str(e).replace(dest.name, name)})
            continue
        except HTTPException as e:
            dest.unlink(missing_ok=True)
            results.append({"filename": name, "accepted": False, "error": e.detail})
            continue
        with session() as s:
            s.execute(text("INSERT INTO documents(id,filename,mime_type,file_type,sha256,size_bytes,storage_path) "
                           "VALUES (:i,:f,:m,:t,:h,:z,:p)"),
                      {"i": doc_id, "f": name, "m": f.content_type, "t": file_type, "h": h.hexdigest(),
                       "z": size, "p": str(dest)})
        process_document.delay(doc_id)
        results.append({"filename": name, "accepted": True, "id": doc_id, "status": "queued"})
    return {"results": results}


# ------------------------------------------------------------- read / list
SORTS = {"uploaded": "d.uploaded_at", "name": "lower(d.filename)", "pages": "d.page_count", "total": "fx.total"}


def _like(q: str) -> str:
    """Escape LIKE wildcards so a typed '%' or '_' is matched literally."""
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@app.get("/documents/stats")
def document_stats():
    """All status counts in one query (the UI polls this instead of one request per status)."""
    with session() as s:
        by = {r["status"]: r["n"] for r in rows(s, "SELECT status, count(*) AS n FROM documents GROUP BY status")}
        inv = s.execute(text("SELECT count(*) FROM extractions")).scalar_one()
        open_issues = s.execute(text("SELECT count(*) FROM validation_issues WHERE NOT resolved AND severity='error'")).scalar_one()
    for k in ("queued", "processing", "needs_review", "completed", "failed"):
        by.setdefault(k, 0)
    return {"by_status": by, "total": sum(by.values()), "invoices": inv, "open_errors": open_issues}


@app.get("/documents")
def list_documents(status: str | None = None, needs_review_only: bool = False, q: str | None = Query(None, max_length=200),
                   sort: str = Query("uploaded", pattern="^(uploaded|name|pages|total)$"),
                   order: str = Query("desc", pattern="^(asc|desc)$"),
                   limit: int = Query(50, le=200), offset: int = Query(0, ge=0)):
    with session() as s:
        where, p = ["1=1"], {"l": limit, "o": offset}
        if status == "processing":
            where.append("d.status IN ('queued','processing')")     # same grouping as the "In progress" tile
        elif status:
            where.append("d.status=:st"); p["st"] = status
        if needs_review_only:
            where.append("d.status='needs_review'")
        if q and q.strip():
            p["q"] = _like(q.strip())
            where.append("(d.filename ILIKE :q ESCAPE '\\' OR EXISTS (SELECT 1 FROM extractions e WHERE e.document_id=d.id AND "
                         "(e.supplier_name ILIKE :q ESCAPE '\\' OR e.invoice_number ILIKE :q ESCAPE '\\')))")
        w = " AND ".join(where)
        direction = "ASC" if order == "asc" else "DESC"
        items = rows(s, f"""
            SELECT d.id, d.filename, d.file_type, d.status, d.page_count, d.error, d.uploaded_at, d.completed_at,
                   (SELECT count(*) FROM validation_issues v WHERE v.document_id=d.id AND v.severity='error' AND NOT v.resolved) AS errors,
                   (SELECT count(*) FROM extractions e WHERE e.document_id=d.id) AS invoice_count,
                   fx.supplier_name AS supplier, fx.invoice_number, fx.total AS amount, fx.currency
            FROM documents d
            LEFT JOIN LATERAL (SELECT supplier_name, invoice_number, total, currency FROM extractions e
                               WHERE e.document_id=d.id ORDER BY invoice_index LIMIT 1) fx ON true
            WHERE {w} ORDER BY {SORTS[sort]} {direction} NULLS LAST, d.uploaded_at DESC LIMIT :l OFFSET :o""", **p)
        if items:       # why is each document flagged? one grouped query for the whole page
            ids = [str(i["id"]) for i in items]
            by_doc: dict[str, list] = {i: [] for i in ids}
            for r in rows(s, """SELECT document_id::text AS did, rule, severity, count(*) AS n, min(message) AS message
                                FROM validation_issues WHERE document_id::text = ANY(:ids) AND NOT resolved
                                GROUP BY document_id, rule, severity ORDER BY (severity='error') DESC, rule""", ids=ids):
                by_doc[r["did"]].append({"rule": r["rule"], "severity": r["severity"], "count": r["n"], "message": r["message"]})
            for i in items:
                i["issues"] = by_doc[str(i["id"])][:6]
        total = s.execute(text(f"SELECT count(*) FROM documents d WHERE {w}"), {k: v for k, v in p.items() if k in ("st", "q")}).scalar_one()
    return jsonable({"total": total, "items": items})


def _get_doc(s, doc_id):
    d = rows(s, "SELECT * FROM documents WHERE id=:i", i=doc_id)
    if not d:
        raise HTTPException(404, "document not found")
    return d[0]


@app.get("/documents/{doc_id}/status")
def status(doc_id: uuid.UUID):
    with session() as s:
        d = _get_doc(s, str(doc_id))
        ev = rows(s, "SELECT stage,status,duration_ms,detail,created_at FROM processing_events "
                     "WHERE document_id=:i ORDER BY id", i=str(doc_id))
    return jsonable({"id": d["id"], "status": d["status"], "error": d["error"], "attempts": d["attempts"],
                     "page_count": d["page_count"], "events": ev})


@app.get("/documents/{doc_id}/result")
def result(doc_id: uuid.UUID):
    with session() as s:
        d = _get_doc(s, str(doc_id))
        ex = rows(s, "SELECT id,invoice_index,data,confidences,needs_review,approved_at,approved_by FROM extractions "
                     "WHERE document_id=:i ORDER BY invoice_index", i=str(doc_id))
        issues = rows(s, "SELECT id,extraction_id,rule,severity,field,message,resolved,resolved_by FROM validation_issues "
                         "WHERE document_id=:i ORDER BY severity, id", i=str(doc_id))
    d.pop("storage_path", None)
    return jsonable({"document": d, "extractions": ex, "issues": issues})


# ------------------------------------------------------- page-by-page viewer
@app.get("/documents/{doc_id}/pages")
def list_pages(doc_id: uuid.UUID, q: str | None = Query(None, max_length=200)):
    """Per-page metadata (no text). With ?q=, also how many times q occurs on each page."""
    with session() as s:
        _get_doc(s, str(doc_id))
        if q:
            items = rows(s, """SELECT page, label, method, ocr_confidence, length(text) AS chars,
                   (length(text) - length(replace(lower(text), lower(:q), ''))) / greatest(length(:q), 1) AS matches
                   FROM document_text WHERE document_id=:i ORDER BY page""", i=str(doc_id), q=q)
        else:
            items = rows(s, "SELECT page, label, method, ocr_confidence, length(text) AS chars FROM document_text "
                            "WHERE document_id=:i ORDER BY page", i=str(doc_id))
    return jsonable({"count": len(items), "pages": items})


@app.get("/documents/{doc_id}/pages/{page}")
def get_page(doc_id: uuid.UUID, page: int):
    with session() as s:
        _get_doc(s, str(doc_id))
        r = rows(s, "SELECT page, label, method, ocr_confidence, text FROM document_text "
                    "WHERE document_id=:i AND page=:p", i=str(doc_id), p=page)
    if not r:
        raise HTTPException(404, "page not found")
    return jsonable(r[0])


@app.get("/documents/{doc_id}/pages/{page}/image")
def page_image(doc_id: uuid.UUID, page: int):
    """The original page as a PNG, so a reviewer can compare it with the extracted text."""
    with session() as s:
        d = _get_doc(s, str(doc_id))
    if page < 1:
        raise HTTPException(404, "page not found")
    path = d["storage_path"]                       # from the database, never from the request
    try:
        if d["file_type"] == "pdf":
            doc = fitz.open(path)
            try:
                if page > doc.page_count:
                    raise HTTPException(404, "page not found")
                png = doc[page - 1].get_pixmap(dpi=110).tobytes("png")
            finally:
                doc.close()
        elif d["file_type"] == "image":
            im = Image.open(path)
            if page > getattr(im, "n_frames", 1):
                raise HTTPException(404, "page not found")
            im.seek(page - 1)
            im = im.convert("RGB")
            if im.width > 1600:
                im = im.resize((1600, int(im.height * 1600 / im.width)))
            buf = io.BytesIO()
            im.save(buf, "PNG")
            png = buf.getvalue()
        else:
            raise HTTPException(404, "spreadsheets have no page image")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "could not render this page")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@app.get("/documents/{doc_id}/text")
def full_text(doc_id: uuid.UUID):
    """All extracted text as one plain-text file (for download)."""
    with session() as s:
        _get_doc(s, str(doc_id))
        pages = rows(s, "SELECT page, text FROM document_text WHERE document_id=:i ORDER BY page", i=str(doc_id))
    body = "\n\n".join(f"===== page {p['page']} =====\n{p['text']}" for p in pages)
    return Response(body, media_type="text/plain; charset=utf-8")


# ------------------------------------------------------------- corrections
class Correction(BaseModel):
    changes: dict[str, Any]
    corrected_by: str | None = None


@app.patch("/documents/{doc_id}/extractions/{eid}")
def correct(doc_id: uuid.UUID, eid: int, body: Correction):
    """Apply manual corrections, audit them, re-validate, and update the document status."""
    allowed = set(CORE_FIELDS) | {"line_items"}
    bad = set(body.changes) - allowed
    if bad:
        raise HTTPException(422, f"cannot edit: {sorted(bad)}")
    with session() as s:
        _get_doc(s, str(doc_id))
        row = rows(s, "SELECT data FROM extractions WHERE id=:e AND document_id=:d", e=eid, d=str(doc_id))
        if not row:
            raise HTTPException(404, "extraction not found")
        inv = Invoice(**row[0]["data"])
        for f, v in body.changes.items():
            old = getattr(inv, f)
            if f == "line_items":
                new = [LineItem(**li) for li in (v or [])]
            elif f in ("subtotal", "tax", "total"):
                new = parse_number(v) if v not in (None, "") else None
                if v not in (None, "") and new is None:
                    raise HTTPException(422, f"{f}: not a valid number")
            elif f == "invoice_date":
                new = parse_date(v) if v else None
                if v and new is None:
                    raise HTTPException(422, "invoice_date: not a valid date")
            elif f == "currency":
                new = normalize_currency(v) if v else None
                if v and new is None:
                    raise HTTPException(422, "currency: must be a 3-letter ISO code")
            else:
                new = str(v).strip() if v not in (None, "") else None
            setattr(inv, f, new)
            inv.confidences[f] = 1.0
            inv.sources[f] = "manual"
            s.execute(text("INSERT INTO corrections(extraction_id,field,old_value,new_value,corrected_by) "
                           "VALUES (:e,:f,:o,:n,:b)"),
                      {"e": eid, "f": f, "o": str(jsonable(old if f != 'line_items' else [li.model_dump(mode='json') for li in old])),
                       "n": str(v), "b": body.corrected_by})
        issues = validate(inv, is_duplicate=duplicate_lookup(s, str(doc_id)))
        review = needs_review(issues)
        save_extraction(s, str(doc_id), 0, inv, review, eid=eid)
        s.execute(text("DELETE FROM validation_issues WHERE extraction_id=:e"), {"e": eid})
        s.execute(text("UPDATE extractions SET approved_at=NULL, approved_by=NULL WHERE id=:e"), {"e": eid})   # data changed
        for i in issues:
            _issue(s, str(doc_id), eid, i)
        still = s.execute(text("SELECT count(*) FROM extractions WHERE document_id=:d AND needs_review"),
                          {"d": str(doc_id)}).scalar_one()
        s.execute(text("UPDATE documents SET status=:st WHERE id=:d AND status IN ('completed','needs_review')"),
                  {"st": "needs_review" if still else "completed", "d": str(doc_id)})
    return jsonable({"extraction_id": eid, "needs_review": review, "issues": [i.as_dict() for i in issues]})


# ---------------------------------------------------------------- approve
class Approval(BaseModel):
    approved_by: str | None = Field(default=None, max_length=100)


def _approve(s, doc_id: str, eids: list[int] | None, by: str | None) -> dict:
    """A reviewer confirms invoices as they are. Their open issues are kept but marked resolved (audit trail),
    so a legitimate duplicate or a low-confidence-but-correct field stops blocking the document."""
    d = _get_doc(s, doc_id)
    if d["status"] not in ("completed", "needs_review"):
        raise HTTPException(409, "document is not ready for review")
    by = (by or "reviewer").strip()[:100] or "reviewer"
    q = "SELECT id FROM extractions WHERE document_id=:d AND needs_review"
    p: dict = {"d": doc_id}
    if eids is not None:
        q += " AND id = ANY(:ids)"; p["ids"] = eids
    ids = [r[0] for r in s.execute(text(q), p)]
    if eids is not None and not ids and not rows(s, "SELECT 1 FROM extractions WHERE document_id=:d AND id = ANY(:ids)", d=doc_id, ids=eids):
        raise HTTPException(404, "extraction not found")
    if ids:
        s.execute(text("UPDATE extractions SET needs_review=false, approved_at=now(), approved_by=:b WHERE id = ANY(:ids)"),
                  {"b": by, "ids": ids})
        s.execute(text("UPDATE validation_issues SET resolved=true, resolved_at=now(), resolved_by=:b "
                       "WHERE extraction_id = ANY(:ids) AND NOT resolved"), {"b": by, "ids": ids})
    if eids is None:        # "approve all" also settles document-level notes (duplicate file, warnings, nothing found)
        s.execute(text("UPDATE validation_issues SET resolved=true, resolved_at=now(), resolved_by=:b "
                       "WHERE document_id=:d AND extraction_id IS NULL AND NOT resolved"), {"b": by, "d": doc_id})
    still = s.execute(text("SELECT count(*) FROM extractions WHERE document_id=:d AND needs_review"), {"d": doc_id}).scalar_one()
    no_open_doc_errors = eids is None or not s.execute(text(
        "SELECT count(*) FROM validation_issues WHERE document_id=:d AND extraction_id IS NULL AND severity='error' AND NOT resolved"),
        {"d": doc_id}).scalar_one()
    status = "needs_review" if (still or not no_open_doc_errors) else "completed"
    s.execute(text("UPDATE documents SET status=:st WHERE id=:d"), {"st": status, "d": doc_id})
    return {"approved": ids, "status": status, "remaining": still}


@app.post("/documents/{doc_id}/extractions/{eid}/approve")
def approve_extraction(doc_id: uuid.UUID, eid: int, body: Approval | None = None):
    with session() as s:
        return _approve(s, str(doc_id), [eid], body.approved_by if body else None)


@app.post("/documents/{doc_id}/approve")
def approve_document(doc_id: uuid.UUID, body: Approval | None = None):
    with session() as s:
        return _approve(s, str(doc_id), None, body.approved_by if body else None)


# -------------------------------------------------------------- reprocess
@app.post("/documents/{doc_id}/reprocess", status_code=202)
def reprocess(doc_id: uuid.UUID):
    with session() as s:
        d = _get_doc(s, str(doc_id))
        if d["status"] in ("queued", "processing"):
            raise HTTPException(409, "document is already being processed")
        s.execute(text("UPDATE documents SET status='queued' WHERE id=:i"), {"i": str(doc_id)})
    process_document.delay(str(doc_id))
    return {"id": str(doc_id), "status": "queued"}


class BatchIds(BaseModel):
    ids: list[uuid.UUID]


@app.post("/documents/reprocess-batch", status_code=202)
def reprocess_batch(body: BatchIds):
    """Re-run the selected documents; ones already queued/processing are skipped."""
    if not body.ids or len(body.ids) > 200:
        raise HTTPException(422, "send between 1 and 200 ids")
    with session() as s:
        ids = [str(r[0]) for r in s.execute(
            text("UPDATE documents SET status='queued' WHERE id::text = ANY(:ids) AND status NOT IN ('queued','processing') RETURNING id"),
            {"ids": [str(i) for i in body.ids]})]
    for i in ids:
        process_document.delay(i)
    return {"requeued": ids, "skipped": len(body.ids) - len(ids)}


def _delete_documents(ids: list[str]) -> tuple[list[str], int]:
    """Delete documents (DB rows cascade) and their stored files. Queued/processing ones are skipped:
    a worker may be reading the file right now."""
    root = Path(settings.upload_dir).resolve()
    with session() as s:
        gone = rows(s, "DELETE FROM documents WHERE id::text = ANY(:ids) AND status NOT IN ('queued','processing') "
                       "RETURNING id::text AS id, storage_path", ids=ids)
    for g in gone:
        try:
            f = Path(g["storage_path"]).resolve()
            if root in f.parents:                  # never unlink anything outside the upload folder
                f.unlink(missing_ok=True)
        except OSError:
            log.warning("could not remove stored file for %s", g["id"])
    return [g["id"] for g in gone], len(ids) - len(gone)


@app.post("/documents/delete-batch")
def delete_batch(body: BatchIds):
    if not body.ids or len(body.ids) > 200:
        raise HTTPException(422, "send between 1 and 200 ids")
    deleted, skipped = _delete_documents([str(i) for i in body.ids])
    return {"deleted": deleted, "skipped": skipped}


@app.delete("/documents/{doc_id}")
def delete_document(doc_id: uuid.UUID):
    deleted, _ = _delete_documents([str(doc_id)])
    if not deleted:
        with session() as s:
            _get_doc(s, str(doc_id))               # 404 if it does not exist
        raise HTTPException(409, "document is being processed; try again when it has finished")
    return {"deleted": deleted}


@app.post("/documents/reprocess-failed", status_code=202)
def reprocess_failed():
    with session() as s:
        ids = [str(r[0]) for r in s.execute(text("UPDATE documents SET status='queued' WHERE status='failed' RETURNING id"))]
    for i in ids:
        process_document.delay(i)
    return {"requeued": ids}


# ------------------------------------------------------------------ search
@app.get("/search")
def search(q: str = Query(..., min_length=1, max_length=300), mode: str = Query("hybrid", pattern="^(keyword|semantic|hybrid)$"),
           supplier: str | None = None, status: str | None = None, currency: str | None = None,
           min_total: float | None = None, max_total: float | None = None, limit: int = Query(20, le=100)):
    """keyword = Postgres full-text + invoice fields; semantic = vector similarity; hybrid = reciprocal-rank fusion."""
    filt, p = ["1=1"], {"q": q, "l": limit * 3}
    if status:
        filt.append("d.status=:status"); p["status"] = status
    ex_filt = []
    if supplier:
        ex_filt.append("e.supplier_name ILIKE :sup"); p["sup"] = f"%{supplier}%"
    if currency:
        ex_filt.append("e.currency=:cur"); p["cur"] = currency.upper()
    if min_total is not None:
        ex_filt.append("e.total>=:mn"); p["mn"] = min_total
    if max_total is not None:
        ex_filt.append("e.total<=:mx"); p["mx"] = max_total
    if ex_filt:
        filt.append("EXISTS (SELECT 1 FROM extractions e WHERE e.document_id=d.id AND " + " AND ".join(ex_filt) + ")")
    where = " AND ".join(filt)

    kw, sem = [], []
    words = re.findall(r"[^\W_]+", q)[:8]
    prefix_q = " & ".join(f"{w}:*" if len(w) >= 3 else w for w in words)      # "brak" finds "brake"
    qc = "".join(words).lower()                                               # "star tech" ~ "startech"
    p["qc"] = qc
    COMPACT = "regexp_replace(lower({c}), '[^[:alnum:]]+', '', 'g')"
    with session() as s:
        if mode in ("keyword", "hybrid"):
            # tier 1: whole words (websearch syntax: "quoted phrase", -exclude, or)
            kw = rows(s, f"""
                SELECT d.id, d.filename, d.status,
                       max(ts_rank(t.tsv, websearch_to_tsquery('simple', :q))) AS score,
                       max(ts_headline('simple', t.text, websearch_to_tsquery('simple', :q),
                                       'MaxFragments=1,MaxWords=25,MinWords=8,StartSel=<b>,StopSel=</b>')) AS snippet,
                       'keyword' AS how
                FROM documents d JOIN document_text t ON t.document_id=d.id
                WHERE {where} AND t.tsv @@ websearch_to_tsquery('simple', :q)
                GROUP BY d.id ORDER BY score DESC LIMIT :l""", **p)
            seen = {str(k["id"]) for k in kw}

            def add(found):
                for r in found:
                    if str(r["id"]) not in seen:
                        seen.add(str(r["id"])); kw.append(r)

            # tier 2: the query inside an invoice number / supplier / customer / file name
            add(rows(s, f"""
                SELECT d.id, d.filename, d.status, 0.5 AS score,
                       concat_ws(' · ', 'Invoice ' || e.invoice_number, 'Supplier: ' || e.supplier_name,
                                 'Customer: ' || (e.data->>'customer_name')) AS snippet, 'name' AS how
                FROM documents d JOIN extractions e ON e.document_id=d.id
                WHERE {where} AND (e.invoice_number ILIKE :like OR e.supplier_name ILIKE :like OR (e.data->>'customer_name') ILIKE :like)
                LIMIT :l""", like=f"%{q}%", **p))
            # tier 3: word beginnings in the text ("brak" -> brake)
            if prefix_q:
                add(rows(s, f"""
                    SELECT d.id, d.filename, d.status,
                           0.5 * max(ts_rank(t.tsv, to_tsquery('simple', :pq))) AS score,
                           max(ts_headline('simple', t.text, to_tsquery('simple', :pq),
                                           'MaxFragments=1,MaxWords=25,MinWords=8,StartSel=<b>,StopSel=</b>')) AS snippet,
                           'prefix' AS how
                    FROM documents d JOIN document_text t ON t.document_id=d.id
                    WHERE {where} AND t.tsv @@ to_tsquery('simple', :pq)
                    GROUP BY d.id ORDER BY score DESC LIMIT :l""", pq=prefix_q, **p))
            # tier 4: typos and spacing in names ("Zylkar", "startech") by trigram similarity
            if len(qc) >= 4:
                # names only: invoice numbers share prefixes ("INV-…"), so fuzzy matching them finds unrelated invoices
                sim = " , ".join([f"word_similarity(:q, {c})" for c in ("e.supplier_name", "(e.data->>'customer_name')")] +
                                 [f"word_similarity(:qc, {COMPACT.format(c=c)})" for c in ("e.supplier_name", "(e.data->>'customer_name')")])
                add(rows(s, f"""
                    SELECT d.id, d.filename, d.status, max(greatest({sim})) * 0.4 AS score,
                           max(CASE WHEN greatest(word_similarity(:q, e.supplier_name), word_similarity(:qc, {COMPACT.format(c="e.supplier_name")}))
                                         >= greatest(word_similarity(:q, e.data->>'customer_name'), word_similarity(:qc, {COMPACT.format(c="(e.data->>'customer_name')")}), 0)
                                    THEN 'Supplier: <b>' || e.supplier_name || '</b>'
                                    ELSE 'Customer: <b>' || (e.data->>'customer_name') || '</b>' END) AS snippet, 'similar' AS how
                    FROM documents d JOIN extractions e ON e.document_id=d.id
                    WHERE {where} AND greatest({sim}) >= :fz
                    GROUP BY d.id ORDER BY score DESC LIMIT :l""", fz=FUZZY_MIN, **p))
        # An invoice number or an amount is looked up exactly; similar-meaning noise after the exact hit only confuses.
        identifier = " " not in q.strip() and any(ch.isdigit() for ch in q)
        if mode == "semantic" or (mode == "hybrid" and not identifier):
            vec = embeddings.embed([q])
            if vec:
                sem = rows(s, f"""
                    SELECT d.id, d.filename, d.status, 1 - min(t.embedding <=> CAST(:v AS vector)) AS score,
                           left((array_agg(t.text ORDER BY t.embedding <=> CAST(:v AS vector)))[1], 200) AS snippet,
                           'semantic' AS how
                    FROM documents d JOIN document_text t ON t.document_id=d.id
                    WHERE {where} AND t.embedding IS NOT NULL
                    GROUP BY d.id ORDER BY score DESC LIMIT :l""", v=embeddings.to_pg(vec[0]), **p)
                # BGE-M3 gives every query a high baseline (nonsense scores ~0.35-0.48, real concept matches 0.52+),
                # so without a floor a nonsense query "finds" documents. Measured on 26 queries / 70 documents.
                if sem and sem[0]["score"] < settings.semantic_min_score:
                    sem = []
                else:
                    sem = [r for r in sem if r["score"] >= sem[0]["score"] - 0.2] if sem else []
            elif mode == "semantic":
                raise HTTPException(503, "semantic search unavailable (embedding model not loaded)")
    fused: dict[str, dict] = {}
    for lst, name in ((kw, "keyword"), (sem, "semantic")):
        for rank, r in enumerate(lst):
            e = fused.setdefault(str(r["id"]), {**r, "id": str(r["id"]), "rrf": 0.0, "matched_by": []})
            e["rrf"] += 1 / (60 + rank)
            e["matched_by"].append(r["how"])
    out = sorted(fused.values(), key=lambda x: x["rrf"], reverse=True)[:limit]
    if out:
        with session() as s:
            info = {r["document_id"]: r for r in rows(s, """
                SELECT DISTINCT ON (e.document_id) e.document_id::text AS document_id, e.supplier_name AS supplier,
                       e.invoice_number, e.total AS amount, e.currency,
                       (SELECT count(*) FROM extractions x WHERE x.document_id=e.document_id) AS invoice_count
                FROM extractions e WHERE e.document_id::text = ANY(:ids) ORDER BY e.document_id, e.invoice_index""",
                ids=[o["id"] for o in out])}
        for o in out:
            o.pop("how", None)
            o.update({k: v for k, v in info.get(o["id"], {}).items() if k != "document_id"})
    return jsonable({"query": q, "mode": mode, "count": len(out), "results": out})


# ------------------------------------------------------- cross-verification
class VerifyRequest(BaseModel):
    group_a: list[uuid.UUID] = Field(..., min_length=1, max_length=500)
    group_b: list[uuid.UUID] = Field(..., min_length=1, max_length=500)


_VERIFY_SQL = """SELECT e.id AS extraction_id, e.data, d.id AS document_id, d.filename, d.file_type, d.status, d.sha256
                 FROM extractions e JOIN documents d ON d.id = e.document_id
                 WHERE {where} ORDER BY d.uploaded_at, e.invoice_index"""


def _verify_load(s, where: str, once_per_file: bool = False, **p):
    found = rows(s, _VERIFY_SQL.format(where=where), **p)
    if once_per_file:           # the same file uploaded twice is one source, not two (oldest upload is kept)
        first = {}
        for r in found:
            first.setdefault(r["sha256"], r["document_id"])
        found = [r for r in found if first[r["sha256"]] == r["document_id"]]
    refs = [{"document_id": str(r["document_id"]), "extraction_id": r["extraction_id"], "filename": r["filename"],
             "file_type": r["file_type"], "status": r["status"], "sha256": r["sha256"]} for r in found]
    return [Invoice(**r["data"]) for r in found], refs


def _verify_result(table, **compared):
    for r in table:                                   # the hash is only needed for grouping, not in the answer
        for side in ("a", "b"):
            if r.get(side):
                r[side] = {k: v for k, v in r[side].items() if k != "sha256"}
    return jsonable({"compared": compared, "consistent": bool(table) and all(r["status"] in ("match", "number_reused") for r in table),
                     "summary": summarize(table), "rows": table})


@app.post("/verify")
def verify(req: VerifyRequest):
    """Cross-verify two chosen sets of documents (PDF vs PDF, or PDF vs Excel/CSV), matched by invoice number.

    Uses the current extraction data, so reviewer corrections are included.
    """
    if set(req.group_a) & set(req.group_b):
        raise HTTPException(422, "a document cannot be on both sides")
    ids = [str(i) for i in req.group_a + req.group_b]
    with session() as s:
        known = {str(r["id"]) for r in rows(s, "SELECT id FROM documents WHERE id = ANY(CAST(:ids AS uuid[]))", ids=ids)}
        missing = [i for i in ids if i not in known]
        if missing:
            raise HTTPException(404, f"documents not found: {missing[:5]}")
        a, ra = _verify_load(s, "d.id = ANY(CAST(:ids AS uuid[]))", once_per_file=True,
                              ids=[str(i) for i in req.group_a])
        b, rb = _verify_load(s, "d.id = ANY(CAST(:ids AS uuid[]))", once_per_file=True,
                              ids=[str(i) for i in req.group_b])
    return _verify_result(compare_invoices(a, b, ra, rb), a=len(a), b=len(b))


@app.get("/verify/auto")
def verify_auto():
    """Check everything: every invoice number found in more than one different file (e.g. a PDF and an Excel row)
    is compared across those files. Re-uploads of the identical file are compared only once."""
    with session() as s:
        invs, refs = _verify_load(s, "d.status IN ('completed', 'needs_review')")
    table = auto_groups(list(zip(invs, refs)))
    return _verify_result(table, invoices=len(invs), documents=len({r["document_id"] for r in refs}),
                          files=len({r["sha256"] for r in refs}),
                          shared_numbers=len({invoice_key(r["invoice_number"]) for r in table}))
