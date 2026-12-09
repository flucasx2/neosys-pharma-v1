"use strict";

const p7ReceptionState={scope:"",orders:[],details:new Map(),selected:null,epoch:0,busy:false};
const p7ReceptionRoot=()=>`/api/p7/organisations/${authState.me.organisation.id_organisation}`;
const p7ReceptionCan=(permission)=>authHas(permission);
const p7ReceptionId=()=>authState.me?.utilisateur?.id_utilisateur||"";
const p7Site=()=>authContext();

function p7Message(text,state="info"){
  const node=$("p7-message");node.textContent=text||"";if(text)node.dataset.state=state;else delete node.dataset.state;
}
function p7OperationMessage(text,state="info"){
  const node=$("p7-preparation-message");node.textContent=text||"";if(text)node.dataset.state=state;else delete node.dataset.state;
}
function p7ApiError(payload,status){
  const detail=payload?.detail;
  if(status===401)return "Session expirée. Reconnectez-vous.";
  if(status===403)return detail?.message||"Votre affectation ne permet pas cette opération.";
  if(status===423)return detail?.message||"Action verrouillée : le statut du bon ne permet plus cette opération.";
  if(status===404)return detail?.message||"La commande ou le bon n’est plus accessible dans ce site.";
  if(status===409)return detail?.message||"Les données ont changé. Actualisez avant de réessayer.";
  if(status===422)return detail?.message||(Array.isArray(detail)?detail.map(item=>item.msg).join(" · "):"Vérifiez les champs du formulaire.");
  if(status>=500)return "Erreur technique : le serveur n’a pas confirmé l’opération. Vérifiez son état avant une nouvelle tentative.";
  return detail?.message||"Le serveur n’a pas confirmé l’opération. Vérifiez son état avant une nouvelle tentative.";
}
async function p7Request(path,method="GET",body=null){
  const response=await authFetch(p7ReceptionRoot()+path,{method,body:body===null?undefined:JSON.stringify(body)});
  let payload=null;try{payload=await response.json();}catch{}
  if(!response.ok)throw Object.assign(new Error(p7ApiError(payload,response.status)),{status:response.status,code:payload?.detail?.code});
  return payload;
}
async function p7P6OrderDetail(id){
  if(!p7ReceptionCan("commande_fournisseur.consulter"))return null;
  const org=authState.me.organisation.id_organisation;
  const response=await authFetch(`/api/fournisseurs/organisations/${org}/commandes/${id}`);
  let payload=null;try{payload=await response.json();}catch{}
  if(response.status===403)return null;
  if(!response.ok)throw new Error(p7ApiError(payload,response.status));
  return payload;
}
function p7Date(value){if(!value)return "—";const d=new Date(value);return Number.isNaN(d.valueOf())?"—":new Intl.DateTimeFormat("fr-FR",{dateStyle:"short",timeStyle:value.includes("T")?"short":undefined,timeZone:"Africa/Libreville"}).format(d);}
function p7Cell(row,value){const cell=document.createElement("td");cell.textContent=value??"—";row.append(cell);return cell;}
function p7Status(state){return ({NON_RECEPTIONNEE:"Non réceptionnée",PARTIELLEMENT_RECUE:"Partiellement réceptionnée",COMPLETEMENT_RECUE:"Complètement réceptionnée",BROUILLON:"Brouillon",CONFIRME:"Confirmé",ABANDONNE:"Abandonné"})[state]||state||"—";}
function p7LocationName(id){return p7Site()?.emplacements.find(location=>location.id_emplacement===id)?.nom||id||"Emplacement inconnu";}
function p7Locations(permission="reception_fournisseur.preparer"){
  return (p7Site()?.emplacements||[]).filter(location=>location.permissions?.includes(permission));
}
function p7Key(scope,fingerprint=null){
  const key=`neosys:p7:idempotence:${scope}`;let saved=null;try{saved=JSON.parse(sessionStorage.getItem(key)||"null");}catch{}
  if(fingerprint!==null){if(!saved||saved.fingerprint!==fingerprint){saved={fingerprint,value:crypto.randomUUID()};sessionStorage.setItem(key,JSON.stringify(saved));}return {key,value:saved.value};}
  if(typeof saved==="string")return {key,value:saved};
  if(saved?.value)return {key,value:saved.value};
  const value=crypto.randomUUID();sessionStorage.setItem(key,JSON.stringify({value}));return {key,value};
}
function p7ClearKey(scope){sessionStorage.removeItem(`neosys:p7:idempotence:${scope}`);}
function p7Scope(){return [authState.me?.organisation.id_organisation,authState.site,p7ReceptionId()].join(":");}
function p7RowsForOrder(orderId){return p7ReceptionState.details.get(orderId)||[];}
function p7MakeLocationSelect(selected=""){
  const select=document.createElement("select");select.required=true;select.setAttribute("aria-label","Emplacement autorisé");
  select.add(new Option("Choisir un emplacement autorisé",""));
  for(const loc of p7Locations())select.add(new Option(loc.nom,loc.id_emplacement));
  if(selected)select.value=selected;
  return select;
}
function p7AddAllocation(container,initial={},numerator=1,denominator=1){
  const row=document.createElement("div");row.className="p7-allocation-row";
  const paid=document.createElement("input");paid.type="number";paid.min="0";paid.step="1";paid.required=true;paid.value=initial.quantite_payante_commande??0;paid.dataset.paid=true;paid.setAttribute("aria-label","Quantité payante du lot en unités commandées");
  const free=document.createElement("input");free.type="number";free.min="0";free.step="1";free.required=true;free.value=initial.quantite_gratuite_commande??0;free.dataset.free=true;free.setAttribute("aria-label","Quantité gratuite du lot en unités commandées");
  const stock=document.createElement("output");stock.className="p7-allocation-stock";stock.setAttribute("aria-live","polite");
  const number=document.createElement("input");number.type="text";number.maxLength=100;number.value=initial.numero||"";number.placeholder="N° de lot";number.setAttribute("aria-label","Numéro de lot");
  const expiry=document.createElement("input");expiry.type="date";expiry.value=initial.peremption||"";expiry.setAttribute("aria-label","Date de péremption");
  const location=p7MakeLocationSelect(initial.emplacement_id||"");
  const label=(text,input)=>{const element=document.createElement("label");element.textContent=text;element.append(input);return element;};
  const remove=document.createElement("button");remove.type="button";remove.className="secondary";remove.textContent="Retirer le lot";remove.addEventListener("click",()=>row.remove());
  const update=()=>{const p=Number(paid.value),f=Number(free.value),pStock=p*numerator/denominator,fStock=f*numerator/denominator;stock.textContent=Number.isInteger(pStock)&&Number.isInteger(fStock)?`Unités P3 : ${pStock+fStock} (${pStock} payantes, ${fStock} gratuites)`:"Conversion non entière";};
  paid.addEventListener("input",update);free.addEventListener("input",update);update();
  row.append(label("Emplacement",location),label("Qté payante commandée",paid),label("Qté gratuite commandée",free),label("Équivalent stock",stock),label("N° de lot",number),label("Péremption",expiry),remove);row.dataset.fields="allocation";container.append(row);
}
function p7BuildPreparation(lines){
  const host=$("p7-preparation-lines");host.replaceChildren();
  for(const line of lines){
    const fieldset=document.createElement("fieldset");fieldset.className="p7-line";fieldset.dataset.lineId=line.ligne_commande_id;
    const legend=document.createElement("legend");legend.textContent=`Produit commandé — ${line.produit_nom||"Produit"} · ${line.cip_interne||"CIP interne non renseigné"} · ${line.conditionnement_nom||"Conditionnement"}`;fieldset.append(legend);
    const supplier=line.offre_fournisseur||{};const supplierBlock=document.createElement("div");supplierBlock.className="p7-supplier-identity";supplierBlock.setAttribute("aria-label","Produit fournisseur");
    const supplierTitle=document.createElement("strong");supplierTitle.textContent="Produit fournisseur";supplierBlock.append(supplierTitle);
    const supplierFields={designation_fournisseur:supplier.designation_fournisseur||"",cip_fournisseur:supplier.cip_fournisseur||"",reference_fournisseur:supplier.reference_fournisseur||"",conditionnement_fournisseur:supplier.conditionnement_fournisseur||""};
    for(const [name,value] of Object.entries(supplierFields)){const label=document.createElement("label");label.textContent=({designation_fournisseur:"Désignation fournisseur",cip_fournisseur:"CIP fournisseur",reference_fournisseur:"Référence commerciale",conditionnement_fournisseur:"Conditionnement fournisseur"})[name];const input=document.createElement("input");input.name=name;input.maxLength=({cip_fournisseur:100,reference_fournisseur:200,designation_fournisseur:300,conditionnement_fournisseur:200})[name];input.value=value;input.dataset.initialValue=value.trim();input.dataset.supplierObservation=name;label.append(input);supplierBlock.append(label);}
    const provenance=document.createElement("span");const sources=new Set(Object.values(supplier.provenance||{}));provenance.textContent=sources.has("P6_ASSOCIATION")?"Valeurs proposées par l’association P6":sources.has("P6_ORDER_SNAPSHOT")?"Valeurs issues du snapshot commercial P6":"Aucune donnée P6 — transcription documentaire";supplierBlock.append(provenance);fieldset.append(supplierBlock);
    const remaining=document.createElement("p");remaining.className="help-note";remaining.textContent=`Commandé : ${line.attendue} · Déjà accepté : ${line.acceptee_confirmee} · Reliquat : ${line.reliquat}`;fieldset.append(remaining);
    const fields=document.createElement("div");fields.className="catalogue-fields";
    const add=(labelText,name,value=0)=>{const label=document.createElement("label");label.textContent=labelText;const input=document.createElement("input");input.name=name;input.type="number";input.min="0";input.step="1";input.value=String(value);input.required=true;input.dataset.qty=name;label.append(input);fields.append(label);};
    add("Livrée payante","livree_payante");add("Livrée gratuite","livree_gratuite");add("Acceptée payante","acceptee_payante");add("Acceptée gratuite","acceptee_gratuite");add("Refusée payante","refusee_payante");add("Refusée gratuite","refusee_gratuite");add("Excédent livré","excedent");
    const justificationLabel=document.createElement("label");justificationLabel.textContent="Justification des écarts";const justification=document.createElement("textarea");justification.name="justification_ecart";justification.maxLength=2000;justification.rows=2;justificationLabel.append(justification);fields.append(justificationLabel);
    fieldset.append(fields);
    const lots=document.createElement("div");lots.className="p7-lots";lots.setAttribute("aria-label","Lots admis en stock");
    const title=document.createElement("h4");title.textContent="Lots pour la quantité acceptée";lots.append(title);
    const rows=document.createElement("div");rows.dataset.fields="allocations";lots.append(rows);
    const numerator=Number(line.facteur_numerateur||1),denominator=Number(line.facteur_denominateur||1);rows.dataset.factorNumerator=String(numerator);rows.dataset.factorDenominator=String(denominator);
    const addLot=document.createElement("button");addLot.type="button";addLot.className="secondary";addLot.textContent="Ajouter un lot";addLot.addEventListener("click",()=>p7AddAllocation(rows,{},numerator,denominator));lots.append(addLot);fieldset.append(lots);
    const accepted=fieldset.querySelector('[name="acceptee_payante"]');
    accepted.addEventListener("change",()=>{const total=Number(accepted.value)+Number(fieldset.querySelector('[name="acceptee_gratuite"]').value);if(total>0&&!rows.children.length)p7AddAllocation(rows,{},numerator,denominator);});
    fieldset.dataset.reliquat=String(line.reliquat);host.append(fieldset);
  }
}
function p7BuildPayload(){
  const form=$("p7-preparation-form"),command=p7ReceptionState.selected;
  if(!command)throw new Error("Sélectionnez une commande transmise avec un reliquat positif.");
  const lines=[];
  for(const fieldset of $("p7-preparation-lines").querySelectorAll(".p7-line")){
    const values={};for(const name of ["livree_payante","livree_gratuite","acceptee_payante","acceptee_gratuite","refusee_payante","refusee_gratuite","excedent"]){const raw=fieldset.querySelector(`[name="${name}"]`).value;if(!/^\d+$/.test(raw))throw new Error("Les quantités doivent être des nombres entiers positifs ou nuls.");values[name]=Number(raw);}
    const delivered=values.livree_payante+values.livree_gratuite,accepted=values.acceptee_payante+values.acceptee_gratuite,refused=values.refusee_payante+values.refusee_gratuite;
    if(accepted+refused>delivered)throw new Error("Les quantités acceptées et refusées ne peuvent dépasser la quantité livrée.");
    const remaining=Number(fieldset.dataset.reliquat);if(accepted>remaining)throw new Error(`La quantité acceptée dépasse le reliquat disponible (${remaining}).`);
    if(values.excedent>delivered-accepted-refused)throw new Error("L’excédent tracé dépasse la quantité livrée non ventilée.");
    const rows=fieldset.querySelector('[data-fields="allocations"]'),numerator=Number(rows.dataset.factorNumerator||1),denominator=Number(rows.dataset.factorDenominator||1);
    const lots=Array.from(rows.children).map(row=>{
      const location=row.querySelector("select"),paid=row.querySelector("[data-paid]"),free=row.querySelector("[data-free]"),number=row.querySelector('input[type="text"]'),expiry=row.querySelector('input[type="date"]');
      if(!location.value||!/^[0-9]+$/.test(paid.value)||!/^[0-9]+$/.test(free.value)||(Number(paid.value)+Number(free.value)<=0))throw new Error("Chaque lot doit avoir un emplacement autorisé et des quantités payante/gratuite explicites.");
      const paidUnits=Number(paid.value),freeUnits=Number(free.value);
      if((paidUnits*numerator)%denominator||(freeUnits*numerator)%denominator)throw new Error("La conversion d'une quantité payante ou gratuite du lot n'est pas entière en unités P3.");
      return {emplacement_id:location.value,quantite_payante_commande:paidUnits,quantite_gratuite_commande:freeUnits,numero:number.value.trim()||null,peremption:expiry.value||null,provenance:{}};
    });
    if(lots.reduce((sum,lot)=>sum+lot.quantite_payante_commande,0)!==values.acceptee_payante)throw new Error("La somme payante des lots doit égaler la quantité acceptée payante.");
    if(lots.reduce((sum,lot)=>sum+lot.quantite_gratuite_commande,0)!==values.acceptee_gratuite)throw new Error("La somme gratuite des lots doit égaler la quantité acceptée gratuite.");
    if(accepted>0&&!lots.length)throw new Error("Ajoutez au moins un lot pour toute quantité acceptée.");
    if((accepted+refused!==delivered||refused>0||values.excedent>0)&&!fieldset.querySelector('[name="justification_ecart"]').value.trim())throw new Error("Justifiez les quantités refusées, non ventilées ou excédentaires.");
    const observation={};for(const input of fieldset.querySelectorAll("[data-supplier-observation]")){const value=input.value.trim();if(value!==input.dataset.initialValue)observation[input.dataset.supplierObservation]=value||null;}
    lines.push({ligne_commande_id:fieldset.dataset.lineId,...values,observation_fournisseur:observation,justification_ecart:fieldset.querySelector('[name="justification_ecart"]').value.trim()||null,facteur_numerateur:numerator,facteur_denominateur:denominator,lots});
  }
  if(!lines.length)throw new Error("Sélectionnez au moins une ligne.");
  return {commande_id:command.commande_id,reference:form.elements.reference.value.trim(),lignes:lines};
}
async function p7LoadInvoices(order){
  const host=$("p7-invoice-rows"),form=$("p7-invoice-form"),message=$("p7-invoice-message");host.replaceChildren();form.hidden=true;
  if(!p7ReceptionCan("facture_fournisseur.consulter")){message.textContent="La permission facture_fournisseur.consulter est requise.";return;}
  if(!order){message.textContent="Sélectionnez une commande P6.";return;}
  $("p7-invoice-context").textContent=`Factures de ${order.reference} · ${order.fournisseur_nom||"fournisseur"}. Les proformas L10 ne sont pas des factures définitives.`;
  try{
    const rows=await p7Request(`/factures-fournisseur?commande_id=${encodeURIComponent(order.commande_id)}`);
    for(const item of rows){const tr=document.createElement("tr");p7Cell(tr,item.reference_fournisseur);p7Cell(tr,p7Date(item.date_facture));p7Cell(tr,String(item.revision));p7Cell(tr,item.statut);p7Cell(tr,item.devise);p7Cell(tr,item.montant_ttc??"—");host.append(tr);}
    if(!rows.length){const tr=document.createElement("tr"),td=document.createElement("td");td.colSpan=6;td.textContent="Aucune facture définitive enregistrée pour cette commande.";tr.append(td);host.append(tr);}
    form.hidden=!p7ReceptionCan("facture_fournisseur.enregistrer");
    const avancement=p7ReceptionState.details.get(order.commande_id)||[];const lines=$("p7-invoice-lines");lines.replaceChildren();
    for(const line of avancement){const field=document.createElement("fieldset");field.dataset.orderLine=line.ligne_commande_id;const legend=document.createElement("legend");legend.textContent=`${line.produit_nom||"Produit"} · ${line.cip_interne||"CIP"} · commandé payant ${line.quantite_commandee_payante}, gratuit ${line.quantite_commandee_gratuite}`;field.append(legend);
      for(const [name,label,type] of [["quantite_payante","Quantité payante facturée","number"],["quantite_gratuite","Quantité gratuite facturée","number"],["prix_unitaire","Prix unitaire facturé","number"],["montant_ligne","Montant facturé de la ligne","number"]]){const wrap=document.createElement("label");wrap.textContent=label;const input=document.createElement("input");input.name=name;input.type=type;input.min="0";input.step=name.startsWith("quantite")?"1":"0.0001";input.value="0";input.required=true;wrap.append(input);field.append(wrap);}
      const basis=document.createElement("select");basis.name="base_prix";for(const [v,l] of [["NON_PRECISEE","Base prix non précisée"],["HT","HT"],["TTC","TTC"]])basis.add(new Option(l,v));field.append(basis);lines.append(field);
    }
    message.textContent=rows.length?`${rows.length} facture(s) définitive(s).` :"Aucune facture enregistrée.";
  }catch(error){message.textContent=`Chargement des factures impossible : ${error.message}`;message.dataset.state="error";}
}
async function p7SubmitInvoice(event){
  event.preventDefault();const order=p7ReceptionState.selected,form=$("p7-invoice-form");if(!order){$("p7-invoice-message").textContent="Sélectionnez une commande P6.";return;}
  const fields=Array.from($("p7-invoice-lines").children),lines=[];
  for(const field of fields){const qty=Number(field.querySelector('[name="quantite_payante"]').value||0),free=Number(field.querySelector('[name="quantite_gratuite"]').value||0);if(qty+free===0)continue;lines.push({commande_id:order.commande_id,ligne_commande_id:field.dataset.orderLine,quantite_payante:qty,quantite_gratuite:free,prix_unitaire:field.querySelector('[name="prix_unitaire"]').value||null,montant_ligne:field.querySelector('[name="montant_ligne"]').value||null,devise:form.elements.devise.value.toUpperCase(),base_prix:field.querySelector('[name="base_prix"]').value});}
  if(!lines.length){$("p7-invoice-message").textContent="Saisissez au moins une quantité facturée.";return;}
  const scope=`invoice:${p7Scope()}:${order.commande_id}:${form.elements.reference_fournisseur.value.trim()}`,key=p7Key(scope);
  const body={fournisseur_id:order.fournisseur_id,reference_fournisseur:form.elements.reference_fournisseur.value.trim(),date_facture:form.elements.date_facture.value,devise:form.elements.devise.value.toUpperCase(),base_fiscale:form.elements.base_fiscale.value,montant_ht:form.elements.montant_ht.value||null,montant_taxes:form.elements.montant_taxes.value||null,montant_ttc:form.elements.montant_ttc.value||null,cle_idempotence:key.value,conditions_fiscales:{},lignes};
  try{await p7Request("/factures-fournisseur","POST",body);p7ClearKey(scope);form.reset();await p7LoadInvoices(order);$("p7-invoice-message").textContent="Facture enregistrée. Les données P6, les réceptions P7 et les affectations P8 restent inchangées.";}
  catch(error){$("p7-invoice-message").textContent=`Facture non enregistrée : ${error.message}`;$("p7-invoice-message").dataset.state="error";}
}

async function p7SelectOrder(order){
  p7ReceptionState.selected=order;$("p7-selected-order").textContent=`${order.reference} · ${order.fournisseur_nom||"Fournisseur non renseigné"} · ${order.statut} · ${p7Site()?.code||"Site courant"}`;
  $("p7-preparation-form").hidden=true;p7OperationMessage("Chargement des lignes et du reliquat…");
  try{const data=await p7Request(`/commandes/${order.commande_id}/avancement-reception`);p7ReceptionState.details.set(order.commande_id,data.lignes||[]);await p7LoadInvoices(order);const eligible=(data.lignes||[]).filter(line=>line.reliquat>0);if(data.statut_p6!=="TRANSMISE")throw new Error("La commande n’est plus transmise. Actualisez la liste.");if(!eligible.length)throw new Error("Cette commande ne présente plus de reliquat à recevoir.");p7BuildPreparation(eligible);$("p7-preparation-form").elements.reference.value=`BR-${order.reference}`;$("p7-preparation-form").hidden=!p7ReceptionCan("reception_fournisseur.preparer");p7OperationMessage("");}
  catch(error){p7OperationMessage(error.message,"error");}
}
async function p7LoadOrders(){
  const body=$("p7-orders");body.replaceChildren();p7Message("Chargement des commandes transmises…");
  try{
    const params=new URLSearchParams();if($("p7-search").value.trim())params.set("q",$("p7-search").value.trim());
    const rows=await p7Request(`/receptions/commandes?${params}`);p7ReceptionState.orders=rows;
    for(const order of rows){
      const tr=document.createElement("tr");const ref=p7Cell(tr,order.reference);p7Cell(tr,order.fournisseur_nom||order.fournisseur_id);p7Cell(tr,`${p7Date(order.transmise_le)} · ${p7Status(order.statut)}`);p7Cell(tr,p7Site()?.nom||p7Site()?.code||order.site_id);
      const avancement=await p7Request(`/commandes/${order.commande_id}/avancement-reception`);p7ReceptionState.details.set(order.commande_id,avancement.lignes||[]);
      const expected=(avancement.lignes||[]).reduce((sum,line)=>sum+Number(line.attendue||0),0),accepted=(avancement.lignes||[]).reduce((sum,line)=>sum+Number(line.acceptee_confirmee||0),0),remaining=(avancement.lignes||[]).reduce((sum,line)=>sum+Number(line.reliquat||0),0);
      p7Cell(tr,String(expected));p7Cell(tr,String(accepted));p7Cell(tr,String(remaining));p7Cell(tr,p7Status(remaining===expected?"NON_RECEPTIONNEE":remaining>0?"PARTIELLEMENT_RECUE":"COMPLETEMENT_RECUE"));
      tr.tabIndex=0;tr.setAttribute("role","button");tr.setAttribute("aria-label",`Préparer une réception pour ${order.reference}`);tr.addEventListener("click",()=>p7SelectOrder(order));tr.addEventListener("keydown",event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();p7SelectOrder(order);}});ref.classList.add("link-cell");body.append(tr);
    }
    p7Message(rows.length?`${rows.length} commande(s) transmise(s). Les reliquats sont calculés par l’API P7.`:"Aucune commande transmise accessible.");
  }catch(error){p7Message(error.message,"error");}
}
function p7RenderHistory(rows){
  const body=$("p7-history");body.replaceChildren();
  for(const bon of rows){const tr=document.createElement("tr");const ref=p7Cell(tr,bon.reference);ref.classList.add("reference-cell");ref.title=bon.reference;ref.dataset.fullReference=bon.reference;p7Cell(tr,bon.commande_reference||p7ReceptionState.orders.find(order=>order.commande_id===bon.commande_id)?.reference||bon.commande_id);p7Cell(tr,p7Status(bon.statut));p7Cell(tr,String(bon.revision));const action=p7Cell(tr,"");const button=document.createElement("button");button.type="button";button.className="secondary";button.textContent="Consulter";button.addEventListener("click",()=>p7OpenBon(bon.bon_id));action.append(button);ref.classList.add("link-cell");body.append(tr);}
  if(!rows.length){const tr=document.createElement("tr"),cell=document.createElement("td");cell.colSpan=5;cell.textContent="Aucune réception dans ce site.";tr.append(cell);body.append(tr);}
}
function p7RenderBon(bon){
  $("p7-detail-card").hidden=false;$("p7-detail-title").textContent=`Bon ${bon.reference}`;$("p7-detail-summary").textContent=`${p7Status(bon.statut)} · Révision ${bon.revision} · Préparé le ${p7Date(bon.cree_le)}`;
  const body=$("p7-detail-lines");body.replaceChildren();
  for(const line of bon.lignes||[]){const tr=document.createElement("tr");const cell=p7Cell(tr,`Produit commandé — ${line.produit_nom||line.ligne_commande_id} · ${line.snapshot_fournisseur?.internal?.cip_internal||"CIP interne non historisé"} · ${line.conditionnement_nom||""}`);const supplier=line.snapshot_fournisseur||{};const supplierText=[supplier.designation_fournisseur,supplier.cip_fournisseur,supplier.reference_fournisseur,supplier.conditionnement_fournisseur,supplier.reference_document_fournisseur].filter(Boolean).join(" · ");const fallback=supplier.schema_version?"Aucune identité fournisseur disponible":"Rapprochement non historisé";const sub=document.createElement("div");sub.className="p7-supplier-identity";sub.textContent=`Produit fournisseur — ${supplierText||fallback}`;cell.append(sub);p7Cell(tr,`${line.livree_payante}/${line.livree_gratuite}`);p7Cell(tr,`${line.acceptee_payante}/${line.acceptee_gratuite}`);p7Cell(tr,`${line.refusee_payante}/${line.refusee_gratuite}`);p7Cell(tr,String(line.excedent));const lots=(bon.lots||[]).filter(item=>item.ligne_reception_id===line.id_ligne_reception||item.ligne_commande_id===line.ligne_commande_id).map(item=>{const split=item.etat_ventilation==="VENTILATION_INCONNUE"?"VENTILATION_INCONNUE":`${item.quantite_payante_commande}/${item.quantite_gratuite_commande} unité(s) commandée(s) · ${item.quantite_payante_stock}/${item.quantite_gratuite_stock} unité(s) P3`;return `${item.numero||item.lot_id||"Lot"} · ${item.quantite_stock} · ${split} · ${item.peremption||"sans péremption"} · ${p7LocationName(item.emplacement_id)}`;});p7Cell(tr,lots.join(" ; ")||"Aucun lot matérialisé");if(bon.statut==="BROUILLON"&&line.acceptee_payante+line.acceptee_gratuite>0&&p7ReceptionCan("reception_fournisseur.confirmer")){const select=document.createElement("select");select.dataset.reconciliationLine=line.ligne_commande_id;select.setAttribute("aria-label","Attester le rapprochement fournisseur");select.add(new Option("Choisir la décision",""));select.add(new Option("Correspondance vérifiée","CORRESPONDANCE_ATTESTEE"));select.add(new Option("Incompatibilité","INCOMPATIBILITE"));p7Cell(tr,"").append(select);}body.append(tr);}
  const events=$("p7-events");events.replaceChildren();for(const event of bon.historique||[]){const li=document.createElement("li"),name=event.acteur_nom||event.acteur_identifiant||(event.acteur_id===p7ReceptionId()?"Vous":"Utilisateur non résolu"),role=event.acteur_role?` · ${event.acteur_role}`:"",uuid=event.acteur_id?` · UUID ${event.acteur_id}`:"";li.textContent=`${p7Date(event.date_utc)} · ${event.action} · ${name}${role}${uuid}${event.justification?` · ${event.justification}`:""}`;events.append(li);}
  const actions=$("p7-detail-actions");actions.replaceChildren();$("p7-detail-message").textContent="";
  if(bon.statut==="BROUILLON"&&p7ReceptionCan("reception_fournisseur.preparer")){const abandon=document.createElement("button");abandon.type="button";abandon.className="secondary";abandon.textContent="Abandonner le brouillon";abandon.addEventListener("click",()=>p7AbandonBon(bon));actions.append(abandon);}
  if(bon.statut==="BROUILLON"&&String(bon.prepare_par).toLowerCase()===String(p7ReceptionId()).toLowerCase()&&p7ReceptionCan("reception_fournisseur.preparer")){const edit=document.createElement("button");edit.type="button";edit.className="secondary";edit.textContent="Modifier l’observation fournisseur";edit.addEventListener("click",()=>p7EditObservations(bon));actions.append(edit);}
  if(bon.statut==="BROUILLON"&&p7ReceptionCan("reception_fournisseur.confirmer")){
    const sameActor=String(bon.prepare_par).toLowerCase()===String(p7ReceptionId()).toLowerCase();const locs=p7Locations("reception_fournisseur.confirmer");const bonLocs=new Set((bon.lots||[]).map(lot=>lot.emplacement_id));const canLocations=[...bonLocs].every(id=>locs.some(loc=>loc.id_emplacement===id));
    const confirm=document.createElement("button");confirm.type="button";confirm.textContent="Confirmer et entrer en stock";confirm.disabled=sameActor||!canLocations;confirm.title=sameActor?"Un compte distinct du préparateur doit confirmer.":!canLocations?"Votre affectation ne permet pas de confirmer pour tous les emplacements de ce bon.":"";confirm.addEventListener("click",()=>p7ConfirmBon(bon));actions.append(confirm);
    if(sameActor||!canLocations){const note=document.createElement("p");note.className="help-note";note.textContent=sameActor?"La confirmation nécessite un compte distinct du préparateur.":"Un compte habilité à confirmer pour tous les emplacements doit ouvrir ce bon.";actions.append(note);}
  }
}
function p7EditObservations(bon){
  const actions=$("p7-detail-actions");const form=document.createElement("form");form.className="p7-observation-edit";const controls=[];
  for(const line of bon.lignes||[]){const fieldset=document.createElement("fieldset");const title=document.createElement("legend");title.textContent=`${line.produit_nom||line.ligne_commande_id} — identité fournisseur`;fieldset.append(title);const snapshot=line.snapshot_fournisseur||{};const names=["cip_fournisseur","reference_fournisseur","designation_fournisseur","conditionnement_fournisseur","reference_document_fournisseur"];for(const name of names){const label=document.createElement("label");label.textContent=({cip_fournisseur:"CIP fournisseur",reference_fournisseur:"Référence commerciale",designation_fournisseur:"Désignation fournisseur",conditionnement_fournisseur:"Conditionnement fournisseur",reference_document_fournisseur:"Référence document"})[name];const input=document.createElement("input");input.maxLength=({cip_fournisseur:100,reference_fournisseur:200,designation_fournisseur:300,conditionnement_fournisseur:200,reference_document_fournisseur:200})[name];input.value=snapshot[name]||"";input.dataset.initialValue=input.value.trim();input.dataset.lineId=line.ligne_commande_id;input.dataset.field=name;label.append(input);fieldset.append(label);controls.push(input);}form.append(fieldset);}
  const submit=document.createElement("button");submit.type="submit";submit.textContent="Enregistrer les observations";form.append(submit);let activeRevision=bon.revision;form.addEventListener("submit",async event=>{event.preventDefault();const observations={};for(const input of controls){const value=input.value.trim();if(value!==input.dataset.initialValue){observations[input.dataset.lineId]??={};observations[input.dataset.lineId][input.dataset.field]=value||null;}}if(!Object.keys(observations).length){$("p7-detail-message").textContent="Aucune modification à enregistrer.";return;}const fingerprint=JSON.stringify(observations);const scope=`edit:${p7Scope()}:${bon.bon_id}:${activeRevision}`;const key=p7Key(scope,fingerprint);submit.disabled=true;try{const result=await p7Request(`/receptions/${bon.bon_id}/brouillon`,`PUT`,{cle_idempotence:key.value,revision:activeRevision,observations});activeRevision=result.revision;for(const input of controls)input.dataset.initialValue=input.value.trim();p7ClearKey(scope);try{const current=await p7Request(`/receptions/${bon.bon_id}`);p7RenderBon(current);}catch(refreshError){$("p7-detail-message").textContent=`Observations enregistrées à la révision ${result.revision}; le rechargement a échoué : ${refreshError.message}. Les valeurs du formulaire restent affichées.`;$("p7-detail-message").dataset.state="success";return;}$("p7-detail-message").textContent="Observations enregistrées. Le bon doit être relu par un confirmateur distinct.";$("p7-detail-message").dataset.state="success";}catch(error){$("p7-detail-message").textContent=`Modification refusée : ${error.message}. Les valeurs affichées ont été conservées; une nouvelle tentative identique réutilisera sa clé.`;$("p7-detail-message").dataset.state="error";}finally{submit.disabled=false;}});actions.replaceChildren(form);
}
async function p7OpenBon(id){
  $("p7-detail-card").hidden=false;$("p7-detail-message").textContent="Chargement du bon…";
  try{const bon=await p7Request(`/receptions/${id}`);p7RenderBon(bon);}
  catch(error){$("p7-detail-message").textContent=error.message;$("p7-detail-message").dataset.state="error";}
}
async function p7RefreshHistory(){const rows=await p7Request("/receptions?limit=100");p7RenderHistory(rows);}
async function p7SubmitDraft(event){
  event.preventDefault();if(p7ReceptionState.busy)return;
  let draft;try{draft=p7BuildPayload();}catch(error){p7OperationMessage(error.message,"error");return;}
  const requestBody={...draft,cle_idempotence:""};delete requestBody.cle_idempotence;
  const fingerprint=JSON.stringify(requestBody);const scope=`prepare:${p7Scope()}:${draft.commande_id}`;const key=p7Key(scope,fingerprint);
  requestBody.cle_idempotence=key.value;p7ReceptionState.busy=true;$("p7-draft-submit").disabled=true;p7OperationMessage("Enregistrement du brouillon…");
  try{
    const result=await p7Request("/receptions","POST",requestBody);p7ClearKey(scope);$("p7-preparation-form").hidden=true;$("p7-preparation-form").reset();
    p7OperationMessage(`Brouillon ${result.reference} enregistré. Il reste consultable et ne modifie pas le stock avant confirmation.`,"success");
    try{await p7RefreshHistory();await p7LoadOrders();$("p7-detail-card").hidden=true;}
    catch(refreshError){p7OperationMessage(`Brouillon ${result.reference} enregistré; le rafraîchissement a échoué : ${refreshError.message}. Actualisez la liste pour le retrouver.`,"success");}
  }
  catch(error){p7OperationMessage(`${error.message} Les valeurs saisies sont conservées. Si la réponse réseau a été perdue, réessayez avec le même contenu pour rejouer la clé d’idempotence.`,"error");}
  finally{p7ReceptionState.busy=false;$("p7-draft-submit").disabled=false;}
}
async function p7ConfirmBon(bon){
  const scope=`confirm:${p7Scope()}:${bon.bon_id}:${bon.revision}`;const key=p7Key(scope);const button=Array.from($("p7-detail-actions").querySelectorAll("button")).find(item=>item.textContent.startsWith("Confirmer"));if(button){button.disabled=true;button.textContent="Confirmation en cours…";}
  $("p7-detail-message").textContent="Le serveur vérifie le bon et réalise l’entrée P3…";
  let result;
  const rapprochements={};for(const select of $("p7-detail-lines").querySelectorAll("[data-reconciliation-line]"))rapprochements[select.dataset.reconciliationLine]=select.value;
  try{result=await p7Request(`/receptions/${bon.bon_id}/confirmer`,`POST`,{cle_idempotence:key.value,revision:bon.revision,rapprochements});}
  catch(error){$("p7-detail-message").textContent=`Confirmation non acquise : ${error.message} Actualisez le bon avant toute nouvelle tentative.`;$("p7-detail-message").dataset.state="error";if(button){button.disabled=false;button.textContent="Confirmer et entrer en stock";}return;}
  p7ClearKey(scope);p7OperationMessage("");const total=(result.mouvements||[]).reduce((sum,item)=>sum+Number(item.quantite||0),0);const success=`CONFIRMÉ — ${total} unité(s) admise(s) en stock P3. Le statut P6 reste TRANSMISE.`;
  $("p7-detail-message").textContent=success;$("p7-detail-message").dataset.state="success";p7Message(success,"success");
  try{await p7RefreshHistory();await p7LoadOrders();await p7OpenBon(bon.bon_id);$("p7-detail-message").textContent=success;$("p7-detail-message").dataset.state="success";p7Message(success,"success");}
  catch(refreshError){$("p7-detail-message").textContent=`${success} Le rafraîchissement a échoué : ${refreshError.message}. Actualisez le bon pour vérifier l’historique.`;$("p7-detail-message").dataset.state="success";}
}
async function p7AbandonBon(bon){
  const motif=window.prompt("Motif obligatoire de l’abandon du brouillon :");if(!motif?.trim())return;
  const scope=`abandon:${p7Scope()}:${bon.bon_id}:${bon.revision}`;const key=p7Key(scope);
  try{const result=await p7Request(`/receptions/${bon.bon_id}/abandonner`,`POST`,{cle_idempotence:key.value,revision:bon.revision,motif:motif.trim()});p7ClearKey(scope);p7Message("Brouillon abandonné. Aucun mouvement de stock n’a été créé.","success");try{await p7RefreshHistory();await p7LoadOrders();await p7OpenBon(result.bon_id);}catch(refreshError){$("p7-detail-message").textContent=`Brouillon abandonné. Le rafraîchissement a échoué : ${refreshError.message}.`;$("p7-detail-message").dataset.state="success";}}
  catch(error){$("p7-detail-message").textContent=`Abandon non confirmé : ${error.message}`;$("p7-detail-message").dataset.state="error";}
}
async function p7ReceptionLoad(){
  if(!authState.me)return;
  if(!p7ReceptionCan("reception_fournisseur.consulter")){
    if(!p7ReturnCan("retour_fournisseur.consulter")){p7Message("La permission de consultation P7 est requise.","error");return;}
    await p7ReturnRefresh();return;
  }
  const scope=p7Scope();if(p7ReceptionState.scope!==scope){p7ReceptionState.scope=scope;p7ReceptionState.epoch++;p7ReceptionState.orders=[];p7ReceptionState.details.clear();p7ReceptionState.selected=null;$("p7-detail-card").hidden=true;$("p7-preparation-form").hidden=true;}
  $("p7-from-suppliers").hidden=!(p7ReceptionCan("reception_fournisseur.consulter")||p7ReceptionCan("reception_fournisseur.preparer")||p7ReceptionCan("reception_fournisseur.confirmer"));
  await p7LoadOrders();try{await p7RefreshHistory();await p7ReturnRefresh();}catch(error){p7Message(error.message,"error");}
}
$("p7-refresh").addEventListener("click",()=>p7ReceptionLoad());
$("p7-search-form").addEventListener("submit",event=>{event.preventDefault();p7LoadOrders();});
$("p7-preparation-form").addEventListener("submit",p7SubmitDraft);
$("p7-invoice-form").addEventListener("submit",p7SubmitInvoice);
$("p7-from-suppliers").addEventListener("click",()=>shellNavigate("p7-receptions"));
$("sites").addEventListener("change",()=>{if(shellState.view==="p7-receptions")p7ReceptionLoad();});
