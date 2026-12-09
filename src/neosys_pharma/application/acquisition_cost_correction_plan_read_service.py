"""Read-only adapter joining persisted P3 history with P8 projections."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from datetime import datetime, timezone
from uuid import UUID
from sqlalchemy import or_, select

from neosys_pharma.domain.acquisition_cost_correction_plan_adapter import planifier_depuis_snapshots
from neosys_pharma.domain.acquisition_cost_provenance_partition import (
    partitionner_dispositions, stabiliser_snapshot,
)
from neosys_pharma.domain.acquisition_cost_traceability import diagnostiquer_tracabilite_lot
from neosys_pharma.infrastructure.acquisition_cost_models import (
    AffectationCoucheMouvementModel, CorrectionCoucheAcquisitionModel,
    CoucheAcquisitionModel, CoucheAcquisitionMouvementModel,
)
from neosys_pharma.infrastructure.stock_models import (
    MouvementStockModel, MouvementTransfertProvenanceModel,
    RetourClientCoucheProvenanceModel, StockEmplacementModel,
)
from neosys_pharma.infrastructure.retours_fournisseur_models import (
    AffectationRegularisationRetourModel, JustificatifRetourFournisseurModel,
    LigneRetourFournisseurModel, MouvementRetourFournisseurModel,
    RegularisationRetourFournisseurModel, RetourFournisseurModel,
)


class AcquisitionCostCorrectionPlanReadService:
    """Attach plans to an existing read projection; this service never writes."""

    def __init__(self, session):
        self.s = session

    def enrichir(self, *, projection, organisation_id, site_id, dossier_id, actor_id=None):
        grouped = defaultdict(list)
        for item in projection.get("items", []):
            layer_id = item.get("couche_cout_p3_id")
            if layer_id:
                grouped[str(layer_id)].append(item)

        plans = {}
        for layer_key, items in grouped.items():
            layer = self.s.scalar(select(CoucheAcquisitionModel).where(
                CoucheAcquisitionModel.id_couche == UUID(layer_key),
                CoucheAcquisitionModel.organisation_id == organisation_id,
                CoucheAcquisitionModel.site_id == site_id,
            ))
            if layer is None:
                continue
            corrections = list(self.s.scalars(select(CorrectionCoucheAcquisitionModel).where(
                CorrectionCoucheAcquisitionModel.organisation_id == organisation_id,
                CorrectionCoucheAcquisitionModel.couche_id == layer.id_couche,
            ).order_by(CorrectionCoucheAcquisitionModel.revision)))
            dispositions = self._dispositions(layer, items, organisation_id, site_id, actor_id)
            plan = planifier_depuis_snapshots(
                couche=layer, corrections=corrections, projection_items=items,
                dispositions=dispositions, organisation_id=organisation_id, dossier_id=dossier_id,
            )
            plans[layer_key] = plan

        for item in projection.get("items", []):
            layer_key = item.get("couche_cout_p3_id")
            diagnostic = item.setdefault("diagnostic_couche_p3", {})
            diagnostic["plan_correction_p3"] = plans.get(str(layer_key)) if layer_key else None
        projection["plans_correction_p3"] = [plans[key] for key in sorted(plans)]
        projection["plan_correction_application_effectuee"] = False
        return projection

    def _dispositions(self, layer, items, organisation_id, site_id, actor_id=None):
        """Reconcile persisted assignment/transfer/return evidence in this snapshot."""
        initial = int(layer.quantite_stock)
        by_lot = {}
        for item in items:
            by_lot.setdefault(str(item.get("lot_id")), item)
        all_buckets = []
        trace_initial = 0
        for lot_key, item in sorted(by_lot.items()):
            site_snapshot = self._trace_multisite(
                layer, UUID(lot_key), organisation_id, site_id, actor_id)
            if not site_snapshot["visibility_complete"]:
                return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                    stock=[], ventes=[], quarantaines=[], retours_fournisseur=[],
                    visibility_complete=False)
            if site_snapshot["coherence_reason"]:
                return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                    stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False,
                    block_reason=site_snapshot["coherence_reason"])
            trace = site_snapshot["trace"] or {}
            site_ids = site_snapshot["site_ids"]
            layer_trace = next((row for row in trace.get("couches", [])
                                if str(row.get("couche_id")) == str(layer.id_couche)), None)
            if not layer_trace or layer_trace.get("statut") != "TRACE":
                reason = "CHAINE_INTERSITE_NON_RECONCILIEE" if len(site_ids) > 1 else None
                return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                    stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False,
                    block_reason=reason)
            lot_initial = layer_trace.get("quantite_initiale")
            if type(lot_initial) is not int or lot_initial < 0:
                return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                    stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)

            movement_rows = layer_trace.get("mouvements_attribues", [])
            movement_ids = [UUID(str(row["mouvement_id"])) for row in movement_rows
                            if row.get("mouvement_id")]
            receipt_link = self.s.scalar(select(CoucheAcquisitionMouvementModel).where(
                CoucheAcquisitionMouvementModel.organisation_id == organisation_id,
                CoucheAcquisitionMouvementModel.couche_id == layer.id_couche,
                CoucheAcquisitionMouvementModel.lot_id == UUID(lot_key)))
            if receipt_link is None or int(receipt_link.quantite_stock) != lot_initial:
                return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                    stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)

            # Independently check trace claims against the append-only assignment ledger.
            assignments = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
                AffectationCoucheMouvementModel.organisation_id == organisation_id,
                AffectationCoucheMouvementModel.site_id.in_(site_ids),
                AffectationCoucheMouvementModel.couche_id == layer.id_couche,
                AffectationCoucheMouvementModel.mouvement_id.in_(movement_ids or [UUID(int=0)]),
            ).order_by(AffectationCoucheMouvementModel.cree_le,
                       AffectationCoucheMouvementModel.position,
                       AffectationCoucheMouvementModel.id_affectation)))
            assigned_ids = {row.id_affectation for row in assignments
                            if row.type_evenement == "AFFECTATION"}
            reversed_amount = defaultdict(int)
            for row in assignments:
                if row.type_evenement == "CONTREPASSATION":
                    if row.affectation_origine_id not in assigned_ids:
                        return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                            stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
                    reversed_amount[row.affectation_origine_id] += int(row.quantite)
            active_by_move = defaultdict(int)
            for row in assignments:
                if row.type_evenement != "AFFECTATION":
                    continue
                amount = int(row.quantite) - reversed_amount[row.id_affectation]
                if amount < 0:
                    return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                        stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
                if amount:
                    active_by_move[str(row.mouvement_id)] += amount

            transfer_events = list(self.s.scalars(select(MouvementTransfertProvenanceModel).where(
                MouvementTransfertProvenanceModel.organisation_id == organisation_id,
                (MouvementTransfertProvenanceModel.mouvement_source_id.in_(movement_ids or [UUID(int=0)]))
                | (MouvementTransfertProvenanceModel.mouvement_destination_id.in_(movement_ids or [UUID(int=0)])),
            )))
            if any(row.site_source_id not in site_ids or row.site_destination_id not in site_ids
                   for row in transfer_events):
                return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                    stock=[], ventes=[], quarantaines=[], retours_fournisseur=[],
                    visibility_complete=False)

            transfer_by_source = defaultdict(list)
            for row in transfer_events:
                if row.type_evenement == "DESTINATION" and row.source_event_id:
                    transfer_by_source[row.source_event_id].append(row)
            source_events = [row for row in transfer_events if row.type_evenement == "SOURCE"]
            movement_by_id = {str(row.get("mouvement_id")): row for row in movement_rows}
            pending = []
            for source in source_events:
                destination_rows = transfer_by_source.get(source.id, [])
                source_movement = movement_by_id.get(str(source.mouvement_source_id))
                if (source_movement is None
                        or int(source_movement.get("delta_physique") or 0) >= 0
                        or abs(int(source_movement.get("delta_physique") or 0)) != int(source.quantite)
                        or "TRANSFERT" not in str(source_movement.get("type") or "").upper()):
                    return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                        stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False,
                        block_reason="MOUVEMENT_SOURCE_TRANSFERT_NON_RECONCILIE")
                if any(row.statut_provenance != "TRACE" or row.couche_id is None
                       for row in destination_rows):
                    return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                        stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False,
                        block_reason=("CHAINE_INTERSITE_NON_RECONCILIEE"
                            if any(row.site_source_id != row.site_destination_id for row in destination_rows)
                            else "RECEPTION_TRANSFERT_SANS_PROVENANCE_COMPLETE"))
                received = sum(int(row.quantite) for row in destination_rows
                               if row.statut_provenance == "TRACE" and row.couche_id == layer.id_couche)
                source_layer_qty = active_by_move.get(str(source.mouvement_source_id), 0)
                if received > source_layer_qty:
                    return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                        stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
                if source_layer_qty > received:
                    pending.append({"bucket_ref": f"transfert:{source.id}:en-cours",
                        "quantite": source_layer_qty - received, "quantite_attribuable": source_layer_qty - received,
                        "statut_tracabilite": "TRACE", "mouvement_id": str(source.mouvement_source_id),
                        "couche_id": str(layer.id_couche), "preuve_transfert_id": str(source.id)})

            released_rows = list(self.s.scalars(select(RetourClientCoucheProvenanceModel).where(
                RetourClientCoucheProvenanceModel.organisation_id == organisation_id,
                RetourClientCoucheProvenanceModel.site_id.in_(site_ids),
                RetourClientCoucheProvenanceModel.couche_id == layer.id_couche,
                RetourClientCoucheProvenanceModel.mouvement_id.in_(movement_ids or [UUID(int=0)]),
            )))
            released_by_sale = defaultdict(int)
            for row in released_rows:
                if row.statut != "TRACE" or not row.source_mouvement_id:
                    return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                        stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
                released_by_sale[str(row.source_mouvement_id)] += int(row.quantite)

            supplier_rows = self._supplier_return_evidence(
                layer, organisation_id, site_ids, movement_ids)
            if supplier_rows is None:
                return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                    stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
            supplier_by_move = defaultdict(int)
            for row in supplier_rows:
                supplier_by_move[row["mouvement_id"]] += row["quantite"]

            # A quarantine is a distinct physical disposition; map it only when all
            # sales behind the returned line resolve to one exact layer.
            quarantine_rows = self._customer_quarantines(
                layer, UUID(lot_key), organisation_id, site_ids, movement_ids)
            if quarantine_rows is None:
                return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                    stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
            quarantined_by_sale = defaultdict(int)
            for row in quarantine_rows:
                quarantined_by_sale[row["mouvement_source_id"]] += row["quantite"]

            sale_buckets = []
            supplier_movement_ids = set(supplier_by_move)
            for movement in movement_rows:
                movement_id = str(movement.get("mouvement_id"))
                amount = int(movement.get("quantite") or 0)
                if not amount or movement_id == str(receipt_link.mouvement_id):
                    continue
                kind = str(movement.get("type") or "").upper()
                if movement.get("attribution") not in {
                    "AFFECTATION_EXPLICITE_PERSISTEE", "AFFECTATION_UNIVOQUE_PERSISTEE",
                    "LIEN_RECEPTION_P7_P3_PERSISTE",
                }:
                    # Never elevate a lot-singleton guess to persisted evidence.
                    return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                        stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False,
                        block_reason="AFFECTATION_MOUVEMENT_NON_PERSISTEE")
                if kind in {"VENTE", "CONSOMMATION"}:
                    net = amount - released_by_sale[movement_id] - quarantined_by_sale[movement_id]
                    if net < 0:
                        return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                            stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
                    if net:
                        sale_buckets.append({"bucket_ref": f"vente:{movement_id}", "quantite": net,
                            "quantite_attribuable": net, "statut_tracabilite": "TRACE",
                            "couche_id": str(layer.id_couche), "mouvement_id": movement_id,
                            "site_id": str(movement.get("site_id") or site_id),
                            "preuves_retours_clients_lies": [row for row in released_rows
                                if str(row.source_mouvement_id) == movement_id]})
                elif kind == "RETOUR_LIBERE":
                    # Released units are already present in the current balance;
                    # their source link is retained on the stock bucket below.
                    recorded_release = sum(int(row.quantite) for row in released_rows
                                           if str(row.mouvement_id) == movement_id
                                           and row.statut == "TRACE")
                    if recorded_release != amount:
                        return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                            stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
                elif movement_id in supplier_movement_ids:
                    continue
                elif "TRANSFERT" in kind or "TRANSFER" in kind:
                    if movement.get("sens") == "SORTIE" and not any(
                        str(row.mouvement_source_id) == movement_id for row in source_events
                    ):
                        return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                            stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
                elif movement.get("sens") == "SORTIE":
                    return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                        stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)

            stock_buckets, stock_ok = self._current_stock_buckets(
                layer, UUID(lot_key), organisation_id, site_ids, released_rows)
            if not stock_ok:
                return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                    stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
            all_buckets.extend(stock_buckets + sale_buckets + quarantine_rows + supplier_rows + pending)
            trace_initial += lot_initial

        if trace_initial != initial:
            return partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
                stock=[], ventes=[], quarantaines=[], retours_fournisseur=[], coherence=False)
        result = partitionner_dispositions(couche_id=str(layer.id_couche), quantite_initiale=initial,
            stock=[row for row in all_buckets if row["nature"] in {"STOCK_DISPONIBLE", "TRANSFERT_DESTINATION"}],
            ventes=[row for row in all_buckets if row["nature"] == "VENTE"],
            quarantaines=[row for row in all_buckets if row["nature"] == "RETOUR_CLIENT_QUARANTAINE"],
            retours_fournisseur=[row for row in all_buckets if row["nature"] == "RETOUR_FOURNISSEUR_CONFIRME"],
            transferts_en_cours=[row for row in all_buckets if row["nature"] == "TRANSFERT_EN_COURS"])
        return stabiliser_snapshot(result["dispositions"])

    def _trace_multisite(self, layer, lot_id, organisation_id, origin_site_id, actor_id):
        """Build one authorized lot snapshot across the persisted transfer graph."""
        site_ids = {origin_site_id}
        checked_sites = set()
        balances_by_id = {}
        movements_by_id = {}
        transfer_events_by_id = {}
        for _ in range(64):
            pending_sites = site_ids - checked_sites
            if pending_sites:
                if not self._destinations_visibles(pending_sites, organisation_id, actor_id):
                    return {"visibility_complete": False, "coherence_reason": None,
                            "trace": None, "site_ids": set()}
                balances = list(self.s.scalars(select(StockEmplacementModel).where(
                    StockEmplacementModel.organisation_id == organisation_id,
                    StockEmplacementModel.site_id.in_(pending_sites),
                    StockEmplacementModel.lot_id == lot_id,
                )))
                balances_by_id.update({row.id: row for row in balances})
                checked_sites.update(pending_sites)

            stock_ids = list(balances_by_id)
            if stock_ids:
                movements = list(self.s.scalars(select(MouvementStockModel).where(
                    MouvementStockModel.organisation_id == organisation_id,
                    MouvementStockModel.stock_id.in_(stock_ids),
                    MouvementStockModel.delta_physique != 0,
                )))
                movements_by_id.update({row.id: row for row in movements})
            movement_ids = list(movements_by_id)
            transfer_events = list(self.s.scalars(select(MouvementTransfertProvenanceModel).where(
                MouvementTransfertProvenanceModel.organisation_id == organisation_id,
                or_(
                    MouvementTransfertProvenanceModel.couche_id == layer.id_couche,
                    MouvementTransfertProvenanceModel.mouvement_source_id.in_(movement_ids or [UUID(int=0)]),
                    MouvementTransfertProvenanceModel.mouvement_destination_id.in_(movement_ids or [UUID(int=0)]),
                    MouvementTransfertProvenanceModel.source_event_id.in_(list(transfer_events_by_id) or [UUID(int=0)]),
                ),
            )))
            prior_event_ids = set(transfer_events_by_id)
            transfer_events_by_id.update({row.id: row for row in transfer_events})
            for event in transfer_events_by_id.values():
                site_ids.update((event.site_source_id, event.site_destination_id))
            event_movement_ids = {movement_id for event in transfer_events_by_id.values()
                                  for movement_id in (event.mouvement_source_id,
                                                      event.mouvement_destination_id)
                                  if movement_id is not None}
            new_sites = site_ids - checked_sites
            new_movements = event_movement_ids - set(movements_by_id)
            new_events = set(transfer_events_by_id) - prior_event_ids
            if not new_sites and new_movements:
                return {"visibility_complete": True,
                        "coherence_reason": "CHAINE_TRANSFERT_MOUVEMENT_NON_RECONCILIE",
                        "trace": None, "site_ids": site_ids}
            if not new_sites and not new_movements and not new_events:
                break
        else:
            return {"visibility_complete": True, "coherence_reason": "CHAINE_TRANSFERT_TROP_COMPLEXE",
                    "trace": None, "site_ids": site_ids}

        # Every persisted transfer endpoint must resolve to a physical movement
        # in an authorized site's balance snapshot.
        for event in transfer_events_by_id.values():
            source_move = movements_by_id.get(event.mouvement_source_id)
            destination_move = movements_by_id.get(event.mouvement_destination_id)
            if event.type_evenement == "SOURCE":
                if source_move is None or destination_move is not None:
                    return {"visibility_complete": True, "coherence_reason": "CHAINE_TRANSFERT_MOUVEMENT_ABSENT",
                            "trace": None, "site_ids": site_ids}
                source_balance = balances_by_id.get(source_move.stock_id)
                if source_balance is None or source_balance.site_id != event.site_source_id:
                    return {"visibility_complete": True, "coherence_reason": "CHAINE_TRANSFERT_SITE_SOURCE_INCOHERENT",
                            "trace": None, "site_ids": site_ids}
            elif event.type_evenement == "DESTINATION":
                if destination_move is None:
                    return {"visibility_complete": True, "coherence_reason": "CHAINE_TRANSFERT_MOUVEMENT_ABSENT",
                            "trace": None, "site_ids": site_ids}
                destination_balance = balances_by_id.get(destination_move.stock_id)
                if destination_balance is None or destination_balance.site_id != event.site_destination_id:
                    return {"visibility_complete": True, "coherence_reason": "CHAINE_TRANSFERT_SITE_DESTINATION_INCOHERENT",
                            "trace": None, "site_ids": site_ids}

        events_by_id = transfer_events_by_id
        source_events = {row.id: row for row in events_by_id.values()
                         if row.type_evenement == "SOURCE"}
        received_by_source = defaultdict(int)
        received_by_destination_move = defaultdict(int)
        for event in events_by_id.values():
            if event.type_evenement != "DESTINATION":
                continue
            source = source_events.get(event.source_event_id)
            source_move = movements_by_id.get(event.mouvement_source_id)
            destination_move = movements_by_id.get(event.mouvement_destination_id)
            if (event.statut_provenance not in {"TRACE", "PARTIEL", "INDETERMINE"} or source is None
                    or source.organisation_id != event.organisation_id
                    or source.transfert_id != event.transfert_id
                    or source.ligne_transfert_id != event.ligne_transfert_id
                    or source.mouvement_source_id != event.mouvement_source_id
                    or source.site_source_id != event.site_source_id
                    or source.site_destination_id != event.site_destination_id
                    or event.lot_id != lot_id or source.lot_id != event.lot_id
                    or event.produit_id != layer.produit_id or source.produit_id != event.produit_id
                    or source.unite_stock != event.unite_stock
                    or (event.couche_id is not None and event.unite_stock != layer.unite_stock)
                    or source_move is None or destination_move is None
                    or source_move.type != "TRANSFERT_SORTIE"
                    or destination_move.type != "TRANSFERT_ENTREE"
                    or int(source_move.delta_physique) != -int(source.quantite)
                    or (event.couche_id is not None and event.statut_provenance != "TRACE")):
                return {"visibility_complete": True,
                        "coherence_reason": "CHAINE_TRANSFERT_OPERATION_LIGNE_QUANTITE_INCOHERENTE",
                        "trace": None, "site_ids": site_ids}
            received_by_source[source.id] += int(event.quantite)
            received_by_destination_move[event.mouvement_destination_id] += int(event.quantite)
        for movement_id, quantity in received_by_destination_move.items():
            movement = movements_by_id.get(movement_id)
            if (movement is None or movement.type != "TRANSFERT_ENTREE"
                    or int(movement.delta_physique) != quantity):
                return {"visibility_complete": True,
                        "coherence_reason": "CHAINE_TRANSFERT_QUANTITE_RECEPTION_INCOHERENTE",
                        "trace": None, "site_ids": site_ids}
        for source in source_events.values():
            source_move = movements_by_id.get(source.mouvement_source_id)
            if (source_move is None or source_move.type != "TRANSFERT_SORTIE"
                    or int(source_move.delta_physique) != -int(source.quantite)
                    or received_by_source[source.id] > int(source.quantite)):
                return {"visibility_complete": True,
                        "coherence_reason": "CHAINE_TRANSFERT_QUANTITE_SOURCE_DESTINATION_INCOHERENTE",
                        "trace": None, "site_ids": site_ids}

        links = list(self.s.scalars(select(CoucheAcquisitionMouvementModel).where(
            CoucheAcquisitionMouvementModel.organisation_id == organisation_id,
            CoucheAcquisitionMouvementModel.site_id.in_(site_ids),
            CoucheAcquisitionMouvementModel.lot_id == lot_id,
        )))
        layer_ids = {row.couche_id for row in links}
        layer_rows = list(self.s.scalars(select(CoucheAcquisitionModel).where(
            CoucheAcquisitionModel.organisation_id == organisation_id,
            CoucheAcquisitionModel.site_id.in_(site_ids),
            CoucheAcquisitionModel.id_couche.in_(layer_ids or {UUID(int=0)}),
        )))
        layers_by_id = {row.id_couche: row for row in layer_rows}
        if layer.id_couche not in layers_by_id or any(row.couche_id not in layers_by_id for row in links):
            return {"visibility_complete": True, "coherence_reason": "COUCHE_ACQUISITION_HORS_PERIMETRE",
                    "trace": None, "site_ids": site_ids}
        initial_by_layer = defaultdict(int)
        link_by_movement = {}
        layer_by_detail = {}
        for link in links:
            move = movements_by_id.get(link.mouvement_id)
            if move is None or move.delta_physique <= 0 or int(move.delta_physique) != int(link.quantite_stock):
                return {"visibility_complete": True, "coherence_reason": "LIEN_RECEPTION_COUCHE_MOUVEMENT_INCOHERENT",
                        "trace": None, "site_ids": site_ids}
            initial_by_layer[link.couche_id] += int(link.quantite_stock)
            if link.mouvement_id in link_by_movement and link_by_movement[link.mouvement_id] != link.couche_id:
                return {"visibility_complete": True, "coherence_reason": "MOUVEMENT_RECEPTION_MULTI_COUCHE",
                        "trace": None, "site_ids": site_ids}
            link_by_movement[link.mouvement_id] = link.couche_id
            layer_by_detail[link.detail_reception_id] = link.couche_id

        movement_ids = list(movements_by_id)
        assignment_rows = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
            AffectationCoucheMouvementModel.organisation_id == organisation_id,
            AffectationCoucheMouvementModel.site_id.in_(site_ids),
            AffectationCoucheMouvementModel.mouvement_id.in_(movement_ids or [UUID(int=0)]),
        )))
        origins = {row.id_affectation: row for row in assignment_rows
                   if row.type_evenement == "AFFECTATION"}
        reversed_amount = defaultdict(int)
        invalid_moves = set()
        for row in assignment_rows:
            if row.type_evenement != "CONTREPASSATION":
                continue
            origin = origins.get(row.affectation_origine_id)
            if (origin is None or origin.mouvement_id != row.mouvement_id
                    or origin.couche_id != row.couche_id or origin.sens != row.sens
                    or origin.site_id != row.site_id):
                invalid_moves.add(row.mouvement_id)
            else:
                reversed_amount[row.affectation_origine_id] += int(row.quantite)
        active_by_move = defaultdict(dict)
        for row in origins.values():
            move = movements_by_id.get(row.mouvement_id)
            balance = balances_by_id.get(row.stock_id)
            source_layer = layers_by_id.get(row.couche_id)
            active = int(row.quantite) - reversed_amount[row.id_affectation]
            if (move is None or balance is None or source_layer is None or active < 0
                    or row.lot_id != balance.lot_id or row.site_id != balance.site_id
                    or row.produit_id != source_layer.produit_id
                    or row.unite_stock != source_layer.unite_stock
                    or row.sens != ("ENTREE" if int(move.delta_physique) > 0 else "SORTIE")):
                invalid_moves.add(row.mouvement_id)
                continue
            if active:
                prior = active_by_move[row.mouvement_id].get(row.couche_id)
                if prior is None:
                    active_by_move[row.mouvement_id][row.couche_id] = {
                        "couche_id": str(row.couche_id), "quantite": active,
                        "methode_provenance": row.methode_provenance}
                elif prior["methode_provenance"] != row.methode_provenance:
                    invalid_moves.add(row.mouvement_id)
                else:
                    prior["quantite"] += active

        direct_by_move = defaultdict(dict)
        for event in transfer_events_by_id.values():
            if (event.type_evenement != "DESTINATION" or event.statut_provenance != "TRACE"
                    or event.couche_id is None):
                continue
            move = movements_by_id.get(event.mouvement_destination_id)
            layer_row = layers_by_id.get(event.couche_id)
            if (move is None or layer_row is None or event.lot_id != lot_id
                    or event.produit_id != layer_row.produit_id
                    or event.unite_stock != layer_row.unite_stock
                    or move.type != "TRANSFERT_ENTREE"
                    or int(move.delta_physique) != int(event.quantite)):
                invalid_moves.add(event.mouvement_destination_id)
                continue
            current = direct_by_move[event.mouvement_destination_id].get(event.couche_id)
            if current is None:
                direct_by_move[event.mouvement_destination_id][event.couche_id] = {
                    "couche_id": str(event.couche_id), "quantite": 0,
                    "methode_provenance": "EXPLICITE"}
                current = direct_by_move[event.mouvement_destination_id][event.couche_id]
            current["quantite"] += int(event.quantite)

        release_rows = list(self.s.scalars(select(RetourClientCoucheProvenanceModel).where(
            RetourClientCoucheProvenanceModel.organisation_id == organisation_id,
            RetourClientCoucheProvenanceModel.site_id.in_(site_ids),
            RetourClientCoucheProvenanceModel.mouvement_id.in_(movement_ids or [UUID(int=0)]),
        )))
        released_by_sale_layer = defaultdict(int)
        for event in release_rows:
            move = movements_by_id.get(event.mouvement_id)
            source_move = movements_by_id.get(event.source_mouvement_id)
            source_balance = balances_by_id.get(source_move.stock_id) if source_move is not None else None
            layer_row = layers_by_id.get(event.couche_id)
            if (event.statut != "TRACE" or layer_row is None or move is None
                    or move.type != "RETOUR_LIBERE" or int(move.delta_physique) != int(event.quantite)
                    or source_move is None or source_move.type != "VENTE"
                    or int(source_move.delta_physique) >= 0
                    or source_balance is None or source_balance.site_id != event.site_id
                    or event.couche_id not in active_by_move.get(event.source_mouvement_id, {})
                    or event.couche_id != layer_row.id_couche):
                invalid_moves.add(event.mouvement_id)
                continue
            released_by_sale_layer[(event.source_mouvement_id, event.couche_id)] += int(event.quantite)
            current = direct_by_move[event.mouvement_id].get(event.couche_id)
            if current is None:
                direct_by_move[event.mouvement_id][event.couche_id] = {
                    "couche_id": str(event.couche_id), "quantite": 0,
                    "methode_provenance": "EXPLICITE"}
                current = direct_by_move[event.mouvement_id][event.couche_id]
            current["quantite"] += int(event.quantite)

        if any(quantity > active_by_move[sale_id][layer_id]["quantite"]
               for (sale_id, layer_id), quantity in released_by_sale_layer.items()):
            return {"visibility_complete": True,
                    "coherence_reason": "RETOUR_CLIENT_DEPASSE_LA_VENTE_SOURCE",
                    "trace": None, "site_ids": site_ids}

        from neosys_pharma.infrastructure.retours_fournisseur_models import LigneRetourFournisseurModel, MouvementRetourFournisseurModel
        supplier_rows = self.s.execute(select(
            MouvementRetourFournisseurModel, LigneRetourFournisseurModel,
        ).join(LigneRetourFournisseurModel,
            (LigneRetourFournisseurModel.id_ligne_retour == MouvementRetourFournisseurModel.ligne_retour_id)
            & (LigneRetourFournisseurModel.organisation_id == MouvementRetourFournisseurModel.organisation_id)
            & (LigneRetourFournisseurModel.site_id == MouvementRetourFournisseurModel.site_id),
        ).where(MouvementRetourFournisseurModel.organisation_id == organisation_id,
            MouvementRetourFournisseurModel.site_id.in_(site_ids),
            MouvementRetourFournisseurModel.mouvement_id.in_(movement_ids or [UUID(int=0)]))).all()
        for link, line in supplier_rows:
            move = movements_by_id.get(link.mouvement_id)
            layer_id = layer_by_detail.get(line.detail_reception_id)
            if layer_id is None or move is None:
                invalid_moves.add(link.mouvement_id)
                continue
            quantity = int(line.quantite_stock)
            if move.type != "RETOUR_FOURNISSEUR" or int(move.delta_physique) != -quantity:
                invalid_moves.add(link.mouvement_id)
                continue
            current = direct_by_move[link.mouvement_id].get(layer_id)
            if current is None:
                direct_by_move[link.mouvement_id][layer_id] = {
                    "couche_id": str(layer_id), "quantite": 0,
                    "methode_provenance": "EXPLICITE"}
                current = direct_by_move[link.mouvement_id][layer_id]
            current["quantite"] += quantity

        trace_events = []
        for move in movements_by_id.values():
            delta = int(move.delta_physique)
            if not delta:
                continue
            event = {"mouvement_id": str(move.id), "type": move.type,
                     "delta_physique": delta,
                     "site_id": str(balances_by_id[move.stock_id].site_id)}
            if move.id in link_by_movement:
                event.update(couche_id=str(link_by_movement[move.id]), entree_acquisition=True)
            else:
                active = active_by_move.get(move.id, {})
                direct = direct_by_move.get(move.id, {})
                active_amounts = {key: value["quantite"] for key, value in active.items()}
                direct_amounts = {key: value["quantite"] for key, value in direct.items()}
                if move.id in invalid_moves or (active and direct and active_amounts != direct_amounts):
                    event["affectations_persisted"] = [{"couche_id": "!incoherente!",
                        "quantite": abs(delta), "methode_provenance": "EXPLICITE"}]
                else:
                    resolved = active or direct
                    event["affectations_persisted"] = [resolved[key]
                        for key in sorted(resolved, key=str)]
            trace_events.append(event)

        trace = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": str(layer_id), "quantite_initiale": initial_by_layer[layer_id]}
                     for layer_id in sorted(initial_by_layer, key=str)],
            mouvements=trace_events,
            stock_physique_courant=sum(int(row.physique) for row in balances_by_id.values()),
            autoriser_couche_unique=False,
        )
        return {"visibility_complete": True, "coherence_reason": None,
                "trace": trace, "site_ids": site_ids}

    def _destinations_visibles(self, site_ids, organisation_id, actor_id):
        if actor_id is None:
            return False
        from neosys_pharma.application.securite_service import SecuriteService
        from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
        security = SecuriteService(SqlAlchemySecuriteRepository(self.s))
        day = datetime.now(timezone.utc).date()
        for site_id in site_ids:
            site = SqlAlchemySecuriteRepository(self.s).site(site_id)
            if site is None or site.organisation_id != organisation_id:
                return False
            if not all(security.autorise(actor_id, site_id, permission, day)
                       for permission in ("stock.consulter", "frais_import.consulter")):
                return False
        return True

    def _current_stock_buckets(self, layer, lot_id, organisation_id, site_ids, released_rows):
        from neosys_pharma.infrastructure.reception_models import DetailLotReceptionModel
        from neosys_pharma.infrastructure.retours_fournisseur_models import (
            LigneRetourFournisseurModel, MouvementRetourFournisseurModel,
        )
        links = list(self.s.scalars(select(CoucheAcquisitionMouvementModel).where(
            CoucheAcquisitionMouvementModel.organisation_id == organisation_id,
            CoucheAcquisitionMouvementModel.site_id.in_(site_ids),
            CoucheAcquisitionMouvementModel.lot_id == lot_id)))
        layer_ids = {row.couche_id for row in links}
        layers = list(self.s.scalars(select(CoucheAcquisitionModel).where(
            CoucheAcquisitionModel.organisation_id == organisation_id,
            CoucheAcquisitionModel.site_id.in_(site_ids),
            CoucheAcquisitionModel.id_couche.in_(layer_ids or {UUID(int=0)}))))
        layers_by_id = {row.id_couche: row for row in layers}
        balances = list(self.s.scalars(select(StockEmplacementModel).where(
            StockEmplacementModel.organisation_id == organisation_id,
            StockEmplacementModel.site_id.in_(site_ids),
            StockEmplacementModel.lot_id == lot_id)))
        stock_ids = [row.id for row in balances]
        movements = list(self.s.scalars(select(MouvementStockModel).where(
            MouvementStockModel.organisation_id == organisation_id,
            MouvementStockModel.stock_id.in_(stock_ids or {UUID(int=0)}),
            MouvementStockModel.delta_physique != 0)))
        movement_by_id = {row.id: row for row in movements}
        assignments = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
            AffectationCoucheMouvementModel.organisation_id == organisation_id,
            AffectationCoucheMouvementModel.site_id.in_(site_ids),
            AffectationCoucheMouvementModel.mouvement_id.in_(movement_by_id or {UUID(int=0)}))))
        assigned = {row.id_affectation: row for row in assignments if row.type_evenement == "AFFECTATION"}
        reversals = defaultdict(int)
        for row in assignments:
            if row.type_evenement == "CONTREPASSATION":
                if row.affectation_origine_id not in assigned:
                    return [], False
                reversals[row.affectation_origine_id] += int(row.quantite)
        initial_by_stock_layer = defaultdict(int)
        for link in links:
            move = movement_by_id.get(link.mouvement_id)
            if move is None or int(move.delta_physique) <= 0 or int(move.delta_physique) != int(link.quantite_stock):
                return [], False
            initial_by_stock_layer[(move.stock_id, link.couche_id)] += int(link.quantite_stock)
        active_by_move_layer = defaultdict(int)
        for row in assignments:
            if row.type_evenement != "AFFECTATION":
                continue
            active = int(row.quantite) - reversals[row.id_affectation]
            move = movement_by_id.get(row.mouvement_id)
            if active < 0 or move is None:
                return [], False
            if active and ((row.sens == "ENTREE") != (int(move.delta_physique) > 0)):
                return [], False
            active_by_move_layer[(row.mouvement_id, row.couche_id)] += active
        direct_by_move_layer = defaultdict(int)
        vendor_rows = self.s.execute(select(
            MouvementRetourFournisseurModel, LigneRetourFournisseurModel,
        ).join(LigneRetourFournisseurModel,
            (LigneRetourFournisseurModel.id_ligne_retour == MouvementRetourFournisseurModel.ligne_retour_id)
            & (LigneRetourFournisseurModel.organisation_id == MouvementRetourFournisseurModel.organisation_id)
            & (LigneRetourFournisseurModel.site_id == MouvementRetourFournisseurModel.site_id)
        ).where(MouvementRetourFournisseurModel.organisation_id == organisation_id,
            MouvementRetourFournisseurModel.site_id.in_(site_ids),
            MouvementRetourFournisseurModel.mouvement_id.in_(movement_by_id or {UUID(int=0)}))).all()
        layer_by_detail = {row.detail_reception_id: row.couche_id for row in links}
        for movement_link, return_line in vendor_rows:
            layer_id = layer_by_detail.get(return_line.detail_reception_id)
            move = movement_by_id.get(movement_link.mouvement_id)
            if layer_id and move and move.type == "RETOUR_FOURNISSEUR" \
                    and int(move.delta_physique) == -int(return_line.quantite_stock):
                direct_by_move_layer[(move.id, layer_id)] += int(return_line.quantite_stock)
        transfer_rows = list(self.s.scalars(select(MouvementTransfertProvenanceModel).where(
            MouvementTransfertProvenanceModel.organisation_id == organisation_id,
            MouvementTransfertProvenanceModel.site_destination_id.in_(site_ids),
            MouvementTransfertProvenanceModel.type_evenement == "DESTINATION",
            MouvementTransfertProvenanceModel.mouvement_destination_id.in_(movement_by_id or {UUID(int=0)}),
        )))
        source_event_ids = {row.source_event_id for row in transfer_rows if row.source_event_id}
        source_events = list(self.s.scalars(select(MouvementTransfertProvenanceModel).where(
            MouvementTransfertProvenanceModel.organisation_id == organisation_id,
            MouvementTransfertProvenanceModel.id.in_(source_event_ids or {UUID(int=0)}),
            MouvementTransfertProvenanceModel.type_evenement == "SOURCE")))
        source_event_by_id = {row.id: row for row in source_events}
        transfer_proofs_by_stock = defaultdict(list)
        transfer_quantity_by_move = defaultdict(int)
        for event in transfer_rows:
            source_event = source_event_by_id.get(event.source_event_id)
            move = movement_by_id.get(event.mouvement_destination_id)
            if (source_event is None or move is None or source_event.mouvement_source_id is None
                    or source_event.transfert_id != event.transfert_id
                    or source_event.ligne_transfert_id != event.ligne_transfert_id
                    or source_event.site_source_id != event.site_source_id
                    or source_event.site_destination_id != event.site_destination_id
                    or source_event.mouvement_source_id != event.mouvement_source_id
                    or event.lot_id != lot_id
                    or event.produit_id != layer.produit_id
                    or event.statut_provenance not in {"TRACE", "PARTIEL", "INDETERMINE"}
                    or (event.couche_id is not None and event.statut_provenance != "TRACE")):
                return [], False
            transfer_quantity_by_move[event.mouvement_destination_id] += int(event.quantite)
            if event.couche_id is not None:
                layer_row = layers_by_id.get(event.couche_id)
                if (layer_row is None or event.produit_id != layer_row.produit_id
                        or event.unite_stock != layer_row.unite_stock):
                    return [], False
                direct_by_move_layer[(event.mouvement_destination_id, event.couche_id)] += int(event.quantite)
                if event.couche_id == layer.id_couche:
                    transfer_proofs_by_stock[move.stock_id].append({
                        "evenement_source_id": str(source_event.id),
                        "evenement_destination_id": str(event.id),
                        "mouvement_source_id": str(source_event.mouvement_source_id),
                        "mouvement_destination_id": str(event.mouvement_destination_id),
                        "quantite": int(event.quantite), "site_source_id": str(event.site_source_id),
                        "site_destination_id": str(event.site_destination_id),
                    })
        if any((movement_by_id.get(move_id) is None
                or int(movement_by_id[move_id].delta_physique) != quantity)
               for move_id, quantity in transfer_quantity_by_move.items()):
            return [], False
        all_release_events = list(self.s.scalars(select(RetourClientCoucheProvenanceModel).where(
            RetourClientCoucheProvenanceModel.organisation_id == organisation_id,
            RetourClientCoucheProvenanceModel.site_id.in_(site_ids),
            RetourClientCoucheProvenanceModel.mouvement_id.in_(movement_by_id or {UUID(int=0)}))))
        for event in all_release_events:
            if event.statut == "TRACE" and event.couche_id:
                direct_by_move_layer[(event.mouvement_id, event.couche_id)] += int(event.quantite)
        by_layer_stock = defaultdict(int, initial_by_stock_layer)
        for move in movements:
            if any(link.mouvement_id == move.id for link in links):
                continue
            active_allocations = {layer_id: qty for (move_id, layer_id), qty in active_by_move_layer.items()
                                  if move_id == move.id and qty}
            direct_allocations = {layer_id: qty for (move_id, layer_id), qty in direct_by_move_layer.items()
                                  if move_id == move.id and qty}
            if direct_allocations and active_allocations and direct_allocations != active_allocations:
                return [], False
            normalized = active_allocations or direct_allocations
            allocations = {str(layer_id): qty for layer_id, qty in normalized.items()}
            assigned_total = sum(allocations.values())
            if assigned_total != abs(int(move.delta_physique)):
                return [], False
            sign = 1 if int(move.delta_physique) > 0 else -1
            for layer_id, quantity in allocations.items():
                by_layer_stock[(move.stock_id, UUID(layer_id))] += sign * quantity
        expected_by_stock = defaultdict(int)
        target_by_stock = defaultdict(int)
        for (stock_id, layer_id), amount in by_layer_stock.items():
            if amount < 0:
                return [], False
            expected_by_stock[stock_id] += amount
            if layer_id == layer.id_couche:
                target_by_stock[stock_id] += amount
        for balance in balances:
            if expected_by_stock[balance.id] != int(balance.physique):
                return [], False
        result = []
        release_by_stock = defaultdict(list)
        for row in released_rows:
            release_by_stock[row.stock_id].append(row)
        for balance in balances:
            quantity = target_by_stock[balance.id]
            if quantity <= 0:
                continue
            transfer_proofs = sorted(transfer_proofs_by_stock.get(balance.id, []),
                key=lambda row: (row["evenement_source_id"], row["evenement_destination_id"]))
            transfer_quantity = sum(int(row["quantite"]) for row in transfer_proofs)
            initial_here = initial_by_stock_layer.get((balance.id, layer.id_couche), 0)
            if transfer_proofs and initial_here == 0 and transfer_quantity == quantity:
                # The balance is exactly composed of persisted transfer arrivals;
                # split by destination movement so each source link remains explicit.
                for proof in transfer_proofs:
                    result.append({"bucket_ref": f"transfert-destination:{proof['evenement_destination_id']}",
                        "nature": "TRANSFERT_DESTINATION", "quantite": int(proof["quantite"]),
                        "quantite_attribuable": int(proof["quantite"]),
                        "statut_tracabilite": "TRACE", "couche_id": str(layer.id_couche),
                        "mouvement_id": proof["mouvement_destination_id"],
                        "mouvement_source_id": proof["mouvement_source_id"],
                        "site_id": str(balance.site_id), "stock_id": str(balance.id),
                        "preuves_transferts": [proof]})
                continue
            result.append({"bucket_ref": f"stock:{balance.id}:{layer.id_couche}",
                "quantite": quantity, "quantite_attribuable": quantity,
                "statut_tracabilite": "TRACE", "couche_id": str(layer.id_couche),
                "mouvement_id": str(next((row.mouvement_id for row in links
                    if row.couche_id == layer.id_couche), "")), "site_id": str(balance.site_id),
                "stock_id": str(balance.id),
                "preuves_transferts": transfer_proofs,
                "preuves_retours_clients_liberes": [{"retour_id": str(row.ligne_retour_id),
                    "mouvement_id": str(row.mouvement_id), "quantite": int(row.quantite)}
                    for row in release_by_stock.get(balance.id, [])]})
        return result, True

    def _customer_quarantines(self, layer, lot_id, organisation_id, site_ids, movement_ids):
        from neosys_pharma.infrastructure.regularisation_models import QuarantaineModel, LigneRetourVenteModel
        from neosys_pharma.infrastructure.stock_models import MouvementVenteLigneModel
        balances = list(self.s.scalars(select(StockEmplacementModel).where(
            StockEmplacementModel.organisation_id == organisation_id,
            StockEmplacementModel.site_id.in_(site_ids), StockEmplacementModel.lot_id == lot_id)))
        stock_ids = [row.id for row in balances]
        rows = self.s.execute(select(QuarantaineModel, LigneRetourVenteModel).join(
            LigneRetourVenteModel,
            (LigneRetourVenteModel.id == QuarantaineModel.ligne_retour_id)
            & (LigneRetourVenteModel.organisation_id == QuarantaineModel.organisation_id),
        ).where(QuarantaineModel.organisation_id == organisation_id,
                QuarantaineModel.site_id.in_(site_ids),
                QuarantaineModel.stock_id.in_(stock_ids or {UUID(int=0)}))).all()
        result = []
        for quarantine, returned_line in rows:
            if quarantine.etat == "LIBEREE":
                continue
            if quarantine.etat == "REFUSEE":
                return None
            if quarantine.etat != "EN_CONTROLE":
                return None
            source_links = list(self.s.scalars(select(MouvementVenteLigneModel).where(
                MouvementVenteLigneModel.organisation_id == organisation_id,
                MouvementVenteLigneModel.site_id.in_(site_ids),
                MouvementVenteLigneModel.ligne_vente_id == returned_line.ligne_id,
                MouvementVenteLigneModel.stock_id == quarantine.stock_id,
            )))
            if not source_links:
                return None
            layers = set()
            total_source = 0
            for link in source_links:
                move_id = link.mouvement_id
                move = self.s.scalar(select(MouvementStockModel).where(
                    MouvementStockModel.id == move_id,
                    MouvementStockModel.organisation_id == organisation_id,
                    MouvementStockModel.stock_id == quarantine.stock_id,
                ))
                if move is None or move.type != "VENTE" or abs(int(move.delta_physique)) != int(link.quantite):
                    return None
                allocation_rows = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
                    AffectationCoucheMouvementModel.organisation_id == organisation_id,
                    AffectationCoucheMouvementModel.site_id.in_(site_ids),
                    AffectationCoucheMouvementModel.mouvement_id == move_id)))
                active = {row.id_affectation: [row.couche_id, int(row.quantite)] for row in allocation_rows
                          if row.type_evenement == "AFFECTATION"}
                for row in allocation_rows:
                    if row.type_evenement == "CONTREPASSATION" and row.affectation_origine_id in active:
                        active[row.affectation_origine_id][1] -= int(row.quantite)
                active_rows = [value for value in active.values() if value[1] > 0]
                if sum(value[1] for value in active_rows) != int(link.quantite):
                    return None
                layers.update(value[0] for value in active_rows)
                total_source += int(link.quantite)
            if layers != {layer.id_couche} or int(quarantine.quantite) > total_source:
                # Partial returns from sales split among several layers cannot be
                # assigned to a specific layer without an explicit return event.
                return None
            result.append({"bucket_ref": f"retour-client-quarantaine:{quarantine.id}",
                "quantite": int(quarantine.quantite), "quantite_attribuable": int(quarantine.quantite),
                "statut_tracabilite": "TRACE", "couche_id": str(layer.id_couche),
                "mouvement_id": str(source_links[0].mouvement_id), "site_id": str(quarantine.site_id),
                "stock_id": str(quarantine.stock_id), "quarantaine_id": str(quarantine.id),
                "ligne_retour_id": str(returned_line.id)})
        return result

    def _supplier_return_evidence(self, layer, organisation_id, site_ids, movement_ids):
        from neosys_pharma.infrastructure.reception_models import DetailLotReceptionModel
        links = list(self.s.execute(select(MouvementRetourFournisseurModel, LigneRetourFournisseurModel,
            RetourFournisseurModel, MouvementStockModel).join(LigneRetourFournisseurModel,
            (LigneRetourFournisseurModel.id_ligne_retour == MouvementRetourFournisseurModel.ligne_retour_id)
            & (LigneRetourFournisseurModel.organisation_id == MouvementRetourFournisseurModel.organisation_id)
            & (LigneRetourFournisseurModel.site_id == MouvementRetourFournisseurModel.site_id)
        ).join(RetourFournisseurModel,
            (RetourFournisseurModel.id_retour == MouvementRetourFournisseurModel.retour_id)
            & (RetourFournisseurModel.organisation_id == MouvementRetourFournisseurModel.organisation_id)
        ).join(MouvementStockModel,
            (MouvementStockModel.id == MouvementRetourFournisseurModel.mouvement_id)
            & (MouvementStockModel.organisation_id == MouvementRetourFournisseurModel.organisation_id)
        ).where(MouvementRetourFournisseurModel.organisation_id == organisation_id,
            MouvementRetourFournisseurModel.site_id.in_(site_ids),
            MouvementRetourFournisseurModel.mouvement_id.in_(movement_ids or [UUID(int=0)]))).all())
        result = []
        for movement_link, line, header, movement in links:
            source = self.s.scalar(select(CoucheAcquisitionMouvementModel).where(
                CoucheAcquisitionMouvementModel.organisation_id == organisation_id,
                CoucheAcquisitionMouvementModel.site_id.in_(site_ids),
                CoucheAcquisitionMouvementModel.detail_reception_id == line.detail_reception_id))
            if source is None or source.couche_id != layer.id_couche:
                continue
            quantity = int(line.quantite_stock)
            if (movement.type != "RETOUR_FOURNISSEUR" or int(movement.delta_physique) != -quantity
                    or header.statut not in {"CONFIRME_PHYSIQUEMENT", "ACCEPTE", "REFUSE", "CLOTURE"}):
                return None
            settlements = list(self.s.scalars(select(RegularisationRetourFournisseurModel).where(
                RegularisationRetourFournisseurModel.organisation_id == organisation_id,
                RegularisationRetourFournisseurModel.site_id.in_(site_ids),
                RegularisationRetourFournisseurModel.retour_id == header.id_retour)))
            cancelled = {row.regularisation_origine_id for row in settlements
                         if row.type_regularisation == "ANNULATION_REGULARISATION"}
            allocations = list(self.s.scalars(select(AffectationRegularisationRetourModel).where(
                AffectationRegularisationRetourModel.organisation_id == organisation_id,
                AffectationRegularisationRetourModel.site_id.in_(site_ids),
                AffectationRegularisationRetourModel.retour_id == header.id_retour,
                AffectationRegularisationRetourModel.ligne_retour_id == line.id_ligne_retour)))
            annulled_allocations = {row.affectation_origine_id for row in allocations
                                    if row.type_evenement == "ANNULATION"}
            proofs = []
            for allocation in allocations:
                if allocation.type_evenement != "AFFECTATION" or allocation.id_affectation in annulled_allocations:
                    continue
                regularisation = next((row for row in settlements
                    if row.id_regularisation == allocation.regularisation_id
                    and row.id_regularisation not in cancelled), None)
                if regularisation is None or not allocation.justificatif_id:
                    continue
                evidence = self.s.scalar(select(JustificatifRetourFournisseurModel.id_justificatif).where(
                    JustificatifRetourFournisseurModel.id_justificatif == allocation.justificatif_id,
                    JustificatifRetourFournisseurModel.organisation_id == organisation_id,
                    JustificatifRetourFournisseurModel.site_id.in_(site_ids),
                    JustificatifRetourFournisseurModel.retour_id == header.id_retour))
                if evidence is not None:
                    proofs.append({"regularisation_id": str(regularisation.id_regularisation),
                                   "affectation_id": str(allocation.id_affectation),
                                   "justificatif_id": str(evidence)})
            result.append({"bucket_ref": f"retour-fournisseur:{line.id_ligne_retour}",
                "quantite": quantity, "quantite_attribuable": quantity,
                "statut_tracabilite": "TRACE", "couche_id": str(layer.id_couche),
                "mouvement_id": str(movement.id), "site_id": str(header.site_id),
                "confirmation_physique": True, "regularisation_documentee": bool(proofs),
                "regularisation_references": proofs,
                "retour_id": str(header.id_retour), "ligne_retour_id": str(line.id_ligne_retour)})
        return result
