SET search_path TO accesslens, pg_catalog, public;

-- Citation identity is derived from the exact version and passage. The same
-- citation may therefore be referenced by more than one prepared sample.
-- Keep lookups indexed without forcing each sample to mint a different ID.
ALTER TABLE prepared_sample_citations
    DROP CONSTRAINT IF EXISTS prepared_sample_citations_citation_id_key;

CREATE INDEX IF NOT EXISTS prepared_sample_citations_citation_id_idx
    ON prepared_sample_citations(citation_id);
