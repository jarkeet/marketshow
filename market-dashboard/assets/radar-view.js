(() => {
"use strict";
const $=id=>document.getElementById(id);
const esc=v=>String(v??"").replace(/[&<>"']/g,x=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[x]));
const num=(v,d=2)=>v==null?"—":v.toFixed(d);
const pct=(v,d=1)=>v==null?"—":num(100*v,d)+"%";
const signed=(v,d=2)=>v==null?"—":Number(v.toFixed(d))===0?num(0,d):(v>0?"+":"")+num(v,d);
const diff=(v,w)=>v==null||w==null?null:v-w;
const delta=v=>v==null?"—":'<span class="'+(v>0?"pos":v<0?"neg":"")+'">'+signed(100*v)+'%</span>';
const pp=v=>v==null?"—":signed(v*100,1)+" 点";
const label={repair:"低位修复",leader:"趋势领涨",risk:"风险升温"};
const trend=t=>t==null?"—":({"1":"上行","0":"震荡","-1":"下行"}[t]);
const tags=a=>a.aligned?a.labels.map(k=>'<span class="tag '+k+'">'+label[k]+'</span>').join(" ")||(a.kind==="跨境"?"跨境观察":"—"):'<span class="warn">行情待更新</span>';
const spark=(xs,color)=>{
  const vals=xs.filter(Number.isFinite);
  if(!vals.length)return "<small>暂无完整历史</small>";
  const lo=Math.min(...vals),hi=Math.max(...vals);
  let pen=false,d="";
  xs.forEach((v,i)=>{
    if(v==null){pen=false;return;}
    d+=(pen?" L":" M")+(i*240/Math.max(1,xs.length-1)).toFixed(2)+" "+(39-(v-lo)/(hi-lo||1)*36).toFixed(2);
    pen=true;
  });
  return '<svg viewBox="0 0 240 42" preserveAspectRatio="none" aria-hidden="true"><path d="'+d+'" vector-effect="non-scaling-stroke" fill="none" stroke="'+color+'" stroke-width="1.8"/></svg>';
};
const rules='<p>低位修复要求估值分位不高于30%、250日区间位置不高于35%、站上20日均线且20日涨幅为正。趋势领涨要求60日上涨并跑赢沪深300、站上60日均线，60与120日平均涨幅在组内前四分之一（向上取整，至少4只）。沪深300自身不参加相对领涨判断。</p>'+
'<p>风险升温要求估值分位至少80%或区间位置至少85%，同时收盘跌破20日线。任一必要条件不再满足即退出。跨境仅观察，行情未对齐不入选。每个条件独立判断，清单不产生交易。</p>'+
'<p>估值分位为过去最多1250与2430个有效交易日中低于当日估值的比例，各占一半，至少250个历史值。估值超过14个自然日停用。区间位置为现价在区间最低与最高收盘间的线性位置。中期上行要求收盘高于120日线且均线高于20日前，反向为下行，其余为震荡。</p>'+
'<p>核心情绪按波动、宽基量能、融资、RSI 四项历史得分，以25、20、20、10为相对权重，缺项留空。历史检验使用前一可得情绪日，规避当日发布时间不明确的问题。新近才有的个股广度、涨跌停分不混入长期口径。</p>';
$("rules").innerHTML=rules;
let data, shown=[], tab="daily", active="ma120", busy=false, stars=new Set();
try{ stars=new Set(JSON.parse(localStorage.getItem("radar-stars")||"[]")); }catch{}
const pick=s=>data.items.find(x=>x.slug===s);
function cards(){
  const e=data.env,n=e.now,s=e.sources;
  const level=(x,a,b,labels)=>x==null?"缺数据":labels[x<=a?0:x<=b?1:2];
  const cross=data.items.filter(a=>a.kind!=="跨境");
  $("coverage").textContent="沪深300基准 · 境内行情 "+cross.filter(a=>a.aligned).length+"/"+cross.length+" · 下图近120日";
  const w=n.breadth20!=null&&n.breadth!=null?n.breadth20-n.breadth:null;
  $("summary").textContent="沪深300中期"+trend(n.trend)+"，距250日高点 "+pct(n.dd)+"。"+
    (w==null?"广度样本不足。":w>.2?"短期修复范围大于中期，关注能否延续。":w<-.2?"短期广度明显转弱。":"短中期广度差距有限。")+
    (n.latest_fg!=null?" 当日情绪仅供观察，历史检验采用滞后核心分。":" 当日情绪待更新。");
  const items=[
    ["ma120","中期趋势",trend(n.trend),pct(n.ma120),"距120日线","沪深300收盘 "+num(pick("hs300").now.close)+"，距20 / 60 / 120 / 250日均线分别为 "+[20,60,120,250].map(j=>pct(n["ma"+j])).join(" / ")+"。方向依据120日线位置与斜率。"],
    ["val","市场估值",level(n.val,.25,.75,["偏低","中部","偏高"]),pct(n.val),"沪深300 · "+(pick("hs300").val_date||"—"),"沪深300估值日 "+(pick("hs300").val_date||"—")+"，股债收益差 "+num(n.equity_bond_spread_pct)+"%（"+(s.bond||"—")+"），十年国债收益率 "+num(n.cn10y_yield_pct,3)+"%（"+(s.yield10||"—")+"）。"],
    ["latest_fg","市场情绪",level(n.latest_fg,20,80,["恐慌","中性","过热"]),num(n.latest_fg),"当日恐惧贪婪指数","回测使用 "+(s.mood||"—")+" 核心情绪 "+num(n.core)+"，对应波动 / 量能 / 融资 / RSI 分为 "+["vol_score","turnover_score","margin_score","rsi_score"].map(k=>num(n[k],1)).join(" / ")+"。同日恐惧贪婪 "+num(n.fg)+"，短期情绪 "+num(n.short)+"，宽基压力分 "+num(n.pressure)+"。"],
    ["breadth","市场广度",level(n.breadth,.35,.65,["偏窄","中部","较广"]),pct(n.breadth),"指数站上60日线","境内 "+n.count+" 只有效指数中，站上20 / 60日线的比例为 "+pct(n.breadth20)+" / "+pct(n.breadth)+"。全市场个股 "+(s.stock||"—")+(e.estimate?"（收盘快照暂估）":"")+"，样本 "+(n.valid_stock_count??"—")+" 只，分别为 "+num(n.above_ma20_pct)+"% / "+num(n.above_ma60_pct)+"%。"],
    ["activity","交易活跃度",level(n.activity,.9,1.1,["缩量","平稳","放量"]),n.activity==null?"—":num(n.activity)+"×","成交额 · 5日 / 20日","沪深A股成交额 "+num(n.amount_yi)+" 亿元（"+(s.amount||"—")+"），融资余额近20日变化 "+pct(n.margin20)+"（"+(s.margin||"—")+"）。成交活跃度仅描述交易流动性。"]
  ];
  const change=(k,d)=>{const v=diff(n[k],e[d][k]);return ["latest_fg","activity"].includes(k)?signed(v,k==="latest_fg"?1:2):pp(v);};
  $("cards").innerHTML=items.map(([k,t,state,value,desc])=>'<button data-card="'+k+'" aria-pressed="'+(k===active)+'"><em>'+state+'</em>'+t+'<strong>'+value+'</strong><small>'+desc+'</small>'+spark(e.lines[k],"#85e1ce")+'<small>5日 '+change(k,"ago5")+'　20日 '+change(k,"ago20")+'</small></button>').join("");
  const line=items.find(x=>x[0]===active);
  $("explain").innerHTML='<b>'+line[1]+' · '+line[2]+' '+(e.days[active]??"—")+' 个交易日</b>　'+esc(line[5]);
}
const phaseNames=["常态观察","低估关注","恐慌窗口","初步修复","扩散确认","趋势确认","高位走弱","数据不足"];
phaseNames.forEach((name,i)=>$("filter").add(new Option("阶段 · "+name,"phase"+i)));
function timeline(steps){
  return '<div class="trail">'+steps.map(t=>'<span>'+esc(t.name)+'<small>'+t.date+'</small></span>').join('<i>›</i>')+'</div>';
}
function phaseCell(a){
  const t=a.stage;
  if(!a.aligned||!t)return '<small>暂停 · 待更新</small>';
  return '<button class="link" data-item="'+a.slug+'">'+esc(t.name)+'</button><small>'+t.days+'日 · 此前'+(t.trail.at(-2)?.name||"无记录")+'</small>';
}
function phaseDetail(a){
  const t=a.stage;
  if(!t)return "";
  return '<section class="phase-box"><b>'+(a.aligned?"当前":"上次有效")+'阶段　'+esc(t.name)+' · '+t.days+' 日</b>'+timeline(t.trail)+
    '<p>'+esc(t.reason)+'</p>'+(t.threshold==null?"":
    '<p>估值分位 '+pct(a.now.val)+' / 动态低估线 '+pct(t.threshold)+'　观察日距10日低点 '+pct(t.rebound)+' / 观察日修复门槛 '+pct(t.hurdle)+'</p>'+
    (t.turn!=="—"?'<p>本轮 '+t.turn+' 修复时反弹 '+pct(t.trigger_rebound)+'，当时门槛 '+pct(t.trigger_hurdle)+'。'+(t.support?'最近支持来自'+t.support+'。':'')+'</p>':'')+
    '<p>本轮窗口 '+t.seed+'　最近低估 '+t.cheap+'　最近恐慌 '+t.panic+'　本轮修复 '+t.turn+'　最近支持 '+t.confirm+'</p>'+
    '<p>观察日广度恢复 '+(t.broad?"是":"否")+' · 同组前1/3 '+(t.strong?"是":"否")+' · 中期方向 '+trend(a.now.trend)+'</p>')+'</section>';
}
function stages(){
  const h=data.env.stages,t=h.at(-1),m=data.env.now;
  $("regime").innerHTML='<b>'+t.name+' · '+t.days+' 日</b>'+timeline(h.slice(-4))+
    (data.env.required_count ? '<div>境内有效行情 '+m.count+' 条，阶段判断至少需要 '+data.env.required_count+' 条，还差 '+(data.env.required_count-m.count)+' 条。</div>' : '')+
    '<div>沪深300 '+trend(m.trend)+'　20日广度 '+pct(m.breadth20)+'（近20日最低 '+pct(data.env.floor20)+'）'+'　60日广度 '+pct(m.breadth)+'　前期核心情绪 '+num(m.core,1)+'</div>';
  const pool=data.items.filter(a=>a.aligned&&a.kind!=="跨境"&&a.stage);
  const chip=a=>'<button data-item="'+a.slug+'">'+esc(a.name)+' · '+(a.stage.days===1?"新":a.stage.days+"日")+'</button>';
  $("phase-list").innerHTML=[1,2,3,4,5].map(i=>{
    const items=pool.filter(a=>a.stage.level===i).sort((a,b)=>a.stage.days-b.stage.days);
    return '<article><b>'+i+'　'+phaseNames[i]+'　'+items.length+'</b>'+(items.map(chip).join("")||"<small>暂无</small>")+'</article>';
  }).join("");
  const early=pool.filter(a=>a.stage.level>=2&&a.stage.level<=5&&data.dates.indexOf(a.stage.seed)>=Math.max(0,data.dates.indexOf(data.date)-4));
  $("early").innerHTML="<b>近5日新开窗口</b>　"+(early.map(a=>'<button class="link" data-item="'+a.slug+'">'+esc(a.name)+' · '+a.stage.seed+'</button>').join("　")||"暂无新增")+"　<small>保留已跳到后续阶段的提醒</small>";
  const moves=pool.filter(a=>a.stage.days<=5&&a.stage.trail.length>1).sort((a,b)=>a.stage.days-b.stage.days);
  $("moves").innerHTML="近5日变化　"+(moves.map(a=>'<button class="link" data-item="'+a.slug+'">'+esc(a.name)+' · '+a.stage.trail.at(-2).name+' → '+a.stage.name+'</button>').join("　")||"暂无阶段变化");
}
function daily(){
  cards();stages();
  $("lists").innerHTML=Object.entries(label).map(([k,title])=>{
    const a=data.items.filter(x=>x.labels.includes(k)).sort((a,b)=>a.age[k]-b.age[k]);
    return '<div class="list '+k+'"><b>'+title+'　'+a.length+'</b>'+
    (a.map(x=>'<button data-item="'+x.slug+'">'+esc(x.name)+' · '+(x.age[k]===1?"新":x.age[k]+"日")+'</button>').join("")||"本期暂无")+"</div>";
  }).join("");
  matrix();
}
function meter(v){
  return v==null?"—":'<span class="bar"><i style="width:'+pct(v)+'"></i></span>'+pct(v);
}
function matrix(){
  const q=$("search").value.trim().toLowerCase(),k=$("kind").value,f=$("filter").value;
  const sorter=[null,"val","location","rs60","dd"][$("sort").selectedIndex];
  shown=data.items.filter(a=>(!k||a.kind===k)&&(a.name+a.code+a.slug).toLowerCase().includes(q)&&
    (!f||(f==="fav"?stars.has(a.slug):f==="stale"?!a.aligned||a.val_date!==data.date:f.startsWith("phase")?a.aligned&&a.stage?.level===Number(f.slice(5)):a.labels.includes(f))));
  shown.sort((a,b)=>{
    if(!sorter)return Number(stars.has(b.slug))-Number(stars.has(a.slug))||Number(b.aligned)-Number(a.aligned);
    const x=a.now[sorter],y=b.now[sorter];
    return x==null||y==null?Number(x==null)-Number(y==null):(x-y)*(sorter==="rs60"?-1:1);
  });
  $("count").textContent=shown.length+" / "+data.items.length;
  $("hint").textContent="点击指数查看走势图和入选依据。估值分位下方标注非当日估值。60日相对为与沪深300的收益差。";
  $("rows").innerHTML=shown.map(a=>{
    const n=a.now,on=stars.has(a.slug);
    return '<tr><td><button class="star '+(on?"on":"")+'" data-star="'+a.slug+'" aria-label="关注'+esc(a.name)+'" aria-pressed="'+on+'">'+(on?"★":"☆")+'</button><button class="link" data-item="'+a.slug+'">'+esc(a.name)+'</button><small>'+a.kind+' · '+a.date+'</small></td><td>'+phaseCell(a)+'</td><td>'+tags(a)+'</td><td>'+num(n.close)+'</td><td>'+meter(n.val)+(a.val_date!==data.date?'<small>'+(a.val_date||"待更新")+'</small>':"")+'</td><td>'+meter(n.location)+'</td><td>'+pct(n.dd)+'</td><td>'+delta(n.ma20)+'</td><td>'+delta(n.ma120)+'</td><td>'+pp(n.rs60)+'</td><td>'+(n.rank?n.rank+" / "+n.peers:"—")+'</td><td>'+trend(n.trend)+'</td></tr>';
  }).join("")||'<tr><td colspan="12">没有匹配的标的</td></tr>';
}
function detail(a){
  const n=a.now;
  $("title").textContent=a.name+" · "+a.code;
  const fields={val:"估值分位",location:"250日位置",loc3:"750日位置",dd:"距250日高点",ma20:"距20日线",ma60:"距60日线",ma120:"距120日线",ma250:"距250日线",r20:"20日涨跌",r60:"60日涨跌",r120:"120日涨跌",rs60:"60日相对沪深300",vol:"60日年化波动"};
  const checks=[
    ["低位修复",[[n.val,.30,"估值分位≤30%"],[n.location,.35,"250日位置≤35%"],[n.ma20,0,"站上20日线",1],[n.r20,0,"20日上涨",1]]],
    ["趋势领涨",[[n.r60,0,"60日上涨",1],[n.rs60,0,"跑赢沪深300",1],[n.ma60,0,"站上60日线",1],[n.peers>=4?n.rank:null,Math.ceil(n.peers/4),"组内前25%"]]]
  ];
  const report=data.sync?.items.find(v=>v.slug===a.slug);
  $("detail").innerHTML='<p>'+a.date+' 收盘 '+num(n.close)+' · '+esc(a.price_source)+'　'+tags(a)+'</p>'+
    phaseDetail(a)+
    (report?.price_issue?'<p class="warn">行情 · '+esc(report.price_issue)+'</p>':'')+
    (report?.val_issue?'<p>估值 · '+esc(report.val_issue)+'</p>':'')+
    '<div class="stats">'+[["估值分位",pct(n.val)],["250日价格位置",pct(n.location)],["中期趋势",trend(n.trend)],["组内排名",n.rank?n.rank+" / "+n.peers:"—"],["5/60日量比",num(n.flow)]].map(([k,v])=>'<div><small>'+k+'</small><b>'+v+'</b></div>').join("")+'</div>'+
    '<p>'+a.line_start+' 至 '+a.date+' · 收盘走势</p>'+spark(a.line,"#087b72")+
    '<p>'+esc(a.source)+' · '+a.metric+' '+num(n.raw)+' · 估值日期 '+(a.val_date||"—")+' · 可用行情始于 '+a.first+'</p>'+
    (!a.aligned?"行情未对齐，暂停入选。":a.kind==="跨境"?"跨境标的仅做位置观察。":checks.map(([k,parts])=>'<p><b>'+k+'　</b>'+parts.map(([v,t,l,gt])=>(v==null?"— ":((gt?v>t:v<=t)?"✓ ":"× "))+l).join("　")+'</p>').join("")+
    '<p>风险升温　'+(n.risk==null?"缺少数据":n.risk?"已满足":"未满足")+' · 高估值或高位置，同时跌破20日线。</p>')+
    '<table><thead><tr><th>指标</th><th>当前</th><th>5日前</th><th>20日前</th></tr></thead><tbody>'+
    Object.entries(fields).map(([k,l])=>'<tr><td>'+l+'</td>'+[n,a.ago5,a.ago20].map(v=>'<td>'+(k==="rs60"?pp(v[k]):pct(v[k],2))+'</td>').join("")+'</tr>').join("")+'</tbody></table>';
  $("drawer").showModal();$("drawer").scrollTop=0;
}
function syncStatus(){
  const s=data.sync;
  $("sync-status").hidden=!s;
  if(!s)return;
  const rows=s.items.slice().sort((a,b)=>Number(!!b.price_issue)-Number(!!a.price_issue)||Number(!!b.val_issue)-Number(!!a.val_issue));
  const waiting=rows.filter(r=>r.price_issue).length;
  const same=rows.filter(r=>r.valuation===s.target).length;
  const n=rows.length;
  $("sync-summary").innerHTML=esc(s.target)+'　行情 '+(n-waiting)+' / '+n+
    (waiting?'　<span class="warn">'+waiting+' 只待更新</span>':'　已对齐')+
    '　同日估值 '+same+' / '+n+'<small>'+(s.due?'等待本轮补采':'下次检查 '+esc(s.next))+' · 展开查看来源和原因</small>';
  $("sync-info").innerHTML='<p>'+(s.checked?'上次'+(s.automatic?'自动':'手动')+'检查 '+esc(s.checked):'尚未同步')+
    ' · 北京时间，服务运行期间自动补采。周频估值保留原始日期，超过 14 天停用。休市日以最近交易日为准。</p>'+
    (s.errors.length?'<p class="warn">'+esc(s.errors.join(" · "))+'</p>':'')+
    '<div class="scroll"><table><thead><tr><th>指数</th><th>行情日 / 来源</th><th>行情状态</th><th>估值日 / 来源</th><th>估值状态</th></tr></thead><tbody>'+
    rows.map(r=>'<tr class="'+(r.price_issue?'late':'')+'"><td>'+
      (pick(r.slug)?'<button class="link" data-item="'+esc(r.slug)+'">'+esc(r.name)+'</button>':esc(r.name))+
      '<small>'+esc(r.code)+'</small></td><td>'+esc(r.price||"—")+'<small>'+esc(r.source)+'</small></td>'+
      '<td class="issue '+(r.price_issue?"warn":"")+'">'+esc(r.price_issue||"已更新")+'</td>'+
      '<td>'+esc(r.valuation||"—")+'<small>'+esc(r.val_source)+'</small></td><td class="issue">'+esc(r.val_issue||"已更新")+'</td></tr>').join("")+
    '</tbody></table></div>';
}
function quality(){
  const a=data.audit;
  const names={fg:"恐惧贪婪（滞后）",core:"固定核心情绪",above_ma20_pct:"全市场个股广度",activity:"成交额比",margin20:"融资20日变化",equity_bond_spread_pct:"股债收益差",cn10y_yield_pct:"十年国债",breadth:"指数池广度"};
  $("audit").innerHTML='<p>'+data.version+' · '+data.date+' · '+(data.digest?"收盘快照 SHA-256 前16位 "+data.digest.slice(0,16):"按当前本地数据重建")+'</p>'+
    '<p>以沪深300交易日为基准。北京时间15点后检查境内日线，17点后检查跨境行情。行情与估值独立更新，备用点位校验昨收后使用。只有收盘价时不填开盘价。跨境仅做观察。</p>'+
    '<p>情绪、融资、国债及股债差在历史计算中严格取此前记录，成交额和个股广度允许当日收盘值。最近可得记录最多沿用10天，股债差14天。新增快照按日期与内容散列保存，历史回放使用现有文件重建，不代表当年原始发布版本。</p>'+
    (a?'<h3>按沪深300交易日对齐后的有效覆盖</h3><table><thead><tr><th>指标</th><th>开始</th><th>截至</th><th>有效日</th></tr></thead><tbody>'+
    Object.entries(a.sources).map(([k,v])=>'<tr><td>'+names[k]+'</td><td>'+(v.start||"—")+'</td><td>'+(v.end||"—")+'</td><td>'+v.n+'</td></tr>').join("")+'</tbody></table>'+
    '<h3>指数数据检查</h3><p>缺口按自身首尾之间缺少的沪深300交易日计。跨境不计算。点击名称查看原始估值日期和来源。</p><div class="scroll"><table><thead><tr><th>指数</th><th>行情开始</th><th>行情截至</th><th>分位有效日</th><th>行情缺口</th></tr></thead><tbody>'+
    Object.entries(a.assets).map(([s,v])=>'<tr><td><button class="link" data-item="'+s+'">'+esc(v.name)+'</button></td><td>'+v.price.start+'</td><td>'+v.price.end+'</td><td>'+v.valuation.n+'</td><td>'+(v.gaps??"—")+'</td></tr>').join("")+'</tbody></table></div>':"<p>回放期间隐藏未来覆盖信息，回到最新查看完整数据检查。</p>");
}
function csv(name,rows){
  const text=rows.map(r=>r.map(v=>'"'+String(v??"").replaceAll('"','""')+'"').join(",")).join("\r\n");
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob(["\uFEFF"+text],{type:"text/csv;charset=utf-8"}));
  a.download=name+"-"+data.date+".csv";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),800);
}
const api="/api/quant-radar/";
async function request(url,post=false){
  const res=await fetch(api+url,post?{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"}:{cache:"no-store"});
  const v=await res.json();
  if(!res.ok)throw new Error(v.error||"数据加载失败");
  return v;
}
function notify(note=""){
  const warnings=[note];
  if(data){
    if(data.latest<data.cutoff)warnings.push("行情截至 "+data.latest+"，检查收盘同步或休市安排");
    if(data.date<data.latest)warnings.push("历史回放 "+data.date+"，点“最新”返回");
    const missing=data.items.filter(a=>!a.aligned).length;
    if(missing)warnings.push(missing+" 只行情日期未对齐，暂不入选。广度和排名按当日可用样本计算");
    warnings.push(...data.errors);
  }
  $("notice").textContent=warnings.filter(Boolean).join(" · ");
}
function select(t){
  if(!data||busy)return;
  tab=t;
  document.querySelectorAll("[data-tab]").forEach(el=>{
    el.setAttribute("aria-pressed",el.dataset.tab===t);
    $(el.dataset.tab).hidden=el.dataset.tab!==t;
  });
}
async function load(day="",sync=false){
  if(busy)return;
  busy=true;
  const controls=["day","prev","next","sync","latest"];
  controls.forEach(k=>$(k).disabled=true);
  $("notice").textContent=sync?"正在同步已收盘的指数、估值、情绪和成交额…":"正在对齐行情及估值日期…";
  let note="";
  try{
    if(sync){
      const report=await request("view/sync",true);
      note=report.busy?"已有补采任务在运行，完成后将自动刷新":report.errors.length?"部分未更新 "+report.errors.join("，"):"同步检查完成";
    }
    data=await request("view"+(day?"?date="+encodeURIComponent(day):""));
    $("asof").textContent=data.date+(data.date===data.latest?" · 收盘观察":" · 历史回放")+"　"+data.items.length+" 个标的";
    $("day").min=data.dates[0];$("day").max=data.latest;$("day").value=data.date;
    daily();quality();syncStatus();notify(note);$("app").hidden=false;
  }catch(e){notify(e.message);if(data)$("day").value=data.date;}
  finally{
    busy=false;controls.forEach(k=>$(k).disabled=false);
    $("prev").disabled=!data||data.date===data.dates[0];$("next").disabled=!data||data.date===data.latest;
  }
}
$("prev").onclick=()=>load(data.dates[data.dates.indexOf(data.date)-1]);
$("next").onclick=()=>load(data.dates[data.dates.indexOf(data.date)+1]);
$("latest").onclick=()=>load();
$("sync").onclick=()=>load("",true);
$("day").onchange=()=>load($("day").value);
$("close").onclick=()=>$("drawer").close();
$("search").oninput=$("kind").onchange=$("filter").onchange=$("sort").onchange=matrix;
$("export").onclick=()=>csv("指数位置",[["指数","代码","阶段","阶段持续日","行情日","估值日","估值分位","250日位置","250日回撤","60日相对","观察"],...shown.map(a=>[a.name,a.code,a.stage?.name,a.stage?.days,a.date,a.val_date,a.now.val,a.now.location,a.now.dd,a.now.rs60,a.labels.map(k=>label[k]).join("/")])]);
document.addEventListener("click",ev=>{
  const b=ev.target.closest("button");
  if(!b||!data||busy)return;
  const d=b.dataset;
  if(d.tab)select(d.tab);
  if(d.card){active=d.card;cards();}
  if(d.item)detail(pick(d.item));
  if(d.star){
    if(stars.has(d.star))stars.delete(d.star);else stars.add(d.star);
    try{localStorage.setItem("radar-stars",JSON.stringify([...stars]));}catch{}
    matrix();
  }
  if(d.day){select("daily");load(d.day);window.scrollTo(0,0);}
});
setInterval(async()=>{
  if(!data?.sync||document.hidden||busy||$("drawer").open||!["daily","quality"].includes(tab))return;
  const current=data;
  try{
    const status=await request("view/status");
    if(current===data&&(status.checked!==data.sync.checked||status.target!==data.sync.target))await load();
  }catch{ /* Keep the last good observation during a service restart. */ }
},60000);
load();
})();
