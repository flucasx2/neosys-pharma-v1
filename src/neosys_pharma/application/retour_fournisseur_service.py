"""P7 supplier-return workflow; P3 changes only on physical confirmation."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select

from neosys_pharma.domain.retour_fournisseur import (
    MOTIFS, REGULARISATIONS, RetourInvalide, next_status, remaining, stock_quantity,
    validate_return_allocation,
)
from neosys_pharma.domain.supplier_return_cost_simulation import (
    derniere_version_facture, diagnostic_cloture_retour,
    simuler_ligne_retour, simuler_regularisations,
)
from neosys_pharma.domain.retour_fournisseur_affectations import (
    AllocationInvalide, enrichir_simulation_ligne, resumer_affectations,
    valider_affectation,
)
from neosys_pharma.infrastructure.commandes_fournisseur_models import CommandeFournisseurModel, LigneCommandeFournisseurModel
from neosys_pharma.infrastructure.facture_fournisseur_models import (
    FactureFournisseurModel, LigneFactureFournisseurModel,
    VersionFactureFournisseurModel,
)
from neosys_pharma.infrastructure.acquisition_cost_models import (
    AffectationCoucheMouvementModel, CorrectionCoucheAcquisitionModel,
    CoucheAcquisitionModel,
)
from neosys_pharma.infrastructure.import_frais_models import (
    CibleVentilationFraisImportModel, FraisImportModel,
    QualificationFraisImportModel, VersionFraisImportModel,
)
from neosys_pharma.infrastructure.reception_models import BonReceptionModel, DetailLotReceptionModel, LigneBonReceptionModel
from neosys_pharma.infrastructure.retours_fournisseur_models import (
    AffectationRegularisationRetourModel, EvenementRetourFournisseurModel,
    LigneRetourFournisseurModel, MouvementRetourFournisseurModel,
    JustificatifRetourFournisseurModel, RegularisationRetourFournisseurModel, RetourFournisseurModel,
)
from neosys_pharma.infrastructure.stock_models import LotModel, MouvementStockModel, StockEmplacementModel


def _uuid(value):
    return value if isinstance(value, UUID) else UUID(str(value))


def _fingerprint(value):
    return hashlib.sha256(json.dumps(jsonable_encoder(value), sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


class RetourFournisseurError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class RetourFournisseurService:
    """Transaction/idempotency host is P3 StockService.operation()."""
    def __init__(self, session, stock, organisation_id, site_id, actor_id, authorize):
        self.s, self.stock = session, stock
        self.org, self.site, self.actor = _uuid(organisation_id), _uuid(site_id), _uuid(actor_id)
        self.authorize = authorize

    def _allowed(self, permission):
        self.authorize(permission, self.site, None)

    def _header(self, key, lock=False):
        query = select(RetourFournisseurModel).where(
            RetourFournisseurModel.id_retour == _uuid(key),
            RetourFournisseurModel.organisation_id == self.org,
            RetourFournisseurModel.site_id == self.site,
        )
        if lock:
            query = query.with_for_update()
        row = self.s.scalar(query)
        if row is None:
            raise RetourFournisseurError("RETOUR_INTROUVABLE", "Retour fournisseur introuvable dans le site autorisé.")
        return row

    def _event(self, row, action, before, after, key, details):
        self.s.add(EvenementRetourFournisseurModel(
            organisation_id=self.org, site_id=self.site, fournisseur_id=row.fournisseur_id,
            retour_id=row.id_retour, action=action, avant=before, apres=after,
            acteur_id=self.actor, cle_idempotence=str(key), details=jsonable_encoder(details or {}),
        ))

    def creer(self, *, commande_id, reference, cle_idempotence, lignes, dossier_id=None, motif_general=None):
        self._allowed("retour_fournisseur.creer")
        command_id, key = _uuid(commande_id), _uuid(cle_idempotence)
        if not reference.strip() or len(reference.strip()) > 80 or not lignes:
            raise RetourFournisseurError("DONNEES_RETOUR_INVALIDES", "Référence et au moins une ligne sont obligatoires.")
        payload = {"commande": str(command_id), "reference": reference.strip(), "dossier": str(dossier_id) if dossier_id else None,
                   "lignes": lignes, "motif": motif_general}
        command = self.s.scalar(select(CommandeFournisseurModel).where(
            CommandeFournisseurModel.id_commande == command_id,
            CommandeFournisseurModel.organisation_id == self.org,
            CommandeFournisseurModel.site_id == self.site,
        ))
        if command is None or command.statut != "TRANSMISE":
            raise RetourFournisseurError("COMMANDE_INELIGIBLE", "Le retour doit provenir d'une commande transmise du site autorisé.")
        if dossier_id is not None and command.mode_approvisionnement != "IMPORTATION":
            raise RetourFournisseurError("DOSSIER_INELIGIBLE", "Seule une commande en mode IMPORTATION peut rattacher ce retour à un dossier P8.")
        from neosys_pharma.infrastructure.import_dossier_models import DossierImportCommandeModel
        linked_dossier = None
        if dossier_id is not None or command.mode_approvisionnement == "IMPORTATION":
            link = self.s.scalar(select(DossierImportCommandeModel).where(
                DossierImportCommandeModel.organisation_id == self.org, DossierImportCommandeModel.site_id == self.site,
                DossierImportCommandeModel.commande_id == command_id, DossierImportCommandeModel.actif.is_(True)))
            linked_dossier = link.dossier_id if link else None
            if dossier_id is not None and (not link or link.dossier_id != _uuid(dossier_id)):
                raise RetourFournisseurError("DOSSIER_INELIGIBLE", "La commande n'est pas rattachée au dossier P8 indiqué.")
        line_ids = [_uuid(item["detail_reception_id"]) for item in lignes]
        if len(line_ids) != len(set(line_ids)):
            raise RetourFournisseurError("LIGNE_DUPLIQUEE", "Une ligne de réception ne peut apparaître deux fois dans le retour.")

        def action():
            locked = self.s.scalar(select(CommandeFournisseurModel).where(
                CommandeFournisseurModel.id_commande == command_id,
                CommandeFournisseurModel.organisation_id == self.org,
                CommandeFournisseurModel.site_id == self.site).with_for_update())
            if not locked or locked.statut != "TRANSMISE":
                raise RetourFournisseurError("COMMANDE_INELIGIBLE", "La commande n'est plus éligible au retour.")
            order_lines = {row.id_ligne: row for row in self.s.scalars(select(LigneCommandeFournisseurModel).where(
                LigneCommandeFournisseurModel.commande_id == command_id,
                LigneCommandeFournisseurModel.organisation_id == self.org).with_for_update())}
            header = RetourFournisseurModel(
                organisation_id=self.org, site_id=self.site, fournisseur_id=locked.fournisseur_id,
                commande_id=command_id, dossier_id=linked_dossier,
                mode_approvisionnement=locked.mode_approvisionnement, reference=reference.strip(),
                statut="BROUILLON", cle_idempotence=str(key), cree_par=self.actor,
                motif_general=motif_general.strip() if motif_general else None,
            )
            self.s.add(header); self.s.flush()
            for item in lignes:
                detail_id = _uuid(item["detail_reception_id"])
                detail = self.s.scalar(select(DetailLotReceptionModel).where(
                    DetailLotReceptionModel.id_detail == detail_id,
                    DetailLotReceptionModel.organisation_id == self.org,
                    DetailLotReceptionModel.site_id == self.site).with_for_update())
                if not detail:
                    raise RetourFournisseurError("RECEPTION_INTROUVABLE", "Ligne de réception absente du périmètre autorisé.")
                receipt = self.s.scalar(select(BonReceptionModel).where(
                    BonReceptionModel.id_bon == detail.bon_id, BonReceptionModel.organisation_id == self.org,
                    BonReceptionModel.site_id == self.site, BonReceptionModel.statut == "CONFIRME"))
                receipt_line = self.s.scalar(select(LigneBonReceptionModel).where(
                    LigneBonReceptionModel.id_ligne_reception == detail.ligne_reception_id,
                    LigneBonReceptionModel.organisation_id == self.org,
                    LigneBonReceptionModel.bon_id == detail.bon_id).with_for_update())
                if not receipt or receipt.commande_id != command_id or not receipt_line:
                    raise RetourFournisseurError("RECEPTION_NON_CONFIRME", "La ligne source ne provient pas d'une réception P7 confirmée de cette commande.")
                order_line = order_lines.get(receipt_line.ligne_commande_id)
                if not order_line:
                    raise RetourFournisseurError("LIGNE_COMMANDE_INVALIDE", "La ligne de réception ne correspond pas à la commande P6.")
                paid, free = item.get("quantite_payante", 0), item.get("quantite_gratuite", 0)
                try:
                    stock_qty = stock_quantity(paid, free, detail.facteur_numerateur, detail.facteur_denominateur)
                    reason = item["motif"]
                    if reason not in MOTIFS or (reason == "AUTRE" and not str(item.get("motif_detail", "")).strip()):
                        raise RetourInvalide("Motif de retour invalide ou non documenté.")
                except (RetourInvalide, KeyError) as exc:
                    raise RetourFournisseurError("QUANTITE_OU_MOTIF_INVALIDE", str(exc)) from exc
                prior_query = select(LigneRetourFournisseurModel).join(
                    RetourFournisseurModel, RetourFournisseurModel.id_retour == LigneRetourFournisseurModel.retour_id
                ).join(DetailLotReceptionModel, DetailLotReceptionModel.id_detail == LigneRetourFournisseurModel.detail_reception_id).where(
                    LigneRetourFournisseurModel.organisation_id == self.org,
                    LigneRetourFournisseurModel.site_id == self.site,
                    DetailLotReceptionModel.ligne_reception_id == receipt_line.id_ligne_reception,
                    RetourFournisseurModel.organisation_id == self.org,
                    RetourFournisseurModel.site_id == self.site,
                    RetourFournisseurModel.statut != "ANNULE")
                earlier = list(self.s.scalars(prior_query))
                prior_paid = sum(x.quantite_payante for x in earlier)
                prior_free = sum(x.quantite_gratuite for x in earlier)
                prior_lot_stock = sum(x.quantite_stock for x in earlier if x.detail_reception_id == detail_id)
                try:
                    validate_return_allocation(paid=paid, free=free,
                        received_paid=receipt_line.acceptee_payante, received_free=receipt_line.acceptee_gratuite,
                        already_paid=prior_paid, already_free=prior_free, stock_qty=stock_qty,
                        received_stock=detail.quantite_acceptee_stock, already_returned_stock=prior_lot_stock)
                except RetourInvalide as exc:
                    raise RetourFournisseurError("QUANTITE_RETOUR_EXCEDENTAIRE", str(exc)) from exc
                self.s.add(LigneRetourFournisseurModel(
                    organisation_id=self.org, site_id=self.site, fournisseur_id=locked.fournisseur_id,
                    retour_id=header.id_retour, bon_reception_id=detail.bon_id, detail_reception_id=detail_id,
                    ligne_commande_id=order_line.id_ligne, lot_id=detail.lot_id,
                    quantite_payante=paid, quantite_gratuite=free, quantite_stock=stock_qty,
                    facteur_numerateur=detail.facteur_numerateur, facteur_denominateur=detail.facteur_denominateur,
                    motif=reason, motif_detail=item.get("motif_detail"),
                ))
            self._event(header, "CREATION", None, "BROUILLON", key, payload)
            self.s.flush()
            return self._detail(header.id_retour)
        return self.stock.operation(key, "P7:RETOUR_CREE", payload, action)

    def detail(self, key):
        self._allowed("retour_fournisseur.consulter")
        return self._detail(key)

    def _detail(self, key):
        row = self._header(key)
        lines = []
        for line in self.s.scalars(select(LigneRetourFournisseurModel).where(
                LigneRetourFournisseurModel.retour_id == row.id_retour,
                LigneRetourFournisseurModel.organisation_id == self.org).order_by(LigneRetourFournisseurModel.id_ligne_retour)):
            detail = self.s.get(DetailLotReceptionModel, line.detail_reception_id)
            lot = self.s.get(LotModel, line.lot_id)
            line_payload = {"id": str(line.id_ligne_retour), "detail_reception_id": str(line.detail_reception_id),
                          "bon_reception_id": str(line.bon_reception_id), "ligne_commande_id": str(line.ligne_commande_id),
                          "lot_id": str(line.lot_id), "lot": lot.numero if lot else None,
                          "emplacement_id": str(detail.emplacement_id), "quantite_payante": line.quantite_payante,
                          "quantite_gratuite": line.quantite_gratuite, "quantite_stock": line.quantite_stock,
                          "motif": line.motif, "motif_detail": line.motif_detail}
            line_payload["simulation_cout"] = self._simuler_ligne_retour(row, line, detail, line_payload)
            lines.append(line_payload)
        events = list(self.s.scalars(select(EvenementRetourFournisseurModel).where(
            EvenementRetourFournisseurModel.retour_id == row.id_retour,
            EvenementRetourFournisseurModel.organisation_id == self.org).order_by(EvenementRetourFournisseurModel.cree_le)))
        regularisations = list(self.s.scalars(select(RegularisationRetourFournisseurModel).where(
            RegularisationRetourFournisseurModel.retour_id == row.id_retour,
            RegularisationRetourFournisseurModel.organisation_id == self.org).order_by(RegularisationRetourFournisseurModel.cree_le)))
        evidence = list(self.s.scalars(select(JustificatifRetourFournisseurModel).where(
            JustificatifRetourFournisseurModel.retour_id == row.id_retour,
            JustificatifRetourFournisseurModel.organisation_id == self.org,
            JustificatifRetourFournisseurModel.site_id == self.site).order_by(JustificatifRetourFournisseurModel.ajoute_le)))
        invoices_query = select(FactureFournisseurModel).join(
            LigneFactureFournisseurModel, LigneFactureFournisseurModel.facture_id == FactureFournisseurModel.id_facture
        ).where(FactureFournisseurModel.organisation_id == self.org,
                FactureFournisseurModel.site_id == self.site,
                FactureFournisseurModel.fournisseur_id == row.fournisseur_id,
                LigneFactureFournisseurModel.commande_id == row.commande_id)
        if row.dossier_id:
            invoices_query = invoices_query.where(FactureFournisseurModel.dossier_id == row.dossier_id)
        invoices = list(self.s.scalars(invoices_query.distinct().order_by(FactureFournisseurModel.date_facture)))
        regularisation_payload = [{"id": str(x.id_regularisation), "type": x.type_regularisation,
                                     "regularisation_origine_id": str(x.regularisation_origine_id) if x.regularisation_origine_id else None,
                                     "facture_id": str(x.facture_id) if x.facture_id else None,
                                     "reference_document": x.reference_document, "montant": str(x.montant) if x.montant is not None else None,
                                     "devise": x.devise, "motif": x.motif, "justificatif": x.justificatif,
                                     "cree_par": str(x.cree_par), "cree_le": x.cree_le.isoformat()} for x in regularisations]
        allocation_rows = list(self.s.scalars(select(AffectationRegularisationRetourModel).where(
            AffectationRegularisationRetourModel.retour_id == row.id_retour,
            AffectationRegularisationRetourModel.organisation_id == self.org,
            AffectationRegularisationRetourModel.site_id == self.site,
        ).order_by(AffectationRegularisationRetourModel.cree_le, AffectationRegularisationRetourModel.id_affectation)))
        allocation_payload = []
        line_by_id = {line["id"]: line for line in lines}
        evidence_by_id = {str(item.id_justificatif): item.nom_fichier for item in evidence}
        for item in allocation_rows:
            line_payload = line_by_id.get(str(item.ligne_retour_id), {})
            invoice_evidence = (line_payload.get("simulation_cout") or {}).get("factures", [])
            allocation_payload.append({
                "id_affectation": str(item.id_affectation), "type_evenement": item.type_evenement,
                "nature_snapshot": item.nature_snapshot,
                "affectation_origine_id": str(item.affectation_origine_id) if item.affectation_origine_id else None,
                "ligne_retour_id": str(item.ligne_retour_id), "regularisation_id": str(item.regularisation_id),
                "montant": str(item.montant) if item.montant is not None else None,
                "devise": item.devise, "quantite_payante": item.quantite_payante,
                "quantite_gratuite": item.quantite_gratuite,
                "facture_id": str(item.facture_id) if item.facture_id else None,
                "facture_exacte": any(inv.get("facture_id") == str(item.facture_id)
                                       and inv.get("exact_receipt_match")
                                       and inv.get("statut") not in {"ANNULEE", "CONTESTEE"}
                                       for inv in invoice_evidence) if item.facture_id else False,
                "justificatif_id": str(item.justificatif_id) if item.justificatif_id else None,
                "justificatif_nom": evidence_by_id.get(str(item.justificatif_id)) if item.justificatif_id else None,
                "reference_document": item.reference_document,
                "chevauchement_justifie": item.chevauchement_justifie,
                "motif": item.motif, "acteur_id": str(item.acteur_id), "cree_le": item.cree_le.isoformat(),
            })
        allocation_summary = resumer_affectations(
            events=allocation_payload, regularisations=regularisation_payload, lines=lines,
        )
        for line_payload in lines:
            line_summary = allocation_summary["lignes"].get(line_payload["id"], {})
            line_payload["affectations_regularisation"] = line_summary
            line_payload["simulation_cout"] = enrichir_simulation_ligne(
                line_payload["simulation_cout"], line_summary=line_summary,
            )
        return {"id": str(row.id_retour), "reference": row.reference, "statut": row.statut,
                "revision": row.revision, "organisation_id": str(row.organisation_id), "site_id": str(row.site_id),
                "fournisseur_id": str(row.fournisseur_id), "commande_id": str(row.commande_id),
                "dossier_id": str(row.dossier_id) if row.dossier_id else None,
                "mode_approvisionnement": row.mode_approvisionnement, "cree_le": row.cree_le.isoformat(),
                "cree_par": str(row.cree_par), "motif_general": row.motif_general, "lignes": lines,
                "evenements": [{"action": e.action, "avant": e.avant, "apres": e.apres,
                                "acteur_id": str(e.acteur_id), "cree_le": e.cree_le.isoformat(), "details": e.details} for e in events],
                "regularisations": regularisation_payload,
                "affectations_regularisation": allocation_payload,
                "simulation_financiere": {
                    "mention": "SIMULATION — AUCUNE CORRECTION P3 APPLIQUÉE",
                    "decision_fournisseur": row.statut if row.statut in {"ACCEPTE", "REFUSE"} else "NON_RENSEIGNEE",
                    "regularisations": simuler_regularisations(regularisation_payload),
                    "affectations": allocation_summary,
                    "diagnostic_cloture": diagnostic_cloture_retour(
                        statut_retour=row.statut,
                        lines=[line.get("simulation_cout", {}) for line in lines],
                        regularisations=simuler_regularisations(regularisation_payload),
                    ),
                    "correction_p3_appliquee": False,
                    "mouvement_physique_cree_par_simulation": False,
                },
                "justificatifs": [{"id": str(x.id_justificatif), "nom_fichier": x.nom_fichier,
                                   "media_type": x.media_type, "taille_octets": x.taille_octets,
                                   "sha256": x.sha256, "ajoute_par": str(x.ajoute_par),
                                   "ajoute_le": x.ajoute_le.isoformat()} for x in evidence],
                "factures_p7_liees": [{"id": str(x.id_facture), "reference_fournisseur": x.reference_fournisseur,
                                       "date_facture": x.date_facture.isoformat(), "dossier_id": str(x.dossier_id) if x.dossier_id else None}
                                      for x in invoices]}

    def _simuler_ligne_retour(self, retour, line, detail, line_payload):
        """Read P3/P7/P8 evidence for a return line; never writes or locks rows."""
        movement_link = self.s.scalar(select(MouvementRetourFournisseurModel).where(
            MouvementRetourFournisseurModel.ligne_retour_id == line.id_ligne_retour,
            MouvementRetourFournisseurModel.retour_id == retour.id_retour,
            MouvementRetourFournisseurModel.organisation_id == self.org,
            MouvementRetourFournisseurModel.site_id == self.site,
        ))
        movement_payload = None
        if movement_link is not None:
            movement = self.s.scalar(select(MouvementStockModel).where(
                MouvementStockModel.id == movement_link.mouvement_id,
                MouvementStockModel.organisation_id == self.org,
            ))
            balance = self.s.scalar(select(StockEmplacementModel).where(
                StockEmplacementModel.id == movement.stock_id,
                StockEmplacementModel.organisation_id == self.org,
                StockEmplacementModel.site_id == self.site,
                StockEmplacementModel.lot_id == line.lot_id,
                StockEmplacementModel.emplacement_id == detail.emplacement_id,
            )) if movement is not None else None
            if movement is not None and balance is not None:
                movement_payload = {"type": movement.type, "delta_physique": movement.delta_physique}

        receipt_line = self.s.get(LigneBonReceptionModel, detail.ligne_reception_id)
        layer = self.s.scalar(select(CoucheAcquisitionModel).where(
            CoucheAcquisitionModel.ligne_reception_id == detail.ligne_reception_id,
            CoucheAcquisitionModel.organisation_id == self.org,
            CoucheAcquisitionModel.site_id == self.site,
        )) if receipt_line is not None else None
        layer_payload = None
        effective = None
        traced_out = 0
        fee_payload = []
        if layer is not None:
            corrections = list(self.s.scalars(select(CorrectionCoucheAcquisitionModel).where(
                CorrectionCoucheAcquisitionModel.couche_id == layer.id_couche,
                CorrectionCoucheAcquisitionModel.organisation_id == self.org,
            ).order_by(CorrectionCoucheAcquisitionModel.revision)))
            from neosys_pharma.domain.acquisition_cost_report import effective_cost_record
            effective = effective_cost_record(layer, corrections)
            layer_payload = {"id": layer.id_couche, "quantite_payante": layer.quantite_payante,
                             "quantite_gratuite": layer.quantite_gratuite,
                             "quantite_stock": layer.quantite_stock}
            assignments = list(self.s.scalars(select(AffectationCoucheMouvementModel).where(
                AffectationCoucheMouvementModel.couche_id == layer.id_couche,
                AffectationCoucheMouvementModel.organisation_id == self.org,
            ).order_by(AffectationCoucheMouvementModel.cree_le, AffectationCoucheMouvementModel.position)))
            assigned = {item.id_affectation: item for item in assignments if item.type_evenement == "AFFECTATION"}
            reversed_ids = {item.affectation_origine_id for item in assignments
                            if item.type_evenement == "CONTREPASSATION"}
            traced_out = sum(int(item.quantite) for item in assigned.values()
                             if item.id_affectation not in reversed_ids and item.sens == "SORTIE")
            fee_payload = self._frais_lies_couche(layer.id_couche, retour.dossier_id)

        invoice_rows = []
        query = select(LigneFactureFournisseurModel, VersionFactureFournisseurModel, FactureFournisseurModel).join(
            VersionFactureFournisseurModel,
            (VersionFactureFournisseurModel.id_version == LigneFactureFournisseurModel.version_id)
            & (VersionFactureFournisseurModel.organisation_id == LigneFactureFournisseurModel.organisation_id),
        ).join(FactureFournisseurModel,
            (FactureFournisseurModel.id_facture == LigneFactureFournisseurModel.facture_id)
            & (FactureFournisseurModel.organisation_id == LigneFactureFournisseurModel.organisation_id),
        ).where(
            LigneFactureFournisseurModel.organisation_id == self.org,
            LigneFactureFournisseurModel.site_id == self.site,
            LigneFactureFournisseurModel.fournisseur_id == retour.fournisseur_id,
            LigneFactureFournisseurModel.commande_id == retour.commande_id,
            LigneFactureFournisseurModel.ligne_commande_id == line.ligne_commande_id,
            FactureFournisseurModel.fournisseur_id == retour.fournisseur_id,
        )
        if retour.dossier_id is not None:
            query = query.where(FactureFournisseurModel.dossier_id == retour.dossier_id)
        rows = list(self.s.execute(query.order_by(FactureFournisseurModel.date_facture,
                                                   VersionFactureFournisseurModel.revision.desc())))
        latest_rows = derniere_version_facture([
            {"facture_id": invoice.id_facture, "revision": version.revision,
             "raw": (invoice_line, version, invoice)}
            for invoice_line, version, invoice in rows
        ])
        for item in latest_rows:
            invoice_line, version, invoice = item["raw"]
            invoice_rows.append({
                "facture_id": str(invoice.id_facture), "reference": invoice.reference_fournisseur,
                "revision": version.revision, "statut": version.statut,
                "devise": invoice_line.devise, "montant_ligne": str(invoice_line.montant_ligne) if invoice_line.montant_ligne is not None else None,
                "quantite_payante": invoice_line.quantite_payante,
                "quantite_gratuite": invoice_line.quantite_gratuite,
                "ligne_reception_id": str(invoice_line.ligne_reception_id) if invoice_line.ligne_reception_id else None,
                "exact_receipt_match": (
                    invoice_line.ligne_reception_id == detail.ligne_reception_id
                    and invoice_line.bon_reception_id == line.bon_reception_id
                ),
            })
        return simuler_ligne_retour(line=line_payload, movement=movement_payload,
                                    layer=layer_payload, effective_cost=effective,
                                    invoices=invoice_rows, fees=fee_payload,
                                    traced_out_quantity=traced_out)

    def _frais_lies_couche(self, layer_id, dossier_id):
        """Read P8 fee evidence explicitly targeted at this P3 layer only."""
        query = select(CibleVentilationFraisImportModel, FraisImportModel, VersionFraisImportModel).join(
            FraisImportModel,
            (FraisImportModel.id_frais == CibleVentilationFraisImportModel.frais_id)
            & (FraisImportModel.organisation_id == CibleVentilationFraisImportModel.organisation_id),
        ).join(VersionFraisImportModel,
            (VersionFraisImportModel.frais_id == FraisImportModel.id_frais)
            & (VersionFraisImportModel.organisation_id == FraisImportModel.organisation_id),
        ).where(
            CibleVentilationFraisImportModel.couche_id == layer_id,
            CibleVentilationFraisImportModel.type_cible == "P3",
            CibleVentilationFraisImportModel.organisation_id == self.org,
            CibleVentilationFraisImportModel.site_id == self.site,
            FraisImportModel.site_id == self.site,
        )
        if dossier_id is not None:
            query = query.where(FraisImportModel.dossier_id == dossier_id)
        rows = list(self.s.execute(query.order_by(VersionFraisImportModel.revision.desc())))
        latest = {}
        for target, fee, version in rows:
            if fee.id_frais not in latest or version.revision > latest[fee.id_frais][2].revision:
                latest[fee.id_frais] = (target, fee, version)
        results = []
        for target, fee, version in latest.values():
            qualifications = list(self.s.scalars(select(QualificationFraisImportModel).where(
                QualificationFraisImportModel.frais_id == fee.id_frais,
                QualificationFraisImportModel.id_version == version.id_version,
                QualificationFraisImportModel.organisation_id == self.org,
                QualificationFraisImportModel.portee == "FRAIS",
                QualificationFraisImportModel.cle_portee == "FRAIS",
            ).order_by(QualificationFraisImportModel.revision.desc())))
            decision = qualifications[0] if qualifications else None
            results.append({
                "frais_id": str(fee.id_frais), "reference": fee.reference,
                "categorie": fee.categorie, "montant_source": str(version.montant),
                "devise": version.devise, "statut": version.statut,
                "reference_document": version.reference_document,
                "qualification": decision.decision if decision else "A_DETERMINER",
                "traitement_fiscal": decision.traitement_fiscal if decision else "INDETERMINEE",
                "revision_frais": version.revision,
                "montant_impute_au_retour": None,
            })
        return results

    def ajouter_justificatif(self, key, *, content: bytes, media_type: str, file_name: str, cle_idempotence):
        self._allowed("retour_fournisseur.justificatif.gerer")
        key, opkey = _uuid(key), _uuid(cle_idempotence)
        extensions = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
        if media_type not in extensions or not content or len(content) > 20 * 1024 * 1024:
            raise RetourFournisseurError("JUSTIFICATIF_INVALIDE", "Format non accepté ou fichier supérieur à 20 Mo.")
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value:
            raise RetourFournisseurError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        root = Path(root_value).resolve()
        digest = hashlib.sha256(content).hexdigest(); piece_id = uuid4()
        safe_name = Path(file_name or "justificatif").name[:255]
        relative = Path("p7-retours") / str(self.org) / str(key) / f"{piece_id}{extensions[media_type]}"
        destination = (root / relative).resolve()
        if root not in destination.parents:
            raise RetourFournisseurError("CHEMIN_STOCKAGE_INVALIDE", "Le chemin privé du justificatif est invalide.")
        payload = {"retour_id": str(key), "sha256": digest, "taille_octets": len(content), "media_type": media_type,
                   "nom_fichier": safe_name}
        created = False
        def action():
            nonlocal created
            row = self._header(key, lock=True)
            if row.statut in {"CLOTURE", "ANNULE"}:
                raise RetourFournisseurError("RETOUR_VERROUILLE", "Le retour clôturé ou annulé n'accepte plus de justificatif.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as stream:
                stream.write(content)
            created = True
            self.s.add(JustificatifRetourFournisseurModel(
                organisation_id=self.org, site_id=self.site, fournisseur_id=row.fournisseur_id,
                retour_id=row.id_retour, sha256=digest, media_type=media_type,
                taille_octets=len(content), nom_fichier=safe_name, cle_stockage_prive=relative.as_posix(), ajoute_par=self.actor))
            self._event(row, "JUSTIFICATIF_AJOUTE", row.statut, row.statut, opkey, {"sha256": digest, "taille_octets": len(content), "media_type": media_type})
            return {"id": str(piece_id), "sha256": digest, "taille_octets": len(content), "media_type": media_type}
        try:
            return self.stock.operation(opkey, "P7:RETOUR_JUSTIFICATIF", payload, action)
        except Exception:
            if created:
                destination.unlink(missing_ok=True)
            raise

    def telecharger_justificatif(self, return_id, piece_id):
        self._allowed("retour_fournisseur.consulter")
        row = self._header(return_id)
        piece = self.s.scalar(select(JustificatifRetourFournisseurModel).where(
            JustificatifRetourFournisseurModel.id_justificatif == _uuid(piece_id),
            JustificatifRetourFournisseurModel.retour_id == row.id_retour,
            JustificatifRetourFournisseurModel.organisation_id == self.org,
            JustificatifRetourFournisseurModel.site_id == self.site))
        if piece is None:
            raise RetourFournisseurError("JUSTIFICATIF_INTROUVABLE", "Justificatif non trouvé dans ce retour.")
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value:
            raise RetourFournisseurError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        root = Path(root_value).resolve(); path = (root / piece.cle_stockage_prive).resolve()
        if root not in path.parents or not path.is_file():
            raise RetourFournisseurError("JUSTIFICATIF_INDISPONIBLE", "Le fichier privé est indisponible.")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != piece.sha256:
            raise RetourFournisseurError("JUSTIFICATIF_INTEGRITE_INVALIDE", "L'intégrité du justificatif ne peut être vérifiée.")
        return content, piece.media_type, piece.nom_fichier

    def lister(self, limit=50):
        self._allowed("retour_fournisseur.consulter")
        rows = self.s.scalars(select(RetourFournisseurModel).where(
            RetourFournisseurModel.organisation_id == self.org, RetourFournisseurModel.site_id == self.site
        ).order_by(RetourFournisseurModel.cree_le.desc()).limit(limit))
        return {"items": [self._detail(x.id_retour) for x in rows]}

    def sources(self, commande_id=None):
        """Confirmed receipt lots eligible for a new return in the selected site."""
        self._allowed("retour_fournisseur.consulter")
        query = select(DetailLotReceptionModel, LigneBonReceptionModel, BonReceptionModel,
                       CommandeFournisseurModel).join(
            BonReceptionModel, (BonReceptionModel.id_bon == DetailLotReceptionModel.bon_id)
                & (BonReceptionModel.organisation_id == DetailLotReceptionModel.organisation_id)
        ).join(LigneBonReceptionModel,
            (LigneBonReceptionModel.id_ligne_reception == DetailLotReceptionModel.ligne_reception_id)
            & (LigneBonReceptionModel.organisation_id == DetailLotReceptionModel.organisation_id)
        ).join(CommandeFournisseurModel,
            (CommandeFournisseurModel.id_commande == BonReceptionModel.commande_id)
            & (CommandeFournisseurModel.organisation_id == BonReceptionModel.organisation_id)
        ).where(DetailLotReceptionModel.organisation_id == self.org,
                DetailLotReceptionModel.site_id == self.site, BonReceptionModel.statut == "CONFIRME")
        if commande_id:
            query = query.where(BonReceptionModel.commande_id == _uuid(commande_id))
        result = []
        for detail, receipt_line, receipt, command in self.s.execute(query.order_by(BonReceptionModel.confirme_le.desc()).limit(500)):
            received_line = self.s.get(LigneBonReceptionModel, detail.ligne_reception_id)
            prior_query = select(LigneRetourFournisseurModel).join(
                RetourFournisseurModel, RetourFournisseurModel.id_retour == LigneRetourFournisseurModel.retour_id
            ).join(DetailLotReceptionModel, DetailLotReceptionModel.id_detail == LigneRetourFournisseurModel.detail_reception_id).where(
                DetailLotReceptionModel.ligne_reception_id == detail.ligne_reception_id,
                LigneRetourFournisseurModel.organisation_id == self.org,
                LigneRetourFournisseurModel.site_id == self.site,
                RetourFournisseurModel.organisation_id == self.org,
                RetourFournisseurModel.site_id == self.site,
                RetourFournisseurModel.statut != "ANNULE")
            earlier = list(self.s.scalars(prior_query))
            used_paid = sum(x.quantite_payante for x in earlier); used_free = sum(x.quantite_gratuite for x in earlier)
            used_stock = sum(x.quantite_stock for x in earlier if x.detail_reception_id == detail.id_detail)
            lot = self.s.get(LotModel, detail.lot_id)
            order_line = self.s.get(LigneCommandeFournisseurModel, receipt_line.ligne_commande_id)
            result.append({"detail_reception_id": str(detail.id_detail), "bon_reception_id": str(receipt.id_bon),
                "reference_reception": receipt.reference, "commande_id": str(command.id_commande),
                "reference_commande": command.reference, "fournisseur_id": str(command.fournisseur_id),
                "mode_approvisionnement": command.mode_approvisionnement,
                "ligne_commande_id": str(receipt_line.ligne_commande_id), "lot_id": str(detail.lot_id),
                "lot": lot.numero if lot else None, "emplacement_id": str(detail.emplacement_id),
                "quantite_stock_recue_dans_lot": detail.quantite_acceptee_stock,
                "quantite_stock_deja_retournee_dans_lot": used_stock,
                "quantite_stock_disponible_dans_lot": max(0, detail.quantite_acceptee_stock-used_stock),
                "quantite_payante_recue_ligne": received_line.acceptee_payante,
                "quantite_gratuite_recue_ligne": received_line.acceptee_gratuite,
                "quantite_payante_deja_retournee": used_paid, "quantite_gratuite_deja_retournee": used_free,
                "quantite_payante_disponible": max(0, receipt_line.acceptee_payante-used_paid),
                "quantite_gratuite_disponible": max(0, receipt_line.acceptee_gratuite-used_free),
                "produit_id": str(order_line.produit_id), "conditionnement_id": str(order_line.conditionnement_id)})
        return {"items": result}

    def transition(self, key, action_name, expected_revision, idempotency_key, motif=None):
        self._allowed("retour_fournisseur.statut.modifier")
        key, opkey = _uuid(key), _uuid(idempotency_key)
        payload = {"retour_id": str(key), "action": action_name, "revision": expected_revision, "motif": motif}
        if action_name == "CONFIRMER_PHYSIQUEMENT":
            self._allowed("retour_fournisseur.confirmer_physiquement")
            self._allowed("stock.gerer")
        def action():
            row = self._header(key, lock=True)
            if row.revision != expected_revision:
                raise RetourFournisseurError("REVISION_CONFLIT", "Le retour a été modifié. Actualisez avant de continuer.")
            try:
                target = next_status(row.statut, action_name)
            except RetourInvalide as exc:
                raise RetourFournisseurError("TRANSITION_INVALIDE", str(exc)) from exc
            if action_name in {"ANNULER", "REFUSER"} and not (motif and motif.strip()):
                raise RetourFournisseurError("MOTIF_OBLIGATOIRE", "Un motif est obligatoire pour annuler ou refuser le retour.")
            if action_name == "CLOTURER":
                exists = self.s.scalar(select(RegularisationRetourFournisseurModel.id_regularisation).where(
                    RegularisationRetourFournisseurModel.retour_id == row.id_retour).limit(1))
                if not exists:
                    raise RetourFournisseurError("REGULARISATION_REQUISE", "Documentez une régularisation ou un accord avant clôture.")
            if action_name == "CONFIRMER_PHYSIQUEMENT":
                lines = list(self.s.scalars(select(LigneRetourFournisseurModel).where(
                    LigneRetourFournisseurModel.retour_id == row.id_retour,
                    LigneRetourFournisseurModel.organisation_id == self.org).with_for_update()))
                if not lines:
                    raise RetourFournisseurError("RETOUR_VIDE", "Un retour sans ligne ne peut être expédié.")
                for line in lines:
                    detail = self.s.scalar(select(DetailLotReceptionModel).where(
                        DetailLotReceptionModel.id_detail == line.detail_reception_id,
                        DetailLotReceptionModel.organisation_id == self.org).with_for_update())
                    balance = self.s.scalar(select(StockEmplacementModel).where(
                        StockEmplacementModel.organisation_id == self.org,
                        StockEmplacementModel.site_id == self.site,
                        StockEmplacementModel.lot_id == line.lot_id,
                        StockEmplacementModel.emplacement_id == detail.emplacement_id).with_for_update())
                    if balance is None:
                        raise RetourFournisseurError("STOCK_RETOUR_INSUFFISANT", "Le stock du lot source est introuvable.")
                    movement = self.stock.mouvement(balance, -line.quantite_stock, 0, "RETOUR_FOURNISSEUR",
                        f"P7:RETOUR:{row.id_retour}", motif or "Retour fournisseur confirmé physiquement.", row.mode_approvisionnement)
                    self.s.add(MouvementRetourFournisseurModel(
                        ligne_retour_id=line.id_ligne_retour, retour_id=row.id_retour,
                        organisation_id=self.org, site_id=self.site, fournisseur_id=row.fournisseur_id,
                        mouvement_id=movement.id))
            before = row.statut
            row.statut, row.revision = target, row.revision + 1
            self._event(row, {
                "VALIDER": "VALIDATION", "EXPEDIER": "EXPEDITION", "CONFIRMER_PHYSIQUEMENT": "CONFIRMATION_PHYSIQUE",
                "ACCEPTER": "DECISION_FOURNISSEUR", "REFUSER": "DECISION_FOURNISSEUR",
                "CLOTURER": "CLOTURE", "ANNULER": "ANNULATION",
            }[action_name], before, target, opkey, {"motif": motif, "revision": row.revision})
            self.s.flush()
            return self._detail(row.id_retour)
        return self.stock.operation(opkey, "P7:RETOUR:" + action_name, payload, action)

    def regulariser(self, key, *, type_regularisation, motif, cle_idempotence, facture_id=None,
                    reference_document=None, montant=None, devise=None, justificatif=None,
                    regularisation_origine_id=None):
        self._allowed("retour_fournisseur.regulariser")
        key, opkey = _uuid(key), _uuid(cle_idempotence)
        if type_regularisation not in REGULARISATIONS or not motif or not motif.strip():
            raise RetourFournisseurError("REGULARISATION_INVALIDE", "Type de régularisation et motif requis.")
        if type_regularisation != "ANNULATION_REGULARISATION" and regularisation_origine_id is not None:
            raise RetourFournisseurError("CORRECTION_INVALIDE", "La référence d'origine est réservée à l'annulation motivée d'une régularisation.")
        amount = Decimal(str(montant)) if montant is not None else None
        if (amount is not None and amount <= 0) or ((amount is None) != (devise is None)):
            raise RetourFournisseurError("MONTANT_INVALIDE", "Un montant positif et sa devise doivent être fournis ensemble.")
        payload = {"retour_id": str(key), "type": type_regularisation, "motif": motif,
                   "facture_id": str(facture_id) if facture_id else None, "ref": reference_document,
                   "montant": str(amount) if amount is not None else None, "devise": devise, "justificatif": justificatif,
                   "regularisation_origine_id": str(regularisation_origine_id) if regularisation_origine_id else None}
        def action():
            row = self._header(key, lock=True)
            if row.statut not in {"CONFIRME_PHYSIQUEMENT", "ACCEPTE", "REFUSE"}:
                raise RetourFournisseurError("RETOUR_NON_EXECUTE", "La régularisation est disponible après confirmation physique du retour.")
            origin = None
            if type_regularisation == "ANNULATION_REGULARISATION":
                if not regularisation_origine_id or amount is not None or facture_id is not None or devise is not None:
                    raise RetourFournisseurError("CORRECTION_INVALIDE", "L'annulation doit référencer une régularisation du même retour et ne porte pas de montant.")
                origin = self.s.scalar(select(RegularisationRetourFournisseurModel).where(
                    RegularisationRetourFournisseurModel.id_regularisation == _uuid(regularisation_origine_id),
                    RegularisationRetourFournisseurModel.retour_id == row.id_retour,
                    RegularisationRetourFournisseurModel.organisation_id == self.org))
                if origin is None or origin.type_regularisation == "ANNULATION_REGULARISATION":
                    raise RetourFournisseurError("CORRECTION_INVALIDE", "La régularisation d'origine est absente ou ne peut pas être annulée.")
                allocations = list(self.s.scalars(select(AffectationRegularisationRetourModel).where(
                    AffectationRegularisationRetourModel.regularisation_id == origin.id_regularisation,
                    AffectationRegularisationRetourModel.organisation_id == self.org,
                ).with_for_update()))
                cancelled_allocations = {x.affectation_origine_id for x in allocations if x.type_evenement == "ANNULATION"}
                if any(x.type_evenement == "AFFECTATION" and x.id_affectation not in cancelled_allocations for x in allocations):
                    raise RetourFournisseurError("AFFECTATIONS_A_ANNULER", "Annulez d'abord les affectations actives avant d'annuler la régularisation source.")
                already_reversed = self.s.scalar(select(RegularisationRetourFournisseurModel.id_regularisation).where(
                    RegularisationRetourFournisseurModel.regularisation_origine_id == origin.id_regularisation))
                if already_reversed:
                    raise RetourFournisseurError("REGULARISATION_DEJA_ANNULEE", "Une correction existe déjà pour cette régularisation.")
            invoice = None
            if facture_id:
                invoice = self.s.scalar(select(FactureFournisseurModel).join(
                    LigneFactureFournisseurModel, LigneFactureFournisseurModel.facture_id == FactureFournisseurModel.id_facture
                ).where(
                    FactureFournisseurModel.id_facture == _uuid(facture_id), FactureFournisseurModel.organisation_id == self.org,
                    FactureFournisseurModel.site_id == self.site, FactureFournisseurModel.fournisseur_id == row.fournisseur_id,
                    LigneFactureFournisseurModel.commande_id == row.commande_id))
                if invoice is None or (row.dossier_id and invoice.dossier_id != row.dossier_id):
                    raise RetourFournisseurError("FACTURE_HORS_PERIMETRE", "La facture doit appartenir au même fournisseur, site et dossier.")
            if devise and (len(devise) != 3 or devise != devise.upper()):
                raise RetourFournisseurError("DEVISE_INVALIDE", "La devise doit être un code ISO majuscule à trois lettres.")
            record = RegularisationRetourFournisseurModel(
                organisation_id=self.org, site_id=self.site, fournisseur_id=row.fournisseur_id,
                retour_id=row.id_retour, type_regularisation=type_regularisation, facture_id=invoice.id_facture if invoice else None,
                regularisation_origine_id=origin.id_regularisation if origin else None,
                reference_document=reference_document, montant=amount, devise=devise,
                motif=motif.strip(), justificatif=justificatif, cle_idempotence=str(opkey), cree_par=self.actor)
            self.s.add(record); self.s.flush()
            self._event(row, "REGULARISATION", row.statut, row.statut, opkey,
                        {"id_regularisation": str(record.id_regularisation), "type": type_regularisation, "facture_id": payload["facture_id"]})
            return self._detail(row.id_retour)
        return self.stock.operation(opkey, "P7:RETOUR_REGULARISE", payload, action)

    def _facture_ligne_retour(self, retour, line, origin, requested_invoice_id):
        invoice_id = _uuid(requested_invoice_id) if requested_invoice_id else origin.facture_id
        if origin.facture_id is not None and invoice_id != origin.facture_id:
            raise RetourFournisseurError("FACTURE_HORS_PERIMETRE", "La facture d'affectation doit correspondre à la facture de la régularisation source.")
        if invoice_id is None:
            return None
        invoice = self.s.scalar(select(FactureFournisseurModel).where(
            FactureFournisseurModel.id_facture == invoice_id,
            FactureFournisseurModel.organisation_id == self.org,
            FactureFournisseurModel.site_id == self.site,
            FactureFournisseurModel.fournisseur_id == retour.fournisseur_id,
        ))
        if invoice is None or (retour.dossier_id is not None and invoice.dossier_id != retour.dossier_id):
            raise RetourFournisseurError("FACTURE_HORS_PERIMETRE", "La facture doit appartenir au même fournisseur, site et dossier.")
        receipt_detail = self.s.scalar(select(DetailLotReceptionModel).where(
            DetailLotReceptionModel.id_detail == line.detail_reception_id,
            DetailLotReceptionModel.organisation_id == self.org,
            DetailLotReceptionModel.site_id == self.site,
        ))
        if receipt_detail is None:
            raise RetourFournisseurError("RECEPTION_INTROUVABLE", "Le détail de réception source du retour est absent.")
        latest = self.s.scalar(select(VersionFactureFournisseurModel).where(
            VersionFactureFournisseurModel.facture_id == invoice.id_facture,
            VersionFactureFournisseurModel.organisation_id == self.org,
        ).order_by(VersionFactureFournisseurModel.revision.desc()).limit(1))
        if latest is None or latest.statut in {"ANNULEE", "CONTESTEE"}:
            raise RetourFournisseurError("FACTURE_NON_ELIGIBLE", "Une facture annulée ou contestée ne peut justifier cette affectation.")
        exact_line = self.s.scalar(select(LigneFactureFournisseurModel.id_ligne_facture).where(
            LigneFactureFournisseurModel.version_id == latest.id_version,
            LigneFactureFournisseurModel.facture_id == invoice.id_facture,
            LigneFactureFournisseurModel.organisation_id == self.org,
            LigneFactureFournisseurModel.site_id == self.site,
            LigneFactureFournisseurModel.fournisseur_id == retour.fournisseur_id,
            LigneFactureFournisseurModel.ligne_commande_id == line.ligne_commande_id,
            LigneFactureFournisseurModel.bon_reception_id == line.bon_reception_id,
            LigneFactureFournisseurModel.ligne_reception_id == receipt_detail.ligne_reception_id,
        ).limit(1))
        if exact_line is None:
            raise RetourFournisseurError("FACTURE_LIGNE_HORS_PERIMETRE", "La facture ne référence pas exactement la ligne de commande et la réception du retour.")
        return invoice

    def affecter_regularisation(self, key, *, regularisation_id, ligne_retour_id,
                                cle_idempotence, motif, montant=None, devise=None,
                                quantite_payante=None, quantite_gratuite=None,
                                facture_id=None, justificatif_id=None,
                                reference_document=None, chevauchement_justifie=False):
        self._allowed("retour_fournisseur.regulariser")
        key, source_id, line_id, opkey = _uuid(key), _uuid(regularisation_id), _uuid(ligne_retour_id), _uuid(cle_idempotence)
        amount = Decimal(str(montant)) if montant is not None else None
        payload = {"retour_id": str(key), "regularisation_id": str(source_id), "ligne_retour_id": str(line_id),
                   "montant": str(amount) if amount is not None else None, "devise": devise,
                   "quantite_payante": quantite_payante, "quantite_gratuite": quantite_gratuite,
                   "facture_id": str(facture_id) if facture_id else None,
                   "justificatif_id": str(justificatif_id) if justificatif_id else None,
                   "reference_document": reference_document, "motif": motif,
                   "chevauchement_justifie": chevauchement_justifie}

        def action():
            retour = self._header(key, lock=True)
            if retour.statut not in {"CONFIRME_PHYSIQUEMENT", "ACCEPTE", "REFUSE"}:
                raise RetourFournisseurError("RETOUR_NON_EXECUTE", "L'affectation est disponible après confirmation physique du retour.")
            line = self.s.scalar(select(LigneRetourFournisseurModel).where(
                LigneRetourFournisseurModel.id_ligne_retour == line_id,
                LigneRetourFournisseurModel.retour_id == retour.id_retour,
                LigneRetourFournisseurModel.organisation_id == self.org,
                LigneRetourFournisseurModel.site_id == self.site,
                LigneRetourFournisseurModel.fournisseur_id == retour.fournisseur_id,
            ).with_for_update())
            if line is None:
                raise RetourFournisseurError("LIGNE_RETOUR_HORS_PERIMETRE", "La ligne doit appartenir à ce retour, fournisseur et site.")
            origin = self.s.scalar(select(RegularisationRetourFournisseurModel).where(
                RegularisationRetourFournisseurModel.id_regularisation == source_id,
                RegularisationRetourFournisseurModel.retour_id == retour.id_retour,
                RegularisationRetourFournisseurModel.organisation_id == self.org,
                RegularisationRetourFournisseurModel.site_id == self.site,
                RegularisationRetourFournisseurModel.fournisseur_id == retour.fournisseur_id,
            ).with_for_update())
            if origin is None or origin.type_regularisation == "ANNULATION_REGULARISATION":
                raise RetourFournisseurError("REGULARISATION_HORS_PERIMETRE", "La régularisation source n'appartient pas à ce retour/fournisseur/site ou est annulée.")
            if self.s.scalar(select(RegularisationRetourFournisseurModel.id_regularisation).where(
                RegularisationRetourFournisseurModel.regularisation_origine_id == origin.id_regularisation).limit(1)):
                raise RetourFournisseurError("REGULARISATION_ANNULEE", "Une régularisation annulée ne peut plus être affectée.")
            justif = None
            if justificatif_id:
                justif = self.s.scalar(select(JustificatifRetourFournisseurModel).where(
                    JustificatifRetourFournisseurModel.id_justificatif == _uuid(justificatif_id),
                    JustificatifRetourFournisseurModel.retour_id == retour.id_retour,
                    JustificatifRetourFournisseurModel.organisation_id == self.org,
                    JustificatifRetourFournisseurModel.site_id == self.site,
                    JustificatifRetourFournisseurModel.fournisseur_id == retour.fournisseur_id,
                ))
                if justif is None:
                    raise RetourFournisseurError("JUSTIFICATIF_HORS_PERIMETRE", "Le justificatif doit déjà être conservé sur ce retour.")
            invoice = self._facture_ligne_retour(retour, line, origin, facture_id)
            if not (reference_document or origin.reference_document or justif or origin.justificatif):
                raise RetourFournisseurError("JUSTIFICATIF_REQUIS", "Une référence documentaire ou un justificatif existant est requis pour affecter une valeur.")

            rows = list(self.s.scalars(select(AffectationRegularisationRetourModel).where(
                AffectationRegularisationRetourModel.retour_id == retour.id_retour,
                AffectationRegularisationRetourModel.organisation_id == self.org,
            ).with_for_update()))
            cancelled = {item.affectation_origine_id for item in rows if item.type_evenement == "ANNULATION"}
            active = [item for item in rows if item.type_evenement == "AFFECTATION" and item.id_affectation not in cancelled]
            active_source = [{"montant": item.montant} for item in active if item.regularisation_id == origin.id_regularisation]
            active_line = [{"quantite_payante": item.quantite_payante, "quantite_gratuite": item.quantite_gratuite}
                           for item in active if item.ligne_retour_id == line.id_ligne_retour
                           and item.nature_snapshot in {"REMPLACEMENT", "LIVRAISON_COMPLEMENTAIRE", "ACCORD_COMMERCIAL"}
                           and (item.quantite_payante is not None or item.quantite_gratuite is not None)]
            try:
                checked = valider_affectation(
                    origin={"type": origin.type_regularisation, "montant": origin.montant, "devise": origin.devise},
                    line={"quantite_payante": line.quantite_payante, "quantite_gratuite": line.quantite_gratuite},
                    amount=amount, currency=devise, paid_qty=quantite_payante, free_qty=quantite_gratuite,
                    active_origin_allocations=active_source, active_line_allocations=active_line,
                    proof_available=bool(reference_document or origin.reference_document or justif or origin.justificatif),
                    overlap_justified=chevauchement_justifie, motive=motif,
                )
            except AllocationInvalide as exc:
                raise RetourFournisseurError("AFFECTATION_INVALIDE", str(exc)) from exc
            allocation = AffectationRegularisationRetourModel(
                organisation_id=self.org, site_id=self.site, fournisseur_id=retour.fournisseur_id,
                retour_id=retour.id_retour, ligne_retour_id=line.id_ligne_retour,
                regularisation_id=origin.id_regularisation, type_evenement="AFFECTATION",
                nature_snapshot=origin.type_regularisation,
                montant=checked["montant"], devise=checked["devise"],
                quantite_payante=checked["quantite_payante"], quantite_gratuite=checked["quantite_gratuite"],
                facture_id=invoice.id_facture if invoice else None,
                justificatif_id=justif.id_justificatif if justif else None,
                reference_document=(reference_document or origin.reference_document),
                chevauchement_justifie=bool(chevauchement_justifie), motif=motif.strip(),
                cle_idempotence=str(opkey), acteur_id=self.actor,
            )
            self.s.add(allocation); self.s.flush()
            self._event(retour, "REGULARISATION", retour.statut, retour.statut, opkey,
                        {"action": "AFFECTATION_LIGNE", "affectation_id": str(allocation.id_affectation),
                         "regularisation_id": str(origin.id_regularisation), "ligne_retour_id": str(line.id_ligne_retour),
                         "montant": str(amount) if amount is not None else None, "devise": devise,
                         "quantite_payante": quantite_payante, "quantite_gratuite": quantite_gratuite})
            return self._detail(retour.id_retour)
        return self.stock.operation(opkey, "P7:RETOUR_AFFECTATION_REGULARISATION", payload, action)

    def annuler_affectation_regularisation(self, key, affectation_id, *, motif, cle_idempotence):
        self._allowed("retour_fournisseur.regulariser")
        key, allocation_id, opkey = _uuid(key), _uuid(affectation_id), _uuid(cle_idempotence)
        if not motif or not motif.strip():
            raise RetourFournisseurError("MOTIF_OBLIGATOIRE", "Un motif est obligatoire pour annuler l'affectation.")
        payload = {"retour_id": str(key), "affectation_id": str(allocation_id), "motif": motif.strip()}
        def action():
            retour = self._header(key, lock=True)
            original = self.s.scalar(select(AffectationRegularisationRetourModel).where(
                AffectationRegularisationRetourModel.id_affectation == allocation_id,
                AffectationRegularisationRetourModel.retour_id == retour.id_retour,
                AffectationRegularisationRetourModel.organisation_id == self.org,
                AffectationRegularisationRetourModel.site_id == self.site,
                AffectationRegularisationRetourModel.fournisseur_id == retour.fournisseur_id,
                AffectationRegularisationRetourModel.type_evenement == "AFFECTATION",
            ).with_for_update())
            if original is None:
                raise RetourFournisseurError("AFFECTATION_INTROUVABLE", "L'affectation active est introuvable dans ce retour.")
            reversal = self.s.scalar(select(AffectationRegularisationRetourModel.id_affectation).where(
                AffectationRegularisationRetourModel.affectation_origine_id == original.id_affectation).limit(1))
            if reversal:
                raise RetourFournisseurError("AFFECTATION_DEJA_ANNULEE", "Cette affectation est déjà annulée.")
            event = AffectationRegularisationRetourModel(
                organisation_id=self.org, site_id=self.site, fournisseur_id=retour.fournisseur_id,
                retour_id=retour.id_retour, ligne_retour_id=original.ligne_retour_id,
                regularisation_id=original.regularisation_id, type_evenement="ANNULATION",
                nature_snapshot=original.nature_snapshot, affectation_origine_id=original.id_affectation,
                facture_id=original.facture_id, justificatif_id=original.justificatif_id,
                reference_document=original.reference_document, chevauchement_justifie=original.chevauchement_justifie,
                motif=motif.strip(), cle_idempotence=str(opkey), acteur_id=self.actor,
            )
            self.s.add(event); self.s.flush()
            self._event(retour, "REGULARISATION", retour.statut, retour.statut, opkey,
                        {"action": "ANNULATION_AFFECTATION", "affectation_id": str(original.id_affectation),
                         "annulation_id": str(event.id_affectation), "motif": motif.strip()})
            return self._detail(retour.id_retour)
        return self.stock.operation(opkey, "P7:RETOUR_AFFECTATION_ANNULER", payload, action)
