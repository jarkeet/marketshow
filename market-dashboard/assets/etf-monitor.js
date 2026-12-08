"use strict";

const el = id => document.getElementById(id);
const daySelect = el("etf-day");
const historyDate = el("etf-history-date");
const replaySelect = el("etf-replay");
const filter = el("etf-filter");
const search = el("etf-search");
const sort = el("etf-sort");
const canvas = el("etf-chart");
const replayCursor = el("etf-chart-cursor");
const replayTooltip = el("etf-chart-tooltip");
const roleNames = {main:"主预警", history:"历史持仓观察", theme:"央企主题"};
const assessmentVersion = 8;
const format = new Intl.NumberFormat("zh-CN", {maximumFractionDigits:2});
const number = value => Number.isFinite(value) ? format.format(value) : "—";
const amount = value => Number.isFinite(value)
  ? value >= 1e8 ? number(value / 1e8) + " 亿" : number(value / 1e4) + " 万"
  : "—";
const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => (
  {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]
));
const hhmm = minute => String(Math.floor(minute / 60)).padStart(2,"0") + ":" + String(minute % 60).padStart(2,"0");
const minutes = value => Number(value.slice(0, 2)) * 60 + Number(value.slice(3, 5));
const plotMinute = label => {
  const minute = minutes(label);
  return minute - 570 - (minute > 690 ? 90 : 0);
};
const historyPending = data => ["queued", "loading"].includes(data?.historyDownload?.status);

let dashboard;
let replay;
let replayFocus = null;
let replayPlot = null;
let replayPointer = null;
let dashboardRequest = 0;
let replayRequest = 0;

async function getJSON(url, params = {}) {
  const query = new URLSearchParams(params).toString();
  const response = await fetch(url + (query ? "?" + query : ""), {cache:"no-store"});
  if (!response.ok) throw new Error("行情读取失败");
  return response.json();
}

function status(data) {
  const target = el("etf-status");
  const collector = data.collector;
  const recent = collector && Date.now() - Date.parse(collector.stamp) < 95000;
  const phase = recent ? collector.phase : "waiting";
  const label = daySelect.value ? "历史回放" : {
    live:"盘中采集", auction:"收盘集合竞价", closed:data.assessment?.quoteBasis === "morning_close" ? "午间休市"
      : data.window === "15:00" ? "已收盘" : "非连续竞价时段",
    waiting:"等待有效行情"
  }[phase] || "等待有效行情";
  const download = data.historyDownload;
  const historyStatus = {
    queued: "等待补齐历史行情",
    loading: "正在补齐" + (download?.through ? "截至 " + download.through + " 的" : "") + "历史行情 "
      + number(download?.done) + "/" + number(download?.total) + " 只 ETF",
    ready: "历史行情已补齐并缓存",
    incomplete: "远程可用历史样本仍不足，已保存取得的数据",
    unavailable: data.window ? "已显示本地行情，历史样本补齐失败，5 分钟后可重试"
      : "历史行情下载失败，5 分钟后可重试",
    no_session: "所选日期暂无交易行情",
  }[download?.status];
  const parts = [
    "<strong>" + label + "</strong>",
    data.day && "<span>行情日 " + esc(data.day) + "</span>",
    data.window && "<span>分钟数据至 " + esc(data.window) + "</span>",
    recent && !daySelect.value && phase === "live"
      && "<span>新鲜行情 " + number(collector.count) + "/" + data.funds.length + "</span>",
    historyStatus && "<span>" + esc(historyStatus) + "</span>",
  ];
  target.dataset.state = daySelect.value ? "history" : phase;
  target.innerHTML = parts.filter(Boolean).join("");
}

function signed(value, formatValue) {
  return Number.isFinite(value) ? (value > 0 ? "+" : value < 0 ? "−" : "") + formatValue(Math.abs(value)) : "—";
}

function signClass(value) {
  return value > 0 ? "etf-up" : value < 0 ? "etf-down" : "";
}

function turnoverSpark(points) {
  if (!points?.length) return "—";
  const max = Math.max(1, ...points.map(([,value]) => value ?? 0));
  const bars = points.map(([day,value]) =>
    `<i title="${esc(day)} · ${value == null ? "缺少可比区间" : amount(value) + "元"}" style="--height:${value == null ? 4 : Math.max(4, value / max * 100)}%" ${value == null ? "data-gap" : ""}></i>`).join("");
  return `<div class="etf-spark" role="img" aria-label="最近历史交易日固定时段成交额">${bars}</div>`;
}

function renderTable() {
  if (!dashboard) return;
  const query = search.value.trim().toLowerCase();
  const orders = {
    multiple: f => f.dayTurnover?.multiple,
    buy: f => f.direction?.net_buy_estimate,
    sell: f => f.direction?.net_buy_estimate == null ? null : -f.direction.net_buy_estimate,
    turnover: f => f.quote?.amount ?? f.close?.amount ?? f.direction?.amount,
  };
  const key = orders[sort.value];
  const funds = dashboard.funds.filter(fund => (!filter.value || filter.value === fund.role)
    && (!query || `${fund.code} ${fund.index} ${fund.provider}`.toLowerCase().includes(query)))
    .sort((a,b) => (key(b) ?? -Infinity) - (key(a) ?? -Infinity));
  el("etf-funds").innerHTML = funds.length ? funds.map(fund => {
    const metric = fund.metrics;
    const day = fund.dayTurnover;
    const price = fund.quote?.price ?? fund.close?.price ?? fund.bar?.price;
    const change = fund.quote?.change;
    const last = fund.quote?.stamp?.slice(11,19) ?? (fund.close ? "15:00" : fund.bar ? hhmm(fund.bar.minute) : "");
    const net = fund.direction?.net_buy_estimate;
    const share = fund.share;
    const evidence = fund.evidence;
    const turnover = fund.quote?.amount ?? fund.close?.amount ?? fund.direction?.amount;
    const size = share && Number.isFinite(price) ? share.shares * price : null;
    return `<tr data-selected="${fund.code === replaySelect.value}">
      <td class="etf-identity"><button type="button" data-code="${fund.code}">${esc(fund.index)} · ${esc(fund.provider)}</button><small>${fund.code} · ${roleNames[fund.role]}</small></td>
      <td data-label="价格 / 涨跌">${Number.isFinite(price) ? price.toFixed(3) : "—"} <span class="${signClass(change)}">${signed(change,v=>number(v)+"%")}</span>${last ? `<small>${esc(last)}</small>` : ""}</td>
      <td data-label="当日成交额">${amount(turnover)}</td>
      <td data-label="同期倍数"><strong class="${day?.multiple >= 1.5 ? "etf-up" : ""}">${day?.multiple == null ? "—" : number(day.multiple) + "×"}</strong>${day?.comparableThrough ? `<small>${esc(day.comparableThrough)} · ${day.baselineDays} 日基线</small>` : ""}</td>
      <td data-label="主动净买卖估算" class="${signClass(net)}">${signed(net,amount)}</td>
      <td data-label="近 5 分钟">${amount(metric?.amount)}${metric?.multiple == null ? "" : ` <small>${multiple(metric.multiple)} · ${esc(metric.clock)}</small>`}</td>
      <td data-label="官方份额 / 变化">${share ? `${number(share.shares/1e8)} 亿份 <span class="${share.unusual ? "" : signClass(share.change)}">${share.unusual ? "待核对" : signed(share.change,v=>number(v/1e8)+" 亿")}</span><small>${esc(share.day)} · ${share.source==="SSE"?"上交所":"深交所"}${share.previousDay ? " · 较 " + esc(share.previousDay.slice(5)) : " · 相邻披露缺口"}</small>` : "—"}</td>
      <td data-label="参考规模">${amount(size)}</td>
      <td data-label="近 30 日固定时段成交">${turnoverSpark(fund.recentTurnover)}</td>
      <td data-label="公开持仓">${evidence ? `<a href="${esc(evidence.url)}" target="_blank" rel="noopener">${esc(evidence.holder)}</a><small>${evidence.shares ? number(evidence.shares/1e8)+" 亿份 · " : ""}${esc(evidence.day)}</small>` : "—"}</td>
    </tr>`;
  }).join("") : '<tr><td colspan="10" class="etf-no-matches">没有符合条件的 ETF</td></tr>';
}

function renderEvents() {
  const events = dashboard.events;
  const ready = dashboard.funds.some(f => f.role === "main" && f.metrics?.baselineDays >= 30);
  const clearEvents = (dashboard.assessment?.intervention?.events ?? []).slice().sort((a, b) => b.end - a.end).map(event => {
    const tail = event.basis === "tail_spike";
    const start = hhmm(event.start), end = hhmm(event.end);
    return `<button type="button" class="etf-event" data-alert="clear" data-code="${esc(event.code)}" data-start="${start}" data-end="${end}">
      <strong>${start}–${end} · ${tail ? "尾盘单只放量" : "主池跨指数持续放量"}</strong><span class="etf-tag" data-alert="clear">动作明显</span>
      <p>${tail ? esc(event.code) + " · " : ""}${money(event.amount)} · ${tail ? "" : "窗口最高 "}${multiple(event.multiple)}</p>
    </button>`;
  });
  const highlights = (dashboard.assessment?.bursts ?? []).map(burst =>
    `<button type="button" class="etf-event" data-code="${esc(burst.codes[0])}" data-start="${hhmm(burst.end - 5)}" data-end="${hhmm(burst.end)}">
      <strong>${burstWindow(burst.end)} · 主池放量</strong>
      <p>${burst.codes.length} 只 ETF · ${burst.groups} 个指数 · ${money(burst.amount)} · ${multiple(burst.multiple)}</p>
    </button>`);
  const groupEvents = events.map(event => {
    const fund = dashboard.funds.find(item => item.group === event.group);
    const codes = event.codes.map(esc).join("、");
    return `<button type="button" class="etf-event" data-code="${esc(event.codes[0])}" data-start="${hhmm(minutes(event.peak) - 5)}" data-end="${esc(event.peak)}">
      <strong>${esc(event.first === event.last ? event.first : event.first + "–" + event.last)} · ${esc(fund?.index || event.group)}</strong><span class="etf-tag" data-alert="${esc(event.kind)}">${event.kind === "group" ? "组级放量" : "单品放量"}</span>
      <p>${codes} · ${amount(event.amount)}元 · P${number(event.percentile)}</p>
      <p>峰值窗口 ${burstWindow(minutes(event.peak))} · 买方待核验</p>
    </button>`;
  });
  el("etf-events").innerHTML = [...clearEvents, ...highlights, ...groupEvents].join("")
    || `<p class="etf-empty">${ready ? "所选交易日暂无放量事件。" : "正在积累可用基线，样本就绪后显示放量事件。"}</p>`;
}

const verdicts = {
  strong_buy: ["强烈买入迹象", "buy"],
  buy: ["存在买入迹象", "buy"],
  sell: ["存在卖出迹象", "sell"],
  unclear: ["买卖方向待确认", "neutral"],
  unknown: ["看不清", "neutral"],
};

const multiple = value => Number.isFinite(value) ? number(value) + "×" : "—";
const money = value => Number.isFinite(value) ? amount(value) + "元" : "—";
const burstWindow = end => hhmm(end - 5) + "–" + hhmm(end);

function assessmentHeading(result) {
  const [direction, tone] = verdicts[result.action.kind] ?? verdicts.unknown;
  const activity = {clear:"动作明显", slight:"略有动作", none:"无动作", uncertain:"看不清"}[result.intervention.level];
  const suffix = result.intervention.level === "none" && result.action.kind === "unclear" ? "" : " · " + direction;
  return [activity + suffix, tone];
}

function interventionDescription(signal) {
  if (signal.basis === "tail_spike") return "尾盘 " + burstWindow(signal.end) + "，" + signal.code
    + " 成交 " + money(signal.amount) + "，为历史同期中位数的 " + number(signal.multiple) + " 倍，多出 " + money(signal.excess) + "。";
  if (signal.basis === "synchronized") return "主池跨指数同步放量，最长连续 " + signal.minutes + " 分钟。";
  if (signal.basis === "quiet_flow") return "主池出现持续的偏卖活动。";
  if (signal.basis === "volume_only") return "主池出现放量，跨指数联动和尾盘单只 ETF 异动证据不足。";
  return "已覆盖时段内未触发动作提醒。";
}

function tailDescription(result) {
  const tail = result.tail;
  if (!tail || !(tail.peakMultiple >= result.volumeWindows.threshold)) return "";
  return "尾盘主池在 " + burstWindow(tail.peakEnd) + " 放量至历史同期的 " + number(tail.peakMultiple)
    + " 倍" + (tail.leadCode ? "，其中 " + tail.leadCode + " 的成交额在达标 ETF 中居首" : "") + "。";
}

function verdictDescription(result) {
  const {kind, basis, price} = result.action;
  if (basis === "conflict") return "放量窗口的价格方向与同窗内外盘不一致。";
  if (basis === "quiet_flow") return "连续 15 分钟温和放量走弱，同窗内外盘也偏卖。";
  let context = "放量窗口的价格方向较集中。";
  if (kind === "unclear") {
    context = result.volumeEvidence.level === "ordinary"
      ? "成交强度或持续性未达到确认条件。" : "放量窗口的价格表现分化。";
  } else if (basis === "price_and_flow") {
    context = "放量窗口的价格方向与同窗内外盘一致。";
  }
  return price.upWindows || price.downWindows ? context
    + " 上涨窗占超额成交 " + number(price.upShare) + "% · 下跌窗 " + number(price.downShare) + "%" : context;
}

function assessmentEvidence(result, ready) {
  const evidence = el("etf-verdict-evidence");
  evidence.hidden = !ready;
  const breakdown = el("etf-verdict-breakdown");
  breakdown.hidden = !ready;
  const ranks = result.volumeEvidence?.percentiles;
  breakdown.textContent = ready ? [
    "累计 P" + number(ranks.cumulative), "峰值 P" + number(ranks.peak),
    "持续 P" + number(ranks.persistence), "广度 P" + number(ranks.breadth),
  ].join(" · ") : "";
  if (evidence.hidden) return;

  const peak = result.peak;
  const lead = peak.codes[0];
  const minute = peak.minuteSync;
  const rows = [
    ["短时观察窗口", burstWindow(peak.end), [
      money(peak.amount),
      Number.isFinite(peak.acceleration) && "较前 15 分钟的相对成交 " + multiple(peak.acceleration),
      peak.minutePeak && "单分钟峰值 " + hhmm(peak.minutePeak.minute) + " · " + money(peak.minutePeak.amount),
    ].filter(Boolean).join(" · "), lead],
    ["同一分钟放量", minute ? hhmm(minute.minute) + " · " + minute.codes.length + "/" + result.universe + " 只"
      + (minute.concurrent ? "共振" : "") : "缺少可比分钟历史",
      minute ? "覆盖 " + minute.coverage + " 只 · " + minute.baselineDays + " 个在先交易日同一分钟" : "",
      minute?.codes[0], minute?.minute],
  ];
  evidence.innerHTML = rows.map(([label, value, detail, code, minute]) => {
    const focus = minute == null ? `data-start="${hhmm(peak.end - 5)}" data-end="${hhmm(peak.end)}"` : `data-at="${hhmm(minute)}"`;
    const summary = code
      ? `<button type="button" data-code="${esc(code)}" ${focus} title="打开分钟回放">${esc(value)}</button>`
      : esc(value);
    return '<div><dt>' + esc(label) + '</dt><dd>' + summary + '</dd>' + (detail ? '<small>' + esc(detail) + '</small>' : "") + '</div>';
  }).join("");
}

function renderSustained(result, ready) {
  const section = el("etf-sustained");
  section.hidden = !ready || !Array.isArray(result.sustainedPeriods);
  if (section.hidden) return;

  const periods = result.sustainedPeriods;
  el("etf-sustained-table").hidden = periods.length === 0;
  el("etf-sustained-empty").hidden = periods.length > 0;
  el("etf-sustained-rows").innerHTML = periods.map(period => {
    const from = hhmm(period.start);
    const through = hhmm(period.end);
    return `<tr>
      <td><button type="button" data-code="${esc(period.code)}"
        data-start="${from}" data-end="${through}" title="回放放量时段">${from}–${through}</button>
        <small>${period.end - period.start} 分钟</small></td>
      <td>${money(period.amount)}</td><td>${multiple(period.multiple)}</td>
      <td>${multiple(period.peakMultiple)}<small>${period.peakFunds}/${result.universe} 只</small></td>
    </tr>`;
  }).join("");
}

function renderAssessment(data) {
  const result = data.assessment ?? {};
  const historical = Boolean(data.day && (data.day !== data.today || daySelect.value));
  const currentModel = result.modelVersion === assessmentVersion;
  const morning = result.quoteBasis === "morning_close";
  el("etf-verdict-period").textContent = historical
    ? (result.quoteBasis === "close" ? "历史收盘结论" : "历史量价回放") + " · " + data.day
    : morning ? "今日结论 · 上午收盘" : result.quoteBasis === "close" ? "今日结论 · 收盘" : "今日结论";
  const pending = historyPending(data);
  const ready = !pending && currentModel && Boolean(result.action) && Number.isFinite(result.peak?.multiple);
  const [title, tone] = pending ? ["正在补齐历史行情", "neutral"]
    : ready ? assessmentHeading(result) : verdicts.unknown;
  el("etf-verdict").dataset.tone = tone;
  el("etf-verdict-heading").textContent = title;
  el("etf-verdict-multiple").textContent = ready ? multiple(result.peak.multiple) : "—";

  let description;
  if (pending) {
    description = "行情保存到本地后会自动重算所选日期。";
  } else if (ready) {
    description = [interventionDescription(result.intervention),
      result.intervention.basis !== "tail_spike" && tailDescription(result), verdictDescription(result)].filter(Boolean).join(" ");
  } else {
    description = {
      short_baseline: "已有 " + number(result.baselineDays) + " 个在先可比交易日，评级需要 " + number(result.baselineRequired) + " 日。",
      missing_bars: "等待足够的主池 ETF 完整 5 分钟成交记录。",
      unusable_baseline: "同期历史成交基线缺少有效成交额。",
      unavailable: "页面暂未连上行情服务，稍后会自动重试。",
    }[result.reason] ?? "请重新启动仪表盘服务以加载量价评级。";
  }
  el("etf-verdict-text").textContent = description;
  const cumulative = result.cumulative;
  const peak = result.peak;
  const cells = [
    [result.turnoverBasis === "matched" ? "主池可比时段成交额" : "主池合计成交额", money(result.turnover)],
    ["累计放量倍数", multiple(cumulative?.multiple), cumulative
      ? "可比 " + money(result.comparableAmount) + " ÷ " + cumulative.baselineDays + " 日均 " + money(cumulative.baseline)
      : ""],
    [(ready ? result.volumeWindows.threshold : 2) + " 倍放量窗口", ready ? result.volumeWindows.count + "/" + result.volumeWindows.total + " 个" : "—",
      ready ? "连续最长 " + result.volumeEvidence.longestMinutes + " 分钟" : ""],
    ["峰值同窗 ETF 放量", peak ? peak.codes.length + "/" + result.universe + " 只" : "—",
      ready && result.volumeWindows.count ? "达标窗平均 " + number(result.volumeEvidence.averageBreadth) + "/" + result.universe + " 只" : ""],
  ];
  el("etf-verdict-metrics").innerHTML = cells.map(([label, value, detail]) =>
    "<div><dt>" + esc(label) + "</dt><dd>" + esc(value) + "</dd>" + (detail ? "<small>" + esc(detail) + "</small>" : "") + "</div>").join("");
  assessmentEvidence(result, ready);
  renderSustained(result, ready);
}

function render(data) {
  if (dashboard?.day !== data.day) replayFocus = null;
  dashboard = data;
  if (replaySelect.options.length === 0) {
    replaySelect.innerHTML = data.funds.map(f => `<option value="${f.code}">${f.code} ${esc(f.index)} · ${esc(f.provider)}</option>`).join("");
  }
  const current = daySelect.value;
  const available = current && !data.days.includes(current) ? [...data.days, current] : data.days;
  const days = ["", ...available];
  if ([...daySelect.options].map(option => option.value).join() !== days.join()) {
    daySelect.innerHTML = '<option value="">跟随最新</option>' + available.map(day => `<option value="${esc(day)}">${esc(day)}</option>`).join("");
    daySelect.value = current;
  }
  historyDate.max = data.today;
  status(data);
  renderAssessment(data);
  const ready = data.funds.filter(f => f.role === "main" && f.metrics?.baselineDays >= 30).length;
  el("etf-summary").innerHTML = [
    ["监测 ETF", data.funds.length, "页面持续跟踪的 ETF 总数。"],
    ["主池基线就绪", ready + " / " + data.funds.filter(f => f.role === "main").length,
      "前面的数字是已攒够 30 天同期成交记录的只数，后面是主池总数。"],
    ["组级放量事件", data.events.filter(event => event.kind === "group").length,
      "当天同一指数下，多只 ETF 同时成交放大的次数。"],
  ].map(([label, value, description]) => `
    <article><p>${label}</p><strong>${value}</strong><p class="etf-summary-description">${description}</p></article>`
  ).join("");
  renderTable();
  renderEvents();
}

function replayFocusPoint(points, span) {
  if (!replayFocus) return null;
  if (replayFocus.time) return points.find(([label]) => label === replayFocus.time) ?? null;
  const {start, end} = replayFocus;
  const startMinute = minutes(start);
  let peak = null;
  for (const point of points) {
    const [label, value] = point;
    // Replay timestamps label the end of each bar. Use only bars contained in the event window.
    if (label <= end && minutes(label) - span >= startMinute && (!peak || value > peak[1])) peak = point;
  }
  return peak;
}

function drawChart() {
  const points = replay?.points ?? [];
  const span = replay?.span ?? 1;
  const focused = replayFocusPoint(points, span);
  const focusLabel = focused?.[0];
  const day = replay?.day ?? dashboard?.day;
  const focusNote = replayFocus?.start
    ? ` · 事件窗口 ${replayFocus.start}–${replayFocus.end} · ${focusLabel
      ? `该 ETF ${span === 1 ? "单分钟" : "5 分钟"}成交峰值 ${focusLabel}` : "窗口内暂无完整成交数据"}`
    : replayFocus?.time ? ` · 定位 ${replayFocus.time}${focusLabel ? "" : " · 该时点暂无成交数据"}` : "";
  el("etf-chart-note").textContent = day ? day + focusNote : "选择 ETF 查看成交额和价格。";
  el("etf-chart-empty").hidden = points.length > 0;
  el("etf-chart-meta").textContent = points.length
    ? `${points[0][0]} 至 ${points.at(-1)[0]} · 柱为成交额，蓝线为价格${replay.closeAuction ? " · 橙柱为 14:57 至 15:00 收盘段成交额" : ""}`
    : "";
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  replayPlot = null;
  if (!width || !height) {
    updateReplayHover();
    return;
  }
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  if (!points.length) {
    updateReplayHover();
    return;
  }
  const left = 56, right = width - 50, top = 18, bottom = height - 28;
  const x = label => left + plotMinute(label) / 240 * (right - left);
  replayPlot = {left, right, top, bottom, x};
  const max = Math.max(1, ...points.map(p => p[1]));
  const prices = points.map(p => p[2]);
  const minPrice = Math.min(...prices);
  const maxPrice = Math.max(...prices);
  const yPrice = value => top + (bottom - top) * (maxPrice === minPrice ? .5 : (maxPrice - value) / (maxPrice - minPrice));
  if (replayFocus?.start) {
    const {start, end} = replayFocus;
    ctx.fillStyle = "#fff0ee";
    ctx.fillRect(x(start), top, x(end) - x(start), bottom - top);
  }
  ctx.font = '11px "Microsoft YaHei", sans-serif';
  for (let tick = 0; tick <= 4; tick++) {
    const y = bottom - tick * (bottom - top) / 4;
    ctx.strokeStyle = "#e4ebf2";
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(right, y);
    ctx.stroke();
    ctx.fillStyle = "#516178";
    ctx.textAlign = "right";
    ctx.fillText(amount(max * tick / 4), left - 6, y + 4);
  }
  ctx.textAlign = "left";
  ctx.fillText(maxPrice.toFixed(3), right + 5, top + 4);
  ctx.fillText(minPrice.toFixed(3), right + 5, bottom + 4);
  ctx.textAlign = "center";
  for (const label of ["09:30", "10:30", "11:30", "14:00", "15:00"]) {
    ctx.fillText(label, x(label), height - 9);
  }
  const barWidth = Math.max(1, (right - left) * span / 240);
  for (const [label, value] of points) {
    const h = (bottom - top) * value / max;
    ctx.fillStyle = label === focusLabel ? "#a92b23" : label === "15:00" && replay.closeAuction ? "#a44917" : "#86b1d0";
    ctx.fillRect(x(label) - barWidth / 2, bottom - h, barWidth, h);
  }
  ctx.strokeStyle = "#24578c";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  let previous = 0;
  for (const [label, , price] of points) {
    const minute = minutes(label);
    if (minute === previous + span) ctx.lineTo(x(label), yPrice(price));
    else ctx.moveTo(x(label), yPrice(price));
    previous = minute;
  }
  ctx.stroke();
  if (replay.closeAuction) {
    ctx.fillStyle = "#24578c";
    ctx.beginPath();
    ctx.arc(x("15:00"), yPrice(points.at(-1)[2]), 3, 0, 2 * Math.PI);
    ctx.fill();
  }
  if (focusLabel) {
    ctx.strokeStyle = "#a92b23";
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(x(focusLabel), top);
    ctx.lineTo(x(focusLabel), bottom);
    ctx.stroke();
    ctx.setLineDash([]);
  }
  updateReplayHover();
}

function updateReplayHover() {
  replayCursor.hidden = true;
  replayTooltip.hidden = true;
  if (!replayPlot || !replayPointer) return;
  const {left, right, top, bottom, x} = replayPlot;
  const rect = canvas.getBoundingClientRect();
  const px = replayPointer.clientX - rect.left;
  const py = replayPointer.clientY - rect.top;
  if (px < left || px > right || py < top || py > bottom) return;

  const maxDistance = (right - left) * replay.span / 480;
  let nearest = null;
  let distance = Infinity;
  for (const point of replay.points) {
    const offset = Math.abs(x(point[0]) - px);
    if (offset < distance) {
      nearest = point;
      distance = offset;
    }
  }
  if (!nearest || distance > maxDistance) return;
  const [label, value, price] = nearest;
  const auction = replay.closeAuction && label === "15:00";
  el("etf-chart-tooltip-time").textContent = auction ? "14:57–15:00 收盘段"
    : replay.span === 5 ? burstWindow(minutes(label)) : label;
  el("etf-chart-tooltip-amount").textContent = money(value);
  el("etf-chart-tooltip-price").textContent = price.toFixed(3) + " 元";

  const column = x(label);
  replayCursor.style.left = `${column}px`;
  replayCursor.style.top = `${top}px`;
  replayCursor.style.height = `${bottom - top}px`;
  replayCursor.hidden = false;
  replayTooltip.hidden = false;
  const tooltipX = column + replayTooltip.offsetWidth + 12 <= rect.width
    ? column + 12 : Math.max(0, column - replayTooltip.offsetWidth - 12);
  const tooltipY = Math.max(0, Math.min(py + 12, rect.height - replayTooltip.offsetHeight));
  replayTooltip.style.left = `${tooltipX}px`;
  replayTooltip.style.top = `${tooltipY}px`;
}

async function loadReplay() {
  const request = ++replayRequest;
  const key = replaySelect.value;
  const day = dashboard?.day;
  if (!day || !key) {
    replay = null;
    drawChart();
    return;
  }
  try {
    const result = await getJSON("/api/etf-monitor/replay", {day, code:key});
    if (request !== replayRequest) return;
    replay = result;
    const heading = el("replay-heading");
    heading.textContent = result.span === 5 ? "5 分钟成交回放" : "分钟成交回放";
    el("etf-chart-empty").textContent = "该交易日暂无分钟数据";
    drawChart();
  } catch {
    if (request !== replayRequest) return;
    replay = null;
    el("etf-chart-empty").textContent = "回放读取失败";
    drawChart();
  }
}

async function refresh() {
  const request = ++dashboardRequest;
  const day = daySelect.value;
  try {
    const result = await getJSON("/api/etf-monitor", day ? {day} : {});
    if (request !== dashboardRequest) return;
    render(result);
    await loadReplay();
  } catch {
    if (request !== dashboardRequest) return;
    el("etf-status").textContent = "ETF 行情读取失败 · 稍后重试";
    el("etf-status").dataset.state = "waiting";
    renderAssessment({day:dashboard?.day, today:dashboard?.today, assessment:{rating:"unknown", reason:"unavailable"}});
  }
}

function selectFund(event) {
  const target = event.target.closest("button[data-code]");
  if (!target) return;
  replaySelect.value = target.dataset.code;
  const {start, end, at} = target.dataset;
  replayFocus = start ? {start, end} : at ? {time: at} : null;
  clearReplayHover();
  renderTable();
  loadReplay();
  canvas.scrollIntoView({block:"nearest"});
}

function clearReplayHover() {
  replayPointer = null;
  updateReplayHover();
}

canvas.addEventListener("pointermove", event => {
  replayPointer = event;
  updateReplayHover();
});
canvas.addEventListener("pointerleave", clearReplayHover);

el("etf-funds").addEventListener("click", selectFund);
el("etf-events").addEventListener("click", selectFund);
el("etf-verdict-evidence").addEventListener("click", selectFund);
el("etf-sustained").addEventListener("click", selectFund);
filter.addEventListener("change", renderTable);
sort.addEventListener("change", renderTable);
search.addEventListener("input", renderTable);
function changeDay() {
  historyDate.value = daySelect.value;
  replayFocus = null;
  clearReplayHover();
  replay = null;
  replayRequest++;
  drawChart();
  refresh();
}

daySelect.addEventListener("change", changeDay);
el("etf-date-picker").addEventListener("submit", event => {
  event.preventDefault();
  const day = historyDate.value;
  if (!day) return;
  if (![...daySelect.options].some(option => option.value === day)) daySelect.add(new Option(day, day));
  daySelect.value = day;
  changeDay();
});
replaySelect.addEventListener("change", () => {
  replayFocus = null;
  clearReplayHover();
  renderTable();
  loadReplay();
});
new ResizeObserver(drawChart).observe(canvas);
setInterval(() => {
  const downloading = dashboard?.day === daySelect.value && historyPending(dashboard);
  if (!document.hidden && (!daySelect.value || downloading)) refresh();
}, 15000);
refresh();
