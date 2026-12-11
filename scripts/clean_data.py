"""Контроль качества, очистка и типизация данных RAW-слоя."""

import calendar
import logging
import math
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


MOSCOW_TZ = ZoneInfo("Europe/Moscow")

SOURCE_DATE_FROM = date(2025, 1, 1)
SOURCE_DATE_TO = date(2025, 2, 1)

NETWORK_LAST_HOUR = datetime(
    2025, 1, 31, 0, 0, tzinfo=MOSCOW_TZ
)

VALID_NETWORK_WEATHER = {"Clear", "Rain", "Snow", "Storm"}

VALID_WEATHER_CODES = {
    0, 1, 2, 3,
    45, 48,
    51, 53, 55, 56, 57,
    61, 63, 65, 66, 67,
    71, 73, 75, 77,
    80, 81, 82, 85, 86,
    95, 96, 97, 99,
}

WEATHER_FIELDS = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "rain",
    "snowfall",
    "wind_speed_10m",
    "weather_code",
)

MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}

RAW_COLUMNS = {
    "network_kpi": (
        "timestamp",
        "tower_id",
        "users_connected",
        "download_speed",
        "upload_speed",
        "latency",
        "weather",
        "congestion",
    ),
    "weather": (
        "time",
        "temperature_2m",
        "relative_humidity_2m",
        "precipitation",
        "rain",
        "snowfall",
        "wind_speed_10m",
        "weather_code",
    ),
    "calendar": (
        "year",
        "month",
        "days",
    ),
    "news": (
        "news_id",
        "category",
        "title",
        "publication_datetime",
        "source_url",
    ),
}


def add_dq_result(
    dq_results,
    check_name,
    source_name=None,
    rows_checked=None,
    violations_count=None,
    is_blocking=False,
    details=None,
    skipped=False,
):
    """Добавление результата проверки в общий список DQ."""

    if skipped:
        status = "skipped"
    elif violations_count:
        status = "failed"
    else:
        status = "passed"

    dq_results.append({
        "source_name": source_name,
        "check_name": check_name,
        "rows_checked": rows_checked,
        "violations_count": violations_count,
        "status": status,
        "is_blocking": is_blocking,
        "checked_at": datetime.now(MOSCOW_TZ),
        "details": details,
    })

    logging.info(
        "stage=dq source=%s check=%s status=%s violations=%s",
        source_name,
        check_name,
        status,
        violations_count,
    )


def is_missing(value):
    """Проверка отсутствующих и пустых значений."""
    return value is None or (
        isinstance(value, str) and not value.strip()
    )


def add_error(errors, code, field, value, message):
    """Регистрация нарушения на уровне исходной записи."""
    errors.append({
        "code": code,
        "field": field,
        "value": value,
        "message": message,
    })


def source_record_ref(source_name, raw_id):
    """Формирование ссылки на исходную RAW-запись."""
    return f"raw.{source_name}:{raw_id}"


def read_raw(conn, source_name):
    """Чтение исходных записей в порядке технических ID."""
    query = sql.SQL(
        "SELECT * FROM {} ORDER BY raw_id"
    ).format(sql.Identifier("raw", source_name))

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(query)
        return cur.fetchall()


def reject_record(conn, run_id, source_name, row, errors):
    """Сохранение исходной записи и причин отклонения."""

    error_codes = list(dict.fromkeys(
        error["code"] for error in errors
    ))

    conn.execute(
        """
        INSERT INTO quarantine.rejected_records (
            run_id,
            source_name,
            source_record_ref,
            raw_record,
            error_codes,
            error_details
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            source_name,
            source_record_ref(source_name, row["raw_id"]),
            Jsonb(row),
            error_codes,
            Jsonb(errors),
        ),
    )


def check_schema(conn, dq_results):
    """Проверка состава и типов столбцов RAW-таблиц."""

    schema_valid = True

    for source_name, columns in RAW_COLUMNS.items():
        expected = {"raw_id": "bigint"}
        expected.update({column: "text" for column in columns})

        rows = conn.execute(
            """
            SELECT column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = 'raw'
              AND table_name = %s
            """,
            (source_name,),
        ).fetchall()

        actual = dict(rows)

        missing = sorted(expected.keys() - actual.keys())
        unexpected = sorted(actual.keys() - expected.keys())

        wrong_types = {
            column: {
                "expected": expected[column],
                "actual": actual[column],
            }
            for column in expected.keys() & actual.keys()
            if expected[column] != actual[column]
        }

        violations = (
            len(missing)
            + len(unexpected)
            + len(wrong_types)
        )

        add_dq_result(
            dq_results,
            check_name="schema_validation",
            source_name=source_name,
            rows_checked=None,
            violations_count=violations,
            is_blocking=True,
            details={
                "expected_columns": len(expected),
                "actual_columns": len(actual),
                "missing_columns": missing,
                "unexpected_columns": unexpected,
                "wrong_types": wrong_types,
                "violation_unit": "column",
            },
        )

        if violations:
            schema_valid = False

    return schema_valid


def parse_text(value, field, errors, required=True):
    """Нормализация текстового значения."""

    if is_missing(value):
        if required:
            add_error(
                errors,
                "MISSING_REQUIRED_FIELD",
                field,
                value,
                "Отсутствует обязательное значение",
            )
        return None

    return value.strip()


def parse_integer(
    value,
    field,
    errors,
    required=True,
    min_value=None,
    max_value=None,
):
    """Преобразование и проверка целого числа."""

    text = parse_text(value, field, errors, required)

    if text is None:
        return None

    if not re.fullmatch(r"[+-]?[0-9]+", text):
        add_error(
            errors,
            "INVALID_TYPE",
            field,
            value,
            "Ожидается целое число",
        )
        return None

    try:
        number = int(text)
    except ValueError:
        add_error(
            errors,
            "INVALID_TYPE",
            field,
            value,
            "Не удалось преобразовать в целое число",
        )
        return None

    if (
        (min_value is not None and number < min_value)
        or (max_value is not None and number > max_value)
    ):
        add_error(
            errors,
            "OUT_OF_RANGE",
            field,
            value,
            "Целое число вне допустимого диапазона",
        )
        return None

    return number


def parse_float(
    value,
    field,
    errors,
    required=True,
    min_value=None,
    max_value=None,
):
    """Преобразование и проверка вещественного числа."""

    text = parse_text(value, field, errors, required)

    if text is None:
        return None

    try:
        number = float(text)
    except (ValueError, OverflowError):
        add_error(
            errors,
            "INVALID_TYPE",
            field,
            value,
            "Ожидается вещественное число",
        )
        return None

    if not math.isfinite(number):
        add_error(
            errors,
            "NON_FINITE_VALUE",
            field,
            value,
            "NaN и бесконечность недопустимы",
        )
        return None

    if (
        (min_value is not None and number < min_value)
        or (max_value is not None and number > max_value)
    ):
        add_error(
            errors,
            "OUT_OF_RANGE",
            field,
            value,
            "Число вне допустимого диапазона",
        )
        return None

    return number


def parse_hourly_datetime(value, field, errors, date_format):
    """Преобразование и проверка почасовой временной метки."""

    text = parse_text(value, field, errors)

    if text is None:
        return None

    try:
        result = datetime.strptime(text, date_format)
    except ValueError:
        add_error(
            errors,
            "INVALID_FORMAT",
            field,
            value,
            "Некорректный формат временной метки",
        )
        return None

    if result.minute or result.second or result.microsecond:
        add_error(
            errors,
            "INVALID_TIME_GRANULARITY",
            field,
            value,
            "Ожидается измерение с точностью до часа",
        )
        return None

    return result.replace(tzinfo=MOSCOW_TZ)


def parse_news_datetime(value, errors):
    """Преобразование русскоязычной даты публикации."""

    field = "publication_datetime"
    text = parse_text(value, field, errors)

    if text is None:
        return None

    match = re.fullmatch(
        r"([0-9]{1,2}) ([а-я]+), ([0-9]{4}), "
        r"([0-9]{2}):([0-9]{2})",
        text.lower(),
    )

    if match is None:
        add_error(
            errors,
            "INVALID_FORMAT",
            field,
            value,
            "Некорректный формат даты публикации",
        )
        return None

    day, month_name, year, hour, minute = match.groups()
    month = MONTHS.get(month_name)

    if month is None:
        add_error(
            errors,
            "INVALID_FORMAT",
            field,
            value,
            "Неизвестное название месяца",
        )
        return None

    try:
        return datetime(
            int(year),
            month,
            int(day),
            int(hour),
            int(minute),
            tzinfo=MOSCOW_TZ,
        )
    except ValueError:
        add_error(
            errors,
            "INVALID_FORMAT",
            field,
            value,
            "Несуществующая дата или время публикации",
        )
        return None


def check_source_period(
    value,
    field,
    raw_value,
    errors,
    last_hour=None,
):
    """Проверка соответствия ожидаемому периоду источника."""

    if value is None:
        return

    if (
        not SOURCE_DATE_FROM <= value.date() < SOURCE_DATE_TO
        or (last_hour is not None and value > last_hour)
    ):
        add_error(
            errors,
            "OUTSIDE_SOURCE_PERIOD",
            field,
            raw_value,
            "Временная метка вне ожидаемого периода источника",
        )


def in_analysis_period(value, date_from, date_to):
    """Проверка принадлежности выбранному периоду анализа."""
    return date_from <= value.date() < date_to


def check_duplicates(records, key_fields):
    """Выявление повторяющихся и конфликтующих записей."""

    groups = defaultdict(list)

    for record in records:
        if record["errors"]:
            continue

        key = tuple(
            record["data"][field]
            for field in key_fields
        )

        groups[key].append(record)

    for key, group in groups.items():
        if len(group) < 2:
            continue

        first_data = group[0]["data"]

        identical = all(
            record["data"] == first_data
            for record in group
        )

        if identical:
            for record in group[1:]:
                add_error(
                    record["errors"],
                    "DUPLICATE_RECORD",
                    ", ".join(key_fields),
                    str(key),
                    "Повторяющаяся запись",
                )
        else:
            for record in group:
                add_error(
                    record["errors"],
                    "CONFLICTING_DUPLICATE",
                    ", ".join(key_fields),
                    str(key),
                    "Разные значения при одинаковом бизнес-ключе",
                )


def validate_network_record(row):
    """Проверка и типизация записи сетевых KPI."""

    errors = []

    measured_at = parse_hourly_datetime(
        row["timestamp"],
        "timestamp",
        errors,
        "%Y-%m-%d %H:%M:%S",
    )

    check_source_period(
        measured_at,
        "timestamp",
        row["timestamp"],
        errors,
        last_hour=NETWORK_LAST_HOUR,
    )

    tower_id = parse_integer(
        row["tower_id"],
        "tower_id",
        errors,
        min_value=1,
        max_value=2147483647,
    )

    users_connected = parse_integer(
        row["users_connected"],
        "users_connected",
        errors,
        min_value=0,
        max_value=2147483647,
    )

    download_speed = parse_float(
        row["download_speed"],
        "download_speed",
        errors,
        min_value=0,
    )

    upload_speed = parse_float(
        row["upload_speed"],
        "upload_speed",
        errors,
        min_value=0,
    )

    latency = parse_float(
        row["latency"],
        "latency",
        errors,
        min_value=0,
    )

    weather = parse_text(
        row["weather"], "weather", errors
    )

    if weather is not None and weather not in VALID_NETWORK_WEATHER:
        add_error(
            errors,
            "INVALID_CATEGORY",
            "weather",
            row["weather"],
            "Неизвестная погодная категория",
        )

    congestion = parse_integer(
        row["congestion"],
        "congestion",
        errors,
        min_value=0,
        max_value=1,
    )

    return {
        "raw": row,
        "data": {
            "tower_id": tower_id,
            "measured_at": measured_at,
            "users_connected": users_connected,
            "download_speed": download_speed,
            "upload_speed": upload_speed,
            "latency": latency,
            "weather": weather,
            "congestion": congestion,
        },
        "errors": errors,
    }


def report_record_checks(
    records, source_name, dq_results, checks
):
    """Формирование результатов проверок исходных записей."""

    for check_name, error_codes in checks.items():
        violations = [
            record
            for record in records
            if any(
                error["code"] in error_codes
                for error in record["errors"]
            )
        ]

        field_counts = defaultdict(int)

        for record in violations:
            fields = {
                error["field"]
                for error in record["errors"]
                if error["code"] in error_codes
            }

            for field in fields:
                field_counts[field] += 1

        add_dq_result(
            dq_results,
            check_name=check_name,
            source_name=source_name,
            rows_checked=len(records),
            violations_count=len(violations),
            is_blocking=False,
            details={
                "error_codes": sorted(error_codes),
                "violations_by_field": dict(field_counts),
                "violation_unit": "record",
            },
            skipped=not records,
        )


def check_network_coverage(
    records, date_from, date_to, dq_results
):
    """Проверка полноты почасовых сетевых измерений."""

    tower_ids = {
        record["data"]["tower_id"]
        for record in records
        if not record["errors"]
    }

    actual = {
        (
            record["data"]["tower_id"],
            record["data"]["measured_at"],
        )
        for record in records
        if not record["errors"]
        and in_analysis_period(
            record["data"]["measured_at"],
            date_from,
            date_to,
        )
    }

    start = datetime.combine(
        date_from, datetime.min.time(), tzinfo=MOSCOW_TZ
    )

    end = datetime.combine(
        date_to, datetime.min.time(), tzinfo=MOSCOW_TZ
    )

    expected_hours = []
    current = start

    while current < end and current <= NETWORK_LAST_HOUR:
        expected_hours.append(current)
        current += timedelta(hours=1)

    missing_by_tower = {}

    for tower_id in sorted(tower_ids):
        missing_hours = [
            hour.isoformat()
            for hour in expected_hours
            if (tower_id, hour) not in actual
        ]

        if missing_hours:
            missing_by_tower[str(tower_id)] = missing_hours

    expected_count = len(tower_ids) * len(expected_hours)
    missing_count = sum(
        len(hours) for hours in missing_by_tower.values()
    )

    add_dq_result(
        dq_results,
        check_name="temporal_completeness",
        source_name="network_kpi",
        rows_checked=expected_count,
        violations_count=missing_count,
        is_blocking=False,
        details={
            "expected_measurements": expected_count,
            "actual_measurements": len(actual),
            "missing_by_tower": missing_by_tower,
            "expected_towers": sorted(tower_ids),
            "source_last_hour": NETWORK_LAST_HOUR.isoformat(),
            "violation_unit": "measurement",
        },
        skipped=not tower_ids or not expected_hours,
    )


def clean_network_kpi(
    conn, run_id, date_from, date_to, dq_results
):
    """Очистка сетевых KPI и формирование реестра вышек."""

    source_name = "network_kpi"

    rows = read_raw(conn, source_name)

    records = [
        validate_network_record(row)
        for row in rows
    ]

    check_duplicates(
        records, ("tower_id", "measured_at")
    )

    report_record_checks(
        records,
        source_name,
        dq_results,
        {
            "required_fields": {
                "MISSING_REQUIRED_FIELD",
            },
            "type_and_format_validation": {
                "INVALID_TYPE",
                "INVALID_FORMAT",
            },
            "numeric_range_validation": {
                "OUT_OF_RANGE",
                "NON_FINITE_VALUE",
            },
            "category_validation": {
                "INVALID_CATEGORY",
            },
            "business_key_uniqueness": {
                "DUPLICATE_RECORD",
                "CONFLICTING_DUPLICATE",
            },
            "time_granularity": {
                "INVALID_TIME_GRANULARITY",
            },
            "source_period": {
                "OUTSIDE_SOURCE_PERIOD",
            },
        },
    )

    check_network_coverage(
        records, date_from, date_to, dq_results
    )

    valid_records = []
    rejected_count = 0
    outside_analysis_count = 0

    for record in records:
        if record["errors"]:
            reject_record(
                conn,
                run_id,
                source_name,
                record["raw"],
                record["errors"],
            )
            rejected_count += 1

        elif in_analysis_period(
            record["data"]["measured_at"],
            date_from,
            date_to,
        ):
            valid_records.append(record)

        else:
            outside_analysis_count += 1

    tower_ids = sorted({
        record["data"]["tower_id"]
        for record in valid_records
    })

    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO clean.towers (
                tower_id, city, run_id
            )
            VALUES (%s, %s, %s)
            """,
            [
                (tower_id, "Москва", run_id)
                for tower_id in tower_ids
            ],
        )

        cur.executemany(
            """
            INSERT INTO clean.network_kpi (
                tower_id,
                measured_at,
                users_connected,
                download_speed,
                upload_speed,
                latency,
                weather,
                congestion,
                source_record_ref,
                run_id
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s
            )
            """,
            [
                (
                    record["data"]["tower_id"],
                    record["data"]["measured_at"],
                    record["data"]["users_connected"],
                    record["data"]["download_speed"],
                    record["data"]["upload_speed"],
                    record["data"]["latency"],
                    record["data"]["weather"],
                    record["data"]["congestion"],
                    source_record_ref(
                        source_name,
                        record["raw"]["raw_id"],
                    ),
                    run_id,
                )
                for record in valid_records
            ],
        )

    add_dq_result(
        dq_results,
        check_name="valid_data_availability",
        source_name=source_name,
        rows_checked=len(records),
        violations_count=0 if valid_records else 1,
        is_blocking=True,
        details={
            "valid_records": len(valid_records),
            "violation_unit": "check",
        },
    )

    logging.info(
        "stage=clean source=%s raw=%s clean=%s "
        "rejected=%s outside_analysis=%s towers=%s",
        source_name,
        len(records),
        len(valid_records),
        rejected_count,
        outside_analysis_count,
        len(tower_ids),
    )


def validate_weather_record(row):
    """Проверка и типизация записи погодных данных."""

    errors = []

    observed_at = parse_hourly_datetime(
        row["time"],
        "time",
        errors,
        "%Y-%m-%dT%H:%M",
    )

    check_source_period(
        observed_at,
        "time",
        row["time"],
        errors,
    )

    temperature = parse_float(
        row["temperature_2m"],
        "temperature_2m",
        errors,
        required=False,
    )

    humidity = parse_float(
        row["relative_humidity_2m"],
        "relative_humidity_2m",
        errors,
        required=False,
        min_value=0,
        max_value=100,
    )

    precipitation = parse_float(
        row["precipitation"],
        "precipitation",
        errors,
        required=False,
        min_value=0,
    )

    rain = parse_float(
        row["rain"],
        "rain",
        errors,
        required=False,
        min_value=0,
    )

    snowfall = parse_float(
        row["snowfall"],
        "snowfall",
        errors,
        required=False,
        min_value=0,
    )

    wind_speed = parse_float(
        row["wind_speed_10m"],
        "wind_speed_10m",
        errors,
        required=False,
        min_value=0,
    )

    weather_code = parse_integer(
        row["weather_code"],
        "weather_code",
        errors,
        required=False,
    )

    if (
        weather_code is not None
        and weather_code not in VALID_WEATHER_CODES
    ):
        add_error(
            errors,
            "INVALID_CATEGORY",
            "weather_code",
            row["weather_code"],
            "Недопустимый погодный код Open-Meteo",
        )

    return {
        "raw": row,
        "data": {
            "observed_at": observed_at,
            "temperature_2m": temperature,
            "relative_humidity_2m": humidity,
            "precipitation": precipitation,
            "rain": rain,
            "snowfall": snowfall,
            "wind_speed_10m": wind_speed,
            "weather_code": weather_code,
        },
        "errors": errors,
    }


def check_weather_fields(records, dq_results):
    """Проверка полноты необязательных погодных полей."""

    missing_by_field = {
        field: 0 for field in WEATHER_FIELDS
    }

    affected_records = 0

    for record in records:
        missing_fields = [
            field
            for field in WEATHER_FIELDS
            if is_missing(record["raw"][field])
        ]

        if missing_fields:
            affected_records += 1

            for field in missing_fields:
                missing_by_field[field] += 1

    add_dq_result(
        dq_results,
        check_name="weather_fields_completeness",
        source_name="weather",
        rows_checked=len(records),
        violations_count=affected_records,
        is_blocking=False,
        details={
            "missing_by_field": missing_by_field,
            "missing_values": sum(missing_by_field.values()),
            "violation_unit": "record",
        },
        skipped=not records,
    )


def check_weather_coverage(
    records, date_from, date_to, dq_results
):
    """Проверка полноты почасовых погодных наблюдений."""

    actual = {
        record["data"]["observed_at"]
        for record in records
        if not record["errors"]
        and in_analysis_period(
            record["data"]["observed_at"],
            date_from,
            date_to,
        )
    }

    start = datetime.combine(
        date_from, datetime.min.time(), tzinfo=MOSCOW_TZ
    )

    end = datetime.combine(
        date_to, datetime.min.time(), tzinfo=MOSCOW_TZ
    )

    expected_hours = []
    current = start

    while current < end:
        expected_hours.append(current)
        current += timedelta(hours=1)

    missing_hours = [
        hour.isoformat()
        for hour in expected_hours
        if hour not in actual
    ]

    add_dq_result(
        dq_results,
        check_name="temporal_completeness",
        source_name="weather",
        rows_checked=len(expected_hours),
        violations_count=len(missing_hours),
        is_blocking=False,
        details={
            "expected_hours": len(expected_hours),
            "actual_hours": len(actual),
            "missing_hours": missing_hours,
            "violation_unit": "hour",
        },
        skipped=not expected_hours,
    )


def clean_weather(
    conn, run_id, date_from, date_to, dq_results
):
    """Очистка и загрузка почасовых погодных данных."""

    source_name = "weather"

    rows = read_raw(conn, source_name)

    records = [
        validate_weather_record(row)
        for row in rows
    ]

    check_duplicates(records, ("observed_at",))

    report_record_checks(
        records,
        source_name,
        dq_results,
        {
            "required_fields": {
                "MISSING_REQUIRED_FIELD",
            },
            "type_and_format_validation": {
                "INVALID_TYPE",
                "INVALID_FORMAT",
            },
            "numeric_range_validation": {
                "OUT_OF_RANGE",
                "NON_FINITE_VALUE",
            },
            "category_validation": {
                "INVALID_CATEGORY",
            },
            "business_key_uniqueness": {
                "DUPLICATE_RECORD",
                "CONFLICTING_DUPLICATE",
            },
            "time_granularity": {
                "INVALID_TIME_GRANULARITY",
            },
            "source_period": {
                "OUTSIDE_SOURCE_PERIOD",
            },
        },
    )

    check_weather_fields(records, dq_results)

    check_weather_coverage(
        records, date_from, date_to, dq_results
    )

    valid_records = []
    rejected_count = 0
    outside_analysis_count = 0

    for record in records:
        if record["errors"]:
            reject_record(
                conn,
                run_id,
                source_name,
                record["raw"],
                record["errors"],
            )
            rejected_count += 1

        elif in_analysis_period(
            record["data"]["observed_at"],
            date_from,
            date_to,
        ):
            valid_records.append(record)

        else:
            outside_analysis_count += 1

    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO clean.weather_hourly (
                observed_at,
                temperature_2m,
                relative_humidity_2m,
                precipitation,
                rain,
                snowfall,
                wind_speed_10m,
                weather_code,
                source_record_ref,
                run_id
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s
            )
            """,
            [
                (
                    record["data"]["observed_at"],
                    record["data"]["temperature_2m"],
                    record["data"]["relative_humidity_2m"],
                    record["data"]["precipitation"],
                    record["data"]["rain"],
                    record["data"]["snowfall"],
                    record["data"]["wind_speed_10m"],
                    record["data"]["weather_code"],
                    source_record_ref(
                        source_name,
                        record["raw"]["raw_id"],
                    ),
                    run_id,
                )
                for record in valid_records
            ],
        )

    add_dq_result(
        dq_results,
        check_name="valid_data_availability",
        source_name=source_name,
        rows_checked=len(records),
        violations_count=0 if valid_records else 1,
        is_blocking=False,
        details={
            "valid_records": len(valid_records),
            "violation_unit": "check",
        },
    )

    logging.info(
        "stage=clean source=%s raw=%s clean=%s "
        "rejected=%s outside_analysis=%s",
        source_name,
        len(records),
        len(valid_records),
        rejected_count,
        outside_analysis_count,
    )


def validate_calendar_record(row):
    """Проверка месячной записи производственного календаря."""

    errors = []

    year = parse_integer(
        row["year"],
        "year",
        errors,
        min_value=SOURCE_DATE_FROM.year,
        max_value=SOURCE_DATE_FROM.year,
    )

    month = parse_integer(
        row["month"],
        "month",
        errors,
        min_value=1,
        max_value=12,
    )

    days = parse_text(
        row["days"], "days", errors
    )

    marked_days = {}

    if days is not None:
        for token in days.split(","):
            token = token.strip()

            match = re.fullmatch(
                r"([0-9]{1,2})([*+]?)", token
            )

            if match is None:
                add_error(
                    errors,
                    "INVALID_FORMAT",
                    "days",
                    token,
                    "Некорректный формат обозначения дня",
                )
                continue

            day = int(match.group(1))
            marker = match.group(2)

            max_day = (
                calendar.monthrange(year, month)[1]
                if year is not None and month is not None
                else 31
            )

            if not 1 <= day <= max_day:
                add_error(
                    errors,
                    "OUT_OF_RANGE",
                    "days",
                    token,
                    "День отсутствует в указанном месяце",
                )
                continue

            if day in marked_days:
                add_error(
                    errors,
                    "INCONSISTENT_FIELDS",
                    "days",
                    token,
                    "Повторяющийся день внутри месяца",
                )
                continue

            marked_days[day] = marker

    return {
        "raw": row,
        "data": {
            "year": year,
            "month": month,
            "marked_days": marked_days,
        },
        "errors": errors,
    }


def expand_calendar_month(data):
    """Преобразование месячной записи в ежедневный календарь."""

    year = data["year"]
    month = data["month"]
    marked_days = data["marked_days"]

    days_count = calendar.monthrange(year, month)[1]

    daily_records = []

    for day in range(1, days_count + 1):
        marker = marked_days.get(day)

        daily_records.append({
            "calendar_date": date(year, month, day),
            "is_workday": marker is None or marker == "*",
            "is_shortened": marker == "*",
            "is_transferred_day_off": marker == "+",
        })

    return daily_records


def check_calendar_coverage(records, dq_results):
    """Проверка наличия всех месяцев производственного календаря."""

    expected_months = set(range(1, 13))

    actual_months = {
        record["data"]["month"]
        for record in records
        if not record["errors"]
    }

    missing_months = sorted(
        expected_months - actual_months
    )

    add_dq_result(
        dq_results,
        check_name="temporal_completeness",
        source_name="calendar",
        rows_checked=len(expected_months),
        violations_count=len(missing_months),
        is_blocking=False,
        details={
            "expected_months": len(expected_months),
            "actual_months": len(actual_months),
            "missing_months": missing_months,
            "violation_unit": "month",
        },
    )


def clean_calendar(
    conn, run_id, date_from, date_to, dq_results
):
    """Очистка и преобразование производственного календаря."""

    source_name = "calendar"

    rows = read_raw(conn, source_name)

    records = [
        validate_calendar_record(row)
        for row in rows
    ]

    check_duplicates(records, ("year", "month"))

    report_record_checks(
        records,
        source_name,
        dq_results,
        {
            "required_fields": {
                "MISSING_REQUIRED_FIELD",
            },
            "type_and_format_validation": {
                "INVALID_TYPE",
                "INVALID_FORMAT",
            },
            "calendar_range_validation": {
                "OUT_OF_RANGE",
            },
            "business_key_uniqueness": {
                "DUPLICATE_RECORD",
                "CONFLICTING_DUPLICATE",
            },
            "field_consistency": {
                "INCONSISTENT_FIELDS",
            },
        },
    )

    check_calendar_coverage(records, dq_results)

    daily_rows = []
    rejected_count = 0
    valid_months = 0
    expected_days = 0

    # Календарный справочник формируется за весь год.
    for record in records:
        if record["errors"]:
            reject_record(
                conn,
                run_id,
                source_name,
                record["raw"],
                record["errors"],
            )
            rejected_count += 1
            continue

        valid_months += 1

        data = record["data"]

        expected_days += calendar.monthrange(
            data["year"], data["month"]
        )[1]

        ref = source_record_ref(
            source_name,
            record["raw"]["raw_id"],
        )

        for day in expand_calendar_month(data):
            daily_rows.append((
                day["calendar_date"],
                day["is_workday"],
                day["is_shortened"],
                day["is_transferred_day_off"],
                ref,
                run_id,
            ))

    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO clean.calendar_daily (
                calendar_date,
                is_workday,
                is_shortened,
                is_transferred_day_off,
                source_record_ref,
                run_id
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            daily_rows,
        )

    actual_days, unique_days = conn.execute(
        """
        SELECT
            COUNT(*),
            COUNT(DISTINCT calendar_date)
        FROM clean.calendar_daily
        WHERE run_id = %s
        """,
        (run_id,),
    ).fetchone()

    transformation_valid = (
        actual_days == expected_days
        and actual_days == unique_days
    )

    add_dq_result(
        dq_results,
        check_name="calendar_transformation_integrity",
        source_name=source_name,
        rows_checked=actual_days,
        violations_count=0 if transformation_valid else 1,
        is_blocking=True,
        details={
            "valid_months": valid_months,
            "expected_days": expected_days,
            "actual_days": actual_days,
            "unique_days": unique_days,
            "violation_unit": "check",
        },
    )

    add_dq_result(
        dq_results,
        check_name="valid_data_availability",
        source_name=source_name,
        rows_checked=len(records),
        violations_count=0 if daily_rows else 1,
        is_blocking=False,
        details={
            "valid_months": valid_months,
            "calendar_days": len(daily_rows),
            "violation_unit": "check",
        },
    )

    logging.info(
        "stage=clean source=%s raw=%s valid_months=%s "
        "clean=%s rejected=%s",
        source_name,
        len(records),
        valid_months,
        len(daily_rows),
        rejected_count,
    )


def validate_news_record(row):
    """Проверка и типизация записи новостных данных."""

    errors = []

    news_id = parse_text(
        row["news_id"], "news_id", errors
    )

    category = parse_text(
        row["category"],
        "category",
        errors,
        required=False,
    )

    title = parse_text(
        row["title"], "title", errors
    )

    published_at = parse_news_datetime(
        row["publication_datetime"], errors
    )

    check_source_period(
        published_at,
        "publication_datetime",
        row["publication_datetime"],
        errors,
    )

    source_url = parse_text(
        row["source_url"], "source_url", errors
    )

    if source_url is not None:
        try:
            parsed_url = urlparse(source_url)

            url_valid = (
                parsed_url.scheme in {"http", "https"}
                and bool(parsed_url.hostname)
                and not any(
                    char.isspace() for char in source_url
                )
            )
        except ValueError:
            url_valid = False

        if not url_valid:
            add_error(
                errors,
                "INVALID_FORMAT",
                "source_url",
                row["source_url"],
                "Некорректный формат URL",
            )

    return {
        "raw": row,
        "data": {
            "news_id": news_id,
            "published_at": published_at,
            "category": category,
            "title": title,
            "source_url": source_url,
        },
        "errors": errors,
    }


def check_news_consistency(records, dq_results):
    """Проверка соответствия идентификаторов и дат публикаций URL."""

    checked_count = 0
    affected_records = 0
    inconsistent_ids = 0
    inconsistent_dates = 0
    unrecognized_urls = 0

    for record in records:
        if record["errors"]:
            continue

        data = record["data"]

        path = urlparse(data["source_url"]).path

        match = re.fullmatch(
            r"/text/[^/]+/([0-9]{4})/([0-9]{2})/"
            r"([0-9]{2})/([^/]+)/?",
            path,
        )

        if match is None:
            unrecognized_urls += 1
            continue

        checked_count += 1

        year, month, day, url_news_id = match.groups()

        url_date = f"{year}-{month}-{day}"

        id_mismatch = url_news_id != data["news_id"]

        date_mismatch = (
            url_date
            != data["published_at"].date().isoformat()
        )

        if id_mismatch:
            inconsistent_ids += 1

        if date_mismatch:
            inconsistent_dates += 1

        if id_mismatch or date_mismatch:
            affected_records += 1

    add_dq_result(
        dq_results,
        check_name="field_consistency",
        source_name="news",
        rows_checked=checked_count,
        violations_count=affected_records,
        is_blocking=False,
        details={
            "inconsistent_ids": inconsistent_ids,
            "inconsistent_dates": inconsistent_dates,
            "unrecognized_urls": unrecognized_urls,
            "violation_unit": "record",
        },
        skipped=not checked_count,
    )


def check_news_coverage(
    records, date_from, date_to, dq_results
):
    """Проверка наличия публикаций за дни выбранного периода."""

    actual_days = {
        record["data"]["published_at"].date()
        for record in records
        if not record["errors"]
        and in_analysis_period(
            record["data"]["published_at"],
            date_from,
            date_to,
        )
    }

    expected_days = {
        date_from + timedelta(days=offset)
        for offset in range((date_to - date_from).days)
    }

    missing_days = sorted(expected_days - actual_days)

    add_dq_result(
        dq_results,
        check_name="temporal_completeness",
        source_name="news",
        rows_checked=len(expected_days),
        violations_count=len(missing_days),
        is_blocking=False,
        details={
            "expected_days": len(expected_days),
            "covered_days": len(actual_days),
            "missing_days": [
                day.isoformat() for day in missing_days
            ],
            "archive_completeness": "unconfirmed",
            "violation_unit": "day",
        },
        skipped=not expected_days,
    )


def clean_news(
    conn, run_id, date_from, date_to, dq_results
):
    """Очистка и загрузка новостных данных."""

    source_name = "news"

    rows = read_raw(conn, source_name)

    records = [
        validate_news_record(row)
        for row in rows
    ]

    check_news_consistency(records, dq_results)

    check_duplicates(records, ("news_id",))
    check_duplicates(records, ("source_url",))

    report_record_checks(
        records,
        source_name,
        dq_results,
        {
            "required_fields": {
                "MISSING_REQUIRED_FIELD",
            },
            "type_and_format_validation": {
                "INVALID_TYPE",
                "INVALID_FORMAT",
            },
            "business_key_uniqueness": {
                "DUPLICATE_RECORD",
                "CONFLICTING_DUPLICATE",
            },
            "source_period": {
                "OUTSIDE_SOURCE_PERIOD",
            },
        },
    )

    check_news_coverage(
        records, date_from, date_to, dq_results
    )

    valid_records = []
    rejected_count = 0
    outside_analysis_count = 0

    for record in records:
        if record["errors"]:
            reject_record(
                conn,
                run_id,
                source_name,
                record["raw"],
                record["errors"],
            )
            rejected_count += 1

        elif in_analysis_period(
            record["data"]["published_at"],
            date_from,
            date_to,
        ):
            valid_records.append(record)

        else:
            outside_analysis_count += 1

    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO clean.news (
                news_id,
                published_at,
                category,
                title,
                source_url,
                source_record_ref,
                run_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            [
                (
                    record["data"]["news_id"],
                    record["data"]["published_at"],
                    record["data"]["category"],
                    record["data"]["title"],
                    record["data"]["source_url"],
                    source_record_ref(
                        source_name,
                        record["raw"]["raw_id"],
                    ),
                    run_id,
                )
                for record in valid_records
            ],
        )

    add_dq_result(
        dq_results,
        check_name="valid_data_availability",
        source_name=source_name,
        rows_checked=len(records),
        violations_count=0 if valid_records else 1,
        is_blocking=False,
        details={
            "valid_records": len(valid_records),
            "violation_unit": "check",
        },
    )

    logging.info(
        "stage=clean source=%s raw=%s clean=%s "
        "rejected=%s outside_analysis=%s",
        source_name,
        len(records),
        len(valid_records),
        rejected_count,
        outside_analysis_count,
    )


def check_referential_integrity(conn, run_id, dq_results):
    """Проверка ссылочной целостности сетевых измерений."""

    total_rows, violations = conn.execute(
        """
        SELECT
            COUNT(*),
            COUNT(*) FILTER (
                WHERE t.tower_id IS NULL
                   OR t.run_id IS DISTINCT FROM k.run_id
            )
        FROM clean.network_kpi k
        LEFT JOIN clean.towers t
            ON k.tower_id = t.tower_id
        WHERE k.run_id = %s
        """,
        (run_id,),
    ).fetchone()

    add_dq_result(
        dq_results,
        check_name="referential_integrity",
        source_name="network_kpi",
        rows_checked=total_rows,
        violations_count=violations,
        is_blocking=True,
        details={
            "reference_table": "clean.towers",
            "violation_unit": "record",
        },
        skipped=not total_rows,
    )


def check_source_references(conn, run_id, dq_results):
    """Проверка соответствия обработанных записей RAW-слою."""

    tables = {
        "network_kpi": "network_kpi",
        "weather": "weather_hourly",
        "calendar": "calendar_daily",
        "news": "news",
    }

    for source_name, clean_table in tables.items():
        query = sql.SQL(
            """
            SELECT
                COUNT(*),
                COUNT(*) FILTER (
                    WHERE r.raw_id IS NULL
                )
            FROM {} c
            LEFT JOIN {} r
                ON c.source_record_ref =
                   %s || r.raw_id::text
            WHERE c.run_id = %s
            """
        ).format(
            sql.Identifier("clean", clean_table),
            sql.Identifier("raw", source_name),
        )

        total_rows, violations = conn.execute(
            query,
            (f"raw.{source_name}:", run_id),
        ).fetchone()

        add_dq_result(
            dq_results,
            check_name="source_reference_integrity",
            source_name=source_name,
            rows_checked=total_rows,
            violations_count=violations,
            is_blocking=True,
            details={
                "target_table": f"clean.{clean_table}",
                "violation_unit": "record",
            },
            skipped=False,
        )

    query = """
        SELECT
            COUNT(*),
            COUNT(*) FILTER (
                WHERE r.raw_id IS NULL
            )
        FROM quarantine.rejected_records q
        LEFT JOIN {} r
            ON q.source_record_ref =
               %s || r.raw_id::text
        WHERE q.run_id = %s
          AND q.source_name = %s
    """

    for source_name in tables:
        total_rows, violations = conn.execute(
            sql.SQL(query).format(
                sql.Identifier("raw", source_name)
            ),
            (
                f"raw.{source_name}:",
                run_id,
                source_name,
            ),
        ).fetchone()

        add_dq_result(
            dq_results,
            check_name="quarantine_reference_integrity",
            source_name=source_name,
            rows_checked=total_rows,
            violations_count=violations,
            is_blocking=True,
            details={
                "violation_unit": "record",
            },
        )


def check_processing_consistency(conn, run_id, dq_results):
    """Проверка отсутствия пересечений CLEAN и QUARANTINE."""

    tables = {
        "network_kpi": "network_kpi",
        "weather": "weather_hourly",
        "calendar": "calendar_daily",
        "news": "news",
    }

    for source_name, clean_table in tables.items():
        query = sql.SQL(
            """
            SELECT
                COUNT(DISTINCT c.source_record_ref),
                COUNT(DISTINCT c.source_record_ref)
                    FILTER (
                        WHERE q.rejection_id IS NOT NULL
                    )
            FROM {} c
            LEFT JOIN quarantine.rejected_records q
                ON c.source_record_ref = q.source_record_ref
                AND c.run_id = q.run_id
                AND q.source_name = %s
            WHERE c.run_id = %s
            """
        ).format(
            sql.Identifier("clean", clean_table)
        )

        total_rows, violations = conn.execute(
            query,
            (source_name, run_id),
        ).fetchone()

        add_dq_result(
            dq_results,
            check_name="processing_consistency",
            source_name=source_name,
            rows_checked=total_rows,
            violations_count=violations,
            is_blocking=True,
            details={
                "violation_unit": "source_record",
            },
        )


def run(conn, run_id, date_from, date_to, dq_results):
    """Запуск контроля качества и очистки всех источников."""

    logging.info("stage=clean action=validation_start")

    if not check_schema(conn, dq_results):
        raise ValueError(
            "Структура RAW-слоя не соответствует "
            "ожидаемой схеме"
        )

    clean_network_kpi(
        conn, run_id, date_from, date_to, dq_results
    )

    clean_weather(
        conn, run_id, date_from, date_to, dq_results
    )

    clean_calendar(
        conn, run_id, date_from, date_to, dq_results
    )

    clean_news(
        conn, run_id, date_from, date_to, dq_results
    )

    check_referential_integrity(
        conn, run_id, dq_results
    )

    check_source_references(
        conn, run_id, dq_results
    )

    check_processing_consistency(
        conn, run_id, dq_results
    )

    logging.info(
        "stage=clean action=validation_finished "
        "dq_checks=%s",
        len(dq_results),
    )
