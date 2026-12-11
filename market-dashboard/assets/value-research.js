"use strict";

const $ = (id) => document.getElementById(id);
const number = (value, digits = 2) => new Intl.NumberFormat("zh-CN", {
  minimumFractionDigits: digits, maximumFractionDigits: digits,
}).format(value);
const signed = (value, digits = 2) => {
  const amount = Math.abs(value) < 0.5 * 10 ** -digits ? 0 : value;
  return `${amount > 0 ? "+" : ""}${number(amount, digits)}`;
};
const groups = { usd: "美债报价", acm: "ACM 模型", cny: "中债曲线", repo: "FDR007" };
const terminalFields = ["terminal_growth", "terminal_roic"];
let research;
let company;
let requestId = 0;
let selectedPreset = "基准";
let creditStress = false;
let appliedScenario = null;

function element(tag, text, attrs = {}) {
  const node = document.createElement(tag);
  if (text !== null) node.textContent = text;
  Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, value));
  return node;
}

function link(text, href) {
  return element("a", text, { href, target: "_blank", rel: "noreferrer" });
}

function table(headers, rows, numeric, className = "") {
  const node = element("table", null, { class: className });
  const header = node.createTHead().insertRow();
  headers.forEach((name, i) => header.append(element("th", name, { scope: "col", class: numeric.includes(i) ? "number" : "" })));
  const body = node.createTBody();
  rows.forEach((row) => {
    const tr = body.insertRow();
    row.forEach((value, i) => {
      const td = tr.insertCell();
      if (numeric.includes(i)) td.className = "number";
      td.append(value instanceof Node ? value : String(value));
    });
  });
  return node;
}

async function api(path = "", payload) {
  const params = payload === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  };
  const response = await fetch(`/api/value-research${path}`, params);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败，请重新加载页面。");
  return data;
}

function latest(series) { return series.rows.at(-1); }
function sameCurrencyMarket() { return research.market[company.currency === "CNY" ? "cny" : "usd"]; }
function fieldOfRate() { return company.currency === "CNY" ? "ten" : "nominal"; }
function quoteUnit() { return company.quote?.unit || (company.currency === "CNY" ? "元" : "美元"); }
function perShare(value) { return `${number(value)} ${quoteUnit()}`; }

function rateOptions() {
  const field = fieldOfRate();
  const rows = new Map(sameCurrencyMarket().rows.map((row) => [row.date, row[field]]));
  if (company.reference_rate) rows.set(company.reference_rate.date, company.reference_rate.value);
  return [...rows].sort(([left], [right]) => right.localeCompare(left));
}

function detailLink(label, anchor) {
  const reference = element("a", label, { href: anchor });
  reference.addEventListener("click", () => {
    const target = document.querySelector(anchor);
    if (target?.tagName === "DETAILS") target.open = true;
  });
  return reference;
}

function metric(label, value, emphasis = false) {
  const item = element("div", null, { class: `metric${emphasis ? " emphasis" : ""}` });
  item.append(element("span", label), element("strong", value));
  return item;
}

function renderResults(result) {
  const { baseline, combined, deltas, presets, baseline_assumptions: base, assumptions } = result;
  $("headline").replaceChildren(
    metric(`参考收盘价 · ${company.price.date}`, perShare(company.price.value)),
    metric(company.quote?.shares_per_unit > 1 ? "基准每份 ADS 价值" : "基准每股价值", perShare(baseline.per_share)),
    metric(company.quote?.shares_per_unit > 1 ? "联合情景每份 ADS 价值" : "联合情景每股价值", perShare(combined.per_share), true),
    metric("相对基准", `${signed(deltas.total)} ${quoteUnit()}`),
  );
  const effects = [
    ["仅现金流假设", deltas.operations, "#changed-assumptions"],
    ["仅折现率假设", deltas.rates, "#rates"],
    ["现金流与折现率的交互影响", deltas.interaction, "#cash-flow"],
    ...(company.inventory_stress ? [["库存压力测试", deltas.inventory, "#cash-flow"]] : []),
    ...(result.investment_rows.length ? [["投资折价变化", deltas.investment, "#investment-bridge"]] : []),
    ...(company.quote?.fx ? [["汇率换算变化", deltas.fx, "#fx-bridge"]] : []),
    ["合计变动", deltas.total, "#bridge"],
  ];
  $("changes").replaceChildren(...effects.map(([label, value, anchor]) => {
    const item = element("div", null, { class: "change" });
    item.append(detailLink(label, anchor), element("strong", signed(value), {
      class: value > 1e-9 ? "up" : value < -1e-9 ? "down" : "",
    }));
    return item;
  }));
  $("presets").replaceChildren(...Object.entries(presets).map(([label, value]) => {
    const button = element("button", `${label} ${perShare(value)}`, { class: "secondary", type: "button", "aria-label": `套用${label}情景，${perShare(value)}` });
    button.addEventListener("click", () => {
      renderInputs(label, company.reference_rate?.date || result.rate_date);
      $("scenario").requestSubmit();
    });
    return button;
  }));
  $("previous-valuations").hidden = !company.previous_presets;
  if (company.previous_presets) {
    $("previous-values").replaceChildren(table(["预设", "上一版现金流率模型", "营业利润驱动 DCF", "每股变化"],
      Object.entries(presets).map(([label, value]) => [label, perShare(company.previous_presets[label]), perShare(value),
        signed(value - company.previous_presets[label])]), [1, 2, 3]),
    element("p", "使用同日参考利率、汇率及原预设投资折价。表内估值采用正常营运资本占用，额外库存压力在上方估值明细中单列。", { class: "muted" }));
  }
  const terminalSummary = company.filing_calibration
    ? " · 三档报价按各自预设计算，手动改动显示在联合情景。"
    : "";
  $("comparison-meta").textContent = `模型 v${result.version} · 国债报价日 ${result.rate_date} · 无风险利率情景 ${signed(result.rate_shock_bp, 0)} bp${terminalSummary}`;
  const changed = Object.entries(assumptions).filter(([key, value]) =>
    company.inputs[key] && Math.abs(value - base[key]) > 1e-7);
  const changedRows = changed.map(([key, value]) => {
    const unit = key === "beta" ? "" : "%";
    return [company.inputs[key][0], `${number(base[key])}${unit}`, `${number(value)}${unit}`];
  });
  if (result.rate_shock_bp) changedRows.push(["无风险利率", `${number(baseline.rates.risk_free, 3)}%`, `${number(combined.rates.risk_free, 3)}%`]);
  $("assumption-changes").replaceChildren(changedRows.length ? table(["假设", "基准", "联合情景"], changedRows, [1, 2])
    : element("p", "当前使用基准假设。", { class: "muted" }));
  const facts = company.facts;
  const bridge = [
    ["五年现金流现值", baseline.explicit_pv, combined.explicit_pv], ["后续经营价值折现到估值日", baseline.terminal_pv, combined.terminal_pv],
    ["企业价值", baseline.enterprise, combined.enterprise], ["加现金", facts.cash.value, facts.cash.value],
    [result.investment_rows.length ? detailLink("加折价后的非经营投资", "#investment-bridge") : "加非经营投资", baseline.investment_value, combined.investment_value],
    ["减有息债务", -facts.debt.value, -facts.debt.value], [`减${facts.minority.label}`, -facts.minority.value, -facts.minority.value],
    ["普通股股权价值", baseline.equity, combined.equity], ["除以估值股数（百万股）", facts.shares.value, facts.shares.value],
    [`普通股每股价值（${company.currency}）`, baseline.per_ordinary_share, combined.per_ordinary_share],
  ];
  if (company.quote?.fx) bridge.push([detailLink(`上市报价口径（${quoteUnit()}）`, "#fx-bridge"), baseline.per_share, combined.per_share]);
  $("bridge").replaceChildren(table([`价值桥接（百万 ${company.currency}，股数和每股项除外）`, "基准", "联合情景"],
    bridge.map(([label, base, scenario]) => [label, number(base), number(scenario)]), [1, 2]));
  renderInvestmentAndFx(result);
  renderCashFlow(result);
  const rates = [
    ["无风险利率", "risk_free"], ["股权成本", "equity_cost"], ["税前债务成本", "debt_cost"], ["加权平均资本成本（WACC）", "wacc"],
  ];
  $("wacc").replaceChildren(table(["折现率桥接", "基准（%）", "联合情景（%）"],
    rates.map(([label, key]) => [label, number(baseline.rates[key], 3), number(combined.rates[key], 3)]), [1, 2]),
  element("p", `联合情景以无风险利率 + ${assumptions.beta} × ${number(assumptions.erp, 3)}% 得到股权成本，债务成本为无风险利率 + ${assumptions.debt_spread}%。WACC 将股权成本和税后债务成本按目标债务权重 ${assumptions.debt_weight}% 加权。`, { class: "muted" }),
  link(`${result.rate_source} · ${result.rate_date}`, result.rate_url));
  $("rate-application").textContent = company.currency === "CNY"
    ? `${company.name}以人民币名义现金流和中债 10 年期国债报价估值。美元利率及 ACM 用于观察外部环境。`
    : "美元名义现金流以美债 10 年期名义收益率估值。实际利率、通胀补偿与 ACM 用于解释变化，名义利率作为模型输入。";
}

function renderCashFlow({ combined, assumptions }) {
  const columns = { revenue: "收入", operating_profit: "营业利润", nopat: "税后经营利润", depreciation: "折旧摊销", capex: "资本开支",
    working_capital: "营运资本占用", ...(company.inventory_stress ? { inventory_stress: "额外库存占用" } : {}),
    fcff: "企业自由现金流", present_value: "折现现值" };
  const keys = Object.keys(columns);
  const g = `${number(assumptions.terminal_growth, 4)}%`;
  const roic = `${number(assumptions.terminal_roic, 4)}%`;
  const wacc = `${number(combined.rates.wacc, 4)}%`;
  const yearFive = combined.rows.at(-1);
  const valuationDate = company.price.date;
  const [year, month, day] = valuationDate.split("-").map(Number);
  const terminalYear = year + yearFive.year;
  const lastDay = new Date(Date.UTC(terminalYear, month, 0)).getUTCDate();
  const terminalDate = new Date(Date.UTC(terminalYear, month - 1, Math.min(day, lastDay))).toISOString().slice(0, 10);
  const weight = combined.terminal_weight === null ? "无法计算" : `${number(combined.terminal_weight * 100, 1)}%`;
  const formula = `企业自由现金流 = 税后经营利润 + 折旧摊销 − 资本开支 − 营运资本占用${company.inventory_stress ? " − 额外库存占用" : ""}。`;
  $("cash-flow").replaceChildren(table(["年份", ...Object.values(columns)],
    combined.rows.map((row) => [`第 ${row.year} 年`, ...keys.map((key) => number(row[key], 1))]), keys.map((_, i) => i + 1)),
  element("p", `单位为百万 ${company.currency}。${formula}`, { class: "muted" }),
  table(["终值计算", "计算过程", "金额", "金额说明"], [
    ["第 6 年税后经营利润", `第 5 年 ${number(yearFive.nopat)} × (1 + ${g})`, number(combined.terminal_nopat), ""],
    ["第 6 年净再投资", `${number(combined.terminal_nopat)} × ${g} ÷ ${roic}`, number(combined.terminal_reinvestment), ""],
    ["第 6 年企业自由现金流", `${number(combined.terminal_nopat)} − ${number(combined.terminal_reinvestment)}`, number(combined.terminal_fcff), ""],
    ["第 5 年末的后续经营价值（终值）", `${number(combined.terminal_fcff)} ÷ (${wacc} − ${g})`, number(combined.terminal_value),
      `包含第 6 年及以后各年的企业自由现金流，按第 5 个预测年度结束日（${terminalDate}）计价。`],
    ["后续经营价值折现到估值日", `${number(combined.terminal_value)} ÷ (1 + ${wacc})⁵`, number(combined.terminal_pv),
      `同样包含第 6 年及以后各年的企业自由现金流，折回估值日（${valuationDate}，取参考收盘价日期）。`],
  ], [2]),
  element("p", `折现后的终值占企业价值 ${weight}。表内金额和百分比已四舍五入。`, { class: "muted" }));
}

function renderInvestmentAndFx(result) {
  const assets = company.investment_assets || [];
  $("investment-bridge").hidden = !assets.length;
  if (assets.length) {
    $("investment-breakdown").replaceChildren(table(["资产", `披露基数（百万 ${company.currency}）`, "基准折价", "情景折价", "情景计入额", "原始位置及口径"],
      result.investment_rows.map((row) => {
        const asset = assets.find((item) => item.id === row.id);
        const source = element("div", null);
        source.append(link(asset.section, asset.url || company.report), element("p", asset.note, { class: "muted" }));
        return [asset.label, number(asset.value), `${number(100 - row.baseline_retention)}%`, `${number(100 - row.retention)}%`, number(row.scenario_value), source];
      }), [1, 2, 3, 4], "filing-table"));
  }
  const quote = company.quote;
  $("fx-bridge").hidden = !quote?.fx;
  if (quote?.fx) {
    const { conversion, baseline, combined } = result;
    const fxLabel = `${company.currency} / ${quote.currency}`;
    const ordinaryLabel = `${quote.shares_per_unit} 股普通股 / ${quote.shares_per_unit > 1 ? "ADS" : "上市股"}`;
    const formula = (projection, rate) => `${number(projection.per_ordinary_share, 5)} × ${quote.shares_per_unit} ÷ ${number(rate, 5)} = ${perShare(projection.per_share)}`;
    const sources = element("p", null, { class: "muted" });
    sources.append(link(`${quote.fx.source} · ${quote.fx.date}`, quote.fx.url));
    if (quote.ratio_url) sources.append(" · ", link("ADS 对应普通股数量 · 公司披露", quote.ratio_url));
    $("fx-breakdown").replaceChildren(table(["换算步骤", "基准", "联合情景"], [
      [`普通股每股价值（${company.currency}）`, number(baseline.per_ordinary_share, 5), number(combined.per_ordinary_share, 5)],
      ["每个上市交易单位对应的普通股数", ordinaryLabel, ordinaryLabel],
      [`汇率（${fxLabel}）`, number(conversion.baseline_fx, 5), number(conversion.fx_rate, 5)],
      ["换算后价值", formula(baseline, conversion.baseline_fx), formula(combined, conversion.fx_rate)],
    ], [1, 2]), sources);
  }
}

function renderFiling() {
  $("original-filing").href = company.report;
  $("original-filing").textContent = company.annual_report ? "最新报告 ↗" : "原始财报 ↗";
  $("annual-filing").hidden = !company.annual_report;
  if (company.annual_report) $("annual-filing").href = company.annual_report;
  $("financial-link").href = `/financial-tracker/?q=${encodeURIComponent(company.code)}`;
  $("filing-period").textContent = `${company.period_label || "年报截至"} ${company.period} · 最新报告披露 ${company.published} · 金额单位为百万 ${company.currency}`;
  $("company-thesis").textContent = company.thesis;
  const profile = company.filing_calibration;
  $("operating-rationale").textContent = profile ? "基期使用最新披露的过去十二个月财务数据，预测假设以最近三个完整财年校准。" : company.assumption_note;
  $("filing-calibration").hidden = !profile;
  renderParameterGuide(profile);
  if (profile) renderCalibration(profile);
  $("filing-facts").replaceChildren(table(["输入", "数值", "原始位置及计算口径"],
    Object.values(company.facts).map((fact) => {
      const details = element("div", null);
      details.append(link(fact.section, company.report));
      if (fact.annual) details.append(" · ", link("年报", company.annual_report));
      for (const source of fact.sources || []) details.append(" · ", link(source.title, source.url));
      details.append(element("p", fact.note, { class: "muted" }));
      return [fact.label, number(fact.value, 3), details];
    }), [1], "filing-table"));
}

function renderParameterGuide(profile) {
  const pct = (value) => `${number(value)}%`;
  const range = (key) => {
    if (!profile) return "以历史和同业校验";
    const values = profile.rows.map((row) => {
      if (key === "depreciation_ratio") return row.depreciation / row.revenue * 100;
      if (key === "tax") return row.income_tax / row.pretax * 100;
      return row[key];
    });
    return `${pct(Math.min(...values))} 至 ${pct(Math.max(...values))}`;
  };
  const defaults = profile?.assumptions;
  const items = [
    ["五年营收复合增速", "利润表营业收入。预测收入＝上年收入 ×（1＋增速）。",
      profile ? `历史单年 ${range("growth")}。三年 CAGR ${pct(profile.growth_cagr)}` : range("growth"),
      "用首个观察财年的上一年收入与最新完整财年收入计算三年 CAGR。基准向永续增长靠拢，保留两者差值的 1/3。两端用差值的 1/6 和 1/2 后排序。", "growth"],
    ["第五年营业利润率", "利润表营业利润或主营口径。用于从预测收入算营业利润。",
      range("margin"), "基准取三年年度率中位数，两端同时参考三年年报和最新基期利润率。", "margin"],
    ["折旧摊销率", "现金流量表或费用附注。预测折旧摊销＝收入 × 比例。",
      range("depreciation_ratio"), profile?.depreciation_basis || "按公司披露口径计算。", "depreciation_ratio"],
    ["第五年资本开支率", "投资活动现金流或管理层资本开支披露。预测开支＝收入 × 过渡后的占比。",
      range("capex_ratio"), profile ? `三年中位数与最近两年比率均值取较高项。${profile.capex_basis}` : "区分维持开支和扩张开支。", "capex_ratio"],
    ["经营税率", "利润表税费及税前利润，用于将营业利润转为税后经营利润。",
      range("tax"), "三年税费合计 ÷ 三年税前利润合计。含投资损益和递延税影响，作为经营税率代理。", "tax"],
    ["营运资本", "取现金流附注的经营资产占用及经营负债释放。预测按新增营收计算。",
      profile ? `历史累计比例 ${pct(profile.wc_rate)}` : "可释放或占用现金",
      profile?.working_capital_recent_floor
        ? "累计净占用 ÷ 累计新增营收，取该比率、最新财年比率和 0 的最大值，反映汽车放量后的占用。"
        : "累计净占用 ÷ 累计新增营收。估算采用 0 下限，减少把历史账期释放外推的风险。", "working_capital"],
    ["永续增长率", "同币种长期名义增长及长端国债。用于第六年利润和永续折现。",
      profile ? "0.75% 至 2.00%（人民币情景）" : "低于 WACC，并与长期名义增长一致",
      "三档取 10 年期国债收益率的一半、10 年期和 30 年期收益率，四舍五入到 0.25 个百分点。", "terminal_growth"],
    ["新增资本回报率", "经营利润增量和经营资本变化可作历史交叉检查。用于 g ÷ R 推算再投资。",
      profile ? `${pct(profile.terminal_returns[0])} 至 ${pct(profile.terminal_returns.at(-1))}（成熟期情景）` : "参考成熟期 WACC、同业和竞争优势",
      profile?.terminal_basis || "同时检验终值所需的再投资及长期超额回报。", "terminal_roic"],
    ["折现率与资本成本", "同币种国债收益率、Beta、股票风险溢价、债务融资利差及有息债务权重。",
      "用市场数据与信用质量交叉检查，WACC 须高于永续增长率。",
      profile ? `ERP ${pct(defaults.erp)} 取 NYU Stern 2026 年 1 月中国估计。债务权重＝有息债务 ÷（有息债务＋股权市值代理）。Beta ${defaults.beta} 与债务利差 ${pct(defaults.debt_spread)} 是可编辑的情景输入。`
        : "按估值币种和资本结构计算。", null],
    ["股权价值换算", "财报现金、债务、少数股东权益、股数及投资资产；另取汇率与 ADS 比例。",
      "投资计入比例 0% 至 100%，汇率及股数为正。",
      "非经营资产单独折价，再用同口径股数和报价单位桥接。", null],
  ];
  $("dcf-parameter-guide").replaceChildren(table(
    ["参数", "来源与用法", "参考区间或检查", "基准", "取值规则"],
    items.map(([name, use, bounds, rule, key]) => [name, use, bounds, defaults && key ? pct(defaults[key]) : "—", rule]), [3], "filing-table"));
}

function renderCalibration(profile) {
  const { rows, assumptions, macro } = profile;
  const prior = link("营收基期年报", profile.prior_url);
  $("calibration-data").replaceChildren(
    element("p", company.code === "BABA" ? "阿里财年截至当年 3 月 31 日。金额单位为百万人民币。" : "财年截至当年 12 月 31 日。金额单位为百万人民币。", { class: "muted" }),
    table(["财年", "营收", "营业利润", "折旧摊销代理", "资本开支", "税前利润", "所得税", ...profile.wc_labels, "营运资本净占用", "来源"],
      rows.map((row) => [row.year, ...[row.revenue, row.ebit, row.depreciation, row.capex, row.pretax, row.income_tax, ...row.wc, row.cash_use]
        .map((value) => number(value, 1)), link("原始披露", row.url)]), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]),
    element("p", null, { class: "muted" }),
    element("p", `基期年报收入 ${number(profile.prior_revenue, 1)}。三年净占用 ${number(profile.wc_cash_use, 1)} ÷ 累计新增收入 ${number(profile.wc_revenue_change, 1)} = ${number(profile.wc_rate)}%。最新年度为 ${number(profile.recent_wc)}%，模型采用 ${number(assumptions.working_capital)}%。`, { class: "muted" }),
    element("p", `债务权重使用有息债务 ${number(profile.gross_debt, 1)} 及股权市值代理 ${number(profile.market_equity, 1)}。股权市值代理用基准收盘价、稀释股数、ADS 比例与汇率换算。`, { class: "muted" }),
    prior, " · ", link(`中债 ${macro.date} · 10 年 ${macro.ten_year}% / 30 年 ${macro.thirty_year}%`, macro.bond_url), " · ",
    link("IMF 人民币名义 GDP", macro.nominal_growth_url), " · ", link("中国股票风险溢价来源", macro.erp_url));
}

function evidence(item) {
  const article = element("article", null);
  article.append(element("div", item.label));
  const comparison = item.previous != null ? ` · 同比 ${signed((item.value / item.previous - 1) * 100, 1)}%` : "";
  const value = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 }).format(item.value);
  article.append(element("strong", `${value} ${item.unit}${comparison}`),
    element("p", `${item.period} · ${item.publication_note || "公布"} ${item.published}`, { class: "muted" }),
    element("p", item.note, { class: "muted" }), link(item.source, item.url));
  return article;
}

function renderCredit() {
  const market = research.market;
  const linkage = $("credit-linkage");
  linkage.replaceChildren();
  if (company.code === "600031") {
    linkage.append(element("strong", "挖掘机内销量回落，三一营收与现金流信号分化"),
      element("p", "行业销量与公司国内订单、应收及现金流需分别验证。可试算增长低 2 个百分点、营运资本投入高 5 个百分点时的每股变化。"));
    const button = element("button", "试算信用传导偏弱", { type: "button", class: "secondary" });
    button.addEventListener("click", () => {
      creditStress = true;
      $("input-growth").value = company.credit_stress.growth;
      $("scenario").requestSubmit();
      $("valuation").scrollIntoView();
    });
    linkage.append(button);
  } else {
    linkage.append(element("strong", `${company.name}的中国信用观察`),
      element("p", "融资、订单和现金流观察用于评估相关市场需求。首版估值没有公司层面的中国信用敏感度输入，请依据公司披露调整经营假设。"));
  }

  const columns = ["资金价格", "融资去向", "实体需求", "公司兑现"].map((stage) => {
    const column = element("div", null, { class: "credit-column" });
    column.append(element("h3", stage));
    if (stage === "资金价格") {
      const repo = latest(market.repo);
      const policy = market.credit.find((item) => item.id === "policy");
      const policyDay = market.repo.rows.find((row) => row.date === policy.period);
      column.append(evidence({ label: "FDR007 最新定盘价", value: repo.fdr, unit: "%", period: repo.date,
        published: repo.date, publication_note: "定盘", note: policyDay
          ? `${policy.period} 定盘价 ${number(policyDay.fdr, 3)}%，当日相对逆回购操作利率 ${signed((policyDay.fdr - policy.value) * 100, 1)} bp。`
          : `同日利率不在当前窗口，暂无法与 ${policy.period} 的政策报价比较。`, source: market.repo.source, url: market.repo.url,
      }));
    }
    market.credit.filter((item) => item.stage === stage).forEach((item) => column.append(evidence(item)));
    return column;
  });
  $("credit-stages").replaceChildren(...columns);
}

function plot(canvas, rows, field) {
  const { width, height } = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  const values = rows.map((row) => row[field]);
  const min = Math.min(...values), max = Math.max(...values);
  const low = min === max ? min - 0.01 : min;
  const high = min === max ? max + 0.01 : max;
  ctx.lineWidth = 1;
  ctx.strokeStyle = "#d9e3ed";
  ctx.font = '11px "Microsoft YaHei", sans-serif';
  ctx.fillStyle = "#4a6079";
  const left = 44, right = width - 9, top = 9, bottom = height - 20;
  for (const [value, y] of [[high, top], [low, bottom]]) {
    ctx.fillText(`${number(value)}%`, 0, y + 4);
    ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke();
  }
  ctx.fillText(rows[0].date.slice(5), left, height - 3);
  const endLabel = rows.at(-1).date.slice(5);
  ctx.fillText(endLabel, right - ctx.measureText(endLabel).width, height - 3);
  ctx.lineWidth = 2;
  ctx.strokeStyle = "#087885";
  ctx.beginPath();
  values.forEach((value, index) => {
    const x = left + (right - left) * index / Math.max(1, values.length - 1);
    const y = bottom - (bottom - top) * (value - low) / (high - low);
    if (index === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

function rateCard(key, title, fields, chartField, interpretation) {
  const market = research.market[key], rows = market.rows, end = latest(market);
  const card = element("article", null, { class: "market-box" });
  card.append(element("h3", title), element("p", `${end.date} · ${market.mode}`, { class: "muted" }));
  const canvas = element("canvas", null, { role: "img", "aria-label": `最近观测 ${fields[chartField]}走势图` });
  card.append(canvas);
  const cells = Object.entries(fields).map(([field, label]) => {
    const change = (window) => rows.length > window ? signed((end[field] - rows.at(-1 - window)[field]) * 100, 1) : "—";
    return [market.links ? link(label, market.links[field]) : label, number(end[field], 3), change(5), change(20)];
  });
  const container = element("div", null, { class: "table-wrap", tabindex: "0", "aria-label": title });
  container.append(table(["指标", "最新 %", "5 日 bp", "20 日 bp"], cells, [1, 2, 3]));
  card.append(container, element("p", interpretation, { class: "muted" }));
  const sourceRow = element("div", null, { class: "source-row" });
  sourceRow.append(link(market.source, market.url));
  if (market.file) sourceRow.append(" · ", link("原始数据文件", market.file));
  card.append(sourceRow);
  requestAnimationFrame(() => plot(canvas, rows, chartField));
  return card;
}

const rateResize = new ResizeObserver(() => {
  const rows = research?.market;
  if (!rows) return;
  $("market-rates").querySelectorAll("canvas").forEach((chart, index) => {
    const [key, field] = [["usd", "nominal"], ["acm", "premium"], ["cny", "ten"]][index];
    plot(chart, rows[key].rows, field);
  });
});
rateResize.observe($("market-rates"));

function renderMarket() {
  $("market-rates").replaceChildren(
    rateCard("usd", "美国 10 年期国债 · 市场报价", { nominal: "名义收益率", real: "TIPS 实际利率", inflation: "盈亏平衡通胀率" }, "nominal",
      "按三个指标的共同交易日计算。盈亏平衡通胀率包含通胀风险和流动性影响。"),
    rateCard("acm", "美国 10 年期国债 · ACM 期限溢价", { fitted: "拟合名义收益率", expected: "预期短率均值", premium: "期限溢价" }, "premium",
      "同一模型中，拟合名义收益率 = 预期短率均值 + 期限溢价。模型估计与市场报价各自对账。"),
    rateCard("cny", "中国国债 · 三个期限", { one: "1 年期", ten: "10 年期", thirty: "30 年期" }, "ten",
      "人民币模型采用 10 年期名义收益率。曲线斜率用于观察不同期限的定价。"),
  );
}

function input(key, name, min, max, value) {
  const wrapper = element("label", name, { class: "control", for: `input-${key}` });
  wrapper.append(element("input", null, { type: "number", id: `input-${key}`, min, max, step: "any", value, required: "" }));
  return wrapper;
}

function renderInputs(preset = "基准", rateDate = company.reference_rate?.date) {
  selectedPreset = preset;
  creditStress = false;
  const operating = ["growth", "margin", "depreciation_ratio", "capex_ratio"];
  const manualFields = company.manual_terminal ? terminalFields : [];
  const advanced = Object.keys(company.inputs).filter((key) => !operating.includes(key) && !manualFields.includes(key));
  const profile = company.filing_calibration;
  const defaults = profile || company;
  const assumptions = { ...defaults.assumptions, ...defaults.presets[preset] };
  $("input-basis").textContent = profile
    ? "预填值来自财报、市场数据与终值情景，可逐项修改后重算。"
    : "经营和资本成本预填值可修改，国债收益率按选定报价日读取。";
  const fx = company.quote?.fx;
  const assets = company.investment_assets || [];
  const parameter = (key) => {
    const [title, min, max] = company.inputs[key];
    const value = assumptions[key];
    return input(key, `${title}${key === "beta" ? "" : "（%）"}`, min, max,
      value == null || value === "" ? "" : Number(Number(value).toFixed(8)));
  };
  $("operating-inputs").replaceChildren(...operating.map(parameter),
    input("shock", "无风险利率变动（bp）", -200, 300, 0));
  $("working-capital-note").hidden = !profile;
  if (profile) {
    $("working-capital-note").replaceChildren(`营运资本按新增营收的 ${number(assumptions.working_capital)}% 自动测算。 `,
      detailLink("查看财报推导", "#filing-calibration"));
  }
  $("terminal-controls").hidden = !company.manual_terminal;
  $("terminal-inputs").replaceChildren(...manualFields.map(parameter));
  $("advanced-label").textContent = company.manual_terminal ? "税率与资本成本参数" : "终值与资本成本参数";
  $("advanced-inputs").replaceChildren(...advanced.map(parameter));
  $("asset-fx-controls").hidden = !assets.length && !fx;
  const conversionFields = assets.map((asset) => input(`discount-${asset.id}`, `${asset.label}折价（%）`, 0, 100, 100 - asset.retained[preset]));
  if (fx) conversionFields.push(input("fx", `汇率（${company.currency} / ${company.quote.currency}）`, 0.000001, 1_000_000, fx.value));
  $("asset-fx-inputs").replaceChildren(...conversionFields);
  const inventory = company.inventory_stress;
  $("inventory-controls").hidden = !inventory;
  $("inventory-enabled").checked = false;
  $("inventory-amount").replaceChildren();
  if (inventory) {
    $("inventory-amount").append(input("inventory", "首年额外存货占用（亿元人民币）", 0, 10_000, inventory.value / 100));
    $("input-inventory").disabled = true;
    $("inventory-source").replaceChildren(`默认 ${number(inventory.value / 100, 0)} 亿元取自 ${inventory.period}披露。试算未来首年再发生同规模占用，仅扣一次。 `,
      link("库存数据来源", inventory.url));
  }
  const options = rateOptions();
  $("rate-date").replaceChildren(...options.map(([date, value]) =>
    element("option", `${date} · ${number(value, 4)}%${date === company.reference_rate?.date ? " · 估值基准" : ""}`, { value: date })));
  if (options.some(([date]) => date === rateDate)) $("rate-date").value = rateDate;
  $("observed").disabled = sameCurrencyMarket().rows.length <= 20;
}

async function calculate() {
  const generation = ++requestId;
  const assumptions = Object.fromEntries(Object.keys(company.inputs).map((key) => [key, $(`input-${key}`).valueAsNumber]));
  const status = $("calc-status");
  status.hidden = false;
  status.className = "status";
  if (company.manual_terminal && terminalFields.some((key) => !Number.isFinite(assumptions[key]))) {
    appliedScenario = null;
    $("calculate").disabled = false;
    $("calculate-reverse").disabled = true;
    $("headline").replaceChildren(metric(`参考收盘价 · ${company.price.date}`, perShare(company.price.value)));
    status.textContent = "填写两项终值假设后即可重算。";
    setReverseStatus("请先完成正向估值重算。");
    return;
  }
  status.textContent = "正在计算估值…";
  $("calculate").disabled = true;
  appliedScenario = null;
  $("calculate-reverse").disabled = true;
  setReverseStatus("等待正向估值重算完成。");
  try {
    const investmentRetention = Object.fromEntries((company.investment_assets || []).map((asset) =>
      [asset.id, 100 - $(`input-discount-${asset.id}`).valueAsNumber]));
    const payload = { code: company.code, preset: selectedPreset, credit_stress: creditStress, assumptions, price: null, investment_retention: investmentRetention,
      rate_date: $("rate-date").value, rate_shock_bp: $("input-shock").valueAsNumber };
    if (company.filing_calibration) payload.use_filing_defaults = true;
    if (company.quote?.fx) payload.fx_rate = $("input-fx").valueAsNumber;
    if (company.inventory_stress && $("inventory-enabled").checked) payload.inventory_stress = $("input-inventory").valueAsNumber * 100;
    const result = await api("/evaluate", payload);
    if (generation !== requestId) return;
    renderResults(result);
    appliedScenario = payload;
    $("calculate-reverse").disabled = false;
    setReverseStatus("可按已计算的联合情景反推增长率。");
    status.textContent = "情景已重算";
  } catch (error) {
    if (generation !== requestId) return;
    status.className = "status error";
    status.textContent = error.message;
    setReverseStatus("请先完成正向估值重算。");
  } finally {
    if (generation === requestId) $("calculate").disabled = false;
  }
}

function setReverseStatus(message, error = false) {
  $("implied").className = error ? "status error" : "status";
  $("implied").textContent = message;
}

function renderReversePrice() {
  $("reverse-price").replaceChildren(input("price", `反向估值参考价（${quoteUnit()}）`, 0.001, 1_000_000, company.price.value));
  $("reverse-source").replaceChildren(link(`默认参考价 · ${company.price.date} 收盘`, company.price.url));
  $("input-price").addEventListener("input", () => {
    if (appliedScenario) setReverseStatus("参考价已修改，可重新反推增长率。");
  });
}

async function calculateReverse() {
  const scenario = appliedScenario;
  if (!scenario) return;
  const price = $("input-price").valueAsNumber;
  const button = $("calculate-reverse");
  button.disabled = true;
  setReverseStatus("正在反推增长率…");
  try {
    const { implied } = await api("/evaluate", { ...scenario, price });
    if (scenario !== appliedScenario || price !== $("input-price").valueAsNumber) return;
    const outcome = implied.status === "outside_range"
      ? `在 ${implied.bounds[0]}% 至 ${implied.bounds[1]}% 的五年增速内未找到解。`
      : `隐含五年营收复合增速 ${implied.roots.map((value) => `${number(value)}%`).join("、")}。`;
    setReverseStatus(`参考价 ${perShare(price)}，${outcome}`);
  } catch (error) {
    if (scenario === appliedScenario) setReverseStatus(error.message, true);
  } finally {
    if (scenario === appliedScenario) button.disabled = false;
  }
}

function selectCompany(code, updateUrl = true) {
  company = research.companies.find((item) => item.code === code) || research.companies[0];
  if (updateUrl) {
    const url = new URL(location.href);
    url.searchParams.set("code", company.code);
    history.replaceState(null, "", url);
  }
  $("companies").replaceChildren(...research.companies.map((item) => {
    const button = element("button", null, { class: "secondary", type: "button", "aria-pressed": item.code === company.code });
    button.append(element("strong", item.name), element("span", `${item.code} · ${item.type}`));
    button.addEventListener("click", () => selectCompany(item.code));
    return button;
  }));
  for (const id of ["headline", "changes", "presets", "implied", "comparison-meta", "assumption-changes", "bridge",
    "cash-flow", "wacc", "investment-breakdown", "fx-breakdown", "previous-values", "calibration-data"]) {
    $(id).replaceChildren();
  }
  $("investment-bridge").hidden = true;
  $("fx-bridge").hidden = true;
  $("previous-valuations").hidden = true;
  renderInputs();
  renderReversePrice();
  renderFiling();
  renderCredit();
  return calculate();
}

$("scenario").addEventListener("submit", (event) => { event.preventDefault(); calculate(); });
$("reverse-form").addEventListener("submit", (event) => { event.preventDefault(); calculateReverse(); });
$("reset").addEventListener("click", () => {
  renderInputs();
  if ($("scenario").checkValidity()) calculate();
});
$("inventory-enabled").addEventListener("change", () => {
  $("input-inventory").disabled = !$("inventory-enabled").checked;
  $("scenario").requestSubmit();
});
document.querySelectorAll("[data-shock]").forEach((button) => button.addEventListener("click", () => {
  $("input-shock").value = button.dataset.shock;
  $("scenario").requestSubmit();
}));
$("observed").addEventListener("click", () => {
  const series = sameCurrencyMarket();
  const before = series.rows.at(-21);
  $("rate-date").value = before.date;
  $("input-shock").value = ((latest(series)[fieldOfRate()] - before[fieldOfRate()]) * 100).toFixed(2);
  $("scenario").requestSubmit();
});

$("refresh").addEventListener("click", async () => {
  const button = $("refresh");
  button.disabled = true;
  $("data-status").textContent = "正在更新日频利率。";
  try {
    const results = await api("/refresh", {});
    research = await api();
    const selectedDate = $("rate-date").value;
    const inventoryEnabled = $("inventory-enabled").checked;
    const currentCreditStress = creditStress;
    const currentValues = Object.fromEntries([...$("scenario").querySelectorAll("input")].map((field) => [field.id, field.value]));
    renderMarket();
    renderCredit();
    renderInputs(selectedPreset, selectedDate);
    creditStress = currentCreditStress;
    Object.entries(currentValues).forEach(([id, value]) => { $(id).value = value; });
    if (company.inventory_stress) {
      $("inventory-enabled").checked = inventoryEnabled;
      $("input-inventory").disabled = !inventoryEnabled;
    }
    if (rateOptions().some(([date]) => date === selectedDate)) $("rate-date").value = selectedDate;
    $("data-status").textContent = Object.entries(results).map(([key, result]) => result.ok
      ? `${groups[key]} ${result.date}` : `${groups[key]}更新失败，沿用可用快照`).join(" · ");
    $("scenario").requestSubmit();
  } catch (error) {
    $("data-status").textContent = `更新失败，页面继续使用当前快照。${error.message}`;
  } finally {
    button.disabled = false;
  }
});

(async function init() {
  try {
    $("refresh").disabled = true;
    research = await api();
    $("workspace").hidden = false;
    renderMarket();
    await selectCompany(new URL(location.href).searchParams.get("code"), false);
    const target = document.getElementById(location.hash.slice(1));
    if (target?.tagName === "DETAILS") target.open = true;
    target?.scrollIntoView();
    $("refresh").disabled = false;
  } catch (error) {
    $("load-error").hidden = false;
    $("load-error").textContent = `页面加载失败。${error.message}`;
  }
})();
