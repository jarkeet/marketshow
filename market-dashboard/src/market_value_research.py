"""Source snapshots and refresh pipeline for the valuation research page."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from io import BytesIO, StringIO
from pathlib import Path
from urllib.parse import urlencode
import csv
import json
import re

import pandas as pd
import requests

from market_us_valuation_credit import atomic_text, fred_series
from market_value_model import INPUTS, compare, filing_calibration, working_capital_profile


ROOT = Path(__file__).resolve().parent.parent
RESOURCE = ROOT / "resources" / "value-research"
ACM_FILE = "https://www.newyorkfed.org/medialibrary/media/research/data_indicators/ACMTermPremium.xls"
CURVE_URL = "https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/historyQuery"
FDR_URL = "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/currency/fdr-chrt.csv"


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8"))


def usd_market():
    start = (date.today() - timedelta(days=80)).isoformat()
    codes = {"nominal": "DGS10", "real": "DFII10", "inflation": "T10YIE"}
    with ThreadPoolExecutor(max_workers=3) as pool:
        series = pool.map(lambda code: fred_series(code, start), codes.values())
        frame = pd.concat(dict(zip(codes, series)), axis=1).dropna().sort_index().tail(50)
    frame = frame.loc[(frame["nominal"] - frame["real"] - frame["inflation"]).abs() <= 0.021]
    if len(frame) < 21:
        raise ValueError("共同交易日不足 21 天，或利率拆解校验失败")
    return [dict(date=index.date().isoformat(), **row.to_dict()) for index, row in frame.iterrows()]


def download(url, **kwargs):
    response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20, **kwargs)
    response.raise_for_status()
    return response.content


def acm_market():
    book = pd.ExcelFile(BytesIO(download(ACM_FILE)))
    for sheet in (name for name in book.sheet_names if name.strip().casefold() == "acm daily"):
        frame = book.parse(sheet)
        columns = {str(col).strip().upper(): col for col in frame.columns}
        if {"ACMY10", "ACMTP10", "ACMRNY10"} <= columns.keys():
            rates = frame[[columns[key] for key in ("ACMY10", "ACMTP10", "ACMRNY10")]].apply(
                pd.to_numeric, errors="coerce"
            )
            rates.columns = ["fitted", "premium", "expected"]
            rates["date"] = pd.to_datetime(frame.iloc[:, 0], format="%d-%b-%Y", errors="coerce")
            rates = rates.dropna().drop_duplicates("date", keep="last").sort_values("date")
            if len(rates) < 21 or (rates["fitted"] - rates["premium"] - rates["expected"]).abs().max() > 0.03:
                continue
            rates = rates.tail(50)
            rates["date"] = rates["date"].dt.strftime("%Y-%m-%d")
            return rates.to_dict("records")
    raise ValueError("未找到可对账的 ACM 日频期限溢价、拟合收益率及预期短率列")


def cn_curve():
    end = date.today()
    content = download(CURVE_URL, params={"startDate": (end - timedelta(days=75)).isoformat(),
                       "endDate": end.isoformat(), "gjqx": 0, "qxId": "hzsylqx", "locale": "cn_ZH"})
    html = re.sub(r"<!--.*?-->", "", content.decode("utf-8"), flags=re.S)
    rows = []
    for table in re.findall(r"<table\b[^>]*>(.*?)</table>", html, re.S | re.I):
        cells = [[re.sub(r"<[^>]+>|\s+", "", cell) for cell in
                  re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
                 for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S | re.I)]
        if not cells or cells[0] != ["曲线名称", "日期", "3月", "6月", "1年", "3年", "5年", "7年", "10年", "30年"]:
            continue
        for row in cells[1:]:
            if len(row) == 10 and row[0] == "中债国债收益率曲线":
                day = date.fromisoformat(row[1]).isoformat()
                rows.append({"date": day, "one": float(row[4]), "ten": float(row[8]), "thirty": float(row[9])})
    if not rows:
        raise ValueError("中债国债曲线表缺少有效报价")
    return sorted(rows, key=lambda row: row["date"])[-50:]


def cn_repo():
    rows = {}
    for row in csv.reader(StringIO(download(FDR_URL).decode("utf-8-sig"))):
        if len(row) == 9 and row[7]:
            day = date.fromisoformat(row[0]).isoformat()
            rows[day] = float(row[7])
    if not rows:
        raise ValueError("FDR007 定盘利率没有有效报价")
    return [{"date": day, "fdr": rows[day]} for day in sorted(rows)[-50:]]


DAILY_SOURCES = {"usd": usd_market, "acm": acm_market, "cny": cn_curve, "repo": cn_repo}


def refresh_daily(data_dir):
    results = {}
    with ThreadPoolExecutor(max_workers=len(DAILY_SOURCES)) as pool:
        tasks = {key: pool.submit(loader) for key, loader in DAILY_SOURCES.items()}
        for key, task in tasks.items():
            try:
                rows = task.result()
                atomic_text(data_dir / f"value_research_{key}.json", json.dumps({
                    "rows": rows, "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                }, ensure_ascii=False, allow_nan=False))
                results[key] = {"ok": True, "date": rows[-1]["date"]}
            except (OSError, ValueError, KeyError, ImportError) as error:
                results[key] = {"ok": False, "error": str(error)}
    return results


def market_data(data_dir):
    baseline = json_file(RESOURCE / "market.json")
    for key in DAILY_SOURCES:
        try:
            cached = json_file(data_dir / f"value_research_{key}.json")
            if cached["rows"][-1]["date"] >= baseline[key]["rows"][-1]["date"]:
                baseline[key] = {**baseline[key], **cached, "mode": "本地更新缓存"}
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            pass
    curve_rows = baseline["cny"]["rows"]
    baseline["cny"]["url"] = f"{CURVE_URL}?" + urlencode({
        "startDate": curve_rows[0]["date"], "endDate": curve_rows[-1]["date"],
        "gjqx": 0, "qxId": "hzsylqx", "locale": "cn_ZH",
    })
    return baseline


def build_research(data_dir):
    companies = json_file(RESOURCE / "companies.json")
    calibration = json_file(RESOURCE / "filing-calibration.json")
    for company in companies:
        facts = company["facts"]
        company["assumptions"]["depreciation_ratio"] = facts["depreciation"]["value"] / facts["revenue"]["value"] * 100
        if "working_capital_history" in company:
            profile = working_capital_profile(company.pop("working_capital_history"))
            company["working_capital_profile"] = profile
            company["assumptions"]["working_capital"] = profile["rate"]
        company["inputs"] = INPUTS
        history = calibration["companies"].get(company["code"])
        if history is not None:
            company["filing_calibration"] = filing_calibration(company, history, calibration["macro"])
    return {"version": "1.5", "companies": companies, "market": market_data(data_dir)}


def evaluate(data_dir, request):
    research = build_research(data_dir)
    company = next((item for item in research["companies"] if item["code"] == request.get("code")), None)
    if company is None:
        raise ValueError("请选择估值样本公司。")
    rate_key, field = ("usd", "nominal") if company["currency"] == "USD" else ("cny", "ten")
    market = research["market"][rate_key]
    # Allow a displayed date to be pinned so refreshes do not silently change a comparison.
    reference = company.get("reference_rate")
    rate_date = request.get("rate_date")
    if reference and (not rate_date or rate_date == reference["date"]):
        rate = {"date": reference["date"], field: reference["value"]}
    else:
        rate = next((row for row in market["rows"] if row["date"] == rate_date), None) if rate_date else market["rows"][-1]
    if rate is None:
        raise ValueError("选定利率日期不在当前数据窗口，请重新加载页面。")
    result = compare(company, rate[field], {"price": company["price"]["value"], **request})
    return {**result, "version": research["version"], "rate_date": rate["date"],
            "rate_source": market["source"],
            "rate_url": reference["url"] if reference and rate["date"] == reference["date"] else market["url"],
            "code": company["code"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="更新估值穿透的日频利率数据")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    print(json.dumps(refresh_daily(args.data_dir), ensure_ascii=False, indent=2))
