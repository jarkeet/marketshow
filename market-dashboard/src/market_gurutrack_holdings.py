"""Read holdings embedded in public GuruTrack HTML on demand."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import time
import unicodedata
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from threading import Lock

import requests

from market_investor_holdings import DB_PATH, MANAGERS


BASE = "https://gurutrack.ai/guru/"
DIRECTORY = "https://gurutrack.ai/gurus"
CACHE_PATH = DB_PATH.with_name("gurutrack_holdings.sqlite3")
SLUGS = {slug: slug for slug in MANAGERS}
SLUGS["norway-gpfg"] = "norges-bank"
GURU_SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
PROFILE_HREF = re.compile(rf"/guru/({GURU_SLUG})/?")
CATALOG_TTL = 3600
_catalog_lock = Lock()
_catalog_cache = {}
_catalog_expires = 0.0
QUARTER_ENDS = ("03-31", "06-30", "09-30", "12-31")
ACTIONS = {"NEW": "new", "ADD": "add", "TRIM": "trim", "CLOSED": "removed", "HOLD": "unchanged"}


class GuruTrackUnavailable(RuntimeError):
    pass


class GuruTrackPeriodNotFound(KeyError):
    pass


def _period(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return value if value == parsed.isoformat() and value[5:] in QUARTER_ENDS else None


def _url(guru_slug, period=None):
    url = BASE + guru_slug
    if period is None:
        return url
    if not _period(period):
        raise KeyError(period)
    return f"{url}/{period[:4]}-q{QUARTER_ENDS.index(period[5:]) + 1}"


def _manager(slug, guru_slug, name, entity, mark):
    return {"id": slug, "guru_slug": guru_slug, "name": name, "entity": entity, "mark": mark,
            "scope": "GuruTrack · 美股披露", "currency": "USD", "source": _url(guru_slug)}


def manager_info(slug):
    name, entity, mark, _ = MANAGERS[slug]
    if slug == "norway-gpfg":
        name = "挪威央行投资管理"
        entity = "Norges Bank Investment Management"
    return _manager(slug, SLUGS[slug], name, entity, mark)


def tracked_managers(path=CACHE_PATH):
    managers = {slug: manager_info(slug) for slug in MANAGERS}
    if path.is_file():
        with closing(sqlite3.connect(path)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='tracked_guru'").fetchone():
                for slug, name, entity in db.execute("SELECT slug, name, entity FROM tracked_guru ORDER BY rowid"):
                    managers.setdefault(slug, _manager(slug, slug, name, entity, name[:1]))
    return managers


class _DirectoryParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.entries = {}
        self.slug = None
        self.name = None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "a":
            profile = PROFILE_HREF.fullmatch(attrs.get("href") or "")
            self.slug = profile[1] if profile else None
            self.name = None
        elif self.slug and tag == "b":
            self.name = (attrs.get("title") or "").strip()
        elif self.slug and self.name and tag == "span":
            name_en, separator, entity = (attrs.get("title") or "").partition(" · ")
            if separator and entity.strip():
                self.entries[self.slug] = {"slug": self.slug, "name": self.name, "name_en": name_en.strip(),
                                           "entity": entity.strip(), "source": _url(self.slug)}
                self.slug = None

    def handle_endtag(self, tag):
        if tag == "a":
            self.slug = None


def _catalog():
    global _catalog_cache, _catalog_expires
    with _catalog_lock:
        if _catalog_expires > time.monotonic():
            return _catalog_cache
        try:
            parser = _DirectoryParser()
            parser.feed(_html_text(_request_html(DIRECTORY)))
            parser.close()
            if not parser.entries:
                raise ValueError("No investor entries in GuruTrack directory")
        except (requests.RequestException, ValueError) as error:
            raise GuruTrackUnavailable(f"{DIRECTORY}: {error}") from error
        _catalog_cache = parser.entries
        _catalog_expires = time.monotonic() + CATALOG_TTL
        return _catalog_cache


def _search_key(text):
    return "".join(char for char in unicodedata.normalize("NFKD", text).casefold() if char.isalnum())


def search_managers(query, path=CACHE_PATH):
    key = _search_key(query)
    if not key:
        raise ValueError("请输入投资人或机构名称")
    tracked = {manager["guru_slug"] for manager in tracked_managers(path).values()}
    candidates = []
    for slug, entry in _catalog().items():
        names = [_search_key(entry[field]) for field in ("name", "name_en", "entity")]
        if any(key in name for name in names):
            rank = 0 if key in names else 1 if any(name.startswith(key) for name in names) else 2
            candidates.append((rank, slug, {**entry, "tracked": slug in tracked}))
    return [entry for _, _, entry in sorted(candidates)]


def add_manager(slug, path=CACHE_PATH):
    if not isinstance(slug, str) or not re.fullmatch(GURU_SLUG, slug):
        raise ValueError("无效的投资人标识")
    tracked = tracked_managers(path)
    for manager in tracked.values():
        if manager["guru_slug"] == slug:
            return manager
    entry = _catalog().get(slug)
    if entry is None or slug in tracked:
        raise KeyError(slug)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS tracked_guru (
            slug TEXT PRIMARY KEY, name TEXT NOT NULL, entity TEXT NOT NULL
        )""")
        db.execute("INSERT OR IGNORE INTO tracked_guru VALUES (?, ?, ?)", (slug, entry["name"], entry["entity"]))
    return tracked_managers(path)[slug]


def _objects(value):
    if isinstance(value, dict):
        yield value
        value = value.values()
    elif not isinstance(value, list):
        return
    for child in value:
        yield from _objects(child)


def _page_objects(html):
    decoder = json.JSONDecoder()
    chunks = []
    for match in re.finditer(r"self\.__next_f\.push\(\s*", html):
        try:
            chunk, _ = decoder.raw_decode(html, match.end())
        except ValueError:
            continue
        if isinstance(chunk, list) and len(chunk) == 2 and chunk[0] == 1 and isinstance(chunk[1], str):
            chunks.append(chunk[1])
    for line in "".join(chunks).split("\n"):
        frame = re.fullmatch(r"[0-9a-f]+:([\[{].*)", line)
        if frame:
            try:
                value = json.loads(frame[1])
            except ValueError:
                continue
            yield from _objects(value)


def _numeric(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _row(identifier, symbol, issuer, name, action, value, weight, **fields):
    return {"id": str(identifier), "symbol": symbol, "issuer": issuer, "name": name or issuer or symbol,
            "action": ACTIONS.get(action, "unknown"), "value": _numeric(value), "weight": _numeric(weight), **fields}


def _packed_row(row):
    if not isinstance(row, list) or len(row) < 12:
        raise ValueError("Unrecognized GuruTrack holdings row")
    identifier, ticker, issuer, name, action, weight, value, prior, change, cost, gain, held = row[:12]
    if action not in ACTIONS or (value is None and action != "CLOSED"):
        raise ValueError("Unrecognized GuruTrack holdings action")
    streak = held[:3] if isinstance(held, list) and len(held) >= 3 else None
    return _row(identifier, ticker, issuer, name, action, value, weight, prior_value=_numeric(prior),
                share_change=_numeric(change), cost=_numeric(cost), cost_gain=_numeric(gain), held=streak)


def _listed_row(item):
    streak = item.get("streak")
    held = [streak.get("firstPeriod"), streak.get("quarters"), streak.get("sinceDataStart")] if streak else None
    option = item.get("putCall")
    return _row(
        item.get("securityId"), item.get("ticker"), item.get("name"), item.get("nameZh"), item.get("action"),
        item.get("valueUsd"), item.get("pctOfPortfolio"), share_change=_numeric(item.get("pctChange")),
        shares=None if option else _numeric(item.get("shares")), option=option, cost=_numeric(item.get("avgCost")),
        cost_gain=_numeric(item.get("costGainPct")), held=held,
    )


def _history(guru_slug, items):
    result = {}
    for item in items:
        period = _period(item.get("reportPeriod"))
        if period and item.get("hasInfotable", True) and item.get("isLatestForPeriod", True):
            result[period] = {"period": period, "filed": item.get("filingDate"),
                              "total": _numeric(item.get("totalValueUsd")), "url": _url(guru_slug, period)}
    return result


def _summary(counts):
    return {mapped: counts[action] for action, mapped in ACTIONS.items()
            if action != "HOLD" and type(counts.get(action)) is int}


def _current_page(guru_slug, objects):
    packed = next((item["packed"] for item in objects if item.get("packed") and "deferred" in item), None)
    if packed:
        recent = next(item["recent"] for item in objects if item.get("slug") == guru_slug and item.get("recent"))
        history = next((item["rows"] for item in objects if item.get("cik") and isinstance(item.get("rows"), list)), [])
        counts = next(item["counts"] for item in objects
                      if isinstance(item.get("counts"), dict) and "ALL" in item["counts"])
        rows = [_packed_row(row) for row in packed]
        quote_date = next((item["latestPriceDate"] for item in objects if item.get("latestPriceDate")), None)
        return rows, recent[0], _history(guru_slug, [*history, *recent]), counts["ALL"], _summary(counts), quote_date

    page = next((item for item in objects if item.get("slug") == guru_slug and item.get("holdingsFiling")), None)
    if page is None:
        raise ValueError("No embedded GuruTrack holdings")
    filing_history = page["filingHistory"]
    filing = next(item for item in filing_history if item["accessionNo"] == page["holdingsFiling"])
    rows = [_listed_row(item) for item in page["holdings"]]
    source_count = filing["positions"]
    returns = page.get("followReturns", {})
    # This section also lists securities for which the stock table deferred the detailed row.
    if returns.get("asOfDate") == filing["reportPeriod"]:
        existing = {row["id"] for row in rows if not row.get("option")}
        for item in returns.get("positions", []):
            identifier = str(item.get("securityId"))
            if identifier not in existing and _numeric(item.get("valueUsd")) is not None:
                rows.append(_listed_row(item))
                existing.add(identifier)
    closed = page.get("closed", {})
    for index, item in enumerate(closed.get("rows", [])):
        difference = _numeric(item.get("valueDelta"))
        rows.append(_row(f"closed-{index}", item.get("ticker"), item.get("name"), item.get("nameZh"), "CLOSED",
                         None, None, prior_value=abs(difference) if difference is not None else None))
    counts = _summary({**page.get("actionTotals", {}), "CLOSED": closed.get("total")})
    if page.get("holdingsRestCount") and not counts:
        raise ValueError("No GuruTrack holdings summary")
    return rows, filing, _history(guru_slug, filing_history), source_count, counts, returns.get("latestPriceDate")


def _archive_page(guru_slug, period, objects):
    tag = _url(guru_slug, period).rsplit("/", 1)[-1]
    page = next((obj for obj in objects if obj.get("slug") == guru_slug
                 and obj.get("quarter") == tag and isinstance(obj.get("initial"), dict)), None)
    if page is None:
        raise ValueError("This GuruTrack quarter has no embedded holdings")
    header = next((obj for obj in objects if obj.get("slug") == guru_slug and obj.get("quarters")), {})
    filed = re.match(r"\d{4}-\d{2}-\d{2}", header.get("filing", ""))
    moves = {(row[0], row[1]): row for row in page["initial"]["moves"]}
    rows = []
    for identifier, ticker, name, action, weight, value, shares, *_ in page["initial"]["holdings"]:
        move = moves.get((identifier, ticker))
        rows.append(_row(identifier, ticker, name, name, action, value, weight,
                         shares=_numeric(shares), share_delta=_numeric(move[6]) if move else None))
    for identifier, ticker, name, action, _, _, shares, *_ in moves.values():
        if action == "CLOSED":
            rows.append(_row(identifier, ticker, name, name, action, None, None, share_delta=_numeric(shares)))

    count = page["reportedHoldings"]
    total = sum(row["value"] for row in rows if row["value"] is not None) if len(page["initial"]["holdings"]) == count else None
    filing = {"reportPeriod": period, "filingDate": filed[0] if filed else None, "totalValueUsd": total}
    history = _history(guru_slug, [filing])
    for item in header.get("quarters", []):
        href = re.fullmatch(rf"/guru/{guru_slug}/([0-9]{{4}})-q([1-4])", item.get("href", ""))
        if href:
            key = f"{href[1]}-{QUARTER_ENDS[int(href[2]) - 1]}"
            history.setdefault(key, {"period": key, "filed": None, "total": None, "url": _url(guru_slug, key)})
    counts = _summary(page["initialCounts"]["moves"]) if page.get("hasPrevious") else {}
    return rows, filing, history, count, counts, None


def parse_page(html, slug, period=None, *, manager=None):
    manager = manager if manager is not None else manager_info(slug)
    guru_slug = manager["guru_slug"]
    objects = list(_page_objects(html))
    rows, filing, history, count, summary, quote_date = (
        _archive_page(guru_slug, period, objects) if period else _current_page(guru_slug, objects)
    )
    selected = _period(filing.get("reportPeriod"))
    holdings = [row for row in rows if row["value"] is not None]
    if not selected or not rows or type(count) is not int or not 0 <= len(holdings) <= count:
        raise ValueError("GuruTrack holdings disagree with the report metadata")
    holdings.sort(key=lambda row: -row["value"])
    visible = Counter(row["action"] for row in rows)
    partial = len(holdings) < count or any(visible[action] < total for action, total in summary.items())
    quote_date = quote_date if isinstance(quote_date, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", quote_date) else None
    url = _url(guru_slug, period)
    previous = max((key for key in history if key < selected), default=None)
    return {
        "manager": manager, "history": [history[key] for key in sorted(history, reverse=True)],
        "report": {
            "period": selected, "filed": filing.get("filingDate"), "total": _numeric(filing.get("totalValueUsd")),
            "prior_period": previous, "prior_url": _url(guru_slug, previous) if previous else None,
            "prior_total": history[previous]["total"] if previous else None,
            "sources": [{"url": url, "kind": "base"}], "count": len(holdings), "total_count": count,
            "rows": rows, "top": [row for row in holdings if row["weight"] is not None][:8],
            "summary_counts": summary, "quote_date": quote_date,
            "partial": partial, "complete_comparison": bool(summary) and not partial,
        },
    }


def _cached(path, period="", slug=None):
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path)) as db:
        # Read-only startup can race with the first transaction that creates the table.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='gurutrack'").fetchone():
            return {}
        sql, params = "SELECT slug, payload FROM gurutrack WHERE period = ?", (period,)
        if slug:
            sql, params = sql + " AND slug = ?", (period, slug)
        return {key: json.loads(payload) for key, payload in db.execute(sql, params)}


def _save(path, slug, period, result):
    payload = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    periods = (period,) if period else ("", result["report"]["period"])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS gurutrack (
            slug TEXT, period TEXT, payload TEXT, PRIMARY KEY (slug, period)
        )""")
        db.executemany("INSERT OR REPLACE INTO gurutrack VALUES (?, ?, ?)",
                       [(slug, key, payload) for key in periods])


def overview(path=CACHE_PATH):
    cached = _cached(path)
    managers = []
    for slug, manager in tracked_managers(path).items():
        report = cached.get(slug, {}).get("report", {})
        managers.append({**manager, "period": report.get("period"), "filed": report.get("filed"),
                         "total": report.get("total"), "count": report.get("total_count"),
                         "top": [row["symbol"] or row["name"] for row in report.get("top", [])[:3]]})
    return {"managers": managers}


def _request_html(url):
    return requests.get(url, headers={"Accept": "text/html"}, timeout=(7, 12), allow_redirects=False)


def _html_text(response):
    response.raise_for_status()
    if response.status_code != 200 or "text/html" not in response.headers.get("Content-Type", "").lower():
        raise ValueError("Unexpected GuruTrack response")
    return response.content.decode("utf-8-sig")


def detail(slug, period=None, path=CACHE_PATH):
    tracked = tracked_managers(path)
    manager = tracked[slug]
    url = _url(manager["guru_slug"], period)
    choices = [{"id": item["id"], "name": item["name"]} for item in tracked.values()]
    try:
        try:
            response = _request_html(url)
        except (requests.Timeout, requests.ConnectionError):
            saved = _cached(path, period or "", slug).get(slug)
            if saved is not None:
                return {**saved, "manager": manager, "manager_choices": choices, "stale": True}
            response = _request_html(url)
        if response.status_code == 404:
            raise GuruTrackPeriodNotFound(period or slug)
        result = parse_page(_html_text(response), slug, period, manager=manager)
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, IndexError, StopIteration) as error:
        saved = _cached(path, period or "", slug).get(slug)
        if saved is None:
            if isinstance(error, GuruTrackPeriodNotFound):
                raise
            raise GuruTrackUnavailable(f"{url}: {error}") from error
        return {**saved, "manager": manager, "manager_choices": choices, "stale": True}
    if period:
        latest = _cached(path, slug=slug).get(slug)
        if latest:
            history = {entry["period"]: entry for entry in latest["history"]}
            for entry in result["history"]:
                previous = history.get(entry["period"], {})
                history[entry["period"]] = {**previous, **{key: value for key, value in entry.items() if value is not None}}
            result["history"] = [history[key] for key in sorted(history, reverse=True)]
            prior_period = max((key for key in history if key < period), default=None)
            if prior_period:
                result["report"].update(prior_period=prior_period, prior_url=history[prior_period]["url"],
                                        prior_total=history[prior_period].get("total"))
    result["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _save(path, slug, period, result)
    return {**result, "manager_choices": choices}
