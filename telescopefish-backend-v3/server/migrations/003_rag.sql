-- 003_rag.sql: 3 RAG business tables

CREATE TABLE rag_documents (
    id bigserial PRIMARY KEY,
    source text NOT NULL CHECK (source IN ('central', 'local', 'provider', 'facility', 'meal')),
    service_id text,
    place_id integer REFERENCES places(id),
    section text NOT NULL CHECK (section IN ('summary', 'target', 'criteria', 'benefit', 'apply', 'facility')),
    title text NOT NULL,
    content text NOT NULL,
    content_hash text NOT NULL,
    document_version text NOT NULL,
    source_url text,
    cache text NOT NULL CHECK (cache IN ('live', 'sample')),
    fetched_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (source, service_id) REFERENCES welfare_services(source, service_id),
    CONSTRAINT rag_documents_exactly_one_target CHECK (
        (service_id IS NOT NULL AND place_id IS NULL AND source IN ('central', 'local') AND section IN ('summary', 'target', 'criteria', 'benefit', 'apply'))
        OR (service_id IS NULL AND place_id IS NOT NULL AND source IN ('provider', 'facility', 'meal') AND section = 'facility')
    )
);
CREATE UNIQUE INDEX idx_rag_documents_service_hash ON rag_documents(source, service_id, section, content_hash) WHERE service_id IS NOT NULL;
CREATE UNIQUE INDEX idx_rag_documents_place_hash ON rag_documents(place_id, section, content_hash) WHERE place_id IS NOT NULL;
CREATE UNIQUE INDEX idx_rag_documents_active_service ON rag_documents(source, service_id, section) WHERE active AND service_id IS NOT NULL;
CREATE UNIQUE INDEX idx_rag_documents_active_place ON rag_documents(place_id, section) WHERE active AND place_id IS NOT NULL;

CREATE TABLE rag_chunks (
    id bigserial PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES rag_documents(id),
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    content text NOT NULL CHECK (btrim(content) <> ''),
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    tokens jsonb NOT NULL,
    token_count integer NOT NULL CHECK (token_count > 0),
    tokenizer_version text NOT NULL,
    chunker_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, ordinal)
);
CREATE INDEX idx_rag_chunks_document ON rag_chunks(document_id);

CREATE TABLE rag_retrievals (
    id bigserial PRIMARY KEY,
    agent_run_id integer NOT NULL REFERENCES agent_runs(id),
    query text NOT NULL,
    retriever_version text NOT NULL,
    corpus_hash text NOT NULL,
    hits jsonb NOT NULL,
    retrieved_at timestamptz NOT NULL
);
CREATE INDEX idx_rag_retrievals_agent_retrieved ON rag_retrievals(agent_run_id, retrieved_at);

DO $$
BEGIN
    EXECUTE format('CREATE TRIGGER set_updated_at BEFORE UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION touch_updated_at()', 'rag_documents');
END;
$$;
