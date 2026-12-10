-- Хранение карантина текущей успешной публикации. История DQ остается отдельно.
CREATE TABLE IF NOT EXISTS quarantine.rejected_records (
    rejection_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES public.pipeline_runs (run_id),
    source_name text NOT NULL
        CHECK (source_name IN ('network_kpi', 'weather', 'calendar', 'news')),
    source_record_ref text NOT NULL CHECK (btrim(source_record_ref) <> ''),
    raw_record jsonb NOT NULL,
    error_codes text[] NOT NULL CHECK (cardinality(error_codes) > 0),
    error_details jsonb,
    detected_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (run_id, source_name, source_record_ref)
);
