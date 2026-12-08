from pathlib import Path
import requests
from html.parser import HTMLParser
import re
import json
import time

raw_dir = Path(__file__).resolve().parents[1] / 'data' / 'raw'

sources = {
    'weather.json': 'https://archive-api.open-meteo.com/v1/archive?latitude=55.75&longitude=37.62&start_date=2025-01-01&end_date=2025-01-31&hourly=temperature_2m,relative_humidity_2m,precipitation,rain,snowfall,wind_speed_10m,weather_code&timezone=Europe%2FMoscow&models=era5',
    'calendar.json': 'https://xmlcalendar.ru/data/ru/2025/calendar.json'
}

base_url = 'https://msk1.ru'

class NewsParser(HTMLParser):
    def __init__(self, day):
        super().__init__()
        self.day = day
        self.pending = None
        self.news = []
        self.pages = set()
        self.expected_ids = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)

        if tag == 'a':
            path = (attrs.get('href') or '').removeprefix(base_url)
            page_match = re.fullmatch(rf'/text/{self.day}/page-(\d+)/', path)

            if page_match:
                self.pages.add(int(page_match.group(1)))

            match = re.fullmatch(rf'/text/([a-z0-9_-]+)/{self.day}/(\d+)/', path)

            if match:
                self.expected_ids.add(match.group(2))

            if 'data-announcement-title' in attrs:
                self.pending = None

                if match:
                    self.pending = {
                        'news_id': match.group(2),
                        'category': match.group(1),
                        'title': attrs['data-announcement-title'],
                        'source_url': base_url + path
                        }

        if 'data-announcement-date' in attrs and self.pending is not None:
            self.pending['publication_datetime'] = attrs['data-announcement-date']
            self.news.append(self.pending)
            self.pending = None

def get_day(day):
    news = []
    page = 1
    last_page = 1

    while page <= last_page:
        url = f'{base_url}/text/{day}/'
        if page > 1:
            url += f'page-{page}/'

        response = requests.get(url, timeout=30)
        response.raise_for_status()
        response.encoding = 'utf-8'

        parser = NewsParser(day)
        parser.feed(response.text)

        if not parser.news or {row['news_id'] for row in parser.news} != parser.expected_ids:
            raise ValueError(f'Ошибка извлечения публикаций: {url}')

        news.extend(parser.news)

        if parser.pages:
            last_page = max(last_page, max(parser.pages))

        page += 1
        time.sleep(1)

    if len(news) != len({row['news_id'] for row in news}):
        raise ValueError(f'Дубли публикаций за {day}')

    return news

def get_news():
    news = []

    for day in range(1, 32):
        news.extend(get_day(f'2025/01/{day:02d}'))

    file_path = raw_dir / 'news.json'
    file_path.write_text(json.dumps(news, ensure_ascii=False, indent=2), encoding='utf-8')

    print(f'Файл news.json сохранен. Всего публикаций: {len(news)}')

def main():
    raw_dir.mkdir(parents=True, exist_ok=True)

    for filename, url in sources.items():
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        response.json()

        file_path = raw_dir / filename
        file_path.write_bytes(response.content)

        print(f'Файл {filename} сохранен')

    get_news()

if __name__ == '__main__':
    main()