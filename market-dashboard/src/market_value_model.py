"""Five-year enterprise cash flow valuation for the research dashboard."""

from math import isfinite
from statistics import mean, median


INPUTS = {
    "growth": ("五年营收复合增速", -20, 40),
    "margin": ("第五年营业利润率", 1, 75),
    "depreciation_ratio": ("折旧摊销 / 营收", 0, 60),
    "capex_ratio": ("第五年资本开支 / 营收", 0, 60),
    "terminal_growth": ("永续增长率", 0, 6),
    "terminal_roic": ("终值新增资本回报率", 5, 80),
    "tax": ("经营税率", 0, 45),
    "erp": ("股票风险溢价", 2, 12),
    "beta": ("股权 Beta", 0.25, 3),
    "debt_weight": ("目标债务权重", 0, 60),
    "debt_spread": ("债务融资利差", 0, 10),
}

def working_capital_profile(history):
    anchor = history["revenue_anchor"]
    previous_revenue = anchor["revenue"]
    rows = []
    for row in history["rows"]:
        cash_use = row["inventory_use"] + row["receivables_use"] - row["payables_release"] - row["advances_release"]
        rows.append({**row, "revenue_change": row["revenue"] - previous_revenue, "cash_use": cash_use})
        previous_revenue = row["revenue"]
    revenue_change = previous_revenue - anchor["revenue"]
    cash_use = sum(row["cash_use"] for row in rows)
    if revenue_change <= 0:
        raise ValueError("校准区间累计收入必须增加，才能估算每单位新增营收的现金占用。")
    return dict(revenue_anchor=anchor, rows=rows, revenue_change=revenue_change, cash_use=cash_use,
                rate=cash_use / revenue_change * 100)


def filing_calibration(company, history, macro):
    """Turn three disclosed annual observations into editable research scenarios."""
    rows = []
    previous_revenue = history["prior_revenue"]
    for row in history["rows"]:
        use, payable_release, deferred_release = row["wc"]
        rows.append({**row, "growth": (row["revenue"] / previous_revenue - 1) * 100,
                     "margin": row["ebit"] / row["revenue"] * 100,
                     "capex_ratio": row["capex"] / row["revenue"] * 100,
                     "cash_use": use - payable_release - deferred_release,
                     "revenue_change": row["revenue"] - previous_revenue})
        previous_revenue = row["revenue"]

    facts = company["facts"]
    latest = rows[-1]
    revenue = sum(row["revenue"] for row in rows)
    growth_cagr = ((latest["revenue"] / history["prior_revenue"]) ** (1 / len(rows)) - 1) * 100
    cash_use = sum(row["cash_use"] for row in rows)
    revenue_change = latest["revenue"] - history["prior_revenue"]
    wc_rate = cash_use / revenue_change * 100
    recent_wc = latest["cash_use"] / latest["revenue_change"] * 100
    capex_ratios = [row["capex_ratio"] for row in rows]
    margins = [row["margin"] for row in rows]
    median_capex = median(capex_ratios)
    capex = max(median_capex, mean(capex_ratios[-2:]))
    recent_capex = facts["capex"]["value"] / facts["revenue"]["value"] * 100
    current_margin = facts["operating_profit"]["value"] / facts["revenue"]["value"] * 100
    # Quarter-point rounding makes the predefined growth scenarios easy to reproduce.
    terminal_growth = [round(rate * 4) / 4 for rate in
                       (macro["ten_year"] / 2, macro["ten_year"], macro["thirty_year"])]
    middle_g = terminal_growth[1]
    growth = sorted(middle_g + (growth_cagr - middle_g) * fraction for fraction in (1 / 6, 1 / 3, 1 / 2))
    margin = median(margins)
    quote = company["quote"]
    equity = company["price"]["value"] * quote["fx"]["value"] * facts["shares"]["value"] / quote["shares_per_unit"]
    debt = facts["debt"]["value"]
    base = {**company["assumptions"],
            "growth": growth[1], "margin": margin, "capex_ratio": capex,
            "depreciation_ratio": sum(row["depreciation"] for row in rows) / revenue * 100,
            "tax": sum(row["income_tax"] for row in rows) / sum(row["pretax"] for row in rows) * 100,
            "working_capital": max(0, wc_rate, recent_wc if history.get("working_capital_recent_floor") else 0),
            "debt_weight": debt / (equity + debt) * 100, "erp": macro["erp"],
            "terminal_growth": middle_g, "terminal_roic": history["terminal_returns"][1]}
    presets = {
        "保守": {"growth": growth[0], "margin": min(*margins, current_margin),
               "capex_ratio": max(capex, recent_capex), "terminal_growth": terminal_growth[0],
               "terminal_roic": history["terminal_returns"][0]},
        "基准": {},
        "乐观": {"growth": growth[2], "margin": max(*margins, current_margin),
               "capex_ratio": median_capex, "terminal_growth": terminal_growth[2],
               "terminal_roic": history["terminal_returns"][2]},
    }
    return {**history, "rows": rows, "assumptions": base, "presets": presets, "macro": macro,
            "growth_cagr": growth_cagr, "wc_rate": wc_rate, "recent_wc": recent_wc,
            "wc_cash_use": cash_use, "wc_revenue_change": revenue_change,
            "market_equity": equity, "gross_debt": debt}


def discount_rate(assumptions, risk_free):
    a = assumptions
    equity_cost = risk_free + a["beta"] * a["erp"]
    debt_cost = risk_free + a["debt_spread"]
    weight = a["debt_weight"] / 100
    wacc = equity_cost * (1 - weight) + debt_cost * (1 - a["tax"] / 100) * weight
    return {"risk_free": risk_free, "equity_cost": equity_cost, "debt_cost": debt_cost, "wacc": wacc}


def project(company, a, risk_free, financing=None, investment_value=None, inventory_stress=0):
    facts = {key: fact["value"] for key, fact in company["facts"].items()}
    discount = discount_rate(a if financing is None else financing, risk_free)
    wacc = discount["wacc"] / 100
    terminal_growth = a["terminal_growth"] / 100
    if wacc <= terminal_growth:
        raise ValueError("折现率必须高于永续增长率。")
    if a["terminal_roic"] <= a["terminal_growth"]:
        raise ValueError("终值新增资本回报率必须高于永续增长率。")

    revenue = facts["revenue"]
    start_margin = facts["operating_profit"] / revenue
    depreciation_ratio = a.get("depreciation_ratio", facts["depreciation"] / revenue * 100) / 100
    start_capex = facts["capex"] / revenue
    rows = []
    for year in range(1, 6):
        previous = revenue
        revenue *= 1 + a["growth"] / 100
        progress = year / 5
        margin = start_margin + (a["margin"] / 100 - start_margin) * progress
        capex_ratio = start_capex + (a["capex_ratio"] / 100 - start_capex) * progress
        operating_profit = revenue * margin
        nopat = operating_profit * (1 - a["tax"] / 100)
        depreciation = revenue * depreciation_ratio
        capex = revenue * capex_ratio
        working_capital = (revenue - previous) * a["working_capital"] / 100
        extra_inventory = inventory_stress if year == 1 else 0
        fcff = nopat + depreciation - capex - working_capital - extra_inventory
        rows.append(dict(year=year, revenue=revenue, operating_profit=operating_profit, nopat=nopat,
                         depreciation=depreciation, capex=capex, working_capital=working_capital,
                         inventory_stress=extra_inventory,
                         fcff=fcff, present_value=fcff / (1 + wacc) ** year))

    terminal_nopat = rows[-1]["nopat"] * (1 + terminal_growth)
    terminal_reinvestment = terminal_nopat * a["terminal_growth"] / a["terminal_roic"]
    terminal_fcff = terminal_nopat - terminal_reinvestment
    terminal_value = terminal_fcff / (wacc - terminal_growth)
    terminal_pv = terminal_value / (1 + wacc) ** 5
    explicit_pv = sum(row["present_value"] for row in rows)
    enterprise = explicit_pv + terminal_pv
    if investment_value is None:
        investment_value, _, _ = investment_values(company, {})
    equity = enterprise + facts["cash"] + investment_value - facts["debt"] - facts["minority"]
    return dict(rows=rows, rates=discount, explicit_pv=explicit_pv, terminal_pv=terminal_pv,
                terminal_nopat=terminal_nopat, terminal_fcff=terminal_fcff, terminal_reinvestment=terminal_reinvestment,
                terminal_value=terminal_value,
                enterprise=enterprise, equity=equity, investment_value=investment_value, per_share=equity / facts["shares"],
                terminal_weight=terminal_pv / enterprise if enterprise > 0 else None)


def reverse_growth(company, assumptions, risk_free, price, investment_value=None, inventory_stress=0):
    """Find roots within displayed bounds, allowing a non-monotonic valuation curve."""
    if price is None:
        return {"status": "no_price", "roots": []}

    _, lower, upper = INPUTS["growth"]

    def difference(growth):
        value = project(company, {**assumptions, "growth": growth}, risk_free, investment_value=investment_value,
                        inventory_stress=inventory_stress)
        return value["per_share"] - price

    roots = []
    left, left_diff = lower, difference(lower)
    if abs(left_diff) < 1e-8:
        roots.append(float(left))
    for right in range(lower + 1, upper + 1):
        right_diff = difference(right)
        if abs(right_diff) < 1e-8:
            roots.append(float(right))
        elif abs(left_diff) >= 1e-8 and left_diff * right_diff < 0:
            low, high = left, right
            low_diff = left_diff
            for _ in range(42):
                middle = (low + high) / 2
                middle_diff = difference(middle)
                if low_diff * middle_diff <= 0:
                    high = middle
                else:
                    low, low_diff = middle, middle_diff
            roots.append((low + high) / 2)
        left, left_diff = right, right_diff
    return {"status": "found" if roots else "outside_range", "roots": roots, "bounds": [lower, upper]}


def number(value, label, minimum, maximum):
    if type(value) not in (int, float) or not minimum <= value <= maximum or not isfinite(value):
        raise ValueError(f"{label}须在 {minimum} 到 {maximum} 之间。")
    return float(value)


def investment_values(company, overrides, preset="基准"):
    assets = company.get("investment_assets", [])
    if not isinstance(overrides, dict) or set(overrides) - {asset["id"] for asset in assets}:
        raise ValueError("投资资产无法识别。")
    if not assets:
        value = company["facts"]["investments"]["value"]
        return value, value, []

    rows = []
    for asset in assets:
        base_retention = asset["retained"]["基准"]
        retention = number(overrides.get(asset["id"], asset["retained"][preset]), f"{asset['label']}计入比例", 0, 100)
        rows.append(dict(id=asset["id"], baseline_retention=base_retention, retention=retention,
                         baseline_value=asset["value"] * base_retention / 100,
                         scenario_value=asset["value"] * retention / 100))
    return sum(row["baseline_value"] for row in rows), sum(row["scenario_value"] for row in rows), rows


def quote_projection(projection, shares_per_unit, fx_rate):
    ordinary = projection["per_share"]
    return {**projection, "per_ordinary_share": ordinary, "per_share": ordinary * shares_per_unit / fx_rate}


def compare(company, reference_rate, request):
    use_filings = request.get("use_filing_defaults", False)
    profile = company.get("filing_calibration")
    if not isinstance(use_filings, bool) or (use_filings and profile is None):
        raise ValueError("该标的无三年财报校准。")
    defaults = profile if use_filings else company
    base = defaults["assumptions"]
    legacy_inputs = {"working_capital": ("营运资本比例", -40, 60)} if not use_filings and "working_capital_profile" not in company else {}
    accepted_inputs = {**INPUTS, **legacy_inputs}
    overrides = request.get("assumptions", {})
    if not isinstance(overrides, dict) or set(overrides) - accepted_inputs.keys():
        raise ValueError("估值参数无法识别。")
    supplied = {key: number(value, *accepted_inputs[key]) for key, value in overrides.items()}
    if company.get("manual_terminal") and not use_filings:
        terminal_fields = ("terminal_growth", "terminal_roic")
        if set(terminal_fields) - supplied.keys():
            raise ValueError("请填写永续增长率和终值新增资本回报率后再计算估值。")
        base = {**base, **{key: supplied[key] for key in terminal_fields}}
    label = request.get("preset", "基准")
    if not isinstance(label, str) or label not in defaults["presets"]:
        raise ValueError("估值预设无法识别。")
    credit_stress = request.get("credit_stress", False)
    if not isinstance(credit_stress, bool) or (credit_stress and "credit_stress" not in company):
        raise ValueError("该标的无此信用传导情景。")
    scenario = {**base, **defaults["presets"][label], **(company["credit_stress"] if credit_stress else {}),
                **supplied}
    inventory_stress = number(request.get("inventory_stress", 0), "首年额外存货占用（百万人民币）", 0, 1_000_000)
    if inventory_stress and "inventory_stress" not in company:
        raise ValueError("该标的无库存压力测试。")
    shock = number(request.get("rate_shock_bp", 0), "无风险利率变动（bp）", -200, 300)
    price = request.get("price")
    if price is not None:
        price = number(price, "参考股价", 0.001, 1_000_000)
    quote = company.get("quote", {})
    shares_per_unit = quote.get("shares_per_unit", 1)
    base_fx = quote.get("fx", {}).get("value", 1)
    if "fx_rate" in request and not quote.get("fx"):
        raise ValueError("该标的使用同币种估值。")
    fx_rate = number(request.get("fx_rate", base_fx), "汇率（每计价币单位的模型币）", 0.000001, 1_000_000)
    base_investment, current_investment, investment_rows = investment_values(company, request.get("investment_retention", {}), label)
    shocked_rate = reference_rate + shock / 100
    baseline = quote_projection(project(company, base, reference_rate, investment_value=base_investment), shares_per_unit, base_fx)
    operations = quote_projection(project(company, scenario, reference_rate, financing=base,
                                           investment_value=base_investment), shares_per_unit, base_fx)
    rates = quote_projection(project(company, base, shocked_rate, financing=scenario,
                                      investment_value=base_investment), shares_per_unit, base_fx)
    combined = quote_projection(project(company, scenario, shocked_rate, investment_value=current_investment,
                                        inventory_stress=inventory_stress), shares_per_unit, fx_rate)
    base_value = baseline["per_share"]
    operations_delta = operations["per_share"] - base_value
    rate_delta = rates["per_share"] - base_value
    total_delta = combined["per_share"] - base_value
    investment_delta = (current_investment - base_investment) / company["facts"]["shares"]["value"] * shares_per_unit / base_fx
    inventory_delta = -inventory_stress / (1 + combined["rates"]["wacc"] / 100) / company["facts"]["shares"]["value"] * shares_per_unit / base_fx
    fx_delta = combined["per_share"] - combined["per_ordinary_share"] * shares_per_unit / base_fx

    preset_rate = company.get("reference_rate", {}).get("value", reference_rate)
    presets = {}
    for preset_label, changes in defaults["presets"].items():
        _, investment, _ = investment_values(company, {}, preset_label)
        preset = project(company, {**base, **changes}, preset_rate, investment_value=investment)
        presets[preset_label] = preset["per_share"] * shares_per_unit / base_fx

    return dict(baseline=baseline, operations=operations, rates=rates, combined=combined,
                deltas=dict(operations=operations_delta, rates=rate_delta, total=total_delta,
                            investment=investment_delta, fx=fx_delta, inventory=inventory_delta,
                            interaction=total_delta - operations_delta - rate_delta - investment_delta - fx_delta - inventory_delta),
                baseline_assumptions=base, assumptions=scenario, rate_shock_bp=shock,
                inventory_stress=inventory_stress,
                conversion=dict(fx_rate=fx_rate, baseline_fx=base_fx, shares_per_unit=shares_per_unit),
                investment_rows=investment_rows,
                implied=reverse_growth(company, scenario, shocked_rate,
                                       price * fx_rate / shares_per_unit if price is not None else None,
                                       current_investment, inventory_stress),
                presets=presets)
