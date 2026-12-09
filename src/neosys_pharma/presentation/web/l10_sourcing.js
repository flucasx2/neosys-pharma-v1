"use strict";
const l10State={consultations:[],demandes:[],catalogue:[],fournisseurs:[],devises:[],deviseReference:null,selectedConsultation:null,consultationsError:null,demandesError:null,offset:0,limit:50};
function l10Root(){const org=authState.me?.organisation?.id_organisation;if(!org)throw new Error("Organisation de session indisponible.");return `/api/fournisseurs/organisations/${org}/approvisionnement`;}
function l10Key(){return crypto.randomUUID();}
function l10KeyFor(element,payload){const fingerprint=JSON.stringify(payload);if(element.dataset.idemFingerprint!==fingerprint){element.dataset.idemFingerprint=fingerprint;element.dataset.idemKey=l10Key();}return element.dataset.idemKey;}
async function l10Request(path,method="GET",body=null,key=null,headers={}){
  const options={method,headers:{...headers}};
  if(body!==null){if(body instanceof Blob){options.body=body;if(!options.headers["Content-Type"])options.headers["Content-Type"]=body.type||"application/octet-stream";}else{options.headers["Content-Type"]="application/json";options.body=JSON.stringify(body);}}
  if(key)options.headers["Idempotency-Key"]=key;
  const response=await authFetch(l10Root()+path,options);const data=await response.json().catch(()=>null);
  if(!response.ok){const detail=data?.detail;let message=typeof detail==="string"?detail:detail?.message||"L’opération n’a pas abouti.";if(response.status===403)message="Action refusée : votre compte ne dispose pas de l’habilitation nécessaire.";else if(response.status===423)message=`Action verrouillée par l’état métier. ${message}`;else if(response.status===409)message=`Conflit de version ou de verrou métier. Actualisez la fiche avant de réessayer. ${message}`;else if(response.status>=500)message="Erreur technique : le serveur n’a pas pu terminer l’opération. Vérifiez son état avant de réessayer.";const error=new Error(message);error.status=response.status;error.code=detail?.code||null;throw error;}
  return data;
}
function l10Message(text,error=false){const el=$("l10-message");el.textContent=text||"";el.dataset.state=error?"error":"info";}
function l10UxErrorMessage(error){if(error?.status===403||error?.status===401)return error.message;if(error?.status===423)return error.message;if(error?.status===409)return error.message;if(!error?.status||error.status>=500)return "Erreur technique : la commande ferme n’a pas pu être actualisée. Vérifiez la commande avant toute nouvelle tentative.";return error.message||"L’opération n’a pas abouti.";}
function l10Cell(row,text){const td=document.createElement("td");td.textContent=text??"—";row.append(td);return td;}
function l10PopulateCurrencySelect(select,preferred=""){
  if(!select)return;
  const value=preferred||select.value||"";
  select.replaceChildren(new Option("Choisir une devise", ""));
  for(const currency of l10State.devises)select.add(new Option(`${currency.code} — ${currency.nom}`,currency.code));
  select.value=l10State.devises.some(currency=>currency.code===value)?value:"";
}
async function l10Load(){
  if(!authState.me)return;
  l10State.consultationsError=null;l10State.demandesError=null;
  l10Message("Chargement…");
  const tasks=[];
  if(["consultation_prix.consulter","consultation_prix.gerer"].some(p=>authHas(p))){
    tasks.push(l10Request(`/catalogue?limit=${l10State.limit}&offset=${l10State.offset}`).then(v=>l10State.catalogue=v).catch(e=>l10Message(e.message,true)));
    tasks.push(l10Request("/consultations?limit=50").then(v=>l10State.consultations=v).catch(e=>{l10State.consultationsError=e;l10Message(e.message,true);}));
  }
  if(authHas("demande_fournisseur.consulter"))tasks.push(l10Request("/demandes?limit=100").then(v=>l10State.demandes=v).catch(e=>{l10State.demandesError=e;l10Message(e.status===403?"Vous n'avez pas les droits nécessaires pour consulter cette demande de prix.":e.message,true);}));
  if(authHas("consultation_prix.consulter")||authHas("consultation_prix.gerer"))tasks.push(l10Request("/fournisseurs").then(v=>l10State.fournisseurs=v).catch(e=>l10Message(e.message,true)));
  if(authHas("consultation_prix.consulter")||authHas("consultation_prix.gerer"))tasks.push(l10Request("/devises").then(v=>{l10State.devises=v.devises||[];l10State.deviseReference=v.devise_reference||null;}).catch(e=>l10Message(e.message,true)));
  await Promise.all(tasks);l10Render();if(!tasks.length)l10Message("Aucune permission L10 de consultation n’est accordée à ce site.",true);else if($("l10-message").textContent==="Chargement…")l10Message("");
}
function l10Render(){
  const body=$("l10-catalogue-lines");if(body){body.replaceChildren();for(const item of l10State.catalogue){const tr=document.createElement("tr");l10Cell(tr,[item.cip,item.designation].filter(Boolean).join(" · "));l10Cell(tr,item.conditionnement);const qty=l10Cell(tr,"");const input=document.createElement("input");input.type="number";input.min="1";input.max="1000000";input.value="1";input.setAttribute("aria-label",`Quantité demandée pour ${item.designation}`);qty.append(input);const action=l10Cell(tr,"");const add=document.createElement("button");add.type="button";add.textContent="Ajouter à la consultation";add.disabled=!l10State.selectedConsultation||l10State.selectedConsultation.statut!=="BROUILLON"||!authHas("consultation_prix.gerer");add.addEventListener("click",()=>l10AddLine(item,Number(input.value),add));action.append(add);body.append(tr);}}
  const consult=$("l10-consultations");if(consult){consult.replaceChildren();for(const row of l10State.consultations){const tr=document.createElement("tr");l10Cell(tr,row.reference);l10Cell(tr,row.statut);l10Cell(tr,String(row.lignes.length));l10Cell(tr,String(row.fournisseurs.length));const action=l10Cell(tr,"");const select=document.createElement("button");select.type="button";select.textContent="Gérer";select.addEventListener("click",()=>l10SelectConsultation(row));action.append(select);consult.append(tr);}}
  const requests=$("l10-demandes");if(requests){requests.replaceChildren();for(const request of l10State.demandes){const tr=document.createElement("tr");l10Cell(tr,request.fournisseur_nom);l10Cell(tr,request.statut);l10Cell(tr,String(request.versions.length));const cell=l10Cell(tr,"");const create=document.createElement("button");create.type="button";create.textContent="Saisir une proforma";create.disabled=!authHas("proforma_fournisseur.saisir")||!(["TRANSMISE","REPONSES_EN_COURS"].includes(request.statut));create.addEventListener("click",()=>l10QuoteForm(request));cell.append(create);for(const version of request.versions){const open=document.createElement("button");open.type="button";open.className="secondary";open.textContent=`V${version.numero_version} · ${version.statut}`;open.addEventListener("click",()=>l10OpenVersion(version.id));cell.append(open);}requests.append(tr);}}
  $("l10-page-label").textContent=`Page ${Math.floor(l10State.offset/l10State.limit)+1}`;
  $("l10-page-prev").disabled=l10State.offset===0;$("l10-page-next").disabled=l10State.catalogue.length<l10State.limit;
  const form=$("l10-consultation-form");form.hidden=!authHas("consultation_prix.gerer");
  l10PopulateCurrencySelect(form.elements.devise_souhaitee,l10State.deviseReference);
}
async function l10AddLine(item,quantity,button){if(!Number.isInteger(quantity)||quantity<1){l10Message("La quantité demandée doit être un entier positif.",true);return;}const payload={produit_id:item.produit_id,conditionnement_id:item.conditionnement_id,quantite_demandee_payante:quantity};try{const row=await l10Request(`/consultations/${l10State.selectedConsultation.id}/lignes`,"POST",payload,l10KeyFor(button,payload));l10State.selectedConsultation=row;await l10Load();l10SelectConsultation(l10State.consultations.find(x=>x.id===row.id)||row);l10Message("Ligne ajoutée à la consultation.");}catch(e){l10Message(e.message,true);}}
function l10SelectConsultation(row){l10State.selectedConsultation=row;$("l10-selected").hidden=false;$("l10-selected-title").textContent=`${row.reference} · ${row.statut} · ${row.lignes.length} ligne(s)`;const select=$("l10-supplier-select");select.replaceChildren();for(const item of l10State.fournisseurs){const option=new Option(`${item.code} · ${item.nom}`,item.id);option.selected=row.fournisseurs.some(x=>x.fournisseur_id===item.id);select.add(option);}$("l10-invite").disabled=row.statut!=="BROUILLON"||!authHas("demande_fournisseur.gerer");$("l10-transmit").disabled=row.statut!=="BROUILLON"||!authHas("consultation_prix.transmettre")||row.lignes.length===0||row.fournisseurs.length===0;$("l10-selected-message").textContent="Les lignes et fournisseurs sont figés après transmission.";l10Render();}
async function l10Invite(){const row=l10State.selectedConsultation;if(!row)return;const fournisseur_ids=Array.from($("l10-supplier-select").selectedOptions).map(x=>x.value),payload={fournisseur_ids},button=$("l10-invite");try{const result=await l10Request(`/consultations/${row.id}/fournisseurs`,"POST",payload,l10KeyFor(button,payload));l10State.selectedConsultation=result;await l10Load();l10SelectConsultation(result);l10Message("Fournisseurs ajoutés aux demandes.");}catch(e){l10Message(e.message,true);}}
async function l10Transmit(){const row=l10State.selectedConsultation;if(!row)return;const button=$("l10-transmit");try{const result=await l10Request(`/consultations/${row.id}/transmettre`,"POST",{},l10KeyFor(button,{}));l10State.selectedConsultation=result;await l10Load();l10SelectConsultation(result);l10Message("Demandes transmises et historisées.");}catch(e){l10Message(e.message,true);}}
async function l10QuoteForm(request){
  const consultation=l10State.consultations.find(x=>x.id===request.consultation_id);if(!consultation){l10Message("Rechargez les consultations pour ouvrir cette demande.",true);return;}
  const draft=(request.versions||[]).find(v=>v.statut==="BROUILLON")||null;
  const host=$("l10-detail-body");host.replaceChildren();$("l10-detail").hidden=false;$("l10-detail-title").textContent=`Proforma fournisseur · ${request.fournisseur_nom}`;
  const form=document.createElement("form");form.className="catalogue-fields";form.innerHTML='<label>Référence document fournisseur<input name="reference_document" maxlength="200"></label><label>Date du document<input name="date_document" type="date"></label><label>Devise<select name="devise" required></select></label><label>Base de prix<select name="base_prix"><option value="HT">HT</option><option value="TTC">TTC</option><option value="NON_PRECISEE">Non précisée</option></select></label><label>Justification si base non précisée<textarea name="justification_base_non_precisee" maxlength="2000"></textarea></label><div id="l10-quote-lines" class="table-scroll"></div><label>Justificatif PDF/JPEG/PNG, facultatif<input name="piece" type="file" accept="application/pdf,image/jpeg,image/png"></label><button>Enregistrer la proforma reçue</button>';
  if(draft){for(const [name,value] of Object.entries({reference_document:draft.reference_document||"",date_document:draft.date_document||"",devise:draft.devise||"",base_prix:draft.base_prix||"HT",justification_base_non_precisee:draft.justification_base_non_precisee||""}))form.elements[name].value=value;}
  if(!l10State.devises.length){try{const result=await l10Request("/devises");l10State.devises=result.devises||[];l10State.deviseReference=result.devise_reference||null;}catch(e){$("l10-detail-message").textContent=e.message;}}
  l10PopulateCurrencySelect(form.elements.devise,draft?.devise||consultation.devise_souhaitee||l10State.deviseReference);
  const lines=form.querySelector("#l10-quote-lines");const table=document.createElement("table");table.innerHTML="<thead><tr><th>Produit interne</th><th>Réf. fournisseur</th><th>Désignation fournisseur</th><th>CIP</th><th>Conditionnement</th><th>Qté payante proposée</th><th>Qté gratuite</th><th>Prix unitaire</th></tr></thead>";const tbody=document.createElement("tbody");
  for(const source of consultation.lignes){const tr=document.createElement("tr");const internal=l10Cell(tr,`${source.designation} · ${source.cip||"sans CIP"} · ${source.conditionnement} · demandé ${source.quantite_demandee_payante}`);internal.dataset.lineId=source.id;const existing=draft?.lignes?.find(x=>x.ligne_consultation_id===source.id);for(const [name,type,defaultValue] of [["reference_fournisseur","text",""],["designation_fournisseur","text",""],["cip_fournisseur","text",""],["conditionnement_fournisseur","text",""],["quantite_payante_proposee","number",String(source.quantite_demandee_payante)],["quantite_gratuite_proposee","number","0"],["prix_unitaire","number",""]]){const td=document.createElement("td"),input=document.createElement("input");input.name=name;input.type=type;input.value=existing?.[name]??defaultValue;input.dataset.field=name;input.dataset.sourceId=source.id;input.setAttribute("aria-label",`${name} — ${source.designation}`);if(type==="number"){input.min="0";if(name==="prix_unitaire")input.step="0.000001";}td.append(input);tr.append(td);}tbody.append(tr);}table.append(tbody);lines.append(table);
  form.addEventListener("submit",async event=>{event.preventDefault();const fd=new FormData(form),payload={reference_document:fd.get("reference_document")||null,date_document:fd.get("date_document")||null,devise:(fd.get("devise")||"").toUpperCase(),base_prix:fd.get("base_prix"),justification_base_non_precisee:fd.get("justification_base_non_precisee")||null,revision_attendue:draft?.revision,lignes:[]};for(const tr of tbody.rows){const values=Object.fromEntries(Array.from(tr.querySelectorAll("input")).map(x=>[x.dataset.field,x.value]));payload.lignes.push({ligne_consultation_id:tr.cells[0].dataset.lineId,cip_fournisseur:values.cip_fournisseur||null,reference_fournisseur:values.reference_fournisseur||null,designation_fournisseur:values.designation_fournisseur||null,conditionnement_fournisseur:values.conditionnement_fournisseur||null,quantite_payante_proposee:Number(values.quantite_payante_proposee),quantite_gratuite_proposee:Number(values.quantite_gratuite_proposee),prix_unitaire:values.prix_unitaire||null});}try{const version=await l10Request(`/demandes/${request.id}/proformas`,"POST",payload,l10KeyFor(form,payload));const file=fd.get("piece");if(file?.size){await l10Request(`/proformas/${version.id}/pieces`,"POST",file,l10KeyFor(form,{piece:version.id,name:file.name,size:file.size,type:file.type}),{"Content-Type":file.type});}await l10Load();await l10OpenVersion(version.id);l10Message("Brouillon de proforma enregistré; le référentiel fournisseur n’a pas été modifié.");}catch(e){$("l10-detail-message").textContent=e.message;}});
  host.append(form);
}
async function l10OpenVersion(id){try{const v=await l10Request(`/proformas/${id}`);const host=$("l10-detail-body");host.replaceChildren();$("l10-detail").hidden=false;$("l10-detail-title").textContent=`${v.reference_document||"Proforma"} · version ${v.numero_version} · ${v.statut} · ${v.devise} ${v.base_prix}`;const table=document.createElement("table");table.className="table-scroll";table.innerHTML="<thead><tr><th>Produit catalogue</th><th>Produit fournisseur / provenance</th><th>Demandé</th><th>Payant</th><th>Gratuit</th><th>Prix</th></tr></thead>";const tbody=document.createElement("tbody");for(const x of v.lignes){const tr=document.createElement("tr");l10Cell(tr,`${x.designation_interne} · ${x.cip_interne||"sans CIP"} · ${x.conditionnement_interne}`);l10Cell(tr,`${x.designation_fournisseur||"à renseigner"} · ${x.cip_fournisseur||x.reference_fournisseur||"sans référence"} · ${x.conditionnement_fournisseur||"conditionnement à vérifier"} · ${x.provenance}`);l10Cell(tr,String(x.quantite_demandee));l10Cell(tr,String(x.quantite_payante_proposee));l10Cell(tr,String(x.quantite_gratuite_proposee));l10Cell(tr,x.prix_unitaire??"—");tbody.append(tr);}table.append(tbody);host.append(table);
    if(v.statut==="BROUILLON"&&authHas("proforma_fournisseur.deposer")){const b=document.createElement("button");b.type="button";b.textContent="Enregistrer la proforma reçue";b.addEventListener("click",async()=>{const payload={revision_attendue:v.revision};try{await l10Request(`/proformas/${v.id}/deposer`,"POST",payload,l10KeyFor(b,payload));await l10Load();await l10OpenVersion(v.id);}catch(e){$("l10-detail-message").textContent=e.message;}});host.append(b);}
    if(v.statut==="DEPOSEE"&&!v.decision&&(authHas("proforma_fournisseur.accepter")||authHas("proforma_fournisseur.refuser"))){const form=document.createElement("form");form.className="catalogue-fields";form.innerHTML='<label>Justification<textarea name="justification" maxlength="2000"></textarea></label><button type="button" data-result="ACCEPTEE">Accepter les quantités saisies</button><button type="button" class="secondary" data-result="REFUSEE">Refuser la proposition</button>';for(let index=0;index<v.lignes.length;index++){const x=v.lignes[index],tr=tbody.rows[index];const paid=tr.insertCell(),free=tr.insertCell();const paidInput=document.createElement("input"),freeInput=document.createElement("input");for(const input of [paidInput,freeInput]){input.type="number";input.min="0";input.max="1000000";input.step="1";}paidInput.value=String(x.quantite_payante_proposee);freeInput.value=String(x.quantite_gratuite_proposee);paidInput.setAttribute("aria-label",`Quantité payante acceptée pour ${x.designation_interne}`);freeInput.setAttribute("aria-label",`Quantité gratuite acceptée pour ${x.designation_interne}`);paid.append(paidInput);free.append(freeInput);}const headers=table.tHead.rows[0];const paidHead=document.createElement("th"),freeHead=document.createElement("th");paidHead.textContent="Payant accepté";freeHead.textContent="Gratuit accepté";headers.append(paidHead,freeHead);for(const button of form.querySelectorAll("button"))button.addEventListener("click",async()=>{const refusal=button.dataset.result==="REFUSEE";const lignes=refusal?[]:v.lignes.map((x,index)=>({ligne_proforma_id:x.id,quantite_payante_acceptee:Number(tbody.rows[index].cells[6].querySelector("input").value),quantite_gratuite_acceptee:Number(tbody.rows[index].cells[7].querySelector("input").value)}));const full=!refusal&&lignes.every((x,index)=>x.quantite_payante_acceptee===v.lignes[index].quantite_payante_proposee&&x.quantite_gratuite_acceptee===v.lignes[index].quantite_gratuite_proposee);const payload={revision_attendue:v.revision,resultat:refusal?"REFUSEE":full?"ACCEPTEE":"ACCEPTEE_PARTIELLEMENT",justification:form.elements.justification.value||null,lignes};try{const d=await l10Request(`/proformas/${v.id}/decision`,"POST",payload,l10KeyFor(button,payload));await l10Load();await l10OpenVersion(v.id); }catch(e){$("l10-detail-message").textContent=e.message;}});host.append(form);}
    if(v.decision?.commande_id){const p=document.createElement("p");p.textContent=`Commande P6 créée : ${v.decision.commande_id}. Ouvrez Commandes fournisseurs pour la valider puis la transmettre; P7 ne la proposera qu’après transmission.`;host.append(p);}else if(v.decision&&["ACCEPTEE","ACCEPTEE_PARTIELLEMENT"].includes(v.decision.resultat)&&authHas("proforma_fournisseur.convertir")){const b=document.createElement("button");b.type="button";b.textContent="Confirmer la commande ferme";b.addEventListener("click",async()=>{b.disabled=true;b.textContent="Confirmation en cours…";try{const order=await l10Request(`/decisions/${v.decision.id}/convertir`,"POST",{},l10KeyFor(b,{decision_id:v.decision.id,commande_id:v.decision.commande_id||null}));await l10Load();await l10OpenVersion(v.id);const p=document.createElement("p");p.dataset.state="success";p.textContent=`Commande ferme ${order.reference} confirmée sur la fiche existante; sa référence est conservée. P6 doit la valider et la transmettre avant toute réception P7.`;$("l10-detail-body").append(p);}catch(e){b.disabled=false;b.textContent="Confirmer la commande ferme";$("l10-detail-message").textContent=l10UxErrorMessage(e);$("l10-detail-message").dataset.state="error";}});host.append(b);}
    if(v.pieces.length){const list=document.createElement("ul");for(const piece of v.pieces){const li=document.createElement("li"),link=document.createElement("button");link.type="button";link.textContent=`Télécharger le justificatif (${piece.media_type}, ${piece.taille_octets} octets)`;link.addEventListener("click",async()=>{try{const response=await authFetch(l10Root()+`/pieces/${piece.id}`);if(!response.ok)throw new Error("Téléchargement refusé.");const url=URL.createObjectURL(await response.blob()),a=document.createElement("a");a.href=url;a.download="justificatif";a.click();URL.revokeObjectURL(url);}catch(e){$("l10-detail-message").textContent=e.message;}});li.append(link);list.append(li);}host.append(list);}
    if(v.decision&&["ACCEPTEE","ACCEPTEE_PARTIELLEMENT"].includes(v.decision.resultat))await l10ShowDecision(v.decision,v,false);
  }catch(e){l10Message(e.message,true);}}
async function l10RefreshDecisionVersion(versionId,lineId,preserved={}){
  await l10Load();
  await l10OpenVersion(versionId);
  const row=Array.from(document.querySelectorAll(".p6-unoffered-row")).find(x=>x.dataset.lineId===String(lineId));
  if(!row)return;
  const fields={quantity:row.querySelector('[data-solde-field="quantity"]'),reason:row.querySelector('[data-solde-field="reason"]'),supplier:row.querySelector('[data-solde-field="supplier"]')};
  for(const [name,field] of Object.entries(fields))if(field&&preserved[name]!==undefined)field.value=preserved[name];
}

async function l10ShowDecision(decision,version,open=true){
  if(open)await l10OpenVersion(version.id);
  const host=$("l10-detail-body");
  const p=document.createElement("p");
  p.textContent=`Décision ${decision.resultat} enregistrée par un acteur distinct. ${decision.lignes.length} ligne(s) concernée(s).`;
  const section=document.createElement("section");section.className="p6-sourcing-panel";
  const title=document.createElement("h4");title.textContent="Quantités non proposées";section.append(title);
  const note=document.createElement("p");note.className="help-note";
  note.textContent="Payant et gratuit restent séparés. Une quantité non proposée n’est pas un reliquat de livraison : annulez-la avec motif ou consultez un autre fournisseur.";section.append(note);
  let suppliers=[];try{suppliers=await l10Request("/fournisseurs?limit=200");}catch{}
  const acceptedByQuote=new Map((decision.lignes||[]).map(x=>[String(x.ligne_proforma_id),x]));
  for(const line of version.lignes||[]){
    const requested=Number(line.quantite_demandee||0);
    const offered=Number(line.quantite_payante_proposee||0);
    const initial=Number(line.quantite_non_proposee_initiale??Math.max(0,requested-offered));
    if(!initial)continue;
    const remaining=Number(line.quantite_non_proposee_restante??initial);
    const accepted=acceptedByQuote.get(String(line.id))||{};
    const canceled=Number(line.quantite_payante_annulee||0);
    const rerouted=Number(line.quantite_payante_reaffectee||0);
    const box=document.createElement("details");box.className="p6-unoffered-row";
    box.dataset.lineId=String(line.ligne_consultation_id);
    const summary=document.createElement("summary");
    summary.textContent=`${line.designation_interne} · demandée ${requested} · payante acceptée ${accepted.quantite_payante_acceptee||0} · gratuite acceptée ${accepted.quantite_gratuite_acceptee||0} · annulée ${canceled} · réaffectée ${rerouted} · à traiter ${remaining}`;
    box.append(summary);
    if(remaining<=0){
      const done=document.createElement("p");done.className="help-note";done.textContent="Solde entièrement traité.";box.append(done);section.append(box);continue;
    }
    const form=document.createElement("form");form.className="catalogue-fields";
    const qtyLabel=document.createElement("label");qtyLabel.textContent="Quantité à traiter";
    const qty=document.createElement("input");qty.type="number";qty.min="1";qty.max=String(remaining);qty.step="1";qty.value=String(remaining);qty.required=true;qty.dataset.soldeField="quantity";qtyLabel.append(qty);
    const reasonLabel=document.createElement("label");reasonLabel.textContent="Motif";
    const reason=document.createElement("input");reason.maxLength=2000;reason.required=true;reason.dataset.soldeField="reason";reasonLabel.append(reason);
    const supplierLabel=document.createElement("label");supplierLabel.textContent="Autre fournisseur";
    const supplier=document.createElement("select");supplier.dataset.soldeField="supplier";supplier.add(new Option("Choisir un fournisseur", ""));
    for(const item of suppliers)if(String(item.id)!==String(version.fournisseur_id))supplier.add(new Option(`${item.nom} · ${item.code}`,item.id));
    supplierLabel.append(supplier);
    const cancel=document.createElement("button");cancel.type="button";cancel.textContent="Annuler le solde";
    const elsewhere=document.createElement("button");elsewhere.type="button";elsewhere.className="secondary";elsewhere.textContent="Commander ailleurs";
    const submit=async(action,button)=>{
      const amount=Number(qty.value);
      if(!Number.isInteger(amount)||amount<1||amount>remaining){reason.setCustomValidity("La quantité dépasse le quota encore disponible.");form.reportValidity();return;}
      reason.setCustomValidity("");
      if(action==="COMMANDER_AILLEURS"&&!supplier.value){supplier.setCustomValidity("Choisissez un autre fournisseur.");form.reportValidity();return;}
      supplier.setCustomValidity("");
      const payload={action,version_id:version.id,ligne_proforma_id:line.id,quantite:amount,motif:reason.value,...(action==="COMMANDER_AILLEURS"?{fournisseur_id:supplier.value,devise_souhaitee:version.devise}: {})};
      button.disabled=true;
      try{
        const result=await l10Request(`/lignes-consultation/${line.ligne_consultation_id}/solde-non-propose`,"POST",payload,l10KeyFor(button,payload));
        await l10RefreshDecisionVersion(version.id,line.ligne_consultation_id);
        $("l10-detail-message").textContent=action==="ANNULER"?`${amount} unité(s) annulée(s) avec motif et historique.`:`Demande de prix réaffectée · ${result.reference}`;
      }catch(e){
        const preserved={quantity:qty.value,reason:reason.value,supplier:supplier.value};
        $("l10-detail-message").textContent=e.message;
        button.disabled=false;
        try{await l10RefreshDecisionVersion(version.id,line.ligne_consultation_id,preserved);$("l10-detail-message").textContent=e.message;}
        catch{ /* Keep entered values and the original error when refresh is unavailable. */ }
      }
    };
    cancel.addEventListener("click",()=>submit("ANNULER",cancel));
    elsewhere.addEventListener("click",()=>submit("COMMANDER_AILLEURS",elsewhere));
    form.append(qtyLabel,reasonLabel,supplierLabel,cancel,elsewhere);box.append(form);section.append(box);
  }
  host.prepend(section,p);
}
$("l10-consultation-form")?.addEventListener("submit",async event=>{event.preventDefault();const form=event.currentTarget,data=Object.fromEntries(new FormData(form));for(const k of Object.keys(data))if(data[k]==="")data[k]=null;try{const row=await l10Request("/consultations","POST",data,l10KeyFor(form,data));l10State.selectedConsultation=row;await l10Load();l10SelectConsultation(row);l10Message("Consultation créée en brouillon.");}catch(e){l10Message(e.message,true);}});
$("l10-product-search")?.addEventListener("input",()=>{clearTimeout(l10State.searchTimer);l10State.searchTimer=setTimeout(async()=>{try{const q=encodeURIComponent($("l10-product-search").value);l10State.catalogue=await l10Request(`/catalogue?q=${q}&limit=${l10State.limit}&offset=0`);l10State.offset=0;l10Render();}catch(e){l10Message(e.message,true);}},250);});
$("l10-refresh")?.addEventListener("click",l10Load);$("l10-invite")?.addEventListener("click",l10Invite);$("l10-transmit")?.addEventListener("click",l10Transmit);
$("l10-page-prev")?.addEventListener("click",async()=>{l10State.offset=Math.max(0,l10State.offset-l10State.limit);await l10Load();});
$("l10-page-next")?.addEventListener("click",async()=>{l10State.offset+=l10State.limit;await l10Load();});
