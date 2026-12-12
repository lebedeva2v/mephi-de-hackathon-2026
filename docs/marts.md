# Аналитические витрины

## 1. Назначение модуля

Модуль `scripts/build_marts.py` заполняет витрины из таблиц CLEAN.
Таблицы витрин создаются файлом `sql/create_marts.sql`.

Точка входа модуля:

```python
run(conn, run_id, date_from, date_to, dq_results)
```

Модуль использует переданное подключение и `run_id`, не управляет транзакциями
и не очищает таблицы. Очистку и публикацию выполняет оркестратор.

## 2. Витрины

Все время в витринах московское. Погода, календарь и новости общие для всех вышек,
так как все вышки находятся в Москве.

### 2.1. mart.tower_hour_kpi

Витрина по вышкам с разбивкой по часам. Одна строка — одна вышка за один час.
Ключ: `(tower_id, hour_start)`.

| Поле | Источник | Описание |
|---|---|---|
| tower_id | clean.network_kpi | Вышка |
| hour_start | clean.network_kpi | Начало часа |
| report_date, hour_of_day | clean.network_kpi | Дата и час для группировки |
| users_connected, download_speed, upload_speed, latency, congestion | clean.network_kpi | KPI сети |
| network_weather | clean.network_kpi | Погода из исходного датасета |
| temperature_2m, precipitation, snowfall, wind_speed_10m, weather_code | clean.weather_hourly | Погода Open-Meteo за этот час |
| is_workday | clean.calendar_daily | Рабочий день |
| news_count | clean.news | Новостей за этот час |
| run_id | оркестратор | Запуск, которым собрана строка |

Данные сети уже почасовые, поэтому строки не агрегируются: к каждому измерению
присоединяются погода, календарь и новости.

### 2.2. mart.city_day_factors

Витрина по городу с агрегацией за день. Одна строка — город за один день.
Ключ: `(city, report_date)`.

| Поле | Расчет |
|---|---|
| is_workday, is_shortened | Из производственного календаря |
| is_full_day | Есть измерения за все 24 часа |
| measurements_count, towers_count | Число измерений и вышек за день |
| avg_users_connected, max_users_connected | Среднее и максимум подключенных пользователей |
| avg_download_speed, avg_upload_speed, avg_latency | Средние KPI сети |
| congestion_share | Доля измерений с перегрузкой |
| avg_temperature, min_temperature, max_temperature | Температура за день |
| total_precipitation, total_snowfall | Сумма осадков и снега за день |
| max_wind_speed | Максимальная скорость ветра |
| news_count, incidents_news_count | Все новости и новости категории incidents |

Средние считаются по исходным почасовым измерениям, а не по уже усредненным значениям.
Погода и новости сначала агрегируются за день отдельно, затем соединяются с сетью по дате.

31 января в исходных данных есть только один час, поэтому для него `is_full_day = false`.
Для суточного анализа используются полные дни.

## 3. Обновление

Витрины пересобираются полностью при каждом запуске `--mode full`:
оркестратор очищает их вместе с CLEAN, модуль заполняет заново.
Повторный запуск не создает дублей. При ошибке остается результат прошлого успешного запуска.

Параметры `--date-from` и `--date-to` задают период витрин.
Запуск на части января заменяет витрины данными только за этот период.

## 4. Проверки

Результаты добавляются в `dq_results` и сохраняются в `public.dq_check_results`
с `source_name = NULL`.

| Проверка | Что проверяет | Блокирующая |
|---|---|---|
| mart_tower_hour_row_count | Строк в почасовой витрине столько же, сколько измерений в CLEAN | Да |
| mart_tower_hour_weather_joined | Для каждого часа найдена погода | Нет |
| mart_city_day_measurements_match | Сумма измерений в дневной витрине равна числу строк почасовой | Да |
| mart_city_day_news_match | Все новости периода учтены в дневной витрине | Нет |
| mart_city_day_coverage | В дневной витрине есть каждый день периода | Нет |

При обработке исходного снимка все 5 проверок пройдены.
Значения витрин дополнительно сверены с расчетом в pandas по исходным файлам.

## 5. Примеры запросов

Примеры запросов к витринам собраны в `sql/mart_queries.sql`.

| № | Запрос | Витрина |
|---|---|---|
| 1 | KPI по каждой вышке за период | mart.tower_hour_kpi |
| 2 | Нагрузка и задержка по часам суток | mart.tower_hour_kpi |
| 3 | Сравнение KPI сети в рабочие и выходные дни | mart.city_day_factors |
| 4 | KPI при разной погоде из датасета | mart.tower_hour_kpi |
| 5 | Самые снежные дни и KPI сети в эти дни | mart.city_day_factors |

Запуск в контейнере:

```powershell
docker cp sql/mart_queries.sql telecom-postgres:/tmp/mart_queries.sql
docker exec -it telecom-postgres psql -U telecom -d telecom -f /tmp/mart_queries.sql
```