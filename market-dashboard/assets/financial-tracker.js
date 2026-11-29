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
  var modeBtns = document.querySelectorAll("[data-mode]");
  var presetBtns = document.querySelectorAll(".ft-preset");

  var state = { query: "小米集团", mode: "quarterly", period: "", payload: null };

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
        return '<th class="' + cls + '" data-pick-period="' + esc(c.id) + '" title="点击切换至 ' + esc(c.full_label) + '">' + esc(c.label) + "</th>";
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
        if (missingKey && !hkMeta.synced) {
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
    if (!hkexSync && annBar) {
      annBar.innerHTML = "";
      annBar.style.display = "none";
      annBar.hidden = true;
    }
    var isCurrentUS = !!(state.payload && state.payload.market === "US");
    setStatus(
      hkexSync
        ? (isCurrentUS
            ? "正在从 SEC EDGAR 拉取并解析「" + query + "」近 3 年官方 8-K/6-K/10-Q 业绩公告（约 10~25 秒，完成后自动缓存）…"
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

  var params = new URLSearchParams(window.location.search);
  var initQ = params.get("q") || "小米集团";
  input.value = initQ;
  state.query = initQ;
  loadData(initQ, "quarterly", "");
})();
