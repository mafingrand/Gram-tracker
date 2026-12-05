"""Конвертер сумм: отвечает на сообщения вида 1$, 100р, 5*, 1★, 1т, 1г, 1 бакс, 50 eur, 100 try
и на inline-запросы (@твой_бот 1т). Поддерживает все валюты мира (то, что отдаёт API курсов)."""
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
# какие валюты показывать в обычном (коротком) ответе
DEFAULT_CODES = [c.strip().upper() for c in os.getenv("DEFAULT_CODES", "RUB,UAH,KZT").split(",") if c.strip()]

# ---------- все валюты мира (ISO 4217, действующие) ----------
WORLD = """AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD
CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD
HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD
MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR
RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH
UGX USD UYU UZS VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWL""".split()
FIRST = ["RUB", "UAH", "KZT", "EUR", "GBP", "CNY", "TRY", "PLN", "GEL", "BYN", "UZS", "AMD", "AZN", "KGS", "JPY", "INR", "AED"]
# коды, совпадающие с обычными словами: в обычных сообщениях на них не реагируем (в inline работают)
AMBIGUOUS = {"ALL", "TRY", "PEN", "CUP", "TOP", "BOB", "MAD", "SOS", "GEL", "LAK", "MOP", "ANG", "ERN"}

# ---------- распознавание суммы и валюты ----------
UNITS_EXACT = {
    "GRAM": {"т", "г", "gram", "grams", "ton", "tons", "тон", "грам", "грамм", "гр", "toncoin", "💎"},
    "USD": {"$", "usd", "usdt", "дол", "долл", "бакс", "баксов", "бакса", "баксы", "доллар", "доллара",
            "долларов", "доллары", "dollar", "dollars", "💵"},
    "RUB": {"р", "руб", "₽", "rub", "рублей", "рубля", "рубль", "рубли", "р.", "руб."},
    "UAH": {"грн", "₴", "uah", "гривна", "гривен", "гривны", "гривну", "гривня", "гривень", "гривні"},
    "KZT": {"₸", "kzt", "тенге", "тг", "тнг"},
    "STARS": {"*", "★", "⭐", "star", "stars", "старс", "старсов", "звезд", "звезда", "звезды", "звёзд", "звёзды", "звезду", "✨"},
    "EUR": {"€", "евро", "euro", "eur"},
    "GBP": {"£", "фунт", "фунтов", "фунта", "фунты", "gbp", "pound", "pounds"},
    "JPY": {"¥", "иена", "иен", "иены", "йена", "йен", "йены", "jpy", "yen"},
    "CNY": {"юань", "юаней", "юаня", "юани", "cny", "yuan", "rmb", "元"},
    "INR": {"₹", "рупия", "рупий", "рупии", "inr", "rupee", "rupees"},
    "TRY": {"₺", "лира", "лир", "лиры", "try"},
    "PLN": {"zł", "zl", "злотый", "злотых", "злотых", "злотые", "pln"},
    "CZK": {"kč", "kc", "czk"},
    "ILS": {"₪", "шекель", "шекелей", "шекеля", "ils"},
    "KRW": {"₩", "вона", "вон", "krw"},
    "THB": {"฿", "бат", "бата", "батов", "thb"},
    "VND": {"₫", "донг", "донгов", "vnd"},
    "NGN": {"₦", "найра", "найр", "ngn"},
    "PHP": {"₱", "песо", "php"},
    "BRL": {"r$", "реал", "реалов", "реала", "brl"},
    "AZN": {"₼", "манат", "манатов", "азн", "azn"},
    "GEL": {"₾", "лари", "gel"},
    "AMD": {"֏", "драм", "драмов", "amd"},
    "KGS": {"сом", "сомов", "сома", "kgs"},
    "UZS": {"сум", "сумов", "сума", "uzs"},
    "BYN": {"byn", "белруб"},
    "CHF": {"франк", "франков", "франка", "chf"},
    "AED": {"дирхам", "дирхамов", "aed"},
    "ZAR": {"рэнд", "ранд", "zar"},
}
UNIT_LOOKUP = {u: code for code, units in UNITS_EXACT.items() for u in units}
WORLD_SET = set(WORLD)

NUM = r"\d{1,3}(?:[ _\u00a0]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
PRE = "$₽₴₸★⭐*€£¥₹₺₪₩฿₫₦₱₼₾֏"
PATTERN = re.compile(
    rf"^\s*(?P<pre>[{re.escape(PRE)}])?\s*(?P<num>{NUM})\s*(?P<mult>[кk]{{1,2}}(?![а-яa-z]))?\s*(?P<unit>[^\d\s].*?)?\s*$",
    re.I,
)
FULL_WORDS = {"все", "всё", "full", "world", "мир"}


def parse(text, default_unit=None, strict=False):
    """Возвращает (сумма, код_валюты, показать_все) или None. strict=True: для обычных сообщений."""
    text = (text or "").strip()
    full = False
    parts = text.rsplit(None, 1)
    if len(parts) == 2 and parts[1].lower() in FULL_WORDS:
        text, full = parts[0], True
    m = PATTERN.match(text)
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
        up = unit.upper()
        if up in WORLD_SET:
            if strict and up in AMBIGUOUS:
                return None
            code = up
    if code is None and unit:
        for stem, c in (("бакс", "USD"), ("доллар", "USD"), ("долар", "USD"), ("рубл", "RUB"),
                        ("гривн", "UAH"), ("гривен", "UAH"), ("тенг", "KZT"), ("звезд", "STARS"),
                        ("звёзд", "STARS"), ("грам", "GRAM"), ("евро", "EUR"), ("фунт", "GBP"),
                        ("юан", "CNY"), ("злот", "PLN"), ("шекел", "ILS"), ("рупи", "INR")):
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
    return amount, code, full


# ---------- расчёт ----------
def fmt(x, decimals):
    s = f"{x:,.{decimals}f}".replace(",", " ")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def auto(x):
    a = abs(x)
    d = 0 if a >= 100000 else 1 if a >= 1000 else 2 if a >= 1 else 4 if a >= 0.01 else 6
    return fmt(x, d)


FLAG_OVERRIDE = {"EUR": "🇪🇺", "ANG": "🇨🇼", "XAF": "🌍", "XOF": "🌍", "XCD": "🏝", "XPF": "🏝"}


def flag(code):
    if code in FLAG_OVERRIDE:
        return FLAG_OVERRIDE[code]
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in code[:2])


SYMBOL = {"USD": "$", "RUB": "₽", "UAH": "₴", "KZT": "₸", "STARS": "★"}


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


def head(amount, code, price_usd, rates, title):
    usd = to_usd(amount, code, price_usd, rates)
    if usd is None:
        return None, None
    gram = usd / price_usd
    label = SYMBOL.get(code, code) if code != "GRAM" else " GRAM"
    if code not in SYMBOL and code != "GRAM":
        label = f" {code}"
    lines = [f"{title} <b>{fmt(amount, 4)}{label}:</b>",
             f"• <b>GRAM</b> 💎: {fmt(gram, 4)}",
             f"• <b>USDT</b> 💵: {fmt(usd, 3)}",
             f"• <b>STARS</b> ⭐: {fmt(usd / STAR_USD, 0)}"]
    return lines, usd


def build_text(amount, code, price_usd, rates):
    """Короткий ответ."""
    lines, usd = head(amount, code, price_usd, rates, "🔄 Конвертация")
    if lines is None:
        return None, None
    codes = list(dict.fromkeys(DEFAULT_CODES + ([code] if code in WORLD_SET else [])))
    for c in codes:
        if rates and c in rates:
            lines.append(f"• <b>{c}</b> {flag(c)}: {auto(usd * rates[c])}")
    return "\n".join(lines), usd


def build_full(amount, code, price_usd, rates):
    """Все валюты мира."""
    lines, usd = head(amount, code, price_usd, rates, "🌍 Все валюты:")
    if lines is None or not rates:
        return None
    avail = [c for c in WORLD if c in rates]
    order = [c for c in FIRST if c in avail] + sorted(c for c in avail if c not in FIRST)
    lines.append("")
    for c in order:
        lines.append(f"{flag(c)} {c}: {auto(usd * rates[c])}")
    return "\n".join(lines)


def chunks(text, limit=4000):
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur)
    return out


def keyboard():
    if LINK_URL:
        return {"inline_keyboard": [[{"text": LINK_TEXT, "url": LINK_URL}]]}
    return None


HELP = (
    "Пришли сумму с валютой, и я посчитаю в GRAM, USDT, Stars и других валютах:\n"
    "<code>1$</code>  <code>100р</code>  <code>5*</code>  <code>1★</code>  <code>1т</code>  "
    "<code>1г</code>  <code>10 бакс</code>  <code>500 грн</code>  <code>2000 тг</code>  "
    "<code>50 eur</code>  <code>1000 ¥</code>\n\n"
    "Любая валюта мира: код из 3 букв (<code>100 try</code>, <code>20 pln</code>, <code>5 gbp</code>).\n"
    "Добавь слово <b>все</b>, чтобы увидеть все валюты: <code>1т все</code>\n\n"
    "Работает и в любом чате: <code>@имя_бота 1т</code>"
)


# ---------- Telegram ----------
def handle_inline(api, iq, get_price_usd, get_fiat_rates):
    amount, code, _ = parse(iq.get("query", ""), default_unit="GRAM") or (1.0, "GRAM", False)
    price, rates = get_price_usd(), get_fiat_rates()
    text, usd = build_text(amount, code, price, rates)
    if not text:
        return
    kb = keyboard()
    stamp = str(int(time.time() * 1000))
    results = [{
        "type": "article", "id": stamp + "a",
        "title": f"{fmt(amount, 4)} {SYMBOL.get(code, code)} ≈ {fmt(usd, 3)} USDT",
        "description": "Тапни — отправить в чат",
        "input_message_content": {"message_text": text, "parse_mode": "HTML"},
    }]
    full = build_full(amount, code, price, rates)
    if full:
        results.append({
            "type": "article", "id": stamp + "b",
            "title": "🌍 Все валюты мира",
            "description": "Полный список курсов",
            "input_message_content": {"message_text": chunks(full, 4000)[0], "parse_mode": "HTML"},
        })
    if kb:
        for r in results:
            r["reply_markup"] = kb
    requests.post(f"{api}/answerInlineQuery",
                  data={"inline_query_id": iq["id"], "results": json.dumps(results), "cache_time": 5},
                  timeout=10)


def send(api, chat_id, text, reply_to=None, kb=None):
    data = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if reply_to:
        data["reply_parameters"] = json.dumps({"message_id": reply_to, "allow_sending_without_reply": True})
    if kb:
        data["reply_markup"] = json.dumps(kb)
    requests.post(f"{api}/sendMessage", data=data, timeout=10)


def handle_message(api, msg, get_price_usd, get_fiat_rates):
    text = (msg.get("text") or "").strip()
    chat_id, mid = msg["chat"]["id"], msg["message_id"]
    if text.startswith("/start") or text.startswith("/help"):
        send(api, chat_id, HELP, mid, keyboard())
        return
    parsed = parse(text, strict=True)      # в обычных сообщениях валюта обязательна
    if not parsed:
        return
    amount, code, full = parsed
    price, rates = get_price_usd(), get_fiat_rates()
    if full:
        out = build_full(amount, code, price, rates)
        if not out:
            return
        parts = chunks(out, 4000)
        for i, part in enumerate(parts):
            send(api, chat_id, part, mid if i == 0 else None, keyboard() if i == len(parts) - 1 else None)
    else:
        out, _ = build_text(amount, code, price, rates)
        if out:
            send(api, chat_id, out, mid, keyboard())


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
