"""Prévisualisation persistée, reprise par lots et conseils distincts des tarifs."""
import csv
import base64
import hashlib
import io
import json
import re
import zipfile
from unicodedata import normalize
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4
from sqlalchemy import select, func
from neosys_pharma.domain.catalogue import Produit, Conditionnement, ReferenceProduit, CategorieProduit, texte
from neosys_pharma.domain.tarification import TarifReference, TarifProduitSite, decimal_valide, RegimeTVA
from neosys_pharma.infrastructure.catalogue_models import ReferenceProduitModel, ConditionnementModel
from neosys_pharma.infrastructure.import_catalogue_models import ImportCatalogueModel, LigneImportCatalogueModel, ConseilTarifSourceModel
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel, ProduitFournisseurModel, TarifFournisseurModel
from neosys_pharma.application.tarification_service import TarificationService
from neosys_pharma.application.fournisseurs_service import FournisseursService

COLONNES = ('CIP', 'Quantite', 'Description', 'DCI', 'PrixAchat', 'PrixVente')


def lignes_csv(reader):
    try:
        yield from reader
    except csv.Error as exc:
        raise ValueError("Structure CSV invalide : " + str(exc)) from exc


def lignes_xlsx(encoded):
    try:
        from openpyxl import load_workbook
        payload = base64.b64decode(encoded, validate=True)
        if len(payload) > 12_000_000:
            raise ValueError('Fichier limité à 12 Mo.')
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            members = archive.infolist()
            if len(members) > 2000 or sum(item.file_size for item in members) > 64_000_000:
                raise ValueError('Classeur XLSX compressé ou volumineux refusé.')
            if 'xl/workbook.xml' not in archive.namelist():
                raise ValueError('Classeur XLSX invalide ou illisible.')
        workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=False, keep_links=False)
        sheet = workbook.active
        rows = sheet.iter_rows()
        first = next(rows, None)
        if first is None:
            raise ValueError('Le classeur ne contient aucune ligne.')
        headers = [str(cell.value).strip() if cell.value is not None else '' for cell in first]
        if any(cell.data_type == 'f' for cell in first):
            raise ValueError('Les formules Excel sont interdites dans les en-têtes.')
        if any(not header for header in headers):
            raise ValueError('Chaque colonne Excel doit avoir un en-tête.')

        def values():
            try:
                for number, cells in enumerate(rows, 1):
                    if number > 20000:
                        raise ValueError('Limite de 20 000 lignes par fichier.')
                    if any(cell.data_type == 'f' for cell in cells):
                        raise ValueError('Les formules Excel sont interdites ; utilisez des valeurs calculées explicites.')
                    raw = {header: (str(cell.value) if cell.value is not None else None) for header, cell in zip(headers, cells)}
                    raw['__xlsx_text_fields__'] = {header: isinstance(cell.value, str) for header, cell in zip(headers, cells)}
                    yield raw
            finally:
                workbook.close()
        return headers, values(), payload
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('Classeur XLSX invalide ou illisible.') from exc


def montant(raw):
    if not raw.strip(): return None
    try:
        return decimal_valide(raw.replace('\u00a0','').replace(' ','').replace(',','.'))
    except Exception as exc:
        raise ValueError('Montant invalide.') from exc


class ImportCatalogueService:
    def __init__(self, catalogue):
        self.catalogue = catalogue
        self.repo = catalogue.repo
        self.session = self.repo.session

    def obtenir(self, org, ident):
        item = self.session.scalar(select(ImportCatalogueModel).where(ImportCatalogueModel.id_import==ident,ImportCatalogueModel.organisation_id==org))
        if not item: raise LookupError('Import introuvable.')
        return item

    def rapprocher(self, org, cip):
        return self.session.scalar(select(ConditionnementModel).join(ReferenceProduitModel,ReferenceProduitModel.conditionnement_id==ConditionnementModel.id_conditionnement).where(ReferenceProduitModel.organisation_id==org, ReferenceProduitModel.type_reference=='CIP7',ReferenceProduitModel.valeur==cip))

    def previsualiser(self, org, utilisateur, contenu, nom_fichier, source, mapping):
        if nom_fichier.lower().endswith('.xlsx'):
            headers, reader, file_bytes = lignes_xlsx(contenu)
            if len(file_bytes) > 12_000_000: raise ValueError('Fichier limité à 12 Mo.')
            file_hash = hashlib.sha256(file_bytes).hexdigest()
            is_xlsx = True
        elif nom_fichier.lower().endswith('.csv'):
            file_bytes = contenu.encode('utf-8')
            if len(file_bytes) > 12_000_000: raise ValueError('Fichier limité à 12 Mo.')
            sample=contenu.lstrip('\ufeff')
            delimiter = ';' if ';' in sample.partition('\n')[0] else ','
            reader=csv.DictReader(io.StringIO(sample,newline=''),delimiter=delimiter,strict=True)
            headers=reader.fieldnames or []
            file_hash = hashlib.sha256(file_bytes).hexdigest()
            is_xlsx = False
        else:
            raise ValueError('Formats acceptés : CSV UTF-8 ou classeur XLSX.')
        mapping=mapping or {x:x for x in COLONNES if x in headers}
        if set(mapping)-set(COLONNES) or not {'CIP','Description'} <= set(mapping) or any(v not in headers for v in mapping.values()) or len(set(mapping.values()))!=len(mapping):
            raise ValueError('Correspondance unique des colonnes CIP et Description obligatoire ; autres colonnes facultatives.')
        if len(headers)!=len(set(headers)): raise ValueError('En-têtes de colonnes dupliqués.')
        job=ImportCatalogueModel(id_import=uuid4(),organisation_id=org,utilisateur_id=utilisateur,nom_fichier=nom_fichier,source=texte(source,200,code=False),empreinte=file_hash,mapping=mapping,cree_le=datetime.now(timezone.utc),total=0)
        with self.repo.transaction():
            self.session.add(job);self.session.flush()
            # Fetch references once rather than issuing thousands of preview queries.
            refs=dict(self.session.execute(select(ReferenceProduitModel.valeur,ReferenceProduitModel.conditionnement_id).where(ReferenceProduitModel.organisation_id==org,ReferenceProduitModel.type_reference=='CIP7')).all())
            seen=set()
            for numero, raw in enumerate(lignes_csv(reader),1):
                if numero>20000: raise ValueError('Limite de 20 000 lignes par fichier.')
                data={x:(raw.get(mapping.get(x,'')) or '').strip() for x in COLONNES}
                # Preserve the mapped source spelling in the report. Only the catalogue
                # designation is normalized when an explicit write is made.
                designation = normalize('NFC', data['Description']).upper()
                errors=[]
                if is_xlsx and not raw.get('__xlsx_text_fields__',{}).get(mapping.get('CIP',''),False): errors.append('CIP7 Excel doit être une cellule texte afin de préserver les zéros initiaux.')
                if None in raw or any(v is None for v in raw.values()): errors.append("Nombre de champs incohérent avec l’en-tête CSV.")
                if not re.fullmatch('[0-9]{7}',data['CIP']): errors.append('CIP7 : exactement sept chiffres, zéros initiaux conservés.')
                if not designation or len(designation)>200: errors.append('Désignation obligatoire, au plus 200 caractères.')
                if len(data['DCI'])>2000: errors.append('DCI brute limitée à 2000 caractères.')
                if data['CIP'] in seen: errors.append('CIP7 dupliqué dans le fichier.')
                seen.add(data['CIP'])
                for col in ('PrixAchat','PrixVente'):
                    try: montant(data[col])
                    except ValueError: errors.append(f'{col} invalide.')
                self.session.add(LigneImportCatalogueModel(id_ligne=uuid4(),organisation_id=org,import_id=job.id_import,numero=numero,donnees=data,erreurs=errors,statut='INVALIDE' if errors else ('EXISTANT' if data['CIP'] in refs else 'INCONNU'),conditionnement_id=refs.get(data['CIP'])))
                if numero%200==0:self.session.flush()
                job.total=numero
            if not job.total:raise ValueError('Le fichier ne contient aucune ligne.')
        return {'id_import':job.id_import,'total':job.total,'colonnes':headers,'mapping':mapping,'empreinte':job.empreinte}

    def rapport(self, org, ident, page, taille):
        job=self.obtenir(org,ident)
        filtres=(LigneImportCatalogueModel.import_id==ident,LigneImportCatalogueModel.organisation_id==org)
        counts=dict(self.session.execute(select(LigneImportCatalogueModel.statut,func.count()).where(*filtres).group_by(LigneImportCatalogueModel.statut)).all())
        rows=self.session.scalars(select(LigneImportCatalogueModel).where(*filtres).order_by(LigneImportCatalogueModel.numero).offset((page-1)*taille).limit(taille))
        return {'id_import':ident,'nom_fichier':job.nom_fichier,'source':job.source,'options':job.options,'total':job.total,'compteurs':counts,'page':page,'page_size':taille,'items':[{'id_ligne':r.id_ligne,'numero':r.numero,'donnees':r.donnees,'erreurs':r.erreurs,'statut':r.statut,'produit_id':r.produit_id,'conditionnement_id':r.conditionnement_id} for r in rows]}

    def executer_lot(self, org, ident, *, offset, taille, mode, categorie_id, conditionnement_libelle, devise, enrichir_designation, fournisseur_id=None):
        job=self.obtenir(org,ident)
        mode={'catalogue':'COMPLEMENT','conseils':'conseils'}.get(mode,mode)
        if mode not in ('COMPLEMENT','INITIALISATION_FOURNISSEUR','conseils'):
            raise ValueError('Parcours d’import inconnu.')
        devise=devise.strip().upper()
        if len(devise)!=3 or not devise.isascii() or not devise.isalpha():raise ValueError('Devise ISO requise.')
        rows=list(self.session.scalars(select(LigneImportCatalogueModel).where(LigneImportCatalogueModel.import_id==ident,LigneImportCatalogueModel.organisation_id==org).order_by(LigneImportCatalogueModel.numero).offset(offset).limit(taille)))
        with self.repo.transaction():
            self.repo.verrouiller_organisation(org)
            self.session.refresh(job)
            if mode=='INITIALISATION_FOURNISSEUR':
                supplier=self.session.scalar(select(FournisseurModel).where(FournisseurModel.id_fournisseur==fournisseur_id,FournisseurModel.organisation_id==org,FournisseurModel.actif.is_(True))) if fournisseur_id else None
                if supplier is None:raise ValueError('Un fournisseur actif de la même organisation est obligatoire.')
            elif fournisseur_id is not None:
                raise ValueError('Un fournisseur ne peut être choisi que pour INITIALISATION_FOURNISSEUR.')
            options={'mode':mode,'devise':devise,'enrichir_designation':enrichir_designation,'categorie_id':str(categorie_id) if categorie_id else None,'conditionnement_libelle':conditionnement_libelle,'fournisseur_id':str(fournisseur_id) if fournisseur_id else None}
            if job.options is not None and any(job.options.get(k)!=options[k] for k in ('mode','devise','enrichir_designation')):
                raise ValueError('Usage, devise et choix d’enrichissement sont figés pour cet import ; créez une nouvelle prévisualisation pour les modifier.')
            if job.options is not None and job.options.get('fournisseur_id')!=options['fournisseur_id']:
                raise ValueError('Le fournisseur est figé dès le lancement de cet import.')
            if job.options is not None:
                for key in ('categorie_id','conditionnement_libelle'):
                    previous=job.options.get(key)
                    if previous and options[key] and previous!=options[key]:
                        raise ValueError('La catégorie et le conditionnement sont figés dès leur premier choix.')
                    options[key]=previous or options[key]
            job.options=options
            if categorie_id: self.catalogue.obtenir(CategorieProduit,categorie_id,org)
            for line in rows:
                self.session.refresh(line)
                if line.statut in ('INVALIDE','IMPORTE','CONSEIL','IGNORE','A_PUBLIER'):continue
                data=line.donnees
                if mode=='INITIALISATION_FOURNISSEUR' and data.get('PrixAchat'):
                    try:
                        supplier_amount=montant(data['PrixAchat'])
                        if supplier_amount.as_tuple().exponent < -2:
                            raise ValueError('Le tarif fournisseur existant accepte au plus deux décimales.')
                    except ValueError as exc:
                        line.statut='INVALIDE';line.erreurs=[str(exc)];continue
                pack=self.rapprocher(org,data['CIP'])
                if not pack:
                    if mode=='conseils':line.statut='IGNORE';line.erreurs=[];continue
                    if not categorie_id or not conditionnement_libelle:
                        line.statut='INCONNU';line.erreurs=['Produit inconnu : catégorie et libellé commercial du conditionnement obligatoires.'];continue
                # Batches only stage import lines. Product/price data remains invisible
                # until the final batch publishes every eligible line atomically below.
                line.statut='A_PUBLIER';line.erreurs=[]
                if pack:
                    line.produit_id=pack.produit_id;line.conditionnement_id=pack.id_conditionnement
            termine=offset+len(rows)>=job.total
            if termine:
                all_lines=list(self.session.scalars(select(LigneImportCatalogueModel).where(LigneImportCatalogueModel.import_id==ident,LigneImportCatalogueModel.organisation_id==org).order_by(LigneImportCatalogueModel.numero)))
                for line in all_lines:
                    if line.statut not in ('A_PUBLIER','INCONNU','EXISTANT'):continue
                    data=line.donnees
                    if mode=='INITIALISATION_FOURNISSEUR' and data.get('PrixAchat'):
                        try:
                            supplier_amount=montant(data['PrixAchat'])
                            if supplier_amount.as_tuple().exponent < -2:
                                raise ValueError('Le tarif fournisseur existant accepte au plus deux décimales.')
                        except ValueError as exc:
                            line.statut='INVALIDE';line.erreurs=[str(exc)];continue
                    pack=self.rapprocher(org,data['CIP'])
                    if not pack:
                        if mode=='conseils':line.statut='IGNORE';line.erreurs=[];continue
                        if not categorie_id or not conditionnement_libelle:
                            line.statut='INCONNU';line.erreurs=['Produit inconnu : catégorie et libellé commercial du conditionnement obligatoires.'];continue
                        prod=Produit(organisation_id=org,nom=data['Description'],categorie_id=categorie_id)
                        packaging=Conditionnement(organisation_id=org,produit_id=prod.id_produit,code='IMPORT-'+data['CIP'],libelle=conditionnement_libelle)
                        self.repo.enregistrer(prod);self.repo.enregistrer(packaging)
                        self.repo.enregistrer(ReferenceProduit(organisation_id=org,conditionnement_id=packaging.id_conditionnement,type_reference='CIP7',valeur=data['CIP']))
                        pack=self.rapprocher(org,data['CIP'])
                    elif enrichir_designation and mode in ('COMPLEMENT','INITIALISATION_FOURNISSEUR'):
                        from dataclasses import replace
                        prod=self.catalogue.obtenir(Produit,pack.produit_id,org)
                        self.repo.enregistrer(replace(prod,nom=data['Description']))
                    line.produit_id=pack.produit_id;line.conditionnement_id=pack.id_conditionnement
                    if mode=='INITIALISATION_FOURNISSEUR':
                        supplier=self.session.scalar(select(FournisseurModel).where(FournisseurModel.id_fournisseur==fournisseur_id,FournisseurModel.organisation_id==org,FournisseurModel.actif.is_(True)))
                        if supplier is None:
                            raise ValueError('Le fournisseur a été désactivé avant la publication; aucune ligne n’a été publiée.')
                        service=FournisseursService(self.session)
                        offer=self.session.scalar(select(ProduitFournisseurModel).where(ProduitFournisseurModel.fournisseur_id==fournisseur_id,ProduitFournisseurModel.conditionnement_id==pack.id_conditionnement,ProduitFournisseurModel.organisation_id==org))
                        if offer is None:
                            offer=service.associer_produit(org,fournisseur_id,{'produit_id':pack.produit_id,'conditionnement_id':pack.id_conditionnement,'date_debut':date.today(),'reference_fournisseur':None,'date_fin':None,'actif':True},job.utilisateur_id,commit=False)
                        purchase_amount=montant(data['PrixAchat'])
                        if purchase_amount is not None:
                            tariffs=list(self.session.scalars(select(TarifFournisseurModel).where(TarifFournisseurModel.offre_id==offer.id_offre,TarifFournisseurModel.organisation_id==org).order_by(TarifFournisseurModel.version.desc())))
                            identical=next((row for row in tariffs if row.montant==purchase_amount and row.devise==devise and row.date_debut==date.today() and row.date_fin is None),None)
                            active=next((row for row in tariffs if row.date_debut<=date.today() and (row.date_fin is None or row.date_fin>=date.today())),None)
                            if active and not identical:
                                line.statut='CONFLIT';line.erreurs=['Une offre fournisseur active existe déjà avec une autre version tarifaire; aucun tarif n’a été écrasé.'];continue
                            if not identical:
                                service.ajouter_tarif(org,fournisseur_id,offer.id_offre,{'date_debut':date.today(),'date_fin':None,'montant':purchase_amount,'devise':devise},job.utilisateur_id,commit=False)
                # File+mapping+row+currency identifies a source observation, not an operational price.
                    empreinte=hashlib.sha256(json.dumps([job.empreinte,job.mapping,line.numero,devise,job.source],sort_keys=True).encode()).hexdigest()
                    existing=self.session.scalar(select(ConseilTarifSourceModel.id_conseil).where(ConseilTarifSourceModel.organisation_id==org,ConseilTarifSourceModel.empreinte_ligne==empreinte))
                    if not existing:
                        self.session.add(ConseilTarifSourceModel(id_conseil=uuid4(),organisation_id=org,conditionnement_id=pack.id_conditionnement,import_id=ident,empreinte_ligne=empreinte,source=job.source,cip7=data['CIP'],dci_brute=data['DCI'] or None,prix_achat_indicatif=montant(data['PrixAchat']),prix_vente_conseille=montant(data['PrixVente']),devise=devise.upper(),releve_le=datetime.now(timezone.utc)))
                    line.statut='IMPORTE' if mode in ('COMPLEMENT','INITIALISATION_FOURNISSEUR') else 'CONSEIL';line.erreurs=[]
                self.session.flush()
        return {'id_import':ident,'traitees':len(rows),'offset_suivant':offset+len(rows),'termine':termine}

    def appliquer(self, org, ids, *, debut, fin, niveau, site_id, base_prix, confirmer):
        if not confirmer:raise ValueError('Validation explicite des modifications tarifaires requise.')
        tariffs=TarificationService(self.catalogue)
        with self.repo.transaction():
            self.repo.verrouiller_organisation(org)
            result=[]
            for ident in ids:
                quote=self.session.scalar(select(ConseilTarifSourceModel).where(ConseilTarifSourceModel.id_conseil==ident,ConseilTarifSourceModel.organisation_id==org))
                if not quote:raise LookupError('Conseil tarifaire introuvable.')
                if quote.prix_vente_conseille is None:raise ValueError('Prix conseillé absent.')
                pack=self.catalogue.obtenir(Conditionnement,quote.conditionnement_id,org)
                value=quote.prix_vente_conseille
                if base_prix=='TTC':
                    prod=self.catalogue.obtenir(Produit,pack.produit_id,org)
                    tax=tariffs.actif(RegimeTVA,org,debut,code=prod.regime_tva_code) if prod.regime_tva_code else None
                    if prod.regime_tva_code and not tax:raise ValueError('TVA inconnue à la date choisie.')
                    # A TTC conversion cannot cover changing TVA rates with one HT value.
                    if tax and (tax.fin is not None and (fin is None or fin>tax.fin)):raise ValueError('La période TTC doit rester dans la période TVA connue.')
                    value=(value/(1+(tax.taux if tax else Decimal(0))/100)).quantize(Decimal('.0001'),rounding=ROUND_HALF_UP)
                attrs={'organisation_id':org,'conditionnement_id':pack.id_conditionnement,'montant_ht':value,'devise':quote.devise,'debut':debut,'fin':fin,'provenance':'CONSEIL VALIDÉ '+str(quote.id_conseil)}
                if niveau=='produit_site':item=TarifProduitSite(**attrs,site_id=site_id,produit_id=pack.produit_id)
                else:item=TarifReference(**attrs)
                # Exact re-approval is idempotent; a conflicting price/period is rejected.
                old=next((x for x in self.repo.lister(type(item),org,**tariffs.scope(item)) if x.debut==debut and x.fin==fin and x.montant_ht==value and x.devise==quote.devise and x.provenance==item.provenance),None)
                if old:result.append(old.id_tarif);continue
                tariffs.valider(item);self.repo.enregistrer(item);result.append(item.id_tarif)
        return {'tarifs_crees_ou_existants':result}
