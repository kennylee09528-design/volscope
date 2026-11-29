"""Generate a self-hosted dashboard. Run from the project directory with Python 3.10+."""
import asyncio
from contextlib import contextmanager
from datetime import datetime
import fcntl
from html import escape
import json
import logging
import os
from pathlib import Path
import tempfile

import daily_market
import liquidity
import macro_news
import social_heat
import yahoo_quotes

ROOT = Path(__file__).resolve().parent
DB = Path(daily_market.DB)
SITE = ROOT / 'site'
LABELS = {
    'vix': 'VIX · 30天', 'vvix': 'VVIX', 'skew': 'SKEW',
    'v9': 'VIX9D / VIX', 'v3': 'VIX / VIX3M', 'eq': 'VIXEQ / VIX',
    'dspx': 'DSPX', 'pe': '个股 Put/Call', 'pt': '全市场 Put/Call',
    'pi': '指数 Put/Call', 'nvda': 'NVDA 美元收盘价',
}
STYLE = """*{box-sizing:border-box}body{margin:auto;max-width:1000px;padding:28px 20px 64px;
background:#f3f6f7;color:#19313b;font:16px/1.55 system-ui,sans-serif}header{border-bottom:2px solid #24757b}
h1{font-size:clamp(27px,5vw,43px);margin:12px 0}h2{font-size:21px;margin:28px 0 8px}
a{color:#0d646b}section{padding:12px 18px;background:white;border:1px solid #d6e0e3;border-radius:8px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:8px 4px;
border-bottom:1px solid #e1e9ea}small{color:#49616a}li{margin:7px 0}input{width:65px}"""
WAIT = '<p>等待数据源返回记录。</p>'


def e(value):
    return escape(str(value), quote=True)


def page(title, body):
    return (f'<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(title)} · Volscope</title><style>{STYLE}</style></head>'
            f'<body><header><a href="index.html">Volscope</a><h1>{e(title)}</h1></header>{body}</body></html>')


def write(path, text):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.chmod(tmp, 0o644)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def table(headers, rows):
    if not rows:
        return WAIT
    head = ''.join(f'<th scope="col">{e(col)}</th>' for col in headers)
    body = ''.join('<tr>' + ''.join(f'<td>{e(v)}</td>' for v in row) + '</tr>' for row in rows)
    return f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def stamp(ts):
    return datetime.fromtimestamp(ts, daily_market.ET).strftime('%Y-%m-%d %H:%M ET') if ts else '时间未知'


def archive_page(snapshot):
    items = snapshot['items']
    rows = [(name, f"{items[key]['value']:.3f}", items[key]['source'])
            for key, name in LABELS.items() if key in items]
    body = '<p><a href="index.html">返回全部日期</a></p>' + table(('指标', '收盘值或比值', '来源'), rows)
    vix = items.get('vix')
    if vix:
        level = vix['value']
        body += f'''<h2>VIX 情景推演</h2><section><label>相对当日收盘增加
          <input type="number" id="bump" step="0.1" min="{-level}" value="0"> 点</label>
          <p>情景 VIX 为 <output id="result">{level:.2f}</output> 点。</p>
          <small>只调整 VIX，其他数据保持所选交易日的收盘值。</small></section>
          <script>const bump=document.getElementById("bump");bump.addEventListener("input",()=>{{
          const level={level}+bump.valueAsNumber;document.getElementById("result").textContent=
          Number.isFinite(level)&&level>=0?level.toFixed(2):"—";}});</script>'''
    return page(snapshot['day'] + ' 美股收盘', body)


def index(quotes, feeds, social, days, warnings):
    rows = []
    for row in quotes:
        q = row.get('quote')
        rows.append((row['name'], f"{q['value']:,.2f} {row['unit']}" if q else '待更新',
                     stamp(q['at']) if q else '—'))
    notices = ''.join(f'<p>{e(x)}</p>' for x in warnings)
    parts = [notices, '<h2>宏观行情</h2><section>', table(('标的', '最近报价', '行情时间'), rows),
             '<small>数据来自 Yahoo Finance，可能延迟。</small></section>',
             '<h2>美元流动性</h2><p><a href="liquidity.html">查看融资松紧判断和逐期图表</a></p>',
             '<h2>每日快照与推演</h2><section>']
    parts.append(' · '.join(f'<a href="day-{e(day)}.html">{e(day)}</a>' for day in days) or WAIT)
    parts.extend(['</section><h2>社媒讨论热度</h2><section>',
                  table(('排名', '代码', '提及次数'), [(r['rank'], r['ticker'], r['mentions'])
                        for r in social.get('rows', [])]),
                  f'<small>ApeWisdom 聚合榜 · 采集时间 {stamp(social.get("fetchedAt"))}</small></section>',
                  '<h2>宏观新闻</h2><section>'])
    for feed in feeds:
        parts.append(f'<h3>{e(feed["source"])}</h3><small>采集时间 {stamp(feed.get("fetchedAt"))}</small>')
        stories = ''.join(f'<li><a href="{e(r["link"])}">{e(r["title"])}</a> · {stamp(r["at"])}</li>'
                          for r in feed['rows'])
        parts.append('<ul>' + stories + '</ul>' if stories else WAIT)
    return page('美股宏观看板', ''.join(parts) + '</section>')


@contextmanager
def refresh_lock():
    with (DB.parent / 'refresh.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


async def refresh():
    liquidity.STORAGE = DB.parent
    warnings = []
    try:
        daily_market.refresh(DB)
    except (OSError, RuntimeError, ValueError, IndexError, KeyError, TypeError) as exc:
        logging.warning('Daily close: %s', type(exc).__name__)
        warnings.append('收盘快照更新失败，请查看已存档的交易日。')
    latest = daily_market.read(DB)
    days = latest['days'] if latest else []
    for day in days:
        write(SITE / f'day-{day}.html', archive_page(daily_market.read(DB, day)))
    try:
        funding, errors, now = liquidity.data()
        write(SITE / 'liquidity.html', liquidity.build(funding, errors, now))
    except (OSError, RuntimeError, ValueError) as exc:
        logging.warning('Funding: %s', type(exc).__name__)
        warnings.append('美元流动性更新失败，请核对页面上的观察日期。')
        if not (SITE / 'liquidity.html').exists():
            write(SITE / 'liquidity.html', page('美元流动性', WAIT))

    cache_path = DB.parent / 'sources.json'
    old = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    quotes = (await yahoo_quotes.macro_snapshot())['rows']
    old_quotes = {r['symbol']: r for r in old.get('quotes', [])}
    for row in quotes:
        if row['fetchFailed']:
            row['quote'] = old_quotes.get(row['symbol'], {}).get('quote')
    if any(r['fetchFailed'] for r in quotes):
        warnings.append('部分宏观行情未更新，表中保留各标的最近一次报价时间。')
    social = await social_heat.snapshot()
    if not social:
        warnings.append('社媒榜本次未更新。')
        social = old.get('social', {})
    feeds = (await macro_news.snapshot())['feeds']
    old_feeds = {f['source']: f for f in old.get('feeds', [])}
    for i, feed in enumerate(feeds):
        if feed['failed']:
            warnings.append(feed['source'] + ' 新闻本次未更新。')
            feeds[i] = old_feeds.get(feed['source'], feed)
    write(cache_path, json.dumps(dict(quotes=quotes, feeds=feeds, social=social), ensure_ascii=False))
    write(SITE / 'index.html', index(quotes, feeds, social, days, warnings))


if __name__ == '__main__':
    DB.parent.mkdir(parents=True, exist_ok=True)
    SITE.mkdir(parents=True, exist_ok=True)
    try:
        with refresh_lock():
            asyncio.run(refresh())
    except BlockingIOError:
        raise SystemExit('已有一次刷新正在运行。')
