# mephi-de-hackathon-2026

## Клонирование репозитория

```powershell
git clone https://github.com/lebedeva2v/mephi-de-hackathon-2026.git
cd mephi-de-hackathon-2026
```

## Настройка окружения

При разработке используется Python 3.14.4.

### Создание виртуального окружения

```powershell
python -m venv .venv
```

### Активация виртуального окружения

```powershell
.\.venv\Scripts\Activate.ps1
```

Если выполнение скриптов PowerShell запрещено, необходимо выполнить:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
```

Затем повторить активацию.

### Установка зависимостей

```powershell
python -m pip install -r requirements.txt
```

### Проверка зависимостей

```powershell
python -m pip check
```
## Настройка БД

Используется PostgreSQL 16. Каждый участник работает со своей локальной БД.

### Вариант 1. PostgreSQL через Docker

При запущенном Docker и свободном порте 5432 выполнить:

```powershell
docker run --name telecom-postgres -e POSTGRES_USER=telecom -e POSTGRES_PASSWORD=telecom -e POSTGRES_DB=telecom -p 127.0.0.1:5432:5432 -v telecom-postgres-data:/var/lib/postgresql/data -d postgres:16
```

Команда выполняется однократно.

Для повторного запуска существующего контейнера:

```powershell
docker start telecom-postgres
```

### Вариант 2. PostgreSQL без Docker

В установленном PostgreSQL создать базу `telecom` и пользователя с правами на создание схем и таблиц, используя параметры из `.env.example`.

### Настройка подключения

Создать файл `.env` на основе `.env.example` (если он еще не создан):

```powershell
Copy-Item .env.example .env
```
При необходимости изменить параметры подключения в `.env`.


## 1. Получение и загрузка данных

### Источники данных

| Источник | Формат | Записей в RAW |
|---|---|---:|
| [Исходный датасет](https://drive.google.com/file/d/1QKGV136Ukwb_ar7CZxSloWmPj_Tsc-6k/view) | CSV | 3605 |
| [Погода Москвы за январь 2025](https://open-meteo.com/en/docs/historical-weather-api) | JSON | 744 |
| [Производственный календарь на 2025 год](https://xmlcalendar.ru/data/ru/2025/calendar.json) | JSON | 12 |
| [Архив новостей МСК1.ру за январь 2025](https://msk1.ru/text/2025/01/) | JSON (парсинг HTML) | 1114 |

Исходные файлы хранятся в `data/raw`. Файл `news.json` не включен в репозиторий с учетом правил сайта.

### Получение внешних данных

```powershell
python scripts/get_external_data.py
```
Скрипт необходимо выполнить перед первой загрузкой данных в БД.

### Загрузка данных в PostgreSQL

```powershell
python scripts/load_raw.py
```

В RAW-слое все бизнес-поля имеют тип `text`, ограничения не устанавливаются, чтобы сохранить потенциально некорректные записи для последующей проверки качества. Технический идентификатор raw_id формируется автоматически при загрузке.

### Обновление RAW-слоя

Если RAW-таблицы уже были созданы в предыдущей версии схемы (без `raw_id`),
необходимо удалить их в локальной БД:

```sql
DROP TABLE IF EXISTS raw.network_kpi, raw.weather, raw.calendar, raw.news;
```
Затем повторно запустить загрузку данных:
```powershell
python scripts/load_raw.py
```
При первоначальном развертывании проекта этот шаг не требуется.

## 2. Слои хранения и оркестрация

Подготовлены схемы `clean`, `quarantine`, `mart`, таблицы CLEAN и карантина,
журналы запусков и DQ, общее подключение и последовательный оркестратор.
Очистка данных и заполнение витрин подключаются отдельными модулями.


### Проверка подключения и создание таблиц

Команды выполняются из корня репозитория в подготовленном виртуальном окружении:

```powershell
python scripts/db.py
python scripts/init_db.py
```

`init_db.py` можно запускать повторно: он создает недостающую структуру и не очищает данные.
Витрины создаются файлом `sql/create_marts.sql`.

### Проверка общего запуска на RAW

Для запуска требуются четыре файла в `data/raw`: `Telecom_Network_Data_Data_Engineer.csv`,
`weather.json`, `calendar.json`, `news.json`. Для первого получения внешних файлов используется
существующая команда `python scripts/get_external_data.py`.

```powershell
python scripts/run_pipeline.py --mode raw
```

Режим `raw` выполняет загрузку RAW. CLEAN, QUARANTINE и MART остаются без изменений.
Его статус `success` означает успешное завершение этого режима.
Режим записывается в `public.pipeline_runs.input_manifest`.

Два запуска на одинаковых файлах должны сохранять бизнес-содержимое и количество строк RAW без удвоения.
Идентификаторы `raw_id` могут изменяться; служебный журнал получает две разные записи `run_id`.

### Полный запуск

```powershell
python scripts/run_pipeline.py --mode full
```

Для него нужны `scripts/clean_data.py`, `scripts/build_marts.py` и `sql/create_marts.sql`.
Интерфейс функций описан в контракте данных. При отсутствии этих файлов полный режим
завершается ошибкой до загрузки RAW. По умолчанию выбран `full`.

Период анализа по умолчанию — `[2025-01-01, 2025-02-01)`. Можно передать подинтервал внутри января:

```powershell
python scripts/run_pipeline.py --mode full --date-from 2025-01-01 --date-to 2025-01-31
```

Параметры периода передаются обработчикам; загрузчик RAW читает полные исходные файлы.
Для хранения всех дней января используется значение по умолчанию `--date-to 2025-02-01`.
Для основного суточного анализа выбраны 1–30 января; неполное 31 января сохраняется в витрине.

Повторное скачивание внешних файлов запускается только по явному флагу:

```powershell
python scripts/run_pipeline.py --mode raw --refresh-sources
```

### Проверка результатов

В БД `telecom` выполнить `sql/verify_setup.sql`. В нем проверяются наличие таблиц, четыре `raw_id`,
количество строк RAW и журналы. Для исходного снимка ожидаются 3605 измерений, 744 погодных часа
и 12 месячных строк календаря. Число новостей сверяется с используемым файлом.

Один UUID связывает результаты одного запуска. Поля `source_record_ref` имеют формат
`raw.<таблица>:<raw_id>`, например `raw.network_kpi:123`.
Полная публикация CLEAN, QUARANTINE и MART выполняется одной транзакцией.
История запусков и DQ сохраняется отдельно. Карантин содержит текущую успешную публикацию.
Запуски на одной БД выполняются последовательно.

Логи записываются в `logs/<run_id>.log`. Каталог логов и `.env` не включаются в Git.


## Документация

- [Архитектура обработки данных](docs/architecture.md)
- [Договорённости между модулями](docs/data_contract.md)
