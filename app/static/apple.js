"use strict";
/* Estensioni UI: applica ai simili (anteprima/annulla), Versa/Preleva, riallineamento flussi. */
(function(){
const q=(s,r=document)=>r.querySelector(s);
const money=(m,c)=>{try{return eur(m,c||"EUR")}catch(e){return (m/100).toFixed(2)+" "+(c||"EUR")}};
const esc=s=>E(String(s==null?"":s));
let undoTimer=null;

function undoBar(text,batchId){
  clearTimeout(undoTimer);
  let bar=q("#undo-bar");
  if(!bar){bar=document.createElement("div");bar.id="undo-bar";bar.setAttribute("role","status");document.body.appendChild(bar);}
  bar.innerHTML='<span></span><button type="button" class="link-btn" data-sim="undo">Annulla</button>';
  bar.firstChild.textContent=text;bar.dataset.batch=batchId;
  requestAnimationFrame(()=>bar.classList.add("show"));
  undoTimer=setTimeout(()=>bar.classList.remove("show"),12000);
}

async function openCardCycle(txId){
  try{
    const c=await api("/transactions/"+txId+"/card-cycle");
    const fmt=d=>d?new Date(d+"T12:00:00").toLocaleDateString("it-IT",{day:"2-digit",month:"short",year:"numeric"}):"";
    const top=Math.max(1,...c.by_category.map(x=>x.amount_minor));
    const cats=c.by_category.map(x=>'<div class="amex-cat"><span>'+esc(x.category)+'</span><strong>'+esc(money(-x.amount_minor,c.currency))+'</strong><i style="--w:'+Math.max(4,Math.round(100*x.amount_minor/top))+'%"></i></div>').join("");
    const names=S.categoryNames||[];
    const rows=c.items.map(i=>{
      const choices=[...new Set([...names,i.category])];
      return '<div class="amex-tx" data-tx="'+i.id+'"><span class="amex-date">'+esc(fmt(i.date))+'</span>'+
        '<span class="amex-main"><input class="amex-name" data-tx="'+i.id+'" maxlength="120" value="'+esc(i.display)+'" aria-label="Nome del movimento"><small>'+esc(String(i.description).replace(/\s+/g," ").trim())+'</small></span>'+
        '<select class="amex-cat-select tx-category-picker'+(i.category==="Da classificare"?" tx-unknown":"")+'" data-tx="'+i.id+'" aria-label="Categoria">'+choices.map(x=>'<option value="'+esc(x)+'"'+(x===i.category?" selected":"")+'>'+esc(x)+'</option>').join("")+'</select>'+
        '<span class="amex-amt">'+esc(money(i.amount_minor,i.currency))+'</span>'+
        '<button type="button" class="btn amex-detail" data-action="tx-detail" data-id="'+i.id+'">Dettagli</button></div>';
    }).join("");
    const ok=c.status==="exact"&&c.count;
    const html='<div class="amex-sheet" data-root="'+esc(txId)+'">'+
      '<div class="amex-hero"><div><small>Addebito in conto'+(c.bank?' · '+esc(fmt(c.bank.date)):'')+'</small><strong>'+esc(money(-c.amount_minor,c.currency))+'</strong></div>'+
      '<div><small>Movimenti'+(c.period_start?' dal '+esc(fmt(c.period_start))+' al '+esc(fmt(c.period_end)):'')+'</small><strong>'+(ok?c.count:"—")+'</strong></div></div>'+
      '<div class="amex-calc"><div><span>Somma dei '+c.count+' movimenti</span><strong>'+esc(money(-c.items_total_minor,c.currency))+'</strong></div>'+
        '<div><span>Addebito'+(c.bank?' in conto':' Amex')+'</span><strong>'+esc(money(-c.amount_minor,c.currency))+'</strong></div>'+
        '<div class="'+(c.items_total_minor===c.amount_minor&&ok?'amex-ok':'amex-bad')+'"><span>Differenza</span><strong>'+esc(money(c.amount_minor-c.items_total_minor,c.currency))+(ok&&c.items_total_minor===c.amount_minor?' ✓':'')+'</strong></div></div>'+
      (ok?'<p class="mini-note amex-ok">Verifica eseguita: i movimenti coincidono al centesimo con l’addebito. Contano per categoria; l’addebito unico non viene conteggiato due volte.</p>'
         :'<p class="mini-note">Non riesco a ricostruire con certezza quali movimenti compongono questo addebito (di solito manca una parte dell’estratto Amex). Importa l’estratto completo e premi «Ricollega American Express».</p>')+
      (cats?'<div class="amex-cats">'+cats+'</div>':'')+
      (rows?'<p class="mini-note">Puoi rinominare e riclassificare ogni movimento qui: le modifiche si salvano subito e vengono ricordate per gli acquisti simili.</p><div class="amex-list">'+rows+'</div>':'')+
      '<div class="form-foot"><button type="button" class="btn" data-action="close-modal">Chiudi</button>'+
      '<button type="button" class="btn" data-action="card-unlink" data-id="'+c.id+'">Collegamento errato? Scollega</button></div></div>';
    openModal("American Express · dettaglio addebito",html);
  }catch(e){toast(e.message,true);}
}
document.addEventListener("change",async ev=>{
  const t=ev.target;
  if(!(t.matches&&(t.matches(".amex-cat-select")||t.matches(".amex-name"))))return;
  const root=t.closest(".amex-sheet")?.dataset.root,id=t.dataset.tx;
  try{
    if(t.matches(".amex-cat-select")){
      const body={category:t.value,remember_category:true};
      try{await payload("/transactions/"+id,body,"PATCH");}
      catch(e){if(e.status!==422)throw e;await payload("/transactions/"+id,{category:t.value},"PATCH");}
      toast("Categoria aggiornata");
      await openCardCycle(root);
    }else{
      const v=t.value.trim();if(!v)return;
      await payload("/transactions/"+id+"/display-name",{display_name:v},"PUT");toast("Nome aggiornato");
    }
  }catch(e){toast(e.message,true);}
});
async function unlinkCardCycle(id,btnEl){
  btnEl.disabled=true;
  try{await api("/card-cycles/"+id,{method:"DELETE"});}catch(e){
    try{await payload("/card-cycles/"+id,{},"DELETE");}catch(e2){btnEl.disabled=false;toast(e2.message,true);return;}}
  closeModal();toast("Collegamento rimosso: i movimenti tornano come prima");if(S.tab==="transactions")navigate("transactions");
}
async function identifyOnline(id,btnEl){
  const old=btnEl.textContent;btnEl.disabled=true;btnEl.textContent="Cerco…";
  try{
    const r=await payload("/transactions/"+id+"/identify-web",{});
    const cats=r.categories||[];
    const conf=r.confidence>=0.7?"alta":r.confidence>=0.45?"media":"bassa";
    const html='<div class="sim-sheet idw" data-tx="'+id+'">'+
      '<p class="sim-lead">'+(r.source?'Fonte: <strong>'+esc(r.source)+'</strong> · affidabilità '+conf:'Nessun riscontro certo')+'</p>'+
      '<p class="mini-note">'+esc(r.reason||"")+(r.online===false?"":" · ricerca: «"+esc(r.query)+"»")+'</p>'+
      '<label class="stack">Nome riconosciuto<input id="idw-name" maxlength="120" value="'+esc(r.name)+'"></label>'+
      '<label class="stack">Categoria<select id="idw-cat"><option value="">Scegli una categoria</option>'+
      cats.filter(c=>c!=="Da classificare").map(c=>'<option value="'+esc(c)+'"'+(c===r.category?" selected":"")+'>'+esc(c)+'</option>').join("")+'</select></label>'+
      (r.category?'':'<p class="mini-note">Categoria non sicura: sceglila tu.</p>')+
      '<p class="mini-note">Controlla il risultato: può sbagliare. Puoi sempre annullare subito dopo.</p>'+
      '<div class="form-foot"><button type="button" class="btn" data-action="close-modal">Annulla</button>'+
      '<button type="button" class="btn primary" data-action="idw-apply" data-id="'+id+'">Applica a questo e a tutti gli '+r.similar_total+' movimenti simili</button></div></div>';
    openModal("Identifica online",html);
  }catch(e){toast(e.message,true);}
  finally{btnEl.disabled=false;btnEl.textContent=old;}
}
async function applyIdentified(btnEl){
  const id=btnEl.dataset.id,name=(q("#idw-name")?.value||"").trim(),cat=q("#idw-cat")?.value||"";
  if(!name||!cat){toast("Servono un nome e una categoria",true);return;}
  btnEl.disabled=true;
  try{
    await payload("/transactions/"+id+"/display-name",{display_name:name},"PUT");
    await payload("/transactions/"+id,{category:cat,remember_category:true,remember_name:true},"PATCH").catch(()=>payload("/transactions/"+id,{category:cat},"PATCH"));
    const ids=[];let n=0;
    for(const f of [{field:"name",value:name},{field:"category",value:cat}]){
      const r=await payload("/transactions/"+id+"/similar-apply",{...f,remember:true,include_manual:false});
      if(r.batch_id)ids.push(r.batch_id);n=Math.max(n,r.updated);}
    closeModal();undoBar("Rinominati e classificati "+(n+1)+" movimenti come «"+name+"»",ids.join(","));
    if(S.tab==="transactions")navigate("transactions");
  }catch(e){btnEl.disabled=false;toast(e.message,true);}
}
const _txDetail=window.transactionDetail||(typeof transactionDetail==="function"?transactionDetail:null);
if(_txDetail){window.transactionDetail=async function(id){
  const r=await _txDetail.apply(this,arguments);
  const host=q("#modal-content")||document.body;
  const b=document.createElement("button");b.type="button";b.className="btn accent";b.dataset.action="identify-web";b.dataset.id=id;b.textContent="Identifica online";
  (host.querySelector("form")||host).prepend(b);return r;};}

window.offerSimilar=async function(txId,changes){
  for(const ch of changes){
    let prev;
    try{prev=await payload("/transactions/"+txId+"/similar-preview",{field:ch.field,value:ch.value});}
    catch(e){continue}
    if(prev.generic||!prev.will_change)continue;
    const what=ch.field==="category"?"la categoria":"il nome";
    const rows=prev.examples.map(x=>'<label class="sim-row"><input type="checkbox" checked data-sim-id="'+x.id+'">'+
      '<span class="sim-main"><strong>'+esc(x.display)+'</strong><small>'+(x.loose?'simile · ':'')+''+esc(x.date)+(x.category?' · '+esc(x.category):'')+'</small></span>'+
      '<span class="sim-amt">'+esc(money(x.amount_minor,x.currency))+'</span></label>').join("");
    const html='<div class="sim-sheet" data-field="'+ch.field+'" data-tx="'+txId+'" data-value="'+esc(ch.value)+'">'+
      '<p class="sim-lead">In tutto lo storico ci sono altri <strong>'+prev.will_change+'</strong> movimenti simili'+(prev.loose_count?' ('+prev.loose_count+' con nome leggermente diverso, segnati «simile»)':'')+'. Vuoi impostare '+what+' <strong>'+esc(ch.value)+'</strong> anche su quelli?</p>'+
      '<div class="sim-list">'+rows+'</div>'+
      (prev.will_change>prev.examples.length?'<p class="mini-note">Mostrati i primi '+prev.examples.length+'; il resto segue la stessa regola.</p>':'')+
      (prev.skipped_manual?'<label class="check-row"><input type="checkbox" id="sim-manual"> Includi anche '+prev.skipped_manual+' già impostati a mano</label>':'')+
      '<label class="check-row"><input type="checkbox" id="sim-remember" checked> Ricorda per i prossimi movimenti simili</label>'+
      '<div class="form-foot"><button type="button" class="btn" data-sim="skip">Solo questo</button>'+
      '<button type="button" class="btn primary" data-sim="apply">Applica a '+prev.will_change+'</button></div></div>';
    openModal("Applica ai movimenti simili",html);
    await new Promise(res=>{window.__simDone=res;});
  }
};

document.addEventListener("click",ev=>{
  const tr=ev.target.closest("tr[data-card-tx]");
  if(tr&&!ev.target.closest("button,select,input,a,label"))openCardCycle(tr.dataset.cardTx);
});
document.addEventListener("click",async ev=>{
  const b=ev.target.closest("[data-sim]");
  if(b){
    const sheet=q(".sim-sheet"),act=b.dataset.sim;
    if(act==="undo"){
      const bar=q("#undo-bar");
      try{let restored=0;
        for(const bid of String(bar.dataset.batch).split(",").filter(Boolean))
          restored=Math.max(restored,(await payload("/bulk-edits/"+bid+"/undo",{})).restored);
        bar.classList.remove("show");toast("Annullato: "+restored+" movimenti ripristinati");
        if(S.tab==="transactions")navigate("transactions");}
      catch(e){toast(e.message,true)}
      return;}
    if(!sheet)return;
    if(act==="skip"){closeModal();window.__simDone&&window.__simDone();return;}
    if(act==="apply"){
      const exclude=[...sheet.querySelectorAll("[data-sim-id]")].filter(c=>!c.checked).map(c=>+c.dataset.simId);
      b.disabled=true;
      try{const r=await payload("/transactions/"+sheet.dataset.tx+"/similar-apply",{
          field:sheet.dataset.field,value:sheet.dataset.value,exclude_ids:exclude,
          include_manual:!!q("#sim-manual")?.checked,remember:!!q("#sim-remember")?.checked});
        closeModal();undoBar("Aggiornati "+r.updated+" movimenti"+(r.rule_saved?" · regola salvata":""),r.batch_id);
        if(S.tab==="transactions")navigate("transactions");}
      catch(e){b.disabled=false;toast(e.message,true);return}
      window.__simDone&&window.__simDone();}
    return;}
  const a=ev.target.closest("button[data-action]");if(!a)return;
  const act=a.dataset.action,id=a.dataset.id;
  if(act==="identify-web"){return identifyOnline(id,a);}
  if(act==="card-cycle"){return openCardCycle(id);}
  if(act==="card-unlink"){return unlinkCardCycle(id,a);}
  if(act==="cards-reconcile"){a.disabled=true;try{const r=await payload("/cards/reconcile",{});toast("American Express: "+r.exact+" addebiti collegati"+(r.partial?" · "+r.partial+" da verificare":""));navigate("transactions");}catch(e){toast(e.message,true);a.disabled=false;}return;}
  if(act==="idw-apply"){return applyIdentified(a);}
  if(act==="capital-in"||act==="capital-out"){
    const account=S.accounts.find(x=>x.account_id===id);if(!account)return;
    S.editManual=null;
    openModal((act==="capital-in"?"Versa su ":"Preleva da ")+account.name,manualValueForm(account));
    const sel=q("#investment-value-type");
    if(sel){sel.value=act==="capital-in"?"capital_in":"capital_out";sel.dispatchEvent(new Event("change",{bubbles:true}));}
    return;}
  if(act==="apply-flows"){
    if(!confirm("Aggiorno il saldo includendo versamenti e prelievi già registrati. Puoi sempre correggere il valore dopo. Procedere?"))return;
    try{await payload("/investments/"+id+"/apply-flows",{confirm:true});toast("Saldo riallineato");navigate(S.tab);}
    catch(e){toast(e.message,true)}}
});

/* Holdings: barra Versa/Preleva e banner riallineamento */
/* Dropzone drag&drop */
document.addEventListener("change",ev=>{
  const i=ev.target;
  if(i.matches&&i.matches(".dropzone input[type=file]")){
    const dz=i.closest(".dropzone"),f=i.files&&i.files[0],t=q(".dz-file",dz);
    dz.classList.toggle("has-file",!!f);
    if(t){t.hidden=!f;t.textContent=f?f.name+" · "+(f.size/1024<1024?Math.round(f.size/1024)+" KB":(f.size/1048576).toFixed(1)+" MB"):"";}
  }
  if(i.matches&&i.matches("#tx-account-filter,#tx-category-filter")){const a=q('[data-action="tx-search"]');a&&a.click();}
});
["dragenter","dragover"].forEach(n=>document.addEventListener(n,ev=>{const dz=ev.target.closest&&ev.target.closest(".dropzone");if(dz){ev.preventDefault();dz.classList.add("drag");}}));
["dragleave","drop"].forEach(n=>document.addEventListener(n,ev=>{const dz=ev.target.closest&&ev.target.closest(".dropzone");if(dz)dz.classList.remove("drag");}));
document.addEventListener("drop",ev=>{
  const dz=ev.target.closest&&ev.target.closest(".dropzone");if(!dz)return;
  ev.preventDefault();const inp=q("input[type=file]",dz);
  if(ev.dataTransfer&&ev.dataTransfer.files.length&&inp){inp.files=ev.dataTransfer.files;inp.dispatchEvent(new Event("change",{bubbles:true}));}
});
document.addEventListener("keydown",ev=>{
  if(ev.key==="Enter"&&ev.target.id==="tx-search"){ev.preventDefault();const a=q('[data-action="tx-search"]');a&&a.click();}
  if(ev.key==="Escape"){const d=q("details.popover[open]");if(d)d.open=false;}
});
document.addEventListener("click",ev=>{const d=q("details.popover[open]");if(d&&!d.contains(ev.target))d.open=false;},true);

/* Dashboard: ultimi movimenti */
const baseDash=window.renderDashboard;
if(typeof baseDash==="function"){
  window.renderDashboard=async function(){
    await baseDash.apply(this,arguments);
    try{
      const r=await api("/transactions?limit=6");
      const c=q("#content"),m=q(".metrics",c);if(!m||!r.rows.length)return;
      const html='<section class="panel recent-panel"><div class="panel-head"><div><h2>Ultimi movimenti</h2></div><button type="button" class="btn ghost" data-tab="transactions">Vedi tutti</button></div>'+
        '<div class="recent-list">'+r.rows.map(x=>'<button type="button" class="recent-row" data-action="tx-detail" data-id="'+x.id+'"><span class="ico">'+esc((x.display_description||x.description||"?").trim().charAt(0).toUpperCase())+'</span><span class="recent-main"><strong>'+esc(x.display_description||x.description)+'</strong><small>'+esc(itDate(x.date))+' · '+esc(accountName(x.account_id))+(x.category_display?' · '+esc(x.category_display):'')+'</small></span>'+
        '<span class="amt '+(x.amount_minor>=0?"positive":"negative")+'">'+esc(money(x.amount_minor,x.currency))+'</span></button>').join("")+'</div></section>';
      const pg=q(".panel-grid",c);(pg||m).insertAdjacentHTML("afterend",html);
    }catch(e){}
  };
}

const baseRender=window.renderHoldings;
if(typeof baseRender==="function"){
  window.renderHoldings=async function(){
    await baseRender.apply(this,arguments);
    try{
      const c=q("#content");if(!c)return;
      const inv=S.accounts.filter(a=>investmentKind(a.kind));
      const gaps=await api("/investments/flow-gaps");
      let html="";
      for(const g of gaps){
        html+='<div class="banner"><svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 8h.01M11 12h1v4h1"/></svg><div><strong>'+esc(g.name)+'</strong>: versamenti e prelievi registrati non sono nel saldo.'+
          '<small>Oggi '+esc(money(g.current_minor,g.currency))+' → con i movimenti '+esc(money(g.after_flows_minor,g.currency))+'</small></div>'+
          '<button type="button" class="btn primary" data-action="apply-flows" data-id="'+esc(g.account_id)+'">Riallinea</button></div>';}
      if(inv.length)html+='<div class="settings-group flow-bar">'+inv.map(a=>
        '<div class="settings-row"><span class="settings-label">'+esc(a.name)+'</span><span class="settings-actions">'+
        '<button type="button" class="btn" data-action="capital-in" data-id="'+esc(a.account_id)+'">Versa</button>'+
        '<button type="button" class="btn" data-action="capital-out" data-id="'+esc(a.account_id)+'">Preleva</button></span></div>').join("")+'</div>';
      const m=q(".metrics",c);
      if(html&&m)m.insertAdjacentHTML("beforebegin",html);
    }catch(e){}
  };
}

/* ===================== TEMA ===================== */
const root=document.documentElement;
const theme=()=>root.getAttribute("data-theme")==="light"?"light":"dark";
function syncSwitch(){document.querySelectorAll("[data-theme-set]").forEach(b=>b.classList.toggle("on",b.dataset.themeSet===theme()));
  const m=q('meta[name="theme-color"]');if(m)m.content=theme()==="dark"?"#09090b":"#f5f6f8";}
function setTheme(t){
  root.classList.add("theme-fade");root.setAttribute("data-theme",t);
  try{localStorage.setItem("wallet-theme",t);}catch(e){}
  syncSwitch();rebuildCharts();setTimeout(()=>root.classList.remove("theme-fade"),450);
}
document.addEventListener("click",ev=>{const b=ev.target.closest("[data-theme-set]");if(b)setTheme(b.dataset.themeSet);});
syncSwitch();

/* ===================== NUMERI ===================== */
function decorateNumbers(scope){
  (scope||document).querySelectorAll(".metric-value,.investment-value").forEach(el=>{
    if(el.dataset.fmt||el.children.length)return;
    const m=/^(−|-)?([\d.]+),(\d{2})\s?€$/.exec(el.textContent.trim());
    if(!m)return;el.dataset.fmt="1";el.dataset.val=String((m[1]?-1:1)*(parseInt(m[2].replace(/\./g,""),10)+parseInt(m[3],10)/100));
    paint(el,+el.dataset.val);
  });
}
function paint(el,v){
  const neg=v<0,abs=Math.abs(v),cents=Math.round(abs*100),int=Math.floor(cents/100),dec=String(cents%100).padStart(2,"0");
  el.innerHTML=(neg?"−":"")+int.toLocaleString("it-IT")+',<span class="dec">'+dec+'</span><span class="cur">€</span>';
}
function countUp(el){
  const to=+el.dataset.val;if(!isFinite(to)||matchMedia("(prefers-reduced-motion:reduce)").matches)return;
  const t0=performance.now(),D=900;
  (function f(t){const k=Math.min(1,(t-t0)/D),e=1-Math.pow(1-k,4);paint(el,to*e);if(k<1)requestAnimationFrame(f);else paint(el,to);})(t0);
}

/* ===================== GRAFICI (Chart.js self-hosted) ===================== */
const charts=[];
const css=n=>getComputedStyle(root).getPropertyValue(n).trim();
function palette(){return [css("--accent"),css("--accent-2"),css("--pos"),css("--warn"),css("--neg"),"#a78bfa","#f472b6","#94a3b8"];}
function rgba(hex,a){const h=hex.replace("#","");const n=h.length===3?h.split("").map(c=>c+c).join(""):h;return "rgba("+parseInt(n.slice(0,2),16)+","+parseInt(n.slice(2,4),16)+","+parseInt(n.slice(4,6),16)+","+a+")";}
function mkChart(canvas,build){
  if(!window.Chart||!canvas)return;
  const entry={canvas,build,chart:null};charts.push(entry);entry.chart=new Chart(canvas,build(canvas.getContext("2d")));
}
function rebuildCharts(){
  for(let i=charts.length-1;i>=0;i--){const c=charts[i];
    if(!document.body.contains(c.canvas)){c.chart&&c.chart.destroy();charts.splice(i,1);continue;}
    c.chart.destroy();c.chart=new Chart(c.canvas,c.build(c.canvas.getContext("2d")));}
}
function baseOpts(){
  return {responsive:true,maintainAspectRatio:false,animation:{duration:matchMedia("(prefers-reduced-motion:reduce)").matches?0:900,easing:"easeOutQuart"},
    plugins:{legend:{display:false},tooltip:{backgroundColor:css("--surface"),titleColor:css("--text"),bodyColor:css("--text-2"),borderColor:css("--line"),borderWidth:1,padding:12,cornerRadius:12,displayColors:true,boxPadding:4,titleFont:{weight:"600"}}}};
}
function monthLabel(m){const [y,mm]=String(m).split("-");return new Date(+y,(+mm||1)-1,1).toLocaleDateString("it-IT",{month:"short"}).replace(".","");}
function gradient(ctx,color,h){const g=ctx.createLinearGradient(0,0,0,h||260);g.addColorStop(0,rgba(color,.32));g.addColorStop(1,rgba(color,0));return g;}

const baseDash2=window.renderDashboard;
window.renderDashboard=async function(){
  await baseDash2.apply(this,arguments);
  if(!window.Chart)return;
  try{
    const params=new URLSearchParams();
    if(S.filters.person)params.set("person_ids",S.filters.person);
    if(S.filters.kind)params.set("kinds",S.filters.kind);
    if(S.filters.account)params.set("account_ids",S.filters.account);
    const [dash,an]=await Promise.all([api("/dashboard?"+params),api("/analytics?"+params)]);
    const c=q("#content"),graph=q(".graph",c);
    const months=an.monthly_eur||[];
    if(graph&&months.length){
      const holder=document.createElement("div");holder.className="chart-box";holder.innerHTML='<canvas aria-label="Andamento mensile di entrate e uscite" role="img"></canvas>';
      const gm=q(".graph-months",c);if(gm)gm.remove();graph.replaceWith(holder);
      mkChart(holder.firstChild,ctx=>{
        const pos=css("--pos"),neg=css("--neg"),o=baseOpts();
        o.interaction={mode:"index",intersect:false};
        o.plugins.tooltip.callbacks={label:i=>" "+i.dataset.label+": "+eur(Math.round(i.parsed.y*100))};
        o.scales={x:{grid:{display:false},border:{display:false},ticks:{color:css("--text-2")}},
          y:{beginAtZero:true,grid:{color:css("--chart-grid")},border:{display:false},ticks:{color:css("--text-2"),maxTicksLimit:5,callback:v=>v>=1000?(v/1000)+"k":v}}};
        return {type:"line",data:{labels:months.map(m=>monthLabel(m.month)),datasets:[
          {label:"Entrate",data:months.map(m=>m.income_minor/100),borderColor:pos,backgroundColor:gradient(ctx,pos),fill:true,tension:.38,borderWidth:2.5,pointRadius:0,pointHoverRadius:5,pointHoverBackgroundColor:pos},
          {label:"Uscite",data:months.map(m=>m.expenses_minor/100),borderColor:neg,backgroundColor:gradient(ctx,neg),fill:true,tension:.38,borderWidth:2.5,pointRadius:0,pointHoverRadius:5,pointHoverBackgroundColor:neg}]},options:o};
      });
      const lg=q(".legend",c);if(lg){const d=lg.querySelectorAll(".dot");if(d[0])d[0].style.background="var(--pos)";if(d[1])d[1].style.background="var(--neg)";}
    }
    const kinds=Object.entries(dash.by_kind_known_eur_minor||{}).filter(([,v])=>v>0);
    const wrap=q(".donut-wrap",c);
    if(wrap&&kinds.length){
      const total=kinds.reduce((a,[,v])=>a+v,0);
      wrap.innerHTML='<div class="chart-box donut-box"><canvas aria-label="Ripartizione del patrimonio per tipologia" role="img"></canvas></div><div class="donut-legend">'+
        kinds.map(([k,v],i)=>'<div><i style="background:var(--p'+i+')"></i>'+esc((typeof kindNames!=="undefined"&&(kindNames[k]||kindNames[canonicalKind(k)]))||"Altro")+'<strong>'+esc(money(v))+' · '+Math.round(100*v/total)+'%</strong></div>').join("")+'</div>';
      const pal=palette();pal.forEach((col,i)=>root.style.setProperty("--p"+i,col));
      mkChart(wrap.querySelector("canvas"),()=>{
        const p=palette();p.forEach((col,i)=>root.style.setProperty("--p"+i,col));
        const o=baseOpts();o.cutout="72%";o.plugins.tooltip.callbacks={label:i=>" "+eur(i.parsed)+" ("+Math.round(100*i.parsed/total)+"%)"};
        o.layout={padding:4};
        return {type:"doughnut",data:{labels:kinds.map(([k])=>(typeof kindNames!=="undefined"&&(kindNames[k]||kindNames[canonicalKind(k)]))||"Altro"),datasets:[{data:kinds.map(([,v])=>v),backgroundColor:kinds.map((_,i)=>p[i%p.length]),borderColor:css("--surface"),borderWidth:3,hoverOffset:8}]},options:o};
      });
    }
  }catch(e){}
};

/* ===================== IMPOSTAZIONI: aspetto ===================== */
const baseSettings=window.renderSettings;
if(typeof baseSettings==="function"){
  window.renderSettings=async function(){
    await baseSettings.apply(this,arguments);
    const c=q("#content");if(!c||q(".appearance-group",c))return;
    const h=q(".page-heading",c);
    const html='<div class="settings-group appearance-group"><div class="settings-row"><div><div class="settings-label">Aspetto</div><small>Scuro di default. Il tema resta salvato su questo dispositivo.</small></div>'+
      '<div class="seg"><button type="button" data-theme-set="dark" class="'+(theme()==="dark"?"on":"")+'">Scuro</button><button type="button" data-theme-set="light" class="'+(theme()==="light"?"on":"")+'">Chiaro</button></div></div></div>';
    if(h)h.insertAdjacentHTML("afterend",html);
  };
}

/* ===================== NAVIGATE: numeri e conti ===================== */
const baseNav=window.navigate;
window.navigate=async function(){
  const r=await baseNav.apply(this,arguments);
  const c=q("#content");if(!c)return r;
  decorateNumbers(c);
  c.querySelectorAll(".metrics").forEach(m=>m.classList.add("m-"+m.children.length));
  c.querySelectorAll(".metric.featured .metric-value").forEach(countUp);
  return r;
};
document.addEventListener("click",ev=>{
  if(ev.target.id==="modal")closeModal();
});
document.addEventListener("keydown",ev=>{
  if(ev.key==="Escape"){const m=q("#modal");if(m&&!m.classList.contains("hidden"))closeModal();}
});
})();