"""RMB Nasdaq-100 and S&P 500 funds. Quotas are per share class, not additive."""
from __future__ import annotations

import html
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[1]
CATALOG = json.loads((ROOT / "resources/qdii-funds.json").read_text(encoding="utf-8"))
CACHE = ROOT / "data/qdii-monitor.json"
CN = timezone(timedelta(hours=8))
LIMIT_URL = "https://qdiilimit.com/"
LOG = logging.getLogger(__name__)


def now():
    return datetime.now(CN)


def is_etf(code):
    return code.startswith(("159", "51"))


def fetch(url, encoding="utf-8"):
    response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=(4, 10))
    response.raise_for_status()
    return response.content.decode(encoding, "replace")


def clean(source):
    return " ".join(html.unescape(re.sub("<[^>]+>", " ", source)).split())


def parse_fund(source, today, etf=False):
    text = clean(source)
    result = {}
    nav = re.search(r"单位净值[（(]\s*(\d\d-\d\d)[）)][:：]\s*([\d.]+)", text)
    if nav and float(nav[2]) > 0:
        for year in (today.year, today.year - 1):
            try:
                day = date.fromisoformat(f"{year}-{nav[1]}")
            except ValueError:
                continue
            if day <= today:
                result.update(nav=float(nav[2]), nav_date=day.isoformat())
                break
    rates = dict(re.findall(r"(管理|托管|销售服务)费率\s*([\d.]+)%", text))
    if "销售服务费率 ---" in text:
        rates["销售服务"] = "0"
    tier = re.search(r"销售服务费率\s*小于等于(?:365天|1年)\s*([\d.]+)%", text)
    if tier:
        rates["销售服务"] = tier[1]
        result["tiered"] = True
    if "管理" in rates and "托管" in rates and (etf or "销售服务" in rates):
        result["fee"] = round(sum(map(float, rates.values())), 4)
    status = re.search(r"申购状态\s*(\S+)\s*赎回状态", text)
    limit = re.search(r"(?:日累计申购限额|单日累计购买上限)\s*([\d.,]+)\s*(万?)元", text)
    if not etf and status:
        if "暂停" in status[1]:
            result["agency"] = 0
        elif "未开通天天基金代销" in text:
            result["agency"] = "无代销"
        elif limit and status[1] in ("限大额", "开放申购"):
            result["agency"] = float(limit[1].replace(",", "")) * (10000 if limit[2] else 1)
        elif status[1] == "开放申购":
            result["agency"] = "开放"
    if not result:
        raise ValueError("无净值、费率或申购信息")
    return result


def collect_fund(code):
    time.sleep(0.65)
    source = fetch(f"https://fundf10.eastmoney.com/jjfl_{code}.html")
    return {**parse_fund(source, now().date(), is_etf(code)), "checked": now().isoformat(timespec="seconds")}



def parse_limits(source):
    headline = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日纳指100", clean(source))
    if not headline:
        raise ValueError("未识别额度日期")
    day = date(*map(int, headline.groups())).isoformat()
    rows = {}
    for table in re.findall(r"<table\b.*?</table>", source, re.S | re.I):
        if "直销限额" not in clean(table):
            continue
        for tr in re.findall(r"<tr\b.*?</tr>", table, re.S | re.I):
            cells = [clean(z) for z in re.findall(r"<td\b.*?</td>", tr, re.S | re.I)]
            if len(cells) < 9 or cells[2] not in CATALOG or is_etf(cells[2]):
                continue
            row = {}
            for field, value in zip(("channel", "direct"), cells[4:6]):
                if re.fullmatch(r"\d+(\.\d+)?", value.replace(",", "")):
                    row[field] = float(value.replace(",", ""))
                elif value == "暂停":
                    row[field] = 0
                elif value in ("无直销", "无代销"):
                    row[field] = value
            notice = re.search(r"直销\s*(\d{4}-\d\d-\d\d)", cells[8])
            if notice:
                row["notice"] = notice[1]
            rows[cells[2]] = row
    if not any("direct" in r for r in rows.values()):
        raise ValueError("未识别直销额度")
    return {"day": day, "rows": rows}


def parse_notices(source):
    """Extract dated, per-class announcement references. Ignore pending reviews."""
    match = re.search(r'type="application/json">(.+?)</script>', source, re.S)
    funds = json.loads(match[1])["directSales"]["funds"]
    rows = {}
    for code, item in funds.items():
        if code not in CATALOG or item.get("scan", {}).get("status") != "ok":
            continue
        status = item.get("status")
        amount = 0 if status == "paused" else item.get("daily_limit")
        if status not in ("paused", "limited") or not isinstance(amount, (int, float)):
            continue
        day = date.fromisoformat(item["announced_at"]).isoformat()
        row = {"notice": day, "direct": amount, "scope": item.get("scope"),
               "effective": item.get("effective_at") or day}
        url = item.get("source_url") or ""
        if re.fullmatch(r"https://fund\.eastmoney\.com/gonggao/\d{6},AN\d+\.html", url):
            row["link"] = url
        if item.get("shared_group"):
            row["shared"] = True
        rows[code] = row
    if not rows:
        raise ValueError("无可核对的直销公告")
    return rows


def quota_for(code, limits, today, notices=None):
    row = limits.get("rows", {}).get(code, {}).copy()
    notice = (notices or {}).get(code)
    if notice and notice["effective"] <= today and notice["notice"] >= row.get("notice", ""):
        if notice["scope"] == "direct" and row.get("direct") != "无直销":
            row.update(direct=notice["direct"], notice=notice["notice"])
        if notice["direct"] == row.get("direct"):
            row.update(official=notice.get("link"), shared=notice.get("shared", False))
    # Verified multi-fund notice supersedes the old July limits until a newer notice.
    if (today >= "2026-12-18" and code in ("017641", "019172", "019305", "019173")
            and row.get("notice", "") <= "2026-12-18"):
        row.update(direct=0, channel=int(code in ("017641", "019172")), notice="2026-12-18",
                   official="https://www.cifm.com/aboutus/xxpl/202612/P020261217515747058414.pdf")
    return row


def parse_quotes(source):
    quotes = {}
    for body in re.findall(r'v_(?:sh|sz)\d+="([^"]+)"', source):
        fields = body.split("~")
        if len(fields) < 31 or fields[2] not in CATALOG or not is_etf(fields[2]):
            continue
        try:
            stamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S")
            price = float(fields[3])
        except ValueError:
            continue
        if price > 0:
            quotes[fields[2]] = {"price": price, "quoted": stamp.isoformat(timespec="minutes")}
    if not quotes:
        raise ValueError("无场内行情")
    return quotes


def get_quotes():
    symbols = [("sh" if code.startswith("51") else "sz") + code for code in CATALOG if is_etf(code)]
    return parse_quotes(fetch("https://qt.gtimg.cn/q=" + ",".join(symbols), "gbk"))


def get_benchmark(symbol):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/%5E{symbol}?range=1mo&interval=1d"
    chart = json.loads(fetch(url))["chart"]["result"][0]
    ny = ZoneInfo("America/New_York")
    current = now().astimezone(ny)
    closes = {}
    for ts, value in zip(chart["timestamp"], chart["indicators"]["quote"][0]["close"]):
        day = datetime.fromtimestamp(ts, ny).date()
        if value and value > 0 and (day < current.date() or (day == current.date() and current.hour >= 16)):
            closes[day.isoformat()] = value
    if len(closes) < 2:
        raise ValueError("缺少已收盘的指数数据")
    return closes


def premiums(row, closes):
    if not row.get("price") or not row.get("nav"):
        return {}
    trade_day, nav_day = row["quoted"][:10], row["nav_date"]
    if trade_day < nav_day:
        return {}
    ratio = row["price"] / row["nav"]
    result = {"premium": (ratio - 1) * 100}
    # Never use a close after the quote day, or implicitly fill an unknown NAV base.
    end = max((day for day in closes if day <= trade_day), default=None)
    if nav_day in closes and end and end >= nav_day:
        move = closes[end] / closes[nav_day]
        result.update(reference=(ratio / move - 1) * 100, through=end, move=(move - 1) * 100)
    return result


def build_payload(cache, current):
    limits = cache.get("limits", {})
    rows, indices = [], {}
    for symbol in ("NDX", "GSPC"):
        series = cache.get(symbol, {})
        days = sorted(series)
        if len(days) >= 2:
            indices[symbol] = {"day": days[-1], "close": series[days[-1]],
                               "change": (series[days[-1]] / series[days[-2]] - 1) * 100}
    for code, name in CATALOG.items():
        symbol = "GSPC" if "标普" in name else "NDX"
        row = dict(code=code, name=name, symbol=symbol, etf=is_etf(code))
        row.update(cache.get("funds", {}).get(code, {}))
        if row["etf"]:
            row.update(cache.get("quotes", {}).get(code, {}))
            row.update(premiums(row, cache.get(symbol, {})))
        else:
            row.update(quota_for(code, limits, current.date().isoformat(), cache.get("notices")))
        rows.append(row)
    return {"rows": rows, "indices": indices, "limitDay": limits.get("day"),
            "today": current.date().isoformat(), "errors": cache.get("errors", [])}



def read_cache():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_lock = threading.Lock()
_cache = None
_refreshing = False


def publish(data, save=False):
    global _cache
    with _lock:
        _cache = data.copy()
    if save:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CACHE)


def refresh(data, tasks):
    global _refreshing
    try:
        errors = dict(data.get("failures", {}))
        data["attempt"] = dict(data.get("attempt", {}))
        with ThreadPoolExecutor(4) as pool:
            jobs = {key: pool.submit(fn) for key, fn in tasks.items() if key != "funds"}
            for key, job in jobs.items():
                try:
                    value = job.result()
                    if key == "quotes" and len(value) < sum(map(is_etf, CATALOG)):
                        value = {**data.get(key, {}), **value}
                        errors[key] = "部分 ETF 行情缺失"
                    else:
                        errors.pop(key, None)
                    data[key] = value
                except Exception as exc:
                    LOG.warning("QDII %s: %s", key, exc)
                    errors[key] = {"quotes": "ETF 行情", "limits": "直销额度",
                                   "notices": "公告索引"}.get(key, key) + "更新失败"
                data["attempt"][key] = time.time()
        data.update(failures=errors, errors=list(errors.values()))
        publish(data)
        if "funds" in tasks:
            funds = dict(data.get("funds", {}))
            failed = 0
            # Prioritize exchange prices and purchasable shares during the first fill.
            def priority(code):
                quota = data.get("limits", {}).get("rows", {}).get(code, {})
                return (not is_etf(code), not quota.get("direct"), code)

            with ThreadPoolExecutor(2) as pool:
                futures = {code: pool.submit(collect_fund, code) for code in sorted(CATALOG, key=priority)}
                for i, (code, job) in enumerate(futures.items(), 1):
                    try:
                        funds[code] = job.result()
                    except Exception as exc:
                        LOG.warning("QDII %s: %s", code, exc)
                        failed += 1
                    if i % 8 == 0:
                        publish({**data, "funds": funds.copy()})
            data["funds"] = funds
            data["attempt"]["funds"] = time.time()
            if failed:
                errors["funds"] = f"{failed} 个基金交易页更新失败"
            else:
                errors.pop("funds", None)
        data.update(failures=errors, errors=list(errors.values()))
        publish(data, save=True)
    except Exception:
        LOG.exception("QDII 更新失败")
        publish({**data, "errors": ["刷新或缓存写入失败"]})
    finally:
        with _lock:
            _refreshing = False


def snapshot():
    global _cache, _refreshing
    current = now()
    trading = current.weekday() < 5 and "09:15" <= current.strftime("%H:%M") <= "15:05"
    sources = {
        "quotes": (60 if trading else 900, get_quotes),
        "limits": (3600, lambda: parse_limits(fetch(LIMIT_URL))),
        "notices": (3600, lambda: parse_notices(fetch("https://fund.yxhuang.com.cn/"))),
        "NDX": (1800, lambda: get_benchmark("NDX")),
        "GSPC": (1800, lambda: get_benchmark("GSPC")),
        "funds": (1800, collect_fund),
    }
    with _lock:
        if _cache is None:
            _cache = read_cache()
        tasks = {k: fn for k, (ttl, fn) in sources.items()
                 if time.time() - _cache.get("attempt", {}).get(k, 0)
                 >= (min(ttl, 300) if k in _cache.get("failures", {}) else ttl)}
        if tasks and not _refreshing:
            _refreshing = True
            threading.Thread(target=refresh, args=(_cache.copy(), tasks), daemon=True).start()
        return dict(build_payload(_cache, current), refreshing=_refreshing)
