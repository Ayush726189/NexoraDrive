(()=>{
const $=(s,r=document)=>r.querySelector(s),$$=(s,r=document)=>[...r.querySelectorAll(s)];
const csrf=()=>($("meta[name=csrf]")||{}).content||"";
const NS="http://www.w3.org/2000/svg";
const icon=n=>{const s=document.createElementNS(NS,"svg");s.setAttribute("class","ic");const u=document.createElementNS(NS,"use");u.setAttribute("href","#i-"+n);s.append(u);return s};
function toast(msg,err){let box=$("#toasts");if(!box){box=document.createElement("div");box.id="toasts";box.setAttribute("aria-live","polite");document.body.append(box)}
 const t=document.createElement("div");t.className="toast"+(err?" err":"");t.textContent=msg;box.append(t);setTimeout(()=>t.remove(),5200)}
window.nxToast=toast;
$$(".flash-msg").forEach(e=>toast(e.textContent,e.dataset.k==="error"||(e.dataset.k==="message"&&/not |fail|invalid|too |wrong|exceed|full/i.test(e.textContent))));
/* generic delegated behaviours (CSP-safe: no inline handlers) */
document.addEventListener("submit",e=>{const m=e.target.dataset.confirm;if(m&&!confirm(m))return e.preventDefault();const b=e.submitter||$("button:not([type=button])",e.target);if(!e.defaultPrevented&&!e.target.matches('[action="/backups/export"]')&&b&&b.classList.contains("btn"))b.classList.add("is-loading")});
document.addEventListener("change",e=>{if(e.target.dataset.autosubmit)e.target.form.submit()});
document.addEventListener("click",e=>{const t=e.target.closest("[data-showpw],[data-toggle],[data-pop],[data-open],[data-close]");
 if(!e.target.closest(".pop,[data-pop]"))$$(".pop:not(.ctx)").forEach(p=>p.hidden=true);if(!e.target.closest(".ctx"))hideCtx();
 if(!t)return;
 if(t.dataset.showpw)t.dataset.showpw.split(",").forEach(i=>{const f=document.getElementById(i);if(f)f.type=t.checked?"text":"password"});
 if(t.dataset.toggle)document.body.classList.toggle(t.dataset.toggle);
 if(t.dataset.pop){const p=$(t.dataset.pop);const h=p.hidden;$$(".pop:not(.ctx)").forEach(x=>x.hidden=true);p.hidden=!h}
 if(t.dataset.open){e.preventDefault();$$(".pop").forEach(p=>p.hidden=true);const d=$(t.dataset.open);if(d){if(t.dataset.action){const form=d.querySelector("form");if(form)form.action=t.dataset.action}d.showModal()}}
 if(t.dataset.close){const d=t.closest("dialog");d&&d.close()}});
document.addEventListener("keydown",e=>{if(e.key==="Escape"){$$(".pop").forEach(p=>p.hidden=true);hideCtx()}});
$$("dialog").forEach(d=>d.addEventListener("click",e=>{if(e.target===d)d.close()}));
$$("dialog").forEach(d=>d.addEventListener("close",()=>{const b=$("#pv-body");if(b&&d.id==="dlg-preview")b.replaceChildren()}));
setTimeout(()=>$$(".toast[role=status]").forEach(x=>x.remove()),6000);
/* scroll reveal (respects reduced motion) */
const reduce=matchMedia("(prefers-reduced-motion: reduce)").matches||document.body.dataset.anim==="off";
const rv=$$(".reveal");if(reduce||!("IntersectionObserver"in window))rv.forEach(e=>e.classList.add("in"));else{const io=new IntersectionObserver(es=>es.forEach(x=>{if(x.isIntersecting){x.target.classList.add("in");io.unobserve(x.target)}}),{threshold:.12});rv.forEach((e,i)=>io.observe(e))}
$$("[data-w]").forEach(e=>requestAnimationFrame(()=>{e.style.width=e.dataset.w+"%"}));$$(".ring[data-p]").forEach(e=>requestAnimationFrame(()=>e.style.setProperty("--p",e.dataset.p)));
$$("nav.site .links a").forEach(a=>a.addEventListener("click",()=>document.body.classList.remove("nav-open")));
/* password strength meter */
const pw=$("#pw");if(pw&&$("#meter")){pw.addEventListener("input",()=>{const v=pw.value;let s=0;if(v.length>=8)s++;if(/[A-Z]/.test(v)&&/[a-z]/.test(v))s++;if(/\d/.test(v))s++;if(/[^A-Za-z0-9]/.test(v)||v.length>=14)s++;const m=$("#meter i");m.style.width=s*25+"%";m.style.background=["#e5334f","#e5334f","#f5b301","#22b573","#22b573"][s]})}
document.addEventListener("error",e=>{const i=e.target;if(i.tagName==="IMG"&&i.closest(".thumb")){const t=i.closest(".thumb");t.replaceChildren(icon("image"))}},true);
/* ---------- drive ---------- */
const drive=$("#drive");
let ctx=$("#ctx");function hideCtx(){ctx&&(ctx.hidden=true)}
const sel=()=>drive?$$(".item.sel",drive):[];
function refreshBulk(){const n=sel().length,b=$("#bulk");if(!b)return;b.hidden=!n;const bn=$("#bulk-n");if(bn)bn.textContent=n+" selected";if(drive)drive.classList.toggle("has-sel",n>0)}
if(drive){
 const saved=localStorage.getItem("nx-view");if(saved)drive.className="items "+saved;
 $$("[data-view]").forEach(b=>{b.classList.toggle("on",drive.classList.contains(b.dataset.view));b.addEventListener("click",()=>{drive.className="items "+b.dataset.view;localStorage.setItem("nx-view",b.dataset.view);$$("[data-view]").forEach(x=>x.classList.toggle("on",x===b))})});
 drive.addEventListener("change",e=>{if(e.target.classList.contains("chk")){e.target.closest(".item").classList.toggle("sel",e.target.checked);refreshBulk()}});
 const form=$("#act-form");const act=(id,a)=>{form.action=`/file/${id}/${a}`;form.submit()};
 function run(a,it){const d=it.dataset;
  if(a==="details")return window.Nexora.details(d.id);
  if(a==="collect")return window.Nexora.collect([d.id]);
  if(a==="preview")return preview(it);if(a==="download")return location.href=`/file/${d.id}/download`;
  if(a==="rename"){const f=$("#dlg-rename form");f.action=`/file/${d.id}/rename`;f.elements.namedItem("name").value=d.name;$("#dlg-rename").showModal();f.elements.namedItem("name").focus();return}
  if(a==="share"){const fid=$("#share-file-id");if(fid)fid.value=d.id;const dlg=$("#dlg-share");if(dlg)dlg.showModal();return}
  if(a==="versions"){location.href=`/file/${d.id}/versions`;return}
  if(a==="move"){const f=$("#dlg-move form");f.action=`/file/${d.id}/move`;$$(".bid",f).forEach(x=>x.remove());$("#dlg-move").showModal();return}
  if(a==="purge"&&!confirm("Delete this file forever?"))return;
  act(d.id,{star:"fav",delete:"delete",restore:"restore",purge:"purge"}[a])}
 function openCtx(it,x,y){ctx.replaceChildren();const d=it.dataset;
  const isPro=document.body.dataset.pro==="1";
  let L=d.trash==="1"?[["restore","Restore","check"],["purge","Delete forever","trash"]]:[["preview","Open / Preview","eye"],["download","Download","download"],["rename","Rename","edit"],["move","Move","move"],["star",d.fav==="1"?"Remove star":"Add star","star"],["delete","Move to bin","trash"]];
  if(isPro&&d.trash!=="1"){L.splice(4,0,["share","Share link","globe"],["versions","Version history","layers"]);}
  if(d.trash!=="1")L.splice(1,0,["details","Details & notes","list"],["collect","Add to collection","layers"]);
  L.forEach(([a,t,i])=>{const b=document.createElement("button");b.type="button";b.className="mi";b.append(icon(i),t);b.onclick=()=>{hideCtx();run(a,it)};ctx.append(b)});
  ctx.hidden=false;const w=ctx.offsetWidth,h=ctx.offsetHeight;ctx.style.left=Math.max(8,Math.min(x,innerWidth-w-8))+"px";ctx.style.top=Math.max(8,Math.min(y,innerHeight-h-8))+"px"}
 drive.addEventListener("click",e=>{const it=e.target.closest(".item[data-id]");if(!it)return;
  if(e.target.closest(".kebab")){e.stopPropagation();const r=e.target.closest(".kebab").getBoundingClientRect();return openCtx(it,r.left-150,r.bottom+4)}
  if(e.target.closest(".open"))run(it.dataset.trash==="1"?"restore":"preview",it)});
 drive.addEventListener("contextmenu",e=>{const it=e.target.closest(".item[data-id]");if(it){e.preventDefault();openCtx(it,e.clientX,e.clientY)}});
 /* bulk */
 $$("[data-bulk]").forEach(b=>b.addEventListener("click",()=>{const a=b.dataset.bulk,ids=sel().map(x=>x.dataset.id);if(!ids.length)return;
  if(a==="purge"&&!confirm("Delete selected files forever?"))return;
  if(a==="move"){const f=$("#dlg-move form");f.action="/files/bulk";$$(".bid",f).forEach(x=>x.remove());ids.forEach(i=>{const h=document.createElement("input");h.type="hidden";h.name="ids";h.value=i;h.className="bid";f.append(h)});$("#dlg-move").showModal();return}
  const f=$("#bulk-form");$$("input.bid",f).forEach(x=>x.remove());ids.forEach(i=>{const h=document.createElement("input");h.type="hidden";h.name="ids";h.value=i;h.className="bid";f.append(h)});f.elements.op.value=a;f.submit()}));
 $("#sel-all")&&$("#sel-all").addEventListener("click",()=>{const all=$$(".item .chk"),on=sel().length!==all.length;all.forEach(c=>{c.checked=on;c.closest(".item").classList.toggle("sel",on)});refreshBulk()});
}
const pv=$("#dlg-preview"), previewItems=$$(".item[data-trash='0'],[data-preview]");
let current=0;
function advance(step){preview(previewItems[(current+step+previewItems.length)%previewItems.length])}
$$("[data-preview]").forEach(it=>it.addEventListener("click",()=>preview(it)));
$$("[data-skip]").forEach(b=>{b.hidden=previewItems.length<2;b.onclick=()=>advance(+b.dataset.skip)});
if(pv)pv.addEventListener("keydown",e=>{
 if(e.target.closest("video,audio")||previewItems.length<2)return;
 if(["ArrowLeft","ArrowRight"].includes(e.key)){e.preventDefault();advance(e.key==="ArrowRight"?1:-1)}
});
if(new URLSearchParams(location.search).has("focus")&&previewItems.length)preview(previewItems[0]);
function preview(it){current=previewItems.indexOf(it);const d=it.dataset,u=`/file/${d.id}/download`,iu=u+"?inline=1",b=$("#pv-body");b.replaceChildren();
  $("#pv-name").textContent=d.name;$("#pv-meta").textContent=`${d.kind} · ${d.size} · ${d.date}`;$("#pv-dl").href=u;const x=d.ext;let el;
  if(["png","jpg","jpeg","gif"].includes(x)){el=new Image();el.src=iu;el.alt=d.name}
  else if(x==="pdf"){el=document.createElement("iframe");el.src=iu;el.title=d.name}
  else if(x==="mp4"){el=document.createElement("video");el.controls=true;el.src=iu}
  else if(x==="mp3"){el=document.createElement("audio");el.controls=true;el.src=iu}
  else if(x==="txt"||x==="csv"){el=document.createElement("pre");el.textContent="Loading…";fetch(iu,{headers:{Range:"bytes=0-199999"}}).then(r=>{if(!r.ok)throw Error();return r.text()}).then(t=>{el.textContent=t.slice(0,200000)||"(empty file)"}).catch(()=>el.textContent="Preview unavailable. Try downloading the file.")}
  else{el=document.createElement("div");el.className="pv-info";const i=icon("file");i.setAttribute("class","ic ic-xl");const p=document.createElement("p");p.textContent="No preview available for ."+x+" files. Download it to open it on your device.";el.append(i,p)}
  b.append(el);if(!pv.open)pv.showModal()}
/* ---------- uploads: compact floating Live Upload Panel (chunked, resumable) ---------- */
const tray=$("#tray"),input=$("#file-input");
if(input){
 const B=document.body.dataset,folder=B.folder||"",allowed=(B.ext||"").split(",").filter(Boolean),maxFile=+B.maxfile||0;let free=+B.free||0;
 const maxParallel=Math.max(1,Math.min(6,+(B.uploadWorkers||3)));
 const COMPLETE_HIDE_MS=3500;
 const fb=n=>{const u=["B","KB","MB","GB","TB"];let i=0,x=+n||0;while(x>=1024&&i<4){x/=1024;i++}return(i?x.toFixed(x<10?2:1):Math.round(x))+" "+u[i]};
 const ft=s=>!isFinite(s)||s<0||s===Infinity?"—":s>3600?Math.floor(s/3600)+"h "+Math.floor(s%3600/60)+"m":s>60?Math.floor(s/60)+"m "+Math.floor(s%60)+"s":Math.max(0,Math.ceil(s))+"s";
 const sleep=ms=>new Promise(r=>setTimeout(r,ms));
 const jobs=[]; window.__nxUploadJobs=jobs;
 let running=0, okCount=0, panelMinimized=false;

 // Compact floating panel (only while uploads need attention)
 let panel=$("#live-upload-panel");
 if(!panel){
  panel=document.createElement("div");
  panel.id="live-upload-panel";
  panel.className="live-upload-panel";
  panel.hidden=true;
  panel.innerHTML=`
   <div class="lup-head">
    <div class="lup-title">
      <span class="lup-dot" aria-hidden="true"></span>
      <b>Uploading</b>
      <span class="pill" id="lup-count">0</span>
    </div>
    <div class="lup-actions">
      <button type="button" class="icon-btn" id="lup-min" title="Minimize" aria-label="Minimize">–</button>
      <button type="button" class="icon-btn" id="lup-close" title="Hide when idle" aria-label="Hide">✕</button>
    </div>
   </div>
   <div class="lup-meta muted" id="lup-meta">Combined: idle</div>
   <div class="lup-overall"><div class="bar"><i id="lup-overall-bar"></i></div></div>
   <div class="lup-list" id="lup-list" aria-live="polite"></div>`;
  document.body.appendChild(panel);
  const minBtn=$("#lup-min"), closeBtn=$("#lup-close");
  if(minBtn) minBtn.onclick=()=>{ panelMinimized=!panelMinimized; panel.classList.toggle("minimized",panelMinimized); minBtn.textContent=panelMinimized?"▢":"–"; minBtn.title=panelMinimized?"Expand":"Minimize"; };
  if(closeBtn) closeBtn.onclick=()=>{ if(jobs.some(j=>["uploading","queued","paused","failed","preparing","finalizing"].includes(j.state))){ panelMinimized=true; panel.classList.add("minimized"); } else hidePanel(); };
 }
 const listEl=$("#lup-list")||tray;

 function needsAttention(){
  return jobs.some(j=>["uploading","queued","paused","failed","preparing","finalizing","resuming","pausing"].includes(j.state));
 }
 function showPanel(){ if(!panel) return; panel.hidden=false; panel.classList.remove("minimized"); panelMinimized=false; const m=$("#lup-min"); if(m){m.textContent="–";m.title="Minimize";} }
 function hidePanel(){ if(panel) panel.hidden=true; }
 function syncPanelVisibility(){
  if(needsAttention()){ if(panel.hidden) showPanel(); }
  else {
   // allow completed rows a moment, then hide
   const onlyDone=jobs.length && jobs.every(j=>j.state==="done"||j.state==="cancelled");
   if(!jobs.length || onlyDone){
    setTimeout(()=>{ if(!needsAttention()){ hidePanel(); /* prune finished */ for(let i=jobs.length-1;i>=0;i--){ if(jobs[i].state==="done"||jobs[i].state==="cancelled"){ if(jobs[i].ui&&jobs[i].ui.r) jobs[i].ui.r.remove(); jobs.splice(i,1);} } } }, 400);
   }
  }
 }

 async function api(url,body){let r;try{r=await fetch(url,{method:body!==undefined?"POST":"GET",headers:{"X-CSRF-Token":csrf(),...(body!==undefined?{"Content-Type":"application/json"}:{})},body:body!==undefined?JSON.stringify(body):undefined,credentials:"same-origin"})}catch(x){const e=new Error("Network error");e.fatal=false;throw e}
  let j={};try{j=await r.json()}catch(e){}if(!r.ok){const e=new Error(j.error||("Server error "+r.status));e.fatal=r.status<500&&r.status!==422;e.kind=j.kind;throw e}return j}
 async function apiR(url,body){for(let a=0;;a++){try{return await api(url,body)}catch(e){if(e.fatal||a>=6)throw e;await sleep(Math.min(8000,500*2**a))}}}
 const confirmed=j=>{let b=0;for(const i of j.got||[])b+=Math.min(j.cs||0,j.size-i*(j.cs||0));return b};
 const doneBytes=j=>Math.min(j.size, confirmed(j)+[...(j.inflight||new Map()).values()].reduce((a,b)=>a+b,0));
 function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}

 function build(j){
  showPanel();
  const r=el("div","up lup-item"); r.dataset.state=j.state;
  const top=el("div","row");
  const badge=el("span","um-ext"); badge.textContent=(j.name.split(".").pop()||"?").slice(0,4).toUpperCase();
  const nm=el("b",null,j.name); nm.style.cssText="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px";
  j.ui={r,st:el("span","muted","Queued"),meta:el("div","meta"),bar:el("i"),pct:el("span","muted","0%")};
  const b=el("div","bar"); b.append(j.ui.bar);
  const ctl=el("div","ctl");
  const mk=(lbl,txt,fn)=>{const x=el("button","icon-btn");x.type="button";x.title=lbl;x.setAttribute("aria-label",lbl);x.textContent=txt;x.onclick=fn;return x};
  j.ui.pause=mk("Pause","⏸",()=>pause(j));
  j.ui.res=mk("Resume","▶",()=>resume(j));
  j.ui.retry=mk("Retry","↻",()=>retry(j));
  j.ui.cancel=mk("Cancel","✕",()=>{ if(confirm("Cancel upload of "+j.name+"?")) cancel(j); });
  ctl.append(j.ui.pause,j.ui.res,j.ui.retry,j.ui.cancel);
  top.append(badge,nm,j.ui.pct,j.ui.st,ctl);
  r.append(top,b,j.ui.meta);
  listEl.appendChild(r);
  paint(j);
 }
 function paint(j){
  const u=j.ui; if(!u) return;
  const d=doneBytes(j), p=j.size?Math.min(100,Math.floor(d/j.size*100)):0;
  u.bar.style.width=p+"%"; u.pct.textContent=p+"%"; u.r.dataset.state=j.state; u.r.className="up lup-item "+j.state;
  const now=performance.now();
  j.samples=(j.samples||[]).filter(s=>now-s[0]<5000);
  if(j.state==="uploading") j.samples.push([now,d]);
  let sp=0;
  if(j.state==="uploading"&&j.samples.length>1){const a=j.samples[0]; sp=(d-a[1])/Math.max(.05,(now-a[0])/1000); j._speed=sp;}
  else j._speed=0;
  const labels={preparing:"Preparing",queued:"Queued",uploading:"Uploading",pausing:"Pausing",paused:"Paused",resuming:"Resuming",finalizing:"Finalizing",done:"Done",failed:"Failed",cancelled:"Cancelled"};
  u.st.textContent=labels[j.state]||j.state;
  if(j.state==="failed") u.meta.textContent=j.error||"Failed";
  else if(j.state==="done") u.meta.textContent=fb(j.size)+" uploaded";
  else if(j.state==="cancelled") u.meta.textContent="Cancelled";
  else {
   const rem=j.size-d, eta=j._speed>0?ft(rem/j._speed):"—";
   u.meta.textContent=`${fb(d)} / ${fb(j.size)}`+(j.state==="uploading"?` · ${fb(j._speed)}/s · ${eta}`:"")+(j.resumed?" · resumed":"");
  }
  u.pause.hidden=j.state!=="uploading";
  u.res.hidden=j.state!=="paused";
  u.retry.hidden=j.state!=="failed";
  u.cancel.hidden=j.state==="done"||j.state==="cancelled";
  updateChrome();
 }
 function updateChrome(){
  const active=jobs.filter(j=>["uploading","preparing","finalizing","resuming"].includes(j.state));
  const queued=jobs.filter(j=>j.state==="queued").length;
  const paused=jobs.filter(j=>j.state==="paused").length;
  const failed=jobs.filter(j=>j.state==="failed").length;
  const cnt=$("#lup-count");
  if(cnt) cnt.textContent=String(active.length+queued+paused+failed);
  let combined=0, totalSize=0, totalDone=0;
  jobs.forEach(j=>{
   if(["done","cancelled"].includes(j.state)) return;
   totalSize+=j.size; totalDone+=doneBytes(j);
   if(j.state==="uploading") combined+=(j._speed||0);
  });
  const meta=$("#lup-meta");
  if(meta){
   const parts=[];
   if(combined>0) parts.push(fb(combined)+"/s");
   if(queued) parts.push(queued+" queued");
   if(paused) parts.push(paused+" paused");
   if(failed) parts.push(failed+" failed");
   meta.textContent=parts.length?parts.join(" · "):"Waiting…";
  }
  const bar=$("#lup-overall-bar");
  if(bar) bar.style.width=(totalSize?Math.min(100,Math.floor(totalDone/totalSize*100)):0)+"%";
  syncPanelVisibility();
  try{
   const metaJ=jobs.filter(j=>j.sid&&["uploading","paused","queued"].includes(j.state)).map(j=>({sid:j.sid,name:j.name,size:j.size,state:j.state}));
   sessionStorage.setItem("nx-upload-meta",JSON.stringify(metaJ));
  }catch(e){}
 }
 setInterval(()=>{ jobs.forEach(j=>j.state==="uploading"&&paint(j)); updateChrome(); },400);

 function xhr(j,i,blob,sha){return new Promise((res,rej)=>{const x=new XMLHttpRequest();j.xhrs.add(x);x.open("POST",`/upload/${j.sid}/chunk/${i}`);x.setRequestHeader("X-CSRF-Token",csrf());x.setRequestHeader("Content-Type","application/octet-stream");if(sha)x.setRequestHeader("X-Chunk-SHA256",sha);
  x.upload.onprogress=e=>{j.inflight.set(i,e.loaded);};x.onerror=()=>{j.xhrs.delete(x);j.inflight.delete(i);rej(new Error("Network error"))};x.onabort=()=>{j.xhrs.delete(x);j.inflight.delete(i);rej(new Error("aborted"))};
  x.onload=()=>{j.xhrs.delete(x);j.inflight.delete(i);if(x.status===200)return res();let m="Server error "+x.status;try{m=JSON.parse(x.responseText).error||m}catch(e){}const e=new Error(m);e.fatal=x.status<500&&x.status!==422;rej(e)};x.send(blob)})}
 async function chunk(j,i){const s=i*j.cs,blob=j.file.slice(s,Math.min(s+j.cs,j.size));let sha="";
  if(window.crypto&&crypto.subtle){try{const d=await crypto.subtle.digest("SHA-256",await blob.arrayBuffer());sha=[...new Uint8Array(d)].map(b=>b.toString(16).padStart(2,"0")).join("")}catch(e){}}
  for(let a=0;;a++){if(j.paused||j.cancelled)throw new Error("aborted");try{await xhr(j,i,blob,sha);j.got.add(i);j.inflight.delete(i);return}catch(e){if(j.paused||j.cancelled||e.fatal)throw e;if(a>=5)throw new Error(`Chunk ${i+1} failed after retries: ${e.message}`);await sleep(Math.min(8000,500*2**a))}}}

 async function start(j){
  if(j.state==="uploading"||j.state==="done") return;
  j.state=j.sid?"resuming":"preparing"; j.paused=false; j.cancelled=false; j.failed=null; j.error=""; j.started=j.started||performance.now(); paint(j);
  running++;
  try{
   j.state="uploading"; paint(j);
   const meta=j.sid?await apiR(`/upload/${j.sid}/status`):await apiR("/upload/init",{name:j.name,size:j.size,fingerprint:`${j.size}|${j.file.lastModified}|${j.rel}`,folder:folder||null,relpath:j.rel});
   Object.assign(j,{sid:meta.id,cs:meta.chunk_size,total:meta.total,got:new Set(meta.received||[]),resumed:!!(meta.resumed||(meta.received&&meta.received.length))});
   const todo=[]; for(let i=0;i<j.total;i++) if(!j.got.has(i)) todo.push(i);
   let n=0;
   const workers=Math.max(1,Math.min(5,maxParallel));
   await Promise.all(Array.from({length:workers},()=>0).map(async()=>{
    while(!j.paused&&!j.cancelled&&!j.failed){ const k=n++; if(k>=todo.length) return; try{ await chunk(j,todo[k]); } catch(e){ j.failed=j.failed||e; throw e; } }
   }));
   if(j.paused){ j.state="paused"; paint(j); return; }
   if(j.cancelled) return;
   if(j.got.size<j.total) throw new Error("Upload incomplete. Press retry to continue.");
   j.state="finalizing"; paint(j);
   await apiR(`/upload/${j.sid}/complete`,{});
   j.state="done"; okCount++; paint(j);
   toast(j.name+" uploaded");
   setTimeout(()=>{ if(j.ui&&j.ui.r) j.ui.r.remove(); const ix=jobs.indexOf(j); if(ix>=0) jobs.splice(ix,1); updateChrome(); }, COMPLETE_HIDE_MS);
  }catch(e){
   if(j.cancelled) return;
   if(j.paused||e.message==="aborted"){ j.state="paused"; paint(j); return; }
   j.state="failed"; j.error=e.message||String(e); j.failed=null; paint(j); toast(`${j.name}: ${j.error}`,true);
  }finally{ running=Math.max(0,running-1); pump(); }
 }
 function pause(j){ if(j.state!=="uploading") return; j.paused=true; j.state="pausing"; paint(j); (j.xhrs||new Set()).forEach(x=>x.abort()); j.state="paused"; paint(j); }
 function resume(j){ if(j.state!=="paused") return; j.paused=false; j.state="queued"; paint(j); pump(); }
 function retry(j){ if(j.state!=="failed") return; j.error=""; j.failed=null; j.paused=false; j.cancelled=false; j.state="queued"; paint(j); pump(); }
 async function cancel(j){
  if(j.state==="done"||j.state==="cancelled") return;
  j.cancelled=true; j.paused=true; j.state="cancelled";
  (j.xhrs||new Set()).forEach(x=>x.abort());
  if(j.sid) try{ await api(`/upload/${j.sid}/cancel`,{}); }catch(e){}
  free+=j.size; paint(j);
  setTimeout(()=>{ if(j.ui&&j.ui.r) j.ui.r.remove(); const ix=jobs.indexOf(j); if(ix>=0) jobs.splice(ix,1); updateChrome(); }, 1200);
  pump();
 }
 function pump(){
  while(running<maxParallel){
   const n=jobs.find(j=>j.state==="queued");
   if(!n) break;
   start(n);
  }
  if(okCount&&!jobs.some(j=>["uploading","paused","queued","preparing","finalizing","resuming","failed"].includes(j.state))){
   const n=okCount; okCount=0; toast(n+" file(s) uploaded successfully");
   if(location.pathname==="/files"||location.pathname==="/dashboard") setTimeout(()=>location.reload(),1400);
  }
  updateChrome();
 }
 function enqueue(list){
  for(const {f,rel} of list){
   const name=f.name, ext=(name.includes(".")?name.split(".").pop():"").toLowerCase();
   if(allowed.length&&!allowed.includes(ext)){ toast(name+": file type not allowed",true); continue; }
   if(maxFile&&f.size>maxFile){ toast(`${name}: larger than the ${fb(maxFile)} limit`,true); continue; }
   if(f.size>free){ toast(name+": not enough storage space",true); continue; }
   if(!f.size){ toast(name+": file is empty",true); continue; }
   free-=f.size;
   const j={file:f,name,size:f.size,rel:rel||name,state:"queued",got:new Set(),inflight:new Map(),xhrs:new Set(),samples:[],_speed:0};
   jobs.push(j); build(j);
  }
  pump();
 }
 const plain=fl=>[...fl].map(f=>({f,rel:f.webkitRelativePath||f.name}));
 document.addEventListener("click",e=>{
  if(e.target.closest("[data-upload]")&&!e.target.closest("[data-upload-dir]")){ e.preventDefault(); input.click(); }
  if(e.target.closest("[data-upload-dir]")){ e.preventDefault(); const d=$("#dir-input"); if(d) d.click(); }
  if(e.target.closest("[data-upload-cam]")){ const c=$("#cam-input"); if(c) c.click(); }
 });
 [input,$("#dir-input"),$("#cam-input")].forEach(i=>i&&i.addEventListener("change",()=>{ if(i.files&&i.files.length) enqueue(plain(i.files)); i.value=""; }));
 async function walk(en,path,out){if(en.isFile)await new Promise(r=>en.file(f=>{out.push({f,rel:path+f.name});r()},r));else if(en.isDirectory){const rd=en.createReader();let all=[];for(;;){const b=await new Promise(r=>rd.readEntries(r,()=>r([])));if(!b.length)break;all.push(...b)}for(const c of all)await walk(c,path+en.name+"/",out)}}
 let dc=0;addEventListener("dragenter",e=>{if(e.dataTransfer&&[...e.dataTransfer.types].includes("Files")){dc++;document.body.classList.add("dragging")}});addEventListener("dragleave",()=>{if(--dc<=0){dc=0;document.body.classList.remove("dragging")}});addEventListener("dragover",e=>e.preventDefault());
 addEventListener("drop",async e=>{if(!e.dataTransfer||!e.dataTransfer.files.length)return;e.preventDefault();dc=0;document.body.classList.remove("dragging");const items=[...(e.dataTransfer.items||[])],ens=items.map(i=>i.webkitGetAsEntry&&i.webkitGetAsEntry()).filter(Boolean);
  if(ens.length){const out=[];for(const en of ens)await walk(en,"",out);enqueue(out)}else enqueue(plain(e.dataTransfer.files))});
 addEventListener("beforeunload",e=>{if(jobs.some(j=>["uploading","queued","paused"].includes(j.state))){e.preventDefault();e.returnValue=""}});
}

/* ---------- copy buttons (real clipboard result only) + approval polling ---------- */
document.addEventListener("click",async e=>{const b=e.target.closest("[data-copy]");if(!b)return;const v=b.dataset.copy;let ok=false;
 try{if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(v);ok=true}}catch(x){}
 if(!ok){const t=document.createElement("textarea");t.value=v;t.style.cssText="position:fixed;opacity:0";document.body.append(t);t.select();try{ok=document.execCommand("copy")}catch(x){}t.remove()}
 toast(ok?(b.dataset.label||"Copied")+" copied":"Could not copy automatically. Please select and copy it manually.",!ok)});
if($("[data-poll]")){let last=$("[data-poll]").dataset.poll||null;const tick=async()=>{try{const r=await fetch("/pay/status",{credentials:"same-origin"});if(!r.ok)return;const j=await r.json();if(last===null)last=j.status;
  else if(j.status!==last){toast(j.status==="approved"?"Your payment was approved. Pro is now active.":"Your payment was reviewed. Reloading…");setTimeout(()=>location.reload(),1200);return}}catch(x){}setTimeout(tick,10000)};setTimeout(tick,500)}
/* ---------- PWA: service worker + genuine install prompt ---------- */
if("serviceWorker"in navigator&&document.body.dataset.pwa==="1")addEventListener("load",()=>navigator.serviceWorker.register("/sw.js").catch(()=>{}));
let deferred=null;const standalone=matchMedia("(display-mode: standalone)").matches||navigator.standalone;
function installUI(){$$("[data-install]").forEach(b=>b.hidden=standalone||!deferred);$$("[data-installed]").forEach(b=>b.hidden=!standalone);
 $$("[data-install-help]").forEach(h=>{if(standalone||deferred){h.hidden=true;return}const ua=navigator.userAgent,ios=/iPhone|iPad|iPod/.test(ua),mac=/Macintosh/.test(ua)&&!/Chrome|Edg/.test(ua),ff=/Firefox/.test(ua);
  h.textContent=ios?"On iPhone/iPad: tap the Share button, then “Add to Home Screen”.":mac&&/Safari/.test(ua)?"In Safari: choose File → Add to Dock.":ff?"Firefox on desktop cannot install web apps. Open this site in Chrome or Edge to install it.":"Open your browser menu and choose “Install app” (Chrome/Edge: also look for the install icon in the address bar). If it is missing, make sure you are on HTTPS and the site is not already installed.";h.hidden=false})}
addEventListener("beforeinstallprompt",e=>{e.preventDefault();deferred=e;installUI()});addEventListener("appinstalled",()=>{deferred=null;toast("NEXORA CENTER was installed.");installUI()});
document.addEventListener("click",async e=>{const b=e.target.closest("[data-install]");if(!b||!deferred)return;deferred.prompt();const r=await deferred.userChoice;toast(r.outcome==="accepted"?"Installing…":"Install cancelled.");deferred=null;installUI()});
$$("[data-install-link]").forEach(a=>a.addEventListener("click",e=>{if(deferred){e.preventDefault();deferred.prompt()}}));
installUI();
})();
