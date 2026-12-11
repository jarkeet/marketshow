/* 信用与宏观流动性图表。历史档位由后端按截至该日的数据计算。 */
(() => {
  const payload = JSON.parse(document.getElementById("valuation-data").textContent);
  const root = document.getElementById("credit");
  const format = (v, digits = 0) => v == null ? "—" : v.toLocaleString("zh-CN", {
    minimumFractionDigits: digits, maximumFractionDigits: digits
  });
  const signed = v => v == null ? "样本不足" : (v > 0 ? "+" : "") + format(v, 1);
  const palette = {
    "CCC 率先承压": "#c2410c", "整体信用同步承压": "#b91c1c",
    "分化收敛": "#047857", "常态波动": "#24537c", "样本不足": "#64748b",
    "净收紧": "#c2410c", "基本持平": "#24537c", "净放宽": "#047857",
    "倒挂": "#c2410c", "持平": "#64748b", "正斜率": "#24537c",
    "快速牛陡": "#b91c1c", "快速熊陡": "#a16207", "混合驱动陡峭化": "#7c3aed",
    "常态变化": "#24537c", "解除倒挂确认": "#b91c1c"
  };
  Object.assign(palette, {"尾部高压分化":"#b45309", "阶梯传染预警":"#b91c1c",
    "恶性传染迹象":"#b91c1c", "良性修复":"#047857"});
  Object.assign(palette, {"未倒挂":"#24537c", "当日进入倒挂":"#b91c1c", "当日脱离倒挂":"#b45309",
    "牛陡：短端下降更快":"#24537c", "熊陡：长端上升更快":"#b45309",
    "牛平：长端下降更快":"#7c3aed", "熊平：短端上升更快":"#c2410c",
    "双向变陡：长升短降":"#b45309", "双向变平：长降短升":"#7c3aed",
    "同幅上行：利差不变":"#64748b", "同幅下行：利差不变":"#64748b", "收益率基本未变":"#64748b"});
  // 来源：美联储2026年4月SLOOS脚注3；幅度术语按收紧/放宽方向展开。
  const sloosRating = {bands:[
    {min:null,label:"大幅净放宽",english:"Major Easing",range:"≤ −50%",color:"#065f46"},
    {min:-50,exclusiveMin:true,label:"显著净放宽",english:"Significant Easing",range:"大于−50%，低于−20%",color:"#047857"},
    {min:-20,label:"中度净放宽",english:"Moderate Easing",range:"−20% 至低于−10%",color:"#15803d"},
    {min:-10,label:"小幅净放宽",english:"Modest Easing",range:"−10% 至低于−5%",color:"#4d7c0f"},
    {min:-5,label:"基本保持不变",english:"Basically Unchanged",range:"−5% 至+5%（含两端）",color:"#24537c"},
    {min:5,exclusiveMin:true,label:"小幅净收紧",english:"Modest Tightening",range:"高于+5%，不超过+10%",color:"#a16207"},
    {min:10,exclusiveMin:true,label:"中度净收紧",english:"Moderate Tightening",range:"高于+10%，不超过+20%",color:"#b45309"},
    {min:20,exclusiveMin:true,label:"显著净收紧",english:"Significant Tightening",range:"高于+20%，低于+50%",color:"#c2410c"},
    {min:50,label:"大幅净收紧",english:"Major Tightening",range:"≥ +50%",color:"#b91c1c"}
  ]};
  sloosRating.bands.forEach(band=>{palette[band.label]=band.color;});
  const sloosBand = v => typeof v === "number" && Number.isFinite(v) ? ratingBand(sloosRating,v) : null;
  const sloosState = v => sloosBand(v)?.label || "样本不足";
  const sloosDescription = v => {
    const band=sloosBand(v);
    return band ? band.english+"（"+band.label+"）" : "样本不足";
  };
  const sloosCommentary = [
    ["净放宽非常广泛，银行审批门槛整体向宽松方向调整。", "确认贷款需求是否回升；不直接等于熊市结束。"],
    ["净放宽较广，企业获得贷款的准入环境改善。", "观察贷款需求、实际贷款增长能否跟上。"],
    ["银行整体偏向放宽，信贷供给方向改善。", "结合银行披露的经济前景、竞争及放宽原因。"],
    ["小幅净放宽，偏松变化尚不广泛。", "观察后续调查是否延续放宽。"],
    ["净方向变化很小；不代表现有审批标准已经宽松。", "收紧与放宽可能相抵，应结合两边占比看。"],
    ["小幅净收紧，银行审批略偏谨慎。", "关注抵押要求、风险溢价等贷款条款。"],
    ["净收紧幅度中等，企业贷款审批偏严。", "对比大中型企业、小企业及贷款需求变化。"],
    ["收紧覆盖面较广，信贷供给压力更明显。", "若同时需求转弱，关注贷款增长放缓。"],
    ["净收紧非常广泛，企业融资准入压力较大。", "结合银行风险和信用利差；不单独确认衰退或股市底部。"]
  ];
  const sourceNames = {ccc:"CCC 分化", sloos:"SLOOS", curve2:"10Y−2Y", curve3:"10Y−3M"};
  function badge(label) {
    const span = document.createElement("span");
    span.className = "buffett-badge";
    span.textContent = label;
    span.style.color = palette[label] || "#24537c";
    span.style.background = (palette[label] || "#24537c") + "12";
    return span;
  }
  function table(headers, rows, className = "") {
    return '<div class="table-wrap" tabindex="0" role="region" aria-label="指标评级规则，可横向滚动"><table class="reference-table '+className+'"><thead><tr>' +
      headers.map(h => "<th scope='col'>" + h + "</th>").join("") +
      "</tr></thead><tbody>" + rows.map(row => "<tr>" + row.map(cell => "<td>" + cell + "</td>").join("") + "</tr>").join("") +
      "</tbody></table></div>";
  }
  const cccRules = [
    ["低风险补偿 / 自满观察", "&lt; 750 bp", "&lt; 500 bp", "&lt; 3.0 倍", "风险补偿偏低，也可能反映基本面良好；留意逆向风险"],
    ["常态参考", "750–&lt; 1,000 bp", "500–&lt; 850 bp", "3.0–&lt; 4.5 倍", "本页中间观察档，不代表经统计确认的历史正常区间"],
    ["早期预警 / 明显分化", "1,000–&lt; 1,500 bp", "850–&lt; 1,200 bp", "4.5–&lt; 6.0 倍", "尾部压力突出，需核对 B、BB 是否同步走阔"],
    ["高压 / 强分化", "≥ 1,500 bp", "≥ 1,200 bp", "≥ 6.0 倍", "倍数高仅表示相对分化强；单一高值不能确认危机，比率下降也可能是 BB 加速走阔"]
  ];
  const cccBands = {
    gap: {tipLabel:"剪刀差参考档位", digits:0, unit:" bp", bands:[
      {min:null,label:"低风险补偿",color:"#84cc16"}, {min:500,label:"常态参考",color:"#4477a6"},
      {min:850,label:"早期预警",color:"#f59e0b"},
      {min:1200,label:"高压区",color:"#c81e1e"}]},
    ratio: {tipLabel:"相对分化档位", digits:1, unit:" 倍", bands:[
      {min:null,label:"低风险补偿",color:"#84cc16"}, {min:3,label:"常态参考",color:"#4477a6"},
      {min:4.5,label:"明显分化",color:"#f59e0b"},
      {min:6,label:"强分化（非危机确认）",color:"#c81e1e"}]},
    ccc: {bands:[{min:null,label:"低风险补偿",color:"#84cc16"}, {min:750,label:"常态参考",color:"#4477a6"},
      {min:1000,label:"早期预警",color:"#f59e0b"},
      {min:1500,label:"高压区",color:"#c81e1e"}]}
  };
  const cccViews = [
    {name:"CCC − BB 剪刀差",unit:"bp",digits:0,rating:cccBands.gap,series:[{column:1,name:"CCC − BB",color:"#f59e0b"}]},
    {name:"CCC / BB 倍数",unit:"倍",digits:2,rating:cccBands.ratio,series:[{column:9,name:"CCC / BB",color:"#f59e0b"}]},
    {name:"CCC → B → BB 阶梯",unit:"bp",digits:0,series:[{column:2,name:"CCC 及以下",color:"#c81e1e"},
      {column:8,name:"Single-B",color:"#f59e0b"}, {column:7,name:"BB",color:"#4477a6"},
      {column:3,name:"整体 HY",color:"#047857",dash:"5 3"}]}
  ];
  let curveWindow=20, curveMode="static";
  const curveDecisionMap=new Map(payload.curve_rules?.rows||[]);
  const curveParams=payload.curve_rules?.params||{};
  const curveWaterRating={digits:0,unit:" bp",signed:true,bands:[
    {min:null,label:"深度倒挂",range:"< −50 bp",color:"#b91c1c"},
    {min:-50,label:"轻度倒挂",range:"−50 至 <0 bp",color:"#f97316"},
    {min:0,label:"平坦 / 临界带",range:"0 至 <50 bp",color:"#eab308"},
    {min:50,label:"正常陡峭",range:"50 至150 bp（含）",color:"#16a34a"},
    {min:150,exclusiveMin:true,label:"极端陡峭",range:">150 bp",color:"#2563eb"}
  ]};
  const curveShapeColors={"熊平":"#eab308","牛平":"#f97316","牛陡":"#b91c1c","熊陡":"#b45309",
    "混合 / 单端变化":"#64748b","利差未变":"#64748b","样本不足":"#94a3b8"};
  const curveMotion=row=>row?.[10]?.windows?.[String(curveWindow)]||{shape:"样本不足",spread_change:null};
  const curveDecision=row=>{
    const record=curveDecisionMap.get(row[0]),decision=record?.[String(curveWindow)];
    return decision?{...decision,...payload.curve_rules?.rules?.[decision.id],credit:record.credit}:null;
  };
  function curvePosition(row) { return ratingBand(curveWaterRating,row[1]).label; }
  function curvePhase(row) {
    const meta=row[10];
    if(!meta) return "历史状态待刷新";
    if(row[1]<0) return (meta.inversion_censored?"至少观察倒挂":"连续倒挂")+meta.inversion_calendar_days+"个自然日 · "+
      (meta.confirmed_three_months?"已跨满90日":meta.confirmed_inversion?"已跨满30日":"未满30日，待确认");
    if(meta.recent_deep_exit) return "近期结束持续深度倒挂 · "+meta.last_deep_exit+" · 距今"+meta.deep_exit_age+"个有效日";
    return "当前未倒挂"+(meta.days_since_exit!=null?" · 脱离倒挂后"+meta.days_since_exit+"个有效日":"");
  }
  function curvePlain(row, shortName) {
    const relation=row[1]<0?"低":row[1]>0?"高":"相同";
    const position=row[1]===0?"10年期与"+shortName+"利率相同。":"10年期比"+shortName+"利率"+relation+format(Math.abs(row[1]),0)+" bp。";
    const motion=curveMotion(row), change=motion.spread_change;
    return position+(change==null?"长短端报价缺失或观察窗口不足，暂不判断形态。":"近"+curveWindow+"个有效日利差"+(change>0?"增加":change<0?"减少":"不变")+
      (change===0?"":format(Math.abs(change),0)+" bp")+" · "+motion.shape+(motion.rapid_bull?"（快速）":"")+"。");
  }
  function curvePairMessage(two, three) {
    if(!two||!three||two[0]!==three[0]) return "两条曲线最新日期不一致或缺少报价，请按各自日期阅读。";
    if(two[1]<0&&three[1]>0) return "前哨已倒挂，主裁判仍为正：加息抢跑背离。";
    if(two[1]>0&&three[1]<0) return "前哨已转正，主裁判仍倒挂：降息抢跑背离，不能视为警报解除。";
    if(two[1]<0&&three[1]<0) return "两条均倒挂；风险水位只由主裁判10Y−3M决定。";
    return "两条目前均为非负值；继续以10Y−3M水位、动态和信用判断，不单凭转正解除警报。";
  }
  function curveCreditText(decision) {
    if(!decision) return "组合数据待刷新";
    const c=decision.credit;
    return "HY "+format(c.hy_bp)+" bp（"+(c.hy_date||"缺失")+(c.hy_usable?"":"，不可用于确认")+"）；SLOOS 大/小 "+
      format(c.sloos_large,1)+"% / "+format(c.sloos_small,1)+"%（"+(c.sloos_date||"无核实发布")+(c.sloos_usable?"":"，不可用于确认")+"）；BB "+
      (c.bb_calm?"未触发本页传染观察阈值":"未满足平静确认条件")+"（"+(c.bb_date||"缺失")+"）。";
  }
  function curveManualGuide() {
    return '<p><strong>使用顺序：</strong>①10Y−3M当主裁判，决定五级水位；10Y−2Y当政策预期前哨。②检查倒挂持续性。③比较1个月/3个月动态形态。④排查双曲线背离，再由HY OAS和已发布SLOOS交叉验证。</p>'+
      '<p>本页按用户提供的《完整评级与实战分析手册》执行。以下水位、概率区间和配置措辞属于手册参考，不是纽约联储实时模型输出或经本页验证的收益承诺；“未来12个月内”和“12个月后处于衰退”并不相同，本页不自动测算概率。</p>'+
      '<h4>表一：静态五级水位评级（以 <code>10Y−3M</code> 为基准）</h4>'+
      table(["<code>10Y−3M</code> 利差区间<br>（百分比 / 基点）","静态评级","纽约联储模型<br>未来1年衰退概率","宏观周期含义","美股基准仓位建议"],[
        ["<strong><code>&lt; −0.50%</code></strong><br>（<code>−50 bps</code> 以下）",
          "<strong>深度倒挂</strong><br>（高危预警）","一般 <strong>&gt; 30%–40%</strong>",
          "货币政策处于高度限制性状态，银行“借短贷长”严重亏损并收紧放贷，未来 6–24 个月衰退概率显著上升。",
          "<strong>左侧结构防守</strong>：不急于清空大盘（常有惯性冲高），但应逐步砍掉高杠杆、未盈利小盘股，向现金流稳健的龙头集中。"],
        ["<strong><code>[−0.50%, 0%)</code></strong><br>（<code>−50</code> 至 <code>0 bps</code>）",
          "<strong>轻度倒挂</strong><br>（黄灯警戒）","约 <strong>15%–30%</strong>",
          "资金面持续偏紧，企业借贷与扩产意愿降温，高估值成长股对利率波动高度敏感。",
          "<strong>控制仓位上限</strong>：避免加杠杆追高，密切跟踪 HY OAS 是否开始走阔。"],
        ["<strong><code>[0%, +0.50%)</code></strong><br>（<code>0</code> 至 <code>+50 bps</code>）",
          "<strong>平坦 / 临界带</strong><br>（方向决定风险）","约 <strong>10%–18%</strong>",
          "处于历史正常均值下方：<strong>从上往下跌破</strong>是紧缩预警前奏；<strong>刚结束深度倒挂从下往上冲回</strong>通常是暴风雨前夜。",
          "<strong>按方向决策</strong>：<br>• 若温和走平，维持均衡配置；<br>• 若因短端利率暴跌而结束倒挂，<strong>立刻启动最高级别防守</strong>。"],
        ["<strong><code>[+0.50%, +1.50%]</code></strong><br>（<code>+50</code> 至 <code>+150 bps</code>）",
          "<strong>正常陡峭</strong><br>（健康绿灯）","一般 <strong>&lt; 12%</strong>",
          "借钱期限越长利息越高，银行放贷利润合理，实体信贷渠道畅通，属于最健康的经济扩张斜率。",
          "<strong>宏观顺风期</strong>：维持正常偏多基准仓位，聚焦公司基本面与盈利增长。"],
        ["<strong><code>&gt; +1.50%</code></strong><br>（<code>+150 bps</code> 以上）",
          "<strong>极端陡峭</strong><br>（复苏信号）","一般 <strong>&lt; 5%</strong>",
          "多出现在经济衰退末期或复苏初期——美联储将短期利率压至极低位，市场预期未来经济将强力复苏。",
          "<strong>强进攻窗口</strong>：通常对应大级别熊市见底后的主升浪起点，适合积极配置顺周期与成长资产。"]
      ],"curve-static-ratings")+
      '<p><strong>动态四形态：</strong>牛＝国债收益率下降、债券价格上升；熊＝收益率上升。陡＝长减短增加，平＝长减短减少。两端必须同向才归入四形态；单端不动、方向相反或同幅移动单独列示。</p>'+
      table(["动态形态","利率变化","手册风险解读与核对点"],[
        ["熊平","两端都上升，短端升得更快","中度风险参考：紧缩预期、估值压力；不能仅凭曲线确认已加息。"],
        ["牛平","两端都下降，长端降得更快","偏高风险参考：避险或增长放缓预期，结合信用与小盘股确认。"],
        ["牛陡","两端都下降，短端降得更快","尤其警惕持续深度倒挂后的快速牛陡；未发生过倒挂的温和牛陡不一律等同危机。"],
        ["熊陡","两端都上升，长端升得更快","复苏型与债务/通胀压力型分开看；仅有利率时标为性质待确认，不自动判定股市方向。"]
      ])+
      table(["手册信号组合","状态","规则阅读与参考动作"],[
        ["正常陡峭＋复苏型熊陡/温和牛陡","健康扩张参考","手册建议正常偏多、关注盈利。程序仅在温和牛陡且信用条件齐全时提示绿灯；熊陡复苏属性须外部证据。"],
        ["10Y−2Y<0，10Y−3M>0","加息抢跑 / 黄灯","先作预期前哨，削减纯题材和杠杆风险；不能保证距衰退有一年以上缓冲。"],
        ["10Y−3M<0＋牛平＋HY<400 bp","紧缩消耗 / 橙灯","信用仍较平静，控制风险上限，关注低质量融资；需先满足持续倒挂过滤。"],
        ["10Y−2Y>0，10Y−3M<0","降息抢跑背离","前哨转正不能解除主裁判警报；不直接断言实际降息已发生。"],
        ["近期结束持续深度倒挂＋快速牛陡＋HY>500 bp 或 SLOOS>20%","危机确认期（手册最高红灯）","最高优先级；手册建议大幅降低股票敞口、重视现金和流动性。标签表示条件命中，不是官方危机认定或自动交易。"]
      ])+
      '<p><strong>参数如何落地：</strong>1/3个月动态采用20/60个共同有效日，可在图上切换；持续1/3个月采用连续负利差跨满'+(curveParams.confirm_calendar_days||30)+'/'+(curveParams.strong_confirm_calendar_days||90)+'个自然日。“近期”指持续深度倒挂结束后'+(curveParams.recent_exit_observations||60)+'个有效日内；“快速”指所选窗口利差扩大≥'+(curveParams.rapid_steepening_bp||25)+' bp且为牛陡。深度按<-50 bp，退出按≥0 bp。以上是将手册模糊术语落成代码的可调整参数，不是官方标准。</p>'+
      '<p><strong>信用验证与优先级：</strong>红灯组合＞倒挂后快速牛陡待验证＞持续性过滤＞双曲线背离＞紧缩消耗＞绿灯候选＞其余水位观察。HY严格>500 bp，SLOOS任一企业组严格>20%；HY<400 bp仅作平静参考。信贷只取所选日及此前已发布记录：HY/BB超过7个自然日、SLOOS超过150日或无核实发布日期均不用于确认。绿灯另要求BB<300 bp且20日走阔<25 bp、SLOOS未超20%；这组BB数值是页面交叉验证参数。</p>'+
      '<p><strong>三条使用规范：</strong>不因单日毛刺调仓，先观察至少一个月的持续性；区分首次倒挂与倒挂后快速牛陡，不把“降息”一律当利好；信用信号必须交叉核对。HY低于4%且BB平静不等于保证不会系统性下跌，就业、通胀、金融事件仍需观察。不同日期不拼成同日信号，缺数据就显示待确认。</p>'+
      '<p><strong>画线约定：</strong>10Y−3M为主实线，10Y−2Y为灰色虚线。水位着色依次为深红、橙、黄、绿、蓝，并画−50/0/+50/+150 bp参考线；形态着色按当前20/60日窗口对主曲线分段，前哨不套用主评级。红/橙圆点为进入/脱离倒挂。历史使用当前修订值，不是当时数据版本回测。</p>';
  }
  const definitions = [
    {
      key: "ccc", title: "CCC 及以下信用利差分化", english: "Credit Tiering · CCC vs BB · Quality Spread Divergence",
      sources: ["ccc"], series: cccViews[0].series, rating:cccBands.gap, digits:0,
      unit: "bp", years: 3,
      intro: "整体 HY 是按市值加权的指数，BB 等较高资质成分可能掩盖 CCC 尾部压力；各评级权重随成分变化，不固定为某一比例。用不重叠的 CCC 与 BB 评级组观察内部撕裂，再通过 Single-B 跟踪压力传导。",
      guide: "<p><strong>两种公式：</strong>绝对剪刀差 = CCC OAS − BB OAS（bp）；相对比率 = CCC OAS ÷ BB OAS（倍，BB ≤ 0 时不计算）。1% = 100 bp。比率反映相对风险定价，并不能完全剔除利率、久期、行业与指数成分影响。</p>" +
        table(["本页观察分档", "CCC 绝对 OAS", "CCC − BB", "CCC / BB", "市场含义"], cccRules) +
        "<p><strong>分档依据：</strong>FRED/ICE 提供 OAS 数据与指数定义；本次查阅的机构研究使用 CCC/BB 比率及评级间差值分析分化，但未给出与本表相同的统一四档评级标准。本表沿用原经验表的主要边界：CCC 为750/1,000/1,500 bp，剪刀差为500/850/1,200 bp，比率为3/4.5/6倍，将相邻区间连续衔接。边界值归入较高一档；这是本页显示约定，未经全历史回测，不能视为官方评级或经验证的危机临界值。</p>" +
        "<p>各列独立分档，读数可能落在不同档位。浅绿＝低补偿，蓝色＝常态参考，橙黄＝预警，红色＝高压或强分化；低补偿也可能意味着自满。比率不存在已核实的固定危机阈值，≥6倍只标记强分化。</p>" +
        table(["动态观察，按顺序匹配", "截至该日的共同交易日条件"], [
          ["阶梯传染预警", "CCC ≥ 1,000 bp、BB ≥ 300 bp，且 B 近20日走阔 ≥ 100 bp 或近40日走阔 ≥ 150 bp"],
          ["恶性传染迹象", "比率近20日下降、CCC ≥ 1,000 bp、BB 走阔 ≥ 25 bp，且 CCC 收窄不超过25 bp（或仍在走阔）"],
          ["良性修复", "比率近20日下降、CCC 收窄 ≥ 50 bp，且 BB 持平或收窄"],
          ["CCC 率先承压", "CCC 近20日走阔 ≥ 50 bp，CCC−BB 扩大 ≥ 50 bp，HY 走阔 &lt; 25 bp"],
          ["尾部高压分化", "未触发上述条件，CCC ≥ 1,000 bp、CCC−BB ≥ 850 bp，且比率 ≥ 4.5 倍"],
          ["常态波动 / 样本不足", "其余情况 / 不足20个共同交易日；40日条件不足时不启用"]
        ]) +
        "<p><strong>看盘顺序：</strong>先比对四条 OAS，再看剪刀差与倍数，最后核对 B、BB 的20/40日变化。300 bp 是 BB 传导观察下沿，350 bp 可作进一步确认参考；这些项目参数只提示压力，不直接产生买卖或仓位指令。</p>" +
        "<p><strong>交叉验证：</strong>结合 IWM/SPY 的相对表现及下方 SLOOS 银行信贷标准。小盘股与 CCC 企业可能共享融资脆弱性，但不等于成分高度重合；信贷收紧也不保证违约潮必然发生。</p>" +
        "<p><strong>两项限制：</strong>违约债券被剔除及指数再平衡可能使 OAS 技术性回落，应结合实际违约率；FRED 自2026年4月起仅提供滚动三年 ICE 历史，本图不计算或宣称“1996年以来分位数”。缺失早期历史不补零、不推算。</p>",
      links: [["CCC 及以下 OAS", "https://fred.stlouisfed.org/series/BAMLH0A3HYC"],
        ["Single-B OAS", "https://fred.stlouisfed.org/series/BAMLH0A2HYB"],
        ["BB OAS", "https://fred.stlouisfed.org/series/BAMLH0A1HYBB"],
        ["整体 HY OAS", "https://fred.stlouisfed.org/series/BAMLH0A0HYM2"],
        ["RPIA：CCC/BB 比率研究（2024Q2，第4页）", "https://rpia.ca/docs/default-source/newsletters/credit-market-themes-in-5-charts---q2-2024.pdf"],
        ["Xponance：信用分化研究（2026Q3）", "https://www.xponance.com/the-bill-comes-due-q3-2026-fixed-income-review-and-outlook/"]],
      summary(row, area) {
        area.append("CCC − BB " + format(row[1]) + " bp · CCC / BB " + format(row[9],2) + " 倍", badge(row[6]));
        area.append(document.createElement("br"), "CCC " + format(row[2]/100,2) + "% · B " + format(row[8]/100,2) +
          "% · BB " + format(row[7]/100,2) + "% · HY " + format(row[3]/100,2) + "% · " + row[0]);
        for (const [name, value, rating] of [["CCC",row[2],cccBands.ccc],["剪刀差",row[1],cccBands.gap],["倍数",row[9],cccBands.ratio]]) {
          const band = value == null ? null : ratingBand(rating,value), tag = badge(name+"："+(band?.label||"不可计算"));
          if(band){tag.style.color=band.color;tag.style.background=band.color+"12";} area.append(tag);
        }
      },
      tip(row) {
        return [row[0], "CCC − BB　"+format(row[1])+" bp · "+ratingBand(cccBands.gap,row[1]).label,
          "CCC / BB　"+format(row[9],2)+" 倍 · "+(row[9]==null?"BB ≤ 0，不计算":ratingBand(cccBands.ratio,row[9]).label),
          "CCC / B / BB / HY　"+[row[2],row[8],row[7],row[3]].map(v=>format(v)).join(" / ")+" bp",
          "20 日 CCC / B / BB / HY　"+[row[4],row[10],row[11],row[5]].map(signed).join(" / ")+" bp",
          "40 日 B / BB　"+signed(row[12])+" / "+signed(row[13])+" bp",
          "20 日比率变化　"+(row[14]==null?"样本不足":(row[14]>0?"+":"")+format(row[14],3))+" 倍", "动态观察　"+row[6]].join("\n");
      }
    },
    {
      key: "sloos", title: "银行信贷标准调查（SLOOS）", english: "Senior Loan Officer Opinion Survey",
      sources: ["sloos"], series: [{column: 1, name: "大中型企业", color: "#176b78"}, {column: 2, name: "小企业", color: "#d75b40"}],
      unit: "%", years: 0,
      intro: "SLOOS 调查银行过去三个月如何调整贷款审批标准。本图分别展示大中型企业和小企业的工商业贷款：净收紧比例 = 报告收紧的银行占比 − 报告放宽的银行占比。正值表示净收紧，负值表示净放宽；它描述变化方向和覆盖面，不是贷款利率或审批标准的绝对松紧水平。",
      guide: "<p><strong>先读懂数值：</strong>例如40%的银行收紧、20%放宽，净收紧比例就是+20%；它不表示只有20%的银行收紧，也不表示贷款利率上涨20%。接近0可能是多数银行不变，也可能是收紧与放宽相互抵消。</p>" +
        "<p><strong>分档依据：</strong>按美联储2026年4月 SLOOS 脚注3，净变化幅度分为基本不变、小幅、中度、显著、大幅五类，再按放宽／收紧方向展开为下列九档。最新标签、历史提示和规则表共用这套定义。第三、四列是根据官方调查定义及报告整理的阅读提示，不是官方衰退或股票买卖评级。</p>" +
        table(["净收紧比例（收紧银行占比 − 放宽银行占比）", "美联储净变化分档", "信贷环境含义", "看盘要点"],
          sloosRating.bands.map((band,i)=>[band.range,band.english+"（"+band.label+"）",...sloosCommentary[i]])) +
        "<p><strong>最容易看反的地方：</strong>从+40%降到+20%，仍是净收紧，只是净收紧银行占比下降，不是已经净放宽。净比例进入−5%以下才属于本表的净放宽档。接近0也可能是在此前较严的审批标准上维持不变。</p>" +
        "<p><strong>结合需求和条款：</strong>标准看银行是否愿意批贷，需求看企业是否愿意借款，条款另看利率加点、抵押要求等。美联储2023年6月货币政策报告指出，标准收紧与需求转弱共同伴随银行贷款增长放缓。因此，单看一档不能判断经济必然衰退或股市何时反转。</p>" +
        "<p><strong>官方幅度术语不是统计检验：</strong>±5%内为基本保持不变，不代表所有银行都不变，也不能固定解释为“3家银行抽样噪音”。Significant 在这里是“显著幅度”的描述，不等于已通过统计显著性检验。</p>" +
        "<p><strong>历史覆盖与日期：</strong>两条 FRED 序列均从1990年二季度起，默认展示现有全部历史。实心点按 ALFRED 已核实发布日期定位；早期缺少发布日期记录的季度使用空心点，按 FRED 统计季度首日定位，该日期不是发布日期。悬停分别注明日期依据、统计季度与较上季变化（百分点）。季度标签不等于贷款实际发生月份，调查通常回顾此前三个月。历史值为当前修订数据，未核实发布日期的记录不能用于按信息可得时间回测。</p>",
      links: [["美联储调查与历次发布", "https://www.federalreserve.gov/data/sloos.htm"],
        ["官方分档定义（2026年4月调查，脚注3）", "https://www.federalreserve.gov/data/sloos/sloos-202604.htm"],
        ["大中型企业", "https://fred.stlouisfed.org/series/DRTSCILM"], ["小企业", "https://fred.stlouisfed.org/series/DRTSCIS"],
        ["当期调查：标准、需求与条款", "https://www.federalreserve.gov/data/sloos/sloos-202610.htm"],
        ["信贷环境解读：美联储2023年6月货币政策报告", "https://www.federalreserve.gov/monetarypolicy/2023-06-mpr-part1.htm"]],
      summary(row, area) {
        area.append("大中型企业 " + format(row[1], 1) + "%", badge(sloosState(row[1])),
          "　小企业 " + format(row[2], 1) + "%", badge(sloosState(row[2])),
          document.createElement("br"), "统计季度标签 " + row[3] + (row[7] === "quarter" ? " · 发布日期未核实" : " · 发布日期 " + row[0]));
      },
      tip(row) {
        return [row[7] === "quarter" ? "统计季度定位　" + row[0] + "（非发布日期）" : "发布日期　" + row[0],
          ...(row[7] === "quarter" ? ["发布日期未核实；不适用于信息可得时间回测"] : []), "统计季度标签　" + row[3],
          "大中型企业　" + format(row[1], 1) + "% · " + sloosDescription(row[1]),
          "较上季　" + signed(row[5]) + " 个百分点",
          "小企业　" + format(row[2], 1) + "% · " + sloosDescription(row[2]),
          "较上季　" + signed(row[6]) + " 个百分点"].join("\n");
      }
    },
    {
      key: "yieldcurve", title: "美债收益率曲线（10Y−2Y / 10Y−3M）", english: "Treasury Yield Curve · Inversion and Steepening",
      sources: ["curve2", "curve3"], series: [{column:2,name:"主裁判 10Y−3M",color:"#16a34a"},{column:1,name:"前哨 10Y−2Y",color:"#64748b",dash:"5 3"}],
      unit: "bp", years: 10,
      intro: "按用户手册：10Y−3M（T10Y3M）当主裁判，以其五级水位定主评级；10Y−2Y（T10Y2Y）作政策预期前哨。两条均以bp展示，1个百分点=100bp；日度水位、持续性、动态与信用确认分开阅读。",
      guide: curveManualGuide(),
      links: [["主裁判 T10Y3M", "https://fred.stlouisfed.org/series/T10Y3M"],
        ["前哨 T10Y2Y", "https://fred.stlouisfed.org/series/T10Y2Y"],
        ["长端 DGS10", "https://fred.stlouisfed.org/series/DGS10"],
        ["2年端 DGS2", "https://fred.stlouisfed.org/series/DGS2"],
        ["3个月端 DGS3MO", "https://fred.stlouisfed.org/series/DGS3MO"],
        ["纽约联储原始概率模型（与手册参考区间区分）", "https://www.newyorkfed.org/research/capital_markets/ycfaq"]],
      summary(row, area) {
        const decision=curveDecision(row);
        if(decision) {
          const note=document.createElement("p");
          const tag=badge(decision.label);tag.style.color=decision.color;tag.style.background=decision.color+"12";
          note.append(tag," · "+curveWindow+"日窗口",document.createElement("br"),decision.explanation,
            document.createElement("br"),curveCreditText(decision));area.append(note);
        }
        const combined=document.createElement("p"); combined.textContent=curvePairMessage(row[3],row[4]);area.append(combined);
        for (const [key, name, shortName] of [["curve3", "主裁判 10Y−3M","3个月期"],["curve2", "前哨 10Y−2Y","2年期"]]) {
          const latest = payload[key]?.rows.at(-1);
          if (!latest) { area.append(name + " 暂无数据", document.createElement("br")); continue; }
          const block=document.createElement("div"); block.style.marginBottom="10px";
          const level=badge(key==="curve3"?curvePosition(latest):"仅作前哨");
          const levelColor=key==="curve3"?ratingBand(curveWaterRating,latest[1]).color:"#64748b";
          level.style.color=levelColor;
          level.style.background=levelColor+"12";
          block.append(name+"　"+format(latest[1])+" bp", level, document.createElement("br"),
            curvePlain(latest,shortName),document.createElement("br"),curvePhase(latest)+" · 数据日期 "+latest[0]);
          if(latest[8]) block.append(badge(latest[8]));
          area.append(block);
        }
      },
      tip(row) {
        const lines = [row[0]+" · "+curveWindow+"日观察"];
        for (const [index, name] of [[4,"10Y−3M"],[3,"10Y−2Y"]]) {
          const item = row[index];
          lines.push(name+"　"+(item?format(item[1])+" bp · "+(index===4?curvePosition(item):"前哨"):"缺数据"));
        }
        const primary=row[4];
        if(primary) {
          const motion=curveMotion(primary), meta=primary[10];
          lines.push(motion.spread_change==null?"主曲线形态待确认":"主曲线："+(motion.rapid_bull?"快速牛陡":motion.shape)+" · Δ "+signed(motion.spread_change)+" bp");
          if(primary[1]<0) lines.push("倒挂"+meta.inversion_calendar_days+"天 · "+(meta.confirmed_inversion?"已确认":"待持续确认"));
          else if(meta.recent_deep_exit) lines.push("深度倒挂解除："+meta.last_deep_exit);
        }
        const decision=curveDecision(row);
        const labels={crisis:"危机确认（红灯）",await_credit:"牛陡待信用确认",missing_pair:"前哨缺同日报价",noise:"倒挂待持续确认",
          easing_divergence:"降息抢跑背离",hiking_divergence:"加息抢跑",tight_consumption:"紧缩消耗（橙灯）",expansion:"健康扩张参考",bear_unknown:"熊陡性质待确认"};
        if(decision&&decision.id!=="static"&&decision.id!=="noise") lines.push("组合："+(labels[decision.id]||decision.label));
        return lines.join("\n");
      }
    }
  ];
  function rowsFor(config) {
    if (config.key === "ccc") return (payload.ccc?.rows || []).filter(row => row.length >= 15);
    if (config.key !== "yieldcurve") return payload[config.key]?.rows || [];
    const dates = new Map();
    config.sources.forEach((key, index) => {
      for (const row of payload[key]?.rows || []) {
        if (!dates.has(row[0])) dates.set(row[0], [row[0], null, null, null, null]);
        const combined = dates.get(row[0]);
        combined[index + 1] = row[1];
        combined[index + 3] = row;
      }
    });
    return Array.from(dates.values()).sort((a, b) => a[0].localeCompare(b[0]));
  }
  for (const config of definitions) {
    const panel = document.createElement("article");
    panel.id = config.key + "-panel";
    panel.className = "signal chart-panel";
    panel.innerHTML = '<div class="range-head"><h3></h3><div class="ranges" role="group" aria-label="历史时间范围"></div></div>' +
      '<div class="buffett-summary macro-summary"></div><p class="status"></p><p class="range-date"></p>' +
      '<div class="ranges macro-views" role="group" aria-label="信用分化指标视图"></div>' +
      '<div class="buffett-legend"></div><div class="chart" tabindex="0"><svg role="img"></svg><div class="tip" role="tooltip" hidden></div></div>' +
      '<div class="read"><h3>指标说明与评级</h3><p class="definition"></p><div class="rating-guide"></div></div><p class="source"></p>';
    root.append(panel);
    const heading = panel.querySelector("h3"), english = document.createElement("small");
    heading.textContent = config.title;
    english.textContent = config.english; heading.append(english);
    panel.querySelector(".definition").textContent = config.intro;
    panel.querySelector(".rating-guide").innerHTML = config.guide;
    const source = panel.querySelector(".source");
    source.append("来源 · ");
    for (const [name, href] of config.links) {
      const link = document.createElement("a"); link.href = href; link.textContent = name;
      source.append(link, "　");
    }
    for (const key of config.sources) {
      const snapshot = payload[key];
      const name = sourceNames[key];
      source.append(name + " 获取时间 " + (snapshot?.retrieved ? new Date(snapshot.retrieved).toLocaleString("zh-CN", {timeZone: "Asia/Shanghai"}) + "（北京时间）" : "尚未成功获取") + "。");
    }
    if (config.key === "ccc") source.append("© ICE Data Indices。使用范围沿用现有 HY OAS 数据条款。");
    const rows = rowsFor(config), chart = panel.querySelector(".chart"), svg = chart.querySelector("svg");
    const tip = chart.querySelector(".tip"), ranges = panel.querySelector(".ranges");
    chart.setAttribute("aria-label", config.title + "，左右方向键查看历史，Escape 关闭提示");
    svg.setAttribute("aria-label", config.title + "历史图，单位 " + config.unit);
    const missing = config.sources.filter(key => !payload[key]?.rows.length);
    const cached = config.sources.filter(key => payload[key]?.status === "cached");
    panel.querySelector(".status").textContent = [
      missing.length ? missing.map(key => sourceNames[key]).join(" / ") + " 暂无数据" : "",
      cached.length ? cached.map(key => sourceNames[key]).join(" / ") + " 更新失败，沿用缓存" : ""
    ].filter(Boolean).join(" · ");
    if (!rows.length) {
      panel.querySelector(".macro-summary").textContent = "暂无数据";
      chart.remove(); ranges.remove(); continue;
    }
    config.summary(rows.at(-1), panel.querySelector(".macro-summary"));
    const legend = panel.querySelector(".buffett-legend");
    function showLegend() {
      legend.replaceChildren();
      for (const series of config.series) {
        const item = document.createElement("span"); item.textContent = (series.dash ? "┈ " : "● ") + series.name;
        item.style.color = series.color; legend.append(item);
      }
      for(const [i,band] of (config.rating?.bands || []).entries()) {
        const item=document.createElement("span");
        const next=config.rating.bands[i+1];
        const interval=band.min==null?"< "+next.min:next?band.min+"–< "+next.min:"≥ "+band.min;
        item.textContent="━ "+interval+" "+config.unit+" · "+band.label;
        item.style.color=band.color;legend.append(item);
      }
      if(config.key === "yieldcurve") {
        const items=curveMode==="static"?curveWaterRating.bands.map(b=>[b.range+" "+b.label,b.color]):
          Object.entries(curveShapeColors).map(([label,color])=>[label,color]);
        for(const [label,color] of items) {
          const span=document.createElement("span");span.textContent="━ "+label;span.style.color=color;legend.append(span);
        }
        for(const [label,color] of [["● 进入倒挂","#b91c1c"],["● 脱离倒挂（非风险解除）","#b45309"]]) {
          const span=document.createElement("span");span.textContent=label;span.style.color=color;legend.append(span);
        }
      }
    }
    showLegend();
    if (config.key === "sloos") {
      const undated = rows.filter(row=>row[7] === "quarter").length;
      panel.querySelector(".status").append(" · 覆盖1990年起季度历史；"+undated+"期发布日期未核实，按统计季度定位。 ");
      const lagNotice=document.createElement("span");
      lagNotice.textContent="调查窗口的天然滞后性";
      lagNotice.style.color="#b91c1c";
      panel.querySelector(".status").append(lagNotice);
      const dateLegend=document.createElement("span");
      dateLegend.textContent="○ 统计季度定位（非发布日期） · ● 已核实发布日期";
      dateLegend.style.color="#64748b";legend.append(dateLegend);
    }
    let years = config.years, selected = -1;
    const viewControls=panel.querySelector(".macro-views");
    let activeView=0;
    if(config.key === "ccc") {
      cccViews.forEach((view,index)=>{
        const button=document.createElement("button"); button.textContent=view.name;
        button.setAttribute("aria-pressed",String(index===0));
        button.onclick=()=>{
          activeView=index; Object.assign(config,view);
          viewControls.querySelectorAll("button").forEach((b,i)=>b.setAttribute("aria-pressed",String(i===activeView)));
          svg.setAttribute("aria-label",config.title+" · "+view.name+"，单位 "+view.unit);
          // 阶梯视图没有单一评级渐变。
          config.rating=view.rating || null;
          showLegend(); draw();
        };
        viewControls.append(button);
      });
      panel.querySelector(".status").append(" · 仅含同日有效报价；FRED 原始窗口约三年，无1996年以来完整分位。 ");
    } else if(config.key === "yieldcurve") {
      viewControls.setAttribute("aria-label","动态观察窗口及主曲线着色模式");
      for(const [kind,value,label] of [["window",20,"1个月（20日）"],["window",60,"3个月（60日）"],["mode","static","五级水位着色"],["mode","dynamic","动态形态着色"]]) {
        const button=document.createElement("button");button.textContent=label;
        button.dataset.curveKind=kind;button.dataset.curveValue=value;
        button.setAttribute("aria-pressed",String(kind==="window"?curveWindow===value:curveMode===value));
        button.onclick=()=>{
          if(kind==="window") curveWindow=value;else curveMode=value;
          viewControls.querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.curveKind==="window"?Number(b.dataset.curveValue)===curveWindow:b.dataset.curveValue===curveMode)));
          panel.querySelector(".macro-summary").replaceChildren();config.summary(rows.at(-1),panel.querySelector(".macro-summary"));
          showLegend();draw();
        };
        viewControls.append(button);
      }
    } else viewControls.remove();
    const rangeOptions=[[1,"近1年"],[3,"近3年"],[10,"近10年"],...(config.key === "sloos" ? [[20,"近20年"]] : []),[0,"全部历史"]];
    for (const [value, title] of rangeOptions) {
      if (config.key === "ccc" && value === 10) continue;
      const button = document.createElement("button");
      button.dataset.years = value; button.textContent = config.key === "ccc" && value === 0 ? "现有全部数据" : title;
      button.onclick = () => { years = value; draw(); }; ranges.append(button);
    }
    function draw() {
      tip.hidden = true; selected = -1;
      ranges.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(Number(b.dataset.years) === years)));
      const last = rows.at(-1)[0], from = String(Number(last.slice(0, 4)) - years) + last.slice(4);
      const shown = years ? rows.filter(row => row[0] >= from) : rows;
      panel.querySelector(".range-date").textContent = shown[0][0] + " 至 " + last + " · " + shown.length + " 个有效观测" +
        (config.key === "ccc" ? " · 数据覆盖 "+rows[0][0]+" 至 "+last : "");
      const width = Math.max(260, chart.clientWidth), height = config.key === "yieldcurve" ? (width<540?360:420) : 250;
      const left = 54, right = width - (config.rating || config.key === "yieldcurve" ? 58 : 16), top = 24, bottom = height-30;
      const values = shown.flatMap(row => config.series.map(s => row[s.column])).filter(v => v != null);
      if(config.key === "yieldcurve") values.push(-50,0,50,150);
      if (!values.length) {
        svg.replaceChildren(); tip.hidden=true;
        panel.querySelector(".range-date").append(" · 此范围无有效比率（BB ≤ 0），请切换视图");
        chart.onpointermove=chart.onpointerdown=chart.onkeydown=null;
        return;
      }
      const min = Math.min(0, ...values), max = Math.max(0, ...values), pad = Math.max((max-min)*0.08, config.unit === "倍" ? 0.1 : 1);
      const lo = config.key === "ccc" && min >= 0 ? 0 : min - pad, hi = max + pad;
      const firstTime = Date.parse(shown[0][0]), lastTime = Date.parse(last);
      const x = row => left + (right-left)*(Date.parse(row[0])-firstTime)/Math.max(1, lastTime-firstTime);
      const y = value => bottom - (bottom-top)*(value-lo)/(hi-lo);
      svg.setAttribute("viewBox", "0 0 " + width + " " + height);
      svg.replaceChildren();
      function element(tag, attrs, text) {
        const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
        for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
        if (text != null) node.textContent = text;
        svg.append(node); return node;
      }
      if(config.key === "yieldcurve") {
        curveWaterRating.bands.forEach((band,i,bands)=>{
          const upper=bands[i+1]?.min??hi, lower=band.min??lo;
          const a=Math.max(top,Math.min(bottom,y(Math.min(hi,upper)))),b=Math.max(top,Math.min(bottom,y(Math.max(lo,lower))));
          if(b>a) element("rect",{x:left,y:a,width:right-left,height:b-a,fill:band.color,opacity:0.06});
        });
      }
      for (let i = 0; i <= 4; i++) {
        const value = lo + (hi-lo)*i/4, py = y(value);
        element("line", {x1:left, x2:right, y1:py, y2:py, stroke:"#e3e9ee"});
        element("text", {x:left-6, y:py+4, "text-anchor":"end"}, format(value, config.unit === "倍" ? 1 : 0));
      }
      element("line", {x1:left, x2:right, y1:y(0), y2:y(0), stroke:"#718197", "stroke-dasharray":"4 3"});
      element("text", {x:left, y:14}, config.unit);
      const plot=config.rating ? ratingPlot(config.rating,"ccc-"+activeView+"-gradient",y,lo,hi,left,right,top,bottom) : null;
      if(plot) svg.insertAdjacentHTML("beforeend",plot.defs+plot.thresholds);
      const manualPlot=config.key === "yieldcurve" ? ratingPlot(curveWaterRating,"curve-manual-water",y,lo,hi,left,right,top,bottom) : null;
      if(manualPlot) svg.insertAdjacentHTML("beforeend",manualPlot.defs+manualPlot.thresholds);
      for (const series of config.series) {
        let path = "", connected = false;
        const dynamicMain=config.key==="yieldcurve"&&series.column===2&&curveMode==="dynamic";
        const pieces=[];let previousPoint=null,lastColor=null;
        for (const row of shown) {
          const value = row[series.column];
          if (value == null) { connected = false;previousPoint=null;lastColor=null;continue; }
          const px = x(row), py = y(value);
          path += (connected ? "L" : "M") + px.toFixed(2) + " " + py.toFixed(2) + " ";
          if(dynamicMain) {
            const color=curveShapeColors[curveMotion(row[4]).shape]||"#94a3b8",point=px.toFixed(2)+" "+py.toFixed(2);
            if(color===lastColor&&previousPoint) pieces.at(-1).d+=" L"+point;
            else pieces.push({color,d:"M"+(previousPoint||point)+" L"+point});
            previousPoint=point;lastColor=color;
          }
          connected = true;
          if (config.key === "sloos" || shown.length === 1) element("circle", {cx:px, cy:py, r:3,
            fill:config.key === "sloos" && row[7] === "quarter" ? "#fff" : series.color,
            stroke:series.color,"stroke-width":1.3});
          if (config.key === "yieldcurve" && row[series.column+2]?.[8]) {
            const entering=row[series.column+2][8]==="当日进入倒挂";
            element("circle", {cx:px, cy:py, r:4, fill:entering?"#b91c1c":"#b45309"});
          }
        }
        if(dynamicMain) {
          for(const piece of pieces) element("path",{d:piece.d,fill:"none",stroke:piece.color,"stroke-width":2.6,"stroke-linejoin":"round"});
        } else element("path", {d:path, fill:"none", stroke:config.key==="yieldcurve"&&series.column===2?manualPlot.stroke:plot?.stroke || series.color,
          "stroke-width":config.key==="yieldcurve"&&series.column===2?2.6:1.8,
          "stroke-dasharray":series.dash || "none", "stroke-linejoin":"round"});
      }
      const ticks = Math.min(width < 540 ? 3 : 6, shown.length);
      for (let i = 0; i < ticks; i++) {
        const row = shown[Math.round((shown.length-1)*i/Math.max(1, ticks-1))];
        element("text", {x:x(row), y:height-6, "text-anchor":i === 0 ? "start" : i === ticks-1 ? "end" : "middle"}, row[0]);
      }
      const guide = element("line", {y1:top, y2:bottom, stroke:"#718197", "stroke-dasharray":"3 3", visibility:"hidden"});
      const dots = config.series.map(s => element("circle", {r:4, fill:s.color, stroke:"#fff", "stroke-width":1.5, visibility:"hidden"}));
      function hide() {
        tip.hidden = true; guide.setAttribute("visibility", "hidden");
        dots.forEach(dot => dot.setAttribute("visibility", "hidden"));
      }
      function pick(index) {
        selected = Math.max(0, Math.min(shown.length-1, index));
        const row = shown[selected], px = x(row);
        guide.setAttribute("x1", px); guide.setAttribute("x2", px); guide.setAttribute("visibility", "visible");
        config.series.forEach((s, i) => {
          const value = row[s.column], dot = dots[i];
          dot.setAttribute("visibility", value == null ? "hidden" : "visible");
          if (value == null) return;
          dot.setAttribute("cx", px); dot.setAttribute("cy", y(value));
          dot.setAttribute("fill", config.key==="yieldcurve"&&s.column===2 ? (curveMode==="static"?ratingBand(curveWaterRating,value).color:curveShapeColors[curveMotion(row[4]).shape]||"#94a3b8") : config.rating ? ratingBand(config.rating,value).color : s.color);
        });
        tip.textContent = config.tip(row);
        positionTip(chart, tip, px*chart.clientWidth/width);
        if(config.key === "yieldcurve") {
          const value=row[2]??row[1];
          if(value!=null&&y(value)<(top+bottom)/2) tip.style.top=Math.max(8,(bottom*chart.clientWidth/width)-tip.offsetHeight-8)+"px";
        }
      }
      chart.onpointermove = chart.onpointerdown = event => {
        const box = svg.getBoundingClientRect(), px = (event.clientX-box.left)*width/box.width;
        pick(shown.reduce((best, row, i) => Math.abs(x(row)-px) < Math.abs(x(shown[best])-px) ? i : best, 0));
      };
      chart.onpointerleave = chart.onblur = hide;
      chart.onkeydown = event => {
        if (event.key === "Escape") hide();
        if (["ArrowLeft", "ArrowRight"].includes(event.key)) {
          event.preventDefault();
          pick(selected < 0 ? shown.length-1 : selected + (event.key === "ArrowLeft" ? -1 : 1));
        }
      };
    }
    draw();
    let renderedWidth = chart.clientWidth;
    new ResizeObserver(() => {
      if (chart.clientWidth !== renderedWidth) { renderedWidth = chart.clientWidth; draw(); }
    }).observe(chart);
  }
})();
