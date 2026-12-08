from pathlib import Path
import requests

raw_dir = Path(__file__).resolve().parents[1] / 'data' / 'raw'

sources = {
    'weather.json': 'https://archive-api.open-meteo.com/v1/archive?latitude=55.75&longitude=37.62&start_date=2025-01-01&end_date=2025-01-31&hourly=temperature_2m,relative_humidity_2m,precipitation,rain,snowfall,wind_speed_10m,weather_code&timezone=Europe%2FMoscow&models=era5',
    'calendar.json': 'https://xmlcalendar.ru/data/ru/2025/calendar.json'
}

def main():
    raw_dir.mkdir(parents=True, exist_ok=True)

    for filename, url in sources.items():
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        response.json()

        file_path = raw_dir / filename
        file_path.write_bytes(response.content)

        print(f'Файл {filename} сохранен')

if __name__ == '__main__':
    main()