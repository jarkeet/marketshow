"""主池 ETF 拆分合并记录。公开折算表用于发现事件，结果公告用于核准精度。"""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import logging
import re
import time
import unicodedata

import requests


LOG = logging.getLogger(__name__)
TABLE_URL = "https://fundf10.eastmoney.com/fhsp_{}.html"
LIST_URL = "https://api.fund.eastmoney.com/f10/JJGG"
NOTICE_URL = "https://np-cnotice-stock.eastmoney.com/api/content/ann"
ERRORS = (requests.RequestException, ValueError, TypeError, KeyError, AttributeError)


def init_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS etf_share_actions(
        code TEXT, day TEXT, ratio TEXT NOT NULL, url TEXT NOT NULL,
        provisional INTEGER NOT NULL, PRIMARY KEY(code,day))""")


def parse_table(code, html):
    if not re.search(r"<title>[^<]*\(" + re.escape(code) + r"\)", html):
        raise ValueError("基金代码不匹配")
    table = html.partition("拆分折算比例")[2].partition("</table>")[0]
    if "暂无拆分信息" in table:
        return {}
    entries = {}
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S | re.I):
        cells = [re.sub(r"<[^>]*>|\s+", "", x) for x in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S | re.I)]
        if len(cells) != 4 or not re.fullmatch(r"1[:：]\d+(?:\.\d{1,12})?", cells[3]):
            raise ValueError("无法识别份额折算表")
        day = date.fromisoformat(cells[1]).isoformat()
        ratio = Decimal(cells[3][2:])
        if ratio <= 0 or day in entries:
            raise ValueError("无效或重复的份额折算记录")
        entries[day] = ratio
    if not entries:
        raise ValueError("未找到份额折算表")
    return entries


def notice_ratio(content, day, displayed):
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", content))
    dt = date.fromisoformat(day)
    if not re.search(fr"{dt.year}年0?{dt.month}月0?{dt.day}日", text):
        return None
    values = re.findall(r"(?:合并|拆分|分拆|折算)比例(?:为|是|:|=)+(?:1:)?(\d+(?:\.\d{1,12})?)(?![\d.:/%])", text)
    matches = {Decimal(v) for v in values if Decimal(v).quantize(displayed, rounding=ROUND_HALF_UP) == displayed}
    return matches.pop() if len(matches) == 1 else None


def find_result(client, code, day, displayed):
    # 只在发现新记录或仍需核准精度时查公告，最多回溯三年内的近期公告。
    latest = (date.fromisoformat(day) + timedelta(days=31)).isoformat()
    for page in range(1, 7):
        response = client.get(LIST_URL, params={"fundcode": code, "pageIndex": page, "pageSize": 100, "type": 0},
                              headers={"Referer": f"https://fundf10.eastmoney.com/jjgg_{code}_0.html"}, timeout=8)
        response.raise_for_status()
        notices = response.json()["Data"]
        for notice in notices:
            published = notice["PUBLISHDATEDesc"]
            if not day <= published <= latest or notice["FUNDCODE"] != code:
                continue
            if not re.search(r"(?:合并|拆分|分拆|折算).*结果", notice["TITLE"]):
                continue
            article = notice["ID"]
            if not re.fullmatch(r"AN\d+", article):
                continue
            response = client.get(NOTICE_URL, params={"art_code": article, "page_index": 1, "client_source": "web"}, timeout=8)
            response.raise_for_status()
            detail = response.json()["data"]
            if detail["art_code"] != article:
                continue
            ratio = notice_ratio(detail["notice_content"], day, displayed)
            if ratio is not None:
                return str(ratio), f"https://fund.eastmoney.com/gonggao/{code},{article}.html"
        if len(notices) < 100 or notices[-1]["PUBLISHDATEDesc"] < day:
            break
    return None


def refresh(db, codes, first, through, seeds, stop=None):
    """各基金独立写入，网络失败时保留已有记录，不从份额跳变反推比例。"""
    init_schema(db)
    known = {(a["code"], a["day"]) for a in seeds}
    known.update((r[0], r[1]) for r in db.execute("SELECT code,day FROM etf_share_actions WHERE provisional=0"))
    complete = True
    with requests.Session() as client:
        for index, code in enumerate(codes):
            if stop is not None:
                if stop.wait(1 if index else 0):
                    return False
            elif index:
                time.sleep(1)
            url = TABLE_URL.format(code)
            try:
                response = client.get(url, timeout=8)
                response.raise_for_status()
                entries = parse_table(code, response.content.decode("utf-8"))
            except ERRORS as error:
                LOG.warning("%s 份额折算表读取失败: %s", code, error)
                complete = False
                continue
            for day, ratio in entries.items():
                if not first <= day <= through or (code, day) in known or ratio == 1:
                    continue
                result = None
                try:
                    result = find_result(client, code, day, ratio)
                except ERRORS as error:
                    LOG.warning("%s %s 份额公告待复核: %s", code, day, error)
                if not result:
                    complete = False
                value, source = result or (str(ratio), url)
                with db:
                    db.execute("""INSERT INTO etf_share_actions VALUES (?,?,?,?,?)
                        ON CONFLICT(code,day) DO UPDATE SET ratio=excluded.ratio,url=excluded.url,
                        provisional=excluded.provisional WHERE etf_share_actions.provisional=1""",
                               (code, day, value, source, int(not result)))
    return complete


def effective_actions(db, codes, through, seeds):
    # 交易所尚未披露生效日新份额时，仍按最后披露日的份额单位展示。
    latest = dict(db.execute("SELECT code,max(day) FROM etf_share_disclosures WHERE day<=? GROUP BY code", (through,)))
    actions = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='etf_share_actions'").fetchone():
        for code, day, ratio, url, provisional in db.execute("SELECT code,day,ratio,url,provisional FROM etf_share_actions"):
            actions[code, day] = dict(code=code, day=day, ratio=ratio, url=url, provisional=bool(provisional))
    actions.update({(a["code"], a["day"]): a for a in seeds})
    return sorted((a for (code, day), a in actions.items() if code in codes and day <= latest.get(code, "")),
                  key=lambda a: (a["day"], a["code"]))
