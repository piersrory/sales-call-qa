-- The RAG kit's table: one row per section of a domain pack's reference documents
-- (for life_sales, one clause of one version of a market's policy wording).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS document_sections (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    pack           text NOT NULL,
    scope          text NOT NULL,                   -- what the document applies to, e.g. a market
    document       text NOT NULL,
    version        int  NOT NULL,
    effective_from date NOT NULL,
    effective_to   date,                            -- the day the next version starts; NULL = still in force
    number         text NOT NULL,
    title          text NOT NULL,
    body           text NOT NULL,
    context        text NOT NULL,                   -- a sentence placing the section in its document
    embedding      vector(1536) NOT NULL,           -- the meaning of context + section, for semantic search
    keywords       tsvector GENERATED ALWAYS AS     -- the words in it, for keyword search
                   (to_tsvector('english', context || ' ' || title || ' ' || body)) STORED,
    UNIQUE (pack, scope, version, number)
);

CREATE INDEX IF NOT EXISTS document_sections_keywords ON document_sections USING gin (keywords);
-- For scale: at a few hundred rows Postgres reads them all, which is exact and fast enough
CREATE INDEX IF NOT EXISTS document_sections_embedding
    ON document_sections USING hnsw (embedding vector_cosine_ops);
