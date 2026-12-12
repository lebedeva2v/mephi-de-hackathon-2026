"""Построение витрин на основе CLEAN-слоя."""

import logging


# Витрина 1 по вышкам с разбивкой по часам
INSERT_TOWER_HOUR = """
INSERT INTO mart.tower_hour_kpi (
    tower_id, hour_start, report_date, hour_of_day, is_workday,
    users_connected, download_speed, upload_speed, latency, congestion, network_weather,
    temperature_2m, precipitation, snowfall, wind_speed_10m, weather_code,
    news_count, run_id
)
SELECT
    k.tower_id,
    k.measured_at,
    k.measured_at::date,
    extract(hour FROM k.measured_at),
    c.is_workday,
    k.users_connected,
    k.download_speed,
    k.upload_speed,
    k.latency,
    k.congestion,
    k.weather,
    w.temperature_2m,
    w.precipitation,
    w.snowfall,
    w.wind_speed_10m,
    w.weather_code,
    coalesce(n.news_count, 0),
    %(run_id)s
FROM clean.network_kpi k
LEFT JOIN clean.weather_hourly w ON w.observed_at = k.measured_at
LEFT JOIN clean.calendar_daily c ON c.calendar_date = k.measured_at::date
LEFT JOIN (
    SELECT date_trunc('hour', published_at) AS news_hour, count(*) AS news_count
    FROM clean.news
    GROUP BY date_trunc('hour', published_at)
) n ON n.news_hour = k.measured_at
WHERE k.measured_at >= %(date_from)s
  AND k.measured_at < %(date_to)s
"""

# Витрина 2 по городу с агрегацией за день
INSERT_CITY_DAY = """
INSERT INTO mart.city_day_factors (
    city, report_date, is_workday, is_shortened, is_full_day,
    measurements_count, towers_count, avg_users_connected, max_users_connected,
    avg_download_speed, avg_upload_speed, avg_latency, congestion_share,
    avg_temperature, min_temperature, max_temperature,
    total_precipitation, total_snowfall, max_wind_speed,
    news_count, incidents_news_count, run_id
)
WITH network_day AS (
    SELECT
        t.city,
        k.measured_at::date AS report_date,
        count(*) AS measurements_count,
        count(DISTINCT k.tower_id) AS towers_count,
        count(DISTINCT k.measured_at) AS hours_count,
        avg(k.users_connected) AS avg_users_connected,
        max(k.users_connected) AS max_users_connected,
        avg(k.download_speed::numeric) AS avg_download_speed,
        avg(k.upload_speed::numeric) AS avg_upload_speed,
        avg(k.latency::numeric) AS avg_latency,
        avg(k.congestion) AS congestion_share
    FROM clean.network_kpi k
    JOIN clean.towers t ON t.tower_id = k.tower_id
    WHERE k.measured_at >= %(date_from)s
      AND k.measured_at < %(date_to)s
    GROUP BY t.city, k.measured_at::date
),
weather_day AS (
    SELECT
        observed_at::date AS report_date,
        avg(temperature_2m::numeric) AS avg_temperature,
        min(temperature_2m) AS min_temperature,
        max(temperature_2m) AS max_temperature,
        sum(precipitation::numeric) AS total_precipitation,
        sum(snowfall::numeric) AS total_snowfall,
        max(wind_speed_10m) AS max_wind_speed
    FROM clean.weather_hourly
    GROUP BY observed_at::date
),
news_day AS (
    SELECT
        published_at::date AS report_date,
        count(*) AS news_count,
        count(*) FILTER (WHERE category = 'incidents') AS incidents_news_count
    FROM clean.news
    GROUP BY published_at::date
)
SELECT
    nd.city,
    nd.report_date,
    c.is_workday,
    c.is_shortened,
    nd.hours_count = 24,
    nd.measurements_count,
    nd.towers_count,
    nd.avg_users_connected,
    nd.max_users_connected,
    nd.avg_download_speed,
    nd.avg_upload_speed,
    nd.avg_latency,
    nd.congestion_share,
    wd.avg_temperature,
    wd.min_temperature,
    wd.max_temperature,
    wd.total_precipitation,
    wd.total_snowfall,
    wd.max_wind_speed,
    coalesce(ns.news_count, 0),
    coalesce(ns.incidents_news_count, 0),
    %(run_id)s
FROM network_day nd
LEFT JOIN weather_day wd ON wd.report_date = nd.report_date
LEFT JOIN news_day ns ON ns.report_date = nd.report_date
LEFT JOIN clean.calendar_daily c ON c.calendar_date = nd.report_date
"""


def count_rows(conn, query, params=None):
    """Число из запроса."""
    return conn.execute(query, params).fetchone()[0]


def add_check(dq_results, check_name, rows_checked, violations_count, is_blocking, details):
    """Добавление результата проверки в DQ."""
    dq_results.append({
        "source_name": None,  # у витрин нет источника
        "check_name": check_name,
        "rows_checked": rows_checked,
        "violations_count": violations_count,
        "status": "failed" if violations_count > 0 else "passed",
        "is_blocking": is_blocking,
        "details": details,
    })


def check_marts(conn, date_from, date_to, dq_results):
    """Проверки витрин."""
    period = {"date_from": date_from, "date_to": date_to}

    clean_rows = count_rows(
        conn,
        "SELECT count(*) FROM clean.network_kpi WHERE measured_at >= %(date_from)s AND measured_at < %(date_to)s",
        period,
    )
    hour_rows = count_rows(conn, "SELECT count(*) FROM mart.tower_hour_kpi")
    day_rows = count_rows(conn, "SELECT count(*) FROM mart.city_day_factors")

    # Строк столько же, сколько в CLEAN
    add_check(
        dq_results, "mart_tower_hour_row_count", clean_rows, abs(clean_rows - hour_rows), True,
        {"clean_rows": clean_rows, "mart_rows": hour_rows},
    )

    # Погода есть для каждого часа
    no_weather = count_rows(conn, "SELECT count(*) FROM mart.tower_hour_kpi WHERE temperature_2m IS NULL")
    add_check(
        dq_results, "mart_tower_hour_weather_joined", hour_rows, no_weather, False,
        {"rows_without_weather": no_weather},
    )

    # Дневная витрина сходится с почасовой
    day_measurements = count_rows(conn, "SELECT coalesce(sum(measurements_count), 0) FROM mart.city_day_factors")
    add_check(
        dq_results, "mart_city_day_measurements_match", hour_rows, abs(hour_rows - day_measurements), True,
        {"tower_hour_rows": hour_rows, "city_day_measurements": day_measurements},
    )

    # Учтены все новости
    clean_news = count_rows(
        conn,
        "SELECT count(*) FROM clean.news WHERE published_at >= %(date_from)s AND published_at < %(date_to)s",
        period,
    )
    mart_news = count_rows(conn, "SELECT coalesce(sum(news_count), 0) FROM mart.city_day_factors")
    add_check(
        dq_results, "mart_city_day_news_match", clean_news, abs(clean_news - mart_news), False,
        {"clean_news": clean_news, "mart_news": mart_news},
    )

    # Есть все дни периода
    expected_days = (date_to - date_from).days
    add_check(
        dq_results, "mart_city_day_coverage", expected_days, abs(expected_days - day_rows), False,
        {"expected_days": expected_days, "mart_days": day_rows},
    )


def run(conn, run_id, date_from, date_to, dq_results):
    """Заполнение и проверка витрин."""
    params = {"run_id": run_id, "date_from": date_from, "date_to": date_to}

    rows = conn.execute(INSERT_TOWER_HOUR, params).rowcount
    logging.info("stage=marts table=mart.tower_hour_kpi rows=%s", rows)

    rows = conn.execute(INSERT_CITY_DAY, params).rowcount
    logging.info("stage=marts table=mart.city_day_factors rows=%s", rows)

    check_marts(conn, date_from, date_to, dq_results)
