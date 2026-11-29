"""Official macro announcements, fetched on demand and cached per source."""
import asyncio
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

FEEDS = (
    ("美联储", "www.federalreserve.gov", "https://www.federalreserve.gov/feeds/press_all.xml"),
    ("美国劳工统计局", "www.bls.gov", "https://www.bls.gov/feed/bls_latest.rss"),
)
LIMIT = 768 * 1024
lock = asyncio.Lock()
last_attempt = None
cached = {}
failed = set()


def published(text):
    if not text:
        return None
    for parser in (parsedate_to_datetime, lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))):
        try:
            dt = parser(text)
            if dt.tzinfo:
                return int(dt.timestamp())
        except (ValueError, TypeError, OverflowError):
            pass
    return None


def parse_feed(payload, host):
    if len(payload) > LIMIT or b"<!DOCTYPE" in payload.upper():
        raise ValueError("Unsupported feed")
    root = ET.fromstring(payload)
    # RSS and Atom use different default namespaces for these fields.
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    rows = []
    seen = set()
    for entry in root.iter():
        if entry.tag not in ("item", "entry"):
            continue
        title = " ".join((entry.findtext("title") or "").split())
        link = next(((l.get("href") or l.text or "").strip() for l in entry.findall("link")
                     if l.get("rel", "alternate") == "alternate"), "")
        u = urlsplit(link)
        if u.scheme != "https" or u.hostname not in (host, host.removeprefix("www.")) or u.username or u.password:
            continue
        at = next((stamp for name in ("pubDate", "published", "updated", "date")
                   if (stamp := published(entry.findtext(name))) is not None), None)
        if title and (title, link) not in seen:
            rows.append({"title": title[:450], "link": link, "at": at})
            seen.add((title, link))
    if not rows:
        raise ValueError("Empty feed")
    rows.sort(key=lambda row: row["at"] or 0, reverse=True)
    return rows[:8]


def fetch(host, url):
    req = Request(url, headers={"User-Agent": "Volscope macro RSS reader/1.0"})
    with urlopen(req, timeout=7) as response:
        return parse_feed(response.read(LIMIT + 1), host)


async def snapshot():
    global last_attempt, failed
    async with lock:
        if last_attempt is None or time.monotonic() - last_attempt >= 900:
            failed = set()
            for source, host, url in FEEDS:
                try:
                    rows = await asyncio.to_thread(fetch, host, url)
                except (OSError, ValueError, ET.ParseError):
                    failed.add(source)
                else:
                    cached[source] = {"rows": rows, "fetchedAt": int(time.time())}
            last_attempt = time.monotonic()
        return {"feeds": [{"source": name, "failed": name in failed,
                           **cached.get(name, {"rows": [], "fetchedAt": None})} for name, _, _ in FEEDS]}
