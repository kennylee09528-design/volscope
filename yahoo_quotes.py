"""Timestamped Yahoo Finance quotes."""
import asyncio
import json
import math
import time
from urllib.parse import quote

from urllib.request import Request, urlopen

SYMBOLS = {"vix": "^VIX", "vix9d": "^VIX9D", "vix3m": "^VIX3M",
           "vvix": "^VVIX", "skew": "^SKEW", "nvda": "NVDA"}
CACHE_SECONDS = 180
MAX_AGE = 3600


def market_quote(body, symbol, clock):
    chart = body["chart"]
    if chart.get("error") or not chart.get("result"):
        raise ValueError("没有行情")
    meta = chart["result"][0]["meta"]
    if meta.get("symbol") != symbol:
        raise ValueError("标的不匹配")
    price, timestamp = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if type(price) not in (float, int) or not math.isfinite(price) or abs(price) >= 1e12:
        raise ValueError("没有有效报价")
    if price <= 0 and symbol not in {"CL=F", "^TNX"}:
        raise ValueError("没有有效报价")
    if type(timestamp) is not int or not 0 < timestamp <= clock:
        raise ValueError("没有有效的行情时间")
    prior = meta.get("chartPreviousClose")
    if type(prior) not in (float, int) or not math.isfinite(prior) or prior <= 0:
        prior = None
    return {"value": price, "prior": prior, "at": timestamp, "source": "Yahoo Finance · " + symbol,
            "frequency": "unverified"}


def fetch_one(symbol):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe="") + "?range=1d&interval=1d"
    request = Request(url, headers={"User-Agent":"Volscope/1.0", "Accept":"application/json"})
    try:
        with urlopen(request, timeout=8) as reply:
            return market_quote(json.load(reply), symbol, int(time.time()))
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


slots = asyncio.Semaphore(2)


async def fetch_limited(symbol):
    async with slots:
        return await asyncio.to_thread(fetch_one, symbol)


async def fetch_snapshot():
    results = await asyncio.gather(*(fetch_limited(symbol) for symbol in SYMBOLS.values()))
    quotes = {key: row for key, row in zip(SYMBOLS, results) if row is not None}
    missing = [symbol for key, symbol in SYMBOLS.items() if key not in quotes]
    for key, a, b in (("v9","vix9d","vix"), ("v3","vix","vix3m")):
        x, y = quotes.get(a), quotes.get(b)
        if x and y and abs(x["at"] - y["at"]) <= 90:
            quotes[key] = {"value": x["value"]/y["value"], "at": min(x["at"], y["at"]),
                           "source": "Yahoo Finance · "+SYMBOLS[a]+"/"+SYMBOLS[b],
                           "frequency": "unverified"}
    quotes.pop("vix9d",None)
    quotes.pop("vix3m",None)
    return {"items":quotes, "unavailable":missing, "asOf":int(time.time()), "historical":False}


_cache = None
_fetched = 0.0
_lock = asyncio.Lock()


async def snapshot():
    global _cache, _fetched
    async with _lock:
        if _cache is None or time.monotonic()-_fetched >= CACHE_SECONDS:
            _cache = await fetch_snapshot()
            _fetched = time.monotonic()
        clock = int(time.time())
        return {**_cache, "items":{k:{**v, "stale":clock-v["at"]>MAX_AGE} for k,v in _cache["items"].items()}}

# Macro symbols use the same concurrency limit.
MACRO = [
    ("^GSPC", "标普 500", "点"), ("^NDX", "纳斯达克 100", "点"),
    ("^DJI", "道琼斯工业平均指数", "点"), ("^VIX", "VIX", "点"),
    ("^TNX", "美国十年期国债收益率", "%"), ("DX-Y.NYB", "美元指数", "点"),
    ("GC=F", "黄金期货", "美元/盎司"), ("CL=F", "WTI 原油期货", "美元/桶"),
]
_macro_lock = asyncio.Lock()
_macro_cache = {}
_macro_failed = set()
_macro_last_fetch = None
_macro_fetched_at = None


async def macro_snapshot():
    global _macro_last_fetch, _macro_fetched_at, _macro_failed
    async with _macro_lock:
        if _macro_last_fetch is None or time.monotonic() - _macro_last_fetch >= 300:
            fresh = await asyncio.gather(*(fetch_limited(symbol) for symbol, _, _ in MACRO))
            _macro_failed = set()
            for (symbol, _, _), quote in zip(MACRO, fresh):
                if quote is None:
                    _macro_failed.add(symbol)
                else:
                    _macro_cache[symbol] = quote
            _macro_last_fetch = time.monotonic()
            _macro_fetched_at = int(time.time())
        return {"fetchedAt": _macro_fetched_at, "rows": [
            {"symbol": symbol, "name": name, "unit": unit, "quote": _macro_cache.get(symbol),
             "fetchFailed": symbol in _macro_failed}
            for symbol, name, unit in MACRO
        ]}
