(()=>{
 const $=s=>document.querySelector(s),all=s=>[...document.querySelectorAll(s)],root=document.documentElement;
 const themeKey='nexora_admin_theme',media=matchMedia('(max-width:960px)');
 function resize(){
   document.body.classList.remove('side-open','collapsed');
   $('.admin-top [data-toggle]').dataset.toggle=media.matches?'side-open':'collapsed';
 }
 resize();media.addEventListener('change',resize);
 document.addEventListener('keydown',e=>{if(e.key==='Escape')document.body.classList.remove('side-open')});
 try{const t=localStorage.getItem(themeKey);if(t==='dark'||t==='light')root.dataset.adminTheme=t}catch{}
 $('#admin-theme-btn').onclick=()=>{const t=root.dataset.adminTheme==='light'?'dark':'light';root.dataset.adminTheme=t;try{localStorage.setItem(themeKey,t)}catch{}};
 all('.toast').forEach((t,i)=>{t.style.top=74+i*64+'px';setTimeout(()=>t.remove(),5800)});
 const filter=$('#tool-filter');
 function matchTools(){
   const term=filter.value.trim().toLowerCase();
   const links=all('a.nav');
   links.forEach(a=>a.hidden=!a.textContent.toLowerCase().includes(term));
   all('small.sec').forEach(h=>{let a=h.nextElementSibling;while(a&&a.matches('a.nav[hidden]'))a=a.nextElementSibling;h.hidden=!a?.matches('a.nav')});
   $('#no-tool').hidden=links.some(a=>!a.hidden);
 }
 filter.addEventListener('input',matchTools);matchTools();
 $('#metric')?.addEventListener('change',e=>all('[data-chart]').forEach(c=>c.hidden=c.dataset.chart!==e.target.value));
 all('.admin-content table').forEach(t=>{
  const box=document.createElement('div');box.className='table-scroll';t.before(box);box.append(t)
 });
})();
