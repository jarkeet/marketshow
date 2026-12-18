"use strict";

const root = document.getElementById("valuation");
const route = location.pathname.match(/^\/index\/([a-z0-9]+)\/?$/);
const number = (value, digits = 2) => value == null ? "—" :
  value.toLocaleString("zh-CN", {minimumFractionDigits: digits, maximumFractionDigits: digits});
const percent = value => value == null ? "—" : number(value, 1) + "%";

function temperature(value) {
  if (value == null) return ["missing", "—"];
  if (value < 10) return ["coldest", "极冷"];
  if (value < 30) return ["cold", "偏冷"];
  if (value < 70) return ["neutral", "中性"];
  if (value < 90) return ["warm", "偏热"];
  return ["hottest", "极热"];
}

function valuationLevel(value) {
  if (value == null) return {tone:"missing", label:"—", color:"#7d7d7d"};
  if (value > 90) return {tone:"hottest", label:"过高", color:"#ef4444"};
  if (value > 70) return {tone:"warm", label:"偏高", color:"#ef4444"};
  if (value > 30) return {tone:"neutral", label:"适中", color:"#f97316"};
  if (value > 10) return {tone:"cold", label:"偏低", color:"#22c55e"};
  return {tone:"coldest", label:"过低", color:"#16a34a"};
}

function levelBadge(value) {
  const lv = valuationLevel(value);
  return `<span class="iv-temperature iv-${lv.tone}">${lv.label}</span>`;
}

function valuationGuide() {
  return `<details class="iv-guide">
    <summary>
      <div class="iv-guide-teaser">
        <strong>💡 指数估值怎么看？</strong>
        <span>估值是用来表现指数性价比的指标，最常用的估值指标有“PE(市盈率)”和“PB(市净率)”…</span>
      </div>
      <span class="iv-guide-more"></span>
    </summary>
    <div class="iv-guide-body">
      <p>估值是用来表现指数性价比的指标，最常用的估值指标有“PE(市盈率)”和“PB(市净率)”。PE适合于盈利相对稳定、周期性较弱的行业，如医药、食品饮料等；PB适合于流动性资产比较高的周期性行业，如银行、钢铁、煤炭、猪肉等。</p>
      <h3>1. 如何判断哪些指数适用于PE或PB？</h3>
      <p>我们会判断某个行业是否属于周期性行业，这类指数推荐看PB指标。注意：周期性行业的判断有一定的主观性，判断仅供参考，不构成投资建议。</p>
      <h3>2. 估值高低怎么看？</h3>
      <ul class="iv-guide-levels">
        <li><span class="iv-zone-pill"><i style="background:#ef4444"></i><b style="color:#dc2626">过高</b></span><span>百分位 &gt; 90%</span></li>
        <li><span class="iv-zone-pill"><i style="background:#f87171"></i><b style="color:#ef4444">偏高</b></span><span>70% &lt; 百分位 ≤ 90%</span></li>
        <li><span class="iv-zone-pill"><i style="background:#f97316"></i><b style="color:#ea580c">适中</b></span><span>30% &lt; 百分位 ≤ 70%</span></li>
        <li><span class="iv-zone-pill"><i style="background:#4ade80"></i><b style="color:#16a34a">偏低</b></span><span>10% &lt; 百分位 ≤ 30%</span></li>
        <li><span class="iv-zone-pill"><i style="background:#16a34a"></i><b style="color:#15803d">过低</b></span><span>百分位 ≤ 10%</span></li>
      </ul>
      <p>PE百分位代表当前PE在选定区间所处的水平，例如：PE百分位为10%，表示只有10%的时候比当前市盈率低。PB百分位同理。</p>
      <h3>3. 数据说明</h3>
      <p>PE指市盈率(TTM)，PE(TTM) = Σ成分股总市值 / Σ成分股归母净利润(TTM)。数值越低，一般认为估值越低。TTM是指截至最近的连续12个月数据。</p>
      <p>PB指市净率(LF)，PB(LF) = Σ成分股总市值 / Σ成分股净资产(LF)。数值越低，一般认为估值越低。LF是指最近一期财报数据。</p>
    </div>
  </details>`;
}

function quantile(sorted, p) {
  if (!sorted.length) return null;
  if (sorted.length === 1) return sorted[0];
  const idx = p * (sorted.length - 1);
  const lo = Math.floor(idx), hi = Math.ceil(idx);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
}

function percentileOf(sorted, val) {
  if (!sorted.length || val == null) return null;
  let below = 0;
  for (let i = 0; i < sorted.length; i++) {
    if (sorted[i] < val) below++;
    else break;
  }
  return (below / sorted.length) * 100;
}

function weekOf(date) {
  const day = new Date(date + "T00:00:00Z");
  day.setUTCDate(day.getUTCDate() - (day.getUTCDay() + 6) % 7);
  return day.toISOString().slice(0,10);
}

function rank(value) {
  if (value == null) return "—";
  const [tone] = temperature(value);
  return `<div class="iv-rank iv-${tone}">
    <span class="iv-rank-track" aria-hidden="true"><span style="width:${value}%"></span></span>
    <span class="iv-rank-text">${percent(value)}</span>
  </div>`;
}

function badge(value) {
  const [tone, label] = temperature(value);
  return `<span class="iv-temperature iv-${tone}">${label}</span>`;
}

function miniBadge(value) {
  if (value == null) return "";
  const [tone, label] = temperature(value);
  return `<span class="iv-mini-badge iv-${tone}">${label}</span>`;
}

function methodology(csiSource, scope = "mainland") {
  const mainland = `<p class="iv-note"><a href="${csiSource}">中证指数官网</a>提供其覆盖指数的 PE-TTM 和日收盘点位。中证 PE 分位以最近 2,430 个有效交易日为上限，
    至少 1,458 个观察值后计算。分位表示窗口内历史 PE 严格低于当前值的比例，走势图按周取样。</p>
    <p class="iv-note">部分指标采用<a href="https://xushilu.com/valuation">平安估值数据</a>，分位按过去最多 10 年的可用周样本计算，至少需要 52 个历史周样本。各指标的来源和数据日见详情。</p>
    <p class="iv-note">PE-TTM、PB、分位和 ROE 优先采用<a href="https://danjuanfunds.com/article/337.html">雪球基金估值快照</a>。雪球曲线从本地首次保存快照起累计。其他来源及日期在估值列和详情中标注。</p>
    <p class="iv-note">最新价和当日涨跌优先采用腾讯财经或东方财富行情，单元格标注各自的时间和来源。东方财富主力净流入为大单与超大单的日内累计净额。成交额按行情原币展示，来源未返回的字段留空。</p>
    <p class="iv-note">迷你走势和区间涨跌幅使用指数收盘点位，黄金使用 ETF 场内收盘价。今年以来以上年最后一个交易日为基准。近 1 周、1 月、3 月分别回看 7、30、90 个自然日，近 1 年回看上年同日，均取基准日当日或之前最近交易日的收盘。</p>
    <p class="iv-note">月末 PB 估算使用<a href="${csiSource}">中证公布的成分权重</a>和<a href="https://data.eastmoney.com/gzfx/">东方财富同日个股 PB</a>计算加权调和平均数。使用有效正值，权重覆盖不足 95% 时留空。
    估算分位以最近十年的同口径月末样本计算，至少需要 72 期。</p>`;
  const hongKong = `<p class="iv-note">港股及跨境主题按标的指数展示估值。ETF 代码用于标识跟踪产品。</p>
    <p class="iv-note">有雪球快照时优先显示其估值和分位。其他周频分位表示过去最多 10 年内严格低于当期估值的有效周样本比例，至少需要 52 个历史周样本。
    各指标的数据来源、日期和实际历史覆盖见指数详情。</p>`;
  return `<details class="iv-panel iv-method">
    <summary>估值口径与数据来源</summary>
    ${scope === "hongKong" ? "" : mainland}
    ${scope === "mainland" ? "" : hongKong}
    <p class="iv-note">PB 缺失分位时可采用<a href="https://xushilu.com/valuation">Balanced Portfolio 的平安估值历史</a>。每周取最后一个有效估值，分位为过去最多 10 年中严格低于当期的周样本比例，至少需要 52 个此前有效周样本。也可直接采用<a href="https://www.jiucaishuo.com/indicators?tab=index">韭圈儿</a>发布的同日 PB 和历史分位。</p>
    <p class="iv-note">ROE 优先采用雪球基金、其次为韭圈儿发布的原值。两者均缺时，用同一指数、同一数据源及日期的 PB ÷ 滚动 PE × 100% 估算隐含 ROE，表中标注「平安估算」或「中证月报估算」和数据日。</p>
    <p class="iv-note">PE 温度按分位划分。0% 至 10% 为极冷，10% 至 30% 为偏冷，30% 至 70% 为中性，70% 至 90% 为偏热，90% 及以上为极热。历史分位仅描述估值位置。</p>
  </details>`;
}

const valuationSources = {danjuan:"雪球基金", csi:"中证指数", balanced:"平安数据", jiucai:"韭圈儿", estimate:"月末估算"};
const metricSources = {danjuan:"雪球基金历史分位", csi:"中证指数估值分位", balanced:"平安数据周样本分位",
  jiucai:"韭圈儿发布的历史分位", estimate:"同口径月末样本分位"};
const roeSources = {
  danjuan:["雪球基金", "估值快照发布的 ROE 原值"],
  jiucai:["韭圈儿", "估值快照发布的 ROE 原值"],
  "balanced-implied":["平安估算", "隐含 ROE = 同一指数同日的平安 PB ÷ PE-TTM × 100%"],
  "csi-factsheet-implied":["中证月报估算", "隐含 ROE = 同一份中证指数月报的市净率 ÷ 滚动市盈率 × 100%"],
};

function pbPercentileNote(index) {
  if (index.pbPct == null) return index.pb == null ? "暂无可核验的 PB" : "暂无可核验的同口径历史分位";
  const source = metricSources[index.pbSource] || "历史分位";
  const span = index.pbPctStart ? ` · 样本自 ${index.pbPctStart} 起` : "";
  return `${source} · ${index.pbDate}${span}`;
}

function roeLabel(index) {
  if (index.roe == null) return "";
  const [name, method] = roeSources[index.roeSource || "danjuan"];
  const source = index.roeSourceUrl ? `<a href="${index.roeSourceUrl}">${name}</a>` : name;
  return `<span title="${name} · ${index.roeDate} · ${method}">${number(index.roe, 2)}%</span> <small>${source} · ${index.roeDate}</small>`;
}

const marketSources = {
  tencent:"腾讯财经", eastmoney:"东方财富", "csi-close":"中证指数收盘", "cni-close":"国证指数收盘"
};

function direction(value) {
  return value > 0 ? "up" : value < 0 ? "down" : "flat";
}

function signedPercent(value, daily = false) {
  if (value == null) return '<span class="iv-empty">—</span>';
  return `<span class="iv-return iv-return-${direction(value)}${daily ? " iv-daily-change" : ""}">${value > 0 ? "+" : ""}${number(value, 2)}%</span>`;
}

function marketAmount(value, currency) {
  if (value == null) return "—";
  const large = Math.abs(value) >= 1e8;
  return number(value / (large ? 1e8 : 1e4)) + (large ? "亿" : "万") + (currency === "HKD" ? "港元" : "");
}

function priceCells(index) {
  const date = index.quoteDate || index.priceDate;
  const time = index.quoteTime?.slice(0, 5) || "收盘";
  const name = marketSources[index.quoteSource || index.closeSource] || "指数收盘";
  const quoteTitle = date ? ` title="${name} · ${date} ${time}"` : "";
  return `
    <td class="iv-market-price"${quoteTitle}>
      <span class="iv-return iv-return-${direction(index.changePct)}">${number(index.latestPrice, index.priceOnly ? 3 : 2)}</span>
      ${date ? `<small><time datetime="${date}">${date.slice(5)} ${time}</time></small>` : ""}
    </td>
    <td${quoteTitle}>${signedPercent(index.changePct, true)}</td>`;
}

function tradingActivityCells(index) {
  const date = index.quoteDate || index.priceDate;
  const name = marketSources[index.quoteSource || index.closeSource] || "指数收盘";
  const flowTitle = index.flowDate ? ` title="东方财富 · ${index.flowDate} · 大单与超大单净额"` : "";
  return `
    <td${flowTitle}><span class="iv-return iv-return-${direction(index.mainFlow)}">${marketAmount(index.mainFlow)}</span>
      ${index.flowDate && index.flowDate !== date ? `<small>${index.flowDate.slice(5)}</small>` : ""}</td>
    <td title="${marketSources[index.amountSource] || name}${date ? " · " + date : ""}">${marketAmount(index.amount, index.currency)}</td>
    <td title="${marketSources[index.turnoverRateSource] || name}${date ? " · " + date : ""}">${index.turnoverRate == null ? "—" : number(index.turnoverRate) + "%"}</td>`;
}

function drawSparklines(tableBody, indices) {
  const trends = new Map(indices.map(index => [index.slug, index.trend]));
  tableBody.querySelectorAll("canvas[data-trend]").forEach(canvas => {
    const values = trends.get(canvas.dataset.trend);
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (!width || !height) return;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    const context = canvas.getContext("2d");
    if (!context) return;
    context.setTransform(scale, 0, 0, scale, 0, 0);
    const change = values.at(-1) - values[0];
    const color = change > 0 ? "#eb5252" : change < 0 ? "#48b14a" : "#7d7d7d";
    const min = Math.min(...values), span = Math.max(...values) - min;
    const points = values.map((value, i) => [
      2 + (width - 4) * i / (values.length - 1),
      span ? height - 4 - (height - 8) * (value - min) / span : height / 2
    ]);
    const trace = () => {
      context.beginPath();
      context.moveTo(...points[0]);
      points.slice(1).forEach(point => context.lineTo(...point));
    };
    trace();
    context.lineTo(width - 2, height);
    context.lineTo(2, height);
    context.closePath();
    const shade = context.createLinearGradient(0, 0, 0, height);
    shade.addColorStop(0, color + "28");
    shade.addColorStop(1, color + "00");
    context.fillStyle = shade;
    context.fill();
    trace();
    context.strokeStyle = color;
    context.lineWidth = 1.5;
    context.lineJoin = "round";
    context.stroke();
  });
}

function renderList(baseIndices) {
  let indices = baseIndices;
  const columns = [
    [["latestPrice", "最新价"]], [["changePct", "涨跌幅"]], [["returnYtd", "今年以来"]], [["pePct", "估值水平"]], [["pe", "PE-TTM"], ["pePct", "分位", "PE 分位"]],
    [["pb", "PB"], ["pbPct", "分位", "PB 分位"]], [["roe", "ROE"]],
    [["return1w", "近1周"]], [["return1m", "近1月"]], [["return3m", "近3月"]], [["return1y", "近1年"]],
    [["mainFlow", "主力净流入"]], [["amount", "成交额"]], [["turnoverRate", "换手率"]],
    [["peDate", "估值来源", "估值数据日"]]
  ];
  const categories = ["全部", "宽基", "行业", "港股", "风格"];
  const counts = new Map(categories.map(key => [
    key, indices.filter(index => key === "全部" || index.category === key).length
  ]));
  const categoryNames = {"行业":"行业主题", "风格":"风格策略"};
  const label = category => categoryNames[category] || category;
  const sortHeader = ([key, name, description]) => `<button type="button" data-sort="${key}" aria-label="按${description || name}排序">${name}<span aria-hidden="true">↕</span></button>`;
  const metricCell = (index, key) => `<td class="iv-table-metric"${key === "pb" ? ` title="${pbPercentileNote(index)}"` : ""}>
    <div class="iv-multiple">${number(index[key])}</div>
    <div class="iv-table-rank">${rank(index[key + "Pct"])}</div></td>`;
  const sourceLine = (source, day) => source && day
    ? `<span>${valuationSources[source]} <time datetime="${day}">${day}</time></span>`
    : '<span class="iv-empty">—</span>';

  root.innerHTML = `
    <header class="iv-heading iv-list-heading">
      <div><h1>指数估值</h1><p>指数行情 · 日终估值与长期表现</p></div>
      <div class="iv-list-actions">
        <a class="feature-link feature-value" href="/qdii/">
          <svg viewBox="0 0 32 32" aria-hidden="true">
            <path d="M5 24L25 5M4 28h24M10 4a4 4 0 1 0 0 8 4 4 0 1 0 0-8M22 16a4 4 0 1 0 0 8 4 4 0 1 0 0-8"/>
          </svg>
          纳指100 / 标普500 · 溢价与额度
        </a>
        <a class="feature-link feature-radar" href="/quant-radar/">
          <svg viewBox="0 0 32 32" aria-hidden="true">
            <circle cx="16" cy="16" r="14"/>
            <circle cx="16" cy="16" r="8" opacity=".55"/>
            <path d="M2 16h28M16 2v28" opacity=".32"/>
            <g class="radar-sweep">
              <path d="M16 16V2a14 14 0 0 1 12 7Z" fill="currentColor" fill-opacity=".32" stroke="none"/>
              <path d="M16 16 28 9"/>
            </g>
            <circle cx="22" cy="12" r="2" fill="white" stroke="none"/>
            <circle cx="9" cy="23" r="1.7" fill="currentColor" stroke="none"/>
          </svg>
          机会雷达
        </a>
        <a class="iv-utility" href="/a-share-pe-valuation-report.html">A 股估值回测</a>
      </div>
    </header>
    <section class="iv-panel iv-board">
      <div class="iv-table-controls">
        <div class="iv-filter" role="group" aria-label="指数分类">
          ${categories.filter(key => counts.get(key)).map(key => `<button type="button" data-category="${key}"
            aria-pressed="${key === "全部"}">${label(key)} <span>${counts.get(key)}</span></button>`).join("")}
        </div>
        <span class="iv-count" role="status"></span>
      </div>
      <div class="iv-banner" role="note">本页展示各指数最新行情、PE/PB 历史分位与长期阶段表现；估值温度按历史分位划分为极冷、偏冷、中性、偏热、极热五档，仅供参考。</div>
      <div class="iv-table-wrap" tabindex="0" role="region" aria-label="指数估值表">
        <table class="iv-table">
          <thead><tr>
            <th scope="col" class="iv-table-identity">指数</th>
            <th scope="col" class="iv-trend-cell">近1月走势</th>
            ${columns.map(column => `<th scope="col">${column.map(sortHeader).join('<span class="iv-sort-divider" aria-hidden="true">/</span>')}</th>`).join("")}
          </tr></thead>
          <tbody></tbody>
        </table>
      </div>
    </section>
    ${methodology("https://www.csindex.com.cn/", "all")}`;

  const tableBody = root.querySelector("tbody");
  const sortButtons = [...root.querySelectorAll("[data-sort]")];
  let category = "全部";
  let activeSort = null;
  let ascending = false;
  let visible = [];

  function rows() {
    visible = indices.filter(index => category === "全部" || index.category === category);
    if (activeSort) {
      const key = activeSort.dataset.sort;
      visible.sort((left, right) => {
        const a = left[key], b = right[key];
        if (a == null || b == null) return Number(a == null) - Number(b == null);
        return (typeof a === "string" ? a.localeCompare(b) : a - b) * (ascending ? 1 : -1);
      });
    }
    tableBody.innerHTML = visible.map(index => `<tr>
      <th scope="row" class="iv-table-identity">
        <a class="iv-index-link" href="/index/${index.slug}/">${index.name}</a>
        <div class="iv-index-meta">${miniBadge(index.pePct)}<span>${index.priceOnly ? "ETF " : ""}${index.code}${index.etfCode ? ` · ETF ${index.etfCode}` : ""}</span></div>
      </th>
      <td class="iv-trend-cell">
        ${index.trend?.length > 1 ? `<canvas data-trend="${index.slug}" class="iv-sparkline"
          role="img" aria-label="${index.name}近1月收盘走势图，数据截至 ${index.priceDate}"></canvas>` : "—"}
      </td>
      ${priceCells(index)}
      <td>${signedPercent(index.returnYtd)}</td>
      <td>${badge(index.pePct)}</td>
      ${metricCell(index, "pe")}${metricCell(index, "pb")}
      <td>${roeLabel(index) || '<span class="iv-empty">—</span>'}</td>
      <td>${signedPercent(index.return1w)}</td>
      <td>${signedPercent(index.return1m)}</td>
      <td>${signedPercent(index.return3m)}</td>
      <td>${signedPercent(index.return1y)}</td>
      ${tradingActivityCells(index)}
      <td class="iv-table-source">${sourceLine(index.peSource, index.peDate)}
        ${index.pbDate && (index.pbSource !== index.peSource || index.pbDate !== index.peDate)
          ? `<small>PB ${sourceLine(index.pbSource, index.pbDate)}</small>` : ""}
      </td>
    </tr>`).join("");
    root.querySelector(".iv-count").textContent = `${visible.length} 个指数`;
    for (const button of sortButtons) {
      button.closest("th").removeAttribute("aria-sort");
      button.querySelector("span").textContent = "↕";
      button.classList.toggle("iv-sort-active", button === activeSort);
    }
    if (activeSort) {
      activeSort.closest("th").setAttribute("aria-sort", ascending ? "ascending" : "descending");
      activeSort.querySelector("span").textContent = ascending ? "↑" : "↓";
    }
    drawSparklines(tableBody, visible);
  }

  root.querySelectorAll("[data-category]").forEach(button => {
    button.addEventListener("click", () => {
      category = button.dataset.category;
      root.querySelectorAll("[data-category]").forEach(tab =>
        tab.setAttribute("aria-pressed", tab === button));
      rows();
    });
  });
  for (const button of sortButtons) {
    button.addEventListener("click", () => {
      ascending = activeSort === button ? !ascending : false;
      activeSort = button;
      rows();
    });
  }
  rows();
  new ResizeObserver(() => drawSparklines(tableBody, visible)).observe(tableBody);

  let quotes = {}, flows = {};
  function updateRows() {
    indices = baseIndices.map(index => {
      const quote = quotes[index.slug];
      const current = quote && (!index.priceDate || quote.quoteDate >= index.priceDate);
      const flow = flows[index.slug];
      const sameOrNewerDay = flow && flow.flowDate >= ((current ? quote.quoteDate : index.priceDate) || "");
      return {...index, ...(current ? quote : {}), ...(sameOrNewerDay ? flow : {})};
    });
    rows();
  }

  let previousMarket = "";
  async function refreshMarket() {
    let delay = 20_000;
    if (!document.hidden) {
      try {
        const response = await fetch("/api/index-market");
        if (!response.ok) throw new Error("Index market data is unavailable");
        const market = await response.json();
        delay = market.updating ? 5_000 : delay;
        const snapshot = JSON.stringify([market.quotes, market.flows]);
        if (snapshot !== previousMarket) {
          previousMarket = snapshot;
          ({quotes, flows} = market);
          updateRows();
        }
      } catch {
        // The price and returns already rendered from verified closing data remain available.
      }
    }
    window.setTimeout(refreshMarket, delay);
  }
  refreshMarket();
  return nextIndices => {
    baseIndices = nextIndices;
    updateRows();
  };
}

const metrics = [
  {key:"pe", label:"PE", name:"市盈率", color:"#f96c24"},
  {key:"pb", label:"PB", name:"市净率", color:"#2f7cf6"}
];

function yearsSelectHtml(defaultVal = "5") {
  const choices = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 20];
  const opts = choices.map(y =>
    `<option value="${y}"${String(defaultVal) === String(y) ? " selected" : ""}>近 ${y} 年</option>`
  );
  opts.push(`<option value="all"${defaultVal === "all" ? " selected" : ""}>全部</option>`);
  return `<select class="iv-years-select" id="iv-years-select" aria-label="时间范围">${opts.join("")}</select>`;
}

function renderDetail(index) {
  const years = root.querySelector("#iv-years-select")?.value || "5";
  const activeMode = root.querySelector('[data-mode][aria-pressed="true"]')?.dataset.mode;
  const visibility = new Map([...root.querySelectorAll("[data-line]")].map(input => [input.dataset.line, input.checked]));
  const holdings = root.querySelector("#iv-holdings");
  const guideOpen = root.querySelector(".iv-guide")?.open;
  if (index.priceOnly) {
    document.title = `${index.name} ETF 行情 · 市场先生`;
    root.innerHTML = `
      <div class="iv-back"><a class="iv-utility" href="/indices/">← 指数估值</a></div>
      <div class="iv-heading"><div><h1>${index.name} ETF 行情</h1>
        <p>ETF ${index.code} · 收盘价 ${number(index.latestPrice, 3)} 元 · ${index.priceDate || "—"}</p>
        <p>跟踪标的为 <a href="${index.benchmarkSource}">${index.benchmark}</a>，PE、PB 和 ROE 不适用。</p>
      </div></div>
      <section class="iv-panel iv-chart">
        <div class="iv-chart-head">
          <h2 id="chart-heading">ETF 收盘价走势</h2>
          ${yearsSelectHtml(years)}
        </div>
        <div class="iv-chart-legend"></div>
        <div class="iv-plot">
          <canvas tabindex="0" role="img" aria-label="ETF 收盘价，按左右方向键查看数据点"></canvas>
          <div class="iv-tooltip" aria-live="polite" hidden></div>
        </div>
        <p class="iv-note" id="chart-sample"></p>
        <p class="iv-note">收盘价为腾讯财经的 ETF 场内价格，按周取样。</p>
      </section>`;
    return chart(index, undefined, visibility);
  }
  const hongKong = index.market === "HK";
  const notes = [];
  const historySources = {PE:index.peHistorySource, PB:index.pbHistorySource};
  const balanced = Object.keys(historySources).filter(key => historySources[key] === "balanced");
  const danjuan = Object.keys(historySources).filter(key => historySources[key] === "danjuan");
  const savedSnapshots = Object.keys(historySources).filter(key => historySources[key] === "danjuanSnapshot");
  if (historySources.PE === "csi" || index.referencePe?.source === "csi") {
    const metric = historySources.PE === "csi" ? "PE 估值" : "参考 PE 曲线";
    notes.push(`${metric}和收盘点位来自<a href="${index.csiSource}">中证指数</a>，按周取样。`);
  }
  if (balanced.length) {
    notes.push(`${balanced.join("、")} 曲线使用<a href="https://xushilu.com/valuation">Balanced Portfolio</a>公开的平安估值数据。分位按可用周样本计算。`);
  }
  if (danjuan.length) {
    notes.push(`${danjuan.join("、")} 曲线使用雪球基金历史估值，分位按过去最多 10 年的可用周样本计算，至少需要 52 个历史周样本。`);
  }
  if (savedSnapshots.length) {
    notes.push(`雪球 ${savedSnapshots.join("、")} 曲线按本地已保存的日终快照累计。`);
  }
  const snapshotCards = metrics.filter(metric => index[metric.key + "Source"] === "danjuan");
  if (snapshotCards.length) {
    notes.push(`顶部 ${snapshotCards.map(metric => metric.label).join("、")} 卡片使用<a href="https://danjuanfunds.com/djapi/index_eva/detail/${index.snapshotSymbol}">雪球基金</a>快照。`);
  }
  if (index.cniSource) {
    notes.push(`收盘点位来自<a href="${index.cniSource}">国证指数</a>。`);
  } else if (index.closeSource === "tencent") {
    notes.push(`收盘点位来自<a href="https://gu.qq.com/sh${index.code}/zs">腾讯财经</a>。`);
  }
  if (hongKong && historySources.PE !== "csi") {
    const priceSources = {
      hsi:['腾讯财经', 'https://gu.qq.com/hkHSI'],
      hstech:['东方财富', 'https://quote.eastmoney.com/gb/zsHSTECH.html'],
      h30533:['中证指数', index.csiSource]
    };
    const [label, url] = priceSources[index.slug] || [];
    if (url) notes.push(`收盘点位来自<a href="${url}">${label}</a>。`);
  }
  const codeLabel = index.etfCode ? `标的指数 ${index.code} · ETF ${index.etfCode}` :
    `${index.code}${index.indexSymbol ? ` · ${index.indexSymbol}` : ""}`;
  document.title = `${index.name}估值 · 市场先生`;
  const hasPeValues = index.peValues?.some(([, value]) => value != null);
  const hasPbValues = index.pbValues?.some(([, value]) => value != null);
  const availableModes = [hasPeValues && "peValue", hasPbValues && "pbValue", index.referencePe && "referencePe"];
  const defaultMode = activeMode && availableModes.includes(activeMode) ? activeMode : availableModes.find(Boolean) || "peValue";
  const defaultHeading = defaultMode === "peValue" ? "PE-TTM 走势" :
    (defaultMode === "pbValue" ? "PB 走势" : `${valuationSources[index.referencePe.source]} PE 参考走势`);
  root.innerHTML = `
    <div class="iv-back"><a class="iv-utility" href="/indices/">← 指数估值</a></div>
    <div class="iv-heading">
      <div><h1>${index.name}估值</h1>
        <p>${codeLabel} · ${index.category} · PE 数据日 ${index.peDate || "—"}
        · 收盘点位 ${number(index.close)}${index.closeDate && index.closeDate !== index.peDate ? `（${index.closeDate}）` : ""}</p>
        ${index.benchmark ? `<p>${index.benchmark}</p>` : ""}
        ${index.roe == null ? "" : `<p>ROE ${roeLabel(index)}</p>`}</div>
    </div>
    <div class="iv-cards">
      ${metrics.map(({key, label, name, color}) => `<article class="iv-panel iv-card" style="--iv-series:${color}">
        <h2>${label} · ${name}</h2>
        <div class="iv-metric"><span><strong>${number(index[key])}</strong>${index[key] == null ? "" : " 倍"}</span>
          ${levelBadge(index[key + "Pct"])}</div>
        <p class="iv-meta">${key === "pb" ? pbPercentileNote(index) : index[key] == null ? "暂无数据" : index[key + "Pct"] == null
          ? "历史分位样本不足" : metricSources[index[key + "Source"]] || "可用历史分位"}</p>
        ${index[key + "Pct"] == null ? "" : rank(index[key + "Pct"])}
        <p class="iv-meta">${valuationSources[index[key + "Source"]] || "数据日"} · ${index[key + "Date"] || "—"}
        ${index[key + "Coverage"] == null ? "" : ` · 月末估算 · 权重覆盖 ${percent(index[key + "Coverage"])}`}</p>
      </article>`).join("")}
    </div>
    <section class="iv-panel iv-chart">
      <div class="iv-chart-head">
        <h2 id="chart-heading">${defaultHeading}</h2>
        <div class="iv-mode" role="group" aria-label="走势指标">
          <button type="button" data-mode="peValue" aria-pressed="${defaultMode === "peValue"}">PE-TTM</button>
          ${hasPbValues ? `<button type="button" data-mode="pbValue" aria-pressed="${defaultMode === "pbValue"}">PB</button>` : ""}
          ${index.referencePe ? `<button type="button" data-mode="referencePe" aria-pressed="${defaultMode === "referencePe"}">${valuationSources[index.referencePe.source]} PE 参考</button>` : ""}
        </div>
        <div class="iv-mode" role="group" aria-label="时间范围">
          ${yearsSelectHtml(years)}
        </div>
      </div>
      <div class="iv-chart-summary" id="chart-summary"></div>
      <div class="iv-chart-legend"></div>
      <div class="iv-plot">
        <canvas tabindex="0" role="img" aria-label="估值时间序列，按左右方向键查看数据点"></canvas>
        <div class="iv-tooltip" aria-live="polite" hidden></div>
      </div>
      <p class="iv-note" id="chart-sample"></p>
      ${notes.length ? `<p class="iv-note">${notes.join("")}</p>` : ""}
      ${valuationGuide()}
    </section>
    <section class="iv-panel iv-holdings" id="iv-holdings">
      <div class="iv-holdings-head">
        <div class="iv-holdings-title">
          <h2>持仓股列表</h2>
          <span class="iv-holdings-badge" id="iv-holdings-badge">加载中…</span>
        </div>
        <div class="iv-holdings-meta" id="iv-holdings-meta"></div>
      </div>
      <div id="iv-holdings-body" class="iv-holdings-status">正在拉取成分股权重与实时行情估值…</div>
    </section>
    ${methodology(index.csiSource, hongKong ? "hongKong" : "mainland")}`;
  root.querySelector(".iv-guide").open = Boolean(guideOpen);
  if (holdings) root.querySelector("#iv-holdings").replaceWith(holdings);
  else loadHoldings(index);
  return chart(index, defaultMode, visibility);
}

function loadHoldings(index) {
  const sec = root.querySelector("#iv-holdings");
  const badgeEl = root.querySelector("#iv-holdings-badge");
  const metaEl = root.querySelector("#iv-holdings-meta");
  const bodyEl = root.querySelector("#iv-holdings-body");
  if (!sec || !bodyEl) return;

  const mktLabel = {HK:"HK", US:"US", SH:"沪", SZ:"深", BJ:"北"};
  const cols = [
    {key:"weight", label:"持仓占比"},
    {key:"price", label:"最新价"},
    {key:"changePct", label:"涨跌幅"},
    {key:"pe", label:"市盈率"},
    {key:"peDyn", label:"市盈率(动)"},
    {key:"pb", label:"市净率"},
    {key:"mcap", label:"总市值"}
  ];

  fetch(`/api/index-holdings/${index.slug}`)
    .then(r => r.json().then(j => ({ok: r.ok, data: j})))
    .then(({ok, data}) => {
      if (!ok || !data || !Array.isArray(data.items) || !data.items.length) {
        badgeEl.textContent = "暂无持仓";
        bodyEl.className = "iv-holdings-status";
        bodyEl.textContent = data?.error || "该指数暂无公开成分股权重数据。";
        return;
      }

      const rawItems = data.items;
      let sortKey = "weight";
      let sortAsc = false;
      let shown = 10;

      const top10Sum = rawItems.slice(0, 10).reduce((s, it) => s + (Number(it.weight) || 0), 0);
      badgeEl.textContent = `前 ${Math.min(10, rawItems.length)} 大占比 ${number(top10Sum, 1)}% · 收录 ${rawItems.length}${data.totalCount > rawItems.length ? ` / 共 ${data.totalCount}` : ""} 只`;
      const metaParts = [];
      if (data.source) {
        metaParts.push(data.sourceUrl
          ? `<a href="${data.sourceUrl}" target="_blank" rel="noopener">${data.source}</a>`
          : data.source);
      }
      if (data.date) metaParts.push(`权重日 ${data.date}`);
      if (data.updatedAt) metaParts.push(`行情 ${data.updatedAt}`);
      metaEl.innerHTML = metaParts.join(" · ");

      function fmtPrice(it) {
        if (it.price == null) return '<span class="iv-hold-muted">—</span>';
        const digits = it.market === "HK" ? 3 : 2;
        return number(it.price, digits);
      }
      function fmtChg(v) {
        if (v == null) return '<span class="iv-hold-muted">—</span>';
        return `${v > 0 ? "+" : ""}${number(v, 2)}%`;
      }
      function fmtRatio(v) {
        if (v == null) return '<span class="iv-hold-muted">—</span>';
        return number(v, 2);
      }
      function fmtMcap(it) {
        const v = it.mcap;
        if (v == null || v <= 0) return '<span class="iv-hold-muted">—</span>';
        const cur = it.currency === "HKD" ? "港元" : (it.currency === "USD" ? "美元" : "");
        if (v >= 10000) return `${number(v / 10000, 2)}万亿${cur}`;
        return `${number(v, 2)}亿${cur}`;
      }
      function priceTone(v) {
        if (v == null || v === 0) return "";
        return v > 0 ? "iv-hold-up" : "iv-hold-down";
      }

      function renderTable() {
        const sorted = [...rawItems].sort((a, b) => {
          const av = a[sortKey], bv = b[sortKey];
          if (av == null && bv == null) return 0;
          if (av == null) return 1;
          if (bv == null) return -1;
          return (av - bv) * (sortAsc ? 1 : -1);
        });
        const visible = sorted.slice(0, shown);
        const remain = sorted.length - visible.length;

        const thead = `<thead><tr>
          <th>名称/代码</th>
          ${cols.map(c => {
            const active = sortKey === c.key;
            const arrow = active ? (sortAsc ? "↑" : "↓") : "↕";
            return `<th><button type="button" data-hsort="${c.key}" class="${active ? "is-sort" : ""}">${c.label}<span aria-hidden="true">${arrow}</span></button></th>`;
          }).join("")}
        </tr></thead>`;

        const tbody = `<tbody>${visible.map(it => {
          const tone = priceTone(it.changePct);
          const tag = mktLabel[it.market] || it.market;
          const link = `/financial-tracker/?q=${encodeURIComponent(it.trackerQ || it.name)}`;
          return `<tr>
            <td>
              <a class="iv-hold-name" href="${link}" title="查看 ${it.name} 财报跟踪与利润桑基图">${it.name}</a>
              <span class="iv-hold-sub"><span class="iv-mkt-tag iv-mkt-${it.market}">${tag}</span>${it.code}</span>
            </td>
            <td class="iv-hold-wt">${number(it.weight, 2)}%</td>
            <td class="${tone}">${fmtPrice(it)}</td>
            <td class="${tone}">${fmtChg(it.changePct)}</td>
            <td>${fmtRatio(it.pe)}</td>
            <td>${fmtRatio(it.peDyn)}</td>
            <td>${fmtRatio(it.pb)}</td>
            <td>${fmtMcap(it)}</td>
          </tr>`;
        }).join("")}</tbody>`;

        let foot = "";
        if (remain > 0 || shown > 10) {
          const nextStep = Math.min(10, remain);
          foot = `<div class="iv-holdings-foot">
            ${remain > 0 ? `<button type="button" class="iv-hold-more-btn" id="iv-hold-more">加载更多（再显示 ${nextStep} 只 · 已展示 ${visible.length}/${sorted.length}）</button>` : ""}
            ${shown > 10 ? '<button type="button" class="iv-hold-collapse-btn" id="iv-hold-collapse">收起至前 10</button>' : ""}
          </div>`;
        }

        bodyEl.className = "";
        bodyEl.innerHTML = `<div class="iv-holdings-wrap"><table class="iv-holdings-table">${thead}${tbody}</table></div>${foot}`;

        bodyEl.querySelectorAll("[data-hsort]").forEach(btn => {
          btn.addEventListener("click", () => {
            const k = btn.dataset.hsort;
            if (sortKey === k) sortAsc = !sortAsc;
            else { sortKey = k; sortAsc = false; }
            renderTable();
          });
        });
        const moreBtn = bodyEl.querySelector("#iv-hold-more");
        if (moreBtn) {
          moreBtn.addEventListener("click", () => {
            shown = Math.min(sorted.length, shown + 10);
            renderTable();
          });
        }
        const collapseBtn = bodyEl.querySelector("#iv-hold-collapse");
        if (collapseBtn) {
          collapseBtn.addEventListener("click", () => {
            shown = 10;
            renderTable();
          });
        }
      }

      renderTable();
    })
    .catch(() => {
      badgeEl.textContent = "加载失败";
      bodyEl.className = "iv-holdings-status";
      bodyEl.textContent = "持仓股列表暂时无法加载，请稍后刷新重试。";
    });
}

function chart(index, initialMode, visibility) {
  const canvas = root.querySelector("canvas");
  const context = canvas.getContext("2d");
  const tooltip = root.querySelector(".iv-tooltip");
  const legend = root.querySelector(".iv-chart-legend");
  const summaryEl = root.querySelector("#chart-summary");
  const sample = root.querySelector("#chart-sample");
  const yearsSelect = root.querySelector("#iv-years-select");
  const hongKong = index.market === "HK";
  const priceOnly = index.priceOnly;
  const price = {
    key:"close", label:priceOnly ? "ETF 收盘价" : "收盘点位（右轴）",
    color:priceOnly ? "#ac542c" : "#8c8c8c", points:index.closeHistory,
    format:priceOnly ? value => number(value, 3) + " 元" : number
  };
  const valueLines = [
    {
      key:"peValue", metricKey:"pe", label:"PE-TTM", shortLabel:"PE", color:"#f96c24",
      points:index.peValues || [], fullPctMap:new Map((index.peHistory || []).filter(([,v]) => v != null)),
      format:v => number(v) + " 倍"
    },
    {
      key:"pbValue", metricKey:"pb", label:"PB", shortLabel:"PB", color:"#2f7cf6",
      points:index.pbValues || [], fullPctMap:new Map((index.pbHistory || []).filter(([,v]) => v != null)),
      format:v => number(v) + " 倍"
    }
  ];
  if (index.referencePe) valueLines.push({
    key:"referencePe", metricKey:"pe", label:`${valuationSources[index.referencePe.source]} PE 参考`, shortLabel:"参考PE",
    color:"#8261a6", points:index.referencePe.values, fullPctMap:new Map(),
    format:value => number(value) + " 倍"
  });
  const allDates = [...valueLines.map(line => line.points), index.closeHistory].flatMap(points => points.map(([d]) => d));
  const latest = allDates.sort().at(-1);
  let mode = priceOnly ? "close" : (initialMode || "peValue");
  let years = yearsSelect.value;
  const rangeLabel = () => years === "all" ? "全部" : `近 ${years} 年`;
  let selected = null;
  let view = null;
  const hidden = new Set(hongKong || priceOnly ? [] : ["close"]);
  for (const [key, shown] of visibility) {
    if (shown) hidden.delete(key);
    else hidden.add(key);
  }
  const options = () => priceOnly ? [price] :
    [...valueLines.filter(line => line.key === mode), price];

  function clearSelection() {
    selected = null;
    tooltip.hidden = true;
  }

  function buildLegend() {
    const checkboxes = options().map(line => {
      const swatch = !priceOnly && line.key === mode ? '<span class="iv-swatch-grad" aria-hidden="true"></span>' : "";
      return `<label style="--iv-series:${line.color}"><input type="checkbox" data-line="${line.key}"
      ${line.points.length && !hidden.has(line.key) ? "checked" : ""} ${line.points.length ? "" : 'disabled title="暂无历史数据"'}>${swatch}${line.label}</label>`;
    }).join("");
    const zoneLegend = priceOnly ? "" : `<div class="iv-zone-legend" aria-label="估值分位色带">
      <span class="iv-zone-pill"><i style="background:#ef4444"></i>过高(&gt;90%)</span>
      <span class="iv-zone-pill"><i style="background:#f87171"></i>偏高(70~90%)</span>
      <span class="iv-zone-pill"><i style="background:#f97316"></i>适中(30~70%)</span>
      <span class="iv-zone-pill"><i style="background:#4ade80"></i>偏低(10~30%)</span>
      <span class="iv-zone-pill"><i style="background:#16a34a"></i>过低(≤10%)</span>
    </div>`;
    legend.innerHTML = `<div class="iv-chart-legend-left">${checkboxes}</div>${zoneLegend}`;
    legend.querySelectorAll("input").forEach(input => {
      input.addEventListener("change", () => {
        if (input.checked) hidden.delete(input.dataset.line);
        else hidden.add(input.dataset.line);
        clearSelection();
        draw();
      });
    });
  }

  function updateSummary(valLine, sortedVals) {
    if (!summaryEl || priceOnly || !valLine) return;
    const available = valLine.points.filter(([, v]) => v != null);
    const lastPt = available.at(-1);
    const curVal = valLine.key !== "referencePe" && index[valLine.metricKey] != null
      ? index[valLine.metricKey]
      : (lastPt ? lastPt[1] : null);
    const curDate = valLine.key !== "referencePe" && index[valLine.metricKey + "Date"]
      ? index[valLine.metricKey + "Date"]
      : (lastPt ? lastPt[0] : "");
    const winPct = curVal != null && sortedVals.length >= 12 ? percentileOf(sortedVals, curVal) : null;
    const allSorted = available.map(([, v]) => v).sort((a, b) => a - b);
    const allPct = valLine.key !== "referencePe" && index[valLine.metricKey + "Pct"] != null
      ? index[valLine.metricKey + "Pct"]
      : (curVal != null && allSorted.length >= 12 ? percentileOf(allSorted, curVal) : null);
    const winLv = valuationLevel(winPct);
    const allLv = valuationLevel(allPct);
    const shortDt = curDate ? curDate.slice(5) + " 更新" : "最新";
    summaryEl.innerHTML = `
      <div class="iv-chart-stat">
        <strong>${curVal == null ? "—" : number(curVal)}</strong>
        <small>${valLine.shortLabel}（${shortDt}）</small>
      </div>
      <div class="iv-chart-stat">
        <strong style="color:${winLv.color}">${winPct == null ? "—" : number(winPct, 2) + "%"}${winPct == null ? "" : ` · ${winLv.label}`}</strong>
        <small>${rangeLabel()}${valLine.shortLabel}百分位</small>
      </div>
      <div class="iv-chart-stat">
        <strong style="color:${allLv.color}">${allPct == null ? "—" : number(allPct, 2) + "%"}${allPct == null ? "" : ` · ${allLv.label}`}</strong>
        <small>全部/10年${valLine.shortLabel}百分位</small>
      </div>`;
  }

  function draw() {
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (width === 0 || height === 0) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.font = '11px "Alibaba Sans", -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif';
    context.fillStyle = "#7d7d7d";
    let cutoff = "";
    if (years !== "all") {
      const cutoffDate = latest ? new Date(latest + "T00:00:00Z") : new Date();
      cutoffDate.setUTCFullYear(cutoffDate.getUTCFullYear() - Number(years));
      cutoff = cutoffDate.toISOString().slice(0,10);
    }
    const left = 48, top = 14, right = width - (hidden.has("close") ? 14 : 56), bottom = height - 30;
    const lines = options()
      .filter(line => !hidden.has(line.key))
      .map(line => {
        const points = line.points.filter(([date]) => date >= cutoff);
        const available = points.filter(([,value]) => value != null);
        return {...line, points, byDate:new Map(available),
          byWeek:new Map(available.map(point => [weekOf(point[0]), point]))};
      });
    const activeValLine = lines.find(line => line.key === mode);
    const sortedVals = activeValLine ? [...activeValLine.byDate.values()].sort((a, b) => a - b) : [];
    const hasBands = !priceOnly && sortedVals.length >= 12;
    const q10 = hasBands ? quantile(sortedVals, 0.10) : null;
    const q30 = hasBands ? quantile(sortedVals, 0.30) : null;
    const q70 = hasBands ? quantile(sortedVals, 0.70) : null;
    const q90 = hasBands ? quantile(sortedVals, 0.90) : null;

    updateSummary(valueLines.find(l => l.key === mode), sortedVals);

    const dates = [...new Set(lines.flatMap(line => [...line.byDate.keys()]))].sort();
    view = null;
    if (!dates.length) {
      context.fillText("所选指标在此区间暂无数据", left, 37);
      sample.textContent = "";
      return;
    }
    const first = dates[0], last = dates.at(-1);
    const start = Date.parse(first), span = Date.parse(last) - start;
    const x = date => span ? left + (Date.parse(date) - start) / span * (right - left) : (left + right) / 2;
    const ratios = sortedVals;
    const axisDigits = ratios.length && Math.max(...ratios) - Math.min(...ratios) < 6 ? 2 : (ratios.length && Math.max(...ratios) - Math.min(...ratios) < 25 ? 1 : 0);
    const minVal = ratios.length ? ratios[0] : 0;
    const maxVal = ratios.length ? ratios[ratios.length - 1] : 100;
    const pad = ratios.length ? Math.max((maxVal - minVal) * 0.06, axisDigits ? 0.05 : 0.5) : 0;
    const low = ratios.length ? Math.max(0, minVal - pad) : 0;
    const high = ratios.length ? Math.max(low + 0.1, maxVal + pad) : 100;
    const closes = lines.find(line => line.key === "close")?.points.map(([,v]) => v) || [];
    const closeLow = closes.length ? Math.floor(Math.min(...closes)) : 0;
    const closeHigh = closes.length ? Math.max(closeLow + 1, Math.ceil(Math.max(...closes))) : 1;
    const y = (value, key) => {
      const min = key === "close" ? closeLow : low;
      const max = key === "close" ? closeHigh : high;
      return bottom - (value - min) / (max - min) * (bottom - top);
    };

    // 1. 绘制 5 档估值百分位彩色背景区（过高 / 偏高 / 适中 / 偏低 / 过低）
    const clampY = py => Math.max(top, Math.min(bottom, py));
    if (hasBands) {
      const y90 = clampY(y(q90, mode));
      const y70 = clampY(y(q70, mode));
      const y30 = clampY(y(q30, mode));
      const y10 = clampY(y(q10, mode));
      const bands = [
        {y0:top, y1:y90, bg:"rgba(239, 68, 68, 0.10)", label:"过高", color:"#dc2626"},
        {y0:y90, y1:y70, bg:"rgba(248, 113, 113, 0.05)", label:"偏高", color:"#ef4444"},
        {y0:y70, y1:y30, bg:"rgba(251, 146, 60, 0.045)", label:"适中", color:"#ea580c"},
        {y0:y30, y1:y10, bg:"rgba(34, 197, 94, 0.06)", label:"偏低", color:"#16a34a"},
        {y0:y10, y1:bottom, bg:"rgba(34, 197, 94, 0.13)", label:"过低", color:"#15803d"}
      ];
      bands.forEach(b => {
        if (b.y1 > b.y0) {
          context.fillStyle = b.bg;
          context.fillRect(left, b.y0, right - left, b.y1 - b.y0);
        }
      });
      // 分档虚线边界
      context.save();
      context.setLineDash([3, 3]);
      context.lineWidth = 1;
      [
        [y90, "rgba(239, 68, 68, 0.35)"],
        [y70, "rgba(248, 113, 113, 0.38)"],
        [y30, "rgba(34, 197, 94, 0.35)"],
        [y10, "rgba(22, 163, 74, 0.42)"]
      ].forEach(([ry, stroke]) => {
        context.beginPath();
        context.moveTo(left, ry);
        context.lineTo(right, ry);
        context.strokeStyle = stroke;
        context.stroke();
      });
      context.restore();

      // 右侧区段文字（自动避免窄区间重叠）
      const labelYs = bands.map(b => (b.y0 + b.y1) / 2);
      const minGap = 13;
      for (let i = 1; i < labelYs.length; i++) {
        if (labelYs[i] - labelYs[i - 1] < minGap) labelYs[i] = labelYs[i - 1] + minGap;
      }
      if (labelYs[labelYs.length - 1] > bottom - 5) {
        labelYs[labelYs.length - 1] = bottom - 5;
        for (let i = labelYs.length - 2; i >= 0; i--) {
          if (labelYs[i + 1] - labelYs[i] < minGap) labelYs[i] = labelYs[i + 1] - minGap;
        }
      }
      context.save();
      context.font = '600 10.5px "Alibaba Sans", -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif';
      context.textAlign = "right";
      context.textBaseline = "middle";
      bands.forEach((b, i) => {
        if (labelYs[i] >= top + 5 && labelYs[i] <= bottom - 3) {
          context.fillStyle = b.color;
          context.globalAlpha = 0.85;
          context.fillText(b.label, right - 6, labelYs[i]);
        }
      });
      context.restore();
    }

    // 2. 网格线与坐标轴刻度
    context.fillStyle = "#7d7d7d";
    context.textBaseline = "alphabetic";
    for (let tick = 0; tick <= 4; tick++) {
      const share = tick / 4;
      const row = bottom - share * (bottom - top);
      context.beginPath();
      context.moveTo(left, row);
      context.lineTo(right, row);
      context.strokeStyle = hasBands ? "rgba(0,0,0,0.045)" : "#f0f0f0";
      context.lineWidth = 1;
      context.stroke();
      if (!priceOnly) {
        context.textAlign = "right";
        context.fillText(number(low + share * (high - low), axisDigits), left - 6, row + 4);
      }
      if (closes.length) {
        context.textAlign = "left";
        context.fillText(number(closeLow + share * (closeHigh - closeLow), 0), right + 6, row + 4);
      }
    }
    context.textAlign = "center";
    const tickCount = Math.max(2, Math.min(7, Math.floor(width / 115)));
    const ticks = new Set(Array.from({length:tickCount}, (_, i) =>
      dates[Math.round(i * (dates.length - 1) / (tickCount - 1))]));
    ticks.forEach(date => context.fillText(date.slice(0,7), x(date), bottom + 18));

    // 3. 构建随估值分位变色的垂直硬阶梯渐变画笔（红=过高/偏高、橙=适中、绿=偏低/过低）
    function makeValuationStroke(lineColor) {
      if (!hasBands) return lineColor;
      const grad = context.createLinearGradient(0, top, 0, bottom);
      const frac = py => Math.max(0, Math.min(1, (py - top) / (bottom - top)));
      const f90 = frac(clampY(y(q90, mode)));
      const f70 = frac(clampY(y(q70, mode)));
      const f30 = frac(clampY(y(q30, mode)));
      const f10 = frac(clampY(y(q10, mode)));
      grad.addColorStop(0, "#ef4444");
      grad.addColorStop(f90, "#ef4444");
      grad.addColorStop(f90, "#f25555");
      grad.addColorStop(f70, "#f25555");
      grad.addColorStop(f70, "#f97316");
      grad.addColorStop(f30, "#f97316");
      grad.addColorStop(f30, "#22c55e");
      grad.addColorStop(f10, "#22c55e");
      grad.addColorStop(f10, "#16a34a");
      grad.addColorStop(1, "#16a34a");
      return grad;
    }

    // 4. 先画收盘点位（灰色参考线），再画主估值变色折线
    const drawOrder = [...lines].sort((a, b) => (a.key === "close" ? -1 : b.key === "close" ? 1 : 0));
    drawOrder.forEach(line => {
      const isValLine = !priceOnly && line.key === mode;
      context.beginPath();
      context.strokeStyle = isValLine ? makeValuationStroke(line.color) : line.color;
      context.lineWidth = line.key === "close" ? 1.05 : 1.85;
      context.lineJoin = "round";
      let connected = false;
      line.points.forEach(([date, value]) => {
        if (value == null) {
          connected = false;
          return;
        }
        const px = x(date), py = y(value, line.key);
        if (connected) context.lineTo(px, py);
        else context.moveTo(px, py);
        connected = true;
      });
      context.stroke();
      if (line.byDate.size === 1) {
        const [date, value] = line.byDate.entries().next().value;
        context.beginPath();
        context.fillStyle = line.color;
        context.arc(x(date), y(value, line.key), 3.6, 0, 2 * Math.PI);
        context.fill();
      }
    });

    // 5. 十字准线与悬停读数（含该日期在选定区间的估值百分位与分级）
    view = {dates, x};
    if (selected && dates.includes(selected)) {
      const px = x(selected);
      const week = weekOf(selected);
      const readouts = lines.flatMap(line => {
        if (line.byDate.has(selected)) return [{line, date:selected, value:line.byDate.get(selected)}];
        const point = line.byWeek.get(week);
        return point ? [{line, date:point[0], value:point[1]}] : [];
      });
      const valHit = readouts.find(r => !priceOnly && r.line.key === mode);
      const hitPct = valHit && hasBands ? percentileOf(sortedVals, valHit.value) : null;
      const hitLv = valuationLevel(hitPct);

      context.save();
      context.setLineDash([3, 3]);
      context.lineWidth = 1;
      context.strokeStyle = hitPct != null ? hitLv.color + "88" : "#bfbfbf";
      context.beginPath();
      context.moveTo(px, top);
      context.lineTo(px, bottom);
      context.stroke();
      if (valHit) {
        const hitPy = y(valHit.value, valHit.line.key);
        context.beginPath();
        context.moveTo(left, hitPy);
        context.lineTo(right, hitPy);
        context.stroke();
      }
      context.restore();

      readouts.forEach(({line, date, value}) => {
        const dotColor = !priceOnly && line.key === mode && hitPct != null ? hitLv.color : line.color;
        const cx = x(date), cy = y(value, line.key);
        context.beginPath();
        context.fillStyle = "#fff";
        context.arc(cx, cy, 4.8, 0, 2 * Math.PI);
        context.fill();
        context.beginPath();
        context.fillStyle = dotColor;
        context.arc(cx, cy, 3.4, 0, 2 * Math.PI);
        context.fill();
      });

      const tipRows = [];
      readouts.forEach(({line, date, value}) => {
        tipRows.push(`<div><span>${line.label}${date === selected ? "" : " " + date.slice(5)}</span><strong>${line.format(value)}</strong></div>`);
        if (!priceOnly && line.key === mode && hitPct != null) {
          tipRows.push(`<div><span>${rangeLabel()}分位数</span><strong style="color:${hitLv.color}">${number(hitPct, 2)}% · ${hitLv.label}</strong></div>`);
        }
      });
      tooltip.innerHTML = `<time>${selected}</time>${tipRows.join("")}`;
      tooltip.hidden = false;
      const tipX = px + 14 + tooltip.offsetWidth < width ? px + 14 : px - tooltip.offsetWidth - 14;
      tooltip.style.left = Math.max(6, tipX) + "px";
      tooltip.style.top = "16px";
    }
    const coverage = lines.filter(line => line.byDate.size).map(line => {
      const days = [...line.byDate.keys()];
      const label = priceOnly || line.key !== "close" ? line.label : "收盘点位";
      return days.length === 1 ? `${label} ${days[0]}（1 个观测）` : `${label} ${days[0]} 至 ${days.at(-1)}`;
    });
    sample.textContent = `${coverage.join(" · ")}。移动鼠标、点击或按左右方向键查看读数与实时估值分位。`;
  }

  function pointer(event) {
    if (!view) return;
    const px = event.clientX - canvas.getBoundingClientRect().left;
    const date = view.dates.reduce((best, d) => Math.abs(view.x(d) - px) < Math.abs(view.x(best) - px) ? d : best);
    if (date === selected) return;
    selected = date;
    draw();
  }

  canvas.addEventListener("pointermove", pointer);
  canvas.addEventListener("click", pointer);
  canvas.addEventListener("pointerleave", () => { clearSelection(); draw(); });
  canvas.addEventListener("keydown", event => {
    if (!view || !["ArrowLeft", "ArrowRight", "Escape"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "Escape") clearSelection();
    else {
      const current = selected ? view.dates.indexOf(selected) : view.dates.length;
      const next = Math.max(0, Math.min(view.dates.length - 1, current + (event.key === "ArrowLeft" ? -1 : 1)));
      selected = view.dates[next];
    }
    draw();
  });
  canvas.addEventListener("blur", () => { clearSelection(); draw(); });
  root.querySelectorAll("[data-mode]").forEach(button => {
    button.addEventListener("click", () => {
      mode = button.dataset.mode;
      root.querySelector("#chart-heading").textContent = `${valueLines.find(line => line.key === mode).label} 走势`;
      buildLegend();
      button.parentElement.querySelectorAll("button").forEach(tab =>
        tab.setAttribute("aria-pressed", tab === button));
      clearSelection();
      draw();
    });
  });
  if (yearsSelect) {
    yearsSelect.addEventListener("change", () => {
      years = yearsSelect.value;
      clearSelection();
      draw();
    });
  }
  buildLegend();
  draw();
  const observer = new ResizeObserver(draw);
  observer.observe(canvas);
  return observer;
}

function load() {
  const endpoint = route ? `/api/index-valuations/${route[1]}` : "/api/index-valuations";
  const status = document.createElement("p");
  status.className = "iv-note";
  status.setAttribute("role", "status");
  let shown;
  let updateList;
  let chartObserver;

  async function read() {
    try {
      const response = await fetch(endpoint, {signal:AbortSignal.timeout(30_000)});
      if (!response.ok) throw new Error("Valuation data unavailable");
      const {indices, refreshing} = await response.json();
      const snapshot = JSON.stringify(indices);
      if (snapshot !== shown) {
        if (route) {
          chartObserver?.disconnect();
          chartObserver = renderDetail(indices[0]);
        } else if (updateList) updateList(indices);
        else updateList = renderList(indices);
        shown = snapshot;
      }
      const hasData = indices.some(index => index.pe != null || index.pb != null || index.latestPrice != null || index.close != null);
      status.textContent = refreshing ? (hasData ? "显示最近一次估值快照，正在后台更新。" : "正在下载首批估值数据。")
        : hasData ? "" : "暂无可用的估值快照，请稍后刷新。";
      status.hidden = !status.textContent;
      if (!status.isConnected) root.querySelector(".iv-heading").after(status);
      if (refreshing) window.setTimeout(read, 3_000);
    } catch (error) {
      console.error(error);
      if (shown) {
        status.hidden = false;
        status.textContent = "估值更新暂时不可用，请稍后刷新。";
      } else {
        root.innerHTML = '<p class="iv-message" role="status">指数估值暂时无法读取。<a href="/indices/">返回估值列表</a></p>';
      }
    } finally {
      root.removeAttribute("aria-busy");
    }
  }
  read();
}

load();
