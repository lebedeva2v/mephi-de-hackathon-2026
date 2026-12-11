-- UUID приходит из оркестратора
CREATE TABLE IF NOT EXISTS public.pipeline_runs (
    run_id uuid PRIMARY KEY,
    started_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at timestamptz,
    status text NOT NULL CHECK (status IN ('running', 'success', 'failed')),
    date_from date NOT NULL,
    date_to date NOT NULL,
    code_version text,
    input_manifest jsonb,
    error_message text,
    CHECK (date_to > date_from)
);

CREATE TABLE IF NOT EXISTS public.dq_check_results (
    check_result_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES public.pipeline_runs (run_id),
    source_name text CHECK (source_name IN ('network_kpi', 'weather', 'calendar', 'news')),
    check_name text NOT NULL CHECK (btrim(check_name) <> ''),
    rows_checked bigint CHECK (rows_checked >= 0),
    violations_count bigint CHECK (violations_count >= 0),
    status text NOT NULL CHECK (status IN ('passed', 'failed', 'skipped')),
    is_blocking boolean NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    details jsonb
);

CREATE INDEX IF NOT EXISTS dq_check_results_run_id_idx
    ON public.dq_check_results (run_id);

COMMENT ON COLUMN public.pipeline_runs.date_to IS 'Правая граница периода, не включительно';
COMMENT ON COLUMN public.pipeline_runs.input_manifest IS
    'Режим запуска, файлы и SHA-256, количества строк, параметры и полнота источников';
