"""Local 13F and NBIM snapshots used by the investor holdings page."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from functools import cache
from pathlib import Path


DB_PATH = Path(__file__).resolve().parent.parent / "data" / "investor_holdings.sqlite3"
BASELINE_PATH = DB_PATH.parent.parent / "resources" / "investor-sec-baseline.json"
NBIM_PAGE = "https://www.nbim.no/en/investments/all-investments/"
MANAGERS = {
    "duan-yongping": ("段永平", "H&H International Investment", "段", 1759760),
    "warren-buffett": ("巴菲特", "Berkshire Hathaway", "伯", 1067983),
    "li-lu": ("李录", "Himalaya Capital Management", "李", 1709323),
    "george-soros": ("索罗斯", "Soros Fund Management", "索", 1029160),
    "dan-bin": ("但斌", "Oriental Harbor Investment Master Fund", "但", 2046333),
    "norway-gpfg": ("挪威养老基金", "Government Pension Fund Global", "挪", None),
}

# 13F identifies the security by CUSIP. Only attach symbols for known mappings.
SYMBOLS = {
    "037833100": ("AAPL", "苹果"), "084670702": ("BRK.B", "伯克希尔 B"),
    "084670108": ("BRK.A", "伯克希尔 A"), "722304102": ("PDD", "拼多多"),
    "88160R101": ("TSLA", "特斯拉"), "674599105": ("OXY", "西方石油"),
    "67066G104": ("NVDA", "英伟达"), "02079K107": ("GOOG", "谷歌 C"),
    "02079K305": ("GOOGL", "谷歌 A"), "594918104": ("MSFT", "微软"),
    "254687106": ("DIS", "迪士尼"), "91324P102": ("UNH", "联合健康"),
    "G25457105": ("CRDO", "Credo"), "69608A108": ("PLTR", "Palantir"),
    "871607107": ("SNPS", "新思科技"), "833445109": ("SNOW", "Snowflake"),
    "88023B103": ("TEM", "Tempus AI"), "01609W102": ("BABA", "阿里巴巴"),
    "172573107": ("CRCL", "Circle"), "457642205": ("INOD", "Innodata"),
    "025816109": ("AXP", "美国运通"), "191216100": ("KO", "可口可乐"),
    "060505104": ("BAC", "美国银行"), "166764100": ("CVX", "雪佛龙"),
    "023135106": ("AMZN", "亚马逊"), "30303M102": ("META", "Meta"),
    "459200101": ("IBM", "IBM"), "874039100": ("TSM", "台积电 ADR"),
    "17275R102": ("CSCO", "思科"), "46625H100": ("JPM", "摩根大通"),
    "252131107": ("DXCM", "Dexcom"), "74144T108": ("TROW", "普信集团"),
    "256677105": ("DG", "Dollar General"), "02376R102": ("AAL", "美国航空"),
    "92826C839": ("V", "Visa"), "57636Q104": ("MA", "万事达卡"),
    "37045V100": ("GM", "通用汽车"), "98956P102": ("ZTS", "硕腾"),
    "500754106": ("KHC", "卡夫亨氏"), "883556102": ("TMO", "赛默飞"),
    "70450Y103": ("PYPL", "PayPal"), "37959E102": ("GLD", "SPDR 黄金 ETF"),
    "808524797": ("VOO", "标普 500 ETF"), "78462F103": ("SPY", "标普 500 ETF"),
    "46090E103": ("QQQ", "纳斯达克 100 ETF"), "464287655": ("IWM", "罗素 2000 ETF"),
    "532457108": ("LLY", "礼来"), "303250104": ("FICO", "FICO"),
    "231021106": ("CMG", "Chipotle"), "10806X102": ("BILI", "哔哩哔哩"),
    "84615Q103": ("SPCX", "SpaceX"), "227046109": ("CROX", "Crocs"),
    "007903107": ("AMD", "超威半导体"), "11135F101": ("AVGO", "博通"),
    "042068205": ("ARM", "Arm"), "00724F101": ("ADBE", "Adobe"),
}


def sec_position(name, share_class, cusip, value, shares, unit, option):
    option = option.upper()
    symbol, label = SYMBOLS.get(cusip, (None, None))
    return {
        "key": f"{cusip}:{unit}:{option}", "id": cusip, "name": label or name,
        "issuer": name, "symbol": symbol, "class": share_class, "value": value,
        "shares": shares, "unit": unit, "option": option,
    }


@cache
def bundled_filings():
    with BASELINE_PATH.open(encoding="utf-8") as source:
        filings = json.load(source)
    for filing in filings:
        filing["rows"] = [sec_position(*row) for row in filing["rows"]]
    return filings


def save_filings(path, filings):
    if not filings:
        return
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""
            CREATE TABLE IF NOT EXISTS filing (
                manager TEXT NOT NULL, accession TEXT NOT NULL, period TEXT NOT NULL,
                payload TEXT NOT NULL, PRIMARY KEY (manager, accession)
            )
        """)
        db.executemany("INSERT OR REPLACE INTO filing VALUES (?, ?, ?, ?)", [
            (entry["manager"], entry["accession"], entry["period"],
             json.dumps(entry, ensure_ascii=False, separators=(",", ":")))
            for entry in filings
        ])


def read_filings(path, manager=None, keys_only=False):
    if not path.is_file():
        return []
    columns = "manager, accession" if keys_only else "payload"
    query = f"SELECT {columns} FROM filing"
    params = ()
    if manager:
        query += " WHERE manager = ?"
        params = (manager,)
    with closing(sqlite3.connect(path)) as db:
        rows = db.execute(query, params).fetchall()
    return rows if keys_only else [json.loads(row[0]) for row in rows]


def _available_filings(path, manager=None):
    entries = {}
    if path == DB_PATH:
        entries = {(row["manager"], row["accession"]): row for row in bundled_filings()
                   if not manager or row["manager"] == manager}
    entries.update({(row["manager"], row["accession"]): row for row in read_filings(path, manager)})
    return entries.values()


def _snapshots(filings):
    periods = {}
    ordered = sorted(filings, key=lambda filing: (
        filing["period"], filing["amendment_number"], filing.get("filed") or "", filing["accession"],
    ))
    for filing in ordered:
        period = filing["period"]
        if filing["kind"] != "add":
            periods[period] = {**filing, "rows": [], "sources": []}
        if period in periods:
            version = periods[period]
            version["rows"].extend(filing["rows"])
            version["sources"].append({"url": filing["url"], "filed": filing.get("filed"), "kind": filing["kind"]})
    for version in periods.values():
        positions = {}
        for row in version["rows"]:
            position = positions.setdefault(row["key"], {**row, "value": 0, "shares": 0})
            position["value"] += row["value"]
            if position["shares"] is None or row["shares"] is None:
                position["shares"] = None
            else:
                position["shares"] += row["shares"]
        version["positions"] = positions
        version["total"] = sum(row["value"] for row in positions.values())
    return dict(sorted(periods.items(), reverse=True))


def _manager_info(slug):
    name, entity, mark, cik = MANAGERS[slug]
    return {"id": slug, "name": name, "entity": entity, "mark": mark,
            "scope": "SEC 13F" if cik else "全球股票",
            "currency": "USD" if cik else "NOK",
            "source": f"https://www.sec.gov/edgar/browse/?CIK={cik}" if cik else NBIM_PAGE}


def overview(path=DB_PATH):
    filings = _available_filings(path)
    managers = []
    for slug in MANAGERS:
        versions = _snapshots(entry for entry in filings if entry["manager"] == slug)
        latest = next(iter(versions.values()), None)
        leaders = sorted(latest["positions"].values(), key=lambda row: -row["value"])[:3] if latest else []
        managers.append({
            **_manager_info(slug), "period": latest["period"] if latest else None,
            "filed": latest.get("filed") if latest else None, "total": latest["total"] if latest else None,
            "count": len(latest["positions"]) if latest else None,
            "top": [row.get("symbol") or row["name"] for row in leaders],
        })
    return {"managers": managers}


def _position_delta(row, previous, current_total, previous_total, comparable):
    current = row or previous
    shares = row["shares"] if row else None
    prior_shares = previous["shares"] if previous else None
    weight = row["value"] / current_total if row and current_total else 0.0
    prior_weight = previous["value"] / previous_total if previous and previous_total else 0.0
    difference = None
    percentage = None
    ownership = row.get("ownership") if row else None
    prior_ownership = previous.get("ownership") if previous else None
    ownership_delta = None
    if comparable and ownership is not None and prior_ownership is not None:
        ownership_delta = ownership - prior_ownership
    if not comparable:
        action = "unknown"
    elif not previous:
        action = "new"
    elif not row:
        action = "removed"
    elif shares is None or prior_shares is None or current.get("unit") != "SH" or current.get("option"):
        action = "unknown"
    else:
        difference = shares - prior_shares
        percentage = difference / prior_shares if prior_shares else None
        action = "add" if difference > 0 else "trim" if difference < 0 else "unchanged"
    return {
        **current, "value": row["value"] if row else None, "shares": shares, "prior_shares": prior_shares,
        "prior_value": previous["value"] if previous else None, "weight": weight if row else None,
        "weight_delta": weight - prior_weight if comparable else None, "action": action,
        "share_delta": difference, "share_change": percentage,
        "ownership": ownership, "ownership_delta": ownership_delta,
    }


def detail(slug, period=None, path=DB_PATH):
    manager = _manager_info(slug)
    snapshots = _snapshots(_available_filings(path, slug))
    history = [
        {"period": key, "filed": entry.get("filed"), "total": entry["total"], "url": entry["sources"][-1]["url"]}
        for key, entry in snapshots.items()
    ]
    result = {"manager": manager, "history": history, "report": None}
    if not snapshots:
        return result
    current = snapshots[period] if period else next(iter(snapshots.values()))
    dates = list(snapshots)
    next_index = dates.index(current["period"]) + 1
    previous = snapshots[dates[next_index]] if next_index < len(dates) else None
    current_positions = current["positions"]
    old_positions = previous["positions"] if previous else {}
    group = MANAGERS[slug][3]
    gap = (int(current["period"][:4]) - int(previous["period"][:4])) * 12 + (
        int(current["period"][5:7]) - int(previous["period"][5:7])
    ) if previous else 0
    comparable = previous is not None and (not group or gap == 3)
    complete = comparable and not (previous.get("partial") or current.get("partial"))
    keys = current_positions.keys() | (old_positions.keys() if complete else set())
    rows = [
        _position_delta(current_positions.get(key), old_positions.get(key), current["total"],
                        previous["total"] if previous else 0,
                        comparable and (complete or (key in current_positions and key in old_positions)))
        for key in keys
    ]
    rows.sort(key=lambda row: (row["value"] is None, -(row["value"] or row["prior_value"] or 0), row["key"]))
    top = [row for row in rows if row["value"] is not None][:8]
    result["report"] = {
        "period": current["period"], "filed": current.get("filed"), "total": current["total"],
        "prior_period": previous["period"] if comparable else None, "sources": current["sources"],
        "prior_url": previous["sources"][-1]["url"] if comparable else None,
        "count": len(current_positions), "rows": rows, "top": top,
        "prior_total": previous["total"] if comparable else None,
        "partial": current.get("partial", False), "complete_comparison": complete,
    }
    return result
