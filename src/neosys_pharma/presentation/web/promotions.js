"use strict";
const promotionState={items:[],products:[],current:null,lines:[],site:"",loading:false};
const promotion$=id=>document.getElementById(id);
const promotionBase=()=>`/api/promotions/organisations/${authState.me.organisation.id_organisation}`;
function promotionError(data,status){return typeof data?.detail==="string"?data.detail:status===403?"Vous ne disposez pas du droit requis sur ce site.":"La demande Promotions n’a pas abouti.";}
async function promotionRequest(path,{method="GET",body}={}){
 const options={};if(method!=="GET"){options.method=method;options.headers={"Content-Type":"application/json"};if(body!==undefined)options.body=JSON.stringify(body);}
 const response=await authFetch(promotionBase()+path,options);const data=await response.json().catch(()=>null);if(!response.ok)throw new Error(promotionError(data,response.status));return data;
}
function promotionMessage(text,error=false){const node=promotion$("promotion-message");node.textContent=text;node.className=error?"error":"";}
function promotionMoney(value){return `${new Intl.NumberFormat("fr-FR",{minimumFractionDigits:0,maximumFractionDigits:2}).format(Number(value))} FCFA`;}
function promotionFormatRate(value){const raw=String(value??"").trim();if(!/^-?\d+(?:\.\d+)?$/.test(raw))return raw.replace(".",",");const [integer,fraction=""]=raw.split("."),trimmed=fraction.replace(/0+$/g,"");return trimmed?`${integer},${trimmed}`:integer;}
function promotionTimezoneValid(input){const value=input.value.trim(),error=promotion$("promotion-zone-error");if(!value){input.setCustomValidity("");error.hidden=true;return false;}try{new Intl.DateTimeFormat("fr-FR",{timeZone:value});input.setCustomValidity("");error.hidden=true;return true;}catch{const message="Saisissez une zone IANA valide, par exemple Africa/Libreville.";input.setCustomValidity(message);error.textContent=message;error.hidden=false;return false;}}
function promotionOption(select,label,items,selected=""){
 select.replaceChildren(new Option(label,""));for(const item of items)select.add(new Option(item.label,item.value));select.value=selected;
}
async function promotionLoad(){
 if(!authState.me||!authHas("promotion.consulter")&&!authHas("promotion.gerer")&&!authHas("promotion.importer"))return;
 promotionState.site=authState.site;
 promotion$("promotion-import-toggle").hidden=!authHas("promotion.importer");promotion$("promotion-import-history-panel").hidden=!authHas("promotion.importer");
 if(!authHas("promotion.consulter")&&!authHas("promotion.gerer")){await promotionImportHistory();return;}
 promotionMessage("Chargement des promotions…");
 try{
  const params=new URLSearchParams({page:"1",page_size:"100"});const q=promotion$("promotion-search").value.trim();const status=promotion$("promotion-status").value;const start=promotion$("promotion-from").value;const end=promotion$("promotion-to").value;
  if(q)params.set("q",q);if(status)params.set("statut",status);if(start)params.set("debut_apres",start);if(end)params.set("fin_avant",end);
  const result=await promotionRequest(`?${params}`);promotionState.items=result.items;promotionRenderRows(result);promotionMessage("");
  await promotionLoadPolicy();
  if(authHas("promotion.importer"))await promotionImportHistory();
 }catch(error){promotionMessage(error.message,true);}
}
async function promotionLoadPolicy(){
 const panel=promotion$("promotion-policy-panel");panel.hidden=!authHas("promotion.plafond.gerer");if(panel.hidden)return;
 try{const policy=await promotionRequest("/plafond");promotion$("promotion-policy-state").textContent=policy.configure?`Révision ${policy.revision} · plafond ${promotionFormatRate(policy.plafond_taux)} % · effective ${policy.effective_le} · auteur ${policy.auteur_id}`:"Aucun plafond n’est configuré. Aucune version ne peut être validée avant sa définition explicite.";
  promotion$("promotion-policy-form").elements.plafond_taux.value=policy.plafond_taux||"";
  const overages=await promotionRequest("/plafond/depassements"),list=promotion$("promotion-overages");list.replaceChildren();
  if(overages.items.length){const title=document.createElement("h3");title.textContent=`Versions au-dessus du plafond actuel (${overages.items.length})`;list.append(title);for(const item of overages.items){const p=document.createElement("p");p.textContent=`${item.promotion_id} · v${item.version} · ${promotionFormatRate(item.taux)} % (plafond ${promotionFormatRate(item.plafond_courant)} %) · ${item.statut}. L’effet historique reste inchangé.`;list.append(p);}}
  else list.textContent="Aucun dépassement sur les versions programmées ou déjà validées.";
 }catch(error){promotion$("promotion-policy-state").textContent=error.message;}
}
function promotionRenderRows(result){
 const tbody=promotion$("promotion-rows");tbody.replaceChildren();
 for(const item of result.items){const tr=document.createElement("tr");for(const value of [item.code,item.nom,`${promotionFormatRate(item.taux)} %`,`${item.debut}${item.fin?` au ${item.fin}`:" et après"}`,item.sites.map(x=>x.code).join(", "),`${item.active?"Active":"Inactive"} · v${item.version}`]){const td=document.createElement("td");td.textContent=value;tr.append(td);}const action=document.createElement("td");const button=document.createElement("button");button.type="button";button.className="secondary";button.textContent="Consulter / modifier";button.addEventListener("click",()=>promotionEdit(item.id_promotion));action.append(button);tr.append(action);tbody.append(tr);}
 promotion$("promotion-count").textContent=`${result.total} promotion(s) · page ${result.page}`;if(!result.items.length)tbody.innerHTML='<tr><td colspan="7">Aucune promotion pour ces critères.</td></tr>';
}
async function promotionLoadProducts(query=""){
 const result=await promotionRequest(`/produits?q=${encodeURIComponent(query)}&page=1&page_size=100`);promotionState.products=result.items.filter(x=>x.promotion_autorisee);
 const products=promotionState.products.map(x=>({value:x.id_produit,label:x.nom}));promotionOption(promotion$("promotion-product"),"Choisir un produit",products);promotionOption(promotion$("promotion-preview-product"),"Choisir un produit",products);
 promotionFillPacks("promotion-product","promotion-pack");promotionFillPacks("promotion-preview-product","promotion-preview-pack");
}
function promotionFillPacks(productId,packId,selected=""){
 const product=promotionState.products.find(x=>x.id_produit===promotion$(productId).value);const packs=(product?.conditionnements||[]).map(x=>({value:x.id_conditionnement,label:`${x.code} · ${x.libelle}`}));promotionOption(promotion$(packId),"Tous les conditionnements",packs,selected);
}
function promotionRenderSites(selected=[]){
 const box=promotion$("promotion-sites");box.replaceChildren();const contexts=authState.me.contextes.filter(c=>(c.permissions_site||[]).includes("promotion.gerer"));
 if(!contexts.length){box.textContent="Aucun site autorisé pour gérer les promotions.";return;}
 for(const context of contexts){const label=document.createElement("label");label.className="check promotion-site-option";const input=document.createElement("input");input.type="checkbox";input.name="site_id";input.value=context.site_id;input.checked=selected.includes(context.site_id);label.append(input,document.createTextNode(`${context.code} · ${context.nom}`));box.append(label);}
}
function promotionRenderLines(){
 const list=promotion$("promotion-lines");list.replaceChildren();
 for(const [index,line] of promotionState.lines.entries()){
  const product=promotionState.products.find(x=>x.id_produit===line.produit_id);const pack=product?.conditionnements.find(x=>x.id_conditionnement===line.conditionnement_id);
  const li=document.createElement("li");li.append(document.createTextNode(`${product?.nom||line.produit_label||"Produit"} · ${pack?`${pack.code} · ${pack.libelle}`:"Tous les conditionnements"} `));const remove=document.createElement("button");remove.type="button";remove.className="secondary";remove.textContent="Retirer";remove.addEventListener("click",()=>{promotionState.lines.splice(index,1);promotionRenderLines();});li.append(remove);list.append(li);
 }
 if(!promotionState.lines.length)list.textContent="Aucun produit sélectionné.";
}
function promotionFillForm(item=null){
 promotionState.current=item;promotionState.lines=item?item.lignes.map(line=>({...line,produit_label:line.produit})):[];
 const form=promotion$("promotion-form");form.reset();promotion$("promotion-editor-title").textContent=item?`${item.nom} · version ${item.version}`:"Nouvelle promotion";
 form.elements.code.value=item?.code||"";form.elements.nom.value=item?.nom||"";form.elements.description.value=item?.description||"";form.elements.taux.value=item?.taux||"";form.elements.debut.value=item?.debut||new Date().toLocaleDateString("en-CA");form.elements.fin.value=item?.fin||"";
 const siteIds=(item?.sites||[]).map(x=>x.id_site);promotionRenderSites(siteIds);promotionRenderLines();
 const validation=promotion$("promotion-validation-panel"),history=promotion$("promotion-version-history");validation.hidden=!item;history.replaceChildren();
 promotion$("promotion-validation-form").reset();promotion$("promotion-validation-form").elements.debut_local.required=true;
 for(const version of item?.versions||[]){const card=document.createElement("article"),title=document.createElement("h4"),state=document.createElement("p");title.textContent=`Version ${version.version} · ${version.statut}`;state.textContent=`Créée le ${version.cree_le} par ${version.auteur_id} · empreinte ${version.snapshot_hash}`;card.append(title,state);
  for(const event of version.evenements||[]){const p=document.createElement("p");p.textContent=`${event.type} · enregistré ${event.enregistre_le}${event.effective_le?` · effet ${event.effective_le}`:""}${event.auteur_id?` · auteur ${event.auteur_id}`:""}${event.motif?` · ${event.motif}`:""}`;card.append(p);}
  if(version.statut==="PROGRAMMEE"){const button=document.createElement("button");button.type="button";button.className="secondary";button.textContent="Annuler la version programmée";button.addEventListener("click",async()=>{const motif=window.prompt("Motif obligatoire d’annulation :");if(!motif?.trim())return;try{await promotionRequest(`/${item.id_promotion}/versions/${version.version}/annuler`,{method:"POST",body:{motif:motif.trim(),cle_idempotence:crypto.randomUUID()}});await promotionEdit(item.id_promotion);await promotionLoad();}catch(error){promotionMessage(error.message,true);}});card.append(button);}
  if(version.statut==="APPLICABLE"){const button=document.createElement("button");button.type="button";button.className="secondary";button.textContent="Arrêter cette version";button.addEventListener("click",async()=>{const motif=window.prompt("Motif obligatoire d’arrêt immédiat :");if(!motif?.trim())return;try{await promotionRequest(`/${item.id_promotion}/versions/${version.version}/arreter`,{method:"POST",body:{motif:motif.trim(),cle_idempotence:crypto.randomUUID()}});await promotionEdit(item.id_promotion);await promotionLoad();}catch(error){promotionMessage(error.message,true);}});card.append(button);}
  if(version.statut==="ARRETEE"){const button=document.createElement("button");button.type="button";button.className="secondary";button.textContent="Préparer une reprise en nouvelle version";button.addEventListener("click",async()=>{const motif=window.prompt("Motif obligatoire de reprise; la version sera créée en brouillon :");if(!motif?.trim())return;try{const result=await promotionRequest(`/${item.id_promotion}/versions/${version.version}/reprendre`,{method:"POST",body:{motif:motif.trim(),cle_idempotence:crypto.randomUUID()}});await promotionEdit(item.id_promotion);await promotionLoad();promotionMessage(`Version ${result.version} créée en brouillon. Elle doit être validée à nouveau.`);}catch(error){promotionMessage(error.message,true);}});card.append(button);}
  history.append(card);
 }
 promotion$("promotion-validation-form").hidden=!item||!item.versions?.length||item.versions[0].statut!=="BROUILLON";
 promotion$("promotion-preview-date").value=item?.debut||form.elements.debut.value;promotion$("promotion-preview-result").replaceChildren();promotion$("promotion-editor").hidden=false;
}
async function promotionEdit(id){
 try{promotionMessage("Chargement de la promotion…");const item=await promotionRequest(`/${id}`);await promotionLoadProducts();promotionFillForm(item);promotionMessage("");promotion$("promotion-editor").scrollIntoView({behavior:"smooth",block:"start"});}
 catch(error){promotionMessage(error.message,true);}
}
promotion$("promotion-new").addEventListener("click",async()=>{try{if(!promotionState.products.length)await promotionLoadProducts();promotionFillForm();}catch(error){promotionMessage(error.message,true);}});
promotion$("promotion-cancel").addEventListener("click",()=>{promotion$("promotion-editor").hidden=true;promotionState.current=null;});
promotion$("promotion-refresh").addEventListener("click",()=>promotionLoad());
for(const id of ["promotion-search","promotion-status","promotion-from","promotion-to"])promotion$(id).addEventListener(id==="promotion-search"?"input":"change",()=>{if(id!=="promotion-search"||!promotion$(id).value||promotion$(id).value.length>=2)promotionLoad();});
promotion$("promotion-product").addEventListener("change",()=>promotionFillPacks("promotion-product","promotion-pack"));
promotion$("promotion-preview-product").addEventListener("change",()=>promotionFillPacks("promotion-preview-product","promotion-preview-pack"));
promotion$("promotion-product-search").addEventListener("change",async event=>{try{await promotionLoadProducts(event.target.value.trim());}catch(error){promotionMessage(error.message,true);}});
promotion$("promotion-add-line").addEventListener("click",()=>{
 const productId=promotion$("promotion-product").value;if(!productId){promotionMessage("Choisissez un produit avant de l’ajouter.",true);return;}
 const conditionnementId=promotion$("promotion-pack").value||null;if(promotionState.lines.some(x=>x.produit_id===productId&&x.conditionnement_id===conditionnementId)){promotionMessage("Ce choix figure déjà dans la sélection.",true);return;}
 promotionState.lines.push({produit_id:productId,conditionnement_id:conditionnementId});promotionRenderLines();promotionMessage("");
});
promotion$("promotion-form").addEventListener("submit",async event=>{
 event.preventDefault();const form=event.currentTarget;const sites=Array.from(form.querySelectorAll('[name="site_id"]:checked')).map(x=>x.value);
 const payload={code:form.elements.code.value.trim(),nom:form.elements.nom.value.trim(),description:form.elements.description.value.trim()||null,taux:form.elements.taux.value,debut:form.elements.debut.value,fin:form.elements.fin.value||null,active:false,sites_ids:sites,lignes:promotionState.lines.map(({produit_id,conditionnement_id})=>({produit_id,conditionnement_id}))};
 try{const item=promotionState.current?await promotionRequest(`/${promotionState.current.id_promotion}`,{method:"PUT",body:{...payload,version:promotionState.current.version}}):await promotionRequest("",{method:"POST",body:payload});promotionState.current=item;promotionState.lines=item.lignes.map(line=>({...line,produit_label:line.produit}));promotionFillForm(item);await promotionLoad();promotionMessage(`Promotion ${item.code} enregistrée, version ${item.version}.`);}
 catch(error){promotionMessage(error.message,true);}
});
promotion$("promotion-policy-form").addEventListener("submit",async event=>{event.preventDefault();const value=event.currentTarget.elements.plafond_taux.value;try{await promotionRequest("/plafond",{method:"PUT",body:{plafond_taux:value,cle_idempotence:crypto.randomUUID()}});await promotionLoadPolicy();promotionMessage("Nouvelle révision du plafond enregistrée.");}catch(error){promotionMessage(error.message,true);}});
promotion$("promotion-validation-form").elements.effet_immediat.addEventListener("change",event=>{promotion$("promotion-validation-form").elements.debut_local.required=!event.target.checked;});
const promotionZoneInput=promotion$("promotion-validation-form").elements.zone_reference;promotionZoneInput.addEventListener("input",()=>promotionTimezoneValid(promotionZoneInput));
promotion$("promotion-validation-form").addEventListener("submit",async event=>{event.preventDefault();const item=promotionState.current,form=event.currentTarget;if(!item)return;if(!promotionTimezoneValid(form.elements.zone_reference)){form.elements.zone_reference.reportValidity();return;}const immediate=form.elements.effet_immediat.checked;try{const result=await promotionRequest(`/${item.id_promotion}/versions/${item.version}/valider`,{method:"POST",body:{debut_local:immediate?null:form.elements.debut_local.value,fin_local:form.elements.fin_local.value||null,zone_reference:form.elements.zone_reference.value.trim(),effet_immediat:immediate,cle_idempotence:crypto.randomUUID()}});await promotionEdit(item.id_promotion);await promotionLoad();promotionMessage(`Version ${result.version} validée · ${result.statut} · UTC ${result.debut_utc}.`);}catch(error){promotionMessage(error.message,true);}});
promotion$("promotion-preview").addEventListener("click",async()=>{
 const current=promotionState.current,productId=promotion$("promotion-preview-product").value,packId=promotion$("promotion-preview-pack").value,quantity=Number(promotion$("promotion-preview-quantity").value),date=promotion$("promotion-preview-date").value;
 const out=promotion$("promotion-preview-result");out.replaceChildren();if(!productId||!packId){out.textContent="Choisissez un produit et un conditionnement.";return;}if(!current){out.textContent="Enregistrez la promotion pour obtenir son identifiant et sa version avant l’aperçu.";return;}
 try{const result=await promotionRequest("/previsualisation",{method:"POST",body:{promotion_id:current.id_promotion,produit_id:productId,conditionnement_id:packId,quantite:quantity,jour:date||null}});const heading=document.createElement("p");heading.className="promotion-preview-note";heading.textContent=result.promotion_applicable?`${result.promotion?.code} · version ${result.promotion?.version} · ${result.promotion.active?"active":"simulation avant activation"}`:result.motif;out.append(heading);const table=document.createElement("dl");for(const [label,value] of [["Prix unitaire catalogue HT",promotionMoney(result.prix_unitaire_catalogue_ht)],["Quantité",String(result.quantite)],["Réduction",`${promotionFormatRate(result.taux_reduction)} % · ${promotionMoney(result.montant_reduction_ht)}`],["Prix net HT",promotionMoney(result.prix_net_ht)],[`TVA ${promotionFormatRate(result.taux_tva)} %`,promotionMoney(result.montant_tva)],["Total TTC",promotionMoney(result.montant_ttc)]]){const dt=document.createElement("dt");dt.textContent=label;const dd=document.createElement("dd");dd.textContent=value;table.append(dt,dd);}out.append(table);}
 catch(error){out.textContent=error.message;}
});

const promotionImportState={pending:null};
function promotionImportMessage(text,error=false){const node=promotion$("promotion-import-message");node.textContent=text;node.className=error?"error":"";}
function promotionImportError(data,status){if(typeof data?.detail==="string")return data.detail;if(Array.isArray(data?.detail))return data.detail.map(x=>x.msg).join(" · ");return status===403?"Vous n’avez pas le droit d’importer sur ce site.":"L’import n’a pas abouti.";}
function promotionImportSelectedSites(){return Array.from(promotion$("promotion-import-sites").querySelectorAll('input[name="promotion-import-site"]:checked')).map(x=>x.value);}
function promotionImportRenderSites(){
 const box=promotion$("promotion-import-sites");box.replaceChildren();const contexts=authState.me.contextes.filter(c=>(c.permissions_site||[]).includes("promotion.importer"));
 const unique=new Map(contexts.map(c=>[c.site_id,c]));
 if(!unique.size){box.textContent="Aucun site autorisé pour l’import de promotions.";return;}
 for(const context of unique.values()){const label=document.createElement("label");label.className="check promotion-site-option";const input=document.createElement("input");input.type="checkbox";input.name="promotion-import-site";input.value=context.site_id;label.append(input,document.createTextNode(`${context.code} · ${context.nom}`));box.append(label);}
}
function promotionImportRenderRows(lines){
 const body=promotion$("promotion-import-rows");body.replaceChildren();
 for(const line of lines){const tr=document.createElement("tr");for(const value of [line.numero,line.reference_produit,line.designation,line.promotion,line.periode,`${promotionFormatRate(line.taux)} %`,line.statut,line.motif||"—"]){const td=document.createElement("td");td.textContent=String(value);tr.append(td);}body.append(tr);}
}
async function promotionImportTemplate(format){
 try{const response=await authFetch(`${promotionBase()}/imports/modele?format=${format}`);if(!response.ok){const data=await response.json().catch(()=>null);throw Error(promotionImportError(data,response.status));}
  const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement("a");link.href=url;link.download=format==="CSV"?"modele-promotions-p9.csv":"modele-promotions-p9.xlsx";link.click();setTimeout(()=>URL.revokeObjectURL(url),60000);
 }catch(error){promotionImportMessage(error.message,true);}
}
async function promotionImportHistory(){
 const body=promotion$("promotion-import-history"),message=promotion$("promotion-imports-message");body.replaceChildren();
 try{const result=await promotionRequest("/imports?page=1&page_size=100");if(!result.items.length){message.textContent="Aucun import confirmé visible depuis ce site.";return;}
  message.textContent=`${result.total} import(s) confirmé(s).`;
  for(const item of result.items){const tr=document.createElement("tr");for(const value of [item.nom_fichier,item.format,new Date(item.cree_le).toLocaleString("fr-FR"),`${item.compteurs.VALIDEE||0} ligne(s)`,item.sites.join(", ")]){const td=document.createElement("td");td.textContent=value;tr.append(td);}
   const action=document.createElement("td"),button=document.createElement("button");button.type="button";button.className="secondary";button.textContent="Consulter";button.addEventListener("click",()=>promotionImportDetail(item));action.append(button);tr.append(action);body.append(tr);}
 }catch(error){message.textContent=error.message;message.className="error";}
}
async function promotionImportDetail(item){
 const panel=promotion$("promotion-import-detail");panel.replaceChildren();panel.hidden=false;
 try{const chosen=await promotionRequest(`/imports/${encodeURIComponent(item.id_import)}`);
  const title=document.createElement("h3");title.textContent=`${chosen.nom_fichier} · ${chosen.format} · ${new Date(chosen.cree_le).toLocaleString("fr-FR")}`;panel.append(title);
  const notice=document.createElement("p");notice.textContent=`${chosen.compteurs.VALIDEE||0} ligne(s) validée(s) · ${chosen.sites.join(", ")}.`;panel.append(notice);
  const table=document.createElement("table"),head=document.createElement("thead"),headRow=document.createElement("tr"),body=document.createElement("tbody");
  for(const label of ["Ligne","Référence produit","Désignation","Promotion","Période","Taux","Conditionnement","Résultat"]){const th=document.createElement("th");th.textContent=label;headRow.append(th);}head.append(headRow);
  for(const line of chosen.lignes){const tr=document.createElement("tr");for(const value of [line.numero,line.reference_produit,line.designation,line.promotion,line.periode,`${promotionFormatRate(line.taux)} %`,line.conditionnement,line.motif||"Importée"]){const td=document.createElement("td");td.textContent=String(value);tr.append(td);}body.append(tr);}table.append(head,body);panel.append(table);promotionImportMessage("");
 }catch(error){promotionImportMessage(error.message,true);}
}
promotion$("promotion-import-toggle").addEventListener("click",()=>{const panel=promotion$("promotion-import-panel");panel.hidden=!panel.hidden;if(!panel.hidden)promotionImportRenderSites();});
promotion$("promotion-import-template-csv").addEventListener("click",()=>promotionImportTemplate("CSV"));
promotion$("promotion-import-template-xlsx").addEventListener("click",()=>promotionImportTemplate("XLSX"));
promotion$("promotion-imports-refresh").addEventListener("click",()=>promotionImportHistory());
promotion$("promotion-import-form").addEventListener("submit",async event=>{
 event.preventDefault();const file=promotion$("promotion-import-file").files[0],sites_ids=promotionImportSelectedSites();promotionImportState.pending=null;promotion$("promotion-import-confirm").disabled=true;promotion$("promotion-import-result").textContent="";promotion$("promotion-import-detail").hidden=true;
 if(!file){promotionImportMessage("Choisissez un fichier CSV ou Excel.",true);return;}if(file.size>4_000_000){promotionImportMessage("Fichier limité à 4 Mo ; scindez les lots volumineux.",true);return;}if(!sites_ids.length){promotionImportMessage("Choisissez au moins un site autorisé.",true);return;}
 const extension=file.name.toLowerCase().split(".").pop(),format=extension==="csv"?"CSV":extension==="xlsx"?"XLSX":null;if(!format){promotionImportMessage("Choisissez un fichier .csv ou .xlsx.",true);return;}
 promotionImportMessage("Lecture et validation du fichier…");
 try{const encoded=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(",")[1]);reader.onerror=()=>reject(Error("Lecture du fichier impossible."));reader.readAsDataURL(file);});
  const payload={nom_fichier:file.name,format,contenu_base64:encoded,feuille:promotion$("promotion-import-sheet").value.trim()||null,sites_ids};
  const result=await promotionRequest("/imports/previsualiser",{method:"POST",body:payload});promotionImportRenderRows(result.lignes);promotion$("promotion-import-summary").textContent=`${result.total} ligne(s) · ${result.compteurs.VALIDEE} acceptable(s) · ${result.compteurs.REJETEE} rejetée(s) · ${result.compteurs.AMBIGUE} ambiguë(s). Aucune promotion n’a été créée.`;
  promotionImportState.pending=result.confirmation_possible?{payload,preview:result}:null;promotion$("promotion-import-confirm").disabled=!result.confirmation_possible;
  promotionImportMessage(result.confirmation_possible?"Aperçu prêt. Les promotions seront créées inactives après confirmation.":"Corrigez les lignes signalées puis choisissez à nouveau le fichier.",!result.confirmation_possible);
 }catch(error){promotionImportMessage(error.message,true);}
});
promotion$("promotion-import-confirm").addEventListener("click",async()=>{
 const pending=promotionImportState.pending;if(!pending)return;const count=pending.preview.total;
 if(!window.confirm(`Confirmer l’import des ${count} ligne(s) valides ? Les promotions seront créées inactives. Cette empreinte de fichier ne pourra pas être importée une seconde fois.`))return;
 const button=promotion$("promotion-import-confirm");button.disabled=true;promotionImportMessage("Import confirmé en cours…");
 try{const result=await promotionRequest("/imports/confirmer",{method:"POST",body:{...pending.payload,empreinte_attendue:pending.preview.empreinte_confirmation,confirmer:true}});promotionImportState.pending=null;promotion$("promotion-import-result").textContent=`Import terminé : ${result.promotions_creees} promotion(s), ${result.compteurs.VALIDEE} ligne(s). Le rapport ${result.nom_fichier} est enregistré.`;promotion$("promotion-import-summary").textContent="";promotionImportRenderRows([]);promotionImportMessage("");await promotionLoad();await promotionImportHistory();
 }catch(error){promotionImportMessage(error.message,true);button.disabled=false;}
});
