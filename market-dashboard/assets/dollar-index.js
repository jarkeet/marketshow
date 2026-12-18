(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const canvas = $("chart"), ctx = canvas.getContext("2d"), tip = $("tip");
  const names = {dxy:"美元指数", sp:"标普500", hsi:"恒生指数"};
  const colors = {dxy:"#1a5fbb", sp:"#c06819", hsi:"#087e74"};
  const toggles = Array.from(document.querySelectorAll(".legend input"));
  const ranges = Array.from($("ranges").querySelectorAll("button"));
  const fmt = x => x.toLocaleString("zh-CN", {minimumFractionDigits:2, maximumFractionDigits:2});
  const pct = x => (x>0?"+":"") + fmt(x) + "%";
  const change = (x, base) => (x / base - 1) * 100;
  const clamp = (x,min,max) => Math.max(min,Math.min(max,x));
  const dayAt = timestamp => new Date(timestamp).toISOString().slice(0,10);
  const localTime = ts => new Date(ts * 1000 + 8*3600000).toISOString().slice(0,16).replace("T"," ");
  let payload, rows=[], keys=["dxy"], start=0, end=0, months=12, cursor=-1, drag;
  let width, height, left, right;
  const top=28;
  function signed(id,value){
    $(id).textContent=pct(value);
    $(id).className=value>0?"up":value<0?"down":"";
  }

  function setRange(value) {
    months=value;
    if(rows.length<2)return;
    end=rows.length-1;
    const last=rows[end].day;
    const date=new Date(last+"T00:00:00Z");
    if(value===0){
      date.setUTCMonth(0,1);
    }else{
      const d=date.getUTCDate();
      date.setUTCMonth(date.getUTCMonth()-value,1);
      const monthEnd=new Date(Date.UTC(date.getUTCFullYear(),date.getUTCMonth()+1,0));
      date.setUTCDate(Math.min(d,monthEnd.getUTCDate()));
    }
    const cutoff=dayAt(date);
    // 今年以来的涨跌以去年最后一个可比交易日为基准。
    start=clamp(value===0?rows.findLastIndex(r=>r.day<cutoff):rows.findIndex(r=>r.day>=cutoff),0,end-1);
    render();
  }

  function rebuild(){
    if(!payload)return;
    const series=payload.series;
    const previous=rows[start]?.day, until=rows[end]?.day;
    const atEnd=end===rows.length-1;
    keys=["dxy",...toggles.filter(t=>t.checked).map(t=>t.value)];
    const partners=keys.slice(1).map(k=>new Map(series[k]?.rows||[]));
    rows=[];
    for(const [day,dxy] of series.dxy?.rows||[]){
      if(partners.length && (day>=payload.nyDay || partners.some(map=>!map.has(day))))continue;
      rows.push({day,values:[dxy,...partners.map(map=>map.get(day))]});
    }
    $("empty").hidden=rows.length>=2;
    if(rows.length<2){
      $("empty").textContent=payload.refreshing?"正在读取日线…":"暂无足够的共同交易日数据，请稍后再试";
      for(const id of ["max","min","return","period","maxDay","minDay"])$(id).textContent="—";
      $("analysis").hidden=true;
      tip.hidden=true;
      ctx.clearRect(0,0,width,height);
      return;
    }
    if(months!==null||!previous)return setRange(months??12);
    end=atEnd?rows.length-1:Math.max(1,rows.findLastIndex(r=>r.day<=until));
    start=clamp(rows.findIndex(r=>r.day>=previous),0,end-1);
    render();
  }

  function render(){
    cursor=-1;
    tip.hidden=true;
    if(rows.length<2)return;
    const first=rows[start],last=rows[end];
    let high=start,low=start;
    for(let i=start+1;i<=end;i++){
      if(rows[i].values[0]>=rows[high].values[0])high=i;
      if(rows[i].values[0]<rows[low].values[0])low=i;
    }
    $("period").textContent=first.day+" 至 "+last.day;
    signed("return",change(last.values[0],first.values[0]));
    for(const [id,i] of [["max",high],["min",low]]){
      $(id).textContent=fmt(rows[i].values[0]);
      $(id+"Day").textContent=rows[i].day;
    }
    ranges.forEach(btn=>btn.setAttribute("aria-pressed",months===Number(btn.dataset.months)));
    const compare=keys.length>1;
    $("scale").textContent=compare?"区间首日归零 · 仅取纽约当日之前的共同交易日 · 各市场收盘时刻不同":"纵轴为美元指数点位 · 勾选股指可对比区间涨跌幅";
    $("analysis").hidden=!compare;
    $("analysis").textContent=compare?
      "区间表现　"+keys.map((k,i)=>names[k]+" "+pct(change(last.values[i],first.values[i]))).join("　·　")+"。股指按本币价格计算，不含股息。":"";
    draw();
  }

  function draw(){
    if(rows.length<2 || !width)return;
    const compare=keys.length>1, base=rows[start].values;
    const bottom=height-34, span=end-start;
    const x=i=>left+(i-start)*(right-left)/span;
    const val=(i,k)=>compare?change(rows[i].values[k],base[k]):rows[i].values[k];
    let min=Infinity,max=-Infinity,hi=start,lo=start;
    for(let i=start;i<=end;i++){
      if(val(i,0)>=val(hi,0))hi=i;
      if(val(i,0)<val(lo,0))lo=i;
      for(let k=0;k<keys.length;k++){
        const v=val(i,k);
        min=Math.min(min,v);max=Math.max(max,v);
      }
    }
    const pad=Math.max(.02,(max-min)*.1);
    min-=pad;max+=pad;
    const y=v=>bottom-(bottom-top)*(v-min)/(max-min);
    ctx.clearRect(0,0,width,height);
    ctx.font='12px system-ui,"Microsoft YaHei"';
    ctx.textBaseline="middle";
    const line=(x1,y1,x2,y2,color,dash=[])=>{
      ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=1;ctx.setLineDash(dash);
      ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();ctx.setLineDash([]);
    };
    const dot=(cx,cy,color)=>{
      ctx.beginPath();ctx.fillStyle=color;ctx.arc(cx,cy,4,0,2*Math.PI);ctx.fill();
      ctx.strokeStyle="white";ctx.lineWidth=1.5;ctx.stroke();
    };
    const approx=(max-min)/5;
    const unit=10**Math.floor(Math.log10(approx));
    const step=unit*[1,1.5,2,2.5,3,4,5,6,8,10].find(n=>n*unit>=approx);
    ctx.textAlign="right";ctx.fillStyle="#5a718c";
    for(let t=Math.ceil(min/step);t<=Math.floor(max/step);t++){
      const v=t*step;
      const baseline=compare?t===0:v===100;
      line(left,y(v),right,y(v),baseline?"#8fa0b7":"#e2eaf3",baseline?[5,4]:[]);
      ctx.fillText(Number(v.toFixed(3))+(compare?"%":""),left-8,y(v));
    }
    const ticks=Math.min(span,Math.max(2,Math.floor((right-left)/110)));
    for(let j=0;j<=ticks;j++){
      const i=start+Math.round(j*span/ticks);
      ctx.textAlign=j===0?"left":j===ticks?"right":"center";
      const label=span<ticks*24?rows[i].day.slice(5):rows[i].day.slice(0,7);
      ctx.fillText(label,x(i),bottom+19);
    }
    for(let k=keys.length-1;k>=0;k--){
      const color=colors[keys[k]];
      ctx.beginPath();ctx.moveTo(left,y(val(start,k)));
      for(let i=start+1;i<=end;i++)ctx.lineTo(x(i),y(val(i,k)));
      ctx.lineJoin="round";ctx.lineWidth=k===0?2.1:1.65;ctx.strokeStyle=color;ctx.stroke();
      if(!compare){
        const fill=ctx.createLinearGradient(0,top,0,bottom);
        fill.addColorStop(0,"#488afa3b");fill.addColorStop(1,"#488afa02");
        ctx.lineTo(right,bottom);ctx.lineTo(left,bottom);ctx.closePath();ctx.fillStyle=fill;ctx.fill();
      }
      dot(right,y(val(end,k)),color);
    }
    if(!compare && cursor<0){
      for(const i of new Set([hi,lo])){
        const px=x(i),py=y(val(i,0));
        dot(px,py,colors.dxy);
        ctx.textAlign=px<left+50?"left":px>right-50?"right":"center";
        ctx.fillStyle="#194c8c";ctx.font='600 12px system-ui';
        ctx.fillText((i===hi?"高 ":"低 ")+fmt(val(i,0)),px,py+(i===hi?-15:15));
      }
    }
    if(cursor>=start&&cursor<=end){
      const px=x(cursor),r=rows[cursor];
      line(px,top,px,bottom,"#859ab3",[4,3]);
      const text=[r.day+"   点位 / 区间涨跌"];
      keys.forEach((key,k)=>{
        dot(px,y(val(cursor,k)),colors[key]);
        text.push(names[key]+"   "+fmt(r.values[k])+"   "+pct(change(r.values[k],base[k])));
      });
      tip.textContent=text.join("\n");
      tip.hidden=false;
      tip.style.left=clamp(px+tip.offsetWidth+16>width?px-tip.offsetWidth-12:px+12,0,Math.max(0,width-tip.offsetWidth))+"px";
      tip.style.top=clamp(y(val(cursor,0))-tip.offsetHeight/2,0,height-tip.offsetHeight)+"px";
    }
  }

  function resize(){
    const ratio=window.devicePixelRatio||1;
    width=canvas.clientWidth;height=canvas.clientHeight;
    canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio);
    ctx.setTransform(ratio,0,0,ratio,0,0);
    left=width<500?49:60;right=width-12;
    draw();
  }
  const fraction=event=>clamp((event.clientX-canvas.getBoundingClientRect().left-left)/(right-left),0,1);
  canvas.addEventListener("wheel",e=>{
    if(e.ctrlKey||!e.deltaY||rows.length<2||drag)return;
    const span=end-start, last=rows.length-1;
    const next=clamp(Math.round(span*(e.deltaY<0 ? 0.8 : 1.25)),Math.min(6,last),last);
    if(next===span)return;
    e.preventDefault();
    months=null;
    start=clamp(Math.round(start+(span-next)*fraction(e)),0,last-next);
    end=start+next;render();
  },{passive:false});
  canvas.addEventListener("pointerdown",e=>{
    if(!e.isPrimary||e.button!==0||rows.length<2)return;
    canvas.setPointerCapture(e.pointerId);
    drag={id:e.pointerId,x:e.clientX,start};
    cursor=start+Math.round(fraction(e)*(end-start));draw();
  });
  canvas.addEventListener("pointermove",e=>{
    if(!e.isPrimary||rows.length<2)return;
    const span=end-start;
    if(drag){
      const delta=e.clientX-drag.x;
      if(Math.abs(delta)<4)return;
      canvas.classList.add("dragging");
      const position=clamp(drag.start-Math.round(delta*span/(right-left)),0,rows.length-1-span);
      if(start!==position){
        months=null;start=position;end=start+span;render();
      }
    }else{
      const next=start+Math.round(fraction(e)*span);
      if(next!==cursor){cursor=next;draw()}
    }
  });
  canvas.addEventListener("lostpointercapture",()=>{drag=null;canvas.classList.remove("dragging")});
  function hideTip(){cursor=-1;tip.hidden=true;draw()}
  canvas.addEventListener("pointerleave",()=>{if(!drag)hideTip()});
  canvas.addEventListener("blur",hideTip);
  canvas.addEventListener("dblclick",()=>setRange(12));
  canvas.addEventListener("keydown",e=>{
    if(e.key==="Escape")hideTip();
    if(!["ArrowLeft","ArrowRight"].includes(e.key)||rows.length<2)return;
    e.preventDefault();
    cursor=cursor<0?end:clamp(cursor+(e.key==="ArrowLeft"?-1:1),start,end);
    draw();
  });
  toggles.forEach(t=>t.addEventListener("change",rebuild));
  ranges.forEach(btn=>btn.addEventListener("click",()=>setRange(Number(btn.dataset.months))));
  new ResizeObserver(resize).observe(canvas);
  resize();

  async function load(){
    let delay=60000;
    try{
      const response=await fetch("/api/dollar-index",{cache:"no-store"});
      if(!response.ok)throw new Error(response.status);
      const next=await response.json();
      const dxy=next.series.dxy;
      const notes=next.errors.map(k=>names[k]+"更新失败"+(next.series[k]?"，显示缓存":""));
      if(next.refreshing){delay=2500;notes.push("正在同步行情…")}
      $("status").textContent=notes.join(" · ");
      if(dxy){
        const latest=dxy.rows.at(-1),prior=dxy.rows.at(-2);
        $("price").textContent=fmt(latest[1]);
        signed("change",change(latest[1],prior[1]));
        $("change").title="相对上一交易日 "+prior[0]+" 的 "+fmt(prior[1])+" 点";
        $("time").textContent=localTime(dxy.quoteTime)+" 北京时间";
      }else if(!next.refreshing){
        $("time").textContent="暂无美元指数报价";
      }
      if(!payload || next.nyDay!==payload.nyDay || !dxy ||
        Object.keys(names).some(k=>next.series[k]?.quoteTime!==payload.series[k]?.quoteTime ||
          next.series[k]?.fullAt!==payload.series[k]?.fullAt)){
        payload=next;rebuild();
      }
    }catch(error){
      $("status").textContent="无法连接行情服务，稍后自动重试。";
      if(!payload){$("time").textContent="暂无报价";$("empty").textContent="暂时无法获取行情"}
      console.error(error);
    }
    setTimeout(load,delay);
  }
  load();
})();
