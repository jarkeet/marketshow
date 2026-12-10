"""复核 SLOOS 分档描述；默认联网取数，--offline 从保存的输入复现。

结果是按统计季度的历史描述，不能视为基于当时可得信息的交易策略回测。
运行：.venv/Scripts/python.exe scripts/audit_sloos_history.py [--offline]
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from market_us_valuation_credit import fred_series

LABELS = ["大幅净放宽", "显著净放宽", "中度净放宽", "小幅净放宽", "基本保持不变",
          "小幅净收紧", "中度净收紧", "显著净收紧", "大幅净收紧"]


def band_index(v):
    if v <= -50: return 0
    if v < -20: return 1
    if v < -10: return 2
    if v < -5: return 3
    if v <= 5: return 4
    if v <= 10: return 5
    if v <= 20: return 6
    if v < 50: return 7
    return 8


def quarterly_recession(monthly):
    """三个月均有记录才纳入；不把未完成季度补零。"""
    if monthly.index.to_period("M").has_duplicates or not monthly.isin([0, 1]).all():
        raise ValueError("USREC 必须是无重复月份的0/1数据")
    monthly = monthly.sort_index()
    periods = monthly.index.to_period("Q")
    counts = monthly.groupby(periods).count()
    flags = monthly.groupby(periods).max()
    return flags.loc[counts.eq(3)].astype(int)


def audit_series(series, recession):
    series = series.dropna().sort_index()
    if series.index.has_duplicates or not series.between(-100, 100).all():
        raise ValueError("SLOOS 季度键或净比例异常")
    expected = pd.period_range(series.index.min(), series.index.max(), freq="Q")
    if not series.index.equals(expected):
        raise ValueError("SLOOS 季度不连续，不能直接计算连续阶段")
    detail = []
    for quarter, value in series.items():
        future = [quarter+i for i in range(1, 5)]
        complete = all(q in recession.index for q in future)
        current = int(recession.loc[quarter]) if quarter in recession.index else None
        future_any = int(recession.loc[future].max()) if complete else None
        detail.append({"quarter": str(quarter), "value": float(value), "band": band_index(value),
                       "recession_same_quarter": current,
                       "recession_next_four_quarters": future_any,
                       "entry_next_four_quarters_from_expansion": future_any if current == 0 else None})
    def frequency(records, key):
        observed = [r[key] for r in records if r[key] is not None]
        return {"hits": sum(observed), "eligible": len(observed),
                "pct": round(100*sum(observed)/len(observed), 2) if observed else None}
    bands = []
    for i, label in enumerate(LABELS):
        records = [r for r in detail if r["band"] == i]
        bands.append({"label": label, "count": len(records), "share_pct": round(100*len(records)/len(detail), 2),
                      "same_quarter": frequency(records, "recession_same_quarter"),
                      "next_year_any": frequency(records, "recession_next_four_quarters"),
                      "next_year_entry": frequency(records, "entry_next_four_quarters_from_expansion")})
    episodes = []
    for threshold in [20, 40, 50]:
        active = series.ge(threshold) if threshold == 50 else series.gt(threshold)
        runs = active.ne(active.shift()).cumsum()
        events = []
        for _, values in series[active].groupby(runs[active]):
            start, end = values.index[0], values.index[-1]
            during = recession.reindex(values.index)
            after_start = recession.reindex([start+i for i in range(1, 5)])
            observed = bool(during.eq(1).any() or after_start.eq(1).any())
            # 阶段完整性：末端仍处阈值上方，或缺少观察期时，不当作已完成阴性样本。
            complete = end < series.index[-1] and during.notna().all() and after_start.notna().all()
            events.append({"start": str(start), "end": str(end), "peak": float(values.max()),
                           "quarters": len(values), "overlap_recession": bool(during.eq(1).any()),
                           "overlap_or_next_year_from_start": observed if complete or observed else None,
                           "complete": bool(complete), "left_censored": bool(start == series.index[0])})
        episodes.append({"threshold": ">="+str(threshold) if threshold == 50 else ">"+str(threshold),
                         "count": len(events), "events": events})
    peaks = {str(year): float(series.loc[series.index.year == year].max()) for year in [1990, 2001, 2008, 2020, 2023]}
    return {"first_quarter": str(series.index.min()), "last_quarter": str(series.index.max()),
            "quarters": len(detail), "min": float(series.min()), "max": float(series.max()),
            "bands": bands, "episodes": episodes, "year_peaks": peaks}, detail


def run(directory, offline=False):
    directory.mkdir(parents=True, exist_ok=True)
    input_path = directory / "inputs.json"
    if offline:
        inputs = json.loads(input_path.read_text(encoding="utf-8"))
    else:
        codes = ["DRTSCILM", "DRTSCIS", "USREC"]
        with ThreadPoolExecutor(max_workers=3) as pool:
            series = list(pool.map(lambda code: fred_series(code, "1990-01-01"), codes))
        inputs = {"retrieved_utc": datetime.now(timezone.utc).isoformat(),
                  "sources": {code: {"url": "https://fred.stlouisfed.org/series/"+code,
                                     "rows": [[str(day.date()), float(value)] for day, value in values.dropna().items()]}
                              for code, values in zip(codes, series)}}
        input_path.write_text(json.dumps(inputs, ensure_ascii=False, indent=2), encoding="utf-8")
    def unpack(code):
        rows = inputs["sources"][code]["rows"]
        return pd.Series([r[1] for r in rows], index=pd.to_datetime([r[0] for r in rows]))
    monthly = unpack("USREC")
    recession = quarterly_recession(monthly)
    results = {"retrieved_utc": inputs["retrieved_utc"], "recession_last_month": str(monthly.index.max().to_period("M")),
               "last_complete_recession_quarter": str(recession.index.max()),
               "method": "按FRED统计季度，USREC季度内任一月为1即视为衰退；后一年为随后4个完整季度，不含当季；进入衰退统计仅纳入当季非衰退样本。末端不完整窗口剔除。阶段为连续高于阈值的季度（50档含端点）。当前修订数据，非实时预测或收益回测。",
               "series": {}}
    for code in ["DRTSCILM", "DRTSCIS"]:
        values = unpack(code)
        values.index = values.index.to_period("Q")
        summary, detail = audit_series(values, recession)
        results["series"][code] = summary
        pd.DataFrame(detail).to_csv(directory / (code+"_quarter_checks.csv"), index=False, encoding="utf-8-sig")
    (directory / "summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({"last_complete_recession_quarter": results["last_complete_recession_quarter"],
                      "counts": {code: [b["count"] for b in summary["bands"]]
                                 for code, summary in results["series"].items()}}, ensure_ascii=False, indent=2))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data" / "sloos_backtest")
    args = parser.parse_args()
    run(args.output_dir, args.offline)
