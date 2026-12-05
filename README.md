# Бот цены для Telegram-канала

## 1. Подготовка
1. @BotFather -> /newbot -> получить BOT_TOKEN
2. Создать канал, добавить бота администратором (право публиковать)
3. CHAT_ID = @username канала (для приватного: -100xxxxxxxxxx)

## 2. Локальный запуск (проверка)
    pip install -r requirements.txt
    cp .env.example .env     # заполнить
    python bot.py

## 3. Запуск 24/7 на сервере (Ubuntu VPS)
    sudo mkdir -p /opt/gram-price-bot
    sudo cp bot.py requirements.txt .env /opt/gram-price-bot/
    cd /opt/gram-price-bot
    sudo apt install -y python3-venv
    sudo python3 -m venv venv
    sudo venv/bin/pip install -r requirements.txt
    sudo cp /path/to/gram-price-bot.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now gram-price-bot

Логи: `journalctl -u gram-price-bot -f`

## Заметки
- COIN_ID проверь на coingecko.com (id в адресе страницы монеты).
- API-ключи для цены не нужны (CoinGecko free + Binance public).

## Render

### Вариант Б: бесплатно (Web Service + UptimeRobot)
Бесплатный Web Service засыпает через 15 минут без запросов, поэтому его "будит" внешний пинг.
1. Залей папку в GitHub (репозиторий; .env НЕ заливать, он в .gitignore).
2. Render -> New -> Web Service -> выбери репозиторий.
3. Runtime: Python 3. Build: `pip install -r requirements.txt`. Start: `python bot.py`. Instance type: Free.
4. Environment: добавь BOT_TOKEN и CHAT_ID (остальные по желанию).
5. После деплоя скопируй адрес вида https://имя.onrender.com
6. uptimerobot.com -> Add monitor -> HTTP(s), URL = твой адрес, интервал 5 минут.

### Вариант А: платно $7/мес (надёжнее)
Render -> New -> Background Worker -> тот же репозиторий, Instance type: Starter.
Порт и UptimeRobot не нужны.
