"""Конвертер сумм: отвечает на сообщения вида 1$, 100р, 5*, 1★, 1т, 1г, 1 бакс
и на inline-запросы (@твой_бот 1т). Работает вместе с постингом цены в канал."""
import os
import re
import json
import time
import logging
import requests

log = logging.getLogger("inline")

STAR_USD = float(os.getenv("STAR_USD", "0.015"))   # примерная цена 1 Telegram Star в $
LINK_URL = os.getenv("LINK_URL", "")               # ссылка для кнопки (твой канал)
LINK_TEXT = os.getenv("LINK_TEXT", "📊 Анализ рынка / live-курс")

# ---------- распознавание суммы и валюты ----------
# точное совпадение
UNITS_EXACT = {
    "GRAM": {"т", "г", "gram", "grams", "ton", "tons", "тон", "грам", "грамм", "гр", "toncoin", "тонкоин", "💎"},
    "USD": {"$", "usd", "usdt", "дол", "долл", "бакс", "баксов", "бакса", "баксы", "доллар", "доллара",
            "долларов", "доллары", "dollar", "dollars", "зелени", "💵"},
    "RUB": {"р", "руб", "₽", "rub", "рублей", "рубля", "рубль", "рубли", "р.", "руб."},
    "UAH": {"грн", "₴", "uah", "гривна", "гривен", "гривны", "гривну", "гривня", "гривень", "гривні"},
    "KZT": {"₸", "kzt", "тенге", "тг", "тнг"},
    "STARS": {"*", "★", "⭐", "star", "stars", "старс", "старсов", "звезд", "звезда", "звезды", "звёзд", "звёзды", "звезду", "✨"},
}
UNIT_LOOKUP = {u: code for code, units in UNITS_EXACT.items() for u in units}

NUM = r"\d{1,3}(?:[ _\u00a0]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
PATTERN = re.compile(rf"^\s*(?P<pre>[$₽₴₸★⭐*])?\s*(?P<num>{NUM})\s*(?P<mult>[кk]{{1,2}}(?![а-яa-z]))?\s*(?P<unit>[^\d\s].*?)?\s*$", re.I)

LABELS = {"GRAM": "GRAM", "USD": "$", "RUB": "₽", "UAH": "₴", "KZT": "₸", "STARS": "★"}


def parse(text, default_unit=None):
    """Возвращает (сумма, код_валюты) или None."""
    m = PATTERN.match(text or "")
    if not m:
        return None
    raw = re.sub(r"[ _\u00a0]", "", m.group("num")).replace(",", ".")
    try:
        amount = float(raw)
    except ValueError:
        return None
    mult = m.group("mult")
    if mult:
        amount *= 1000 ** len(mult)
    unit = (m.group("unit") or m.group("pre") or "").strip().lower().rstrip("!?.,")
    code = UNIT_LOOKUP.get(unit)
    if code is None and unit:
        for stem, c in (("бакс", "USD"), ("доллар", "USD"), ("долар", "USD"), ("рубл", "RUB"),
                        ("гривн", "UAH"), ("гривен", "UAH"), ("тенг", "KZT"), ("звезд", "STARS"),
                        ("звёзд", "STARS"), ("грам", "GRAM")):
            if unit.startswith(stem):
                code = c
                break
    if code is None:
        if unit:
            return None          # неизвестное слово после числа: не отвечаем
        code = default_unit
        if code is None:
            return None
    if not (0 < amount < 1e15):
        return None
    return amount, code


# ---------- расчёт ----------
def fmt(x, decimals):
    s = f"{x:,.{decimals}f}".replace(",", " ")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def to_usd(amount, code, price_usd, rates):
    if code == "GRAM":
        return amount * price_usd
    if code == "USD":
        return amount
    if code == "STARS":
        return amount * STAR_USD
    if not rates or code not in rates:
        return None
    return amount / rates[code]


def build_text(amount, code, price_usd, rates):
    usd = to_usd(amount, code, price_usd, rates)
    if usd is None:
        return None, None
    gram = usd / price_usd
    sep = " " if code == "GRAM" else ""
    lines = [f"🔄 <b>Конвертация {fmt(amount, 4)}{sep}{LABELS[code]}:</b>"]
    lines.append(f"• <b>GRAM</b> 💎: {fmt(gram, 4)}")
    lines.append(f"• <b>USDT</b> 💵: {fmt(usd, 3)}")
    lines.append(f"• <b>STARS</b> ⭐: {fmt(usd / STAR_USD, 0)}")
    if rates:
        for c, flag, dec in (("RUB", "🇷🇺", 2), ("UAH", "🇺🇦", 2), ("KZT", "🇰🇿", 1)):
            if c in rates:
                lines.append(f"• <b>{c}</b> {flag}: {fmt(usd * rates[c], dec)}")
    return "\n".join(lines), gram


def keyboard():
    if LINK_URL:
        return {"inline_keyboard": [[{"text": LINK_TEXT, "url": LINK_URL}]]}
    return None


HELP = (
    "Пришли сумму с валютой, и я посчитаю в GRAM, USDT, Stars и валютах:\n"
    "<code>1$</code>  <code>100р</code>  <code>5*</code>  <code>1★</code>  <code>1т</code>  "
    "<code>1г</code>  <code>10 бакс</code>  <code>500 грн</code>  <code>2000 тг</code>\n\n"
    "Работает и в любом чате: <code>@имя_бота 1т</code>"
)


# ---------- Telegram ----------
def handle_inline(api, iq, get_price_usd, get_fiat_rates):
    parsed = parse(iq.get("query", ""), default_unit="GRAM") or (1.0, "GRAM")
    amount, code = parsed
    text, gram = build_text(amount, code, get_price_usd(), get_fiat_rates())
    if not text:
        return
    usd_line = text.split("\n")[2].split(": ")[1]
    result = {
        "type": "article",
        "id": str(int(time.time() * 1000)),
        "title": f"{fmt(amount, 4)} {LABELS[code]} ≈ {usd_line} USDT",
        "description": "Тапни — отправить в чат",
        "input_message_content": {"message_text": text, "parse_mode": "HTML"},
    }
    kb = keyboard()
    if kb:
        result["reply_markup"] = kb
    requests.post(f"{api}/answerInlineQuery",
                  data={"inline_query_id": iq["id"], "results": json.dumps([result]), "cache_time": 5},
                  timeout=10)


def handle_message(api, msg, get_price_usd, get_fiat_rates):
    text = (msg.get("text") or "").strip()
    chat_id = msg["chat"]["id"]
    if text.startswith("/start") or text.startswith("/help"):
        reply, kb = HELP, keyboard()
    else:
        parsed = parse(text)           # в обычных сообщениях валюта обязательна
        if not parsed:
            return
        out, _ = build_text(parsed[0], parsed[1], get_price_usd(), get_fiat_rates())
        if not out:
            return
        reply, kb = out, keyboard()
    data = {"chat_id": chat_id, "text": reply, "parse_mode": "HTML",
            "reply_parameters": json.dumps({"message_id": msg["message_id"], "allow_sending_without_reply": True})}
    if kb:
        data["reply_markup"] = json.dumps(kb)
    requests.post(f"{api}/sendMessage", data=data, timeout=10)


def run(bot_token, get_price_usd, get_fiat_rates):
    api = f"https://api.telegram.org/bot{bot_token}"
    offset = 0
    log.info("Режим конвертера запущен")
    while True:
        try:
            r = requests.get(f"{api}/getUpdates",
                             params={"offset": offset, "timeout": 25,
                                     "allowed_updates": '["inline_query","message"]'},
                             timeout=35)
            data = r.json()
            if not data.get("ok"):
                log.error("getUpdates: %s", data)
                time.sleep(5)
                continue
            for upd in data["result"]:
                offset = upd["update_id"] + 1
                try:
                    if upd.get("inline_query"):
                        handle_inline(api, upd["inline_query"], get_price_usd, get_fiat_rates)
                    elif upd.get("message"):
                        handle_message(api, upd["message"], get_price_usd, get_fiat_rates)
                except Exception as e:
                    log.error("обработка апдейта: %s", e)
        except Exception as e:
            log.error("цикл конвертера: %s", e)
            time.sleep(5)
