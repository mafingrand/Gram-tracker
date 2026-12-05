import os
import time
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]                      # @channel или -100...
INTERVAL = int(os.getenv("INTERVAL", "120"))         # секунды
COIN_ID = os.getenv("COIN_ID", "the-open-network")   # id на CoinGecko
PAIR = os.getenv("PAIR", "GRAM-USDT")  # пара на биржах (после ребрендинга TON -> GRAM)
MODE = os.getenv("MODE", "send")                     # send = новое сообщение, edit = редактировать одно
DECIMALS = int(os.getenv("DECIMALS", "2"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("price-bot")
TG = f"https://api.telegram.org/bot{BOT_TOKEN}"


def price_coingecko():
    r = requests.get(
        "https://api.coingecko.com/api/v3/simple/price",
        params={"ids": COIN_ID, "vs_currencies": "usd"},
        timeout=10,
    )
    r.raise_for_status()
    return float(r.json()[COIN_ID]["usd"])


def price_okx():
    r = requests.get(
        "https://www.okx.com/api/v5/market/ticker",
        params={"instId": PAIR},
        timeout=10,
    )
    r.raise_for_status()
    return float(r.json()["data"][0]["last"])


def price_kucoin():
    r = requests.get(
        "https://api.kucoin.com/api/v1/market/orderbook/level1",
        params={"symbol": PAIR},
        timeout=10,
    )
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


def get_price():
    for source in (price_okx, price_kucoin, price_gateio, price_coingecko):
        try:
            return source()
        except Exception as e:
            log.warning("%s не сработал: %s", source.__name__, e)
    raise RuntimeError("Все источники цены недоступны")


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
    message_id = None
    last_text = None
    while True:
        try:
            text = f"{get_price():.{DECIMALS}f}$"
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
            log.info("Отправлено: %s", text)
        except Exception as e:
            log.error("Ошибка цикла: %s", e)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
