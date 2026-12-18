(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const labels = {NDX: "纳指100", GSPC: "标普500"};
  let data, symbol = "";
  const sorts = {otc: ["direct", -1], etf: ["reference", -1]};
  const num = Number.isFinite;
  const fmt = (v, d = 0) => num(v) ? v.toLocaleString("zh-CN",
    {minimumFractionDigits: d, maximumFractionDigits: d}) : "—";
  const pct = v => num(v) ? (v > 0 ? "+" : "") + fmt(v, 2) + "%" : "—";
  const fee = r => num(r.fee) ? fmt(r.fee, 2) + "%" + (r.tiered ? "*" : "") : "—";
  const amount = v => num(v) ? (v === 0 ? "暂停" : fmt(v, Number.isInteger(v) ? 0 : 2)) : (v || "—");
  const available = r => [r.direct, r.agency].some(v => v > 0 || v === "开放");
  const reported = r => available(r) || r.channel > 0;
  const paused = r => !reported(r) && [r.direct, r.agency].includes(0) && r.agency != null && r.direct != null;
  const better = r => num(r.direct) && r.direct > 0 &&
    ((num(r.agency) && r.direct > r.agency) || r.agency === "无代销");
  const link = (url, text, title = "") => `<a href="${url}" target="_blank" rel="noopener" title="${title}">${text}</a>`;
  const card = (label, val, note) => `<article><span>${label}</span><strong>${val}</strong><small>${note}</small></article>`;
  const dateRange = values => {
    const days = values.filter(Boolean).sort();
    if (!days.length) return "—";
    return days[0] === days.at(-1) ? days[0] : days[0] + " 至 " + days.at(-1);
  };

  function estimate(rows) {
    const comparable = rows.filter(r => num(r.direct) && r.agency > 0 && r.direct > r.agency)
      .sort((a, b) => b.direct / b.agency - a.direct / a.agency);
    const first = comparable[0];
    $("comparison").textContent = first ?
      `额度对比　${first.name} 直销 ${amount(first.direct)} 元，为天天基金（${amount(first.agency)} 元）的 ${fmt(first.direct / first.agency, 1)} 倍　·　建仓天数试算` :
      "展开试算建仓所需申购日";
    const budget = $("budget").valueAsNumber;
    const days = key => {
      const cap = rows.reduce((total, r) => total + (num(r[key]) ? r[key] : 0), 0);
      return cap > 0 ? "约需 " + fmt(Math.ceil(budget / cap)) + " 个申购日" : "暂无可用限额";
    };
    $("days").textContent = num(budget) && budget > 0 ?
      `直销${days("direct")}　·　天天基金${days("agency")}` : "请输入正数金额";
  }

  function summary(rows, etfs) {
    const buy = rows.filter(available), other = rows.filter(r => reported(r) && !available(r));
    const stopped = rows.filter(paused);
    const sum = field => {
      const caps = rows.map(r => r[field]).filter(num);
      return caps.length ? fmt(caps.reduce((s, v) => s + v, 0)) : "—";
    };
    const maxima = buy.map(r => ({...r, cap: Math.max(...[r.direct, r.agency].filter(num))}))
      .filter(r => r.cap > 0).sort((a, b) => b.cap - a.cap);
    const top = maxima[0], tied = maxima.filter(r => r.cap === top.cap);
    const refs = etfs.map(r => r.reference).filter(num).sort((a, b) => a - b);
    const n = refs.length, median = (refs[Math.floor(n / 2)] + refs[Math.floor((n - 1) / 2)]) / 2;
    const range = n > 1 ? pct(refs[0]) + " ~ " + pct(refs.at(-1)) : pct(refs[0]);
    $("summary").innerHTML =
      card("可申购份额 · 直销或天天基金", `${buy.length}<em> / ${rows.length} 个</em>`,
        `仅其他渠道 ${other.length} · 暂停 ${stopped.length} · 待核实 ${rows.length - buy.length - other.length - stopped.length}`) +
      card("直销 / 天天基金代销合计", `${sum("direct")}<em> / </em>${sum("agency")}<em> 元/日</em>`, "已知限额相加，未扣共享额度") +
      card("单份额最高限额", `${fmt(top?.cap)}<em> 元/日</em>`, top ?
        tied.map(r => r.code).slice(0, 3).join(" · ") + (tied.length > 3 ? " 等" : " " + (top.direct === top.cap ? "直销" : "代销")) : "暂无明确限额") +
      card("场内参考溢价率", range, `已计算 ${n} / ${etfs.length} 只 · 中位数 ${pct(median)}`);
  }

  const otcCols = [["code", "基金代码"], ["name", "基金简称"], ["symbol", "跟踪指数"], ["direct", "直销限额"],
    ["agency", "代销 · 天天基金"], ["fee", "综合费率"], ["nav", "最新净值"], ["nav_date", "净值日期"]];
  const etfCols = [["code", "基金代码"], ["name", "基金简称"], ["price", "场内价"], ["nav", "最新净值"],
    ["nav_date", "净值日期"], ["premium", "行情溢价率"], ["reference", "参考溢价率"], ["fee", "综合费率"]];

  function table(rows, type, title) {
    if (!rows.length) return '<div class="empty">暂无匹配的份额，请调整筛选条件</div>';
    const isOtc = type === "otc", [key, order] = sorts[type];
    const cols = isOtc ? otcCols : etfCols;
    const header = cols.map(([field, label]) => {
      const active = field === key;
      return `<th scope="col" aria-sort="${active ? order > 0 ? "ascending" : "descending" : "none"}">
        <button data-table="${type}" data-sort="${field}">${label} <span>${active ? order > 0 ? "↑" : "↓" : "↕"}</span></button></th>`;
    }).join("");
    const value = r => ["direct", "agency"].includes(key) && !num(r[key]) ? null : r[key];
    rows.sort((a, b) => {
      const x = value(a), y = value(b);
      if ((x == null) !== (y == null)) return x == null ? 1 : -1;
      if (x !== y && x != null) return order * (num(x) ? x - y : x.localeCompare(y, "zh-CN"));
      return (Number(available(b)) - Number(available(a))) || (a.fee ?? 99) - (b.fee ?? 99) || a.code.localeCompare(b.code);
    });
    const scale = Math.max(1, ...rows.map(r => Math.abs(r.reference || 0)));
    const body = rows.map(r => {
      const code = link(`https://fund.eastmoney.com/${r.code}.html`, r.code);
      const details = link(`https://fundf10.eastmoney.com/jjfl_${r.code}.html`, fee(r), "查看交易费率");
      const nav = `<td>${fmt(r.nav, 4)}</td><td class="muted">${r.nav_date || "—"}</td>`;
      const start = `<td>${code}</td><td>${r.name}</td>`;
      if (isOtc) {
        const direct = link(r.official || "https://qdiilimit.com/", amount(r.direct),
          r.notice ? "限购公告 " + r.notice : "查看直销额度汇总");
        const agency = link(`https://fundf10.eastmoney.com/jjfl_${r.code}.html`, amount(r.agency),
          "天天基金 · " + (r.checked || "尚未核实"));
        const diff = r.channel != null && r.channel !== r.agency ?
          `<small>${link(r.official || "https://qdiilimit.com/", "其他代销 " + amount(r.channel))}</small>` : "";
        return `<tr>${start}<td><span class="badge ${r.symbol}">${labels[r.symbol]}</span></td>
          <td class="${better(r) ? 'hot' : ''}">${direct}${r.shared ? "<small>份额共享</small>" : ""}</td><td>${agency}${diff}</td>
          <td>${details}</td>${nav}</tr>`;
      }
      const adj = r.through ? `调整至 ${r.through} · 指数累计 ${pct(r.move)}` : "缺少匹配的指数收盘数据";
      return `<tr>${start}<td title="${r.quoted || ''}">${fmt(r.price, 3)}</td>${nav}<td>${pct(r.premium)}</td>
        <td title="${adj}"><div class="bar ${r.reference < 0 ? 'down' : ''}" style="--w:${Math.abs(r.reference || 0) * 100 / scale}%">${pct(r.reference)}</div></td>
        <td>${details}</td></tr>`;
    }).join("");
    return `<table aria-label="${title}"><thead><tr>${header}</tr></thead><tbody>${body}</tbody></table>`;
  }

  function render() {
    if (!data) return;
    const query = $("search").value.trim().toUpperCase();
    const matched = data.rows.filter(r => (!symbol || symbol === r.symbol) &&
      (r.code + r.name + labels[r.symbol]).toUpperCase().includes(query));
    const otc = matched.filter(r => !r.etf && (!$("cheap").checked || (num(r.fee) && r.fee <= 1)));
    const etfs = matched.filter(r => r.etf);
    const filters = {reported, available, paused, better, all: () => true, unknown: r => !reported(r) && !paused(r)};
    const visible = otc.filter(filters[$("status").value]);
    estimate(otc);
    summary(otc, etfs);
    $("count").textContent = visible.length + " / " + otc.length;
    $("otc-table").innerHTML = table(visible, "otc", "场外人民币份额");
    $("etf-count").textContent = etfs.length + " 只";
    $("groups").innerHTML = Object.keys(labels).map(key => {
      const rows = etfs.filter(r => r.symbol === key), index = data.indices[key];
      if (!rows.length) return "";
      return `<div class="benchmark"><h3>${labels[key]} <small>${rows.length} 只</small></h3>
        ${index ? `<span>美股 ${index.day} 收盘　${fmt(index.close, 2)}　<b class="${index.change < 0 ? "green" : "hot"}">${pct(index.change)}</b></span>` : "等待指数收盘数据"}</div>
        <div class="scroll" tabindex="0">${table(rows, "etf", labels[key] + " ETF")}</div>`;
    }).join("") || '<div class="empty">没有匹配的场内 ETF</div>';
  }

  function update(next) {
    const changed = JSON.stringify(next) !== JSON.stringify(data);
    data = next;
    const dates = data.rows.map(r => r.quoted?.replace("T", " "));
    const checked = data.rows.map(r => r.checked?.slice(0, 16).replace("T", " "));
    $("stamps").textContent = (data.refreshing ? "正在更新 · " : "") +
      `直销汇总 ${data.limitDay || "—"}　·　天天基金核查 ${dateRange(checked)}　·　场内报价 ${dateRange(dates)}`;
    const notes = [...data.errors];
    if (data.limitDay && data.limitDay < data.today) notes.push("直销汇总为历史快照");
    if (checked.some(d => d && d.slice(0, 10) < data.today)) notes.push("部分交易页沿用历史数据");
    $("warning").hidden = !notes.length;
    $("warning").textContent = notes.join(" · ");
    if (changed) render();
  }

  $("symbols").addEventListener("click", e => {
    if (!e.target.matches("button")) return;
    symbol = e.target.dataset.id;
    for (const btn of $("symbols").children) btn.setAttribute("aria-pressed", btn === e.target);
    render();
  });
  for (const id of ["status", "cheap", "search", "budget"]) $(id).addEventListener("input", render);
  document.addEventListener("click", e => {
    const btn = e.target.closest("button[data-sort]");
    if (!btn) return;
    const {table, sort} = btn.dataset;
    const [prev, order] = sorts[table];
    sorts[table] = [sort, prev === sort ? -order : ["name","code","fee"].includes(sort) ? 1 : -1];
    render();
  });
  async function load() {
    try {
      const res = await fetch("/api/qdii", {cache: "no-store"});
      if (!res.ok) throw new Error(res.status);
      update(await res.json());
    } catch (error) {
      $("warning").hidden = false;
      $("warning").textContent = "暂时无法更新，稍后自动重试。";
      if (!data) $("stamps").textContent = "等待数据服务";
      console.error(error);
    }
    setTimeout(load, data?.refreshing ? 3000 : data ? 60000 : 10000);
  }
  load();
})();
