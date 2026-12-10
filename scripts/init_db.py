"""Создание согласованных таблиц без удаления существующих данных"""

from db import PROJECT_DIR, get_connection, safe_error


DDL_FILES = (
    "create_layers.sql",
    "create_service_tables.sql",
    "create_clean.sql",
    "create_quarantine.sql",
)


def init_database(include_marts=False):
    files = list(DDL_FILES)
    if include_marts:
        files.append("create_marts.sql")

    with get_connection() as conn:
        for filename in files:
            path = PROJECT_DIR / "sql" / filename
            conn.execute(path.read_text(encoding="utf-8"))
            print(f"Выполнен sql/{filename}")
    # При успешном выходе из with все DDL фиксируются вместе, при исключении - откатываются.


if __name__ == "__main__":
    try:
        init_database()
        print("Схемы и таблицы подготовлены.")
    except Exception as error:
        print(safe_error(error))
        raise SystemExit(1)
