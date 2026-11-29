"""End-of-day archive. Each row is keyed by the actual US equity session."""
import csv
import io
import json
import logging
import math
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
KEYS = {"VIX":"vix", "VVIX":"vvix", "VIX9D":"short", "VIX3M":"long", "SKEW":"skew",
        "VIXEQ":"constituent", "DSPX":"dspx", "NVDA":"nvda"}
RATIOS = {"EQUITY PUT/CALL RATIO":"pe", "TOTAL PUT/CALL RATIO":"pt", "INDEX PUT/CALL RATIO":"pi"}
DDL = "CREATE TABLE IF NOT EXISTS daily_close(day TEXT PRIMARY KEY, rows TEXT NOT NULL)"
CBOE = "https://cdn.cboe.com/"
DB = os.environ.get("DB_PATH", str(Path(__file__).parent / "state/monitor.sqlite"))

def fetch(url):
    req = Request(url, headers={"User-Agent":"Volscope/1.0"})
    with urlopen(req, timeout=10) as r:
        return r.read(4_000_000)

def number(v):
    n = float(v)
    if not math.isfinite(n) or n < 0 or n > 1e10:
        raise ValueError("invalid market value")
    return n

def yahoo(sym):
    ticker = sym if sym=="NVDA" else "^"+sym
    url = "https://query1.finance.yahoo.com/v8/finance/chart/"+quote(ticker,safe="")+"?range=1mo&interval=1d"
    data = json.loads(fetch(url))["chart"]["result"][0]
    if data["meta"]["symbol"] != ticker:
        raise ValueError("wrong symbol")
    closes = data["indicators"]["quote"][0]["close"]
    return {datetime.fromtimestamp(t,ET).date():number(v) for t,v in zip(data["timestamp"],closes)
            if v is not None and number(v)>0}

def cboe(sym):
    url = CBOE + "api/global/us_indices/daily_prices/"+sym+"_History.csv"
    series = {}
    for row in csv.DictReader(io.StringIO(fetch(url).decode("utf-8-sig"))):
        row = {k.strip().upper():v.strip() for k,v in row.items() if k and v}
        value = row.get("CLOSE") or row.get(sym)
        if not value or not row.get("DATE"): continue
        try:
            d = datetime.strptime(row["DATE"], "%m/%d/%Y").date() if "/" in row["DATE"] else date.fromisoformat(row["DATE"])
            if number(value)>0: series[d]=number(value)
        except ValueError:
            continue
    return series

def get_series(sym, sessions):
    values = {}
    for source,reader in ([("Yahoo Finance",yahoo)] if sym=="NVDA" else [("Cboe",cboe),("Yahoo Finance",yahoo)]):
        try:
            for d,v in reader(sym).items():
                if d in sessions and d not in values: values[d]=(v,source+" · "+sym)
        except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
            logging.warning("%s %s: %s",source,sym,type(exc).__name__)
        if values.keys()>=sessions: break
    return values

def puts(d):
    url=CBOE+"data/us/options/market_statistics/daily/"+d.isoformat()+"_daily_options"
    data=json.loads(fetch(url))
    if data.get("date") and str(data["date"])[:10]!=d.isoformat(): return {}
    return {RATIOS[r["name"]]:(number(r["value"]),"Cboe · "+r["name"])
            for r in data["ratios"] if r["name"] in RATIOS and r.get("value") not in ("",None)}

def summarize(day,raw):
    items = {k:{"value":v,"source":src,"frequency":"daily","session":day}
             for k,(v,src) in raw.items() if k not in ("short","long","constituent")}
    for target,a,b in (("v9","short","vix"),("v3","vix","long"),("eq","constituent","vix")):
        if a in raw and b in raw and raw[b][0]>0:
            items[target]={"value":raw[a][0]/raw[b][0],"source":raw[a][1]+" / "+raw[b][1],"session":day,"frequency":"daily"}
    return items

def refresh(db, now=None):
    now=now or datetime.now(ET)
    # Use the dated bars of a US equity index as the session calendar. Never create a holiday.
    try:
        benchmark=yahoo("GSPC")
    except (OSError,ValueError,KeyError,IndexError,TypeError):
        benchmark=cboe("VIX")
    limit=now.date() if now.hour>=18 else now.date()-timedelta(days=1)
    days=sorted(d for d in benchmark if d<=limit and d.weekday()<5)[-15:]
    if not days: raise RuntimeError("No confirmed closed trading sessions")
    wanted=set(days)
    rows={d:{} for d in days}
    for sym,key in KEYS.items():
        for d,point in get_series(sym,wanted).items(): rows[d][key]=point
    with sqlite3.connect(db, timeout=20) as con:
        con.execute(DDL)
        for d in days:
            day=d.isoformat()
            saved=con.execute("SELECT rows FROM daily_close WHERE day=?",(day,)).fetchone()
            raw=json.loads(saved[0]) if saved else {}
            if not all(k in raw for k in RATIOS.values()) or d in days[-2:]:
                try: rows[d].update(puts(d))
                except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
                    logging.warning("%s options: %s",day,type(exc).__name__)
            raw.update(rows[d])
            if raw:
                con.execute("INSERT INTO daily_close VALUES(?,?) ON CONFLICT(day) DO UPDATE SET rows=excluded.rows",
                            (day,json.dumps(raw,ensure_ascii=False)))
                con.commit()
    return days[-1]

def read(db, day="latest"):
    with sqlite3.connect(db,timeout=10) as con:
        con.execute(DDL)
        days=[row[0] for row in con.execute("SELECT day FROM daily_close ORDER BY day DESC")]
        if not days: return None
        target=days[0] if day=="latest" else day
        row=con.execute("SELECT rows FROM daily_close WHERE day=?",(target,)).fetchone()
    if not row: return None
    return {"day":target,"days":days,"latestDay":days[0],"items":summarize(target,json.loads(row[0]))}

if __name__=="__main__":
    print("Latest benchmark session",refresh(DB),flush=True)
    s=read(DB)
    if not s: raise SystemExit("No market data to archive")
    print("Stored",len(s["days"]),"sessions; latest",s["day"],sorted(s["items"]),flush=True)
