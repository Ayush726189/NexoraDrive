(() => {
 const $ = s => document.querySelector(s), all = s => Array.from(document.querySelectorAll(s));
 const tour = $('#tour');
 if (tour) {
   const frames = all('[data-frame]');
   let index=0,timer;
   function show(n){
     clearTimeout(timer);
     index=Math.max(0,Math.min(frames.length-1,n));
     frames.forEach((el,i)=>el.hidden=i!==index);
     $('[data-step="-1"]').disabled=!index;
     $('[data-step="1"]').hidden=index===frames.length-1;
     $('#tour-finish').hidden=index!==frames.length-1;
     $('#tour-count').textContent=(index+1)+' / '+frames.length;
     if(index<frames.length-1 && !matchMedia('(prefers-reduced-motion: reduce)').matches)
       timer=setTimeout(()=>show(index+1),6000);
   }
   $('[data-open="#tour"]').onclick=()=>show(0);
   all('[data-step]').forEach(button=>button.onclick=()=>show(index+Number(button.dataset.step)));
   tour.addEventListener('close',()=>clearTimeout(timer));
 }
 if ($('#cf')) {
   const validate=()=>$('#cf').setCustomValidity($('#pw').value!==$('#cf').value?'Passwords do not match.':'');
   $('#pw').addEventListener('input',validate);$('#cf').addEventListener('input',validate);
   const explain=()=>$('[data-plan-help]').hidden=$('#plan').value==='FREE';
   $('#plan').addEventListener('change',explain);explain();
 }
 const video=$('.hero-video');
 if(video && (matchMedia('(prefers-reduced-motion:reduce)').matches || (video.dataset.desktopOnly && innerWidth<901))){
   video.pause();video.closest('.hero-video-wrap').hidden=true;
 }
 function track(id,kind){
   fetch('/ad/'+id+'/ping',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':$('meta[name=csrf]').content},body:JSON.stringify({kind})}).catch(()=>{});
 }
 all('.ad-card[data-ad]').forEach(el=>track(el.dataset.ad,'impression'));
 all('video[data-ad-video]').forEach(el=>el.addEventListener('play',()=>track(el.dataset.adVideo,'play'),{once:true}));
 addEventListener('pageshow',()=>all('.btn.is-loading').forEach(b=>b.classList.remove('is-loading')));
 addEventListener('keydown',e=>{if(e.key==='Escape')document.body.classList.remove('nav-open')});
})();

(()=>{
 const $=s=>document.querySelector(s),html=document.documentElement;
 if(!$('.app .top .mode'))return;
 const focus=()=>$('.top input[name=q]').focus();
 $('.top .key').onclick=focus;
 document.addEventListener('keydown',e=>{
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'&&!$('dialog[open]')){e.preventDefault();focus()}
  if(e.key==='Escape')document.body.classList.remove('nav-open');
  if(e.target.matches('.item .open[role=button]')&&['Enter',' '].includes(e.key)){e.preventDefault();e.target.click()}
 });
 const key='nx_workspace_theme';
 try{const t=localStorage.getItem(key);if(['light','dark'].includes(t))html.dataset.theme=t}catch{}
 $('.mode').onclick=()=>{html.dataset.theme=html.dataset.theme==='light'?'dark':'light';try{localStorage.setItem(key,html.dataset.theme)}catch{}};
 document.querySelectorAll('.side a').forEach(a=>{a.title=a.textContent.trim();a.setAttribute('aria-label',a.title);if(a.matches('.on'))a.setAttribute('aria-current','page')});
 document.addEventListener('click',e=>{if(!e.target.closest('.side,[data-toggle]'))document.body.classList.remove('nav-open')});
})();
