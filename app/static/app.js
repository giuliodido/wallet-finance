/* Wallet — self-hosted application, without external analytics or CDNs. */
"use strict";
const S={csrf:null,tab:"dashboard",accounts:[],people:[],batch:null,filters:{person:"",kind:"",account:""},selectedTx:""};
const byId=id=>document.getElementById(id);
const E=value=>String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const eur=(minor,currency="EUR")=>minor===null||minor===undefined?"Da verificare":new Intl.NumberFormat("it-IT",{style:"currency",currency,maximumFractionDigits:2,useGrouping:true}).format(minor/100);
const intnum=n=>new Intl.NumberFormat("it-IT").format(n||0);
const cv=n=>Math.round(Number(String(n||"0").replace(",","."))*100);
const err=x=>x?.detail&&(typeof x.detail==="string"?x.detail:JSON.stringify(x.detail))||"Operazione non riuscita";
const kindNames={checking:"Conto corrente",brokerage:"Conto investimento",deposit:"Conto deposito",cash:"Contanti",loan:"Finanziamento",paypal:"PayPal",amex:"American Express"};
const canonicalKind=k=>["crypto","forex","brokerage"].includes(k)?"brokerage":k;
const investmentKind=k=>canonicalKind(k)==="brokerage";
const assetNames={etf:"ETF",stock:"Azioni",bond:"Obbligazioni",crypto:"Crypto",forex:"Forex",fund:"Fondi",commodity:"Materie prime",other:"Altro"};
const palette=["#218d6f","#8abdda","#e1bd75","#8f9bd1","#da9b9b","#8cbaa4","#b1a8d1","#c0ceda"];
function toast(message,error=false){let t=byId("toast");t.textContent=message;t.className="toast"+(error?" error":"");clearTimeout(window.toastTimer);window.toastTimer=setTimeout(()=>t.classList.add("hidden"),5000);}
async function api(path,options={}){
 const opts={...options,credentials:"same-origin",headers:{...(options.headers||{})}};
 if(S.csrf&&/^(POST|PUT|PATCH|DELETE)$/.test(opts.method||"GET"))opts.headers["X-Wallet-CSRF"]=S.csrf;
 if(options.body&&!(options.body instanceof FormData))opts.headers["Content-Type"]="application/json";
 const res=await fetch("/api"+path,opts);
 let data;try{data=await res.json();}catch{data={detail:"Risposta server non valida"};}
 if(!res.ok){if(res.status===401){S.csrf=null;showLogin();}const exception=new Error(err(data));exception.status=res.status;throw exception;}
 return data;
}
const payload=(path,data,method="POST")=>api(path,{method,body:JSON.stringify(data)});
function showLogin(){byId("app-shell").classList.add("hidden");byId("login-screen").classList.remove("hidden");}
function showApp(){byId("login-screen").classList.add("hidden");byId("app-shell").classList.remove("hidden");}
function openModal(title,html){byId("modal-title").textContent=title;byId("modal-content").innerHTML=html;byId("modal").classList.remove("hidden");}
function closeModal(){byId("modal").classList.add("hidden");byId("modal-content").replaceChildren();S.recoveryCodes=null;}
function heading(kicker,title,description,actions=""){kicker=String(kicker).charAt(0)+String(kicker).slice(1).toLowerCase();return '<div class="page-heading"><div><div class="eyebrow">'+E(kicker)+'</div><h1>'+E(title)+'</h1><p>'+E(description)+'</p></div><div class="actions">'+actions+'</div></div>';}
function sectionEmpty(name,detail){return '<div class="empty"><strong>'+E(name)+'</strong>'+E(detail)+'</div>';}
function btn(label,action,cl="primary",id=""){return '<button class="btn '+cl+'" data-action="'+E(action)+'"'+(id?' data-id="'+E(id)+'"':'')+'>'+E(label)+'</button>';}
function pill(status){const names={new:"Nuovo",duplicate:"Duplicato",review:"Verifica",ignored:"Ignorato",imported:"Importato"};return '<span class="status-pill '+E(status)+'">'+E(names[status]||status)+'</span>';}
function selector(name,items,current="",first="Seleziona"){return '<select name="'+E(name)+'"><option value="">'+E(first)+'</option>'+items.map(item=>'<option value="'+E(item.value)+'" '+(String(item.value)===String(current)?"selected":"")+'>'+E(item.label)+'</option>').join("")+'</select>';}
function accountOptions(){return S.accounts.map(a=>({value:a.account_id,label:a.name+" · "+a.provider}));}
function accountName(id){return S.accounts.find(a=>a.account_id===id)?.name||id;}
function ownerStr(a){return a.owners?.length?a.owners.map(o=>o.name+" "+o.share_percent+"%").join(", "):"Proprietà non assegnata";}
function kindOptions(current="checking"){return Object.entries(kindNames).map(([k,v])=>'<option value="'+k+'" '+(k===current?"selected":"")+'>'+E(v)+'</option>').join("");}
async function refreshBase(){[S.accounts,S.people]=await Promise.all([api("/accounts"),api("/people")]);}
async function navigate(tab){S.tab=tab;byId("page-crumb").textContent={dashboard:"Panoramica",accounts:"Tutti i conti",transactions:"Movimenti",imports:"Importazioni",holdings:"Investimenti",deposits:"Conti deposito",people:"Famiglia",settings:"Impostazioni"}[tab]||tab;
 document.querySelectorAll(".nav-link").forEach(n=>n.classList.toggle("active",n.dataset.tab===tab));
 document.querySelector(".sidebar").classList.remove("open");
 byId("content").innerHTML='<div class="loading">Caricamento dei tuoi dati…</div>';
 try{await refreshBase();await ({dashboard:renderDashboard,accounts:renderAccounts,transactions:renderTransactions,imports:renderImports,holdings:renderHoldings,deposits:renderDeposits,people:renderPeople,settings:renderSettings}[tab]||renderDashboard)();}catch(ex){byId("content").innerHTML=sectionEmpty("Non riesco a caricare questa sezione",ex.message);toast(ex.message,true);}
}
const sc=t=>{t=String(t);return t.charAt(0).toUpperCase()+t.slice(1).toLowerCase().replace(/\beur\b/g,"EUR")};
function moneyMetric(label,value,foot,featured=false){label=sc(label);return '<div class="metric '+(featured?"featured":"")+'"><div class="metric-label">'+E(label)+'</div><div class="metric-value mono">'+E(value)+'</div><div class="metric-foot">'+E(foot)+'</div></div>';}
async function renderDashboard(){
 const filter=S.filters;
 const params=new URLSearchParams();
 if(filter.person)params.set("person_ids",filter.person);
 if(filter.kind)params.set("kinds",filter.kind);
 if(filter.account)params.set("account_ids",filter.account);
 const spendingParams=new URLSearchParams(params);
 if(filter.dashFrom)spendingParams.set("date_from",filter.dashFrom);
 if(filter.dashTo)spendingParams.set("date_to",filter.dashTo);
 if(filter.dashCategory)spendingParams.set("category",filter.dashCategory);
 const [dash,analysis,classification]=await Promise.all([
    api("/dashboard?"+params),api("/analytics?"+spendingParams),api("/categories")
 ]);
 S.categoryNames=[...classification.categories,...classification.custom_categories];
 const bankCount=dash.accounts.length;
 const total=dash.total_eur_minor;
 const partial=dash.partial_known_eur_minor;
 const categories=Object.entries(dash.by_kind_known_eur_minor||{});
 const den=categories.reduce((s,[,v])=>s+Math.max(0,v),0);
 let current=0;
 const background=categories.filter(([,v])=>v>0).map(([name,v],i)=>{const start=current;current+=v/Math.max(1,den)*100;return palette[i%palette.length]+" "+start+"% "+current+"%";}).join(",");
 const months=analysis.monthly_eur||[];
 const max=Math.max(1,...months.flatMap(x=>[x.income_minor,x.expenses_minor]));
 const graph=months.length?'<div class="graph">'+months.map(m=>'<div class="graph-group"><div class="graph-bar" style="height:'+Math.max(2,Math.min(100,m.income_minor/max*100))+'%" title="'+E(m.month+" Entrate "+eur(m.income_minor))+'"></div><div class="graph-bar out" style="height:'+Math.max(2,Math.min(100,m.expenses_minor/max*100))+'%" title="'+E(m.month+" Uscite "+eur(m.expenses_minor))+'"></div></div>').join("")+'</div><div class="graph-months">'+months.map(x=>'<span>'+E(x.month.slice(5))+'</span>').join("")+'</div>':sectionEmpty("Ancora nessun dato","Importa un estratto conto per vedere l'andamento mese per mese.");
 const spendingCategories=analysis.expenses_by_category_eur||[];
 const largestCategory=Math.max(1,...spendingCategories.map(x=>x.amount_minor));
 const spendingPanel='<section class="panel dashboard-category-panel"><div class="panel-head"><div><h2>Dove spendi i tuoi soldi</h2>'+
  '<p>Filtra le spese per conto, persona, periodo e categoria. Il patrimonio complessivo non cambia applicando un filtro alle spese.</p></div>'+
  '<strong class="dashboard-spend-total">'+E(eur(analysis.expense_total_eur_minor||0))+'</strong></div>'+
  '<div class="dashboard-spending-filters"><label>Categoria<select id="dash-category-filter">'+
    selectorOptions(S.categoryNames.map(x=>({value:x,label:x})),filter.dashCategory||"","Tutte le categorie")+'</select></label>'+
  '<label>Dal giorno<input id="dash-date-from" type="date" value="'+E(filter.dashFrom||"")+'"></label>'+
  '<label>Al giorno<input id="dash-date-to" type="date" value="'+E(filter.dashTo||"")+'"></label>'+
  btn("Applica","dash-spending-apply","accent")+btn("Azzera periodo","dash-spending-clear","")+'</div>'+
  (spendingCategories.length?'<div class="category-bars">'+spendingCategories.slice(0,12).map(x=>
    '<button class="category-bar-row" data-action="browse-category" data-id="'+E(x.category)+'">'+
    '<span class="category-bar-label">'+E(x.category)+'</span>'+
    '<span class="category-bar-track"><span style="width:'+Math.max(2,100*x.amount_minor/largestCategory)+'%"></span></span>'+
    '<strong>'+E(eur(x.amount_minor))+'</strong></button>').join("")+'</div>':
     sectionEmpty("Nessuna spesa per questo filtro","Prova un periodo diverso o importa i movimenti del conto."))+
  '<p class="mini-note">Clicca su una categoria per aprire le relative transazioni. Tutte le somme mostrate qui sono in EUR.</p></section>';
 const deposits=(dash.deposits||[]).filter(d=>d.days_to_maturity>=0).sort((a,b)=>a.days_to_maturity-b.days_to_maturity);
 const soon=deposits.filter(d=>d.days_to_maturity<=30);
 byId("content").innerHTML=heading("IL TUO PATRIMONIO",(h=>h<6?"Buonanotte":h<13?"Buongiorno":h<18?"Buon pomeriggio":"Buonasera")(new Date().getHours())+".","Ecco come stanno i tuoi soldi, in un colpo d'occhio.",btn("+ Nuovo conto","new-account"))
 +'<div class="filter-row"><select id="filter-person">'+selectorOptions(S.people.map(p=>({value:p.id,label:p.name})),filter.person,"Tutta la famiglia")+'</select><select id="filter-kind">'+selectorOptions(Object.entries(kindNames).map(([k,v])=>({value:k,label:v})),filter.kind,"Tutti i tipi di conto")+'</select><select id="filter-account">'+selectorOptions(accountOptions(),filter.account,"Tutti i conti")+'</select><button class="btn" data-action="reset-filters">Azzera filtri</button></div>'
 +'<div class="metrics">'+moneyMetric("PATRIMONIO COMPLESSIVO",total===null?"Da riconciliare":eur(total),"Valori EUR verificabili",true)+moneyMetric("PATRIMONIO CONOSCIUTO",eur(partial),"Parziale: non include saldi mancanti")+moneyMetric("CONTI NELLA SELEZIONE",String(bankCount),"Conti inclusi nel filtro")+moneyMetric("DEPOSITI IN SCADENZA",String(soon.length),"Entro i prossimi 30 giorni")+'</div>'
 +(dash.issues.length?'<div class="warning"><strong>Il patrimonio non è ancora completo.</strong> '+E(dash.issues.slice(0,5).join(" · "))+(dash.issues.length>5?' · Altri '+(dash.issues.length-5)+' avvisi':'')+'</div>':"")
 +'<div class="panel-grid"><section class="panel"><div class="panel-head"><div><h2>Andamento di entrate e uscite</h2><p>Ultimi 12 mesi · esclusi investimenti e trasferimenti</p></div><div class="legend"><span><i class="dot blue"></i>Entrate</span><span><i class="dot"></i>Uscite</span></div></div>'+graph+'</section><section class="panel"><div class="panel-head"><div><h2>Come è distribuito il patrimonio</h2><p>Solo i saldi noti, convertiti in euro</p></div></div><div class="donut-wrap"><div class="donut" id="allocation-donut"><div class="donut-inner"><div><small>TIPOLOGIE</small><strong>'+categories.length+'</strong></div></div></div><div class="donut-list">'+(categories.length?categories.map(([name,v],i)=>'<div class="donut-item"><span><i class="dot" style="background:'+palette[i%palette.length]+'"></i>'+E(kindNames[canonicalKind(name)]||"Altro")+'</span><strong>'+eur(v)+'</strong></div>').join(""):'<span class="mini-note">Aggiungi conti e saldi.</span>')+'</div></div></section></div>'
 +spendingPanel
 +'<div class="section-line"><h2 class="section-title">I tuoi conti</h2><button data-tab="accounts">Visualizza tutti →</button></div>'
 +(dash.accounts.length?'<div class="account-grid">'+dash.accounts.slice(0,6).map(accountCard).join("")+'</div>':sectionEmpty("Nessun conto configurato","Crea il tuo primo conto e assegna la proprietà a una o più persone."))
 +(deposits.length?'<div class="section-line"><h2 class="section-title">Prossime scadenze</h2><button data-tab="deposits">Tutti i depositi →</button></div><div class="panel deposit-timeline">'+deposits.slice(0,4).map(d=>'<div class="row-space"><div><strong>'+E(d.label)+'</strong><div class="mini-note">'+E(accountName(d.account_id))+' · Scadenza '+E(d.maturity_date)+'</div></div><span class="chip '+(d.days_to_maturity<=30?"amber":"")+'">'+d.days_to_maturity+' giorni</span></div>').join("")+'</div>':'');
 if(background)byId("allocation-donut").style.background="conic-gradient("+background+")";
}
function selectorOptions(items,chosen,defaultLabel){return '<option value="">'+E(defaultLabel)+'</option>'+items.map(x=>'<option value="'+E(x.value)+'" '+(String(chosen)===String(x.value)?"selected":"")+'>'+E(x.label)+'</option>').join("");}
function accountCard(a){
 const valuations=Object.entries(a.valuation_by_currency||{});
 const shown=a.is_virtual?"Non patrimoniale":a.balance_mode==="holdings"
   ?(valuations.length?valuations.map(([currency,amount])=>eur(amount,currency)).join(" + "):"Da valorizzare")
   :eur(a.balance_minor,a.currency);
 const label={ledger:"Movimenti bancari",manual:"Saldo manuale",holdings:"Posizioni finanziarie"}[a.balance_mode]||"";
 return '<article class="account-card"><div class="row-space"><div class="account-head"><div class="account-icon">'+
   ({deposit:"◷",brokerage:"⌁",crypto:"◇",forex:"↗",checking:"▣"}[a.kind]||"▤")+'</div><div><h3 title="'+E(a.name)+'">'+E(a.name)+
   '</h3><div class="provider">'+E(a.provider)+'</div></div></div><span class="chip">'+E(kindNames[canonicalKind(a.kind)]||"Altro tipo")+
   '</span></div><div class="account-balance mono">'+E(shown)+'</div><p class="account-method">'+E(label)+'</p>'+
   '<div class="account-foot"><span>'+E(ownerStr(a))+'</span><div class="account-actions">'+
   btn("+ Valore","new-manual-value","accent",a.account_id)+
   btn("Storico","manage-manual-values","",a.account_id)+
   btn("Gestisci","edit-account","",a.account_id)+'</div></div></article>';
}
async function renderAccounts(){
 const dash=await api("/dashboard");
 const lookup=new Map(dash.accounts.map(a=>[a.account_id,a]));
 const groups=[["checking","Conti correnti"],["brokerage","Conti investimento"],["deposit","Conti deposito"],["loan","Finanziamenti"],["cash","Contanti"],["paypal","PayPal · pagamenti"],["amex","American Express · pagamenti"],["legacy","Altri conti esistenti"]];
 const getKind=a=>kindNames[canonicalKind(a.kind)]?canonicalKind(a.kind):"legacy";
 byId("content").innerHTML=heading("I TUOI CONTI","Tutti i conti",
   "Cinque tipi essenziali. Ogni conto ha un saldo modificabile e le proprie informazioni.",btn("+ Nuovo conto","new-account"))
 +'<div class="metrics">'+moneyMetric("CONTI TOTALI",String(S.accounts.length),"Tutte le banche e piattaforme")+
 moneyMetric("INCLUSI NEL PATRIMONIO",String(S.accounts.filter(a=>a.included).length),"Saldi attivi nei totali")+
 moneyMetric("DA VERIFICARE",String(dash.issues.length),"Saldi e conversioni non disponibili")+'</div>'+
 (S.accounts.length?groups.map(([kind,title])=>{
  const accounts=S.accounts.filter(a=>getKind(a)===kind);
  return accounts.length?'<div class="section-line accounts-group-title"><h2 class="section-title">'+title+
  ' <span class="group-counter">'+accounts.length+'</span></h2>'+
  (kind==="brokerage"?btn("Apri investimenti","go-investments",""):kind==="deposit"?btn("Apri depositi","go-deposits",""):"")+
  '</div><div class="account-grid">'+accounts.map(a=>accountCard({...a,valuation_by_currency:lookup.get(a.account_id)?.valuation_by_currency})).join("")+'</div>':"";
 }).join(""):sectionEmpty("Aggiungi il tuo primo conto","Puoi partire da ING, Scalable o Cherry Bank; non serve avere un estratto conto."));
}
function newAccountForm(a){
 const edit=!!a,k=canonicalKind(a?.kind||"checking");
 const legacy=edit&&!kindNames[k]?a.kind:null;
 const virtual=["paypal","amex"].includes(k);
  const mode=virtual?"ledger":(a?.balance_mode||(k==="checking"?"ledger":"manual"));
 const opt=[["ledger","Saldo iniziale + movimenti"],["manual","Saldo aggiornato manualmente"],...(mode==="holdings"?[["holdings","Posizioni legacy (non modificare)"]]:[])];
 return '<div class="editor-intro"><div class="editor-mark">✦</div><div><strong>'+(edit?"Modifica conto":"Nuovo conto")+
 '</strong><p>Solo i dati necessari. Puoi modificare il saldo in qualsiasi momento, senza file o operazioni.</p></div></div>'+
 '<form id="account-form" class="form-grid account-editor"'+(edit?' data-edit="1"':'')+'>'+
 '<label>Nome conto<input name="name" maxlength="120" required value="'+E(a?.name||"")+'" placeholder="Es. Scalable, ING, Cherry Bank"></label>'+
 (edit?'':'<label>Banca o piattaforma<input name="provider" required maxlength="80" placeholder="Es. Scalable, ING, Cherry Bank"></label>')+
 '<label>Tipo di conto<select name="kind" id="account-kind" required>'+kindOptions(k)+(legacy?'<option value="'+E(legacy)+'" selected>Tipo precedente: '+E(legacy)+'</option>':"")+'</select></label>'+
 (edit?'':'<label>Valuta<input name="currency" maxlength="3" pattern="[A-Z]{3}" value="EUR" required></label>')+
 '<div class="span-2 editor-section payment-balance-field">Saldo e capitale</div>'+
 '<label class="payment-balance-field" id="account-initial-label">'+(k==="brokerage"?"Capitale iniziale investito":k==="loan"?"Debito iniziale":"Saldo iniziale")+
 '<input name="opening" type="number" step="0.01" value="'+(a?.opening_balance_minor==null?"":a.opening_balance_minor/100)+'" placeholder="Es. 30000"></label>'+
 '<label class="payment-balance-field" id="account-current-label">'+(k==="brokerage"?"Valore attuale del portafoglio":k==="loan"?"Debito residuo":"Saldo attuale")+
 '<input name="manual" type="number" step="0.01" value="'+(a?.manual_balance_minor==null?"":a.manual_balance_minor/100)+'" placeholder="Facoltativo"></label>'+
 (!edit?'<label class="payment-balance-field">Data del primo valore<input name="initial_date" type="date" value="'+new Date().toISOString().slice(0,10)+'"></label>':'')+
 '<p class="mini-note span-2 payment-balance-field" id="account-mode-help">Il valore manuale sostituisce il precedente, non si somma alle operazioni. Per i conti correnti puoi usare i movimenti bancari.</p>'+
 '<div class="span-2 hint payment-funding-field">Conto solo per le transazioni: nessun saldo patrimoniale. Scegli sotto il conto che paga l’addebito mensile (es. BBVA): al caricamento dell’estratto Amex (CSV) ogni addebito viene riconosciuto in automatico e dal movimento in banca vedi tutti i singoli acquisti.</div>'+
 '<label class="span-2 payment-funding-field">Conto su cui viene addebitata (es. BBVA)<select name="funding_account_id">'+selectorOptions(S.accounts.filter(x=>!x.is_virtual).map(x=>({value:x.account_id,label:x.name})),a?.funding_account_id||"","Seleziona conto reale (facoltativo)")+'</select></label>'+
 (edit&&investmentKind(k)?'<div class="span-2 quick-flows payment-balance-field"><button type="button" class="btn" data-action="capital-in" data-id="'+E(a.account_id)+'">Versa</button><button type="button" class="btn" data-action="capital-out" data-id="'+E(a.account_id)+'">Preleva</button><button type="button" class="btn" data-action="new-manual-value" data-id="'+E(a.account_id)+'">Aggiorna valore</button></div>':'')+
 '<details class="span-2 advanced-fields"><summary>Opzioni avanzate</summary><div class="form-grid">'+
 '<label class="span-2 payment-balance-field">Come viene calcolato il saldo?<select name="balance_mode" id="account-balance-mode">'+opt.map(o=>'<option value="'+o[0]+'" '+(mode===o[0]?'selected':'')+'>'+E(o[1])+'</option>').join("")+'</select></label>'+
 '<label>Gruppo<input name="group_name" value="'+E(a?.group_name||"")+'" placeholder="Famiglia"></label>'+
 '<label class="span-2">Note<textarea name="note" rows="2">'+E(a?.note||"")+'</textarea></label></div></details>'+
 '<label class="check-row span-2 payment-balance-field"><input type="checkbox" name="included" '+(!a||a.included?"checked":"")+'> Includi nel patrimonio</label>'+
 '<div class="form-foot span-2"><button type="button" class="btn" data-action="close-modal">Annulla</button><button class="btn primary" type="submit">Salva conto</button></div></form>'+
 (edit?'<hr class="separator"><div class="owner-callout"><strong>Proprietà del conto</strong>'+btn("Gestisci persone","owners","",a.account_id)+'</div><div class="owner-callout"><strong>Eliminazione conto</strong>'+btn("Elimina conto","delete-account-preview","danger",a.account_id)+'</div>':'');
}
function updateAccountKindUI(){
 const form=byId("account-form");if(!form)return;
 const kind=canonicalKind(form.elements.namedItem("kind").value);
 const isPayment=["paypal","amex"].includes(kind);
 form.querySelectorAll(".payment-balance-field").forEach(el=>el.style.display=isPayment?"none":"");
 form.querySelectorAll(".payment-funding-field").forEach(el=>el.style.display=isPayment?"":"none");

 const l=byId("account-initial-label"),c=byId("account-current-label");
 if(l)l.firstChild.textContent=kind==="brokerage"?"Capitale iniziale investito":kind==="loan"?"Debito iniziale":"Saldo iniziale";
 if(c)c.firstChild.textContent=kind==="brokerage"?"Valore attuale del portafoglio":kind==="loan"?"Debito residuo":"Saldo attuale";
 if(!form.dataset.edit&&!form.dataset.modeTouched){const m=form.elements.namedItem("balance_mode");if(m&&["ledger","manual"].includes(m.value))m.value=kind==="checking"?"ledger":"manual";}
 const help=byId("account-mode-help");if(help)help.textContent=kind==="brokerage"?"Inserisci il capitale iniziale; potrai aggiungere i valori mensili dalla sezione Investimenti.":kind==="deposit"?"I vincoli e le scadenze si registrano dalla sezione Conti deposito.":kind==="loan"?"Il debito residuo viene sottratto dal patrimonio. Inserisci pure una cifra positiva, sarà registrata con segno negativo.":"Per i conti correnti puoi scegliere il saldo derivato dai movimenti o il totale manuale.";
}
async function renderTransactions(){
 const filters=S.filters;
 const pageSize=[25,50,100].includes(Number(filters.txLimit))?Number(filters.txLimit):25;
 const options=new URLSearchParams({limit:String(pageSize),offset:String(filters.txOffset||0)});
 const selected={
  account_id:filters.txAccount||"",q:filters.txSearch||"",category:filters.txCategory||"",
  date_from:filters.txFrom||"",date_to:filters.txTo||"",direction:filters.txDirection||"all",
  kind:filters.txKind||""
 };
 for(const [key,value] of Object.entries(selected))if(value)options.set(key,value);
 if(filters.txMin!==""&&filters.txMin!==undefined)options.set("amount_min_minor",String(cv(filters.txMin)));
 if(filters.txMax!==""&&filters.txMax!==undefined)options.set("amount_max_minor",String(cv(filters.txMax)));
 const [result,suggestions,classification]=await Promise.all([
   api("/transactions?"+options),api("/links/suggestions"),api("/categories")
 ]);
 S.categoryNames=[...classification.categories,...classification.custom_categories];
 const cats=S.categoryNames.map(v=>({value:v,label:v}));
 const active=Boolean(selected.account_id||selected.q||selected.category||selected.date_from||
    selected.date_to||selected.direction!=="all"||selected.kind||filters.txMin||filters.txMax);
 const summary=Object.entries(result.summary_by_currency||{}).map(([code,values])=>
    '<div class="tx-summary-card"><span>'+E(code)+' · uscite</span><strong>'+E(eur(-values.expenses_minor,code))+
    '</strong><small>Entrate '+E(eur(values.income_minor,code))+' · Saldo movimenti '+E(eur(values.net_minor,code))+'</small></div>').join("");
 const page=filters.txOffset||0;
 const maxPages=Math.max(1,Math.ceil(result.total/pageSize));
 const currentPage=Math.min(maxPages,Math.floor(page/pageSize)+1);
 const groups=Object.entries(result.expenses_by_category||{}).flatMap(([currency,items])=>{
   const rows=Object.entries(items).sort((a,b)=>b[1]-a[1]).slice(0,14),top=Math.max(1,...rows.map(r=>r[1]));
   return rows.map(([cat,amount])=>
     '<button class="tx-category-stat'+(selected.category===cat?' on':'')+'" data-action="tx-pick-category" data-id="'+E(cat)+'">'+
     '<span>'+E(cat)+'</span><strong>'+E(eur(amount,currency))+'</strong><i style="--w:'+Math.max(4,Math.round(100*amount/top))+'%"></i></button>');}).join("");
 const empty=active?"Prova a modificare i filtri oppure premi Azzera ricerca.":"Importa un estratto conto o registra un movimento manualmente.";
 byId("content").innerHTML=heading("REGISTRO MOVIMENTI","Tutte le transazioni",
   "Cerca, filtra e correggi i tuoi movimenti. I dati originali della banca restano sempre intatti.",
   btn("+ Movimento manuale","new-tx")+" "+((S.accounts||[]).some(a=>a.kind==="amex")?btn("Ricollega American Express","cards-reconcile","")+" ":"")+btn("Classifica in automatico","category-bulk-preview","accent"))
 +'<section class="filterbar"><div class="fb-row"><div class="fb-search"><svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>'+
 '<label for="tx-search" class="sr-only">Cerca per negozio, causale o categoria</label>'+
 '<input id="tx-search" type="search" placeholder="Cerca negozio, causale, categoria…" value="'+E(selected.q)+'"></div>'+
 '<select id="tx-account-filter" class="chip-select'+(selected.account_id?' on':'')+'" aria-label="Conto">'+selectorOptions(accountOptions(),selected.account_id,"Conto: tutti")+'</select>'+
 '<select id="tx-category-filter" class="chip-select'+(selected.category?' on':'')+'" aria-label="Categoria">'+selectorOptions(cats,selected.category,"Categoria: tutte")+'</select>'+
 '<button type="button" class="chip-btn'+(selected.category==="Da classificare"?' on':'')+'" data-action="tx-unknown-filter">Da classificare</button>'+
 '<details class="popover"><summary class="chip-btn'+((selected.date_from||selected.date_to||selected.direction!=="all"||selected.kind||filters.txMin||filters.txMax)?' on':'')+'">Altri filtri</summary><div class="popover-body">'+
 '<div class="pop-title">Periodo</div><div class="pop-grid"><label>Dal<input id="tx-date-from" type="date" value="'+E(selected.date_from)+'"></label>'+
 '<label>Al<input id="tx-date-to" type="date" value="'+E(selected.date_to)+'"></label></div>'+
 '<div class="pop-title">Tipo</div><div class="pop-grid"><label>Entrate o uscite<select id="tx-direction-filter"><option value="all">Entrate e uscite</option>'+
 '<option value="expense" '+(selected.direction==="expense"?"selected":"")+'>Solo uscite</option>'+
 '<option value="income" '+(selected.direction==="income"?"selected":"")+'>Solo entrate</option></select></label>'+
 '<label>Operazione<select id="tx-kind-filter"><option value="">Tutte</option>'+
 Object.entries({ordinary:"Spese ed entrate",transfer:"Trasferimenti",investment:"Investimenti",ignore:"Esclusi dalle statistiche"}).map(([v,n])=>
 '<option value="'+v+'" '+(v===selected.kind?"selected":"")+'>'+n+'</option>').join("")+'</select></label></div>'+
 '<div class="pop-title">Importo (valore assoluto)</div><div class="pop-grid"><label>Minimo<input id="tx-amount-min" type="number" min="0" step="0.01" inputmode="decimal" value="'+E(filters.txMin??"")+'" placeholder="0"></label>'+
 '<label>Massimo<input id="tx-amount-max" type="number" min="0" step="0.01" inputmode="decimal" value="'+E(filters.txMax??"")+'" placeholder="Nessun limite"></label></div></div></details>'+
 btn("Applica","tx-search","primary")+(active?btn("Azzera","tx-clear","ghost"):"")+'</div></section>'+
 '<div class="tx-results-head"><div><h2>'+E(intnum(result.total))+' movimenti'+(active?" filtrati":"")+'</h2>'+
 '<p class="mini-note">Le righe di saldo iniziale e finale sono escluse. Le descrizioni originali non vengono mai sovrascritte.</p></div>'+
 '<div class="tx-summary">'+(summary||'<span class="mini-note">Nessuna somma per i filtri scelti.</span>')+'</div></div>'+
 (groups?'<details class="tx-categories-panel" open><summary>Spese per categoria</summary><div class="tx-category-stats">'+groups+'</div></details>':"")+
 (suggestions.length?'<div class="panel tx-paypal-panel"><div class="panel-head"><div><h2>Riconciliazione fonti di pagamento ↔ conti bancari</h2><p>Conferma le corrispondenze prima di associarle.</p></div>'+btn("Collega tutti PayPal ("+suggestions.length+")","paypal-link-all-ask","accent")+'</div>'+
 suggestions.slice(0,6).map(s=>'<div class="row-space" style="margin:8px 0"><span class="mini-note">'+E(s.source==="amex"?"American Express":"PayPal")+' #'+s.paypal_id+' · Banca #'+s.ing_id+' · '+E(eur(s.amount_minor,s.currency))+'</span>'+btn("Collega","approve-link","accent",s.paypal_id+","+s.ing_id)+'</div>').join("")+(suggestions.length>6?'<p class="mini-note">…e altri '+(suggestions.length-6)+'. Usa «Collega tutti» per farli in un colpo.</p>':'')+'</div>':"")+
 (result.rows.length?'<div class="table-shell"><table class="data-table tx-data-table"><thead><tr><th>Data</th><th>Operazione</th><th>Conto</th><th>Categoria</th><th class="align-right">Importo</th><th></th></tr></thead><tbody>'+
 result.rows.map(x=>'<tr'+(x.card_cycle&&x.card_cycle.role!=="item"?' class="amex-row-tr" data-card-tx="'+x.id+'" title="Clicca per vedere i movimenti Amex"':'')+'><td class="mono tx-date">'+E(itDate(x.date))+'</td><td class="tx-description-cell" title="'+E(x.description)+'">'+(x.card_cycle&&x.card_cycle.role!=="item"?'<button type="button" class="link-btn amex-open" data-action="card-cycle" data-id="'+x.id+'"><strong>'+E(x.display_description||x.description)+'</strong></button>':'<strong>'+E(x.display_description||x.description)+'</strong>')+
 (x.card_cycle?'<span class="amex-badge">'+(x.card_cycle.role==="item"?'Addebitato su American Express':x.card_cycle.status==="exact"?'Dettaglio American Express · '+x.card_cycle.count+' movimenti':'Addebito American Express')+'</span>':'')+
 (x.linked_paypal_id?'<span class="mini-note">Descrizione PayPal verificata</span>':'')+
 (x.note?'<span class="tx-note-short" title="'+E(x.note)+'">Nota: '+E(x.note.slice(0,65))+(x.note.length>65?'…':'')+'</span>':'')+
 '</td><td>'+E(accountName(x.account_id))+'</td><td>'+categoryQuickSelect(x)+'</td><td class="align-right mono '+(x.amount_minor>=0?"positive":"negative")+
 '"><strong>'+E(eur(x.amount_minor,x.currency))+'</strong></td><td>'+((x.card_cycle&&x.card_cycle.role!=="item")?btn("Vedi movimenti Amex","card-cycle","accent",x.id)+" ":"")+(((x.category_display||x.category||"Da classificare")==="Da classificare")?btn("Identifica online","identify-web","accent",x.id)+" ":"")+btn("Dettagli","tx-detail","",x.id)+'</td></tr>').join("")+'</tbody></table></div>':
 sectionEmpty("Nessun movimento da mostrare",empty))+
 txPager(result.total,page,pageSize);
}

function txPager(total,offset,size){
 const pages=Math.max(1,Math.ceil(total/size)),cur=Math.min(pages,Math.floor(offset/size)+1);
 const set=new Set([1,pages,cur-1,cur,cur+1]);if(cur<=3)[2,3].forEach(n=>set.add(n));if(cur>=pages-2)[pages-1,pages-2].forEach(n=>set.add(n));
 const nums=[...set].filter(n=>n>=1&&n<=pages).sort((a,b)=>a-b);let out="",prev=0;
 for(const n of nums){if(n-prev>1)out+='<span class="pg-gap">…</span>';
  out+='<button type="button" class="pg-num'+(n===cur?' on':'')+'" data-action="tx-page" data-id="'+n+'"'+(n===cur?' aria-current="page"':'')+'>'+n+'</button>';prev=n;}
 const from=total?offset+1:0,to=Math.min(total,offset+size);
 return '<nav class="tx-pagination" aria-label="Pagine movimenti"><span>Mostrando '+E(intnum(from))+'–'+E(intnum(to))+' di '+E(intnum(total))+' movimenti</span>'+
 '<div class="pg-bar">'+(cur>1?btn("← Precedente","tx-prev",""):"")+out+(cur<pages?btn("Successiva →","tx-next",""):"")+(cur<pages?btn("Ultima","tx-page","",pages):"")+'</div>'+
 '<label class="pg-size">Per pagina <select id="tx-page-size">'+[25,50,100].map(n=>'<option value="'+n+'"'+(n===size?' selected':'')+'>'+n+'</option>').join("")+'</select></label></nav>';
}
function itDate(date){
 const d=new Date(String(date)+"T12:00:00");
 return Number.isNaN(d.getTime())?String(date):new Intl.DateTimeFormat("it-IT",{day:"2-digit",month:"short",year:"numeric"}).format(d);
}
function categoryQuickSelect(tx){
 if(tx.card_cycle&&tx.card_cycle.role!=="item"&&tx.card_cycle.status==="exact")
  return '<span class="amex-category-tag" title="Addebito cumulativo: le categorie sono nei singoli acquisti">American Express</span>';
 const current=tx.category_display||tx.category||"Da classificare";
 const choices=[...new Set([...(S.categoryNames||[]),current])];
 return '<select class="tx-category-picker '+(current==="Da classificare"?"tx-unknown":"")+'" data-quick-category="'+tx.id+'" aria-label="Categoria del movimento '+E(tx.display_description||tx.description)+'">'+
 choices.map(c=>'<option value="'+E(c)+'" '+(c===current?'selected':'')+'>'+E(c)+'</option>').join("")+'</select>';
}
function categoryOptionsHtml(current=""){const cats=[...new Set([...(S.categoryNames||[]),current].filter(Boolean))];return '<select name="category"><option value="">Scegli una categoria</option>'+cats.map(v=>'<option value="'+E(v)+'" '+(v===current?'selected':'')+'>'+E(v)+'</option>').join("")+'</select>';}
function newTxForm(){
 return '<form id="manual-tx-form" class="form-grid"><label>Conto<select name="account_id" required>'+selectorOptions(accountOptions(),"","Seleziona un conto")+'</select></label><label>Data<input type="date" name="date" required value="'+new Date().toISOString().slice(0,10)+'"></label><label class="span-2">Descrizione<input name="description" required maxlength="800"></label><label>Importo (+ accredito / - addebito)<input name="amount" type="number" step="0.01" required></label><label>Tipo<select name="kind"><option value="ordinary">Spesa o entrata</option><option value="transfer">Trasferimento</option><option value="investment">Investimento</option><option value="ignore">Ignora nelle statistiche</option></select></label><label>Categoria'+categoryOptionsHtml()+'</label><label class="span-2">Nota<textarea name="note" rows="3"></textarea></label><div class="form-foot span-2"><button class="btn primary" type="submit">Salva movimento</button></div></form>';
}
async function transactionDetail(id){
 const tx=await api("/transactions/"+id);
 S.selectedTx=id;
 const comments=await api("/transactions/"+id+"/comments");
 openModal("Movimento #"+id,'<div class="hint">Dati bancari originali conservati per audit e deduplicazione. '+(tx.linked_paypal_id?'Descrizione acquisto PayPal verificata: '+E(tx.display_description)+'; descrizione ING originaria: '+E(tx.description):'')+'</div><form id="tx-edit-form" class="form-grid" style="margin-top:15px"><label>Data<input name="date" type="date" value="'+E(tx.date)+'" required></label><label>Importo<input name="amount" type="number" step="0.01" value="'+E((tx.amount_minor/100).toFixed(2))+'" required></label><label class="span-2">Nome breve (facoltativo)<input name="display_name" maxlength="120" placeholder="Es. Interessi BBVA o Spesa supermercato" value="'+E(tx.user_label||"")+'"><span class="mini-note">Modifica soltanto la visualizzazione: la causale bancaria originale resta a disposizione.</span></label><label class="span-2">Causale bancaria originale<input name="description" readonly value="'+E(tx.description)+'"></label><label>Categoria'+categoryOptionsHtml(tx.category||tx.category_display||'')+'</label><label>Tipo<select name="kind">'+["ordinary","transfer","investment","ignore"].map(k=>'<option value="'+k+'" '+(tx.kind===k?"selected":"")+'>'+E(({ordinary:"Ordinario",transfer:"Trasferimento",investment:"Investimento",ignore:"Escluso"}[k]))+'</option>').join("")+'</select></label><label class="span-2">Nota<textarea name="note" rows="3">'+E(tx.note||"")+'</textarea></label><label class="span-2 check-row category-learn-label"><input type="checkbox" name="remember_category"> Ricorda questa categoria per le future operazioni con la stessa descrizione bancaria</label><label class="span-2 check-row category-learn-label"><input type="checkbox" name="remember_name"> Ricorda anche il nome breve per operazioni dello stesso commerciante</label><p class="mini-note span-2">Suggerita: '+E(tx.category_display||"Da classificare")+'. Il documento bancario originale rimane sempre disponibile.</p><div class="form-foot span-2"><button class="btn primary" type="submit">Salva modifiche</button></div></form><hr class="separator"><strong>Commenti</strong><div class="stack">'+(comments.length?comments.map(c=>'<div class="hint">'+E(c.body)+'<div class="mini-note">'+E(c.created_at.slice(0,10))+'</div></div>').join(""):'<p class="mini-note">Nessun commento.</p>')+'</div><form id="tx-comment-form" class="stack" style="margin-top:12px"><textarea name="body" required maxlength="4000" placeholder="Aggiungi un commento..."></textarea><button class="btn accent">Aggiungi commento</button></form><details><summary class="mini-note" style="margin-top:16px">Dati originali del documento</summary><pre class="mini-note" style="white-space:pre-wrap;overflow-wrap:anywhere">'+E(JSON.stringify(tx.raw,null,2))+'</pre></details>');
}
async function renderImports(){
 const items=await api("/imports");
 byId("content").innerHTML=heading("CENTRO IMPORTAZIONI","Importa in sicurezza","Carica un estratto conto e controlla l'anteprima: nulla viene registrato senza la tua conferma.","")
 +'<div class="panel"><div class="panel-head"><div><h2>Nuova importazione</h2><p>Non modifichiamo mai i tuoi file originali. Nessuna importazione viene contabilizzata senza conferma.</p></div></div>'
 +'<form id="import-form" class="form-grid" style="grid-template-columns:1fr"><label>Conto di destinazione<select name="account_id" required>'+selectorOptions(accountOptions(),S.lastImportAccount||"","Seleziona il conto")+'</select></label><label class="dropzone"><input name="file" type="file" accept=".csv,.xlsx,.pdf" required><svg class="ic dz-ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M12 17v-6M9.5 13.5 12 11l2.5 2.5"/></svg><strong class="dz-title">Trascina qui il documento</strong><small class="dz-sub">oppure clicca per scegliere un file</small><span class="formats"><span class="badge">CSV</span><span class="badge">Excel</span><span class="badge">PDF</span><span class="badge pos">ING</span><span class="badge pos">BBVA</span></span><small class="dz-sub">Altri istituti: abbini tu le colonne nell’anteprima</small><span class="dz-file" hidden></span></label><div class="span-2"><button class="btn primary" type="submit">Controlla l’anteprima</button></div></form><div class="warning">I saldi iniziale/finale sono riepiloghi e non entrate. I file originali non vengono salvati; righe, movimenti e anteprime risiedono nel database SQLite locale (cartella data/). Verifica le righe dubbie prima di confermare.</div></div>'
 +(S.batch?'<div id="batch-display" class="panel" style="margin-top:18px"></div>':'')
 +'<div class="section-line"><h2 class="section-title">Importazioni recenti</h2></div>'
 +(items.length?'<div class="table-shell"><table class="data-table"><thead><tr><th>File</th><th>Conto</th><th>Data</th><th>Stato</th><th></th></tr></thead><tbody>'+items.map(b=>'<tr><td><strong>'+E(b.filename)+'</strong></td><td>'+E(accountName(b.account_id))+'</td><td>'+E(b.created_at.slice(0,10))+'</td><td><span class="chip">'+E(b.status)+'</span></td><td>'+btn("Apri","open-batch","",b.id)+' '+btn("Elimina","delete-import","danger",b.id)+'</td></tr>').join("")+'</tbody></table></div>':sectionEmpty("Ancora nessuna importazione","Gli estratti che carichi compariranno qui."));
 if(S.batch)drawBatch();
}
function drawBatch(){
 const b=S.batch;
 if(!b)return;
 const target=byId("batch-display");
 if(!target)return;
 const columns=["date","value_date","description","amount","credit","debit","currency","running_balance","notes","movement_type","status","reference"];
 const names={date:"Data operazione *",value_date:"Data valuta",description:"Descrizione *",amount:"Importo con segno",credit:"Entrate",debit:"Uscite",currency:"Valuta (codice)",running_balance:"Saldo progressivo / Disponibile",notes:"Note / Osservazioni",movement_type:"Tipo operazione",status:"Stato operazione",reference:"ID bancario univoco"};
 const mapping='<form id="mapping-form"><div class="mapping-grid">'+columns.map(col=>'<label class="stack">'+names[col]+'<select name="'+col+'">'+selectorOptions(b.headers.map(h=>({value:h,label:h})),b.mapping[col]||"","Non assegnata")+'</select></label>').join("")+'</div><div class="form-foot"><button class="btn" type="submit">Aggiorna associazione colonne</button></div></form>';
 const pageSize=100;
 const pages=Math.max(1,Math.ceil(b.rows.length/pageSize));
 S.previewPage=Math.min(Math.max(0,S.previewPage||0),pages-1);
 if(!S.importExcluded)S.importExcluded=new Set();
 const pg=S.previewPage;
 const ready=b.rows.filter(x=>x.status==="new"&&!S.importExcluded.has(x.id)).length;
 target.innerHTML='<div class="panel-head"><div><h2>Anteprima: '+E(b.filename)+'</h2><p>'+b.rows.length+' righe rilevate · '+E(accountName(b.account_id))+'</p></div><span class="chip '+(["confirmed","already_imported"].includes(b.status)?"green":"amber")+'">'+E(b.status==="already_imported"?"Già importato":b.status==="confirmed"?"Confermato":b.status==="preview"?"Da confermare":"Associa colonne")+'</span></div>'
 +(b.duplicate_upload?'<div class="hint"><strong>File già presente:</strong> nessuna seconda copia è stata aggiunta alla cronologia delle importazioni. Le transazioni non vengono inserite di nuovo.</div>':"")
 +(b.statement_account?.detected?'<div class="statement-identity"><strong>Identificativo bancario verificabile</strong><span>Documento '+E(b.statement_account.issuer)+' · conto terminante in '+E(b.statement_account.last4)+' · '+E(b.statement_account.label)+'</span><small>Il numero completo non è conservato nel database. Wallet impedisce di importare questo documento nel conto di un’altra persona già associato a un diverso identificativo.</small></div>':"")
 +(b.mapping_profile_reused?'<div class="hint">Mappatura bancaria già approvata: riconoscimento automatico per questo istituto.</div>':"")
 +(b.reconciliation?(b.reconciliation.balanced?'<div class="hint"><strong>Riconciliazione corretta.</strong> Saldo iniziale '+E(eur(b.reconciliation.opening_minor,b.reconciliation.currency))+' + movimenti '+E(eur(b.reconciliation.sum_movements_minor,b.reconciliation.currency))+' = saldo finale '+E(eur(b.reconciliation.closing_minor,b.reconciliation.currency))+'; differenza zero. Le righe dei saldi NON sono transazioni.</div>':'<div class="warning"><strong>Riconciliazione da controllare.</strong> Differenza '+E(eur(b.reconciliation.difference_minor,b.reconciliation.currency))+'; righe incerte '+b.reconciliation.unverified_count+'.</div>'):"")
 +(b.legacy_balance_transactions?'<div class="warning">Questo file era stato importato prima della correzione: '+b.legacy_balance_transactions+' saldi risultano come transazioni. Controlla i movimenti anomali prima di confermare.</div>':"")
 +(b.warnings||[]).map(w=>'<div class="warning">'+E(w)+'</div>').join("")
 +'<details '+(ready===0?'open':'')+'><summary class="section-title" style="cursor:pointer;margin-bottom:15px">Associazione colonne (personalizzabile)</summary>'+mapping+'</details><hr class="separator">'
 +'<div class="row-space"><div><strong>Movimenti identificati</strong><div class="mini-note">Nuovi: '+ready+' · Duplicati: '+(b.counts.duplicate||0)+' · Da verificare: '+(b.counts.review||0)+' · Ignorati: '+(b.counts.ignored||0)+'</div></div>'+(!["confirmed","already_imported"].includes(b.status)?'<button class="btn primary" data-action="confirm-import" '+(!ready?"disabled":"")+'>Conferma '+ready+' nuovi movimenti</button>':'<span class="chip green">'+(b.status==="already_imported"?"Documento già importato":"Importazione confermata")+'</span>')+'</div>'
 +'<div class="table-shell preview-box" style="margin-top:18px"><table class="data-table"><thead><tr><th>Importa</th><th>Data</th><th>Descrizione</th><th>Importo</th><th>Stato</th></tr></thead><tbody>'+b.rows.slice(pg*pageSize,(pg+1)*pageSize).map(r=>'<tr><td><input class="import-check" type="checkbox" value="'+r.id+'" '+(r.status==="new"?(S.importExcluded.has(r.id)?"":"checked"):"disabled")+ '></td><td>'+E(r.date||"—")+'</td><td><strong>'+E(r.description||"Da verificare")+'</strong>'+(r.issue?'<div class="mini-note">'+E(r.issue)+'</div>':'')+'</td><td class="mono">'+(r.amount_minor==null?"—":E(eur(r.amount_minor,r.currency)))+'</td><td>'+pill(r.status)+'</td></tr>').join("")+'</tbody></table></div><p class="mini-note">Le righe in revisione non vengono inserite automaticamente. Pagina '+(pg+1)+' di '+pages+' · fino a '+b.rows.length+' righe controllabili.</p><div class="actions"><button class="btn" data-action="preview-prev" '+(pg===0?"disabled":"")+'>← Precedente</button><button class="btn" data-action="preview-next" '+(pg>=pages-1?"disabled":"")+'>Successiva →</button>'+btn("Elimina questa importazione","delete-import","danger",b.id)+'</div>';
}
function balanceSparkline(rows){
 const values=rows.map(r=>r.amount_minor/100);
 if(values.length<2)return '<p class="mini-note">Il grafico apparirà dopo due rilevazioni.</p>';
 const min=Math.min(...values),max=Math.max(...values),span=max-min||1;
 const points=values.map((v,i)=>(12+i*276/(values.length-1)).toFixed(1)+','+(83-(v-min)/span*65).toFixed(1)).join(' ');
 return '<svg class="investment-sparkline" viewBox="0 0 300 100" role="img" aria-label="Andamento storico del saldo del conto, senza rettifica per versamenti e prelievi"><line x1="12" y1="83" x2="288" y2="83" stroke="#dae5ed" stroke-width="1"/><polyline points="'+points+'" fill="none" stroke="#16876b" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>';
}
async function renderHoldings(){
 const [entries,deposits]=await Promise.all([api("/investments/overview"),api("/deposits")]);
 const known=entries.filter(x=>x.currency==="EUR"&&x.current_minor!=null),profits=known.filter(x=>x.profit_ex_flows_minor!=null);
 byId("content").innerHTML=heading("MONITORAGGIO PATRIMONIO","Investimenti","Un conto per ogni piattaforma. Aggiorna il valore quando vuoi, oppure registra un versamento o un prelievo.",btn("+ Conto investimento","new-investment-account"))
 +'<div class="metrics">'+moneyMetric("VALORE DEI CONTI EUR",eur(known.reduce((a,x)=>a+x.current_minor,0)),"Ultime valutazioni disponibili",true)+
 moneyMetric("GUADAGNO SENZA FLUSSI",profits.length?eur(profits.reduce((a,x)=>a+x.profit_ex_flows_minor,0)):"Da completare","Esclude versamenti/prelievi, non le imposte")+
 moneyMetric("CONTI INVESTIMENTO",String(entries.length),"Piattaforme monitorate")+'</div>'
 +(entries.length?'<div class="account-grid investment-grid">'+entries.map(x=>
 '<article class="account-card investment-card"><div class="row-space"><div><div class="investment-provider">'+E(x.provider)+'</div><h3>'+E(x.name)+'</h3></div><span class="chip">Investimento</span></div>'+
 '<div class="investment-value">'+E(eur(x.current_minor,x.currency))+'</div>'+
 '<div class="mini-note">'+(x.latest_date?'Ultimo aggiornamento: '+E(x.latest_date):'Nessuna rilevazione')+'</div>'+
 balanceSparkline((x.history||[]).map(r=>({amount_minor:r.value_minor})))+
 '<div class="investment-breakdown"><div><span>Capitale iniziale</span><strong>'+E(eur(x.initial_minor,x.currency))+'</strong></div>'+
 '<div><span>Versamenti</span><strong>'+E(eur(x.contributed_minor,x.currency))+'</strong></div>'+
 '<div><span>Prelievi</span><strong>'+E(eur(x.withdrawn_minor,x.currency))+'</strong></div>'+
 '<div class="investment-profit"><span>Guadagno/perdita senza flussi</span><strong class="'+(x.profit_ex_flows_minor>=0?"positive":"negative")+'">'+E(eur(x.profit_ex_flows_minor,x.currency))+'</strong></div></div>'+
 '<div class="row-space card-actions">'+btn("+ Aggiorna","new-manual-value","primary",x.account_id)+btn("Storico","manage-manual-values","",x.account_id)+'</div></article>').join("")+'</div>':
 sectionEmpty("Nessun conto investimento","Aggiungi Scalable, IC Markets o un altro broker e registra il capitale iniziale."))
 +'<p class="mini-note investment-disclaimer">Risultati calcolati sottraendo i versamenti e aggiungendo i prelievi successivi alla prima rilevazione. Non sono rendimenti annualizzati e non sottraggono imposte o commissioni non già incluse nel valore.</p>'+
 '<div class="section-line"><h2 class="section-title">Conti deposito</h2>'+btn("Gestisci depositi","go-deposits","")+'</div>'+
 (deposits.length?'<div class="account-grid">'+deposits.map(d=>'<article class="account-card"><div class="row-space"><strong>'+E(d.label)+'</strong><span class="chip">'+(d.days_to_maturity<0?"Scaduto":"Scade tra "+d.days_to_maturity+" giorni")+'</span></div><div class="account-balance">'+E(eur(d.principal_minor,S.accounts.find(a=>a.account_id===d.account_id)?.currency||"EUR"))+'</div><p class="mini-note">Tasso lordo '+E(d.annual_rate_percent)+'% · Scadenza '+E(d.maturity_date)+'</p></article>').join("")+'</div>':
 sectionEmpty("Nessun deposito","Aggiungi un vincolo per vedere capitale, interessi e scadenza."));
}
function holdingForm(){return '<form id="holding-form" class="form-grid"><label>Conto<select name="account_id" required>'+selectorOptions(accountOptions(),"","Seleziona un conto")+'</select></label><label>Tipo di strumento<select name="asset_type">'+Object.entries(assetNames).map(([k,v])=>'<option value="'+k+'">'+E(v)+'</option>').join("")+'</select></label><label>Simbolo / ISIN<input name="symbol" required placeholder="VWCE / BTC / ..."></label><label>Nome strumento<input name="name" required placeholder="Vanguard FTSE All-World"></label><label>Quantità<input name="quantity" required inputmode="decimal" value="1"></label><label>Prezzo per unità<input name="price_per_unit" inputmode="decimal" placeholder="Prezzo anche con molti decimali"></label><label>Costo totale (in valuta)<input name="cost" type="number" step="0.01"></label><label>Valuta<input name="currency" value="EUR" pattern="[A-Z]{3}" required></label><label>Data della quotazione<input name="price_date" type="date"></label><label class="span-2">Note<textarea name="notes" rows="3"></textarea></label><div class="form-foot span-2"><button class="btn primary">Salva posizione</button></div></form>';}
async function renderDeposits(){
 const deposits=await api("/deposits");
 const eligible=deposits.filter(d=>S.accounts.find(a=>a.account_id===d.account_id)?.currency==="EUR");
 const currency=id=>S.accounts.find(a=>a.account_id===id)?.currency||"EUR";
 byId("content").innerHTML=heading("CAPITALE VINCOLATO","Conti deposito",
  "Capitale, tasso lordo, interessi netti e data di scadenza. Niente posizioni finanziarie.",btn("+ Nuovo deposito","new-deposit"))
 +'<div class="metrics">'+moneyMetric("CAPITALE VINCOLATO EUR",eur(eligible.reduce((s,d)=>s+d.principal_minor,0)),"Somma dei vincoli EUR")+
 moneyMetric("INTERESSI LORDI PREVISTI",eur(eligible.reduce((s,d)=>s+d.estimated_gross_interest_minor,0)),"Stima fino alle scadenze")+
 moneyMetric("INTERESSI NETTI PREVISTI",eur(eligible.reduce((s,d)=>s+d.estimated_net_interest_minor,0)),"Al netto della sola imposta sugli interessi")+
 moneyMetric("IN SCADENZA",String(deposits.filter(d=>d.days_to_maturity>=0&&d.days_to_maturity<=30).length),"Entro 30 giorni")+'</div>'+
 (deposits.length?'<div class="account-grid deposit-grid">'+deposits.map(d=>'<article class="account-card deposit-card">'+
 '<div class="row-space"><div><div class="investment-provider">'+E(accountName(d.account_id))+'</div><h3>'+E(d.label)+'</h3></div>'+
 '<span class="chip '+(d.days_to_maturity<=30&&d.days_to_maturity>=0?"amber":"")+'">'+(d.days_to_maturity<0?"Scaduto":"Scade tra "+d.days_to_maturity+" giorni")+'</span></div>'+
 '<div class="investment-value">'+E(eur(d.principal_minor,currency(d.account_id)))+'</div>'+
 '<div class="investment-breakdown"><div><span>Tasso lordo annuo</span><strong>'+E(d.annual_rate_percent)+'%</strong></div>'+
 '<div><span>Interessi lordi stimati</span><strong>'+E(eur(d.estimated_gross_interest_minor,currency(d.account_id)))+'</strong></div>'+
 '<div class="investment-profit"><span>Interessi netti stimati</span><strong class="positive">'+E(eur(d.estimated_net_interest_minor,currency(d.account_id)))+'</strong></div>'+
 '<div><span>Imposta sugli interessi</span><strong>'+E(d.tax_percent)+'%</strong></div>'+ 
  '<div><span>Scadenza</span><strong>'+E(itDate(d.maturity_date))+'</strong></div></div>'+
 '<div class="row-space card-actions">'+btn("Modifica","edit-deposit","",d.id)+btn("Rimuovi","delete-deposit","",d.id)+'</div></article>').join("")+'</div>':
 sectionEmpty("Nessun vincolo registrato","Inserisci un deposito e la data di scadenza per monitorare gli interessi."))
 +'<p class="mini-note investment-disclaimer">Stima con interesse semplice e durata effettiva/365 giorni. L’imposta sugli interessi è configurabile per ogni vincolo; bollo, eventuali penali di svincolo e condizioni particolari non sono inclusi. Il capitale del vincolo non viene sommato una seconda volta al patrimonio.</p>';
}
function depositForm(){
 return '<div class="editor-intro"><div class="editor-mark">◷</div><div><strong>Registra un vincolo</strong><p>Capitale, tasso e scadenza. Tutto manuale e modificabile.</p></div></div>'+
 '<form id="deposit-form" class="form-grid">'+
 '<label class="span-2">Conto collegato<select name="account_id" id="deposit-account"><option value="__new__">+ Crea un nuovo conto deposito</option>'+
 S.accounts.map(x=>'<option value="'+E(x.account_id)+'">'+E(x.name+' · '+x.provider)+'</option>').join("")+'</select></label>'+
 '<label class="span-2" id="new-deposit-bank-label">Banca del nuovo conto<input name="new_bank" maxlength="100" placeholder="Es. Cherry Bank"></label>'+
 '<label class="span-2">Nome del vincolo<input name="label" maxlength="120" required placeholder="Es. Cherry Bank · Vincolo 5,40%"></label>'+
 '<label>Capitale depositato (€)<input name="principal" type="number" step="0.01" min="0" required placeholder="5000"></label>'+
 '<label>Tasso lordo annuo (%)<input name="annual_rate_percent" type="number" step="0.0001" min="0" max="100" required placeholder="5.40"></label>'+
 '<label>Data apertura<input name="start_date" type="date" required></label>'+
 '<label>Data scadenza<input name="maturity_date" type="date" required></label>'+
 '<label>Imposta sugli interessi (%)<input name="tax_percent" type="number" step="0.01" min="0" max="100" value="26" required></label>'+
 '<div class="span-2 deposit-preview" id="deposit-preview">Inserisci capitale e tasso per vedere gli interessi annui stimati.</div>'+
 '<details class="span-2 advanced-fields"><summary>Condizioni e note (facoltative)</summary><textarea name="notes" rows="2"></textarea></details>'+
 '<div class="form-foot span-2"><button class="btn primary" type="submit">Salva deposito</button></div></form>';
}
function updateDepositForm(){
 const form=byId("deposit-form");if(!form)return;
 const newAccount=form.elements.namedItem("account_id").value==="__new__";
 const bank=byId("new-deposit-bank-label");if(bank)bank.hidden=!newAccount;
 const input=form.elements.namedItem("new_bank");if(input)input.required=newAccount;
 const principal=Number(form.elements.namedItem("principal").value||0);
 const rate=Number(form.elements.namedItem("annual_rate_percent").value||0);
 const tax=Number(form.elements.namedItem("tax_percent").value||0);
 const preview=byId("deposit-preview");
 if(preview)preview.textContent=principal>0&&rate>=0?"Interessi annui indicativi · lordo "+eur(Math.round(principal*rate))+" · netto "+eur(Math.round(principal*rate*(1-tax/100)))+". Alla scadenza dipendono dalla durata effettiva; bollo escluso.":"Inserisci capitale e tasso per vedere gli interessi annui stimati.";
}
async function renderPeople(){
 byId("content").innerHTML=heading("PATRIMONIO FAMILIARE","Le persone","Conti personali e condivisi, con quote percentuali esplicite.",btn("+ Nuova persona","new-person"))
 +(S.people.length?'<div class="account-grid">'+S.people.map(p=>'<div class="account-card"><div class="account-head"><div class="owner-avatar" style="background:'+E(p.color)+'">'+E(p.name.slice(0,1).toUpperCase())+'</div><div><h3>'+E(p.name)+'</h3><div class="provider">'+S.accounts.filter(a=>a.owners.some(o=>o.person_id===p.id)).length+' conti associati</div></div></div><div class="mini-note">Per assegnare una quota apri «Gestisci» dal relativo conto.</div>'+btn("Modifica","edit-person","accent",p.id)+'</div>').join("")+'</div>':sectionEmpty("Nessuna persona registrata","Crea le persone del nucleo, poi associa uno o più conti a ciascuno."))
 +'<div class="warning">Le quote servono per le viste patrimoniali personali. Un conto condiviso al 50% contribuisce per il 50% a ciascuna persona. I conti senza proprietario non appaiono nei filtri per persona.</div>';
}
const valueNames={capital_in:"Versamento",capital_out:"Prelievo",account_total:"Saldo / patrimonio totale",cash_available:"Liquidità disponibile",
 invested_amount:"Capitale investito",unrealized_pnl:"Profitto/perdita non realizzato",
 margin_used:"Margine impegnato",collateral:"Garanzie / collaterale",
 credit_debt:"Debito / credito",other:"Altro valore"};
function manualValueForm(account,row){
 if(investmentKind(account.kind)){
 const type=["account_total","capital_in","capital_out"].includes(row?.value_type)?row.value_type:"account_total";
 return '<div class="editor-intro"><div class="editor-mark">↗</div><div><strong>Aggiorna '+E(account.name)+'</strong><p>Puoi inserire direttamente il guadagno o la perdita del mese, un saldo totale oppure un movimento di capitale.</p></div></div>'+
 '<form id="manual-value-form" class="form-grid"><input type="hidden" name="account_id" value="'+E(account.account_id)+'">'+
 '<label>Tipo aggiornamento<select name="value_type" id="investment-value-type">'+
 [["account_total","Valore totale del conto"],...(row?[]:[["monthly_gain","Guadagno / perdita del periodo"]]),["capital_in","Versamento"],["capital_out","Prelievo"]].map(([k,v])=>'<option value="'+k+'" '+(k===type?'selected':'')+'>'+v+'</option>').join("")+
 (row&&!["account_total","capital_in","capital_out"].includes(row.value_type)?'<option value="'+E(row.value_type)+'" selected>'+E(valueNames[row.value_type]||row.value_type)+'</option>':"")+'</select></label>'+
 '<label id="investment-amount-label">Importo ('+E(account.currency)+')<input name="amount" type="number" step="0.01" required value="'+(row?row.amount_minor/100:"")+'"></label>'+
 '<p class="mini-note span-2" id="investment-form-help">Se il conto è passato da 30.000 € a 30.500 €, inserisci 30500. Se preferisci inserire solo +500 €, scegli Guadagno / perdita del periodo.</p><label>Data<input name="as_of" type="date" required value="'+E(row?.as_of||new Date().toISOString().slice(0,10))+'"></label>'+
 '<label class="span-2">Descrizione<input name="label" maxlength="150" required value="'+E(row?.label||(type==="capital_in"?"Versamento":type==="capital_out"?"Prelievo":"Valore "+account.name))+'"></label>'+
 '<label class="span-2">Note facoltative<textarea name="notes" rows="2">'+E(row?.notes||"")+'</textarea></label>'+
 '<div class="form-foot span-2"><button class="btn primary" type="submit">Salva aggiornamento</button></div></form>';
 }


 const selected=row?.value_type||"account_total";
 return '<div class="editor-intro"><div class="editor-mark">◎</div><div><strong>Registra un valore verificabile</strong><p>'+
    E(account.name)+' · '+E(account.provider)+' · '+E(account.currency)+'</p></div></div>'+
  '<form id="manual-value-form" class="form-grid account-editor"><input type="hidden" name="account_id" value="'+E(account.account_id)+'">'+
  '<label class="span-2">Che cosa stai registrando?<select name="value_type">'+
   Object.entries(valueNames).map(([k,v])=>'<option value="'+k+'" '+(selected===k?"selected":"")+'>'+E(v)+'</option>').join("")+
  '</select></label>'+
  '<label>Importo ('+E(account.currency)+')<input name="amount" type="number" step="0.01" required value="'+(row?row.amount_minor/100:"")+'" placeholder="Es. 12000.00"></label>'+
  '<label>Data della valutazione<input name="as_of" type="date" required value="'+E(row?.as_of||new Date().toISOString().slice(0,10))+'"></label>'+
  '<label class="span-2">Descrizione<input name="label" maxlength="150" required placeholder="Es. Patrimonio Scalable al 14 ottobre" value="'+E(row?.label||"")+'"></label>'+
  '<label class="span-2">Note e provenienza (facoltative)<textarea name="notes" rows="3" maxlength="4000" placeholder="Valore osservato nell’app, dettaglio, strategia, ecc.">'+E(row?.notes||"")+'</textarea></label>'+
  '<div class="mode-explanation span-2"><strong>Un totale, non una somma arbitraria</strong><p>Le voci come liquidità, margine e profitto sono informazioni: non aumentano automaticamente il patrimonio. Selezionando l’opzione qui sotto e scegliendo il tipo <b>Saldo totale</b>, Wallet userà questo valore come patrimonio dell’intero conto, senza aggiungere transazioni o posizioni.</p></div>'+
  '<label class="check-row span-2"><input name="apply_to_total" type="checkbox" '+(row?.apply_to_total?"checked":"")+'> Usa questa valorizzazione TOTALE come saldo ufficiale del conto (sostituisce gli altri calcoli)</label>'+
  '<div class="form-foot span-2">'+btn("Annulla","close-modal","")+ '<button class="btn primary" type="submit">'+(row?"Salva valore":"Aggiungi valore")+'</button></div></form>';
}
async function showManualHistory(account_id){
 const account=S.accounts.find(a=>a.account_id===account_id);
 if(!account)return;
 const records=await api("/manual-values?account_id="+encodeURIComponent(account_id));
 const body=records.length?
  '<div class="history-stack">'+records.map(v=>
   '<div class="history-entry"><div><strong>'+E(v.label)+'</strong><div class="mini-note">'+
    E(v.as_of)+' · '+E(valueNames[v.value_type]||v.value_type)+
    (v.apply_to_total?' · <b>saldo applicato</b>':' · solo informativo')+
    '</div><div class="mono account-history-amount">'+E(eur(v.amount_minor,account.currency))+'</div>'+
    (v.notes?'<div class="mini-note">'+E(v.notes)+'</div>':'')+
    '</div><div class="history-actions">'+btn("Modifica","edit-manual-value","",v.id)+
    btn("Elimina","delete-manual-value","danger",v.id)+'</div></div>').join("")+'</div>'
   :sectionEmpty("Nessuna valorizzazione salvata","Puoi registrare un saldo, un margine o il valore di una posizione.");
 S.manualHistoryAccount=account_id;
 openModal("Storico valori · "+account.name,
   '<p class="mini-note">Valori ordinati per data, editabili senza alterare i movimenti importati.</p>'+body+
   '<div class="form-foot">'+btn("+ Nuovo valore","new-manual-value","primary",account_id)+'</div>');
}
function showRecoveryCodes(result){
 if(!Array.isArray(result.recovery_codes))return;
 S.recoveryCodes=result.recovery_codes.slice();
 const codes=result.recovery_codes.map((code,i)=>'<div class="recovery-code"><span>'+String(i+1).padStart(2,"0")+'</span><code>'+E(code)+'</code></div>').join("");
 openModal("Conserva i codici di recupero",
  '<div class="warning"><strong>Vengono mostrati soltanto ora.</strong> Copiali in un gestore password o conservali in un luogo protetto, diverso dal PC che ospita Wallet. Chi li conosce potrebbe reimpostare la password.</div>'+
  '<div class="recovery-code-list">'+codes+'</div>'+
  '<p class="mini-note">I codici sono monouso. Usandone uno per recuperare la password, tutti gli altri vengono sostituiti.</p>'+
  '<div class="form-foot">'+btn("Copia codici","copy-recovery","accent")+
  btn("Ho salvato i codici","close-modal","primary")+'</div>');
}
async function renderSettings(){
 const security=await api("/auth/security");
 byId("content").innerHTML=heading("PREFERENZE E PROTEZIONE","Impostazioni",
    "La password è unica per questo server Wallet e protegge l’accesso da tutti i tuoi dispositivi.")
 +'<div class="panel-grid equal">'+
 '<section class="panel security-panel"><div class="panel-head"><div><div class="eyebrow">PROTEZIONE ACCOUNT</div><h2>'+E(security.password_configured?"Password personale attiva":"Configura la password personale")+'</h2></div><span class="security-state">'+(security.password_configured?"✓ Configurata":"Configurazione iniziale")+'</span></div>'+
 '<p class="mini-note">'+(security.password_configured?"Cambia password quando vuoi. Le altre sessioni vengono disconnesse.":"Scegli una password personale.")+'</p>'+
 '<form id="password-form" class="stack"><label>Password attuale<input name="current_password" type="password" autocomplete="current-password" required></label>'+
 '<label>Nuova password (almeno 12 caratteri)<input name="new_password" type="password" minlength="12" maxlength="256" autocomplete="new-password" required></label>'+
 '<label>Ripeti nuova password<input name="confirm_password" type="password" minlength="12" maxlength="256" autocomplete="new-password" required></label>'+
 '<button class="btn primary" type="submit">'+(security.password_configured?"Aggiorna password":"Imposta la mia password")+'</button></form>'+
 '<hr class="separator"><div class="row-space"><div><strong>Codici di recupero</strong><p class="mini-note">'+
 security.recovery_codes_remaining+' codici validi. Le domande personali sono poco sicure: Wallet utilizza codici casuali monouso.</p></div>'+
 (security.password_configured?btn("Rigenera","rotate-codes","accent"):"")+'</div></section>'+
 (security.questions_enabled?'<section class="panel"><div class="panel-head"><h2>Domande di recupero</h2></div><p class="mini-note">Imposta due domande con risposte non pubbliche. Le risposte vengono conservate come hash. Questo metodo è meno sicuro dei codici casuali.</p><p class="mini-note">'+(security.questions_configured?"Domande già configurate: puoi modificarle.":"Nessuna domanda configurata.")+'</p><form id="questions-setup-form" class="stack"><label>Password Wallet attuale<input name="current_password" type="password" required></label><label>Prima domanda<input name="question_one" minlength="8" maxlength="200" required></label><label>Prima risposta<input name="answer_one" minlength="4" maxlength="200" autocomplete="off" required></label><label>Seconda domanda<input name="question_two" minlength="8" maxlength="200" required></label><label>Seconda risposta<input name="answer_two" minlength="4" maxlength="200" autocomplete="off" required></label><button class="btn primary" type="submit">Salva domande</button></form></section>':'')+
 '<section class="panel"><div class="panel-head"><h2>Backup privato</h2></div><p class="mini-note">Il database contiene conti, movimenti, note e impostazioni della password. Scarica una copia e cifrala prima di conservarla fuori dal server.</p><form id="backup-form" class="stack"><label>Password attuale<input name="current_password" type="password" autocomplete="current-password" required></label><button class="btn accent" type="submit">Scarica backup SQLite</button></form><div class="warning">Il backup scaricato non è cifrato. Non pubblicarlo su GitHub o in cartelle condivise.</div></section>'+
 '</div>'+ 
 '<div class="panel"><h2>Come leggere e aggiornare i saldi</h2><p class="mini-note">Movimenti = saldo iniziale + transazioni verificate. Saldo manuale = valore totale che sostituisce i movimenti. Posizioni = totale titoli e criptovalute inseriti. Le voci manuali informative non aumentano il capitale. Scegli la modalità corretta per non contare due volte lo stesso denaro.</p></div>';
}
function ownerForm(a){
 const cards=S.people.map(p=>{
  const share=a.owners.find(o=>o.person_id===p.id)?.share_percent||0;
  return '<div class="owner-entry"><div class="owner-identity"><span class="owner-dot" style="background:'+E(p.color)+'"></span>'+
     '<label class="check-row"><input type="checkbox" data-owner-id="'+p.id+'" '+(share?"checked":"")+'> '+E(p.name)+'</label></div>'+
     '<label class="owner-percent">Quota<input type="number" min="1" max="100" step="1" data-share-id="'+p.id+'" value="'+(share||100)+'"><span>%</span></label></div>';
 }).join("");
 return '<div class="editor-intro"><div class="editor-mark">◎</div><div><strong>Proprietà e quote</strong><p>Seleziona le persone che possiedono il conto. Le quote dei conti condivisi devono dare esattamente 100%.</p></div></div>'+
  '<form id="owners-form" class="stack"><div class="owner-list">'+
  (cards||sectionEmpty("Nessuna persona","Aggiungi prima i membri della famiglia."))+'</div>'+
  '<div class="owner-summary"><div><strong>Totale quote assegnate</strong><p class="mini-note">100% per un conto assegnato; 0% per lasciare il conto non attribuito.</p></div><strong id="owners-total">0%</strong></div>'+
  '<div class="owner-meter"><div id="owners-meter-fill"></div></div>'+
  '<div class="form-foot"><button class="btn primary" type="submit">Salva quote</button></div></form>';
}
function updateOwnersTotal(){
 const form=byId("owners-form");
 if(!form)return;
 const total=[...form.querySelectorAll("[data-owner-id]:checked")].reduce((sum,input)=>{
   return sum+Number(form.querySelector('[data-share-id="'+input.dataset.ownerId+'"]')?.value||0);
 },0);
 const label=byId("owners-total"),bar=byId("owners-meter-fill");
 if(label)label.textContent=total+"%";
 if(bar){bar.style.width=Math.min(100,Math.max(0,total))+"%";bar.style.background=total===100||total===0?"#17966f":"#e4a33c";}
}

const importAdminActions=new Set(["scan-balance","repair-balance","delete-import","delete-history","delete-undo"]);
async function handleImportAdmin(action,id){
 if(action==="scan-balance"){
   const result=await api("/maintenance/invalid-balance-rows");
   const details='<p class="mini-note">Le prime versioni potevano importare come transazioni anche le righe Saldo iniziale e Saldo finale. Questa riparazione conserva i dettagli originali nello storico.</p>';
   openModal("Correzione saldi da vecchie importazioni",details+
     '<div class="hint">Righe errate da correggere: <strong>'+result.count+'</strong></div>'+
     (result.count?'<div class="warning">Le transazioni modificate, collegate o commentate non verranno toccate senza una verifica.</div>'+
      btn("Rimuovi "+result.count+" saldi dalle transazioni","repair-balance","danger"):
      '<p class="mini-note">Nessuna riga di saldo contabilizzata erroneamente.</p>'));
   return;
 }
 if(action==="repair-balance"){
   if(!confirm("Correggere i saldi informativi già importati? I dati originali rimarranno consultabili nello storico."))return;
   const result=await payload("/maintenance/invalid-balance-rows",{confirm:true});
   closeModal();toast("Corrette "+result.corrected+" righe di saldo.");S.batch=null;
   await navigate("imports");return;
 }
 if(action==="delete-import"){
   const impact=await api("/imports/"+id+"/deletion-preview");
   const headingText=S.batch&&String(S.batch.id)===String(id)?S.batch.filename:"Importazione #"+id;
   const info='<div class="panel" style="padding:16px;margin:14px 0">'+
      '<div class="row-space"><span>Movimenti aggiunti originariamente</span><strong>'+impact.imported_count+'</strong></div>'+
      '<div class="row-space"><span>Movimenti che verrebbero rimossi</span><strong>'+impact.would_remove_transactions+'</strong></div>'+
      '<div class="row-space"><span>Movimenti presenti anche in altri estratti</span><strong>'+impact.would_keep_by_other_file+'</strong></div>'+
      '<div class="row-space"><span>Movimenti protetti (modificati/collegati)</span><strong>'+impact.protected_transactions+'</strong></div></div>';
   openModal("Gestisci importazione · "+headingText,
     '<p class="mini-note">Wallet conserva nel database le righe estratte e gli importi, non il file Excel/CSV originale.</p>'+
     info+
     '<div class="stack"><div class="hint"><strong>Solo storico:</strong> elimina il file dalla lista ma conserva tutte le transazioni già importate.</div>'+
     btn("Elimina solo lo storico","delete-history","",id)+
     '<div class="warning"><strong>Annulla importazione:</strong> elimina i movimenti esclusivi di questo file; quelli presenti anche in un altro estratto confermato rimangono. Modifiche, note e collegamenti impediscono un annullamento rischioso.</div>'+
     btn("Annulla importazione e movimenti","delete-undo","danger",id)+'</div>');
   return;
 }
 if(action==="delete-history"||action==="delete-undo"){
   const mode=action==="delete-history"?"history":"undo";
   const notice=mode==="undo"?
      "ATTENZIONE: elimini le transazioni ESCLUSIVE di questo file. Quelle presenti anche in altri estratti confermati rimangono.":
      "Lo storico del file verrà rimosso, ma tutte le transazioni rimarranno.";
   if(!confirm(notice+" Confermi?"))return;
   const result=await api("/imports/"+id+"?mode="+mode+"&confirm=true",{method:"DELETE"});
   if(S.batch&&String(S.batch.id)===String(id))S.batch=null;
   closeModal();toast("Storico eliminato; movimenti rimossi: "+result.removed_transactions+
                      "; conservati da altri estratti: "+result.retained_transactions_from_other_files);
   await navigate("imports");return;
 }
}

async function handleClick(event){
 const el=event.target.closest("button");
 if(!el)return;
 const tab=el.dataset.tab,action=el.dataset.action,id=el.dataset.id;
 if(tab){navigate(tab);return;}
 try{
 if(importAdminActions.has(action)){await handleImportAdmin(action,id);return;}
 if(action==="close-modal"){closeModal();return;}
 if(action==="go-deposits"){await navigate("deposits");return;}
  if(action==="go-investments"){await navigate("holdings");return;}
  if(action==="new-account"){S.editAccount=null;openModal("Aggiungi un conto",newAccountForm());updateAccountKindUI();}
  if(action==="new-investment-account"){S.editAccount=null;openModal("Nuovo conto investimento",newAccountForm());const k=byId("account-kind");k.value="brokerage";k.dispatchEvent(new Event("change",{bubbles:true}));}
 if(action==="edit-account"){const a=S.accounts.find(a=>a.account_id===id);S.editAccount=id;openModal("Gestisci "+a.name,newAccountForm(a));updateAccountKindUI();}
 if(action==="delete-account-preview"){
    const impact=await api("/accounts/"+encodeURIComponent(id)+"/deletion-preview");
    openModal("Elimina conto · "+impact.name,
      '<div class="warning"><strong>Operazione irreversibile.</strong> Eliminerai questo conto e tutti i suoi dati. Gli altri conti rimarranno disponibili.</div>'+
      '<div class="panel" style="padding:16px;margin:14px 0">'+
      '<div class="row-space"><span>Movimenti</span><strong>'+impact.transactions+'</strong></div>'+
      '<div class="row-space"><span>Importazioni</span><strong>'+impact.imports+'</strong></div>'+
      '<div class="row-space"><span>Vincoli</span><strong>'+impact.deposits+'</strong></div>'+
      '<div class="row-space"><span>Posizioni</span><strong>'+impact.holdings+'</strong></div>'+
      '<div class="row-space"><span>Valori manuali</span><strong>'+impact.manual_values+'</strong></div></div>'+
      '<form id="account-delete-form" class="stack"><input type="hidden" name="account_id" value="'+E(id)+'">'+
      '<label>Scrivi il nome esatto del conto per confermare: <strong>'+E(impact.name)+'</strong>'+
      '<input name="confirm_name" autocomplete="off" required></label>'+
      '<div class="form-foot">'+btn("Annulla","close-modal","")+
      '<button type="submit" class="btn danger">Elimina definitivamente</button></div></form>');
    return;
  }
  if(action==="owners"){const a=S.accounts.find(a=>a.account_id===id);S.editAccount=id;openModal("Proprietari e quote · "+a.name,ownerForm(a));updateOwnersTotal();}
 if(action==="new-person"){S.editPerson=null;openModal("Aggiungi persona",'<form id="person-form" class="form-grid"><label>Nome<input name="name" required maxlength="100" placeholder="Nome e cognome"></label><label>Colore<input name="color" type="color" value="#198d6d"></label><div class="span-2 form-foot"><button class="btn primary">Aggiungi persona</button></div></form>');}
 if(action==="show-recovery"){
  const box=byId("recovery-box");box.classList.toggle("hidden");
  if(!box.classList.contains("hidden")){
    try{
      const questions=await api("/auth/questions");
      byId("question-recovery").classList.toggle("hidden",!questions.configured);
      if(questions.configured){
        byId("recovery-question-one").firstChild.textContent=questions.question_one;
        byId("recovery-question-two").firstChild.textContent=questions.question_two;
      }
    }catch(ex){toast(ex.message,true);}
  }
  return;
 }
 if(action==="rotate-codes"){
  openModal("Rigenera i codici di recupero",'<p class="mini-note">I vecchi codici saranno annullati. I nuovi verranno visualizzati una sola volta.</p><form id="regen-form" class="stack"><label>Password Wallet attuale<input name="current_password" type="password" required autocomplete="current-password"></label><button class="btn primary" type="submit">Genera nuovi codici</button></form>');return;
 }
 if(action==="copy-recovery"){
  if(S.recoveryCodes?.length){await navigator.clipboard.writeText(S.recoveryCodes.join("\n"));toast("Codici copiati. Conservali in modo sicuro.");}return;
 }
 if(action==="new-manual-value"){
  const account=S.accounts.find(a=>a.account_id===id);
  if(!account)return toast("Conto non trovato",true);
  S.editManual=null;
  openModal("Aggiungi valore · "+account.name,manualValueForm(account));
  return;
 }
 if(action==="manage-manual-values"){
  await showManualHistory(id);return;
 }
 if(action==="edit-manual-value"){
  const all=await api("/manual-values");
  const row=all.find(x=>String(x.id)===String(id));
  if(!row)return toast("Valore non trovato",true);
  const account=S.accounts.find(a=>a.account_id===row.account_id);
  S.editManual=id;
  openModal("Modifica valore · "+account.name,manualValueForm(account,row));
  return;
 }
 if(action==="delete-manual-value"){
  if(!confirm("Eliminare questo valore manuale? Se era il saldo applicato, il saldo del conto verrà ricalcolato o risulterà da verificare."))return;
  const row=(await api("/manual-values")).find(x=>String(x.id)===String(id));
  await api("/manual-values/"+id,{method:"DELETE"});
  toast("Valore eliminato");
  await refreshBase();
  if(row)await showManualHistory(row.account_id);
  else closeModal();
  return;
 }
 if(action==="new-tx"){if(!S.accounts.length)return toast("Crea prima un conto",true);openModal("Nuovo movimento manuale",newTxForm());}
 if(action==="tx-detail"){await transactionDetail(id);}
 if(action==="tx-search"){
  const values={txAccount:"tx-account-filter",txCategory:"tx-category-filter",
    txFrom:"tx-date-from",txTo:"tx-date-to",txDirection:"tx-direction-filter",
    txKind:"tx-kind-filter",txMin:"tx-amount-min",txMax:"tx-amount-max",txSearch:"tx-search"};
  for(const [key,control] of Object.entries(values))S.filters[key]=byId(control)?.value?.trim()||"";
  if(S.filters.txFrom&&S.filters.txTo&&S.filters.txFrom>S.filters.txTo)
     return toast("La data iniziale è successiva alla data finale",true);
  if(S.filters.txMin&&S.filters.txMax&&Number(S.filters.txMin)>Number(S.filters.txMax))
     return toast("Importo minimo superiore al massimo",true);
  S.filters.txOffset=0;await navigate("transactions");return;
 }
 if(action==="category-bulk-preview"){
   const report=await api("/categories/auto-preview");
   const rows=Object.entries(report.by_category||{}).sort((a,b)=>b[1]-a[1]).slice(0,14)
      .map(([cat,count])=>'<div class="row-space auto-category-result"><span>'+E(cat)+'</span><strong>'+intnum(count)+'</strong></div>').join("");
   openModal("Classificazione automatica",
      '<div class="editor-intro"><div class="editor-mark">✓</div><div><strong>'+intnum(report.eligible)+' movimenti classificabili</strong>'+
      '<p>'+intnum(report.unresolved)+' senza una corrispondenza affidabile: rimarranno da verificare.</p></div></div>'+
      '<p class="mini-note">Solo regole locali o già confermate da te. Nessun dato bancario viene inviato su Internet.</p>'+
      (rows?'<div class="auto-category-preview">'+rows+'</div>':sectionEmpty("Nessuna regola applicabile","Puoi categorizzare una riga per insegnare il nome dell'esercente."))+
      (report.eligible?'<div class="form-foot">'+btn("Annulla","close-modal","")+btn("Conferma "+intnum(report.eligible)+" classificazioni","category-bulk-confirm","primary")+'</div>':""));
   return;
 }
 if(action==="category-bulk-confirm"){
   const report=await payload("/categories/auto-classify",{confirm:true});
   toast(intnum(report.updated)+" movimenti classificati");
   closeModal();await navigate("transactions");return;
 }
 if(action==="tx-unknown-filter"){S.filters.txCategory="Da classificare";S.filters.txOffset=0;await navigate("transactions");return;}
  if(action==="tx-clear"){
  for(const k of ["txAccount","txCategory","txFrom","txTo","txDirection","txKind","txMin","txMax","txSearch","txOffset"])
     delete S.filters[k];
  await navigate("transactions");return;
 }
 const ps=[25,50,100].includes(Number(S.filters.txLimit))?Number(S.filters.txLimit):25;
 if(action==="tx-prev"){S.filters.txOffset=Math.max(0,(S.filters.txOffset||0)-ps);await navigate("transactions");window.scrollTo(0,0);return;}
 if(action==="tx-page"){S.filters.txOffset=(Number(id)-1)*ps;await navigate("transactions");window.scrollTo(0,0);return;}
 if(action==="tx-next"){S.filters.txOffset=(S.filters.txOffset||0)+ps;await navigate("transactions");window.scrollTo(0,0);return;}
 if(action==="tx-pick-category"){S.filters.txCategory=id;S.filters.txOffset=0;await navigate("transactions");return;}

 if(action==="dash-spending-apply"){
  const from=byId("dash-date-from")?.value||"",to=byId("dash-date-to")?.value||"";
  if(from&&to&&from>to)return toast("La data iniziale è successiva alla finale",true);
  S.filters.dashFrom=from;S.filters.dashTo=to;
  S.filters.dashCategory=byId("dash-category-filter")?.value||"";
  await navigate("dashboard");return;
 }
 if(action==="dash-spending-clear"){
  delete S.filters.dashFrom;delete S.filters.dashTo;delete S.filters.dashCategory;
  await navigate("dashboard");return;
 }
 if(action==="browse-category"){
  S.filters.txCategory=id;S.filters.txAccount=S.filters.account||"";
  S.filters.txFrom=S.filters.dashFrom||"";S.filters.txTo=S.filters.dashTo||"";
  S.filters.txDirection="expense";S.filters.txOffset=0;
  await navigate("transactions");return;
 }
 if(action==="reset-filters"){S.filters.person="";S.filters.kind="";S.filters.account="";await navigate("dashboard");return;}
 if(action==="new-deposit"){S.editDeposit=null;openModal("Nuovo conto deposito / vincolo",depositForm());updateDepositForm();}
 if(action==="edit-deposit"){
  const all=await api("/deposits");const d=all.find(x=>String(x.id)===String(id));S.editDeposit=id;
  openModal("Modifica vincolo",depositForm());
  const v={account_id:d.account_id,label:d.label,principal:d.principal_minor/100,annual_rate_percent:d.annual_rate_percent,start_date:d.start_date,maturity_date:d.maturity_date,tax_percent:d.tax_percent,notes:d.notes};
  for(const [k,value] of Object.entries(v))byId("deposit-form").elements.namedItem(k).value=value;
  updateDepositForm();
 }
 if(action==="new-holding"){S.editHolding=null;openModal("Nuova posizione finanziaria",holdingForm());}
 if(action==="edit-holding"){
  const all=await api("/holdings");const p=all.find(x=>String(x.id)===String(id));S.editHolding=id;
  openModal("Modifica posizione",holdingForm());
  const v={account_id:p.account_id,asset_type:p.asset_type,symbol:p.symbol,name:p.name,quantity:p.quantity,price_per_unit:p.price_per_unit||"",cost:p.cost_minor==null?"":p.cost_minor/100,currency:p.currency,price_date:p.price_date||"",notes:p.notes};
  for(const [k,value] of Object.entries(v))byId("holding-form").elements.namedItem(k).value=value;
 }
 if(action==="go-accounts"){navigate("accounts");}
 if(action==="edit-person"){
  const p=S.people.find(x=>String(x.id)===String(id));S.editPerson=id;
  openModal("Modifica persona",'<form id="person-form" class="form-grid"><label>Nome<input name="name" required maxlength="100" value="'+E(p.name)+'"></label><label>Colore<input name="color" type="color" value="'+E(p.color)+'"></label><div class="form-foot span-2"><button class="btn primary">Salva persona</button></div></form>');
 }
 if(action==="paypal-link-all-ask"){
  const n=document.querySelector(".tx-paypal-panel .btn.accent")?.textContent.match(/\((\d+)\)/)?.[1]||"";
  openModal("Collega tutti PayPal",'<p>Collego automaticamente <strong>'+E(n)+'</strong> pagamenti PayPal al relativo addebito in banca, senza doppio conteggio. Le descrizioni originali restano intatte e i casi ambigui vengono saltati.</p><div class="form-foot">'+btn("Annulla","close-modal","")+btn("Collega tutti","paypal-link-all","primary")+'</div>');return;}
 if(action==="paypal-link-all"){const r=await payload("/reconciliation/paypal/link-all",{});closeModal();toast("Collegati "+r.linked+" movimenti PayPal"+(r.skipped?" · "+r.skipped+" saltati":""));navigate("transactions");return;}
 if(action==="approve-link"){const [left_tx_id,right_tx_id]=id.split(",").map(Number);await payload("/links",{left_tx_id,right_tx_id,kind:"paypal_mirror"});toast("Movimenti collegati senza doppio conteggio");navigate("transactions");}
 if(action==="delete-holding"){if(confirm("Eliminare definitivamente questa posizione?")){await api("/holdings/"+id,{method:"DELETE"});toast("Posizione eliminata");navigate("holdings");}}
 if(action==="delete-deposit"){if(confirm("Rimuovere questo vincolo?")){await api("/deposits/"+id,{method:"DELETE"});toast("Vincolo rimosso");navigate("deposits");}}
 if(action==="open-batch"){S.batch=await api("/imports/"+id);S.previewPage=0;S.importExcluded=new Set();navigate("imports");}
 if(action==="preview-prev"){S.previewPage=Math.max(0,(S.previewPage||0)-1);drawBatch();}
 if(action==="preview-next"){S.previewPage=(S.previewPage||0)+1;drawBatch();}
 if(action==="confirm-import"){if(!S.batch)return;const accepted_ids=S.batch.rows.filter(r=>r.status==="new"&&!S.importExcluded?.has(r.id)).map(r=>r.id);if(!accepted_ids.length)return toast("Non hai selezionato movimenti nuovi",true);const result=await payload("/imports/"+S.batch.id+"/confirm",{accepted_ids});toast(result.inserted+" movimenti importati, "+result.duplicates+" duplicati identificati");S.batch=await api("/imports/"+S.batch.id);await navigate("imports");}
 }catch(ex){toast(ex.message,true);}
}
async function handleForm(event){
 const form=event.target;if(!form.id)return;event.preventDefault();
 const f=new FormData(form);const val=k=>String(f.get(k)||"").trim();
 const nullableMoney=k=>val(k)===""?null:cv(val(k));
 try{
 let result;
 switch(form.id){
 case "login-form":
   result=await payload("/auth/login",{password:val("password")});S.csrf=result.csrf;form.reset();showApp();await navigate("dashboard");return;
 case "backup-form": {
   const res=await fetch("/api/backup",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","X-Wallet-CSRF":S.csrf},body:JSON.stringify({current_password:val("current_password")})});
   if(!res.ok)throw new Error(err(await res.json().catch(()=>null)));
   const url=URL.createObjectURL(await res.blob()),link=document.createElement("a");
   link.href=url;link.download="wallet-backup.sqlite3";link.click();URL.revokeObjectURL(url);
   form.reset();toast("Backup scaricato");return;}
 case "questions-setup-form":
    await payload("/auth/questions",{current_password:val("current_password"),question_one:val("question_one"),answer_one:val("answer_one"),question_two:val("question_two"),answer_two:val("answer_two")});
    toast("Domande salvate");await navigate("settings");return;
 case "question-recovery-form":
    if(val("new_password")!==val("confirm_password"))throw Error("Le password non coincidono");
    result=await payload("/auth/recover-questions",{answer_one:val("answer_one"),answer_two:val("answer_two"),new_password:val("new_password")});
    S.csrf=result.csrf;form.reset();byId("recovery-box").classList.add("hidden");
    showApp();await navigate("dashboard");showRecoveryCodes(result);return;
 case "recovery-form":
   if(val("new_password")!==val("confirm_password"))throw Error("Le password non coincidono");
   result=await payload("/auth/recover",{recovery_code:val("recovery_code"),new_password:val("new_password")});
   S.csrf=result.csrf;form.reset();byId("recovery-box").classList.add("hidden");
   showApp();await navigate("dashboard");showRecoveryCodes(result);return;
 case "password-form":
   if(val("new_password")!==val("confirm_password"))throw Error("Le password non coincidono");
   result=await payload("/auth/password",{current_password:val("current_password"),new_password:val("new_password")});
   S.csrf=result.csrf;
   await navigate("settings");showRecoveryCodes(result);return;
 case "regen-form":
   result=await payload("/auth/recovery-codes",{current_password:val("current_password")});
   S.csrf=result.csrf;
   await navigate("settings");showRecoveryCodes(result);return;
 case "manual-value-form":
   {const body={account_id:val("account_id"),value_type:val("value_type"),
      amount_minor:cv(val("amount")),as_of:val("as_of"),label:val("label"),
      notes:val("notes"),apply_to_total:f.has("apply_to_total")||
      (val("value_type")==="account_total"&&investmentKind(
        S.accounts.find(a=>a.account_id===val("account_id"))?.kind))};
    if(body.value_type==="monthly_gain"){
      if(S.editManual)throw Error("Modifica l'importo totale nello storico, o aggiungi un nuovo risultato.");
      await payload("/investments/monthly-change",{
        account_id:body.account_id,amount_minor:body.amount_minor,
        as_of:body.as_of,label:body.label,notes:body.notes});
      toast("Risultato del periodo registrato nel saldo del conto");
    }else if(!S.editManual&&["capital_in","capital_out"].includes(body.value_type)&&
        investmentKind(S.accounts.find(a=>a.account_id===body.account_id)?.kind)){
      await payload("/investments/capital-flow",{account_id:body.account_id,
        direction:body.value_type==="capital_in"?"in":"out",amount_minor:body.amount_minor,
        as_of:body.as_of,label:body.label,notes:body.notes});
      toast(body.value_type==="capital_in"?"Versamento registrato: il saldo è aggiornato":"Prelievo registrato: il saldo è aggiornato");
    }else{
      await payload(S.editManual?"/manual-values/"+S.editManual:"/manual-values",
        body,S.editManual?"PUT":"POST");
      toast(body.apply_to_total?"Valore totale aggiornato":"Movimento di capitale registrato");
    }
    closeModal();await navigate(S.tab==="holdings"?"holdings":"accounts");return;}

 case "account-delete-form":
    {const accountId=val("account_id");
     await api("/accounts/"+encodeURIComponent(accountId),{method:"DELETE",
       body:JSON.stringify({confirm_name:val("confirm_name")})});
     if(S.filters.account===accountId)S.filters.account="";
     S.editAccount=null;closeModal();toast("Conto eliminato");
     await navigate("accounts");return;}
  case "account-form":
   {const kind=val("kind"),isInvestment=investmentKind(kind);
    const debt=v=>v===null?null:-Math.abs(v);
    let opening=nullableMoney("opening"),manual=nullableMoney("manual"),mode=val("balance_mode");
    if(kind==="loan"){opening=debt(opening);manual=debt(manual);}
    if(mode==="manual"&&manual===null&&opening!==null)manual=opening;
    const body={name:val("name"),kind,opening_balance_minor:opening,
       manual_balance_minor:manual,balance_mode:mode,
       group_name:val("group_name"),note:val("note"),included:f.has("included")};
    const oldAccount=S.accounts.find(a=>a.account_id===S.editAccount);
    if(S.editAccount)result=await payload("/accounts/"+S.editAccount,body,"PATCH");
    else {body.provider=val("provider");body.currency=val("currency").toUpperCase();
      result=await payload("/accounts",body);}
    const amount=manual??opening;
    if(isInvestment&&mode==="manual"&&amount!==null&&
       (!S.editAccount||oldAccount?.manual_balance_minor!==amount)){
      await payload("/manual-values",{
        account_id:result.account_id,value_type:"account_total",amount_minor:amount,
        as_of:val("initial_date")||new Date().toISOString().slice(0,10),
        label:"Valore "+val("name"),notes:"",apply_to_total:true});
    }
    toast("Conto salvato");closeModal();await navigate(isInvestment?"holdings":"accounts");return;}
 case "owners-form":
   {let owners=[...form.querySelectorAll("[data-owner-id]:checked")].map(x=>({person_id:Number(x.dataset.ownerId),share_percent:Number(form.querySelector('[data-share-id="'+x.dataset.ownerId+'"]').value)}));
    await payload("/accounts/"+S.editAccount+"/owners",{owners},"PUT");toast("Quote aggiornate");closeModal();await navigate("accounts");return;}
 case "person-form":
   await payload(S.editPerson?"/people/"+S.editPerson:"/people",{name:val("name"),color:val("color")},S.editPerson?"PATCH":"POST");toast("Persona salvata");closeModal();navigate("people");return;
 case "manual-tx-form":
   await payload("/transactions",{account_id:val("account_id"),date:val("date"),description:val("description"),amount_minor:cv(val("amount")),kind:val("kind"),category:val("category")||null,note:val("note")||null});toast("Movimento salvato");closeModal();navigate("transactions");return;
 case "tx-edit-form":
   const before=await api("/transactions/"+S.selectedTx),txId=S.selectedTx;
   await payload("/transactions/"+S.selectedTx+"/display-name",{display_name:val("display_name")},"PUT");
   await payload("/transactions/"+S.selectedTx,{date:val("date"),amount_minor:cv(val("amount")),category:val("category")||null,note:val("note")||null,kind:val("kind"),remember_category:f.has("remember_category"),remember_name:f.has("remember_name")},"PATCH");toast("Movimento aggiornato");closeModal();await navigate("transactions");
   if(window.offerSimilar){const ch=[];
     const nn=(val("display_name")||"").trim(),on=(before.user_label||"").trim();
     if(nn&&nn!==on)ch.push({field:"name",value:nn});
     const nc=val("category");if(nc&&nc!==(before.category||""))ch.push({field:"category",value:nc});
     if(ch.length)window.offerSimilar(txId,ch);}
   return;
 case "tx-comment-form":
   await payload("/transactions/"+S.selectedTx+"/comments",{body:val("body")});toast("Commento aggiunto");closeModal();navigate("transactions");return;
 case "import-form":
   {let account=f.get("account_id"),file=f.get("file");
    if(!file?.size)throw Error("Seleziona un file");
    const data=new FormData();data.append("account_id",account);data.append("file",file);
    S.batch=await api("/imports/preview",{method:"POST",body:data});S.lastImportAccount=account;S.previewPage=0;S.importExcluded=new Set();
    toast("File analizzato. Controlla l’anteprima.");await navigate("imports");return;}
 case "mapping-form":
   {const mapping={};for(const [k,v] of f.entries())if(v)mapping[k]=v;
    S.batch=await payload("/imports/"+S.batch.id+"/mapping",{mapping},"PUT");S.previewPage=0;S.importExcluded=new Set();toast("Mappatura aggiornata");drawBatch();return;}
 case "deposit-form":
   {await payload(S.editDeposit?"/deposits/"+S.editDeposit:"/deposits",{
       account_id:val("account_id"),new_bank:val("new_bank")||null,
       label:val("label"),principal_minor:cv(val("principal")),
       annual_rate_percent:Number(val("annual_rate_percent")),
       start_date:val("start_date"),maturity_date:val("maturity_date"),
       tax_percent:Number(val("tax_percent")),notes:val("notes")},
       S.editDeposit?"PUT":"POST");
    toast("Deposito salvato");closeModal();await navigate("deposits");return;}
 case "holding-form":
   await payload(S.editHolding?"/holdings/"+S.editHolding:"/holdings",{account_id:val("account_id"),symbol:val("symbol"),name:val("name"),asset_type:val("asset_type"),currency:val("currency").toUpperCase(),quantity:val("quantity"),price_per_unit:val("price_per_unit")||null,cost_minor:nullableMoney("cost"),price_date:val("price_date")||null,notes:val("notes")},S.editHolding?"PUT":"POST");toast("Posizione salvata");closeModal();navigate("holdings");return;
 case "fx-form":
   await payload("/fx",{code:val("code").toUpperCase(),eur_per_unit:val("eur_per_unit"),as_of:val("as_of")},"PUT");toast("Cambio aggiornato");navigate("settings");return;
 }
 }catch(ex){if(form.id==="login-form"){byId("login-error").textContent=ex.message;byId("login-error").classList.remove("hidden");}else toast(ex.message,true);}
}
document.addEventListener("DOMContentLoaded",async()=>{
 byId("today").textContent=new Intl.DateTimeFormat("it-IT",{weekday:"long",day:"numeric",month:"long",year:"numeric"}).format(new Date());
 document.addEventListener("click",handleClick);
 document.addEventListener("submit",handleForm);
 document.addEventListener("change",async ev=>{
  if(ev.target.classList.contains("import-check")){
   if(!S.importExcluded)S.importExcluded=new Set();
   const rowId=Number(ev.target.value);
   if(ev.target.checked)S.importExcluded.delete(rowId);else S.importExcluded.add(rowId);
  }
  if(ev.target.id==="filter-person"){S.filters.person=ev.target.value;navigate("dashboard");}
  if(ev.target.id==="filter-kind"){S.filters.kind=ev.target.value;navigate("dashboard");}
  if(ev.target.id==="filter-account"){S.filters.account=ev.target.value;navigate("dashboard");}
   if(ev.target.id==="tx-page-size"){S.filters.txLimit=Number(ev.target.value);S.filters.txOffset=0;navigate("transactions");return;}
   if(ev.target.dataset.quickCategory){
     const id=ev.target.dataset.quickCategory,category=ev.target.value;
     try{ev.target.disabled=true;
       const body={category:category==="Da classificare"?null:category,remember_category:category!=="Da classificare"};
       try{await payload("/transactions/"+id,body,"PATCH");}
       catch(ex){if(ex.status!==422)throw ex;body.remember_category=false;await payload("/transactions/"+id,body,"PATCH");}
       toast("Categoria aggiornata. La preferenza sarà riutilizzata per lo stesso esercente quando riconoscibile.");
       await navigate("transactions");
       if(window.offerSimilar&&category!=="Da classificare")window.offerSimilar(+id,[{field:"category",value:category}]);}
     catch(ex){ev.target.disabled=false;toast(ex.message,true);}
   }
   if(ev.target.id==="investment-value-type"){
     const form=byId("manual-value-form"),kind=ev.target.value;
     if(form){
       const label=form.elements.namedItem("label"),help=byId("investment-form-help");
       const account=S.accounts.find(a=>a.account_id===form.elements.namedItem("account_id")?.value);
       const friendly=kind==="monthly_gain"?"Guadagno/perdita del periodo":kind==="capital_in"?"Versamento":kind==="capital_out"?"Prelievo":"Valore "+(account?.name||"investimento");
       if(label&&(!label.value||label.value.startsWith("Valore ")||label.value==="Versamento"||label.value==="Prelievo"))label.value=friendly;
       if(help)help.textContent=kind==="monthly_gain"?"Scrivi solo la variazione di questo periodo: +500 per un guadagno, -200 per una perdita. Il totale sarà aggiornato automaticamente.":kind==="account_total"?"Inserisci il valore totale del conto, non solo il profitto.":"Indica un importo positivo: i versamenti e i prelievi non sono guadagni o perdite.";
     }
   }
   if(ev.target.id==="deposit-account")updateDepositForm();
   if(ev.target.id==="account-kind"){const m=byId("account-balance-mode");if(m&&(!S.editAccount||m.value!=="holdings"))m.value=ev.target.value==="checking"?"ledger":"manual";updateAccountKindUI();}
  if(ev.target.id==="tx-account-filter"){/* Applica filtri raccoglie tutti i criteri prima del refresh */}
  if(ev.target.dataset.ownerId||ev.target.dataset.shareId)updateOwnersTotal();
 });
 document.addEventListener("input",ev=>{if(ev.target.dataset.shareId)updateOwnersTotal();if(ev.target.closest("#deposit-form"))updateDepositForm();});
 byId("modal-close").addEventListener("click",closeModal);
 byId("modal").addEventListener("click",ev=>{if(ev.target===byId("modal"))closeModal();});
 byId("mobile-nav").addEventListener("click",()=>document.querySelector(".sidebar").classList.toggle("open"));
 byId("logout-button").addEventListener("click",async()=>{try{await api("/auth/logout",{method:"POST"});}catch{}S.csrf=null;showLogin();});
 try{const session=await api("/auth/session");S.csrf=session.csrf;showApp();await navigate("dashboard");}catch{showLogin();}
});
