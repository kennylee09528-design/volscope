"""Read the aggregated stock discussion leaderboard from ApeWisdom on demand."""
import asyncio
import re
import time

import httpx

ENDPOINT = "https://apewisdom.io/api/v1.0/filter/all-stocks/page/1"
CACHE_SECONDS = 1800
RETRY_SECONDS = 60
last_success = None
next_attempt = 0.0
lock = asyncio.Lock()


def count(value):
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and len(value) <= 15 and value.isascii() and value.isdigit():
        return int(value)
    return None


def leaderboard(body):
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        raise ValueError("Invalid leaderboard")
    by_rank = {}
    for item in body["results"]:
        if not isinstance(item, dict):
            continue
        rank = count(item.get("rank"))
        ticker = item.get("ticker")
        mentions = count(item.get("mentions"))
        if not rank or mentions is None or not isinstance(ticker, str) or not re.fullmatch(r"[A-Z0-9.^/-]{1,20}", ticker):
            continue
        by_rank[rank] = dict(rank=rank, ticker=ticker, mentions=mentions,
                             previousMentions=count(item.get("mentions_24h_ago")),
                             previousRank=count(item.get("rank_24h_ago")) or None)
    if not by_rank:
        raise ValueError("Empty leaderboard")
    return [by_rank[rank] for rank in sorted(by_rank)[:20]]


async def fetch_rows():
    async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        response = await client.get(ENDPOINT, headers={"User-Agent": "Volscope/1.0", "Accept": "application/json"})
        response.raise_for_status()
        return leaderboard(response.json())


async def snapshot():
    global last_success, next_attempt
    async with lock:
        if time.monotonic() >= next_attempt:
            try:
                rows = await fetch_rows()
            except (httpx.HTTPError, ValueError):
                next_attempt = time.monotonic() + RETRY_SECONDS
            else:
                last_success = {"fetchedAt": int(time.time()), "rows": rows}
                next_attempt = time.monotonic() + CACHE_SECONDS
        if not last_success or time.time() - last_success["fetchedAt"] > 86400:
            return None
        return {**last_success, "stale": time.time() - last_success["fetchedAt"] >= CACHE_SECONDS}
