(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const pct = (n, digits=1) => n == null ? "—" : (100*n).toFixed(digits)+"%";
  const ret = n => '<span class="'+(n>0?"up":n<0?"down":"")+'">'+pct(n,2)+'</span>';
  const sum = obj => Object.values(obj).reduce((a,b)=>a+b,0);
  const symbol = key => key.slice(-1).toUpperCase();
  const keys = ["model_a","model_b","model_c","model_d"];
  const chartLabels = ["低频组合","沪深300","五成沪深300"];
  const palette = ["#00786d","#3d68b7","#988273"];
  let data, byId, stars = new Set(), syncNote = "";
  try { stars = new Set(JSON.parse(localStorage.getItem("radar-stars") || "[]")); } catch {}
  const name = slug => esc(byId.get(slug)?.name || slug);
  const weights = map => Object.entries(map).map(([s,w])=>name(s)+" "+pct(w,2)).join(" · ") || "无";
  const link = a => '<button class="link" data-slug="'+esc(a.slug)+'">'+name(a.slug)+'</button>';
  const changed = a => a.previous && a.previous !== a.reason;
  const peak = a => Math.max(...keys.map(k => a.grades[k].score || 0));

  function overview() {
    const e = data.env, items = data.items;
    $("asof").textContent = "行情截至 "+e.date+"  ·  "+items.length+" 只指数  ·  评级使用 "+(Number(e.date.slice(0,4))-1)+" 年及以前的完整年份";
    const warn = [];
    if (data.stale) warn.push("行情早于 "+data.cutoff+"，请检查休市安排或同步数据。以下仅为历史快照。");
    if (e.fg == null) warn.push("情绪数据缺失或已过期，仓位上限收紧至40%。");
    if (data.errors.length) warn.push("未能加载 "+data.errors.join("，"));
    if (syncNote) warn.push(syncNote);
    $("warnings").textContent = warn.join("  ");
    const kpis = [
      ["市场仓位上限",pct(e.cap),"模拟候选合计 "+pct(sum(data.targets))],
      ["沪深300 · PE分位",pct(e.val),"基础上限 "+pct(e.base,0)],
      ["恐惧贪婪 · 滞后一期",e.fg?.toFixed(1) ?? "—",(e.fg_date || "缺失")+" · "+(e.mood_cap===1?"未限仓":"上限 "+pct(e.mood_cap,0))],
      ["大盘趋势确认",e.trend+" / 3","仓位乘数 × "+e.multiplier],
      ["行业趋势达标",items.filter(a=>a.current&&a.kind==="行业"&&a.trend>=2).length+" / "+items.filter(a=>a.current&&a.kind==="行业").length,"达标须满足至少两项"]
    ];
    $("overview").innerHTML=kpis.map(([k,v,s])=>'<div class="kpi">'+k+'<strong>'+v+'</strong><div class="sub">'+s+'</div></div>').join("");
    const picks = items.filter(a=>a.weight).sort((a,b)=>a.rank-b.rank);
    $("count").textContent = picks.length+" / 4 席 · 假设今天为月末";
    $("picks").innerHTML = picks.map(a=>
      '<article><div class="bar"><b>'+link(a)+'</b><span class="badge focus">'+(changed(a)?"新入围":a.kind+" #"+a.rank)+'</span></div>'+
      '<p>60日 '+ret(a.r60)+'　120日 '+ret(a.r120)+'　趋势 '+a.trend+'/3</p>'+
      '<div class="bar"><span>模型支持 '+pct(a.support)+'</span><span>候选 '+pct(a.weight,2)+'</span></div>'+
      '<div class="meter"><i style="width:'+pct(a.support)+'"></i></div><div class="sub">'+a.trusted.map(k=>symbol(k)+"模型 · "+a.grades[k].level+"级").join("　")+'</div></article>'
    ).join("") || '<article>本期没有同时满足证据、模型仓位、趋势和轮动门槛的指数。空缺席位保留现金。</article>';
    const lost = items.filter(a=>changed(a)&&a.previous==="重点观察");
    const review = data.simulation.curve.at(-1)[0]===data.env.date ? Object.keys(data.simulation.holdings).map(s=>byId.get(s)).filter(a=>a&&!a.weight) : [];
    $("change").innerHTML = "相较 "+data.previous_date+"，"+items.filter(changed).length+" 只状态变化。退出重点观察　"+
      (lost.map(a=>link(a)+"（"+esc(a.reason)+"）").join("、")||"无")+"。每日候选不触发即时调仓。"+
      (review.length?"<br><b>模拟持仓中已不满足条件</b>　"+review.map(a=>link(a)+"（"+esc(a.reason)+"）").join("、"):"");
  }

  const pp=v=>v==null?"—":(v>1e-9?"+":"")+(Math.abs(v)<1e-9?0:v*100).toFixed(2);
  const delta=v=>'<span class="'+(v>1e-9?'up':v< -1e-9?'down':'')+'">'+pp(v)+'</span>';
  const pairData=()=>data.simulation.recovery?.pairs;
  const badge=(level,score)=>'<span class="grade '+level+'">'+level+(score!=null?" "+score:"")+'</span>';
  const stable=a=>a.trusted&&a.both&&a.walk.both;
  let shown=[];
  function pairs() {
    const p=pairData(), s=data.simulation;
    $("matrix-mode").disabled=!p;
    if(!p){
      $("matrix-mode").value="original";
      $("pair-period").textContent="当前服务尚未加载 E 配对回测，请重启服务后刷新。";
      return;
    }
    const domestic=p.rows.filter(a=>!a.cross);
    const cnt=fn=>domestic.filter(fn).length;
    $("pair-period").textContent=s.curve[0][0]+" 至 "+s.curve.at(-1)[0]+" · 单边 "+s.bps+" bp · 境内 "+domestic.length+" 组中 "+cnt(a=>a.both)+" 组双改善。逐年双评级启用后，"+cnt(a=>a.walk.days>0)+" 组实际干预，"+cnt(a=>a.walk.both)+" 组双改善。";
    $("pair-kpis").innerHTML=keys.map(k=>{
      const items=domestic.filter(a=>a.key===k), n=fn=>items.filter(fn).length;
      return '<button type="button" data-pair-model="'+k+'"><b>E + '+symbol(k)+'</b>　'+esc(data.models[k])+
        '<strong>'+n(a=>a.both)+' / '+items.length+' <small>固定加 E 双改善</small></strong>'+
        '<small>收益提高 '+n(a=>a.gain>1e-9)+'　回撤缩小 '+n(a=>a.safer>1e-9)+'<br>'+
        '仅减仓双改善 '+n(a=>a.tests.risk.both)+'　仅增仓双改善 '+n(a=>a.tests.boost.both)+'<br>'+
        '双评级达标且双改善 '+n(a=>a.both&&a.trusted)+'<br>逐年启用后双改善 '+n(a=>a.walk.both)+' / 实际干预 '+n(a=>a.walk.days>0)+'</small></button>';
    }).join("");
    const stage={"-1":"压力观察",0:"暂不干预",1:"快速预警通过复核",2:"原版确认"}[p.profile];
    const checks=Object.entries({fast:"灵敏",balanced:"平衡",strict:"严格"}).map(([k,label])=>{
      const x=p.quality[k];
      return label+" "+x.count+" 次，"+x.up+"/"+x.n+" 次上涨，中位数 "+pct(x.median,2);
    });
    $("pair-stability").textContent="区间末平衡档为「"+stage+"」，实际调整还需通过指数条件。快速预警复核通过后，沪深300次日开盘至第10日收盘表现（仅计完整窗口）　"+checks.join("　｜　")+"。该统计不参与评分。";
    filterPairs();
  }
  function filterPairs(){
    const p=pairData(), k=$("pair-model").value, filter=$("pair-filter").value;
    if(!p)return;
    const q=$("pair-search").value.trim().toLowerCase();
    const choices={both:a=>a.both,trusted:a=>a.both&&a.trusted,stable,walk:a=>a.walk.both,
      risk:a=>a.safer>1e-9&&!a.both,gain:a=>a.gain>1e-9&&!a.both,
      none:a=>a.gain<=1e-9&&a.safer<=1e-9,all:()=>true,cross:()=>true};
    const sorters=[(a,b)=>Number(stable(b))-Number(stable(a))||Number(b.trusted)-Number(a.trusted)||
      ("ABCD—".indexOf(a.rating.level)-"ABCD—".indexOf(b.rating.level))||(b.rating.score??0)-(a.rating.score??0)||b.gain-a.gain,
      (a,b)=>b.gain-a.gain,(a,b)=>b.safer-a.safer,(a,b)=>b.walk.gain-a.walk.gain];
    shown=p.rows.filter(a=>{
      const item=byId.get(a.slug);
      return a.cross===(filter==="cross")&&(!k||k===a.key)&&choices[filter](a)&&
        (item.name+item.code+item.slug).toLowerCase().includes(q);
    }).sort(sorters[$("pair-sort").selectedIndex]);
    document.querySelectorAll("[data-pair-model]").forEach(el=>el.setAttribute("aria-pressed",el.dataset.pairModel===k));
    $("pair-hint").textContent=shown.length+" 组 · 差值单位为百分点，正数为改善。评级取 "+p.rating_year+" 年初，逐年启用只使用当年已知评级。双改善可能仍亏损。";
    $("pair-rows").innerHTML=shown.map(a=>'<tr><td><button class="link" data-pair="'+esc(a.slug)+'" data-key="'+a.key+'">'+name(a.slug)+' · '+symbol(a.key)+'</button></td>'+
      '<td>'+badge(a.original)+'</td><td>'+badge(a.rating.level,a.rating.score)+'</td><td>'+ret(a.base.total)+'</td><td>'+ret(a.combo.total)+'</td><td>'+delta(a.gain)+
      '</td><td>'+ret(a.base.dd)+'</td><td>'+ret(a.combo.dd)+'</td><td>'+delta(a.safer)+'</td><td>'+(a.walk.days?delta(a.walk.gain):"未干预")+
      '</td><td>'+(a.walk.days?delta(a.walk.safer):"—")+'</td></tr>').join("") || '<tr><td colspan="11">没有符合条件的配对，可查看全部境内</td></tr>';
  }
  function pairDetail(a){
    if(!a)return "";
    const g=a.rating, p=pairData();
    const profile={fast:"灵敏档",strict:"严格档",risk:"只做压力减仓",boost:"只做修复增仓",delay:"E 延迟一日",double:"双倍成本"};
    const tests=[["平衡档",a],...Object.entries(profile).map(([k,n])=>[n,a.tests[k]]),["剔除最佳段",a.best]].filter(v=>v[1]);
    const scenarios=tests.map(([n,t])=>'<tr><td>'+n+'</td><td>'+delta(t.gain)+'</td><td>'+delta(t.safer)+'</td><td>'+(t.both?"双改善":"—")+'</td></tr>').join("");
    const annual=a.annual.map(y=>'<tr><td>'+y.year+(y.full?"":" *")+'</td><td>'+y.original+" / "+y.level+'</td><td>'+ret(y.base)+'</td><td>'+ret(y.combo)+'</td><td>'+
      delta(y.combo-y.base)+'</td><td>'+y.changed+'</td><td>'+(y.trusted?"启用":"原模型")+'</td><td>'+ret(y.walk)+'</td></tr>').join("");
    const stats=[["原模型",a.base],["固定加 E",a.combo],["逐年双评级启用",a.walk]].map(([n,x])=>'<tr><td>'+n+'</td>'+
      '<td>'+ret(x.total)+'</td><td>'+ret(x.cagr)+'</td><td>'+ret(x.dd)+'</td><td>'+pct(x.exposure)+'</td><td>'+pct(x.turnover)+'</td><td>'+x.trade_days+'</td></tr>').join("");
    return '<div class="pair-detail"><h3>E + '+symbol(a.key)+'　原模型 '+badge(a.original)+'　E 增益 '+badge(g.level,g.score)+'</h3>'+
      '<p>'+a.from_date+" 至 "+a.to_date+" · "+a.episodes+" 段干预，"+a.days+" 天仓位偏离原模型。逐年启用实际影响 "+a.walk.days+" 天。"+esc(g.reason)+"。</p>"+
      '<p>'+p.rating_year+' 年初证据 · '+g.wins+' / '+g.n+' 个有效年收益胜出'+(g.parts&&!a.cross?'，评分明细　样本 '+g.parts[0]+' · 跨年 '+g.parts[1]+' · 收益与回撤 '+g.parts[2]+' · 压力 '+g.parts[3]+' · 去最佳 '+g.parts[4]+' · 仓位对照 '+g.parts[5]:"")+'</p>'+
      '<div class="scroll"><table><thead><tr><th>方案</th><th>累计</th><th>年化</th><th>最大回撤</th><th>均仓</th><th>双边换手</th><th>调仓天数</th></tr></thead><tbody>'+stats+'</tbody></table></div>'+
      '<h3>本区间的增量 · 百分点</h3><div class="scroll"><table><thead><tr><th>情景</th><th>收益差</th><th>回撤改善</th><th>结果</th></tr></thead><tbody>'+scenarios+'</tbody></table></div>'+
      '<p>相对仓位缩放对照 '+delta(a.matched)+' 个百分点。'+(a.best?"最大贡献段 "+a.best.start+" 至 "+a.best.end+"。":"无正贡献段可剔除。")+'</p>'+
      '<div class="scroll"><table><thead><tr><th>年份</th><th>年初原 / E</th><th>原收益</th><th>固定加 E</th><th>差值</th><th>干预天数</th><th>逐年策略</th><th>逐年策略收益</th></tr></thead><tbody>'+annual+
      '</tbody></table></div><p>* 非完整年。这里的年度干预天数按固定加 E 统计。逐年策略在年初两项均达 A/B 才启用。评级采用评级年之前的数据，与所选回放区间不同。</p></div>';
  }
  function showPair(slug,key){
    const a=pairData().rows.find(x=>x.slug===slug&&x.key===key);
    $("title").textContent=byId.get(slug).name+" · E 辅助效果";
    $("detail").innerHTML=pairDetail(a)+'<button class="link" data-slug="'+esc(slug)+'" data-key="'+key+'">查看当前原模型证据 →</button>';
    if(!$("drawer").open)$("drawer").showModal();
    $("drawer").scrollTop=0;
  }
  function downloadPairs(){
    const header=["指数","代码","模型","开始","结束","原评级","E增益级","E分数","原累计%","加E累计%","收益差百分点","原回撤%","加E回撤%","回撤改善百分点","逐年启用累计%","逐年启用回撤%","逐年干预天数","单边成本bp"];
    const records=shown.map(a=>[byId.get(a.slug).name,byId.get(a.slug).code,symbol(a.key),a.from_date,a.to_date,a.original,a.rating.level,a.rating.score??"",
      ...[a.base.total,a.combo.total,a.gain,a.base.dd,a.combo.dd,a.safer,a.walk.total,a.walk.dd].map(x=>(x*100).toFixed(5)),a.walk.days,data.simulation.bps]);
    const rows=[header,...records].map(r=>r.map(x=>'"'+String(x).replaceAll('"','""')+'"').join(",")).join("\r\n");
    const url=URL.createObjectURL(new Blob(["\uFEFF"+rows],{type:"text/csv;charset=utf-8"}));
    const el=document.createElement("a");el.href=url;el.download="E辅助配对.csv";el.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }

  function matrix() {
    const query = $("search").value.trim().toLowerCase(), f = $("filter").value;
    const filtered = data.items.filter(a=>(a.name+a.code+a.slug).toLowerCase().includes(query) &&
      (f==="全部指数" || a.kind===f || a.reason===f || (f==="状态变化"&&changed(a)) || (f==="我的关注"&&stars.has(a.slug))));
    const priority = a => a.weight ? 4 : a.reason==="候补观察"?3 : a.current&&a.trusted.length?2:a.current?1:0;
    const order = [(a,b)=>priority(b)-priority(a)||b.support-a.support||b.strength-a.strength,
      (a,b)=>b.strength-a.strength,(a,b)=>a.val-b.val,(a,b)=>peak(b)-peak(a)];
    filtered.sort(order[$("order").selectedIndex]);
    const showE=$("matrix-mode").value==="e";
    $("legend").textContent = filtered.length+" 只 · 点击等级查看证据。"+(showE?"仅评级列切换至 "+pairData().rating_year+" 年初的 E 增益评级，其他列仍为当前快照。":"列名 A–D 为模型，单元格为原模型等级与分数。")+"— 表示未评级。↻ 表示状态变化。";
    $("rows").innerHTML = filtered.map(a=>{
      const id = esc(a.slug), fav = stars.has(a.slug);
      const badges = keys.map(k=>{
        if(showE){
          const pair=pairData().rows.find(x=>x.slug===a.slug&&x.key===k);
          if(!pair)return "<td>—</td>";
          return '<td><button class="grade '+pair.rating.level+'" data-pair="'+id+'" data-key="'+k+'">'+pair.rating.level+' '+(pair.rating.score??"")+'</button></td>';
        }
        const g = a.grades[k];
        return '<td><button class="grade '+g.level+'" data-slug="'+id+'" data-key="'+k+'" title="'+esc(data.models[k])+' · '+g.reason+'">'+g.level+' '+(g.score??"")+'</button></td>';
      }).join("");
      return '<tr><td><button class="star '+(fav?"on":"")+'" data-star="'+id+'" aria-label="关注'+name(a.slug)+'" aria-pressed="'+fav+'">'+(fav?"★":"☆")+'</button>'+link(a)+
        '</td><td title="上期 '+esc(a.previous)+'"><span class="badge '+(a.weight?"focus":"")+'">'+(changed(a)?"↻ ":"")+esc(a.reason)+'</span></td><td>'+
        (a.rank?a.rank+" / "+a.count:esc(a.date))+'</td><td>'+ret(a.r60)+'</td><td>'+ret(a.r120)+'</td><td>'+pct(a.val)+'</td><td>'+
        a.trend+'/3</td><td>'+(a.trusted.length?pct(a.support):"—")+'</td>'+badges+'</tr>';
    }).join("")||'<tr><td colspan="12">没有匹配的指数</td></tr>';
  }

  function showDetail(slug,key) {
    const a=byId.get(slug);
    key ||= a.trusted[0] || keys[0];
    const g=a.grades[key];
    $("title").textContent=a.name+" · "+a.code;
    const modelTabs=keys.map(k=>'<button data-slug="'+esc(slug)+'" data-key="'+k+'" class="grade '+a.grades[k].level+(k===key?" selected":"")+'">'+
      symbol(k)+"模型 · "+a.grades[k].level+"级 · 仓位 "+pct(a.votes[k])+'</button>').join("");
    const rows=g.history.slice().reverse().map(r=>'<tr><td>'+r.year+(r.active<20?" *":"")+'</td><td>'+r.active+
      '</td><td>'+pct(r.exposure)+'</td><td>'+ret(r.net)+'</td><td>'+ret(r.matched)+'</td><td>'+ret(r.excess)+'</td><td>'+ret(r.stress)+'</td><td>'+ret(r.dd)+'</td><td>'+ret(r.ref_dd)+'</td><td>'+ret(r.hold)+'</td></tr>').join("");
    $("detail").innerHTML='<p>行情 '+a.date+" · "+esc(a.source)+" "+(a.val_date||"")+" · "+esc(a.reason)+" · 上期 "+esc(a.previous||"无")+'</p>'+
      '<p>估值分位 '+pct(a.val)+' · 轮动强度 '+ret(a.strength)+' · 趋势 '+a.trend+'/3 · 可信模型均仓 '+(a.trusted.length?pct(a.support):"—")+'</p>'+
      '<div class="actions">'+modelTabs+'</div><h3>'+esc(data.models[key])+"　"+g.level+" 级　"+(g.score==null?"未评分":g.score+" / 100")+'</h3>'+
      '<p>'+g.reason+"。有效 "+g.n+" 年，跑赢同仓 "+g.wins+" 年，超额中位数 "+ret(g.median)+"，双倍成本胜出 "+g.stress+" 年。</p>"+
      '<p>'+["样本 /20","胜出 /30","超额 /20","成本 /15","回撤 /15"].map((s,i)=>s.replace("/",g.parts[i]+"/")).join("　")+'</p>'+
      '<div class="scroll"><table><thead><tr><th>年份</th><th>活跃天</th><th>均仓</th><th>净收益</th><th>同仓</th><th>超额</th><th>双费超额</th><th>回撤</th><th>同仓回撤</th><th>满仓</th></tr></thead><tbody>'+
      (rows||'<tr><td colspan="10">尚无完整年度数据</td></tr>')+'</tbody></table></div>'+
      '<p>* 活跃少于20天，不计入分数。年内回撤从各年起点计算。等级只用于筛选历史证据。模型仓位为模拟已执行值。</p>'+
      '<a href="/quant-backtest/?index='+encodeURIComponent(slug)+'&model='+key+'">对比本指数四套策略与交易明细 →</a>';
    const match=pairData()?.rows.find(x=>x.slug===slug&&x.key===key);
    if(match)$("detail").insertAdjacentHTML("beforeend",'<p><button class="link" data-pair="'+esc(slug)+'" data-key="'+key+'">E 增益评级 '+match.rating.level+' · 查看配对及逐年启用 →</button></p>');
    if (!$("drawer").open) $("drawer").showModal();
    $("drawer").scrollTop=0;
  }

  function chart(points) {
    const values=points.flatMap(row=>row.slice(1));
    const lo=Math.min(1,...values)-.025,hi=Math.max(1,...values)+.025;
    const x=i=>44+580*i/Math.max(1,points.length-1),y=n=>12+176*(hi-n)/(hi-lo);
    let content="";
    for(let j=0;j<5;j++){
      const n=lo+(hi-lo)*j/4;
      content+='<path d="M44 '+y(n)+'h580" stroke="#dee6ee"/><text x="4" y="'+(y(n)+4)+'">'+n.toFixed(2)+'</text>';
    }
    chartLabels.forEach((_,j)=>{
      const path=points.map((p,i)=>(i?"L":"M")+x(i).toFixed(2)+" "+y(p[j+1]).toFixed(2)).join("");
      content+='<path d="'+path+'" fill="none" stroke="'+palette[j]+'" stroke-width="'+(j?1.6:2.5)+'"/>';
    });
    $("chart").innerHTML='<svg viewBox="0 0 640 218" role="img" aria-label="三组日净值走势">'+content+
      '<text x="44" y="211">'+points[0][0]+'</text><text x="624" text-anchor="end" y="211">'+points.at(-1)[0]+'</text><path id="cursor" stroke="#70859a" stroke-dasharray="4 3"/></svg>';
    function read(i){
      const row=points[i];
      $("cursor").setAttribute("d","M"+x(i)+" 10v180");
      $("readout").textContent=row[0]+"　"+chartLabels.map((s,j)=>s+" "+row[j+1].toFixed(3)).join("　");
    }
    read(points.length-1);
    $("chart").onpointermove=ev=>{
      const rect=$("chart").getBoundingClientRect();
      read(Math.min(points.length-1,Math.max(0,Math.round(((ev.clientX-rect.left)*640/rect.width-44)/580*(points.length-1)))));
    };
  }

  const clocks = {month:"月度",quarter:"季度",event:"重大信号"};
  const variants = {base:"原组合",E:"原组 + E",F:"原组 + F",EF:"原组 + E + F"};
  const label = x => clocks[x.clock]+" · "+variants[x.variant];
  let selected = 0;
  function recoveryView(s) {
    if(!s.recovery) return;
    const {live:x,review:r,accounts,cover}=s.recovery;
    const picks=list=>list.map(a=>link(a)+" "+a.models.join("/")+" · "+pct(a.support,0)).join("　")||"无符合条件的指数";
    const active=["快速预警","原版确认"].includes(x.stage);
    const steps=["常态","压力观察","快速预警","原版确认"].map(v=>'<span class="badge '+(x.stage===v?"active":"")+'">'+v+'</span>').join(" → ");
    const boost=x.r1>=.015?"单日涨幅达标":x.thrust?"三日与广度达标":"反弹强度未达标";
    const invalid=[];
    if(!(x.close>x.ma5)) invalid.push("沪深300未站上MA5");
    if(x.rise==null||x.rise<.7) invalid.push("上涨占比未达70%");
    if(!x.thrust) invalid.push(boost);
    if(x.fg==null||x.fg>=80) invalid.push("情绪缺失或过热");
    if(x.breadth20==null) invalid.push("广度样本不足");
    if(x.cooldown>0) invalid.push("预警冷却余 "+x.cooldown+" 日");
    let action="未处于压力窗口，沿用原有观察流程。";
    if(x.stage==="压力观察") action="先核对已有信号。"+(invalid.length?"尚缺条件　"+invalid.join(" · "):"等待下一次收盘判断。");
    if(x.stage==="快速预警") action="复核下列已有信号，距到期 "+x.remaining+" 个交易日。沪深300收盘失效线 "+x.floor.toFixed(2)+"。尚未升级确认。";
    if(x.stage==="原版确认") action="原版条件已满足，复核已有仓位与组合上限；不重复计算预警。";
    $("e-live").innerHTML='<div class="bar"><h3>E · 提前预警</h3><div class="step">'+steps+'</div></div>'+
      '<p><b>'+data.env.date+'　'+esc(x.change||x.stage)+'</b>　'+action+'</p>'+
      '<p>当日压力 '+x.pressure+'/3　上涨指数 '+pct(x.rise)+'　MA20 广度 '+pct(x.breadth20)+'　沪深300 单日 '+ret(x.r1)+' / 3日 '+ret(x.r3)+'</p>'+
      '<div class="actions"><b>'+(active?"今日符合辅助条件":"预备名单 · 未触发")+'</b><span>'+picks(x.picks)+'</span></div>'+
      '<small>字母为原有模型，百分比为可信模型平均模拟仓位。预警不改变下方原组合的仓位。</small>';
    $("e-title").textContent="E 提前量与用途对比 · "+r.n+" 次预警，"+r.paired+" 次升级，"+r.stopped+" 次跌破失效线";
    $("e-summary").innerHTML=s.curve[0][0]+" 至 "+s.curve.at(-1)[0]+" · 单边 "+s.bps+" bp。原版确认 "+r.confirmed+" 次，预警在有效期内提前捕捉 "+r.paired+" 次，提前中位数 "+(r.median==null?"—":r.median+" 个交易日")+
      "。已结束且有次日开盘的预警 "+r.complete+" 次，沪深300上涨 "+r.positive+" 次，平均 "+ret(r.mean)+"。<br>同期 "+cover.length+" 段60日涨幅≥10%的去重行情中，前20个开盘日覆盖从 "+cover.filter(a=>a.caught).length+" 段增至 "+cover.filter(a=>a.caught||a.fast).length+" 段。覆盖不等于捕获整段收益。";
    $("e-accounts").innerHTML=accounts.filter(a=>a.title==="提前版").map(a=>{
      const get=t=>accounts.find(z=>z.mode===a.mode&&z.title===t);
      return '<tr><td>'+esc(a.name)+(a.gaps?" · 缺价 "+a.gaps+" 日":"")+'</td><td>'+ret(get("原版").total)+'</td><td>'+ret(a.total)+'</td><td>'+ret(a.dd)+'</td><td>'+pct(a.exposure,2)+'</td><td>'+a.trades+'</td><td>'+ret(get("延迟一日").total)+'</td><td>'+ret(a.without)+'<small>'+esc(a.removed)+'</small></td><td>'+ret(get("上涨占比65%").total)+' / '+ret(get("上涨占比75%").total)+'</td></tr>';
    }).join("");
    $("e-alerts").innerHTML=r.rows.slice().reverse().map(a=>'<tr><td>'+a.day+'</td><td>'+a.entry+'</td><td>'+esc(a.outcome)+'</td><td>'+(a.until||"—")+'</td><td>'+(a.lead||"—")+'</td><td>'+ret(a.move)+'</td><td>'+ret(a.low)+'</td><td>'+ret(a.future10)+'</td><td>'+picks(a.picks)+'</td></tr>').join("")||'<tr><td colspan="9">无快速预警</td></tr>';
  }

  function opportunity() {
    recoveryView(data.simulation);
    const s=data.simulation, m=s.current, r=s[$("which-event").value], isE=r===s.review;
    const status=m.phase==="等待确认"?"出现过压力，等待修复":m.phase==="修复中"?"已确认修复":"未进入修复窗口";
    const waiting=[];
    if(!m.above) waiting.push("未站上 MA20");
    if(m.breadth==null||m.breadth<.5) waiting.push("广度未达50%");
    if(m.recovery==null||m.recovery<.20) waiting.push("广度回升未达20个百分点");
    if(m.fg==null||m.fg<=20||m.fg>=80) waiting.push("情绪未回到中间区间");
    const cards=[
      ["E · 原版确认",status,"沪深300距高点 "+pct(m.dd)+" · "+(m.age==null?"近40日无有效压力窗口":"距压力信号 "+m.age+" 个交易日")],
      ["广度确认",pct(m.breadth)+" 站上 MA60","覆盖 "+m.count+" 只 · 较20日低点回升 "+(m.recovery==null?"—":(m.recovery*100).toFixed(1)+" 个百分点")],
      ["F · 行业扩散",Object.keys(m.leaders).length?Object.keys(m.leaders).map(name).join("、"):"暂无入围行业",
       m.rotation?"强度超过大盘，波动率倒数分配":"要求广度≥55%、趋势≥2项、情绪在20与80之间"]
    ];
    $("phases").innerHTML='<div class="phase-grid">'+cards.map(([k,v,t])=>'<div><small>'+k+'</small><h3>'+v+'</h3><small>'+t+'</small></div>').join("")+
      '</div><p><b>当日重大信号　'+esc(m.trigger||"未触发")+'</b>　假设立即重算，E / F 可用增量为 '+pct(m.added.E||0)+' / '+pct(m.added.F||0)+'。<a href="#rules">查看完整条件</a></p>'+
      (m.phase==="等待确认"?'<p>尚待确认　'+(waiting.join(" · ")||"两次修复间隔不足60日")+'</p>':"");
    $("event-summary").textContent=(isE?"恐慌修复":"行业扩散环境")+"复盘 · "+s.curve[0][0]+" 至 "+s.curve.at(-1)[0]+" · 60日完整样本 "+r.n+" 次，正收益 "+r.wins+" 次";
    $("event-compare").innerHTML="条件成立后次日开盘持有沪深300，60日平均 "+ret(r.mean)+"，中位 "+ret(r.median)+"。同期所有起点的60日平均 "+ret(r.all_mean)+"。信号起点间隔至少60日。这里仅研究市场条件与大盘价格，未扣费，不等于组合收益。基准窗口重叠，样本少，不能推算未来胜率。";
    $("event-compare").innerHTML+="<br>以第60日收盘较入场开盘上涨至少10%为研究标准，触发后达到这一涨幅 "+r.large+" 次。同期按首个达标起点向后跳过60个交易日去重，共 "+r.rallies.length+" 段，前20个开盘日内出现该状态 "+r.rallies.filter(x=>x.caught).length+" 段。该指标仅用于事后检查漏报，不代表实际买入。<br>"+
      r.rallies.map(x=>x.day+" "+ret(x.gain)+(x.caught?" 已覆盖":" 未覆盖")).join("　");
    $("episodes").innerHTML=r.events.map(x=>'<tr><td>'+x.signal+'</td><td>'+x.entry+'</td>'+["20","60","120","low"].map(k=>'<td>'+ret(x[k])+'</td>').join("")+'</tr>').join("")||'<tr><td colspan="6">无信号记录</td></tr>';
  }

  function portfolio() {
    const s=data.simulation, runs=s.experiments, x=runs[selected], last=x.journal.at(-1);
    const ref=runs.find(y=>y.clock===x.clock&&y.variant==="base");
    const years=Object.keys(x.annual);
    $("runs").innerHTML=runs.map((run,i)=>'<tr class="'+(i===selected?"chosen":"")+'"><td><button class="link" data-run="'+i+'" aria-pressed="'+(i===selected)+'">'+label(run)+'</button></td>'+
      [run.stats.total,run.stats.cagr,run.stats.dd].map(v=>'<td>'+ret(v)+'</td>').join("")+
      '<td>'+pct(run.exposure)+'</td><td>'+ret(run.matched)+'</td><td>'+ret(run.stress)+'</td><td>'+run.trades+'</td><td>'+pct(run.turnover,0)+'</td><td>'+
      (run.variant==="base"?"—":run.improvements+" / "+years.length)+'</td></tr>').join("");
    const pp=n=>(n>0?"+":"")+(n*100).toFixed(2)+" 个百分点";
    const vs=x.variant==="base"?runs[0]:ref;
    $("attribution").textContent=selected===0?"月度原组合为对照组。E 捕捉恐慌后的修复，F 捕捉强势行业扩散。":"相比"+label(vs)+"，累计收益差 "+pp(x.stats.total-vs.stats.total)+"，最大回撤幅度变化 "+pp(Math.abs(x.stats.dd)-Math.abs(vs.stats.dd))+"，平均仓位变化 "+pp(x.exposure-vs.exposure)+"。";
    $("selected").textContent=label(x);
    $("period").textContent=s.curve[0][0]+" 至 "+s.curve.at(-1)[0]+" · 单边 "+s.bps+" bp · 调仓 "+x.trades+" 次 · 累计双边换手 "+pct(x.turnover)+" · 费用占初始本金 "+pct(x.fees,2)+" · 缺价 "+x.gaps+" 个指数交易日";
    $("portfolio").innerHTML='<b>期末模拟持仓</b>　'+weights(x.holdings)+"　现金 "+pct(1-sum(x.holdings))+
      '<div class="sub">最近重算 '+last.day+"　依据 "+last.signal+" 收盘　目标 "+weights(last.target)+'</div>';
    $("stats").innerHTML=[x.stats,...s.stats.slice(1)].map((v,i)=>'<tr><td style="color:'+palette[i]+'">● '+chartLabels[i]+'</td><td>'+ret(v.total)+'</td><td>'+ret(v.cagr)+'</td><td>'+ret(v.dd)+'</td></tr>').join("");
    $("journal").innerHTML=x.journal.slice().reverse().map(j=>'<tr><td>'+j.signal+'</td><td>'+j.day+'</td><td>'+esc(j.reason)+'</td><td>'+pct(j.cap)+'</td><td>'+pct(j.added.E||0)+' / '+pct(j.added.F||0)+'</td><td>'+weights(j.target)+
      '</td><td>'+weights(j.changes)+(j.skipped.length?" 缺价跳过 "+j.skipped.map(name).join("、"):"")+'</td></tr>').join("");
    $("annums").innerHTML='<thead><tr><th>方案</th>'+years.map(y=>'<th>'+y+'</th>').join("")+'</tr></thead><tbody>'+runs.map(run=>'<tr class="'+(run===x?"chosen":"")+'"><td>'+label(run)+'</td>'+years.map(y=>'<td>'+ret(run.annual[y])+'</td>').join("")+'</tr>').join("")+'</tbody>';
    const tests=s.sensitivity.filter(t=>t.variant===x.variant);
    const normal=runs.find(run=>run.variant===x.variant&&run.clock==="event");
    $("robust").innerHTML=[{label:"默认间隔20日",...normal.stats},...tests].map(t=>'<tr><td>'+t.label+'</td><td>'+ret(t.total)+'</td><td>'+ret(t.cagr)+'</td><td>'+ret(t.dd)+'</td></tr>').join("");
    $("robust-title").textContent="重大信号压力测试 · "+variants[x.variant];
    chart(s.curve.map((row,i)=>[row[0],x.navs[i],row[2],row[3]]));
  }
  $("runs").onclick=ev=>{
    const row=ev.target.closest("tr");
    if(row){selected=Number(row.querySelector("button").dataset.run);portfolio();}
  };

  async function request(url,opts) {
    const r=await fetch(url,opts);
    if (!r.headers.get("content-type")?.includes("application/json")) throw Error("服务未返回数据，检查服务版本及连接");
    const obj=await r.json();
    if (!r.ok) throw Error(obj.error||"请求失败");
    return obj;
  }
  async function load(sync=false) {
    $("sync").disabled=$("run").querySelector("button").disabled=true;
    $("status").textContent=sync?"正在联网同步已收盘行情和情绪，请稍候…":"正在计算证据与月度组合，首次加载约需十几秒…";
    try {
      if (sync) {
        const report=await request("/api/quant-radar/sync",{method:"POST",headers:{"Content-Type":"application/json"}});
        syncNote="同步有新增的指数或情绪源 "+report.updated+" 项。"+(report.errors.length?"部分未更新 "+report.errors.join("，"):"");
      }
      data=await request("/api/quant-radar?"+new URLSearchParams({start:$("start").value,end:$("end").value,bps:$("bps").value}));
      byId=new Map(data.items.map(a=>[a.slug,a]));
      $("app").hidden=false;
      overview(); opportunity(); pairs(); matrix(); portfolio();
      $("status").textContent="";
    } catch(e) {
      $("status").textContent="操作失败，"+e.message+(data?"。仍显示上次结果。":"");
      $("warnings").textContent=syncNote;
      window.scrollTo(0,0);
    } finally {
      $("sync").disabled=$("run").querySelector("button").disabled=false;
    }
  }
  $("which-event").onchange=opportunity;
  $("sync").onclick=()=>load(true);
  $("run").onsubmit=e=>{e.preventDefault();load();};
  $("matrix-mode").onchange=$("filter").onchange=$("order").onchange=$("search").oninput=matrix;
  $("pair-filter").onchange=$("pair-model").onchange=$("pair-sort").onchange=$("pair-search").oninput=filterPairs;
  $("pair-download").onclick=downloadPairs;
  $("pair-kpis").onclick=ev=>{
    const b=ev.target.closest("[data-pair-model]");
    if(b){$("pair-model").value=b.getAttribute("aria-pressed")==="true"?"":b.dataset.pairModel;filterPairs();}
  };
  $("pair-rows").onclick=ev=>{
    const row=ev.target.closest("tr");
    if(row&&!ev.target.closest("button"))row.querySelector("button")?.click();
  };
  $("close").onclick=()=>$("drawer").close();
  document.addEventListener("click",e=>{
    const btn=e.target.closest("button");
    if (!btn) return;
    if (btn.dataset.pair) showPair(btn.dataset.pair,btn.dataset.key);
    if (btn.dataset.slug) showDetail(btn.dataset.slug,btn.dataset.key);
    if (btn.dataset.star) {
      const s=btn.dataset.star;
      if (stars.has(s)) stars.delete(s); else stars.add(s);
      try { localStorage.setItem("radar-stars",JSON.stringify([...stars])); } catch { $("status").textContent="当前浏览器只支持临时关注"; }
      matrix();
    }
  });
  load();
})();
