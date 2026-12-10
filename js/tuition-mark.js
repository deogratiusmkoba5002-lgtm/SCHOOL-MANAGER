/* DrDemic Tuition: red-pen marking (tick/cross drag & drop, per-question marks, running total) */
const RED="#d00000";
const tickSVG=`<svg width="44" height="44" viewBox="0 0 48 48"><polyline points="6,26 19,40 43,7" fill="none" stroke="${RED}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const crossSVG=`<svg width="44" height="44" viewBox="0 0 48 48"><g stroke="${RED}" stroke-width="6" stroke-linecap="round"><line x1="9" y1="9" x2="39" y2="39"/><line x1="39" y1="9" x2="9" y2="39"/></g></svg>`;
const PEN=`color:${RED};font:700 1.2rem 'Comic Sans MS',cursive`;
let MK=null;

async function openMarker(subId,onClose){
  const r=await api(`/submissions/${subId}/paper`);if(!r.ok)return toast(r.error);
  const A=r.annotations||{};
  MK={id:subId,r,edit:!!r.editable,onClose,n:0,
      items:(A.items||[]).map(i=>({...i,id:0})),
      tot:Object.assign({x:78,y:2,hidden:false,pct:false,manual:null},A.total||{})};
  MK.items.forEach(i=>i.id=++MK.n);
  const content=r.is_image?`<img src="${U(`/submissions/${subId}/file`)}" draggable="false" style="width:100%;display:block;user-select:none;-webkit-user-drag:none">`
    :r.is_pdf?`<div id="mk-pdf" class="muted" style="padding:28px">Loading PDF…</div>`
    :`<div style="padding:28px;white-space:pre-wrap;font-size:1.05rem;min-height:300px">${esc(r.body||"")||'<span class="muted">(no typed answer)</span>'}</div>`
     +(r.has_file?`<div style="padding:0 28px 20px"><a href="${U(`/submissions/${subId}/file`)}" target="_blank">📎 ${esc(r.file_name)}</a>
       <div class="muted">Only images and PDFs can be marked on. Ask the student to submit a PDF or photos of the work for ticks and crosses.</div></div>`:"");

  const pal=MK.edit?`<span class="mk-pal" data-t="tick" title="Drag onto the paper" style="cursor:grab;background:#fff;border-radius:8px;touch-action:none">${tickSVG}</span>
      <span class="mk-pal" data-t="cross" title="Drag onto the paper" style="cursor:grab;background:#fff;border-radius:8px;touch-action:none">${crossSVG}</span>`:"";
  const btns=MK.edit?`<button class="alt" id="mk-show" style="display:none" onclick="mkHide(false)">Show total</button>
      <button class="alt" onclick="mkSave(false)">Save draft</button><button class="pri" style="background:#2f6b45" onclick="mkSave(true)">Save &amp; return to student</button>`:"";
  const o=document.createElement("div");o.id="mk";
  o.style.cssText="position:fixed;inset:0;z-index:100;background:var(--sand2);overflow:auto";
  o.innerHTML=`<div style="position:sticky;top:0;z-index:5;background:var(--g);color:#fff;padding:8px 12px;display:flex;gap:10px;flex-wrap:wrap;align-items:center">
  <b>${esc(r.title)}</b>${pal}<span class="sp"></span>${btns}<button class="alt" onclick="mkDownload()">⬇ Download</button><button class="alt" onclick="mkClose()">Close</button></div>
    <div id="mk-paper" style="position:relative;max-width:820px;margin:16px auto;background:#fff;box-shadow:0 4px 20px rgba(0,0,0,.2)">${content}
      <div id="mk-layer" style="position:absolute;inset:0;pointer-events:none"></div></div>`;
  document.body.appendChild(o);
  document.body.style.overflow="hidden";
  if(r.is_pdf) mkLoadPdf(subId);  
  mkRender();
  if(MK.edit){
    o.querySelectorAll(".mk-pal").forEach(p=>p.addEventListener("pointerdown",e=>mkPalDrag(e,p.dataset.t)));
    const L=$("mk-layer");
    L.addEventListener("pointerdown",e=>{const s=e.target.closest(".mk-sym");if(s)mkItemDrag(e,+s.parentElement.dataset.id);
      const g=e.target.closest(".mk-grip");if(g)mkTotDrag(e);});
    L.addEventListener("input",e=>{if(!e.target.classList.contains("mk-in"))return;
      const it=MK.items.find(i=>i.id===+e.target.parentElement.dataset.id);const v=e.target.value;
      it.m=v===""?null:Math.min(Math.max(parseFloat(v)||0,0),99.99);mkRefresh();});
    L.addEventListener("click",e=>{const b=e.target.closest(".mk-del");if(!b)return;
      MK.items=MK.items.filter(i=>i.id!==+b.parentElement.dataset.id);mkRender();});
  }
}
function mkPdfLib(){
  if(window.pdfjsLib) return Promise.resolve();
  return new Promise((ok,bad)=>{
    const s=document.createElement("script");
    s.src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js";
    s.onload=()=>{pdfjsLib.GlobalWorkerOptions.workerSrc="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";ok();};
    s.onerror=()=>bad(new Error("pdf.js failed to load"));
    document.head.appendChild(s);
  });
}
async function mkLoadPdf(subId){
  const box=$("mk-pdf");
  try{
    await mkPdfLib();
    const pdf=await pdfjsLib.getDocument(U(`/submissions/${subId}/file`)).promise;
    const W=$("mk-paper").clientWidth, dpr=Math.min(window.devicePixelRatio||1,2);
    box.innerHTML="";box.style.padding="0";
    for(let n=1;n<=pdf.numPages;n++){
      const page=await pdf.getPage(n);
      const sc=W/page.getViewport({scale:1}).width*dpr, vp=page.getViewport({scale:sc});
      const c=document.createElement("canvas");c.width=vp.width;c.height=vp.height;
      c.style.cssText="display:block;width:100%;box-shadow:0 -1px 0 #bbb";
      box.appendChild(c);
      await page.render({canvasContext:c.getContext("2d"),viewport:vp}).promise;
    }
  }catch(e){
    const b=$("mk-pdf"); if(b) b.textContent="Could not display this PDF. Ask the student to re-export it and submit again.";
  }
}
function mkClose(){const cb=MK&&MK.onClose;const o=$("mk");if(o)o.remove();document.body.style.overflow="";MK=null;if(cb)cb();}
const mkSum=()=>Math.round(MK.items.reduce((s,i)=>s+(i.m||0),0)*100)/100;
const mkVal=()=>MK.tot.manual!=null?MK.tot.manual:mkSum();

/* ── download marked paper (browser "Save as PDF") ── */
(function(){
  if(document.getElementById("mk-print-css"))return;
  const st=document.createElement("style");st.id="mk-print-css";
  st.textContent=`@media print{
    body{overflow:visible!important;background:#fff!important}
    body>*:not(#mk){display:none!important}
    #mk{position:static!important;overflow:visible!important;background:#fff!important}
    #mk>div:first-child{display:none!important}
    #mk-paper{box-shadow:none!important;margin:0 auto!important;max-width:100%!important}
    #mk-paper img,#mk-paper canvas{max-width:100%!important}
    #mk-layer *{-webkit-print-color-adjust:exact;print-color-adjust:exact}
    .mk-del,.mk-grip{display:none!important}
  }`;
  document.head.appendChild(st);
})();
function mkDownload(){
  if(!MK)return;
  if(MK.r.is_pdf&&document.querySelector("#mk-pdf")&&!document.querySelector("#mk-pdf canvas"))
    return toast("The paper is still loading. Try again in a moment.");
  const old=document.title;
  document.title=(MK.r.title||"Marked work").replace(/[^\w -]/g,"_");
  const restore=()=>{document.title=old;window.removeEventListener("afterprint",restore);};
  window.addEventListener("afterprint",restore);
  toast("In the print window, choose 'Save as PDF'");
  setTimeout(()=>window.print(),400);
}

function mkRender(){
  const L=$("mk-layer");L.innerHTML="";
  MK.items.forEach(it=>{
    const w=document.createElement("div");w.dataset.id=it.id;
    w.style.cssText=`position:absolute;left:${it.x}%;top:${it.y}%;transform:translate(-22px,-22px);display:flex;align-items:center;gap:2px;pointer-events:auto`;
    w.innerHTML=`<span class="mk-sym" style="cursor:${MK.edit?"grab":"default"};touch-action:none;line-height:0">${it.t==="tick"?tickSVG:crossSVG}</span>`
      +(MK.edit?`<input class="mk-in" type="number" min="0" max="99.99" step="0.5" placeholder="" value="${it.m==null?"":it.m}" style="width:58px;padding:2px 4px;border:1.5px solid ${RED};border-radius:6px;background:rgba(255,255,255,.9);${PEN}">
         <button class="mk-del" title="Remove" style="padding:0 6px;border:none;background:none;color:${RED};font-size:1.2rem">×</button>`
        :(it.m!=null?`<span style="${PEN}">${it.m}</span>`:""));
    L.appendChild(w);
  });
  const t=MK.tot,hidden=t.hidden;
  if(MK.edit&&$("mk-show"))$("mk-show").style.display=hidden?"inline-block":"none";
  if(!hidden){
    const b=document.createElement("div");b.id="mk-tot";
    b.style.cssText=`position:absolute;left:${t.x}%;top:${t.y}%;pointer-events:auto;background:rgba(255,255,255,.92);border:2px solid ${RED};border-radius:10px;padding:4px 8px;display:flex;align-items:center;gap:4px;${PEN}`;
    const ib=(a,tt,f)=>`<button title="${tt}" onclick="${f}" style="padding:0 5px;border:none;background:none;color:${RED};font-size:1rem">${a}</button>`;
    b.innerHTML=(MK.edit?`<span class="mk-grip" title="Drag to move" style="cursor:grab;touch-action:none">⠿</span>`:"")
      +`Total: <input id="mk-tv" readonly value="${mkVal()}" style="width:70px;padding:2px 4px;border:1.5px solid ${RED};border-radius:6px;background:#fff;${PEN}" onchange="mkManual(this.value)">`
      +`<span id="mk-pc" style="display:${t.pct?"inline":"none"}">%</span>`
      +(MK.edit?ib("✎","Edit total manually","mkEditTot()")+ib("%","Show / hide the % sign","mkPct()")+ib("↺","Back to automatic sum","mkAuto()")+ib("👁","Hide total","mkHide(true)"):"");
    L.appendChild(b);
  }
}
function mkRefresh(){const e=$("mk-tv");if(e&&MK.tot.manual==null)e.value=mkSum();}
function mkEditTot(){
  if(!confirm("Change the total manually? It will stop following the question marks until you press ↺."))return;
  const e=$("mk-tv");e.readOnly=false;e.focus();e.select();}
function mkManual(v){const n=parseFloat(v);if(isNaN(n)||n<0){toast("Enter a valid number");return mkRender();}
  MK.tot.manual=n;$("mk-tv").readOnly=true;}
function mkAuto(){MK.tot.manual=null;mkRender();}
function mkPct(){MK.tot.pct=!MK.tot.pct;mkRender();}
function mkHide(h){MK.tot.hidden=h;mkRender();}

/* dragging (pointer events so it also works on phones/tablets) */
function mkPos(ev){const R=$("mk-paper").getBoundingClientRect();
  return {x:Math.min(Math.max((ev.clientX-R.left)/R.width*100,0),100),y:Math.min(Math.max((ev.clientY-R.top)/R.height*100,0),100),
          inside:ev.clientX>=R.left&&ev.clientX<=R.right&&ev.clientY>=R.top&&ev.clientY<=R.bottom};}
function mkTrack(e,move,end){e.preventDefault();
  const mv=ev=>move(ev),up=ev=>{window.removeEventListener("pointermove",mv);window.removeEventListener("pointerup",up);end(ev);};
  window.addEventListener("pointermove",mv);window.addEventListener("pointerup",up);}
function mkPalDrag(e,type){
  const g=document.createElement("div");g.innerHTML=type==="tick"?tickSVG:crossSVG;
  g.style.cssText="position:fixed;z-index:200;pointer-events:none;transform:translate(-22px,-22px)";document.body.appendChild(g);
  const at=ev=>{g.style.left=ev.clientX+"px";g.style.top=ev.clientY+"px";};at(e);
  mkTrack(e,at,ev=>{g.remove();const p=mkPos(ev);if(!p.inside)return;
    const it={id:++MK.n,t:type,x:p.x,y:p.y,m:null};MK.items.push(it);mkRender();
    const inp=document.querySelector(`#mk-layer [data-id="${it.id}"] .mk-in`);if(inp)inp.focus();});
}
function mkItemDrag(e,id){const it=MK.items.find(i=>i.id===id),w=e.target.closest("[data-id]");
  mkTrack(e,ev=>{const p=mkPos(ev);it.x=p.x;it.y=p.y;w.style.left=p.x+"%";w.style.top=p.y+"%";},()=>{});}
function mkTotDrag(e){const b=$("mk-tot");
  mkTrack(e,ev=>{const p=mkPos(ev);MK.tot.x=Math.min(p.x,85);MK.tot.y=p.y;b.style.left=MK.tot.x+"%";b.style.top=MK.tot.y+"%";},()=>{});}

async function mkSave(finish){
  if(finish&&!confirm("Return this marked work to the student? They will see the ticks, crosses and total."))return;
  const body={finish,annotations:{items:MK.items.map(({t,x,y,m})=>({t,x,y,m})),total:MK.tot}};
  const r=await api(`/submissions/${MK.id}/annotate`,"POST",body);
  if(!r.ok)return toast(r.error);
  toast(finish?`Returned to student (${r.score})`:"Draft saved");
  if(finish)mkClose();
}

/* ── teacher: submissions list now has a "Mark on paper" button ── */
window.viewSubs=async function(id){
  const r=await api(`/assignments/${id}/submissions`);if(!r.ok)return toast(r.error);
  $("subs-"+id).innerHTML=r.rows.map(x=>{const s=x.sub;return `<div style="border-top:1px solid #E8EAF6;padding:8px 0"><b>${esc(x.name)}</b> ${!s?'<span class="badge warn">Not submitted</span>':s.late?'<span class="badge warn">Late</span>':""} ${s&&s.score!=null?`<span class="badge on">${s.score}/${r.max_score}</span>`:""}
    ${s?`<p>${esc(s.body)}</p>${s.file_name?`<a href="${U(`/submissions/${s.id}/file`)}" target="_blank">📎 ${esc(s.file_name)}</a>`:""}
    <div class="row" style="margin-top:6px"><button class="pri" onclick="openMarker(${s.id},()=>viewSubs(${id}))">✏️ Mark on paper</button>
    <input id="sc-${s.id}" type="number" placeholder="Score /${r.max_score}" value="${s.score??""}" style="max-width:130px">
    <input id="fb-${s.id}" placeholder="Feedback / corrections" value="${esc(s.feedback)}"><button onclick="markSub(${s.id},${id})">Save score</button></div>`:""}</div>`}).join("");
};

/* ── student: "Marked work" panel on Assignments / Exams tab ── */
const _tabAssign0=window.tabAssign;
window.tabAssign=async function(kind){
  await _tabAssign0(kind);
  if(me.role!=="student")return;
  const r=await api(`/courses/${CUR.id}/assignments`);
  const done=(r.assignments||[]).filter(a=>(a.kind||"assignment")===kind&&a.mine&&a.mine.score!=null);
  if(!done.length)return;
  $("tab").insertAdjacentHTML("afterbegin",`<div class="panel"><h3>Marked work</h3>${done.map(a=>
    `<div class="row"><b>${esc(a.title)}</b><span class="badge on">${a.mine.score}/${a.max_score}</span>
     <button class="pri" onclick="openMarker(${a.mine.id})">View marked paper</button></div>`).join("")}</div>`);
};