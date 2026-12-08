-- Tender compliance demo schema.
-- One Postgres database holds the system of record, the vector index (pgvector),
-- the keyword index (tsvector), and the document graph (nodes are rows, edges are rows).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS tenders (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A document is identified by (doc_number, revision), not by file name.
CREATE TABLE IF NOT EXISTS documents (
    id          BIGSERIAL PRIMARY KEY,
    tender_id   BIGINT NOT NULL REFERENCES tenders(id) ON DELETE CASCADE,
    role        TEXT NOT NULL CHECK (role IN ('spec', 'offer', 'reference')),
    doc_number  TEXT NOT NULL,
    revision    TEXT NOT NULL DEFAULT '0',
    issue_date  DATE,
    filename    TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    page_count  INT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tender_id, doc_number, revision)
);
-- Supplier name for offers, used by the bid comparison. Added later, so existing databases
-- pick it up on startup.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS vendor TEXT;

-- Chunks are structural (one clause or block), and every chunk keeps its page and box
-- so any answer built from it can cite the exact place in the source.
CREATE TABLE IF NOT EXISTS chunks (
    id          BIGSERIAL PRIMARY KEY,
    document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page        INT NOT NULL,
    bbox        JSONB NOT NULL,            -- {"x0":..,"top":..,"x1":..,"bottom":..} in PDF points
    clause_ref  TEXT,                      -- e.g. "4.2.1" when detected
    text        TEXT NOT NULL,
    embedding   vector(1024),
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);
CREATE INDEX IF NOT EXISTS chunks_tsv_idx ON chunks USING GIN (tsv);
CREATE INDEX IF NOT EXISTS chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_doc_idx ON chunks (document_id);

-- The graph: typed edges between nodes. Node types: document, chunk, requirement.
-- dst_key holds the cited identifier when the target is not (yet) in the corpus,
-- which is how "ghost specs" show up: a REFERENCES edge with dst_id NULL.
CREATE TABLE IF NOT EXISTS edges (
    id          BIGSERIAL PRIMARY KEY,
    tender_id   BIGINT NOT NULL REFERENCES tenders(id) ON DELETE CASCADE,
    src_type    TEXT NOT NULL,
    src_id      BIGINT NOT NULL,
    rel         TEXT NOT NULL,             -- SUPERSEDES, REFERENCES, PART_OF, ANSWERED_BY
    dst_type    TEXT NOT NULL,
    dst_id      BIGINT,
    dst_key     TEXT,
    props       JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS edges_src_idx ON edges (src_type, src_id, rel);
CREATE INDEX IF NOT EXISTS edges_dst_idx ON edges (dst_type, dst_id, rel);

-- The "requirement spine": the spec parsed once into typed requirements.
CREATE TABLE IF NOT EXISTS requirements (
    id              BIGSERIAL PRIMARY KEY,
    tender_id       BIGINT NOT NULL REFERENCES tenders(id) ON DELETE CASCADE,
    document_id     BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id        BIGINT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    clause_ref      TEXT,
    text            TEXT NOT NULL,
    parameter       TEXT,
    required_value  TEXT,
    unit            TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS runs (
    id          BIGSERIAL PRIMARY KEY,
    tender_id   BIGINT NOT NULL REFERENCES tenders(id) ON DELETE CASCADE,
    model       TEXT NOT NULL,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS verdicts (
    id                  BIGSERIAL PRIMARY KEY,
    run_id              BIGINT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    requirement_id      BIGINT NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
    offer_document_id   BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    status              TEXT NOT NULL CHECK (status IN ('compliant', 'partial', 'non_compliant', 'unresolved')),
    offered_value       TEXT,
    rationale           TEXT NOT NULL,
    citation_chunk_id   BIGINT REFERENCES chunks(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Every human correction is kept as data. It is also exported as an eval case.
CREATE TABLE IF NOT EXISTS corrections (
    id                BIGSERIAL PRIMARY KEY,
    verdict_id        BIGINT NOT NULL REFERENCES verdicts(id) ON DELETE CASCADE,
    corrected_status  TEXT NOT NULL CHECK (corrected_status IN ('compliant', 'partial', 'non_compliant', 'unresolved')),
    note              TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Model responses keyed by a hash of (model, effort, prompt, output schema). Identical inputs
-- return the stored answer instead of calling Bedrock again. LLM_CACHE=false turns it off.
CREATE TABLE IF NOT EXISTS llm_cache (
    key         TEXT PRIMARY KEY,
    model       TEXT NOT NULL,
    output      JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
