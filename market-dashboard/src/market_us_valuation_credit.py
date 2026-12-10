"""生成美股估值与信用页面，各来源独立更新与回退。"""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
from market_investor_surveys import fetch_aaii, fetch_bofa
from market_credit_macro import fetch_ccc, fetch_curve, fetch_sloos


ROOT = Path(__file__).resolve().parents[1]
SHILLER = "https://shillerdata.com/"
OAS = "BAMLH0A0HYM2"
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"
BUFFETT_API = "https://usmacro.com/api/history/buffett_indicator"
TREASURY_RATES = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv"


def cape_history(sheet, current_month):
    """读取标准 CAPE 列。Excel 的 2020.1 表示十月。"""
    header = sheet.index[sheet.iloc[:, 0].eq("Date")][0]
    cape_column = sheet.columns[sheet.loc[header].eq("CAPE")][0]
    data = sheet.loc[header + 1:, [sheet.columns[0], cape_column]].copy()
    data.columns = ["month", "cape"]
    months = pd.to_numeric(data.month, errors="coerce")
    data["cape"] = pd.to_numeric(data.cape, errors="coerce")
    data = data.loc[months.notna() & np.isfinite(data.cape) & data.cape.gt(0)].copy()
    data.index = pd.PeriodIndex([f"{m:.2f}".replace(".", "-") for m in months.loc[data.index]], freq="M")
    values = data.loc[data.index < pd.Period(current_month, freq="M"), "cape"].sort_index()
    values = values[~values.index.duplicated(keep="last")]
    if values.empty:
        raise ValueError("标准 CAPE 无有效历史")
    values = values.reindex(pd.period_range(values.index.min(), values.index.max(), freq="M"))
    ranks = values.rolling(240, min_periods=240).rank(method="max", pct=True) * 100
    return [[str(month), float(v) if pd.notna(v) else None, round(float(r), 4) if pd.notna(r) else None]
            for (month, v), r in zip(values.items(), ranks)]


def fetch_shiller_sheet():
    page = requests.get(SHILLER, timeout=15)
    page.raise_for_status()
    match = re.search(r'href="([^"]*/ie_data\.xls(?:\?[^"]*)?)"', page.text, re.I)
    if not match:
        raise ValueError("Shiller 页面缺少 ie_data.xls 下载链接")
    response = requests.get(urljoin(SHILLER, unescape(match[1])), timeout=25)
    response.raise_for_status()
    return pd.read_excel(BytesIO(response.content), sheet_name="Data", header=None)


def monthly_stock_bond(sheet, current_month):
    header = sheet.index[sheet.iloc[:, 0].eq("Date")][0]
    frame = sheet.iloc[header + 1:].copy()
    frame.columns = sheet.loc[header].astype(str).str.strip()
    frame = frame[["Date", "P", "E", "Rate GS10"]].apply(pd.to_numeric, errors="coerce").dropna()
    frame = frame.loc[frame.P.gt(0)].sort_values("Date").drop_duplicates("Date", keep="last")
    rows = []
    for date, price, earnings, rate in frame.itertuples(index=False, name=None):
        month = f"{date:.2f}".replace(".", "-")
        if month < current_month:
            rows.append([month, round(100 * earnings / price - rate, 4)])
    return rows


def stock_bond_history(sheet, current_month, prices, rates):
    """保留完整月度历史，另附同日收盘价和国债利率的最新估算。

    盈利月份独立存储；不把尚未发布的盈利填成当日实际数据。
    """
    monthly = monthly_stock_bond(sheet, current_month)
    if not monthly:
        raise ValueError("ERP 无完整月度历史")
    header = sheet.index[sheet.iloc[:, 0].eq("Date")][0]
    frame = sheet.iloc[header + 1:].copy()
    frame.columns = sheet.loc[header].astype(str).str.strip()
    earnings = frame[["Date", "E"]].apply(pd.to_numeric, errors="coerce").dropna()
    earnings = earnings.sort_values("Date").drop_duplicates("Date", keep="last")
    earnings["month"] = earnings.Date.map(lambda d: f"{d:.2f}".replace(".", "-"))
    earnings = earnings.loc[earnings.month < current_month]
    if earnings.empty:
        raise ValueError("ERP 缺少已发布盈利")
    inputs = pd.concat({"price": prices, "rate": rates}, axis=1, sort=True).replace([np.inf, -np.inf], np.nan).dropna()
    inputs = inputs.loc[inputs.price.gt(0)].sort_index()
    if inputs.empty:
        raise ValueError("ERP 缺少同日收盘价和国债利率")
    day, quote = inputs.index[-1], inputs.iloc[-1]
    eligible = earnings.loc[earnings.month < day.strftime("%Y-%m")]
    if eligible.empty:
        raise ValueError("ERP 盈利月份晚于报价")
    last_earnings = eligible.iloc[-1]
    rows = [[pd.Period(month, freq="M").end_time.strftime("%Y-%m-%d"), value]
            for month, value in monthly]
    if day.strftime("%Y-%m-%d") <= rows[-1][0]:
        raise ValueError("ERP 日度报价未超过月度历史")
    earnings_yield = 100 * float(last_earnings.E) / quote.price
    rows.append([day.strftime("%Y-%m-%d"), round(float(earnings_yield - quote.rate), 4),
                 float(earnings_yield), float(quote.rate), str(last_earnings.month),
                 "estimate", float(quote.price)])
    return rows


def fetch_treasury_daily():
    year = datetime.now(ZoneInfo("America/New_York")).year
    response = requests.get(f"{TREASURY_RATES}/{year}/all", params={
        "type": "daily_treasury_yield_curve", "field_tdr_date_value": str(year),
        "_format": "csv"}, timeout=25)
    response.raise_for_status()
    frame = pd.read_csv(BytesIO(response.content))
    dates = pd.to_datetime(frame["Date"], format="%m/%d/%Y")
    values = pd.Series(pd.to_numeric(frame["10 Yr"], errors="coerce").values, index=dates)
    # 跨年初几天财政部当年CSV可能尚未含有效报价，保留官方FRED作为回退。
    if values.dropna().empty:
        return fred_series("DGS10")
    return values[~values.index.duplicated(keep="last")].sort_index()


def signal_rows(series, monthly=False):
    values = series.replace([np.inf, -np.inf], np.nan).dropna().sort_index()
    return [[date.strftime("%Y-%m" if monthly else "%Y-%m-%d"), round(float(value), 5)]
            for date, value in values.items()]


def fetch_volatility():
    near = fred_series("VIXCLS")
    far = fred_series("VXVCLS")
    return signal_rows(near.div(far.where(far > 0)))


def fetch_margin():
    response = requests.get("https://www.finra.org/sites/default/files/2021-03/margin-statistics.xlsx", timeout=20)
    response.raise_for_status()
    frame = pd.read_excel(BytesIO(response.content))
    balance = pd.to_numeric(frame["Debit Balances in Customers' Securities Margin Accounts"], errors="coerce")
    balance.index = pd.PeriodIndex(frame["Year-Month"], freq="M")
    balance = balance.sort_index().asfreq("M")
    balance = balance.reindex(pd.period_range(balance.index.min(), balance.index.max(), freq="M"))
    return signal_rows((balance / balance.shift(12) - 1) * 100, monthly=True)


def fetch_breadth():
    now = datetime.now(ZoneInfo("America/New_York"))
    prices = {}
    for ticker in ("RSP", "SPY"):
        response = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}",
                                params={"interval": "1d", "range": "10y"},
                                headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        response.raise_for_status()
        data = response.json()["chart"]["result"][0]
        dates = pd.to_datetime(data["timestamp"], unit="s", utc=True).tz_convert("America/New_York").normalize()
        series = pd.Series(data["indicators"]["adjclose"][0]["adjclose"], index=dates)
        if now.hour < 16:
            series = series.loc[series.index < pd.Timestamp(now).normalize()]
        prices[ticker] = series[~series.index.duplicated(keep="last")]
    return signal_rows(prices["RSP"] / prices["SPY"].where(prices["SPY"] > 0))


def fetch_sp500_daily():
    response = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC",
                            params={"interval": "1d", "period1": -404697600,
                                    "period2": int(datetime.now(timezone.utc).timestamp())},
                            headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    response.raise_for_status()
    result = response.json()["chart"]["result"][0]
    dates = pd.to_datetime(result["timestamp"], unit="s", utc=True).tz_convert("America/New_York")
    series = pd.Series(result["indicators"]["quote"][0]["close"], index=dates)
    now = datetime.now(ZoneInfo("America/New_York"))
    series.index = series.index.tz_localize(None).normalize()
    if now.hour < 16:
        series = series.loc[series.index < pd.Timestamp(now.date())]
    series = series.loc[series.index >= "1957-03-01"].dropna()
    return series[~series.index.duplicated(keep="last")].sort_index()


def fetch_sp500_monthly(prices=None):
    series = fetch_sp500_daily() if prices is None else prices
    month = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m")
    series = series.loc[series.index.strftime("%Y-%m") < month]
    values = series.dropna().groupby(series.dropna().index.strftime("%Y-%m")).last()
    return [[month, float(value)] for month, value in values.items()]


def fetch_cnn_rows(directory):
    from market_cnn_fear_greed import load_cnn_market_data
    result = load_cnn_market_data(directory / "market_cnn_fear_greed_cache.json")
    if result.get("cnn", {}).get("failed"):
        raise ValueError("CNN 更新失败")
    return [[date, score, rating] for date, score, rating in
            zip(result["dates"], result["fg"], result["ratings"])]


def fred_series(name, start=None):
    params = {"id": name}
    if start:
        params["cosd"] = start
    response = requests.get(FRED_CSV, params=params, timeout=20)
    response.raise_for_status()
    frame = pd.read_csv(BytesIO(response.content), na_values=["."])
    dates = pd.to_datetime(frame["observation_date"], format="%Y-%m-%d")
    values = pd.Series(pd.to_numeric(frame[name], errors="raise").values, index=dates)
    return values[~values.index.duplicated(keep="last")].sort_index()


def credit_history(oas, treasury):
    sessions = treasury.dropna().index
    valid = oas.index.isin(sessions) & (oas.index.dayofweek < 5) & np.isfinite(oas)
    values = oas.loc[valid].sort_index()
    if values.empty:
        raise ValueError("HY OAS 无有效债市交易日")
    basis_points = (values * 100).round(4)
    changes = basis_points.diff(20)
    return [[day.strftime("%Y-%m-%d"), float(value), round(float(delta), 4) if pd.notna(delta) else None]
            for (day, value), delta in zip(basis_points.items(), changes)]


def fetch_credit():
    spread = fred_series(OAS)
    if spread.dropna().empty:
        raise ValueError("FRED 利差数据为空")
    treasury = fred_series("DGS10", spread.index.min().date().isoformat())
    return credit_history(spread, treasury)


def buffett_history(payload):
    """整段使用同一提供方的日频口径，不与旧Z.1季度序列拼接。"""
    if payload.get("indicator_id") != "buffett_indicator":
        raise ValueError("巴菲特指标标识错误")
    rows = {}
    for item in payload["data"]:
        day = datetime.strptime(item["date"], "%Y-%m-%d").strftime("%Y-%m-%d")
        value = float(item["value"])
        if not np.isfinite(value) or value <= 0:
            raise ValueError("巴菲特指标包含无效值")
        rows[day] = [day, value]
    result = sorted(rows.values())
    if not result or result[-1][0] != payload.get("newest"):
        raise ValueError("巴菲特指标历史与截止日期不一致")
    return result


def fetch_buffett():
    response = requests.get(BUFFETT_API, timeout=25)
    response.raise_for_status()
    return buffett_history(response.json())


def buffett_fed_history(buffett_rows, gdp, walcl):
    """计算加入美联储总资产的改良版巴菲特指标：总市值 / (GDP + 美联储总资产)。"""
    if not buffett_rows:
        raise ValueError("改良版巴菲特指标缺少巴菲特指标基础序列")
    gdp_clean = gdp.replace([np.inf, -np.inf], np.nan).dropna()
    gdp_clean = gdp_clean.loc[gdp_clean.gt(0)].sort_index()
    walcl_clean = walcl.replace([np.inf, -np.inf], np.nan).dropna()
    walcl_clean = walcl_clean.loc[walcl_clean.gt(0)].sort_index()
    if gdp_clean.empty or walcl_clean.empty:
        raise ValueError("改良版巴菲特指标缺少 GDP 或美联储总资产数据")
    base = pd.DataFrame({
        "date": pd.to_datetime([row[0] for row in buffett_rows], format="%Y-%m-%d"),
        "ratio": [float(row[1]) for row in buffett_rows],
    }).sort_values("date")
    gdp_df = pd.DataFrame({"date": gdp_clean.index, "gdp": gdp_clean.values})
    fed_df = pd.DataFrame({"date": walcl_clean.index, "fed": walcl_clean.values / 1000.0})
    merged = pd.merge_asof(base, gdp_df, on="date", direction="backward")
    merged = pd.merge_asof(merged, fed_df, on="date", direction="backward").dropna(subset=["gdp", "fed"])
    if merged.empty:
        raise ValueError("改良版巴菲特指标无可对齐的历史区间")
    adjusted = merged["ratio"] * merged["gdp"] / (merged["gdp"] + merged["fed"])
    return [[day.strftime("%Y-%m-%d"), round(float(val), 4),
             round(float(g / 1000.0), 2), round(float(f / 1000.0), 2)]
            for day, val, g, f in zip(merged["date"], adjusted, merged["gdp"], merged["fed"])]


def atomic_text(target, content):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                            prefix=f".{target.name}.", delete=False) as tmp:
        tmp.write(content)
    path = Path(tmp.name)
    try:
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)


def refresh_source(target, fetch):
    cached = {}
    try:
        candidate = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(candidate, dict) and candidate.get("rows"):
            cached = candidate
    except (ValueError, OSError):
        pass
    try:
        rows = fetch()
        if not rows:
            raise ValueError("无可用历史记录")
        if cached and rows[-1][0] < cached["rows"][-1][0]:
            raise ValueError("源数据截止时间早于缓存")
        snapshot = {"rows": rows, "retrieved": datetime.now(timezone.utc).isoformat(), "status": "ok"}
        atomic_text(target, json.dumps(snapshot, allow_nan=False, separators=(",", ":")))
        return snapshot
    except (requests.RequestException, OSError, ValueError, KeyError, IndexError, ImportError) as error:
        print(f"{target.stem}: {error}", flush=True)
        return dict(cached, status="cached") if cached else {"rows": [], "status": "empty"}


def build(directory):
    directory.mkdir(parents=True, exist_ok=True)
    current_month = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m")
    with ThreadPoolExecutor(max_workers=5) as pool:
        sheet = pool.submit(fetch_shiller_sheet)
        prices = pool.submit(fetch_sp500_daily)
        gdp_task = pool.submit(fred_series, "GDP", "1988-01-01")
        walcl_task = pool.submit(fred_series, "WALCL")
        feeds = {
            "cape": lambda: cape_history(sheet.result(), current_month),
            "credit": fetch_credit,
            "ccc": lambda: fetch_ccc(fred_series),
            "sloos": lambda: fetch_sloos(fred_series, directory, atomic_text),
            "curve2": lambda: fetch_curve(fred_series, "DGS2"),
            "curve3": lambda: fetch_curve(fred_series, "DGS3MO"),
            "stockbond": lambda: stock_bond_history(sheet.result(), current_month, prices.result(), fetch_treasury_daily()),
            "buffett": fetch_buffett,
            "vol": fetch_volatility,
            "margin": fetch_margin,
            "breadth": fetch_breadth,
            "sp500": lambda: fetch_sp500_monthly(prices.result()),
            "cnn": lambda: fetch_cnn_rows(directory),
            "aaii": fetch_aaii,
            "bofa": lambda: fetch_bofa(directory),
        }
        # 口径变化单独缓存，失败时也不把旧季度值误标为日频市场口径。
        cache_names = {"stockbond": "stockbond_daily_v2", "buffett": "buffett_daily_v2", "ccc": "ccc_tiering_v2",
                       "curve2": "curve2_manual_v3", "curve3": "curve3_manual_v3"}
        tasks = {name: pool.submit(refresh_source, directory / f"us_{cache_names.get(name, name)}_cache.json", fetch)
                 for name, fetch in feeds.items()}
        sources = {name: task.result() for name, task in tasks.items()}
        sources["buffett_fed"] = refresh_source(
            directory / "us_buffett_fed_cache.json",
            lambda: buffett_fed_history(sources["buffett"]["rows"], gdp_task.result(), walcl_task.result()),
        )
    from market_yield_curve import build_curve_rules
    sources["curve_rules"] = build_curve_rules(sources)
    template = (ROOT / "templates" / "market_us_valuation_credit.html").read_text(encoding="utf-8")
    content = template.replace("<!-- INDICATOR_DATA -->", json.dumps(sources, allow_nan=False, ensure_ascii=False, separators=(",", ":")))
    content = content.replace("<!-- CREDIT_MACRO_SCRIPT -->", (ROOT / "assets" / "credit-macro.js").read_text(encoding="utf-8"))
    atomic_text(directory / "market_us_valuation_credit.html", content)
    for name, source in sources.items():
        print(name, source["status"], source["rows"][-1:] or "unavailable")


if __name__ == "__main__":
    build(Path.cwd())
