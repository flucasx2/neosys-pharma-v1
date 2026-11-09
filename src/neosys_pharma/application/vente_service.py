"""Une transaction unique P4/P3, sans appels HTTP ni commit intermédiaire."""
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid5
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from neosys_pharma.domain.vente import EtatVente,ModeVente,LigneVente,transition,remise_valide
from neosys_pharma.domain.stock import ConflitStock
from neosys_pharma.infrastructure.vente_models import VenteModel,LigneVenteModel,ReservationVenteModel,DemandeRemiseModel,EvenementVenteModel
from neosys_pharma.infrastructure.client_models import ClientModel
from neosys_pharma.infrastructure.organisation_models import PosteVenteModel,CaisseModel
from neosys_pharma.infrastructure.catalogue_models import CategorieProduitModel,ProduitModel,ReferenceProduitModel
from neosys_pharma.infrastructure.stock_models import LotModel, OperationStockModel, ReservationStockModel, StockEmplacementModel
from neosys_pharma.application.stock_service import serial
from neosys_pharma.application.catalogue_service import CatalogueService
from neosys_pharma.application.tarification_service import TarificationService
from neosys_pharma.infrastructure.catalogue_repository import SqlAlchemyCatalogueRepository

from neosys_pharma.application.remises_service import RemisesService

class VenteService(RemisesService):
    def __init__(self,stock,site):
        self.stock=stock;self.s=stock.s;self.org=stock.org;self.site=site
        self.tarifs=TarificationService(CatalogueService(SqlAlchemyCatalogueRepository(self.s)))

    def obtenir(self,key,permission):
        v=self.stock.obtenir(VenteModel,key)
        if v.site_id!=self.site:raise PermissionError('Vente hors du site courant.')
        self.stock.emplacement(v.emplacement_id,permission)
        return v

    def lignes(self,v):return self.stock.lignes(LigneVenteModel,vente_id=v.id)

    def evenement(self,v,type,**data):
        self.stock.ajouter(EvenementVenteModel,vente_id=v.id,auteur_id=self.stock.user,type=type,donnees=jsonable_encoder({**data, "operation_id":str(self.stock.op)}))

    def editable(self,v):
        if v.etat!='PREPARATION':raise ConflitStock('Reprendre la préparation avant modification ; vente terminale non modifiable.')

    def revision(self,v,expected):
        if v.revision!=expected:raise ConflitStock('Préparation modifiée : actualiser avant de poursuivre.')

    def creer(self,data):
        loc=self.stock.emplacement(data['emplacement_id'],'vente.preparer')
        if loc.site_id!=self.site:raise PermissionError('Emplacement hors du site courant.')
        poste=self.s.get(PosteVenteModel,data['poste_id'])
        if not poste or not poste.actif or poste.emplacement_id!=loc.id_emplacement:raise PermissionError('Poste de vente incompatible ou inactif.')
        if data['mode']=='CREDIT':self.stock.access('vente.credit',self.site,loc.id_emplacement)
        client_id=data.get('client_id')
        if client_id:
            client=self.s.get(ClientModel,client_id)
            if not client or client.organisation_id!=self.org or not client.actif:raise PermissionError('Fiche client absente, inactive ou hors organisation.')
        v=self.stock.ajouter(VenteModel,site_id=self.site,emplacement_id=loc.id_emplacement,poste_id=poste.id_poste_vente,vendeur_id=self.stock.user,mode=data['mode'],destinataire=data.get('destinataire',{}))
        v.client_id=client_id
        self.evenement(v,'CREATION',mode=v.mode,poste_id=v.poste_id)
        return self.detail(v)

    def affecter_client(self,v,client_id,expected):
        self.editable(v);self.revision(v,expected)
        if client_id is not None:
            client=self.s.get(ClientModel,client_id)
            if not client or client.organisation_id!=self.org or not client.actif:
                raise PermissionError('Fiche client absente, inactive ou hors organisation.')
        previous=v.client_id
        v.client_id=client_id;v.revision+=1
        self.evenement(v,'CLIENT_AFFECTE',client_id=client_id,precedent=previous,revision=v.revision)
        self.s.flush()
        return self.detail(v)

    def liberer_ligne(self,line):
        for link in self.stock.lignes(ReservationVenteModel,ligne_id=line.id):
            r=self.stock.obtenir(ReservationStockModel,link.reservation_id)
            if r.statut=='ACTIVE':self.stock.terminer_reservation(r.id,permission='stock.reserver',interne=True)

    def invalider_remises(self,v):
        for line in self.lignes(v):line.remise_appliquee=None
        for r in self.stock.lignes(self.remise_model,vente_id=v.id):
            if r.statut in ('DEMANDEE','AUTORISEE'):
                r.statut='INVALIDEE';self.evenement(v,'REMISE_INVALIDEE',demande_id=r.id,revision=v.revision)

    def invalider_promotions(self,v):
        for line in self.lignes(v):
            if line.promotion_appliquee:
                self.evenement(v,'PROMOTION_INVALIDEE',ligne_id=line.id,
                               promotion=line.promotion_appliquee,raison='PREPARATION_MODIFIEE')
                line.promotion_appliquee=None

    def _promotion_for_line(self,line,instant):
        from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
        from neosys_pharma.domain.promotions import money, reduction
        from neosys_pharma.infrastructure.promotion_models import PromotionVersionModel
        lifecycle=PromotionLifecycleService(self.s)
        candidates=[]
        versions=self.s.scalars(select(PromotionVersionModel).where(
            PromotionVersionModel.organisation_id==self.org
        ).order_by(PromotionVersionModel.cree_le,PromotionVersionModel.version)).all()
        for version in versions:
            state,accepted=lifecycle._version_state(self.org,version,instant)
            if state!='APPLICABLE' or accepted is None:continue
            binding=accepted.donnees
            if str(self.site) not in binding.get('sites_ids',[]):continue
            if not any(target.get('produit_id')==str(line.produit_id) and
                       (target.get('conditionnement_id') is None or target.get('conditionnement_id')==str(line.conditionnement_id))
                       for target in binding.get('lignes',[])):
                continue
            candidates.append((version,accepted,binding))
        if len(candidates)>1:
            raise ConflitStock('Plusieurs promotions sont applicables à cette ligne; la confirmation P4 est bloquée sans cumul.')
        if not candidates:return None
        version,accepted,binding=candidates[0]
        product=self.s.scalar(select(ProduitModel).where(
            ProduitModel.organisation_id==self.org,ProduitModel.id_produit==line.produit_id,
            ProduitModel.actif.is_(True)))
        if product is None:raise ConflitStock('Produit inactif ou absent pendant la confirmation P4.')
        category=self.s.scalar(select(CategorieProduitModel).where(
            CategorieProduitModel.organisation_id==self.org,CategorieProduitModel.id_categorie==product.categorie_id))
        allowed=product.promotion_autorisee if product.promotion_autorisee is not None else bool(category and category.promotion_autorisee)
        if not allowed:raise ConflitStock('Le catalogue P2 interdit désormais cette promotion; actualisez la ligne.')
        rate=Decimal(str(binding['taux']))
        unit_ht=Decimal(str(line.instantane_tarif['montant_ht']))
        tax_rate=Decimal(str(line.instantane_tarif['taux_tva']))
        discount_unit=reduction(unit_ht,rate)
        discount_ht=discount_unit*line.quantite
        net_ht=Decimal(str(line.montants['ht']))-discount_ht
        net_tva=money(net_ht*tax_rate/Decimal('100'))
        amounts={'ht':str(net_ht),'tva':str(net_tva),'ttc':str(net_ht+net_tva)}
        from neosys_pharma.application.promotion_lifecycle_service import NAMESPACE
        if not any(event.type_evenement=='ACTIVEE' for event in lifecycle._events(self.org,version.id)):
            lifecycle._append_event(self.org,version.promotion_id,version.id,'ACTIVEE',None,
                uuid5(NAMESPACE,f'activation:{version.id}'),
                {'effective_utc':binding['debut_utc'],'observe_utc':instant.isoformat()},
                effective=datetime.fromisoformat(binding['debut_utc']))
        return {'promotion_id':str(version.promotion_id),'version_id':str(version.id),
                'version':version.version,'code':version.snapshot['code'],'nom':version.snapshot['nom'],
                'taux':str(rate),'snapshot_hash':version.snapshot_hash,
                'snapshot_promotion':version.snapshot,'validee_le':accepted.enregistre_le.isoformat(),
                'appliquee_le':instant.isoformat(),'zone_reference':binding['zone_reference'],
                'tarif_p2':line.instantane_tarif,'montants':amounts,
                'remise_unitaire_ht':str(discount_unit),'remise_totale_ht':str(discount_ht),
                'evenement_validation_id':str(accepted.id)}

    def _assembly_provenance(self,lot_id):
        operation=self.s.scalar(select(OperationStockModel).where(
            OperationStockModel.organisation_id==self.org,
            OperationStockModel.resultat["operation"].as_string()=="ASSEMBLAGE_P9",
            OperationStockModel.resultat["lot_paquetage_id"].as_string()==str(lot_id),
        ).order_by(OperationStockModel.date.desc()).limit(1))
        return operation.resultat if operation else None

    def _assert_no_promotion_for_manual_discount(self,v,line_id):
        if v.mode!='SANS_TIERS':return
        rows=[line for line in self.lignes(v) if line.actif and (line_id is None or line.id==line_id)]
        instant=datetime.now(timezone.utc)
        if any(self._promotion_for_line(line,instant) is not None for line in rows):
            raise ConflitStock('Une promotion P9 est actuellement applicable à cette portée; la remise manuelle P4 est interdite.')

    def ajouter_ligne(self,v,data):
        self.editable(v);self.revision(v,data['revision'])
        pack,_=self.stock.conditionnement(data['conditionnement_id'])
        if pack.produit_id!=data['produit_id']:raise PermissionError('Produit et conditionnement incompatibles.')
        tarif=self.tarifs.resoudre(self.org,self.site,pack.id_conditionnement,self.stock.jour)
        line=LigneVente(pack.produit_id,pack.id_conditionnement,data['quantite'],tarif)
        if data.get('ligne_id'):
            row=self.stock.obtenir(LigneVenteModel,data['ligne_id'])
            if row.vente_id!=v.id:raise PermissionError('Ligne d’une autre préparation.')
            self.liberer_ligne(row)
        else:row=self.stock.ajouter(LigneVenteModel,vente_id=v.id,produit_id=pack.produit_id,conditionnement_id=pack.id_conditionnement,quantite=data['quantite'],designation='',conditionnement='',instantane_tarif={},montants={})
        ref=self.s.scalar(select(ReferenceProduitModel.valeur).where(ReferenceProduitModel.organisation_id==self.org,ReferenceProduitModel.conditionnement_id==pack.id_conditionnement,ReferenceProduitModel.actif.is_(True)).order_by(ReferenceProduitModel.id_reference))
        row.actif=True;row.produit_id=pack.produit_id;row.conditionnement_id=pack.id_conditionnement;row.quantite=data['quantite']
        row.designation=self.s.get(ProduitModel,pack.produit_id).nom;row.conditionnement=pack.libelle;row.reference=ref
        row.instantane_tarif=jsonable_encoder(tarif,custom_encoder={Decimal:str});row.montants=line.montants();row.remise_appliquee=None
        row.promotion_appliquee=None
        result=self.stock.reserver(dict(conditionnement_id=pack.id_conditionnement,emplacement_id=v.emplacement_id,quantite=row.quantite,origine='VENTE:'+str(v.id)+':'+str(row.id),lot_id=data.get('lot_id'),justification=data.get('justification')))
        product=self.s.get(ProduitModel,pack.produit_id)
        if product.est_paquetage:
            for allocation in result['allocations']:
                balance=self.stock.obtenir(StockEmplacementModel,allocation['stock_id'])
                lot=self.stock.obtenir(LotModel,balance.lot_id)
                if not self._assembly_provenance(lot.id):
                    raise ConflitStock('Un paquetage sans provenance d’assemblage P9 ne peut pas être vendu dans ce parcours.')
        self.stock.ajouter(ReservationVenteModel,ligne_id=row.id,reservation_id=UUID(result['id']))
        self.invalider_remises(v);v.revision+=1
        self.invalider_promotions(v)
        self.evenement(v,'LIGNE_ENREGISTREE',ligne_id=row.id,quantite=row.quantite,instantane=row.instantane_tarif,montants=row.montants)
        self.s.flush();return self.detail(v)

    def supprimer_ligne(self,v,line_id,expected):
        self.editable(v);self.revision(v,expected)
        row=self.stock.obtenir(LigneVenteModel,line_id)
        if row.vente_id!=v.id:raise PermissionError('Ligne d’une autre préparation.')
        self.liberer_ligne(row)
        # Conserver la ligne et ses liens comme historique ; zéro n'est jamais une ligne commerciale.
        row.actif=False
        self.invalider_remises(v);self.invalider_promotions(v);v.revision+=1
        self.evenement(v,'LIGNE_RETIRÉE',ligne_id=row.id)
        return self.detail(v)

    def changer_etat(self,v,target,data):
        self.revision(v,data['revision']);transition(v.etat,target)
        if target=='VALIDEE_PREPARATION':
            if v.mode=='CREDIT':raise ValueError('Le crédit reste indisponible dans ce parcours.')
            if v.mode!='SANS_TIERS':self.stock.access('tiers_payant.consulter',self.site,v.emplacement_id)
            rows=[r for r in self.lignes(v) if r.actif]
            if not rows:raise ValueError('Au moins une ligne commerciale est obligatoire.')
            if any(r.statut in ('DEMANDEE',) for r in self.stock.lignes(self.remise_model,vente_id=v.id)):raise ValueError('Demande de remise en attente : validation interdite.')
            for row in rows:
                links=self.stock.lignes(ReservationVenteModel,ligne_id=row.id)
                active=[self.stock.obtenir(ReservationStockModel,x.reservation_id) for x in links if self.stock.obtenir(ReservationStockModel,x.reservation_id).statut=='ACTIVE']
                if sum(sum(a['quantite'] for a in self.stock.reservation_detail(r)['allocations']) for r in active)!=row.quantite:raise ConflitStock('Réservation absente ou incomplète : reprendre la ligne.')
                # Les tarifs figés doivent encore correspondre à ceux en vigueur à validation.
                if jsonable_encoder(self.tarifs.resoudre(self.org,self.site,row.conditionnement_id,self.stock.jour),custom_encoder={Decimal:str})!=row.instantane_tarif:raise ConflitStock('Tarif modifié : actualiser explicitement la ligne avant validation.')
                for r in active:
                    for a in self.stock.reservation_detail(r)['allocations']:
                        from neosys_pharma.infrastructure.stock_models import StockEmplacementModel,LotModel
                        from neosys_pharma.domain.stock import perime
                        b=self.stock.obtenir(StockEmplacementModel,a['stock_id']);lot=self.stock.obtenir(LotModel,b.lot_id);_,rules=self.stock.conditionnement(lot.conditionnement_id)
                        if rules['gestion_peremption'] and (lot.peremption is None or perime(lot.peremption,self.stock.jour)):raise ConflitStock('Lot réservé périmé : réallouer avant validation.')
            # P5 reimbursement bases have not been approved for promotional effects.
            # Suspend only those covered sale modes; cash sales use the P2 line snapshot.
            if v.mode=='SANS_TIERS':
                instant=datetime.now(timezone.utc)
                selected={row.id:self._promotion_for_line(row,instant) for row in rows}
                if any(value is not None for value in selected.values()):
                    if any(request.statut=='AUTORISEE' for request in self.stock.lignes(self.remise_model,vente_id=v.id)):
                        raise ConflitStock('Promotion applicable : retirez les remises P4 autorisées avant confirmation; les réductions ne se cumulent pas.')
                for row in rows:row.promotion_appliquee=selected[row.id]
            else:
                self.invalider_promotions(v)
        if target=='TRANSMISE':
            caisse=self.s.get(CaisseModel,data.get('caisse_id'))
            if not caisse or not caisse.actif or caisse.emplacement_id!=v.emplacement_id:raise PermissionError('Caisse autorisée du même emplacement requise.')
            v.caisse_id=caisse.id_caisse
            from neosys_pharma.application.caisse_service import CaisseService
            CaisseService(self).appel(v)
        if target=='ANNULEE':
            if not data.get('justification'):raise ValueError('Motif d’annulation obligatoire.')
            for r in self.lignes(v):self.liberer_ligne(r)
            self.invalider_remises(v)
        previous=v.etat;v.etat=target;v.revision+=1
        if target in ('EN_ATTENTE','PREPARATION'):
            # Workflow-only transitions preserve the unchanged financial base.
            for pending in self.stock.lignes(self.remise_model,vente_id=v.id):
                if pending.statut=='DEMANDEE':pending.revision_vente=v.revision
            if target=='PREPARATION':self.invalider_promotions(v)
        self.evenement(v,'TRANSITION',avant=previous,apres=target,justification=data.get('justification'),caisse_id=v.caisse_id,instantane_financier=self.finance(v),promotions=[{'ligne_id':str(line.id),'snapshot':line.promotion_appliquee} for line in self.lignes(v) if line.promotion_appliquee])
        return self.detail(v)

    def verifier_ligne_remise(self,v,line_id):
        line=self.stock.obtenir(LigneVenteModel,line_id)
        if line.vente_id!=v.id or not line.actif:raise PermissionError('Ligne de remise incompatible.')

    def demander_remise(self,v,data):
        self.editable(v);self.revision(v,data['revision']);value=remise_valide(data['type'],data['valeur'])
        line_id=data.get('ligne_id')
        if line_id:self.verifier_ligne_remise(v,line_id)
        self._assert_no_promotion_for_manual_discount(v,line_id)
        r=self.stock.ajouter(self.remise_model,vente_id=v.id,ligne_id=line_id,type=data['type'],valeur=value,revision_vente=v.revision,auteur_id=self.stock.user,justification=data['justification'])
        from neosys_pharma.domain.remises import montant_remise
        if any(x.id!=r.id and x.ligne_id==line_id and x.statut=='DEMANDEE' for x in self.stock.lignes(self.remise_model,vente_id=v.id)):raise ConflitStock('Une demande est déjà en attente pour cette portée.')
        montant_remise(r.type,r.valeur,self.eligible(v,r))
        self.evenement(v,'REMISE_DEMANDEE',demande=serial(r));return serial(r)

    def detail(self,v):
        rows=[r for r in self.lignes(v) if r.actif]
        finance=self.finance(v);totals=finance['totaux']
        client=self.s.get(ClientModel,v.client_id) if v.client_id else None
        rendered=[]
        for row in rows:
            reservations=[self.stock.reservation_detail(self.stock.obtenir(ReservationStockModel,x.reservation_id)) for x in self.stock.lignes(ReservationVenteModel,ligne_id=row.id)]
            product=self.s.get(ProduitModel,row.produit_id)
            provenance=[]
            if product and product.est_paquetage:
                for reservation in reservations:
                    for allocation in reservation['allocations']:
                        balance=self.stock.obtenir(StockEmplacementModel,allocation['stock_id']);lot=self.stock.obtenir(LotModel,balance.lot_id)
                        source=self._assembly_provenance(lot.id)
                        if source:provenance.append({'lot_id':str(lot.id),'numero_lot':lot.numero,'assemblage':source})
            rendered.append({**serial(row),'montants_appliques':finance['lignes'][str(row.id)],'reservations':reservations,'provenance_paquetage':provenance})
        return {**serial(v),'client':({'id':str(client.id),'nom':client.nom,'telephone':client.telephone} if client else None),'lignes':rendered,'totaux':totals,'part_client':totals['ttc'] if v.mode=='SANS_TIERS' else None,'prise_en_charge_disponible':v.mode=='SANS_TIERS','remises':[serial(r) for r in self.stock.lignes(self.remise_model,vente_id=v.id)]}
