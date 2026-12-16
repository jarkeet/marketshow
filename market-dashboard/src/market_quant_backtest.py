"""Interactive quantitative backtest service for /quant-backtest/."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
import math
import threading
import time
from typing import Any

import numpy as np
import pandas as pd
import requests

from market_index_backtest import (
    CASH_ANNUAL_YIELD,
    MODEL_A_REPORT_GROUPS,
    ONE_WAY_COST_RATE,
    TRADING_DAYS_PER_YEAR,
    MeanReversionParams,
    SectorTrendParams,
    STRATEGY_ALIASES,
    STRATEGY_NAMES,
    ValuationTrendParams,
    ValuePyramidParams,
    compute_features,
    compute_sector_trend_features,
    current_backtest_data_slot,
    evaluate_acceptance,
    evaluate_sample_sufficiency,
    first_valid_signal_index,
    load_index_dataset,
    run_benchmark,
    run_mean_reversion,
    run_sector_trend,
    run_valuation_trend,
    run_value_pyramid,
    summarize_curve,
)
from market_index_valuation import MARKET_TZ


_CACHE_LOCK = threading.Lock()
_CACHE_DATA_SLOT: str | None = None
_RAW_DF_CACHE: dict[str, pd.DataFrame] = {}
_BASE_FEAT_CACHE: dict[str, tuple[pd.DataFrame, int]] = {}
_FEAT_ARRAY_CACHE: dict[str, dict[str, Any]] = {}
_CURVE_CACHE: dict[tuple[Any, ...], tuple[pd.DataFrame, Any]] = {}
_SUMMARY_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_MAX_CURVE_CACHE = 800

ORDERED_MODEL_KEYS: tuple[str, ...] = ("model_a", "model_b", "model_c", "model_d")
ACCEPTANCE_KIND_BY_MODEL = {
    "model_a": "pyramid",
    "model_b": "trend",
    "model_c": "sector_trend",
    "model_d": "mean_reversion",
}

SPEC_MAP: dict[str, dict[str, Any]] = {}
GROUPS_CATALOG: list[dict[str, Any]] = []
for _grp in MODEL_A_REPORT_GROUPS:
    _grp_specs = []
    for _sp in _grp["specs"]:
        _enriched = {
            **_sp,
            "group_id": _grp["id"],
            "group_category": _grp["category"],
        }
        SPEC_MAP[_sp["slug"]] = _enriched
        _grp_specs.append({
            "slug": _sp["slug"],
            "code": _sp["code"],
            "name": _sp["name"],
            "metric": _sp["metric"],
            "val_label": _sp.get("val_label", ""),
        })
    GROUPS_CATALOG.append({
        "id": _grp["id"],
        "category": _grp["category"],
        "title": _grp["title"],
        "specs": _grp_specs,
    })

ALL_SLUGS: list[str] = [s["slug"] for g in GROUPS_CATALOG for s in g["specs"]]

MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "model_a": {
        "key": "model_a",
        "alias": STRATEGY_ALIASES["model_a"],
        "short_name": "深值金字塔狙击",
        "full_name": STRATEGY_NAMES["model_a"],
        "tagline": "适用：沪深300、上证50等成熟宽基，擅长熊市低位耐心抄底、牛市高位止盈",
        "accent_color": "#1d4ed8",
        "supports_episodes": True,
        "overview": (
            "以 5~10 年双窗口严格历史估值分位为核心锚点，只在深度低估区（≤20%）且基本面未恶化、"
            "价格出现「站稳 MA30 放量转折」或「极低估超卖 RSI 修复」时分批金字塔建仓；"
            "利用动态 7 年低估护盾过滤底部恐慌震荡，待估値进入高位预警/极端区后沿均线与 ATR 移动止盈。"
        ),
        "suitable_for": [
            "上证50、沪深300、上证指数、创业板指等成熟稳态宽基（满10年完整牛熊）",
            "中证红利等估值中枢长期均值回归的价值风格指数",
        ],
        "not_suitable_for": [
            "估值中枢永久下移或长熊衰退板块（如中概互联、800地产）",
            "高弹性成长拔估值主升赛道（如新能源车、半导体、中证白酒）",
            "估值历史不足 10 年的新指数（如科创综指、北证50）",
        ],
        "design_philosophy": {
            "core_thesis": "先估值、后动量：只在历史低估安全边际区寻找趋势转折或超冷修复买点，以金字塔结构低买高卖、并用 7 年护盾防止在成熟宽基黄金坑里被震荡洗出。",
            "alpha_source": "赚取「历史均值回归 + 熊末牛初筹码重定价」的超额收益，并通过高位估值区间主动降仓锁住利润、躲开泡沫破裂后 70%+ 回撤。",
            "pain_points_solved": [
                "解决纯左侧定投越跌越深、无止境扛单的资金效率低下问题",
                "解决 2024-09-30 等暴涨阳线途中仅因均线未上穿而触发机械止损的踏空问题",
                "对上市不满 7 年、估值标尺尚未稳定的新指数自动停用免止损护盾，严防接飞刀",
            ],
        },
        "scenarios": {
            "best_regime": "历史满 10 年以上、经历过完整牛熊周期且长期估值中枢稳定（无永久下台阶风险）的核心宽基与纯红利指数（如沪深300、上证50、创业板指、中证红利）。",
            "weak_regime": "遭遇永久性估值中枢下移的板块（中概互联、800地产）、长期高估值成长主升赛道（半导体、白酒、新能源）以及上市不足 10 年的新指数。",
        },
        "lifecycle_stages": [
            {
                "key": "signals",
                "badge": "核心指标",
                "title": "估值双窗口标尺与隐含基本面验真",
                "summary": "用近 5 年与近 10 年严格向后分位的等权均值刻画估值位置，并检验指数隐含盈利/净资产是否断崖恶化。",
                "formulas": [
                    {
                        "label": "双窗口严格向后历史估值分位（零未来函数）",
                        "tex": "P_{\\text{val}}(t) = 0.5 \\cdot \\text{Pct}_{5\\text{Y}}(t) + 0.5 \\cdot \\text{Pct}_{10\\text{Y}}(t) \\\\ \\text{Pct}_W(t) = \\frac{1}{|H_W(t)|} \\sum_{\\tau \\in H_W(t)} \\mathbb{I}\\!\\left(\\text{Val}(\\tau) < \\text{Val}(t)\\right), \\quad H_W(t) = [t-W,\\, t-1]",
                    },
                    {
                        "label": "隐含基本面（EPS / BVPS）增速校验",
                        "tex": "F(t) = \\frac{\\text{Close}(t)}{\\text{Val}(t)}, \\quad g_{60}(t) = \\frac{F(t)}{F(t-60)} - 1, \\quad g_{20}(t) = \\frac{F(t)}{F(t-20)} - 1 \\\\ \\text{FundOK}(t) \\iff \\left(g_{60}(t) \\ge -5\\%\\right) \\lor \\left(g_{20}(t) > 0\\right)",
                    },
                ],
                "rules": [
                    "所有窗口严格只取 [t-W, t-1] 的历史数据，至少预热 250 个交易日（约 1 年），杜绝任何未来函数。",
                    "PE 口径下 Close/PE 即为指数隐含 EPS，PB 口径下即为隐含 BVPS；若基本面 60 日跌幅超过 5% 且短期 20 日未企稳，禁止抄底。",
                ],
                "rationale": "5 年窗口捕捉中期估值切换，10 年窗口锚定跨周期中枢，二者各占 50% 避免单一窗口钝化。",
            },
            {
                "key": "entry",
                "badge": "建仓逻辑",
                "title": "低估区（≤20%）右侧转折或极冷超卖修复建 40% 底仓",
                "summary": "空仓状态下，必须先确认估值便宜且基本面未崩坏，再由「放量趋势转折」或「极低估 RSI 修复」任一触发 40% 首次建仓。",
                "formulas": [
                    {
                        "label": "首次建仓触发全式（次日开盘成交 40% 底仓）",
                        "tex": "\\text{Entry}(t) \\iff \\left(P_{\\text{val}}(t) \\le 20\\%\\right) \\land \\text{FundOK}(t) \\land \\left(\\text{TrendTurn}(t) \\lor \\text{OversoldBounce}(t)\\right) \\Rightarrow W_{\\text{target}} = 40\\%",
                    },
                    {
                        "label": "两条子触发路径定义",
                        "tex": "\\text{TrendTurn}(t) \\iff \\left(\\text{Close}_t > \\text{MA}_{30,t}\\right) \\land \\left(\\text{Close}_{t-1} > \\text{MA}_{30,t-1}\\right) \\land \\left(\\text{MA}_{30,t} > \\text{MA}_{30,t-5}\\right) \\land \\left(\\exists k \\in [t-2,t]:\\, \\text{Close}_k > \\text{Open}_k \\land \\text{VR}_{20,k} \\ge 1.25\\right) \\\\ \\text{OversoldBounce}(t) \\iff \\left(P_{\\text{val}}(t) \\le 10\\%\\right) \\land \\left(\\text{RSI}_{14}(t) \\ge 30\\right) \\land \\left(\\min_{k \\in [t-4,t]} \\text{RSI}_{14}(k) < 25\\right)",
                    },
                ],
                "rules": [
                    "路径 A（趋势转折建仓）：连续 2 日收盘站稳 MA30、MA30 斜率向上，且近 3 日出现放量阳线（成交量 ≥ 1.25 倍 20 日均量）。",
                    "路径 B（极冷超卖修复建仓）：估值跌入 ≤10% 极冷冰点、近 5 日 RSI14 曾跌破 25 极度恐慌，并于 t 日重新站回 RSI ≥ 30。",
                ],
                "rationale": "既避免在漫长下跌中过早买在半山腰，又能接住极端杀跌后的左侧黄金坑。",
            },
            {
                "key": "position",
                "badge": "加减仓逻辑",
                "title": "金字塔 40% → 70% → 100% 递进 + 70% 高估分批降仓",
                "summary": "持仓后支持一次左侧极端低估补仓（至 70%）与一次右侧站稳半年季线加满（至 100%），进入高位预警区则主动减仓 40%。",
                "formulas": [
                    {
                        "label": "动态目标仓位调整分段函数",
                        "tex": "W_{\\text{next}}(t) = \\cases{ \\min(75\\%,\\, W_t + 30\\%) & \\text{HistYears}(t) \\ge 7 \\land \\text{unrl}_t \\le -10\\% \\land P_{\\text{val}}(t) \\le 10\\% \\land \\text{Close}_t > \\text{Open}_t \\text{（左侧补仓，限1次）} \\\\ 100\\% & \\neg\\text{WarnTrimmed} \\land W_t < 99\\% \\land \\text{Close}_t > \\text{MA}_{60,t} \\land P_{\\text{val}}(t) \\le 40\\% \\text{（右侧加满）} \\\\ 0.60 \\cdot W_t & P_{\\text{val}}(t) \\ge 70\\% \\land \\neg\\text{WarnTrimmed} \\land W_t > 31\\% \\text{（高估减仓40%）} }",
                    },
                ],
                "rules": [
                    "「低位金字塔补仓」受 7 年成熟样本门控约束，且每轮持仓生命周期最多触发 1 次，防止无止境补仓。",
                    "「站稳 MA60 加满」仅在未进入高估预警且分位仍 ≤ 40% 偏低区间时执行。",
                    "当估值升破 70% 分位且尚未触发移动止盈清仓前，先削减 40% 仓位（保留原仓位的 60% 继续参与泡沫尾部）。",
                ],
                "rationale": "用 40% 底仓控制试错成本，把重仓留给低位确认或右侧站稳 60 日线后的主升阶段。",
            },
            {
                "key": "take_profit",
                "badge": "止盈逻辑",
                "title": "高估分位移动追踪 + 极高估收紧 + 盈利回撤保护",
                "summary": "估值越贵止盈追踪线越紧，叠加浮盈≥15% 后跌破季线且回吐半数利润时的保护线。",
                "formulas": [
                    {
                        "label": "分段止盈离场条件（满足任一条即于次日开盘清仓）",
                        "tex": "\\text{Exit}_{\\text{TP}}(t) \\iff \\cases{ P_{\\text{val}}(t) \\ge 85\\% \\land \\left(\\text{Close}_t < \\text{MA}_{10,t} \\lor 1 - \\frac{\\text{Close}_t}{\\text{Peak}_t} \\ge 5\\%\\right) & \\text{（极高估快速撤退）} \\\\ P_{\\text{val}}(t) \\ge 70\\% \\land \\left(\\text{Close}_t < \\text{MA}_{30,t} \\lor 1 - \\frac{\\text{Close}_t}{\\text{Peak}_t} \\ge \\max\\!\\left(\\frac{2.5 \\cdot \\text{ATR}_{14,t}}{\\text{Peak}_t},\\, 8\\%\\right)\\right) & \\text{（高估ATR移动止盈）} \\\\ \\text{PeakGain}_t \\ge 15\\% \\land \\text{Close}_t < \\text{MA}_{60,t} \\land \\text{unrl}_t \\le 0.5 \\cdot \\text{PeakGain}_t & \\text{（盈利保护止盈）} }",
                    },
                ],
                "rules": [
                    "其中 Peak_t 为本轮持仓期间出现过的最高收盘价，unrl_t = Close_t / AvgCost - 1，PeakGain_t = Peak_t / AvgCost - 1。",
                    "当未到 70% 高估分位时，若从最高浮盈（≥15%）回吐至一半且跌破 MA60 生命线，也会触发盈利保护止盈。",
                ],
                "rationale": "估值便宜时允许充分容忍波动不轻易交出筹码；一旦进入高估区间则越涨越收紧防吐回。",
            },
            {
                "key": "stop_loss",
                "badge": "止损风控",
                "title": "动态 7 年低估护盾 + 破位下跌防误杀逻辑证伪止损",
                "summary": "仅在历史满 7 年且仍处 ≤20% 低估时屏蔽割肉；其余情形若浮亏 -12% 且基本面/前低证伪、并确认阴线破位则坚决止损。",
                "formulas": [
                    {
                        "label": "动态护盾与下行确认门控",
                        "tex": "\\text{Shield}(t) \\iff \\left(\\text{HistYears}(t) \\ge 7.0\\right) \\land \\left(P_{\\text{val}}(t) \\le 20\\%\\right) \\\\ \\text{DownTrend}(t) \\iff \\left(\\text{Close}_t < \\text{MA}_{30,t}\\right) \\land \\left(\\text{Close}_t < \\text{MA}_{10,t}\\right) \\land \\left(\\text{Close}_t < \\text{Close}_{t-1}\\right)",
                    },
                    {
                        "label": "逻辑证伪硬止损触发式",
                        "tex": "\\text{HardStop}(t) \\iff \\neg\\text{Shield}(t) \\land \\text{DownTrend}(t) \\land \\left(\\text{unrl}_t \\le -12\\%\\right) \\land \\left(g_{60}(t) < -15\\% \\lor \\text{Close}_t < \\text{Low}_{60,\\text{entry}}\\right) \\Rightarrow W_{\\text{target}} = 0\\%",
                    },
                ],
                "rules": [
                    "DownTrend 要求收盘同时低于 MA30 与 MA10 且当日收跌，彻底杜绝如 2024-09-30 单日大阳线暴涨途中触及止损线的误杀。",
                    "若历史样本不满 7 年（如科创50 等次新指数），护盾强制关闭，不盲信短历史分位而死扛。",
                ],
                "rationale": "用 7 年统计底线保护成熟宽基不割在黎明前，同时用基本面与前低双重证伪+下行门控守住风险下限。",
            },
        ],
        "algorithm_steps": [
            {
                "step": "1. 双窗口历史估值分位",
                "formula": "P_val(t) = 0.5 × Pct_5Y(t) + 0.5 × Pct_10Y(t)",
                "detail": "严格只用第 t 日之前 1250 与 2430 交易日的估值数据计算历史分位（绝无未来函数），并校验隐含盈利/净资产 60 日增速 g_fund_60 ≥ -5% 或 20 日 > 0。",
                "purpose": "锁定历史低估区间并剔除基本面断崖恶化的价值陷阱。",
            },
            {
                "step": "2. 建仓与金字塔补仓",
                "formula": "低估 ≤ buy_pct(20%) + (连2日>MA30放量转折 或 分位≤10%且RSI修复) → 40%",
                "detail": "首次触发建 40% 底仓；若历史已满 7 年且浮亏≤-10% 叠加极低估(≤10%)与收阳，触发一次 +30% 金字塔补仓（至70%）；站稳 MA60 且分位 ≤40% 加满 100%。",
                "purpose": "右侧趋势确认打底仓，左侧极冷区从容摊薄成本。",
            },
            {
                "step": "3. 动态 7 年护盾与防误杀止损",
                "formula": "护盾开启：样本满 7 年 且 P_val(t) ≤ 20% → 屏蔽逻辑证伪止损",
                "detail": "仅当未受护盾保护、浮亏 ≤ -12%、逻辑证伪（盈利跌<-15% 或 破60日低点）且同时满足 Close < MA30 & MA10 & 当日收跌时才触发清仓。",
                "purpose": "避免大阳线暴涨途中错杀，同时对短历史新指数自动解除死扛。",
            },
            {
                "step": "4. 高估分段移动止盈",
                "formula": "分位 ≥ 70% 减仓40%+ATR移动止盈；分位 ≥ 85% 破 MA10/回撤5% 全清",
                "detail": "估值进入高位区间先落袋 40%，余仓按 2.5 倍 ATR 与 8% 回撤（或跌破 MA30）追踪；进入 85% 极高估泡沫区收紧至 MA10 与 5% 回撤。",
                "purpose": "兼顾高估减仓与顺势吃完整段估值泡沫主升。",
            },
        ],
        "params_schema": [
            {"key": "buy_pct", "label": "低估建仓/护盾分位", "type": "float", "unit": "%", "display_scale": 100, "default": 0.20, "min": 5, "max": 40, "step": 1, "description": "综合估值分位 ≤ 该值才允许开仓（并同步作为护盾分位阈值）。"},
            {"key": "initial_pos", "label": "首次底仓比例", "type": "float", "unit": "%", "display_scale": 100, "default": 0.40, "min": 20, "max": 80, "step": 5, "description": "触发首次建仓信号后买入的目标仓位比例。"},
            {"key": "ma_fast", "label": "转折趋势均线 (MA)", "type": "int", "unit": "日", "display_scale": 1, "default": 30, "min": 10, "max": 60, "step": 5, "description": "建仓转折确认与高估移动止盈参考的均线周期。"},
            {"key": "ma_mid", "label": "加满仓中期均线", "type": "int", "unit": "日", "display_scale": 1, "default": 60, "min": 30, "max": 120, "step": 5, "description": "站稳该均线且处于偏低估区间时从底仓加满至 100%。"},
            {"key": "warn_pct", "label": "高估减仓分位", "type": "float", "unit": "%", "display_scale": 100, "default": 0.70, "min": 50, "max": 90, "step": 5, "description": "估值达到该分位后减仓 40% 并启动移动止盈追踪。"},
            {"key": "extreme_pct", "label": "极高估收紧分位", "type": "float", "unit": "%", "display_scale": 100, "default": 0.85, "min": 70, "max": 98, "step": 1, "description": "估值超过该分位后收紧为 MA10 / 5% 回撤快速离场。"},
            {"key": "stop_loss", "label": "逻辑证伪止损线", "type": "float", "unit": "%", "display_scale": 100, "default": -0.12, "min": -30, "max": -5, "step": 1, "description": "护盾未生效时，浮亏达到该阈值且破位下跌触发清仓。"},
            {"key": "shield_min_years", "label": "护盾最低历史门槛", "type": "float", "unit": "年", "display_scale": 1, "default": 7.0, "min": 0, "max": 15, "step": 1, "description": "仅当历史数据满该年数时才启用低估免止损护盾。"},
            {"key": "require_downtrend_for_stop", "label": "暴涨防误杀门控", "type": "bool", "unit": "", "display_scale": 1, "default": True, "min": 0, "max": 1, "step": 1, "description": "止损必须同时满足跌破均线且当日收跌，不在上涨阳线止损。"},
        ],
    },
    "model_b": {
        "key": "model_b",
        "alias": STRATEGY_ALIASES["model_b"],
        "short_name": "估值趋势动态仓位",
        "full_name": STRATEGY_NAMES["model_b"],
        "tagline": "适用：全市场稳健配置与高波动震荡指数，随估值与趋势自动调仓、主打少亏抗跌",
        "accent_color": "#0f766e",
        "supports_episodes": False,
        "overview": (
            "以连续动态仓位替代离散满仓空仓：由估值分位线性决定仓位天花板，再乘以四项均线多头得分系数"
            "（空头保留 35% 底仓系数、多头放大至 100%），并在高位分位破 MA20 时强力熔断清仓。"
            "在全市场 39 只指数中以最低平均回撤与高回撤达标率见长。"
        ),
        "suitable_for": [
            "不区分行业类型的全天候省心稳健配置（回撤控制全市场第一）",
            "证券公司、深证成指、机器人等高波动震荡指数",
        ],
        "not_suitable_for": [
            "估值相对分位易发生结构漂移、需要吃足反弹弹性的银行/煤炭（模型 D 更佳）",
            "需要长期满仓吃泡沫主升的强动量成长赛道（模型 C 更佳）",
        ],
        "design_philosophy": {
            "core_thesis": "估值定仓位天花板（越便宜上限越高），均线多头强度定油门深浅（空头留 35% 底仓、多头给足 100%），并用高估破位熔断直接归零，追求全市场最优的卡玛比率与回撤控制。",
            "alpha_source": "通过「估值与趋势的乘法协同」在低迷震荡期自动降仓避险、在高估拐点果断熔断逃顶，全市场 39 只指数回撤达标率高达 94.9%。",
            "pain_points_solved": [
                "解决离散开平仓模型容易在临界点反复打脸、或长期空仓踏空慢牛的问题",
                "通过 35% 空头保底乘数防止底部极低估阶段被洗盘彻底震出",
                "在高位 ≥70% 分位跌破 MA20 时直接一键清仓熔断，避免戴维斯双杀",
            ],
        },
        "scenarios": {
            "best_regime": "全天候分散配置、对最大回撤极度敏感的场景，或波动剧烈的高 Beta 震荡市（如证券公司、机器人、5G 通信、深证成指）。",
            "weak_regime": "相对 PB 历史分位因 5 年窗口填充而严重向上漂移的慢牛修复期（如 2025–2026 中证银行、2022–2026 中证煤炭，可用模型 D 替代），以及高估值持续拔高的科技单边牛市（模型 C 更佳）。",
        },
        "lifecycle_stages": [
            {
                "key": "signals",
                "badge": "核心指标",
                "title": "估值基础额度 S_val(t) 与四因子趋势得分 T_score(t)",
                "summary": "先将综合估值分位线性映射为 [0, 1] 基础额度，再用 4 个均线条件评估当前趋势顺风程度。",
                "formulas": [
                    {
                        "label": "估值基础仓位上限与 4 因子趋势乘数",
                        "tex": "S_{\\text{val}}(t) = \\text{clip}\\!\\left(\\frac{\\text{val}_{\\text{high}} - P_{\\text{val}}(t)}{\\text{val}_{\\text{high}} - \\text{val}_{\\text{low}}},\\; 0,\\; 1\\right), \\quad \\text{默认 } [15\\%,\\, 80\\%] \\\\ T_{\\text{score}}(t) = \\mathbb{I}(\\text{Close}_t > \\text{MA}_{20,t}) + \\mathbb{I}(\\text{Close}_t > \\text{MA}_{60,t}) + \\mathbb{I}(\\text{Close}_t > \\text{MA}_{120,t}) + \\mathbb{I}(\\text{MA}_{20,t} > \\text{MA}_{60,t}) \\\\ M_{\\text{trend}}(t) = \\text{floor} + (1 - \\text{floor}) \\cdot \\frac{T_{\\text{score}}(t)}{4}, \\quad \\text{默认 floor} = 35\\%",
                    },
                ],
                "rules": [
                    "T_score(t) ∈ {0, 1, 2, 3, 4}，对应趋势乘数依次为 0.35、0.5125、0.675、0.8375、1.00。",
                    "估值同样采用 5 年与 10 年严格向后分位等权平均 P_val(t)，零未来函数。",
                ],
                "rationale": "乘法结构天然实现「低估空头轻仓熬底、低估多头满仓进攻、高估多头逐步兑现」。",
            },
            {
                "key": "entry",
                "badge": "建仓逻辑",
                "title": "连续动态目标仓位合成（随便宜与走强平滑进场）",
                "summary": "没有人为的离散买入开关；只要估值分位降到 80% 以下，模型就按公式计算每日理想目标仓位并分步建仓。",
                "formulas": [
                    {
                        "label": "连续目标仓位计算函数 W*(t)",
                        "tex": "W^*(t) = \\cases{ 0\\% & P_{\\text{val}}(t) \\ge 70\\% \\land \\text{Close}_t < \\text{MA}_{20,t} \\text{（高估破位熔断）} \\\\ S_{\\text{val}}(t) \\times M_{\\text{trend}}(t) & \\text{其余常规交易日} }",
                    },
                ],
                "rules": [
                    "当估值跌入 ≤15% 极低估区但均线仍处于 0 分空头时，目标仓位 = 100% × 35% = 35% 底仓。",
                    "当价格逐步站上 MA20 / MA60 / MA120 且 MA20 金叉 MA60（4 分多头）时，目标仓位随趋势分步抬升至 100%。",
                ],
                "rationale": "用连续比例缩放消除“买早套牢”与“买晚踏空”的二元焦虑。",
            },
            {
                "key": "position",
                "badge": "加减仓逻辑",
                "title": "带宽触发 + 周五例行再平衡纪律（防高频换手）",
                "summary": "日常波动导致的 1%~9% 小幅目标偏移不执行交易，仅当偏离达到 ±10% 带宽或自然周周五收盘时再平衡。",
                "formulas": [
                    {
                        "label": "实际调仓执行门控条件",
                        "tex": "\\text{Rebalance}(t) \\iff \\underbrace{\\left(W^*(t) = 0 \\land W_{\\text{cur}} > 0\\right)}_{\\text{高估熔断优先}} \\lor \\underbrace{\\left|W^*(t) - W_{\\text{cur}}\\right| \\ge 10\\%}_{\\text{周中偏离超带宽}} \\lor \\underbrace{\\left(\\text{IsFriday}(t) \\land \\left|W^*(t) - W_{\\text{cur}}\\right| > 0.01\\%\\right)}_{\\text{周五例行再平衡}}",
                    },
                ],
                "rules": [
                    "满足任一条件即在第 t+1 日开盘将仓位精准调整至 W*(t)；不满足则保持 W_cur 不变。",
                    "偏离带宽默认 10%，实盘中既能及时响应单日大涨大跌，又能省去大量琐碎手续费。",
                ],
                "rationale": "以周频再平衡为主骨架、带宽阈值为缓冲垫，兼顾跟踪精度与换手成本。",
            },
            {
                "key": "take_profit",
                "badge": "止盈逻辑",
                "title": "估值走高线性退潮 + 高估跌破 MA20 一键清仓熔断",
                "summary": "上涨过程中随着估值向 80% 逼近持续自动减仓落袋，若涨至 ≥70% 高估后转弱跌破 20 日均线则瞬间清零。",
                "formulas": [
                    {
                        "label": "高估退潮与熔断逃顶双机制",
                        "tex": "\\text{渐进兑现：}\\; P_{\\text{val}}(t) \\uparrow \\in [15\\%,\\, 80\\%] \\implies S_{\\text{val}}(t) = \\frac{0.80 - P_{\\text{val}}(t)}{0.65} \\downarrow \\to 0 \\\\ \\text{熔断清仓：}\\; \\left(P_{\\text{val}}(t) \\ge 70\\%\\right) \\land \\left(\\text{Close}_t < \\text{MA}_{20,t}\\right) \\implies W_{\\text{next}} = 0\\%",
                    },
                ],
                "rules": [
                    "高估熔断无需等到周五或达到 10% 带宽：只要当日收盘确认即可在次日开盘第一时间清仓。",
                    "即使未跌破 MA20，只要估值突破 80% 上限，常规额度也已提前收归至 0%。",
                ],
                "rationale": "涨时越涨越卖把收益锁进现金口袋，泡沫破灭第一时间零延迟离场。",
            },
            {
                "key": "stop_loss",
                "badge": "止损风控",
                "title": "双层防御控仓替代单笔硬止损（趋势降仓 + 熔断清零）",
                "summary": "模型 B 不设固定百分比止损，而是通过空头时压低趋势乘数与低估底仓约束，把账户最大回撤天然压在全市场最低水平。",
                "formulas": [
                    {
                        "label": "熊市被动缩仓与结构化防线",
                        "tex": "\\text{bear\\_cap}(t) = \\cases{ 0\\% & P_{\\text{val}}(t) \\ge 70\\% \\land \\text{Close}_t < \\text{MA}_{20,t} \\\\ 0.35 \\cdot S_{\\text{val}}(t) & T_{\\text{score}}(t) = 0 \\text{（跌破 MA20/60/120 全面空头）} }",
                    },
                ],
                "rules": [
                    "一旦价格趋势转空，趋势乘数从 1.00 逐档降至 0.35，自动砍掉 65% 的风险暴露。",
                    "该机制对极低估单边衰退（或相对分位低位硬扛）缺少绝对停损保险丝，因此银行/煤炭长期阴跌期会缓慢磨损收益。",
                ],
                "rationale": "牺牲少数极端单边市进攻性，换取全市场 39 只指数中位最大回撤仅 -25.9% 的顶级防御力。",
            },
        ],
        "algorithm_steps": [
            {
                "step": "1. 估值基础仓位 S_val(t)",
                "formula": "S_val(t) = clip((val_high - P_val(t)) / (val_high - val_low), 0, 1)",
                "detail": "当综合历史分位 ≤ val_low(15%) 时基础额度为 100%；随估值升高线性递减；达到 ≥ val_high(80%) 时归零。",
                "purpose": "越便宜可配权重越高，越贵越主动收缩风险敞口。",
            },
            {
                "step": "2. 均线趋势油门乘数 M_trend(t)",
                "formula": "M_trend(t) = trend_floor(0.35) + (1 - 0.35) × (T_score / 4)",
                "detail": "检验 4 个多头条件：Close>MA20、Close>MA60、Close>MA120、MA20>MA60，每满足 1 条得 1 分，将乘数从 35% 底仓线性放大至 100%。",
                "purpose": "弱势低估先拿底仓防踏空，右侧趋势确立再放大仓位。",
            },
            {
                "step": "3. 高估破位熔断",
                "formula": "P_val(t) ≥ breaker_pct(70%) 且 Close < MA20 → 目标仓位强制归零",
                "detail": "一旦处于高估区域并有效跌破 20 日短期趋势线，立即无条件次日开盘清仓逃顶。",
                "purpose": "截断高位戴维斯双杀，保护前期累计收益。",
            },
            {
                "step": "4. 带宽 + 周频调仓纪律",
                "formula": "熔断清仓 或 偏离 ≥ rebalance_band(10%) 或 周五微调",
                "detail": "日常微小波动不换手，仅在触发熔断、仓位偏离超过带宽或周五例行再平衡时于次日开盘调仓。",
                "purpose": "显著压缩交易摩擦成本。",
            },
        ],
        "params_schema": [
            {"key": "val_low", "label": "估值满配分位下界", "type": "float", "unit": "%", "display_scale": 100, "default": 0.15, "min": 5, "max": 35, "step": 1, "description": "估值分位 ≤ 该值时基础估值额度给满 100%。"},
            {"key": "val_high", "label": "估值归零分位上界", "type": "float", "unit": "%", "display_scale": 100, "default": 0.80, "min": 60, "max": 95, "step": 1, "description": "估值分位 ≥ 该值时常规估值额度归零。"},
            {"key": "breaker_pct", "label": "高估熔断阈值", "type": "float", "unit": "%", "display_scale": 100, "default": 0.70, "min": 50, "max": 95, "step": 1, "description": "估值 ≥ 该分位且收盘跌破 MA20 时触发强制清仓。"},
            {"key": "trend_floor", "label": "空头保底仓位系数", "type": "float", "unit": "%", "display_scale": 100, "default": 0.35, "min": 0, "max": 60, "step": 5, "description": "均线趋势得分为 0 时保留的最低底仓乘数。"},
            {"key": "rebalance_band", "label": "周中调仓偏离带宽", "type": "float", "unit": "%", "display_scale": 100, "default": 0.10, "min": 2, "max": 25, "step": 1, "description": "周中目标仓位与当前持仓差值达到该幅度时提前调仓。"},
        ],
    },
    "model_c": {
        "key": "model_c",
        "alias": STRATEGY_ALIASES["model_c"],
        "short_name": "行业趋势周线共振",
        "full_name": STRATEGY_NAMES["model_c"],
        "tagline": "适用：半导体、新能源、白酒、中概互联、恒生指数、深证成指等成长赛道与震荡主升指数",
        "accent_color": "#c2410c",
        "supports_episodes": True,
        "overview": (
            "彻底摆脱历史估值分位束缚，专为具有强景气周期、拔估值主升浪及宽幅震荡右侧主升段的指数打造："
            "在周线共振主纪律与周中放量大阳线抢跑 30% 基础上，新增考夫曼 20 日趋势效率比（ER20 ≥ 0.20）过滤横盘锯齿假突破，"
            "按 20 日实现波动率动态定仓，并配合日线 -12% 零护盾硬止损与乖离加速止盈减仓。"
        ),
        "suitable_for": [
            "高弹性科技/成长/消费赛道：半导体、新能源车、通信设备、云计算、中证白酒",
            "港股与新指数（历史估值不足 10 年）：中概互联、恒生指数、港股创新药、科创50、创业板50",
            "具备波段主升但平时拉锯较多的宽基指数：深证成指、中证500、中证1000 等（依赖 ER20 滤噪）",
        ],
        "not_suitable_for": [
            "缺乏趋势连续性、长期区间均值回归显著的银行与煤炭板块（易在窄幅摆动中反复止损，模型 D 更佳）",
            "多年单边下跌的长期衰退行业（如 800地产，慎用观望）",
        ],
        "design_philosophy": {
            "core_thesis": "彻底放弃失效的单一行业估值锚，纯粹以「考夫曼趋势效率比（ER20 ≥ 0.20）剔除横盘拉锯杂波 + 周线多头均线共振 + 周中放量大阳线先手 + 波动率定仓 + 日线无护盾硬止损」捕捉并骑行高弹性板块的主升大趋势。",
            "alpha_source": "依靠高盈亏比（常见 3.0 ~ 5.8）大波段截断亏损、让景气主升浪奔跑；叠加 ER20 效率过滤后，大幅砍掉弱趋势磨盘期的无效假突破，显著抬升胜率与卡玛比率。",
            "pain_points_solved": [
                "解决行业监管/周期重塑导致的估值中枢永久下移、模型 A 低估护盾锁死接飞刀问题",
                "解决成长/科技赛道起步估值高于 20% 分位、在黄金主升五年完全空仓的问题",
                "通过周中放量抢跑 30% 机制（C-B 升级版）解决只等周五收盘容易错过大阳线起爆点的问题",
                "通过考夫曼趋势效率比 ER20 ≥ 0.20 过滤低效横盘锯齿期假突破，将恒生指数、深证成指等震荡指数最大回撤大幅收敛至 ~20% 内",
            ],
        },
        "scenarios": {
            "best_regime": "具备鲜明产业周期与估值扩张动力的成长/科技/消费主升浪，以及经过 ER20 滤波后呈现清晰波段趋势的宽基与港股指数（如新能源汽车、半导体、通信设备、中概互联、中证白酒、恒生指数、深证成指、创业板50、科创50）。",
            "weak_regime": "缺乏趋势延续性、反复箱体高频揉搓的反趋势品种（如中证银行、中证煤炭，模型 D 更佳），以及长期无主升浪的单边阴跌衰退行业（800地产）。",
        },
        "lifecycle_stages": [
            {
                "key": "signals",
                "badge": "核心指标",
                "title": "多周期均线共振 Bull(t)、考夫曼趋势效率比 ER20(t) 与波动率控仓 Pos(t)",
                "summary": "用短中季三条均线定义多头共振结构，引入考夫曼 20 日趋势效率比 ER20(t)（净位移 ÷ 路径总路程）剔除横盘锯齿杂波，并按 20 日实现波动率归一化真实仓位。",
                "formulas": [
                    {
                        "label": "周线多头共振条件、日内量能脉冲与趋势纯度过滤",
                        "tex": "\\text{Bull}(t) \\iff \\left(\\text{MA}_{5,t} > \\text{MA}_{20,t}\\right) \\land \\left(\\text{Close}_t > \\text{MA}_{20,t}\\right) \\land \\left(\\text{Close}_t > \\text{MA}_{60,t}\\right) \\\\ \\text{RV}_{20}(t) = \\text{Std}_{20}(r_t) \\cdot \\sqrt{252}, \\quad \\text{VR}_{20}(t) = \\frac{\\text{Vol}_t}{\\text{MA}_{20}(\\text{Vol})_t}",
                    },
                    {
                        "label": "考夫曼 20 日趋势效率比 ER20(t)（入场纯度门槛）",
                        "tex": "\\text{ER}_{20}(t) = \\frac{\\left|\\text{Close}_t - \\text{Close}_{t-20}\\right|}{\\sum_{k=0}^{19} \\left|\\text{Close}_{t-k} - \\text{Close}_{t-k-1}\\right|} \\in [0, 1]",
                    },
                    {
                        "label": "目标波动率动态仓位映射",
                        "tex": "\\text{CalcPos}(t, \\text{base}) = \\text{clip}\\!\\left(\\text{base} \\cdot \\min\\!\\left(1.0,\\; \\frac{25\\%}{\\text{RV}_{20}(t)}\\right),\\; \\min(25\\%,\\, \\text{base}),\\; \\text{base}\\right)",
                    },
                ],
                "rules": [
                    "考夫曼效率比 ER20 越接近 1 代表过去 20 日价格走得越顺直；若低于 0.20（上蹿下跳的锯齿拉锯震荡，净位移不足总路程 20%），即使均线短暂金叉也禁止空仓开仓；可在右侧参数抽屉将 ER20 下限设为 0 关闭过滤。",
                    "高波动行业（如证券、半导体、中概互联年化波动率常达 35%~45%）会自动将满配仓位压缩至 55%~70%；低波医药/消费则允许接近 100% 满额。",
                    "所有参数均可于右侧抽屉定制，无任何估值分位依赖，新指数上市满 120 日即可运行。",
                ],
                "rationale": "在多头共振与等风险波动率定仓之上，增加一道非滞后（基于路程几何比）的趋势纯度闸门，专门拦截熊市/震荡市里的假金叉损耗。",
            },
            {
                "key": "entry",
                "badge": "建仓逻辑",
                "title": "ER20 滤波把关 + 周五常规共振建仓 + 周中放量阳线 30% 抢跑（C-B）",
                "summary": "仅当 ER20(t) ≥ min_er20（默认 0.20）确认非横盘噪音后，才允许空仓期在周五共振按半年线分级建仓，或周中放量大阳线先手抢跑 30%。",
                "formulas": [
                    {
                        "label": "趋势纯度门控有效多头信号",
                        "tex": "\\text{ValidBull}(t) \\iff \\text{Bull}(t) \\land \\left(\\text{ER}_{20}(t) \\ge E_{\\min}\\right), \\quad \\text{默认 } E_{\\min} = 0.20",
                    },
                    {
                        "label": "空仓入场双通道分段公式",
                        "tex": "W_{\\text{entry}}(t) = \\cases{ \\text{CalcPos}(t, 100\\%) & \\text{IsWeekEnd}(t) \\land \\text{ValidBull}(t) \\land \\text{Close}_t > \\text{MA}_{120,t} \\text{（半年线上主升建仓）} \\\\ \\text{CalcPos}(t, 50\\%) & \\text{IsWeekEnd}(t) \\land \\text{ValidBull}(t) \\land \\text{Close}_t \\le \\text{MA}_{120,t} \\text{（半年线下半仓试探）} \\\\ \\min\\!\\left(30\\%,\\, \\text{CalcPos}(t, \\text{base}_t)\\right) & \\neg\\text{IsWeekEnd}(t) \\land \\text{ValidBull}(t) \\land \\text{Surge}(t) \\text{（周中放量抢跑30%）} }",
                    },
                    {
                        "label": "周中放量阳线脉冲 Surge(t) 判定",
                        "tex": "\\text{Surge}(t) \\iff \\left(\\text{Close}_t > \\text{Open}_t\\right) \\land \\cases{ r_{1,t} \\ge 1.5\\% \\land \\text{VR}_{20,t} \\ge 1.25 & \\text{有成交量数据时} \\\\ r_{1,t} \\ge 2.5\\% & \\text{无成交量退化口径} }",
                    },
                ],
                "rules": [
                    "ER20 ≥ 0.20 仅在空仓开仓（Pos=0）时拦截低效噪音，绝不阻塞已持仓的加减仓、止盈或硬止损触发。",
                    "处于半年线 MA120 下方的跌深反弹初期，基准仓位强制减半（base=50%），防止熊市假突破深套；周中抢跑仓位上限锁定 30%，留给周五收盘做真伪确认。",
                ],
                "rationale": "用 ER20 守住起涨效率底线、用周中放量抢跑抓住真拐点第一根阳线、用周五收盘验真锁定安全度。",
            },
            {
                "key": "position",
                "badge": "加减仓逻辑",
                "title": "周五抢跑验真补仓 + 突破半年线加满 + 加速乖离减仓 40%",
                "summary": "周中抢跑仓位在周五收盘验证补齐或撤回；突破半年线且差额 >15% 顺势加满；暴涨远离季线 +25% 时减仓 40% 锁利。",
                "formulas": [
                    {
                        "label": "持仓动态加减仓与抢跑验真公式",
                        "tex": "W_{\\text{next}}(t) = \\cases{ 0.60 \\cdot W_t & \\neg\\text{Trimmed} \\land W_t \\ge 50\\% \\land \\frac{\\text{Close}_t}{\\text{MA}_{60,t}} - 1 \\ge 25\\% \\land \\text{unrl}_t \\ge 20\\% \\text{（加速乖离减仓40%）} \\\\ \\text{CalcPos}(t, \\text{base}_t) & \\text{EarlyBird} \\land \\text{IsWeekEnd}(t) \\land \\text{Bull}(t) \\land \\text{Target} > W_t + 5\\% \\text{（周五确认补仓）} \\\\ \\text{CalcPos}(t, 100\\%) & \\neg\\text{Trimmed} \\land \\text{IsWeekEnd}(t) \\land \\text{Bull}(t) \\land \\text{Close}_t > \\text{MA}_{120,t} \\land \\text{Target} > W_t + 15\\% \\text{（破半年线加满）} }",
                    },
                ],
                "rules": [
                    "加速乖离减仓为日频检查：一旦收盘相对 MA60 乖离达到 +25% 且浮盈 ≥ 20%，次日开盘立刻落袋 40%，余下 60% 仓位继续顺势拿完主升浪。",
                    "一旦执行过乖离止盈减仓，本轮剩余周期内不再重新加回重仓，避免山顶反复接盘。",
                ],
                "rationale": "脉冲暴涨后主动收割部分筹码降低波动回吐，同时为真牛市保留底仓骑行权。",
            },
            {
                "key": "take_profit",
                "badge": "止盈逻辑",
                "title": "周末短中均线死叉清仓 + 脉冲乖离先锁四成",
                "summary": "平时用周五收盘「MA5 < MA20 且 Close < MA20」统一做右侧趋势离场，过滤周中洗盘同时不陪长期阴跌。",
                "formulas": [
                    {
                        "label": "周五趋势破位离场信号",
                        "tex": "\\text{WeeklyExit}(t) \\iff \\text{IsWeekEnd}(t) \\land \\left(\\text{MA}_{5,t} < \\text{MA}_{20,t}\\right) \\land \\left(\\text{Close}_t < \\text{MA}_{20,t}\\right) \\Rightarrow W_{\\text{next}} = 0\\%",
                    },
                ],
                "rules": [
                    "若 MA5 仍保持在 MA20 上方且只是周中短暂回踩 MA20，只要未触及日线硬止损线即可拿住波段。",
                    "一旦周末收盘短中期均线死叉且失守 MA20，证明周线级别主升趋势终结，次周开盘清仓。",
                ],
                "rationale": "既保住了 2019–2020 白酒、半导体、新能源等连续数月的大趋势，又能在拐头第一周退出。",
            },
            {
                "key": "stop_loss",
                "badge": "止损风控",
                "title": "日线无护盾 -12% 硬止损 + 周五未确认抢跑撤回",
                "summary": "不设任何估值保护盾！任何交易日收盘浮亏 ≤ -12% 且跌破 MA20 收跌直接砍仓；周中抢跑若周五未保住共振亦立刻撤回。",
                "formulas": [
                    {
                        "label": "日线硬止损与抢跑证伪撤回公式",
                        "tex": "\\text{HardStop}(t) \\iff \\left(\\text{unrl}_t \\le -12\\%\\right) \\land \\left(\\text{Close}_t < \\text{MA}_{20,t}\\right) \\land \\left(\\text{Close}_t < \\text{Close}_{t-1}\\right) \\Rightarrow W_{\\text{next}} = 0\\% \\\\ \\text{RevokeEarly}(t) \\iff \\text{EarlyBird} \\land \\text{IsWeekEnd}(t) \\land \\neg\\text{Bull}(t) \\Rightarrow W_{\\text{next}} = 0\\%",
                    },
                ],
                "rules": [
                    "日线硬止损优先级高于一切周线规则，哪怕是周一刚开盘遇到周中黑天鹅暴跌也能在次日开盘截断亏损。",
                    "周中抢跑试错成本被严格控制在「30% 轻仓 × 1~3 天」，周五只要未确认多头共振就立刻撤回，绝不把轻仓抢跑拖成深套。",
                ],
                "rationale": "从机制根源防止单一行业出现政策突袭或业绩暴雷时亏损由 -10% 滑向 -50%。",
            },
        ],
        "algorithm_steps": [
            {
                "step": "1. ER20 纯度过滤 + 周线共振与周中抢跑",
                "formula": "ER20 ≥ 0.20 且 bull = (MA5 > MA20) 且 (Close > MA20) 且 (Close > MA60)",
                "detail": "空仓入场前先由考夫曼 20 日效率比拦截横盘锯齿；效率达标后，周五共振按半年线分级建仓，周一~周四放量阳线（日涨≥1.5% 且 量比≥1.25）先打 30% 试探仓。",
                "purpose": "砍掉横盘拉锯无效信号，同时不错过放量主升启动先手。",
            },
            {
                "step": "2. 半年线分级 + 目标波动率定仓",
                "formula": "实际仓位 = clip(base × min(1.0, target_vol / RV20), 25%, base)",
                "detail": "Close > MA120 时基准 base=100%，低于 MA120 仅用 50% 试探；再按 25% 目标年化波动率对高波行业自动降杠杆。",
                "purpose": "平衡反转早期的弹性与熊市反弹试错安全性。",
            },
            {
                "step": "3. 周五破位离场 + 加速乖离止盈",
                "formula": "破位：周五 MA5 < MA20 且 Close < MA20；止盈：浮盈≥20% 且 偏离MA60≥25% 减仓40%",
                "detail": "短中期均线死叉即周五收盘清仓，避免陪行业走完 1~3 年阴跌；暴涨加速远离季线时主动止盈 40% 锁利。",
                "purpose": "严格实现截断亏损、留住大趋势利润。",
            },
            {
                "step": "4. 日线零估值护盾硬止损",
                "formula": "持仓浮亏 ≤ daily_stop(-12%) 且 Close < MA20 且 当日收跌 → 立即清仓",
                "detail": "每日收盘独立风控，没有任何估值护盾拦截，周中闪崩次日开盘直接砍仓。",
                "purpose": "从根源杜绝行业景气逆转导致的深套。",
            },
        ],
        "params_schema": [
            {"key": "ma_short", "label": "短期快线周期", "type": "int", "unit": "日", "display_scale": 1, "default": 5, "min": 3, "max": 15, "step": 1, "description": "与中期均线构成周线金叉/死叉的快速均线。"},
            {"key": "ma_mid", "label": "中期防守均线", "type": "int", "unit": "日", "display_scale": 1, "default": 20, "min": 10, "max": 40, "step": 5, "description": "共振确认、日线止损及周线破位离场核心均线。"},
            {"key": "ma_trend", "label": "季度趋势均线", "type": "int", "unit": "日", "display_scale": 1, "default": 60, "min": 30, "max": 120, "step": 5, "description": "判定中期多头结构与计算乖离加速止盈的均线。"},
            {"key": "ma_long", "label": "半年线分级均线", "type": "int", "unit": "日", "display_scale": 1, "default": 120, "min": 60, "max": 250, "step": 10, "description": "高于该均线允许满仓基准，低于时试探半仓。"},
            {"key": "below_long_mult", "label": "半年线下试探仓位", "type": "float", "unit": "%", "display_scale": 100, "default": 0.50, "min": 0, "max": 100, "step": 10, "description": "价格位于 MA120 下方但共振成立时的基准试仓上限。"},
            {"key": "early_pos", "label": "周中放量抢跑仓位", "type": "float", "unit": "%", "display_scale": 100, "default": 0.30, "min": 0, "max": 60, "step": 5, "description": "周一至周四出现放量阳线共振时抢先买入的仓位上限。"},
            {"key": "target_vol", "label": "目标年化波动率", "type": "float", "unit": "%", "display_scale": 100, "default": 0.25, "min": 12, "max": 45, "step": 1, "description": "用于动态缩放行业仓位，越高代表对高波动容忍度越高。"},
            {"key": "daily_stop", "label": "日线硬止损线", "type": "float", "unit": "%", "display_scale": 100, "default": -0.12, "min": -25, "max": -5, "step": 1, "description": "无护盾硬止损阈值，跌破 MA20 且收跌时立即执行。"},
            {"key": "blowoff_bias60", "label": "加速乖离止盈阈值", "type": "float", "unit": "%", "display_scale": 100, "default": 0.25, "min": 10, "max": 50, "step": 5, "description": "收盘相对 MA60 涨幅超过该值且盈利≥20%时自动减仓 40%。"},
            {"key": "min_er20", "label": "趋势效率过滤 (ER20≥)", "type": "float", "unit": "", "display_scale": 1, "default": 0.20, "min": 0.0, "max": 0.50, "step": 0.05, "description": "考夫曼 20 日趋势效率比（净位移÷总路程）入场下限，过滤横盘锯齿假突破；设为 0 则关闭过滤。"},
        ],
    },
    "model_d": {
        "key": "model_d",
        "alias": STRATEGY_ALIASES["model_d"],
        "short_name": "季线逆向均值回归",
        "full_name": STRATEGY_NAMES["model_d"],
        "tagline": "适用：银行、煤炭、红利、券商等偏震荡的金融与周期板块，擅长跌深低吸、反弹高抛",
        "accent_color": "#6d28d9",
        "supports_episodes": True,
        "overview": (
            "针对银行、煤炭、红利、券商、能源等反趋势均值回归资产打造：直接以 60 日季线布林 Z-Score "
            "高抛低吸（摆脱模型 B 因 5 年估值窗口漂移把破净资产卖飞的短板），叠加 85% 估值泡沫禁买护栏、"
            "≤35% 低估区超涨减半沿 MA20 留尾以及 -18% 硬止损冷静期。"
        ),
        "suitable_for": [
            "中证银行、中证煤炭、证券公司等 PB 金融与传统强周期板块",
            "中证能源、中证红利等震荡收敛与分红除权砸坑修复资产",
        ],
        "not_suitable_for": [
            "拔估值单边上涨的科技/消费主升浪（如半导体、新能源车、中证白酒，模型 C 更强）",
            "基本面持续恶化的长期衰退熊市（如 800地产）",
        ],
        "design_philosophy": {
            "core_thesis": "反趋势均值回归：以 60 日季线布林 Z-Score 捕捉银行、煤炭、红利等资产的恐慌超跌与分红除权坑，用「极端泡沫禁买 + 低估顺风留尾随 MA20」替代模型 B 易漂移的估值线性打折，再以 -18% 硬止损冷静期锁住尾部风险。",
            "alpha_source": "赚取高股息及强周期资产「恐慌错杀 / 除权砸坑 → 情绪修复向季线均值回归」的高胜率波段收益（代表性金融/周期赛道胜率达 62.5%~77.3%）。",
            "pain_points_solved": [
                "彻底解决模型 C 在银行、煤炭等横盘反趋势震荡市追涨杀跌反复止损（-20.1%）的问题",
                "解决模型 B 因 5 年滚动窗填满低 PB 后发生估值分位漂移、在银行破净 30% 时误判高估而提前踏空后三年连阳的问题",
                "解决普通左侧逆向网格一旦遭遇系统性长熊或行业衰退时越跌越买接飞刀爆仓的致命风险",
            ],
        },
        "scenarios": {
            "best_regime": "长期均值回归属性显著、追趋势反而挨打的高股息及 PB 金融强周期指数（如中证银行、中证煤炭、证券公司、中证红利、中证能源）。",
            "weak_regime": "估值不断拔高、单边趋势主升的成长/消费牛市（如中证白酒、新能源车、半导体，模型 D 会过早高抛踏空，应选模型 C）及基本面崩塌的长衰退行业（800地产）。",
        },
        "lifecycle_stages": [
            {
                "key": "signals",
                "badge": "核心指标",
                "title": "60 日季线布林 Z-Score 与 20 日目标波动率尺度",
                "summary": "用近 60 个交易日的价格均值与标准差，把不同行业的绝对涨跌幅统一归一化为标准差偏离 Z60(t)。",
                "formulas": [
                    {
                        "label": "60 日季线标准化偏离度 Z60(t)（无未来函数滚动统计）",
                        "tex": "\\text{MA}_{60}(t) = \\frac{1}{60}\\sum_{k=0}^{59} \\text{Close}_{t-k}, \\quad \\text{Std}_{60}(t) = \\sqrt{\\frac{1}{59}\\sum_{k=0}^{59} \\left(\\text{Close}_{t-k} - \\text{MA}_{60}(t)\\right)^2} \\\\ Z_{60}(t) = \\frac{\\text{Close}_t - \\text{MA}_{60}(t)}{\\text{Std}_{60}(t)}",
                    },
                    {
                        "label": "波动率定仓上限与双窗口估值护栏",
                        "tex": "\\text{RV}_{20}(t) = \\text{Std}_{20}(r_t) \\cdot \\sqrt{252}, \\quad \\text{Pos}(t) = \\text{clip}\\!\\left(\\min\\!\\left(1.0,\\; \\frac{25\\%}{\\text{RV}_{20}(t)}\\right),\\; 40\\%,\\; 100\\%\\right)",
                    },
                ],
                "rules": [
                    "Z60(t) 自动适配不同品种弹性：银行波动率小，回撤 4% 就可能触及 Z ≤ -1.0；煤炭/券商波动大，通常需跌 8%~12% 才达到同等偏离。",
                    "P_val(t) 估值分位不主导日常仓位大小，仅充当顶部 85% 禁买线与底部 ≤35% 留尾信号开关。",
                ],
                "rationale": "统一跨品种超跌超涨标尺，同时彻底免疫中低估值区间相对分位漂移干扰。",
            },
            {
                "key": "entry",
                "badge": "建仓逻辑",
                "title": "非冷静期 · 非泡沫区 · Z60 ≤ -1.0 逆向低吸",
                "summary": "在市场恐慌砸破季线 1 倍标准差、且尚未进入 85% 极端估值泡沫区时，次日开盘一步到位按目标波动率建仓。",
                "formulas": [
                    {
                        "label": "逆向低吸建仓判定式",
                        "tex": "\\text{Entry}(t) \\iff \\left(\\neg\\text{Cooldown}_t\\right) \\land \\left(P_{\\text{val}}(t) < 85\\%\\right) \\land \\left(Z_{60}(t) \\le -1.0\\right) \\\\ \\Rightarrow W_{\\text{next}} = \\text{Pos}(t) \\in [40\\%,\\, 100\\%]",
                    },
                ],
                "rules": [
                    "银行与红利年化 20 日波动率常低于 25%，触发信号后通常直接打满 100% 仓位接下分红除权坑或恐慌抛盘。",
                    "券商与煤炭在高波阶段波动率常达 35%~60%，Pos(t) 自动把建仓仓位降至 40%~70%，降低单次接盘压力。",
                    "一旦处于历史估值分位 ≥ 85% 极端过热泡沫区，即便大跌触发 Z60 ≤ -1.0 也坚决空仓观望。",
                ],
                "rationale": "把高胜率低吸与波动率风险预算结合：低波敢重仓吃红利修复，高波自动缩仓抗震荡。",
            },
            {
                "key": "position",
                "badge": "加减仓逻辑",
                "title": "单次精准低吸（不盲目左侧无限加码）+ 深低估半仓兑现",
                "summary": "建仓后在盈利前不执行无止境左侧越跌越买；仅当低估启动并暴涨至 Z60 ≥ +1.5 时才减半兑现一次。",
                "formulas": [
                    {
                        "label": "加减仓动作规则",
                        "tex": "\\Delta W(t) = \\cases{ \\text{保持 } W_t \\text{ 不动} & Z_{60}(t) \\in (-1.0,\\, +1.5) \\lor \\left(\\text{左侧浮亏未达 }-18\\%\\right) \\\\ -0.50 \\cdot W_t & \\neg\\text{Trimmed} \\land Z_{60}(t) \\ge +1.5 \\land P_{\\text{val}}(t) \\le 35\\% \\text{（减半留尾）} }",
                    },
                ],
                "rules": [
                    "实证消融实验显示，在逆向低吸上叠加二段左侧金字塔补仓会显著拉高长熊回撤且无助夏普，因此定稿保持单次定仓、严控敞口。",
                    "减半动作每轮交易最多执行一次，剩余 50% 仓位立即切换为 MA20 移动追踪模式。",
                ],
                "rationale": "避免左侧陷入网格马丁格尔陷阱，同时给低估反转行情保留半仓上行弹性。",
            },
            {
                "key": "take_profit",
                "badge": "止盈逻辑",
                "title": "Z60 ≥ +1.5 估值双轨分流（全清 vs 减半留尾沿 MA20 骑行）",
                "summary": "同样涨到季线上方 +1.5σ 超买区：若已不便宜则全部落袋，若仍在 ≤35% 低估区则留半仓沿 MA20 吃完整段主升。",
                "formulas": [
                    {
                        "label": "均值回归分段止盈决策树",
                        "tex": "\\text{Exit}_{\\text{TP}}(t) = \\cases{ \\text{平仓 } 0\\% & \\neg\\text{Trimmed} \\land Z_{60}(t) \\ge +1.5 \\land P_{\\text{val}}(t) > 35\\% \\text{（季线超涨全额止盈）} \\\\ \\text{减仓至 } 0.5 \\cdot W_t & \\neg\\text{Trimmed} \\land Z_{60}(t) \\ge +1.5 \\land P_{\\text{val}}(t) \\le 35\\% \\text{（低估超涨减半留尾）} \\\\ \\text{平仓 } 0\\% & \\text{Trimmed} \\land \\text{Close}_t < \\text{MA}_{20,t} \\text{（余仓破 MA20 清仓）} }",
                    },
                ],
                "rules": [
                    "典型场景：2024 年 7~9 月券商/银行处于极低估区启动大涨，首次触及 +1.5σ 只卖一半，剩余一半跟住 20 日均线多吃一段主升红利。",
                    "若 P_val > 35%（如 2025–2026 银行、煤炭震荡慢牛），触及 +1.5σ 干脆一次性全额落袋、等待下次回到 -1.0σ 再低吸。",
                ],
                "rationale": "将「纯震荡波段高抛」与「低估底部大趋势反转」的收益空间同时纳入单一策略。",
            },
            {
                "key": "stop_loss",
                "badge": "止损风控",
                "title": "无护盾 -18% 极端硬止损 + 冷静期机制",
                "summary": "放弃估值免止损护盾：只要浮亏 ≤ -18% 且跌破 MA20 收跌立即清仓，并强制冷静到价格企稳，严防黑天鹅连续割肉。",
                "formulas": [
                    {
                        "label": "极端硬止损与冷静期锁定/解除规则",
                        "tex": "\\text{HardStop}(t) \\iff \\left(\\text{unrl}_t \\le -18\\%\\right) \\land \\left(\\text{Close}_t < \\text{MA}_{20,t}\\right) \\land \\left(\\text{Close}_t < \\text{Close}_{t-1}\\right) \\Rightarrow W_{\\text{next}} = 0\\%,\\; \\text{Cooldown} \\leftarrow \\text{True} \\\\ \\text{Unlock}(t) \\iff \\text{Cooldown}_t \\land \\left(Z_{60}(t) \\ge -0.5 \\lor \\text{Close}_t > \\text{MA}_{20,t}\\right) \\Rightarrow \\text{Cooldown} \\leftarrow \\text{False}",
                    },
                ],
                "rules": [
                    "为什么定在 -18% 而不是 -12%？左侧抄底后周期股常见 -10%~-15% 的二次惯性深蹲；实测扫描显示 -10%/-12% 会在券商、煤炭上高频误杀 5~11 次，-18% 正好过滤常规洗盘且在 2018/2022/地产危机中仅触发 1~4 次真系统性杀跌。",
                    "止损平仓后立即开启冷静期：只要跌幅还在 -1σ 以下继续阴跌就不允许立刻二次抄底，必须等情绪回稳至 Z60 ≥ -0.5 或重新站上 MA20 才重新开放建仓。",
                ],
                "rationale": "为逆向均值回归模型装上防长熊碎钞保险丝，是银行/煤炭/券商上控制回撤优于基准的核心保障。",
            },
        ],
        "algorithm_steps": [
            {
                "step": "1. 季线标准差偏离 Z60(t)",
                "formula": "Z_60(t) = (Close(t) - MA_60(t)) / Std_60(t)",
                "detail": "自动按各行业自身近一个季度的波动率归一化偏离幅度，解决“银行跌 4% 算超跌、券商跌 10% 才算超跌”的跨行业标尺统一问题。",
                "purpose": "自适应刻画情绪超冷与短期过热边界。",
            },
            {
                "step": "2. 超跌低吸 + 估值泡沫门控 + 波动率定仓",
                "formula": "非冷静期 且 P_val(t) < 85% 且 Z_60(t) ≤ -1.0 → 建仓 clip(25%/RV20, 40%, 100%)",
                "detail": "在极端高估泡沫顶禁止逆向接飞刀；其余区间跌出 -1.0 倍标准差即按 25% 目标波动率在次日开盘低吸（银行常打满 100%，煤炭/券商自动控仓）。",
                "purpose": "专吃恐慌错杀与除权回补，同时控制高波周期仓位。",
            },
            {
                "step": "3. 超涨均值回归止盈 + 深低估留尾",
                "formula": "Z_60 ≥ +1.5：P_val ≤ 35% 减半留尾随 MA20；P_val > 35% 全部止盈",
                "detail": "中性或偏高估时触及 +1.5σ 干脆落袋；若仍在 ≤35% 低估启动区，只先兑现一半锁定盈利，剩余 50% 仓位沿 MA20 跟踪至趋势结束。",
                "purpose": "在常规震荡市赚波段高胜率，在低估反转主升市不被早早甩下车。",
            },
            {
                "step": "4. 无护盾 -18% 硬止损与冷静期",
                "formula": "浮亏 ≤ -18% 且 Close < MA20 且 当日收跌 → 清仓，待 Z_60 ≥ -0.5 或 >MA20 解除",
                "detail": "给左侧逆向交易留够 -15% 以内的正常洗盘呼吸空间，一旦失控跌穿 -18% 则无条件止损并锁定冷静期，直到企稳再恢复信号。",
                "purpose": "平衡“防黎明前洗出”与“截断长熊黑天鹅尾部亏损”。",
            },
        ],
        "params_schema": [
            {"key": "z_window", "label": "季线偏离窗口", "type": "int", "unit": "日", "display_scale": 1, "default": 60, "min": 20, "max": 120, "step": 5, "description": "计算 Z-Score 均值与标准差的滚动交易日长度。"},
            {"key": "z_entry", "label": "超跌低吸阈值 (Z≤)", "type": "float", "unit": "σ", "display_scale": 1, "default": -1.0, "min": -2.5, "max": -0.4, "step": 0.1, "description": "Z-Score 低于等于该负值时触发逆向建仓（越小越左侧）。"},
            {"key": "z_exit", "label": "超涨止盈阈值 (Z≥)", "type": "float", "unit": "σ", "display_scale": 1, "default": 1.5, "min": 0.8, "max": 3.0, "step": 0.1, "description": "Z-Score 达到该正值时触发均值回归止盈/减半。"},
            {"key": "deep_val_keep_pct", "label": "低估留尾分位上限", "type": "float", "unit": "%", "display_scale": 100, "default": 0.35, "min": 0, "max": 60, "step": 5, "description": "止盈时若估值分位 ≤ 该值，保留部分仓位沿 MA20 跟踪。"},
            {"key": "deep_val_keep_ratio", "label": "低估留尾比例", "type": "float", "unit": "%", "display_scale": 100, "default": 0.50, "min": 0, "max": 80, "step": 10, "description": "触发低估留尾时保留原持仓的比例（0% 等价于全部清仓）。"},
            {"key": "max_buy_val_pct", "label": "泡沫禁买分位红线", "type": "float", "unit": "%", "display_scale": 100, "default": 0.85, "min": 50, "max": 100, "step": 5, "description": "估值分位 ≥ 该值时禁止触发逆向低吸，防止顶部接飞刀。"},
            {"key": "target_vol", "label": "目标年化波动率", "type": "float", "unit": "%", "display_scale": 100, "default": 0.25, "min": 12, "max": 45, "step": 1, "description": "建仓时根据近 20 日波动率动态调整目标仓位上限。"},
            {"key": "min_pos", "label": "最低建仓仓位下限", "type": "float", "unit": "%", "display_scale": 100, "default": 0.40, "min": 20, "max": 100, "step": 5, "description": "即使指数波动率很高，建仓时也不低于该比例。"},
            {"key": "hard_stop", "label": "无护盾硬止损线", "type": "float", "unit": "%", "display_scale": 100, "default": -0.18, "min": -35, "max": -6, "step": 1, "description": "持仓浮亏达到该负值且跌破 MA20 收跌时强制止损。"},
            {"key": "cooldown_reset_z", "label": "冷静期解除 Z 阈值", "type": "float", "unit": "σ", "display_scale": 1, "default": -0.5, "min": -1.2, "max": 0.5, "step": 0.1, "description": "硬止损后须待 Z-Score 修复至该值以上或站上 MA20 才解除冷静期。"},
            {"key": "ma_trail", "label": "余仓追踪/风控均线", "type": "int", "unit": "日", "display_scale": 1, "default": 20, "min": 5, "max": 60, "step": 5, "description": "用于低估留尾追踪止盈、硬止损与冷静期恢复判定。"},
        ],
    },
}

PRESETS: list[dict[str, Any]] = [
    {"id": "core_mr", "label": "金融红利 4 只（推荐）", "slugs": ["zzbank", "zzcoal", "zzbroker", "zzhl"]},
    {"id": "focus_6", "label": "重点周期 6 只", "slugs": ["zzbank", "zzcoal", "zzbroker", "zzhl", "zzenergy", "399965"]},
    {"id": "pb_3", "label": "PB 金融/周期 3 只", "slugs": ["zzbank", "zzcoal", "zzbroker"]},
    {"id": "broad_core", "label": "核心宽基 6 只", "slugs": ["shcomp", "hs300", "sz50", "zz500", "zz1000", "chinext"]},
    {"id": "broad_all", "label": "全部宽基 12 只", "slugs": [s["slug"] for s in GROUPS_CATALOG[0]["specs"]]},
    {"id": "sector_hard", "label": "四大难题行业", "slugs": ["h30533", "zzliquor", "zzbroker", "399965"]},
    {"id": "tech_growth", "label": "科技成长 6 只", "slugs": ["zzsemiconductor", "931160", "zznev", "zzliquor", "930851", "931787"]},
    {"id": "all_39", "label": "全市场 39 只", "slugs": list(ALL_SLUGS)},
]


def _clean_json(obj: Any) -> Any:
    if obj is None:
        return None
    t = type(obj)
    if t is str or t is int or t is bool:
        return obj
    if t is float:
        return obj if math.isfinite(obj) else None
    if t is dict:
        return {k: _clean_json(v) for k, v in obj.items()}
    if t is list or t is tuple:
        return [_clean_json(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _clean_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean_json(v) for v in obj]
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        v = float(obj)
        return v if math.isfinite(v) else None
    if isinstance(obj, pd.Timestamp):
        return obj.strftime("%Y-%m-%d")
    return obj


def get_quant_catalog() -> dict[str, Any]:
    """Return full model metadata, parameter schemas, and 39-index catalog for the frontend."""
    return {
        "models": [MODEL_CATALOG[k] for k in ORDERED_MODEL_KEYS],
        "groups": GROUPS_CATALOG,
        "presets": PRESETS,
        "total_indices": len(ALL_SLUGS),
        "defaults": {
            "primary_model": "model_d",
            "compare_models": ["model_a", "model_b"],
            "include_benchmark": True,
            "selected_slugs": ["zzbank", "zzcoal", "zzbroker", "zzhl"],
            "cost_one_way_bps": round(ONE_WAY_COST_RATE * 10000, 2),
            "cash_annual_pct": round(CASH_ANNUAL_YIELD * 100, 2),
            "oos_start": "2021-01-01",
            "run_sensitivity": True,
        },
    }


def clear_quant_caches() -> None:
    """Clear all cached raw datasets, feature arrays, curves, and summary stats."""
    global _CACHE_DATA_SLOT
    with _CACHE_LOCK:
        _CACHE_DATA_SLOT = None
        _RAW_DF_CACHE.clear()
        _BASE_FEAT_CACHE.clear()
        _FEAT_ARRAY_CACHE.clear()
        _CURVE_CACHE.clear()
        _SUMMARY_CACHE.clear()


def _ensure_cache_slot() -> str:
    """Invalidate in-memory quant caches automatically whenever a new market-close slot begins."""
    global _CACHE_DATA_SLOT
    slot = current_backtest_data_slot()
    with _CACHE_LOCK:
        if _CACHE_DATA_SLOT is not None and _CACHE_DATA_SLOT != slot:
            _RAW_DF_CACHE.clear()
            _BASE_FEAT_CACHE.clear()
            _FEAT_ARRAY_CACHE.clear()
            _CURVE_CACHE.clear()
            _SUMMARY_CACHE.clear()
        _CACHE_DATA_SLOT = slot
    return slot


def refresh_backtest_datasets(slugs: list[str] | None = None, *, force_refresh: bool = True) -> dict[str, Any]:
    """Incrementally sync market/valuation disk caches and rebuild in-memory base features in parallel."""
    global _CACHE_DATA_SLOT
    t0 = time.perf_counter()
    targets = [s for s in (slugs or ALL_SLUGS) if s in SPEC_MAP]
    target_set = set(targets)
    slot = current_backtest_data_slot()
    with _CACHE_LOCK:
        _CACHE_DATA_SLOT = slot
        for s in targets:
            _RAW_DF_CACHE.pop(s, None)
            _BASE_FEAT_CACHE.pop(s, None)
            _FEAT_ARRAY_CACHE.pop(s, None)
        for k in [k for k in _CURVE_CACHE if k[0] in target_set]:
            _CURVE_CACHE.pop(k, None)
        for k in [k for k in _SUMMARY_CACHE if k[0] in target_set]:
            _SUMMARY_CACHE.pop(k, None)

    def _load_one(slug: str) -> tuple[str, pd.DataFrame, pd.DataFrame, int]:
        spec = SPEC_MAP[slug]
        df = load_index_dataset(spec, force_refresh=force_refresh)
        feat = compute_features(df, ma_fast=20, ma_mid=60, ma_tight=10)
        sidx = first_valid_signal_index(feat)
        return slug, df, feat, sidx

    loaded: list[tuple[str, pd.DataFrame, pd.DataFrame, int]] = []
    workers = min(8, max(1, len(targets)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for res in pool.map(_load_one, targets):
            loaded.append(res)

    latest_dates: list[str] = []
    with _CACHE_LOCK:
        for slug, df, feat, sidx in loaded:
            _RAW_DF_CACHE[slug] = df
            _BASE_FEAT_CACHE[slug] = (feat, sidx)
            if not df.empty:
                latest_dates.append(pd.Timestamp(df["date"].max()).strftime("%Y-%m-%d"))

    return {
        "updated_count": len(loaded),
        "latest_data_date": max(latest_dates, default=""),
        "slot": slot,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }


def _get_cached_data(slug: str) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    _ensure_cache_slot()
    spec = SPEC_MAP[slug]
    with _CACHE_LOCK:
        df = _RAW_DF_CACHE.get(slug)
        base_pair = _BASE_FEAT_CACHE.get(slug)
    if df is None:
        try:
            df = load_index_dataset(spec)
        except requests.HTTPError as exc:
            if slug != "zzhl" or exc.response is None or exc.response.status_code != 403:
                raise
            # Keep the alternate series separate from the official CSI cache.
            df = load_index_dataset(dict(
                spec, val_source="danjuan", tencent="sh000922",
                danjuan_symbol="SH000922", ohlcv_start_year=2011,
            ))
            if df.empty:
                raise ValueError("中证红利官方接口拒绝访问，备用行情与估值无重叠数据") from exc
            df.attrs["fallback_label"] = "PE-TTM（雪球蛋卷）"
        with _CACHE_LOCK:
            _RAW_DF_CACHE[slug] = df
    if base_pair is None:
        feat = compute_features(df, ma_fast=20, ma_mid=60, ma_tight=10)
        sidx = first_valid_signal_index(feat)
        base_pair = (feat, sidx)
        with _CACHE_LOCK:
            _BASE_FEAT_CACHE[slug] = base_pair
    return df, base_pair[0], base_pair[1]


def _build_feat_a(base_feat: pd.DataFrame, params: ValuePyramidParams) -> pd.DataFrame:
    if params.ma_fast == 20 and params.ma_mid == 60 and params.ma_tight == 10:
        return base_feat
    out = base_feat.copy()
    close = out["close"].astype(float)
    if params.ma_fast != 20:
        out["ma_fast"] = close.rolling(params.ma_fast).mean()
        out["ma_fast_slope"] = out["ma_fast"] - out["ma_fast"].shift(5)
    if params.ma_mid != 60:
        out["ma_mid"] = close.rolling(params.ma_mid).mean()
    if params.ma_tight != 10:
        out["ma_tight"] = close.rolling(params.ma_tight).mean()
    return out


def _build_feat_d(base_feat: pd.DataFrame, params: MeanReversionParams) -> pd.DataFrame:
    out = base_feat.copy()
    close = out["close"].astype(float)
    if params.ma_trail != 20:
        out["ma_fast"] = close.rolling(params.ma_trail).mean()
    ma_z = close.rolling(params.z_window).mean()
    std_z = close.rolling(params.z_window).std()
    out["ma_z"] = ma_z
    out["z_score"] = (close - ma_z) / std_z.replace(0.0, np.nan)
    out["rv20"] = close.pct_change().rolling(20).std() * math.sqrt(TRADING_DAYS_PER_YEAR)
    return out


def _parse_model_params(model_key: str, raw_overrides: dict[str, Any] | None) -> tuple[Any, dict[str, Any], list[dict[str, Any]]]:
    schema = MODEL_CATALOG[model_key]["params_schema"]
    overrides = raw_overrides or {}
    if not isinstance(overrides, dict):
        raise ValueError(f"{model_key} 参数覆盖必须为对象")

    effective: dict[str, Any] = {}
    diffs: list[dict[str, Any]] = []
    for item in schema:
        key = item["key"]
        raw_val = overrides.get(key, item["default"])
        if item["type"] == "bool":
            if isinstance(raw_val, bool):
                val = raw_val
            elif isinstance(raw_val, (int, float)):
                val = bool(raw_val)
            elif isinstance(raw_val, str):
                val = raw_val.strip().lower() in ("1", "true", "yes", "on")
            else:
                raise ValueError(f"{item['label']} 参数类型无效")
            effective[key] = val
            if val != item["default"]:
                diffs.append({"key": key, "label": item["label"], "value": "是" if val else "否", "default": "是" if item["default"] else "否"})
            continue

        try:
            num = float(raw_val)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{item['label']} 必须为有效数值") from exc
        if math.isnan(num) or math.isinf(num):
            raise ValueError(f"{item['label']} 不能为 NaN/Inf")

        scale = item["display_scale"]
        disp = num * scale
        if disp < item["min"] - 1e-6 or disp > item["max"] + 1e-6:
            raise ValueError(f"{item['label']} 超出允许范围 [{item['min']}{item['unit']}, {item['max']}{item['unit']}]")

        val = int(round(num)) if item["type"] == "int" else round(num, 6)
        effective[key] = val
        if abs(val - float(item["default"])) > 1e-9:
            d_val = f"{round(val * scale, 2):g}{item['unit']}"
            d_def = f"{round(float(item['default']) * scale, 2):g}{item['unit']}"
            diffs.append({"key": key, "label": item["label"], "value": d_val, "default": d_def})

    if model_key == "model_a":
        if effective["warn_pct"] >= effective["extreme_pct"]:
            raise ValueError("模型 A：高估减仓分位必须严格小于极高估收紧分位")
        if effective["ma_fast"] >= effective["ma_mid"]:
            raise ValueError("模型 A：转折趋势均线须小于加满仓中期均线")
        effective["no_stop_below_val"] = effective["buy_pct"]
        return ValuePyramidParams(**effective), effective, diffs

    if model_key == "model_b":
        if effective["val_low"] >= effective["val_high"]:
            raise ValueError("模型 B：估值满配下界必须严格小于估值归零上界")
        return ValuationTrendParams(**effective), effective, diffs

    if model_key == "model_c":
        if not (effective["ma_short"] < effective["ma_mid"] < effective["ma_trend"]):
            raise ValueError("模型 C：须满足 短期均线 < 中期均线 < 季度趋势均线")
        return SectorTrendParams(**effective), effective, diffs

    if model_key == "model_d":
        if effective["z_entry"] >= effective["z_exit"]:
            raise ValueError("模型 D：超跌低吸阈值 (Z≤) 必须严格小于超涨止盈阈值 (Z≥)")
        return MeanReversionParams(**effective), effective, diffs

    raise ValueError(f"未知模型: {model_key}")


def _run_cached_single(
    slug: str,
    model_key: str,
    params_obj: Any,
    effective_dict: dict[str, Any],
    cost_rate: float,
    cash_rate: float,
) -> tuple[pd.DataFrame, Any]:
    raw_df, base_feat, start_idx = _get_cached_data(slug)
    param_sig = tuple(sorted(effective_dict.items())) if effective_dict else ()
    cache_key = (slug, model_key, param_sig, round(cost_rate, 8), round(cash_rate, 8))
    with _CACHE_LOCK:
        cached = _CURVE_CACHE.get(cache_key)
    if cached is not None:
        return cached[0].copy(), cached[1]

    if model_key == "benchmark":
        curve = run_benchmark(base_feat, start_idx, cost_rate=cost_rate, cash_rate=cash_rate)
        extra = None
    elif model_key == "model_a":
        feat_a = _build_feat_a(base_feat, params_obj)
        curve, extra = run_value_pyramid(feat_a, start_idx, params_obj, cost_rate=cost_rate, cash_rate=cash_rate)
    elif model_key == "model_b":
        curve, extra = run_valuation_trend(base_feat, start_idx, params_obj, cost_rate=cost_rate, cash_rate=cash_rate)
    elif model_key == "model_c":
        feat_c = compute_sector_trend_features(raw_df, params_obj)
        curve, extra = run_sector_trend(feat_c, start_idx, params_obj, cost_rate=cost_rate, cash_rate=cash_rate)
    elif model_key == "model_d":
        feat_d = _build_feat_d(base_feat, params_obj)
        curve, extra = run_mean_reversion(feat_d, start_idx, params_obj, cost_rate=cost_rate, cash_rate=cash_rate)
    else:
        raise ValueError(f"不支持的模型: {model_key}")

    with _CACHE_LOCK:
        if len(_CURVE_CACHE) >= _MAX_CURVE_CACHE:
            _CURVE_CACHE.clear()
        _CURVE_CACHE[cache_key] = (curve, extra)
    return curve.copy(), extra


def _extract_feat_arrays(base_feat: pd.DataFrame | None, start_idx: int = 0) -> dict[str, Any] | None:
    if base_feat is None or base_feat.empty:
        return None
    dates_ts = pd.to_datetime(base_feat["date"])
    closes = base_feat["close"].to_numpy(dtype=float)
    close_cs = np.concatenate(([0.0], np.cumsum(closes)))
    hist_years = ((dates_ts - dates_ts.iloc[0]).dt.days.to_numpy(dtype=float) / 365.0)
    active_date_strs = [d.strftime("%Y-%m-%d") for d in dates_ts.iloc[start_idx:]]
    date_to_raw_idx = {d: i for i, d in enumerate(active_date_strs)}
    return {
        "hist_years": hist_years,
        "active_date_strs": active_date_strs,
        "date_to_raw_idx": date_to_raw_idx,
        "open": base_feat["open"].to_numpy(dtype=float),
        "close": closes,
        "close_cs": close_cs,
        "val_pct": base_feat["val_pct"].to_numpy(dtype=float),
        "g60": base_feat["g_fund_60"].to_numpy(dtype=float),
        "g20": base_feat["g_fund_20"].to_numpy(dtype=float),
        "rsi14": base_feat["rsi14"].to_numpy(dtype=float),
        "rsi_min5": base_feat["rsi14_min5"].to_numpy(dtype=float),
        "vr": base_feat["vr"].to_numpy(dtype=float),
    }


def _get_cached_feat_arrays(slug: str, base_feat: pd.DataFrame, start_idx: int) -> dict[str, Any]:
    with _CACHE_LOCK:
        fa = _FEAT_ARRAY_CACHE.get(slug)
    if fa is None:
        fa = _extract_feat_arrays(base_feat, start_idx)
        assert fa is not None
        with _CACHE_LOCK:
            _FEAT_ARRAY_CACHE[slug] = fa
    return fa


def _slice_ma(close_cs: np.ndarray, idx: int, window: int) -> float | None:
    if window <= 0 or idx + 1 < window:
        return None
    val = float((close_cs[idx + 1] - close_cs[idx + 1 - window]) / window)
    return val if math.isfinite(val) else None


def _summarize_cached(
    slug: str,
    model_key: str,
    effective_dict: dict[str, Any],
    cost_rate: float,
    cash_rate: float,
    curve: pd.DataFrame,
    eps: list[dict[str, Any]] | None,
    start_date: str | None = None,
) -> dict[str, Any]:
    param_sig = tuple(sorted(effective_dict.items())) if effective_dict else ()
    s_key = (slug, model_key, param_sig, round(cost_rate, 8), round(cash_rate, 8), start_date)
    with _CACHE_LOCK:
        cached = _SUMMARY_CACHE.get(s_key)
    if cached is not None:
        return {**cached}
    res = summarize_curve(curve, eps, start_date=start_date)
    with _CACHE_LOCK:
        if len(_SUMMARY_CACHE) >= _MAX_CURVE_CACHE * 2:
            _SUMMARY_CACHE.clear()
        _SUMMARY_CACHE[s_key] = res
    return {**res}


def _slice_zscore(closes: np.ndarray, idx: int, window: int) -> float | None:
    if window <= 1 or idx + 1 < window:
        return None
    sub = closes[idx - window + 1 : idx + 1]
    mean = float(np.mean(sub))
    std = float(np.std(sub, ddof=1))
    if not math.isfinite(std) or std <= 1e-12:
        return None
    z = (float(closes[idx]) - mean) / std
    return z if math.isfinite(z) else None


def _slice_rv20(closes: np.ndarray, idx: int) -> float | None:
    if idx < 20:
        return None
    sub = closes[idx - 20 : idx + 1]
    rets = sub[1:] / np.where(sub[:-1] == 0.0, np.nan, sub[:-1]) - 1.0
    if np.isnan(rets).any():
        return None
    rv = float(np.std(rets, ddof=1) * math.sqrt(TRADING_DAYS_PER_YEAR))
    return rv if math.isfinite(rv) else None


def _slice_er20(closes: np.ndarray, idx: int, window: int = 20) -> float | None:
    if window < 2 or idx < window:
        return None
    sub = closes[idx - window : idx + 1]
    if np.isnan(sub).any():
        return None
    path = float(np.sum(np.abs(np.diff(sub))))
    if path <= 1e-12:
        return None
    er = abs(float(sub[-1]) - float(sub[0])) / path
    return float(np.clip(er, 0.0, 1.0)) if math.isfinite(er) else None


def _fmt_pct_val(val: float | None, digits: int = 1, signed: bool = False) -> str:
    if val is None or not math.isfinite(val):
        return "—"
    return f"{val:+.{digits}f}%" if signed else f"{val:.{digits}f}%"


def _describe_chart_event(
    mk: str,
    kind: str,
    reason: str,
    raw_i: int,
    start_idx: int,
    fa: dict[str, Any] | None,
    p: dict[str, Any],
    prev_pos_pct: float,
    cur_pos_pct: float,
    ep: dict[str, Any] | None = None,
) -> tuple[str, str]:
    sig_i = max(0, start_idx + raw_i - 1) if fa is not None else -1
    if fa is None or sig_i >= len(fa["close"]):
        return reason or "策略信号触发", f"仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%"

    closes = fa["close"]
    close_cs = fa["close_cs"]
    opens = fa["open"]
    c = float(closes[sig_i])
    vp = float(fa["val_pct"][sig_i]) * 100.0 if math.isfinite(fa["val_pct"][sig_i]) else None
    g60 = float(fa["g60"][sig_i]) * 100.0 if math.isfinite(fa["g60"][sig_i]) else None
    g20 = float(fa["g20"][sig_i]) * 100.0 if math.isfinite(fa["g20"][sig_i]) else None
    rsi = float(fa["rsi14"][sig_i]) if math.isfinite(fa["rsi14"][sig_i]) else None
    rsi5 = float(fa["rsi_min5"][sig_i]) if math.isfinite(fa["rsi_min5"][sig_i]) else None
    vr = float(fa["vr"][sig_i]) if math.isfinite(fa["vr"][sig_i]) else None
    ret1 = (c / float(closes[sig_i - 1]) - 1.0) * 100.0 if sig_i > 0 and closes[sig_i - 1] else None
    hist_years = float(fa["hist_years"][sig_i])

    if mk == "model_a":
        buy_p = round(float(p.get("buy_pct", 0.20)) * 100, 1)
        init_p = round(float(p.get("initial_pos", 0.40)) * 100, 0)
        ma_f = int(p.get("ma_fast", 30))
        ma_m = int(p.get("ma_mid", 60))
        warn_p = round(float(p.get("warn_pct", 0.70)) * 100, 1)
        ext_p = round(float(p.get("extreme_pct", 0.85)) * 100, 1)
        stop_l = round(float(p.get("stop_loss", -0.12)) * 100, 1)
        shield_y = float(p.get("shield_min_years", 7.0))
        v_maf = _slice_ma(close_cs, sig_i, ma_f)
        v_mam = _slice_ma(close_cs, sig_i, ma_m)
        v_ma10 = _slice_ma(close_cs, sig_i, 10)
        vr3 = max(
            (float(fa["vr"][k]) for k in range(max(0, sig_i - 2), sig_i + 1)
             if math.isfinite(fa["vr"][k]) and closes[k] > opens[k]),
            default=None,
        )
        m_common = f"信号日估值分位 {_fmt_pct_val(vp)} · 收盘 {c:.2f}"
        if "趋势转折" in reason:
            rule = f"估值分位 ≤ {buy_p:g}% 且基本面未恶化，同时满足连续2日站上 MA{ma_f}、MA{ma_f} 斜率向上且近3日放量收阳 (VR≥1.25)，触发 {init_p:.0f}% 底仓。"
            metrics = f"{m_common} vs MA{ma_f} {v_maf:.2f} · g60 {_fmt_pct_val(g60, 1, True)} · 近3日阳线量比 {vr3:.2f}" if v_maf else m_common
            return rule, metrics
        if "极冷超卖" in reason:
            rule = f"估值分位 ≤ 10% 极冷区且基本面达标，近5日 RSI14 曾跌破 25 并重新站回 ≥ 30，触发 {init_p:.0f}% 超卖修复建仓。"
            metrics = f"{m_common} · 5日最低RSI {rsi5:.1f} → 当日RSI {rsi:.1f} · g20 {_fmt_pct_val(g20, 1, True)}" if rsi is not None and rsi5 is not None else m_common
            return rule, metrics
        if kind == "add" and "金字塔" in reason:
            rule = f"历史满 {shield_y:g} 年、持仓浮亏 ≤ -10% 且估值 ≤ 10% 时当日收阳，触发金字塔补仓 +30%（上限 75%）。"
            metrics = f"{m_common} · 历史 {hist_years:.1f} 年 · 仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%"
            return rule, metrics
        if kind == "add":
            rule = f"估值仍处于偏低估区 (≤ 40%) 且尚未高位减仓，收盘站上中期均线 MA{ma_m}，顺势加满至 100%。"
            metrics = f"{m_common} vs MA{ma_m} {v_mam:.2f} · 仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%" if v_mam else m_common
            return rule, metrics
        if kind == "trim":
            rule = f"估值进入高位预警区 (≥ {warn_p:g}%)，首次先减仓 40% 兑现利润，余仓启动 MA{ma_f} / 2.5ATR 移动止盈。"
            metrics = f"{m_common} (≥ {warn_p:g}%) · 仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%"
            return rule, metrics
        if "极高估" in reason:
            rule = f"估值进入极高估区 (≥ {ext_p:g}%) 后收盘跌破 MA10 或自高点回撤 ≥ 5%，触发快速全额止盈。"
            metrics = f"{m_common} vs MA10 {v_ma10:.2f} · 仓位 {prev_pos_pct:.0f}% → 0%" if v_ma10 else m_common
            return rule, metrics
        if "高估右侧" in reason:
            rule = f"估值处于高位区 (≥ {warn_p:g}%) 且跌破 MA{ma_f} 或触发 max(2.5ATR, 8%) 移动止盈回撤线，清仓锁定收益。"
            metrics = f"{m_common} vs MA{ma_f} {v_maf:.2f} · 仓位 {prev_pos_pct:.0f}% → 0%" if v_maf else m_common
            return rule, metrics
        if "盈利保护" in reason:
            rule = f"累计曾盈利 ≥ 25% 后回吐超半数利润且收盘跌破 MA{ma_m}，触发盈利保护止盈。"
            metrics = f"{m_common} vs MA{ma_m} {v_mam:.2f} · 仓位 {prev_pos_pct:.0f}% → 0%" if v_mam else m_common
            return rule, metrics
        if kind == "stop":
            rule = f"未触发 {shield_y:g} 年低估免止损护盾，且浮亏 ≤ {stop_l:g}% 叠加基本面/前低证伪，在跌破均线收跌后执行逻辑证伪止损。"
            metrics = f"{m_common} · 历史 {hist_years:.1f} 年 · g60 {_fmt_pct_val(g60, 1, True)} · 仓位 {prev_pos_pct:.0f}% → 0%"
            return rule, metrics

    elif mk == "model_b":
        v_lo = round(float(p.get("val_low", 0.15)) * 100, 1)
        v_hi = round(float(p.get("val_high", 0.80)) * 100, 1)
        brk_p = round(float(p.get("breaker_pct", 0.70)) * 100, 1)
        flr_p = round(float(p.get("trend_floor", 0.35)) * 100, 0)
        ma20 = _slice_ma(close_cs, sig_i, 20)
        ma60 = _slice_ma(close_cs, sig_i, 60)
        ma120 = _slice_ma(close_cs, sig_i, 120)
        t_score = (
            int(ma20 is not None and c > ma20)
            + int(ma60 is not None and c > ma60)
            + int(ma120 is not None and c > ma120)
            + int(ma20 is not None and ma60 is not None and ma20 > ma60)
        )
        if kind == "entry":
            rule = f"估值低于归零线 ({v_hi:g}%) 恢复配额，按估值额度 [{v_lo:g}%, {v_hi:g}%] × 均线得分趋势乘数 (底仓 {flr_p:.0f}% 起) 开仓。"
            metrics = f"信号日估值分位 {_fmt_pct_val(vp)} · 均线得分 {t_score}/4 · 目标仓位 0% → {cur_pos_pct:.0f}%"
            return rule, metrics
        if vp is not None and ma20 is not None and vp >= brk_p and c < ma20:
            rule = f"估值进入高估熔断区 (≥ {brk_p:g}%) 且收盘跌破 MA20，触发无条件风控熔断清仓。"
        else:
            rule = f"估值升至归零上限 (≥ {v_hi:g}%)，基础估值额度线性降至 0%，触发清仓离场。"
        metrics = f"信号日估值分位 {_fmt_pct_val(vp)} · 收盘 {c:.2f}" + (f" vs MA20 {ma20:.2f}" if ma20 else "") + f" · 仓位 {prev_pos_pct:.0f}% → 0%"
        return rule, metrics

    elif mk == "model_c":
        ms = int(p.get("ma_short", 5))
        mm = int(p.get("ma_mid", 20))
        mt = int(p.get("ma_trend", 60))
        ml = int(p.get("ma_long", 120))
        e_pos = round(float(p.get("early_pos", 0.30)) * 100, 0)
        t_vol = round(float(p.get("target_vol", 0.25)) * 100, 0)
        d_stop = round(float(p.get("daily_stop", -0.12)) * 100, 1)
        b_bias = round(float(p.get("blowoff_bias60", 0.25)) * 100, 1)
        min_er = float(p.get("min_er20", 0.20))
        vms = _slice_ma(close_cs, sig_i, ms)
        vmm = _slice_ma(close_cs, sig_i, mm)
        vmt = _slice_ma(close_cs, sig_i, mt)
        vml = _slice_ma(close_cs, sig_i, ml)
        rv20 = _slice_rv20(closes, sig_i)
        er20 = _slice_er20(closes, sig_i, 20)
        bias_mt = ((c / vmt - 1.0) * 100.0) if vmt else None
        rv_str = f"{rv20 * 100:.1f}%" if rv20 is not None else "—"
        er_str = f"{er20:.2f}" if er20 is not None else "—"
        er_rule_txt = f"且考夫曼趋势效率比 ER20 ≥ {min_er:.2f}" if min_er > 0 else ""
        ma_str = f"收盘 {c:.2f} | MA{ms}/{mm}/{mt}/{ml}=" + "/".join(
            f"{v:.1f}" if v is not None else "—" for v in (vms, vmm, vmt, vml)
        )
        if "多头共振建仓" in reason:
            rule = f"周五收盘 MA{ms}>MA{mm} 且收盘高于 MA{mm}/MA{mt} 并站上 MA{ml}{er_rule_txt}，按目标波动率 {t_vol:.0f}% 满额基准建立趋势底仓。"
            return rule, f"{ma_str} · ER20 {er_str} · RV20 {rv_str} · 仓位 {cur_pos_pct:.0f}%"
        if "右侧试仓" in reason:
            rule = f"周五收盘 MA{ms}>MA{mm} 且收盘高于 MA{mm}/MA{mt}（尚在 MA{ml} 之下）{er_rule_txt}，按半年线下试探系数 + RV20({t_vol:.0f}%) 右侧试仓。"
            return rule, f"{ma_str} · ER20 {er_str} · RV20 {rv_str} · 仓位 {cur_pos_pct:.0f}%"
        if "抢跑" in reason and kind == "entry":
            rule = f"周中（周一至四）趋势共振成立{er_rule_txt}且收放量大阳线（涨幅≥1.5% 且量比≥1.25，无量数据则涨幅≥2.5%），抢跑建仓上限 {e_pos:.0f}%。"
            return rule, f"{ma_str} · ER20 {er_str} · 日涨幅 {_fmt_pct_val(ret1, 2, True)} · 量比 {vr:.2f}" if vr is not None else f"{ma_str} · ER20 {er_str} · 日涨幅 {_fmt_pct_val(ret1, 2, True)}"
        if "补齐" in reason:
            rule = f"周中抢跑后迎来周五收盘验证，周线多头共振持续成立，按目标波动率 {t_vol:.0f}% 补齐剩余目标仓位。"
            return rule, f"{ma_str} · RV20 {rv_str} · 仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%"
        if "半年线" in reason:
            rule = f"周五确认价格站上 MA{ml} 且多头共振成立，因突破半年线或波动率回落使目标仓位上调超过 15%，按 RV20({t_vol:.0f}%) 基准加码补齐仓位。"
            return rule, f"{ma_str} · RV20 {rv_str} · 仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%"
        if kind == "trim":
            rule = f"收盘相对 MA{mt} 正乖离 ≥ +{b_bias:g}% 且持仓浮盈 ≥ +20%，触发加速乖离先落袋减仓 40%。"
            return rule, f"收盘 {c:.2f} vs MA{mt} {vmt:.2f} (乖离 {_fmt_pct_val(bias_mt, 1, True)}) · 仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%" if vmt else f"仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%"
        if "撤回" in reason:
            rule = "周中抢跑后至周五收盘未能维持多头共振结构（或跌破关键均线），按纪律撤回抢跑仓位。"
            return rule, f"{ma_str} · 仓位 {prev_pos_pct:.0f}% → 0%"
        if "破位离场" in reason:
            rule = f"周五收盘确认 MA{ms} < MA{mm} 且收盘跌破 MA{mm}，周线趋势破位清仓离场。"
            return rule, f"{ma_str} · 仓位 {prev_pos_pct:.0f}% → 0%"
        if kind == "stop":
            rule = f"零护盾日线硬止损：持仓浮亏 ≤ {d_stop:g}% 且收盘跌破 MA{mm} 并当日收跌，次日开盘强制止损。"
            return rule, f"收盘 {c:.2f} vs MA{mm} {vmm:.2f} · 日跌 {_fmt_pct_val(ret1, 2, True)} · 仓位 {prev_pos_pct:.0f}% → 0%" if vmm else f"仓位 {prev_pos_pct:.0f}% → 0%"

    elif mk == "model_d":
        zw = int(p.get("z_window", 60))
        ze = float(p.get("z_entry", -1.0))
        zx = float(p.get("z_exit", 1.5))
        keep_p = round(float(p.get("deep_val_keep_pct", 0.35)) * 100, 1)
        max_v = round(float(p.get("max_buy_val_pct", 0.85)) * 100, 1)
        h_stop = round(float(p.get("hard_stop", -0.18)) * 100, 1)
        mat = int(p.get("ma_trail", 20))
        t_vol = round(float(p.get("target_vol", 0.25)) * 100, 0)
        min_pos_p = round(float(p.get("min_pos", 0.40)) * 100, 0)
        z_val = _slice_zscore(closes, sig_i, zw)
        v_mat = _slice_ma(close_cs, sig_i, mat)
        rv20 = _slice_rv20(closes, sig_i)
        z_str = f"{z_val:+.2f}σ" if z_val is not None else "—"
        rv_str = f"{rv20 * 100:.1f}%" if rv20 is not None else "—"
        if kind == "entry":
            rule = f"非冷静期且估值分位 < {max_v:g}%（排除泡沫顶），Z{zw} 跌至 ≤ {ze:+.1f}σ 触发逆向低吸，按 RV20({t_vol:.0f}% · 下限 {min_pos_p:.0f}%) 定仓。"
            return rule, f"Z{zw}={z_str} · 估值 {_fmt_pct_val(vp)} · RV20 {rv_str} → 仓位 {cur_pos_pct:.0f}%"
        if kind == "trim":
            rule = f"Z{zw} 强势反弹至 ≥ {zx:+.1f}σ，因估值仍 ≤ {keep_p:g}% 低估区，触发减半落袋并留 50% 仓位沿 MA{mat} 追踪。"
            return rule, f"Z{zw}={z_str} · 估值 {_fmt_pct_val(vp)} (≤{keep_p:g}%) · 仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%"
        if "超涨止盈" in reason:
            rule = f"Z{zw} 反弹至 ≥ {zx:+.1f}σ 超买区且估值分位 > {keep_p:g}%（非极低估留尾区），触发均值回归一次性全额止盈。"
            return rule, f"Z{zw}={z_str} · 估值 {_fmt_pct_val(vp)} (>{keep_p:g}%) · 仓位 {prev_pos_pct:.0f}% → 0%"
        if "余仓破" in reason:
            rule = f"低估减半后剩余 50% 留尾仓位，收盘有效跌破 MA{mat} 均线保护位，触发追踪止盈全部清仓。"
            return rule, f"收盘 {c:.2f} vs MA{mat} {v_mat:.2f} · Z{zw}={z_str} · 仓位 {prev_pos_pct:.0f}% → 0%" if v_mat else f"Z{zw}={z_str}"
        if kind == "stop":
            rule = f"无护盾极端硬止损：浮亏 ≤ {h_stop:g}% 且收盘跌破 MA{mat} 并收跌，强制清仓并进入冷静期（须 Z{zw} 修复或站上 MA{mat} 才解锁）。"
            return rule, f"收盘 {c:.2f} vs MA{mat} {v_mat:.2f} · 日跌 {_fmt_pct_val(ret1, 2, True)} · 仓位 {prev_pos_pct:.0f}% → 0%" if v_mat else f"仓位 {prev_pos_pct:.0f}% → 0%"

    if "仍在持仓" in reason:
        return "回测样本期结束仍未触发平仓或止损条件，按期末收盘价结算当前持仓浮动盈亏。", f"期末净值收益率 {_fmt_pct_val(ep.get('return_pct') if ep else None, 2, True)} · 持仓 {prev_pos_pct:.0f}%"
    return reason or "策略规则触发", f"仓位 {prev_pos_pct:.0f}% → {cur_pos_pct:.0f}%"


def _build_chart_series(
    curves: dict[str, pd.DataFrame],
    primary_model: str,
    episodes_by_model: dict[str, list[dict[str, Any]]] | None = None,
    max_points: int = 420,
    *,
    base_feat: pd.DataFrame | None = None,
    feat_arrays: dict[str, Any] | None = None,
    start_idx: int = 0,
    effective_params: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ref_curve = curves[primary_model]
    n = len(ref_curve)
    if n == 0:
        return {"dates": [], "navs": {}, "primary_pos": [], "events": {}}

    episodes_by_model = episodes_by_model or {}
    effective_params = effective_params or {}
    if feat_arrays is None:
        feat_arrays = _extract_feat_arrays(base_feat, start_idx)
    if feat_arrays is not None and len(feat_arrays["active_date_strs"]) == n:
        all_dates = feat_arrays["active_date_strs"]
        date_to_raw_idx = feat_arrays["date_to_raw_idx"]
    else:
        all_dates = pd.to_datetime(ref_curve["date"]).dt.strftime("%Y-%m-%d").tolist()
        date_to_raw_idx = {d: i for i, d in enumerate(all_dates)}

    if n <= max_points:
        idx_set = set(range(n))
    else:
        step = (n - 1) / (max_points - 1)
        idx_set = {min(n - 1, int(round(k * step))) for k in range(max_points)} | {0, n - 1}

    raw_events: dict[str, list[dict[str, Any]]] = {}
    for mk, cdf in curves.items():
        if mk == "benchmark":
            continue
        ev_list: list[dict[str, Any]] = []
        if mk in episodes_by_model:
            for ep_idx, ep in enumerate(episodes_by_model[mk]):
                scale_reason = ep.get("scale_up_reason") or ("周线确认/突破加仓" if mk == "model_c" else "站稳MA60加满")
                trim_reason = (
                    "加速乖离止盈减仓" if mk == "model_c"
                    else "低估超涨减半留尾" if mk == "model_d"
                    else "高估减仓40%"
                )
                candidates: list[tuple[str | None, dict[str, Any]]] = [
                    (
                        ep.get("entry_date"),
                        {
                            "kind": "entry",
                            "label": "建仓",
                            "ep_idx": ep_idx,
                            "price": ep.get("entry_price"),
                            "pos": ep.get("entry_pos"),
                            "reason": ep.get("entry_reason", ""),
                            "ret_pct": ep.get("return_pct"),
                            "status": ep.get("status", ""),
                        },
                    ),
                ]
                mid_actions = ep.get("mid_actions")
                if isinstance(mid_actions, list):
                    for act in mid_actions:
                        candidates.append((
                            act.get("date"),
                            {
                                "kind": act.get("kind", "add"),
                                "label": act.get("label", "调仓"),
                                "ep_idx": ep_idx,
                                "price": act.get("price"),
                                "reason": act.get("reason", ""),
                                "ret_pct": ep.get("return_pct"),
                                "status": ep.get("status", ""),
                            },
                        ))
                else:
                    candidates.extend([
                        (
                            ep.get("dip_add_date"),
                            {
                                "kind": "add",
                                "label": "补仓",
                                "ep_idx": ep_idx,
                                "price": ep.get("dip_add_price"),
                                "reason": "低位金字塔补仓",
                                "ret_pct": ep.get("return_pct"),
                                "status": ep.get("status", ""),
                            },
                        ),
                        (
                            ep.get("scale_up_date"),
                            {
                                "kind": "add",
                                "label": "加仓",
                                "ep_idx": ep_idx,
                                "price": ep.get("scale_up_price"),
                                "reason": scale_reason,
                                "ret_pct": ep.get("return_pct"),
                                "status": ep.get("status", ""),
                            },
                        ),
                        (
                            ep.get("trim_date"),
                            {
                                "kind": "trim",
                                "label": "减仓",
                                "ep_idx": ep_idx,
                                "price": ep.get("trim_price"),
                                "reason": trim_reason,
                                "ret_pct": ep.get("return_pct"),
                                "status": ep.get("status", ""),
                            },
                        ),
                    ])
                if ep.get("status") == "已平仓":
                    exit_reason = str(ep.get("exit_reason", ""))
                    is_stop = "止损" in exit_reason
                    candidates.append((
                        ep.get("exit_date"),
                        {
                            "kind": "stop" if is_stop else "exit",
                            "label": "止损" if is_stop else "清仓",
                            "ep_idx": ep_idx,
                            "price": ep.get("exit_price"),
                            "reason": exit_reason,
                            "ret_pct": ep.get("return_pct"),
                            "holding_days": ep.get("holding_days"),
                            "status": ep.get("status", ""),
                        },
                    ))
                for d_val, meta in candidates:
                    if not d_val:
                        continue
                    raw_i = date_to_raw_idx.get(str(d_val))
                    if raw_i is None:
                        continue
                    idx_set.add(raw_i)
                    ev_list.append({"date": str(d_val), "_raw_i": raw_i, "_ep": ep, **meta})
        elif mk == "model_b" and len(cdf) == n:
            pos_arr = cdf["pos"].to_numpy(dtype=float)
            prev_pos = 0.0
            for raw_i in range(n):
                cur_pos = float(pos_arr[raw_i])
                if prev_pos <= 1e-6 and cur_pos > 1e-6:
                    idx_set.add(raw_i)
                    ev_list.append({
                        "date": all_dates[raw_i],
                        "_raw_i": raw_i,
                        "kind": "entry",
                        "label": "建仓",
                        "ep_idx": None,
                        "pos": round(cur_pos * 100.0, 1),
                        "reason": "持续在市建仓/恢复仓位",
                    })
                elif prev_pos > 1e-6 and cur_pos <= 1e-6:
                    idx_set.add(raw_i)
                    ev_list.append({
                        "date": all_dates[raw_i],
                        "_raw_i": raw_i,
                        "kind": "stop",
                        "label": "熔断清仓",
                        "ep_idx": None,
                        "pos": 0.0,
                        "reason": "触发极端风控/趋势熔断降至空仓",
                    })
                prev_pos = cur_pos

        kind_order = {"entry": 0, "add": 1, "trim": 2, "exit": 3, "stop": 4}
        ev_list.sort(key=lambda e: (e["_raw_i"], kind_order.get(e["kind"], 9)))
        raw_events[mk] = ev_list

    idxs = sorted(idx_set)
    raw_to_sampled = {raw_i: pos for pos, raw_i in enumerate(idxs)}

    dates = [all_dates[i] for i in idxs]
    nav_arrays = {key: cdf["nav"].to_numpy(dtype=float) for key, cdf in curves.items()}
    navs = {
        key: [round(float(arr[i]), 4) for i in idxs]
        for key, arr in nav_arrays.items()
    }
    ref_pos_arr = ref_curve["pos"].to_numpy(dtype=float)
    primary_pos = [round(float(ref_pos_arr[i]) * 100.0, 1) for i in idxs]

    events: dict[str, list[dict[str, Any]]] = {}
    for mk, ev_list in raw_events.items():
        nav_arr = nav_arrays[mk]
        pos_arr = curves[mk]["pos"].to_numpy(dtype=float)
        m_params = effective_params.get(mk, {})
        formatted: list[dict[str, Any]] = []
        for ev in ev_list:
            raw_i = ev.pop("_raw_i")
            ep_ref = ev.pop("_ep", None)
            prev_p = round(float(pos_arr[raw_i - 1]) * 100.0, 1) if raw_i > 0 else 0.0
            cur_p = round(float(pos_arr[raw_i]) * 100.0, 1)
            ev["x_idx"] = raw_to_sampled[raw_i]
            ev["nav"] = round(float(nav_arr[raw_i]), 4)
            ev["prev_pos"] = prev_p
            if ev.get("pos") is None:
                ev["pos"] = cur_p
            rule_txt, metrics_txt = _describe_chart_event(
                mk,
                ev["kind"],
                str(ev.get("reason", "")),
                raw_i,
                start_idx,
                feat_arrays,
                m_params,
                prev_p,
                float(ev["pos"]),
                ep_ref,
            )
            ev["rule"] = rule_txt
            ev["metrics"] = metrics_txt
            formatted.append(ev)
        events[mk] = formatted

    return {"dates": dates, "navs": navs, "primary_pos": primary_pos, "events": events}


def _compute_aggregate(
    items: list[dict[str, Any]],
    model_keys: list[str],
    include_benchmark: bool,
) -> dict[str, dict[str, Any]]:
    keys = (["benchmark"] if include_benchmark else []) + model_keys
    agg: dict[str, dict[str, Any]] = {}
    total = len(items)
    for k in keys:
        tot_rets, cagrs, dds, shs, calms, poss = [], [], [], [], [], []
        pos_cnt = beat_bh_cnt = dd_ok_cnt = oos_beat_cnt = oos_valid_cnt = 0
        for it in items:
            st = it["models"][k]
            bh = it["benchmark"]
            tot_rets.append(float(st["total_return_pct"]))
            cagrs.append(float(st["cagr_pct"]))
            dds.append(float(st["max_dd_pct"]))
            shs.append(float(st["sharpe"]))
            calms.append(float(st["calmar"]))
            poss.append(float(st["avg_pos_pct"]))
            if st["total_return_pct"] > 0:
                pos_cnt += 1
            if k != "benchmark" and st["total_return_pct"] > bh["total_return_pct"]:
                beat_bh_cnt += 1
            if k != "benchmark" and abs(st["max_dd_pct"]) <= max(20.0, 0.60 * abs(bh["max_dd_pct"])):
                dd_ok_cnt += 1
            oos = it.get("oos", {})
            if oos and not oos.get("benchmark", {}).get("insufficient") and not oos.get(k, {}).get("insufficient"):
                oos_valid_cnt += 1
                if k != "benchmark" and oos[k]["total_return_pct"] > oos["benchmark"]["total_return_pct"]:
                    oos_beat_cnt += 1
        agg[k] = {
            "count": total,
            "pos_count": pos_cnt,
            "beat_bh_count": beat_bh_cnt if k != "benchmark" else total,
            "dd_ok_count": dd_ok_cnt if k != "benchmark" else 0,
            "oos_beat_count": oos_beat_cnt if k != "benchmark" else oos_valid_cnt,
            "oos_valid_count": oos_valid_cnt,
            "median_total_return_pct": round(float(np.median(tot_rets)), 2) if tot_rets else 0.0,
            "median_cagr_pct": round(float(np.median(cagrs)), 2) if cagrs else 0.0,
            "avg_cagr_pct": round(float(np.mean(cagrs)), 2) if cagrs else 0.0,
            "median_max_dd_pct": round(float(np.median(dds)), 2) if dds else 0.0,
            "median_sharpe": round(float(np.median(shs)), 2) if shs else 0.0,
            "median_calmar": round(float(np.median(calms)), 2) if calms else 0.0,
            "avg_pos_pct": round(float(np.mean(poss)), 1) if poss else 0.0,
        }
    return agg


def _run_model_sensitivity(
    primary_model: str,
    params_obj: Any,
    sens_slugs: list[str],
    cost_rate: float,
    cash_rate: float,
) -> dict[str, Any]:
    if not sens_slugs:
        return {"model_key": primary_model, "slugs": [], "configs": [], "verdict": ""}

    configs_spec: list[tuple[str, Any, dict[str, Any], bool]] = []
    if primary_model == "model_a":
        p: ValuePyramidParams = params_obj
        buys = sorted({round(min(0.40, max(0.05, p.buy_pct + d)), 2) for d in (-0.05, 0.0, 0.05)})
        mas = sorted({min(60, max(10, p.ma_fast + d)) for d in (-10, 0, 5)})
        base_dict = asdict(p)
        for bp in buys:
            for ma in mas:
                if ma >= p.ma_mid:
                    continue
                d = {**base_dict, "buy_pct": bp, "no_stop_below_val": bp, "ma_fast": ma}
                is_cur = abs(bp - p.buy_pct) < 1e-6 and ma == p.ma_fast
                lbl = f"低估≤{int(round(bp * 100))}%·MA{ma}" + (" ★当前" if is_cur else "")
                configs_spec.append((lbl, ValuePyramidParams(**d), d, is_cur))
        tighter_stop = min(-0.05, round(p.stop_loss + 0.03, 2))
        if abs(tighter_stop - p.stop_loss) > 1e-6:
            d_st = {**base_dict, "stop_loss": tighter_stop}
            configs_spec.append((f"低估≤{int(round(p.buy_pct*100))}%·MA{p.ma_fast}·止损{int(round(tighter_stop*100))}%", ValuePyramidParams(**d_st), d_st, False))

    elif primary_model == "model_b":
        pb: ValuationTrendParams = params_obj
        base_dict = asdict(pb)
        bands = [
            (round(max(0.05, pb.val_low - 0.05), 2), round(max(0.60, pb.val_high - 0.05), 2)),
            (pb.val_low, pb.val_high),
            (round(min(0.35, pb.val_low + 0.05), 2), round(min(0.95, pb.val_high + 0.05), 2)),
        ]
        floors = sorted({round(min(0.60, max(0.0, pb.trend_floor + d)), 2) for d in (-0.10, 0.0, 0.10)})
        seen_b = set()
        for lo, hi in bands:
            if lo >= hi:
                continue
            for fl in floors:
                key_b = (lo, hi, fl)
                if key_b in seen_b:
                    continue
                seen_b.add(key_b)
                d = {**base_dict, "val_low": lo, "val_high": hi, "trend_floor": fl}
                is_cur = abs(lo - pb.val_low) < 1e-6 and abs(hi - pb.val_high) < 1e-6 and abs(fl - pb.trend_floor) < 1e-6
                lbl = f"{int(round(lo*100))}%~{int(round(hi*100))}%·底仓{int(round(fl*100))}%" + (" ★当前" if is_cur else "")
                configs_spec.append((lbl, ValuationTrendParams(**d), d, is_cur))

    elif primary_model == "model_c":
        pc: SectorTrendParams = params_obj
        base_dict = asdict(pc)
        mids = sorted({max(pc.ma_short + 2, min(40, pc.ma_mid + d)) for d in (-5, 0, 5)})
        trends = sorted({max(max(mids) + 5, min(120, pc.ma_trend + d)) for d in (-10, 0, 20)})
        for mm in mids:
            for mt in trends:
                if mm >= mt:
                    continue
                d = {**base_dict, "ma_mid": mm, "ma_trend": mt}
                is_cur = mm == pc.ma_mid and mt == pc.ma_trend
                lbl = f"MA{pc.ma_short}/{mm}/{mt}·ER{pc.min_er20:.2f}·Vol{int(round(pc.target_vol*100))}%" + (" ★当前" if is_cur else "")
                configs_spec.append((lbl, SectorTrendParams(**d), d, is_cur))
        for dv in (-0.05, 0.03):
            tv = round(min(0.45, max(0.12, pc.target_vol + dv)), 2)
            if abs(tv - pc.target_vol) > 1e-6:
                d_v = {**base_dict, "target_vol": tv}
                configs_spec.append((f"MA{pc.ma_short}/{pc.ma_mid}/{pc.ma_trend}·ER{pc.min_er20:.2f}·Vol{int(round(tv*100))}%", SectorTrendParams(**d_v), d_v, False))
        er_candidates = sorted({
            0.0,
            round(max(0.0, pc.min_er20 - 0.05), 2),
            round(min(0.50, pc.min_er20 + 0.05), 2),
        })
        for er_v in er_candidates:
            if abs(er_v - pc.min_er20) < 1e-6:
                continue
            d_er = {**base_dict, "min_er20": er_v}
            er_tag = "无ER过滤" if er_v == 0.0 else f"ER≥{er_v:.2f}"
            configs_spec.append((f"MA{pc.ma_short}/{pc.ma_mid}/{pc.ma_trend}·{er_tag}·Vol{int(round(pc.target_vol*100))}%", SectorTrendParams(**d_er), d_er, False))

    else:
        pd_p: MeanReversionParams = params_obj
        base_dict = asdict(pd_p)
        z_ins = sorted({round(min(-0.4, max(-2.5, pd_p.z_entry + d)), 2) for d in (-0.2, 0.0, 0.2)})
        z_outs = sorted({round(max(0.8, min(3.0, pd_p.z_exit + d)), 2) for d in (-0.3, 0.0, 0.3)})
        for zi in z_ins:
            for zo in z_outs:
                if zi >= zo:
                    continue
                d = {**base_dict, "z_entry": zi, "z_exit": zo}
                is_cur = abs(zi - pd_p.z_entry) < 1e-6 and abs(zo - pd_p.z_exit) < 1e-6
                lbl = f"Z{pd_p.z_window} {zi:+.1f}/{zo:+.1f}·止损{int(round(pd_p.hard_stop*100))}%·Vol{int(round(pd_p.target_vol*100))}%" + (" ★当前" if is_cur else "")
                configs_spec.append((lbl, MeanReversionParams(**d), d, is_cur))
        tight_stop = round(min(-0.06, pd_p.hard_stop + 0.03), 2)
        if abs(tight_stop - pd_p.hard_stop) > 1e-6:
            d_s = {**base_dict, "hard_stop": tight_stop}
            configs_spec.append((f"Z{pd_p.z_window} {pd_p.z_entry:+.1f}/{pd_p.z_exit:+.1f}·止损{int(round(tight_stop*100))}%·Vol{int(round(pd_p.target_vol*100))}%", MeanReversionParams(**d_s), d_s, False))
        loose_tv = round(min(0.45, pd_p.target_vol + 0.03), 2)
        if abs(loose_tv - pd_p.target_vol) > 1e-6:
            d_v = {**base_dict, "target_vol": loose_tv}
            configs_spec.append((f"Z{pd_p.z_window} {pd_p.z_entry:+.1f}/{pd_p.z_exit:+.1f}·止损{int(round(pd_p.hard_stop*100))}%·Vol{int(round(loose_tv*100))}%", MeanReversionParams(**d_v), d_v, False))

    config_rows = []
    for lbl, pobj, pdict, is_cur in configs_spec:
        by_slug: dict[str, Any] = {}
        for slug in sens_slugs:
            curve, extra = _run_cached_single(slug, primary_model, pobj, pdict, cost_rate, cash_rate)
            eps = extra if isinstance(extra, list) else None
            st = summarize_curve(curve, eps)
            by_slug[slug] = {
                "total_return_pct": st["total_return_pct"],
                "cagr_pct": st["cagr_pct"],
                "max_dd_pct": st["max_dd_pct"],
                "sharpe": st["sharpe"],
                "win_rate_pct": st.get("trade_win_rate_pct") if eps is not None else st.get("roll_1y_win_pct"),
                "closed_trades": st.get("trade_count_closed"),
            }
        config_rows.append({"label": lbl, "is_current": is_cur, "metrics": by_slug})

    verdict_parts = []
    for slug in sens_slugs:
        rets = [r["metrics"][slug]["total_return_pct"] for r in config_rows]
        dds = [r["metrics"][slug]["max_dd_pct"] for r in config_rows]
        pos_n = sum(1 for v in rets if v > 0)
        verdict_parts.append(
            f"{SPEC_MAP[slug]['name']}：{pos_n}/{len(config_rows)} 组正收益（区间 {min(rets):+.1f}% ~ {max(rets):+.1f}%，回撤 {min(dds):.1f}% ~ {max(dds):.1f}%）"
        )
    return {
        "model_key": primary_model,
        "model_alias": STRATEGY_ALIASES[primary_model],
        "slugs": sens_slugs,
        "names": {s: SPEC_MAP[s]["name"] for s in sens_slugs},
        "configs": config_rows,
        "verdict": f"在 {len(config_rows)} 组邻域参数下：" + "；".join(verdict_parts) + "。",
    }


def run_custom_backtest(req: dict[str, Any]) -> dict[str, Any]:
    """Execute zero-lookahead multi-model backtest over user-selected models, parameters, and indices."""
    t_start = time.perf_counter()
    if not isinstance(req, dict):
        raise ValueError("请求体必须为 JSON 对象")

    primary_model = str(req.get("primary_model") or "model_d").strip()
    if primary_model not in ORDERED_MODEL_KEYS:
        raise ValueError(f"无效的主回测模型: {primary_model}")

    raw_compares = req.get("compare_models")
    if raw_compares is None:
        compare_models = []
    elif isinstance(raw_compares, list):
        compare_models = [str(m).strip() for m in raw_compares if str(m).strip() and str(m).strip() != primary_model]
    else:
        raise ValueError("compare_models 必须为数组")
    for m in compare_models:
        if m not in ORDERED_MODEL_KEYS:
            raise ValueError(f"无效的对比模型: {m}")
    # Deduplicate preserving order
    compare_models = list(dict.fromkeys(compare_models))
    active_models = [primary_model] + compare_models

    include_benchmark = bool(req.get("include_benchmark", True))
    raw_slugs = req.get("selected_slugs")
    if not isinstance(raw_slugs, list) or not raw_slugs:
        raise ValueError("请至少选择 1 个回测指数")
    selected_slugs = list(dict.fromkeys(str(s).strip() for s in raw_slugs if str(s).strip()))
    unknown_slugs = [s for s in selected_slugs if s not in SPEC_MAP]
    if unknown_slugs:
        raise ValueError(f"包含未知指数标识: {', '.join(unknown_slugs[:5])}")

    try:
        cost_bps = float(req.get("cost_one_way_bps", ONE_WAY_COST_RATE * 10000))
        cash_pct = float(req.get("cash_annual_pct", CASH_ANNUAL_YIELD * 100))
    except (TypeError, ValueError) as exc:
        raise ValueError("交易成本与现金利率必须为数值") from exc
    if not (0.0 <= cost_bps <= 50.0):
        raise ValueError("单边交易成本需在 0 ~ 50 bps 之间")
    if not (0.0 <= cash_pct <= 10.0):
        raise ValueError("闲置现金年化利率需在 0% ~ 10% 之间")
    cost_rate = cost_bps / 10000.0
    cash_rate = cash_pct / 100.0

    oos_start = str(req.get("oos_start") or "2021-01-01").strip()
    try:
        datetime.strptime(oos_start, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("样本外起始日格式须为 YYYY-MM-DD") from exc

    run_sensitivity = bool(req.get("run_sensitivity", True))
    raw_sens_slugs = req.get("sensitivity_slugs")
    if isinstance(raw_sens_slugs, list) and raw_sens_slugs:
        sens_slugs = [str(s) for s in raw_sens_slugs if str(s) in selected_slugs][:4]
    else:
        sens_slugs = selected_slugs[:4]

    raw_params = req.get("params") or {}
    if not isinstance(raw_params, dict):
        raise ValueError("params 必须为字典对象")

    parsed_params: dict[str, tuple[Any, dict[str, Any], list[dict[str, Any]]]] = {}
    effective_params: dict[str, dict[str, Any]] = {}
    custom_diffs: dict[str, list[dict[str, Any]]] = {}
    for mk in active_models:
        pobj, edict, diffs = _parse_model_params(mk, raw_params.get(mk))
        parsed_params[mk] = (pobj, edict, diffs)
        effective_params[mk] = edict
        if diffs:
            custom_diffs[mk] = diffs

    if bool(req.get("force_refresh", False)):
        refresh_backtest_datasets(selected_slugs, force_refresh=True)

    index_results: list[dict[str, Any]] = []
    for slug in selected_slugs:
        spec = SPEC_MAP[slug]
        raw_df, base_feat, start_idx = _get_cached_data(slug)
        feat_arrays = _get_cached_feat_arrays(slug, base_feat, start_idx)
        suf = evaluate_sample_sufficiency(base_feat)
        fallback = raw_df.attrs.get("fallback_label")
        if fallback:
            notice = f"中证官方接口返回 403，改用腾讯行情和{fallback}，数据始于 {raw_df['date'].iloc[0]:%Y-%m-%d}。"
            suf["warning"] = notice + (suf.get("warning") or "")

        bh_curve, _ = _run_cached_single(slug, "benchmark", None, {}, cost_rate, cash_rate)
        bh_full = _summarize_cached(slug, "benchmark", {}, cost_rate, cash_rate, bh_curve, None)
        oos_eligible = bh_full["start_date"] <= oos_start or (oos_start == "2021-01-01" and bh_full["start_date"] <= "2021-06-01")
        bh_oos = _summarize_cached(slug, "benchmark", {}, cost_rate, cash_rate, bh_curve, None, oos_start) if oos_eligible else {"insufficient": True}

        curves_for_chart: dict[str, pd.DataFrame] = {}
        if include_benchmark:
            curves_for_chart["benchmark"] = bh_curve

        model_stats: dict[str, Any] = {}
        oos_stats: dict[str, Any] = {"benchmark": bh_oos}
        episodes_by_model: dict[str, list[dict[str, Any]]] = {}
        meta_by_model: dict[str, Any] = {}

        if include_benchmark:
            model_stats["benchmark"] = bh_full

        for mk in active_models:
            pobj, edict, _ = parsed_params[mk]
            curve, extra = _run_cached_single(slug, mk, pobj, edict, cost_rate, cash_rate)
            curves_for_chart[mk] = curve
            eps = extra if isinstance(extra, list) else None
            st_full = _summarize_cached(slug, mk, edict, cost_rate, cash_rate, curve, eps)
            st_full["acceptance"] = evaluate_acceptance(ACCEPTANCE_KIND_BY_MODEL[mk], st_full, bh_full)
            model_stats[mk] = st_full
            if eps is not None:
                episodes_by_model[mk] = eps
            elif isinstance(extra, dict):
                meta_by_model[mk] = extra

            oos_stats[mk] = {"insufficient": True} if bh_oos.get("insufficient") else _summarize_cached(slug, mk, edict, cost_rate, cash_rate, curve, eps, oos_start)

        index_results.append({
            "slug": slug,
            "spec": {
                "slug": spec["slug"],
                "code": spec["code"],
                "name": spec["name"],
                "metric": spec["metric"],
                "group_id": spec["group_id"],
                "group_category": spec["group_category"],
                "val_label": fallback or spec.get("val_label", ""),
            },
            "active_start": bh_full["start_date"],
            "active_end": bh_full["end_date"],
            "years": bh_full["years"],
            "sample_sufficiency": suf,
            "benchmark": bh_full,
            "models": model_stats,
            "oos": oos_stats,
            "episodes": episodes_by_model,
            "meta": meta_by_model,
            "chart": _build_chart_series(
                curves_for_chart,
                primary_model,
                episodes_by_model,
                feat_arrays=feat_arrays,
                start_idx=start_idx,
                effective_params=effective_params,
            ),
        })

    aggregate = _compute_aggregate(index_results, active_models, include_benchmark)
    sensitivity = (
        _run_model_sensitivity(primary_model, parsed_params[primary_model][0], sens_slugs, cost_rate, cash_rate)
        if run_sensitivity
        else None
    )

    elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
    latest_data_date = max((it["benchmark"]["end_date"] for it in index_results), default="")
    payload = {
        "generated_at": datetime.now(MARKET_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "latest_data_date": latest_data_date,
        "elapsed_ms": elapsed_ms,
        "config": {
            "primary_model": primary_model,
            "compare_models": compare_models,
            "include_benchmark": include_benchmark,
            "selected_slugs": selected_slugs,
            "cost_one_way_bps": cost_bps,
            "cash_annual_pct": cash_pct,
            "oos_start": oos_start,
            "run_sensitivity": run_sensitivity,
        },
        "active_models": active_models,
        "effective_params": effective_params,
        "custom_diffs": custom_diffs,
        "aggregate": aggregate,
        "indices": index_results,
        "sensitivity": sensitivity,
    }
    return _clean_json(payload)
