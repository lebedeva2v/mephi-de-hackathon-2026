-- Витрина по показателям вышек с разбивкой по часам (KPI сети, погода, календарь, данные новостей)

CREATE TABLE IF NOT EXISTS mart.tower_hour_kpi (
    tower_id integer NOT NULL,
    hour_start timestamptz NOT NULL,
    report_date date NOT NULL,
    hour_of_day smallint NOT NULL CHECK (hour_of_day BETWEEN 0 AND 23),
    is_workday boolean,
    users_connected integer NOT NULL,
    download_speed double precision NOT NULL,
    upload_speed double precision NOT NULL,
    latency double precision NOT NULL,
    congestion smallint NOT NULL,
    network_weather text NOT NULL,
    temperature_2m double precision,
    precipitation double precision,
    snowfall double precision,
    wind_speed_10m double precision,
    weather_code smallint,
    news_count integer NOT NULL,
    run_id uuid NOT NULL REFERENCES public.pipeline_runs (run_id),
    PRIMARY KEY (tower_id, hour_start)
);

-- Витрина по городу с агрегацией за день (KPI сети, погода, календарь, данные новостей)
CREATE TABLE IF NOT EXISTS mart.city_day_factors (
    city text NOT NULL,
    report_date date NOT NULL,
    is_workday boolean,
    is_shortened boolean,
    is_full_day boolean NOT NULL,
    measurements_count integer NOT NULL,
    towers_count integer NOT NULL,
    avg_users_connected double precision NOT NULL,
    max_users_connected integer NOT NULL,
    avg_download_speed double precision NOT NULL,
    avg_upload_speed double precision NOT NULL,
    avg_latency double precision NOT NULL,
    congestion_share double precision NOT NULL CHECK (congestion_share BETWEEN 0 AND 1),
    avg_temperature double precision,
    min_temperature double precision,
    max_temperature double precision,
    total_precipitation double precision,
    total_snowfall double precision,
    max_wind_speed double precision,
    news_count integer NOT NULL,
    incidents_news_count integer NOT NULL,
    run_id uuid NOT NULL REFERENCES public.pipeline_runs (run_id),
    PRIMARY KEY (city, report_date)
);
COMMENT ON COLUMN mart.tower_hour_kpi.network_weather IS 'Погода из датасета';
COMMENT ON COLUMN mart.tower_hour_kpi.news_count IS 'Новостей за час';
COMMENT ON COLUMN mart.city_day_factors.is_full_day IS 'Есть все 24 часа';
COMMENT ON COLUMN mart.city_day_factors.congestion_share IS 'Доля часов с перегрузкой';
COMMENT ON COLUMN mart.city_day_factors.incidents_news_count IS 'Новости incidents';