(()=>{const list=document.getElementById("seclist");if(list){let drag=null;
 list.addEventListener("pointerdown",e=>{const h=e.target.closest(".handle");if(h)h.closest("li").draggable=true});
 list.addEventListener("dragstart",e=>{drag=e.target.closest("li");if(!drag)return;e.dataTransfer.effectAllowed="move";e.dataTransfer.setData("text/plain",drag.dataset.id);drag.classList.add("over")});
 list.addEventListener("dragover",e=>{if(!drag)return;e.preventDefault();const li=e.target.closest("li");if(li&&li!==drag){const r=li.getBoundingClientRect();li.parentNode.insertBefore(drag,e.clientY-r.top>r.height/2?li.nextSibling:li)}});
 list.addEventListener("drop",e=>{if(!drag)return;e.preventDefault();document.getElementById("order-val").value=[...list.children].map(x=>x.dataset.id).join(",");document.getElementById("order-form").submit()});
 list.addEventListener("dragend",()=>{if(drag){drag.classList.remove("over");drag.draggable=false;drag=null}})}
const r=document.getElementById("prev-refresh");if(r)r.addEventListener("click",e=>{e.preventDefault();const f=document.getElementById("prev");f.src=f.src})})();
