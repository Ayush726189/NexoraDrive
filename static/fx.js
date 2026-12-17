/* Visual effects: parallax + canvas particles. Canvases never capture pointer events; skipped for reduced-motion. */
(()=>{
const el=document.getElementById("fx-config");if(!el)return;let cfg;try{cfg=JSON.parse(el.textContent)}catch(e){return}
const reduce=matchMedia("(prefers-reduced-motion: reduce)").matches||document.body.dataset.anim==="off";if(reduce)return;
if(document.body.dataset.cursor==="glow"){let raf=0;addEventListener("pointermove",ev=>{if(raf)return;raf=requestAnimationFrame(()=>{document.documentElement.style.setProperty("--pointer-x",ev.clientX+"px");document.documentElement.style.setProperty("--pointer-y",ev.clientY+"px");raf=0})},{passive:true})}
if(cfg.parallax){const els=[...document.querySelectorAll("[data-parallax]")];let t=false;addEventListener("scroll",()=>{if(t)return;t=true;requestAnimationFrame(()=>{els.forEach(e=>e.style.transform=`translateY(${scrollY*parseFloat(e.dataset.parallax)}px)`);t=false})},{passive:true})}
const R=Math.random,TAU=Math.PI*2,lowPower=matchMedia("(max-width:600px)").matches||(navigator.hardwareConcurrency&&navigator.hardwareConcurrency<=4)||(navigator.connection&&navigator.connection.saveData);
function shape(c,s,x,y,r,rot){c.beginPath();
 if(s==="circle"){c.arc(x,y,r,0,TAU)}else if(s==="square"){c.save();c.translate(x,y);c.rotate(rot);c.rect(-r,-r,r*2,r*2);c.restore()}
 else if(s==="triangle"){for(let i=0;i<3;i++){const a=rot+i*TAU/3-Math.PI/2;c[i?"lineTo":"moveTo"](x+Math.cos(a)*r*1.2,y+Math.sin(a)*r*1.2)}c.closePath()}
 else{for(let i=0;i<10;i++){const a=rot+i*Math.PI/5-Math.PI/2,rr=i%2?r*.45:r*1.2;c[i?"lineTo":"moveTo"](x+Math.cos(a)*rr,y+Math.sin(a)*rr)}c.closePath()}c.fill()}
function make(e,host,site){
 const cv=document.createElement("canvas");cv.className="fxc"+(site?" fxsite":"");cv.setAttribute("aria-hidden","true");host.appendChild(cv);const c=cv.getContext("2d");
 let W=0,H=0,vis=true,t0=performance.now(),last=t0,P=[];const dpr=Math.min(devicePixelRatio||1,1.5);
 const DIR={down:[0,1],up:[0,-1],left:[-1,0],right:[1,0]},sp=+e.speed||1,col=e.color||"#8fb4ff";
 function size(){const r=site?{width:innerWidth,height:innerHeight}:host.getBoundingClientRect();W=Math.max(1,r.width);H=Math.max(1,r.height);cv.width=W*dpr;cv.height=H*dpr;c.setTransform(dpr,0,0,dpr,0,0)}
 function init(){size();const n=Math.min(e.type==="glow"?8:(lowPower?80:160),Math.round((+e.count||30)*(lowPower?.25:.65)));P=[];
  for(let i=0;i<n;i++){const d=DIR[e.direction]||(()=>{const a=R()*TAU;return[Math.cos(a),Math.sin(a)]})(),ty=e.type;
   let k=ty==="falling"?1+R()*1.2:ty==="snow"?.4+R()*.8:ty==="dots"?.05:ty==="stars"?0:ty==="glow"?.1:ty==="bubbles"?-.35:.3;
   if(ty==="snow"&&!DIR[e.direction]){d[0]=0;d[1]=1}if(ty==="falling"&&!DIR[e.direction]){d[0]=0;d[1]=1}
   P.push({x:R()*W,y:R()*H,r:(+e.size||3)*(ty==="glow"?8+R()*8:.5+R()*.9),a:(+e.opacity||.5)*(.4+.6*R()),vx:d[0]*sp*k,vy:d[1]*sp*k,ph:R()*TAU,rot:R()*TAU,vr:(R()-.5)*.03*sp})}}
 function frame(now){requestAnimationFrame(frame);const dt=Math.min(3,(now-last)/16.7);last=now;if(document.hidden||!vis||now-t0<(+e.delay||0)*1000)return;
  const fade=Math.min(1,(now-t0-(+e.delay||0)*1000)/Math.max(500,(+e.duration||1)*250)),T=now/1000,per=Math.max(.5,+e.duration||4);c.clearRect(0,0,W,H);c.fillStyle=col;
  for(const p of P){const ty=e.type;p.x+=p.vx*dt;p.y+=p.vy*dt+(ty==="snow"?0:0);if(ty==="snow"||ty==="bubbles")p.x+=Math.sin(T+p.ph)*.35*dt;p.rot+=p.vr*dt;
   if(p.x<-20)p.x=W+20;else if(p.x>W+20)p.x=-20;if(p.y<-20)p.y=H+20;else if(p.y>H+20)p.y=-20;
   let a=p.a*fade;if(ty==="stars"||ty==="dots"||ty==="bubbles")a*=.55+.45*Math.sin(T*TAU/per+p.ph);c.globalAlpha=Math.max(0,a);
   if(ty==="glow"){const g=c.createRadialGradient(p.x,p.y,0,p.x,p.y,p.r);g.addColorStop(0,col);g.addColorStop(1,"transparent");c.fillStyle=g;c.beginPath();c.arc(p.x,p.y,p.r,0,TAU);c.fill();c.fillStyle=col}
   else if(ty==="bubbles"){c.strokeStyle=col;c.lineWidth=Math.max(1,p.r*.12);c.beginPath();c.arc(p.x,p.y,p.r*1.5,0,TAU);c.stroke();c.fillStyle=col}else shape(c,ty==="stars"?(e.shape==="circle"?"star":e.shape):e.shape,p.x,p.y,p.r,p.rot)}c.globalAlpha=1}
 init();addEventListener("resize",()=>{size();init()});
 if(!site&&"IntersectionObserver"in window)new IntersectionObserver(es=>{vis=es[0].isIntersecting}).observe(host);
 requestAnimationFrame(frame)}
(cfg.effects||[]).filter(e=>e.enabled).forEach(e=>String(e.target||"site").split(",").forEach(t=>{if(t==="site")make(e,document.body,true);else{const h=document.querySelector(`[data-sid="${CSS.escape(t)}"]`);h&&make(e,h,false)}}));
})();
