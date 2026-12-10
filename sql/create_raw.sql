CREATE SCHEMA IF NOT EXISTS raw;
CREATE TABLE IF NOT EXISTS raw.network_kpi(
raw_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
timestamp text,
tower_id text,
users_connected text,
download_speed text,
upload_speed text,
latency text,
weather text,
congestion text);

CREATE TABLE IF NOT EXISTS raw.weather(
raw_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
time text,
temperature_2m text,
relative_humidity_2m text,
precipitation text,
rain text,
snowfall text,
wind_speed_10m text,
weather_code text);

CREATE TABLE IF NOT EXISTS raw.calendar(
raw_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
year text,
month text,
days text);

CREATE TABLE IF NOT EXISTS raw.news(
raw_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
news_id text,
category text,
title text,
publication_datetime text,
source_url text);