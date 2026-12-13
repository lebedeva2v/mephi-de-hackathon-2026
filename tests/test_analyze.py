"""Модульные тесты аналитики на данных с заранее известной связью."""

import unittest

import numpy as np
import pandas as pd

from scripts.analyze import (
    HOUR_FACTORS,
    actual_weather,
    adjusted_r2,
    city_hours,
    congestion_rule_mismatches,
    correlations,
    spearman_row,
)


def make_marts(days=20, towers=3, seed=42):
    """Независимые случайные KPI и факторы в структуре витрин."""
    rng = np.random.default_rng(seed)
    hours = pd.date_range("2025-01-01", periods=days * 24, freq="h")
    factors = pd.DataFrame({
        "hour_start": hours,
        "report_date": hours.date,
        "hour_of_day": hours.hour,
        "is_workday": (hours.day_of_week < 5).astype(float),
        "temperature_2m": rng.normal(-5, 5, len(hours)),
        "precipitation": rng.random(len(hours)),
        "snowfall": rng.random(len(hours)),
        "wind_speed_10m": rng.random(len(hours)) * 20,
        "news_count": rng.integers(0, 6, len(hours)),
    })
    hourly = pd.concat([factors.assign(tower_id=tower) for tower in range(1, towers + 1)], ignore_index=True)
    size = len(hourly)
    hourly["users_connected"] = rng.integers(50, 1000, size)
    hourly["download_speed"] = rng.uniform(5, 100, size)
    hourly["upload_speed"] = rng.uniform(1, 50, size)
    hourly["latency"] = rng.uniform(10, 200, size)
    hourly["network_weather"] = rng.choice(["Clear", "Rain", "Snow", "Storm"], size)
    hourly["congestion"] = ((hourly["users_connected"] > 800) & (hourly["latency"] > 150)).astype(int)

    daily = hourly.groupby("report_date", as_index=False).agg(
        is_workday=("is_workday", "first"),
        avg_users_connected=("users_connected", "mean"), avg_download_speed=("download_speed", "mean"),
        avg_upload_speed=("upload_speed", "mean"), avg_latency=("latency", "mean"),
        congestion_share=("congestion", "mean"), avg_temperature=("temperature_2m", "mean"),
        total_precipitation=("precipitation", "sum"), total_snowfall=("snowfall", "sum"),
        max_wind_speed=("wind_speed_10m", "max"), news_count=("news_count", "sum"),
    )
    daily["incidents_news_count"] = rng.integers(0, 10, len(daily))
    daily["is_full_day"] = True
    return hourly, daily


def find(result, **conditions):
    """Одна строка результата по условиям."""
    for name, value in conditions.items():
        result = result[result[name] == value]
    return result.iloc[0]


class CorrelationTests(unittest.TestCase):

    def setUp(self):
        self.hourly, self.daily = make_marts()

    def test_false_links_are_rare_on_independent_data(self):
        # Отдельный набор может дать ложную связь случайно, поэтому проверяется их частота
        results = [correlations(*make_marts(seed=seed)) for seed in range(30)]
        raw_share = np.mean([(result["p_value"] < 0.05).mean() for result in results])
        false_sets = sum(result["significant"].any() for result in results)
        self.assertAlmostEqual(raw_share, 0.05, delta=0.02)
        self.assertLessEqual(false_sets, 5)

    def test_load_dependency_is_found(self):
        self.hourly["latency"] = self.hourly["users_connected"] * 0.1 + self.hourly["latency"] * 0.1
        row = find(correlations(self.hourly, self.daily), level="tower_hour", kpi="latency")
        self.assertTrue(row["significant"])
        self.assertGreater(row["rho"], 0.9)

    def test_lagged_dependency_is_found_at_its_lag(self):
        # Задержка повторяет температуру, которая была два часа назад
        shifted = self.hourly.groupby("tower_id")["temperature_2m"].shift(2)
        self.hourly["latency"] = shifted.fillna(0) + 50
        result = correlations(self.hourly, self.daily)
        conditions = {"level": "city_hour", "factor": "temperature_2m", "kpi": "latency"}
        self.assertGreater(find(result, lag_hours=2, **conditions)["rho"], 0.99)
        self.assertLess(abs(find(result, lag_hours=0, **conditions)["rho"]), 0.3)

    def test_correction_does_not_lower_p_values(self):
        result = correlations(self.hourly, self.daily)
        self.assertTrue((result["q_value"] >= result["p_value"] - 1e-12).all())

    def test_constant_factor_is_not_tested(self):
        self.hourly["snowfall"] = 0.0
        result = correlations(self.hourly, self.daily)
        rows = result[(result["level"] == "city_hour") & (result["factor"] == "snowfall")]
        self.assertTrue(rows["p_value"].isna().all())
        self.assertFalse(rows["significant"].any())
        self.assertTrue(result.drop(rows.index)["q_value"].notna().all())

    def test_missing_values_are_excluded(self):
        row = spearman_row("test", "x", "y", pd.Series([1, 2, None, 4]), pd.Series([1, 2, 3, 4]))
        self.assertEqual(row["n"], 3)
        self.assertAlmostEqual(row["rho"], 1)


class PreparationTests(unittest.TestCase):

    def setUp(self):
        self.hourly, _ = make_marts(days=3)

    def test_towers_are_averaged_to_one_row_per_hour(self):
        city = city_hours(self.hourly)
        self.assertEqual(len(city), 72)
        first = self.hourly[self.hourly["hour_start"] == city.index[0]]
        self.assertAlmostEqual(city["latency"].iloc[0], first["latency"].mean())
        self.assertAlmostEqual(city[HOUR_FACTORS[0]].iloc[0], first[HOUR_FACTORS[0]].iloc[0])

    def test_incomplete_day_is_excluded(self):
        last_day = self.hourly["report_date"].max()
        partial = self.hourly[(self.hourly["report_date"] != last_day) | (self.hourly["hour_of_day"] == 0)]
        self.assertEqual(len(city_hours(partial)), 48)

    def test_congestion_rule(self):
        self.assertEqual(congestion_rule_mismatches(self.hourly), 0)
        self.hourly.loc[0, "congestion"] = 1 - self.hourly.loc[0, "congestion"]
        self.assertEqual(congestion_rule_mismatches(self.hourly), 1)

    def test_adjusted_r2(self):
        self.assertLess(abs(adjusted_r2(self.hourly, "download_speed")), 0.2)
        self.hourly["download_speed"] = self.hourly["temperature_2m"] * 2 + 1
        self.assertAlmostEqual(adjusted_r2(self.hourly, "download_speed"), 1)

    def test_actual_weather(self):
        frame = pd.DataFrame({"snowfall": [0.1, 0, 0], "precipitation": [0.2, 0.2, 0]})
        self.assertEqual(list(actual_weather(frame)), ["Snow", "Rain", "Dry"])


if __name__ == "__main__":
    unittest.main()
