CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE documents (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    filename      TEXT NOT NULL,
    mime_type     TEXT,
    file_type     TEXT,                      -- pdf | image | spreadsheet
    sha256        CHAR(64) NOT NULL,
    size_bytes    BIGINT NOT NULL,
    storage_path  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'queued',  -- queued|processing|completed|needs_review|failed
    page_count    INT,
    error         TEXT,
    attempts      INT NOT NULL DEFAULT 0,
    uploaded_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at  TIMESTAMPTZ
);
CREATE INDEX documents_sha256_idx ON documents (sha256);
CREATE INDEX documents_status_idx ON documents (status);

CREATE TABLE document_text (
    id             BIGSERIAL PRIMARY KEY,
    document_id    UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page           INT NOT NULL,             -- page number or sheet index
    label          TEXT,                     -- sheet name for spreadsheets
    text           TEXT NOT NULL,
    method         TEXT NOT NULL,            -- text_layer | ocr | spreadsheet
    ocr_confidence REAL,
    embedding      vector(1024),
    tsv            tsvector GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED
);
CREATE INDEX document_text_doc_idx ON document_text (document_id);
CREATE INDEX document_text_tsv_idx ON document_text USING gin (tsv);
CREATE INDEX document_text_emb_idx ON document_text USING hnsw (embedding vector_cosine_ops);

CREATE TABLE extractions (
    id            BIGSERIAL PRIMARY KEY,
    document_id   UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    invoice_index INT NOT NULL DEFAULT 0,    -- one document may hold several invoices
    data          JSONB NOT NULL,
    confidences   JSONB,
    model         TEXT,
    invoice_number TEXT,
    supplier_name  TEXT,
    total          NUMERIC(18,2),
    currency       TEXT,
    needs_review  BOOLEAN NOT NULL DEFAULT FALSE,
    approved_at   TIMESTAMPTZ,               -- set when a reviewer confirms the invoice
    approved_by   TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX extractions_doc_idx ON extractions (document_id);
CREATE INDEX extractions_dup_idx ON extractions (supplier_name, invoice_number);

CREATE TABLE line_items (
    id            BIGSERIAL PRIMARY KEY,
    extraction_id BIGINT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    description   TEXT,
    quantity      NUMERIC(18,4),
    unit_price    NUMERIC(18,4),
    amount        NUMERIC(18,2)
);

CREATE TABLE validation_issues (
    id          BIGSERIAL PRIMARY KEY,
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    extraction_id BIGINT REFERENCES extractions(id) ON DELETE CASCADE,
    rule        TEXT NOT NULL,
    severity    TEXT NOT NULL,               -- error | warning
    field       TEXT,
    message     TEXT NOT NULL,
    resolved    BOOLEAN NOT NULL DEFAULT FALSE,
    resolved_at TIMESTAMPTZ,
    resolved_by TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX validation_issues_doc_idx ON validation_issues (document_id);

CREATE TABLE corrections (
    id            BIGSERIAL PRIMARY KEY,
    extraction_id BIGINT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    field         TEXT NOT NULL,
    old_value     TEXT,
    new_value     TEXT,
    corrected_by  TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE processing_events (
    id          BIGSERIAL PRIMARY KEY,
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    stage       TEXT NOT NULL,
    status      TEXT NOT NULL,               -- started | ok | failed
    duration_ms INT,
    detail      TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX processing_events_doc_idx ON processing_events (document_id);

-- UI-editable settings (LLM override). Created on first use as well, so existing databases need no migration.
CREATE TABLE IF NOT EXISTS app_settings (
    key        text PRIMARY KEY,
    value      jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
