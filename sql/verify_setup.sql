WITH expected(schema_name, table_name) AS (
    VALUES ('raw', 'network_kpi'), ('raw', 'weather'), ('raw', 'calendar'), ('raw', 'news'),
           ('clean', 'towers'), ('clean', 'network_kpi'), ('clean', 'weather_hourly'),
           ('clean', 'calendar_daily'), ('clean', 'news'), ('quarantine', 'rejected_records'),
           ('mart', 'tower_hour_kpi'), ('mart', 'city_day_factors'),
           ('public', 'pipeline_runs'), ('public', 'dq_check_results')
)
SELECT e.schema_name, e.table_name, t.table_name IS NOT NULL AS is_present
FROM expected e
LEFT JOIN information_schema.tables t
    ON t.table_schema = e.schema_name AND t.table_name = e.table_name
ORDER BY e.schema_name, e.table_name;

SELECT table_name, column_name, data_type, is_identity, identity_generation
FROM information_schema.columns
WHERE table_schema = 'raw' AND column_name = 'raw_id'
ORDER BY table_name;

-- Для исходного снимка: 3605 / 744 / 12 / 1114
SELECT 'network_kpi' AS source_name, count(*) AS rows_count FROM raw.network_kpi
UNION ALL SELECT 'weather', count(*) FROM raw.weather
UNION ALL SELECT 'calendar', count(*) FROM raw.calendar
UNION ALL SELECT 'news', count(*) FROM raw.news;

-- Витрины после --mode full: 3605 / 31
SELECT 'tower_hour_kpi' AS mart_name, count(*) AS rows_count FROM mart.tower_hour_kpi
UNION ALL SELECT 'city_day_factors', count(*) FROM mart.city_day_factors;

-- Режим хранится в manifest. success при mode=raw означает успех только загрузки RAW.
SELECT run_id, input_manifest ->> 'mode' AS mode, started_at, finished_at,
       status, date_from, date_to, error_message
FROM public.pipeline_runs
ORDER BY started_at DESC LIMIT 10;

SELECT run_id, source_name, check_name, status, is_blocking,
       rows_checked, violations_count, checked_at
FROM public.dq_check_results
ORDER BY check_result_id DESC LIMIT 30;
