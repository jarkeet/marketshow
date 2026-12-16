"use strict";

(function () {
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  const fmtNum = (v, d = 2, suffix = "") =>
    v == null || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d) + suffix;

  const fmtPct = (v, d = 2) => {
    if (v == null || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    return (n > 0 ? "+" : "") + n.toFixed(d) + "%";
  };

  const pnlClass = (v) => {
    if (v == null || Number.isNaN(Number(v)) || Number(v) === 0) return "";
    return Number(v) > 0 ? "qb-pos" : "qb-neg";
  };

  const passClass = (txt) => {
    if (!txt) return "";
    if (txt.startsWith("4/4") || txt.startsWith("3/4")) return "is-high";
    if (txt.startsWith("2/4")) return "is-mid";
    return "is-low";
  };

  const MODEL_COLORS = {
    benchmark: "#64748b",
    model_a: "#1d4ed8",
    model_b: "#0f766e",
    model_c: "#c2410c",
    model_d: "#6d28d9",
  };

  const state = {
    catalog: null,
    primaryModel: "model_d",
    compareModels: ["model_a", "model_b"],
    selectedSlugs: ["zzbank", "zzcoal", "zzbroker", "zzhl"],
    paramsOverrides: { model_a: {}, model_b: {}, model_c: {}, model_d: {} },
    searchQuery: "",
    result: null,
    drawerModel: null,
    activeDrillSlug: null,
    activeTradeModel: null,
    chartMarkerModel: null,
    chartFlags: { entry: true, add: true, trim: true, exit: true, stop: true },
    focusedEpIdx: null,
    chartZoom: null,
    chartDrag: null,
    chartHiddenKeys: {},
    tradeFilter: "all",
    sensSlugs: null,
    matrixCat: "all",
    matrixSort: { col: "primary", dir: "desc" },
  };
  let chartViewCtx = null;
  let suppressChartClick = false;

  const $ = (id) => document.getElementById(id);

  function modelByKey(key) {
    if (key === "benchmark") {
      return { key: "benchmark", alias: "买入持有", short_name: "买入持有（基准）", accent_color: MODEL_COLORS.benchmark };
    }
    return state.catalog.models.find((m) => m.key === key);
  }

  function formatParamValue(item, rawVal) {
    if (item.type === "bool") return rawVal ? "是" : "否";
    const scaled = Number((Number(rawVal) * item.display_scale).toFixed(4));
    return `${scaled}${item.unit || ""}`;
  }

  function customCount(modelKey) {
    const model = modelByKey(modelKey);
    const ov = state.paramsOverrides[modelKey] || {};
    let cnt = 0;
    for (const item of model.params_schema) {
      if (!(item.key in ov)) continue;
      if (item.type === "bool") {
        if (Boolean(ov[item.key]) !== Boolean(item.default)) cnt++;
      } else if (Math.abs(Number(ov[item.key]) - Number(item.default)) > 1e-9) {
        cnt++;
      }
    }
    return cnt;
  }

  function updateCalibSummary() {
    const bps = Number($("qb-cost-bps").value || 2.5);
    const cash = Number($("qb-cash-pct").value || 0);
    const oos = $("qb-oos-start").value || "2021-01-01";
    const bhTxt = $("qb-include-benchmark").checked ? " · 含基准对照" : " · 不含基准";
    $("qb-calib-summary").textContent = `单边成本 ${bps} bps · 现金利率 ${cash}% · 样本外 ${oos} 起${bhTxt}`;
  }

  function renderModelCards() {
    const grid = $("qb-model-grid");
    const cards = state.catalog.models.map((m) => {
      const isPrimary = state.primaryModel === m.key;
      const isCompare = state.compareModels.includes(m.key);
      const diffN = customCount(m.key);
      const roleText = isPrimary ? "主回测模型" : isCompare ? "对比模型" : "未启用";
      const roleCls = isPrimary ? "is-primary" : isCompare ? "is-compare" : "";
      const cardCls = isPrimary ? "is-primary" : isCompare ? "is-compare" : "";

      return `
        <div class="qb-model-card ${cardCls}" style="--model-accent:${m.accent_color}">
          <div>
            <div class="qb-mc-top">
              <span class="qb-mc-alias"><i class="qb-dot"></i>${esc(m.alias)}</span>
              <div class="qb-mc-badges">
                ${diffN > 0 ? `<span class="qb-custom-tag">已调 ${diffN} 项</span>` : ""}
                <span class="qb-role-tag ${roleCls}">${roleText}</span>
              </div>
            </div>
            <div class="qb-mc-title">${esc(m.short_name)}</div>
            <p class="qb-mc-tagline">${esc(m.tagline)}</p>
          </div>
          <div class="qb-mc-actions">
            <button type="button" class="qb-mc-btn ${isPrimary ? "is-active" : ""}" data-act="primary" data-model="${m.key}">
              ${isPrimary ? "✓ 主模型" : "设为主模型"}
            </button>
            <button type="button" class="qb-mc-btn ${isCompare ? "is-cmp-active" : ""}" data-act="compare" data-model="${m.key}" ${isPrimary ? "disabled title='主模型已默认运行'" : ""}>
              ${isCompare ? "✓ 已对比" : "+ 对比"}
            </button>
            <button type="button" class="qb-mc-btn" data-act="params" data-model="${m.key}">参数配置</button>
            <button type="button" class="qb-mc-btn" data-act="detail" data-model="${m.key}">模型详细介绍</button>
          </div>
        </div>
      `;
    });
    grid.innerHTML = cards.join("");

    const active = [state.primaryModel, ...state.compareModels].map((k) => modelByKey(k).alias);
    $("qb-model-selection-badge").textContent = `主：${active[0]}${active.length > 1 ? ` · 对比：${active.slice(1).join(" / ")}` : ""}`;
  }

  function renderIndexSelector() {
    const q = state.searchQuery.trim().toLowerCase();
    const selSet = new Set(state.selectedSlugs);

    $("qb-preset-bar").innerHTML = state.catalog.presets
      .map((p) => {
        const active = p.slugs.length === state.selectedSlugs.length && p.slugs.every((s) => selSet.has(s));
        return `<button type="button" class="qb-preset-btn ${active ? "is-active" : ""}" data-preset="${p.id}">${esc(p.label)}</button>`;
      })
      .join("");

    const groupHtml = state.catalog.groups
      .map((grp) => {
        const matched = grp.specs.filter(
          (sp) => !q || sp.name.toLowerCase().includes(q) || sp.code.toLowerCase().includes(q) || sp.slug.toLowerCase().includes(q)
        );
        if (!matched.length) return "";
        const grpSlugs = matched.map((s) => s.slug);
        const allIn = grpSlugs.every((s) => selSet.has(s));
        const inCount = grpSlugs.filter((s) => selSet.has(s)).length;

        const chips = matched
          .map((sp) => {
            const on = selSet.has(sp.slug);
            return `
              <button type="button" class="qb-index-chip ${on ? "is-selected" : ""}" data-slug="${sp.slug}" aria-pressed="${on}">
                <span>${esc(sp.name)}</span>
                <span class="qb-chip-code">${esc(sp.code)}</span>
                <span class="qb-chip-metric">${esc(sp.metric.toUpperCase())}</span>
              </button>
            `;
          })
          .join("");

        return `
          <div class="qb-group-box">
            <div class="qb-group-head">
              <span>${esc(grp.category)}（${inCount}/${matched.length}）</span>
              <button type="button" class="qb-group-toggle" data-group-toggle="${grp.id}">
                ${allIn ? "取消本组" : "全选本组"}
              </button>
            </div>
            <div class="qb-chip-wrap">${chips}</div>
          </div>
        `;
      })
      .filter(Boolean)
      .join("");

    $("qb-group-list").innerHTML = groupHtml || `<p class="qb-hint" style="padding:12px;">没有匹配“${esc(state.searchQuery)}”的指数</p>`;
    $("qb-index-count-badge").textContent = `已选 ${state.selectedSlugs.length} / ${state.catalog.total_indices} 只`;
  }

  /* ---- Parameter Drawer ---- */
  function openParamDrawer(modelKey) {
    const model = modelByKey(modelKey);
    state.drawerModel = modelKey;
    $("qb-drawer-tag").textContent = `${model.alias} · 参数配置`;
    $("qb-drawer-title").textContent = model.short_name;
    $("qb-drawer-desc").textContent = model.overview;
    $("qb-drawer-err").hidden = true;

    const overrides = state.paramsOverrides[modelKey] || {};
    const rows = model.params_schema
      .map((item) => {
        const curRaw = item.key in overrides ? overrides[item.key] : item.default;
        if (item.type === "bool") {
          const checked = Boolean(curRaw);
          return `
            <div class="qb-param-row">
              <div class="qb-param-row-top">
                <label class="qb-param-label" for="qb-p-${item.key}">${esc(item.label)}</label>
                <input type="checkbox" id="qb-p-${item.key}" data-param-key="${item.key}" ${checked ? "checked" : ""}>
              </div>
              <p class="qb-param-desc">${esc(item.description)}</p>
              <div class="qb-param-range">默认：${item.default ? "开启" : "关闭"}</div>
            </div>
          `;
        }
        const disp = Number((Number(curRaw) * item.display_scale).toFixed(4));
        const defDisp = Number((Number(item.default) * item.display_scale).toFixed(4));
        return `
          <div class="qb-param-row">
            <div class="qb-param-row-top">
              <label class="qb-param-label" for="qb-p-${item.key}">${esc(item.label)}</label>
              <span class="qb-param-input-wrap">
                <input type="number" class="qb-param-input" id="qb-p-${item.key}" data-param-key="${item.key}"
                  value="${disp}" min="${item.min}" max="${item.max}" step="${item.step}">
                <span class="qb-param-unit">${esc(item.unit)}</span>
              </span>
            </div>
            <p class="qb-param-desc">${esc(item.description)}</p>
            <div class="qb-param-range">允许范围：${item.min}${esc(item.unit)} ~ ${item.max}${esc(item.unit)} · 默认：${defDisp}${esc(item.unit)}</div>
          </div>
        `;
      })
      .join("");
    $("qb-drawer-body").innerHTML = rows;
    $("qb-backdrop").hidden = false;
    $("qb-param-drawer").hidden = false;
  }

  function readDrawerOverrides() {
    const model = modelByKey(state.drawerModel);
    const next = {};
    for (const item of model.params_schema) {
      const el = $(`qb-p-${item.key}`);
      if (!el) continue;
      if (item.type === "bool") {
        next[item.key] = Boolean(el.checked);
        continue;
      }
      const disp = Number(el.value);
      if (Number.isNaN(disp)) {
        throw new Error(`「${item.label}」必须为有效数字`);
      }
      if (disp < item.min - 1e-6 || disp > item.max + 1e-6) {
        throw new Error(`「${item.label}」须在 ${item.min}${item.unit} ~ ${item.max}${item.unit} 之间`);
      }
      const raw = disp / item.display_scale;
      next[item.key] = item.type === "int" ? Math.round(raw) : Number(raw.toFixed(6));
    }
    if (state.drawerModel === "model_a") {
      if (next.warn_pct >= next.extreme_pct) throw new Error("高估减仓分位须小于极高估收紧分位");
      if (next.ma_fast >= next.ma_mid) throw new Error("转折趋势均线须小于加满仓中期均线");
    } else if (state.drawerModel === "model_b") {
      if (next.val_low >= next.val_high) throw new Error("估值满配下界须小于估值归零上界");
    } else if (state.drawerModel === "model_c") {
      if (!(next.ma_short < next.ma_mid && next.ma_mid < next.ma_trend)) throw new Error("均线周期须满足 快线 < 中线 < 季线");
    } else if (state.drawerModel === "model_d") {
      if (next.z_entry >= next.z_exit) throw new Error("超跌低吸阈值 (Z≤) 须小于超涨止盈阈值 (Z≥)");
    }
    return next;
  }

  /* ---- Math Typesetting Engine & Model Detail Modal ---- */
  const TEX_SYM = {
    le: "≤",
    ge: "≥",
    times: "×",
    cdot: "·",
    land: "∧",
    lor: "∨",
    neg: "¬",
    exists: "∃",
    in: "∈",
    iff: "⟺",
    Rightarrow: "⇒",
    implies: "⟹",
    to: "→",
    leftarrow: "←",
    uparrow: "↑",
    downarrow: "↓",
    Delta: "Δ",
    sigma: "σ",
    tau: "τ",
    quad: "\u00a0\u00a0",
    qquad: "\u00a0\u00a0\u00a0\u00a0",
  };
  const TEX_OP = { min: "min", max: "max", sum: "∑", clip: "clip" };

  function splitTopLevel(str, delim) {
    const out = [];
    let depth = 0;
    let start = 0;
    for (let i = 0; i < str.length; i++) {
      const ch = str[i];
      if (ch === "\\" && i + 1 < str.length && (str[i + 1] === "{" || str[i + 1] === "}")) {
        i++;
        continue;
      }
      if (ch === "{") depth++;
      else if (ch === "}" && depth > 0) depth--;
      else if (depth === 0 && str.startsWith(delim, i)) {
        out.push(str.slice(start, i));
        i += delim.length - 1;
        start = i + 1;
      }
    }
    out.push(str.slice(start));
    return out;
  }

  function readTexGroup(str, pos) {
    while (pos < str.length && str[pos] === " ") pos++;
    if (pos >= str.length) return ["", pos];
    if (str[pos] !== "{") {
      return [str[pos], pos + 1];
    }
    let depth = 0;
    const start = pos + 1;
    for (let i = pos; i < str.length; i++) {
      if (str[i] === "\\" && i + 1 < str.length && (str[i + 1] === "{" || str[i + 1] === "}")) {
        i++;
        continue;
      }
      if (str[i] === "{") depth++;
      else if (str[i] === "}") {
        depth--;
        if (depth === 0) return [str.slice(start, i), i + 1];
      }
    }
    return [str.slice(start), str.length];
  }

  function renderTexExpr(expr) {
    let html = "";
    let i = 0;
    while (i < expr.length) {
      const ch = expr[i];
      if (ch === "\\") {
        if (i + 1 >= expr.length) break;
        const next = expr[i + 1];
        if (!/[a-zA-Z]/.test(next)) {
          if (next === "!") { /* zero thin negative space */ }
          else if (next === ",") html += `<span class="qb-sp-thin"></span>`;
          else if (next === ";" || next === " ") html += `<span class="qb-sp-med"></span>`;
          else if (next === "%") html += "%";
          else if (next === "|") html += "‖";
          else html += esc(next);
          i += 2;
          continue;
        }
        let j = i + 1;
        while (j < expr.length && /[a-zA-Z]/.test(expr[j])) j++;
        const cmd = expr.slice(i + 1, j);
        i = j;

        if (cmd === "frac") {
          const [num, p1] = readTexGroup(expr, i);
          const [den, p2] = readTexGroup(expr, p1);
          i = p2;
          html += `<span class="qb-frac"><span class="qb-frac-num">${renderTexExpr(num)}</span><span class="qb-frac-den">${renderTexExpr(den)}</span></span>`;
        } else if (cmd === "cases") {
          const [body, p1] = readTexGroup(expr, i);
          i = p1;
          const rows = splitTopLevel(body, "\\\\")
            .map((r) => r.trim())
            .filter(Boolean)
            .map((r) => {
              const parts = splitTopLevel(r, "&");
              const lhs = renderTexExpr((parts[0] || "").trim());
              const rhs = parts.length > 1 ? renderTexExpr(parts.slice(1).join(" & ").trim()) : "";
              return `<span class="qb-case-row"><span class="qb-case-expr">${lhs}</span>${rhs ? `<span class="qb-case-cond">${rhs}</span>` : ""}</span>`;
            })
            .join("");
          html += `<span class="qb-cases"><span class="qb-cases-brace" aria-hidden="true">{</span><span class="qb-cases-grid">${rows}</span></span>`;
        } else if (cmd === "sqrt") {
          const [arg, p1] = readTexGroup(expr, i);
          i = p1;
          html += `<span class="qb-sqrt"><span class="qb-sqrt-rad">√</span><span class="qb-sqrt-body">${renderTexExpr(arg)}</span></span>`;
        } else if (cmd === "underbrace") {
          const [arg, p1] = readTexGroup(expr, i);
          let p2 = p1;
          let lbl = "";
          while (p2 < expr.length && expr[p2] === " ") p2++;
          if (expr[p2] === "_") {
            const [lblRaw, p3] = readTexGroup(expr, p2 + 1);
            lbl = lblRaw;
            p2 = p3;
          }
          i = p2;
          html += `<span class="qb-underbrace"><span class="qb-ub-expr">${renderTexExpr(arg)}</span><span class="qb-ub-brace" aria-hidden="true"></span>${lbl ? `<span class="qb-ub-lbl">${renderTexExpr(lbl)}</span>` : ""}</span>`;
        } else if (cmd === "text") {
          const [txt, p1] = readTexGroup(expr, i);
          i = p1;
          html += `<span class="qb-math-text">${esc(txt)}</span>`;
        } else if (cmd === "mathbb") {
          const [txt, p1] = readTexGroup(expr, i);
          i = p1;
          html += `<span class="qb-mathbb">${esc(txt)}</span>`;
        } else if (cmd === "left" || cmd === "right") {
          while (i < expr.length && expr[i] === " ") i++;
          if (i < expr.length) {
            const d = expr[i++];
            if (d !== ".") html += `<span class="qb-delim">${esc(d)}</span>`;
          }
        } else if (cmd in TEX_OP) {
          html += `<span class="qb-math-op">${TEX_OP[cmd]}</span>`;
        } else if (cmd in TEX_SYM) {
          html += `<span class="qb-math-sym">${TEX_SYM[cmd]}</span>`;
        } else {
          html += esc(cmd);
        }
      } else if (ch === "_" || ch === "^") {
        const tag = ch === "_" ? "sub" : "sup";
        const [sub, nextPos] = readTexGroup(expr, i + 1);
        i = nextPos;
        html += `<${tag} class="qb-math-${tag}">${renderTexExpr(sub)}</${tag}>`;
      } else if (ch === "{") {
        const [grp, nextPos] = readTexGroup(expr, i);
        i = nextPos;
        html += renderTexExpr(grp);
      } else if (ch === "~") {
        html += "\u00a0";
        i++;
      } else {
        html += esc(ch);
        i++;
      }
    }
    return html;
  }

  function renderTexMath(tex) {
    const lines = splitTopLevel(String(tex || "").trim(), "\\\\")
      .map((s) => s.trim())
      .filter(Boolean);
    return `<div class="qb-math-block">${lines.map((line) => `<div class="qb-math-line">${renderTexExpr(line)}</div>`).join("")}</div>`;
  }

  function openDetailModal(modelKey) {
    const m = modelByKey(modelKey);
    $("qb-modal-tag").textContent = `${m.alias} · 策略全解与数学模型说明`;
    $("qb-modal-title").textContent = m.full_name;
    const overrides = state.paramsOverrides[modelKey] || {};
    const phil = m.design_philosophy || {};
    const scen = m.scenarios || {};
    const stages = m.lifecycle_stages || [];

    const navHtml = [
      `<a href="#qbm-philosophy">设计理念</a>`,
      `<a href="#qbm-scenarios">适用场景</a>`,
      ...stages.map((st) => `<a href="#qbm-stage-${esc(st.key)}">${esc(st.badge)}</a>`),
      `<a href="#qbm-params">参数清单</a>`,
    ].join("");

    const philosophyHtml = phil.core_thesis
      ? `
        <div class="qb-philosophy-grid">
          <div class="qb-phil-card is-core">
            <span class="qb-phil-label">核心思路</span>
            <p>${esc(phil.core_thesis)}</p>
          </div>
          <div class="qb-phil-card">
            <span class="qb-phil-label">Alpha 与风控来源</span>
            <p>${esc(phil.alpha_source)}</p>
          </div>
        </div>
        ${
          phil.pain_points_solved && phil.pain_points_solved.length
            ? `<div class="qb-pain-box"><strong>主要解决的痛点：</strong><ul>${phil.pain_points_solved.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`
            : ""
        }`
      : `<p style="font-size:13.5px;line-height:1.65;color:#1e293b;">${esc(m.overview)}</p>`;

    const stagesHtml = stages
      .map((st) => {
        const formulasHtml = (st.formulas || [])
          .map(
            (f) => `
            <div class="qb-formula-box">
              <div class="qb-formula-label">${esc(f.label)}</div>
              <div class="qb-formula-scroll">${renderTexMath(f.tex)}</div>
            </div>`
          )
          .join("");
        const rulesHtml = (st.rules || []).length
          ? `<ul class="qb-stage-rules">${st.rules.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>`
          : "";
        return `
          <div class="qb-stage-card" id="qbm-stage-${esc(st.key)}">
            <div class="qb-stage-head">
              <span class="qb-stage-badge qb-stage-${esc(st.key)}">${esc(st.badge)}</span>
              <h4>${esc(st.title)}</h4>
            </div>
            <p class="qb-stage-summary">${esc(st.summary)}</p>
            ${formulasHtml}
            ${rulesHtml}
            ${st.rationale ? `<div class="qb-stage-rationale"><strong>设计意图：</strong>${esc(st.rationale)}</div>` : ""}
          </div>`;
      })
      .join("");

    const paramRows = m.params_schema
      .map((p) => {
        const cur = p.key in overrides ? overrides[p.key] : p.default;
        const isMod = p.type === "bool" ? Boolean(cur) !== Boolean(p.default) : Math.abs(Number(cur) - Number(p.default)) > 1e-9;
        return `
          <tr>
            <td><strong>${esc(p.label)}</strong><br><span class="qb-muted-cell" style="font-size:11px;"><code>${esc(p.key)}</code></span></td>
            <td class="num">${esc(formatParamValue(p, p.default))}</td>
            <td class="num ${isMod ? "qb-best" : ""}">${esc(formatParamValue(p, cur))}</td>
            <td style="white-space:normal;">${esc(p.description)}</td>
          </tr>`;
      })
      .join("");

    $("qb-modal-body").innerHTML = `
      <div class="qb-modal-nav">${navHtml}</div>
      <div class="qb-modal-section" id="qbm-philosophy">
        <h3>一、设计理念与策略定位</h3>
        <p class="qb-modal-overview">${esc(m.overview)}</p>
        ${philosophyHtml}
      </div>
      <div class="qb-modal-section" id="qbm-scenarios">
        <h3>二、适用场景与市场边界</h3>
        ${
          scen.best_regime
            ? `<div class="qb-regime-bar">
                <div><strong>最契合市场状态：</strong>${esc(scen.best_regime)}</div>
                <div><strong>相对弱势状态：</strong>${esc(scen.weak_regime)}</div>
              </div>`
            : ""
        }
        <div class="qb-suit-grid">
          <div class="qb-suit-box is-good">
            <strong>✅ 适用标的与环境</strong>
            <ul>${m.suitable_for.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
          </div>
          <div class="qb-suit-box is-bad">
            <strong>⚠️ 不适用 / 慎用场景</strong>
            <ul>${m.not_suitable_for.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
          </div>
        </div>
      </div>
      <div class="qb-modal-section">
        <h3>三、完整量化逻辑与数学公式（建仓 · 加减仓 · 止盈 · 止损）</h3>
        <p class="qb-hint" style="margin-bottom:10px;">口径说明：第 t 日收盘后依据严格历史数据判定，所有买卖指令均于第 t+1 日开盘价成交。</p>
        ${stagesHtml}
      </div>
      <div class="qb-modal-section" id="qbm-params">
        <h3>四、参数清单与当前配置</h3>
        <div class="qb-table-wrap">
          <table class="qb-table">
            <thead><tr><th>参数</th><th class="num">默认定稿值</th><th class="num">当前设置</th><th>作用说明</th></tr></thead>
            <tbody>${paramRows}</tbody>
          </table>
        </div>
      </div>
    `;
    $("qb-backdrop").hidden = false;
    $("qb-detail-modal").hidden = false;
    $("qb-modal-body").scrollTop = 0;
  }

  function closeOverlays() {
    $("qb-backdrop").hidden = true;
    $("qb-param-drawer").hidden = true;
    $("qb-detail-modal").hidden = true;
  }

  /* ---- Backtest Execution ---- */
  async function runBacktest(opts = {}) {
    const forceRefresh = Boolean(opts && opts.forceRefresh);
    if (!state.selectedSlugs.length) {
      $("qb-error-banner").textContent = "请至少选择 1 只指数再运行回测。";
      $("qb-error-banner").hidden = false;
      return;
    }
    $("qb-error-banner").hidden = true;
    const btn = $("qb-run-btn");
    const syncBtn = $("qb-sync-data");
    btn.disabled = true;
    if (syncBtn) syncBtn.disabled = true;
    btn.classList.add("is-loading");
    $("qb-run-label").textContent = forceRefresh ? "正在同步并回测…" : "正在回测…";
    $("qb-run-meta").textContent = forceRefresh
      ? "正在同步最新收盘行情并回测…"
      : `计算 ${state.selectedSlugs.length} 只指数中…`;

    const activeModels = [state.primaryModel, ...state.compareModels];
    const paramsPayload = {};
    for (const mk of activeModels) {
      if (state.paramsOverrides[mk] && Object.keys(state.paramsOverrides[mk]).length) {
        paramsPayload[mk] = state.paramsOverrides[mk];
      }
    }

    const body = {
      primary_model: state.primaryModel,
      compare_models: state.compareModels,
      include_benchmark: $("qb-include-benchmark").checked,
      selected_slugs: state.selectedSlugs,
      cost_one_way_bps: Number($("qb-cost-bps").value || 2.5),
      cash_annual_pct: Number($("qb-cash-pct").value || 0),
      oos_start: $("qb-oos-start").value || "2021-01-01",
      run_sensitivity: $("qb-run-sensitivity").checked,
      sensitivity_slugs: state.sensSlugs ? state.sensSlugs.filter((s) => state.selectedSlugs.includes(s)).slice(0, 4) : null,
      params: paramsPayload,
      force_refresh: forceRefresh,
    };

    try {
      const resp = await fetch("/api/quant-backtest/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      state.result = data;
      if (!state.activeDrillSlug || !data.indices.some((it) => it.slug === state.activeDrillSlug)) {
        state.activeDrillSlug = data.indices[0].slug;
      }
      if (!state.activeTradeModel || !data.active_models.includes(state.activeTradeModel)) {
        state.activeTradeModel = data.config.primary_model;
      }
      if (!state.chartMarkerModel || !data.active_models.includes(state.chartMarkerModel)) {
        state.chartMarkerModel = data.config.primary_model;
      }
      state.focusedEpIdx = null;
      state.chartZoom = null;
      state.chartDrag = null;
      renderAllResults();
      $("qb-results").hidden = false;
      const dtTxt = data.latest_data_date ? `数据截至 ${data.latest_data_date} · ` : "";
      $("qb-run-meta").textContent = `${dtTxt}完成于 ${data.generated_at.slice(11)} · 耗时 ${data.elapsed_ms} ms`;
    } catch (err) {
      $("qb-error-banner").textContent = `回测失败：${err.message}`;
      $("qb-error-banner").hidden = false;
      $("qb-run-meta").textContent = "运行出错";
    } finally {
      btn.disabled = false;
      if (syncBtn) syncBtn.disabled = false;
      btn.classList.remove("is-loading");
      $("qb-run-label").textContent = "运行全量回测";
    }
  }

  /* ---- Result Rendering Helpers ---- */
  function maxKeyWinners(rows, getter, { higherIsBetter = true, absCloserToZero = false } = {}) {
    let bestVal = null;
    const winners = new Set();
    for (const r of rows) {
      const v = getter(r);
      if (v == null || Number.isNaN(Number(v))) continue;
      const num = Number(v);
      const score = absCloserToZero ? -Math.abs(num) : higherIsBetter ? num : -num;
      if (bestVal === null || score > bestVal + 1e-9) {
        bestVal = score;
        winners.clear();
        winners.add(r.id);
      } else if (Math.abs(score - bestVal) <= 1e-9) {
        winners.add(r.id);
      }
    }
    return winners;
  }

  function bestCell(isBest, innerHtml, cls = "") {
    return `<td class="num ${cls} ${isBest ? "qb-best" : ""}">${innerHtml}${isBest ? `<span class="qb-best-badge" title="同组最优">★</span>` : ""}</td>`;
  }

  function renderAllResults() {
    const res = state.result;
    if (!res) return;
    renderCustomBanner(res);
    renderOverview(res);
    renderFullComparison(res);
    renderOosTable(res);
    renderDrilldown(res);
    renderSensitivity(res);
    renderMatrix(res);
  }

  function renderCustomBanner(res) {
    const diffs = res.custom_diffs || {};
    const keys = Object.keys(diffs);
    const el = $("qb-custom-param-banner");
    if (!keys.length) {
      el.hidden = true;
      return;
    }
    const parts = keys.map((mk) => {
      const m = modelByKey(mk);
      const txt = diffs[mk].map((d) => `${d.label}: <strong>${esc(d.value)}</strong> (默认 ${esc(d.default)})`).join("、");
      return `<span><strong>${esc(m.alias)}</strong> 已启用自定义参数：${txt}</span>`;
    });
    el.innerHTML = parts.join("<br>");
    el.hidden = false;
  }

  function renderOverview(res) {
    const pKey = res.config.primary_model;
    const pm = modelByKey(pKey);
    const pAgg = res.aggregate[pKey];
    const n = pAgg.count;

    $("qb-overview-sub").textContent =
      `主模型：${pm.alias}（${pm.short_name}） · 指数数量：${n} 只 · ` +
      `口径：单边万分之 ${res.config.cost_one_way_bps} · 现金利率 ${res.config.cash_annual_pct}%`;

    $("qb-kpi-grid").innerHTML = `
      <div class="qb-kpi-card is-accent">
        <div class="qb-kpi-label">${esc(pm.alias)} · 正收益占比</div>
        <div class="qb-kpi-value">${pAgg.pos_count} / ${n} <span style="font-size:14px;font-weight:600;color:#475569;">(${((pAgg.pos_count / n) * 100).toFixed(1)}%)</span></div>
        <div class="qb-kpi-sub">跑赢基准：${pAgg.beat_bh_count}/${n} 只 · 回撤达标：${pAgg.dd_ok_count}/${n} 只</div>
      </div>
      <div class="qb-kpi-card">
        <div class="qb-kpi-label">中位累计收益 / 中位年化</div>
        <div class="qb-kpi-value ${pnlClass(pAgg.median_total_return_pct)}">${fmtPct(pAgg.median_total_return_pct, 1)} <span style="font-size:14px;">(${fmtPct(pAgg.median_cagr_pct, 2)}/年)</span></div>
        <div class="qb-kpi-sub">平均年化收益：${fmtPct(pAgg.avg_cagr_pct, 2)}</div>
      </div>
      <div class="qb-kpi-card">
        <div class="qb-kpi-label">中位最大回撤 / 平均仓位</div>
        <div class="qb-kpi-value qb-neg">${fmtPct(pAgg.median_max_dd_pct, 1)} <span style="font-size:14px;color:#475569;">(${pAgg.avg_pos_pct.toFixed(1)}% 仓)</span></div>
        <div class="qb-kpi-sub">中位夏普：${fmtNum(pAgg.median_sharpe, 2)} · 卡玛：${fmtNum(pAgg.median_calmar, 2)}</div>
      </div>
      <div class="qb-kpi-card">
        <div class="qb-kpi-label">样本外 (${esc(res.config.oos_start)} 起) 跑赢基准</div>
        <div class="qb-kpi-value">${pAgg.oos_valid_count ? `${pAgg.oos_beat_count} / ${pAgg.oos_valid_count}` : "样本不足"}</div>
        <div class="qb-kpi-sub">${res.indices[0].active_start} ~ ${res.indices[0].active_end}</div>
      </div>
    `;

    const modelRows = Object.entries(res.aggregate).map(([k, st]) => ({ id: k, st }));
    const nonBmRows = modelRows.filter((r) => r.id !== "benchmark");
    const wPos = maxKeyWinners(nonBmRows, (r) => r.st.pos_count);
    const wBeat = maxKeyWinners(nonBmRows, (r) => r.st.beat_bh_count);
    const wDdOk = maxKeyWinners(nonBmRows, (r) => r.st.dd_ok_count);
    const wOos = maxKeyWinners(nonBmRows, (r) => r.st.oos_beat_count);
    const wMedRet = maxKeyWinners(modelRows, (r) => r.st.median_total_return_pct);
    const wMedCagr = maxKeyWinners(modelRows, (r) => r.st.median_cagr_pct);
    const wAvgCagr = maxKeyWinners(modelRows, (r) => r.st.avg_cagr_pct);
    const wMedDd = maxKeyWinners(modelRows, (r) => r.st.median_max_dd_pct, { absCloserToZero: true });
    const wSharpe = maxKeyWinners(modelRows, (r) => r.st.median_sharpe);
    const wCalmar = maxKeyWinners(modelRows, (r) => r.st.median_calmar);

    const tbody = modelRows
      .map(({ id, st }) => {
        const m = modelByKey(id);
        const isBm = id === "benchmark";
        const isP = id === pKey;
        return `
          <tr class="${isP ? "qb-row-primary" : ""}">
            <td>
              <span class="qb-model-pill" style="color:${m.accent_color}">
                <i class="qb-dot" style="background:${m.accent_color}"></i>${esc(m.alias)}${isP ? "（主）" : ""}
              </span>
            </td>
            ${bestCell(!isBm && wPos.has(id), `${st.pos_count}/${st.count} (${((st.pos_count / st.count) * 100).toFixed(1)}%)`)}
            ${isBm ? `<td class="num qb-muted-cell">基准</td>` : bestCell(wBeat.has(id), `${st.beat_bh_count}/${st.count} (${((st.beat_bh_count / st.count) * 100).toFixed(1)}%)`)}
            ${isBm ? `<td class="num qb-muted-cell">—</td>` : bestCell(wDdOk.has(id), `${st.dd_ok_count}/${st.count}`)}
            ${isBm ? `<td class="num qb-muted-cell">—</td>` : bestCell(wOos.has(id), st.oos_valid_count ? `${st.oos_beat_count}/${st.oos_valid_count}` : "—")}
            ${bestCell(wMedRet.has(id), fmtPct(st.median_total_return_pct, 2), pnlClass(st.median_total_return_pct))}
            ${bestCell(wMedCagr.has(id), fmtPct(st.median_cagr_pct, 2), pnlClass(st.median_cagr_pct))}
            ${bestCell(wAvgCagr.has(id), fmtPct(st.avg_cagr_pct, 2), pnlClass(st.avg_cagr_pct))}
            ${bestCell(wMedDd.has(id), fmtPct(st.median_max_dd_pct, 1), "qb-neg")}
            ${bestCell(wSharpe.has(id), fmtNum(st.median_sharpe, 2))}
            ${bestCell(wCalmar.has(id), fmtNum(st.median_calmar, 2))}
            <td class="num">${st.avg_pos_pct.toFixed(1)}%</td>
          </tr>
        `;
      })
      .join("");

    $("qb-agg-wrap").innerHTML = `
      <table class="qb-table">
        <thead>
          <tr>
            <th>策略模型</th>
            <th class="num">正收益占比</th>
            <th class="num">跑赢基准占比</th>
            <th class="num">回撤达标(≤60%基准)</th>
            <th class="num">样本外跑赢</th>
            <th class="num">中位累计</th>
            <th class="num">中位年化</th>
            <th class="num">平均年化</th>
            <th class="num">中位回撤</th>
            <th class="num">中位夏普</th>
            <th class="num">中位卡玛</th>
            <th class="num">平均仓位</th>
          </tr>
        </thead>
        <tbody>${tbody}</tbody>
      </table>
    `;
  }

  function renderFullComparison(res) {
    const keys = (res.config.include_benchmark ? ["benchmark"] : []).concat(res.active_models);
    const bodyRows = [];

    for (const it of res.indices) {
      const grpRows = keys.map((k) => ({ id: k, st: it.models[k] }));
      const wRet = maxKeyWinners(grpRows, (r) => r.st.total_return_pct);
      const wCagr = maxKeyWinners(grpRows, (r) => r.st.cagr_pct);
      const wDd = maxKeyWinners(grpRows, (r) => r.st.max_dd_pct, { absCloserToZero: true });
      const wSh = maxKeyWinners(grpRows, (r) => r.st.sharpe);
      const wCal = maxKeyWinners(grpRows, (r) => r.st.calmar);
      const wWr = maxKeyWinners(grpRows, (r) => (r.st.trade_win_rate_pct != null ? r.st.trade_win_rate_pct : r.st.roll_1y_win_pct));
      const wPl = maxKeyWinners(grpRows, (r) => (r.st.profit_loss_ratio === "∞" ? 999 : r.st.profit_loss_ratio));

      grpRows.forEach(({ id, st }, idx) => {
        const m = modelByKey(id);
        const isBm = id === "benchmark";
        const isP = id === res.config.primary_model;
        const wrText =
          st.trade_win_rate_pct != null
            ? `交易 ${st.trade_win_rate_pct.toFixed(1)}%${st.roll_1y_win_pct != null ? ` / 滚1Y ${st.roll_1y_win_pct.toFixed(1)}%` : ""}`
            : st.roll_1y_win_pct != null
            ? `滚1Y ${st.roll_1y_win_pct.toFixed(1)}%`
            : "—";
        const plText = st.profit_loss_ratio == null ? "—" : String(st.profit_loss_ratio);
        const tradeCnt = st.trade_count_closed != null ? `${st.trade_count_closed}/${st.trade_count_open}` : "—";
        const accTxt = isBm ? "基准线" : st.acceptance ? st.acceptance.overall : "—";

        bodyRows.push(`
          <tr class="${idx === 0 ? "qb-group-start" : ""} ${isP ? "qb-row-primary" : ""}">
            <td>${idx === 0 ? `<strong>${esc(it.spec.name)}</strong> <span class="qb-muted-cell">(${esc(it.spec.code)} · ${esc(it.spec.metric.toUpperCase())})</span>` : `<span class="qb-muted-cell">${esc(it.spec.name)}</span>`}</td>
            <td><span class="qb-model-pill" style="color:${m.accent_color}">${esc(m.alias)}${isP ? "★" : ""}</span></td>
            ${bestCell(wRet.has(id), fmtPct(st.total_return_pct, 2), pnlClass(st.total_return_pct))}
            ${bestCell(wCagr.has(id), fmtPct(st.cagr_pct, 2), pnlClass(st.cagr_pct))}
            ${bestCell(wDd.has(id), fmtPct(st.max_dd_pct, 2), "qb-neg")}
            ${bestCell(wSh.has(id), fmtNum(st.sharpe, 2))}
            ${bestCell(wCal.has(id), fmtNum(st.calmar, 2))}
            ${bestCell(wWr.has(id), wrText)}
            ${bestCell(wPl.has(id), plText)}
            <td class="num">${st.avg_pos_pct.toFixed(1)}%</td>
            <td class="num">${tradeCnt}</td>
            <td>${isBm ? `<span class="qb-muted-cell">基准线</span>` : `<span class="qb-pass-pill ${passClass(accTxt)}">${esc(accTxt)}</span>`}</td>
          </tr>
        `);
      });
    }

    $("qb-full-table-wrap").innerHTML = `
      <table class="qb-table">
        <thead>
          <tr>
            <th>指数</th>
            <th>策略模型</th>
            <th class="num">累计收益</th>
            <th class="num">年化收益</th>
            <th class="num">最大回撤</th>
            <th class="num">夏普</th>
            <th class="num">卡玛</th>
            <th class="num">胜率 / 滚动1年</th>
            <th class="num">盈亏比</th>
            <th class="num">平均仓位</th>
            <th class="num">笔数(闭/持)</th>
            <th>验收结论</th>
          </tr>
        </thead>
        <tbody>${bodyRows.join("")}</tbody>
      </table>
    `;
  }

  function renderOosTable(res) {
    $("qb-oos-sub").textContent = `样本外区间：${res.config.oos_start} ~ ${res.indices[0].active_end}（同一指数行内，更优收益与更小回撤自动高亮 ★）。`;
    const cols = (res.config.include_benchmark ? ["benchmark"] : []).concat(res.active_models);
    const thead = `
      <tr>
        <th>指数</th>
        ${cols
          .map((k) => {
            const m = modelByKey(k);
            return `<th class="num">${esc(m.alias)} (累计 / 年化 / 回撤 / 胜率)</th>`;
          })
          .join("")}
      </tr>`;

    const tbody = res.indices
      .map((it) => {
        const bhOos = it.oos.benchmark;
        if (!bhOos || bhOos.insufficient) {
          return `
            <tr>
              <td><strong>${esc(it.spec.name)}</strong> <span class="qb-muted-cell">(${esc(it.spec.code)})</span></td>
              <td colspan="${cols.length}" class="qb-muted-cell">历史起点晚于样本外门槛（${esc(it.active_start)} 起），样本不足</td>
            </tr>`;
        }
        const candRows = cols.map((k) => ({ id: k, st: it.oos[k] }));
        const wRet = maxKeyWinners(candRows, (r) => r.st && !r.st.insufficient ? r.st.total_return_pct : null);
        const wDd = maxKeyWinners(candRows, (r) => r.st && !r.st.insufficient ? r.st.max_dd_pct : null, { absCloserToZero: true });

        const cells = candRows
          .map(({ id, st }) => {
            if (!st || st.insufficient) return `<td class="num qb-muted-cell">—</td>`;
            const wr = st.trade_win_rate_pct != null ? `${st.trade_win_rate_pct.toFixed(1)}%` : st.roll_1y_win_pct != null ? `滚${st.roll_1y_win_pct.toFixed(1)}%` : "—";
            const isBest = wRet.has(id);
            const ddBestTag = wDd.has(id) ? `<span style="color:#0f766e;font-weight:700;">[控回撤优]</span> ` : "";
            return `
              <td class="num ${isBest ? "qb-best" : ""}">
                <span class="${pnlClass(st.total_return_pct)}">${fmtPct(st.total_return_pct, 2)}</span> /
                ${fmtPct(st.cagr_pct, 2)} /
                <span class="qb-neg">${fmtPct(st.max_dd_pct, 2)}</span> /
                ${wr} ${ddBestTag}${isBest ? `<span class="qb-best-badge">★</span>` : ""}
              </td>`;
          })
          .join("");
        return `<tr><td><strong>${esc(it.spec.name)}</strong> <span class="qb-muted-cell">(${esc(it.spec.code)})</span></td>${cells}</tr>`;
      })
      .join("");

    $("qb-oos-table-wrap").innerHTML = `<table class="qb-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table>`;
  }

  /* ---- Drilldown: SVG Equity Chart + Yearly Returns + Trades ---- */
  function renderDrilldown(res) {
    const pills = res.indices
      .map(
        (it) =>
          `<button type="button" data-drill="${it.slug}" aria-pressed="${it.slug === state.activeDrillSlug}">${esc(it.spec.name)} <span style="opacity:.7">(${esc(it.spec.code)})</span></button>`
      )
      .join("");
    $("qb-drill-pills").innerHTML = pills;

    const item = res.indices.find((it) => it.slug === state.activeDrillSlug) || res.indices[0];
    const pKey = res.config.primary_model;
    const pm = modelByKey(pKey);
    const pSt = item.models[pKey];

    const warnHtml =
      item.sample_sufficiency && item.sample_sufficiency.warning
        ? `<div class="qb-sample-warn">⚠️ ${esc(item.sample_sufficiency.warning)}</div>`
        : "";
    $("qb-drill-summary").innerHTML = `
      <strong>${esc(item.spec.name)}（${esc(item.spec.code)} · ${esc(item.spec.metric.toUpperCase())}）</strong> ·
      正式回测区间：<code>${esc(item.active_start)} ~ ${esc(item.active_end)}</code>（${item.years} 年） ·
      <strong>${esc(pm.alias)}</strong> 累计：<span class="${pnlClass(pSt.total_return_pct)}">${fmtPct(pSt.total_return_pct, 2)}</span>
      （年化 ${fmtPct(pSt.cagr_pct, 2)}，最大回撤 <span class="qb-neg">${fmtPct(pSt.max_dd_pct, 2)}</span>，夏普 ${fmtNum(pSt.sharpe, 2)}，平均仓位 ${pSt.avg_pos_pct.toFixed(1)}%）
      ${warnHtml}
    `;

    renderEquityChart(item, res);
    renderYearlyTable(item, res);
    renderTradesSection(item, res);
  }

  const EV_META = {
    entry: { color: "#ca8a04", fill: "#eab308", stroke: "#854d0e", badge: "建", title: "建仓 ◆" },
    add: { color: "#dc2626", fill: "#ef4444", stroke: "#ffffff", badge: "加", title: "加/补仓 ▲" },
    trim: { color: "#15803d", fill: "#16a34a", stroke: "#ffffff", badge: "减", title: "减仓 ▼" },
    exit: { color: "#7c3aed", fill: "#7c3aed", stroke: "#ffffff", badge: "清", title: "清仓 ●" },
    stop: { color: "#dc2626", fill: "#dc2626", stroke: "#ffffff", badge: "损", title: "止损 ✕" },
  };

  function zoomChartAt(ctx, factor, anchorRatio = 0.5) {
    if (!ctx || ctx.fullSpan <= 0) return;
    const minSpan = Math.min(ctx.fullSpan, 30 * 86400000);
    const curSpan = ctx.viewEnd - ctx.viewStart;
    const newSpan = Math.max(minSpan, Math.min(ctx.fullSpan, curSpan * factor));
    if (newSpan >= ctx.fullSpan * 0.995) {
      state.chartZoom = null;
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
      state.chartZoom = { startTs: nextStart, endTs: nextEnd };
    }
    renderEquityChart(ctx.item, ctx.res);
  }

  function focusEpisodeOnChart(item, res, modelKey, epIdx, { panIfZoomed = false } = {}) {
    state.chartMarkerModel = modelKey;
    state.activeTradeModel = modelKey;
    delete state.chartHiddenKeys[modelKey];
    state.focusedEpIdx = epIdx;

    if (panIfZoomed && state.chartZoom && item && item.chart) {
      const datesArr = item.chart.dates || [];
      const evs = ((item.chart.events && item.chart.events[modelKey]) || []).filter((e) => e.ep_idx === epIdx);
      if (evs.length && datesArr.length) {
        const tMinAll = Date.parse(`${datesArr[0]}T00:00:00Z`);
        const tMaxAll = Date.parse(`${datesArr[datesArr.length - 1]}T00:00:00Z`);
        const fullSpan = Math.max(1, tMaxAll - tMinAll);
        const tsList = evs.map((e) => Date.parse(`${datesArr[e.x_idx]}T00:00:00Z`)).filter(Number.isFinite);
        const hasClose = evs.some((e) => e.kind === "exit" || e.kind === "stop");
        const epMinTs = Math.min(...tsList);
        const epMaxTs = hasClose ? Math.max(...tsList) : tMaxAll;
        if (epMinTs < state.chartZoom.startTs || epMaxTs > state.chartZoom.endTs) {
          const curSpan = Math.max(1, state.chartZoom.endTs - state.chartZoom.startTs);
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
            state.chartZoom = { startTs: nextStart, endTs: nextEnd };
          } else {
            const pad = Math.max(7 * 86400000, epSpan * 0.15);
            const nextStart = Math.max(tMinAll, epMinTs - pad);
            const nextEnd = Math.min(tMaxAll, epMaxTs + pad);
            state.chartZoom = nextEnd - nextStart >= fullSpan * 0.995 ? null : { startTs: nextStart, endTs: nextEnd };
          }
        }
      }
    }

    renderEquityChart(item, res);
    renderTradesSection(item, res);
  }

  function renderEquityChart(item, res) {
    const chart = item.chart;
    const dates = chart.dates || [];
    if (!dates.length) {
      chartViewCtx = null;
      $("qb-chart-box").innerHTML = `<p class="qb-hint">暂无净值曲线数据</p>`;
      return;
    }

    if (!res.active_models.includes(state.chartMarkerModel)) {
      state.chartMarkerModel = res.config.primary_model;
    }
    const markerModel = state.chartMarkerModel;
    const keys = (res.config.include_benchmark ? ["benchmark"] : []).concat(res.active_models);
    const visibleKeys = keys.filter((k) => !state.chartHiddenKeys[k]);
    const yKeys = visibleKeys.length ? visibleKeys : keys;
    const showMarkerModel = !state.chartHiddenKeys[markerModel];

    const W = 980;
    const H = 276;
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
    if (state.chartZoom) {
      viewStart = Math.max(tMinAll, state.chartZoom.startTs);
      viewEnd = Math.min(tMaxAll, state.chartZoom.endTs);
      if (viewEnd - viewStart < Math.min(fullSpan, 30 * 86400000) || viewEnd - viewStart >= fullSpan * 0.995) {
        if (viewEnd - viewStart >= fullSpan * 0.995) {
          state.chartZoom = null;
          viewStart = tMinAll;
          viewEnd = tMaxAll;
        }
      }
    }
    const viewSpan = Math.max(1, viewEnd - viewStart);
    const isZoomed = Boolean(state.chartZoom && viewSpan < fullSpan * 0.995);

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
      !state.chartHiddenKeys[res.config.primary_model] && posSlice.length
        ? `<polygon points="${xOf(visStartIdx).toFixed(1)},${H - MB} ${posSlice.join(" ")} ${xOf(visEndIdx).toFixed(1)},${H - MB}" fill="${MODEL_COLORS[res.config.primary_model]}" opacity="0.08" />`
        : "";

    const paths = visibleKeys
      .map((k) => {
        const arr = chart.navs[k] || [];
        const isPrimary = k === res.config.primary_model;
        const isBm = k === "benchmark";
        const isMarker = k === markerModel;
        const pts = [];
        for (let i = visStartIdx; i <= visEndIdx; i++) {
          if (arr[i] != null) pts.push(`${pts.length === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(arr[i]).toFixed(1)}`);
        }
        return `<path d="${pts.join(" ")}" fill="none" stroke="${MODEL_COLORS[k]}" stroke-width="${isMarker ? 2.5 : isPrimary ? 2.1 : isBm ? 1.5 : 1.7}" stroke-dasharray="${isBm ? "5,4" : ""}" opacity="${isMarker || isBm ? 1 : 0.72}" />`;
      })
      .join("");

    const allEvents = (chart.events && chart.events[markerModel]) || [];
    const focusIdx = state.focusedEpIdx;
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

    const visibleEvents = allEvents.filter((ev) => state.chartFlags[ev.kind] !== false);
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
        const m = modelByKey(k);
        const finalNav = (chart.navs[k] || []).slice(-1)[0];
        const isHidden = Boolean(state.chartHiddenKeys[k]);
        return `
          <button type="button" class="qb-legend-item${isHidden ? " is-hidden" : ""}" data-legend-key="${k}" aria-pressed="${!isHidden}" title="${isHidden ? "点击显示" : "点击隐藏"} ${esc(m.alias)} 曲线">
            <i class="qb-legend-line" style="background:${MODEL_COLORS[k]};${k === "benchmark" ? "border-top:2px dashed #64748b;background:transparent;height:0;" : ""}"></i>
            <span>${esc(m.alias)} (${finalNav != null ? finalNav.toFixed(2) : "—"})</span>
          </button>`;
      })
      .join("");

    const markerModelBtns = res.active_models
      .map((mk) => `<button type="button" data-chart-marker-model="${mk}" aria-pressed="${mk === markerModel}">${esc(modelByKey(mk).alias)}</button>`)
      .join("");
    const evToggles = ["entry", "add", "trim", "exit", "stop"]
      .map((kind) => {
        const meta = EV_META[kind];
        const cnt = allEvents.filter((ev) => ev.kind === kind).length;
        const checked = state.chartFlags[kind] !== false ? "checked" : "";
        return `
          <label class="qb-ev-toggle is-${kind}" title="显示/隐藏 ${meta.title} 标线与点位">
            <input type="checkbox" data-ev-kind="${kind}" ${checked} />
            <span>${meta.title}(${cnt})</span>
          </label>`;
      })
      .join("");
    const focusClearBtn =
      focusIdx != null
        ? `<button type="button" class="qb-chart-focus-clear" id="qb-clear-ep-focus">取消第 ${focusIdx + 1} 笔高亮</button>`
        : "";
    const zoomFactorTxt = isZoomed ? ` (${(fullSpan / viewSpan).toFixed(1)}x)` : "";
    const zoomResetBtn = isZoomed
      ? `<button type="button" class="qb-zoom-btn is-reset" id="qb-zoom-reset" title="恢复完整时间区间（也可双击图表重置）">重置缩放${zoomFactorTxt}</button>`
      : "";
    const svgClasses = ["qb-chart-svg", isZoomed ? "is-zoomed" : "", state.chartDrag ? "is-dragging" : ""].filter(Boolean).join(" ");

    let focusPanelHtml = "";
    const allModelEps = (item.episodes && item.episodes[markerModel]) || [];
    const totalEps = allModelEps.length;
    if (focusIdx != null && showMarkerModel) {
      const fEp = allModelEps[focusIdx];
      const fEvs = allEvents.filter((ev) => ev.ep_idx === focusIdx);
      if (fEvs.length) {
        const retTxt = fEp && fEp.return_pct != null ? `<span class="${pnlClass(fEp.return_pct)}" style="font-weight:700;">${fmtPct(fEp.return_pct, 2)}</span>` : "";
        const spanTxt = fEp ? ` · <code>${esc(fEp.entry_date)}</code> → <code>${esc(fEp.exit_date)}</code> · 持有 ${fEp.holding_days} 天 · 净收益 ${retTxt}` : "";
        const symMap = { entry: "◆", add: "▲", trim: "▼", exit: "●", stop: "✕" };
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
          <div class="qb-focus-panel" id="qb-focus-panel">
            <div class="qb-focus-head">
              <div><strong>第 #${focusIdx + 1} 笔操作规则明细</strong> <span class="qb-muted-cell">(${focusIdx + 1}/${totalEps} · ${esc(modelByKey(markerModel).alias)}${spanTxt})</span></div>
              <div class="qb-focus-actions">
                <button type="button" class="qb-focus-nav-btn" id="qb-focus-prev" ${focusIdx <= 0 ? "disabled" : ""} title="查看上一笔操作明细">查看上一笔</button>
                <button type="button" class="qb-focus-nav-btn" id="qb-focus-next" ${focusIdx >= totalEps - 1 ? "disabled" : ""} title="查看下一笔操作明细">查看下一笔</button>
                <button type="button" class="qb-chart-focus-clear" id="qb-focus-panel-close">收起明细</button>
              </div>
            </div>
            <div class="qb-focus-list">${itemsHtml}</div>
          </div>`;
      }
    }

    $("qb-chart-box").innerHTML = `
      <div class="qb-chart-legend">
        <div class="qb-legend-items" id="qb-legend-items">${legend}</div>
        <span class="qb-hint" style="margin:0;">点击图例显隐曲线 · 点击图上点位切换明细 · 滚轮缩放 / 拖拽平移 / 双击重置</span>
      </div>
      <div class="qb-chart-controls">
        <div class="qb-chart-marker-pills">
          <span class="qb-chart-ctrl-label">操作标线模型：</span>
          <div class="qb-seg-tabs" id="qb-chart-marker-tabs">${markerModelBtns}</div>
          <div class="qb-zoom-btns">
            <button type="button" class="qb-zoom-btn" id="qb-zoom-in" title="放大时间区间">＋</button>
            <button type="button" class="qb-zoom-btn" id="qb-zoom-out" title="缩小时间区间">－</button>
            ${zoomResetBtn}
          </div>
          ${focusClearBtn}
        </div>
        <div class="qb-chart-ev-toggles">
          ${evToggles}
        </div>
      </div>
      <div class="qb-chart-tooltip" id="qb-chart-tip" hidden></div>
      <svg class="${svgClasses}" id="qb-chart-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
        <defs>
          <clipPath id="qb-plot-clip"><rect x="${ML}" y="${MT - 4}" width="${PW}" height="${PH + 8}" /></clipPath>
        </defs>
        ${gridLines.join("")}
        <g clip-path="url(#qb-plot-clip)">
          ${focusBandSvg}
          ${posArea}
          ${guideSvgs.join("")}
          ${paths}
        </g>
        ${markerSvgs.join("")}
        ${labelSvgs.join("")}
        ${xTicks}
        <line id="qb-crosshair" x1="0" y1="${MT}" x2="0" y2="${H - MB}" stroke="#334155" stroke-width="1" stroke-dasharray="3,3" visibility="hidden" />
        <rect id="qb-hover-zone" x="${ML}" y="${MT}" width="${PW}" height="${PH}" fill="transparent" />
      </svg>
      ${focusPanelHtml}
    `;

    chartViewCtx = {
      item,
      res,
      markerModel,
      allEvents,
      inViewEvents,
      showMarkerModel,
      dateTs,
      tMinAll,
      tMaxAll,
      fullSpan,
      viewStart,
      viewEnd,
      viewSpan,
      W,
      ML,
      PW,
    };

    const legendItemsEl = $("qb-legend-items");
    if (legendItemsEl) {
      legendItemsEl.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-legend-key]");
        if (!btn) return;
        const lk = btn.dataset.legendKey;
        if (state.chartHiddenKeys[lk]) delete state.chartHiddenKeys[lk];
        else state.chartHiddenKeys[lk] = true;
        renderEquityChart(item, res);
      });
    }

    const markerTabs = $("qb-chart-marker-tabs");
    if (markerTabs) {
      markerTabs.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-chart-marker-model]");
        if (!btn) return;
        state.chartMarkerModel = btn.dataset.chartMarkerModel;
        delete state.chartHiddenKeys[state.chartMarkerModel];
        state.focusedEpIdx = null;
        renderEquityChart(item, res);
      });
    }
    const zIn = $("qb-zoom-in");
    if (zIn) zIn.addEventListener("click", () => zoomChartAt(chartViewCtx, 0.72, 0.5));
    const zOut = $("qb-zoom-out");
    if (zOut) zOut.addEventListener("click", () => zoomChartAt(chartViewCtx, 1.4, 0.5));
    const zReset = $("qb-zoom-reset");
    if (zReset) {
      zReset.addEventListener("click", () => {
        state.chartZoom = null;
        renderEquityChart(item, res);
      });
    }
    const clearFocusHandler = () => {
      state.focusedEpIdx = null;
      renderEquityChart(item, res);
      renderTradesSection(item, res);
    };
    const clearBtn = $("qb-clear-ep-focus");
    if (clearBtn) clearBtn.addEventListener("click", clearFocusHandler);
    const panelCloseBtn = $("qb-focus-panel-close");
    if (panelCloseBtn) panelCloseBtn.addEventListener("click", clearFocusHandler);
    const prevBtn = $("qb-focus-prev");
    if (prevBtn && focusIdx != null && focusIdx > 0) {
      prevBtn.addEventListener("click", () => focusEpisodeOnChart(item, res, markerModel, focusIdx - 1, { panIfZoomed: true }));
    }
    const nextBtn = $("qb-focus-next");
    if (nextBtn && focusIdx != null && focusIdx < totalEps - 1) {
      nextBtn.addEventListener("click", () => focusEpisodeOnChart(item, res, markerModel, focusIdx + 1, { panIfZoomed: true }));
    }
    $("qb-chart-box").querySelectorAll("input[data-ev-kind]").forEach((chk) => {
      chk.addEventListener("change", () => {
        state.chartFlags[chk.dataset.evKind] = chk.checked;
        renderEquityChart(item, res);
      });
    });

    const svg = $("qb-chart-svg");
    const zone = $("qb-hover-zone");
    const cross = $("qb-crosshair");
    const tip = $("qb-chart-tip");
    zone.addEventListener("mousemove", (ev) => {
      if (state.chartDrag) return;
      const rect = svg.getBoundingClientRect();
      const relX = ((ev.clientX - rect.left) / rect.width) * W;
      const ratio = Math.max(0, Math.min(1, (relX - ML) / PW));
      const targetTs = viewStart + ratio * viewSpan;
      let idx = visStartIdx;
      let bestDist = Infinity;
      for (let j = visStartIdx; j <= visEndIdx; j++) {
        const d = Math.abs(dateTs[j] - targetTs);
        if (d < bestDist) {
          bestDist = d;
          idx = j;
        }
      }
      const cx = xOf(idx).toFixed(1);
      cross.setAttribute("x1", cx);
      cross.setAttribute("x2", cx);
      cross.setAttribute("visibility", "visible");

      const lines = visibleKeys.length
        ? visibleKeys.map((k) => {
            const nav = (chart.navs[k] || [])[idx];
            const ret = nav != null ? (nav - 1) * 100 : null;
            return `<div><span style="color:#cbd5e1;">${esc(modelByKey(k).alias)}：</span><strong>${nav != null ? nav.toFixed(3) : "—"}</strong> (${fmtPct(ret, 1)})</div>`;
          })
        : [`<div style="color:#94a3b8;">当前已隐藏全部曲线，点击图例恢复</div>`];
      const curTs = dateTs[idx];
      const tolMs = Math.max(2 * 86400000, viewSpan * 0.012);
      const nearEvents = inViewEvents
        .filter((e) => Math.abs(dateTs[e.x_idx] - curTs) <= tolMs)
        .sort((a, b) => Math.abs(dateTs[a.x_idx] - curTs) - Math.abs(dateTs[b.x_idx] - curTs))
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
      tip.innerHTML = `<div style="font-weight:700;margin-bottom:3px;">${dates[idx]} · 主仓位 ${posVal != null ? posVal.toFixed(0) : 0}%</div>${lines.join("")}${evHtml}`;
      tip.hidden = false;
    });
    zone.addEventListener("mouseleave", () => {
      cross.setAttribute("visibility", "hidden");
      tip.hidden = true;
    });
  }

  function renderYearlyTable(item, res) {
    const keys = (res.config.include_benchmark ? ["benchmark"] : []).concat(res.active_models);
    const yearSet = new Set();
    for (const k of keys) {
      for (const y of Object.keys(item.models[k].yearly_returns || {})) yearSet.add(y);
    }
    const years = Array.from(yearSet).sort();
    if (!years.length) {
      $("qb-yearly-table-wrap").innerHTML = `<p class="qb-hint" style="padding:10px;">暂无年度收益对照</p>`;
      return;
    }

    const bestByYear = {};
    for (const y of years) {
      const yrRows = keys.map((k) => ({ id: k, v: (item.models[k].yearly_returns || {})[y] }));
      bestByYear[y] = maxKeyWinners(yrRows, (r) => r.v);
    }

    const thead = `<tr><th>策略模型</th>${years.map((y) => `<th class="num">${y}</th>`).join("")}</tr>`;
    const tbody = keys
      .map((k) => {
        const m = modelByKey(k);
        const yrMap = item.models[k].yearly_returns || {};
        const isP = k === res.config.primary_model;
        const cells = years
          .map((y) => {
            const val = yrMap[y];
            if (val == null) return `<td class="num qb-muted-cell">—</td>`;
            const isBest = bestByYear[y].has(k);
            return `<td class="num ${pnlClass(val)} ${isBest ? "qb-best" : ""}">${fmtPct(val, 2)}${isBest ? `<span class="qb-best-badge">★</span>` : ""}</td>`;
          })
          .join("");
        return `<tr class="${isP ? "qb-row-primary" : ""}"><td><strong>${esc(m.alias)}${isP ? "（主）" : ""}</strong></td>${cells}</tr>`;
      })
      .join("");

    $("qb-yearly-table-wrap").innerHTML = `<table class="qb-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table>`;
  }

  function renderTradesSection(item, res) {
    if (!res.active_models.includes(state.activeTradeModel)) {
      state.activeTradeModel = res.config.primary_model;
    }
    $("qb-trade-model-tabs").innerHTML = res.active_models
      .map((mk) => `<button type="button" data-trade-model="${mk}" aria-pressed="${mk === state.activeTradeModel}">${esc(modelByKey(mk).alias)}</button>`)
      .join("");

    const mk = state.activeTradeModel;
    const mInfo = modelByKey(mk);
    const wrap = $("qb-trades-table-wrap");
    if (!mInfo.supports_episodes) {
      const meta = (item.meta && item.meta[mk]) || {};
      const st = item.models[mk];
      wrap.innerHTML = `
        <div class="qb-b-meta-card">
          <strong>${esc(mInfo.alias)}（${esc(mInfo.short_name)}）为连续仓位再平衡策略</strong>：不按“单笔开平仓”统计，而是每周或仓位偏离超过带宽时动态调仓。<br>
          • 调仓总次数：<strong>${meta.rebalance_count ?? "—"}</strong> 次 · 触发高估破 MA20 熔断：<strong>${meta.breaker_count ?? "—"}</strong> 次 ·
          平均仓位：<strong>${st.avg_pos_pct.toFixed(1)}%</strong> · 年化换手：<strong>${st.ann_turnover_pct.toFixed(1)}%</strong> ·
          累计手续费损耗：<strong>${st.total_fee_pct.toFixed(2)}%</strong>
        </div>`;
      return;
    }

    const allEps = (item.episodes && item.episodes[mk]) || [];
    const filtered = allEps
      .map((e, origIdx) => ({ e, origIdx }))
      .filter(({ e }) => {
        if (state.tradeFilter === "win") return e.return_pct > 0;
        if (state.tradeFilter === "loss") return e.return_pct <= 0;
        if (state.tradeFilter === "stop") return String(e.exit_reason || "").includes("止损");
        return true;
      });

    if (!filtered.length) {
      wrap.innerHTML = `<p class="qb-hint" style="padding:12px;">当前筛选条件下共有 0 笔交易记录（总计 ${allEps.length} 笔）。</p>`;
      return;
    }

    const bestRet = Math.max(...filtered.map(({ e }) => Number(e.return_pct)));
    const rows = filtered
      .map(({ e, origIdx }) => {
        const mids = [];
        if (Array.isArray(e.mid_actions)) {
          for (const act of e.mid_actions) {
            mids.push({
              cls: act.kind === "trim" ? "is-trim" : "is-add",
              text: `${act.label} ${act.date} @ ${act.price}`,
            });
          }
        } else {
          if (e.dip_add_date) mids.push({ cls: "is-add", text: `补仓 ${e.dip_add_date} @ ${e.dip_add_price}` });
          if (e.scale_up_date) mids.push({ cls: "is-add", text: `加仓 ${e.scale_up_date} @ ${e.scale_up_price}` });
          if (e.trim_date) mids.push({ cls: "is-trim", text: `减仓 ${e.trim_date} @ ${e.trim_price}` });
        }
        const midHtml = mids.length
          ? mids.map((m) => `<span class="qb-act-tag ${m.cls}">${esc(m.text)}</span>`).join("<br>")
          : `<span class="qb-no-mid">中途无调仓</span>`;
        const sigExtra = e.entry_z != null ? ` (Z=${e.entry_z > 0 ? "+" : ""}${e.entry_z}·${e.entry_val_pct ?? "—"}%)` : e.entry_val_pct != null ? ` (${e.entry_val_pct}%)` : "";
        const isBest = Number(e.return_pct) >= bestRet - 1e-9 && e.return_pct > 0;
        const isFocused = state.focusedEpIdx === origIdx && state.chartMarkerModel === mk;
        return `
          <tr class="qb-trade-row${isFocused ? " is-focused" : ""}" data-ep-idx="${origIdx}" title="点击在上方净值曲线高亮第 ${origIdx + 1} 笔交易">
            <td class="num">${origIdx + 1}</td>
            <td>${esc(e.entry_date)}</td>
            <td class="num">${e.entry_price} (${e.entry_pos != null ? e.entry_pos.toFixed(0) : "—"}%)</td>
            <td>${esc(e.entry_reason)}${esc(sigExtra)}</td>
            <td>${midHtml}</td>
            <td>${esc(e.exit_date)}</td>
            <td class="num">${e.exit_price}</td>
            <td>${esc(e.exit_reason)}</td>
            <td class="num">${e.holding_days}</td>
            ${bestCell(isBest, fmtPct(e.return_pct, 2), pnlClass(e.return_pct))}
          </tr>`;
      })
      .join("");

    wrap.innerHTML = `
      <table class="qb-table">
        <thead>
          <tr>
            <th class="num">#</th>
            <th>建仓日期</th>
            <th class="num">建仓点位(仓位)</th>
            <th>建仓信号</th>
            <th>中途加/减仓</th>
            <th>平仓日期</th>
            <th class="num">平仓点位</th>
            <th>平仓理由</th>
            <th class="num">持有日</th>
            <th class="num">净收益率</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
    `;
  }

  /* ---- Sensitivity ---- */
  function renderSensitivity(res) {
    const sec = $("sec-robustness");
    if (!res.sensitivity || !res.sensitivity.configs || !res.sensitivity.configs.length) {
      sec.hidden = true;
      return;
    }
    sec.hidden = false;
    const sens = res.sensitivity;
    const sensSet = new Set(sens.slugs);

    if (res.indices.length > 4) {
      $("qb-sens-picker").innerHTML =
        `<span class="qb-hint" style="margin:0;align-self:center;">扫描标的(最多4只)：</span>` +
        res.indices
          .map(
            (it) =>
              `<button type="button" class="qb-preset-btn ${sensSet.has(it.slug) ? "is-active" : ""}" data-sens-slug="${it.slug}">${esc(it.spec.name)}</button>`
          )
          .join("");
    } else {
      $("qb-sens-picker").innerHTML = "";
    }

    $("qb-sens-verdict").textContent = sens.verdict;

    const bestBySlug = {};
    for (const slug of sens.slugs) {
      const colRows = sens.configs.map((c, idx) => ({ id: idx, v: c.metrics[slug].total_return_pct }));
      bestBySlug[slug] = maxKeyWinners(colRows, (r) => r.v);
    }

    const thead = `
      <tr>
        <th>参数组合（${esc(sens.model_alias)}邻域扫描）</th>
        ${sens.slugs.map((s) => `<th class="num">${esc(sens.names[s])} (累计 / 回撤 / 胜率)</th>`).join("")}
      </tr>`;

    const tbody = sens.configs
      .map((cfg, rIdx) => {
        const cells = sens.slugs
          .map((s) => {
            const m = cfg.metrics[s];
            const isBest = bestBySlug[s].has(rIdx);
            const wr = m.win_rate_pct != null ? `${m.win_rate_pct.toFixed(1)}%` : "—";
            return `
              <td class="num ${isBest ? "qb-best" : ""}">
                <span class="${pnlClass(m.total_return_pct)}">${fmtPct(m.total_return_pct, 1)}</span> /
                <span class="qb-neg">${fmtPct(m.max_dd_pct, 1)}</span> /
                ${wr}${isBest ? `<span class="qb-best-badge">★</span>` : ""}
              </td>`;
          })
          .join("");
        return `<tr class="${cfg.is_current ? "qb-row-current" : ""}"><td>${esc(cfg.label)}</td>${cells}</tr>`;
      })
      .join("");

    $("qb-sens-table-wrap").innerHTML = `<table class="qb-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table>`;
  }

  /* ---- Horizontal Overview Matrix ---- */
  function renderMatrix(res) {
    const cats = ["all", ...Array.from(new Set(res.indices.map((it) => it.spec.group_category)))];
    if (!cats.includes(state.matrixCat)) state.matrixCat = "all";
    $("qb-matrix-cat-tabs").innerHTML = cats
      .map((c) => `<button type="button" data-mat-cat="${esc(c)}" aria-pressed="${c === state.matrixCat}">${c === "all" ? "全部分类" : esc(c)}</button>`)
      .join("");

    let filtered = res.indices.filter((it) => state.matrixCat === "all" || it.spec.group_category === state.matrixCat);
    const sortCol = state.matrixSort.col;
    const sortDir = state.matrixSort.dir === "asc" ? 1 : -1;
    filtered = [...filtered].sort((a, b) => {
      const getV = (it) => {
        if (sortCol === "benchmark") return it.benchmark.total_return_pct;
        if (sortCol === "primary") return it.models[res.config.primary_model].total_return_pct;
        return (it.models[sortCol] || it.benchmark).total_return_pct;
      };
      return (getV(a) - getV(b)) * sortDir;
    });

    const cols = (res.config.include_benchmark ? ["benchmark"] : []).concat(res.active_models);
    const arrow = (key) => (state.matrixSort.col === key ? (state.matrixSort.dir === "desc" ? " ↓" : " ↑") : "");

    const thead = `
      <tr>
        <th>分类</th>
        <th>指数</th>
        <th>全样本区间</th>
        ${cols
          .map((k) => {
            const m = modelByKey(k);
            return `<th class="num"><button type="button" class="qb-sort-btn" data-mat-sort="${k}">${esc(m.alias)}(收益/回撤)${arrow(k)}</button></th>`;
          })
          .join("")}
        <th>优胜策略</th>
      </tr>`;

    const tbody = filtered
      .map((it) => {
        const strategyRows = res.active_models.map((mk) => ({ id: mk, st: it.models[mk] }));
        const allForCellHighlight = cols.map((k) => ({ id: k, st: it.models[k] }));
        const bestRetCol = maxKeyWinners(allForCellHighlight, (r) => r.st.total_return_pct);
        const bestStrat = strategyRows.reduce((best, cur) => (cur.st.total_return_pct > best.st.total_return_pct ? cur : best), strategyRows[0]);

        const cells = cols
          .map((k) => {
            const st = it.models[k];
            const isBest = bestRetCol.has(k);
            return `
              <td class="num ${isBest ? "qb-best" : ""}">
                <span class="${pnlClass(st.total_return_pct)}">${fmtPct(st.total_return_pct, 1)}</span> /
                <span class="qb-neg">${fmtPct(st.max_dd_pct, 1)}</span>${isBest ? `<span class="qb-best-badge">★</span>` : ""}
              </td>`;
          })
          .join("");

        const winM = modelByKey(bestStrat.id);
        return `
          <tr>
            <td class="qb-muted-cell">${esc(it.spec.group_category)}</td>
            <td><strong>${esc(it.spec.name)}</strong> <span class="qb-muted-cell">(${esc(it.spec.code)})</span></td>
            <td class="qb-muted-cell" style="white-space:nowrap;">${esc(it.active_start)} ~ ${esc(it.active_end)} <small>(${it.years}年)</small></td>
            ${cells}
            <td><span class="qb-model-pill" style="color:${winM.accent_color}">${esc(winM.alias)}</span></td>
          </tr>`;
      })
      .join("");

    $("qb-matrix-table-wrap").innerHTML = `<table class="qb-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table>`;
  }

  /* ---- Export Markdown & CSV ---- */
  function downloadBlob(filename, content, mime) {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function exportMarkdown() {
    const res = state.result;
    if (!res) return;
    const pKey = res.config.primary_model;
    const pm = modelByKey(pKey);
    const cols = (res.config.include_benchmark ? ["benchmark"] : []).concat(res.active_models);
    const lines = [
      `# 量化策略自定义回测对比报告（主模型：${pm.alias} · ${pm.short_name}）`,
      "",
      `> 生成时间：${res.generated_at} · 回测指数：${res.indices.length} 只 · 成本：单边万分之 ${res.config.cost_one_way_bps} · 现金利率：${res.config.cash_annual_pct}% · 样本外起始：${res.config.oos_start}`,
      "",
      "## 一、横向汇总一览",
      "",
      `| 分类 | 指数 | 代码 | ${cols.map((k) => `${modelByKey(k).alias}(收益/回撤/夏普)`).join(" | ")} | 优胜模型 |`,
      `|---|---|---|${cols.map(() => "---:").join("|")}|---|`,
    ];
    for (const it of res.indices) {
      let bestK = res.active_models[0];
      for (const mk of res.active_models) {
        if (it.models[mk].total_return_pct > it.models[bestK].total_return_pct) bestK = mk;
      }
      const cCells = cols.map((k) => {
        const s = it.models[k];
        return `${fmtPct(s.total_return_pct, 1)} / ${fmtPct(s.max_dd_pct, 1)} / ${fmtNum(s.sharpe, 2)}`;
      });
      lines.push(`| ${it.spec.group_category} | ${it.spec.name} | \`${it.spec.code}\` | ${cCells.join(" | ")} | ${modelByKey(bestK).alias} |`);
    }
    downloadBlob(`quant_backtest_${res.config.primary_model}.md`, lines.join("\n"), "text/markdown;charset=utf-8");
  }

  function exportCsv() {
    const res = state.result;
    if (!res) return;
    const cols = (res.config.include_benchmark ? ["benchmark"] : []).concat(res.active_models);
    const rows = [["分类", "指数", "代码", "模型", "累计收益%", "年化%", "最大回撤%", "夏普", "卡玛", "平均仓位%", "交易胜率%"]];
    for (const it of res.indices) {
      for (const k of cols) {
        const s = it.models[k];
        rows.push([
          it.spec.group_category,
          it.spec.name,
          it.spec.code,
          modelByKey(k).alias,
          s.total_return_pct,
          s.cagr_pct,
          s.max_dd_pct,
          s.sharpe,
          s.calmar,
          s.avg_pos_pct,
          s.trade_win_rate_pct ?? s.roll_1y_win_pct ?? "",
        ]);
      }
    }
    const csv = "\ufeff" + rows.map((r) => r.map((x) => `"${String(x).replace(/"/g, '""')}"`).join(",")).join("\n");
    downloadBlob(`quant_backtest_${res.config.primary_model}.csv`, csv, "text/csv;charset=utf-8");
  }

  /* ---- Event Wiring ---- */
  function bindEvents() {
    $("qb-toggle-global").addEventListener("click", () => {
      const panel = $("qb-global-panel");
      panel.hidden = !panel.hidden;
    });
    ["qb-cost-bps", "qb-cash-pct", "qb-oos-start", "qb-include-benchmark"].forEach((id) => {
      $(id).addEventListener("change", updateCalibSummary);
    });
    $("qb-run-btn").addEventListener("click", () => runBacktest());
    if ($("qb-sync-data")) {
      $("qb-sync-data").addEventListener("click", () => runBacktest({ forceRefresh: true }));
    }

    $("qb-model-grid").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-act]");
      if (!btn) return;
      const act = btn.dataset.act;
      const mk = btn.dataset.model;
      if (act === "primary") {
        state.primaryModel = mk;
        state.compareModels = state.compareModels.filter((x) => x !== mk);
        renderModelCards();
      } else if (act === "compare") {
        if (mk === state.primaryModel) return;
        if (state.compareModels.includes(mk)) {
          state.compareModels = state.compareModels.filter((x) => x !== mk);
        } else {
          state.compareModels = [...state.compareModels, mk];
        }
        renderModelCards();
      } else if (act === "params") {
        openParamDrawer(mk);
      } else if (act === "detail") {
        openDetailModal(mk);
      }
    });

    $("qb-index-search").addEventListener("input", (ev) => {
      state.searchQuery = ev.target.value;
      renderIndexSelector();
    });

    $("qb-select-all").addEventListener("click", () => {
      state.selectedSlugs = state.catalog.groups.flatMap((g) => g.specs.map((s) => s.slug));
      renderIndexSelector();
    });
    $("qb-select-clear").addEventListener("click", () => {
      state.selectedSlugs = [];
      renderIndexSelector();
    });

    $("qb-preset-bar").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-preset]");
      if (!btn) return;
      const p = state.catalog.presets.find((x) => x.id === btn.dataset.preset);
      if (p) {
        state.selectedSlugs = [...p.slugs];
        renderIndexSelector();
      }
    });

    $("qb-group-list").addEventListener("click", (ev) => {
      const chip = ev.target.closest("button[data-slug]");
      if (chip) {
        const slug = chip.dataset.slug;
        if (state.selectedSlugs.includes(slug)) {
          state.selectedSlugs = state.selectedSlugs.filter((s) => s !== slug);
        } else {
          state.selectedSlugs = [...state.selectedSlugs, slug];
        }
        renderIndexSelector();
        return;
      }
      const grpBtn = ev.target.closest("button[data-group-toggle]");
      if (grpBtn) {
        const grp = state.catalog.groups.find((g) => g.id === grpBtn.dataset.groupToggle);
        if (!grp) return;
        const slugs = grp.specs.map((s) => s.slug);
        const selSet = new Set(state.selectedSlugs);
        const allIn = slugs.every((s) => selSet.has(s));
        if (allIn) {
          state.selectedSlugs = state.selectedSlugs.filter((s) => !slugs.includes(s));
        } else {
          state.selectedSlugs = Array.from(new Set([...state.selectedSlugs, ...slugs]));
        }
        renderIndexSelector();
      }
    });

    $("qb-backdrop").addEventListener("click", closeOverlays);
    $("qb-drawer-close").addEventListener("click", closeOverlays);
    $("qb-modal-close").addEventListener("click", closeOverlays);
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") closeOverlays();
    });

    $("qb-drawer-reset").addEventListener("click", () => {
      if (!state.drawerModel) return;
      state.paramsOverrides[state.drawerModel] = {};
      openParamDrawer(state.drawerModel);
      renderModelCards();
    });
    $("qb-drawer-apply").addEventListener("click", () => {
      try {
        state.paramsOverrides[state.drawerModel] = readDrawerOverrides();
        renderModelCards();
        closeOverlays();
      } catch (err) {
        $("qb-drawer-err").textContent = err.message;
        $("qb-drawer-err").hidden = false;
      }
    });
    $("qb-drawer-apply-run").addEventListener("click", () => {
      try {
        state.paramsOverrides[state.drawerModel] = readDrawerOverrides();
        renderModelCards();
        closeOverlays();
        runBacktest();
      } catch (err) {
        $("qb-drawer-err").textContent = err.message;
        $("qb-drawer-err").hidden = false;
      }
    });

    $("qb-drill-pills").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-drill]");
      if (!btn || !state.result) return;
      state.activeDrillSlug = btn.dataset.drill;
      state.focusedEpIdx = null;
      state.chartZoom = null;
      state.chartDrag = null;
      renderDrilldown(state.result);
    });

    const chartBox = $("qb-chart-box");
    chartBox.addEventListener(
      "wheel",
      (ev) => {
        const svg = ev.target.closest("#qb-chart-svg");
        if (!svg || !chartViewCtx) return;
        ev.preventDefault();
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const relX = ((ev.clientX - rect.left) / rect.width) * chartViewCtx.W;
        const anchorRatio = Math.max(0, Math.min(1, (relX - chartViewCtx.ML) / chartViewCtx.PW));
        const factor = ev.deltaY < 0 ? 0.8 : 1.25;
        zoomChartAt(chartViewCtx, factor, anchorRatio);
      },
      { passive: false }
    );

    chartBox.addEventListener("dblclick", (ev) => {
      if (!ev.target.closest("#qb-chart-svg") || !chartViewCtx || !state.chartZoom) return;
      state.chartZoom = null;
      renderEquityChart(chartViewCtx.item, chartViewCtx.res);
    });

    chartBox.addEventListener("mousedown", (ev) => {
      if (ev.button !== 0 || !ev.target.closest("#qb-chart-svg") || !chartViewCtx || !state.chartZoom) return;
      const svg = $("qb-chart-svg");
      const rect = svg ? svg.getBoundingClientRect() : null;
      if (!rect || !rect.width) return;
      ev.preventDefault();
      state.chartDrag = {
        startClientX: ev.clientX,
        moved: false,
        plotWidthPx: (rect.width * chartViewCtx.PW) / chartViewCtx.W,
        startViewStart: chartViewCtx.viewStart,
        startViewEnd: chartViewCtx.viewEnd,
        viewSpan: chartViewCtx.viewSpan,
        tMinAll: chartViewCtx.tMinAll,
        tMaxAll: chartViewCtx.tMaxAll,
        item: chartViewCtx.item,
        res: chartViewCtx.res,
      };
      if (svg) svg.classList.add("is-dragging");
    });

    window.addEventListener("mousemove", (ev) => {
      const drag = state.chartDrag;
      if (!drag || !drag.plotWidthPx) return;
      const dxPx = ev.clientX - drag.startClientX;
      if (!drag.moved && Math.abs(dxPx) >= 5) drag.moved = true;
      if (!drag.moved) return;
      const dt = -(dxPx / drag.plotWidthPx) * drag.viewSpan;
      let nextStart = drag.startViewStart + dt;
      let nextEnd = drag.startViewEnd + dt;
      if (nextStart < drag.tMinAll) {
        nextStart = drag.tMinAll;
        nextEnd = Math.min(drag.tMaxAll, nextStart + drag.viewSpan);
      }
      if (nextEnd > drag.tMaxAll) {
        nextEnd = drag.tMaxAll;
        nextStart = Math.max(drag.tMinAll, nextEnd - drag.viewSpan);
      }
      state.chartZoom = { startTs: nextStart, endTs: nextEnd };
      renderEquityChart(drag.item, drag.res);
    });

    window.addEventListener("mouseup", () => {
      const drag = state.chartDrag;
      if (!drag) return;
      state.chartDrag = null;
      if (drag.moved) {
        suppressChartClick = true;
        setTimeout(() => {
          suppressChartClick = false;
        }, 0);
      }
      const svg = $("qb-chart-svg");
      if (svg) svg.classList.remove("is-dragging");
    });

    chartBox.addEventListener("click", (ev) => {
      if (suppressChartClick) {
        suppressChartClick = false;
        return;
      }
      const svg = ev.target.closest("#qb-chart-svg");
      if (!svg || !chartViewCtx || !chartViewCtx.showMarkerModel) return;
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return;
      const relX = ((ev.clientX - rect.left) / rect.width) * chartViewCtx.W;
      const ratio = Math.max(0, Math.min(1, (relX - chartViewCtx.ML) / chartViewCtx.PW));
      const clickTs = chartViewCtx.viewStart + ratio * chartViewCtx.viewSpan;

      let chosenEp = null;
      let bestDist = 18;
      for (const e of chartViewCtx.inViewEvents) {
        if (e.ep_idx == null) continue;
        const evTs = chartViewCtx.dateTs[e.x_idx];
        const evX = chartViewCtx.ML + ((evTs - chartViewCtx.viewStart) / chartViewCtx.viewSpan) * chartViewCtx.PW;
        const dist = Math.abs(evX - relX);
        if (dist < bestDist) {
          bestDist = dist;
          chosenEp = e.ep_idx;
        }
      }

      if (chosenEp == null) {
        const epRanges = new Map();
        for (const e of chartViewCtx.allEvents) {
          if (e.ep_idx == null) continue;
          const ts = chartViewCtx.dateTs[e.x_idx];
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
          const endTs = rng.hasClose ? rng.endTs : chartViewCtx.tMaxAll;
          if (clickTs >= rng.startTs && clickTs <= endTs) {
            chosenEp = epIdx;
            break;
          }
        }
      }

      if (chosenEp != null && chosenEp !== state.focusedEpIdx) {
        focusEpisodeOnChart(chartViewCtx.item, chartViewCtx.res, chartViewCtx.markerModel, chosenEp, { panIfZoomed: false });
      }
    });

    $("qb-trade-model-tabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-trade-model]");
      if (!btn || !state.result) return;
      state.activeTradeModel = btn.dataset.tradeModel;
      state.chartMarkerModel = state.activeTradeModel;
      delete state.chartHiddenKeys[state.chartMarkerModel];
      state.focusedEpIdx = null;
      const item = state.result.indices.find((it) => it.slug === state.activeDrillSlug) || state.result.indices[0];
      renderEquityChart(item, state.result);
      renderTradesSection(item, state.result);
    });

    $("qb-trades-table-wrap").addEventListener("click", (ev) => {
      const row = ev.target.closest("tr.qb-trade-row[data-ep-idx]");
      if (!row || !state.result) return;
      const epIdx = Number(row.dataset.epIdx);
      if (!Number.isInteger(epIdx)) return;
      const willFocus = !(state.focusedEpIdx === epIdx && state.chartMarkerModel === state.activeTradeModel);
      state.chartMarkerModel = state.activeTradeModel;
      delete state.chartHiddenKeys[state.chartMarkerModel];
      state.focusedEpIdx = willFocus ? epIdx : null;
      const item = state.result.indices.find((it) => it.slug === state.activeDrillSlug) || state.result.indices[0];
      if (willFocus && state.chartZoom) {
        const epsEvents = ((item.chart && item.chart.events && item.chart.events[state.activeTradeModel]) || []).filter((e) => e.ep_idx === epIdx);
        const datesArr = (item.chart && item.chart.dates) || [];
        if (epsEvents.length && datesArr.length) {
          const tsList = epsEvents.map((e) => Date.parse(`${datesArr[e.x_idx]}T00:00:00Z`)).filter(Number.isFinite);
          const minTs = Math.min(...tsList);
          const maxTs = Math.max(...tsList);
          if (minTs < state.chartZoom.startTs || maxTs > state.chartZoom.endTs) {
            state.chartZoom = null;
          }
        }
      }
      renderEquityChart(item, state.result);
      renderTradesSection(item, state.result);
      if (willFocus) {
        $("qb-chart-box").scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    });

    $("qb-trade-filter-tabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-filter]");
      if (!btn || !state.result) return;
      state.tradeFilter = btn.dataset.filter;
      Array.from($("qb-trade-filter-tabs").children).forEach((el) => {
        el.setAttribute("aria-pressed", String(el.dataset.filter === state.tradeFilter));
      });
      const item = state.result.indices.find((it) => it.slug === state.activeDrillSlug) || state.result.indices[0];
      renderTradesSection(item, state.result);
    });

    $("qb-sens-picker").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-sens-slug]");
      if (!btn || !state.result) return;
      const slug = btn.dataset.sensSlug;
      const cur = state.sensSlugs ? [...state.sensSlugs] : [...state.result.sensitivity.slugs];
      if (cur.includes(slug)) {
        if (cur.length === 1) return;
        state.sensSlugs = cur.filter((s) => s !== slug);
      } else {
        state.sensSlugs = [...cur, slug].slice(-4);
      }
      runBacktest();
    });

    $("qb-matrix-cat-tabs").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-mat-cat]");
      if (!btn || !state.result) return;
      state.matrixCat = btn.dataset.matCat;
      renderMatrix(state.result);
    });

    $("qb-matrix-table-wrap").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-mat-sort]");
      if (!btn || !state.result) return;
      const col = btn.dataset.matSort;
      if (state.matrixSort.col === col) {
        state.matrixSort.dir = state.matrixSort.dir === "desc" ? "asc" : "desc";
      } else {
        state.matrixSort = { col, dir: "desc" };
      }
      renderMatrix(state.result);
    });

    $("qb-export-md").addEventListener("click", exportMarkdown);
    $("qb-export-csv").addEventListener("click", exportCsv);
  }

  async function init() {
    bindEvents();
    try {
      const resp = await fetch("/api/quant-backtest/catalog");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      state.catalog = await resp.json();
      const defs = state.catalog.defaults;
      state.primaryModel = defs.primary_model;
      state.compareModels = [...defs.compare_models];
      state.selectedSlugs = [...defs.selected_slugs];
      const query = new URLSearchParams(location.search);
      const slug = query.get("index"), model = query.get("model");
      if (state.catalog.groups.some(g => g.specs.some(s => s.slug === slug))) {
        state.selectedSlugs = [slug];
        const keys = state.catalog.models.map(m => m.key);
        state.primaryModel = keys.includes(model) ? model : defs.primary_model;
        state.compareModels = keys.filter(k => k !== state.primaryModel);
      }
      $("qb-cost-bps").value = defs.cost_one_way_bps;
      $("qb-cash-pct").value = defs.cash_annual_pct;
      $("qb-oos-start").value = defs.oos_start;
      $("qb-include-benchmark").checked = Boolean(defs.include_benchmark);
      $("qb-run-sensitivity").checked = Boolean(defs.run_sensitivity);
      updateCalibSummary();
      renderModelCards();
      renderIndexSelector();
      await runBacktest();
    } catch (err) {
      $("qb-error-banner").textContent = `加载回测目录失败：${err.message}`;
      $("qb-error-banner").hidden = false;
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
