"""Projection P8 du coût d'acquisition par détail de réception P7 et lot."""
from collections import defaultdict
from decimal import Decimal
from uuid import UUID
from sqlalchemy import select

from neosys_pharma.application.import_frais_simulation_service import ImportFeeSimulationService
from neosys_pharma.application.acquisition_cost_correction_plan_read_service import AcquisitionCostCorrectionPlanReadService
from neosys_pharma.domain.import_cout_revient import projeter_couts_reception
from neosys_pharma.domain.acquisition_cost_traceability import (
    diagnostiquer_tracabilite_lot, simuler_correction_couche,
)
from neosys_pharma.domain.import_frais_simulation import repartir_montant
from neosys_pharma.infrastructure.acquisition_cost_models import (
    AffectationCoucheMouvementModel, CorrectionCoucheAcquisitionModel,
    CoucheAcquisitionModel, CoucheAcquisitionMouvementModel,
)
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.commandes_fournisseur_models import (
    CommandeFournisseurModel, LigneCommandeFournisseurModel,
)
from neosys_pharma.infrastructure.facture_fournisseur_models import (
    FactureFournisseurModel, LigneFactureFournisseurModel, VersionFactureFournisseurModel,
)
from neosys_pharma.infrastructure.import_dossier_models import DossierImportCommandeModel, DossierImportModel
from neosys_pharma.infrastructure.import_frais_models import (
    ConversionFraisImportModel, FraisImportModel, QualificationFraisImportModel,
    VersionFraisImportModel,
)
from neosys_pharma.infrastructure.monnaie_models import SnapshotConversionModel
from neosys_pharma.infrastructure.reception_models import (
    BonReceptionModel, DetailLotReceptionModel, LigneBonReceptionModel,
)
from neosys_pharma.infrastructure.retours_fournisseur_models import (
    LigneRetourFournisseurModel, MouvementRetourFournisseurModel, RetourFournisseurModel,
)
from neosys_pharma.infrastructure.stock_models import (
    LotModel, MouvementStockModel, MouvementTransfertProvenanceModel,
    RetourClientCoucheProvenanceModel, StockEmplacementModel,
)


class ImportCostProjectionService:
    """Lecture seule; s'appuie sur la simulation existante des frais P8."""

    def __init__(self, session):
        self.s = session

    def projeter(self, *, organisation_id, site_id, dossier_id, actor_id=None):
        dossier = self.s.scalar(select(DossierImportModel).where(
            DossierImportModel.id_dossier == dossier_id,
            DossierImportModel.organisation_id == organisation_id,
            DossierImportModel.site_id == site_id,
        ))
        if dossier is None:
            raise LookupError("Dossier d'importation introuvable dans ce site.")

        command_rows = self.s.execute(select(
            CommandeFournisseurModel, LigneCommandeFournisseurModel, ProduitModel, ConditionnementModel,
        ).join(DossierImportCommandeModel,
            (DossierImportCommandeModel.commande_id == CommandeFournisseurModel.id_commande)
            & (DossierImportCommandeModel.organisation_id == CommandeFournisseurModel.organisation_id),
        ).join(LigneCommandeFournisseurModel,
            (LigneCommandeFournisseurModel.commande_id == CommandeFournisseurModel.id_commande)
            & (LigneCommandeFournisseurModel.organisation_id == CommandeFournisseurModel.organisation_id),
        ).join(ProduitModel,
            (ProduitModel.id_produit == LigneCommandeFournisseurModel.produit_id)
            & (ProduitModel.organisation_id == LigneCommandeFournisseurModel.organisation_id),
        ).join(ConditionnementModel,
            (ConditionnementModel.id_conditionnement == LigneCommandeFournisseurModel.conditionnement_id)
            & (ConditionnementModel.produit_id == LigneCommandeFournisseurModel.produit_id)
            & (ConditionnementModel.organisation_id == LigneCommandeFournisseurModel.organisation_id),
        ).where(
            DossierImportCommandeModel.organisation_id == organisation_id,
            DossierImportCommandeModel.site_id == site_id,
            DossierImportCommandeModel.dossier_id == dossier_id,
            DossierImportCommandeModel.actif.is_(True),
            CommandeFournisseurModel.organisation_id == organisation_id,
            CommandeFournisseurModel.site_id == site_id,
            CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION",
            CommandeFournisseurModel.statut.in_(("VALIDEE", "TRANSMISE")),
        ).order_by(CommandeFournisseurModel.reference, LigneCommandeFournisseurModel.id_ligne)).all()

        fee_projection = ImportFeeSimulationService(self.s).simuler(
            organisation_id=organisation_id, site_id=site_id, dossier_id=dossier_id, assiette="RECUES")
        fees_by_line: dict[str, list[dict]] = {}
        fee_projection_blockers = []
        for fee in fee_projection["items"]:
            if fee.get("statut") == "ANNULE":
                continue
            shares = list(fee.get("simulations", []))
            if fee.get("non_repartissable"):
                fee_projection_blockers.append(
                    f"Frais {fee.get('reference')}: répartition impossible — {fee['non_repartissable']}")
                continue
            converted_shares = self._converted_fee_shares(
                fee, shares, organisation_id=organisation_id, site_id=site_id, dossier_id=dossier_id)
            version_id = UUID(str(fee["id_version_frais"]))
            history = list(self.s.scalars(select(QualificationFraisImportModel).where(
                QualificationFraisImportModel.organisation_id == organisation_id,
                QualificationFraisImportModel.site_id == site_id,
                QualificationFraisImportModel.dossier_id == dossier_id,
                QualificationFraisImportModel.frais_id == UUID(str(fee["frais_id"])),
                QualificationFraisImportModel.id_version == version_id,
            ).order_by(QualificationFraisImportModel.revision)))
            latest = {}
            for decision in history:
                if decision.cle_portee not in latest or decision.revision > latest[decision.cle_portee].revision:
                    latest[decision.cle_portee] = decision
            full_source_by_line = {}
            for share in shares:
                line_id = str(share["ligne_commande_id"])
                full_source_by_line[line_id] = (
                    Decimal(str(share.get("frais_direct") or 0))
                    + Decimal(str(share.get("part_frais_communs") or 0)))
            source_weights = [(key, value) for key, value in sorted(full_source_by_line.items()) if value > 0]
            if not source_weights:
                continue
            target_currency = converted_shares["devise_cible"] if converted_shares is not None else fee.get("devise")
            full_target_by_line = ({key: Decimal(str(converted_shares[key])) for key, _ in source_weights}
                                   if converted_shares is not None else dict(source_weights))
            proofs = {key: converted_shares["preuve"] for key, _ in source_weights} if converted_shares is not None else {}
            allocations_by_key = {}
            whole = latest.get("FRAIS")
            components = [row for key, row in sorted(latest.items()) if key != "FRAIS"]
            if whole and components:
                fee_projection_blockers.append(f"Frais {fee.get('reference')}: qualifications globales et par composante concurrentes.")
                whole = None
                components = []
            if whole:
                for line_id, amount in full_target_by_line.items():
                    allocations_by_key[line_id] = [{
                        "amount": amount, "decision": whole.decision,
                        "tax": whole.traitement_fiscal, "component": None,
                        "reason": whole.motif, "proof": proofs.get(line_id),
                        "revision_qualification": whole.revision,
                    }]
            elif components:
                component_target_totals = {}
                converted_component_totals = None
                if converted_shares is not None:
                    source_total = Decimal(str(fee["montant_source"]))
                    component_bases = [(str(row.cle_portee), Decimal(str(row.montant_composante)))
                                       for row in components]
                    component_source_total = sum((amount for _, amount in component_bases), Decimal(0))
                    if component_source_total > source_total:
                        fee_projection_blockers.append(
                            f"Frais {fee.get('reference')}: composantes qualifiées supérieures au montant source.")
                        continue
                    remainder_source = source_total - component_source_total
                    if remainder_source > 0:
                        component_bases.append(("__SOLDE_A_DETERMINER__", remainder_source))
                    try:
                        converted_component_totals = repartir_montant(
                            converted_shares["preuve"]["montant_converti"], component_bases)
                    except ValueError:
                        fee_projection_blockers.append(
                            f"Frais {fee.get('reference')}: ventilation historique des composantes impossible.")
                        continue
                for component in components:
                    component_amount = Decimal(str(component.montant_composante))
                    if converted_shares is not None:
                        converted_total = converted_component_totals[str(component.cle_portee)]
                        allocated = (repartir_montant(converted_total, [
                            (key, full_target_by_line[key]) for key, _ in source_weights])
                            if converted_total > 0 else {key: Decimal(0) for key, _ in source_weights})
                    else:
                        allocated = repartir_montant(component_amount, source_weights)
                    for line_id, amount in allocated.items():
                        if amount <= 0:
                            continue
                        allocations_by_key.setdefault(line_id, []).append({
                            "amount": amount, "decision": component.decision,
                            "tax": component.traitement_fiscal,
                            "component": component.reference_composante,
                            "reason": component.motif, "proof": proofs.get(line_id),
                            "revision_qualification": component.revision,
                        })
                        component_target_totals[line_id] = component_target_totals.get(line_id, Decimal(0)) + amount
                for line_id, total in full_target_by_line.items():
                    remainder = total - component_target_totals.get(line_id, Decimal(0))
                    if remainder > 0:
                        allocations_by_key.setdefault(line_id, []).append({
                            "amount": remainder, "decision": "A_DETERMINER",
                            "tax": "INDETERMINEE", "component": "Solde non détaillé",
                            "reason": "Le solde du frais n'est pas couvert par une composante qualifiée.",
                            "proof": proofs.get(line_id), "revision_qualification": None,
                        })
            else:
                for line_id, amount in full_target_by_line.items():
                    allocations_by_key[line_id] = [{
                        "amount": amount, "decision": "A_DETERMINER",
                        "tax": "INDETERMINEE", "component": None,
                        "reason": "Aucune qualification historisée pour cette version du frais.",
                        "proof": proofs.get(line_id), "revision_qualification": None,
                    }]
            share_by_line = {str(row["ligne_commande_id"]): row for row in shares}
            for line_id, allocations in allocations_by_key.items():
                share = share_by_line[line_id]
                for allocation in allocations:
                    if allocation["amount"] <= 0:
                        continue
                    fees_by_line.setdefault(line_id, []).append({
                        "frais_id": fee.get("frais_id"), "version_id": fee.get("id_version_frais"),
                        "revision_frais": fee.get("revision_frais"),
                        "revision_qualification": allocation.get("revision_qualification"),
                        "reference": fee.get("reference"),
                        "categorie": fee.get("categorie"), "classification": fee.get("classification"),
                        "methode": share.get("methode"), "statut": fee.get("statut"),
                        "decision_qualification": allocation["decision"],
                        "traitement_fiscal": allocation["tax"],
                        "reference_composante": allocation["component"],
                        "motif_qualification": allocation["reason"],
                        "portee": "COMPOSANTE_FISCALE" if allocation["component"] else "FRAIS",
                        "montant": str(allocation["amount"]), "devise": target_currency,
                        "conversion_historique": allocation["proof"],
                    })

        normalized = []
        for order, line, product, pack in command_rows:
            receipts = self.s.execute(select(LigneBonReceptionModel, BonReceptionModel).join(
                BonReceptionModel,
                (BonReceptionModel.id_bon == LigneBonReceptionModel.bon_id)
                & (BonReceptionModel.organisation_id == LigneBonReceptionModel.organisation_id),
            ).where(
                LigneBonReceptionModel.organisation_id == organisation_id,
                LigneBonReceptionModel.ligne_commande_id == line.id_ligne,
                BonReceptionModel.organisation_id == organisation_id,
                BonReceptionModel.site_id == site_id,
                BonReceptionModel.commande_id == order.id_commande,
                BonReceptionModel.statut == "CONFIRME",
            ).order_by(BonReceptionModel.confirme_le, BonReceptionModel.id_bon)).all()
            if not receipts:
                continue
            lots = []
            received_paid = sum(int(receipt.acceptee_payante) for receipt, _ in receipts)
            received_free = sum(int(receipt.acceptee_gratuite) for receipt, _ in receipts)
            line_blockers = []
            for receipt, bon in receipts:
                details = list(self.s.scalars(select(DetailLotReceptionModel).where(
                    DetailLotReceptionModel.organisation_id == organisation_id,
                    DetailLotReceptionModel.site_id == site_id,
                    DetailLotReceptionModel.bon_id == bon.id_bon,
                    DetailLotReceptionModel.ligne_reception_id == receipt.id_ligne_reception,
                ).order_by(DetailLotReceptionModel.id_detail)))
                if not details:
                    line_blockers.append(f"Réception {bon.reference}: détail de lot absent.")
                    continue
                for detail in details:
                    lot = self.s.get(LotModel, detail.lot_id)
                    balances = list(self.s.scalars(select(StockEmplacementModel).where(
                        StockEmplacementModel.organisation_id == organisation_id,
                        StockEmplacementModel.site_id == site_id,
                        StockEmplacementModel.lot_id == detail.lot_id,
                    )))
                    movements = (list(self.s.scalars(select(MouvementStockModel).where(
                        MouvementStockModel.organisation_id == organisation_id,
                        MouvementStockModel.stock_id.in_([row.id for row in balances]),
                    ).order_by(MouvementStockModel.sequence))) if balances else [])
                    lot_links = list(self.s.scalars(select(CoucheAcquisitionMouvementModel).where(
                        CoucheAcquisitionMouvementModel.organisation_id == organisation_id,
                        CoucheAcquisitionMouvementModel.site_id == site_id,
                        CoucheAcquisitionMouvementModel.lot_id == detail.lot_id,
                    )))
                    layer_ids = sorted({row.couche_id for row in lot_links}, key=str)
                    layers_for_lot = list(self.s.scalars(select(CoucheAcquisitionModel).where(
                        CoucheAcquisitionModel.organisation_id == organisation_id,
                        CoucheAcquisitionModel.site_id == site_id,
                        CoucheAcquisitionModel.id_couche.in_(layer_ids),
                    ))) if layer_ids else []
                    initial_by_layer = {}
                    link_by_movement = {}
                    layer_by_detail = {}
                    for link in lot_links:
                        initial_by_layer[link.couche_id] = initial_by_layer.get(link.couche_id, 0) + int(link.quantite_stock)
                        link_by_movement[link.mouvement_id] = link.couche_id
                        layer_by_detail[link.detail_reception_id] = link.couche_id
                    # P7 supplier-return movements carry an explicit return-line -> receipt-detail
                    # link; bridge that persisted provenance to the acquisition layer.
                    if movements:
                        return_rows = self.s.execute(select(
                            MouvementRetourFournisseurModel, LigneRetourFournisseurModel,
                        ).join(LigneRetourFournisseurModel,
                            (LigneRetourFournisseurModel.id_ligne_retour == MouvementRetourFournisseurModel.ligne_retour_id)
                            & (LigneRetourFournisseurModel.organisation_id == MouvementRetourFournisseurModel.organisation_id)
                            & (LigneRetourFournisseurModel.site_id == MouvementRetourFournisseurModel.site_id),
                        ).where(
                            MouvementRetourFournisseurModel.organisation_id == organisation_id,
                            MouvementRetourFournisseurModel.site_id == site_id,
                            MouvementRetourFournisseurModel.mouvement_id.in_([row.id for row in movements]),
                        )).all()
                        for return_link, return_line in return_rows:
                            linked_layer = layer_by_detail.get(return_line.detail_reception_id)
                            if linked_layer is not None:
                                link_by_movement[return_link.mouvement_id] = linked_layer
                    movement_by_id = {row.id: row for row in movements}
                    movement_ids = list(movement_by_id)
                    assignment_rows = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
                        AffectationCoucheMouvementModel.organisation_id == organisation_id,
                        AffectationCoucheMouvementModel.site_id == site_id,
                        AffectationCoucheMouvementModel.mouvement_id.in_(movement_ids or [UUID(int=0)]),
                    )))
                    assignment_origins = {row.id_affectation: row for row in assignment_rows
                                           if row.type_evenement == "AFFECTATION"}
                    reversed_quantity = defaultdict(int)
                    invalid_moves = set()
                    for row in assignment_rows:
                        if row.type_evenement != "CONTREPASSATION":
                            continue
                        origin = assignment_origins.get(row.affectation_origine_id)
                        if (origin is None or origin.mouvement_id != row.mouvement_id
                                or origin.couche_id != row.couche_id or origin.sens != row.sens):
                            invalid_moves.add(row.mouvement_id)
                            continue
                        reversed_quantity[row.affectation_origine_id] += int(row.quantite)
                    active_by_move = defaultdict(dict)
                    layer_by_id = {row.id_couche: row for row in layers_for_lot}
                    balance_by_id = {row.id: row for row in balances}
                    for row in assignment_origins.values():
                        movement = movement_by_id.get(row.mouvement_id)
                        balance = balance_by_id.get(row.stock_id)
                        layer_row = layer_by_id.get(row.couche_id)
                        active = int(row.quantite) - reversed_quantity[row.id_affectation]
                        if (movement is None or balance is None or layer_row is None or active < 0
                                or row.lot_id != balance.lot_id
                                or row.sens != ("ENTREE" if int(movement.delta_physique) > 0 else "SORTIE")
                                or active and row.unite_stock != layer_row.unite_stock):
                            invalid_moves.add(row.mouvement_id)
                            continue
                        if active:
                            target = active_by_move[row.mouvement_id]
                            current = target.get(row.couche_id)
                            if current is None:
                                target[row.couche_id] = {"couche_id": str(row.couche_id),
                                    "quantite": active, "methode_provenance": row.methode_provenance}
                            elif current["methode_provenance"] != row.methode_provenance:
                                invalid_moves.add(row.mouvement_id)
                            else:
                                current["quantite"] += active

                    # Explicit P7/P3 bridge rows remain usable when older paths
                    # predate the allocation register, but must agree with it.
                    direct_by_move = defaultdict(dict)
                    return_quantity_by_move = ({return_link.mouvement_id: int(return_line.quantite_stock)
                        for return_link, return_line in return_rows} if movements else {})
                    for movement_id, layer_id in link_by_movement.items():
                        movement = movement_by_id.get(movement_id)
                        quantity = return_quantity_by_move.get(movement_id)
                        if (movement is not None and quantity is not None
                                and movement.type == "RETOUR_FOURNISSEUR"
                                and int(movement.delta_physique) == -quantity):
                            direct = direct_by_move[movement_id]
                            if layer_id not in direct:
                                direct[layer_id] = {"couche_id": str(layer_id), "quantite": 0,
                                    "methode_provenance": "EXPLICITE"}
                            direct[layer_id]["quantite"] += quantity
                    transfer_rows = list(self.s.scalars(select(MouvementTransfertProvenanceModel).where(
                        MouvementTransfertProvenanceModel.organisation_id == organisation_id,
                        MouvementTransfertProvenanceModel.site_destination_id == site_id,
                        MouvementTransfertProvenanceModel.type_evenement == "DESTINATION",
                        MouvementTransfertProvenanceModel.mouvement_destination_id.in_(movement_ids or [UUID(int=0)]),
                        MouvementTransfertProvenanceModel.couche_id.is_not(None),
                        MouvementTransfertProvenanceModel.statut_provenance == "TRACE",
                    )))
                    for event in transfer_rows:
                        movement = movement_by_id.get(event.mouvement_destination_id)
                        if (movement is None or movement.type != "TRANSFERT_ENTREE"
                                or int(movement.delta_physique) != int(event.quantite)):
                            invalid_moves.add(event.mouvement_destination_id)
                            continue
                        direct = direct_by_move[event.mouvement_destination_id]
                        if event.couche_id not in direct:
                            direct[event.couche_id] = {"couche_id": str(event.couche_id),
                                "quantite": 0, "methode_provenance": "EXPLICITE"}
                        direct[event.couche_id]["quantite"] += int(event.quantite)
                    release_rows = list(self.s.scalars(select(RetourClientCoucheProvenanceModel).where(
                        RetourClientCoucheProvenanceModel.organisation_id == organisation_id,
                        RetourClientCoucheProvenanceModel.site_id == site_id,
                        RetourClientCoucheProvenanceModel.mouvement_id.in_(movement_ids or [UUID(int=0)]),
                    )))
                    for event in release_rows:
                        movement = movement_by_id.get(event.mouvement_id)
                        if (event.statut != "TRACE" or event.couche_id is None or movement is None
                                or movement.type != "RETOUR_LIBERE"
                                or int(movement.delta_physique) != int(event.quantite)):
                            invalid_moves.add(event.mouvement_id)
                            continue
                        direct = direct_by_move[event.mouvement_id]
                        if event.couche_id not in direct:
                            direct[event.couche_id] = {"couche_id": str(event.couche_id),
                                "quantite": 0, "methode_provenance": "EXPLICITE"}
                        direct[event.couche_id]["quantite"] += int(event.quantite)

                    acquisition_move_ids = {row.mouvement_id for row in lot_links}
                    trace_events = []
                    for move in movements:
                        delta = int(move.delta_physique)
                        if not delta:
                            continue
                        event = {"mouvement_id": str(move.id), "type": move.type,
                                 "delta_physique": delta,
                                 "entree_acquisition": move.id in acquisition_move_ids}
                        if move.id in acquisition_move_ids:
                            event["couche_id"] = str(link_by_movement[move.id])
                        else:
                            active = active_by_move.get(move.id, {})
                            direct = direct_by_move.get(move.id, {})
                            active_quantities = {key: value["quantite"] for key, value in active.items()}
                            direct_quantities = {key: value["quantite"] for key, value in direct.items()}
                            if (move.id in invalid_moves or (active and direct
                                    and active_quantities != direct_quantities)):
                                # An intentionally invalid sentinel lets the pure
                                # diagnostic surface this movement as unattributable.
                                event["affectations_persisted"] = [{"couche_id": "!incoherente!",
                                    "quantite": abs(delta), "methode_provenance": "EXPLICITE"}]
                            else:
                                resolved = active or direct
                                event["affectations_persisted"] = [resolved[key]
                                    for key in sorted(resolved, key=str)]
                        trace_events.append(event)
                    # An unlinked positive adjustment/transfer/legacy receipt could be
                    # competing inventory; in that case a singleton layer is insufficient.
                    has_unlinked_inbound = any(
                        event["delta_physique"] > 0 and not event.get("entree_acquisition")
                        and not event.get("affectations_persisted")
                        and event["type"].upper() not in {"RETOUR_LIBERE"}
                        for event in trace_events
                    )
                    traceability = diagnostiquer_tracabilite_lot(
                        couches=[{"couche_id": str(layer.id_couche),
                                  "quantite_initiale": initial_by_layer.get(layer.id_couche)}
                                 for layer in layers_for_lot],
                        mouvements=trace_events,
                        stock_physique_courant=sum(int(balance.physique) for balance in balances),
                        autoriser_couche_unique=not has_unlinked_inbound,
                    )
                    movement_types = {}
                    for movement in movements:
                        bucket = movement_types.setdefault(movement.type, {"type": movement.type,
                            "delta_physique": 0, "sorties_physiques": 0, "entrees_physiques": 0})
                        delta = int(movement.delta_physique)
                        bucket["delta_physique"] += delta
                        bucket["sorties_physiques"] += max(0, -delta)
                        bucket["entrees_physiques"] += max(0, delta)
                    physical_out = sum(max(0, -int(move.delta_physique)) for move in movements)
                    transferred_out = sum(max(0, -int(move.delta_physique)) for move in movements
                        if "TRANSFERT" in str(move.type).upper() or "TRANSFER" in str(move.type).upper()
                        or "TRANSFERT" in str(move.origine).upper() or "TRANSFER" in str(move.origine).upper())
                    movement_link = self.s.scalar(select(CoucheAcquisitionMouvementModel).where(
                        CoucheAcquisitionMouvementModel.organisation_id == organisation_id,
                        CoucheAcquisitionMouvementModel.detail_reception_id == detail.id_detail,
                    ))
                    layer = self.s.get(CoucheAcquisitionModel, movement_link.couche_id) if movement_link else None
                    correction = None
                    if layer:
                        correction = self.s.scalar(select(CorrectionCoucheAcquisitionModel).where(
                            CorrectionCoucheAcquisitionModel.organisation_id == organisation_id,
                            CorrectionCoucheAcquisitionModel.couche_id == layer.id_couche,
                        ).order_by(CorrectionCoucheAcquisitionModel.revision.desc()).limit(1))
                    cost_effective = None
                    if correction:
                        cost_effective = {"statut_cout": correction.statut_cout,
                            "prix_unitaire_source": correction.prix_unitaire_source,
                            "devise": correction.devise, "base_prix": correction.base_prix,
                            "provenance": {"type": correction.type_correction,
                                "revision": correction.revision, "justification": correction.justification,
                                "correction_id": str(correction.id_correction)}}
                    elif layer:
                        cost_effective = {"statut_cout": layer.statut_cout,
                            "prix_unitaire_source": layer.prix_unitaire_source, "devise": layer.devise,
                            "base_prix": layer.base_prix, "provenance": layer.provenance}
                    returned = sum(int(row.quantite_stock) for row in self.s.scalars(
                        select(LigneRetourFournisseurModel).join(
                            RetourFournisseurModel,
                            (RetourFournisseurModel.id_retour == LigneRetourFournisseurModel.retour_id)
                            & (RetourFournisseurModel.organisation_id == LigneRetourFournisseurModel.organisation_id),
                        ).where(
                            LigneRetourFournisseurModel.organisation_id == organisation_id,
                            LigneRetourFournisseurModel.site_id == site_id,
                            LigneRetourFournisseurModel.detail_reception_id == detail.id_detail,
                            RetourFournisseurModel.statut.in_(("CONFIRME_PHYSIQUEMENT", "ACCEPTE", "REFUSE", "CLOTURE")),
                        )))

                    invoice = self._invoice_for_detail(organisation_id, site_id, bon.id_bon, receipt.id_ligne_reception)
                    lots.append({"detail_reception_id": detail.id_detail, "reception_id": bon.id_bon,
                        "ligne_reception_id": receipt.id_ligne_reception, "lot_id": detail.lot_id,
                        "mouvement_id": detail.mouvement_id, "quantite_stock": detail.quantite_acceptee_stock,
                        "quantite_payante_commande": detail.quantite_payante_commande,
                        "quantite_gratuite_commande": detail.quantite_gratuite_commande,
                        "quantite_payante_stock": detail.quantite_payante_stock,
                        "quantite_gratuite_stock": detail.quantite_gratuite_stock,
                        "etat_ventilation": ("VENTILATION_INCONNUE"
                            if any(value is None for value in (detail.quantite_payante_commande,
                                detail.quantite_gratuite_commande, detail.quantite_payante_stock,
                                detail.quantite_gratuite_stock)) else "VENTILATION_CONNUE"),
                        "quantite_payante_recue": receipt.acceptee_payante,
                        "quantite_gratuite_recue": receipt.acceptee_gratuite,
                        "unite_stock": detail.unite_stock, "numero_lot": lot.numero if lot else None,
                        "couche_cout_p3_id": layer.id_couche if layer else None,
                        "quantite_initiale_couche": layer.quantite_stock if layer else detail.quantite_acceptee_stock,
                        "quantite_payante_couche": layer.quantite_payante if layer else None,
                        "quantite_gratuite_couche": layer.quantite_gratuite if layer else None,
                        "quantite_stock_actuelle_lot_site": sum(int(balance.physique) for balance in balances),
                        "sorties_physiques_lot_site": physical_out,
                        "quantite_transferee_sortie_lot_site": transferred_out,
                        "mouvements_stock_par_type": [movement_types[k] for k in sorted(movement_types)],
                        "diagnostic_tracabilite_couches": traceability,
                        "cout_p3_effectif": cost_effective, "quantite_retournee_stock": returned,
                        "facture": invoice})
            normalized.append({"commande_id": order.id_commande, "reference_commande": order.reference,
                "ligne_commande_id": line.id_ligne, "produit_id": product.id_produit, "produit": product.nom,
                "conditionnement": pack.libelle, "prix_unitaire_p6": line.prix_unitaire,
                "devise_p6": line.devise or order.devise, "base_prix": line.base_prix_snapshot or "NON_PRECISEE",
                "montant_ligne_p6": line.montant_ligne,
                "quantite_payante_commandee": line.quantite,
                "quantite_gratuite_commandee": (line.quantite_gratuite_acceptee_snapshot
                    if line.quantite_gratuite_acceptee_snapshot is not None else line.quantite_ug_attendue or 0),
                "statut_cout_p3": None, "quantite_payante_recue": received_paid,
                "quantite_gratuite_recue": received_free, "lots": lots,
                "frais": fees_by_line.get(str(line.id_ligne), []),
                "motifs_blocage": line_blockers + fee_projection_blockers})
        projection = projeter_couts_reception(normalized)
        self._attach_layer_correction_simulations(projection)
        projection = AcquisitionCostCorrectionPlanReadService(self.s).enrichir(
            projection=projection, organisation_id=organisation_id,
            site_id=site_id, dossier_id=dossier_id, actor_id=actor_id,
        )
        projection["dossier_id"] = str(dossier_id)
        projection["devise_totaux"] = self._totaux_par_devise(projection["items"])
        projection["limites"] = [
            "Les réceptions antérieures à la ventilation P7 par lot restent VENTILATION_INCONNUE et ne sont pas attribuées aux lots par hypothèse.",
            "Les conversions P1 de frais dans une autre devise sont conservées comme preuve mais ne sont pas appliquées à ce total sans lien de conversion explicite au détail.",
            "L'imputation des lots déjà vendus ou transférés et l'effet financier des retours restent à arbitrer.",
            "La simulation P8 existante ne porte pas d'étiquette validée d'incorporabilité fiscale; les frais restent candidats provisoires.",
        ]
        return projection

    @staticmethod
    def _attach_layer_correction_simulations(projection):
        """Adds a read-only, layer-wide allocation of a qualified P8 delta."""
        from collections import defaultdict
        groups = defaultdict(list)
        for item in projection.get("items", []):
            layer_id = item.get("couche_cout_p3_id")
            if layer_id:
                groups[str(layer_id)].append(item)
        for layer_id, items in groups.items():
            # Several receipt details may share a lot; the per-lot stock ledger
            # is identical in those rows and must be counted only once.
            diagnostics_by_lot = {}
            for item in items:
                diagnostics_by_lot.setdefault(str(item.get("lot_id")), item.get("diagnostic_couche_p3", {}))
            diagnostics = list(diagnostics_by_lot.values())
            sublayers = []
            for diagnostic in diagnostics:
                trace = diagnostic.get("tracabilite_couches") or {}
                sublayers.extend(row for row in trace.get("couches", [])
                                 if str(row.get("couche_id")) == layer_id)
            statuses = {row.get("statut") for row in sublayers}
            status = ("TRACE" if sublayers and statuses == {"TRACE"} else
                      "PARTIEL" if any(row.get("mouvements_attribues") for row in sublayers)
                      or any(row.get("mouvements_non_attribuables") for row in sublayers)
                      else "INDETERMINE")
            categories = defaultdict(int)
            for row in sublayers:
                for key, value in row.get("quantites_tracees", {}).items():
                    categories[key] += int(value or 0)
            available_values = [row.get("quantite_disponible_attribuable") for row in sublayers]
            available = (sum(int(value) for value in available_values)
                         if status == "TRACE" and all(value is not None for value in available_values)
                         else None)
            initial_quantity = items[0].get("diagnostic_couche_p3", {}).get("quantite_recue_initiale")
            unassigned = sum(int(row.get("quantite_non_attribuable_lot_site") or 0) for row in sublayers)
            merged = {"couches": [{
                "couche_id": layer_id, "statut": status,
                "quantite_initiale": initial_quantity,
                "quantite_disponible_attribuable": available,
                "quantite_non_attribuable_lot_site": unassigned,
                "quantites_tracees": dict(categories),
            }]}
            qualified = all(bool(diagnostic.get("cout_p8_qualifie")) for diagnostic in diagnostics)
            currencies = {item.get("devise") for item in items}
            bases = {item.get("base_prix") for item in items}
            proposed_values = [item.get("cout_total_previsionnel") for item in items]
            effective_prices = {diag.get("cout_historique", {}).get("prix_unitaire") for diag in diagnostics}
            paid_quantities = {item.get("quantite_payante_couche") for item in items}
            can_simulate = (len(currencies) == 1 and None not in currencies and len(bases) == 1
                and None not in bases and len(effective_prices) == 1 and None not in effective_prices
                and len(paid_quantities) == 1 and None not in paid_quantities
                and all(value is not None for value in proposed_values))
            if can_simulate:
                effective_total = Decimal(str(next(iter(effective_prices)))) * Decimal(str(next(iter(paid_quantities))))
                proposed_total = sum((Decimal(str(value)) for value in proposed_values), Decimal(0))
                simulation = simuler_correction_couche(
                    diagnostic=merged, couche_id=layer_id,
                    valeur_p3_effective=effective_total, valeur_p8_proposee=proposed_total,
                    devise=next(iter(currencies)), p8_qualifie=qualified,
                )
                simulation["origine_documentaire"] = [{
                    "reception_id": item.get("reception_id"),
                    "ligne_reception_id": item.get("ligne_reception_id"),
                    "detail_reception_id": item.get("detail_reception_id"),
                    "reference_facture": item.get("reference_facture"),
                    "frais_sources": item.get("frais_sources", []),
                } for item in items]
            else:
                simulation = {
                    "couche_id": layer_id, "statut_tracabilite": status,
                    "valeur_p3_originale": None, "valeur_p8_proposee": None,
                    "ecart_total_propose": None, "devise": None,
                    "calcul_monetaire_definitif": False, "p8_qualifie": False,
                    "bloquants": ["DONNEES_COUCHE_OU_COUT_P8_INCOMPLETES_OU_INCOMPARABLES"],
                }
            for diagnostic in diagnostics:
                diagnostic["simulation_correction"] = simulation

    def _converted_fee_shares(self, fee, shares, *, organisation_id, site_id, dossier_id):
        """Applique seulement un snapshot déjà lié à la version courante du frais."""
        if not shares:
            return None
        root = self.s.scalar(select(FraisImportModel).where(
            FraisImportModel.id_frais == UUID(str(fee.get("frais_id"))),
            FraisImportModel.organisation_id == organisation_id,
            FraisImportModel.site_id == site_id,
            FraisImportModel.dossier_id == dossier_id,
        ))
        if root is None:
            return None
        version = self.s.scalar(select(VersionFraisImportModel).where(
            VersionFraisImportModel.frais_id == root.id_frais,
            VersionFraisImportModel.organisation_id == organisation_id,
            VersionFraisImportModel.site_id == site_id,
            VersionFraisImportModel.dossier_id == dossier_id,
        ).order_by(VersionFraisImportModel.revision.desc()).limit(1))
        if version is None:
            return None
        link = self.s.scalar(select(ConversionFraisImportModel).where(
            ConversionFraisImportModel.id_version == version.id_version,
            ConversionFraisImportModel.organisation_id == organisation_id,
            ConversionFraisImportModel.site_id == site_id,
            ConversionFraisImportModel.dossier_id == dossier_id,
            ConversionFraisImportModel.frais_id == root.id_frais,
        ))
        if link is None:
            return None
        snapshot = self.s.scalar(select(SnapshotConversionModel).where(
            SnapshotConversionModel.id == link.snapshot_conversion_id,
            SnapshotConversionModel.organisation_id == organisation_id,
            SnapshotConversionModel.devise_source == version.devise,
            SnapshotConversionModel.montant_original == version.montant,
            SnapshotConversionModel.date_valeur == version.date_frais,
            SnapshotConversionModel.finalite == "VALIDATION",
        ))
        if snapshot is None or any(row.get("devise_commande") != snapshot.devise_cible for row in shares):
            return None
        source_weights = []
        from decimal import Decimal
        for row in shares:
            amount = Decimal(str(row.get("frais_direct") or 0)) + Decimal(str(row.get("part_frais_communs") or 0))
            if amount <= 0:
                return None
            source_weights.append((str(row["ligne_commande_id"]), amount))
        try:
            amounts = repartir_montant(snapshot.montant_converti, source_weights)
        except ValueError:
            return None
        evidence = {"snapshot_id": str(snapshot.id), "devise_source": snapshot.devise_source,
            "devise_cible": snapshot.devise_cible, "montant_source": str(snapshot.montant_original),
            "montant_converti": str(snapshot.montant_converti), "taux": str(snapshot.taux),
            "source": snapshot.source_taux, "date_valeur": snapshot.date_valeur.isoformat()}
        return {"devise_cible": snapshot.devise_cible, "preuve": evidence,
                **{key: amounts[key] for key, _ in source_weights}}

    def _invoice_for_detail(self, org, site, bon_id, receipt_line_id):
        roots = list(self.s.scalars(select(FactureFournisseurModel).where(
            FactureFournisseurModel.organisation_id == org,
            FactureFournisseurModel.site_id == site,
        )))
        eligible = []
        for root in roots:
            version = self.s.scalar(select(VersionFactureFournisseurModel).where(
                VersionFactureFournisseurModel.facture_id == root.id_facture,
                VersionFactureFournisseurModel.organisation_id == org,
                VersionFactureFournisseurModel.site_id == site,
                VersionFactureFournisseurModel.fournisseur_id == root.fournisseur_id,
            ).order_by(VersionFactureFournisseurModel.revision.desc()).limit(1))
            if version is None or version.statut not in ("ENREGISTREE", "RAPPROCHEE"):
                continue
            lines = list(self.s.scalars(select(LigneFactureFournisseurModel).where(
                LigneFactureFournisseurModel.version_id == version.id_version,
                LigneFactureFournisseurModel.facture_id == root.id_facture,
                LigneFactureFournisseurModel.organisation_id == org,
                LigneFactureFournisseurModel.site_id == site,
                LigneFactureFournisseurModel.bon_reception_id == bon_id,
                LigneFactureFournisseurModel.ligne_reception_id == receipt_line_id,
            )))
            eligible.extend((root, version, line) for line in lines)
        if len(eligible) != 1:
            return {"ambiguous": len(eligible) > 1} if eligible else None
        root, version, line = eligible[0]
        return {"facture_id": str(root.id_facture),
            "version_id": str(version.id_version), "ligne_facture_id": str(line.id_ligne_facture),
            "reference": root.reference_fournisseur,
            "statut": version.statut, "revision": version.revision,
            "conditions_fiscales_documentees": bool(version.conditions_fiscales),
            "quantite_payante": line.quantite_payante, "quantite_gratuite": line.quantite_gratuite,
            "prix_unitaire": str(line.prix_unitaire) if line.prix_unitaire is not None else None,
            "montant_ligne": str(line.montant_ligne) if line.montant_ligne is not None else None,
            "devise": line.devise, "base_prix": line.base_prix}

    @staticmethod
    def _totaux_par_devise(items):
        from decimal import Decimal
        totals = {}
        for item in items:
            currency = item.get("devise") or "INCONNUE"
            bucket = totals.setdefault(currency, {"valeur_achat": Decimal(0), "frais_candidats": Decimal(0), "cout_total_previsionnel": Decimal(0), "lignes_non_valorisables": 0})
            for field, target in (("valeur_achat_allouee", "valeur_achat"), ("cout_total_previsionnel", "cout_total_previsionnel")):
                if item.get(field) is not None:
                    bucket[target] += Decimal(item[field])
            for fee_currency, amount in (item.get("frais_par_devise") or {}).items():
                fee_bucket = totals.setdefault(fee_currency, {"valeur_achat": Decimal(0), "frais_candidats": Decimal(0), "cout_total_previsionnel": Decimal(0), "lignes_non_valorisables": 0})
                fee_bucket["frais_candidats"] += Decimal(amount)
            if item.get("statut_calcul") == "NON_VALORISABLE":
                bucket["lignes_non_valorisables"] += 1
        return {currency: {key: str(value) if isinstance(value, Decimal) else value for key, value in bucket.items()}
                for currency, bucket in totals.items()}
