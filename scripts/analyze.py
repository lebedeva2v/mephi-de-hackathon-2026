"""Анализ витрин: корреляции KPI сети с нагрузкой и внешними факторами, графики."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats


PROJECT_DIR = Path(__file__).resolve().parents[1]

ALPHA = 0.05
LAGS = (0, 1, 2, 3)
# Правило поля congestion, восстановленное по данным
CONGESTION_USERS = 800
CONGESTION_LATENCY = 150

KPI = ["users_connected", "download_speed", "upload_speed", "latency", "congestion"]
LOAD_KPI = ["download_speed", "upload_speed", "latency"]
HOUR_FACTORS = ["temperature_2m", "precipitation", "snowfall", "wind_speed_10m", "news_count", "is_workday"]
DAY_KPI = ["avg_users_connected", "avg_download_speed", "avg_upload_speed", "avg_latency", "congestion_share"]
DAY_FACTORS = [
    "avg_temperature", "total_precipitation", "total_snowfall", "max_wind_speed",
    "news_count", "incidents_news_count", "is_workday",
]

LABELS = {
    "users_connected": "Пользователи",
    "download_speed": "Скорость загрузки",
    "upload_speed": "Скорость отдачи",
    "latency": "Задержка",
    "congestion": "Перегрузка",
    "temperature_2m": "Температура",
    "precipitation": "Осадки",
    "snowfall": "Снег",
    "wind_speed_10m": "Ветер",
    "news_count": "Новости",
    "is_workday": "Рабочий день",
}


# Чтение витрин

def read_table(conn, query):
    """Результат запроса в DataFrame."""
    cursor = conn.execute(query)
    return pd.DataFrame(cursor.fetchall(), columns=[column.name for column in cursor.description])


def load_marts():
    """Чтение витрин. Данные в БД не изменяются."""
    from db import get_connection

    with get_connection() as conn:
        conn.read_only = True
        hourly = read_table(conn, "SELECT * FROM mart.tower_hour_kpi ORDER BY tower_id, hour_start")
        daily = read_table(conn, "SELECT * FROM mart.city_day_factors ORDER BY city, report_date")

    if hourly.empty or daily.empty:
        raise ValueError("Витрины пустые. Сначала выполните python scripts/run_pipeline.py --mode full")

    hourly["hour_start"] = (
        pd.to_datetime(hourly["hour_start"], utc=True).dt.tz_convert("Europe/Moscow").dt.tz_localize(None)
    )
    daily["report_date"] = pd.to_datetime(daily["report_date"])
    for frame in (hourly, daily):
        frame["is_workday"] = frame["is_workday"].astype(float)
    return hourly, daily


# Расчеты

def spearman_row(level, factor, kpi, x, y, lag=0):
    """Корреляция Спирмена. Для постоянного признака коэффициент не определен."""
    pair = pd.concat([x.rename("x"), y.rename("y")], axis=1).dropna()
    rho = p_value = np.nan
    if len(pair) >= 3 and pair["x"].nunique() > 1 and pair["y"].nunique() > 1:
        rho, p_value = stats.spearmanr(pair["x"], pair["y"])
    return {"level": level, "factor": factor, "kpi": kpi, "lag_hours": lag,
            "n": len(pair), "rho": rho, "p_value": p_value}


def city_hours(hourly):
    """Средние по вышкам за каждый час суток с полными данными.

    Погода и новости общие для всех вышек: без усреднения одно значение фактора
    считалось бы пять раз и значимость была бы завышена.
    """
    full_days = hourly.groupby("report_date")["hour_of_day"].transform("nunique") == 24
    result = hourly[full_days].groupby("hour_start")[KPI + HOUR_FACTORS + ["hour_of_day"]].mean()
    # Явная сетка часов: сдвиг на лаг остается верным и при пропусках
    return result.asfreq("h") if len(result) else result


def correlations(hourly, daily):
    """Все проверки связи с общей поправкой Бенджамини-Хохберга."""
    rows = [
        spearman_row("tower_hour", "users_connected", kpi, hourly["users_connected"], hourly[kpi])
        for kpi in LOAD_KPI
    ]

    city = city_hours(hourly)
    for factor in HOUR_FACTORS:
        # Лаг в часах для признака дня не имеет смысла
        for lag in (0,) if factor == "is_workday" else LAGS:
            for kpi in KPI:
                rows.append(spearman_row("city_hour", factor, kpi, city[factor].shift(lag), city[kpi], lag))

    days = daily[daily["is_full_day"]]
    for factor in DAY_FACTORS:
        for kpi in DAY_KPI:
            rows.append(spearman_row("city_day", factor, kpi, days[factor], days[kpi]))

    result = pd.DataFrame(rows)
    result["q_value"] = np.nan
    tested = result["p_value"].notna()
    if tested.any():
        result.loc[tested, "q_value"] = stats.false_discovery_control(result.loc[tested, "p_value"])
    result["significant"] = result["q_value"] < ALPHA
    return result


def congestion_rule_mismatches(hourly):
    """Число строк, где congestion не совпадает с восстановленным правилом."""
    expected = (hourly["users_connected"] > CONGESTION_USERS) & (hourly["latency"] > CONGESTION_LATENCY)
    return int((expected.astype(int) != hourly["congestion"]).sum())


def adjusted_r2(hourly, kpi):
    """Скорректированный R2 линейной модели со всеми факторами сразу."""
    numeric = [name for name in ["users_connected"] + HOUR_FACTORS if name != kpi]
    data = hourly[[kpi, "hour_of_day", "tower_id", "network_weather"] + numeric].dropna()
    dummies = pd.get_dummies(
        data[["hour_of_day", "tower_id", "network_weather"]].astype(str), drop_first=True, dtype=float
    )
    features = data[numeric].astype(float)
    scale = features.std().replace(0, 1)
    matrix = np.column_stack([np.ones(len(data)), (features - features.mean()) / scale, dummies])
    target = data[kpi].to_numpy(dtype=float)

    coefficients, _, rank, _ = np.linalg.lstsq(matrix, target, rcond=None)
    residual = ((target - matrix @ coefficients) ** 2).sum()
    total = ((target - target.mean()) ** 2).sum()
    return 1 - (residual / (len(data) - rank)) / (total / (len(data) - 1))


def kpi_by_user_decile(hourly):
    """Средние KPI и полуширина 95% интервала по децилям пользователей."""
    decile = pd.qcut(hourly["users_connected"], 10, labels=False, duplicates="drop") + 1
    grouped = hourly.groupby(decile)[LOAD_KPI]
    return grouped.mean(), 1.96 * grouped.sem()


def actual_weather(hourly):
    """Фактическая погода часа по данным Open-Meteo."""
    return pd.Series(
        np.select([hourly["snowfall"] > 0, hourly["precipitation"] > 0], ["Snow", "Rain"], "Dry"),
        index=hourly.index,
    )


def synthetic_signs(hourly):
    """Признаки независимой случайной генерации KPI."""
    rows = []
    ordered = hourly.sort_values(["tower_id", "hour_start"])
    for kpi in ["users_connected"] + LOAD_KPI:
        values = hourly[kpi].astype(float)
        uniform = stats.kstest(values, "uniform", args=(values.min(), values.max() - values.min()))
        by_hour = stats.kruskal(*[group for _, group in values.groupby(hourly["hour_of_day"])])
        towers = hourly.pivot(index="hour_start", columns="tower_id", values=kpi).corr().to_numpy()
        pairs = towers[np.triu_indices_from(towers, k=1)]
        rows.append({
            "kpi": kpi,
            "uniform_p": uniform.pvalue,
            "hour_of_day_p": by_hour.pvalue,
            "lag1_corr": ordered[kpi].corr(ordered.groupby("tower_id")[kpi].shift(1)),
            "max_tower_corr": np.abs(pairs).max() if len(pairs) else np.nan,
        })
    return pd.DataFrame(rows).set_index("kpi")


def print_summary(hourly, result):
    """Основные цифры для отчета."""
    print("\nНагрузка и KPI (вышка-час)")
    print(result[result["level"] == "tower_hour"][["kpi", "n", "rho", "p_value", "q_value"]]
          .round(3).to_string(index=False))

    print("\nВсе проверки по уровням")
    for level, group in result.groupby("level", sort=False):
        print(f"{level}: проверок {len(group)}, p < {ALPHA}: {(group['p_value'] < ALPHA).sum()}, "
              f"после поправки: {group['significant'].sum()}, max |rho| = {group['rho'].abs().max():.3f}")

    print(f"\ncongestion = users > {CONGESTION_USERS} и latency > {CONGESTION_LATENCY}: "
          f"расхождений {congestion_rule_mismatches(hourly)} из {len(hourly)}")

    print("\nСкорректированный R2 модели со всеми факторами")
    for kpi in ["users_connected"] + LOAD_KPI:
        print(f"{kpi}: {adjusted_r2(hourly, kpi):.4f}")

    print("\nПризнаки синтетики")
    print(synthetic_signs(hourly).round(3).to_string())

    different = hourly.groupby("hour_start")["network_weather"].nunique() > 1
    print(f"Часов с разной погодой у вышек одного города: {different.sum()} из {len(different)}")

    weather = pd.crosstab(actual_weather(hourly), hourly["network_weather"])
    print(f"Погода датасета и фактическая, хи-квадрат: p = {stats.chi2_contingency(weather).pvalue:.3f}")

    print("\nПогода датасета и KPI, критерий Краскела-Уоллиса")
    for kpi in ["users_connected"] + LOAD_KPI:
        groups = [group for _, group in hourly.groupby("network_weather")[kpi]]
        print(f"{kpi}: p = {stats.kruskal(*groups).pvalue:.3f}")

    city = city_hours(hourly)
    control = spearman_row("control", "hour_of_day", "news_count", city["hour_of_day"], city["news_count"])
    print(f"\nКонтроль метода, час суток и новости: rho = {control['rho']:.3f}, p = {control['p_value']:.1e}")


# Графики

INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, RED = "#257de0", "#f47230", "#ec4647"


def setup_style():
    """Общее оформление графиков."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "figure.dpi": 150, "figure.facecolor": "white", "font.size": 10, "text.color": INK,
        "axes.edgecolor": AXIS, "axes.labelcolor": MUTED, "axes.titlesize": 10.5,
        "axes.titlelocation": "left", "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "axes.axisbelow": True, "grid.color": GRID, "grid.linewidth": 0.8,
        "xtick.color": MUTED, "ytick.color": MUTED, "lines.linewidth": 2,
        "lines.solid_capstyle": "round",
    })
    return plt


def save(plt, figure, directory, name, title):
    """Заголовок и сохранение графика."""
    figure.suptitle(title, x=0.01, ha="left", fontsize=13, fontweight="bold")
    figure.savefig(directory / name, metadata={"Software": None})
    plt.close(figure)


def plot_load(plt, hourly, directory):
    """KPI по децилям пользователей."""
    means, errors = kpi_by_user_decile(hourly)
    units = {"download_speed": "Мбит/с", "upload_speed": "Мбит/с", "latency": "мс"}
    figure, axes = plt.subplots(1, 3, figsize=(11, 3.8), layout="constrained")
    for axis, kpi in zip(axes, LOAD_KPI):
        axis.errorbar(means.index, means[kpi], yerr=errors[kpi], color=BLUE, marker="o",
                      markersize=6, elinewidth=1.2)
        axis.set(title=f"{LABELS[kpi]}, {units[kpi]}", xlabel="Дециль по числу пользователей",
                 ylim=(0, means[kpi].max() * 1.35), xticks=list(means.index))
        axis.grid(axis="x", visible=False)
    save(plt, figure, directory, "01_load_kpi.png",
         "Скорость и задержка не меняются с ростом нагрузки (среднее и 95% интервал)")


def plot_congestion(plt, hourly, directory):
    """Область правила congestion."""
    figure, axis = plt.subplots(figsize=(8.5, 5.4), layout="constrained")
    for value, color, label in ((0, BLUE, "Нет перегрузки"), (1, ORANGE, "Перегрузка")):
        part = hourly[hourly["congestion"] == value]
        axis.scatter(part["users_connected"], part["latency"], s=14, color=color,
                     alpha=0.35 if value == 0 else 0.9, linewidths=0, label=f"{label} ({len(part)})")
    axis.axvline(CONGESTION_USERS, color=MUTED, linewidth=1.5, linestyle=(0, (4, 2.7)))
    axis.axhline(CONGESTION_LATENCY, color=MUTED, linewidth=1.5, linestyle=(0, (4, 2.7)))
    axis.set(xlabel="Подключенные пользователи", ylabel="Задержка, мс", xlim=(40, 1010), ylim=(0, 205))
    axis.legend(loc="upper left", bbox_to_anchor=(0, 1.09), ncols=2, frameon=False, markerscale=2)
    save(plt, figure, directory, "02_congestion_rule.png",
         f"Перегрузка: больше {CONGESTION_USERS} пользователей и задержка выше {CONGESTION_LATENCY} мс")


def plot_heatmap(plt, result, directory):
    """Корреляции внешних факторов и KPI без лага."""
    from matplotlib.colors import LinearSegmentedColormap

    part = result[(result["level"] == "city_hour") & (result["lag_hours"] == 0)]
    table = part.pivot(index="factor", columns="kpi", values="rho").loc[HOUR_FACTORS, KPI]
    figure, axis = plt.subplots(figsize=(8.5, 4.8), layout="constrained")
    colors = LinearSegmentedColormap.from_list("diverging", [RED, "#efefef", BLUE])
    image = axis.imshow(table, cmap=colors, vmin=-1, vmax=1, aspect="auto")
    axis.set_xticks(range(len(KPI)), [LABELS[name].replace(" ", "\n") for name in KPI])
    axis.set_yticks(range(len(HOUR_FACTORS)), [LABELS[name] for name in HOUR_FACTORS])
    axis.grid(False)
    axis.spines[:].set_visible(False)
    axis.tick_params(length=0)
    for (row, column), value in np.ndenumerate(table.to_numpy()):
        axis.text(column, row, "–" if np.isnan(value) else f"{round(value, 2) + 0:.2f}", ha="center", va="center", color=INK)
    figure.colorbar(image, ax=axis, label="ρ Спирмена").outline.set_visible(False)
    save(plt, figure, directory, "03_correlations.png",
         "Погода, новости и календарь почти не связаны с KPI (город-час)")


def plot_daily(plt, daily, directory):
    """Дневная динамика KPI и внешних факторов."""
    days = daily[daily["is_full_day"]]
    panels = [
        ("avg_download_speed", "Скорость загрузки, Мбит/с", "line"),
        ("avg_latency", "Задержка, мс", "line"),
        ("avg_temperature", "Температура, °C", "line"),
        ("total_snowfall", "Снег, см", "bar"),
        ("news_count", "Новости, шт.", "bar"),
    ]
    figure, axes = plt.subplots(len(panels), 1, figsize=(10, 9), sharex=True, layout="constrained")
    for axis, (name, title, kind) in zip(axes, panels):
        if kind == "line":
            axis.plot(days["report_date"], days[name], color=BLUE)
        else:
            axis.bar(days["report_date"], days[name], color=BLUE, width=0.7)
        axis.set_title(title)
        axis.grid(axis="x", visible=False)
        if name in ("avg_download_speed", "avg_latency"):
            axis.set_ylim(0, days[name].max() * 1.2)
    import matplotlib.dates as mdates
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    save(plt, figure, directory, "04_daily.png", "KPI сети ровные, хотя погода и новости заметно меняются")


def plot_day_profile(plt, hourly, directory):
    """Суточный профиль сети и новостей."""
    city = city_hours(hourly)
    profile = city.groupby("hour_of_day")[["users_connected", "news_count"]].mean()
    figure, axes = plt.subplots(1, 2, figsize=(10, 3.8), layout="constrained")
    for axis, name, title in zip(
        axes, profile.columns, ("Пользователи на вышку, среднее", "Новостей в час, среднее")
    ):
        axis.plot(profile.index, profile[name], color=BLUE)
        axis.set(title=title, xlabel="Час суток", xticks=range(0, 24, 3), ylim=(0, profile[name].max() * 1.2))
        axis.grid(axis="x", visible=False)
    save(plt, figure, directory, "05_day_profile.png",
         "У сети нет суточного ритма, у реальных новостей он есть")


def plot_weather(plt, hourly, directory):
    """Погода датасета против фактической."""
    from matplotlib.colors import LinearSegmentedColormap

    actual = {"Dry": "Без осадков", "Rain": "Дождь", "Snow": "Снег"}
    dataset = {"Clear": "Ясно", "Rain": "Дождь", "Snow": "Снег", "Storm": "Шторм"}
    counts = pd.crosstab(actual_weather(hourly), hourly["network_weather"])
    counts = counts.reindex(index=[name for name in actual if name in counts.index],
                            columns=list(dataset), fill_value=0)
    share = counts.div(counts.sum(axis=1), axis=0) * 100
    figure, axis = plt.subplots(figsize=(8, 3.8), layout="constrained")
    colors = LinearSegmentedColormap.from_list("blues", ["#cce3fd", "#338ced", "#0e3d7e"])
    axis.imshow(share, cmap=colors, vmin=0, vmax=100, aspect="auto")
    axis.set_xticks(range(len(dataset)), list(dataset.values()))
    axis.set_yticks(range(len(share)), [f"{actual[name]}\n(n = {counts.loc[name].sum()})" for name in share.index])
    axis.set(xlabel="Погода в датасете, % строк", ylabel="Фактическая погода")
    axis.grid(False)
    axis.spines[:].set_visible(False)
    axis.tick_params(length=0)
    for (row, column), value in np.ndenumerate(share.to_numpy()):
        axis.text(column, row, f"{value:.0f}%", ha="center", va="center",
                  color="white" if value > 45 else INK)
    save(plt, figure, directory, "06_weather.png", "Погода в датасете не зависит от фактической")


def build_charts(hourly, daily, result, directory):
    """Построение всех графиков."""
    plt = setup_style()
    plot_load(plt, hourly, directory)
    plot_congestion(plt, hourly, directory)
    plot_heatmap(plt, result, directory)
    plot_daily(plt, daily, directory)
    plot_day_profile(plt, hourly, directory)
    plot_weather(plt, hourly, directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images-dir", type=Path, default=PROJECT_DIR / "docs" / "img")
    parser.add_argument("--reports-dir", type=Path, default=PROJECT_DIR / "reports")
    args = parser.parse_args()

    hourly, daily = load_marts()
    if not daily["is_full_day"].any():
        raise ValueError("В витринах нет ни одного полного дня")

    result = correlations(hourly, daily)
    args.images_dir.mkdir(parents=True, exist_ok=True)
    args.reports_dir.mkdir(parents=True, exist_ok=True)
    result.round(6).to_csv(args.reports_dir / "correlations.csv", index=False, lineterminator="\n")
    build_charts(hourly, daily, result, args.images_dir)
    print_summary(hourly, result)
    print(f"\nГрафики: {args.images_dir}\nТаблица: {args.reports_dir / 'correlations.csv'}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        from db import safe_error
        print(safe_error(error))
        raise SystemExit(1)
