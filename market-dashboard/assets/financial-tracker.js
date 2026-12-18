(function () {
  var form = document.getElementById("ft-form");
  var input = document.getElementById("ft-query");
  var controls = document.getElementById("ft-controls");
  var statusEl = document.getElementById("ft-status");
  var contentEl = document.getElementById("ft-content");
  var periodSelect = document.getElementById("ft-period-select");
  var hkexSyncBtn = document.getElementById("ft-hkex-sync");
  var exportBtn = document.getElementById("ft-export-csv");
  var editToggleBtn = document.getElementById("ft-edit-toggle");
  var ovBox = document.getElementById("ft-override-box");
  var ovAdj = document.getElementById("ft-ov-adj");
  var ovCapex = document.getElementById("ft-ov-capex");
  var ovSaveBtn = document.getElementById("ft-ov-save");
  var ovMsg = document.getElementById("ft-ov-msg");
  var annBar = document.getElementById("ft-ann-bar");
  var fyBanner = document.getElementById("ft-fy-banner");
  var modeBtns = document.querySelectorAll("[data-mode]");
  var presetBtns = document.querySelectorAll(".ft-preset");

  // 桑基图 DOM 引用
  var sankeySection = document.getElementById("ft-sankey-section");
  var sankeyWrap = document.getElementById("ft-sankey-wrap");
  var sankeySvg = document.getElementById("ft-sankey-svg");
  var sankeyTip = document.getElementById("ft-sankey-tip");
  var sankeyMeta = document.getElementById("ft-sankey-meta");
  var sankeyYoYBtn = document.getElementById("ft-sankey-yoy");
  var sankeyViewSelect = document.getElementById("ft-sankey-view");
  var sankeyTimeline = document.getElementById("ft-sankey-timeline");
  var sankeyMarks = document.getElementById("ft-sankey-marks");
  var sankeySlider = document.getElementById("ft-sankey-slider");
  var sankeyTicks = document.getElementById("ft-sankey-ticks");
  var sankeyPlayBtn = document.getElementById("ft-sankey-play");
  var sankeyPrevBtn = document.getElementById("ft-sankey-prev");
  var sankeyNextBtn = document.getElementById("ft-sankey-next");
  var sankeyHint = document.getElementById("ft-sankey-hint");

  var DEFAULT_SK_HINT = "拖动时间轴、点击刻度或点击播放，动态追踪各期利润衰减路径（悬停节点/流带查看明细）";
  var state = { query: "小米集团", mode: "quarterly", period: "", payload: null };
  var skState = { views: {}, viewKey: "latest", series: [], index: 0, timer: null, currency: "人民币", market: "", showYoY: false };

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function changeClass(val) {
    if (val === null || val === undefined || isNaN(val)) return "muted";
    if (val > 0) return "up";
    if (val < 0) return "down";
    return "";
  }

  function fmtHistVal(v, isRatio) {
    if (v === null || v === undefined || isNaN(v)) return '<span class="muted">N/A</span>';
    return isRatio ? Number(v).toFixed(2) + "%" : Number(v).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function setStatus(msg, isError) {
    statusEl.textContent = msg;
    statusEl.className = "ft-status" + (isError ? " error" : "");
    statusEl.hidden = false;
  }

  function renderPayload(data) {
    state.payload = data;
    state.mode = data.mode;
    state.period = data.selected_period.id;

    document.getElementById("ft-stock-name").textContent = data.name;
    document.getElementById("ft-stock-code").textContent = data.secucode;
    document.getElementById("ft-stock-meta").textContent =
      (data.market === "US" ? "美股" : (data.market === "HK" ? "港股" : "A股")) +
      " · 币种：" + data.currency +
      " · 单位：亿原币 · 更新于 " + data.updated_at;
    controls.hidden = false;

    modeBtns.forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-mode") === data.mode));
    });

    periodSelect.innerHTML = data.available_periods
      .map(function (p) {
        var sel = p.id === data.selected_period.id ? " selected" : "";
        return '<option value="' + esc(p.id) + '"' + sel + ">" + esc(p.label) + " (" + esc(p.report_date) + ")</option>";
      })
      .join("");

    // KPI 摘要卡片
    var t2Map = {};
    data.table2.forEach(function (r) { t2Map[r.key] = r; });
    var kpiKeys = [
      { key: "revenue", title: "营业收入（亿元）" },
      { key: "gross_margin", title: "毛利率" },
      { key: "core_profit", title: "核心利润（亿元）" },
      { key: "net_profit", title: "净利润（亿元）" },
      { key: "free_cash_flow", title: "自由现金流（亿元）" }
    ];
    document.getElementById("ft-kpis").innerHTML = kpiKeys.map(function (item) {
      var r = t2Map[item.key] || {};
      var yoy = r.yoy_change || { display: "N/A", value: null };
      var qoq = r.qoq_change || { display: "N/A", value: null };
      return (
        '<div class="ft-kpi">' +
        "<small>" + esc(item.title) + "</small>" +
        '<div class="v">' + esc(r.current_display || "N/A") + "</div>" +
        '<div class="d">同比 <span class="' + changeClass(yoy.value) + '">' + esc(yoy.display) + "</span>" +
        (data.mode === "quarterly"
          ? ' · 环比 <span class="' + changeClass(qoq.value) + '">' + esc(qoq.display) + "</span>"
          : "") +
        "</div></div>"
      );
    }).join("");

    // 表格 1
    var curLabel = data.selected_period.label;
    document.getElementById("ft-t1-title").textContent = "表格 1：" + curLabel + " 财务指标与占营收百分比";
    document.getElementById("ft-t1-col").textContent = curLabel + "（亿元 / %）";
    document.getElementById("ft-t1-body").innerHTML = data.table1.map(function (r) {
      var cls = (r.bold ? "row-bold " : "") + (r.indent ? "row-sub" : "");
      var valCls = r.display === "N/A" ? "num muted" : "num";
      var pctCls = r.pct_of_revenue_display === "N/A" || r.pct_of_revenue_display === "-" ? "num muted" : "num";
      return (
        '<tr class="' + cls + '">' +
        "<td>" + esc(r.label) + "</td>" +
        '<td class="' + valCls + '">' + esc(r.display) + "</td>" +
        '<td class="' + pctCls + '">' + esc(r.pct_of_revenue_display) + "</td>" +
        "</tr>"
      );
    }).join("");

    // 表格 2
    document.getElementById("ft-t2-title").textContent = "表格 2：" + curLabel + " 同比与环比财务对比";
    document.getElementById("ft-t2-cur").textContent = curLabel;
    document.getElementById("ft-t2-yoy").textContent = data.yoy_period ? "同比期 (" + data.yoy_period.label + ")" : "去年同期";
    document.getElementById("ft-t2-qoq").textContent = data.qoq_period ? "环比期 (" + data.qoq_period.label + ")" : "上季度";
    document.getElementById("ft-t2-body").innerHTML = data.table2.map(function (r) {
      var cls = (r.bold ? "row-bold " : "") + (r.indent ? "row-sub" : "");
      return (
        '<tr class="' + cls + '">' +
        "<td>" + esc(r.label) + "</td>" +
        '<td class="num' + (r.current_display === "N/A" ? " muted" : "") + '">' + esc(r.current_display) + "</td>" +
        '<td class="num' + (r.yoy_base_display === "N/A" ? " muted" : "") + '">' + esc(r.yoy_base_display) + "</td>" +
        '<td class="num ' + changeClass(r.yoy_change.value) + '">' + esc(r.yoy_change.display) + "</td>" +
        '<td class="num' + (r.qoq_base_display === "N/A" ? " muted" : "") + '">' + esc(r.qoq_base_display) + "</td>" +
        '<td class="num ' + changeClass(r.qoq_change.value) + '">' + esc(r.qoq_change.display) + "</td>" +
        "</tr>"
      );
    }).join("");

    // 业绩分析
    document.getElementById("ft-analysis").innerHTML = data.analysis.map(function (a) {
      return '<div class="ft-analysis-item"><b>' + esc(a.title) + "：</b>" + esc(a.detail) + "</div>";
    }).join("");

    // 收支拆解 · 利润流转桑基图
    initSankey(data);

    // 海豚投研风格多季度 Earnings Wrapup 宽表
    var wu = data.wrapup || { columns: [], sections: [] };
    document.getElementById("ft-wrapup-banner").textContent =
      data.name + " (" + data.secucode + ") Earnings Wrapup · 财报跟踪总览";
    document.getElementById("ft-wrapup-unit").textContent =
      "(单位：亿元 · 币种：" + data.currency + " · 灰底=去年同期 · 暖橙底=当前季，点击表头季度列可切换)";

    function fmtWuCell(v, kind) {
      if (v === null || v === undefined || isNaN(v)) return '<span class="muted">N/A</span>';
      if (kind === "sub_pct" || kind === "ratio") return Number(v).toFixed(1) + "%";
      return Number(v).toLocaleString("zh-CN", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    }
    function gapTd(summary) {
      if (!summary || summary.value === null || summary.value === undefined) {
        return '<td class="col-gap-na">' + (summary ? esc(summary.display) : "") + "</td>";
      }
      var cls = summary.value > 0 ? "col-gap-pos" : (summary.value < 0 ? "col-gap-neg" : "col-gap-na");
      return '<td class="' + cls + '">' + esc(summary.display) + "</td>";
    }

    var wuHead =
      '<thead><tr><th class="col-left">板块</th><th class="col-left">指标项目</th>' +
      wu.columns.map(function (c) {
        var cls = "col-click" + (c.is_current ? " col-cur" : (c.is_yoy ? " col-yoy" : ""));
        var fySub = c.fiscal_label ? '<span class="col-fy-sub">' + esc(c.fiscal_label) + "</span>" : "";
        return '<th class="' + cls + '" data-pick-period="' + esc(c.id) + '" title="点击切换至 ' + esc(c.full_label) + '">' + esc(c.label) + fySub + "</th>";
      }).join("") +
      "<th>同比 YoY</th>" +
      (data.mode === "quarterly" ? "<th>环比 QoQ</th>" : "") +
      "</tr></thead>";

    var wuBodyParts = [];
    wu.sections.forEach(function (sec) {
      var rows = sec.rows || [];
      rows.forEach(function (row, idx) {
        var trCls = (idx === 0 ? "wu-sec-start " : "") + (row.sub ? "wu-sub" : (row.bold ? "wu-bold" : ""));
        var groupCell = idx === 0
          ? '<td class="col-group" rowspan="' + rows.length + '">' + esc(sec.group) + "<small>" + esc(sec.group_cn) + "</small></td>"
          : "";
        var valsHtml = row.values.map(function (v, ci) {
          var col = wu.columns[ci] || {};
          var tdCls = "num col-val" + (col.is_current ? " col-cur" : (col.is_yoy ? " col-yoy" : ""));
          return '<td class="' + tdCls + '">' + fmtWuCell(v, row.kind) + "</td>";
        }).join("");
        wuBodyParts.push(
          '<tr class="' + trCls + '">' +
          groupCell +
          '<td class="col-metric">' + esc(row.label) + "</td>" +
          valsHtml +
          gapTd(row.yoy_summary) +
          (data.mode === "quarterly" ? gapTd(row.qoq_summary) : "") +
          "</tr>"
        );
      });
    });

    var wuTable = document.getElementById("ft-wrapup-table");
    wuTable.innerHTML = wuHead + "<tbody>" + wuBodyParts.join("") + "</tbody>";
    wuTable.querySelectorAll("[data-pick-period]").forEach(function (th) {
      th.addEventListener("click", function () {
        var pid = th.getAttribute("data-pick-period");
        if (pid && pid !== state.period) {
          state.period = pid;
          loadData(state.query, state.mode, pid);
        }
      });
    });

    var hasSeg = wu.sections.some(function (s) { return s.group === "Segment"; });
    var hasAnn = Array.isArray(data.announcements) && data.announcements.length > 0;
    document.getElementById("ft-wrapup-note").textContent =
      (hasSeg
        ? "已自动加载利润表、现金流量表及分业务/分地区主营构成。"
        : data.market === "US"
          ? "暂无通过营收校验的分业务数据，可点击拉取 SEC 公告补充。"
        : hasAnn
          ? "已自动融合东财标准财报 + 港交所披露易（HKEXnews）官方业绩公告 PDF 解析（自动提取 Non-IFRS 经调整净利润与资本开支并本地缓存）。"
          : "已加载标准利润表与现金流量表全量季度数据，未披露项均标注 N/A。") +
      " 提示：点击任意季度列头即可切换对比基准，或点击「补充/微调本期」本地保存自定义数值。";

    // 官方业绩公告快捷链接（按市场类型区分：港股→港交所 PDF，美股→SEC EDGAR 8-K/6-K）
    if (hasAnn) {
      var annPrefix = data.market === "US" ? "SEC 官方 8-K/6-K 业绩公告：" : "港交所官方业绩公告 PDF：";
      annBar.innerHTML =
        "<span>" + annPrefix + "</span>" +
        data.announcements.slice(0, 6).map(function (a) {
          return '<a href="' + esc(a.url) + '" target="_blank" rel="noopener" style="padding:2px 8px;border-radius:999px;background:#eef4ff;color:#1d4ed8;text-decoration:none;border:1px solid #cdd9f0">' + esc(a.period_id) + " 原公告 ↗</a>";
        }).join("");
      annBar.style.display = "flex";
      annBar.hidden = false;
    } else {
      annBar.innerHTML = "";
      annBar.style.display = "none";
      annBar.hidden = true;
    }

    if (fyBanner) {
      if (data.fiscal_year_note) {
        fyBanner.textContent = data.fiscal_year_note;
        fyBanner.hidden = false;
      } else {
        fyBanner.textContent = "";
        fyBanner.hidden = true;
      }
    }

    // 同步当前季微调输入框 & 按市场类型切换官方公告补充按钮状态（HK→港交所PDF，US→SEC 8-K/6-K）
    var t1Map = {};
    data.table1.forEach(function (r) { t1Map[r.key] = r.value; });
    var hkMeta = data.hkex_meta || {};
    if (hkexSyncBtn) {
      if (data.market === "HK" || data.market === "US") {
        var isUS = data.market === "US";
        var srcName = isUS ? "SEC公告" : "港交所PDF";
        var missingKey = isUS
          ? (t1Map.adjusted_net_profit == null || t1Map.adjusted_ebit == null)
          : (t1Map.adjusted_net_profit == null || t1Map.capex == null || t1Map.free_cash_flow == null);
        hkexSyncBtn.hidden = false;
        hkexSyncBtn.disabled = false;
        if (isUS && !hasSeg) {
          hkexSyncBtn.style.background = "#ea580c";
          hkexSyncBtn.textContent = "补充分业务数据 · 拉取 SEC 公告";
        } else if (missingKey && !hkMeta.synced) {
          hkexSyncBtn.style.background = "#ea580c";
          hkexSyncBtn.textContent = isUS ? "缺失Non-GAAP · 拉取SEC公告补充" : "缺失数据 · 拉取港交所PDF补充";
        } else if (missingKey && hkMeta.synced) {
          hkexSyncBtn.style.background = "#475569";
          hkexSyncBtn.textContent = "已解析" + srcName + " · 部分指标未披露（重拉）";
        } else {
          hkexSyncBtn.style.background = "#0f766e";
          hkexSyncBtn.textContent = "已同步" + srcName + " · 重新拉取";
        }
      } else {
        hkexSyncBtn.hidden = true;
      }
    }
    document.getElementById("ft-ov-title").textContent = "补充/微调 " + data.selected_period.label + " 数据（亿元，留空清除覆盖）：";
    ovAdj.value = t1Map.adjusted_net_profit != null ? t1Map.adjusted_net_profit : "";
    ovCapex.value = t1Map.capex != null ? t1Map.capex : "";
    ovMsg.textContent = "";

    if (hkMeta.just_synced) {
      var srcLabel = data.market === "US" ? "SEC EDGAR 官方 8-K/6-K 公告" : "港交所官方业绩公告 PDF";
      var msg =
        srcLabel + "同步完成（解析 " + (hkMeta.ann_count || 0) + " 份公告）：当前视图共 " +
        (hkMeta.total_periods || 0) + " 期，已填充 " + (hkMeta.adj_filled || 0) + " 期经调整净利润、" +
        (hkMeta.capex_filled || 0) + " 期资本开支。";
      if (data.market === "HK" && t1Map.capex == null && data.mode === "quarterly") {
        msg += " 提示：该公司季报未单独披露单季资本开支（CapEx），可点击上方「累计报告期」查看中报/年报资本开支与自由现金流，或点「补充/微调本期」手工录入。";
      }
      setStatus(msg, false);
    } else {
      statusEl.hidden = true;
    }
    contentEl.hidden = false;
  }

  function loadData(query, mode, period, hkexSync) {
    stopSankeyPlay();
    if (!hkexSync && annBar) {
      annBar.innerHTML = "";
      annBar.style.display = "none";
      annBar.hidden = true;
    }
    var isCurrentUS = !!(state.payload && state.payload.market === "US");
    setStatus(
      hkexSync
        ? (isCurrentUS
            ? "正在从 SEC EDGAR 拉取并解析「" + query + "」近 3 年的 8-K、6-K、10-Q 和 10-K 公告，完成后自动缓存…"
            : "正在从港交所披露易拉取并解析「" + query + "」近 3 年官方业绩公告 PDF（约 10~25 秒，完成后自动缓存）…")
        : "正在拉取「" + query + "」近 3 年财报数据并计算指标…",
      false
    );
    var url = "/api/financial-tracker?q=" + encodeURIComponent(query) + "&mode=" + encodeURIComponent(mode || "quarterly");
    if (period) url += "&period=" + encodeURIComponent(period);
    if (hkexSync) url += "&hkex_sync=1";
    fetch(url)
      .then(function (resp) { return resp.json().then(function (j) { return { ok: resp.ok, body: j }; }); })
      .then(function (res) {
        if (!res.ok) {
          contentEl.hidden = true;
          setStatus(res.body.error || "财报数据获取失败，请检查代码后重试。", true);
          return;
        }
        renderPayload(res.body);
        var nextUrl = window.location.pathname + "?q=" + encodeURIComponent(query);
        window.history.replaceState(null, "", nextUrl);
      })
      .catch(function (err) {
        contentEl.hidden = true;
        setStatus("网络请求失败：" + err.message, true);
      });
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var q = (input.value || "").trim();
    if (!q) return;
    state.query = q;
    state.period = "";
    loadData(state.query, state.mode, "");
  });

  presetBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      var q = btn.getAttribute("data-q");
      input.value = q;
      state.query = q;
      state.period = "";
      loadData(state.query, state.mode, "");
    });
  });

  modeBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      var m = btn.getAttribute("data-mode");
      if (m === state.mode) return;
      state.mode = m;
      state.period = "";
      loadData(state.query, state.mode, "");
    });
  });

  periodSelect.addEventListener("change", function () {
    state.period = periodSelect.value;
    loadData(state.query, state.mode, state.period);
  });

  if (hkexSyncBtn) {
    hkexSyncBtn.addEventListener("click", function () {
      if (!state.query) return;
      var isUS = !!(state.payload && state.payload.market === "US");
      hkexSyncBtn.disabled = true;
      hkexSyncBtn.textContent = isUS ? "正在拉取解析 SEC 公告…" : "正在拉取解析 PDF…";
      loadData(state.query, state.mode, state.period, true);
    });
  }

  if (editToggleBtn) {
    editToggleBtn.addEventListener("click", function () {
      ovBox.hidden = !ovBox.hidden;
    });
  }

  if (ovSaveBtn) {
    ovSaveBtn.addEventListener("click", function () {
      if (!state.payload) return;
      ovMsg.textContent = "保存中…";
      fetch("/api/financial-tracker/override", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          secucode: state.payload.secucode,
          period_id: state.payload.selected_period.id,
          fields: {
            adjusted_net_profit: ovAdj.value === "" ? null : Number(ovAdj.value),
            capex: ovCapex.value === "" ? null : Number(ovCapex.value)
          }
        })
      })
        .then(function (r) { return r.json(); })
        .then(function (res) {
          if (!res.ok) { ovMsg.textContent = res.error || "保存失败"; return; }
          ovMsg.textContent = "已保存，正在刷新…";
          loadData(state.query, state.mode, state.period);
        })
        .catch(function () { ovMsg.textContent = "请求失败"; });
    });
  }

  exportBtn.addEventListener("click", function () {
    if (!state.payload) return;
    var d = state.payload;
    var headers = ["指标", d.selected_period.label, "占营收比", d.yoy_period ? d.yoy_period.label : "去年同期", "同比变化", d.qoq_period ? d.qoq_period.label : "上季度", "环比变化"];
    var lines = [headers.join(",")];
    for (var i = 0; i < d.table2.length; i++) {
      var r1 = d.table1[i], r2 = d.table2[i];
      lines.push([
        '"' + r2.label.replace(/"/g, '""') + '"',
        r2.current_display.replace(/,/g, ""),
        r1.pct_of_revenue_display,
        r2.yoy_base_display.replace(/,/g, ""),
        r2.yoy_change.display,
        r2.qoq_base_display.replace(/,/g, ""),
        r2.qoq_change.display
      ].join(","));
    }
    var blob = new Blob(["\ufeff" + lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = d.secucode + "_" + d.selected_period.id + "_financials.csv";
    a.click();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  });

  // ================== 收支拆解 · 利润流转桑基图渲染引擎 ==================
  var SK_COLORS = {
    income: { fill: "#f59e0b", text: "#d97706", ribbon: "#f59e0b" },
    expense: { fill: "#3b82f6", text: "#2563eb", ribbon: "#3b82f6" },
    profit: { fill: "#f43f5e", text: "#e11d48", ribbon: "#f43f5e" },
    loss: { fill: "#9f1239", text: "#9f1239", ribbon: "#f43f5e" }
  };

  var SK_PLAY_ICON = '<svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4 2.5v11l10-5.5z"/></svg>';
  var SK_PAUSE_ICON = '<svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><rect x="3.5" y="2.5" width="3.2" height="11" rx="0.8"/><rect x="9.3" y="2.5" width="3.2" height="11" rx="0.8"/></svg>';

  function skUnitShort(currency) {
    if (!currency) return "亿";
    if (currency.indexOf("美元") >= 0 || currency === "USD") return "亿美元";
    if (currency.indexOf("港元") >= 0 || currency.indexOf("港币") >= 0 || currency === "HKD") return "亿港元";
    return "亿";
  }

  function skFmtAmt(val, currency) {
    if (val == null || isNaN(val)) return "N/A";
    var num = Number(val);
    var u = skUnitShort(currency);
    if (u === "亿" && Math.abs(num) > 0 && Math.abs(num) < 1) {
      return (num * 10000).toFixed(2) + "万";
    }
    return num.toFixed(2) + u;
  }

  function skValColor(val, kind) {
    if (val != null && Number(val) < 0) return "#1e293b";
    return (SK_COLORS[kind] || SK_COLORS.profit).text;
  }

  function skTrunc(str, maxLen) {
    var s = String(str || "");
    return s.length > maxLen ? s.slice(0, maxLen - 1) + "…" : s;
  }

  function stopSankeyPlay() {
    if (skState.timer) {
      clearInterval(skState.timer);
      skState.timer = null;
    }
    if (sankeyPlayBtn) {
      sankeyPlayBtn.innerHTML = SK_PLAY_ICON;
      sankeyPlayBtn.title = "自动轮播各期利润流转";
    }
  }

  function toggleSankeyPlay() {
    if (!skState.series || skState.series.length <= 1) return;
    if (skState.timer) {
      stopSankeyPlay();
      return;
    }
    if (skState.index >= skState.series.length - 1) {
      skState.index = 0;
      renderSankeyAt(skState.index);
    }
    if (sankeyPlayBtn) {
      sankeyPlayBtn.innerHTML = SK_PAUSE_ICON;
      sankeyPlayBtn.title = "暂停轮播";
    }
    skState.timer = setInterval(function () {
      if (skState.index < skState.series.length - 1) {
        skState.index += 1;
        renderSankeyAt(skState.index);
      } else {
        stopSankeyPlay();
      }
    }, 1450);
  }

  function skBezierRibbon(x0, y0Top, y0Bot, x1, y1Top, y1Bot) {
    var cx = (x0 + x1) / 2;
    return (
      "M " + x0.toFixed(1) + " " + y0Top.toFixed(1) +
      " C " + cx.toFixed(1) + " " + y0Top.toFixed(1) + ", " + cx.toFixed(1) + " " + y1Top.toFixed(1) + ", " + x1.toFixed(1) + " " + y1Top.toFixed(1) +
      " L " + x1.toFixed(1) + " " + y1Bot.toFixed(1) +
      " C " + cx.toFixed(1) + " " + y1Bot.toFixed(1) + ", " + cx.toFixed(1) + " " + y0Bot.toFixed(1) + ", " + x0.toFixed(1) + " " + y0Bot.toFixed(1) +
      " Z"
    );
  }

  function renderSankeySvg(item, currency) {
    if (!sankeySvg) return;
    var W = 1160;
    var H = 440;
    sankeySvg.setAttribute("viewBox", "0 0 " + W + " " + H);

    var rev = item && item.revenue != null ? Number(item.revenue) : null;
    if (!rev || rev <= 0) {
      sankeySvg.innerHTML =
        '<text x="' + (W / 2) + '" y="' + (H / 2) + '" text-anchor="middle" fill="#94a3b8" font-size="14">当期暂无有效营业收入数据，无法绘制利润流转桑基图</text>';
      return;
    }

    var segs = Array.isArray(item.segments) && item.segments.length >= 2 ? item.segments : [];
    var hasSegs = segs.length >= 2;
    var gp = item.gross_profit != null ? Number(item.gross_profit) : null;
    var cost = item.cost_of_revenue != null ? Number(item.cost_of_revenue) : (gp != null ? rev - gp : null);
    var op = item.operating_profit != null ? Number(item.operating_profit) : null;
    var opex = item.opex != null ? Number(item.opex) : null;
    var ebt = item.ebt != null ? Number(item.ebt) : null;
    var np = item.net_profit != null ? Number(item.net_profit) : null;
    var parentNp = item.parent_net_profit != null ? Number(item.parent_net_profit) : np;
    var minority = item.minority_interest != null ? Number(item.minority_interest) : (np != null && parentNp != null ? np - parentNp : null);
    var taxReported = item.income_tax != null ? Number(item.income_tax) : (ebt != null && np != null ? ebt - np : null);

    var showMinorityStage =
      np != null && parentNp != null && minority != null && Math.abs(minority) >= Math.max(0.05, rev * 0.0008);

    // 确定激活的主路径列数（营收 -> 毛利 -> 经营利润 -> 税前利润 -> 税后利润 [-> 归母净利润]）
    var mainStages = ["rev"];
    if (gp != null) mainStages.push("gp");
    if (op != null) mainStages.push("op");
    if (ebt != null) mainStages.push("ebt");
    if (np != null) mainStages.push("np");
    if (showMinorityStage) mainStages.push("parent");

    var colKeys = (hasSegs ? ["seg"] : []).concat(mainStages);
    var showYoY = !!skState.showYoY;
    var yoyMap = item.yoy || {};
    var padLeft = hasSegs ? (showYoY ? 218 : 178) : 48;
    var padRight = showYoY ? 200 : 158;
    var usableW = W - padLeft - padRight;
    var nCols = colKeys.length;
    var colX = {};
    for (var ci = 0; ci < nCols; ci++) {
      colX[colKeys[ci]] = nCols > 1 ? padLeft + (usableW * ci) / (nCols - 1) : padLeft + usableW / 2;
    }

    // 垂直比例尺：保证最高节点（营收或非经营收益叠加后）稳妥落在 185~205px 之间
    var maxVal = Math.max(
      rev,
      gp != null && gp > 0 ? gp : 0,
      op != null && op > 0 ? op : 0,
      ebt != null && ebt > 0 ? ebt : 0,
      np != null && np > 0 ? np : 0
    );
    var scale = 192 / maxVal;
    var minBarH = 4;
    var LOSS_H = 3;
    function barH(v) {
      return Math.max(Math.abs(v) * scale, minBarH);
    }

    var nodeW = 16;
    var revW = 22;
    var baseLineY = 326; // 主利润路径的底部基线（与参考图平齐）
    var hRev = barH(rev);
    var yRevBot = baseLineY;
    var yRevTop = yRevBot - hRev;

    var nodes = [];
    var ribbons = [];
    var labels = [];
    var extraMarkup = [];

    function pctStr(v) {
      return (v / rev * 100).toFixed(2) + "%";
    }

    function fmtYoYText(v) {
      if (v == null || isNaN(v)) return "";
      var num = Number(v);
      return (num > 0 ? "+" : "") + num.toFixed(2) + "%";
    }

    function yoyColor(v) {
      if (v == null || isNaN(v)) return "#64748b";
      if (Number(v) > 0) return "#e11d48";
      if (Number(v) < 0) return "#16a34a";
      return "#64748b";
    }

    function yoyTspan(v, sz) {
      if (!showYoY || v == null || isNaN(v)) return "";
      return ' <tspan fill="' + yoyColor(v) + '" font-size="' + (sz || 11.5) + '" font-weight="650">' + esc(fmtYoYText(v)) + "</tspan>";
    }

    function addNode(id, x, y, w, h, kind, title, val, subLines, yoyVal) {
      nodes.push({
        id: id, x: x, y: y, w: w, h: h, kind: kind,
        title: title, val: val, pct: pctStr(val), yoy: yoyVal != null ? yoyVal : null, subLines: subLines || []
      });
    }

    function addRibbon(fromId, toId, x0, y0a, y0b, x1, y1a, y1b, kind, title, val, subLines) {
      ribbons.push({
        from: fromId, to: toId,
        d: skBezierRibbon(x0, y0a, y0b, x1, y1a, y1b),
        kind: kind, title: title, val: val, pct: pctStr(val), subLines: subLines || []
      });
    }

    function addThinRibbon(fromId, toId, x0, y0Mid, x1, y1Mid, kind, title, val, subLines) {
      addRibbon(fromId, toId, x0, y0Mid - 1.3, y0Mid + 1.3, x1, y1Mid - 1.3, y1Mid + 1.3, kind, title, val, subLines);
    }

    function addLabel(x, y, anchor, name, valText, color, opts) {
      opts = opts || {};
      labels.push({
        x: x, y: y, anchor: anchor, name: name, valText: valText,
        color: color, bold: opts.bold !== false, subText: opts.subText || "",
        halo: opts.halo !== false, fontSize: opts.fontSize || 13,
        yoy: opts.yoy != null ? opts.yoy : null
      });
    }

    // 1. 营业收入中枢柱
    var xRev = colX["rev"];
    addNode("rev", xRev, yRevTop, revW, hRev, "income", "营业收入", rev, [
      "报告期：" + item.label + " (" + item.report_date + ")",
      "作为 100% 利润流转起点"
    ], yoyMap.revenue);
    // 营业收入上方标题（无左侧分业务时左对齐中枢柱，避免文本居中超出左边界被裁切）
    var revHdrAnchor = hasSegs || xRev >= 120 ? "middle" : "start";
    var revHdrX = revHdrAnchor === "middle" ? (xRev + revW / 2) : xRev;
    var revHdrFont = (!hasSegs && showYoY) ? 14 : 15.5;
    var revHdrHalo = ' paint-order="stroke" stroke="rgba(255,255,255,0.94)" stroke-width="3.8" stroke-linejoin="round"';
    extraMarkup.push(
      '<g pointer-events="none">' +
      '<text x="' + revHdrX.toFixed(1) + '" y="' + (yRevTop - 32).toFixed(1) + '" text-anchor="' + revHdrAnchor + '" fill="#64748b" font-size="12.5" font-weight="600"' + revHdrHalo + ">" + esc(item.header_label || item.tick_label || item.label) + "</text>" +
      '<text x="' + revHdrX.toFixed(1) + '" y="' + (yRevTop - 12).toFixed(1) + '" text-anchor="' + revHdrAnchor + '" fill="#0f172a" font-size="' + revHdrFont + '" font-weight="750"' + revHdrHalo + ">营业收入 <tspan fill=\"" + SK_COLORS.income.text + '">' + esc(skFmtAmt(rev, currency)) + "</tspan>" + yoyTspan(yoyMap.revenue, revHdrFont - 2) + "</text>" +
      "</g>"
    );

    // 0. 分业务收入（左侧，当期具备口径一致的分业务数据时渲染）
    if (hasSegs) {
      var xSeg = colX["seg"];
      var segSum = segs.reduce(function (acc, s) { return acc + Number(s.revenue || 0); }, 0);
      var segGap = segs.length > 4 ? 14 : 20;
      var segHeights = segs.map(function (s) {
        return Math.max((Number(s.revenue) / segSum) * hRev, minBarH);
      });
      var totalSegH = segHeights.reduce(function (a, b) { return a + b; }, 0) + segGap * (segs.length - 1);
      var curSegY = (yRevTop + yRevBot) / 2 - totalSegH / 2;
      if (curSegY < 46) curSegY = 46;
      var revInCursor = yRevTop;
      var prevSegLabelY = -999;

      segs.forEach(function (s, idx) {
        var sh = segHeights[idx];
        var shareH = (Number(s.revenue) / segSum) * hRev;
        var segId = "seg_" + idx;
        addNode(segId, xSeg, curSegY, nodeW, sh, "income", s.name, s.revenue, [
          "分业务收入占比：" + (s.pct != null ? s.pct.toFixed(2) + "%" : pctStr(s.revenue))
        ], s.yoy);
        addRibbon(
          segId, "rev",
          xSeg + nodeW, curSegY, curSegY + sh,
          xRev, revInCursor, revInCursor + shareH,
          "income", s.name + " → 营业收入", s.revenue,
          ["占总营收：" + pctStr(s.revenue)]
        );
        var ly = curSegY + sh / 2;
        if (ly - prevSegLabelY < 32) ly = prevSegLabelY + 32;
        prevSegLabelY = ly;
        addLabel(xSeg - 10, ly, "end", skTrunc(s.name, 11), skFmtAmt(s.revenue, currency), SK_COLORS.income.text, { fontSize: 12.5, yoy: s.yoy });
        revInCursor += shareH;
        curSegY += sh + segGap;
      });
    }

    var prevNode = { id: "rev", xRight: xRev + revW, yTop: yRevTop, yBot: yRevBot, val: rev, isNeg: false };

    // 2. 营业成本 + 毛利（亏损时延续为细线节点，全流程不断裂）
    if (gp != null && colX["gp"] != null) {
      var xGp = colX["gp"];
      var effCost = Math.max(rev - gp, 0);
      if (gp > 0) {
        var hGp = barH(gp);
        var yGpBot = baseLineY;
        var yGpTop = yGpBot - hGp;
        var revSplitY = yRevTop + (effCost / rev) * hRev;

        if (effCost > Math.max(rev * 0.002, 0.01)) {
          var hCost = barH(effCost);
          var yCostBot = Math.min(yGpTop - 34, yRevTop + hCost - 18);
          var yCostTop = Math.max(46, yCostBot - hCost);
          yCostBot = yCostTop + hCost;
          addNode("cost", xGp, yCostTop, nodeW, hCost, "expense", "销售成本", effCost, [
            "成本率：" + pctStr(effCost)
          ], yoyMap.cost_of_revenue);
          addRibbon("rev", "cost", xRev + revW, yRevTop, revSplitY, xGp, yCostTop, yCostBot, "expense", "营业收入 → 销售成本", effCost, [
            "占营收：" + pctStr(effCost)
          ]);
          addLabel(xGp + nodeW + 8, (yCostTop + yCostBot) / 2, "start", "销售成本", skFmtAmt(effCost, currency), SK_COLORS.expense.text, { fontSize: 12.5, yoy: yoyMap.cost_of_revenue });
        }

        addNode("gp", xGp, yGpTop, nodeW, hGp, "profit", "毛利", gp, [
          "毛利率：" + pctStr(gp)
        ], yoyMap.gross_profit);
        addRibbon("rev", "gp", xRev + revW, revSplitY, yRevBot, xGp, yGpTop, yGpBot, "profit", "营业收入 → 毛利", gp, [
          "毛利率：" + pctStr(gp)
        ]);
        addLabel(xGp + nodeW + 8, yGpTop + hGp * 0.56, "start", "毛利", skFmtAmt(gp, currency), SK_COLORS.profit.text, { fontSize: 13, yoy: yoyMap.gross_profit });
        prevNode = { id: "gp", xRight: xGp + nodeW, yTop: yGpTop, yBot: yGpBot, val: gp, isNeg: false };
      } else {
        // 负毛利：成本流向顶部蓝柱，毛利以细红线节点继续流向下一级
        var costVal = cost != null ? cost : rev - gp;
        var hCostNeg = Math.min(barH(costVal), 165);
        var yCNTop = 48;
        var yCNBot = yCNTop + hCostNeg;
        addNode("cost", xGp, yCNTop, nodeW, hCostNeg, "expense", "销售成本", costVal, [
          "成本率：" + pctStr(costVal)
        ], yoyMap.cost_of_revenue);
        addRibbon("rev", "cost", xRev + revW, yRevTop, yRevBot - 3, xGp, yCNTop, yCNBot, "expense", "营业收入 → 销售成本", costVal, [
          "成本率：" + pctStr(costVal)
        ]);
        addLabel(xGp + nodeW + 8, (yCNTop + yCNBot) / 2, "start", "销售成本", skFmtAmt(costVal, currency), SK_COLORS.expense.text, { fontSize: 12.5, yoy: yoyMap.cost_of_revenue });

        var yGpMid = baseLineY - 24;
        addNode("gp", xGp, yGpMid - LOSS_H / 2, nodeW, LOSS_H, "profit", "毛利", gp, [
          "毛利率：" + pctStr(gp) + "（本期毛利为负）"
        ], yoyMap.gross_profit);
        addThinRibbon("rev", "gp", xRev + revW, yRevBot - 1.5, xGp, yGpMid, "profit", "营业收入 → 毛利（负值）", gp, []);
        addLabel(xGp + nodeW + 8, yGpMid, "start", "毛利", skFmtAmt(gp, currency), skValColor(gp, "profit"), { fontSize: 13, yoy: yoyMap.gross_profit });
        prevNode = { id: "gp", xRight: xGp + nodeW, yTop: yGpMid - LOSS_H / 2, yBot: yGpMid + LOSS_H / 2, val: gp, isNeg: true };
      }
    }

    // 组装期间费用明细提示
    function buildOpexSubs(outVal) {
      var subs = [];
      if (item.rd_expense != null) subs.push("研发费用：" + skFmtAmt(item.rd_expense, currency) + "（" + pctStr(item.rd_expense) + "）");
      if (item.sales_expense != null) subs.push("销售费用：" + skFmtAmt(item.sales_expense, currency) + "（" + pctStr(item.sales_expense) + "）");
      if (item.admin_expense != null) subs.push("一般行政：" + skFmtAmt(item.admin_expense, currency) + "（" + pctStr(item.admin_expense) + "）");
      if (opex != null && Math.abs(outVal - opex) > 0.05) {
        subs.push("其他经营净项：" + skFmtAmt(outVal - opex, currency));
      }
      return subs;
    }

    // 3. 期间费用 / 其他经营收益 -> 经营利润（无论盈亏均延续完整流转）
    if (op != null && colX["op"] != null) {
      var xOp = colX["op"];
      var gpVal = prevNode.val;
      var otherOpNet = opex != null ? op - (gpVal - opex) : op - gpVal;

      if (op > 0 && !prevNode.isNeg) {
        var opOut = 0;
        var otherOpIn = 0;
        var gpToOp = 0;
        var opOutLabel = "期间费用";

        if (opex != null && opex > 0 && otherOpNet > Math.max(rev * 0.015, 0.3) && gpVal - opex > 0) {
          opOut = opex;
          otherOpIn = otherOpNet;
          gpToOp = gpVal - opex;
          opOutLabel = "期间费用";
        } else if (gpVal >= op) {
          opOut = gpVal - op;
          otherOpIn = 0;
          gpToOp = op;
          if (opex != null && Math.abs(opOut - opex) > Math.max(rev * 0.015, 0.3)) {
            opOutLabel = "期间费用及其他";
          } else if (opex == null) {
            opOutLabel = "经营开支";
          }
        } else {
          opOut = opex != null && opex > 0 && opex < gpVal ? opex : 0;
          gpToOp = gpVal - opOut;
          otherOpIn = op - gpToOp;
          opOutLabel = "期间费用";
        }

        var hOp = barH(op);
        var yOpBot = baseLineY - 10;
        var yOpTop = yOpBot - hOp;
        var prevH = prevNode.yBot - prevNode.yTop;
        var gpSplitY = prevNode.yTop + (opOut / gpVal) * prevH;
        var opInSplitY = yOpTop + (gpToOp / op) * hOp;

        if (opOut > Math.max(rev * 0.002, 0.01)) {
          var hOpOut = barH(opOut);
          var yOpOutBot = yOpTop - 34;
          var yOpOutTop = Math.max(42, yOpOutBot - hOpOut);
          yOpOutBot = Math.min(yOpOutTop + hOpOut, yOpTop - 14);
          var opexSubs = buildOpexSubs(opOut);
          var opOutYoY = opOutLabel === "期间费用" ? yoyMap.opex : (yoyMap.op_out_total != null ? yoyMap.op_out_total : yoyMap.opex);
          addNode("opex", xOp, yOpOutTop, nodeW, Math.max(yOpOutBot - yOpOutTop, minBarH), "expense", opOutLabel, opOut, opexSubs, opOutYoY);
          addRibbon(prevNode.id, "opex", prevNode.xRight, prevNode.yTop, gpSplitY, xOp, yOpOutTop, yOpOutBot, "expense", "毛利 → " + opOutLabel, opOut, opexSubs);
          addLabel(xOp + nodeW + 8, (yOpOutTop + yOpOutBot) / 2, "start", opOutLabel, skFmtAmt(opOut, currency), SK_COLORS.expense.text, { fontSize: 12.5, yoy: opOutYoY });
        }

        addNode("op", xOp, yOpTop, nodeW, hOp, "profit", "经营利润", op, [
          "经营利润率：" + pctStr(op)
        ], yoyMap.operating_profit);
        if (gpToOp > 0) {
          addRibbon(prevNode.id, "op", prevNode.xRight, gpSplitY, prevNode.yBot, xOp, yOpTop, opInSplitY, "profit", "毛利 → 经营利润", gpToOp, [
            "占营收：" + pctStr(gpToOp)
          ]);
        }

        if (otherOpIn > Math.max(rev * 0.002, 0.01)) {
          var hOtherIn = barH(otherOpIn);
          var xOtherIn = prevNode.xRight - nodeW;
          var yOtherTop = prevNode.yBot + 34;
          if (yOtherTop + hOtherIn > H - 28) yOtherTop = H - 28 - hOtherIn;
          addNode("other_op_in", xOtherIn, yOtherTop, nodeW, hOtherIn, "income", "其他经营净收益", otherOpIn, [
            "政府补助、其他收益及净额项"
          ], yoyMap.other_op_net);
          addRibbon("other_op_in", "op", xOtherIn + nodeW, yOtherTop, yOtherTop + hOtherIn, xOp, opInSplitY, yOpBot, "income", "其他经营净收益 → 经营利润", otherOpIn, []);
          addLabel(xOtherIn + nodeW + 8, yOtherTop + hOtherIn / 2, "start", "其他经营收益", skFmtAmt(otherOpIn, currency), SK_COLORS.income.text, { fontSize: 11.5, yoy: yoyMap.other_op_net });
        }

        addLabel(xOp + nodeW + 8, yOpTop + hOp * 0.52, "start", "经营利润", skFmtAmt(op, currency), SK_COLORS.profit.text, { fontSize: 13, yoy: yoyMap.operating_profit });
        prevNode = { id: "op", xRight: xOp + nodeW, yTop: yOpTop, yBot: yOpBot, val: op, isNeg: false };
      } else {
        // 经营亏损（参考蔚来样图）或由负毛利流转：期间费用向上流出蓝柱，经营利润用细红线节点继续流转至税前利润
        var expVal = opex != null && opex > 0 ? opex : Math.max(gpVal - op, 0);
        var yOpMid = op > 0 ? (baseLineY - 10 - barH(op) / 2) : (baseLineY - 82);
        var hOpNode = op > 0 ? barH(op) : LOSS_H;
        var yOpT = yOpMid - hOpNode / 2;
        var yOpB = yOpMid + hOpNode / 2;

        if (expVal > Math.max(rev * 0.002, 0.01)) {
          var hExp = Math.min(barH(expVal), 88);
          var yExpBot = Math.min(yOpT - 44, 152);
          var yExpTop = Math.max(46, yExpBot - hExp);
          yExpBot = yExpTop + hExp;
          var opexSubsLoss = buildOpexSubs(expVal);
          var expYoY = opex != null ? yoyMap.opex : yoyMap.op_out_total;
          addNode("opex", xOp, yExpTop, nodeW, hExp, "expense", opex != null ? "期间费用" : "经营开支", expVal, opexSubsLoss, expYoY);
          if (!prevNode.isNeg && prevNode.yBot - prevNode.yTop > 6) {
            var gpH = prevNode.yBot - prevNode.yTop;
            var useH = Math.min(gpH - 3, hExp);
            addRibbon(prevNode.id, "opex", prevNode.xRight, prevNode.yTop, prevNode.yTop + useH, xOp, yExpTop, yExpBot, "expense", "毛利 → 期间费用", expVal, opexSubsLoss);
          } else {
            addThinRibbon(prevNode.id, "opex", prevNode.xRight, (prevNode.yTop + prevNode.yBot) / 2, xOp, (yExpTop + yExpBot) / 2, "expense", "毛利 → 期间费用", expVal, opexSubsLoss);
          }
          addLabel(xOp + nodeW + 8, (yExpTop + yExpBot) / 2, "start", opex != null ? "期间费用" : "经营开支", skFmtAmt(expVal, currency), SK_COLORS.expense.text, { fontSize: 12.5, yoy: expYoY });
        }

        // 若存在显著其他经营净项（如蔚来其他经营收益 -114.45亿），在毛利下方绘出并细线汇入经营利润
        if (opex != null && Math.abs(otherOpNet) > Math.max(rev * 0.01, 0.5)) {
          var hOth = Math.min(barH(Math.abs(otherOpNet)), 34);
          var xOth = prevNode.xRight - nodeW;
          var yOthTop = prevNode.yBot + 32;
          if (yOthTop + hOth > H - 28) yOthTop = H - 28 - hOth;
          addNode("other_op_in", xOth, yOthTop, nodeW, hOth, "income", "其他经营收益", otherOpNet, [
            "其他经营收入/支出及净额调整"
          ], yoyMap.other_op_net);
          addThinRibbon("other_op_in", "op", xOth + nodeW, yOthTop + hOth / 2, xOp, yOpMid, "income", "其他经营收益 → 经营利润", otherOpNet, []);
          addLabel(xOth + nodeW + 8, yOthTop + hOth / 2, "start", "其他经营收益", skFmtAmt(otherOpNet, currency), skValColor(otherOpNet, "income"), { fontSize: 11.5, yoy: yoyMap.other_op_net });
        }

        addNode("op", xOp, yOpT, nodeW, hOpNode, "profit", "经营利润", op, [
          "经营利润率：" + pctStr(op)
        ], yoyMap.operating_profit);
        addThinRibbon(prevNode.id, "op", prevNode.xRight, prevNode.yBot - 1.5, xOp, yOpMid, "profit", "毛利 → 经营利润", op, [
          "经营利润率：" + pctStr(op)
        ]);
        addLabel(xOp + nodeW + 8, yOpMid, "start", "经营利润", skFmtAmt(op, currency), skValColor(op, "profit"), { fontSize: 13, yoy: yoyMap.operating_profit });
        prevNode = { id: "op", xRight: xOp + nodeW, yTop: yOpT, yBot: yOpB, val: op, isNeg: op <= 0 };
      }
    }

    // 4. 非经营/利息投资净项 -> 税前利润 (EBT)（支持正转正、负转正[如阿里]、负转负[如蔚来]）
    if (ebt != null && colX["ebt"] != null) {
      var xEbt = colX["ebt"];
      var opVal = prevNode.val;
      var nonOp = ebt - opVal;
      var nonOpSubs = [];
      if (item.fair_value_change != null) {
        nonOpSubs.push("公允价值及利息投资收益：" + (item.fair_value_change >= 0 ? "+" : "") + skFmtAmt(item.fair_value_change, currency));
      }
      nonOpSubs.push("含联营合营、利息净收支及其他非经营损益");

      if (ebt > 0 && !prevNode.isNeg) {
        var hEbt = barH(ebt);
        var yEbtBot = baseLineY - 24;
        var yEbtTop = yEbtBot - hEbt;
        var prevH2 = prevNode.yBot - prevNode.yTop;

        addNode("ebt", xEbt, yEbtTop, nodeW, hEbt, "profit", "税前利润", ebt, [
          "税前利润率：" + pctStr(ebt)
        ], yoyMap.ebt);

        if (nonOp > Math.max(rev * 0.004, 0.05)) {
          var ebtInSplit = yEbtTop + (opVal / ebt) * hEbt;
          addRibbon(prevNode.id, "ebt", prevNode.xRight, prevNode.yTop, prevNode.yBot, xEbt, yEbtTop, ebtInSplit, "profit", "经营利润 → 税前利润", opVal, []);
          var hNonIn = barH(nonOp);
          var xNonIn = prevNode.xRight - nodeW;
          var yNonTop = prevNode.yBot + 34;
          if (yNonTop + hNonIn > H - 28) yNonTop = H - 28 - hNonIn;
          addNode("non_op_in", xNonIn, yNonTop, nodeW, hNonIn, "profit", "非经营/投资净收益", nonOp, nonOpSubs, yoyMap.non_op_net);
          addRibbon("non_op_in", "ebt", xNonIn + nodeW, yNonTop, yNonTop + hNonIn, xEbt, ebtInSplit, yEbtBot, "profit", "非经营/投资净收益 → 税前利润", nonOp, nonOpSubs);
          addLabel(xNonIn + nodeW + 8, yNonTop + hNonIn / 2, "start", "非经营/投资收益", "+" + skFmtAmt(nonOp, currency), SK_COLORS.profit.text, { fontSize: 11.5, yoy: yoyMap.non_op_net });
        } else if (nonOp < -Math.max(rev * 0.004, 0.05)) {
          var nonOut = -nonOp;
          var hNonOut = barH(nonOut);
          var opSplit2 = prevNode.yTop + (nonOut / opVal) * prevH2;
          var yNonOutBot = yEbtTop - 34;
          var yNonOutTop = Math.max(42, yNonOutBot - hNonOut);
          yNonOutBot = Math.min(yNonOutTop + hNonOut, yEbtTop - 14);
          addNode("non_op_out", xEbt, yNonOutTop, nodeW, Math.max(yNonOutBot - yNonOutTop, minBarH), "expense", "非经营净支出", nonOut, nonOpSubs, yoyMap.non_op_net);
          addRibbon(prevNode.id, "non_op_out", prevNode.xRight, prevNode.yTop, opSplit2, xEbt, yNonOutTop, yNonOutBot, "expense", "经营利润 → 非经营净支出", nonOut, nonOpSubs);
          addLabel(xEbt + nodeW + 8, (yNonOutTop + yNonOutBot) / 2, "start", "非经营净支出", skFmtAmt(nonOut, currency), SK_COLORS.expense.text, { fontSize: 12, yoy: yoyMap.non_op_net });
          addRibbon(prevNode.id, "ebt", prevNode.xRight, opSplit2, prevNode.yBot, xEbt, yEbtTop, yEbtBot, "profit", "经营利润 → 税前利润", ebt, []);
        } else {
          addRibbon(prevNode.id, "ebt", prevNode.xRight, prevNode.yTop, prevNode.yBot, xEbt, yEbtTop, yEbtBot, "profit", "经营利润 → 税前利润", ebt, []);
        }

        addLabel(xEbt + nodeW + 8, yEbtTop + hEbt * 0.5, "start", "税前利润", skFmtAmt(ebt, currency), SK_COLORS.profit.text, { fontSize: 13, yoy: yoyMap.ebt });
        prevNode = { id: "ebt", xRight: xEbt + nodeW, yTop: yEbtTop, yBot: yEbtBot, val: ebt, isNeg: false };
      } else if (ebt > 0 && prevNode.isNeg) {
        // 经营亏损但靠非经营/投资净收益扭亏为盈（典型如阿里巴巴 2026Q1：经营 -8.48亿 + 非经营 +315.20亿 -> 税前 +306.72亿）
        var hEbtReb = barH(ebt);
        var yEbtRebBot = baseLineY - 20;
        var yEbtRebTop = yEbtRebBot - hEbtReb;
        addNode("ebt", xEbt, yEbtRebTop, nodeW, hEbtReb, "profit", "税前利润", ebt, [
          "税前利润率：" + pctStr(ebt)
        ], yoyMap.ebt);
        addThinRibbon(prevNode.id, "ebt", prevNode.xRight, (prevNode.yTop + prevNode.yBot) / 2, xEbt, yEbtRebTop + 1.5, "profit", "经营利润 → 税前利润", opVal, []);

        if (nonOp > 0) {
          var hNonReb = Math.min(barH(nonOp), 80);
          var xNonReb = prevNode.xRight - nodeW;
          var yNonRebTop = Math.min(Math.max(prevNode.yBot + 42, baseLineY - hNonReb + 12), H - 30 - hNonReb);
          addNode("non_op_in", xNonReb, yNonRebTop, nodeW, hNonReb, "profit", "非经营/投资净收益", nonOp, nonOpSubs, yoyMap.non_op_net);
          addRibbon("non_op_in", "ebt", xNonReb + nodeW, yNonRebTop, yNonRebTop + hNonReb, xEbt, yEbtRebTop + 2.5, yEbtRebBot, "profit", "非经营/投资净收益 → 税前利润", nonOp, nonOpSubs);
          addLabel(xNonReb + nodeW + 8, yNonRebTop + hNonReb / 2, "start", "非经营/投资收益", "+" + skFmtAmt(nonOp, currency), SK_COLORS.profit.text, { fontSize: 11.5, yoy: yoyMap.non_op_net });
        }

        addLabel(xEbt + nodeW + 8, yEbtRebTop + hEbtReb * 0.5, "start", "税前利润", skFmtAmt(ebt, currency), SK_COLORS.profit.text, { fontSize: 13, yoy: yoyMap.ebt });
        prevNode = { id: "ebt", xRight: xEbt + nodeW, yTop: yEbtRebTop, yBot: yEbtRebBot, val: ebt, isNeg: false };
      } else {
        // 税前亏损（参考蔚来样图：细红线节点继续流转，正向参控/非经营收益从下方汇入）
        var yEbtMid = baseLineY - 82;
        addNode("ebt", xEbt, yEbtMid - LOSS_H / 2, nodeW, LOSS_H, "profit", "税前利润", ebt, [
          "税前利润率：" + pctStr(ebt)
        ], yoyMap.ebt);
        addThinRibbon(prevNode.id, "ebt", prevNode.xRight, (prevNode.yTop + prevNode.yBot) / 2, xEbt, yEbtMid, "profit", "经营利润 → 税前利润", opVal, []);

        if (nonOp > Math.max(rev * 0.002, 0.05)) {
          var hNonPos = Math.min(barH(nonOp), 30);
          var xNonPos = prevNode.xRight - nodeW;
          var yNonPosTop = Math.min(prevNode.yBot + 50, H - 34 - hNonPos);
          addNode("non_op_in", xNonPos, yNonPosTop, nodeW, hNonPos, "profit", "非经营/投资净收益", nonOp, nonOpSubs, yoyMap.non_op_net);
          addThinRibbon("non_op_in", "ebt", xNonPos + nodeW, yNonPosTop + hNonPos / 2, xEbt, yEbtMid, "profit", "非经营/投资净收益 → 税前利润", nonOp, nonOpSubs);
          addLabel(xNonPos + nodeW + 8, yNonPosTop + hNonPos / 2, "start", "非经营/投资收益", "+" + skFmtAmt(nonOp, currency), SK_COLORS.profit.text, { fontSize: 11.5, yoy: yoyMap.non_op_net });
        } else if (nonOp < -Math.max(rev * 0.002, 0.05)) {
          var nonOutL = -nonOp;
          var hNonOutL = Math.min(barH(nonOutL), 34);
          var yNonOutLTop = Math.max(52, yEbtMid - 58 - hNonOutL);
          addNode("non_op_out", xEbt, yNonOutLTop, nodeW, hNonOutL, "expense", "非经营净支出", nonOutL, nonOpSubs, yoyMap.non_op_net);
          addThinRibbon(prevNode.id, "non_op_out", prevNode.xRight, (prevNode.yTop + prevNode.yBot) / 2, xEbt, yNonOutLTop + hNonOutL / 2, "expense", "经营利润 → 非经营净支出", nonOutL, nonOpSubs);
          addLabel(xEbt + nodeW + 8, yNonOutLTop + hNonOutL / 2, "start", "非经营净支出", skFmtAmt(nonOutL, currency), SK_COLORS.expense.text, { fontSize: 12, yoy: yoyMap.non_op_net });
        }

        addLabel(xEbt + nodeW + 8, yEbtMid, "start", "税前利润", skFmtAmt(ebt, currency), skValColor(ebt, "profit"), { fontSize: 13, yoy: yoyMap.ebt });
        prevNode = { id: "ebt", xRight: xEbt + nodeW, yTop: yEbtMid - LOSS_H / 2, yBot: yEbtMid + LOSS_H / 2, val: ebt, isNeg: true };
      }
    }

    // 5. 所得税费用 + 税后利润（净利润）
    if (np != null && colX["np"] != null) {
      var xNp = colX["np"];
      var ebtVal = prevNode.val;
      var taxEff = ebtVal - np;
      var taxSubs = [];
      if (taxReported != null) {
        taxSubs.push("报表所得税费用：" + skFmtAmt(taxReported, currency));
        if (Math.abs(taxEff - taxReported) > 0.1) {
          taxSubs.push("终止经营/其他调整：" + skFmtAmt(taxEff - taxReported, currency));
        }
      }
      if (ebtVal > 0 && taxEff > 0) {
        taxSubs.push("有效税率：" + (taxEff / ebtVal * 100).toFixed(1) + "%");
      }
      var npTitle = showMinorityStage ? "税后利润" : "净利润 (归母)";

      if (np > 0 && !prevNode.isNeg) {
        var hNp = barH(np);
        var yNpBot = baseLineY;
        var yNpTop = yNpBot - hNp;
        var prevH3 = prevNode.yBot - prevNode.yTop;

        addNode("np", xNp, yNpTop, nodeW, hNp, "profit", npTitle, np, [
          "净利率：" + pctStr(np)
        ], yoyMap.net_profit);

        if (taxEff > Math.max(rev * 0.002, 0.03)) {
          var hTax = barH(taxEff);
          var ebtSplit = prevNode.yTop + (taxEff / ebtVal) * prevH3;
          var yTaxBot = yNpTop - 38;
          var yTaxTop = Math.max(46, yTaxBot - hTax);
          yTaxBot = Math.min(yTaxTop + hTax, yNpTop - 16);
          addNode("tax", xNp, yTaxTop, nodeW, Math.max(yTaxBot - yTaxTop, minBarH), "expense", "所得税费用", taxEff, taxSubs, yoyMap.income_tax);
          addRibbon(prevNode.id, "tax", prevNode.xRight, prevNode.yTop, ebtSplit, xNp, yTaxTop, yTaxBot, "expense", "税前利润 → 所得税费用", taxEff, taxSubs);
          addLabel(xNp + nodeW + 8, (yTaxTop + yTaxBot) / 2, "start", "所得税费用", skFmtAmt(taxEff, currency), SK_COLORS.expense.text, { fontSize: 12.5, yoy: yoyMap.income_tax });
          addRibbon(prevNode.id, "np", prevNode.xRight, ebtSplit, prevNode.yBot, xNp, yNpTop, yNpBot, "profit", "税前利润 → " + npTitle, np, [
            "净利率：" + pctStr(np)
          ]);
        } else if (taxEff < -Math.max(rev * 0.002, 0.03)) {
          var taxCredit = -taxEff;
          var hTaxCr = barH(taxCredit);
          var npSplitCr = yNpTop + (ebtVal / np) * hNp;
          addRibbon(prevNode.id, "np", prevNode.xRight, prevNode.yTop, prevNode.yBot, xNp, yNpTop, npSplitCr, "profit", "税前利润 → " + npTitle, ebtVal, []);
          var xTaxCr = prevNode.xRight - nodeW;
          var yTaxCrTop = prevNode.yBot + 28;
          if (yTaxCrTop + hTaxCr > H - 36) yTaxCrTop = H - 36 - hTaxCr;
          addNode("tax_credit", xTaxCr, yTaxCrTop, nodeW, hTaxCr, "income", "所得税抵免", taxCredit, taxSubs, yoyMap.income_tax);
          addRibbon("tax_credit", "np", xTaxCr + nodeW, yTaxCrTop, yTaxCrTop + hTaxCr, xNp, npSplitCr, yNpBot, "income", "所得税抵免 → 税后利润", taxCredit, taxSubs);
          addLabel(xTaxCr + nodeW + 8, yTaxCrTop + hTaxCr / 2, "start", "所得税抵免", "+" + skFmtAmt(taxCredit, currency), SK_COLORS.income.text, { fontSize: 11.5 });
        } else {
          addRibbon(prevNode.id, "np", prevNode.xRight, prevNode.yTop, prevNode.yBot, xNp, yNpTop, yNpBot, "profit", "税前利润 → " + npTitle, np, []);
        }

        addLabel(xNp + nodeW + 8, yNpTop + hNp * 0.56, "start", npTitle, skFmtAmt(np, currency), SK_COLORS.profit.text, { fontSize: 13, yoy: yoyMap.net_profit });
        prevNode = { id: "np", xRight: xNp + nodeW, yTop: yNpTop, yBot: yNpBot, val: np, isNeg: false };
      } else {
        // 税后亏损（参考蔚来样图：所得税向上分叉、税后利润细红线向下顺延）或由税前亏损经抵免转正
        var isNpPos = np > 0;
        var hNpL = isNpPos ? barH(np) : LOSS_H;
        var yNpMid = isNpPos ? (baseLineY - hNpL / 2) : (baseLineY - 14);
        var yNpLT = yNpMid - hNpL / 2;
        var yNpLB = yNpMid + hNpL / 2;

        if (taxEff > Math.max(rev * 0.0004, 0.005)) {
          var hTaxL = Math.min(barH(taxEff), 30);
          var yTaxLTop = Math.max(58, (prevNode.yTop + prevNode.yBot) / 2 - 58 - hTaxL / 2);
          addNode("tax", xNp, yTaxLTop, nodeW, hTaxL, "expense", "所得税费用", taxEff, taxSubs, yoyMap.income_tax);
          addThinRibbon(prevNode.id, "tax", prevNode.xRight, (prevNode.yTop + prevNode.yBot) / 2, xNp, yTaxLTop + hTaxL / 2, "expense", "税前利润 → 所得税费用", taxEff, taxSubs);
          addLabel(xNp + nodeW + 8, yTaxLTop + hTaxL / 2, "start", "所得税费用", skFmtAmt(taxEff, currency), SK_COLORS.expense.text, { fontSize: 12.5, yoy: yoyMap.income_tax });
        } else if (taxEff < -Math.max(rev * 0.0004, 0.005)) {
          var taxCrL = -taxEff;
          var hTaxCrL = Math.min(barH(taxCrL), 34);
          var xTaxCrL = prevNode.xRight - nodeW;
          var yTaxCrLTop = Math.min(prevNode.yBot + 36, H - 30 - hTaxCrL);
          addNode("tax_credit", xTaxCrL, yTaxCrLTop, nodeW, hTaxCrL, "income", "所得税抵免", taxCrL, taxSubs, yoyMap.income_tax);
          addThinRibbon("tax_credit", "np", xTaxCrL + nodeW, yTaxCrLTop + hTaxCrL / 2, xNp, yNpMid, "income", "所得税抵免 → 税后利润", taxCrL, taxSubs);
          addLabel(xTaxCrL + nodeW + 8, yTaxCrLTop + hTaxCrL / 2, "start", "所得税抵免", "+" + skFmtAmt(taxCrL, currency), SK_COLORS.income.text, { fontSize: 11.5 });
        }

        addNode("np", xNp, yNpLT, nodeW, hNpL, "profit", npTitle, np, [
          "净利率：" + pctStr(np)
        ], yoyMap.net_profit);
        addThinRibbon(prevNode.id, "np", prevNode.xRight, (prevNode.yTop + prevNode.yBot) / 2, xNp, yNpMid, "profit", "税前利润 → " + npTitle, np, [
          "净利率：" + pctStr(np)
        ]);
        addLabel(xNp + nodeW + 8, yNpMid, "start", npTitle, skFmtAmt(np, currency), skValColor(np, "profit"), { fontSize: 13, yoy: yoyMap.net_profit });
        prevNode = { id: "np", xRight: xNp + nodeW, yTop: yNpLT, yBot: yNpLB, val: np, isNeg: !isNpPos };
      }
    }

    // 6. 归母净利润 + 少数股东损益（盈亏全场景均清晰拆出最终一级，匹配参考图）
    if (showMinorityStage && colX["parent"] != null) {
      var xPar = colX["parent"];
      var npVal = prevNode.val;
      var prevH4 = prevNode.yBot - prevNode.yTop;
      if (!prevNode.isNeg && parentNp > 0 && minority > 0) {
        var hPar = barH(parentNp);
        var hMin = barH(minority);
        var parGap = 36;
        var yMinBot = baseLineY + 6;
        var yMinTop = yMinBot - hMin;
        var yParBot = yMinTop - parGap;
        var yParTop = Math.max(52, yParBot - hPar);
        yParBot = Math.min(yParTop + hPar, yMinTop - 16);
        var npSplit = prevNode.yTop + (parentNp / npVal) * prevH4;

        addNode("parent_np", xPar, yParTop, nodeW, hPar, "profit", "归母净利润", parentNp, [
          "归母净利率：" + pctStr(parentNp),
          "占税后利润：" + (parentNp / npVal * 100).toFixed(1) + "%"
        ], yoyMap.parent_net_profit);
        addRibbon(prevNode.id, "parent_np", prevNode.xRight, prevNode.yTop, npSplit, xPar, yParTop, yParBot, "profit", "税后利润 → 归母净利润", parentNp, [
          "归母净利率：" + pctStr(parentNp)
        ]);
        addLabel(xPar + nodeW + 10, (yParTop + yParBot) / 2, "start", "归母净利润", skFmtAmt(parentNp, currency), SK_COLORS.profit.text, { fontSize: 13.5, yoy: yoyMap.parent_net_profit });

        addNode("minority", xPar, yMinTop, nodeW, hMin, "profit", "少数股东损益", minority, [
          "占税后利润：" + (minority / npVal * 100).toFixed(1) + "%"
        ], yoyMap.minority_interest);
        addRibbon(prevNode.id, "minority", prevNode.xRight, npSplit, prevNode.yBot, xPar, yMinTop, yMinBot, "profit", "税后利润 → 少数股东损益", minority, []);
        addLabel(xPar + nodeW + 10, (yMinTop + yMinBot) / 2, "start", "少数股东损益", skFmtAmt(minority, currency), SK_COLORS.profit.text, { fontSize: 12.5, yoy: yoyMap.minority_interest });
      } else if (!prevNode.isNeg && parentNp > 0 && minority < 0) {
        var minAbs = -minority;
        var hPar2 = barH(parentNp);
        var yPar2Bot = baseLineY - 8;
        var yPar2Top = yPar2Bot - hPar2;
        var parInSplit = yPar2Top + (npVal / parentNp) * hPar2;

        addNode("parent_np", xPar, yPar2Top, nodeW, hPar2, "profit", "归母净利润", parentNp, [
          "归母净利率：" + pctStr(parentNp)
        ], yoyMap.parent_net_profit);
        addRibbon(prevNode.id, "parent_np", prevNode.xRight, prevNode.yTop, prevNode.yBot, xPar, yPar2Top, parInSplit, "profit", "税后利润 → 归母净利润", npVal, []);
        var hMinIn = barH(minAbs);
        var xMinIn = prevNode.xRight - nodeW;
        var yMinInTop = prevNode.yBot + 24;
        if (yMinInTop + hMinIn > H - 36) yMinInTop = H - 36 - hMinIn;
        addNode("minority_in", xMinIn, yMinInTop, nodeW, hMinIn, "income", "少数股东分担亏损", minAbs, [], yoyMap.minority_interest);
        addRibbon("minority_in", "parent_np", xMinIn + nodeW, yMinInTop, yMinInTop + hMinIn, xPar, parInSplit, yPar2Bot, "income", "少数股东分担亏损 → 归母净利润", minAbs, []);
        addLabel(xMinIn + nodeW + 8, yMinInTop + hMinIn / 2, "start", "少数股东分担", "+" + skFmtAmt(minAbs, currency), SK_COLORS.income.text, { fontSize: 11.5 });
        addLabel(xPar + nodeW + 10, (yPar2Top + yPar2Bot) / 2, "start", "归母净利润", skFmtAmt(parentNp, currency), SK_COLORS.profit.text, { fontSize: 13.5, yoy: yoyMap.parent_net_profit });
      } else {
        // 税后亏损（如蔚来：税后 -8.93亿 -> 归母 -14.46亿 + 少数股东 +5.53亿），双线分支清晰延续
        var hParL = parentNp > 0 ? Math.min(barH(parentNp), 64) : LOSS_H;
        var hMinL = minority > 0 ? Math.min(barH(minority), 44) : LOSS_H;
        var yParLMid = baseLineY - 96;
        var yMinLMid = baseLineY - 8;
        var prevMid = (prevNode.yTop + prevNode.yBot) / 2;

        addNode("parent_np", xPar, yParLMid - hParL / 2, nodeW, hParL, "profit", "归母净利润", parentNp, [
          "归母净利率：" + pctStr(parentNp)
        ], yoyMap.parent_net_profit);
        addThinRibbon(prevNode.id, "parent_np", prevNode.xRight, prevMid, xPar, yParLMid, "profit", "税后利润 → 归母净利润", parentNp, [
          "归母净利率：" + pctStr(parentNp)
        ]);
        addLabel(xPar + nodeW + 10, yParLMid, "start", "归母净利润", skFmtAmt(parentNp, currency), skValColor(parentNp, "profit"), { fontSize: 13.5, yoy: yoyMap.parent_net_profit });

        addNode("minority", xPar, yMinLMid - hMinL / 2, nodeW, hMinL, "profit", "少数股东损益", minority, [], yoyMap.minority_interest);
        addThinRibbon(prevNode.id, "minority", prevNode.xRight, prevMid, xPar, yMinLMid, "profit", "税后利润 → 少数股东损益", minority, []);
        addLabel(xPar + nodeW + 10, yMinLMid, "start", "少数股东损益", skFmtAmt(minority, currency), skValColor(minority, "profit"), { fontSize: 12.5, yoy: yoyMap.minority_interest });
      }
    }

    // 组装 SVG DOM（先流带，再柱体，再标签，保证层级清晰不遮挡）
    var svgParts = [];
    ribbons.forEach(function (r, idx) {
      var col = (SK_COLORS[r.kind] || SK_COLORS.profit).ribbon;
      svgParts.push(
        '<path class="ft-sk-ribbon" data-ridx="' + idx + '" data-from="' + esc(r.from) + '" data-to="' + esc(r.to) + '" d="' + r.d + '" fill="' + col + '" fill-opacity="0.24"/>'
      );
    });
    nodes.forEach(function (n, idx) {
      var col = (SK_COLORS[n.kind] || SK_COLORS.profit).fill;
      svgParts.push(
        '<rect class="ft-sk-node" data-nidx="' + idx + '" data-nid="' + esc(n.id) + '" x="' + n.x.toFixed(1) + '" y="' + n.y.toFixed(1) + '" width="' + n.w + '" height="' + n.h.toFixed(1) + '" fill="' + col + '"/>'
      );
    });
    svgParts.push(extraMarkup.join(""));
    labels.forEach(function (l) {
      var haloStyle = l.halo
        ? ' paint-order="stroke" stroke="rgba(255,255,255,0.92)" stroke-width="3.6" stroke-linejoin="round"'
        : "";
      var yoySpan = yoyTspan(l.yoy, Math.max(l.fontSize - 1.5, 11));
      svgParts.push(
        '<g pointer-events="none">' +
        '<text x="' + l.x.toFixed(1) + '" y="' + (l.y - 4).toFixed(1) + '" text-anchor="' + l.anchor + '" fill="#1e293b" font-size="' + l.fontSize + '" font-weight="600"' + haloStyle + ">" + esc(l.name) + "</text>" +
        '<text x="' + l.x.toFixed(1) + '" y="' + (l.y + 14).toFixed(1) + '" text-anchor="' + l.anchor + '" fill="' + l.color + '" font-size="' + (l.fontSize + 1) + '" font-weight="750"' + haloStyle + ">" + esc(l.valText) + yoySpan + "</text>" +
        "</g>"
      );
    });

    sankeySvg.innerHTML = svgParts.join("");

    // 绑定悬停交互（高亮关联流带 + 跟随浮窗）
    function showTip(evt, title, val, pct, subLines, yoyVal) {
      if (!sankeyTip || !sankeyWrap) return;
      var html =
        "<b>" + esc(title) + "</b>" +
        '<div class="sk-row"><span>金额</span><span>' + esc(skFmtAmt(val, currency)) + "</span></div>" +
        '<div class="sk-row"><span>占营业收入</span><span>' + esc(pct) + "</span></div>";
      if (yoyVal != null && !isNaN(yoyVal)) {
        var yoyLbl = item.yoy_label ? "同比 (" + item.yoy_label + ")" : "同比去年同期";
        html += '<div class="sk-row"><span>' + esc(yoyLbl) + '</span><span style="color:' + (Number(yoyVal) > 0 ? "#fb7185" : (Number(yoyVal) < 0 ? "#34d399" : "#cbd5e1")) + ';font-weight:700">' + esc(fmtYoYText(yoyVal)) + "</span></div>";
      }
      if (subLines && subLines.length) {
        html += '<div class="sk-sub">' + subLines.map(esc).join("<br>") + "</div>";
      }
      sankeyTip.innerHTML = html;
      sankeyTip.hidden = false;
      var rect = sankeyWrap.getBoundingClientRect();
      var tipW = sankeyTip.offsetWidth || 210;
      var tipH = sankeyTip.offsetHeight || 86;
      var left = evt.clientX - rect.left + sankeyWrap.scrollLeft + 14;
      var top = evt.clientY - rect.top - tipH / 2;
      if (left + tipW > sankeyWrap.scrollWidth - 8) left = evt.clientX - rect.left + sankeyWrap.scrollLeft - tipW - 14;
      if (left < 6) left = 6;
      if (top < 6) top = 6;
      if (top + tipH > rect.height - 6) top = Math.max(6, rect.height - tipH - 6);
      sankeyTip.style.left = left + "px";
      sankeyTip.style.top = top + "px";
    }

    function hideTip() {
      if (sankeyTip) sankeyTip.hidden = true;
      sankeySvg.querySelectorAll(".ft-sk-ribbon.is-hi").forEach(function (el) {
        el.classList.remove("is-hi");
      });
    }

    sankeySvg.querySelectorAll(".ft-sk-node").forEach(function (el) {
      var n = nodes[Number(el.getAttribute("data-nidx"))];
      if (!n) return;
      el.addEventListener("mouseenter", function (e) {
        sankeySvg.querySelectorAll(".ft-sk-ribbon").forEach(function (rb) {
          if (rb.getAttribute("data-from") === n.id || rb.getAttribute("data-to") === n.id) {
            rb.classList.add("is-hi");
          }
        });
        showTip(e, n.title, n.val, n.pct, n.subLines, n.yoy);
      });
      el.addEventListener("mousemove", function (e) {
        showTip(e, n.title, n.val, n.pct, n.subLines, n.yoy);
      });
      el.addEventListener("mouseleave", hideTip);
    });

    sankeySvg.querySelectorAll(".ft-sk-ribbon").forEach(function (el) {
      var r = ribbons[Number(el.getAttribute("data-ridx"))];
      if (!r) return;
      el.addEventListener("mouseenter", function (e) {
        el.classList.add("is-hi");
        showTip(e, r.title, r.val, r.pct, r.subLines);
      });
      el.addEventListener("mousemove", function (e) {
        showTip(e, r.title, r.val, r.pct, r.subLines);
      });
      el.addEventListener("mouseleave", hideTip);
    });
  }

  function renderSankeyAt(idx) {
    if (!skState.series || !skState.series.length) return;
    if (idx < 0) idx = 0;
    if (idx >= skState.series.length) idx = skState.series.length - 1;
    skState.index = idx;
    var item = skState.series[idx];
    if (sankeySlider) sankeySlider.value = String(idx);
    if (sankeyPrevBtn) sankeyPrevBtn.disabled = idx <= 0;
    if (sankeyNextBtn) sankeyNextBtn.disabled = idx >= skState.series.length - 1;

    if (sankeyMarks) {
      sankeyMarks.querySelectorAll(".ft-sk-mark").forEach(function (mk) {
        mk.classList.toggle("is-active", Number(mk.getAttribute("data-idx")) === idx);
      });
    }
    if (sankeyTicks) {
      sankeyTicks.querySelectorAll(".ft-sk-tick").forEach(function (btn) {
        btn.classList.toggle("is-active", Number(btn.getAttribute("data-idx")) === idx);
      });
    }

    if (sankeyMeta) {
      var parts = [item.header_label || item.label];
      if (item.revenue && item.gross_profit != null) {
        parts.push("毛利率 " + (item.gross_profit / item.revenue * 100).toFixed(1) + "%");
      }
      if (item.revenue && item.operating_profit != null) {
        parts.push("经营利润率 " + (item.operating_profit / item.revenue * 100).toFixed(1) + "%");
      }
      if (item.revenue && item.net_profit != null) {
        parts.push("净利率 " + (item.net_profit / item.revenue * 100).toFixed(1) + "%");
      }
      parts.push("币种：" + skState.currency);
      sankeyMeta.textContent = parts.join(" · ");
    }

    renderSankeySvg(item, skState.currency);
    updateSankeyHint(item);
  }

  function hasAnySegments(arr) {
    return Array.isArray(arr) && arr.some(function (it) {
      return Array.isArray(it.segments) && it.segments.length > 0;
    });
  }

  function updateSankeyHint(item) {
    if (!sankeyHint) return;
    var hasCurSeg = item && Array.isArray(item.segments) && item.segments.length > 0;
    var aHasCumSeg = skState.market === "A" && (hasAnySegments(skState.views.h1) || hasAnySegments(skState.views.fy));
    if (skState.viewKey === "latest") {
      if (!hasCurSeg && aHasCumSeg) {
        sankeyHint.textContent = "提示：A股仅在中报/年报披露分业务营收构成，可在右上角切换「中报」或「年报」查看完整分业务拆解（悬停节点查看明细）";
      } else {
        sankeyHint.textContent = DEFAULT_SK_HINT;
      }
      return;
    }
    if (!hasCurSeg && aHasCumSeg && (skState.viewKey === "q1" || skState.viewKey === "q3")) {
      sankeyHint.textContent = "当前为近 3 年累计财报视图；A股分业务营收仅在中报/年报披露，可切换「中报」或「年报」查看分业务拆解";
    } else {
      sankeyHint.textContent = "当前为近 3 年累计财报视图，拖动时间轴或点击刻度对比各年度同期累计利润流转（悬停节点/流带查看明细）";
    }
  }

  function applySankeyView(viewKey, preferSelectedId) {
    stopSankeyPlay();
    skState.viewKey = viewKey || "latest";
    if (sankeyViewSelect) {
      sankeyViewSelect.value = skState.viewKey;
      sankeyViewSelect.classList.toggle("is-cum", skState.viewKey !== "latest");
    }

    var list = (skState.views && Array.isArray(skState.views[skState.viewKey])) ? skState.views[skState.viewKey] : [];
    skState.series = list;

    if (!list.length) {
      if (sankeySvg) {
        sankeySvg.setAttribute("viewBox", "0 0 1120 220");
        sankeySvg.innerHTML = '<text x="560" y="114" text-anchor="middle" fill="#94a3b8" font-size="14">该标的暂无此类报告期的累计财务数据</text>';
      }
      if (sankeyMeta) sankeyMeta.textContent = "";
      if (sankeyMarks) sankeyMarks.innerHTML = "";
      if (sankeyTicks) sankeyTicks.innerHTML = "";
      if (sankeySlider) {
        sankeySlider.min = "0";
        sankeySlider.max = "0";
        sankeySlider.value = "0";
        sankeySlider.disabled = true;
      }
      if (sankeyPrevBtn) sankeyPrevBtn.disabled = true;
      if (sankeyNextBtn) sankeyNextBtn.disabled = true;
      updateSankeyHint(null);
      return;
    }

    // 默认展示该视图最新一期；若指定 preferSelectedId（如页面切换报告期），则对齐至对应期
    var targetIdx = list.length - 1;
    if (preferSelectedId) {
      for (var i = 0; i < list.length; i++) {
        if (list[i].id === preferSelectedId) {
          targetIdx = i;
          break;
        }
      }
    }

    if (sankeySlider) {
      sankeySlider.min = "0";
      sankeySlider.max = String(Math.max(list.length - 1, 0));
      sankeySlider.disabled = list.length <= 1;
    }
    if (sankeyTimeline) {
      sankeyTimeline.style.display = "block";
    }

    var n = list.length;
    function pctPos(idx) {
      return n > 1 ? ((idx / (n - 1)) * 100).toFixed(4) + "%" : "50%";
    }

    // 轨道内垂直刻度线（每期 1 条，与滑块游标中心 100% 精确对齐）
    if (sankeyMarks) {
      var markParts = [];
      for (var mi = 0; mi < n; mi++) {
        markParts.push('<span class="ft-sk-mark" data-idx="' + mi + '" style="left:' + pctPos(mi) + '"></span>');
      }
      sankeyMarks.innerHTML = markParts.join("");
    }

    // 时间轴文字刻度（按精确百分比与轨道刻度和游标严格居中对齐）
    if (sankeyTicks) {
      var tickIndices = [];
      for (var k = 0; k < n; k++) tickIndices.push(k);
      sankeyTicks.innerHTML = tickIndices.map(function (ti) {
        var posCls = ti === 0 ? " is-first" : (ti === n - 1 ? " is-last" : "");
        var minorCls = (n > 8 && ti > 0 && ti < n - 1 && ti % 2 === 1) ? " is-minor" : "";
        return (
          '<button type="button" class="ft-sk-tick' + posCls + minorCls + '" data-idx="' + ti + '" style="left:' + pctPos(ti) + '">' +
          esc(list[ti].tick_label || list[ti].label) +
          "</button>"
        );
      }).join("");
      sankeyTicks.querySelectorAll(".ft-sk-tick").forEach(function (btn) {
        btn.addEventListener("click", function () {
          stopSankeyPlay();
          renderSankeyAt(Number(btn.getAttribute("data-idx")));
        });
      });
    }

    renderSankeyAt(targetIdx);
  }

  function initSankey(data) {
    stopSankeyPlay();
    if (!sankeySection) return;
    var fallbackList = Array.isArray(data.sankey_series) ? data.sankey_series : [];
    var views = (data.sankey_views && typeof data.sankey_views === "object")
      ? data.sankey_views
      : { latest: fallbackList };
    if (!Array.isArray(views.latest) || !views.latest.length) {
      views.latest = fallbackList;
    }

    var hasAny = ["latest", "q1", "h1", "q3", "fy"].some(function (k) {
      return Array.isArray(views[k]) && views[k].length > 0;
    });
    if (!hasAny) {
      sankeySection.hidden = true;
      return;
    }

    sankeySection.hidden = false;
    skState.views = views;
    skState.currency = data.currency || "人民币";
    skState.market = data.market || "";

    if (sankeyViewSelect) {
      Array.prototype.forEach.call(sankeyViewSelect.options, function (opt) {
        var arr = views[opt.value];
        opt.disabled = !(Array.isArray(arr) && arr.length > 0);
      });
    }

    var selId = data.selected_period && data.selected_period.id;
    applySankeyView("latest", selId);
  }

  if (sankeySlider) {
    sankeySlider.addEventListener("input", function () {
      stopSankeyPlay();
      renderSankeyAt(Number(sankeySlider.value));
    });
  }
  if (sankeyPrevBtn) {
    sankeyPrevBtn.addEventListener("click", function () {
      stopSankeyPlay();
      renderSankeyAt(skState.index - 1);
    });
  }
  if (sankeyNextBtn) {
    sankeyNextBtn.addEventListener("click", function () {
      stopSankeyPlay();
      renderSankeyAt(skState.index + 1);
    });
  }
  if (sankeyPlayBtn) {
    sankeyPlayBtn.addEventListener("click", toggleSankeyPlay);
  }
  if (sankeyYoYBtn) {
    sankeyYoYBtn.addEventListener("click", function () {
      skState.showYoY = !skState.showYoY;
      sankeyYoYBtn.setAttribute("aria-pressed", String(skState.showYoY));
      renderSankeyAt(skState.index);
    });
  }
  if (sankeyViewSelect) {
    sankeyViewSelect.addEventListener("change", function () {
      applySankeyView(sankeyViewSelect.value || "latest", null);
    });
  }

  var params = new URLSearchParams(window.location.search);
  var initQ = params.get("q") || "小米集团";
  input.value = initQ;
  state.query = initQ;
  loadData(initQ, "quarterly", "");
})();
