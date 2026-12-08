"use strict";

const root = document.getElementById("holdings");
const base = "/investor-holdings/";
const managerId = location.pathname.split("/").filter(Boolean)[1];
const labels = {
  new: "新增披露", add: "股数增加", trim: "股数减少", removed: "本期未披露",
  unchanged: "股数持平", unknown: "—",
};
const palette = ["#166968", "#41898b", "#6ea6a8", "#788ba6", "#a88d76", "#9fb4be"];
const integer = new Intl.NumberFormat("zh-CN");
const percent = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 2 });
const decimal = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const pageSize = 25;

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

function money(value, currency) {
  if (value == null) return "—";
  const prefix = currency === "USD" ? "$" : "NOK ";
  if (value >= 1000000000000) return prefix + decimal.format(value / 1000000000000) + "万亿";
  if (value >= 100000000) return prefix + decimal.format(value / 100000000) + "亿";
  if (value >= 10000) return prefix + decimal.format(value / 10000) + "万";
  return prefix + integer.format(value);
}

function dateLabel(date, currency) {
  if (!date) return "待同步";
  const year = date.slice(0, 4);
  const month = Number(date.slice(5, 7));
  return currency === "NOK" ? year + (month === 6 ? " H1" : " 年末") : year + " Q" + Math.ceil(month / 3);
}

function pct(value) {
  return value == null ? "—" : percent.format(value);
}

function signed(value, formatter) {
  if (value == null) return "—";
  if (value === 0) return formatter(0);
  const className = value > 0 ? "ih-positive" : "ih-negative";
  return `<span class="${className}">${value > 0 ? "+" : "−"}${formatter(Math.abs(value))}</span>`;
}

function externalLink(url, label, extraClass = "") {
  return `<a class="${extraClass}" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)} ↗</a>`;
}

function mark(manager) {
  return `<span class="ih-mark" aria-hidden="true">${escapeHtml(manager.mark)}</span>`;
}

function renderOverview({ managers }) {
  const cards = managers.map(manager => `
    <a class="ih-card" href="${base + manager.id}/">
      <div class="ih-identity">${mark(manager)}<div><h2>${escapeHtml(manager.name)}</h2><p>${escapeHtml(manager.entity)}</p></div></div>
      <div class="ih-card-metrics">
        <div><span class="ih-caption">披露持仓市值</span><strong class="ih-metric">${money(manager.total, manager.currency)}</strong></div>
        <div class="ih-caption">${dateLabel(manager.period, manager.currency)} · ${manager.scope}${manager.count == null ? "" : " · " + integer.format(manager.count) + " 项"}</div>
      </div>
      <div class="ih-card-footer">${manager.top.length ? '<span class="ih-caption">重仓</span>' : '<span class="ih-caption">打开查看最新披露</span>'}
        ${manager.top.map(name => `<span class="ih-chip" title="${escapeHtml(name)}">${escapeHtml(name)}</span>`).join("")}
      </div>
    </a>`).join("");
  const recent = managers.filter(manager => manager.period).sort((a, b) =>
    (b.filed || b.period).localeCompare(a.filed || a.period));
  root.innerHTML = `
    <header class="ih-hero">
      <div><h1>投资人持仓</h1><p>查看知名投资机构的最新披露、主要持仓和两期股数变化。</p></div>
      <div class="ih-hero-total"><span>跟踪主体</span><strong class="ih-metric">${managers.length}</strong><p>GuruTrack</p></div>
    </header>
    <section class="ih-grid" aria-label="跟踪主体">${cards}</section>
    ${recent.length ? `<section class="ih-panel">
      <div class="ih-panel-head"><h2>最新收录</h2></div>
      <div class="ih-table-wrap"><table class="ih-table">
        <thead><tr><th>主体</th><th>持仓截止</th><th>披露日</th><th class="ih-num">披露市值</th></tr></thead>
        <tbody>${recent.map(manager => `<tr>
          <td><a href="${base + manager.id}/">${escapeHtml(manager.name)}</a></td><td>${manager.period}</td>
          <td>${manager.filed || "—"}</td><td class="ih-num">${money(manager.total, manager.currency)}</td>
        </tr>`).join("")}</tbody>
      </table></div>
    </section>` : ""}
    <p class="ih-note">打开投资人详情时读取 GuruTrack 最新页面。总览显示本机上次读取的美股公开披露。</p>`;
}

function hero(manager, report) {
  const sourceLinks = report?.sources.map(source => externalLink(source.url, "GuruTrack 原页", "ih-source")).join("")
    || externalLink(manager.source, "GuruTrack 原页", "ih-source");
  const periodInfo = !report ? "" : `<span>截至 ${report.period}</span>${report.filed ? `<span>披露于 ${report.filed}</span>` : ""}
    ${report.quote_date ? `<span>行情截至 ${report.quote_date}</span>` : ""}`;
  return `<header class="ih-hero">
    <div>
      <a class="ih-crumb" href="${base}">← 投资人持仓</a>
      <div class="ih-identity">${mark(manager)}<div><h1>${escapeHtml(manager.name)}</h1><p>${escapeHtml(manager.entity)}</p></div></div>
      <div class="ih-source-line"><span>${manager.scope}</span>${periodInfo}${sourceLinks}</div>
    </div>
    <div class="ih-hero-total">
      <span>披露持仓市值${report ? " · " + dateLabel(report.period, manager.currency) : ""}</span>
      <strong class="ih-metric">${money(report?.total, manager.currency)}</strong>
      ${report?.prior_total ? `<p>${pct((report.total - report.prior_total) / report.prior_total)} 较上期</p>` : ""}
    </div>
  </header>`;
}

function composition(report) {
  const top = report.top.slice(0, palette.length);
  const bars = top.map((row, index) => {
    const name = row.symbol || row.name;
    const style = `--weight:${Math.max(0, Math.min(100, row.weight * 100))}%;--bar-color:${palette[index]}`;
    return { name, style, weight: row.weight };
  });
  const total = bars.reduce((sum, bar) => sum + bar.weight, 0);
  return `<section class="ih-panel">
    <div class="ih-panel-head"><h2>持仓结构</h2><span class="ih-caption">前 ${bars.length} 项 · ${pct(total)}</span></div>
    <div class="ih-bar-stack" aria-hidden="true">${bars.map(bar => `<span style="${bar.style}"></span>`).join("")}</div>
    <div class="ih-bars">${bars.map(bar => `<div class="ih-bar-row" style="${bar.style}">
      <div class="ih-bar-label" title="${escapeHtml(bar.name)}"><i></i><span>${escapeHtml(bar.name)}</span></div><strong class="ih-num">${pct(bar.weight)}</strong>
      <div class="ih-bar-track" aria-hidden="true"><span></span></div></div>`).join("")}</div>
  </section>`;
}

function historyTable(history, period, currency) {
  return `<section class="ih-panel">
    <div class="ih-panel-head"><h2>历史披露</h2></div>
    <div class="ih-table-wrap"><table class="ih-table ih-history">
      <thead><tr><th>报告期</th><th>披露日</th><th class="ih-num">市值</th></tr></thead>
      <tbody>${history.map(entry => `<tr>
        <td><button type="button" data-period="${entry.period}" ${entry.period === period ? 'aria-current="true"' : ""}>${dateLabel(entry.period, currency)}</button></td>
        <td>${entry.filed || "—"}</td><td class="ih-num">${money(entry.total, currency)}</td>
      </tr>`).join("")}</tbody>
    </table></div>
  </section>`;
}

function stockLabel(row) {
  const title = row.symbol || row.name;
  const suffix = row.option ? " · " + row.option : row.unit === "PRN" ? " · 本金" : "";
  const info = row.symbol ? row.name : row.issuer ? row.id : row.country;
  return `<div class="ih-stock"><strong>${escapeHtml(title + suffix)}</strong>
    ${info ? `<small>${escapeHtml(info)}</small>` : ""}</div>`;
}

function renderDetail({ manager, report, history, manager_choices, stale }) {
  document.title = manager.name + "持仓 · MarketShow";
  if (!report) {
    root.innerHTML = hero(manager, null) + `<p class="ih-state">本地主体暂未收录持仓。可稍后刷新，或查看上方官方来源。</p>`;
    return;
  }
  const counts = { new: 0, add: 0, trim: 0, removed: 0 };
  for (const row of report.rows) {
    if (Object.hasOwn(counts, row.action)) counts[row.action] += 1;
  }
  const actions = Object.keys(counts);
  const top5 = report.top.slice(0, 5).reduce((sum, row) => sum + row.weight, 0);
  const managers = manager_choices.map(item =>
    `<option value="${item.id}" ${item.id === manager.id ? "selected" : ""}>${escapeHtml(item.name)}</option>`).join("");
  const options = history.map(entry => `<option value="${entry.period}" ${entry.period === report.period ? "selected" : ""}>${dateLabel(entry.period, manager.currency)}</option>`).join("");
  const filterOptions = [["current", "本期持仓"], ...(report.prior_period || Object.keys(report.summary_counts).length
    ? actions.map(action => [action, labels[action] + " " + counts[action]]) : [])];
  const hasShares = report.rows.some(row => row.shares != null);
  const hasEstimate = report.rows.some(row => row.cost != null || row.cost_gain != null);
  const hasHeld = report.rows.some(row => Array.isArray(row.held) && row.held[1] != null);
  const columns = [
    ["name", "证券"], ["weight", "权重"], ["market_value", "期末市值"], ["action", "披露变化"],
    ...(hasShares ? [["shares", "披露股数"]] : []), ["share_change", "股数变化"],
    ...(hasEstimate ? [["cost", "估算成本"], ["cost_gain", "现价较成本"]] : []),
    ...(hasHeld ? [["held", "连续持有"]] : []),
  ];
  root.innerHTML = hero(manager, report) + `
    ${stale ? '<p class="ih-state ih-source-status" role="status">GuruTrack 暂时不可用，以下为上次成功读取的快照。</p>' : ""}
    <div class="ih-panel ih-stats">
      <div class="ih-stat"><span>${report.partial ? "载入 / 报告持仓" : "本期持仓"}</span>
        <strong>${integer.format(report.count)}${report.partial ? " / " + integer.format(report.total_count) : ""}</strong></div>
      <div class="ih-stat"><span>前五项权重</span><strong>${pct(top5)}</strong></div>
      ${actions.map(action => `<div class="ih-stat" data-action="${action}">
        <span>${labels[action]}</span><strong>${report.summary_counts[action] == null ? "—" : integer.format(report.summary_counts[action])}</strong>
      </div>`).join("")}
    </div>
    <div class="ih-workspace">
      <section class="ih-panel" aria-labelledby="ih-holdings-title">
        <div class="ih-panel-head">
          <div><h2 id="ih-holdings-title">持仓明细</h2><p class="ih-caption">${report.prior_period
            ? "对比 " + dateLabel(report.prior_period, manager.currency) + " · " + externalLink(report.prior_url, "上期原文")
            : "暂无可比上一期"}</p></div>
          <div class="ih-selectors">
            <label class="ih-period">投资人 <select id="ih-manager">${managers}</select></label>
            <label class="ih-period">报告期 <select id="ih-period">${options}</select></label>
          </div>
        </div>
        <div class="ih-tools">
          <div class="ih-filters" aria-label="披露变化筛选">${filterOptions.map(([value, label]) =>
            `<button type="button" data-filter="${value}" aria-pressed="${value === "current"}">${label}</button>`).join("")}</div>
          <label class="ih-search"><span class="ih-sr">搜索持仓</span><input id="ih-search" type="search" placeholder="搜索名称或代码"></label>
        </div>
        <div class="ih-table-wrap" tabindex="0" role="region" aria-label="持仓数据，可横向滚动">
          <table class="ih-table ih-positions">
            <thead><tr>${columns.map(([key, label]) => `<th scope="col" class="${["name", "action"].includes(key) ? "" : "ih-num"}">
              <button type="button" data-sort="${key}">${label}</button></th>`).join("")}</tr></thead>
            <tbody id="ih-rows"></tbody>
          </table>
        </div>
        <div class="ih-paging"><span class="ih-caption" id="ih-count" aria-live="polite"></span>
          <div><button type="button" id="ih-prev">上一页</button><button type="button" id="ih-next">下一页</button></div>
        </div>
        <p class="ih-note">持仓和变动来自 GuruTrack 的公开页面。${hasEstimate ? "估算成本与现价较成本采用站点口径。" : ""}
          ${manager.id === "norway-gpfg" ? "本页覆盖该机构披露的美国上市证券。" : ""}
          ${report.partial ? "源页面只内嵌了部分明细。上方变动汇总采用网站统计，搜索和筛选覆盖已载入的条目。" : ""}
        </p>
      </section>
      <aside class="ih-side">${composition(report)}${historyTable(history, report.period, manager.currency)}</aside>
    </div>`;

  const search = document.getElementById("ih-search");
  const previous = document.getElementById("ih-prev");
  const next = document.getElementById("ih-next");
  let filter = "current";
  let sort = "market_value";
  let direction = -1;
  let page = 0;

  function valueForSort(row) {
    if (sort === "name") return row.symbol || row.name;
    if (sort === "market_value") return row.value ?? row.prior_value;
    if (sort === "action") return labels[row.action];
    if (sort === "share_change") return row.share_change ?? row.share_delta;
    if (sort === "held") return row.held?.[1];
    return row[sort];
  }

  function updateTable() {
    const query = search.value.trim().toLocaleLowerCase();
    const rows = report.rows.filter(row => {
      const matches = filter === "current" ? row.value != null : row.action === filter;
      return matches && [row.symbol, row.name, row.issuer, row.id].some(value => value?.toLowerCase().includes(query));
    });
    rows.sort((first, second) => {
      const a = valueForSort(first);
      const b = valueForSort(second);
      if (a == null) return b == null ? 0 : 1;
      if (b == null) return -1;
      return direction * (typeof a === "string" ? a.localeCompare(b, "zh-CN") : a - b);
    });
    const start = page * pageSize;
    document.getElementById("ih-rows").innerHTML = rows.slice(start, start + pageSize).map(row => {
      const amount = row.value == null
        ? `<span title="上期申报市值">${money(row.prior_value, manager.currency)} <small>上期</small></span>`
        : money(row.value, manager.currency);
      const remaining = `
        ${hasShares ? `<td class="ih-num">${row.shares == null ? "—" : integer.format(row.shares)}</td>` : ""}
        <td class="ih-num">${row.share_change == null ? signed(row.share_delta, integer.format) : signed(row.share_change, pct)}</td>
        ${hasEstimate ? `<td class="ih-num">${row.cost == null ? "—" : dollars.format(row.cost)}</td>
          <td class="ih-num">${signed(row.cost_gain, pct)}</td>` : ""}
        ${hasHeld ? `<td class="ih-num">${row.held?.[1] == null ? "—" :
          (row.held[0] ? dateLabel(row.held[0], manager.currency) + " · " : "") +
          (row.held[2] ? "≥" : "") + integer.format(row.held[1]) + " 季"}</td>` : ""}`;
      return `<tr><td>${stockLabel(row)}</td><td class="ih-num">${pct(row.weight)}</td><td class="ih-num">${amount}</td>
        <td><span class="ih-action" data-action="${row.action}">${labels[row.action]}</span></td>${remaining}</tr>`;
    }).join("") || `<tr><td colspan="${columns.length}"><p class="ih-empty">没有符合条件的持仓</p></td></tr>`;
    document.getElementById("ih-count").textContent = rows.length
      ? `${integer.format(start + 1)}–${integer.format(Math.min(start + pageSize, rows.length))} / ${integer.format(rows.length)} 项` : "0 项";
    previous.disabled = page === 0;
    next.disabled = start + pageSize >= rows.length;
    for (const button of root.querySelectorAll("[data-sort]")) {
      const selected = button.dataset.sort === sort;
      const header = button.closest("th");
      if (selected) header.setAttribute("aria-sort", direction === 1 ? "ascending" : "descending");
      else header.removeAttribute("aria-sort");
      const label = columns.find(([key]) => key === button.dataset.sort)[1];
      button.textContent = selected ? label + (direction === 1 ? " ↑" : " ↓") : label;
    }
  }

  function selectPeriod(period) {
    if (period === report.period) return;
    location.search = new URLSearchParams({ period }).toString();
  }

  for (const button of root.querySelectorAll("[data-filter]")) {
    button.addEventListener("click", () => {
      filter = button.dataset.filter;
      page = 0;
      for (const other of root.querySelectorAll("[data-filter]")) other.setAttribute("aria-pressed", other === button);
      updateTable();
    });
  }
  for (const button of root.querySelectorAll("[data-sort]")) {
    button.addEventListener("click", () => {
      const field = button.dataset.sort;
      direction = field === sort ? -direction : ["name", "action"].includes(field) ? 1 : -1;
      sort = field;
      page = 0;
      updateTable();
    });
  }
  for (const button of root.querySelectorAll("[data-period]")) {
    button.addEventListener("click", () => selectPeriod(button.dataset.period));
  }
  document.getElementById("ih-period").addEventListener("change", event => selectPeriod(event.target.value));
  document.getElementById("ih-manager").addEventListener("change", event => {
    location.href = base + event.target.value + "/";
  });
  search.addEventListener("input", () => { page = 0; updateTable(); });
  previous.addEventListener("click", () => { page -= 1; updateTable(); });
  next.addEventListener("click", () => { page += 1; updateTable(); });
  updateTable();
}

async function loadHoldings() {
  const response = await fetch("/api" + base + (managerId || "") + location.search);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "暂时无法读取持仓数据");
  if (managerId) renderDetail(payload);
  else renderOverview(payload);
}

loadHoldings().catch(error => {
  root.innerHTML = `<p class="ih-state" role="status">${escapeHtml(error.message)}。 <a href="${base}">返回投资人持仓</a></p>`;
});
