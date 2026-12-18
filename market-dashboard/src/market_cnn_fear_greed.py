"""CNN 原始恐贪评级、标普500日线及同页美股视图。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
from io import StringIO
import json
import math
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

import pandas as pd
import requests


START_DATE = "2021-02-01"
CNN_PAGE = "https://www.cnn.com/markets/fear-and-greed"
CNN_API = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata/2021-02-01"
MIRROR_PAGE = "https://github.com/whit3rabbit/fear-greed-data"
MIRROR_CSV = "https://raw.githubusercontent.com/whit3rabbit/fear-greed-data/main/datasets/cnn_fear_greed.csv"
FNG_CSV = "https://raw.githubusercontent.com/edwardchin811227/cnnfear-and-greed-index/HEAD/data/fng.csv"
SOURCE_NAMES = {"cnn": "CNN 官方接口", "mirror": "whit3rabbit 公开镜像", "fng": "edwardchin811227 公开镜像"}
YAHOO_PAGE = "https://finance.yahoo.com/quote/%5EGSPC/history/"
YAHOO_API = "https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC"
DEFAULT_CACHE = Path("market_cnn_fear_greed_cache.json")
RATINGS = {
    "extreme fear": ("极度恐慌", "mood-extreme-fear"),
    "fear": ("恐慌", "mood-fear"),
    "neutral": ("中性", "mood-neutral"),
    "greed": ("贪婪", "mood-greed"),
    "extreme greed": ("极度贪婪", "mood-extreme-greed"),
}
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.cnn.com/"}


def completed_day(now: datetime) -> str:
    """排除美东16点以前的当日盘中记录。休市日期由行情数据决定。"""
    local = now.astimezone(ZoneInfo("America/New_York"))
    day = local.date() if local.hour >= 16 else local.date() - timedelta(days=1)
    return day.isoformat()


def normalize_cnn_rows(rows: list[dict], end_date: str) -> list[dict]:
    """保留CNN原始浮点分数和评级，拒绝无效值，不根据分数推断评级。"""
    result = {}
    for row in rows:
        day = datetime.strptime(str(row["date"]), "%Y-%m-%d").date().isoformat()
        score = float(row["score"])
        rating = str(row["rating"]).strip().lower()
        if not math.isfinite(score) or not 0 <= score <= 100 or rating not in RATINGS:
            raise ValueError("CNN分数或原始评级无效")
        if START_DATE <= day <= end_date:
            result[day] = dict(date=day, score=score, rating=rating, source=row["source"])
    if not result:
        raise ValueError("CNN历史数据为空")
    return [result[day] for day in sorted(result)]


def fetch_cnn(end_date: str) -> tuple[list[dict], str]:
    best = []
    try:
        response = requests.get(CNN_API, headers=HEADERS, timeout=15)
        response.raise_for_status()
        data = response.json()["fear_and_greed_historical"]["data"]
        # CNN的x是UTC日历桶，直接读取UTC日期，避免美东转换使历史日期前移。
        rows = [dict(date=datetime.fromtimestamp(p["x"] / 1000, timezone.utc).date().isoformat(),
                     score=p["y"], rating=p["rating"], source="cnn") for p in data]
        best = normalize_cnn_rows(rows, end_date)
    except (requests.RequestException, ValueError, KeyError, TypeError):
        pass
    # 同一交易日优先官方，其次保留高精度镜像。更新更晚的快照可修订前一交易日的临时值。
    for source, url, fields in (
        ("mirror", MIRROR_CSV, ("Date", "Fear Greed", "Rating")),
        ("fng", FNG_CSV, ("date", "value", "classification")),
    ):
        if best and best[-1]["date"] == end_date:
            break
        try:
            response = requests.get(url, headers=HEADERS, timeout=12)
            response.raise_for_status()
            frame = pd.read_csv(StringIO(response.text))
            rows = normalize_cnn_rows([
                dict(date=day, score=score, rating=rating, source=source)
                for day, score, rating in frame[list(fields)].itertuples(index=False, name=None)
            ], end_date)
        except (requests.RequestException, ValueError, KeyError, TypeError):
            continue
        if not best:
            best = rows
        elif rows[-1]["date"] > best[-1]["date"]:
            # 仅替换旧快照尾日及之后的记录，保留较早的历史精度。
            cutoff = best[-1]["date"]
            if any(r["date"] == cutoff for r in rows):
                best.pop()
            best.extend(r for r in rows if r["date"] >= cutoff)
    if not best:
        raise ValueError("CNN 官方接口及两个公开镜像均未返回有效记录")
    source = best[-1]["source"]
    return best, "" if source == "cnn" else f"最新记录来自 {SOURCE_NAMES[source]}，采用 CNN 发布的分数和评级。"


def fetch_sp500(end_date: str) -> list[dict]:
    response = requests.get(YAHOO_API, params={
        "interval": "1d",
        "period1": int(datetime(2021, 2, 1, tzinfo=timezone.utc).timestamp()),
        "period2": int((datetime.fromisoformat(end_date).replace(tzinfo=timezone.utc)
                        + timedelta(days=2)).timestamp()),
    }, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=20)
    response.raise_for_status()
    data = response.json()["chart"]["result"][0]
    closes = data["indicators"]["quote"][0]["close"]
    tz = ZoneInfo("America/New_York")
    rows = {}
    for stamp, close in zip(data["timestamp"], closes):
        day = datetime.fromtimestamp(stamp, tz).date().isoformat()
        if START_DATE <= day <= end_date:
            value = float(close) if close is not None else None
            if value is not None and (not math.isfinite(value) or value <= 0):
                value = None
            # 保留有交易日期但收盘字段缺失的记录，图表才能正确显示断点。
            rows[day] = dict(date=day, close=value)
    if not any(r["close"] is not None for r in rows.values()):
        raise ValueError("标普500日线为空")
    return [rows[day] for day in sorted(rows)]


def load_cnn_market_data(cache_path: Path = DEFAULT_CACHE, *, force: bool = False,
                         now: datetime | None = None) -> dict:
    """独立更新两个数据源，失败沿用有效缓存，以原子替换保存完整快照。"""
    now = now or datetime.now(timezone.utc)
    end_date = completed_day(now)
    snapshot = {}
    try:
        snapshot = json.loads(cache_path.read_text(encoding="utf-8"))
        if snapshot.get("version") != 1:
            snapshot = {}
    except (OSError, ValueError):
        pass
    stamp = now.isoformat()
    changed = False
    for key, fetch in (("sp500", fetch_sp500), ("cnn", fetch_cnn)):
        previous = snapshot.get(key, {})
        try:
            age = (now - datetime.fromisoformat(previous["attempted_at"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            age = float("inf")
        price_rows = snapshot.get("sp500", {}).get("rows", [])
        latest_price = next((r["date"] for r in reversed(price_rows)
                             if r["date"] <= end_date and r["close"] is not None), "")
        last_day = next((r["date"] for r in reversed(previous.get("rows", [])) if r["date"] <= end_date), "")
        lagging = key == "cnn" and last_day < latest_price
        ttl = 600 if lagging or previous.get("failed") else 3600
        if not force and 0 <= age < ttl and completed_day(datetime.fromisoformat(previous["attempted_at"])) == end_date:
            continue
        changed = True
        try:
            fetched = fetch(end_date)
            rows, notice = fetched if key == "cnn" else (fetched, "")
            merged = {r["date"]: r for r in previous.get("rows", [])}
            if key == "cnn" and last_day > rows[-1]["date"]:
                raise ValueError("CNN 上游数据早于本地缓存")
            merged.update({r["date"]: r for r in rows})
            snapshot[key] = dict(rows=[merged[d] for d in sorted(merged)],
                                 attempted_at=stamp, retrieved_at=stamp, notice=notice, failed=False)
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as error:
            print(f"{key} refresh failed: {error}", flush=True)
            snapshot[key] = dict(previous, attempted_at=stamp, failed=True)
    if not changed:
        return market_payload(snapshot, end_date)
    snapshot["version"] = 1
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache_path.parent,
                                     prefix=f".{cache_path.name}.", suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(snapshot, stream, ensure_ascii=False, allow_nan=False)
    try:
        temporary.replace(cache_path)
    finally:
        temporary.unlink(missing_ok=True)
    # 显示时再次按美东收盘日期筛选，兼容之前缓存中的未收盘记录。
    return market_payload(snapshot, end_date)


def market_payload(snapshot: dict, end_date: str) -> dict:
    cnn = snapshot.get("cnn", {})
    sp500 = snapshot.get("sp500", {})
    prices = {r["date"]: r["close"] for r in sp500.get("rows", []) if r["date"] <= end_date}
    records = [r for r in cnn.get("rows", []) if START_DATE <= r["date"] <= end_date]
    # 已有行情覆盖的期间仅显示真实美股交易日。CNN尾部晚于行情时保留并明确缺价。
    last_price_day = max((day for day, value in prices.items() if value is not None), default="")
    last_calendar_day = max(prices, default="")
    records = [r for r in records if not prices or r["date"] > last_calendar_day or r["date"] in prices]
    return dict(dates=[r["date"] for r in records], fg=[r["score"] for r in records],
                ratings=[RATINGS[r["rating"]][0] for r in records],
                rating_keys=[r["rating"] for r in records], sources=[r["source"] for r in records],
                sp500=[prices.get(r["date"]) for r in records], cnn=cnn, price_meta=sp500,
                last_price_day=last_price_day)


def _retrieved_text(meta: dict) -> str:
    if not meta.get("retrieved_at"):
        return "尚未成功获取"
    stamp = datetime.fromisoformat(meta["retrieved_at"]).astimezone(ZoneInfo("Asia/Shanghai"))
    return stamp.strftime("%Y-%m-%d %H:%M 北京时间")


def render_cnn_panel(payload: dict) -> str:
    """使用共享图表交互引擎的美股面板。"""
    dates = payload.get("dates", [])
    cnn, price_meta = payload.get("cnn", {}), payload.get("price_meta", {})
    has_data = bool(dates)
    score = f'{payload["fg"][-1]:.2f}' if has_data else "--"
    rating, css = RATINGS[payload["rating_keys"][-1]] if has_data else ("暂无数据", "tone-missing")
    delta = f'{payload["fg"][-1] - payload["fg"][-2]:+.2f} 分' if len(dates) > 1 else "--"
    close = payload["sp500"][-1] if has_data else None
    close_text = f"{close:,.2f}" if close is not None else "--"
    source = SOURCE_NAMES.get(payload["sources"][-1], "公开镜像") if has_data else "--"
    notices = [cnn.get("notice", "")]
    price_date = payload.get("last_price_day") or ""
    pending = f'<small>待更新至 {price_date[5:]}</small>' if has_data and dates[-1] < price_date else ""
    if cnn.get("failed"):
        notices.append("本次 CNN 数据更新失败，显示最近成功缓存。" if has_data else "CNN 数据暂未获取成功，稍后刷新页面生成任务可重试。")
    if price_meta.get("failed"):
        notices.append("本次标普 500 数据更新失败，已有日线沿用最近成功缓存。")
    if has_data and close is None:
        notices.append("最新 CNN 记录尚无对应标普 500 收盘数据，图中该日点位留空。")
    notice_html = "".join(f'<p class="fg-note">{html.escape(n)}</p>' for n in notices if n)
    ranges = "".join(f'<button type="button" data-range-period="{key}" aria-pressed="false">{name}</button>'
                     for key, name in (("6m", "近6个月"), ("ytd", "今年以来"), ("1y", "近1年"),
                                       ("3y", "近3年"), ("5y", "近5年"), ("all", "全部")))
    # 坐标与共享引擎一致，左轴固定0–100，四条线严格对应CNN五档评级。
    boundaries = "".join(f'<line class="fg-threshold-line" data-cnn-boundary="{v}" x1="98" y1="{24+(100-v)*3.54}" x2="992" y2="{24+(100-v)*3.54}"/>'
                         for v in (25, 45, 55, 75))
    labels = "".join(f'<text x="90" y="{28+(100-v)*3.54}" text-anchor="end">{v}</text>' for v in (0, 25, 45, 55, 75, 100))
    bands = "".join(f'<text class="fg-threshold-label" x="103" y="{28+(100-v)*3.54}">{name}</text>'
                    for v, name in ((88, "极度贪婪"), (65, "贪婪"), (50, "中性"), (35, "恐慌"), (12, "极度恐慌")))
    right_ticks = "".join(f'<text x="1002" y="{y}" data-{key}></text>'
                          for y, key in ((28, "rmax"), (116, "r75"), (205, "rmid"), (293, "r25"), (382, "rmin")))
    rows = []
    for i in range(len(dates) - 1, max(-1, len(dates) - 21), -1):
        price = payload["sp500"][i]
        price_text = f"{price:,.2f}" if price is not None else "--"
        rows.append(f'<tr><td>{dates[i]}</td><td class="num">{payload["fg"][i]:.2f}</td>'
                    f'<td>{payload["ratings"][i]}</td><td class="num">{price_text}</td></tr>')
    chart = f'''<section>
      <div class="fg-section-head"><h2>CNN 恐慌贪婪指数与标普 500</h2>
        <div class="fg-cnn-latest" aria-live="polite">
          <small>最新</small><strong class="{css}">{score}</strong><span class="fg-badge {css}">{rating}</span>
          <small>{dates[-1]} 美东</small>{pending}
        </div>
        <div class="fg-toolbar"><div class="fg-btn-group" role="group" aria-label="美股时间区间">{ranges}</div>
        <button type="button" class="fg-action-btn" data-chart-reset hidden>重置视图</button></div></div>
      <div class="fg-toolbar"><span class="fg-range-text" data-chart-range></span></div>
      <div class="fg-us-chart-scroll"><svg id="cnn-main-svg" class="fg-svg" viewBox="0 0 1080 420" role="img" aria-label="CNN五档评级参考线与标普500双轴历史走势图">
        <defs>
          <linearGradient id="cnn-line-grad" x1="0" y1="24" x2="0" y2="378" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stop-color="#c81e1e"/><stop offset="25%" stop-color="#c81e1e"/>
            <stop offset="25%" stop-color="#f97316"/><stop offset="45%" stop-color="#f97316"/>
            <stop offset="45%" stop-color="#eab308"/><stop offset="55%" stop-color="#eab308"/>
            <stop offset="55%" stop-color="#84cc16"/><stop offset="75%" stop-color="#84cc16"/>
            <stop offset="75%" stop-color="#10b981"/><stop offset="100%" stop-color="#10b981"/>
          </linearGradient>
        </defs>
        <text x="98" y="14">情绪分数</text><text x="992" y="14" text-anchor="end">标普500点位</text>
        <line class="fg-axis" x1="98" y1="24" x2="992" y2="24"/>
        <line class="fg-axis" x1="98" y1="378" x2="992" y2="378"/>
        {boundaries}{labels}{bands}{right_ticks}
        <path class="fg-line fg-line-main" data-line="cnn" stroke="url(#cnn-line-grad)"/>
        <path class="fg-line-sz" data-line="sp500" stroke="#f15a43"/>
        <line class="fg-crosshair" data-crosshair x1="0" y1="24" x2="0" y2="378" hidden/>
        <g data-dates></g></svg></div>
      <div class="fg-us-legend">
        <button type="button" class="fg-chip" data-series-toggle="cnn" aria-pressed="true"><i style="background:linear-gradient(90deg,#10b981,#84cc16,#eab308,#f97316,#c81e1e)"></i>CNN 恐慌贪婪指数（左轴）</button>
        <button type="button" class="fg-chip" data-series-toggle="sp500" aria-pressed="true"><i style="background:#f15a43"></i>标普 500（右轴）</button></div>
      <div class="fg-legend-bands" aria-label="CNN 恐慌贪婪指数五档颜色标注">
        <span><i style="background:#10b981"></i>0–25 极度恐慌</span>
        <span><i style="background:#84cc16"></i>25–45 恐慌</span>
        <span><i style="background:#eab308"></i>45–55 中性</span>
        <span><i style="background:#f97316"></i>55–75 贪婪</span>
        <span><i style="background:#c81e1e"></i>75–100 极度贪婪</span>
      </div>
    </section>''' if len(dates) >= 2 else '<section><p>美股历史数据暂未就绪。</p></section>'
    return f'''<div id="fg-panel-us" role="tabpanel" aria-labelledby="fg-tab-us" data-price-date="{price_date}" hidden>
    <div class="fg-top-bar"><div><h1>美股 CNN Business 恐慌贪婪指数</h1>
    <p class="sub">CNN 原始分数与评级 · 日频历史自 {dates[0] if has_data else START_DATE} 起 · 美东交易日</p></div></div>
    <div class="fg-kpis">
      <div class="fg-card"><small>CNN 最新数据日期（美东）</small><div class="val" style="font-size:24px">{dates[-1] if has_data else '--'}</div><small>{source}</small></div>
      <div class="fg-card"><small>CNN 恐慌贪婪指数</small><div class="val {css}">{score}</div><span class="fg-badge {css}">{rating}</span></div>
      <div class="fg-card"><small>较上一交易日</small><div class="val">{delta}</div><small>分数越低越恐慌，越高越贪婪</small></div>
      <div class="fg-card"><small>同日标普 500 收盘点位</small><div class="val">{close_text}</div><small>行情最新日期 {payload.get('last_price_day') or '--'}</small></div>
    </div>{notice_html}{chart}
    <section class="fg-method-body"><h2>指标怎么看</h2>
      <p>CNN Business 将七项市场信号等权合成为 0–100 分的情绪指数。低分代表恐慌，高分代表贪婪。</p>
      <p>图表在 25、45、55、75 分处标出评级分界，从下到上依次为极度恐慌、恐慌、中性、贪婪、极度贪婪。</p>
      <h2>如何使用</h2>
      <p>先看情绪处在哪一档，再观察近几周的变化方向，并对照同期标普 500 的走势。<br>股价上涨而情绪回落，可以帮助观察市场参与者的谨慎程度；情绪从极度恐慌回升，可以帮助观察风险偏好的修复。</p>
      <p>极端读数可能持续多日，结合价格趋势、估值和资金安排判断更合适。单一情绪分数难以确定市场反转时点。</p>
    </section>
    <details class="fg-method"><summary>七项组成指标及含义</summary><div class="fg-method-body"><ul>
      <li><b>市场动量</b>　标普 500 相对 125 日均线的位置，观察价格趋势。</li>
      <li><b>股价强度</b>　纽约证交所创 52 周新高与新低的股票数量，观察上涨覆盖面。</li>
      <li><b>市场广度</b>　上涨与下跌股票的成交量差异，观察买卖参与力度。</li>
      <li><b>看跌与看涨期权</b>　看跌／看涨期权比率，观察保护性需求。</li>
      <li><b>市场波动率</b>　VIX 相对近期均值的变化，观察预期波动与紧张程度。</li>
      <li><b>避险需求</b>　股票相对国债的表现，观察资金对避险资产的偏好。</li>
      <li><b>高收益债需求</b>　高收益债相对投资级债券的收益率差，观察信用风险偏好。</li>
    </ul></div></details>
    <section><div class="fg-section-head"><h2>最近 20 个交易日</h2><small>日期按美东市场日历显示</small></div>
      <div class="fg-us-chart-scroll"><table><thead><tr><th>日期</th><th class="num">CNN 分数</th><th>CNN 原始评级</th><th class="num">标普 500 收盘</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>
    <section class="fg-method-body fg-us-sources"><h2>数据来源与更新时间</h2>
      <p>恐慌贪婪指数由 <a href="{CNN_PAGE}" target="_blank" rel="noopener noreferrer">CNN Business</a> 发布，分数和评级沿用原始记录。
      优先取自 <a href="{CNN_API}" target="_blank" rel="noopener noreferrer">CNN 数据接口</a>，备用渠道为 <a href="{MIRROR_PAGE}" target="_blank" rel="noopener noreferrer">whit3rabbit</a> 和 <a href="{FNG_CSV}" target="_blank" rel="noopener noreferrer">edwardchin811227</a> 两个公开镜像。
      当前历史使用渠道 {('、'.join(SOURCE_NAMES.get(s, '公开镜像') for s in sorted(set(payload.get('sources', []))))) or '尚无数据'}。
      镜像的 2021-02-01 起数据保留 CNN 原始评级。CNN 最近成功取数时间为 {_retrieved_text(cnn)}。</p>
      <p>标普 500 点位来自 <a href="{YAHOO_PAGE}" target="_blank" rel="noopener noreferrer">Yahoo Finance（^GSPC）</a> 的指数日线收盘字段，最近成功取数时间为 {_retrieved_text(price_meta)}。</p>
      <p>按美东交易日对齐，16 点以前不纳入当天数据。打开美股页时检查更新，页面可见期间每 10 分钟检查一次。正常缓存 1 小时，CNN 落后于标普收盘日时缩短至 10 分钟。镜像发布时间可能延迟。</p>
    </section></div>'''
