"""Services réutilisables par P4 ; aucune vente, commande ou réception fournisseur ici."""
import hashlib,json
from datetime import date
from uuid import UUID,uuid4
from sqlalchemy import select,func
from fastapi.encoders import jsonable_encoder
from neosys_pharma.domain.stock import quantite, verifier_stock, perime, ordre_fefo, ecart_inventaire, ConflitStock
from neosys_pharma.domain.catalogue import texte
from neosys_pharma.infrastructure.stock_models import *
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel,ProduitModel,CategorieProduitModel,ReferenceProduitModel
from neosys_pharma.infrastructure.organisation_models import EmplacementModel,SiteModel
from neosys_pharma.infrastructure.securite_models import UtilisateurModel
from neosys_pharma.infrastructure.stock_repository import StockRepository


def ident(value): return UUID(str(value))

def serial(row):
    return jsonable_encoder({c.name:getattr(row,c.name) for c in row.__table__.columns if c.name!='cle'})

class StockService:
    def __init__(self,session,org,user,access,jour=None):
        self.s=session;self.repo=StockRepository(session);self.org=org;self.user=user;self.access=access;self.jour=jour or date.today()

    def obtenir(self,cls,key): return self.repo.obtenir(cls,ident(key),self.org)
    def ajouter(self,cls,**values): return self.repo.ajouter(cls(organisation_id=self.org,**values))
    def lignes(self,cls,**filters): return self.repo.lignes(cls,self.org,**filters)

    def operation(self,key,kind,body,action):
        fingerprint=hashlib.sha256(json.dumps(jsonable_encoder({'action':kind,'body':body}),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        try:
            self.repo.verrouiller(self.org)
            previous=self.s.scalar(select(OperationStockModel).where(OperationStockModel.organisation_id==self.org,OperationStockModel.cle==key))
            if previous:
                if previous.auteur_id!=self.user or previous.empreinte!=fingerprint: raise ConflitStock('Clé d’idempotence déjà utilisée pour une autre opération.')
                # Action-level scope must also be checked by the API before replay.
                self.s.rollback();return previous.resultat
            self.op=key
            result=jsonable_encoder(action())
            self.ajouter(OperationStockModel,cle=key,empreinte=fingerprint,resultat=result,auteur_id=self.user)
            self.s.commit();return result
        except Exception:
            self.s.rollback();raise

    def emplacement(self,key,permission):
        row=self.s.get(EmplacementModel,ident(key))
        site=self.s.get(SiteModel,row.site_id) if row else None
        if not row or not site or site.organisation_id!=self.org or not row.actif or not site.actif: raise PermissionError('Emplacement non autorisé ou inactif.')
        if permission:self.access(permission,site.id_site,row.id_emplacement)
        return row

    def conditionnement(self,key,operation=True):
        row=self.s.get(ConditionnementModel,ident(key))
        if not row or row.organisation_id!=self.org:raise PermissionError('Conditionnement d’une autre organisation ou absent.')
        product=self.s.get(ProduitModel,row.produit_id);category=self.s.get(CategorieProduitModel,product.categorie_id)
        if operation and (not row.actif or not product.actif):raise ValueError('Produit ou conditionnement inactif.')
        return row,{k:getattr(product,k) if getattr(product,k) is not None else getattr(category,k) for k in ('gestion_lot','gestion_peremption','fefo')}

    def creer_lot(self,data):
        pack,rules=self.conditionnement(data['conditionnement_id']);numero=data.get('numero') or None;expiry=data.get('peremption')
        if rules['gestion_lot'] and not numero:raise ValueError('Numéro de lot obligatoire selon le catalogue.')
        if rules['gestion_peremption'] and not expiry:raise ValueError('Date de péremption obligatoire selon le catalogue.')
        if not numero and expiry:raise ValueError('Un lot daté nécessite un numéro explicite.')
        return serial(self.ajouter(LotModel,conditionnement_id=pack.id_conditionnement,numero=numero,cle='LOT:'+numero if numero else 'SANS_LOT',peremption=expiry,auteur_id=self.user))

    def lot_reception(self, data):
        """Return the matching tenant/pack lot or create it for a P7 receipt.

        Kept in P3 so P7 never queries or writes the stock lot table directly.
        A repeated lot number with different expiry is a business conflict.
        """
        pack_id = ident(data['conditionnement_id'])
        numero = data.get('numero') or None
        expiry = data.get('peremption')
        key = 'LOT:' + numero if numero else 'SANS_LOT'
        existing = self.s.scalar(select(LotModel).where(
            LotModel.organisation_id == self.org,
            LotModel.conditionnement_id == pack_id,
            LotModel.cle == key,
        ).with_for_update())
        if existing is not None:
            if existing.peremption != expiry:
                raise ValueError('Le numéro de lot existe avec une autre date de péremption.')
            return serial(existing)
        return self.creer_lot({**data, 'conditionnement_id': str(pack_id)})

    def balance(self,lot,location):
        row=self.s.scalar(select(StockEmplacementModel).filter_by(organisation_id=self.org,lot_id=lot.id,emplacement_id=location.id_emplacement))
        return row or self.ajouter(StockEmplacementModel,lot_id=lot.id,site_id=location.site_id,emplacement_id=location.id_emplacement,physique=0,reserve=0)

    def mouvement(self,balance,physical,reserved,kind,origin,reason=None,mode_approvisionnement=None):
        verifier_stock(balance.physique+physical,balance.reserve+reserved)
        balance.physique+=physical;balance.reserve+=reserved
        if mode_approvisionnement not in (None, "LOCAL", "IMPORTATION"):
            raise ValueError("Le mode d’approvisionnement du mouvement doit être LOCAL ou IMPORTATION.")
        if mode_approvisionnement is not None and not str(origin).startswith("P7:"):
            raise PermissionError("Le mode d’approvisionnement ne peut être propagé que depuis une réception fournisseur P7.")
        move=self.ajouter(MouvementStockModel,stock_id=balance.id,sequence=self.repo.sequence(self.org)+1,type=kind,delta_physique=physical,delta_reserve=reserved,physique_apres=balance.physique,reserve_apres=balance.reserve,origine=origin,operation_id=self.op,auteur_id=self.user,justification=reason,mode_approvisionnement=mode_approvisionnement)
        if kind == 'VENTE' and physical < 0:
            self._tracer_sortie_vente(move, balance)
        return move

    def _transfer_source_event(self, demand, transfer, movement, line):
        """Persist evidence for the existing physical transfer-out movement."""
        from neosys_pharma.application.stock_layer_assignment_service import (
            AffectationCoucheError, StockLayerAssignmentService,
        )
        from neosys_pharma.infrastructure.acquisition_cost_models import AffectationCoucheMouvementModel, CoucheAcquisitionModel

        assignments = StockLayerAssignmentService(self.s)
        proposal = assignments.proposer(mouvement_id=movement.id, organisation_id=self.org,
                                        site_id=demand.source_site_id)['proposition']
        if proposal.get('statut') == 'UNIVOQUE' and proposal.get('couche_id'):
            try:
                assignments.affecter(
                    mouvement_id=movement.id, organisation_id=self.org, site_id=demand.source_site_id,
                    acteur_id=self.user, reference_operation=f"P3-TRANSFERT:{transfer.id}:{line.id}:SOURCE",
                    cle_idempotence=f"P3-TRANSFERT-SOURCE:{movement.id}",
                    affectations=[{'couche_id': proposal['couche_id'],
                                   'quantite': abs(int(movement.delta_physique)),
                                   'methode_provenance': 'UNIVOQUE'}],
                    authorize=lambda _permission, site: self.access('stock.transferer', site, demand.source_id),
                )
            except AffectationCoucheError:
                pass
        layer_rows = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
            AffectationCoucheMouvementModel.organisation_id == self.org,
            AffectationCoucheMouvementModel.mouvement_id == movement.id,
            AffectationCoucheMouvementModel.type_evenement == 'AFFECTATION',
        )))
        reversed_by_id = {}
        for row in self.s.scalars(select(AffectationCoucheMouvementModel).where(
                AffectationCoucheMouvementModel.organisation_id == self.org,
                AffectationCoucheMouvementModel.mouvement_id == movement.id,
                AffectationCoucheMouvementModel.type_evenement == 'CONTREPASSATION')):
            reversed_by_id[row.affectation_origine_id] = reversed_by_id.get(row.affectation_origine_id, 0) + int(row.quantite)
        totals = {}
        for row in layer_rows:
            active = int(row.quantite) - reversed_by_id.get(row.id_affectation, 0)
            if active > 0:
                totals[row.couche_id] = totals.get(row.couche_id, 0) + active
        moved = abs(int(movement.delta_physique))
        traced = sum(totals.values())
        status = 'TRACE' if traced == moved else 'PARTIEL' if traced else 'INDETERMINE'
        balance = self.s.get(StockEmplacementModel, movement.stock_id)
        lot = self.obtenir(LotModel, balance.lot_id)
        pack = self.s.get(ConditionnementModel, lot.conditionnement_id)
        product = self.s.get(ProduitModel, pack.produit_id)
        unit = next(iter(self.s.scalars(select(CoucheAcquisitionModel.unite_stock).where(
            CoucheAcquisitionModel.organisation_id == self.org,
            CoucheAcquisitionModel.id_couche.in_(list(totals) or [uuid4()]),
        ))), None) if totals else None
        self.ajouter(MouvementTransfertProvenanceModel,
            transfert_id=transfer.id, ligne_transfert_id=line.id, type_evenement='SOURCE',
            mouvement_source_id=movement.id, mouvement_destination_id=None, source_event_id=None,
            site_source_id=demand.source_site_id, site_destination_id=demand.destination_site_id,
            lot_id=lot.id, produit_id=product.id_produit, quantite=moved, unite_stock=unit,
            couche_id=None, statut_provenance=status,
            cle_idempotence=f"P3-TRANSFERT-SOURCE-EVENT:{movement.id}", acteur_id=self.user)

    def _transfer_destination_events(self, demand, transfer, line, movement, permission):
        """Link a destination movement only to its exact transfer source evidence."""
        from neosys_pharma.domain.transfer_layer_provenance import plan_destination_provenance
        from neosys_pharma.infrastructure.acquisition_cost_models import AffectationCoucheMouvementModel

        quantity = abs(int(movement.delta_physique))
        candidates = list(self.s.scalars(select(MouvementTransfertProvenanceModel).where(
            MouvementTransfertProvenanceModel.organisation_id == self.org,
            MouvementTransfertProvenanceModel.transfert_id == transfer.id,
            MouvementTransfertProvenanceModel.ligne_transfert_id == line.id,
            MouvementTransfertProvenanceModel.type_evenement == 'SOURCE',
        ).order_by(MouvementTransfertProvenanceModel.cree_le, MouvementTransfertProvenanceModel.id)))
        eligible = []
        for source in candidates:
            prior = list(self.s.scalars(select(MouvementTransfertProvenanceModel).where(
                MouvementTransfertProvenanceModel.organisation_id == self.org,
                MouvementTransfertProvenanceModel.type_evenement == 'DESTINATION',
                MouvementTransfertProvenanceModel.source_event_id == source.id,
            )))
            received = sum(int(row.quantite) for row in prior)
            if received + quantity <= int(source.quantite):
                eligible.append((source, prior, received))
        source = eligible[0][0] if len(eligible) == 1 else None
        prior = eligible[0][1] if len(eligible) == 1 else []
        received = eligible[0][2] if len(eligible) == 1 else 0
        active = []
        previous_layers = []
        if source is not None:
            rows = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
                AffectationCoucheMouvementModel.organisation_id == self.org,
                AffectationCoucheMouvementModel.mouvement_id == source.mouvement_source_id,
            )))
            by_id = {row.id_affectation: row for row in rows if row.type_evenement == 'AFFECTATION'}
            reversed_by_id = {}
            for row in rows:
                if row.type_evenement == 'CONTREPASSATION':
                    reversed_by_id[row.affectation_origine_id] = reversed_by_id.get(row.affectation_origine_id, 0) + int(row.quantite)
            layer_totals = {}
            for row_id, row in by_id.items():
                q = int(row.quantite) - reversed_by_id.get(row_id, 0)
                if q > 0:
                    layer_totals[row.couche_id] = layer_totals.get(row.couche_id, 0) + q
            active = [{'couche_id': str(key), 'quantite': q} for key, q in layer_totals.items()]
            previous_layers = [{'couche_id': str(row.couche_id), 'quantite': int(row.quantite)}
                               for row in prior if row.couche_id is not None]
        plan = (plan_destination_provenance(
            source_quantity=int(source.quantite), source_layers=active,
            previously_received=received,
            previously_traced=sum(int(row.quantite) for row in prior if row.couche_id is not None),
            received_quantity=quantity, previous_layer_receipts=previous_layers,
        ) if source is not None else {
            'allocations': [], 'quantite_non_attribuable': quantity,
            'statut_provenance': 'INDETERMINE' if source is None else 'PARTIEL'})
        balance = self.s.get(StockEmplacementModel, movement.stock_id)
        records = []
        for ix, allocation in enumerate(plan['allocations']):
            records.append({'couche_id': ident(allocation['couche_id']), 'quantite': allocation['quantite'], 'status': 'TRACE', 'key': f"{movement.id}:L:{allocation['couche_id']}"})
        if plan['quantite_non_attribuable']:
            records.append({'couche_id': None, 'quantite': plan['quantite_non_attribuable'],
                            'status': plan['statut_provenance'], 'key': f"{movement.id}:U"})
        if not records:
            records = [{'couche_id': None, 'quantite': quantity,
                        'status': plan['statut_provenance'], 'key': f"{movement.id}:U"}]
        for record in records:
            self.ajouter(MouvementTransfertProvenanceModel,
                transfert_id=transfer.id, ligne_transfert_id=line.id, type_evenement='DESTINATION',
                source_event_id=source.id if source else None,
                mouvement_source_id=source.mouvement_source_id if source else None,
                mouvement_destination_id=movement.id,
                site_source_id=demand.source_site_id, site_destination_id=demand.destination_site_id,
                lot_id=line.lot_id,
                produit_id=self.s.get(ProduitModel, self.s.get(ConditionnementModel,
                    self.obtenir(LotModel,line.lot_id).conditionnement_id).produit_id).id_produit,
                quantite=record['quantite'], unite_stock=source.unite_stock if source else None,
                couche_id=record['couche_id'], statut_provenance=record['status'],
                cle_idempotence=f"P3-TRANSFERT-DEST:{record['key']}", acteur_id=self.user)
        traced_records=[row for row in records if row['couche_id'] is not None]
        if traced_records:
            from neosys_pharma.application.stock_layer_assignment_service import StockLayerAssignmentService
            self.s.flush()
            StockLayerAssignmentService(self.s).affecter(
                mouvement_id=movement.id, organisation_id=self.org,
                site_id=demand.destination_site_id, acteur_id=self.user,
                reference_operation=f"P3-TRANSFERT:{transfer.id}:{line.id}:DEST:{movement.id}",
                cle_idempotence=f"P3-TRANSFERT-DEST-ASSIGN:{movement.id}",
                affectations=[{'couche_id': str(row['couche_id']), 'quantite': row['quantite'],
                               'methode_provenance': 'EXPLICITE'} for row in traced_records],
                provenance_transfert_demontree=True,
                authorize=lambda _permission, site: self.access(permission, site, demand.destination_id),
            )
        return plan

    def _tracer_sortie_vente(self, move, balance):
        """Attribute only a demonstrably unique sale-layer source.

        Ambiguity is diagnostic and does not cancel a physically valid sale.
        Database integrity failures during an attempted insert are deliberately
        not caught, so the surrounding sale transaction rolls back atomically.
        """
        from neosys_pharma.application.stock_layer_assignment_service import (
            AffectationCoucheError, StockLayerAssignmentService,
        )

        assignments = StockLayerAssignmentService(self.s)
        proposal = assignments.proposer(
            mouvement_id=move.id, organisation_id=self.org, site_id=balance.site_id,
        )['proposition']
        if proposal.get('statut') != 'UNIVOQUE' or not proposal.get('couche_id'):
            return
        try:
            assignments.affecter(
                mouvement_id=move.id,
                organisation_id=self.org,
                site_id=balance.site_id,
                acteur_id=self.user,
                reference_operation=f"P4-VENTE:{move.operation_id}:{move.id}",
                cle_idempotence=f"P4-VENTE:{move.id}",
                affectations=[{
                    'couche_id': proposal['couche_id'],
                    'quantite': abs(int(move.delta_physique)),
                    'methode_provenance': 'UNIVOQUE',
                }],
                # The caller is already authorized to consume this reservation;
                # this internal trace does not grant arbitrary allocation rights.
                authorize=lambda _permission, site: self.access(
                    'caisse.encaisser', site, balance.emplacement_id),
            )
        except AffectationCoucheError:
            # An attribution that cannot be proven remains absent in the
            # append-only ledger and will appear as PARTIEL/INDETERMINE.
            return

    def entree(self,data,permission='stock.gerer'):
        loc=self.emplacement(data['emplacement_id'],permission);lot=self.obtenir(LotModel,data['lot_id']);self.conditionnement(lot.conditionnement_id)
        kind=data.get('type','ENTREE');q=quantite(data['quantite'],signee=kind in ('AJUSTEMENT','CORRECTION'))
        if q<0:
            # Les corrections négatives sont sélectionnées explicitement ; elles ne contournent pas FEFO.
            result=self.sortie({**data,'conditionnement_id':lot.conditionnement_id,'quantite':-q,'lot_id':lot.id},kind)
            return result
        return serial(self.mouvement(self.balance(lot,loc),q,0,kind,data['origine'],data.get('justification'),data.get('mode_approvisionnement')))

    def disponibles(self,pack,loc):
        rows=self.s.execute(select(StockEmplacementModel,LotModel).join(LotModel,StockEmplacementModel.lot_id==LotModel.id).where(StockEmplacementModel.organisation_id==self.org,StockEmplacementModel.emplacement_id==loc.id_emplacement,LotModel.conditionnement_id==pack)).all()
        return sorted(rows,key=lambda x:ordre_fefo(x[1]))

    def reserver(self,data,permission='stock.reserver',reservation=None):
        loc=self.emplacement(data['emplacement_id'],permission);pack,rules=self.conditionnement(data['conditionnement_id']);q=quantite(data['quantite'])
        candidates=[(b,l) for b,l in self.disponibles(pack.id_conditionnement,loc) if b.physique>b.reserve and (not rules['gestion_peremption'] or (l.peremption is not None and not perime(l.peremption,self.jour)))]
        def allocate(rows):
            remaining=q;result=[]
            for b,l in rows:
                take=min(remaining,b.physique-b.reserve)
                if take>0:result.append((b,l,take));remaining-=take
                if not remaining:break
            if remaining:raise ConflitStock(f'Stock vendable insuffisant ou périmé : manque {remaining} unité(s).')
            return result
        proposed=allocate(candidates);chosen=proposed
        if data.get('lot_id'):
            chosen=allocate([(b,l) for b,l in candidates if l.id==ident(data['lot_id'])])
        bypass=rules['fefo'] and [(l.id,n) for b,l,n in chosen]!=[(l.id,n) for b,l,n in proposed]
        if bypass:
            self.access('stock.fefo.deroger',loc.site_id,loc.id_emplacement)
            if not data.get('justification'):raise ValueError('Dérogation FEFO : justification obligatoire.')
        reservation=reservation or self.ajouter(ReservationStockModel,origine=data['origine'],auteur_id=self.user)
        for balance,lot,n in chosen:
            self.ajouter(AllocationReservationModel,reservation_id=reservation.id,stock_id=balance.id,quantite=n)
            self.mouvement(balance,0,n,'RESERVATION',data['origine'],data.get('justification'))
        if bypass:self.ajouter(DerogationFEFOModel,reservation_id=reservation.id,auteur_id=self.user,justification=data['justification'],proposition=[{'lot_id':str(l.id),'quantite':n} for b,l,n in proposed],choix=[{'lot_id':str(l.id),'quantite':n} for b,l,n in chosen])
        return self.reservation_detail(reservation)

    def reservation_detail(self,row):
        allocations=[]
        for x in self.lignes(AllocationReservationModel,reservation_id=row.id):
            b=self.obtenir(StockEmplacementModel,x.stock_id);l=self.obtenir(LotModel,b.lot_id)
            allocations.append({**serial(x),'lot':l.numero,'emplacement_id':str(b.emplacement_id)})
        return {**serial(row),'allocations':allocations}

    def reservation_scope(self,key,permission):
        row=self.obtenir(ReservationStockModel,key)
        for line in self.lignes(AllocationReservationModel,reservation_id=row.id):self.emplacement(self.obtenir(StockEmplacementModel,line.stock_id).emplacement_id,permission)
        return row

    def terminer_reservation(self,key,consume=False,kind='CONSOMMATION',permission='stock.reserver',interne=False,retourner_mouvements=False):
        row=self.reservation_scope(key,permission)
        if not interne and self.s.scalar(select(TransfertStockModel.id).where(TransfertStockModel.reservation_id==row.id)):raise ConflitStock('Réservation pilotée par un transfert ; utiliser son workflow.')
        if not interne:
            from sqlalchemy import inspect
            if inspect(self.s.connection()).has_table('vente_reservations'):
                from neosys_pharma.infrastructure.vente_models import ReservationVenteModel
                if self.s.scalar(select(ReservationVenteModel.id).where(ReservationVenteModel.reservation_id==row.id,ReservationVenteModel.organisation_id==self.org)):
                    raise ConflitStock('Réservation pilotée par une vente ; utiliser son workflow.')
        if row.statut!='ACTIVE':raise ConflitStock('Réservation déjà terminée.')
        physical_moves=[]
        for line in self.lignes(AllocationReservationModel,reservation_id=row.id):
            b=self.obtenir(StockEmplacementModel,line.stock_id);lot=self.obtenir(LotModel,b.lot_id);pack,rules=self.conditionnement(lot.conditionnement_id)
            if consume and rules['gestion_peremption'] and (lot.peremption is None or perime(lot.peremption,self.jour)):raise ConflitStock('Lot réservé devenu périmé : libérer et réallouer.')
            movement=self.mouvement(b,-line.quantite if consume else 0,-line.quantite,kind if consume else 'LIBERATION',row.origine)
            if consume and movement.delta_physique:
                physical_moves.append(movement)
                if kind == 'VENTE':
                    self._lier_mouvement_vente(row, line, b, movement)
        row.statut='CONSOMMEE' if consume else 'LIBEREE';self.s.flush()
        detail=self.reservation_detail(row)
        if consume and retourner_mouvements:
            detail['mouvements_physiques']=[serial(m) for m in physical_moves]
        return detail

    def _lier_mouvement_vente(self, reservation, allocation, balance, movement):
        """Persist the sale-line identity for this already-created P3 movement.

        The link is written in the same transaction as the physical sale. Old
        movements are deliberately not reconstructed from their text origin.
        """
        from neosys_pharma.infrastructure.vente_models import ReservationVenteModel
        from neosys_pharma.infrastructure.stock_models import MouvementVenteLigneModel, LotModel

        links = self.lignes(ReservationVenteModel, reservation_id=reservation.id)
        if not links:
            return
        if len(links) != 1 or movement.type != 'VENTE' or movement.delta_physique >= 0:
            raise ConflitStock('Le mouvement de vente ne peut pas être relié de façon univoque à sa ligne.')
        lot = self.obtenir(LotModel, balance.lot_id)
        values = dict(organisation_id=self.org, ligne_vente_id=links[0].ligne_id,
                      reservation_id=reservation.id, mouvement_id=movement.id,
                      stock_id=balance.id, site_id=balance.site_id, lot_id=lot.id,
                      quantite=abs(int(movement.delta_physique)),
                      cle_idempotence=f'P3-VENTE-LIGNE:{movement.id}', acteur_id=self.user)
        existing = self.s.scalar(select(MouvementVenteLigneModel).where(
            MouvementVenteLigneModel.organisation_id == self.org,
            MouvementVenteLigneModel.mouvement_id == movement.id))
        if existing:
            if any(getattr(existing, key) != value for key, value in values.items()
                   if key not in {'organisation_id'}):
                raise ConflitStock('Le lien historique mouvement/ligne de vente est incohérent.')
            return
        self.ajouter(MouvementVenteLigneModel, **{k: v for k, v in values.items() if k != 'organisation_id'})
        self.s.flush()

    def sortie(self,data,kind='SORTIE'):
        loc=self.emplacement(data['emplacement_id'],'stock.gerer')
        reserved=self.reserver(data,'stock.gerer')
        return self.terminer_reservation(reserved['id'],True,kind,'stock.gerer',True)

    def creer_demande(self,data):
        source=self.emplacement(data['source_id'],'stock.transferer');dest=self.emplacement(data['destination_id'],None)
        if source.id_emplacement==dest.id_emplacement:raise ValueError('Deux emplacements distincts requis.')
        if source.site_id==dest.site_id:self.emplacement(dest.id_emplacement,'stock.transferer')
        for line in data['lignes']:self.conditionnement(line['conditionnement_id']);quantite(line['quantite'])
        return serial(self.ajouter(DemandeTransfertModel,source_id=source.id_emplacement,destination_id=dest.id_emplacement,source_site_id=source.site_id,destination_site_id=dest.site_id,lignes=jsonable_encoder(data['lignes']),justification=data['justification'],auteur_id=self.user))

    def demande_scope(self,key,permission,destination=False):
        d=self.obtenir(DemandeTransfertModel,key);self.emplacement(d.destination_id if destination else d.source_id,permission);return d

    def valider_demande(self,key,permission="stock.transfert.valider"):
        d=self.demande_scope(key,permission)
        if d.statut!='DEMANDEE':raise ConflitStock('Demande déjà traitée.')
        combined=self.ajouter(ReservationStockModel,origine='Transfert '+str(d.id),auteur_id=self.user)
        # Allocation directe dans la réservation commune : la trace FEFO reste immuable.
        for line in d.lignes:
            self.reserver({**line,'emplacement_id':d.source_id,'origine':combined.origine,'justification':d.justification},permission,combined)
        t=self.ajouter(TransfertStockModel,demande_id=d.id,reservation_id=combined.id,valide_par=self.user)
        totals={}
        for a in self.lignes(AllocationReservationModel,reservation_id=combined.id):
            lot=self.obtenir(StockEmplacementModel,a.stock_id).lot_id;totals[lot]=totals.get(lot,0)+a.quantite
        for lot,q in totals.items():self.ajouter(LigneTransfertStockModel,transfert_id=t.id,lot_id=lot,quantite=q,recue=0)
        d.statut='VALIDEE';self.s.flush();return self.transfert_detail(d)

    def expedier(self,key,kind="EXPEDITION"):
        d=self.demande_scope(key,'stock.transferer')
        if d.statut!='VALIDEE':raise ConflitStock('Valider la demande avant expédition.')
        t=self.s.scalar(select(TransfertStockModel).where(TransfertStockModel.demande_id==d.id))
        result=self.terminer_reservation(t.reservation_id,True,kind,'stock.transferer',True,True)
        lines_by_lot={line.lot_id:line for line in self.lignes(LigneTransfertStockModel,transfert_id=t.id)}
        for payload in result.get('mouvements_physiques',[]):
            movement=self.obtenir(MouvementStockModel,payload['id'])
            balance=self.obtenir(StockEmplacementModel,movement.stock_id)
            transfer_line=lines_by_lot.get(balance.lot_id)
            if transfer_line is None:
                raise ConflitStock('Ligne de transfert introuvable pour le mouvement physique expédié.')
            self._transfer_source_event(d,t,movement,transfer_line)
        t.expedie_par=self.user;t.expedie_le=now();d.statut='EXPEDIEE';self.s.flush();return self.transfert_detail(d)

    def recevoir(self,key,data,permission="stock.transfert.recevoir",kind="RECEPTION"):
        d=self.demande_scope(key,permission,True)
        if d.statut not in ('EXPEDIEE','RECEPTION_PARTIELLE'):raise ConflitStock('Aucune expédition disponible à recevoir.')
        dest=self.emplacement(d.destination_id,permission);t=self.s.scalar(select(TransfertStockModel).where(TransfertStockModel.demande_id==d.id))
        ids=set()
        for entry in data['lignes']:
            lid=ident(entry['ligne_id'])
            if lid in ids:raise ValueError('Ligne de réception dupliquée.')
            ids.add(lid);line=self.obtenir(LigneTransfertStockModel,lid)
            if line.transfert_id!=t.id:raise PermissionError('Ligne d’un autre transfert.')
            q=quantite(entry['quantite'])
            if line.recue+q>line.quantite:raise ConflitStock('Réception supérieure à la quantité expédiée.')
            lot=self.obtenir(LotModel,line.lot_id);movement=self.mouvement(self.balance(lot,dest),q,0,kind,'Transfert '+str(d.id),data.get('justification'))
            self._transfer_destination_events(d,t,line,movement,permission)
            line.recue+=q
        ecarts=[{'ligne_id':str(l.id),'manquant':l.quantite-l.recue} for l in self.lignes(LigneTransfertStockModel,transfert_id=t.id) if l.quantite!=l.recue]
        if data.get('cloturer') and ecarts and not data.get('justification'):raise ValueError('Clôture avec écart : justification obligatoire.')
        self.ajouter(ReceptionTransfertModel,transfert_id=t.id,lignes=jsonable_encoder(data['lignes']),ecarts=ecarts,justification=data.get('justification'),auteur_id=self.user)
        d.statut='ECART_CLOTURE' if ecarts and data.get('cloturer') else 'RECEPTION_PARTIELLE' if ecarts else 'RECUE';self.s.flush();return self.transfert_detail(d)

    def transfert_interne(self,data):
        source=self.emplacement(data['source_id'],'stock.transferer');dest=self.emplacement(data['destination_id'],'stock.transferer')
        if source.site_id!=dest.site_id:raise ValueError('Transfert interne : même site requis.')
        d=self.creer_demande(data);self.valider_demande(d['id'],'stock.transferer');self.expedier(d['id'],'TRANSFERT_SORTIE')
        t=self.transfert_detail(self.obtenir(DemandeTransfertModel,d['id']))
        return self.recevoir(d['id'],{'lignes':[{'ligne_id':l['id'],'quantite':l['quantite']} for l in t['lignes']],'cloturer':True,'justification':data['justification']},'stock.transferer','TRANSFERT_ENTREE')

    def transfert_detail(self,d):
        t=self.s.scalar(select(TransfertStockModel).where(TransfertStockModel.demande_id==d.id))
        lines=[]
        for x in self.lignes(LigneTransfertStockModel,transfert_id=t.id) if t else []:
            l=self.obtenir(LotModel,x.lot_id);p=self.s.get(ConditionnementModel,l.conditionnement_id);prod=self.s.get(ProduitModel,p.produit_id)
            lines.append({**serial(x),'lot':l.numero,'produit':prod.nom+' · '+p.libelle})
        if not t:
            for x in d.lignes:
                p,_=self.conditionnement(x['conditionnement_id'],False);prod=self.s.get(ProduitModel,p.produit_id);lines.append({**x,'produit':prod.nom+' · '+p.libelle})
        provenance=list(self.s.scalars(select(MouvementTransfertProvenanceModel).where(
            MouvementTransfertProvenanceModel.organisation_id==self.org,
            MouvementTransfertProvenanceModel.transfert_id==t.id,
        ).order_by(MouvementTransfertProvenanceModel.cree_le,MouvementTransfertProvenanceModel.id))) if t else []
        for line in lines:
            received=int(line.get('recue') or 0)
            events=[row for row in provenance if row.type_evenement=='DESTINATION'
                    and str(row.ligne_transfert_id)==str(line.get('id'))]
            traced=sum(int(row.quantite) for row in events if row.couche_id is not None)
            line['quantite_provenance_tracee']=traced
            line['quantite_non_attribuable']=max(0,received-traced)
            line['statut_provenance']=('NON_RECU' if received==0 else 'TRACE' if traced==received
                                       else 'PARTIEL' if traced else 'INDETERMINE')
        return {**serial(d),'transfert':serial(t) if t else None,'lignes':lines,
                'receptions':[serial(x) for x in self.lignes(ReceptionTransfertModel,transfert_id=t.id)] if t else [],
                'provenance_mouvements':[serial(x) for x in provenance]}

    def creer_inventaire(self,data,site):
        if data['type']=='COMPLET':
            # Complet pour les emplacements explicitement retenus ; aucune zone implicite d'un autre périmètre.
            if any(z.get('conditionnement_ids') for z in data['zones']):raise ValueError('Un inventaire complet ne filtre pas les conditionnements.')
        inventory=self.ajouter(InventaireModel,site_id=site,nom=texte(data['nom'],200),type=data['type'],snapshot_sequence=self.repo.sequence(self.org),auteur_id=self.user)
        stocks=set()
        for z in data['zones']:
            loc=self.emplacement(z['emplacement_id'],'stock.inventaire.gerer')
            if loc.site_id!=site:raise PermissionError('Zone d’un autre site.')
            zone=self.ajouter(ZoneInventaireModel,inventaire_id=inventory.id,emplacement_id=loc.id_emplacement,site_id=site,nom=texte(z['nom'],200))
            query=select(StockEmplacementModel).join(LotModel,LotModel.id==StockEmplacementModel.lot_id).where(StockEmplacementModel.emplacement_id==loc.id_emplacement,StockEmplacementModel.organisation_id==self.org)
            if z.get('conditionnement_ids'):
                for pid in z['conditionnement_ids']:self.conditionnement(pid)
                query=query.where(LotModel.conditionnement_id.in_([ident(x) for x in z['conditionnement_ids']]))
            rows=list(self.s.scalars(query))
            if not rows:raise ValueError('Zone sans stock enregistré : enregistrer les lots/emplacements avant la photographie.')
            for b in rows:
                if b.id in stocks:raise ValueError('Un stock ne peut appartenir à deux zones de cet inventaire.')
                overlap=self.s.scalar(select(LigneInventaireModel.id).join(ZoneInventaireModel,ZoneInventaireModel.id==LigneInventaireModel.zone_id).join(InventaireModel,InventaireModel.id==ZoneInventaireModel.inventaire_id).where(LigneInventaireModel.stock_id==b.id,InventaireModel.statut=='OUVERT',InventaireModel.id!=inventory.id))
                if overlap:raise ConflitStock('Stock déjà photographié dans un inventaire ouvert : valider ou annuler celui-ci avant une nouvelle photographie.')
                stocks.add(b.id);self.ajouter(LigneInventaireModel,zone_id=zone.id,stock_id=b.id,theorique=b.physique)
        return self.inventaire_detail(inventory,manage=True)

    def inventaire_scope(self,key,permission):
        row=self.obtenir(InventaireModel,key)
        for z in self.lignes(ZoneInventaireModel,inventaire_id=row.id):self.emplacement(z.emplacement_id,permission)
        return row

    def participant(self,zone_id,user_id):
        z=self.obtenir(ZoneInventaireModel,zone_id);inv=self.obtenir(InventaireModel,z.inventaire_id)
        self.emplacement(z.emplacement_id,'stock.inventaire.gerer')
        if inv.statut!='OUVERT':raise ConflitStock('Inventaire clôturé.')
        user=self.s.get(UtilisateurModel,ident(user_id))
        if not user or user.organisation_id!=self.org or not user.actif:raise PermissionError('Participant incompatible.')
        return serial(self.ajouter(ParticipantZoneInventaireModel,zone_id=z.id,utilisateur_id=user.id_utilisateur))

    def compter(self,key,data):
        line=self.obtenir(LigneInventaireModel,key);zone=self.obtenir(ZoneInventaireModel,line.zone_id);inv=self.obtenir(InventaireModel,zone.inventaire_id)
        self.emplacement(zone.emplacement_id,'stock.inventaire.compter')
        if not any(p.utilisateur_id==self.user for p in self.lignes(ParticipantZoneInventaireModel,zone_id=zone.id)):raise PermissionError('Affectation explicite à cette zone requise.')
        if inv.statut!='OUVERT':raise ConflitStock('Inventaire déjà validé.')
        q=data['quantite']
        if isinstance(q,bool) or not isinstance(q,int) or not 0<=q<=1_000_000_000:raise ValueError('Comptage entier positif ou nul requis.')
        if line.compte is not None and not data.get('justification'):raise ValueError('Recomptage : justification obligatoire.')
        if data.get('motif_id'):self.obtenir(MotifEcartInventaireModel,data['motif_id'])
        seq=self.repo.sequence(self.org)
        self.ajouter(ComptageInventaireModel,ligne_id=line.id,quantite=q,sequence=seq,auteur_id=self.user,justification=data.get('justification'))
        line.compte=q;line.comptage_sequence=seq;line.motif_id=data.get('motif_id');line.justification=data.get('justification');self.s.flush()
        return {'id':str(line.id),'compte':q,'nombre_comptages':len(self.lignes(ComptageInventaireModel,ligne_id=line.id))}

    def ecart(self,line,inv):
        moves=self.s.scalar(select(func.coalesce(func.sum(MouvementStockModel.delta_physique),0)).where(MouvementStockModel.stock_id==line.stock_id,MouvementStockModel.sequence>inv.snapshot_sequence,MouvementStockModel.sequence<=line.comptage_sequence))
        return ecart_inventaire(line.theorique,moves,line.compte)

    def valider_inventaire(self,key):
        inv=self.inventaire_scope(key,'stock.inventaire.valider')
        if inv.statut!='OUVERT':raise ConflitStock('Inventaire déjà validé.')
        for z in self.lignes(ZoneInventaireModel,inventaire_id=inv.id):
            for line in self.lignes(LigneInventaireModel,zone_id=z.id):
                if line.compte is None:raise ValueError('Toutes les lignes nécessitent un comptage.')
                line.ecart=self.ecart(line,inv)
                if line.ecart:
                    if not line.motif_id or not line.justification:raise ValueError('Chaque écart exige un motif et une justification de comptage.')
                    self.mouvement(self.obtenir(StockEmplacementModel,line.stock_id),line.ecart,0,'AJUSTEMENT_INVENTAIRE','Inventaire '+str(inv.id),line.justification)
        inv.statut='VALIDE';inv.valide_par=self.user;inv.valide_le=now();self.s.flush();return self.inventaire_detail(inv,True)

    def inventaire_detail(self,inv,reveal=False,manage=False,selected_zone=None,line_page=1,line_size=25):
        result={**serial(inv),'zones':[]}
        if inv.statut=='ANNULE':
            audit=self.s.scalar(select(OperationStockModel).where(OperationStockModel.organisation_id==self.org,OperationStockModel.resultat['id'].as_string()==str(inv.id),OperationStockModel.resultat['statut'].as_string()=='ANNULE').order_by(OperationStockModel.date.desc()))
            if audit:result['annulation']=audit.resultat.get('annulation')
        first=True
        if not reveal:result.pop('snapshot_sequence',None)
        for zone in self.lignes(ZoneInventaireModel,inventaire_id=inv.id):
            participants=self.lignes(ParticipantZoneInventaireModel,zone_id=zone.id)
            assigned=any(x.utilisateur_id==self.user for x in participants)
            effective=None
            for permission,eligible in [('stock.inventaire.valider',reveal),('stock.inventaire.gerer',manage),('stock.inventaire.compter',assigned)]:
                if not eligible:continue
                try:self.emplacement(zone.emplacement_id,permission);effective=permission;break
                except PermissionError:pass
            if effective is None:continue
            zone_reveal=effective=='stock.inventaire.valider'
            rows=[]
            active=(zone.id==selected_zone) if selected_zone else first
            first=False
            total=self.s.scalar(select(func.count()).select_from(LigneInventaireModel).where(LigneInventaireModel.zone_id==zone.id))
            query=select(LigneInventaireModel).where(LigneInventaireModel.zone_id==zone.id).order_by(LigneInventaireModel.id).offset((line_page-1)*line_size).limit(line_size)
            for line in list(self.s.scalars(query)) if active else []:
                b=self.obtenir(StockEmplacementModel,line.stock_id);lot=self.obtenir(LotModel,b.lot_id);pack=self.s.get(ConditionnementModel,lot.conditionnement_id);prod=self.s.get(ProduitModel,pack.produit_id)
                row={**serial(line),'produit':prod.nom,'conditionnement':pack.libelle,'lot':lot.numero,'peremption':str(lot.peremption) if lot.peremption else None,'comptages':[serial(x) for x in self.lignes(ComptageInventaireModel,ligne_id=line.id)]}
                if zone_reveal:row['ecart_calcule']=self.ecart(line,inv) if line.compte is not None else None
                else:
                    for field in ('theorique','ecart','stock_id','comptage_sequence'):row.pop(field,None)
                    for c in row['comptages']:c.pop('sequence',None)
                rows.append(row)
            result['zones'].append({**serial(zone),'participants':[serial(x) for x in participants],'lignes':rows,'total':total,'page':line_page if active else 1,'active':active})
        if not any('theorique' in line for zone in result['zones'] for line in zone['lignes']):result.pop('snapshot_sequence',None)
        return result
