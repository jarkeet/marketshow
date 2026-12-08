"""Load public holdings snapshots from SEC EDGAR and NBIM."""
from __future__ import annotations

import argparse
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from urllib.parse import quote

import requests

from market_investor_holdings import DB_PATH, MANAGERS, bundled_filings, read_filings, save_filings, sec_position


SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{:010d}.json"
SEC_ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
NBIM_DATA = "https://www.nbim.no/api/investments/v2/"
LOG = logging.getLogger(__name__)
SOURCE_ERRORS = (requests.RequestException, OSError, ValueError, KeyError, TypeError, ET.ParseError)


def _xml(raw):
    root = ET.fromstring(raw)
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    return root


def parse_sec_filing(form, accession, slug, period, filed, url, cover_bytes, table_bytes):
    cover = _xml(cover_bytes)
    data = _xml(table_bytes).findall(".//infoTable")
    expected_rows = int(cover.findtext(".//tableEntryTotal") or "0")
    expected_value = int(cover.findtext(".//tableValueTotal") or "0")
    if not data or len(data) != expected_rows:
        raise ValueError(f"{accession}: information table row count differs from cover")
    unit_value = 1000 if filed < "2023-01-03" else 1
    rows = []
    for item in data:
        cusip = (item.findtext("cusip") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9*@#]{9}", cusip):
            raise ValueError(f"{accession}: invalid CUSIP")
        rows.append(sec_position(
            (item.findtext("nameOfIssuer") or "").strip(), (item.findtext("titleOfClass") or "").strip(),
            cusip, int(item.findtext("value")) * unit_value, int(item.findtext("shrsOrPrnAmt/sshPrnamt")),
            item.findtext("shrsOrPrnAmt/sshPrnamtType") or "", item.findtext("putCall") or "",
        ))
    # Cover and per-security values are rounded on the filing. Allow only rounding-sized differences.
    value_delta = sum(row["value"] for row in rows) - expected_value * unit_value
    if abs(value_delta) > (len(rows) + 1) // 2 * unit_value:
        raise ValueError(f"{accession}: information table value differs from cover")
    amendment_number = int(cover.findtext(".//amendmentNo") or "0")
    kind = "base"
    if form.endswith("/A"):
        amendment_type = (cover.findtext(".//amendmentType") or "").upper()
        if amendment_type not in {"RESTATEMENT", "NEW HOLDINGS"} or amendment_number < 1:
            raise ValueError(f"{accession}: unknown 13F amendment")
        kind = "add" if amendment_type == "NEW HOLDINGS" else "restatement"
    report_type = cover.findtext(".//reportType") or ""
    confidential = (cover.findtext(".//isConfidentialOmitted") or "").lower() == "true"
    return {"manager": slug, "period": period, "filed": filed, "url": url, "accession": accession,
            "kind": kind, "amendment_number": amendment_number,
            "partial": confidential or "COMBINATION" in report_type, "reported_total": expected_value * unit_value,
            "value_delta": value_delta, "rows": rows}


def sync_sec(session, path, known, periods, contact):
    session.headers["User-Agent"] = f"MarketShow {contact}"

    def get(url):
        # Stay well below EDGAR's published cap, including document discovery.
        time.sleep(0.35)
        response = session.get(url, timeout=(10, 20))
        response.raise_for_status()
        return response

    count = 0
    for slug, (_, _, _, cik) in MANAGERS.items():
        if not cik:
            continue
        recent = get(SEC_SUBMISSIONS.format(cik)).json()["filings"]["recent"]
        fields = ("form", "reportDate", "filingDate", "accessionNumber", "primaryDocument")
        entries = [row for row in zip(*(recent[field] for field in fields))
                   if row[0] in {"13F-HR", "13F-HR/A"} and re.fullmatch(r"\d{4}-\d\d-\d\d", row[1])]
        selected = set(sorted({row[1] for row in entries if row[0] == "13F-HR"}, reverse=True)[:periods])
        for form, period, filed, accession, primary in sorted(entries, key=lambda row: (row[1], row[2])):
            if period not in selected or (slug, accession) in known:
                continue
            base = f"{SEC_ARCHIVES}/{cik}/{accession.replace('-', '')}"
            cover = primary.rsplit("/", 1)[-1]
            item_names = [item["name"] for item in get(f"{base}/index.json").json()["directory"]["item"]]
            cover_data = get(f"{base}/{quote(cover)}").content
            for name in item_names:
                if name == cover or not name.lower().endswith(".xml"):
                    continue
                table = get(f"{base}/{quote(name)}").content
                if _xml(table).find(".//infoTable") is not None:
                    break
            else:
                raise ValueError(f"{accession}: no 13F information table")
            url = f"{base}/{primary}"
            save_filings(path, [parse_sec_filing(form, accession, slug, period, filed, url, cover_data, table)])
            count += 1
    return count


def parse_nbim_filing(data, period, accession, url):
    rows = []
    for item in data:
        equity = item.get("eq")
        if not equity or item.get("at") != 0:
            continue
        value = item["a"]["n"]
        ownership = item.get("o")
        rows.append({
            "key": item["id"], "id": item["id"], "name": item["n"], "symbol": equity.get("vid"),
            "value": value, "shares": None, "ownership": ownership,
            "sector": equity.get("s"), "country": item["cc"],
        })
    if not rows or len({row["key"] for row in rows}) != len(rows):
        raise ValueError(f"{period}: incomplete or duplicate NBIM equity rows")
    return {"manager": "norway-gpfg", "period": period, "filed": None, "url": url,
            "kind": "base", "accession": accession, "amendment_number": 0, "rows": rows}


def sync_nbim(session, path, known, periods):
    response = session.get(NBIM_DATA + "init.json", timeout=(10, 30))
    response.raise_for_status()
    details = sorted(response.json()["data"]["details"], key=lambda row: row["date"], reverse=True)
    count = 0
    for entry in details[:periods]:
        period = entry["date"][:10]
        filename = entry["fileName"]
        if filename != f"{period}.json":
            raise ValueError("Unexpected NBIM snapshot filename")
        accession = f"nbim-{period}"
        if ("norway-gpfg", accession) in known:
            continue
        response = session.get(NBIM_DATA + filename, params={"v": entry["v"]}, timeout=(10, 60))
        response.raise_for_status()
        filing = parse_nbim_filing(response.json()["data"], period, accession, response.url)
        save_filings(path, [filing])
        count += 1
    return count


def sync_holdings(path=DB_PATH, periods=8, source="all"):
    known = set(read_filings(path, keys_only=True))
    if path == DB_PATH:
        known.update((row["manager"], row["accession"]) for row in bundled_filings())
    status = {}
    if source in {"all", "nbim"}:
        try:
            with closing(requests.Session()) as session:
                status["NBIM"] = sync_nbim(session, path, known, min(periods, 4))
        except SOURCE_ERRORS as error:
            LOG.warning("NBIM holdings sync: %s", error)
            status["NBIM"] = None
    if source in {"all", "sec"}:
        contact = os.environ.get("MARKETSHOW_SEC_CONTACT", "").strip()
        if "@" not in contact:
            LOG.info("SEC holdings sync requires MARKETSHOW_SEC_CONTACT with an EDGAR contact email.")
            status["SEC"] = None
        else:
            try:
                with closing(requests.Session()) as session:
                    status["SEC"] = sync_sec(session, path, known, periods, contact)
            except SOURCE_ERRORS as error:
                LOG.warning("SEC holdings sync: %s", error)
                status["SEC"] = None
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["all", "sec", "nbim"], default="all")
    parser.add_argument("--periods", type=int, choices=range(1, 13), default=8)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    result = sync_holdings(periods=args.periods, source=args.source)
    print(result)
    raise SystemExit(any(count is None for count in result.values()))
