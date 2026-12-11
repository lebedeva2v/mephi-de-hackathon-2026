"""Модульные тесты контроля качества и очистки данных."""

import unittest
from datetime import date, datetime

from scripts.clean_data import (
    MOSCOW_TZ,
    validate_network_record,
    validate_weather_record,
    validate_calendar_record,
    validate_news_record,
    expand_calendar_month,
    check_duplicates,
    check_network_coverage,
    check_weather_fields,
    check_weather_coverage,
    check_calendar_coverage,
    check_news_coverage,
    check_news_consistency,
    report_record_checks,
)


def get_error_codes(record):
    """Получение кодов нарушений записи."""

    return {
        error["code"]
        for error in record["errors"]
    }


class TestNetworkValidation(unittest.TestCase):
    """Проверка качества сетевых KPI."""

    def setUp(self):
        self.row = {
            "raw_id": 1,
            "timestamp": "2025-01-15 12:00:00",
            "tower_id": "1",
            "users_connected": "500",
            "download_speed": "50.5",
            "upload_speed": "25.5",
            "latency": "100.5",
            "weather": "Clear",
            "congestion": "0",
        }

    def test_valid_record(self):
        record = validate_network_record(self.row)

        self.assertEqual(record["errors"], [])

        data = record["data"]

        self.assertEqual(data["tower_id"], 1)
        self.assertEqual(data["users_connected"], 500)
        self.assertEqual(data["download_speed"], 50.5)
        self.assertEqual(data["upload_speed"], 25.5)
        self.assertEqual(data["latency"], 100.5)
        self.assertEqual(data["weather"], "Clear")
        self.assertEqual(data["congestion"], 0)

        self.assertEqual(
            data["measured_at"],
            datetime(
                2025, 1, 15, 12, 0,
                tzinfo=MOSCOW_TZ,
            ),
        )

        self.assertIsInstance(data["tower_id"], int)
        self.assertIsInstance(data["download_speed"], float)

    def test_missing_required_fields(self):
        for field in self.row:
            if field == "raw_id":
                continue

            for value in (None, "", "   "):
                with self.subTest(field=field, value=value):
                    row = self.row.copy()
                    row[field] = value

                    record = validate_network_record(row)

                    self.assertIn(
                        "MISSING_REQUIRED_FIELD",
                        get_error_codes(record),
                    )

    def test_invalid_integer(self):
        for value in ("abc", "500.5", "1.5"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["users_connected"] = value

                record = validate_network_record(row)

                self.assertIn(
                    "INVALID_TYPE",
                    get_error_codes(record),
                )

    def test_invalid_float(self):
        row = self.row.copy()
        row["download_speed"] = "abc"

        record = validate_network_record(row)

        self.assertIn(
            "INVALID_TYPE",
            get_error_codes(record),
        )

    def test_negative_numeric_values(self):
        fields = (
            "users_connected",
            "download_speed",
            "upload_speed",
            "latency",
        )

        for field in fields:
            with self.subTest(field=field):
                row = self.row.copy()
                row[field] = "-1"

                record = validate_network_record(row)

                self.assertIn(
                    "OUT_OF_RANGE",
                    get_error_codes(record),
                )

    def test_non_finite_values(self):
        fields = (
            "download_speed",
            "upload_speed",
            "latency",
        )

        for field in fields:
            for value in ("NaN", "Infinity", "-Infinity"):
                with self.subTest(field=field, value=value):
                    row = self.row.copy()
                    row[field] = value

                    record = validate_network_record(row)

                    self.assertIn(
                        "NON_FINITE_VALUE",
                        get_error_codes(record),
                    )

    def test_integer_overflow(self):
        for field in ("tower_id", "users_connected"):
            with self.subTest(field=field):
                row = self.row.copy()
                row[field] = "2147483648"

                record = validate_network_record(row)

                self.assertIn(
                    "OUT_OF_RANGE",
                    get_error_codes(record),
                )

    def test_invalid_tower_id(self):
        for value in ("0", "-1"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["tower_id"] = value

                record = validate_network_record(row)

                self.assertIn(
                    "OUT_OF_RANGE",
                    get_error_codes(record),
                )

    def test_invalid_weather_category(self):
        row = self.row.copy()
        row["weather"] = "Unknown"

        record = validate_network_record(row)

        self.assertIn(
            "INVALID_CATEGORY",
            get_error_codes(record),
        )

    def test_invalid_congestion(self):
        for value in ("-1", "2"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["congestion"] = value

                record = validate_network_record(row)

                self.assertIn(
                    "OUT_OF_RANGE",
                    get_error_codes(record),
                )

    def test_invalid_timestamp(self):
        row = self.row.copy()
        row["timestamp"] = "2025-01-32 12:00:00"

        record = validate_network_record(row)

        self.assertIn(
            "INVALID_FORMAT",
            get_error_codes(record),
        )

    def test_invalid_time_granularity(self):
        for value in (
            "2025-01-15 12:30:00",
            "2025-01-15 12:00:01",
        ):
            with self.subTest(value=value):
                row = self.row.copy()
                row["timestamp"] = value

                record = validate_network_record(row)

                self.assertIn(
                    "INVALID_TIME_GRANULARITY",
                    get_error_codes(record),
                )

    def test_outside_source_period(self):
        for value in (
            "2024-12-31 23:00:00",
            "2025-01-31 01:00:00",
            "2025-02-01 00:00:00",
        ):
            with self.subTest(value=value):
                row = self.row.copy()
                row["timestamp"] = value

                record = validate_network_record(row)

                self.assertIn(
                    "OUTSIDE_SOURCE_PERIOD",
                    get_error_codes(record),
                )

    def test_source_period_boundaries(self):
        for value in (
            "2025-01-01 00:00:00",
            "2025-01-31 00:00:00",
        ):
            with self.subTest(value=value):
                row = self.row.copy()
                row["timestamp"] = value

                record = validate_network_record(row)

                self.assertEqual(record["errors"], [])

    def test_zero_numeric_values(self):
        row = self.row.copy()

        row.update({
            "users_connected": "0",
            "download_speed": "0",
            "upload_speed": "0",
            "latency": "0",
        })

        record = validate_network_record(row)

        self.assertEqual(record["errors"], [])

    def test_multiple_violations(self):
        row = self.row.copy()

        row.update({
            "users_connected": None,
            "download_speed": "-10",
            "latency": "abc",
            "weather": "Unknown",
        })

        record = validate_network_record(row)

        self.assertEqual(
            get_error_codes(record),
            {
                "MISSING_REQUIRED_FIELD",
                "OUT_OF_RANGE",
                "INVALID_TYPE",
                "INVALID_CATEGORY",
            },
        )

        self.assertEqual(len(record["errors"]), 4)

    def test_missing_network_measurement(self):
        first_row = self.row.copy()
        second_row = self.row.copy()

        first_row["timestamp"] = "2025-01-15 00:00:00"

        second_row.update({
            "raw_id": 2,
            "timestamp": "2025-01-15 01:00:00",
        })

        records = [
            validate_network_record(first_row),
            validate_network_record(second_row),
        ]

        dq_results = []

        check_network_coverage(
            records,
            date(2025, 1, 15),
            date(2025, 1, 16),
            dq_results,
        )

        result = dq_results[0]

        self.assertEqual(
            result["check_name"],
            "temporal_completeness",
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["rows_checked"], 24)
        self.assertEqual(result["violations_count"], 22)
        self.assertFalse(result["is_blocking"])


class TestWeatherValidation(unittest.TestCase):
    """Проверка качества погодных данных."""

    def setUp(self):
        self.row = {
            "raw_id": 1,
            "time": "2025-01-15T12:00",
            "temperature_2m": "-5.5",
            "relative_humidity_2m": "85",
            "precipitation": "0.5",
            "rain": "0.2",
            "snowfall": "0.3",
            "wind_speed_10m": "15.5",
            "weather_code": "71",
        }

    def test_valid_record(self):
        record = validate_weather_record(self.row)

        self.assertEqual(record["errors"], [])

        data = record["data"]

        self.assertEqual(data["temperature_2m"], -5.5)
        self.assertEqual(data["relative_humidity_2m"], 85.0)
        self.assertEqual(data["precipitation"], 0.5)
        self.assertEqual(data["rain"], 0.2)
        self.assertEqual(data["snowfall"], 0.3)
        self.assertEqual(data["wind_speed_10m"], 15.5)
        self.assertEqual(data["weather_code"], 71)

        self.assertEqual(
            data["observed_at"],
            datetime(
                2025, 1, 15, 12, 0,
                tzinfo=MOSCOW_TZ,
            ),
        )

    def test_missing_required_timestamp(self):
        for value in (None, "", "   "):
            with self.subTest(value=value):
                row = self.row.copy()
                row["time"] = value

                record = validate_weather_record(row)

                self.assertIn(
                    "MISSING_REQUIRED_FIELD",
                    get_error_codes(record),
                )

    def test_missing_optional_fields(self):
        for field in self.row:
            if field in ("raw_id", "time"):
                continue

            for value in (None, "", "   "):
                with self.subTest(field=field, value=value):
                    row = self.row.copy()
                    row[field] = value

                    record = validate_weather_record(row)

                    self.assertEqual(record["errors"], [])
                    self.assertIsNone(record["data"][field])

    def test_invalid_numeric_values(self):
        fields = (
            "temperature_2m",
            "relative_humidity_2m",
            "precipitation",
            "rain",
            "snowfall",
            "wind_speed_10m",
            "weather_code",
        )

        for field in fields:
            with self.subTest(field=field):
                row = self.row.copy()
                row[field] = "abc"

                record = validate_weather_record(row)

                self.assertIn(
                    "INVALID_TYPE",
                    get_error_codes(record),
                )

    def test_humidity_range(self):
        for value in ("-1", "101"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["relative_humidity_2m"] = value

                record = validate_weather_record(row)

                self.assertIn(
                    "OUT_OF_RANGE",
                    get_error_codes(record),
                )

    def test_humidity_boundaries(self):
        for value in ("0", "100"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["relative_humidity_2m"] = value

                record = validate_weather_record(row)

                self.assertEqual(record["errors"], [])

    def test_negative_weather_values(self):
        fields = (
            "precipitation",
            "rain",
            "snowfall",
            "wind_speed_10m",
        )

        for field in fields:
            with self.subTest(field=field):
                row = self.row.copy()
                row[field] = "-1"

                record = validate_weather_record(row)

                self.assertIn(
                    "OUT_OF_RANGE",
                    get_error_codes(record),
                )

    def test_zero_weather_values(self):
        row = self.row.copy()

        row.update({
            "precipitation": "0",
            "rain": "0",
            "snowfall": "0",
            "wind_speed_10m": "0",
        })

        record = validate_weather_record(row)

        self.assertEqual(record["errors"], [])

    def test_non_finite_values(self):
        fields = (
            "temperature_2m",
            "relative_humidity_2m",
            "precipitation",
            "rain",
            "snowfall",
            "wind_speed_10m",
        )

        for field in fields:
            for value in ("NaN", "Infinity", "-Infinity"):
                with self.subTest(field=field, value=value):
                    row = self.row.copy()
                    row[field] = value

                    record = validate_weather_record(row)

                    self.assertIn(
                        "NON_FINITE_VALUE",
                        get_error_codes(record),
                    )

    def test_invalid_weather_code(self):
        for value in ("-1", "4", "100"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["weather_code"] = value

                record = validate_weather_record(row)

                self.assertIn(
                    "INVALID_CATEGORY",
                    get_error_codes(record),
                )

    def test_valid_weather_codes(self):
        for value in ("0", "3", "51", "71", "99"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["weather_code"] = value

                record = validate_weather_record(row)

                self.assertEqual(record["errors"], [])

    def test_invalid_timestamp(self):
        row = self.row.copy()
        row["time"] = "2025-01-32T12:00"

        record = validate_weather_record(row)

        self.assertIn(
            "INVALID_FORMAT",
            get_error_codes(record),
        )

    def test_invalid_time_granularity(self):
        row = self.row.copy()
        row["time"] = "2025-01-15T12:30"

        record = validate_weather_record(row)

        self.assertIn(
            "INVALID_TIME_GRANULARITY",
            get_error_codes(record),
        )

    def test_outside_source_period(self):
        for value in (
            "2024-12-31T23:00",
            "2025-02-01T00:00",
        ):
            with self.subTest(value=value):
                row = self.row.copy()
                row["time"] = value

                record = validate_weather_record(row)

                self.assertIn(
                    "OUTSIDE_SOURCE_PERIOD",
                    get_error_codes(record),
                )

    def test_source_period_boundaries(self):
        for value in (
            "2025-01-01T00:00",
            "2025-01-31T23:00",
        ):
            with self.subTest(value=value):
                row = self.row.copy()
                row["time"] = value

                record = validate_weather_record(row)

                self.assertEqual(record["errors"], [])

    def test_optional_fields_completeness(self):
        row = self.row.copy()

        row.update({
            "temperature_2m": None,
            "wind_speed_10m": "",
        })

        record = validate_weather_record(row)

        self.assertEqual(record["errors"], [])

        dq_results = []

        check_weather_fields([record], dq_results)

        result = dq_results[0]

        self.assertEqual(
            result["check_name"],
            "weather_fields_completeness",
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["rows_checked"], 1)
        self.assertEqual(result["violations_count"], 1)
        self.assertFalse(result["is_blocking"])

        self.assertEqual(
            result["details"]["missing_values"], 2
        )

        self.assertEqual(
            result["details"]["missing_by_field"][
                "temperature_2m"
            ],
            1,
        )

        self.assertEqual(
            result["details"]["missing_by_field"][
                "wind_speed_10m"
            ],
            1,
        )

    def test_missing_weather_hours(self):
        first_row = self.row.copy()
        second_row = self.row.copy()

        first_row["time"] = "2025-01-15T00:00"

        second_row.update({
            "raw_id": 2,
            "time": "2025-01-15T01:00",
        })

        records = [
            validate_weather_record(first_row),
            validate_weather_record(second_row),
        ]

        dq_results = []

        check_weather_coverage(
            records,
            date(2025, 1, 15),
            date(2025, 1, 16),
            dq_results,
        )

        result = dq_results[0]

        self.assertEqual(
            result["check_name"],
            "temporal_completeness",
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["rows_checked"], 24)
        self.assertEqual(result["violations_count"], 22)
        self.assertFalse(result["is_blocking"])


class TestCalendarValidation(unittest.TestCase):
    """Проверка качества и преобразования календаря."""

    def setUp(self):
        self.row = {
            "raw_id": 1,
            "year": "2025",
            "month": "3",
            "days": "1,2,7*,8,9,15,16,22,23,29,30",
        }

    def test_valid_record(self):
        record = validate_calendar_record(self.row)

        self.assertEqual(record["errors"], [])
        self.assertEqual(record["data"]["year"], 2025)
        self.assertEqual(record["data"]["month"], 3)

        marked_days = record["data"]["marked_days"]

        self.assertEqual(marked_days[1], "")
        self.assertEqual(marked_days[7], "*")
        self.assertNotIn(3, marked_days)

    def test_missing_required_fields(self):
        for field in ("year", "month", "days"):
            for value in (None, "", "   "):
                with self.subTest(field=field, value=value):
                    row = self.row.copy()
                    row[field] = value

                    record = validate_calendar_record(row)

                    self.assertIn(
                        "MISSING_REQUIRED_FIELD",
                        get_error_codes(record),
                    )

    def test_invalid_integer(self):
        for field in ("year", "month"):
            with self.subTest(field=field):
                row = self.row.copy()
                row[field] = "abc"

                record = validate_calendar_record(row)

                self.assertIn(
                    "INVALID_TYPE",
                    get_error_codes(record),
                )

    def test_invalid_year(self):
        for value in ("2024", "2026"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["year"] = value

                record = validate_calendar_record(row)

                self.assertIn(
                    "OUT_OF_RANGE",
                    get_error_codes(record),
                )

    def test_invalid_month(self):
        for value in ("0", "13", "-1"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["month"] = value

                record = validate_calendar_record(row)

                self.assertIn(
                    "OUT_OF_RANGE",
                    get_error_codes(record),
                )

    def test_invalid_day_format(self):
        for value in ("1,7#", "1,abc", "1,,2"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["days"] = value

                record = validate_calendar_record(row)

                self.assertIn(
                    "INVALID_FORMAT",
                    get_error_codes(record),
                )

    def test_invalid_day_range(self):
        for month, days in (
            ("2", "29"),
            ("2", "31"),
            ("4", "31"),
            ("3", "32"),
            ("3", "0"),
        ):
            with self.subTest(month=month, days=days):
                row = self.row.copy()

                row.update({
                    "month": month,
                    "days": days,
                })

                record = validate_calendar_record(row)

                self.assertIn(
                    "OUT_OF_RANGE",
                    get_error_codes(record),
                )

    def test_repeated_day(self):
        for value in ("7,7", "7,7*", "7*,7+"):
            with self.subTest(value=value):
                row = self.row.copy()
                row["days"] = value

                record = validate_calendar_record(row)

                self.assertIn(
                    "INCONSISTENT_FIELDS",
                    get_error_codes(record),
                )

    def test_month_expansion(self):
        record = validate_calendar_record(self.row)

        self.assertEqual(record["errors"], [])

        daily_records = expand_calendar_month(
            record["data"]
        )

        self.assertEqual(len(daily_records), 31)

        self.assertEqual(
            daily_records[0]["calendar_date"],
            date(2025, 3, 1),
        )

        self.assertEqual(
            daily_records[-1]["calendar_date"],
            date(2025, 3, 31),
        )

        self.assertEqual(
            len({
                row["calendar_date"]
                for row in daily_records
            }),
            31,
        )

    def test_day_markers(self):
        row = self.row.copy()
        row["days"] = "1,7*,8+"

        record = validate_calendar_record(row)

        self.assertEqual(record["errors"], [])

        daily_records = expand_calendar_month(
            record["data"]
        )

        by_date = {
            item["calendar_date"]: item
            for item in daily_records
        }

        expected = {
            1: (False, False, False),
            2: (True, False, False),
            7: (True, True, False),
            8: (False, False, True),
        }

        for day, flags in expected.items():
            with self.subTest(day=day):
                item = by_date[date(2025, 3, day)]

                self.assertEqual(
                    (
                        item["is_workday"],
                        item["is_shortened"],
                        item["is_transferred_day_off"],
                    ),
                    flags,
                )

    def test_month_lengths(self):
        for month, expected_days in (
            (1, 31),
            (2, 28),
            (4, 30),
            (12, 31),
        ):
            with self.subTest(month=month):
                row = self.row.copy()
                row["month"] = str(month)
                row["days"] = "1"

                record = validate_calendar_record(row)

                self.assertEqual(record["errors"], [])

                daily_records = expand_calendar_month(
                    record["data"]
                )

                self.assertEqual(
                    len(daily_records),
                    expected_days,
                )

    def test_missing_months(self):
        records = [
            validate_calendar_record(self.row)
        ]

        dq_results = []

        check_calendar_coverage(
            records, dq_results
        )

        result = dq_results[0]

        self.assertEqual(
            result["check_name"],
            "temporal_completeness",
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["rows_checked"], 12)
        self.assertEqual(result["violations_count"], 11)
        self.assertFalse(result["is_blocking"])

        self.assertNotIn(
            3,
            result["details"]["missing_months"],
        )


class TestNewsValidation(unittest.TestCase):
    """Проверка качества новостных данных."""

    def setUp(self):
        self.row = {
            "raw_id": 1,
            "news_id": "74952500",
            "category": "Происшествия",
            "title": "Тестовая новость",
            "publication_datetime": "1 января, 2025, 22:50",
            "source_url": (
                "https://msk1.ru/text/incidents/"
                "2025/01/01/74952500/"
            ),
        }

    def test_valid_record(self):
        record = validate_news_record(self.row)

        self.assertEqual(record["errors"], [])

        data = record["data"]

        self.assertEqual(data["news_id"], "74952500")
        self.assertEqual(data["category"], "Происшествия")
        self.assertEqual(data["title"], "Тестовая новость")
        self.assertEqual(
            data["source_url"],
            self.row["source_url"],
        )

        self.assertEqual(
            data["published_at"],
            datetime(
                2025, 1, 1, 22, 50,
                tzinfo=MOSCOW_TZ,
            ),
        )

    def test_missing_required_fields(self):
        fields = (
            "news_id",
            "title",
            "publication_datetime",
            "source_url",
        )

        for field in fields:
            for value in (None, "", "   "):
                with self.subTest(field=field, value=value):
                    row = self.row.copy()
                    row[field] = value

                    record = validate_news_record(row)

                    self.assertIn(
                        "MISSING_REQUIRED_FIELD",
                        get_error_codes(record),
                    )

    def test_missing_category(self):
        for value in (None, "", "   "):
            with self.subTest(value=value):
                row = self.row.copy()
                row["category"] = value

                record = validate_news_record(row)

                self.assertEqual(record["errors"], [])
                self.assertIsNone(record["data"]["category"])

    def test_new_category(self):
        row = self.row.copy()
        row["category"] = "Новая категория"

        record = validate_news_record(row)

        self.assertEqual(record["errors"], [])
        self.assertEqual(
            record["data"]["category"],
            "Новая категория",
        )

    def test_text_normalization(self):
        row = self.row.copy()

        row.update({
            "news_id": " 74952500 ",
            "title": " Тестовая новость ",
            "category": " Происшествия ",
        })

        record = validate_news_record(row)

        self.assertEqual(record["errors"], [])
        self.assertEqual(record["data"]["news_id"], "74952500")
        self.assertEqual(
            record["data"]["title"],
            "Тестовая новость",
        )
        self.assertEqual(
            record["data"]["category"],
            "Происшествия",
        )

    def test_invalid_publication_datetime(self):
        values = (
            "2025-01-01 22:50",
            "32 января, 2025, 22:50",
            "1 января, 2025, 25:00",
            "1 января, 2025, 12:60",
            "1 неизвестного, 2025, 22:50",
        )

        for value in values:
            with self.subTest(value=value):
                row = self.row.copy()
                row["publication_datetime"] = value

                record = validate_news_record(row)

                self.assertIn(
                    "INVALID_FORMAT",
                    get_error_codes(record),
                )

    def test_outside_source_period(self):
        values = (
            "31 декабря, 2024, 23:59",
            "1 февраля, 2025, 00:00",
        )

        for value in values:
            with self.subTest(value=value):
                row = self.row.copy()
                row["publication_datetime"] = value

                record = validate_news_record(row)

                self.assertIn(
                    "OUTSIDE_SOURCE_PERIOD",
                    get_error_codes(record),
                )

    def test_source_period_boundaries(self):
        values = (
            "1 января, 2025, 00:00",
            "31 января, 2025, 23:59",
        )

        for value in values:
            with self.subTest(value=value):
                row = self.row.copy()
                row["publication_datetime"] = value

                record = validate_news_record(row)

                self.assertEqual(record["errors"], [])

    def test_invalid_url(self):
        values = (
            "not-a-url",
            "ftp://msk1.ru/news/",
            "https://",
            "https://msk1.ru/invalid path/",
        )

        for value in values:
            with self.subTest(value=value):
                row = self.row.copy()
                row["source_url"] = value

                record = validate_news_record(row)

                self.assertIn(
                    "INVALID_FORMAT",
                    get_error_codes(record),
                )

    def test_consistent_news_fields(self):
        record = validate_news_record(self.row)

        dq_results = []

        check_news_consistency(
            [record], dq_results
        )

        result = dq_results[0]

        self.assertEqual(
            result["check_name"],
            "field_consistency",
        )

        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["rows_checked"], 1)
        self.assertEqual(result["violations_count"], 0)

    def test_inconsistent_news_fields(self):
        row = self.row.copy()

        row.update({
            "news_id": "99999999",
            "publication_datetime": "2 января, 2025, 22:50",
        })

        record = validate_news_record(row)

        self.assertEqual(record["errors"], [])

        dq_results = []

        check_news_consistency(
            [record], dq_results
        )

        result = dq_results[0]

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["violations_count"], 1)
        self.assertFalse(result["is_blocking"])

        self.assertEqual(
            result["details"]["inconsistent_ids"], 1
        )

        self.assertEqual(
            result["details"]["inconsistent_dates"], 1
        )

        self.assertEqual(record["errors"], [])

    def test_missing_news_days(self):
        record = validate_news_record(self.row)

        dq_results = []

        check_news_coverage(
            [record],
            date(2025, 1, 1),
            date(2025, 1, 4),
            dq_results,
        )

        result = dq_results[0]

        self.assertEqual(
            result["check_name"],
            "temporal_completeness",
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["rows_checked"], 3)
        self.assertEqual(result["violations_count"], 2)
        self.assertFalse(result["is_blocking"])

        self.assertEqual(
            result["details"]["missing_days"],
            ["2025-01-02", "2025-01-03"],
        )

        self.assertEqual(
            result["details"]["archive_completeness"],
            "unconfirmed",
        )


class TestDuplicateDetection(unittest.TestCase):
    """Проверка обработки дубликатов."""

    def setUp(self):
        self.row = {
            "raw_id": 1,
            "timestamp": "2025-01-15 12:00:00",
            "tower_id": "1",
            "users_connected": "500",
            "download_speed": "50.5",
            "upload_speed": "25.5",
            "latency": "100.5",
            "weather": "Clear",
            "congestion": "0",
        }

    def make_record(self, raw_id, **changes):
        row = self.row.copy()
        row["raw_id"] = raw_id
        row.update(changes)

        return validate_network_record(row)

    def test_unique_records(self):
        records = [
            self.make_record(1),
            self.make_record(2, tower_id="2"),
            self.make_record(
                3,
                timestamp="2025-01-15 13:00:00",
            ),
        ]

        check_duplicates(
            records, ("tower_id", "measured_at")
        )

        for record in records:
            self.assertEqual(record["errors"], [])

    def test_identical_duplicates(self):
        records = [
            self.make_record(1),
            self.make_record(2),
            self.make_record(3),
        ]

        check_duplicates(
            records, ("tower_id", "measured_at")
        )

        self.assertEqual(records[0]["errors"], [])

        for record in records[1:]:
            self.assertEqual(
                get_error_codes(record),
                {"DUPLICATE_RECORD"},
            )

    def test_normalized_duplicates(self):
        records = [
            self.make_record(1),
            self.make_record(
                2,
                tower_id="01",
                users_connected="0500",
                download_speed="50.50",
                weather=" Clear ",
            ),
        ]

        check_duplicates(
            records, ("tower_id", "measured_at")
        )

        self.assertEqual(records[0]["errors"], [])

        self.assertEqual(
            get_error_codes(records[1]),
            {"DUPLICATE_RECORD"},
        )

    def test_conflicting_duplicates(self):
        records = [
            self.make_record(1),
            self.make_record(
                2,
                download_speed="75.5",
            ),
            self.make_record(3),
        ]

        check_duplicates(
            records, ("tower_id", "measured_at")
        )

        for record in records:
            self.assertEqual(
                get_error_codes(record),
                {"CONFLICTING_DUPLICATE"},
            )

    def test_invalid_record_excluded(self):
        records = [
            self.make_record(1, latency="-10"),
            self.make_record(2),
        ]

        check_duplicates(
            records, ("tower_id", "measured_at")
        )

        self.assertEqual(
            get_error_codes(records[0]),
            {"OUT_OF_RANGE"},
        )

        self.assertEqual(records[1]["errors"], [])

    def test_independent_duplicate_groups(self):
        records = [
            self.make_record(1),
            self.make_record(2),
            self.make_record(3, tower_id="2"),
            self.make_record(
                4,
                tower_id="2",
                latency="150",
            ),
            self.make_record(5, tower_id="3"),
        ]

        check_duplicates(
            records, ("tower_id", "measured_at")
        )

        expected = [
            set(),
            {"DUPLICATE_RECORD"},
            {"CONFLICTING_DUPLICATE"},
            {"CONFLICTING_DUPLICATE"},
            set(),
        ]

        for record, codes in zip(records, expected):
            self.assertEqual(
                get_error_codes(record), codes
            )

    def test_news_duplicate_id(self):
        row = {
            "raw_id": 1,
            "news_id": "74952500",
            "category": "Происшествия",
            "title": "Тестовая новость",
            "publication_datetime": "1 января, 2025, 22:50",
            "source_url": (
                "https://msk1.ru/text/incidents/"
                "2025/01/01/74952500/"
            ),
        }

        second_row = row.copy()
        second_row["raw_id"] = 2

        records = [
            validate_news_record(row),
            validate_news_record(second_row),
        ]

        check_duplicates(records, ("news_id",))

        self.assertEqual(records[0]["errors"], [])

        self.assertEqual(
            get_error_codes(records[1]),
            {"DUPLICATE_RECORD"},
        )

    def test_news_duplicate_url(self):
        row = {
            "raw_id": 1,
            "news_id": "74952500",
            "category": "Происшествия",
            "title": "Тестовая новость",
            "publication_datetime": "1 января, 2025, 22:50",
            "source_url": (
                "https://msk1.ru/text/incidents/"
                "2025/01/01/74952500/"
            ),
        }

        second_row = row.copy()

        second_row.update({
            "raw_id": 2,
            "news_id": "99999999",
        })

        records = [
            validate_news_record(row),
            validate_news_record(second_row),
        ]

        check_duplicates(records, ("news_id",))
        check_duplicates(records, ("source_url",))

        for record in records:
            self.assertEqual(
                get_error_codes(record),
                {"CONFLICTING_DUPLICATE"},
            )


class TestDQReporting(unittest.TestCase):
    """Проверка формирования результатов DQ."""

    def setUp(self):
        self.checks = {
            "numeric_range_validation": {
                "OUT_OF_RANGE",
                "NON_FINITE_VALUE",
            },
        }

    def test_passed_check(self):
        records = [
            {"errors": []},
            {"errors": []},
        ]

        dq_results = []

        report_record_checks(
            records,
            "network_kpi",
            dq_results,
            self.checks,
        )

        result = dq_results[0]

        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["rows_checked"], 2)
        self.assertEqual(result["violations_count"], 0)
        self.assertFalse(result["is_blocking"])

    def test_multiple_errors_in_one_record(self):
        records = [
            {
                "errors": [
                    {
                        "code": "OUT_OF_RANGE",
                        "field": "download_speed",
                    },
                    {
                        "code": "OUT_OF_RANGE",
                        "field": "latency",
                    },
                ],
            },
            {"errors": []},
        ]

        dq_results = []

        report_record_checks(
            records,
            "network_kpi",
            dq_results,
            self.checks,
        )

        result = dq_results[0]

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["rows_checked"], 2)
        self.assertEqual(result["violations_count"], 1)
        self.assertFalse(result["is_blocking"])

        self.assertEqual(
            result["details"]["violations_by_field"],
            {
                "download_speed": 1,
                "latency": 1,
            },
        )

    def test_empty_source(self):
        dq_results = []

        report_record_checks(
            [],
            "network_kpi",
            dq_results,
            self.checks,
        )

        result = dq_results[0]

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["rows_checked"], 0)
        self.assertEqual(result["violations_count"], 0)
        self.assertFalse(result["is_blocking"])
