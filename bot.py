import os
import time
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests
from dotenv import load_dotenv
import inline

load_dotenv()

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]                      # @channel или -100...
INTERVAL = int(os.getenv("INTERVAL", "120"))         # секунды
COIN_ID = os.getenv("COIN_ID", "the-open-network")   # id на CoinGecko (запасной источник)
PAIR = os.getenv("PAIR", "GRAM-USDT")                # пара на биржах
MODE = os.getenv("MODE", "send")                     # send = новое сообщение, edit = редактировать одно
FIAT_TTL = int(os.getenv("FIAT_TTL", "1800"))        # как часто обновлять курсы валют (сек)
TITLE = os.getenv("TITLE", "💎 GRAM")

# код валюты, флаг, символ, знаков после запятой
CURRENCIES = [
    ("USD", "🇺🇸", "$", 3),
    ("RUB", "🇷🇺", "₽", 2),
    ("UAH", "🇺🇦", "₴", 2),
    ("KZT", "🇰🇿", "₸", 1),
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("price-bot")
TG = f"https://api.telegram.org/bot{BOT_TOKEN}"


# ---------- цена GRAM в долларах ----------
def price_okx():
    r = requests.get("https://www.okx.com/api/v5/market/ticker", params={"instId": PAIR}, timeout=10)
    r.raise_for_status()
    return float(r.json()["data"][0]["last"])


def price_kucoin():
    r = requests.get("https://api.kucoin.com/api/v1/market/orderbook/level1", params={"symbol": PAIR}, timeout=10)
    r.raise_for_status()
    return float(r.json()["data"]["price"])


def price_gateio():
    r = requests.get(
        "https://api.gateio.ws/api/v4/spot/tickers",
        params={"currency_pair": PAIR.replace("-", "_")},
        timeout=10,
    )
    r.raise_for_status()
    return float(r.json()[0]["last"])


def price_coingecko():
    r = requests.get(
        "https://api.coingecko.com/api/v3/simple/price",
        params={"ids": COIN_ID, "vs_currencies": "usd"},
        timeout=10,
    )
    r.raise_for_status()
    return float(r.json()[COIN_ID]["usd"])


def _fetch_price_usd():
    for source in (price_okx, price_kucoin, price_gateio, price_coingecko):
        try:
            return source()
        except Exception as e:
            log.warning("%s не сработал: %s", source.__name__, e)
    raise RuntimeError("Все источники цены недоступны")


_price_cache = {"v": None, "t": 0}
_price_lock = threading.Lock()


def get_price_usd():
    # кэш на 20 сек: inline-запросы отвечают мгновенно, а при сбое источников берётся последняя цена
    with _price_lock:
        now = time.time()
        if _price_cache["v"] is not None and now - _price_cache["t"] < 20:
            return _price_cache["v"]
        try:
            _price_cache.update(v=_fetch_price_usd(), t=now)
        except Exception:
            if _price_cache["v"] is None or now - _price_cache["t"] > 900:
                raise
        return _price_cache["v"]


# ---------- курсы валют к доллару ----------
def fiat_er_api():
    r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=10)
    r.raise_for_status()
    return r.json()["rates"]


def fiat_fawaz():
    r = requests.get(
        "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.json",
        timeout=10,
    )
    r.raise_for_status()
    return {k.upper(): v for k, v in r.json()["usd"].items()}


_fiat_cache = {"rates": None, "time": 0}


def get_fiat_rates():
    now = time.time()
    if _fiat_cache["rates"] and now - _fiat_cache["time"] < FIAT_TTL:
        return _fiat_cache["rates"]
    for source in (fiat_er_api, fiat_fawaz):
        try:
            rates = source()
            if all(c[0] in rates for c in CURRENCIES):
                _fiat_cache.update(rates=rates, time=now)
                return rates
        except Exception as e:
            log.warning("%s не сработал: %s", source.__name__, e)
    return _fiat_cache["rates"]  # старые курсы или None


def build_message(price_usd):
    rates = get_fiat_rates()
    lines = [TITLE]
    for code, flag, symbol, decimals in CURRENCIES:
        if code == "USD":
            value = price_usd
        elif rates and code in rates:
            value = price_usd * rates[code]
        else:
            continue
        lines.append(f"{flag} {value:,.{decimals}f}{symbol}".replace(",", " "))
    return "\n".join(lines)


# ---------- Telegram ----------
def tg_call(method, **data):
    r = requests.post(f"{TG}/{method}", data=data, timeout=10)
    if r.status_code == 429:  # лимит Telegram
        wait = r.json().get("parameters", {}).get("retry_after", 5)
        log.warning("Telegram просит подождать %s сек", wait)
        time.sleep(wait)
        r = requests.post(f"{TG}/{method}", data=data, timeout=10)
    return r.json()


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def start_health_server():
    # Нужен только для бесплатного Web Service на Render (он требует открытый порт).
    port = os.getenv("PORT")
    if port:
        server = HTTPServer(("0.0.0.0", int(port)), Health)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        log.info("Health-сервер на порту %s", port)


def main():
    start_health_server()
    if os.getenv("INLINE", "1") == "1":
        threading.Thread(
            target=inline.run, args=(BOT_TOKEN, get_price_usd, get_fiat_rates), daemon=True
        ).start()
    message_id = None
    last_text = None
    while True:
        try:
            text = build_message(get_price_usd())
            if MODE == "edit" and message_id:
                if text != last_text:  # Telegram ругается, если текст не изменился
                    res = tg_call("editMessageText", chat_id=CHAT_ID, message_id=message_id, text=text)
                    if not res.get("ok"):
                        log.error("edit: %s", res)
                        message_id = None
            else:
                res = tg_call("sendMessage", chat_id=CHAT_ID, text=text)
                if res.get("ok"):
                    message_id = res["result"]["message_id"]
                else:
                    log.error("send: %s", res)
            last_text = text
            log.info("Отправлено: %s", text.replace("\n", " | "))
        except Exception as e:
            log.error("Ошибка цикла: %s", e)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
