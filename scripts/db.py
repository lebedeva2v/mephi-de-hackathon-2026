"""Общее подключение к PostgreSQL. Пароль читается только из окружения/.env"""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv


PROJECT_DIR = Path(__file__).resolve().parents[1]


def get_connection(autocommit=False):
    load_dotenv(PROJECT_DIR / ".env")
    names = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")
    missing = [name for name in names if not os.getenv(name)]
    if missing:
        raise ValueError("Не заполнены настройки: " + ", ".join(missing))

    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=os.environ["DB_PORT"],
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        connect_timeout=10,
        options="-c timezone=Europe/Moscow",
        autocommit=autocommit,
    )

"""Формирование сообщения об ошибке и маскировка пароля БД"""
def safe_error(error):
    message = str(error)
    password = os.getenv("DB_PASSWORD")
    if password:
        message = message.replace(password, "***")
    return f"{type(error).__name__}: {message}"


if __name__ == "__main__":
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT current_database(), current_user, current_setting('TimeZone')"
            ).fetchone()
        print(f"Подключение работает. БД: {row[0]}; пользователь: {row[1]}; пояс: {row[2]}")
    except Exception as error:
        print(safe_error(error))
        raise SystemExit(1)
