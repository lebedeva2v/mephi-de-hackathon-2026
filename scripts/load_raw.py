import os
from pathlib import Path
import psycopg
from dotenv import load_dotenv
import json

project_dir = Path(__file__).resolve().parents[1]
load_dotenv(project_dir / '.env')

def main():
    with psycopg.connect(
        host=os.getenv('DB_HOST'),
        port=os.getenv('DB_PORT'),
        dbname=os.getenv('DB_NAME'),
        user=os.getenv('DB_USER'),
        password=os.getenv('DB_PASSWORD')
    ) as conn:
        ddl = (project_dir / 'sql' / 'create_raw.sql').read_text(encoding='utf-8')
        conn.execute(ddl)

        conn.execute('TRUNCATE TABLE raw.network_kpi;')
        with conn.cursor() as cur:
            with cur.copy('''
                COPY raw.network_kpi(
                timestamp,
                tower_id,
                users_connected,
                download_speed,
                upload_speed,
                latency,
                weather,
                congestion)
                FROM STDIN WITH (FORMAT CSV, HEADER true)
                ''') as copy:
                file_path = project_dir / 'data' / 'raw' / 'Telecom_Network_Data_Data_Engineer.csv'
                with file_path.open('rb') as file:
                    copy.write(file.read())

        conn.execute('TRUNCATE TABLE raw.weather;')
        file_path = project_dir / 'data' / 'raw' / 'weather.json'
        with file_path.open('r', encoding='utf-8') as file:
            weather = json.load(file)['hourly']
        with conn.cursor() as cur:
            with cur.copy('''
                COPY raw.weather(
                time,
                temperature_2m,
                relative_humidity_2m,
                precipitation,
                rain,
                snowfall,
                wind_speed_10m,
                weather_code)
                FROM STDIN
                ''') as copy:
                for row in zip(
                    weather['time'],
                    weather['temperature_2m'],
                    weather['relative_humidity_2m'],
                    weather['precipitation'],
                    weather['rain'],
                    weather['snowfall'],
                    weather['wind_speed_10m'],
                    weather['weather_code'],
                    strict=True):
                    copy.write_row(row)

        conn.execute('TRUNCATE TABLE raw.calendar;')
        file_path = project_dir / 'data' / 'raw' / 'calendar.json'
        with file_path.open('r', encoding='utf-8') as file:
            calendar = json.load(file)
        with conn.cursor() as cur:
            with cur.copy('''
                COPY raw.calendar(
                year,
                month,
                days)
                FROM STDIN
                ''') as copy:
                for month in calendar['months']:
                    copy.write_row((
                        calendar['year'],
                        month['month'],
                        month['days']))

        conn.execute('TRUNCATE TABLE raw.news;')
        file_path = project_dir / 'data' / 'raw' / 'news.json'
        with file_path.open('r', encoding='utf-8') as file:
            news = json.load(file)
        with conn.cursor() as cur:
            with cur.copy('''
                COPY raw.news(
                news_id,
                category,
                title,
                publication_datetime,
                source_url)
                FROM STDIN
                ''') as copy:
                for row in news:
                    copy.write_row((
                        row['news_id'],
                        row['category'],
                        row['title'],
                        row['publication_datetime'],
                        row['source_url']))

    print('RAW-таблицы созданы')
    print('Сетевые KPI загружены')
    print('Погодные данные загружены')
    print('Производственный календарь загружен')
    print('Новостные данные загружены')

if __name__ == '__main__':
    main()

