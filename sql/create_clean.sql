CREATE TABLE IF NOT EXISTS clean.towers (
    tower_id integer PRIMARY KEY,
    city text NOT NULL CHECK (btrim(city) <> ''),
    run_id uuid NOT NULL REFERENCES public.pipeline_runs (run_id)
);

CREATE TABLE IF NOT EXISTS clean.network_kpi (
    tower_id integer NOT NULL REFERENCES clean.towers (tower_id),
    measured_at timestamptz NOT NULL,
    users_connected integer NOT NULL CHECK (users_connected >= 0),
    -- Сравнение с Infinity также исключает NaN в PostgreSQL.
    download_speed double precision NOT NULL
        CHECK (download_speed >= 0 AND download_speed < 'Infinity'::double precision),
    upload_speed double precision NOT NULL
        CHECK (upload_speed >= 0 AND upload_speed < 'Infinity'::double precision),
    latency double precision NOT NULL
        CHECK (latency >= 0 AND latency < 'Infinity'::double precision),
    weather text NOT NULL CHECK (btrim(weather) <> ''),
    congestion smallint NOT NULL CHECK (congestion IN (0, 1)),
    source_record_ref text NOT NULL CHECK (btrim(source_record_ref) <> ''),
    run_id uuid NOT NULL REFERENCES public.pipeline_runs (run_id),
    PRIMARY KEY (tower_id, measured_at)
);

CREATE TABLE IF NOT EXISTS clean.weather_hourly (
    observed_at timestamptz PRIMARY KEY,
    temperature_2m double precision
        CHECK (temperature_2m > '-Infinity'::double precision
               AND temperature_2m < 'Infinity'::double precision),
    relative_humidity_2m double precision CHECK (relative_humidity_2m BETWEEN 0 AND 100),
    precipitation double precision
        CHECK (precipitation >= 0 AND precipitation < 'Infinity'::double precision),
    rain double precision CHECK (rain >= 0 AND rain < 'Infinity'::double precision),
    snowfall double precision CHECK (snowfall >= 0 AND snowfall < 'Infinity'::double precision),
    wind_speed_10m double precision
        CHECK (wind_speed_10m >= 0 AND wind_speed_10m < 'Infinity'::double precision),
    weather_code smallint,
    source_record_ref text NOT NULL CHECK (btrim(source_record_ref) <> ''),
    run_id uuid NOT NULL REFERENCES public.pipeline_runs (run_id)
);

CREATE TABLE IF NOT EXISTS clean.calendar_daily (
    calendar_date date PRIMARY KEY,
    is_workday boolean NOT NULL,
    is_shortened boolean NOT NULL,
    is_transferred_day_off boolean NOT NULL,
    source_record_ref text NOT NULL CHECK (btrim(source_record_ref) <> ''),
    run_id uuid NOT NULL REFERENCES public.pipeline_runs (run_id)
);

CREATE TABLE IF NOT EXISTS clean.news (
    news_id text PRIMARY KEY CHECK (btrim(news_id) <> ''),
    published_at timestamptz NOT NULL,
    category text,
    title text NOT NULL CHECK (btrim(title) <> ''),
    source_url text NOT NULL UNIQUE CHECK (btrim(source_url) <> ''),
    source_record_ref text NOT NULL CHECK (btrim(source_record_ref) <> ''),
    run_id uuid NOT NULL REFERENCES public.pipeline_runs (run_id)
);

COMMENT ON COLUMN clean.network_kpi.download_speed IS 'ЕИ: Мбит/с';
COMMENT ON COLUMN clean.network_kpi.upload_speed IS 'ЕИ: Мбит/с';
COMMENT ON COLUMN clean.network_kpi.latency IS 'ЕИ: мс';
COMMENT ON COLUMN clean.network_kpi.source_record_ref IS 'Например raw.network_kpi:123; контекст снимка задает run_id';
COMMENT ON COLUMN clean.weather_hourly.weather_code IS 'Допустимые коды источника проверяет модуль User2';
