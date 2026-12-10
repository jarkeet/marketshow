"""信用分化、银行贷款标准与收益率曲线的历史计算。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import re

import numpy as np
import pandas as pd
import requests


def common_frame(series):
    frame = pd.concat(series, axis=1).replace([np.inf, -np.inf], np.nan).dropna().sort_index()
    return frame.loc[~frame.index.duplicated(keep="last")]


def ccc_history(ccc, hy, treasury):
    frame = common_frame({"ccc": ccc, "hy": hy, "treasury": treasury})
    frame = frame.loc[frame.index.dayofweek < 5]
    values = frame[["ccc", "hy"]] * 100
    delta = values.diff(20)
    rows = []
    for day, row in values.iterrows():
        dc, dh = delta.loc[day]
        dc, dh = round(dc, 4), round(dh, 4)
        state = "样本不足"
        if pd.notna(dc):
            state = "常态波动"
            if dc >= 50 and round(dc - dh, 4) >= 50 and dh < 25:
                state = "CCC 率先承压"
            elif dh >= 25 and dc > 0:
                state = "整体信用同步承压"
            elif dc - dh <= -50:
                state = "分化收敛"
        rows.append([day.strftime("%Y-%m-%d"), round(row.ccc-row.hy, 4),
                     round(row.ccc, 4), round(row.hy, 4),
                     round(dc, 4) if pd.notna(dc) else None,
                     round(dh, 4) if pd.notna(dh) else None, state])
    return rows


def curve_movement(long_change, short_change):
    """按收益率方向及长减短的变化描述曲线，不用人为bp门槛代替形态。"""
    dl, ds = round(float(long_change), 4), round(float(short_change), 4)
    change = round(dl-ds, 4)
    if change > 0:
        if dl <= 0 and ds < 0:
            return "牛陡：短端下降更快"
        if dl > 0 and ds >= 0:
            return "熊陡：长端上升更快"
        return "双向变陡：长升短降"
    if change < 0:
        if dl < 0 and ds <= 0:
            return "牛平：长端下降更快"
        if dl >= 0 and ds > 0:
            return "熊平：短端上升更快"
        return "双向变平：长降短升"
    if dl > 0:
        return "同幅上行：利差不变"
    if dl < 0:
        return "同幅下行：利差不变"
    return "收益率基本未变"


def curve_history(long, short, lookback=20, spread_series=None):
    """日频零线、穿零事件和方向分类；20日仅是展示窗口，不是官方风险阈值。

    保留前10列结构，列10附带持续日数、变化值、截至当日已结束月份的月均值。
    日频CMT月均是辅助观察，不是纽约联储衰退概率模型的复刻。
    """
    if lookback < 1:
        raise ValueError("曲线观察窗口须为正数")
    if spread_series is None:
        frame = common_frame({"long":long,"short":short})
    else:
        frame = pd.concat({"long":long,"short":short,"spread":spread_series},axis=1).replace([np.inf,-np.inf],np.nan)
        frame = frame.dropna(subset=["spread"]).sort_index()
        frame = frame.loc[~frame.index.duplicated(keep="last")]
    frame = frame.loc[frame.index.dayofweek < 5]
    delta = (frame[["long","short"]].diff(lookback) * 100).round(4)
    spreads = ((frame.spread if spread_series is not None else frame.long-frame.short)*100).round(4)
    monthly = spreads.groupby(frame.index.to_period("M")).mean()
    rows = []
    negative_run = positive_run = 0
    last_exit = None
    previous_spread = None
    inversion_censored = False
    for day, row in frame.iterrows():
        spread = float(spreads.loc[day])
        event = ""
        if spread < 0:
            if previous_spread is None:
                inversion_censored = True
            elif previous_spread >= 0:
                inversion_censored = False
                event = "当日进入倒挂"
            negative_run += 1
            positive_run = 0
        else:
            if previous_spread is not None and previous_spread < 0:
                last_exit = day.strftime("%Y-%m-%d")
                event = "当日脱离倒挂"
            negative_run = 0
            positive_run += 1
        dl, ds = delta.loc[day]
        movement = curve_movement(dl, ds) if pd.notna(dl) and pd.notna(ds) else "样本不足"
        previous_month = day.to_period("M")-1
        month_spread = monthly.get(previous_month)
        meta = {"lookback": lookback, "delta_spread": round(float(dl-ds), 4) if pd.notna(dl) and pd.notna(ds) else None,
                "inversion_days": negative_run, "inversion_censored": bool(spread < 0 and inversion_censored),
                "days_since_exit": positive_run if spread >= 0 and last_exit else None,
                "month": str(previous_month),
                "month_spread": round(float(month_spread), 4) if pd.notna(month_spread) else None}
        rows.append([day.strftime("%Y-%m-%d"), spread, float(row.long) if pd.notna(row.long) else None,
                     float(row.short) if pd.notna(row.short) else None,
                     round(dl, 4) if pd.notna(dl) else None,
                     round(ds, 4) if pd.notna(ds) else None,
                     "倒挂" if spread < 0 else "持平" if spread == 0 else "正斜率",
                     movement, event, last_exit, meta])
        previous_spread = spread
    return rows


def ccc_tiering_history(ccc, single_b, bb, hy, treasury):
    """同日信用阶梯，OAS由百分数转bp；不插值，不使用未来窗口。

    row: date, CCC-BB, CCC, HY, dCCC20, dHY20, state, BB, B,
         CCC/BB, dB20, dBB20, dB40, dBB40, dRatio20.
    """
    frame = common_frame({"ccc": ccc, "b": single_b, "bb": bb, "hy": hy, "treasury": treasury})
    frame = frame.loc[(frame.index.dayofweek < 5) & frame[["ccc", "b", "bb", "hy"]].ge(0).all(axis=1)]
    values = frame[["ccc", "b", "bb", "hy"]].mul(100).round(4)
    if values.empty:
        raise ValueError("信用阶梯无同日有效数据")
    ratio = values.ccc.div(values.bb.where(values.bb > 0))
    delta20, delta40 = values.diff(20), values.diff(40)
    ratio_delta = ratio.diff(20)
    number = lambda v: round(float(v), 4) if pd.notna(v) else None
    rows = []
    for day, row in values.iterrows():
        d, d40, dr = delta20.loc[day], delta40.loc[day], ratio_delta.loc[day]
        state = "样本不足"
        if pd.notna(d.ccc):
            state = "常态波动"
            # 严重传导优先于比率下降的方向解释；不把单一高读数称为危机。
            if row.ccc >= 1000 and row.bb >= 300 and (d.b >= 100 or (pd.notna(d40.b) and d40.b >= 150)):
                state = "阶梯传染预警"
            elif pd.notna(dr) and dr < 0 and row.ccc >= 1000 and d.bb >= 25 and d.ccc >= -25:
                state = "恶性传染迹象"
            elif pd.notna(dr) and dr < 0 and d.ccc <= -50 and d.bb <= 0:
                state = "良性修复"
            elif d.ccc >= 50 and round(d.ccc-d.bb, 4) >= 50 and d.hy < 25:
                state = "CCC 率先承压"
            elif row.ccc >= 1000 and row.ccc-row.bb >= 850 and ratio.loc[day] >= 4.5:
                state = "尾部高压分化"
        rows.append([day.strftime("%Y-%m-%d"), number(row.ccc-row.bb), number(row.ccc), number(row.hy),
                     number(d.ccc), number(d.hy), state, number(row.bb), number(row.b), number(ratio.loc[day]),
                     number(d.b), number(d.bb), number(d40.b), number(d40.bb), number(dr)])
    return rows


def fetch_ccc(fred):
    codes = ["BAMLH0A3HYC", "BAMLH0A2HYB", "BAMLH0A1HYBB", "BAMLH0A0HYM2", "DGS10"]
    with ThreadPoolExecutor(max_workers=5) as pool:
        series = list(pool.map(fred, codes))
    return ccc_tiering_history(*series)


def fetch_curve(fred, short):
    from market_yield_curve import manual_curve_history, supplement_treasury_tail
    code = "T10Y2Y" if short=="DGS2" else "T10Y3M"
    with ThreadPoolExecutor(max_workers=3) as pool:
        long, near, spread = list(pool.map(fred,["DGS10",short,code]))
    long,near=supplement_treasury_tail(long,near,spread,short)
    return manual_curve_history(long,near,spread)


def sloos_history(large, small, releases, include_undated=False):
    frame = common_frame({"large": large, "small": small})
    changes = frame.diff()
    rows = []
    for period, row in frame.iterrows():
        key = period.strftime("%Y-%m")
        if key not in releases:
            if not include_undated:
                continue
            # 统计季度首日仅用于定位；明确标记，不能作为当时已公开的时间戳。
            released, url = period.date().isoformat(), "https://fred.stlouisfed.org/series/DRTSCILM"
            date_kind = "quarter"
        else:
            released, url = releases[key]
            date_kind = "release"
        if released > datetime.now(timezone.utc).date().isoformat():
            continue
        previous = changes.loc[period]
        rows.append([released, float(row.large), float(row.small), key, url,
                     float(previous.large) if pd.notna(previous.large) else None,
                     float(previous.small) if pd.notna(previous.small) else None] +
                    ([date_kind] if include_undated else []))
    if not rows or rows[-1][3] != frame.index[-1].strftime("%Y-%m"):
        raise ValueError("SLOOS 最新调查发布日期尚未核实")
    return sorted(rows)


def fetch_sloos(fred, directory, atomic_text):
    # 使用 ALFRED 官方发布日历，避免把调查页面的后续修订日期当作首次发布日。
    target = directory / "us_sloos_release_calendar_v1.json"
    releases = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    current_year = datetime.now(timezone.utc).year
    def calendar(year):
        url = f"https://alfred.stlouisfed.org/releases/calendar?rid=191&y={year}&m=&ob=rd&od=desc"
        response = requests.get(url, timeout=20)
        response.raise_for_status()
        dates = sorted(set(re.findall(r"rid=191(?:&|&amp;)rd=(\d{4}-\d{2}-\d{2})", response.text)))
        result = {}
        for day in dates:
            date = pd.Timestamp(day)
            quarter = date.to_period("Q").start_time.strftime("%Y-%m")
            # 特别调查与常规调查同季时，常规季度序列使用该季最早发布日。
            result.setdefault(quarter, [day, url])
        return result
    years = [year for year in range(current_year-10, current_year+1)
             if year == current_year or not any(key.startswith(str(year)) for key in releases)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(calendar, years):
            releases.update(result)
    atomic_text(target, json.dumps(releases, sort_keys=True))
    return sloos_history(fred("DRTSCILM", "1990-01-01"), fred("DRTSCIS", "1990-01-01"), releases,
                         include_undated=True)
