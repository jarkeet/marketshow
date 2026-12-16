"""CFM product pages: source timestamps and published daily/weekly history."""
import json
import math
import re
import time
from pathlib import Path
from threading import Lock

import requests

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data/cfm-spot-history.json"
PRODUCTS = {
    "nand": ("512Gb TLC", "https://www.chinaflashmarket.com/pricecenter/chart/in/100170"),
    "dram": ("DDR4 8Gb 3200", "https://www.chinaflashmarket.com/price/ews/100221"),
}
lock = Lock()
last_check = 0
latest = {}


def fetch(key):
    name, url = PRODUCTS[key]
    response = requests.get(url, timeout=12)
    response.raise_for_status()
    html = response.content.decode("utf-8")
    header = re.search(r'<h1[^>]*>\s*' + re.escape(name) +
                       r'\s*</h1>.*?class="n-price[^"]*">\s*\$([\d.]+).*?(\d{4}-\d\d-\d\d \d\d:\d\d)', html, re.S)
    if not header:
        raise ValueError("CFM 报价栏未识别")
    price, stamp = header.groups()
    rows = {}
    for td in re.findall(r"<td\b[^>]*>(.*?)</td>", html, re.I | re.S):
        cells = re.sub("<[^>]+>", " ", td).split()
        if len(cells) == 4 and re.fullmatch(r"\d{4}-\d\d-\d\d", cells[0]):
            value = float(cells[-1])
            if math.isfinite(value) and value > 0:
                rows[cells[0]] = value
    if not rows:
        raise ValueError("CFM 历史报价未识别")
    if key == "nand" and stamp[11:] < "18:00":
        rows.pop(stamp[:10], None)
    return dict(name=name, url=url, updated=stamp, price=float(price), rows=rows)


def snapshot():
    global last_check, latest
    with lock:
        if latest and time.monotonic() - last_check < 300:
            return latest
        try:
            data = json.loads(CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        for key in PRODUCTS:
            prev = data.get(key, {})
            try:
                item = fetch(key)
                if prev.get("updated", "") > item["updated"]:
                    raise ValueError("上游报价时间早于缓存")
                item["rows"] = dict(sorted((prev.get("rows", {}) | item["rows"]).items()))
                data[key] = item
            except (requests.RequestException, ValueError) as exc:
                data[key] = dict(prev, error=str(exc))
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CACHE)
        latest, last_check = data, time.monotonic()
        return data


if __name__ == "__main__":
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/api/memory-spot":
                body = json.dumps(snapshot()).encode()
                kind = "application/json"
            elif self.path in ("/", "/memory-spot/"):
                body = (ROOT / "templates/memory-spot.html").read_bytes()
                kind = "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    ThreadingHTTPServer(("127.0.0.1", 8768), Handler).serve_forever()
