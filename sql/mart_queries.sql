-- Примеры запросов к витринам

-- 1. KPI по вышкам за весь период
SELECT
    tower_id,
    count(*) AS hours_count,
    round(avg(users_connected), 1) AS avg_users,
    round(avg(download_speed)::numeric, 2) AS avg_download,
    round(avg(upload_speed)::numeric, 2) AS avg_upload,
    round(avg(latency)::numeric, 2) AS avg_latency,
    sum(congestion) AS congestion_hours
FROM mart.tower_hour_kpi
GROUP BY tower_id
ORDER BY tower_id;

-- 2. Нагрузка и задержка по часам суток
SELECT
    hour_of_day,
    round(avg(users_connected), 1) AS avg_users,
    round(avg(latency)::numeric, 2) AS avg_latency,
    round(avg(congestion), 3) AS congestion_share
FROM mart.tower_hour_kpi
GROUP BY hour_of_day
ORDER BY hour_of_day;

-- 3. Сравнение KPI сети в рабочие и выходные дни (только полные дни)
SELECT
    is_workday,
    count(*) AS days_count,
    round(avg(avg_users_connected)::numeric, 1) AS avg_users,
    round(avg(avg_latency)::numeric, 2) AS avg_latency,
    round(avg(news_count), 1) AS avg_news
FROM mart.city_day_factors
WHERE is_full_day
GROUP BY is_workday;

-- 4. KPI при разной погоде из датасета
SELECT
    network_weather,
    count(*) AS hours_count,
    round(avg(download_speed)::numeric, 2) AS avg_download,
    round(avg(latency)::numeric, 2) AS avg_latency,
    round(avg(congestion), 3) AS congestion_share
FROM mart.tower_hour_kpi
GROUP BY network_weather
ORDER BY hours_count DESC;

-- 5. Самые снежные дни и KPI сети в эти дни
SELECT
    report_date,
    round(total_snowfall::numeric, 2) AS total_snowfall,
    round(avg_temperature::numeric, 1) AS avg_temperature,
    round(avg_latency::numeric, 2) AS avg_latency,
    round(congestion_share::numeric, 3) AS congestion_share,
    news_count
FROM mart.city_day_factors
WHERE is_full_day
ORDER BY total_snowfall DESC
LIMIT 5;
