"""Общий запуск"""

import argparse
import csv
import hashlib
import json
import logging
import subprocess
from datetime import date
from uuid import uuid4

from psycopg.types.json import Jsonb

from db import PROJECT_DIR, get_connection, safe_error
from init_db import init_database


INPUT_FILES = (
    "Telecom_Network_Data_Data_Engineer.csv", "weather.json", "calendar.json", "news.json"
)
OUTPUT_TABLES = (
    "clean.network_kpi", "clean.weather_hourly", "clean.calendar_daily", "clean.news",
    "clean.towers", "quarantine.rejected_records", "mart.tower_hour_kpi", "mart.city_day_factors",
)


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("raw", "full"), default="full")
    parser.add_argument("--date-from", type=date.fromisoformat, default=date(2025, 1, 1))
    parser.add_argument("--date-to", type=date.fromisoformat, default=date(2025, 2, 1))
    parser.add_argument("--refresh-sources", action="store_true")
    args = parser.parse_args()
    if args.date_to <= args.date_from:
        parser.error("--date-to должен быть позже --date-from")
    # Текущий загрузчик получает фиксированный снимок за январь 2025
    if args.date_from < date(2025, 1, 1) or args.date_to > date(2025, 2, 1):
        parser.error("Период анализа должен находиться внутри января 2025 года")
    return args


def setup_logging(run_id):
    directory = PROJECT_DIR / "logs"
    directory.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format=f"%(asctime)s %(levelname)s run_id={run_id} %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(directory / f"{run_id}.log", encoding="utf-8")],
        force=True,
    )


def code_version():
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=PROJECT_DIR, capture_output=True,
            text=True, check=True, timeout=5,
        )
        changes = subprocess.run(
            ["git", "status", "--porcelain"], cwd=PROJECT_DIR, capture_output=True,
            text=True, check=True, timeout=5,
        )
        return result.stdout.strip() + ("-dirty" if changes.stdout.strip() else "")
    except (OSError, subprocess.SubprocessError):
        return None


def input_manifest(args):
    files = []
    for filename in INPUT_FILES:
        path = PROJECT_DIR / "data" / "raw" / filename
        if not path.is_file():
            raise FileNotFoundError(f"Нет data/raw/{filename}. Сначала получите исходные файлы.")
        if path.suffix == ".csv":
            with path.open(encoding="utf-8-sig", newline="") as source:
                rows = sum(1 for _ in csv.DictReader(source))
        else:
            data = json.loads(path.read_text(encoding="utf-8"))
            if filename == "weather.json":
                rows = len(data["hourly"]["time"])
            elif filename == "calendar.json":
                rows = len(data["months"])
            else:
                rows = len(data)
        files.append({
            "path": f"data/raw/{filename}", "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "size_bytes": path.stat().st_size, "rows": rows,
        })
    return {
        "mode": args.mode, "date_from": str(args.date_from), "date_to": str(args.date_to),
        "analysis_timezone": "Europe/Moscow", "kpi_timezone_status": "assumed",
        "network_units": {"speed": "Mbit/s", "latency": "ms", "status": "assumed"},
        "news_completeness": "unconfirmed", "files": files,
    }


def check_raw_schema(conn):
    for table in ("network_kpi", "weather", "calendar", "news"):
        columns = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'raw' AND table_name = %s",
            (table,),
        ).fetchall()
        if columns and ("raw_id",) not in columns:
            raise ValueError(f"Таблица raw.{table} еще без raw_id. Выполните однократное обновление RAW из README.")


def save_dq_results(conn, run_id, results):
    # Результаты DQ сохраняются в отдельной транзакции через отдельное соединение с БД
    # Они останутся в журнале, даже если изменения в CLEAN, QUARANTINE и MART будут отменены из-за ошибки
    with conn.transaction():
        for result in results:
            conn.execute(
                """INSERT INTO public.dq_check_results
                   (run_id, source_name, check_name, rows_checked, violations_count,
                    status, is_blocking, checked_at, details)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, COALESCE(%s, CURRENT_TIMESTAMP), %s)""",
                (run_id, result.get("source_name"), result["check_name"], result.get("rows_checked"),
                 result.get("violations_count"), result["status"], result["is_blocking"],
                 result.get("checked_at"), Jsonb(result["details"]) if result.get("details") is not None else None),
            )


def check_dq_results(results):
    if not results:
        raise ValueError("Модуль очистки не передал результаты DQ-проверок")
    for result in results:
        if result.get("status") not in ("passed", "failed", "skipped"):
            raise ValueError("Неизвестный статус DQ-проверки")
        if not isinstance(result.get("is_blocking"), bool):
            raise ValueError("is_blocking должен быть boolean")
        if result["is_blocking"] and result["status"] != "passed":
            raise ValueError(f"Блокирующая DQ-проверка: {result['check_name']}")


def check_published_run(conn, run_id, results):
    total, errors, counts = 0, 0, {}
    for table in OUTPUT_TABLES:
        # Имена таблиц заданы константой выше; значения передаются параметрами
        rows, wrong_run = conn.execute(
            f"SELECT count(*), count(*) FILTER (WHERE run_id IS DISTINCT FROM %s) FROM {table}",
            (run_id,),
        ).fetchone()
        total += rows
        errors += wrong_run
        counts[table] = rows
    results.append({
        "check_name": "published_run_id", "rows_checked": total, "violations_count": errors,
        "status": "failed" if errors else "passed", "is_blocking": True, "details": counts,
    })
    logging.info("stage=publication rows=%s", counts)


def run(args):
    run_id = uuid4()
    setup_logging(run_id)
    logging.info("stage=start mode=%s", args.mode)
    results, dq_saved = [], False
    init_database()
    with get_connection(autocommit=True) as audit:
        audit.execute(
            """INSERT INTO public.pipeline_runs
               (run_id, status, date_from, date_to, code_version, input_manifest)
               VALUES (%s, 'running', %s, %s, %s, %s)""",
            (run_id, args.date_from, args.date_to, code_version(), Jsonb({"mode": args.mode})),
        )
        status, message = "failed", None
        try:
            if args.mode == "full":
                required = ("scripts/clean_data.py", "scripts/build_marts.py", "sql/create_marts.sql")
                missing = [name for name in required if not (PROJECT_DIR / name).is_file()]
                if missing:
                    raise FileNotFoundError("Для full еще нужны: " + ", ".join(missing) + ". Доступен --mode raw.")
                from clean_data import run as clean_run
                from build_marts import run as marts_run
                init_database(include_marts=True)

            check_raw_schema(audit)
            if args.refresh_sources:
                from get_external_data import main as get_sources
                logging.info("stage=sources action=refresh")
                get_sources()
            manifest = input_manifest(args)
            audit.execute(
                "UPDATE public.pipeline_runs SET input_manifest = %s WHERE run_id = %s",
                (Jsonb(manifest), run_id),
            )

            from load_raw import main as load_raw
            logging.info("stage=raw action=start")
            load_raw() 
            logging.info("stage=raw action=finished input_rows=%s", {f["path"]: f["rows"] for f in manifest["files"]})

            if args.mode == "full":
                with get_connection() as conn:
                    conn.execute("TRUNCATE TABLE " + ", ".join(OUTPUT_TABLES))
                    logging.info("stage=clean action=start")
                    clean_run(conn, run_id, args.date_from, args.date_to, results)
                    check_dq_results(results)
                    logging.info("stage=marts action=start")
                    marts_run(conn, run_id, args.date_from, args.date_to, results)
                    check_published_run(conn, run_id, results)
                    check_dq_results(results)
                    save_dq_results(audit, run_id, results)
                    dq_saved = True
                logging.info("stage=publication action=committed")
            status = "success"
        except Exception as error:
            message = safe_error(error)
            logging.error("stage=pipeline error=%s", message)
        finally:
            if not dq_saved and results:
                try:
                    save_dq_results(audit, run_id, results)
                except Exception as error:
                    status = "failed"
                    dq_message = safe_error(error)
                    logging.error("stage=dq_save error=%s", dq_message)
                    message = f"{message or ''}; DQ-журнал: {dq_message}"
            audit.execute(
                """UPDATE public.pipeline_runs SET status = %s, finished_at = CURRENT_TIMESTAMP,
                   error_message = %s WHERE run_id = %s""", (status, message, run_id),
            )
        logging.info("stage=finish mode=%s status=%s", args.mode, status)
    return 0 if status == "success" else 1


if __name__ == "__main__":
    args = parse_arguments()
    try:
        exit_code = run(args)
    except Exception as error:
        logging.error("stage=startup error=%s", safe_error(error))
        exit_code = 1
    raise SystemExit(exit_code)
