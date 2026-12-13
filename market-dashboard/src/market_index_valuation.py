"""Public-API index valuations with explicit source dates and estimate coverage."""
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from io import BytesIO
import json
import logging
import math
import re
from threading import Lock, Thread
from time import monotonic
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from market_valuation import CSI_URL, ROOT, USER_AGENT, _atomic_json, _load_payload, _rolling_percentile, _weekly_series


INDICES = {
    "shcomp": ("000001", "上证指数", "宽基"),
    "szcomp": ("399001", "深证成指", "宽基"),
    "chinext": ("399006", "创业板指", "宽基"),
    "hs300": ("000300", "沪深300", "宽基"),
    "zz500": ("000905", "中证500", "宽基"),
    "zz800": ("000906", "中证800", "宽基"),
    "zz1000": ("000852", "中证1000", "宽基"),
    "sz50": ("000016", "上证50", "宽基"),
    "kc50": ("000688", "科创50", "宽基"),
    "kczz": ("000680", "科创综指", "宽基"),
    "cyb50": ("399673", "创业板50", "宽基"),
    "bz50": ("899050", "北证50", "宽基"),
    "zzhl": ("000922", "中证红利", "风格"),
    "zzyy": ("000933", "中证医药", "行业"),
    "zzbank": ("399986", "中证银行", "行业"),
    "zzbroker": ("399975", "证券公司", "行业"),
    "zzconsumption": ("000932", "800消费", "行业"),
    "zzsemiconductor": ("H30184", "半导体", "行业"),
    "zznev": ("399976", "中证新能源汽车", "行业"),
    "zzmilitary": ("399967", "中证军工", "行业"),
    "980017": ("980017", "芯片ETF华夏", "行业"),
    "931637": ("931637", "港股通互联网", "行业"),
    "931160": ("931160", "通信设备", "行业"),
    "zzliquor": ("399997", "中证白酒", "行业"),
    "zzcoal": ("399998", "中证煤炭", "行业"),
    "399965": ("399965", "800地产", "行业"),
    "zzenergy": ("000928", "中证能源", "行业"),
    "h30590": ("H30590", "机器人", "行业"),
    "931079": ("931079", "5G通信", "行业"),
    "931494": ("931494", "消费电子", "行业"),
    "930851": ("930851", "云计算", "行业"),
    "930986": ("930986", "金融科技", "行业"),
    "zznonferrous": ("000819", "有色金属", "行业"),
    "931479": ("931479", "证券保险", "行业"),
    "000813": ("000813", "化工", "行业"),
    "518880": ("518880", "黄金", "行业"),
    "hsi": ("800000", "恒生指数", "港股"),
    "hstech": ("800700", "恒生科技指数", "港股"),
    "h30533": ("H30533", "中概互联", "港股"),
    "931787": ("931787", "港股创新药", "港股"),
}
DJ_LIST_URL = "https://danjuanfunds.com/djapi/index_eva/dj"
DJ_HISTORY_URL = "https://danjuanfunds.com/djapi/index_eva/{metric}_history/{symbol}"
DJ_SYMBOLS = {"931079": "CSI931079"}
EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
HSTECH_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
BALANCED_URL = "https://xushilu.com/api/valuation/{symbol}/history"
JIUCAI_URL = "https://ai2.jiucaishuo.com/api/index-valuation"
JIUCAI_GROUPS = ("jx", "gm", "hy", "cl", "zt", "jw", "qt")
TENCENT_HK_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get"
CSI_DETAIL_URL = "https://www.csindex.com.cn/#/indices/family/detail?indexCode="
CSI_FACTSHEET_URL = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/{}factsheet.pdf"
CSI_FACTSHEET_ROE_CODES = {"399965", "931479"}
CNI_DETAIL_URL = "https://www.cnindex.com.cn/module/index-detail.html?act_menu=1&indexCode="
CNI_DAILY_URL = "https://hq.cnindex.com.cn/market/market/getIndexDailyData"
CNI_CODES = {"399001", "399006", "399673", "980017"}
GOLD_ETF_CODE = "518880"
GOLD_BENCHMARK_URL = "https://www.sge.com.cn/cpfw/hjetf/1000000011"
TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
TENCENT_CLOSE_CODES = {"000813", GOLD_ETF_CODE}
MAINLAND_ETF_CODES = {
    "399965": "159707", "H30590": "562500", "980017": "159995", "000813": "516120",
}
MAINLAND_BALANCED_METRICS = {
    "000001": ("pb",), "399001": ("pe", "pb"), "399006": ("pe", "pb"),
    "399673": ("pe", "pb"), "980017": ("pe", "pb"), "000813": ("pe", "pb"),
}
BALANCED_PB_FALLBACK_CODES = {
    "000016", "000300", "000680", "000688", "000819", "000852", "000905", "000906",
    "000922", "000928", "000932", "000933", "399965", "399967", "399975",
    "399976", "399986", "399997", "399998", "H30184", "H30590",
    "930851", "930986", "931079", "931160", "931494",
}
HK_INDICES = {
    "hsi": {"symbol": "HSI", "snapshot": "HKHSI", "start": "1969-11-24", "source":
            "https://www.hsi.com.hk/en-hk/indexes/all-indexes/index-details/?seriesCode=hsi"},
    "hstech": {"symbol": "HSTECH", "snapshot": "HKHSTECH", "start": "2020-07-27", "source":
               "https://www.hsi.com.hk/eng/indexes/all-indexes/hstech"},
    "h30533": {"symbol": "H30533", "snapshot": "CSIH30533", "start": "2014-12-29", "source":
               CSI_DETAIL_URL + "H30533", "etf": "513050", "benchmark": "中证海外中国互联网50指数（人民币）"},
    "931787": {"symbol": "931787", "start": "2018-08-14", "source": CSI_DETAIL_URL + "931787",
               "etf": "513120", "benchmark": "中证香港创新药指数（港元）"},
    "931637": {"symbol": "931637", "start": "2021-01-11", "source": CSI_DETAIL_URL + "931637",
               "etf": "520910", "benchmark": "中证港股通互联网指数（港元）"},
}
HK_BALANCED_METRICS = {"hsi": ("pe", "pb"), "hstech": ("pe", "pb"), "h30533": ("pb",), "931637": ("pb",)}
PREFER_DANJUAN_PE_SYMBOLS = {"CSIH30533"}
WEIGHT_URL = (
    "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/closeweight/"
)
CACHE = ROOT / "data" / "market_index_valuations.json"
CACHE_VERSION = 7
MIN_HISTORY_WEEKS = 52
MARKET_TZ = ZoneInfo("Asia/Shanghai")
_REFRESH_LOCK = Lock()
_CACHE_LOCK = Lock()
_QUEUE_LOCK = Lock()
_PENDING_REFRESHES = {}
_RETRY_AFTER = {}
_LOG = logging.getLogger(__name__)


def _get(url, *, user_agent=USER_AGENT, **kwargs):
    response = requests.get(url, headers={"User-Agent": user_agent}, timeout=12, **kwargs)
    response.raise_for_status()
    return response


def _number(value, *, percentile=False):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(number):
        return None
    valid = 0 <= number <= 100 if percentile else number > 0
    return number if valid else None


def _date_rows(points):
    return [[pd.Timestamp(stamp, unit="ms").strftime("%Y-%m-%d"), value] for stamp, value in points]


def _official_pe(code, today):
    params = {
        "indexCode": code, "startDate": "20000101", "endDate": today.strftime("%Y%m%d"),
    }
    try:
        response = _get(CSI_URL, params=params)
    except (requests.Timeout, requests.ConnectionError):
        response = _get(CSI_URL, params=params)
    rows = response.json()["data"]
    frame = pd.DataFrame(
        ((row["tradeDate"], row["close"], row["peg"]) for row in rows),
        columns=["date", "close", "pe"],
    )
    frame["date"] = pd.to_datetime(frame["date"], format="%Y%m%d", errors="coerce")
    frame = frame[~(frame.date.dt.month.eq(1) & frame.date.dt.day.eq(1))]
    for field in ("close", "pe"):
        frame[field] = pd.to_numeric(frame[field], errors="coerce")
    market = (
        frame.dropna(subset=["date", "close"]).query("close > 0")
        .sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    )
    frame = market.query("pe > 0").reset_index(drop=True)
    if frame.empty:
        raise ValueError(f"No official PE data for {code}")
    last = frame.iloc[-1]
    return {
        "date": last.date.strftime("%Y-%m-%d"),
        "start": frame.date.iloc[0].strftime("%Y-%m-%d"),
        "pe": float(last.pe),
        "close": float(last.close),
        "pe_pct": _date_rows(_rolling_percentile(frame)),
        "values": _date_rows(_weekly_series(frame)),
        "closes": _date_rows(_weekly_series(market, "close")),
        "recentCloses": {day.strftime("%Y-%m-%d"): float(close)
                         for day, close in market[["date", "close"]].tail(400).itertuples(index=False, name=None)},
    }


def _quote_date(timestamp):
    return datetime.fromtimestamp(int(timestamp) / 1000, MARKET_TZ).date().isoformat()


def _danjuan_percentile(value):
    percentile = _number(value, percentile=True)
    return round(100 * percentile, 6) if percentile is not None and percentile <= 1 else None


def _danjuan_symbol(slug, code):
    if slug in HK_INDICES:
        return HK_INDICES[slug].get("snapshot")
    if code == GOLD_ETF_CODE:
        return None
    prefix = "BJ" if code.startswith("899") else "SZ" if code in CNI_CODES or code.startswith("399") else "SH"
    return DJ_SYMBOLS.get(code, prefix + code)


def _refresh_danjuan(cached, now, slot):
    cached["danjuanSlot"] = slot
    try:
        payload = _get(DJ_LIST_URL, user_agent="Mozilla/5.0").json()
        data = payload["data"]
        if payload.get("result_code") != 0 or data["total_pages"] != 1 or len(data["items"]) != data["total_items"]:
            raise ValueError("Incomplete Xueqiu index valuation list")
        if len({row["index_code"] for row in data["items"]}) != data["total_items"]:
            raise ValueError("Duplicate Xueqiu index valuation codes")
        snapshots = {row["index_code"]: row for row in data["items"]}
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        _LOG.warning("Xueqiu index valuations: %s", error)
        return
    for slug, (code, _, _) in INDICES.items():
        data = snapshots.get(_danjuan_symbol(slug, code))
        if not data or not data.get("ts"):
            continue
        try:
            day = _quote_date(data["ts"])
            start = _quote_date(data["begin_at"]) if data.get("begin_at") else None
        except (ValueError, TypeError, OverflowError, OSError):
            continue
        cutoff = 17 if slug in HK_INDICES else 16
        latest = now.date() if now.hour >= cutoff else now.date() - timedelta(days=1)
        if day > latest.isoformat():
            continue
        pe, pb = _number(data.get("pe")), _number(data.get("pb"))
        if pe is None and pb is None:
            continue
        try:
            roe = float(data.get("roe"))
        except (TypeError, ValueError):
            roe = math.nan
        observation = {
            "date": day, "start": start, "pe": pe, "pb": pb,
            "pePct": _danjuan_percentile(data.get("pe_percentile")) if pe is not None else None,
            "pbPct": _danjuan_percentile(data.get("pb_percentile")) if pb is not None else None,
            "roe": round(100 * roe, 6) if math.isfinite(roe) else None,
        }
        cached["records"].setdefault(slug, {}).setdefault("valuations", {})[day] = observation


def _danjuan_valuation_history(symbol, metric, latest):
    payload = _get(DJ_HISTORY_URL.format(metric=metric, symbol=symbol),
                   user_agent="Mozilla/5.0", params={"day": "all"}).json()
    if payload.get("result_code") != 0:
        raise ValueError(f"Unexpected Xueqiu {metric} history for {symbol}")
    rows = {}
    for row in payload["data"][f"index_eva_{metric}_growths"]:
        if (value := _number(row.get(metric))) is None:
            continue
        try:
            day = _quote_date(row["ts"])
        except (ValueError, TypeError, OverflowError, OSError):
            continue
        if day <= latest:
            rows[day] = value
    return rows


def _balanced_valuation_history(spec, metric, today):
    """Read the public valuation series in its original Ping An Index methodology."""
    field = "pe_ttm" if metric == "pe" else "pb"
    payload = _get(BALANCED_URL.format(symbol=spec["symbol"]), params={"metric": field, "window": "all"}).json()
    meta = payload["meta"]
    if meta.get("metric") != field:
        raise ValueError(f"Unexpected metric for {spec['symbol']}")
    start = date.fromisoformat(spec["start"]) if "start" in spec else date.min
    end = min(today, date.fromisoformat(meta["as_of"]))
    rows = {}
    for row in payload["data"]["series"]:
        if row.get("calc_src") != "pingan_index":
            raise ValueError(f"Unexpected valuation methodology for {spec['symbol']}")
        day = date.fromisoformat(row["trade_date"])
        if start <= day <= end and day.weekday() < 5 and (value := _number(row["value"])) is not None:
            rows[day.isoformat()] = value
    if not rows:
        raise ValueError(f"No valid {field} history for {spec['symbol']}")
    return rows


def _jiucai_symbol(slug, code):
    symbol = HK_INDICES.get(slug, {}).get("symbol", code)
    if slug in ("hsi", "hstech"):
        return f"{symbol}.HI"
    if code == "980017":
        return f"{code}.CNI"
    if code.startswith("899"):
        return f"{code}.BJ"
    if code.startswith("399"):
        return f"{code}.SZ"
    suffix = "SH" if code.startswith("000") and code != "000813" else "CSI"
    return f"{symbol}.{suffix}"


def _jiucai_rows(group):
    payload = _get(JIUCAI_URL, params={"category": group}).json()
    if payload.get("category") != group or not isinstance(payload.get("rows"), list):
        raise ValueError(f"Unexpected Jiucai valuation category {group}")
    latest = date.fromisoformat(payload["new_update_time"]).isoformat()
    snapshots = {}
    for row in payload["rows"]:
        if row.get("not_applicable") or row.get("stale") or row.get("update_time") != latest:
            continue
        pb = _number(row.get("pb"))
        if pb is None:
            # Some otherwise populated records contain a provider placeholder with zero PB.
            continue
        roe = row.get("roe")
        start = row.get("start_date")
        try:
            start = date.fromisoformat(start).isoformat() if start else None
        except (TypeError, ValueError):
            start = None
        snapshots[row["code"]] = {
            "date": latest, "pb": pb, "pbPct": _number(row.get("pb_pct"), percentile=True), "pbStart": start,
            "roe": round(roe * 100, 6) if type(roe) in (int, float) and math.isfinite(roe) else None,
        }
    return snapshots


def _csi_factsheet_roe(code, today):
    url = CSI_FACTSHEET_URL.format(code)
    try:
        page = PdfReader(BytesIO(_get(url).content)).pages[0].extract_text(extraction_mode="layout")
    except (PdfReadError, IndexError) as error:
        raise ValueError(f"Unreadable CSI factsheet for {code}") from error
    if not re.search(rf"指数代码\s+{code}\s*$", page, re.M) or "计算用股本" not in page:
        raise ValueError(f"Unexpected CSI factsheet for {code}")
    report_date = re.search(r"^\s*(\d{4})年(\d{1,2})月(\d{1,2})日\s*$", page, re.M)
    pe = re.search(r"滚动市盈率\s+([\d.]+)\s*$", page, re.M)
    pb = re.search(r"市净率\s+([\d.]+)\s*$", page, re.M)
    if report_date and pe and pb:
        day = date(*(int(part) for part in report_date.groups()))
        if day <= today and (pb_value := _number(pb[1])) is not None and (pe_value := _number(pe[1])) is not None:
            return {"date": day.isoformat(), "roe": round(100 * pb_value / pe_value, 6), "url": url}
    return None


def _refresh_valuation_fallback(cached, now, slot):
    records = cached["records"]
    missing = {}
    for slug, (code, _, _) in INDICES.items():
        if code == GOLD_ETF_CODE:
            continue
        record = records.setdefault(slug, {})
        observations = record.get("valuations", {})
        latest = observations.get(max(observations, default=None), {})
        if latest.get("pbPct") is None or latest.get("roe") is None:
            missing[slug] = code

    with ThreadPoolExecutor(max_workers=4) as pool:
        snapshots = {group: pool.submit(_jiucai_rows, group)
                     for group in JIUCAI_GROUPS} if missing else {}
        histories = {}
        for slug, code in missing.items():
            if code not in BALANCED_PB_FALLBACK_CODES and code not in MAINLAND_BALANCED_METRICS and slug not in HK_BALANCED_METRICS:
                continue
            spec = HK_INDICES.get(slug, {"symbol": code})
            primary = HK_BALANCED_METRICS.get(slug, MAINLAND_BALANCED_METRICS.get(code, ()))
            for metric in ("pb", "pe"):
                if metric not in primary or not records[slug].get("balancedRows", {}).get(metric):
                    histories[slug, metric] = pool.submit(_balanced_valuation_history, spec, metric, now.date())

        candidates = {_jiucai_symbol(slug, code): slug for slug, code in missing.items()}
        for group, job in snapshots.items():
            for symbol, snapshot in (_result(job, f"Jiucai index valuations {group}") or {}).items():
                if (slug := candidates.get(symbol)) is None:
                    continue
                cutoff = 17 if slug in HK_INDICES else 16
                end = now.date() if now.hour >= cutoff else now.date() - timedelta(days=1)
                existing = records[slug].get("jiucai", {})
                if existing.get("date", "") <= snapshot["date"] <= end.isoformat():
                    records[slug]["jiucai"] = snapshot
        for (slug, metric), job in histories.items():
            if rows := _result(job, f"{slug} supplementary {metric} history"):
                records[slug].setdefault("balancedSupplement", {}).setdefault(metric, {}).update(rows)
        factsheets = {slug: pool.submit(_csi_factsheet_roe, code, now.date()) for slug, code in missing.items()
                      if code in CSI_FACTSHEET_ROE_CODES and records[slug].get("jiucai", {}).get("roe") is None}
        for slug, job in factsheets.items():
            if snapshot := _result(job, f"{slug} CSI factsheet ROE"):
                if snapshot["date"] >= records[slug].get("csiFactsheetRoe", {}).get("date", ""):
                    records[slug]["csiFactsheetRoe"] = snapshot
    cached["fallbackSlot"] = slot


def _cni_closes(code, now):
    today = now.date()
    latest = (today if now.hour >= 16 else today - timedelta(days=1)).isoformat()
    closes = {}
    start_year = 2000
    while start_year <= today.year:
        chunk_start = f"{start_year:04d}-01-01"
        chunk_end = min(today, date(start_year + 9, 12, 31)).isoformat()
        params = {"indexCode": code, "startDate": chunk_start, "endDate": chunk_end}
        try:
            payload = _get(CNI_DAILY_URL, params=params).json()
        except (requests.Timeout, requests.ConnectionError):
            payload = _get(CNI_DAILY_URL, params=params).json()
        data = payload.get("data")
        if data and data.get("data"):
            if data.get("indexCode") != code:
                raise ValueError(f"Unexpected CNI price history for {code}")
            fields = data["item"]
            timestamp_column, close_column = fields.index("timestamp"), fields.index("close")
            for row in data["data"]:
                day = _quote_date(row[timestamp_column])
                if chunk_start <= day <= latest and (value := _number(row[close_column])) is not None:
                    closes[day] = value
        start_year += 10
    if not closes:
        raise ValueError(f"No valid CNI closing prices for {code}")
    return closes


def _tencent_closes(code, now):
    symbol = "sh" + code
    latest = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    closes = {}
    for interval, count in (("week", 540), ("day", 400)):
        payload = _get(TENCENT_KLINE_URL, params={"param": f"{symbol},{interval},,,{count},none"}).json()
        for day, _, close, *_ in payload["data"][symbol][interval]:
            if date.fromisoformat(day) <= latest and (value := _number(close)) is not None:
                closes[day] = value
    if not closes:
        raise ValueError(f"No valid Tencent closing prices for {code}")
    return closes


def _hstech_closes(now):
    today = now.date()
    params = {
        "secid": "124.HSTECH", "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53", "klt": 101, "fqt": 0,
        "beg": "20200727", "end": today.strftime("%Y%m%d"), "lmt": 2500,
    }
    data = _get(HSTECH_KLINE_URL, params=params).json()["data"]
    if not data or data.get("code") != "HSTECH" or not data.get("klines"):
        raise ValueError("No Hang Seng TECH matching price history")
    closes = {}
    for row in data["klines"]:
        date, _, close = row.split(",")
        date = datetime.strptime(date, "%Y-%m-%d").date()
        if (date < today or (date == today and now.hour >= 17)) and (value := _number(close)) is not None:
            closes[date.isoformat()] = value
    return closes


def _hsi_closes(now):
    closes = {}
    for interval, count in (("week", 640), ("day", 400)):
        payload = _get(TENCENT_HK_KLINE_URL, params={"param": f"hkHSI,{interval},,,{count},qfq"}).json()
        for day, _, close, *_ in payload["data"]["hkHSI"][interval]:
            trade_date = date.fromisoformat(day)
            if (trade_date < now.date() or (trade_date == now.date() and now.hour >= 17)):
                if (value := _number(close)) is not None:
                    closes[day] = value
    if not closes:
        raise ValueError("No Hang Seng Index close history")
    return closes


def _csi_hk_history(code, start, now):
    today = now.date().isoformat()
    rows = _get(CSI_URL, params={
        "indexCode": code, "startDate": start.replace("-", ""), "endDate": today.replace("-", ""),
    }).json()["data"]
    if not rows or any(row["indexCode"] != code for row in rows):
        raise ValueError(f"Unexpected CSI history for {code}")
    closes, pe = {}, {}
    for row in rows:
        day = datetime.strptime(row["tradeDate"], "%Y%m%d").date().isoformat()
        if day < start or day > today or (day == today and now.hour < 17):
            continue
        if _number(row.get("tradingVol")) is None or (close := _number(row["close"])) is None:
            continue
        closes[day] = close
        pe[day] = _number(row.get("peg"))
    return {"closes": closes, "officialPe": pe}


def _weights(code):
    columns = ["日期Date", "指数代码 Index Code", "成份券代码Constituent Code", "权重(%)weight"]
    response = _get(f"{WEIGHT_URL}{code}closeweight.xls")
    frame = pd.read_excel(BytesIO(response.content), engine="xlrd", dtype=str, usecols=columns)
    date, codes, stocks, weights = (frame[column] for column in columns)
    if date.empty or date.nunique() != 1 or not codes.str.zfill(6).eq(code).all():
        raise ValueError(f"Unexpected weight snapshot for {code}")
    stocks = stocks.str.zfill(6)
    weights = pd.to_numeric(weights, errors="coerce")
    if (not stocks.str.fullmatch(r"\d{6}", na=False).all() or stocks.duplicated().any()
            or not weights.gt(0).all() or not 99 <= weights.sum() <= 101):
        raise ValueError(f"Invalid constituent weights for {code}")
    return datetime.strptime(date.iloc[0], "%Y%m%d").date().isoformat(), dict(zip(stocks, weights))


def _stock_pb(date):
    """Fetch same-day stock PB for indices sharing this weight date."""
    params = {
        "reportName": "RPT_VALUEANALYSIS_DET",
        "columns": "SECURITY_CODE,TRADE_DATE,PB_MRQ",
        "filter": f"(TRADE_DATE='{date}')", "pageSize": 4000,
        "sortColumns": "SECURITY_CODE", "sortTypes": "1",
    }
    values = {}
    page = 1
    while True:
        result = _get(EM_URL, params={**params, "pageNumber": page}).json().get("result")
        if not result or not result.get("data"):
            raise ValueError(f"No Eastmoney stock valuations for {date} page {page}")
        for row in result["data"]:
            code = row["SECURITY_CODE"]
            if row["TRADE_DATE"][:10] != date or code in values:
                raise ValueError(f"Invalid valuation date or duplicate stock {code}")
            values[code] = _number(row.get("PB_MRQ"))
        if page >= result["pages"]:
            return values
        page += 1


def _estimate_pb(weights, values):
    covered = [(weight, values.get(code)) for code, weight in weights.items()]
    eligible = [(weight, value) for weight, value in covered if value is not None]
    matched = sum(weight for weight, _ in eligible)
    coverage = matched / sum(weights.values()) * 100
    if coverage < 95:
        return None
    return {
        "value": round(matched / sum(weight / value for weight, value in eligible), 4),
        "coverage": round(coverage, 1),
    }


def _result(job, label):
    try:
        return job.result()
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, ImportError) as error:
        _LOG.warning("%s: %s", label, error)
        return None


def _refresh_hk(cached, now, slot, slugs):
    records = cached["records"]
    specs = {slug: HK_INDICES[slug] for slug in slugs}
    for slug in specs:
        records.setdefault(slug, {})
    with ThreadPoolExecutor(max_workers=5) as pool:
        price_sources = {"hsi": _hsi_closes, "hstech": _hstech_closes}
        price_jobs = {slug: pool.submit(fetch_closes, now)
                      for slug, fetch_closes in price_sources.items() if slug in specs}
        csi_jobs = {slug: pool.submit(_csi_hk_history, spec["symbol"], spec["start"], now)
                    for slug, spec in specs.items() if "etf" in spec}
        history_jobs = {(slug, metric): pool.submit(_balanced_valuation_history, spec, metric, now.date())
                        for slug, spec in specs.items() for metric in HK_BALANCED_METRICS.get(slug, ())}
        for slug, job in price_jobs.items():
            if closes := _result(job, f"{slug} close history"):
                records[slug].setdefault("closes", {}).update(closes)
        for slug, job in csi_jobs.items():
            if data := _result(job, f"{slug} CSI history"):
                for key, rows in data.items():
                    records[slug].setdefault(key, {}).update(rows)
        for (slug, metric), job in history_jobs.items():
            if rows := _result(job, f"{slug} {metric} history"):
                records[slug].setdefault("balancedRows", {}).setdefault(metric, {}).update(rows)
    cached["hkSlot"] = slot


def _refresh(cached, now, slot, slugs):
    records = cached.get("records", {})
    mainland = {slug: INDICES[slug][0] for slug in slugs}
    standard_pb = {slug: code for slug, code in mainland.items()
                   if code not in MAINLAND_BALANCED_METRICS and code != GOLD_ETF_CODE}
    for slug in mainland:
        records.setdefault(slug, {})
    with ThreadPoolExecutor(max_workers=4) as pool:
        pe_jobs = {slug: pool.submit(_official_pe, code, now.date())
                   for slug, code in mainland.items() if code not in CNI_CODES | TENCENT_CLOSE_CODES}
        weight_jobs = {slug: pool.submit(_weights, code) for slug, code in standard_pb.items()}
        history_jobs = {(slug, metric): pool.submit(_balanced_valuation_history, {"symbol": code}, metric, now.date())
                        for slug, code in mainland.items() for metric in MAINLAND_BALANCED_METRICS.get(code, ())}
        price_jobs = {
            slug: pool.submit(_cni_closes if code in CNI_CODES else _tencent_closes, code, now)
            for slug, code in mainland.items() if code in CNI_CODES | TENCENT_CLOSE_CODES
        }
        for slug, job in pe_jobs.items():
            record = records[slug]
            pe = _result(job, f"{slug} official PE")
            if pe and pe["date"] >= record.get("official", {}).get("date", ""):
                record["official"] = pe
        for (slug, metric), job in history_jobs.items():
            if rows := _result(job, f"{slug} {metric} history"):
                records[slug].setdefault("balancedRows", {}).setdefault(metric, {}).update(rows)
        for slug, job in price_jobs.items():
            if closes := _result(job, f"{slug} closing prices"):
                if mainland[slug] in CNI_CODES:
                    records[slug].setdefault("cniCloses", {}).update(closes)
                else:
                    records[slug]["tencentCloses"] = closes
        snapshots = {}
        for slug, job in weight_jobs.items():
            if snapshot := _result(job, f"{slug} official weights"):
                date, weights = snapshot
                if date not in records[slug].get("estimates", {}):
                    snapshots[slug] = (date, weights)
        stock_jobs = {date: pool.submit(_stock_pb, date) for date in {s[0] for s in snapshots.values()}}
        stock_values = {date: _result(job, f"Eastmoney stock PB {date}") for date, job in stock_jobs.items()}
    for slug, (date, weights) in snapshots.items():
        if values := stock_values.get(date):
            if pb := _estimate_pb(weights, values):
                records[slug].setdefault("estimates", {})[date] = {"pb": pb}
    return {**cached, "version": CACHE_VERSION, "slot": slot, "records": records}


def _refresh_detail_history(slug, record, now, slot):
    if record.get("chartHistorySlot") == slot:
        return False
    code = INDICES[slug][0]
    symbol = _danjuan_symbol(slug, code)
    if symbol and (record.get("valuations") or record.get("pb_api")):
        cutoff = 17 if slug in HK_INDICES else 16
        latest = now.date() if now.hour >= cutoff else now.date() - timedelta(days=1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = {metric: pool.submit(_danjuan_valuation_history, symbol, metric, latest.isoformat())
                    for metric in ("pe", "pb")}
            for metric, job in jobs.items():
                rows = _result(job, f"{slug} Xueqiu {metric} history")
                if rows and len(_weekly_points(rows)) > MIN_HISTORY_WEEKS + 1:
                    record.setdefault("danjuanHistory", {}).setdefault(metric, {}).update(rows)

    if (code in BALANCED_PB_FALLBACK_CODES and not record.get("danjuanHistory", {}).get("pb")
            and not record.get("balancedRows", {}).get("pb")):
        try:
            rows = _balanced_valuation_history({"symbol": code}, "pb", now.date())
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            _LOG.warning("%s PB history: %s", slug, error)
        else:
            record.setdefault("balancedPbHistory", {}).update(rows)

    record["chartHistorySlot"] = slot
    return True


def _read_valuation_cache():
    with _CACHE_LOCK:
        try:
            cached = _load_payload(CACHE)
        except (FileNotFoundError, ValueError):
            cached = {}
    if not isinstance(cached, dict):
        cached = {}
    version = cached.get("version")
    if version == 2:
        cached.pop("hkSlot", None)
        cached.pop("hkHistoryEtag", None)
        for record in cached.get("records", {}).values():
            record.pop("history", None)
            record.pop("historySlot", None)
    elif version != CACHE_VERSION and version not in (3, 4, 5, 6):
        cached = {"records": {
            slug: {"official": entry["official"]}
            for slug, entry in cached.get("records", {}).items() if "official" in entry
        }}
    if version in (2, 3):
        for record in cached.get("records", {}).values():
            record.pop("psRows", None)
            if "estimates" in record:
                record["estimates"] = {day: {"pb": values["pb"]}
                                       for day, values in record["estimates"].items() if values.get("pb")}
    cached["version"] = CACHE_VERSION
    cached.setdefault("records", {})
    return cached, version


def _valuation_slot(now):
    return f"{now:%Y-%m-%d}-{'evening' if now.hour >= 18 else 'day'}"


def _refresh_needs(cached, version, slot, slug):
    records = cached["records"]
    refresh_all = cached.get("slot") != slot or version in (4, 5, 6)
    refresh_hk_all = cached.get("hkSlot") != slot or version in (4, 5, 6)
    mainland = [key for key in INDICES if key not in HK_INDICES and (refresh_all or key not in records)]
    hong_kong = [key for key in HK_INDICES if refresh_hk_all or key not in records]
    detail = (slug in INDICES and INDICES[slug][0] != GOLD_ETF_CODE
              and records.get(slug, {}).get("chartHistorySlot") != slot)
    has_new = any(key not in records for key in INDICES)
    return (
        mainland,
        hong_kong,
        cached.get("danjuanSlot") != slot or has_new,
        cached.get("fallbackSlot") != slot or has_new,
        detail,
    )


def load_index_valuations(slug=None):
    """Refresh each source at most once per Shanghai day session and retain last good data."""
    with _REFRESH_LOCK:
        now = datetime.now(MARKET_TZ)
        slot = _valuation_slot(now)
        cached, version = _read_valuation_cache()
        pending, pending_hk, refresh_danjuan, refresh_fallback, refresh_detail = _refresh_needs(cached, version, slot, slug)
        if pending:
            cached = _refresh(cached, now, slot, pending)
        if pending_hk:
            _refresh_hk(cached, now, slot, pending_hk)
        if refresh_danjuan:
            _refresh_danjuan(cached, now, slot)
        if refresh_fallback:
            _refresh_valuation_fallback(cached, now, slot)
        if refresh_detail:
            _refresh_detail_history(slug, cached["records"][slug], now, slot)
        if version != CACHE_VERSION or pending or pending_hk or refresh_danjuan or refresh_fallback or refresh_detail:
            with _CACHE_LOCK:
                _atomic_json(cached, CACHE)
    return cached["records"]


def _refresh_valuation_queue(slug):
    while True:
        retry_after = 0
        try:
            load_index_valuations(slug)
        except Exception:
            _LOG.exception("Refreshing index valuations for %s", slug or "the index list")
            retry_after = monotonic() + 30
        with _QUEUE_LOCK:
            _RETRY_AFTER[slug] = retry_after
            del _PENDING_REFRESHES[slug]
            if not _PENDING_REFRESHES:
                return
            slug = next(iter(_PENDING_REFRESHES))


def _schedule_valuation_refresh(slug):
    """Coalesce requests by page and serialize updates to the shared snapshot."""
    with _QUEUE_LOCK:
        if slug in _PENDING_REFRESHES:
            return True
        if monotonic() < _RETRY_AFTER.get(slug, 0):
            return False
        start_worker = not _PENDING_REFRESHES
        _PENDING_REFRESHES[slug] = None
        if start_worker:
            try:
                Thread(target=_refresh_valuation_queue, args=(slug,), daemon=True).start()
            except RuntimeError:
                _LOG.exception("Starting the index valuation refresh worker")
                del _PENDING_REFRESHES[slug]
                _RETRY_AFTER[slug] = monotonic() + 30
                return False
        return True


def _estimated_pb_series(record, include_history):
    observations = sorted((date, values["pb"]) for date, values in record.get("estimates", {}).items() if values.get("pb"))
    if not observations:
        return {}, []
    date, latest = observations[-1]
    series = pd.Series(
        [row["value"] for _, row in observations],
        index=pd.to_datetime([day for day, _ in observations]),
    )
    points = []
    samples = series if include_history else series.iloc[-1:]
    for end, value in samples.items():
        prior = series[(series.index < end) & (series.index >= end - pd.DateOffset(years=10))]
        if len(prior) >= 71:
            points.append([end.strftime("%Y-%m-%d"), round(float((prior < value).mean() * 100), 1)])
    pct = points[-1][1] if points and points[-1][0] == date else None
    return {**latest, "date": date, "pct": pct}, points


def _weekly_points(values):
    weeks = {}
    for day, value in sorted(values.items()):
        weeks[date.fromisoformat(day).isocalendar()[:2]] = [day, value]
    return list(weeks.values())


def _weekly_valuation_percentiles(values, include_history=True):
    dates = [pd.Timestamp(day) for day, _ in values]
    ratios = [value for _, value in values]
    points = []
    minimum = MIN_HISTORY_WEEKS
    window = pd.DateOffset(years=10)
    if include_history:
        positions = range(minimum, len(values))
    else:
        latest = next((index for index in reversed(range(len(values))) if ratios[index] is not None), -1)
        positions = (latest,) if latest >= minimum else ()
    for i in positions:
        start = bisect_left(dates, dates[i] - window)
        prior = [ratio for ratio in ratios[start:i] if ratio is not None]
        day, value = values[i]
        if len(prior) >= minimum:
            pct = round(100 * sum(ratio < value for ratio in prior) / len(prior), 2) if value is not None else None
            points.append([day, pct])
    return points


def _metric_entry(metric, source, values, history, include_history):
    day, value = next(((day, value) for day, value in reversed(values) if value is not None), (None, None))
    entry = {metric: value, metric + "Date": day, metric + "Pct": dict(history).get(day),
             metric + "Source": source}
    if include_history:
        entry.update({metric + "Values": values, metric + "History": history, metric + "HistorySource": source})
    return entry


def _market_summary(closes):
    if not closes:
        return {}
    days = sorted(closes)
    latest = days[-1]
    as_of = date.fromisoformat(latest)
    summary = {"priceDate": latest, "latestPrice": closes[latest]}
    if len(days) >= 2:
        summary["changePct"] = round((closes[latest] / closes[days[-2]] - 1) * 100, 2)
    targets = {
        "returnYtd": date(as_of.year - 1, 12, 31),
        "return1w": as_of - timedelta(days=7),
        "return1m": as_of - timedelta(days=30),
        "return3m": as_of - timedelta(days=90),
        "return1y": (pd.Timestamp(as_of) - pd.DateOffset(years=1)).date(),
    }
    for field, target in targets.items():
        end = bisect_right(days, target.isoformat())
        if end and (target - date.fromisoformat(days[end - 1])).days <= 7:
            summary[field] = round((closes[latest] / closes[days[end - 1]] - 1) * 100, 2)
    start = (as_of - timedelta(days=30)).isoformat()
    summary["trend"] = [closes[day] for day in days[bisect_left(days, start):]]
    return summary


def _apply_danjuan(entry, record, symbol, include_history):
    observations = record.get("valuations", {})
    pb_legacy = record.get("pb_api", {})
    if observations:
        latest = observations[max(observations)]
        if latest.get("roe") is not None:
            entry.update(roe=latest["roe"], roeDate=latest["date"], roeSource="danjuan")
    for metric in ("pe", "pb"):
        same_source = {}
        if metric == "pb":
            same_source.update({day: (obs["value"], obs["pct"]) for day, obs in pb_legacy.items()})
        same_source.update({day: (obs[metric], obs.get(metric + "Pct")) for day, obs in observations.items()
                            if obs.get(metric) is not None})
        if same_source:
            day = max(same_source)
            value, pct = same_source[day]
            entry.update({metric: value, metric + "Date": day, metric + "Pct": pct, metric + "Source": "danjuan"})
            if metric == "pb":
                entry["pbCoverage"] = None
        if not include_history:
            continue
        if rows := record.get("danjuanHistory", {}).get(metric):
            values = _weekly_points(rows)
            if (metric == "pe" and entry.get("peHistorySource") == "csi"
                    and symbol not in PREFER_DANJUAN_PE_SYMBOLS
                    and entry.get("peValues") and entry["peValues"][0][0] < values[0][0]):
                entry["referencePe"] = {"source": "danjuan", "values": values}
                continue
            if metric == "pe" and entry.get("peValues"):
                entry["referencePe"] = {"source": entry["peHistorySource"], "values": entry["peValues"]}
            history = _weekly_valuation_percentiles(values)
            source = "danjuan"
        elif metric == "pb" and (rows := record.get("balancedPbHistory")):
            values = _weekly_points(rows)
            history = _weekly_valuation_percentiles(values)
            source = "balanced"
        elif not entry.get(metric + "Values") and not entry.get(metric + "History") and same_source:
            points = sorted(same_source.items())
            values = [[day, value] for day, (value, _) in points]
            history = [[day, pct] for day, (_, pct) in points if pct is not None]
            source = "danjuanSnapshot"
        else:
            continue
        entry.update({metric + "Values": values, metric + "History": history, metric + "HistorySource": source})
        if metric == "pe":
            entry["start"] = values[0][0]
    if include_history and symbol:
        entry["snapshotSymbol"] = symbol


def _apply_valuation_fallback(entry, record, include_history):
    if entry.get("pbPct") is not None and entry.get("roe") is not None:
        return
    balanced = record.get("balancedRows", {})
    supplement = record.get("balancedSupplement", {})
    pb_rows = {**record.get("balancedPbHistory", {}), **balanced.get("pb", {}), **supplement.get("pb", {})}
    jiucai = record.get("jiucai", {})
    if entry.get("pbPct") is None:
        current_day = entry.get("pbDate") or ""
        if pb_rows and max(pb_rows) >= current_day:
            values = _weekly_points(pb_rows)
            history = _weekly_valuation_percentiles(values, include_history)
            pb = _metric_entry("pb", "balanced", values, history, include_history)
            if pb["pbPct"] is not None:
                entry.update(pb, pbCoverage=None)
                cutoff = (pd.Timestamp(pb["pbDate"]) - pd.DateOffset(years=10)).date().isoformat()
                entry["pbPctStart"] = next(day for day, _ in values if day >= cutoff)
        if (entry.get("pbPct") is None and jiucai.get("pbPct") is not None
                and jiucai["date"] >= current_day):
            entry.update(pb=jiucai["pb"], pbPct=jiucai["pbPct"], pbDate=jiucai["date"],
                         pbSource="jiucai", pbCoverage=None, pbPctStart=jiucai.get("pbStart"))

    if entry.get("roe") is None:
        if jiucai.get("roe") is not None:
            entry.update(roe=jiucai["roe"], roeDate=jiucai["date"], roeSource="jiucai")
        elif pb_rows:
            day = max(pb_rows)
            if pe := supplement.get("pe", {}).get(day) or balanced.get("pe", {}).get(day):
                entry.update(roe=round(100 * pb_rows[day] / pe, 6), roeDate=day, roeSource="balanced-implied")
        if entry.get("roe") is None and (factsheet := record.get("csiFactsheetRoe")):
            entry.update(roe=factsheet["roe"], roeDate=factsheet["date"], roeSource="csi-factsheet-implied",
                         roeSourceUrl=factsheet["url"])


def _hk_entry(slug, record, include_history):
    spec = HK_INDICES[slug]
    closes = record.get("closes", {})
    entry = {
        "market": "HK", "indexSymbol": spec["symbol"], "etfCode": spec.get("etf"), "benchmark": spec.get("benchmark"),
    }
    series = {metric: (rows, "balanced") for metric, rows in record.get("balancedRows", {}).items()}
    official_pe = record.get("officialPe", {})
    if any(value is not None for value in official_pe.values()):
        series["pe"] = (official_pe, "csi")
    close_latest = max(closes, default=None)
    close_start = min(closes, default=None)
    for metric in ("pe", "pb"):
        rows, source = series.get(metric, ({}, None))
        if rows and source == "balanced" and close_latest and slug in ("h30533", "hstech", "931637"):
            rows = {day: value for day, value in rows.items()
                    if day in closes or day < close_start or day > close_latest}
        if rows:
            values = _weekly_points(rows)
            history = _weekly_valuation_percentiles(values, include_history)
        else:
            values, history = [], []
        entry.update(_metric_entry(metric, source, values, history, include_history))
    entry.update(_market_summary(closes))
    _apply_danjuan(entry, record, spec.get("snapshot"), include_history)
    _apply_valuation_fallback(entry, record, include_history)
    pe_date = entry["peDate"]
    close_date = pe_date if pe_date in closes else close_latest
    entry.update(close=closes.get(close_date), closeDate=close_date)
    if include_history:
        entry.update({
            "start": entry["peValues"][0][0] if entry["peValues"] else None,
            "csiSource": spec["source"], "snapshotSymbol": spec.get("snapshot"),
            "closeHistory": [[day, round(value, 2)] for day, value in _weekly_points(closes)],
            "valuationHistorySource": entry.get("peHistorySource"),
        })
    return entry


def index_valuation_data(slug=None, *, refresh_in_background=False):
    refreshing = False
    if refresh_in_background:
        cached, version = _read_valuation_cache()
        slot = _valuation_slot(datetime.now(MARKET_TZ))
        needs = _refresh_needs(cached, version, slot, slug)
        if version != CACHE_VERSION or any(needs):
            refreshing = _schedule_valuation_refresh(slug)
        raw = cached["records"]
    else:
        raw = load_index_valuations(slug)
    include_history = slug is not None
    entries = []
    for key, (code, name, category) in INDICES.items():
        if slug is not None and key != slug:
            continue
        record = raw.get(key, {})
        index = {"slug": key, "code": code, "name": name, "category": category}
        if key in HK_INDICES:
            entries.append({**index, **_hk_entry(key, record, slug is not None)})
            continue
        if code == GOLD_ETF_CODE:
            closes = record.get("tencentCloses", {})
            entry = {**index, **_market_summary(closes), "priceOnly": True, "closeSource": "tencent"}
            if slug is not None:
                entry.update({
                    "benchmark": "上海黄金交易所 Au99.99 合约收盘价",
                    "benchmarkSource": GOLD_BENCHMARK_URL,
                    "closeHistory": _weekly_points(closes),
                })
            entries.append(entry)
            continue
        if etf_code := MAINLAND_ETF_CODES.get(code):
            index["etfCode"] = etf_code
        pe = record.get("official", {})
        date = pe.get("date")
        pe_pct = pe.get("pe_pct", [])
        pb, pb_points = _estimated_pb_series(record, include_history)
        entry = {
            **index,
            "peDate": date, "close": pe.get("close"), "closeDate": date,
            "pe": pe.get("pe"), "pePct": pe_pct[-1][1] if pe_pct and pe_pct[-1][0] == date else None,
            "peSource": "csi" if pe else None,
            "pb": pb.get("value"), "pbPct": pb.get("pct"), "pbDate": pb.get("date"),
            "pbSource": "estimate" if pb else None,
            "pbCoverage": pb.get("coverage"),
        }
        if slug is not None:
            entry.update({
                "start": pe.get("start"), "peHistory": pe_pct, "peValues": pe.get("values", []),
                "closeHistory": pe.get("closes", []), "pbHistory": pb_points,
                "csiSource": CSI_DETAIL_URL + code if code not in CNI_CODES else "https://www.csindex.com.cn/",
            })
            if pe:
                entry["peHistorySource"] = "csi"
        for metric, rows in record.get("balancedRows", {}).items():
            values = _weekly_points(rows)
            history = _weekly_valuation_percentiles(values, include_history)
            entry.update(_metric_entry(metric, "balanced", values, history, slug is not None))
            if metric == "pe" and slug is not None and values:
                entry["start"] = values[0][0]
        _apply_danjuan(entry, record, _danjuan_symbol(key, code), slug is not None)
        _apply_valuation_fallback(entry, record, include_history)
        if code in CNI_CODES:
            closes = record.get("cniCloses", {})
            if closes:
                entry["closeSource"] = "cni-close"
        elif code in TENCENT_CLOSE_CODES:
            closes = record.get("tencentCloses", {})
            if closes:
                entry["closeSource"] = "tencent"
                if slug is not None:
                    entry["closeHistory"] = _weekly_points(closes)
        else:
            closes = pe.get("recentCloses", {})
        entry.update(_market_summary(closes))
        if closes:
            close_date = entry["peDate"] if entry["peDate"] in closes else max(closes)
            entry.update(close=closes[close_date], closeDate=close_date)
        if code in CNI_CODES and slug is not None:
            entry.update(cniSource=CNI_DETAIL_URL + code, closeHistory=_weekly_points(closes))
        entries.append(entry)
    payload = {"indices": entries}
    if refresh_in_background:
        payload["refreshing"] = refreshing
    return payload


if __name__ == "__main__":
    print(json.dumps(index_valuation_data(), ensure_ascii=False, indent=2))
