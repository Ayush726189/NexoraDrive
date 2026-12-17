(()=>{
/* Live speed monitor — all values from measured bytes / time. No simulation. */
const $=(s,r=document)=>r.querySelector(s);
const reduce=matchMedia("(prefers-reduced-motion: reduce)").matches;
const csrf=()=>($("meta[name=csrf]")||{}).content||"";

function fmtSpeed(bps){
  if(!isFinite(bps)||bps<0)bps=0;
  const u=["B/s","KB/s","MB/s","GB/s"]; let i=0,n=bps;
  while(n>=1024&&i<3){n/=1024;i++}
  return (i?n.toFixed(n<10?2:1):Math.round(n))+" "+u[i];
}
function fmtBytes(n){
  if(!isFinite(n)||n<0)n=0;
  const u=["B","KB","MB","GB","TB"]; let i=0;
  while(n>=1024&&i<4){n/=1024;i++}
  return (i?n.toFixed(n<10?2:1):Math.round(n))+" "+u[i];
}

/* Client-side aggregation from live upload jobs */
const client={
  upSamples:[], downSamples:[], // {t, bytes}
  peakUp:0, peakDown:0,
  totalUp:0, totalDown:0,
  histUp:Array(60).fill(0), histDown:Array(60).fill(0),
};
function noteClientUp(bytes){
  const t=performance.now();
  client.upSamples.push([t,bytes]); client.totalUp+=bytes;
  client.upSamples=client.upSamples.filter(s=>t-s[0]<6000);
}
function clientRate(samples){
  if(samples.length<2)return 0;
  const a=samples[0],b=samples[samples.length-1];
  return (b[1]-a[1]? /* cumulative not delta */ 0 : 0);
}
/* samples store absolute done bytes per tick via push of delta */
function rateFromDeltas(samples){
  if(!samples.length)return 0;
  const t=performance.now();
  const recent=samples.filter(s=>t-s[0]<=3000);
  if(!recent.length)return 0;
  const bytes=recent.reduce((a,s)=>a+s[1],0);
  const span=Math.max(0.001,(recent[recent.length-1][0]-recent[0][0])/1000)||1;
  return bytes/Math.max(span,0.2);
}

/* Hook existing upload jobs progress */
function pollJobs(){
  const jobs=window.__nxUploadJobs||[];
  let activeUp=0;
  jobs.forEach(j=>{
    if(j.state==="uploading"){
      activeUp++;
      const d=typeof j._lastDone==="number"?j._lastDone:0;
      let done=0;
      try{
        // reuse same formula as app.js paint
        let b=0; for(const i of (j.got||[])) b+=Math.min(j.cs||0,j.size-i*(j.cs||0));
        for(const v of (j.inflight||new Map()).values()) b+=v;
        done=Math.min(b,j.size||0);
      }catch(e){done=0}
      const delta=Math.max(0,done-d);
      if(delta>0){ noteClientUp(delta); client.peakUp=Math.max(client.peakUp, rateFromDeltas(client.upSamples)); }
      j._lastDone=done;
    }
  });
  // report active counts occasionally
  if(window.__nxMonLastActive!==activeUp){
    window.__nxMonLastActive=activeUp;
    fetch("/api/monitor/client-report",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},credentials:"same-origin",body:JSON.stringify({active_up:activeUp,active_down:0})}).catch(()=>{});
  }
}

function drawGraph(canvas, hist, color){
  if(!canvas)return;
  const ctx=canvas.getContext("2d");
  const w=canvas.width,h=canvas.height;
  ctx.clearRect(0,0,w,h);
  const max=Math.max(1,...hist);
  ctx.strokeStyle="rgba(255,255,255,.08)";
  ctx.beginPath();
  for(let i=0;i<5;i++){const y=h*((i+1)/5);ctx.moveTo(0,y);ctx.lineTo(w,y)}
  ctx.stroke();
  ctx.strokeStyle=color; ctx.lineWidth=2; ctx.beginPath();
  hist.forEach((v,i)=>{
    const x=i/(hist.length-1||1)*w;
    const y=h-(v/max)* (h-8)-4;
    if(i===0)ctx.moveTo(x,y); else ctx.lineTo(x,y);
  });
  ctx.stroke();
  if(!reduce){
    ctx.fillStyle=color.replace(")",",0.15)").replace("rgb","rgba").replace("#","rgba-invalid");
  }
}

async function measureLatency(){
  const t0=performance.now();
  try{
    const r=await fetch("/api/monitor/ping",{credentials:"same-origin",cache:"no-store"});
    await r.json();
    return performance.now()-t0;
  }catch(e){return null}
}

let lastServer=null;
async function tick(){
  pollJobs();
  let latency=await measureLatency();
  let snap=null;
  try{
    const r=await fetch("/api/monitor/snapshot",{credentials:"same-origin",cache:"no-store"});
    snap=await r.json();
    if(!r.ok)snap=null;
  }catch(e){}
  lastServer=snap;
  const curUp=Math.max(rateFromDeltas(client.upSamples), snap?snap.current_up:0);
  const curDown=snap?snap.current_down:0;
  // shift client history
  client.histUp.push(rateFromDeltas(client.upSamples)); if(client.histUp.length>60)client.histUp.shift();
  client.histDown.push(curDown); if(client.histDown.length>60)client.histDown.shift();

  const set=(id,v)=>{const el=$("#nx-"+id); if(el)el.textContent=v};
  set("cur-up",fmtSpeed(curUp));
  set("cur-down",fmtSpeed(curDown));
  set("avg-up",fmtSpeed(snap?snap.avg_up:0));
  set("avg-down",fmtSpeed(snap?snap.avg_down:0));
  set("peak-up",fmtSpeed(Math.max(client.peakUp, snap?snap.peak_up:0)));
  set("peak-down",fmtSpeed(snap?snap.peak_down:0));
  set("tot-up",fmtBytes((snap?snap.total_up:0)+client.totalUp));
  set("tot-down",fmtBytes(snap?snap.total_down:0));
  set("act", String((snap?snap.active_transfers:0)));
  set("lat", latency==null?"—":(Math.round(latency)+" ms"));

  const upLive=$("#nx-up-live"), downLive=$("#nx-down-live");
  if(upLive)upLive.textContent=curUp>512?"live · "+fmtSpeed(curUp):"idle";
  if(downLive)downLive.textContent=curDown>512?"live · "+fmtSpeed(curDown):"idle";

  const upHist=snap&&snap.up_history&&snap.up_history.some(x=>x>0)?snap.up_history:client.histUp;
  const downHist=snap&&snap.down_history?snap.down_history:client.histDown;
  drawGraph($("#nx-graph-up"), upHist, "#3b82f6");
  drawGraph($("#nx-graph-down"), downHist, "#22c55e");

  const box=$("#nx-transfers");
  if(box&&snap){
    if(!snap.transfers||!snap.transfers.length) box.innerHTML='<p class="muted">No active server-side upload sessions.</p>';
    else box.innerHTML='<table class="table" style="width:100%"><thead><tr><th>File</th><th>Type</th><th>Progress</th><th>Size</th><th>Status</th></tr></thead><tbody>'+
      snap.transfers.map(t=>`<tr><td>${t.name}</td><td>${t.type}</td><td>${t.pct}%</td><td>${fmtBytes(t.transferred)} / ${fmtBytes(t.size)}</td><td>${t.status}</td></tr>`).join("")+
      "</tbody></table>";
    const meta=$("#nx-xfer-meta"); if(meta)meta.textContent=snap.transfers.length+" active · updated "+new Date((snap.ts||0)*1000).toLocaleTimeString();
  }
  const note=$("#nx-server-note"), sm=$("#nx-server-metrics");
  if(note&&snap){
    note.textContent=snap.note||"";
    if(sm){
      const parts=[];
      parts.push(`<div class="card" style="padding:12px"><div class="muted">Server ingress (window)</div><div class="k" style="font-size:1.1rem">${fmtSpeed(snap.current_up)}</div></div>`);
      parts.push(`<div class="card" style="padding:12px"><div class="muted">Server egress (window)</div><div class="k" style="font-size:1.1rem">${fmtSpeed(snap.current_down)}</div></div>`);
      if(snap.storage) parts.push(`<div class="card" style="padding:12px"><div class="muted">Storage free</div><div class="k" style="font-size:1.1rem">${fmtBytes(snap.storage.free)}</div></div>`);
      if(snap.health) parts.push(`<div class="card" style="padding:12px"><div class="muted">Health</div><div class="k" style="font-size:1.1rem">${snap.health}</div></div>`);
      sm.innerHTML=parts.join("");
    }
  }
}

async function speedTest(){
  const btn=$("#nx-speedtest"); if(btn){btn.disabled=true;btn.textContent="Testing…"}
  try{
    // latency
    const lat=await measureLatency();
    // download 2MB
    const t0=performance.now();
    const r=await fetch("/api/monitor/speedtest/download",{credentials:"same-origin",cache:"no-store"});
    const buf=await r.arrayBuffer();
    const dt=(performance.now()-t0)/1000;
    const downBps=buf.byteLength/Math.max(0.001,dt);
    // upload 2MB
    const payload=new Uint8Array(2*1024*1024);
    crypto.getRandomValues(payload);
    const t1=performance.now();
    const ur=await fetch("/api/monitor/speedtest/upload",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/octet-stream","X-CSRF-Token":csrf()},body:payload});
    const uj=await ur.json();
    const upBps=uj.bytes_per_sec|| (payload.byteLength/Math.max(0.001,(performance.now()-t1)/1000));
    alert(`Connection test (this device ↔ NEXORA server)\n\nLatency: ${lat==null?"—":Math.round(lat)+" ms"}\nDownload: ${fmtSpeed(downBps)}\nUpload: ${fmtSpeed(upBps)}\n\nThis is not a full internet speed test.`);
  }catch(e){
    alert("Speed test failed: "+(e.message||e));
  }finally{
    if(btn){btn.disabled=false;btn.textContent="Test my connection"}
  }
}

const btn=$("#nx-speedtest"); if(btn)btn.addEventListener("click",speedTest);
// Only run on monitor page (has graphs) or dashboard widget
if($("#nx-graph-up")||$("#nx-speed-widget")){
  tick();
  setInterval(tick, 1000);
}
})();
