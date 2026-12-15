-- 002: make the supplier lookup index match the exact expression /answers
-- queries with: lower(btrim(supplier, <whitespace>)). 001 used plain btrim(),
-- which only strips spaces, so the planner could not use it.
DROP INDEX IF EXISTS documents_supplier_lookup;

CREATE INDEX documents_supplier_lookup
    ON documents (company_id, lower(btrim(supplier, E' \t\n\r\f\v')));
