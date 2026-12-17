(()=>{
"use strict";
const $=(s,n=document)=>n.querySelector(s), all=(s,n=document)=>Array.from(n.querySelectorAll(s));
const node=(t,text)=>{const e=document.createElement(t);if(text!==undefined)e.textContent=text;return e};
function glyph(name){
 const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),use=document.createElementNS(ns,'use');
 svg.classList.add('ic');svg.setAttribute('aria-hidden','true');use.setAttribute('href','#i-'+name);svg.append(use);return svg
}
all('[data-demo]').forEach(t=>t.onclick=()=>{
 all('[data-demo]').forEach(b=>b.setAttribute('aria-pressed',b===t));
 all('[data-scene]').forEach(p=>p.hidden=p.dataset.scene!==t.dataset.demo)
});
if(!$('.app .top'))return;
const csrf=$('meta[name=csrf]').content;
async function api(url,body,signal){
 const init=body?{method:'POST',body,headers:{'X-CSRF-Token':csrf}}:{signal};
 const response=await fetch(url,init);
 if(response.redirected||!response.headers.get('content-type')?.includes('application/json'))throw Error('Unable to access this item. Refresh and sign in again.');
 const data=await response.json();
 if(!response.ok)throw Error(data.error||'Could not complete your request.');
 return data
}
const search=$('.top input[name=q]'), instant=$('#instant');
let timer,apiCall,cursor=-1;
const hide=()=>{apiCall?.abort();clearTimeout(timer);instant.hidden=true;cursor=-1;search.setAttribute('aria-expanded','false')};
function result(icon,title,label,href){
 const link=node('a');link.href=href;
 link.append(glyph(icon),node('span',title),node('small',label));instant.append(link)
}
function suggest(){
 hide();instant.replaceChildren();
 const q=search.value.trim();
 instant.append(node('b',q?'Matches':'Quick access'));
 if(!q){
  result('image','Gallery','Media','/gallery');
  result('layers','Collections','Organize','/collections');
  result('cloud','Backup & restore','Tools','/backups')
 }
 instant.hidden=false;search.setAttribute('aria-expanded','true');
 timer=setTimeout(async()=>{
  const controller=new AbortController();apiCall=controller;
  try{
   const {results}=await api('/studio/find?q='+encodeURIComponent(q),null,controller.signal);
   if(controller.signal.aborted)return;
   if(!q&&results.length)instant.append(node('b','Recently added'));
   results.forEach(r=>result(...r));
   if(q)result('search','Search all files and notes','Enter','/files?view=files&q='+encodeURIComponent(q))
  }catch(err){if(!controller.signal.aborted)instant.append(node('small','Press Enter for full search'))}
 },150)
}
search.setAttribute('aria-controls','instant');
search.addEventListener('focus',suggest);search.addEventListener('input',suggest);
search.addEventListener('keydown',e=>{
 if(e.key==='Escape')hide();
 const links=all('a',instant);
 if(!links.length||instant.hidden)return;
 if(e.key==='Enter'&&cursor>=0){e.preventDefault();links[cursor].click()}
 if(['ArrowUp','ArrowDown'].includes(e.key)){
  e.preventDefault();
  cursor=cursor===-1?(e.key==='ArrowDown'?0:links.length-1):(cursor+links.length+(e.key==='ArrowDown'?1:-1))%links.length;
  links.forEach((a,i)=>a.classList.toggle('now',i===cursor));links[cursor].scrollIntoView({block:'nearest'})
 }
});
document.addEventListener('click',e=>{if(!e.target.closest('.top .search'))hide()});
document.addEventListener('focusin',e=>{if(!e.target.closest('.top .search'))hide()});
const info=$('#file-info'),picker=$('#set-picker'),pickForm=$('#set-form'),members=$('#memberships'),note=$('#memo');
const showError=(d,m)=>{$('.respond',d).textContent=m};
let ids=[],fileId;
async function details(id){
 fileId=id;
 showError(info,'Loading…');$('#info-box').hidden=true;
 if(!info.open)info.showModal();
 try{
  const data=await api('/studio/item/'+id);
  if(fileId!==id)return;
  for(const key of ['name','size','created','modified','path'])$('#info-'+key).textContent=data[key];
  $('#info-path').href='/files'+(data.folder?'?folder='+data.folder:'');
  $('#info-dl').href='/file/'+id+'/download';note.value=data.note;
  memberships(data.sets);showError(info,'');$('#info-box').hidden=false;
 }catch(err){showError(info,err.message)}
}
function memberships(sets){
 members.replaceChildren();
 if(!sets.length)members.append(node('small','No collections yet'));
 for(const c of sets){
  const a=node('a',c.name);a.href='/files?view=files&collection='+c.id;members.append(a)
 }
}
$('#note-form').onsubmit=async e=>{
 e.preventDefault();
 try{await api('/studio/item/'+fileId,new URLSearchParams({note:note.value}));showError(info,'Note saved.')}
 catch(err){showError(info,err.message)}
 finally{$('button',e.target).classList.remove('is-loading')}
};
function selected(){return all('#drive .item.sel').map(it=>it.dataset.id).filter(Boolean)}
async function collect(list){
 ids=list;
 if(!ids.length)return;
 showError(picker,'');pickForm.reset();
 $('#selected-count').textContent=ids.length+' selected';
 const sel=$('#choose-set');sel.replaceChildren(new Option('Choose a collection',''));
 picker.showModal();
 try{
  const data=await api('/studio/options');
  data.sets.forEach(c=>sel.add(new Option(c.name,c.id)));
  if(!data.sets.length)$('#new-set').focus()
 }catch(err){showError(picker,err.message)}
}
$('#info-add').onclick=()=>collect([fileId]);
pickForm.onsubmit=async e=>{
 e.preventDefault();
 const data=new FormData(pickForm);ids.forEach(id=>data.append('ids',id));
 try{
  const resp=await api('/collections/add',data);
  picker.close();
  if(info.open){memberships((await api('/studio/item/'+fileId)).sets);showError(info,'Collection updated.')}
  else location.assign('/files?view=files&collection='+resp.cid)
 }catch(err){showError(picker.open?picker:info,err.message)}
 finally{$('button',pickForm).classList.remove('is-loading')}
};
all('[data-info]').forEach(b=>b.onclick=()=>details(b.dataset.info));
all('[data-collect]').forEach(b=>b.onclick=()=>collect(selected()));
all('[data-remove-set]').forEach(b=>b.onclick=async()=>{
 const data=new URLSearchParams({action:'remove',cid:b.dataset.removeSet});selected().forEach(id=>data.append('ids',id));
 try{await api('/collections/add',data);location.reload()}catch(e){alert(e.message)}
});
window.Nexora={details,collect};
let choices;
all('.relocate, [data-open="#batch"]').forEach(b=>b.addEventListener('click',async()=>{
 const panel=$(b.dataset.open),list=$('select',panel),save=$('form .btn-primary',panel);
 save.disabled=true;
 list.disabled=true;
 try{
  choices=choices||await api('/studio/destinations');
  list.replaceChildren(new Option('My Drive',''));
  choices.folders.forEach(d=>{
   if(String(d.id)!==b.dataset.id)list.add(new Option(d.name+' · #'+d.id,d.id))
  });
  list.value=b.dataset.parent||'';
  list.disabled=false;save.disabled=false;
 }catch(err){panel.close();alert(err.message)}
}));
const bar=$('.gallerybar');
if(bar)bar.onchange=()=>bar.requestSubmit($('.chosen',bar));
const zip=$('#restore [type=file]');
if(zip)zip.onchange=()=>zip.setCustomValidity(zip.files[0]?.size>=Number(zip.dataset.max)?'This ZIP exceeds your server request limit.':'');
})();
