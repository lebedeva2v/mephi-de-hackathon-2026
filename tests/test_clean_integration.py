"""Интеграционные тесты контроля качества данных."""

import os
import sys
import unittest
from pathlib import Path
from datetime import date
from uuid import uuid4

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "scripts"),
)

from db import get_connection
from clean_data import run
from run_pipeline import check_dq_results


@unittest.skipUnless(
    os.getenv("RUN_INTEGRATION_TESTS") == "1",
    "Integration tests are disabled",
)
class TestCleanIntegration(unittest.TestCase):
    """Проверка обработки данных в PostgreSQL."""

    def setUp(self):
        self.conn = get_connection()
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)

        self.date_from = date(2025, 1, 1)
        self.date_to = date(2025, 2, 1)

        self.run_id = uuid4()
        self.dq_results = []

        self.conn.execute(
            """
            INSERT INTO public.pipeline_runs (
                run_id,
                status,
                date_from,
                date_to
            )
            VALUES (%s, 'running', %s, %s)
            """,
            (
                self.run_id,
                self.date_from,
                self.date_to,
            ),
        )

        self.clear_output_tables()

    def clear_output_tables(self):
        """Очистка выходных таблиц в тестовой транзакции."""

        self.conn.execute(
            """
            TRUNCATE TABLE
                clean.network_kpi,
                clean.towers,
                clean.weather_hourly,
                clean.calendar_daily,
                clean.news,
                quarantine.rejected_records
            """
        )

    def run_cleaning(self):
        """Запуск модуля контроля качества и очистки."""

        run(
            self.conn,
            self.run_id,
            self.date_from,
            self.date_to,
            self.dq_results,
        )

    def get_count(self, table):
        """Получение количества записей в таблице."""

        return self.conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

    def get_dq_result(self, source_name, check_name):
        """Получение результата конкретной DQ-проверки."""

        results = [
            result
            for result in self.dq_results
            if result["source_name"] == source_name
            and result["check_name"] == check_name
        ]

        self.assertEqual(len(results), 1)

        return results[0]

    def test_valid_dataset(self):
        """Проверка обработки корректного исходного снимка."""

        self.run_cleaning()

        check_dq_results(self.dq_results)

        expected_counts = {
            "clean.towers": 5,
            "clean.network_kpi": 3605,
            "clean.weather_hourly": 744,
            "clean.calendar_daily": 365,
            "clean.news": 1114,
            "quarantine.rejected_records": 0,
        }

        for table, expected_count in expected_counts.items():
            with self.subTest(table=table):
                self.assertEqual(
                    self.get_count(table),
                    expected_count,
                )

        self.assertEqual(len(self.dq_results), 51)

        for result in self.dq_results:
            with self.subTest(
                source=result["source_name"],
                check=result["check_name"],
            ):
                self.assertEqual(result["status"], "passed")
                self.assertEqual(result["violations_count"], 0)

        calendar_statistics = self.conn.execute(
            """
            SELECT
                COUNT(*),
                COUNT(*) FILTER (WHERE is_workday),
                COUNT(*) FILTER (WHERE NOT is_workday),
                COUNT(*) FILTER (WHERE is_shortened),
                COUNT(*) FILTER (
                    WHERE is_transferred_day_off
                )
            FROM clean.calendar_daily
            """
        ).fetchone()

        self.assertEqual(
            calendar_statistics,
            (365, 247, 118, 4, 5),
        )
    def test_multiple_violations_in_one_record(self):
        """Проверка сохранения нескольких причин отклонения."""

        raw_id = self.conn.execute(
            """
            SELECT MIN(raw_id)
            FROM raw.network_kpi
            """
        ).fetchone()[0]

        self.conn.execute(
            """
            UPDATE raw.network_kpi
            SET users_connected = NULL,
                download_speed = '-10',
                latency = 'abc',
                weather = 'Unknown'
            WHERE raw_id = %s
            """,
            (raw_id,),
        )

        self.run_cleaning()

        check_dq_results(self.dq_results)

        self.assertEqual(
            self.get_count("clean.network_kpi"),
            3604,
        )

        self.assertEqual(
            self.get_count("quarantine.rejected_records"),
            1,
        )

        rejected = self.conn.execute(
            """
            SELECT
                source_name,
                source_record_ref,
                raw_record,
                error_codes,
                error_details,
                run_id
            FROM quarantine.rejected_records
            """
        ).fetchone()

        (
            source_name,
            source_ref,
            raw_record,
            error_codes,
            error_details,
            run_id,
        ) = rejected

        self.assertEqual(source_name, "network_kpi")

        self.assertEqual(
            source_ref,
            f"raw.network_kpi:{raw_id}",
        )

        self.assertEqual(
            set(error_codes),
            {
                "MISSING_REQUIRED_FIELD",
                "OUT_OF_RANGE",
                "INVALID_TYPE",
                "INVALID_CATEGORY",
            },
        )

        self.assertEqual(len(error_details), 4)

        self.assertEqual(raw_record["raw_id"], raw_id)
        self.assertIsNone(raw_record["users_connected"])
        self.assertEqual(raw_record["download_speed"], "-10")
        self.assertEqual(raw_record["latency"], "abc")
        self.assertEqual(raw_record["weather"], "Unknown")

        self.assertEqual(run_id, self.run_id)

        checks = (
            "required_fields",
            "type_and_format_validation",
            "numeric_range_validation",
            "category_validation",
            "temporal_completeness",
        )

        for check_name in checks:
            with self.subTest(check=check_name):
                result = self.get_dq_result(
                    "network_kpi",
                    check_name,
                )

                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["violations_count"], 1)
                self.assertFalse(result["is_blocking"])

    def test_network_duplicates(self):
        """Проверка обработки сетевых дубликатов."""

        original_ids = self.conn.execute(
            """
            SELECT raw_id
            FROM raw.network_kpi
            ORDER BY raw_id
            LIMIT 2
            """
        ).fetchall()

        identical_original_id = original_ids[0][0]
        conflicting_original_id = original_ids[1][0]

        identical_duplicate_id = self.conn.execute(
            """
            INSERT INTO raw.network_kpi (
                timestamp,
                tower_id,
                users_connected,
                download_speed,
                upload_speed,
                latency,
                weather,
                congestion
            )
            SELECT
                timestamp,
                tower_id,
                users_connected,
                download_speed,
                upload_speed,
                latency,
                weather,
                congestion
            FROM raw.network_kpi
            WHERE raw_id = %s
            RETURNING raw_id
            """,
            (identical_original_id,),
        ).fetchone()[0]

        conflicting_duplicate_id = self.conn.execute(
            """
            INSERT INTO raw.network_kpi (
                timestamp,
                tower_id,
                users_connected,
                download_speed,
                upload_speed,
                latency,
                weather,
                congestion
            )
            SELECT
                timestamp,
                tower_id,
                users_connected,
                (
                    download_speed::double precision + 1
                )::text,
                upload_speed,
                latency,
                weather,
                congestion
            FROM raw.network_kpi
            WHERE raw_id = %s
            RETURNING raw_id
            """,
            (conflicting_original_id,),
        ).fetchone()[0]

        self.run_cleaning()

        check_dq_results(self.dq_results)

        self.assertEqual(
            self.get_count("raw.network_kpi"),
            3607,
        )

        self.assertEqual(
            self.get_count("clean.network_kpi"),
            3604,
        )

        self.assertEqual(
            self.get_count("quarantine.rejected_records"),
            3,
        )

        rejected_rows = self.conn.execute(
            """
            SELECT
                source_record_ref,
                error_codes
            FROM quarantine.rejected_records
            WHERE source_name = 'network_kpi'
            """
        ).fetchall()

        actual = {
            ref: set(codes)
            for ref, codes in rejected_rows
        }

        expected = {
            f"raw.network_kpi:{identical_duplicate_id}": {
                "DUPLICATE_RECORD",
            },
            f"raw.network_kpi:{conflicting_original_id}": {
                "CONFLICTING_DUPLICATE",
            },
            f"raw.network_kpi:{conflicting_duplicate_id}": {
                "CONFLICTING_DUPLICATE",
            },
        }

        self.assertEqual(actual, expected)

        preserved_count = self.conn.execute(
            """
            SELECT COUNT(*)
            FROM clean.network_kpi
            WHERE source_record_ref = %s
            """,
            (
                f"raw.network_kpi:{identical_original_id}",
            ),
        ).fetchone()[0]

        self.assertEqual(preserved_count, 1)

        result = self.get_dq_result(
            "network_kpi",
            "business_key_uniqueness",
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["violations_count"], 3)
        self.assertFalse(result["is_blocking"])

        coverage = self.get_dq_result(
            "network_kpi",
            "temporal_completeness",
        )

        self.assertEqual(coverage["violations_count"], 1)

    def test_invalid_external_records(self):
        """Проверка отклонения некорректных внешних данных."""

        weather_id = self.conn.execute(
            """
            SELECT MIN(raw_id)
            FROM raw.weather
            """
        ).fetchone()[0]

        calendar_id = self.conn.execute(
            """
            SELECT raw_id
            FROM raw.calendar
            WHERE month = '2'
            """
        ).fetchone()[0]

        news_id = self.conn.execute(
            """
            SELECT MIN(raw_id)
            FROM raw.news
            """
        ).fetchone()[0]

        self.conn.execute(
            """
            UPDATE raw.weather
            SET relative_humidity_2m = '150'
            WHERE raw_id = %s
            """,
            (weather_id,),
        )

        self.conn.execute(
            """
            UPDATE raw.calendar
            SET days = '31'
            WHERE raw_id = %s
            """,
            (calendar_id,),
        )

        self.conn.execute(
            """
            UPDATE raw.news
            SET publication_datetime = 'invalid'
            WHERE raw_id = %s
            """,
            (news_id,),
        )

        self.run_cleaning()

        check_dq_results(self.dq_results)

        expected_counts = {
            "clean.network_kpi": 3605,
            "clean.weather_hourly": 743,
            "clean.calendar_daily": 337,
            "clean.news": 1113,
            "quarantine.rejected_records": 3,
        }

        for table, expected_count in expected_counts.items():
            with self.subTest(table=table):
                self.assertEqual(
                    self.get_count(table),
                    expected_count,
                )

        rejected_rows = self.conn.execute(
            """
            SELECT source_record_ref, error_codes
            FROM quarantine.rejected_records
            """
        ).fetchall()

        actual = {
            ref: set(codes)
            for ref, codes in rejected_rows
        }

        expected = {
            f"raw.weather:{weather_id}": {
                "OUT_OF_RANGE",
            },
            f"raw.calendar:{calendar_id}": {
                "OUT_OF_RANGE",
            },
            f"raw.news:{news_id}": {
                "INVALID_FORMAT",
            },
        }

        self.assertEqual(actual, expected)

        checks = (
            ("weather", "numeric_range_validation"),
            ("weather", "temporal_completeness"),
            ("calendar", "calendar_range_validation"),
            ("calendar", "temporal_completeness"),
            ("news", "type_and_format_validation"),
        )

        for source_name, check_name in checks:
            with self.subTest(
                source=source_name,
                check=check_name,
            ):
                result = self.get_dq_result(
                    source_name, check_name
                )

                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["violations_count"], 1)
                self.assertFalse(result["is_blocking"])

    def test_optional_weather_fields(self):
        """Проверка сохранения отсутствующих погодных показателей."""

        raw_id = self.conn.execute(
            """
            SELECT MIN(raw_id)
            FROM raw.weather
            """
        ).fetchone()[0]

        self.conn.execute(
            """
            UPDATE raw.weather
            SET temperature_2m = NULL,
                wind_speed_10m = ''
            WHERE raw_id = %s
            """,
            (raw_id,),
        )

        self.run_cleaning()

        check_dq_results(self.dq_results)

        self.assertEqual(
            self.get_count("clean.weather_hourly"),
            744,
        )

        self.assertEqual(
            self.get_count("quarantine.rejected_records"),
            0,
        )

        record = self.conn.execute(
            """
            SELECT temperature_2m, wind_speed_10m
            FROM clean.weather_hourly
            WHERE source_record_ref = %s
            """,
            (f"raw.weather:{raw_id}",),
        ).fetchone()

        self.assertEqual(record, (None, None))

        result = self.get_dq_result(
            "weather",
            "weather_fields_completeness",
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["violations_count"], 1)
        self.assertFalse(result["is_blocking"])

        self.assertEqual(
            result["details"]["missing_values"],
            2,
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

        coverage = self.get_dq_result(
            "weather",
            "temporal_completeness",
        )

        self.assertEqual(coverage["status"], "passed")
        self.assertEqual(coverage["violations_count"], 0)

    def test_invalid_raw_schema(self):
        """Проверка блокирующего нарушения структуры RAW."""

        self.conn.execute(
            """
            ALTER TABLE raw.network_kpi
            RENAME COLUMN latency TO invalid_latency
            """
        )

        with self.assertRaises(ValueError):
            self.run_cleaning()

        result = self.get_dq_result(
            "network_kpi",
            "schema_validation",
        )

        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["is_blocking"])
        self.assertEqual(result["violations_count"], 2)

        self.assertIn(
            "latency",
            result["details"]["missing_columns"],
        )

        self.assertIn(
            "invalid_latency",
            result["details"]["unexpected_columns"],
        )

        self.assertEqual(
            self.get_count("clean.network_kpi"),
            0,
        )

        self.assertEqual(
            self.get_count("quarantine.rejected_records"),
            0,
        )

    def test_no_valid_network_records(self):
        """Проверка блокировки при отсутствии валидных KPI."""

        raw_count = self.get_count("raw.network_kpi")

        self.assertGreater(raw_count, 0)

        self.conn.execute(
            """
            UPDATE raw.network_kpi
            SET users_connected = '-1'
            """
        )

        self.run_cleaning()

        self.assertEqual(
            self.get_count("clean.network_kpi"),
            0,
        )

        self.assertEqual(
            self.get_count("clean.towers"),
            0,
        )

        rejected_count = self.conn.execute(
            """
            SELECT COUNT(*)
            FROM quarantine.rejected_records
            WHERE source_name = 'network_kpi'
            """
        ).fetchone()[0]

        self.assertEqual(rejected_count, raw_count)

        result = self.get_dq_result(
            "network_kpi",
            "valid_data_availability",
        )

        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["is_blocking"])
        self.assertEqual(result["violations_count"], 1)

        coverage = self.get_dq_result(
            "network_kpi",
            "temporal_completeness",
        )

        self.assertEqual(coverage["status"], "skipped")

        with self.assertRaises(Exception):
            check_dq_results(self.dq_results)

    def test_analysis_period(self):
        """Проверка обработки выбранного периода анализа."""

        self.date_from = date(2025, 1, 15)
        self.date_to = date(2025, 1, 16)

        self.conn.execute(
            """
            UPDATE public.pipeline_runs
            SET date_from = %s,
                date_to = %s
            WHERE run_id = %s
            """,
            (
                self.date_from,
                self.date_to,
                self.run_id,
            ),
        )

        self.run_cleaning()

        check_dq_results(self.dq_results)

        expected_counts = {
            "clean.towers": 5,
            "clean.network_kpi": 120,
            "clean.weather_hourly": 24,
            "clean.calendar_daily": 365,
            "clean.news": 44,
            "quarantine.rejected_records": 0,
        }

        for table, expected_count in expected_counts.items():
            with self.subTest(table=table):
                self.assertEqual(
                    self.get_count(table),
                    expected_count,
                )

        time_columns = {
            "clean.network_kpi": "measured_at",
            "clean.weather_hourly": "observed_at",
            "clean.news": "published_at",
        }

        for table, column in time_columns.items():
            with self.subTest(table=table):
                outside_count = self.conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM {table}
                    WHERE (
                        {column} AT TIME ZONE 'Europe/Moscow'
                    )::date < %s
                    OR (
                        {column} AT TIME ZONE 'Europe/Moscow'
                    )::date >= %s
                    """,
                    (
                        self.date_from,
                        self.date_to,
                    ),
                ).fetchone()[0]

                self.assertEqual(outside_count, 0)

        for result in self.dq_results:
            with self.subTest(
                source=result["source_name"],
                check=result["check_name"],
            ):
                self.assertEqual(result["status"], "passed")

    def get_clean_snapshot(self):
        """Получение бизнес-данных CLEAN для сравнения запусков."""

        queries = {
            "towers": """
                SELECT tower_id, city
                FROM clean.towers
                ORDER BY tower_id
            """,

            "network_kpi": """
                SELECT
                    tower_id,
                    measured_at,
                    users_connected,
                    download_speed,
                    upload_speed,
                    latency,
                    weather,
                    congestion,
                    source_record_ref
                FROM clean.network_kpi
                ORDER BY tower_id, measured_at
            """,

            "weather": """
                SELECT
                    observed_at,
                    temperature_2m,
                    relative_humidity_2m,
                    precipitation,
                    rain,
                    snowfall,
                    wind_speed_10m,
                    weather_code,
                    source_record_ref
                FROM clean.weather_hourly
                ORDER BY observed_at
            """,

            "calendar": """
                SELECT
                    calendar_date,
                    is_workday,
                    is_shortened,
                    is_transferred_day_off,
                    source_record_ref
                FROM clean.calendar_daily
                ORDER BY calendar_date
            """,

            "news": """
                SELECT
                    news_id,
                    published_at,
                    category,
                    title,
                    source_url,
                    source_record_ref
                FROM clean.news
                ORDER BY news_id
            """,
        }

        return {
            name: self.conn.execute(query).fetchall()
            for name, query in queries.items()
        }

    def test_repeated_processing(self):
        """Проверка воспроизводимости повторной обработки."""

        self.run_cleaning()

        check_dq_results(self.dq_results)

        first_snapshot = self.get_clean_snapshot()

        first_run_id = self.run_id

        first_dq_results = [
            (
                result["source_name"],
                result["check_name"],
                result["status"],
                result["rows_checked"],
                result["violations_count"],
                result["is_blocking"],
            )
            for result in self.dq_results
        ]

        self.run_id = uuid4()
        self.dq_results = []

        self.conn.execute(
            """
            INSERT INTO public.pipeline_runs (
                run_id,
                status,
                date_from,
                date_to
            )
            VALUES (%s, 'running', %s, %s)
            """,
            (
                self.run_id,
                self.date_from,
                self.date_to,
            ),
        )

        self.clear_output_tables()

        self.run_cleaning()

        check_dq_results(self.dq_results)

        second_snapshot = self.get_clean_snapshot()

        second_dq_results = [
            (
                result["source_name"],
                result["check_name"],
                result["status"],
                result["rows_checked"],
                result["violations_count"],
                result["is_blocking"],
            )
            for result in self.dq_results
        ]

        self.assertNotEqual(first_run_id, self.run_id)

        self.assertEqual(
            first_snapshot,
            second_snapshot,
        )

        self.assertEqual(
            first_dq_results,
            second_dq_results,
        )

        tables = (
            "clean.towers",
            "clean.network_kpi",
            "clean.weather_hourly",
            "clean.calendar_daily",
            "clean.news",
            "quarantine.rejected_records",
        )

        for table in tables:
            with self.subTest(table=table):
                invalid_run_ids = self.conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM {table}
                    WHERE run_id IS DISTINCT FROM %s
                    """,
                    (self.run_id,),
                ).fetchone()[0]

                self.assertEqual(invalid_run_ids, 0)

        self.assertEqual(
            self.get_count("quarantine.rejected_records"),
            0,
        )
