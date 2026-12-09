"""Transactional register for P3 movement-to-acquisition-layer provenance.

The service never creates or edits physical stock movements. Callers that later
integrate a physical workflow must invoke it in that workflow's transaction.
"""
from __future__ import annotations

from collections import defaultdict
from uuid import UUID, uuid4

from sqlalchemy import select

from neosys_pharma.domain.acquisition_cost_traceability import diagnostiquer_tracabilite_lot
from neosys_pharma.domain.stock_layer_assignment import (
    ErreurAffectationCouche, proposer_couche_univoque,
    quantite_active_affectation, sens_mouvement, valider_repartition,
    verifier_reprise_idempotente,
)
from neosys_pharma.infrastructure.acquisition_cost_models import (
    AffectationCoucheMouvementModel, CoucheAcquisitionModel,
    CoucheAcquisitionMouvementModel,
)
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.reception_models import DetailLotReceptionModel
from neosys_pharma.infrastructure.retours_fournisseur_models import (
    LigneRetourFournisseurModel, MouvementRetourFournisseurModel,
)
from neosys_pharma.infrastructure.stock_models import LotModel, MouvementStockModel, StockEmplacementModel, MouvementTransfertProvenanceModel


class AffectationCoucheError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class StockLayerAssignmentService:
    """Append-only allocation writes and read-only proposals/diagnostics."""

    def __init__(self, session):
        self.s = session

    def proposer(self, *, mouvement_id: UUID, organisation_id: UUID, site_id: UUID) -> dict:
        movement, balance, lot, pack, product = self._movement_context(
            mouvement_id, organisation_id, site_id, lock=False)
        if self._receipt_entry_already_linked(movement.id, organisation_id):
            return {"mouvement_id": str(movement.id), "diagnostic": {
                "statut": "TRACE", "motif": "Entrée P7 déjà reliée à sa couche d'acquisition.",
                "lecture_seule": True}, "proposition": {
                "statut": "DEJA_RATTACHE", "couche_id": None,
                "motif": "Aucune seconde affectation n'est proposée pour cette entrée.",
                "lecture_seule": True}, "lecture_seule": True}
        diagnostic, candidates = self._diagnostic_for_movement(
            movement, balance, lot, pack, product, exclude_current=True)
        proposal = proposer_couche_univoque(mouvement=diagnostic["mouvement"], couches=candidates)
        return {"mouvement_id": str(movement.id), "diagnostic": diagnostic["tracabilite"],
                "proposition": proposal.as_dict(), "lecture_seule": True}

    def consulter(self, *, mouvement_id: UUID, organisation_id: UUID, site_id: UUID) -> dict:
        movement, balance, lot, pack, product = self._movement_context(
            mouvement_id, organisation_id, site_id, lock=False)
        rows = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
            AffectationCoucheMouvementModel.organisation_id == organisation_id,
            AffectationCoucheMouvementModel.site_id == site_id,
            AffectationCoucheMouvementModel.mouvement_id == movement.id,
        ).order_by(AffectationCoucheMouvementModel.position, AffectationCoucheMouvementModel.cree_le,
                   AffectationCoucheMouvementModel.id_affectation)))
        active_by_layer = defaultdict(int)
        methods_by_layer = defaultdict(set)
        for row in rows:
            sign = 1 if row.type_evenement == "AFFECTATION" else -1
            active_by_layer[row.couche_id] += sign * int(row.quantite)
            if sign > 0:
                methods_by_layer[row.couche_id].add(row.methode_provenance)
        active = [
            {"couche_id": str(layer_id), "quantite": quantity,
             "methode_provenance": (next(iter(methods_by_layer[layer_id]))
                                    if len(methods_by_layer[layer_id]) == 1 else "MIXTE")}
            for layer_id, quantity in sorted(active_by_layer.items(), key=lambda item: str(item[0]))
            if quantity > 0
        ]
        quantity = abs(int(movement.delta_physique))
        attributed = sum(row["quantite"] for row in active)
        status = "TRACE" if attributed == quantity else "PARTIEL" if attributed else "INDETERMINE"
        return {"mouvement_id": str(movement.id), "site_id": str(site_id),
                "lot_id": str(lot.id), "produit_id": str(product.id_produit),
                "unite_stock": self._unit_for_lot(organisation_id, lot.id),
                "affectations": [self._row_payload(row) for row in rows],
                "affectations_actives": active,
                "quantite_mouvement": quantity,
                "quantite_attribuee": attributed,
                "quantite_non_attribuable": max(0, quantity - attributed),
                "statut_tracabilite": status,
                "lecture_seule": True}

    def affecter(self, *, mouvement_id: UUID, organisation_id: UUID, site_id: UUID,
                 acteur_id: UUID, reference_operation: str, cle_idempotence: str,
                 affectations: list[dict], authorize, provenance_transfert_demontree: bool = False):
        """Append a split allocation; transaction commit/rollback belongs to caller."""
        authorize("stock.cout.couche.affecter", site_id)
        if not isinstance(reference_operation, str) or not reference_operation.strip() or len(reference_operation.strip()) > 200:
            raise AffectationCoucheError("OPERATION_INVALIDE", "Référence d'opération requise (200 caractères maximum).")
        if not isinstance(cle_idempotence, str) or not cle_idempotence.strip() or len(cle_idempotence.strip()) > 120:
            raise AffectationCoucheError("IDEMPOTENCE_INVALIDE", "Clé d'idempotence requise (120 caractères maximum).")
        reference_operation = reference_operation.strip()
        cle_idempotence = cle_idempotence.strip()
        try:
            movement, balance, lot, pack, product = self._movement_context(
                mouvement_id, organisation_id, site_id, lock=True)
            is_transfer_in = (movement.type == "TRANSFERT_ENTREE"
                              or str(movement.origine).startswith("Transfert "))
            if is_transfer_in:
                evidence = list(self.s.scalars(select(MouvementTransfertProvenanceModel).where(
                    MouvementTransfertProvenanceModel.organisation_id == organisation_id,
                    MouvementTransfertProvenanceModel.type_evenement == "DESTINATION",
                    MouvementTransfertProvenanceModel.mouvement_destination_id == movement.id,
                    MouvementTransfertProvenanceModel.couche_id.is_not(None),
                    MouvementTransfertProvenanceModel.statut_provenance == "TRACE",
                ).with_for_update()))
                requested = sorted((str(row.get("couche_id")), row.get("quantite")) for row in affectations)
                expected = sorted((str(row.couche_id), int(row.quantite)) for row in evidence)
                if not provenance_transfert_demontree or not evidence or requested != expected:
                    raise ErreurAffectationCouche("La répartition ne correspond pas à la provenance source enregistrée.")
                normalized = [{"couche_id": str(row.couche_id), "quantite": int(row.quantite),
                               "methode_provenance": "EXPLICITE"} for row in evidence]
                if sum(row["quantite"] for row in normalized) > abs(int(movement.delta_physique)):
                    raise ErreurAffectationCouche("Les couches source dépassent la quantité reçue.")
                move_payload = {"unite_stock": evidence[0].unite_stock}
            else:
                diagnostic, candidates = self._diagnostic_for_movement(
                    movement, balance, lot, pack, product, exclude_current=True, lock_layers=True)
                move_payload = diagnostic["mouvement"]
                normalized = valider_repartition(
                    mouvement=move_payload, couches=candidates, affectations=affectations)
            if self._receipt_entry_already_linked(movement.id, organisation_id):
                raise ErreurAffectationCouche(
                    "Une entrée P7 est déjà reliée à sa couche d'acquisition par le registre de réception.")
            existing = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
                AffectationCoucheMouvementModel.organisation_id == organisation_id,
                AffectationCoucheMouvementModel.cle_idempotence == cle_idempotence,
            ).order_by(AffectationCoucheMouvementModel.position)))
            existing_assignments = [self._row_payload(row) for row in existing
                                    if row.type_evenement == "AFFECTATION"
                                    and row.mouvement_id == movement.id]
            if existing:
                if not existing_assignments or not verifier_reprise_idempotente(existing_assignments, normalized):
                    raise ErreurAffectationCouche("Clé d'idempotence déjà utilisée pour une autre opération.")
                return {"affectations": existing_assignments, "reprise_idempotente": True}
            if any(row.get("methode_provenance") == "UNIVOQUE" for row in normalized):
                proposal = proposer_couche_univoque(mouvement=move_payload, couches=candidates)
                if (proposal.statut != "UNIVOQUE" or len(normalized) != 1
                        or normalized[0]["couche_id"] != proposal.couche_id):
                    raise ErreurAffectationCouche("L'affectation univoque ne correspond pas à la proposition démontrée.")
            rows = []
            for position, allocation in enumerate(normalized):
                row = AffectationCoucheMouvementModel(
                    organisation_id=organisation_id, site_id=site_id,
                    mouvement_id=movement.id, stock_id=balance.id, lot_id=lot.id,
                    produit_id=product.id_produit, couche_id=UUID(allocation["couche_id"]),
                    quantite=allocation["quantite"], unite_stock=move_payload["unite_stock"],
                    sens=sens_mouvement(int(movement.delta_physique)), nature_mouvement=movement.type,
                    methode_provenance=allocation["methode_provenance"], type_evenement="AFFECTATION",
                    reference_operation=reference_operation, cle_idempotence=cle_idempotence,
                    position=position, acteur_id=acteur_id,
                )
                self.s.add(row)
                rows.append(row)
            self.s.flush()
            return {"affectations": [self._row_payload(row) for row in rows],
                    "reprise_idempotente": False}
        except ErreurAffectationCouche as exc:
            raise AffectationCoucheError("AFFECTATION_COUCHE_INVALIDE", str(exc)) from exc

    def contrepasser(self, *, affectation_id: UUID, organisation_id: UUID, site_id: UUID,
                     acteur_id: UUID, quantite: int, motif: str,
                     reference_operation: str, cle_idempotence: str, authorize):
        """Append a reasoned, partial or full reversal; never edits original evidence."""
        authorize("stock.cout.couche.affecter", site_id)
        if not isinstance(reference_operation, str) or not reference_operation.strip() or len(reference_operation.strip()) > 200:
            raise AffectationCoucheError("REFERENCE_OPERATION_INVALIDE", "Référence d'opération requise (200 caractères maximum).")
        if not isinstance(cle_idempotence, str) or not cle_idempotence.strip() or len(cle_idempotence.strip()) > 120:
            raise AffectationCoucheError("IDEMPOTENCE_INVALIDE", "Clé d'idempotence requise (120 caractères maximum).")
        reference_operation = reference_operation.strip()
        cle_idempotence = cle_idempotence.strip()
        motif = motif.strip() if isinstance(motif, str) else motif
        try:
            original = self.s.scalar(select(AffectationCoucheMouvementModel).where(
                AffectationCoucheMouvementModel.id_affectation == affectation_id,
                AffectationCoucheMouvementModel.organisation_id == organisation_id,
                AffectationCoucheMouvementModel.site_id == site_id,
                AffectationCoucheMouvementModel.type_evenement == "AFFECTATION",
            ).with_for_update())
            if original is None:
                raise AffectationCoucheError("AFFECTATION_INTROUVABLE", "Affectation d'origine introuvable dans ce périmètre.")
            move = self.s.scalar(select(MouvementStockModel).where(
                MouvementStockModel.id == original.mouvement_id,
                MouvementStockModel.organisation_id == organisation_id,
            ).with_for_update())
            self.s.scalar(select(StockEmplacementModel).where(
                StockEmplacementModel.id == original.stock_id,
                StockEmplacementModel.organisation_id == organisation_id,
            ).with_for_update())
            layer = self.s.scalar(select(CoucheAcquisitionModel).where(
                CoucheAcquisitionModel.id_couche == original.couche_id,
                CoucheAcquisitionModel.organisation_id == organisation_id,
            ).with_for_update())
            if move is None or layer is None or move.id != original.mouvement_id:
                raise AffectationCoucheError("Affectation d'origine incohérente.")
            prior = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
                AffectationCoucheMouvementModel.organisation_id == organisation_id,
                AffectationCoucheMouvementModel.affectation_origine_id == original.id_affectation,
                AffectationCoucheMouvementModel.type_evenement == "CONTREPASSATION",
            )))
            existing = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
                AffectationCoucheMouvementModel.organisation_id == organisation_id,
                AffectationCoucheMouvementModel.cle_idempotence == cle_idempotence,
            ).order_by(AffectationCoucheMouvementModel.position)))
            if existing:
                same = (len(existing) == 1 and existing[0].affectation_origine_id == original.id_affectation
                        and int(existing[0].quantite) == quantite and existing[0].motif == motif)
                if same:
                    return self._row_payload(existing[0]) | {"reprise_idempotente": True}
                raise AffectationCoucheError("Clé d'idempotence déjà utilisée avec une autre correction.")
            active = quantite_active_affectation(
                affectations=[self._row_payload(original)] + [self._row_payload(row) for row in prior],
                affectation_origine_id=str(original.id_affectation))
            if isinstance(quantite, bool) or not isinstance(quantite, int) or quantite <= 0 or quantite > active:
                raise AffectationCoucheError("Quantité de contre-passation supérieure à l'affectation active.")
            if not isinstance(motif, str) or not motif or len(motif) > 2000:
                raise AffectationCoucheError("Motif de contre-passation obligatoire.")
            row = AffectationCoucheMouvementModel(
                organisation_id=organisation_id, site_id=site_id,
                mouvement_id=original.mouvement_id, stock_id=original.stock_id,
                lot_id=original.lot_id, produit_id=original.produit_id, couche_id=original.couche_id,
                quantite=quantite, unite_stock=original.unite_stock, sens=original.sens,
                nature_mouvement=original.nature_mouvement,
                methode_provenance=original.methode_provenance,
                type_evenement="CONTREPASSATION", affectation_origine_id=original.id_affectation,
                reference_operation=reference_operation, motif=motif,
                cle_idempotence=cle_idempotence, position=0, acteur_id=acteur_id,
            )
            self.s.add(row)
            self.s.flush()
            return self._row_payload(row) | {"reprise_idempotente": False}
        except ErreurAffectationCouche as exc:
            raise AffectationCoucheError("CONTREPASSATION_INVALIDE", str(exc)) from exc

    def _movement_context(self, movement_id, organisation_id, site_id, *, lock):
        query = select(MouvementStockModel, StockEmplacementModel, LotModel,
                       ConditionnementModel, ProduitModel).join(
            StockEmplacementModel,
            (StockEmplacementModel.id == MouvementStockModel.stock_id)
            & (StockEmplacementModel.organisation_id == MouvementStockModel.organisation_id),
        ).join(LotModel,
            (LotModel.id == StockEmplacementModel.lot_id)
            & (LotModel.organisation_id == StockEmplacementModel.organisation_id),
        ).join(ConditionnementModel,
            (ConditionnementModel.id_conditionnement == LotModel.conditionnement_id)
            & (ConditionnementModel.organisation_id == LotModel.organisation_id),
        ).join(ProduitModel,
            (ProduitModel.id_produit == ConditionnementModel.produit_id)
            & (ProduitModel.organisation_id == ConditionnementModel.organisation_id),
        ).where(MouvementStockModel.id == movement_id,
                MouvementStockModel.organisation_id == organisation_id,
                StockEmplacementModel.site_id == site_id)
        if lock:
            query = query.with_for_update(of=(MouvementStockModel, StockEmplacementModel))
        row = self.s.execute(query).first()
        if row is None:
            raise LookupError("Mouvement P3 introuvable dans ce site et cette organisation.")
        return row

    def _unit_for_lot(self, organisation_id, lot_id):
        links = list(self.s.scalars(select(CoucheAcquisitionMouvementModel).where(
            CoucheAcquisitionMouvementModel.organisation_id == organisation_id,
            CoucheAcquisitionMouvementModel.lot_id == lot_id,
        )))
        layer_ids = {row.couche_id for row in links}
        units = set(self.s.scalars(select(CoucheAcquisitionModel.unite_stock).where(
            CoucheAcquisitionModel.organisation_id == organisation_id,
            CoucheAcquisitionModel.id_couche.in_(layer_ids),
        ))) if layer_ids else set()
        return next(iter(units)) if len(units) == 1 else None

    def _diagnostic_for_movement(self, movement, balance, lot, pack, product,
                                 *, exclude_current, lock_layers=False):
        org, site = movement.organisation_id, balance.site_id
        link_query = select(CoucheAcquisitionMouvementModel).where(
            CoucheAcquisitionMouvementModel.organisation_id == org,
            CoucheAcquisitionMouvementModel.lot_id == lot.id,
        )
        if exclude_current:
            link_query = link_query.join(MouvementStockModel,
                (MouvementStockModel.id == CoucheAcquisitionMouvementModel.mouvement_id)
                & (MouvementStockModel.organisation_id == CoucheAcquisitionMouvementModel.organisation_id),
            ).where(MouvementStockModel.sequence < movement.sequence)
        links = list(self.s.scalars(link_query))
        layer_ids = sorted({row.couche_id for row in links}, key=str)
        layer_query = select(CoucheAcquisitionModel).where(
            CoucheAcquisitionModel.organisation_id == org,
            CoucheAcquisitionModel.id_couche.in_(layer_ids),
            CoucheAcquisitionModel.produit_id == product.id_produit,
            CoucheAcquisitionModel.conditionnement_id == pack.id_conditionnement,
        ).order_by(CoucheAcquisitionModel.id_couche)
        if lock_layers:
            layer_query = layer_query.with_for_update()
        layer_rows = list(self.s.scalars(layer_query)) if layer_ids else []
        links_by_layer = defaultdict(list)
        link_by_move = {}
        layer_by_detail = {}
        for link in links:
            links_by_layer[link.couche_id].append(link)
            link_by_move[link.mouvement_id] = link
            layer_by_detail[link.detail_reception_id] = link.couche_id
        move_query = select(MouvementStockModel).where(
            MouvementStockModel.organisation_id == org,
            MouvementStockModel.stock_id == balance.id,
            MouvementStockModel.delta_physique != 0,
        )
        if exclude_current:
            move_query = move_query.where(MouvementStockModel.sequence < movement.sequence)
        all_moves = list(self.s.scalars(move_query.order_by(MouvementStockModel.sequence)))
        assignments = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
            AffectationCoucheMouvementModel.organisation_id == org,
            AffectationCoucheMouvementModel.stock_id == balance.id,
        )))
        active_by_move_layer = defaultdict(int)
        for row in assignments:
            amount = int(row.quantite) if row.type_evenement == "AFFECTATION" else -int(row.quantite)
            active_by_move_layer[(row.mouvement_id, row.couche_id)] += amount
        vendor_returns = {}
        move_ids = [row.id for row in all_moves]
        if move_ids:
            return_rows = self.s.execute(select(
                MouvementRetourFournisseurModel, LigneRetourFournisseurModel,
            ).join(LigneRetourFournisseurModel,
                (LigneRetourFournisseurModel.id_ligne_retour == MouvementRetourFournisseurModel.ligne_retour_id)
                & (LigneRetourFournisseurModel.organisation_id == MouvementRetourFournisseurModel.organisation_id),
            ).where(MouvementRetourFournisseurModel.organisation_id == org,
                    MouvementRetourFournisseurModel.site_id == site,
                    MouvementRetourFournisseurModel.mouvement_id.in_(move_ids))).all()
            for return_link, return_line in return_rows:
                if return_line.detail_reception_id in layer_by_detail:
                    vendor_returns[return_link.mouvement_id] = layer_by_detail[return_line.detail_reception_id]
        explicit_receipt_move_ids = {row.mouvement_id for row in links}
        events = []
        used_ids = set()
        for move in all_moves:
            if exclude_current and move.id == movement.id:
                continue
            if move.id in explicit_receipt_move_ids:
                link = link_by_move[move.id]
                events.append({"mouvement_id": str(move.id), "type": move.type,
                               "delta_physique": int(move.delta_physique),
                               "couche_id": str(link.couche_id), "entree_acquisition": True})
                used_ids.add(move.id)
                continue
            if move.id in vendor_returns:
                events.append({"mouvement_id": str(move.id), "type": move.type,
                               "delta_physique": int(move.delta_physique),
                               "couche_id": str(vendor_returns[move.id])})
                used_ids.add(move.id)
                continue
            allocations = [(layer_id, qty) for (move_id, layer_id), qty in active_by_move_layer.items()
                           if move_id == move.id and qty > 0]
            assigned = sum(qty for _, qty in allocations)
            for layer_id, qty in allocations:
                virtual_id = f"{move.id}:{layer_id}"
                events.append({"mouvement_id": virtual_id, "type": move.type,
                               "delta_physique": (1 if move.delta_physique > 0 else -1) * qty,
                               "couche_id": str(layer_id)})
                used_ids.add(move.id)
            remaining = abs(int(move.delta_physique)) - assigned
            if remaining > 0:
                virtual_id = f"{move.id}:NON_ATTRIBUE"
                events.append({"mouvement_id": virtual_id, "type": move.type,
                               "delta_physique": (1 if move.delta_physique > 0 else -1) * remaining,
                               "couche_id": None})
        unit_values = {row.unite_stock for row in layer_rows}
        unit = next(iter(unit_values)) if len(unit_values) == 1 else None
        initial = defaultdict(int)
        if layer_rows:
            link_movements = {row.id: row.stock_id for row in self.s.scalars(select(MouvementStockModel).where(
                MouvementStockModel.organisation_id == org,
                MouvementStockModel.id.in_([link.mouvement_id for link in links]),
            ))}
            for link in links:
                if link_movements.get(link.mouvement_id) == balance.id:
                    initial[link.couche_id] += int(link.quantite_stock)
        layers = [{"couche_id": str(row.id_couche), "organisation_id": str(org),
                   "site_id": str(row.site_id), "lot_ids": [str(link.lot_id) for link in links_by_layer[row.id_couche]],
                   "produit_id": str(row.produit_id), "unite_stock": row.unite_stock,
                   "quantite_initiale": initial[row.id_couche]}
                  for row in layer_rows if unit is not None]
        # Do not infer links for any earlier physical movement. A unique layer
        # can justify the current sale only when prior stock history is already
        # demonstrable from persisted receipt links or prior ledger assignments.
        unlinked_history = any(event.get("couche_id") is None for event in events)
        pre_move_physical = int(movement.physique_apres) - int(movement.delta_physique)
        trace = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": row["couche_id"], "quantite_initiale": row["quantite_initiale"]}
                     for row in layers],
            mouvements=events, stock_physique_courant=max(0, pre_move_physical),
            autoriser_couche_unique=not unlinked_history,
        )
        traced = {row["couche_id"]: row for row in trace.get("couches", [])}
        for row in layers:
            diagnostic_layer = traced.get(row["couche_id"], {})
            row["quantite_disponible_demontree"] = (
                diagnostic_layer.get("quantite_disponible_attribuable")
                if diagnostic_layer.get("statut") == "TRACE" else None)
            row["statut_tracabilite"] = diagnostic_layer.get("statut", "INDETERMINE")
        move_payload = {"mouvement_id": str(movement.id), "organisation_id": str(org),
                        "site_id": str(site), "stock_id": str(balance.id), "lot_id": str(lot.id),
                        "produit_id": str(product.id_produit), "unite_stock": unit,
                        "nature_mouvement": movement.type,
                        "delta_physique": int(movement.delta_physique)}
        return {"mouvement": move_payload, "tracabilite": trace}, layers

    def _receipt_entry_already_linked(self, movement_id, organisation_id):
        return self.s.scalar(select(CoucheAcquisitionMouvementModel.id_liaison).where(
            CoucheAcquisitionMouvementModel.organisation_id == organisation_id,
            CoucheAcquisitionMouvementModel.mouvement_id == movement_id,
        )) is not None

    @staticmethod
    def _row_payload(row):
        return {"id_affectation": str(row.id_affectation),
                "organisation_id": str(row.organisation_id), "site_id": str(row.site_id),
                "mouvement_id": str(row.mouvement_id), "stock_id": str(row.stock_id),
                "lot_id": str(row.lot_id), "produit_id": str(row.produit_id),
                "couche_id": str(row.couche_id), "quantite": int(row.quantite),
                "unite_stock": row.unite_stock, "sens": row.sens,
                "nature_mouvement": row.nature_mouvement,
                "methode_provenance": row.methode_provenance,
                "type_evenement": row.type_evenement,
                "affectation_origine_id": (str(row.affectation_origine_id)
                                             if row.affectation_origine_id else None),
                "reference_operation": row.reference_operation, "motif": row.motif,
                "cle_idempotence": row.cle_idempotence, "position": int(row.position),
                "acteur_id": str(row.acteur_id), "cree_le": row.cree_le.isoformat() if row.cree_le else None}
