"""公开调查数据读取。保留报告日期和实际转载渠道，不补造缺失调查。"""
from datetime import datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

import pandas as pd
import requests


AAII_FILE = "https://www.aaii.com/files/surveys/sentiment.xls"
AAII_MIRROR = "https://ailihao.com/api/chart/us_aaii_sentiment"
BOFA_FEED = "https://atranicapital.substack.com/feed"
BOFA_ARCHIVE = (
    "https://atranicapital.substack.com/p/may-2026-bank-of-america-global-fund",
    "https://atranicapital.substack.com/p/june-2026-bank-of-america-global",
    "https://atranicapital.substack.com/p/july-2026-bank-of-america-global",
    "https://atranicapital.substack.com/p/august-2026-bank-of-america-global",
    "https://atranicapital.substack.com/p/september-2026-bank-of-america-global",
    "https://atranicapital.substack.com/p/october-2026-bank-of-america-global",
    "https://atranicapital.substack.com/p/november-2026-bank-of-america-global",
)


class PublicText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, text):
        if not self.hidden:
            self.parts.append(text)


def public_text(markup):
    parser = PublicText()
    parser.feed(markup)
    return re.sub(r"\s+", " ", " ".join(parser.parts))


def aaii_rows(records, source):
    valid = {}
    today = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    for record in records:
        date = pd.Timestamp(record["period"]).date().isoformat()
        if date > today:
            continue
        bull, neutral, bear = [float(record[key]) for key in ("bullish", "neutral", "bearish")]
        if not all(0 <= value <= 100 for value in (bull, neutral, bear)) or abs(bull + neutral + bear - 100) > 0.3:
            raise ValueError("AAII 三项比例无效")
        valid[date] = [date, round(bull - bear, 4), bull, neutral, bear, None, source]
    rows = [valid[date] for date in sorted(valid)]
    if not rows:
        raise ValueError("AAII 无有效调查")
    for i in range(3, len(rows)):
        window = rows[i-3:i+1]
        if all(5 <= (pd.Timestamp(b[0]) - pd.Timestamp(a[0])).days <= 9 for a, b in zip(window, window[1:])):
            rows[i][5] = round(sum(row[1] for row in window) / 4, 4)
    return rows


def fetch_aaii():
    try:
        response = requests.get(AAII_FILE, timeout=15)
        response.raise_for_status()
        book = pd.read_excel(BytesIO(response.content), sheet_name=0, header=None)
        header = next(i for i, row in book.iterrows()
                      if all(word in " ".join(row.astype(str)).lower() for word in ("bullish", "neutral", "bearish")))
        names = book.loc[header].astype(str).str.strip().str.lower()
        cols = {name: names.index[names.str.fullmatch(name)][0] for name in ("bullish", "neutral", "bearish")}
        records = []
        for _, row in book.iloc[header+1:].iterrows():
            if not isinstance(row.iloc[0], (datetime, pd.Timestamp)):
                continue
            values = {name: float(row[column]) * 100 for name, column in cols.items()}
            records.append(dict(period=row.iloc[0], **values))
        return aaii_rows(records, "AAII 官方历史文件")
    except (requests.RequestException, ValueError, StopIteration, IndexError, KeyError):
        response = requests.get(AAII_MIRROR, timeout=20)
        response.raise_for_status()
        return aaii_rows(response.json()["series"], "ailihao.com 公开转载")


def parse_cash_report(title, markup, url, published):
    month = re.search(r"\b(January|February|March|April|May|June|July|August|September|October|November|December) (20\d{2}) Bank of America Global Fund Manager Survey", title, re.I)
    if not month:
        return None
    period = datetime.strptime(month[0].split(" Bank")[0], "%B %Y").strftime("%Y-%m")
    text = public_text(markup)
    pattern = r"\b(?:average\s+)?cash\s+(?:holdings|levels?|balances?)\s+(?:[a-z]+\s+){0,7}?(?:to|at)\s*(\d+(?:\.\d+)?)\s*%"
    match = re.search(pattern, text, re.I)
    if not match:
        match = re.search(r"\bcash\s+(?:rose|fell|increased|decreased|dropped|climbed)\s+(?:[a-z]+\s+){0,4}?to\s*(\d+(?:\.\d+)?)\s*%", text, re.I)
    if not match:
        raise ValueError("调查正文没有明确的平均现金比例：" + period)
    value = float(match[1])
    if not 0 < value <= 100:
        raise ValueError("美银现金比例无效")
    return [period, value, url, published]


def fetch_bofa(directory: Path):
    rows = {}
    try:
        cached = json.loads((directory / "us_bofa_cache.json").read_text(encoding="utf-8"))
        rows = {row[0]: row for row in cached["rows"]}
    except (OSError, ValueError, KeyError):
        pass
    response = requests.get(BOFA_FEED, timeout=20)
    response.raise_for_status()
    try:
        feed = ET.fromstring(response.content)
    except ET.ParseError as error:
        raise ValueError("美银调查转载RSS格式异常") from error
    for item in feed.findall("./channel/item"):
        title = item.findtext("title") or ""
        if "bank of america global fund manager survey" not in title.lower():
            continue
        content = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or item.findtext("description") or ""
        published = parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()
        row = parse_cash_report(title, content, item.findtext("link"), published)
        if row:
            rows[row[0]] = row
    # 首次运行回填已核对的公开调查转述，之后仅检查新 RSS。
    if len(rows) < 7:
        for url in BOFA_ARCHIVE:
            if any(row[2] == url for row in rows.values()):
                continue
            try:
                report = requests.get(url, timeout=15)
                report.raise_for_status()
                title = re.search(r"<title[^>]*>(.*?)</title>", report.text, re.S | re.I)[1]
                published = re.search(r'"datePublished"\s*:\s*"([^"]+)', report.text)
                row = parse_cash_report(title, report.text, url, published[1][:10] if published else None)
                if row:
                    rows[row[0]] = row
            except (requests.RequestException, ValueError, TypeError):
                continue
    return [rows[date] for date in sorted(rows)]
