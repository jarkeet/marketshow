"""中国 M0 / M1 / M2 货币供应量同比增速、M1-M2 增速差与沪深300指数走势图。"""
from __future__ import annotations

import argparse
from datetime import datetime
import html
import json
from pathlib import Path
import re
import time

import numpy as np
import pandas as pd
import requests


EASTMONEY_DATA_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
VALUE500_M1_URL = "http://value500.com/M1.asp"
TENCENT_KLINE_URLS = (
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
    "https://ifzq.gtimg.cn/appstock/app/fqkline/get",
)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"

DEFAULT_EM_CACHE = Path("market_m1_m2_em_cache.csv")
DEFAULT_EARLY_CACHE = Path("market_m1_m2_early_cache.csv")
DEFAULT_HS300_CACHE = Path("market_m1_m2_hs300_cache.csv")
DEFAULT_HISTORY_CSV = Path("market_m1_m2_history.csv")
DEFAULT_OUTPUT_HTML = Path("market_m1_m2.html")


def _is_today(path: Path) -> bool:
    return path.exists() and datetime.fromtimestamp(path.stat().st_mtime).date() == datetime.now().date()


def _em_currency_supply() -> pd.DataFrame:
    """从东财数据中心拉取央行/统计局口径月度 M0/M1/M2 余额与同比增速（2008 年至今）。"""
    headers = {"User-Agent": UA, "Referer": "https://data.eastmoney.com/cjsj/hbgyl.html"}
    rows: list[dict] = []
    page = 1
    while True:
        params = {
            "reportName": "RPT_ECONOMY_CURRENCY_SUPPLY",
            "columns": "ALL",
            "pageNumber": str(page),
            "pageSize": "500",
            "sortColumns": "REPORT_DATE",
            "sortTypes": "-1",
        }
        payload = None
        for attempt in range(3):
            try:
                resp = requests.get(EASTMONEY_DATA_URL, params=params, headers=headers, timeout=20)
                resp.raise_for_status()
                payload = resp.json()
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(0.6 * (attempt + 1))
        result = (payload or {}).get("result") or {}
        batch = result.get("data") or []
        if not batch:
            break
        rows.extend(batch)
        pages = int(result.get("pages") or 1)
        if page >= pages:
            break
        page += 1
        time.sleep(0.35)

    records = []
    for r in rows:
        dt_val = pd.to_datetime(r.get("REPORT_DATE"), errors="coerce")
        if pd.isna(dt_val):
            continue
        month_str = dt_val.strftime("%Y-%m")
        m2_yoy = pd.to_numeric(r.get("BASIC_CURRENCY_SAME"), errors="coerce")
        m1_yoy = pd.to_numeric(r.get("CURRENCY_SAME"), errors="coerce")
        m0_yoy = pd.to_numeric(r.get("FREE_CASH_SAME"), errors="coerce")
        m2_yi = pd.to_numeric(r.get("BASIC_CURRENCY"), errors="coerce")
        m1_yi = pd.to_numeric(r.get("CURRENCY"), errors="coerce")
        m0_yi = pd.to_numeric(r.get("FREE_CASH"), errors="coerce")
        if pd.isna(m1_yoy) or pd.isna(m2_yoy):
            continue
        records.append(
            {
                "month": month_str,
                "m1_yoy": float(m1_yoy),
                "m2_yoy": float(m2_yoy),
                "m0_yoy": float(m0_yoy) if pd.notna(m0_yoy) else np.nan,
                "m1_yi": float(m1_yi) if pd.notna(m1_yi) else np.nan,
                "m2_yi": float(m2_yi) if pd.notna(m2_yi) else np.nan,
                "m0_yi": float(m0_yi) if pd.notna(m0_yi) else np.nan,
            }
        )
    df = pd.DataFrame(records).sort_values("month").drop_duplicates("month", keep="last").reset_index(drop=True)
    return df


def _fetch_value500_early_m1_m2() -> pd.DataFrame:
    """拉取 value500.com/M1.asp 1999-12 起的历史月度 M1/M2 同比增速，用于补足 2008 年前数据。"""
    resp = requests.get(VALUE500_M1_URL, headers={"User-Agent": UA}, timeout=20)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    text = resp.text

    # 匹配页面中的月份数组与 M1/M2 增速数组
    date_match = re.search(r"data:\s*\[('1999年12月'[^\]]+)\]", text)
    if not date_match:
        return pd.DataFrame(columns=["month", "m1_yoy", "m2_yoy"])

    raw_dates = re.findall(r"'(\d{4})年(\d{1,2})月'", date_match.group(1))
    months = [f"{y}-{int(m):02d}" for y, m in raw_dates]

    # 在月份数组之后的 series 中提取前两个数值数组（依次为 M1增速、M2增速）
    after_dates = text[date_match.end() :]
    num_arrays = re.findall(r"data:\s*\[([0-9.,\-\s]+)\]", after_dates)
    if len(num_arrays) < 2:
        return pd.DataFrame(columns=["month", "m1_yoy", "m2_yoy"])

    def _parse_nums(s: str) -> list[float]:
        out = []
        for item in s.split(","):
            item = item.strip()
            if not item:
                out.append(np.nan)
            else:
                try:
                    out.append(float(item))
                except ValueError:
                    out.append(np.nan)
        return out

    m1_vals = _parse_nums(num_arrays[0])
    m2_vals = _parse_nums(num_arrays[1])
    n = min(len(months), len(m1_vals), len(m2_vals))
    df = pd.DataFrame(
        {
            "month": months[:n],
            "m1_yoy": m1_vals[:n],
            "m2_yoy": m2_vals[:n],
        }
    ).dropna(subset=["m1_yoy", "m2_yoy"])
    return df.sort_values("month").drop_duplicates("month", keep="last").reset_index(drop=True)


def _fetch_hs300_monthly_closes() -> pd.DataFrame:
    """从腾讯财经获取沪深300指数（sh000300）月度收盘点位，并优先补充中证官方缓存。"""
    headers = {"User-Agent": UA, "Referer": "https://gu.qq.com/"}
    rows = []
    for attempt in range(4):
        url = TENCENT_KLINE_URLS[attempt % len(TENCENT_KLINE_URLS)]
        try:
            resp = requests.get(
                url,
                params={"param": "sh000300,month,2002-01-01,2026-12-31,420,qfq"},
                headers=headers,
                timeout=15,
            )
            resp.raise_for_status()
            item = (resp.json().get("data") or {}).get("sh000300") or {}
            rows = item.get("month") or item.get("qfqmonth") or []
            if rows:
                break
        except Exception:
            time.sleep(0.5 * (attempt + 1))

    records = []
    for row in rows:
        if len(row) < 3:
            continue
        d_str = str(row[0])[:10]
        close = pd.to_numeric(row[2], errors="coerce")
        if pd.notna(close) and float(close) > 0:
            records.append({"month": d_str[:7], "hs300_date": d_str, "hs300_close": float(close)})
    df = pd.DataFrame(records)
    # 若本地已有中证官方沪深300日频缓存，用于补齐更早月份（如 2005 年初）
    csi300_daily = Path("market_valuation_csi300.csv")
    if csi300_daily.exists():
        try:
            c = pd.read_csv(csi300_daily, parse_dates=["date"])
            c["close"] = pd.to_numeric(c["close"], errors="coerce")
            c = c.dropna(subset=["date", "close"]).sort_values("date")
            c["month"] = c["date"].dt.strftime("%Y-%m")
            monthly = c.groupby("month", as_index=False).last()[["month", "date", "close"]]
            monthly = monthly.rename(columns={"date": "hs300_date", "close": "hs300_close"})
            monthly["hs300_date"] = monthly["hs300_date"].dt.strftime("%Y-%m-%d")
            df = pd.concat([monthly, df], ignore_index=True)
        except Exception:
            pass
    if df.empty:
        return pd.DataFrame(columns=["month", "hs300_date", "hs300_close"])
    return df.sort_values("month").drop_duplicates("month", keep="last").reset_index(drop=True)


def load_or_update_data(
    em_cache: Path = DEFAULT_EM_CACHE,
    early_cache: Path = DEFAULT_EARLY_CACHE,
    hs300_cache: Path = DEFAULT_HS300_CACHE,
    force: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """加载或增量刷新东财月度货币供应、2008 年前历史回溯与沪深300月 K 缓存。"""
    if em_cache.exists() and not force and _is_today(em_cache):
        em_df = pd.read_csv(em_cache, dtype={"month": str})
    else:
        try:
            em_df = _em_currency_supply()
            em_df.to_csv(em_cache, index=False, encoding="utf-8-sig")
        except Exception:
            if em_cache.exists():
                em_df = pd.read_csv(em_cache, dtype={"month": str})
            else:
                raise

    if early_cache.exists() and not force:
        early_df = pd.read_csv(early_cache, dtype={"month": str})
    else:
        try:
            early_df = _fetch_value500_early_m1_m2()
            if not early_df.empty:
                early_df.to_csv(early_cache, index=False, encoding="utf-8-sig")
        except Exception:
            early_df = pd.read_csv(early_cache, dtype={"month": str}) if early_cache.exists() else pd.DataFrame(columns=["month", "m1_yoy", "m2_yoy"])

    if hs300_cache.exists() and not force and _is_today(hs300_cache):
        hs300_df = pd.read_csv(hs300_cache, dtype={"month": str})
    else:
        try:
            hs300_df = _fetch_hs300_monthly_closes()
            hs300_df.to_csv(hs300_cache, index=False, encoding="utf-8-sig")
        except Exception:
            if hs300_cache.exists():
                hs300_df = pd.read_csv(hs300_cache, dtype={"month": str})
            else:
                raise

    return em_df, early_df, hs300_df


def spread_zone(spread: float) -> tuple[str, str, str]:
    """根据 M1-M2 增速剪刀差（百分点）返回流动性活化状态标签、文字色与浅底色。"""
    if pd.isna(spread):
        return "暂无", "#64748b", "#f1f5f9"
    if spread >= 5.0:
        return "正剪刀差高位", "#b91c1c", "#fecaca"
    if spread >= 0.0:
        return "正剪刀差扩张", "#dc2626", "#fee2e2"
    if spread >= -3.0:
        return "轻度倒挂", "#b45309", "#fef3c7"
    if spread >= -6.0:
        return "中度倒挂", "#0f766e", "#ccfbf1"
    return "深度倒挂", "#047857", "#d1fae5"


def calculate_m1_m2_history(
    em_df: pd.DataFrame,
    early_df: pd.DataFrame,
    hs300_df: pd.DataFrame,
) -> tuple[pd.DataFrame, dict]:
    """合并 1999-12 至今（26 年+）M1/M2/M0 月度同比与沪深300指数，计算剪刀差与快照。"""
    em = em_df.copy()
    em["month"] = em["month"].astype(str).str.slice(0, 7)

    # 东财官方数据优先（2008-01 起），早期缺失月份由 value500 补足（1999-12 ~ 2007-12）
    if not early_df.empty:
        early = early_df.copy()
        early["month"] = early["month"].astype(str).str.slice(0, 7)
        early = early[~early["month"].isin(set(em["month"]))].copy()
        for col in ("m0_yoy", "m1_yi", "m2_yi", "m0_yi"):
            early[col] = np.nan
        merged = pd.concat([early[em.columns], em], ignore_index=True)
    else:
        merged = em.copy()

    merged = merged.sort_values("month").drop_duplicates("month", keep="last").reset_index(drop=True)
    merged["m1_yoy"] = pd.to_numeric(merged["m1_yoy"], errors="coerce")
    merged["m2_yoy"] = pd.to_numeric(merged["m2_yoy"], errors="coerce")
    merged["m0_yoy"] = pd.to_numeric(merged["m0_yoy"], errors="coerce")
    merged["m1_m2_spread"] = (merged["m1_yoy"] - merged["m2_yoy"]).round(2)

    hs300 = hs300_df.copy()
    hs300["month"] = hs300["month"].astype(str).str.slice(0, 7)
    frame = merged.merge(hs300[["month", "hs300_close"]], on="month", how="left")
    frame = frame.dropna(subset=["m1_yoy", "m2_yoy"]).sort_values("month").reset_index(drop=True)

    latest = frame.iloc[-1]
    prev = frame.iloc[-2] if len(frame) >= 2 else latest
    spread_now = float(latest["m1_m2_spread"])
    spread_pct_all = float((frame["m1_m2_spread"] <= spread_now).mean() * 100.0)
    max_sp = frame.loc[frame["m1_m2_spread"].idxmax()]
    min_sp = frame.loc[frame["m1_m2_spread"].idxmin()]

    meta = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "first_month": str(frame["month"].iloc[0]),
        "latest_month": str(latest["month"]),
        "total_months": int(len(frame)),
        "years_span": round(len(frame) / 12.0, 1),
        "m1_yoy": round(float(latest["m1_yoy"]), 2),
        "m1_delta": round(float(latest["m1_yoy"] - prev["m1_yoy"]), 2),
        "m2_yoy": round(float(latest["m2_yoy"]), 2),
        "m2_delta": round(float(latest["m2_yoy"] - prev["m2_yoy"]), 2),
        "spread": round(spread_now, 2),
        "spread_delta": round(float(latest["m1_m2_spread"] - prev["m1_m2_spread"]), 2),
        "spread_pct_all": round(spread_pct_all, 1),
        "m0_yoy": round(float(latest["m0_yoy"]), 2) if pd.notna(latest["m0_yoy"]) else None,
        "m1_wan_yi": round(float(latest["m1_yi"]) / 1e4, 2) if pd.notna(latest["m1_yi"]) else None,
        "m2_wan_yi": round(float(latest["m2_yi"]) / 1e4, 2) if pd.notna(latest["m2_yi"]) else None,
        "m0_wan_yi": round(float(latest["m0_yi"]) / 1e4, 2) if pd.notna(latest["m0_yi"]) else None,
        "hs300_close": round(float(latest["hs300_close"]), 2) if pd.notna(latest["hs300_close"]) else None,
        "max_spread": round(float(max_sp["m1_m2_spread"]), 2),
        "max_spread_month": str(max_sp["month"]),
        "min_spread": round(float(min_sp["m1_m2_spread"]), 2),
        "min_spread_month": str(min_sp["month"]),
    }
    return frame, meta


def save_history_csv(frame: pd.DataFrame, output_csv: Path = DEFAULT_HISTORY_CSV) -> None:
    cols = ["month", "m1_yoy", "m2_yoy", "m1_m2_spread", "m0_yoy", "m1_yi", "m2_yi", "m0_yi", "hs300_close"]
    out = frame[[c for c in cols if c in frame.columns]].copy()
    for c in out.columns:
        if c != "month":
            out[c] = pd.to_numeric(out[c], errors="coerce").round(2)
    out.to_csv(output_csv, index=False, encoding="utf-8-sig")


M1_M2_SCRIPT = r"""<script>
(function(){
  var dataNode=document.getElementById("mm-data");
  if(!dataNode)return;
  var payload=null;
  try{payload=JSON.parse(dataNode.textContent||"null")}catch(e){return}
  if(!payload||!Array.isArray(payload.months)||payload.months.length<2)return;

  var months=payload.months,total=months.length,maxIndex=total-1;
  var SVG_NS="http://www.w3.org/2000/svg";
  var tip=document.getElementById("mm-popover");

  function clamp(v,lo,hi){return Math.max(lo,Math.min(hi,v))}
  function fmt(v,d){
    if(v===null||v===undefined||isNaN(v))return "--";
    return Number(v).toLocaleString("zh-CN",{minimumFractionDigits:d,maximumFractionDigits:d});
  }
  function fmtSigned(v,d){
    if(v===null||v===undefined||isNaN(v))return "--";
    return (v>0?"+":"")+fmt(v,d);
  }
  function showTip(title,dateText,rows,clientX,clientY){
    if(!tip)return;
    tip.querySelector("[data-tip-title]").textContent=title;
    tip.querySelector("[data-tip-date]").textContent=dateText;
    var list=tip.querySelector("[data-tip-rows]");
    list.textContent="";
    rows.forEach(function(r){
      var item=document.createElement("div");
      item.className="mm-tip-row";
      var left=document.createElement("span");
      var dot=document.createElement("i");
      dot.style.background=r.color;
      left.appendChild(dot);
      left.appendChild(document.createTextNode(r.name));
      var right=document.createElement("b");
      right.textContent=r.value;
      if(r.valueColor)right.style.color=r.valueColor;
      item.appendChild(left);
      item.appendChild(right);
      list.appendChild(item);
    });
    tip.hidden=false;
    var rect=tip.getBoundingClientRect();
    var leftPos=clientX+16;
    if(leftPos+rect.width>window.innerWidth-8)leftPos=clientX-rect.width-16;
    leftPos=Math.max(8,Math.min(window.innerWidth-rect.width-8,leftPos));
    var topPos=clientY-rect.height-14;
    if(topPos<8)topPos=Math.min(window.innerHeight-rect.height-8,clientY+16);
    tip.style.left=leftPos+"px";
    tip.style.top=Math.max(8,topPos)+"px";
  }
  function hideTip(){if(tip)tip.hidden=true}

  function indexForYears(y){
    if(y==="all")return 0;
    return Math.max(0,maxIndex-Number(y)*12);
  }

  function createDualAxisChart(cfg){
    var svg=document.getElementById(cfg.svgId);
    if(!svg)return;
    var W=1080,H=400,L=62,R=64,T=26,B=42;
    var PW=W-L-R,PH=H-T-B;
    var minSpan=Math.min(18,maxIndex);
    var viewStart=0,viewEnd=maxIndex;
    var visible={};
    cfg.series.forEach(function(s){visible[s.key]=true});
    var leftMin=-10,leftMax=35,rightMin=500,rightMax=6000;

    var crosshair=svg.querySelector("[data-crosshair]");
    var datesGroup=svg.querySelector("[data-dates]");
    var barsGroup=svg.querySelector("[data-bars]");
    var zeroLine=svg.querySelector("[data-zero-line]");
    var zeroText=svg.querySelector("[data-zero-text]");
    var lyEls=[0,1,2,3,4].map(function(i){return svg.querySelector('[data-ly="'+i+'"]')});
    var ryEls=[0,1,2,3,4].map(function(i){return svg.querySelector('[data-ry="'+i+'"]')});
    var section=svg.closest("section");
    var rangeEl=section?section.querySelector("[data-chart-range]"):null;
    var resetBtn=section?section.querySelector("[data-chart-reset]"):null;
    var rangeBtns=section?section.querySelectorAll("[data-range-years]"):[];
    var toggles=section?section.querySelectorAll("[data-series-toggle]"):[];

    function xFor(i){return L+((i-viewStart)/Math.max(viewEnd-viewStart,1e-9))*PW}
    function yLeft(v){return T+((leftMax-v)/Math.max(leftMax-leftMin,1e-9))*PH}
    function yRight(v){return T+((rightMax-v)/Math.max(rightMax-rightMin,1e-9))*PH}

    function buildPath(arr,i0,i1,yFn){
      var cmds=[];
      for(var i=i0;i<=i1;i++){
        var v=arr[i];
        if(v===null||v===undefined||isNaN(v))continue;
        cmds.push((cmds.length?"L":"M")+xFor(i).toFixed(1)+","+yFn(v).toFixed(1));
      }
      return cmds.join(" ");
    }

    function render(){
      var i0=Math.max(0,Math.floor(viewStart)),i1=Math.min(maxIndex,Math.ceil(viewEnd));
      var lLo=Infinity,lHi=-Infinity,rLo=Infinity,rHi=-Infinity;
      for(var i=i0;i<=i1;i++){
        cfg.series.forEach(function(s){
          if(!visible[s.key])return;
          var v=s.values[i];
          if(v===null||v===undefined||isNaN(v))return;
          if(s.axis==="right"){if(v<rLo)rLo=v;if(v>rHi)rHi=v}
          else{if(v<lLo)lLo=v;if(v>lHi)lHi=v}
        });
      }
      if(!isFinite(lLo)||!isFinite(lHi)){lLo=-10;lHi=30}
      if(!isFinite(rLo)||!isFinite(rHi)){rLo=1000;rHi=5000}
      if(cfg.includeZero){if(lLo>0)lLo=0;if(lHi<0)lHi=0}
      var lPad=Math.max((lHi-lLo)*0.12,2);
      leftMin=lLo-lPad;leftMax=lHi+lPad;
      var rPad=Math.max((rHi-rLo)*0.08,100);
      rightMin=Math.max(0,rLo-rPad);rightMax=rHi+rPad;

      for(var k=0;k<5;k++){
        var f=k/4;
        if(lyEls[k])lyEls[k].textContent=fmt(leftMax-(leftMax-leftMin)*f,1)+"%";
        if(ryEls[k])ryEls[k].textContent=Math.round(rightMax-(rightMax-rightMin)*f).toLocaleString("zh-CN");
      }

      if(zeroLine&&zeroText){
        if(0>=leftMin&&0<=leftMax){
          var y0=yLeft(0).toFixed(1);
          zeroLine.setAttribute("y1",y0);zeroLine.setAttribute("y2",y0);zeroLine.removeAttribute("hidden");
          zeroText.setAttribute("y",String(Number(y0)-4));zeroText.removeAttribute("hidden");
        }else{
          zeroLine.setAttribute("hidden","");zeroText.setAttribute("hidden","");
        }
      }

      if(barsGroup&&cfg.barSeries){
        barsGroup.textContent="";
        if(visible[cfg.barSeries.key]){
          var arr=cfg.barSeries.values;
          var yZero=clamp(yLeft(0),T,H-B);
          var count=Math.max(i1-i0+1,1);
          var bw=clamp(PW/count*0.68,1.2,10);
          for(var b=i0;b<=i1;b++){
            var val=arr[b];
            if(val===null||val===undefined||isNaN(val))continue;
            var cx=xFor(b),yv=clamp(yLeft(val),T,H-B);
            var rect=document.createElementNS(SVG_NS,"rect");
            rect.setAttribute("x",(cx-bw/2).toFixed(1));
            rect.setAttribute("y",Math.min(yZero,yv).toFixed(1));
            rect.setAttribute("width",bw.toFixed(1));
            rect.setAttribute("height",Math.max(Math.abs(yv-yZero),0.8).toFixed(1));
            rect.setAttribute("fill",val>=0?"#ef4444":"#10b981");
            rect.setAttribute("fill-opacity",val>=0?"0.42":"0.38");
            barsGroup.appendChild(rect);
          }
        }
      }

      cfg.series.forEach(function(s){
        var el=svg.querySelector('[data-line="'+s.key+'"]');
        if(!el)return;
        el.setAttribute("d",visible[s.key]?buildPath(s.values,i0,i1,s.axis==="right"?yRight:yLeft):"");
      });

      if(datesGroup){
        datesGroup.textContent="";
        var span=Math.max(i1-i0,1),cnt=Math.min(8,span+1),seen={};
        for(var d=0;d<cnt;d++){
          var idx=Math.round(i0+d*span/Math.max(cnt-1,1));
          if(seen[idx])continue;seen[idx]=true;
          var txt=document.createElementNS(SVG_NS,"text");
          txt.setAttribute("x",xFor(idx).toFixed(1));txt.setAttribute("y",String(H-14));
          txt.setAttribute("text-anchor",d===0?"start":(d===cnt-1?"end":"middle"));
          txt.textContent=months[idx];
          datesGroup.appendChild(txt);
        }
      }

      var isFull=viewStart<=0.5&&viewEnd>=maxIndex-0.5;
      svg.classList.toggle("is-zoomed",!isFull);
      if(resetBtn)resetBtn.hidden=isFull;
      if(rangeEl){
        var ratio=maxIndex/Math.max(viewEnd-viewStart,1);
        rangeEl.textContent=months[i0]+" ~ "+months[i1]+"（"+(i1-i0+1)+"个月"+(!isFull?" · "+ratio.toFixed(1)+"×":"")+"）";
      }
      rangeBtns.forEach(function(btn){
        var y=btn.getAttribute("data-range-years");
        var active=Math.abs(viewStart-indexForYears(y))<=1.5&&viewEnd>=maxIndex-1;
        btn.setAttribute("aria-pressed",String(active));
      });
    }

    function clientToSvgX(cx){var r=svg.getBoundingClientRect();return r.width?((cx-r.left)/r.width)*W:L}
    function updateHover(cx,cy){
      var sx=clientToSvgX(cx);
      if(sx<L||sx>W-R){if(crosshair)crosshair.setAttribute("hidden","");hideTip();return}
      var idx=clamp(Math.round(viewStart+clamp((sx-L)/PW,0,1)*(viewEnd-viewStart)),0,maxIndex);
      if(crosshair){var x=xFor(idx).toFixed(1);crosshair.setAttribute("x1",x);crosshair.setAttribute("x2",x);crosshair.removeAttribute("hidden")}
      var sp=payload.spread[idx];
      var spColor=sp>=0?"#dc2626":"#059669";
      var rows=[
        {name:"M1 同比增速",color:"#2563eb",value:fmt(payload.m1[idx],2)+"%",valueColor:"#2563eb"},
        {name:"M2 同比增速",color:"#f59e0b",value:fmt(payload.m2[idx],2)+"%",valueColor:"#d97706"},
        {name:"M1 − M2 剪刀差",color:spColor,value:fmtSigned(sp,2)+"%",valueColor:spColor},
        {name:"沪深300指数",color:"#dc2626",value:fmt(payload.hs300[idx],2)+" 点"}
      ];
      if(payload.m0[idx]!==null&&payload.m0[idx]!==undefined){
        rows.push({name:"M0 同比增速",color:"#7c3aed",value:fmt(payload.m0[idx],2)+"%"});
      }
      showTip(cfg.title,months[idx],rows,cx,cy);
    }

    svg.addEventListener("wheel",function(e){
      if(!e.ctrlKey)return;
      e.preventDefault();
      var ratio=clamp((clientToSvgX(e.clientX)-L)/PW,0,1);
      var span=viewEnd-viewStart;
      var newSpan=clamp(span*(e.deltaY<0?0.8:1.25),minSpan,maxIndex);
      if(Math.abs(newSpan-span)<1e-6)return;
      var anchor=viewStart+ratio*span;
      viewStart=clamp(anchor-ratio*newSpan,0,maxIndex-newSpan);
      viewEnd=viewStart+newSpan;
      render();updateHover(e.clientX,e.clientY);
    },{passive:false});

    var dragging=false,dragX=0,oS=0,oE=0;
    svg.addEventListener("mousedown",function(e){if(e.button!==0)return;dragging=true;dragX=e.clientX;oS=viewStart;oE=viewEnd;e.preventDefault()});
    svg.addEventListener("mousemove",function(e){if(!dragging)updateHover(e.clientX,e.clientY)});
    svg.addEventListener("mouseleave",function(){if(!dragging){if(crosshair)crosshair.setAttribute("hidden","");hideTip()}});
    window.addEventListener("mousemove",function(e){
      if(!dragging)return;
      var r=svg.getBoundingClientRect();
      if(!r.width)return;
      var dx=(e.clientX-dragX)/(r.width*(PW/W));
      var span=oE-oS;
      viewStart=clamp(oS-dx*span,0,maxIndex-span);
      viewEnd=viewStart+span;
      render();
    });
    window.addEventListener("mouseup",function(){dragging=false});
    svg.addEventListener("dblclick",function(){viewStart=0;viewEnd=maxIndex;render()});
    if(resetBtn)resetBtn.addEventListener("click",function(){viewStart=0;viewEnd=maxIndex;render()});
    rangeBtns.forEach(function(btn){
      btn.addEventListener("click",function(){
        viewStart=indexForYears(btn.getAttribute("data-range-years"));
        viewEnd=maxIndex;
        render();
      });
    });
    toggles.forEach(function(btn){
      btn.addEventListener("click",function(){
        var k=btn.getAttribute("data-series-toggle");
        visible[k]=!visible[k];
        btn.setAttribute("aria-pressed",String(visible[k]));
        render();
      });
    });
    render();
  }

  createDualAxisChart({
    svgId:"mm-main-svg",
    title:"M1 / M2 同比增速、剪刀差 vs 沪深300指数",
    includeZero:true,
    barSeries:{key:"spread",values:payload.spread},
    series:[
      {key:"spread",axis:"left",values:payload.spread},
      {key:"m1",axis:"left",values:payload.m1},
      {key:"m2",axis:"left",values:payload.m2},
      {key:"hs300",axis:"right",values:payload.hs300}
    ]
  });

  var csvBtn=document.getElementById("mm-download-csv");
  if(csvBtn){
    csvBtn.addEventListener("click",function(){
      var lines=["month,m1_yoy,m2_yoy,m1_m2_spread,m0_yoy,hs300_close"];
      for(var i=0;i<total;i++){
        lines.push([
          months[i],
          payload.m1[i]===null?"":payload.m1[i],
          payload.m2[i]===null?"":payload.m2[i],
          payload.spread[i]===null?"":payload.spread[i],
          payload.m0[i]===null?"":payload.m0[i],
          payload.hs300[i]===null?"":payload.hs300[i]
        ].join(","));
      }
      var blob=new Blob(["\ufeff"+lines.join("\n")],{type:"text/csv;charset=utf-8;"});
      var url=URL.createObjectURL(blob);
      var a=document.createElement("a");
      a.href=url;a.download="china-m1-m2-hs300-history.csv";a.click();
      setTimeout(function(){URL.revokeObjectURL(url)},1000);
    });
  }
})();
</script>"""


def render_m1_m2_page(
    frame: pd.DataFrame,
    meta: dict,
    output_html: Path = DEFAULT_OUTPUT_HTML,
) -> None:
    """渲染独立单文件 M1/M2 同比增速、剪刀差与沪深300指数页面。"""
    sp_lbl, sp_clr, sp_bg = spread_zone(meta["spread"])

    recent_rows = []
    for _, row in frame.tail(18).iloc[::-1].iterrows():
        sp_val = float(row["m1_m2_spread"])
        lbl, clr, bg = spread_zone(sp_val)
        m0_txt = f"{row['m0_yoy']:.2f}%" if pd.notna(row["m0_yoy"]) else "--"
        m1_bal = f"{row['m1_yi'] / 1e4:.2f} 万亿" if pd.notna(row["m1_yi"]) else "--"
        m2_bal = f"{row['m2_yi'] / 1e4:.2f} 万亿" if pd.notna(row["m2_yi"]) else "--"
        hs300_txt = f"{row['hs300_close']:,.2f}" if pd.notna(row["hs300_close"]) else "--"
        recent_rows.append(
            f'<tr>'
            f'<td>{row["month"]}</td>'
            f'<td class="num"><strong style="color:#2563eb">{row["m1_yoy"]:.2f}%</strong></td>'
            f'<td class="num"><strong style="color:#d97706">{row["m2_yoy"]:.2f}%</strong></td>'
            f'<td class="num"><strong style="color:{clr}">{sp_val:+.2f}%</strong></td>'
            f'<td><span class="mm-badge" style="color:{clr};background:{bg}">{lbl}</span></td>'
            f'<td class="num">{m0_txt}</td>'
            f'<td class="num">{m1_bal}</td>'
            f'<td class="num">{m2_bal}</td>'
            f'<td class="num">{hs300_txt}</td>'
            f'</tr>'
        )

    payload_json = json.dumps(
        {
            "months": frame["month"].astype(str).tolist(),
            "m1": [round(float(v), 2) if pd.notna(v) else None for v in frame["m1_yoy"]],
            "m2": [round(float(v), 2) if pd.notna(v) else None for v in frame["m2_yoy"]],
            "spread": [round(float(v), 2) if pd.notna(v) else None for v in frame["m1_m2_spread"]],
            "m0": [round(float(v), 2) if pd.notna(v) else None for v in frame["m0_yoy"]],
            "hs300": [round(float(v), 2) if pd.notna(v) else None for v in frame["hs300_close"]],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )

    m0_kpi = f'{meta["m0_yoy"]:.2f}%' if meta["m0_yoy"] is not None else "--"
    m0_sub = f'M0 余额 {meta["m0_wan_yi"]:.2f}万亿' if meta["m0_wan_yi"] is not None else "流通中现金"
    m1_sub = f'较上月 {meta["m1_delta"]:+.2f}pct' + (f' · 余额 {meta["m1_wan_yi"]:.2f}万亿' if meta["m1_wan_yi"] else "")
    m2_sub = f'较上月 {meta["m2_delta"]:+.2f}pct' + (f' · 余额 {meta["m2_wan_yi"]:.2f}万亿' if meta["m2_wan_yi"] else "")
    hs300_sub = f'沪深300 {meta["hs300_close"]:,.2f}' if meta["hs300_close"] is not None else ""

    doc = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>M1/M2 货币供应、剪刀差与沪深300指数</title>
<link rel="stylesheet" href="/assets/market-site.css">
<style>
body{{margin:0;background:#f6f8fb;color:#182b49;font:14px -apple-system,BlinkMacSystemFont,"Microsoft YaHei",sans-serif}}
main{{max-width:1180px;margin:auto;padding:24px 20px 56px}}
h1{{margin:0;font-size:26px}}h2{{font-size:17px;margin:0}}h3{{font-size:15px;margin:14px 0 6px;color:#182b49}}
.sub,small{{color:#68778d}}
.mm-top-bar{{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}}
.mm-back-link{{color:#2869b2;text-decoration:none;font-weight:600;font-size:13px;white-space:nowrap}}
.mm-back-link:hover{{text-decoration:underline}}
.mm-kpis{{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;margin:16px 0}}
.mm-card,section{{background:#fff;border:1px solid #e6edf5;border-radius:12px;padding:18px;box-sizing:border-box}}
section{{margin-top:16px}}
.mm-card .val{{font-size:25px;font-weight:750;margin:6px 0;font-variant-numeric:tabular-nums}}
.mm-badge{{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:700}}
.mm-section-head{{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}}
.mm-toolbar{{display:flex;align-items:center;gap:8px;flex-wrap:wrap}}
.mm-btn-group{{display:inline-flex;border:1px solid #d9e3f0;border-radius:8px;overflow:hidden;background:#f8fafd}}
.mm-btn-group button{{appearance:none;border:0;background:transparent;padding:5px 10px;font:inherit;font-size:12px;color:#475569;cursor:pointer;font-weight:600}}
.mm-btn-group button[aria-pressed="true"]{{background:#1d4ed8;color:#fff}}
.mm-btn-group button:hover:not([aria-pressed="true"]){{background:#eaf0f8}}
.mm-chip{{appearance:none;border:1px solid #d9e3f0;border-radius:999px;padding:4px 10px;background:#fff;font:inherit;font-size:12px;color:#334155;cursor:pointer;display:inline-flex;align-items:center;gap:6px}}
.mm-chip i{{width:9px;height:9px;border-radius:50%;display:inline-block}}
.mm-chip[aria-pressed="false"]{{opacity:.45;text-decoration:line-through}}
.mm-action-btn{{appearance:none;border:1px solid #cdd9f0;border-radius:7px;padding:5px 11px;background:#f5f8ff;color:#1d4ed8;font:inherit;font-size:12px;font-weight:600;cursor:pointer}}
.mm-action-btn:hover{{background:#e8f0fe}}
.mm-range-text{{font-size:12px;color:#52637c;font-variant-numeric:tabular-nums}}
.mm-svg{{width:100%;height:auto;display:block;user-select:none;cursor:crosshair}}
.mm-svg.is-zoomed{{cursor:grab}}
.mm-svg text{{font-size:11px;fill:#64748b;font-variant-numeric:tabular-nums}}
.mm-axis{{stroke:#e8eef5;stroke-width:1}}
.mm-zero-line{{stroke:#475569;stroke-width:1.2;stroke-dasharray:4 4;opacity:.75}}
.mm-zero-text{{font-size:11px;font-weight:700;fill:#475569}}
.mm-line{{fill:none;stroke-width:2.1;stroke-linejoin:round;stroke-linecap:round}}
.mm-crosshair{{stroke:#94a3b8;stroke-width:1;stroke-dasharray:3 3;pointer-events:none}}
.mm-note{{margin:10px 0 0;font-size:12px;color:#5b6b82;line-height:1.65}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{padding:9px 10px;border-bottom:1px solid #edf2f7;text-align:left;font-variant-numeric:tabular-nums}}
th{{background:#f8fafd;color:#475569;font-weight:700}}
.num{{text-align:right}}
.mm-info-grid{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:12px 0}}
.mm-info-box{{background:#f8fafd;border:1px solid #e6edf5;border-radius:10px;padding:14px}}
.mm-info-box b{{display:block;font-size:14px;margin-bottom:6px;color:#1d4ed8}}
.mm-info-box p{{margin:0;font-size:13px;line-height:1.65;color:#334155}}
.mm-list{{margin:8px 0 0;padding-left:20px;line-height:1.78;color:#334155;font-size:13.5px}}
.mm-list li{{margin-bottom:8px}}
.mm-callout{{background:#fff7ed;border:1px solid #fed7aa;border-radius:9px;padding:12px 14px;margin:12px 0;font-size:13px;line-height:1.68;color:#7c2d12}}
.mm-popover{{position:fixed;z-index:999;min-width:228px;background:rgba(15,23,42,.95);color:#f8fafc;border-radius:10px;padding:10px 12px;box-shadow:0 12px 28px rgba(15,23,42,.26);pointer-events:none;font-size:12px}}
.mm-popover-head{{display:flex;justify-content:space-between;gap:12px;padding-bottom:6px;margin-bottom:6px;border-bottom:1px solid rgba(255,255,255,.14)}}
.mm-popover-head small{{color:#cbd5e1}}
.mm-tip-row{{display:flex;justify-content:space-between;align-items:center;gap:12px;margin:4px 0}}
.mm-tip-row span{{display:inline-flex;align-items:center;gap:6px;color:#e2e8f0}}
.mm-tip-row i{{width:8px;height:8px;border-radius:50%;display:inline-block}}
.mm-tip-row b{{font-variant-numeric:tabular-nums}}
@media(max-width:960px){{.mm-kpis{{grid-template-columns:repeat(2,minmax(0,1fr))}}.mm-info-grid{{grid-template-columns:1fr}}}}
</style>
<body>
<!-- SITE_NAVIGATION -->
<main>
<div class="mm-top-bar">
  <div>
    <h1>M1 / M2 货币供应同比增速、剪刀差与沪深300指数</h1>
    <p><a href="/value-research/#credit">查看信用如何传到行业订单和公司现金流</a></p>
    <div class="sub">统计跨度 {meta["first_month"]} ~ {meta["latest_month"]}（共 {meta["total_months"]} 个月 · 约 {meta["years_span"]} 年） · 更新时间 {meta["updated_at"]}</div>
  </div>
  <a class="mm-back-link" href="/">← 返回市场仪表盘</a>
</div>

<div class="mm-kpis">
  <div class="mm-card"><small>最新统计期</small><div class="val" style="font-size:22px">{meta["latest_month"]}</div><small>{hs300_sub}</small></div>
  <div class="mm-card"><small>M1 同比增速（狭义货币）</small><div class="val" style="color:#2563eb">{meta["m1_yoy"]:.2f}%</div><small>{m1_sub}</small></div>
  <div class="mm-card"><small>M2 同比增速（广义货币）</small><div class="val" style="color:#d97706">{meta["m2_yoy"]:.2f}%</div><small>{m2_sub}</small></div>
  <div class="mm-card"><small>M1 − M2 增速剪刀差</small><div class="val" style="color:{sp_clr}">{meta["spread"]:+.2f}%</div><span class="mm-badge" style="color:{sp_clr};background:{sp_bg}">{sp_lbl}</span> <small>历史分位 {meta["spread_pct_all"]:.1f}%</small></div>
  <div class="mm-card"><small>M0 同比增速（流通现金）</small><div class="val" style="color:#7c3aed">{m0_kpi}</div><small>{m0_sub}</small></div>
</div>

<section>
  <div class="mm-section-head">
    <h2>一、M1 / M2 同比增速、剪刀差与沪深300指数月度走势图</h2>
    <div class="mm-toolbar">
      <div class="mm-btn-group" role="group" aria-label="时间区间">
        <button type="button" data-range-years="all" aria-pressed="true">全部({meta["first_month"][:4]}+)</button>
        <button type="button" data-range-years="20" aria-pressed="false">近20年</button>
        <button type="button" data-range-years="10" aria-pressed="false">近10年</button>
        <button type="button" data-range-years="5" aria-pressed="false">近5年</button>
      </div>
      <span class="mm-range-text" data-chart-range></span>
      <button type="button" class="mm-action-btn" data-chart-reset hidden>重置视图</button>
      <button type="button" class="mm-action-btn" id="mm-download-csv">导出 CSV</button>
    </div>
  </div>
  <div class="mm-toolbar" style="margin-bottom:8px">
    <button type="button" class="mm-chip" data-series-toggle="m1" aria-pressed="true"><i style="background:#2563eb"></i>M1 同比增速（左轴，最新 {meta["m1_yoy"]:.2f}%）</button>
    <button type="button" class="mm-chip" data-series-toggle="m2" aria-pressed="true"><i style="background:#f59e0b"></i>M2 同比增速（左轴，最新 {meta["m2_yoy"]:.2f}%）</button>
    <button type="button" class="mm-chip" data-series-toggle="spread" aria-pressed="true"><i style="background:#ef4444"></i>M1 − M2 剪刀差柱（左轴，红正 / 绿负）</button>
    <button type="button" class="mm-chip" data-series-toggle="hs300" aria-pressed="true"><i style="background:#dc2626"></i>沪深300指数（右轴）</button>
  </div>
  <svg id="mm-main-svg" class="mm-svg" viewBox="0 0 1080 400">
    <line class="mm-axis" x1="62" y1="26" x2="1016" y2="26"/><line class="mm-axis" x1="62" y1="109" x2="1016" y2="109"/><line class="mm-axis" x1="62" y1="192" x2="1016" y2="192"/><line class="mm-axis" x1="62" y1="275" x2="1016" y2="275"/><line class="mm-axis" x1="62" y1="358" x2="1016" y2="358"/>
    <text x="54" y="30" text-anchor="end" data-ly="0"></text><text x="54" y="113" text-anchor="end" data-ly="1"></text><text x="54" y="196" text-anchor="end" data-ly="2"></text><text x="54" y="279" text-anchor="end" data-ly="3"></text><text x="54" y="362" text-anchor="end" data-ly="4"></text>
    <text x="1024" y="30" data-ry="0"></text><text x="1024" y="113" data-ry="1"></text><text x="1024" y="196" data-ry="2"></text><text x="1024" y="279" data-ry="3"></text><text x="1024" y="362" data-ry="4"></text>
    <g data-bars></g>
    <line class="mm-zero-line" data-zero-line x1="62" x2="1016" hidden/><text class="mm-zero-text" data-zero-text x="68" hidden>0%</text>
    <path class="mm-line" data-line="hs300" stroke="#dc2626" opacity=".86"/>
    <path class="mm-line" data-line="m2" stroke="#f59e0b"/>
    <path class="mm-line" data-line="m1" stroke="#2563eb"/>
    <line class="mm-crosshair" data-crosshair x1="0" y1="26" x2="0" y2="358" hidden/>
    <g data-dates></g>
  </svg>
  <p class="mm-note">左轴：M1 / M2 同比增速（%）与 M1 − M2 剪刀差柱状图（红柱为正剪刀差/资金活化，绿柱为负剪刀差/资金定期化；历史最高 {meta["max_spread"]:+.2f}% @ {meta["max_spread_month"]}，最低 {meta["min_spread"]:+.2f}% @ {meta["min_spread_month"]}）· 右轴：沪深300月末收盘点位。支持 <b>Ctrl + 滚轮缩放</b>、<b>左键拖动平移</b>、<b>双击重置</b> 与 <b>鼠标悬停实时查值</b>。</p>
</section>

<section>
  <div class="mm-section-head"><h2>二、最近 18 期货币供应量与沪深300明细</h2><small>按时间倒序排列</small></div>
  <table>
    <thead><tr><th>统计期</th><th class="num">M1同比</th><th class="num">M2同比</th><th class="num">M1−M2剪刀差</th><th>流动性状态</th><th class="num">M0同比</th><th class="num">M1余额</th><th class="num">M2余额</th><th class="num">沪深300</th></tr></thead>
    <tbody>{''.join(recent_rows)}</tbody>
  </table>
</section>

<section>
  <h2>三、数据说明：M0 / M1 / M2 含义、经济表现及对股市与房地产的反应</h2>

  <h3>1. M0、M1、M2 的定义与流动性层次</h3>
  <div class="mm-info-grid">
    <div class="mm-info-box">
      <b>M0：流通中现金（流动性最强）</b>
      <p>银行体系以外各个单位的库存现金和居民手持现金之和。反映最直接的日常现金支付与节假日取现需求（如春节前常出现季节性飙升），体量最小。</p>
    </div>
    <div class="mm-info-box">
      <b>M1：狭义货币（现实购买力与交易活钱）</b>
      <p><b>旧口径（2024年底前）</b>：<code>M0 + 企业活期存款</code>。<br><b>新口径（2025年1月起央行修订）</b>：<code>M0 + 单位活期存款 + 个人活期存款 + 非银行支付机构客户备付金（如微信/支付宝余额）</code>。反映经济中随时准备用于消费、投资或采购的「活钱」。</p>
    </div>
    <div class="mm-info-box">
      <b>M2：广义货币（社会总流动性池子）</b>
      <p><code>M1 + 居民储蓄定期存款 + 企业定期存款 + 证券公司客户保证金 + 其他存款</code>。既反映现实购买力，也反映潜在购买力（准货币），衡量央行与银行体系创造的广义信用总量。</p>
    </div>
  </div>

  <div class="mm-callout">
    <strong>口径变更重要提示：</strong>中国人民银行自 <strong>2025 年 1 月统计数据</strong>起启用修订后的 M1 统计口径（纳入个人活期存款及非银支付机构客户备付金），并对 2024 年同期可比数据进行了追溯调整。新口径下 M1 波动较旧口径更平滑，纵向跨 2024–2025 年对比时需注意这一结构性变化。
  </div>

  <h3>2. 如何看懂 M1、M2 与 M1−M2 剪刀差体现的经济表现？</h3>
  <ul class="mm-list">
    <li><strong>M1 增速上升 &amp; M1−M2 剪刀差走阔/转正（资金活化、经济扩张）：</strong>意味着企业和居民不再满足于把钱趴在定期存款里，而是将定期转为活期准备采购原材料、扩大再生产、买房或消费，说明<strong>微观主体信心恢复、信用需求回暖</strong>，经济往往处于复苏或过热阶段（例如 2006–2007、2009、2015–2016、2020 下半年）。</li>
    <li><strong>M2 增速高但 M1 增速低、剪刀差深度倒挂（宽货币未传导至实体）：</strong>央行虽然释放了流动性，但企业缺乏扩产意愿、居民预防性储蓄增加，资金大量沉淀在定期存款里形成「存款定期化」甚至金融体系空转，体现<strong>有效需求不足、经济偏冷或通缩压力</strong>。</li>
    <li><strong>M1 增速高位回落 &amp; 剪刀差从高位收窄（周期见顶信号）：</strong>往往伴随货币政策边际收紧、地产销售降温或企业补库接近尾声，提示经济增速可能从高点回落。</li>
    <li><strong>M1 与 M2 同步低位筑底后，M1 率先拐头向上：</strong>这是宏观研究中最受关注的<strong>底部左侧信号</strong>之一，通常意味着政策刺激开始向实体活钱传导。</li>
  </ul>

  <h3>3. 对股市（沪深300指数）的典型反应</h3>
  <ul class="mm-list">
    <li><strong>历史上「M1 定买卖」与剪刀差领先效应：</strong>在过去 20 多年的 A 股周期中，<strong>M1 同比增速与 M1−M2 剪刀差的底部拐点，往往同步或领先沪深300指数 1–6 个月</strong>。当剪刀差从深度负值（如 -6% 以下）企稳回升并向 0 轴靠拢时，股市通常迎来估值修复或牛市起点（典型如 2005 底–2006、2008 底–2009、2014–2015、2019–2020）。</li>
    <li><strong>正剪刀差高位常对应行情中后期：</strong>当 M1 增速大幅超越 M2（剪刀差突破 +5% 甚至 +10%）并开始拐头向下时，往往意味着实体经济过热引发政策收紧预期，股市容易在剪刀差见顶前后构筑阶段性大顶（如 2007 年末、2010 年初、2016–2017 年周期高点）。</li>
    <li><strong>使用边界：</strong>货币指标决定的是<strong>大级别流动性环境与估值水位</strong>，并非短线择时工具；在结构性行情（如 2023–2024 年高股息/科技分化）中，还需结合风险溢价（股债利差）、全市场估值与盈利周期综合研判。</li>
  </ul>

  <h3>4. 对房地产市场的典型反应</h3>
  <ul class="mm-list">
    <li><strong>旧口径下的强共振机制：</strong>在 2024 年前的旧口径中，居民动用定期存款（属 M2 不属 M1）并叠加按揭贷款买房，资金流入开发商账户变为<strong>企业活期存款（属 M1）</strong>，因此商品房销售放量会直接推高 M1 增速与 M1−M2 剪刀差；反过来，M1 持续低迷也直接映射出地产销售低迷、居民加杠杆意愿弱。</li>
    <li><strong>领先/同步房价与地产周期：</strong>过去 20 年中国几轮典型地产景气周期（2009、2012–2013、2015–2016、2020–2021）几乎全部伴随 M1 增速与剪刀差的大幅抬升；而当剪刀差连续转负且持续扩大时，百城房价与地产投资通常承受明显下行压力。</li>
    <li><strong>新口径后的观察要点：</strong>2025 年 M1 纳入个人活期存款后，居民活期买房不再产生「非 M1 → M1」的纯会计跃升，M1 与地产销售的机械弹性会有所下降，分析房地产景气度时建议同步交叉观察<strong>居民中长期贷款增量、社融增速及二手房成交量</strong>。</li>
  </ul>

  <p class="mm-note"><strong>数据来源：</strong>2008 年 1 月至今的 M0 / M1 / M2 余额与同比增速来自东方财富宏观数据中心（<code>RPT_ECONOMY_CURRENCY_SUPPLY</code>，源自中国人民银行与国家统计局）；1999 年 12 月至 2007 年 12 月历史 M1 / M2 同比增速回溯自公开宏观数据库（value500）；沪深300指数月度收盘点位来自腾讯财经（<code>sh000300</code>）与中证指数官方数据。本页面仅作宏观数据可视化研究，不构成任何投资建议。</p>
</section>

<div id="mm-popover" class="mm-popover" hidden>
  <div class="mm-popover-head"><strong data-tip-title></strong><small data-tip-date></small></div>
  <div data-tip-rows></div>
</div>
<script type="application/json" id="mm-data">{payload_json}</script>
{M1_M2_SCRIPT}
</main></body></html>'''

    tmp = output_html.with_name(f".{output_html.name}.tmp")
    tmp.write_text(doc, encoding="utf-8")
    tmp.replace(output_html)


def build_m1_m2(
    em_cache: Path = DEFAULT_EM_CACHE,
    early_cache: Path = DEFAULT_EARLY_CACHE,
    hs300_cache: Path = DEFAULT_HS300_CACHE,
    output_csv: Path = DEFAULT_HISTORY_CSV,
    output_html: Path = DEFAULT_OUTPUT_HTML,
    force: bool = False,
) -> dict:
    """执行完整采集、合并计算、CSV 导出与 HTML 渲染，返回最新快照元数据。"""
    em_df, early_df, hs300_df = load_or_update_data(em_cache, early_cache, hs300_cache, force=force)
    frame, meta = calculate_m1_m2_history(em_df, early_df, hs300_df)
    save_history_csv(frame, output_csv)
    render_m1_m2_page(frame, meta, output_html)
    return meta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成 M1/M2 同比增速、剪刀差与沪深300指数页面")
    parser.add_argument("--force", action="store_true", help="强制重新拉取数据缓存")
    parser.add_argument("--output-html", default=str(DEFAULT_OUTPUT_HTML))
    parser.add_argument("--output-csv", default=str(DEFAULT_HISTORY_CSV))
    args = parser.parse_args()
    snap = build_m1_m2(
        output_csv=Path(args.output_csv),
        output_html=Path(args.output_html),
        force=args.force,
    )
    print(
        f"m1-m2 written: {args.output_html}; csv={args.output_csv}; "
        f"months={snap['total_months']} ({snap['first_month']}~{snap['latest_month']}); "
        f"M1={snap['m1_yoy']:.2f}%, M2={snap['m2_yoy']:.2f}%, spread={snap['spread']:+.2f}%"
    )
