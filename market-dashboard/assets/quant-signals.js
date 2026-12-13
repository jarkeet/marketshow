(() => {
  "use strict";

  const MODEL_COLORS = {
    benchmark: "#64748b",
    model_a: "#1d4ed8",
    model_b: "#0f766e",
    model_c: "#c2410c",
    model_d: "#6d28d9",
  };

  const EV_META = {
    entry: { color: "#ca8a04", fill: "#eab308", stroke: "#854d0e", badge: "建", title: "建仓 ◆" },
    add: { color: "#dc2626", fill: "#ef4444", stroke: "#ffffff", badge: "加", title: "加/补仓 ▲" },
    trim: { color: "#15803d", fill: "#16a34a", stroke: "#ffffff", badge: "减", title: "减仓 ▼" },
    exit: { color: "#7c3aed", fill: "#7c3aed", stroke: "#ffffff", badge: "清", title: "清仓 ●" },
    stop: { color: "#dc2626", fill: "#dc2626", stroke: "#ffffff", badge: "损", title: "止损 ✕" },
  };

  const state = {
    lookbackDays: 7,
    statusFilter: "active",
    modelFilter: "all",
    search: "",
    allocExpanded: true,
    data: null,
  };

  const $ = (id) => document.getElementById(id);

  const esc = (v) =>
    String(v == null ? "" : v)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  const fmtPct = (v, digits = 2) => {
    if (v == null || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    return `${n > 0 ? "+" : ""}${n.toFixed(digits)}%`;
  };

  const fmtNum = (v, digits = 2) => (v == null || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(digits));

  const pnlClass = (v) => {
    if (v == null || Number.isNaN(Number(v))) return "";
    return Number(v) > 0 ? "qb-pos" : Number(v) < 0 ? "qb-neg" : "";
  };

  const passClass = (txt) => {
    if (!txt) return "";
    if (txt.startsWith("4/4") || txt.startsWith("3/4")) return "is-high";
    if (txt.startsWith("2/4")) return "is-mid";
    return "is-low";
  };

  function getFilteredItems() {
    const items = (state.data && state.data.items) || [];
    const q = state.search.trim().toLowerCase();
    return items.filter((it) => {
      const st = it.signal.status;
      if (state.statusFilter === "active" && !it.signal.is_active) return false;
      if (state.statusFilter === "recent_buy" && st !== "recent_buy") return false;
      if (state.statusFilter === "holding" && !it.signal.is_holding) return false;
      if (state.statusFilter === "recent_change" && st !== "recent_trim" && st !== "recent_exit") return false;
      if (state.modelFilter !== "all" && it.assigned.model_key !== state.modelFilter) return false;
      if (q) {
        const hay = `${it.spec.name} ${it.spec.code} ${it.spec.group_category} ${it.assigned.alias} ${it.signal.label} ${
          it.signal.latest_event ? it.signal.latest_event.reason : ""
        }`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderKpis(res) {
    const sum = res.summary;
    const md = sum.model_distribution || {};
    $("qs-calib-summary").textContent = `数据截至 ${sum.latest_data_date} · 每日自动按最佳模型巡检 · 近 ${res.lookback_days} 交易日信号窗口`;
    $("qs-kpi-grid").innerHTML = `
      <div class="qb-kpi-card is-accent">
        <div class="qb-kpi-label">当前活跃 / 全部指数</div>
        <div class="qb-kpi-value">${sum.active_count} / ${sum.total_indices}</div>
        <div class="qb-kpi-sub">空仓观望：${sum.flat_count} 只</div>
      </div>
      <div class="qb-kpi-card">
        <div class="qb-kpi-label">近 ${res.lookback_days} 日建仓 / 加仓</div>
        <div class="qb-kpi-value qb-pos">${sum.recent_buy_count} 只</div>
        <div class="qb-kpi-sub">触发后当前仍在持仓中</div>
      </div>
      <div class="qb-kpi-card">
        <div class="qb-kpi-label">持续持仓 / 动态在市</div>
        <div class="qb-kpi-value">${sum.holding_count + sum.model_b_active_count} 只</div>
        <div class="qb-kpi-sub">离散持仓 ${sum.holding_count} · 模型 B 动态 ${sum.model_b_active_count}</div>
      </div>
      <div class="qb-kpi-card">
        <div class="qb-kpi-label">近 ${res.lookback_days} 日减仓 / 清仓止损</div>
        <div class="qb-kpi-value">${sum.recent_trim_count + sum.recent_exit_count} 只</div>
        <div class="qb-kpi-sub">减仓 ${sum.recent_trim_count} · 清仓/止损 ${sum.recent_exit_count}</div>
      </div>
      <div class="qb-kpi-card is-clickable" id="qs-kpi-alloc" title="点击查看下方四模型完整指数清单">
        <div class="qb-kpi-label">四模型覆盖分工</div>
        <div class="qb-kpi-value" style="font-size:15px;">A:${md.model_a || 0} · B:${md.model_b || 0} · C:${md.model_c || 0} · D:${md.model_d || 0}</div>
        <div class="qb-kpi-sub">按历史特征与回测最优匹配 ↓</div>
      </div>
    `;
  }

  const ALLOC_NOTES = {
    model_a: "仅配满 10 年且估值中枢稳态的核心宽基与纯红利（其余 8 只成长/次新/震荡宽基匹配新版模型 C）。",
    model_b: "宽幅高波震荡且估值锚有效（机器人），估值趋势动态调仓收益回撤比最优。",
    model_c: "成长/科技/消费/港股（含恒生指数）及次新/震荡宽基（含深证成指），内置 ER20≥0.20 趋势过滤与周中抢跑。",
    model_d: "高股息 PB 金融与传统强周期板块（顺势追涨易打脸，主打季线超跌低吸、超涨高抛）。",
  };

  function renderModelAllocation(res) {
    const grid = $("qs-alloc-grid");
    const toggleBtn = $("qs-alloc-toggle");
    if (!grid || !toggleBtn) return;
    grid.hidden = !state.allocExpanded;
    toggleBtn.textContent = state.allocExpanded ? "收起分工明细" : "展开分工明细";

    const byModel = { model_a: [], model_b: [], model_c: [], model_d: [] };
    for (const it of res.items || []) {
      const mk = it.assigned.model_key;
      if (byModel[mk]) byModel[mk].push(it);
    }

    const order = ["model_a", "model_b", "model_c", "model_d"];
    grid.innerHTML = order
      .map((mk) => {
        const meta = res.model_catalog[mk] || {};
        const list = byModel[mk] || [];
        const activeN = list.filter((it) => it.signal.is_active).length;
        const chips = list
          .map((it) => {
            const sig = it.signal;
            const actCls = sig.is_active ? " is-active-sig" : "";
            const warnTxt = it.assigned.caution ? " ⚠" : "";
            const tipTxt = `${it.spec.name} (${it.spec.code}) · ${sig.label} · ${it.assigned.reason}`;
            return `
              <button type="button" class="qs-alloc-chip${actCls}" data-alloc-slug="${esc(it.slug)}" title="${esc(tipTxt)}">
                <i class="qs-alloc-dot is-${esc(sig.status)}" aria-hidden="true"></i>
                <span>${esc(it.spec.name)}${warnTxt}</span>
              </button>`;
          })
          .join("");

        return `
          <div class="qs-alloc-col" style="--model-accent:${meta.accent_color || "#1d4ed8"}">
            <div class="qs-alloc-col-head">
              <div class="qs-alloc-col-title">
                <span>${esc(meta.alias)} · ${esc(meta.short_name)}</span>
                <span class="qb-badge">${list.length} 只 (活跃 ${activeN})</span>
              </div>
              <button type="button" class="qs-alloc-filter-btn" data-alloc-filter-model="${mk}">仅看此模型</button>
            </div>
            <p class="qs-alloc-col-rule">${esc(ALLOC_NOTES[mk] || "")}</p>
            <div class="qs-alloc-chips">${chips}</div>
          </div>`;
      })
      .join("");
  }

  function renderSummaryTable(filtered, res) {
    $("qs-visible-badge").textContent = `当前筛选 ${filtered.length} / ${res.items.length} 只`;
    const wrap = $("qs-summary-table-wrap");
    if (!filtered.length) {
      wrap.innerHTML = `<p class="qb-hint" style="padding:12px;">当前筛选条件下暂无符合的指数，请切换状态标签或清空搜索词。</p>`;
      return;
    }

    const rows = filtered
      .map((it) => {
        const mk = it.assigned.model_key;
        const st = it.models[mk];
        const sig = it.signal;
        const latestEv = sig.latest_event;
        const evTxt = latestEv
          ? `<code>${esc(latestEv.date)}</code> · <strong>${esc(latestEv.label)}</strong> · ${esc(latestEv.reason || "")}`
          : "无触发记录";
        const holdRet =
          sig.is_holding && sig.holding_return_pct != null
            ? `<span class="${pnlClass(sig.holding_return_pct)}">${fmtPct(sig.holding_return_pct, 2)}</span>`
            : "—";
        const winTxt =
          st.trade_win_rate_pct != null
            ? `${st.trade_win_rate_pct.toFixed(1)}%`
            : st.roll_1y_win_pct != null
            ? `滚1Y ${st.roll_1y_win_pct.toFixed(1)}%`
            : "—";
        return `
          <tr>
            <td>
              <strong>${esc(it.spec.name)}</strong>
              <span class="qb-muted-cell">(${esc(it.spec.code)})</span>
              ${it.assigned.caution ? `<span class="qs-caution-tag" title="${esc(it.assigned.caution_text)}">⚠ 慎用/短样本</span>` : ""}
            </td>
            <td>
              <span class="qb-model-pill" style="color:${it.assigned.accent_color}">${esc(it.assigned.alias)}</span>
              <div class="qb-muted-cell" style="font-size:11px;">${esc(it.assigned.short_name)}</div>
            </td>
            <td><span class="qs-status-badge is-${esc(sig.status)}">${esc(sig.label)}</span></td>
            <td class="num">${sig.cur_pos_pct.toFixed(0)}%</td>
            <td class="num">${holdRet}</td>
            <td style="white-space:normal;max-width:300px;">${evTxt}</td>
            <td class="num ${pnlClass(st.total_return_pct)}">${fmtPct(st.total_return_pct, 1)}</td>
            <td class="num qb-neg">${fmtPct(st.max_dd_pct, 1)}</td>
            <td class="num">${winTxt}</td>
            <td><span class="qb-pass-pill ${passClass(st.acceptance.overall)}">${esc(st.acceptance.overall)}</span></td>
            <td><button type="button" class="qs-jump-btn" data-jump-slug="${esc(it.slug)}">查看详情 ↓</button></td>
          </tr>`;
      })
      .join("");

    wrap.innerHTML = `
      <table class="qb-table">
        <thead>
          <tr>
            <th>指数</th>
            <th>分配最佳策略</th>
            <th>当前信号状态</th>
            <th class="num">当前仓位</th>
            <th class="num">本轮浮盈亏</th>
            <th>最新操作 / 近期触发</th>
            <th class="num">全样本收益</th>
            <th class="num">最大回撤</th>
            <th class="num">胜率</th>
            <th>验收达标</th>
            <th>定位</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
    `;
  }

  function mountSignalCard(cardEl, item, rankIdx) {
    const mk = item.assigned.model_key;
    const mInfo = item.assigned;
    const st = item.models[mk];
    const bm = item.models.benchmark;
    const sig = item.signal;
    const eps = (item.episodes && item.episodes[mk]) || [];
    const openEpIdx = eps.length && eps[eps.length - 1].status === "持仓中" ? eps.length - 1 : null;
    const latestEpIdx =
      sig.latest_event && sig.latest_event.ep_idx != null ? sig.latest_event.ep_idx : openEpIdx;

    const cardState = {
      hiddenKeys: {},
      flags: { entry: true, add: true, trim: true, exit: true, stop: true },
      chartZoom: null,
      chartDrag: null,
      suppressClick: false,
      focusedEpIdx: latestEpIdx,
      tradeFilter: "all",
      showAllTrades: false,
      viewCtx: null,
    };

    const symMap = { entry: "◆", add: "▲", trim: "▼", exit: "●", stop: "✕" };
    const bannerEvs = sig.banner_events || [];
    const bannerTitle = sig.recent_events && sig.recent_events.length
      ? `近 ${state.data.lookback_days} 个交易日内共触发 ${sig.recent_events.length} 条操作信号`
      : sig.is_holding
      ? `当前仍处于持仓状态（建仓于 ${sig.holding_entry_date || "—"}，持有 ${sig.holding_days ?? "—"} 交易日）`
      : `近期无新信号（最近一次完整操作：${sig.latest_event ? sig.latest_event.date : "—"}）`;

    const bannerEvHtml = bannerEvs.length
      ? `<div class="qs-signal-ev-list">${bannerEvs
          .map((e) => {
            const sym = symMap[e.kind] || "●";
            const px = e.price != null ? ` @ <strong>${e.price}</strong>` : "";
            const posChange = e.prev_pos != null && e.pos != null ? ` · 仓位 ${e.prev_pos.toFixed(0)}% → ${e.pos.toFixed(0)}%` : "";
            const epTag = e.ep_idx != null ? `#${e.ep_idx + 1} ` : "";
            return `
              <div class="qs-signal-ev">
                <div>
                  <span class="qb-focus-badge is-${esc(e.kind)}">${sym} ${esc(epTag + e.label)}</span>
                  <code>${esc(e.date)}</code>${px}${posChange}
                  ${e.reason ? ` · <strong>${esc(e.reason)}</strong>` : ""}
                </div>
                ${e.rule ? `<div class="qb-focus-rule"><strong>触发规则：</strong>${esc(e.rule)}</div>` : ""}
                ${e.metrics ? `<div class="qb-focus-metrics"><strong>信号日实测：</strong>${esc(e.metrics)}</div>` : ""}
              </div>`;
          })
          .join("")}</div>`
      : `<div class="qb-hint" style="margin:0;">暂无历史买卖触发事件</div>`;

    const warnHtml = item.assigned.caution
      ? `<span class="qs-caution-tag">⚠ ${esc(item.assigned.caution_text)}</span>`
      : "";
    const sufWarn =
      item.sample_sufficiency && item.sample_sufficiency.warning
        ? `<div class="qb-sample-warn">⚠ ${esc(item.sample_sufficiency.warning)}</div>`
        : "";

    cardEl.id = `qs-card-${item.slug}`;
    cardEl.className = "qb-card qs-index-card";
    cardEl.style.setProperty("--model-accent", mInfo.accent_color);
    cardEl.innerHTML = `
      <div class="qs-card-head">
        <div>
          <div class="qs-card-title-row">
            <span class="qs-card-rank">#${rankIdx + 1}</span>
            <h3>${esc(item.spec.name)}</h3>
            <span class="qb-muted-cell">(${esc(item.spec.code)} · ${esc(item.spec.group_category)} · ${esc(item.spec.metric.toUpperCase())})</span>
            <span class="qb-model-pill" style="color:${mInfo.accent_color}">${esc(mInfo.alias)} · ${esc(mInfo.short_name)}</span>
            <span class="qs-status-badge is-${esc(sig.status)}">${esc(sig.label)}</span>
            ${warnHtml}
          </div>
          <p class="qs-card-sub">
            <strong>策略分配依据：</strong>${esc(mInfo.reason)} ·
            有效回测区间 <code>${esc(item.active_start)} ~ ${esc(item.active_end)}</code>（${item.years} 年） ·
            验收结论：<span class="qb-pass-pill ${passClass(st.acceptance.overall)}">${esc(st.acceptance.overall)}</span>
          </p>
          ${sufWarn}
        </div>
        <div class="qs-card-kpis">
          <div class="qs-mini-kpi">
            <div class="qs-mini-kpi-lbl">当前仓位</div>
            <div class="qs-mini-kpi-val">${sig.cur_pos_pct.toFixed(0)}%</div>
          </div>
          <div class="qs-mini-kpi">
            <div class="qs-mini-kpi-lbl">策略累计 / 基准</div>
            <div class="qs-mini-kpi-val"><span class="${pnlClass(st.total_return_pct)}">${fmtPct(st.total_return_pct, 1)}</span> <small style="font-weight:500;color:#64748b;">/ ${fmtPct(bm.total_return_pct, 1)}</small></div>
          </div>
          <div class="qs-mini-kpi">
            <div class="qs-mini-kpi-lbl">最大回撤 / 基准</div>
            <div class="qs-mini-kpi-val"><span class="qb-neg">${fmtPct(st.max_dd_pct, 1)}</span> <small style="font-weight:500;color:#64748b;">/ ${fmtPct(bm.max_dd_pct, 1)}</small></div>
          </div>
          <div class="qs-mini-kpi">
            <div class="qs-mini-kpi-lbl">夏普 / 卡玛</div>
            <div class="qs-mini-kpi-val">${fmtNum(st.sharpe, 2)} / ${fmtNum(st.calmar, 2)}</div>
          </div>
        </div>
      </div>

      <div class="qs-signal-banner is-${esc(sig.status)}">
        <div class="qs-banner-head">
          <div><strong>近期触发与当前持仓状态：</strong>${esc(bannerTitle)}</div>
          ${
            sig.is_holding && sig.holding_return_pct != null
              ? `<div>本轮建仓成本 <strong>${sig.holding_entry_price}</strong> · 当前浮动净收益 <strong class="${pnlClass(sig.holding_return_pct)}">${fmtPct(sig.holding_return_pct, 2)}</strong></div>`
              : ""
          }
        </div>
        ${bannerEvHtml}
      </div>

      <div class="qb-chart-box qs-chart-box"></div>

      <div class="qs-sub-bar">
        <h4 class="qb-subhead">逐年收益对照（%，当年较优高亮）</h4>
      </div>
      <div class="qb-table-wrap qs-yearly-wrap"></div>

      <div class="qb-trades-head">
        <h4 class="qb-subhead">交易明细 / 调仓纪录（点击任意行在上方图表高亮联动）</h4>
        <div class="qb-trades-controls">
          <div class="qb-seg-tabs qs-trade-filters">
            <button type="button" data-filter="all" aria-pressed="true">全部</button>
            <button type="button" data-filter="win" aria-pressed="false">盈利</button>
            <button type="button" data-filter="loss" aria-pressed="false">亏损</button>
            <button type="button" data-filter="stop" aria-pressed="false">硬止损</button>
          </div>
        </div>
      </div>
      <div class="qb-table-wrap qs-trades-wrap"></div>
    `;

    const chartBox = cardEl.querySelector(".qs-chart-box");
    const yearlyWrap = cardEl.querySelector(".qs-yearly-wrap");
    const tradesWrap = cardEl.querySelector(".qs-trades-wrap");
    const filterTabs = cardEl.querySelector(".qs-trade-filters");
    const keys = ["benchmark", mk];

    function modelMeta(key) {
      if (key === "benchmark") return { key: "benchmark", alias: "买入持有", accent_color: MODEL_COLORS.benchmark };
      return state.data.model_catalog[key] || { key, alias: mInfo.alias, accent_color: mInfo.accent_color };
    }

    function zoomChartAt(factor, anchorRatio = 0.5) {
      const ctx = cardState.viewCtx;
      if (!ctx || ctx.fullSpan <= 0) return;
      const minSpan = Math.min(ctx.fullSpan, 30 * 86400000);
      const curSpan = ctx.viewEnd - ctx.viewStart;
      const newSpan = Math.max(minSpan, Math.min(ctx.fullSpan, curSpan * factor));
      if (newSpan >= ctx.fullSpan * 0.995) {
        cardState.chartZoom = null;
      } else {
        const anchorTs = ctx.viewStart + curSpan * Math.max(0, Math.min(1, anchorRatio));
        let nextStart = anchorTs - newSpan * Math.max(0, Math.min(1, anchorRatio));
        let nextEnd = nextStart + newSpan;
        if (nextStart < ctx.tMinAll) {
          nextStart = ctx.tMinAll;
          nextEnd = Math.min(ctx.tMaxAll, nextStart + newSpan);
        }
        if (nextEnd > ctx.tMaxAll) {
          nextEnd = ctx.tMaxAll;
          nextStart = Math.max(ctx.tMinAll, nextEnd - newSpan);
        }
        cardState.chartZoom = { startTs: nextStart, endTs: nextEnd };
      }
      renderCardChart();
    }

    function focusEpisode(epIdx, { panIfZoomed = false } = {}) {
      delete cardState.hiddenKeys[mk];
      cardState.focusedEpIdx = epIdx;
      if (panIfZoomed && cardState.chartZoom && item.chart) {
        const datesArr = item.chart.dates || [];
        const evs = ((item.chart.events && item.chart.events[mk]) || []).filter((e) => e.ep_idx === epIdx);
        if (evs.length && datesArr.length) {
          const tMinAll = Date.parse(`${datesArr[0]}T00:00:00Z`);
          const tMaxAll = Date.parse(`${datesArr[datesArr.length - 1]}T00:00:00Z`);
          const fullSpan = Math.max(1, tMaxAll - tMinAll);
          const tsList = evs.map((e) => Date.parse(`${datesArr[e.x_idx]}T00:00:00Z`)).filter(Number.isFinite);
          const hasClose = evs.some((e) => e.kind === "exit" || e.kind === "stop");
          const epMinTs = Math.min(...tsList);
          const epMaxTs = hasClose ? Math.max(...tsList) : tMaxAll;
          if (epMinTs < cardState.chartZoom.startTs || epMaxTs > cardState.chartZoom.endTs) {
            const curSpan = Math.max(1, cardState.chartZoom.endTs - cardState.chartZoom.startTs);
            const epSpan = Math.max(1, epMaxTs - epMinTs);
            if (epSpan <= curSpan * 0.85) {
              const mid = (epMinTs + epMaxTs) * 0.5;
              let nextStart = mid - curSpan * 0.5;
              let nextEnd = nextStart + curSpan;
              if (nextStart < tMinAll) {
                nextStart = tMinAll;
                nextEnd = Math.min(tMaxAll, nextStart + curSpan);
              }
              if (nextEnd > tMaxAll) {
                nextEnd = tMaxAll;
                nextStart = Math.max(tMinAll, nextEnd - curSpan);
              }
              cardState.chartZoom = { startTs: nextStart, endTs: nextEnd };
            } else {
              const pad = Math.max(7 * 86400000, epSpan * 0.15);
              const nextStart = Math.max(tMinAll, epMinTs - pad);
              const nextEnd = Math.min(tMaxAll, epMaxTs + pad);
              cardState.chartZoom = nextEnd - nextStart >= fullSpan * 0.995 ? null : { startTs: nextStart, endTs: nextEnd };
            }
          }
        }
      }
      renderCardChart();
      renderCardTrades();
    }

    function renderCardChart() {
      const chart = item.chart;
      const dates = chart.dates || [];
      if (!dates.length) {
        cardState.viewCtx = null;
        chartBox.innerHTML = `<p class="qb-hint">暂无净值曲线数据</p>`;
        return;
      }

      const visibleKeys = keys.filter((k) => !cardState.hiddenKeys[k]);
      const yKeys = visibleKeys.length ? visibleKeys : keys;
      const showMarkerModel = !cardState.hiddenKeys[mk];

      const W = 980;
      const H = 268;
      const ML = 54;
      const MR = 18;
      const MT = 24;
      const MB = 28;
      const PW = W - ML - MR;
      const PH = H - MT - MB;

      const dateTs = dates.map((d) => {
        const ms = Date.parse(`${d}T00:00:00Z`);
        return Number.isFinite(ms) ? ms : 0;
      });
      const tMinAll = dateTs[0];
      const tMaxAll = dateTs[dateTs.length - 1];
      const fullSpan = Math.max(1, tMaxAll - tMinAll);

      let viewStart = tMinAll;
      let viewEnd = tMaxAll;
      if (cardState.chartZoom) {
        viewStart = Math.max(tMinAll, cardState.chartZoom.startTs);
        viewEnd = Math.min(tMaxAll, cardState.chartZoom.endTs);
        if (viewEnd - viewStart >= fullSpan * 0.995) {
          cardState.chartZoom = null;
          viewStart = tMinAll;
          viewEnd = tMaxAll;
        }
      }
      const viewSpan = Math.max(1, viewEnd - viewStart);
      const isZoomed = Boolean(cardState.chartZoom && viewSpan < fullSpan * 0.995);

      let visStartIdx = 0;
      while (visStartIdx < dateTs.length - 1 && dateTs[visStartIdx] < viewStart) visStartIdx++;
      if (visStartIdx > 0) visStartIdx--;
      let visEndIdx = dateTs.length - 1;
      while (visEndIdx > 0 && dateTs[visEndIdx] > viewEnd) visEndIdx--;
      if (visEndIdx < dateTs.length - 1) visEndIdx++;
      if (visEndIdx < visStartIdx) visEndIdx = visStartIdx;

      const allVals = [];
      for (const k of yKeys) {
        const arr = chart.navs[k] || [];
        for (let i = visStartIdx; i <= visEndIdx; i++) {
          if (arr[i] != null) allVals.push(arr[i]);
        }
      }
      const minY = allVals.length ? Math.min(...allVals) : 0.95;
      const maxY = allVals.length ? Math.max(...allVals) : 1.05;
      const spanY = maxY - minY;
      const padY = spanY > 1e-4 ? spanY * 0.1 : Math.max(0.05, maxY * 0.06);
      const yLo = Math.max(0.05, minY - padY);
      const yHi = maxY + padY;

      const xOfTs = (ts) => ML + (dates.length <= 1 ? 0 : ((ts - viewStart) / viewSpan) * PW);
      const xOf = (idx) => xOfTs(dateTs[idx]);
      const yOf = (val) => MT + (1 - (val - yLo) / (yHi - yLo)) * PH;

      const gridLines = [];
      for (let g = 0; g <= 4; g++) {
        const yVal = yLo + ((yHi - yLo) * g) / 4;
        const yPx = yOf(yVal).toFixed(1);
        gridLines.push(
          `<line x1="${ML}" y1="${yPx}" x2="${W - MR}" y2="${yPx}" stroke="#e2e8f0" stroke-dasharray="${g === 0 ? "" : "3,3"}" />`,
          `<text x="${ML - 8}" y="${Number(yPx) + 4}" text-anchor="end" font-size="11" fill="#64748b">${yVal.toFixed(2)}</text>`
        );
      }
      const ref1Y = yOf(1.0);
      if (ref1Y >= MT && ref1Y <= H - MB) {
        gridLines.push(`<line x1="${ML}" y1="${ref1Y.toFixed(1)}" x2="${W - MR}" y2="${ref1Y.toFixed(1)}" stroke="#94a3b8" stroke-dasharray="4,4" />`);
      }

      const posArr = chart.primary_pos || [];
      const posSlice = [];
      for (let i = visStartIdx; i <= visEndIdx; i++) {
        if (posArr[i] != null) {
          posSlice.push(`${xOf(i).toFixed(1)},${(H - MB - (posArr[i] / 100) * (PH * 0.22)).toFixed(1)}`);
        }
      }
      const posArea =
        !cardState.hiddenKeys[mk] && posSlice.length
          ? `<polygon points="${xOf(visStartIdx).toFixed(1)},${H - MB} ${posSlice.join(" ")} ${xOf(visEndIdx).toFixed(1)},${H - MB}" fill="${MODEL_COLORS[mk]}" opacity="0.08" />`
          : "";

      const paths = visibleKeys
        .map((k) => {
          const arr = chart.navs[k] || [];
          const isBm = k === "benchmark";
          const pts = [];
          for (let i = visStartIdx; i <= visEndIdx; i++) {
            if (arr[i] != null) pts.push(`${pts.length === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(arr[i]).toFixed(1)}`);
          }
          return `<path d="${pts.join(" ")}" fill="none" stroke="${MODEL_COLORS[k]}" stroke-width="${isBm ? 1.55 : 2.5}" stroke-dasharray="${isBm ? "5,4" : ""}" />`;
        })
        .join("");

      const allEvents = (chart.events && chart.events[mk]) || [];
      const focusIdx = cardState.focusedEpIdx;
      let focusBandSvg = "";
      if (focusIdx != null && showMarkerModel) {
        const fEvents = allEvents.filter((ev) => ev.ep_idx === focusIdx);
        if (fEvents.length) {
          const x1 = xOf(fEvents[0].x_idx);
          const hasClose = fEvents.some((ev) => ev.kind === "exit" || ev.kind === "stop");
          const x2 = hasClose ? xOf(fEvents[fEvents.length - 1].x_idx) : xOf(dates.length - 1);
          const bx = Math.min(x1, x2).toFixed(1);
          const bw = Math.max(3, Math.abs(x2 - x1)).toFixed(1);
          focusBandSvg = `<rect x="${bx}" y="${MT}" width="${bw}" height="${PH}" fill="#4f46e5" fill-opacity="0.09" stroke="#6366f1" stroke-opacity="0.32" stroke-width="1" />`;
        }
      }

      const visibleEvents = allEvents.filter((ev) => cardState.flags[ev.kind] !== false);
      const inViewEvents = showMarkerModel
        ? visibleEvents.filter((ev) => {
            const ts = dateTs[ev.x_idx];
            return ts >= viewStart && ts <= viewEnd;
          })
        : [];
      const guideSvgs = [];
      const markerSvgs = [];
      const labelSvgs = [];
      let lastLabelX = -1e9;
      let labelRow = 0;

      for (const ev of inViewEvents) {
        const meta = EV_META[ev.kind] || EV_META.entry;
        const exNum = xOf(ev.x_idx);
        const eyNum = yOf(ev.nav);
        const ex = exNum.toFixed(1);
        const ey = eyNum.toFixed(1);
        const isFocused = focusIdx != null && ev.ep_idx === focusIdx;
        const dimOthers = focusIdx != null && !isFocused;
        const op = dimOthers ? 0.25 : 1;

        guideSvgs.push(
          `<line x1="${ex}" y1="${MT}" x2="${ex}" y2="${H - MB}" stroke="${meta.color}" stroke-opacity="${isFocused ? 0.7 : dimOthers ? 0.08 : 0.28}" stroke-width="${isFocused ? 1.6 : 1}" stroke-dasharray="${ev.kind === "stop" ? "2,2" : "3,3"}" />`
        );

        let shape = "";
        if (ev.kind === "entry") {
          const s = isFocused ? 6.8 : 5.4;
          shape = `<polygon points="${ex},${(eyNum - s).toFixed(1)} ${(exNum + s).toFixed(1)},${ey} ${ex},${(eyNum + s).toFixed(1)} ${(exNum - s).toFixed(1)},${ey}" fill="${meta.fill}" stroke="${meta.stroke}" stroke-width="1.1" opacity="${op}" />`;
        } else if (ev.kind === "add") {
          const s = isFocused ? 7.2 : 5.6;
          shape = `<polygon points="${ex},${(eyNum - s).toFixed(1)} ${(exNum - s * 0.85).toFixed(1)},${(eyNum + s * 0.65).toFixed(1)} ${(exNum + s * 0.85).toFixed(1)},${(eyNum + s * 0.65).toFixed(1)}" fill="${meta.fill}" stroke="${meta.stroke}" stroke-width="1.2" opacity="${op}" />`;
        } else if (ev.kind === "trim") {
          const s = isFocused ? 7.2 : 5.6;
          shape = `<polygon points="${ex},${(eyNum + s).toFixed(1)} ${(exNum - s * 0.85).toFixed(1)},${(eyNum - s * 0.65).toFixed(1)} ${(exNum + s * 0.85).toFixed(1)},${(eyNum - s * 0.65).toFixed(1)}" fill="${meta.fill}" stroke="${meta.stroke}" stroke-width="1.2" opacity="${op}" />`;
        } else if (ev.kind === "exit") {
          const r = isFocused ? 5.6 : 4.3;
          shape = `<circle cx="${ex}" cy="${ey}" r="${r}" fill="${meta.fill}" stroke="${meta.stroke}" stroke-width="1.3" opacity="${op}" />`;
        } else {
          const d = isFocused ? 4.8 : 3.9;
          shape = `<g opacity="${op}"><circle cx="${ex}" cy="${ey}" r="${(d + 1.8).toFixed(1)}" fill="#fff" fill-opacity="0.9" /><g stroke="${meta.color}" stroke-width="${isFocused ? 2.4 : 2.0}" stroke-linecap="round"><line x1="${(exNum - d).toFixed(1)}" y1="${(eyNum - d).toFixed(1)}" x2="${(exNum + d).toFixed(1)}" y2="${(eyNum + d).toFixed(1)}" /><line x1="${(exNum - d).toFixed(1)}" y1="${(eyNum + d).toFixed(1)}" x2="${(exNum + d).toFixed(1)}" y2="${(eyNum - d).toFixed(1)}" /></g></g>`;
        }
        markerSvgs.push(shape);

        const dx = exNum - lastLabelX;
        if (isFocused || dx >= 14) {
          const shortTag = ev.label === "补仓" ? "补" : meta.badge;
          const yText = isFocused ? MT - 9 : labelRow % 2 === 0 ? MT - 7 : MT + 10;
          if (!isFocused && dx < 24) labelRow++;
          else labelRow = 0;
          labelSvgs.push(
            `<text x="${ex}" y="${yText}" text-anchor="middle" font-size="${isFocused ? 11 : 10}" font-weight="700" fill="${meta.color}" opacity="${dimOthers ? 0.35 : 0.95}">${shortTag}</text>`
          );
          lastLabelX = exNum;
        }
      }

      const tickRatios = dates.length <= 1 ? [0] : [0, 0.25, 0.5, 0.75, 1];
      const xTicks = tickRatios
        .map((r, ti) => {
          const ts = viewStart + viewSpan * r;
          const tx = xOfTs(ts).toFixed(1);
          const label =
            ti === 0 && !isZoomed
              ? dates[0]
              : ti === tickRatios.length - 1 && !isZoomed
              ? dates[dates.length - 1]
              : new Date(ts).toISOString().slice(0, 10);
          const anchor = ti === 0 ? "start" : ti === tickRatios.length - 1 ? "end" : "middle";
          return `<text x="${tx}" y="${H - 6}" text-anchor="${anchor}" font-size="11" fill="#64748b">${label}</text>`;
        })
        .join("");

      const legend = keys
        .map((k) => {
          const mm = modelMeta(k);
          const finalNav = (chart.navs[k] || []).slice(-1)[0];
          const isHidden = Boolean(cardState.hiddenKeys[k]);
          return `
            <button type="button" class="qb-legend-item${isHidden ? " is-hidden" : ""}" data-legend-key="${k}" aria-pressed="${!isHidden}">
              <i class="qb-legend-line" style="background:${MODEL_COLORS[k]};${k === "benchmark" ? "border-top:2px dashed #64748b;background:transparent;height:0;" : ""}"></i>
              <span>${esc(mm.alias)} (${finalNav != null ? finalNav.toFixed(2) : "—"})</span>
            </button>`;
        })
        .join("");

      const evToggles = ["entry", "add", "trim", "exit", "stop"]
        .map((kind) => {
          const meta = EV_META[kind];
          const cnt = allEvents.filter((ev) => ev.kind === kind).length;
          const checked = cardState.flags[kind] !== false ? "checked" : "";
          return `
            <label class="qb-ev-toggle is-${kind}">
              <input type="checkbox" data-ev-kind="${kind}" ${checked} />
              <span>${meta.title}(${cnt})</span>
            </label>`;
        })
        .join("");

      const totalEps = eps.length;
      const focusClearBtn =
        focusIdx != null
          ? `<button type="button" class="qb-chart-focus-clear" data-act="clear-focus">取消第 ${focusIdx + 1} 笔高亮</button>`
          : "";
      const zoomResetBtn = isZoomed
        ? `<button type="button" class="qb-zoom-btn is-reset" data-act="zoom-reset">重置缩放 (${(fullSpan / viewSpan).toFixed(1)}x)</button>`
        : "";
      const svgClasses = ["qb-chart-svg", isZoomed ? "is-zoomed" : "", cardState.chartDrag ? "is-dragging" : ""].filter(Boolean).join(" ");

      let focusPanelHtml = "";
      if (focusIdx != null && showMarkerModel) {
        const fEp = eps[focusIdx];
        const fEvs = allEvents.filter((ev) => ev.ep_idx === focusIdx);
        if (fEvs.length) {
          const retTxt = fEp && fEp.return_pct != null ? `<span class="${pnlClass(fEp.return_pct)}" style="font-weight:700;">${fmtPct(fEp.return_pct, 2)}</span>` : "";
          const spanTxt = fEp ? ` · <code>${esc(fEp.entry_date)}</code> → <code>${esc(fEp.exit_date)}</code> · 持有 ${fEp.holding_days} 天 · 净收益 ${retTxt}` : "";
          const itemsHtml = fEvs
            .map((e) => {
              const sym = symMap[e.kind] || "●";
              const pxTxt = e.price != null ? ` @ <strong>${e.price}</strong>` : "";
              const posTxt = e.prev_pos != null && e.pos != null ? ` · 仓位 ${e.prev_pos.toFixed(0)}% → ${e.pos.toFixed(0)}%` : "";
              return `
                <div class="qb-focus-item">
                  <div class="qb-focus-item-top">
                    <span class="qb-focus-badge is-${esc(e.kind)}">${sym} ${esc(e.label)}</span>
                    <code>${esc(e.date)}</code>${pxTxt}${posTxt}
                    ${e.reason ? `<span class="qb-muted-cell">· ${esc(e.reason)}</span>` : ""}
                  </div>
                  ${e.rule ? `<div class="qb-focus-rule"><strong>触发规则：</strong>${esc(e.rule)}</div>` : ""}
                  ${e.metrics ? `<div class="qb-focus-metrics"><strong>信号日实测：</strong>${esc(e.metrics)}</div>` : ""}
                </div>`;
            })
            .join("");
          focusPanelHtml = `
            <div class="qb-focus-panel">
              <div class="qb-focus-head">
                <div><strong>第 #${focusIdx + 1} 笔操作规则明细</strong> <span class="qb-muted-cell">(${focusIdx + 1}/${totalEps} · ${esc(mInfo.alias)}${spanTxt})</span></div>
                <div class="qb-focus-actions">
                  <button type="button" class="qb-focus-nav-btn" data-act="focus-prev" ${focusIdx <= 0 ? "disabled" : ""}>查看上一笔</button>
                  <button type="button" class="qb-focus-nav-btn" data-act="focus-next" ${focusIdx >= totalEps - 1 ? "disabled" : ""}>查看下一笔</button>
                  <button type="button" class="qb-chart-focus-clear" data-act="clear-focus">收起明细</button>
                </div>
              </div>
              <div class="qb-focus-list">${itemsHtml}</div>
            </div>`;
        }
      }

      chartBox.innerHTML = `
        <div class="qb-chart-legend">
          <div class="qb-legend-items">${legend}</div>
          <span class="qb-hint" style="margin:0;">点击图例显隐 · 点击图上点位切换明细 · 滚轮缩放 / 拖拽平移 / 双击重置</span>
        </div>
        <div class="qb-chart-controls">
          <div class="qb-chart-marker-pills">
            <span class="qb-chart-ctrl-label">缩放控制：</span>
            <div class="qb-zoom-btns">
              <button type="button" class="qb-zoom-btn" data-act="zoom-in" title="放大">＋</button>
              <button type="button" class="qb-zoom-btn" data-act="zoom-out" title="缩小">－</button>
              ${zoomResetBtn}
            </div>
            ${focusClearBtn}
          </div>
          <div class="qb-chart-ev-toggles">${evToggles}</div>
        </div>
        <div class="qb-chart-tooltip" hidden></div>
        <svg class="${svgClasses}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
          <defs>
            <clipPath id="qs-clip-${esc(item.slug)}"><rect x="${ML}" y="${MT - 4}" width="${PW}" height="${PH + 8}" /></clipPath>
          </defs>
          ${gridLines.join("")}
          <g clip-path="url(#qs-clip-${esc(item.slug)})">
            ${focusBandSvg}
            ${posArea}
            ${guideSvgs.join("")}
            ${paths}
          </g>
          ${markerSvgs.join("")}
          ${labelSvgs.join("")}
          ${xTicks}
          <line class="qs-crosshair" x1="0" y1="${MT}" x2="0" y2="${H - MB}" stroke="#334155" stroke-width="1" stroke-dasharray="3,3" visibility="hidden" />
          <rect class="qs-hover-zone" x="${ML}" y="${MT}" width="${PW}" height="${PH}" fill="transparent" />
        </svg>
        ${focusPanelHtml}
      `;

      cardState.viewCtx = {
        dateTs,
        tMinAll,
        tMaxAll,
        fullSpan,
        viewStart,
        viewEnd,
        viewSpan,
        visStartIdx,
        visEndIdx,
        visibleKeys,
        inViewEvents,
        allEvents,
        showMarkerModel,
        W,
        ML,
        PW,
      };
    }

    function renderCardYearly() {
      const yearSet = new Set();
      for (const k of keys) {
        for (const y of Object.keys(item.models[k].yearly_returns || {})) yearSet.add(y);
      }
      const years = Array.from(yearSet).sort();
      if (!years.length) {
        yearlyWrap.innerHTML = `<p class="qb-hint" style="padding:10px;">暂无年度收益对照</p>`;
        return;
      }
      const thead = `<tr><th>策略模型</th>${years.map((y) => `<th class="num">${y}</th>`).join("")}</tr>`;
      const tbody = keys
        .map((k) => {
          const mm = modelMeta(k);
          const yrMap = item.models[k].yearly_returns || {};
          const otherKey = k === "benchmark" ? mk : "benchmark";
          const otherMap = item.models[otherKey].yearly_returns || {};
          const cells = years
            .map((y) => {
              const val = yrMap[y];
              if (val == null) return `<td class="num qb-muted-cell">—</td>`;
              const oVal = otherMap[y];
              const isBest = oVal == null || Number(val) >= Number(oVal) - 1e-9;
              return `<td class="num ${pnlClass(val)} ${isBest && k === mk ? "qb-best" : ""}">${fmtPct(val, 2)}${isBest && k === mk ? `<span class="qb-best-badge">★</span>` : ""}</td>`;
            })
            .join("");
          return `<tr class="${k === mk ? "qb-row-primary" : ""}"><td><strong>${esc(mm.alias)}${k === mk ? "（最佳）" : ""}</strong></td>${cells}</tr>`;
        })
        .join("");
      yearlyWrap.innerHTML = `<table class="qb-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table>`;
    }

    function renderCardTrades() {
      if (!mInfo.supports_episodes) {
        const meta = (item.meta && item.meta[mk]) || {};
        tradesWrap.innerHTML = `
          <div class="qb-b-meta-card">
            <strong>${esc(mInfo.alias)}（${esc(mInfo.short_name)}）为连续仓位再平衡策略</strong>：每周例行微调或偏离超 10% 时于次日开盘调仓。<br>
            • 调仓总次数：<strong>${meta.rebalance_count ?? "—"}</strong> 次 · 触发高估破 MA20 熔断：<strong>${meta.breaker_count ?? "—"}</strong> 次 ·
            当前仓位：<strong>${sig.cur_pos_pct.toFixed(0)}%</strong> · 平均仓位：<strong>${st.avg_pos_pct.toFixed(1)}%</strong> · 年化换手：<strong>${st.ann_turnover_pct.toFixed(1)}%</strong>
          </div>`;
        return;
      }

      const filtered = eps
        .map((e, origIdx) => ({ e, origIdx }))
        .filter(({ e }) => {
          if (cardState.tradeFilter === "win") return Number(e.return_pct) > 0;
          if (cardState.tradeFilter === "loss") return Number(e.return_pct) <= 0;
          if (cardState.tradeFilter === "stop") return String(e.exit_reason || "").includes("止损");
          return true;
        });

      if (!filtered.length) {
        tradesWrap.innerHTML = `<p class="qb-hint" style="padding:10px;">当前筛选条件下共有 0 笔交易记录（总计 ${eps.length} 笔）。</p>`;
        return;
      }

      const maxPreview = 8;
      const ordered = [...filtered].reverse(); // newest trades first for signal monitoring
      const shown = cardState.showAllTrades ? ordered : ordered.slice(0, maxPreview);
      const bestRet = Math.max(...filtered.map(({ e }) => Number(e.return_pct)));

      const rows = shown
        .map(({ e, origIdx }) => {
          const mids = [];
          if (Array.isArray(e.mid_actions)) {
            for (const act of e.mid_actions) {
              mids.push({ cls: act.kind === "trim" ? "is-trim" : "is-add", text: `${act.label} ${act.date} @ ${act.price}` });
            }
          } else {
            if (e.dip_add_date) mids.push({ cls: "is-add", text: `补仓 ${e.dip_add_date} @ ${e.dip_add_price}` });
            if (e.scale_up_date) mids.push({ cls: "is-add", text: `加仓 ${e.scale_up_date} @ ${e.scale_up_price}` });
            if (e.trim_date) mids.push({ cls: "is-trim", text: `减仓 ${e.trim_date} @ ${e.trim_price}` });
          }
          const midHtml = mids.length
            ? mids.map((m) => `<span class="qb-act-tag ${m.cls}">${esc(m.text)}</span>`).join("<br>")
            : `<span class="qb-no-mid">中途无调仓</span>`;
          const isBest = Number(e.return_pct) >= bestRet - 1e-9 && e.return_pct > 0;
          const isFocused = cardState.focusedEpIdx === origIdx;
          return `
            <tr class="qb-trade-row${isFocused ? " is-focused" : ""}" data-ep-idx="${origIdx}">
              <td class="num">${origIdx + 1}</td>
              <td>${esc(e.entry_date)}</td>
              <td class="num">${e.entry_price} (${e.entry_pos != null ? e.entry_pos.toFixed(0) : "—"}%)</td>
              <td>${esc(e.entry_reason)}</td>
              <td>${midHtml}</td>
              <td>${esc(e.exit_date)}</td>
              <td class="num">${e.exit_price}</td>
              <td>${esc(e.exit_reason)}</td>
              <td class="num">${e.holding_days}</td>
              <td class="num ${pnlClass(e.return_pct)} ${isBest ? "qb-best" : ""}">${fmtPct(e.return_pct, 2)}${isBest ? `<span class="qb-best-badge">★</span>` : ""}</td>
            </tr>`;
        })
        .join("");

      const toggleBtn =
        ordered.length > maxPreview
          ? `<button type="button" class="qs-more-btn" data-act="toggle-more">${
              cardState.showAllTrades ? `收起（仅显示最近 ${maxPreview} 笔）` : `展开全部 ${ordered.length} 笔交易（含历史早期交易）`
            }</button>`
          : "";

      tradesWrap.innerHTML = `
        <table class="qb-table">
          <thead>
            <tr>
              <th class="num">#</th>
              <th>建仓日期</th>
              <th class="num">建仓点位(仓位)</th>
              <th>建仓信号</th>
              <th>中途加/减仓</th>
              <th>平仓/当前日期</th>
              <th class="num">点位</th>
              <th>平仓/状态理由</th>
              <th class="num">持有日</th>
              <th class="num">净收益率</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
        ${toggleBtn}
      `;
    }

    // Card-scoped event delegation
    chartBox.addEventListener("click", (ev) => {
      const legendBtn = ev.target.closest("button[data-legend-key]");
      if (legendBtn) {
        const lk = legendBtn.dataset.legendKey;
        if (cardState.hiddenKeys[lk]) delete cardState.hiddenKeys[lk];
        else cardState.hiddenKeys[lk] = true;
        renderCardChart();
        return;
      }

      const actBtn = ev.target.closest("button[data-act]");
      if (actBtn) {
        const act = actBtn.dataset.act;
        if (act === "zoom-in") zoomChartAt(0.72, 0.5);
        else if (act === "zoom-out") zoomChartAt(1.4, 0.5);
        else if (act === "zoom-reset") {
          cardState.chartZoom = null;
          renderCardChart();
        } else if (act === "clear-focus") {
          cardState.focusedEpIdx = null;
          renderCardChart();
          renderCardTrades();
        } else if (act === "focus-prev" && cardState.focusedEpIdx > 0) {
          focusEpisode(cardState.focusedEpIdx - 1, { panIfZoomed: true });
        } else if (act === "focus-next" && cardState.focusedEpIdx != null && cardState.focusedEpIdx < eps.length - 1) {
          focusEpisode(cardState.focusedEpIdx + 1, { panIfZoomed: true });
        }
        return;
      }

      if (cardState.suppressClick) {
        cardState.suppressClick = false;
        return;
      }
      const svg = ev.target.closest("svg.qb-chart-svg");
      const ctx = cardState.viewCtx;
      if (!svg || !ctx || !ctx.showMarkerModel) return;
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return;
      const relX = ((ev.clientX - rect.left) / rect.width) * ctx.W;
      const ratio = Math.max(0, Math.min(1, (relX - ctx.ML) / ctx.PW));
      const clickTs = ctx.viewStart + ratio * ctx.viewSpan;

      let chosenEp = null;
      let bestDist = 18;
      for (const e of ctx.inViewEvents) {
        if (e.ep_idx == null) continue;
        const evTs = ctx.dateTs[e.x_idx];
        const evX = ctx.ML + ((evTs - ctx.viewStart) / ctx.viewSpan) * ctx.PW;
        const dist = Math.abs(evX - relX);
        if (dist < bestDist) {
          bestDist = dist;
          chosenEp = e.ep_idx;
        }
      }
      if (chosenEp == null) {
        const epRanges = new Map();
        for (const e of ctx.allEvents) {
          if (e.ep_idx == null) continue;
          const ts = ctx.dateTs[e.x_idx];
          let rng = epRanges.get(e.ep_idx);
          if (!rng) {
            rng = { startTs: ts, endTs: ts, hasClose: false };
            epRanges.set(e.ep_idx, rng);
          }
          if (ts < rng.startTs) rng.startTs = ts;
          if (ts > rng.endTs) rng.endTs = ts;
          if (e.kind === "exit" || e.kind === "stop") rng.hasClose = true;
        }
        for (const [epIdx, rng] of epRanges.entries()) {
          const endTs = rng.hasClose ? rng.endTs : ctx.tMaxAll;
          if (clickTs >= rng.startTs && clickTs <= endTs) {
            chosenEp = epIdx;
            break;
          }
        }
      }
      if (chosenEp != null && chosenEp !== cardState.focusedEpIdx) {
        focusEpisode(chosenEp, { panIfZoomed: false });
      }
    });

    chartBox.addEventListener("change", (ev) => {
      const chk = ev.target.closest("input[data-ev-kind]");
      if (!chk) return;
      cardState.flags[chk.dataset.evKind] = chk.checked;
      renderCardChart();
    });

    chartBox.addEventListener(
      "wheel",
      (ev) => {
        const svg = ev.target.closest("svg.qb-chart-svg");
        const ctx = cardState.viewCtx;
        if (!svg || !ctx) return;
        ev.preventDefault();
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const relX = ((ev.clientX - rect.left) / rect.width) * ctx.W;
        const anchorRatio = Math.max(0, Math.min(1, (relX - ctx.ML) / ctx.PW));
        zoomChartAt(ev.deltaY < 0 ? 0.8 : 1.25, anchorRatio);
      },
      { passive: false }
    );

    chartBox.addEventListener("dblclick", (ev) => {
      if (!ev.target.closest("svg.qb-chart-svg") || !cardState.chartZoom) return;
      cardState.chartZoom = null;
      renderCardChart();
    });

    chartBox.addEventListener("mousedown", (ev) => {
      const svg = ev.target.closest("svg.qb-chart-svg");
      const ctx = cardState.viewCtx;
      if (ev.button !== 0 || !svg || !ctx || !cardState.chartZoom) return;
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return;
      ev.preventDefault();
      cardState.chartDrag = {
        startClientX: ev.clientX,
        moved: false,
        plotWidthPx: (rect.width * ctx.PW) / ctx.W,
        startViewStart: ctx.viewStart,
        viewSpan: ctx.viewSpan,
        tMinAll: ctx.tMinAll,
        tMaxAll: ctx.tMaxAll,
      };
      svg.classList.add("is-dragging");
    });

    const onWinMove = (ev) => {
      const drag = cardState.chartDrag;
      if (!drag || !drag.plotWidthPx) return;
      if (!document.body.contains(cardEl)) {
        window.removeEventListener("mousemove", onWinMove);
        window.removeEventListener("mouseup", onWinUp);
        return;
      }
      const dxPx = ev.clientX - drag.startClientX;
      if (!drag.moved && Math.abs(dxPx) >= 5) drag.moved = true;
      if (!drag.moved) return;
      const dt = -(dxPx / drag.plotWidthPx) * drag.viewSpan;
      let nextStart = drag.startViewStart + dt;
      let nextEnd = nextStart + drag.viewSpan;
      if (nextStart < drag.tMinAll) {
        nextStart = drag.tMinAll;
        nextEnd = Math.min(drag.tMaxAll, nextStart + drag.viewSpan);
      }
      if (nextEnd > drag.tMaxAll) {
        nextEnd = drag.tMaxAll;
        nextStart = Math.max(drag.tMinAll, nextEnd - drag.viewSpan);
      }
      cardState.chartZoom = { startTs: nextStart, endTs: nextEnd };
      renderCardChart();
    };

    const onWinUp = () => {
      const drag = cardState.chartDrag;
      if (!drag) return;
      cardState.chartDrag = null;
      if (drag.moved) {
        cardState.suppressClick = true;
        setTimeout(() => {
          cardState.suppressClick = false;
        }, 0);
      }
      const svg = chartBox.querySelector("svg.qb-chart-svg");
      if (svg) svg.classList.remove("is-dragging");
    };

    window.addEventListener("mousemove", onWinMove);
    window.addEventListener("mouseup", onWinUp);

    chartBox.addEventListener("mousemove", (ev) => {
      if (cardState.chartDrag) return;
      const zone = ev.target.closest(".qs-hover-zone");
      const svg = chartBox.querySelector("svg.qb-chart-svg");
      const cross = chartBox.querySelector(".qs-crosshair");
      const tip = chartBox.querySelector(".qb-chart-tooltip");
      const ctx = cardState.viewCtx;
      if (!zone || !svg || !cross || !tip || !ctx) return;

      const rect = svg.getBoundingClientRect();
      const relX = ((ev.clientX - rect.left) / rect.width) * ctx.W;
      const ratio = Math.max(0, Math.min(1, (relX - ctx.ML) / ctx.PW));
      const targetTs = ctx.viewStart + ratio * ctx.viewSpan;
      let idx = ctx.visStartIdx;
      let bestDist = Infinity;
      for (let j = ctx.visStartIdx; j <= ctx.visEndIdx; j++) {
        const d = Math.abs(ctx.dateTs[j] - targetTs);
        if (d < bestDist) {
          bestDist = d;
          idx = j;
        }
      }
      const cx = (ctx.ML + ((ctx.dateTs[idx] - ctx.viewStart) / ctx.viewSpan) * ctx.PW).toFixed(1);
      cross.setAttribute("x1", cx);
      cross.setAttribute("x2", cx);
      cross.setAttribute("visibility", "visible");

      const chart = item.chart;
      const lines = ctx.visibleKeys.length
        ? ctx.visibleKeys.map((k) => {
            const nav = (chart.navs[k] || [])[idx];
            const ret = nav != null ? (nav - 1) * 100 : null;
            return `<div><span style="color:#cbd5e1;">${esc(modelMeta(k).alias)}：</span><strong>${nav != null ? nav.toFixed(3) : "—"}</strong> (${fmtPct(ret, 1)})</div>`;
          })
        : [`<div style="color:#94a3b8;">当前已隐藏全部曲线，点击图例恢复</div>`];
      const curTs = ctx.dateTs[idx];
      const tolMs = Math.max(2 * 86400000, ctx.viewSpan * 0.012);
      const nearEvents = ctx.inViewEvents
        .filter((e) => Math.abs(ctx.dateTs[e.x_idx] - curTs) <= tolMs)
        .sort((a, b) => Math.abs(ctx.dateTs[a.x_idx] - curTs) - Math.abs(ctx.dateTs[b.x_idx] - curTs))
        .slice(0, 3);
      const evHtml = nearEvents.length
        ? `<div style="margin-top:5px;padding-top:5px;border-top:1px solid rgba(148,163,184,0.35);font-size:11.5px;line-height:1.45;">${nearEvents
            .map((e) => {
              const em = EV_META[e.kind] || EV_META.entry;
              const pxStr = e.price != null ? ` @ ${e.price}` : "";
              const epTag = e.ep_idx != null ? `#${e.ep_idx + 1} ` : "";
              const ruleStr = e.rule ? `<div style="color:#e2e8f0;margin-top:2px;">规则：${esc(e.rule)}</div>` : "";
              const metStr = e.metrics ? `<div style="color:#94a3b8;font-size:11px;">实测：${esc(e.metrics)}</div>` : "";
              return `<div style="margin-bottom:4px;"><span style="color:${em.color};font-weight:700;">● ${esc(epTag + e.label)}</span> ${esc(e.date)}${pxStr}${e.reason ? ` · <span style="color:#cbd5e1;">${esc(e.reason)}</span>` : ""}${ruleStr}${metStr}</div>`;
            })
            .join("")}</div>`
        : "";
      const posVal = (chart.primary_pos || [])[idx];
      tip.innerHTML = `<div style="font-weight:700;margin-bottom:3px;">${chart.dates[idx]} · 策略仓位 ${posVal != null ? posVal.toFixed(0) : 0}%</div>${lines.join("")}${evHtml}`;
      tip.hidden = false;
    });

    chartBox.addEventListener("mouseleave", () => {
      const cross = chartBox.querySelector(".qs-crosshair");
      const tip = chartBox.querySelector(".qb-chart-tooltip");
      if (cross) cross.setAttribute("visibility", "hidden");
      if (tip) tip.hidden = true;
    });

    filterTabs.addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-filter]");
      if (!btn) return;
      cardState.tradeFilter = btn.dataset.filter;
      Array.from(filterTabs.children).forEach((el) => el.setAttribute("aria-pressed", String(el.dataset.filter === cardState.tradeFilter)));
      renderCardTrades();
    });

    tradesWrap.addEventListener("click", (ev) => {
      const moreBtn = ev.target.closest("button[data-act='toggle-more']");
      if (moreBtn) {
        cardState.showAllTrades = !cardState.showAllTrades;
        renderCardTrades();
        return;
      }
      const row = ev.target.closest("tr.qb-trade-row[data-ep-idx]");
      if (!row) return;
      const epIdx = Number(row.dataset.epIdx);
      if (!Number.isInteger(epIdx)) return;
      if (cardState.focusedEpIdx === epIdx) {
        cardState.focusedEpIdx = null;
        renderCardChart();
        renderCardTrades();
      } else {
        focusEpisode(epIdx, { panIfZoomed: true });
        chartBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    });

    renderCardChart();
    renderCardYearly();
    renderCardTrades();
  }

  function renderAll() {
    if (!state.data) return;
    renderKpis(state.data);
    renderModelAllocation(state.data);
    const filtered = getFilteredItems();
    renderSummaryTable(filtered, state.data);

    const feed = $("qs-cards-feed");
    feed.innerHTML = "";
    if (!filtered.length) {
      feed.innerHTML = `<div class="qb-card qs-loading-box">当前筛选条件下暂无指数卡片，可切换到「全部 39 只(含空仓)」或扩大回看窗口查看。</div>`;
      return;
    }
    filtered.forEach((it, idx) => {
      const cardEl = document.createElement("article");
      feed.appendChild(cardEl);
      mountSignalCard(cardEl, it, idx);
    });
  }

  async function loadSignals({ forceRefresh = false } = {}) {
    const btn = $("qs-refresh-btn");
    const errEl = $("qs-error-banner");
    errEl.hidden = true;
    btn.disabled = true;
    btn.classList.add("is-loading");
    $("qs-refresh-label").textContent = forceRefresh ? "强制刷新中…" : "扫描计算中…";
    $("qs-run-meta").textContent = "正在巡检 39 只指数…";

    try {
      const url = `/api/quant-signals/overview?lookback_days=${encodeURIComponent(state.lookbackDays)}${forceRefresh ? "&refresh=1" : ""}`;
      const resp = await fetch(url);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      state.data = data;
      $("qs-loading-box").hidden = true;
      $("qs-content").hidden = false;
      renderAll();
      $("qs-run-meta").textContent = `完成于 ${data.generated_at.slice(11)} · 耗时 ${data.elapsed_ms} ms`;
    } catch (err) {
      $("qs-loading-box").hidden = true;
      errEl.textContent = `近期信号加载失败：${err.message}`;
      errEl.hidden = false;
      $("qs-run-meta").textContent = "加载失败";
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-loading");
      $("qs-refresh-label").textContent = "立即刷新信号";
    }
  }

  function bindEvents() {
    $("qs-refresh-btn").addEventListener("click", () => loadSignals({ forceRefresh: true }));

    $("qs-lookback-tabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-lb]");
      if (!btn) return;
      state.lookbackDays = Number(btn.dataset.lb);
      Array.from($("qs-lookback-tabs").children).forEach((el) =>
        el.setAttribute("aria-pressed", String(Number(el.dataset.lb) === state.lookbackDays))
      );
      loadSignals({ forceRefresh: false });
    });

    $("qs-status-tabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-status]");
      if (!btn) return;
      state.statusFilter = btn.dataset.status;
      Array.from($("qs-status-tabs").children).forEach((el) =>
        el.setAttribute("aria-pressed", String(el.dataset.status === state.statusFilter))
      );
      renderAll();
    });

    $("qs-model-tabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-mk]");
      if (!btn) return;
      state.modelFilter = btn.dataset.mk;
      Array.from($("qs-model-tabs").children).forEach((el) =>
        el.setAttribute("aria-pressed", String(el.dataset.mk === state.modelFilter))
      );
      renderAll();
    });

    $("qs-search").addEventListener("input", (ev) => {
      state.search = ev.target.value;
      renderAll();
    });

    $("qs-summary-table-wrap").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-jump-slug]");
      if (!btn) return;
      const card = $(`qs-card-${btn.dataset.jumpSlug}`);
      if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    $("qs-kpi-grid").addEventListener("click", (ev) => {
      if (!ev.target.closest("#qs-kpi-alloc")) return;
      state.allocExpanded = true;
      renderModelAllocation(state.data);
      $("sec-qs-alloc").scrollIntoView({ behavior: "smooth", block: "start" });
    });

    $("qs-alloc-toggle").addEventListener("click", () => {
      state.allocExpanded = !state.allocExpanded;
      if (state.data) renderModelAllocation(state.data);
    });

    $("qs-alloc-grid").addEventListener("click", (ev) => {
      const fBtn = ev.target.closest("button[data-alloc-filter-model]");
      if (fBtn) {
        state.modelFilter = fBtn.dataset.allocFilterModel;
        state.statusFilter = "all";
        Array.from($("qs-model-tabs").children).forEach((el) =>
          el.setAttribute("aria-pressed", String(el.dataset.mk === state.modelFilter))
        );
        Array.from($("qs-status-tabs").children).forEach((el) =>
          el.setAttribute("aria-pressed", String(el.dataset.status === state.statusFilter))
        );
        renderAll();
        $("sec-qs-overview").scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }

      const chip = ev.target.closest("button[data-alloc-slug]");
      if (!chip || !state.data) return;
      const slug = chip.dataset.allocSlug;
      const visible = getFilteredItems();
      if (!visible.some((it) => it.slug === slug)) {
        state.statusFilter = "all";
        state.modelFilter = "all";
        state.search = "";
        $("qs-search").value = "";
        Array.from($("qs-status-tabs").children).forEach((el) =>
          el.setAttribute("aria-pressed", String(el.dataset.status === "all"))
        );
        Array.from($("qs-model-tabs").children).forEach((el) =>
          el.setAttribute("aria-pressed", String(el.dataset.mk === "all"))
        );
        renderAll();
      }
      const card = $(`qs-card-${slug}`);
      if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }

  bindEvents();
  loadSignals({ forceRefresh: false });
})();
