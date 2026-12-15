-- 003: audit lookups. Support "show me every event we received for this
-- document" (operations note: helping a customer verify an answer) without a
-- sequential scan of the events table.
CREATE INDEX events_by_document
    ON events (company_id, document_id, revision);
