"""Gestion des paiements déclarés des dossiers d'importation P8."""
from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from neosys_pharma.domain.import_paiements import (
    ErreurPaiementImport, montant_proforma_accepte, regrouper_par_devise,
    valider_affectation, valider_paiement,
)
from neosys_pharma.infrastructure.approvisionnement_models import (
    DecisionProformaModel, LigneDecisionProformaModel, LigneProformaFournisseurModel,
    VersionProformaFournisseurModel,
)
from neosys_pharma.infrastructure.commandes_fournisseur_models import CommandeFournisseurModel
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel
from neosys_pharma.infrastructure.import_dossier_models import DossierImportCommandeModel, DossierImportModel
from neosys_pharma.infrastructure.import_paiement_models import (
    AffectationPaiementImportModel, ConversionPaiementImportModel,
    EvenementPaiementImportModel, JustificatifPaiementImportModel, PaiementImportModel,
)
from neosys_pharma.infrastructure.monnaie_models import (
    OrganisationMonnaieModel, SnapshotConversionModel,
)


class ImportPaymentError(ErreurPaiementImport):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _iso(value):
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _dec(value):
    return None if value is None else str(value)


class ImportPaymentService:
    """Le service ne réalise aucun virement; le caller contrôle la transaction."""

    def __init__(self, session):
        self.s = session

    def _dossier(self, org, site, dossier_id, *, lock=False):
        query = select(DossierImportModel).where(
            DossierImportModel.id_dossier == dossier_id,
            DossierImportModel.organisation_id == org,
            DossierImportModel.site_id == site,
        )
        if lock:
            query = query.with_for_update()
        row = self.s.scalar(query)
        if row is None:
            raise LookupError("Dossier d'importation introuvable dans ce site.")
        return row

    def _payment(self, org, site, dossier_id, payment_id, *, lock=False):
        query = select(PaiementImportModel).where(
            PaiementImportModel.id_paiement == payment_id,
            PaiementImportModel.organisation_id == org,
            PaiementImportModel.site_id == site,
            PaiementImportModel.dossier_id == dossier_id,
        )
        if lock:
            query = query.with_for_update()
        row = self.s.scalar(query)
        if row is None:
            raise LookupError("Paiement d'importation introuvable dans ce dossier.")
        return row

    def _event(self, payment, operation, actor, after, key, before=None):
        row = EvenementPaiementImportModel(
            organisation_id=payment.organisation_id, site_id=payment.site_id,
            dossier_id=payment.dossier_id, fournisseur_id=payment.fournisseur_id,
            paiement_id=payment.id_paiement, operation=operation, acteur_id=actor,
            cle_idempotence=key, avant=before, apres=after,
        )
        self.s.add(row)
        self.s.flush()
        return row

    @staticmethod
    def _data(row):
        return {
            "id_paiement": row.id_paiement, "organisation_id": row.organisation_id,
            "site_id": row.site_id, "dossier_id": row.dossier_id,
            "fournisseur_id": row.fournisseur_id, "reference": row.reference,
            "date_paiement": row.date_paiement, "montant": row.montant,
            "devise": row.devise, "moyen_paiement": row.moyen_paiement,
            "observations": row.observations, "statut": row.statut,
            "revision": row.revision, "cree_par": row.cree_par, "cree_le": row.cree_le,
            "annule_par": row.annule_par, "annule_le": row.annule_le,
            "motif_annulation": row.motif_annulation,
        }

    def _eligible_suppliers(self, org, site, dossier_id):
        return set(self.s.scalars(
            select(CommandeFournisseurModel.fournisseur_id)
            .join(DossierImportCommandeModel,
                  (DossierImportCommandeModel.commande_id == CommandeFournisseurModel.id_commande)
                  & (DossierImportCommandeModel.organisation_id == CommandeFournisseurModel.organisation_id))
            .where(DossierImportCommandeModel.organisation_id == org,
                   DossierImportCommandeModel.site_id == site,
                   DossierImportCommandeModel.dossier_id == dossier_id,
                   DossierImportCommandeModel.actif.is_(True),
                   CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION")
        ))

    def lister(self, *, organisation_id, site_id, dossier_id):
        self._dossier(organisation_id, site_id, dossier_id)
        query = select(PaiementImportModel, FournisseurModel).join(
            FournisseurModel,
            (FournisseurModel.id_fournisseur == PaiementImportModel.fournisseur_id)
            & (FournisseurModel.organisation_id == PaiementImportModel.organisation_id),
        ).where(PaiementImportModel.organisation_id == organisation_id,
                PaiementImportModel.site_id == site_id,
                PaiementImportModel.dossier_id == dossier_id)
        rows = self.s.execute(query.order_by(PaiementImportModel.date_paiement.desc(),
                                             PaiementImportModel.cree_le.desc())).all()
        items = []
        for payment, supplier in rows:
            allocated = self.s.scalar(select(func.coalesce(func.sum(AffectationPaiementImportModel.montant), 0)).where(
                AffectationPaiementImportModel.paiement_id == payment.id_paiement,
                AffectationPaiementImportModel.organisation_id == organisation_id,
                AffectationPaiementImportModel.statut == "ACTIVE")) or Decimal("0")
            conversions = list(self.s.scalars(select(ConversionPaiementImportModel).where(
                ConversionPaiementImportModel.paiement_id == payment.id_paiement,
                ConversionPaiementImportModel.organisation_id == organisation_id)))
            evidence = list(self.s.scalars(select(JustificatifPaiementImportModel).where(
                JustificatifPaiementImportModel.paiement_id == payment.id_paiement,
                JustificatifPaiementImportModel.organisation_id == organisation_id)))
            events = list(self.s.scalars(select(EvenementPaiementImportModel).where(
                EvenementPaiementImportModel.paiement_id == payment.id_paiement,
                EvenementPaiementImportModel.organisation_id == organisation_id)
                .order_by(EvenementPaiementImportModel.cree_le, EvenementPaiementImportModel.id_evenement)))
            items.append({**self._data(payment), "fournisseur": supplier.nom,
                          "montant_affecte": allocated,
                          "montant_non_affecte": max(Decimal("0"), Decimal(payment.montant) - Decimal(allocated)),
                          "conversions": [{"id": c.id_conversion,
                              "snapshot_p1_id": c.snapshot_conversion_id,
                              "montant_local": self.s.get(SnapshotConversionModel, c.snapshot_conversion_id).montant_converti,
                              "devise_locale": self.s.get(SnapshotConversionModel, c.snapshot_conversion_id).devise_cible,
                              "taux": self.s.get(SnapshotConversionModel, c.snapshot_conversion_id).taux,
                              "provenance": self.s.get(SnapshotConversionModel, c.snapshot_conversion_id).source_taux,
                              "date_valeur": self.s.get(SnapshotConversionModel, c.snapshot_conversion_id).date_valeur}
                              for c in conversions],
                          "justificatifs": [{"id": e.id_justificatif, "media_type": e.media_type,
                              "taille_octets": e.taille_octets, "sha256": e.sha256} for e in evidence],
                          "historique": [{"id": e.id_evenement, "operation": e.operation,
                              "acteur_id": e.acteur_id, "cree_le": e.cree_le,
                              "avant": e.avant, "apres": e.apres} for e in events]})
        balances = {}
        supplier_balances = {}
        document_balances = {}
        reference_currency = self.s.get(OrganisationMonnaieModel, organisation_id)
        reference_currency = reference_currency.devise_reference if reference_currency else None
        for item in items:
            cur = item["devise"]
            totals = balances.setdefault(cur, {"paye": Decimal("0"), "affecte": Decimal("0"), "non_affecte": Decimal("0")})
            supplier = supplier_balances.setdefault(str(item["fournisseur_id"]), {
                "fournisseur": item["fournisseur"], "par_devise": {}})
            supplier_totals = supplier["par_devise"].setdefault(cur, {
                "paye": Decimal("0"), "affecte": Decimal("0"), "non_affecte": Decimal("0"),
                "non_convertible": Decimal("0")})
            if item["statut"] == "ENREGISTRE":
                totals["paye"] += Decimal(item["montant"])
                totals["affecte"] += Decimal(item["montant_affecte"])
                totals["non_affecte"] += Decimal(item["montant_non_affecte"])
                supplier_totals["paye"] += Decimal(item["montant"])
                supplier_totals["affecte"] += Decimal(item["montant_affecte"])
                supplier_totals["non_affecte"] += Decimal(item["montant_non_affecte"])
                if cur != reference_currency and not item["conversions"]:
                    supplier_totals["non_convertible"] += Decimal(item["montant"])
        for supplier_id in self._eligible_suppliers(organisation_id, site_id, dossier_id):
            supplier = self.s.scalar(select(FournisseurModel).where(
                FournisseurModel.id_fournisseur == supplier_id,
                FournisseurModel.organisation_id == organisation_id))
            supplier_balances.setdefault(str(supplier_id), {
                "fournisseur": supplier.nom if supplier else "Fournisseur",
                "par_devise": {}})
            for document in self.documents_eligibles(organisation_id=organisation_id,
                    site_id=site_id, dossier_id=dossier_id, fournisseur_id=supplier_id):
                bucket = document_balances.setdefault(str(supplier_id), {
                    "fournisseur_id": supplier_id, "fournisseur": supplier.nom if supplier else "Fournisseur",
                    "par_devise": {}})["par_devise"].setdefault(
                        document["devise"], {"montant_accepte": Decimal("0"),
                            "montant_affecte": Decimal("0"), "solde_du": Decimal("0")})
                bucket["montant_accepte"] += Decimal(document["montant_accepte"])
                bucket["montant_affecte"] += Decimal(document["montant_affecte"])
                bucket["solde_du"] += Decimal(document["solde_eligible"])
        return {"items": items, "soldes_par_devise": balances,
                "soldes_par_fournisseur": supplier_balances,
                "soldes_documents_acceptes": document_balances,
                "factures_supportees": False,
                "limite_documentaire": "Seules les proformas L10 acceptées avec décision P6 issue du dossier sont rapprochables; le modèle facture P7 n'est pas présent."}

    def creer(self, *, organisation_id, site_id, dossier_id, fournisseur_id,
              acteur_id, reference, date_paiement, montant, devise, moyen_paiement,
              cle_idempotence, observations=None):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        if dossier.statut not in {"BROUILLON", "OUVERT"}:
            raise ImportPaymentError("DOSSIER_FERME", "Un paiement ne peut être enregistré que dans un dossier ouvert.")
        if fournisseur_id not in self._eligible_suppliers(organisation_id, site_id, dossier_id):
            raise ImportPaymentError("FOURNISSEUR_HORS_DOSSIER", "Le fournisseur doit être lié à une commande P6 IMPORTATION active du dossier.")
        ref, amount, currency, method = valider_paiement(reference=reference, montant=montant,
            devise=devise, moyen_paiement=moyen_paiement, date_paiement=date_paiement)
        if not cle_idempotence:
            raise ImportPaymentError("CLE_IDEMPOTENCE_REQUISE", "Une clé Idempotency-Key est obligatoire.")
        old = self.s.scalar(select(PaiementImportModel).where(
            PaiementImportModel.organisation_id == organisation_id,
            PaiementImportModel.cle_idempotence == cle_idempotence))
        if old:
            fingerprint = (old.dossier_id, old.site_id, old.fournisseur_id, old.reference,
                           old.date_paiement, Decimal(old.montant), old.devise, old.moyen_paiement)
            expected = (dossier_id, site_id, fournisseur_id, ref, date_paiement,
                        amount, currency, method)
            if fingerprint != expected:
                raise ImportPaymentError("IDEMPOTENCY_CONFLICT", "La clé d'idempotence est déjà liée à une autre opération.")
            return self._data(old)
        row = PaiementImportModel(organisation_id=organisation_id, site_id=site_id,
            dossier_id=dossier_id, fournisseur_id=fournisseur_id, reference=ref,
            date_paiement=date_paiement, montant=amount, devise=currency,
            moyen_paiement=method, observations=(observations or "").strip() or None,
            cle_idempotence=cle_idempotence, cree_par=acteur_id)
        self.s.add(row)
        self.s.flush()
        self._event(row, "PAIEMENT_ENREGISTRE", acteur_id,
                    {"reference": ref, "montant": str(amount), "devise": currency,
                     "fournisseur_id": str(fournisseur_id)}, cle_idempotence)
        return self._data(row)

    def documents_eligibles(self, *, organisation_id, site_id, dossier_id, fournisseur_id):
        self._dossier(organisation_id, site_id, dossier_id)
        rows = self.s.execute(
            select(VersionProformaFournisseurModel, DecisionProformaModel, CommandeFournisseurModel)
            .join(DecisionProformaModel, (DecisionProformaModel.version_id == VersionProformaFournisseurModel.id_version)
                  & (DecisionProformaModel.organisation_id == VersionProformaFournisseurModel.organisation_id))
            .join(CommandeFournisseurModel,
                  (CommandeFournisseurModel.source_decision_id == DecisionProformaModel.id_decision)
                  & (CommandeFournisseurModel.organisation_id == DecisionProformaModel.organisation_id))
            .join(DossierImportCommandeModel,
                  (DossierImportCommandeModel.commande_id == CommandeFournisseurModel.id_commande)
                  & (DossierImportCommandeModel.organisation_id == CommandeFournisseurModel.organisation_id))
            .where(VersionProformaFournisseurModel.organisation_id == organisation_id,
                   VersionProformaFournisseurModel.site_id == site_id,
                   VersionProformaFournisseurModel.fournisseur_id == fournisseur_id,
                   VersionProformaFournisseurModel.statut == "DEPOSEE",
                   DecisionProformaModel.resultat.in_(("ACCEPTEE", "ACCEPTEE_PARTIELLEMENT")),
                   DecisionProformaModel.mode_approvisionnement == "IMPORTATION",
                   CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION",
                   CommandeFournisseurModel.fournisseur_id == fournisseur_id,
                   DossierImportCommandeModel.organisation_id == organisation_id,
                   DossierImportCommandeModel.site_id == site_id,
                   DossierImportCommandeModel.dossier_id == dossier_id,
                   DossierImportCommandeModel.actif.is_(True))
            .order_by(VersionProformaFournisseurModel.date_document,
                      VersionProformaFournisseurModel.numero_version)
        ).all()
        out = []
        for version, decision, order in rows:
            lines = self.s.execute(select(LigneDecisionProformaModel, LigneProformaFournisseurModel)
                .join(LigneProformaFournisseurModel,
                    (LigneProformaFournisseurModel.id_ligne_proforma == LigneDecisionProformaModel.ligne_proforma_id)
                    & (LigneProformaFournisseurModel.version_id == LigneDecisionProformaModel.version_id)
                    & (LigneProformaFournisseurModel.organisation_id == LigneDecisionProformaModel.organisation_id))
                .where(LigneDecisionProformaModel.decision_id == decision.id_decision,
                       LigneDecisionProformaModel.organisation_id == organisation_id)).all()
            amount = montant_proforma_accepte([
                (line.quantite_payante_acceptee, quote.prix_unitaire) for line, quote in lines
            ])
            allocated = self.s.scalar(select(func.coalesce(func.sum(AffectationPaiementImportModel.montant), 0)).where(
                AffectationPaiementImportModel.organisation_id == organisation_id,
                AffectationPaiementImportModel.version_proforma_id == version.id_version,
                AffectationPaiementImportModel.statut == "ACTIVE")) or Decimal("0")
            out.append({"version_proforma_id": version.id_version,
                "reference_document": version.reference_document, "date_document": version.date_document,
                "numero_version": version.numero_version, "commande_id": order.id_commande,
                "reference_commande": order.reference, "devise": version.devise,
                "base_prix": version.base_prix, "montant_accepte": amount,
                "montant_affecte": allocated, "solde_eligible": max(Decimal("0"), amount - Decimal(allocated))})
        # A source decision must resolve to exactly one P6 order in this dossier.
        unique = {}
        for item in out:
            unique[item["version_proforma_id"]] = item
        return list(unique.values())

    def affecter(self, *, organisation_id, site_id, dossier_id, payment_id,
                 version_id, acteur_id, montant, cle_idempotence):
        payment = self._payment(organisation_id, site_id, dossier_id, payment_id, lock=True)
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        if dossier.statut not in {"BROUILLON", "OUVERT"}:
            raise ImportPaymentError("DOSSIER_FERME", "Une affectation ne peut être créée que dans un dossier ouvert.")
        if payment.statut != "ENREGISTRE":
            raise ImportPaymentError("PAIEMENT_INACTIF", "Un paiement annulé ne peut recevoir d'affectation.")
        if not cle_idempotence:
            raise ImportPaymentError("CLE_IDEMPOTENCE_REQUISE", "Une clé Idempotency-Key est obligatoire.")
        previous = self.s.scalar(select(AffectationPaiementImportModel).where(
            AffectationPaiementImportModel.organisation_id == organisation_id,
            AffectationPaiementImportModel.cle_idempotence == cle_idempotence))
        if previous:
            if (previous.paiement_id, previous.version_proforma_id, Decimal(previous.montant)) != (payment_id, version_id, Decimal(str(montant))):
                raise ImportPaymentError("IDEMPOTENCY_CONFLICT", "La clé d'idempotence existe avec une autre affectation.")
            return {"id_affectation": previous.id_affectation, "statut": previous.statut,
                    "montant": previous.montant, "version_proforma_id": previous.version_proforma_id}
        # The row lock serializes concurrent allocations to the same document at PostgreSQL.
        version = self.s.scalar(select(VersionProformaFournisseurModel).where(
            VersionProformaFournisseurModel.id_version == version_id,
            VersionProformaFournisseurModel.organisation_id == organisation_id,
            VersionProformaFournisseurModel.site_id == site_id,
            VersionProformaFournisseurModel.fournisseur_id == payment.fournisseur_id,
            VersionProformaFournisseurModel.statut == "DEPOSEE").with_for_update())
        if version is None:
            raise ImportPaymentError("PROFORMA_NON_ELIGIBLE", "La proforma déposée n'appartient pas à ce fournisseur, site ou dossier.")
        eligible = self.documents_eligibles(organisation_id=organisation_id, site_id=site_id,
            dossier_id=dossier_id, fournisseur_id=payment.fournisseur_id)
        document = next((d for d in eligible if d["version_proforma_id"] == version_id), None)
        if document is None:
            raise ImportPaymentError("PROFORMA_NON_ELIGIBLE", "La proforma n'est pas rattachée à une commande IMPORTATION du dossier avec décision acceptée.")
        if version.devise != payment.devise:
            raise ImportPaymentError("DEVISE_INCOMPATIBLE", "L'affectation doit conserver la devise d'origine. Aucune conversion implicite n'est appliquée.")
        paid_used = self.s.scalar(select(func.coalesce(func.sum(AffectationPaiementImportModel.montant), 0)).where(
            AffectationPaiementImportModel.organisation_id == organisation_id,
            AffectationPaiementImportModel.paiement_id == payment_id,
            AffectationPaiementImportModel.statut == "ACTIVE")) or Decimal("0")
        doc_used = Decimal(document["montant_affecte"])
        amount = valider_affectation(montant=montant,
            solde_paiement=Decimal(payment.montant) - Decimal(paid_used),
            solde_document=Decimal(document["montant_accepte"]) - doc_used,
            devise_paiement=payment.devise, devise_document=version.devise)
        row = AffectationPaiementImportModel(organisation_id=organisation_id,
            site_id=site_id, dossier_id=dossier_id, fournisseur_id=payment.fournisseur_id,
            paiement_id=payment_id, version_proforma_id=version_id, montant=amount,
            cree_par=acteur_id, cle_idempotence=cle_idempotence)
        self.s.add(row)
        self.s.flush()
        self._event(payment, "AFFECTATION_CREEE", acteur_id,
            {"affectation_id": str(row.id_affectation), "version_proforma_id": str(version_id), "montant": str(amount)},
            cle_idempotence)
        return {"id_affectation": row.id_affectation, "statut": row.statut,
                "montant": row.montant, "version_proforma_id": row.version_proforma_id}

    def annuler_affectation(self, *, organisation_id, site_id, dossier_id, payment_id,
                            allocation_id, acteur_id, motif):
        payment = self._payment(organisation_id, site_id, dossier_id, payment_id, lock=True)
        row = self.s.scalar(select(AffectationPaiementImportModel).where(
            AffectationPaiementImportModel.id_affectation == allocation_id,
            AffectationPaiementImportModel.paiement_id == payment_id,
            AffectationPaiementImportModel.organisation_id == organisation_id).with_for_update())
        reason = " ".join((motif or "").split())
        if row is None:
            raise LookupError("Affectation introuvable.")
        if row.statut == "ANNULEE":
            return {"id_affectation": row.id_affectation, "statut": row.statut}
        if not reason:
            raise ImportPaymentError("MOTIF_REQUIS", "Le motif d'annulation de l'affectation est obligatoire.")
        before = {"statut": row.statut, "montant": str(row.montant)}
        row.statut, row.annule_par = "ANNULEE", acteur_id
        row.annule_le, row.motif_annulation = datetime.now(timezone.utc), reason[:2000]
        self.s.flush()
        self._event(payment, "AFFECTATION_ANNULEE", acteur_id,
            {"affectation_id": str(row.id_affectation), "motif": reason},
            f"cancel:{row.id_affectation}:{uuid4().hex}", before)
        return {"id_affectation": row.id_affectation, "statut": row.statut}

    def annuler(self, *, organisation_id, site_id, dossier_id, payment_id,
                acteur_id, motif):
        row = self._payment(organisation_id, site_id, dossier_id, payment_id, lock=True)
        if row.statut == "ANNULE":
            return self._data(row)
        reason = " ".join((motif or "").split())
        if not reason:
            raise ImportPaymentError("MOTIF_REQUIS", "Le motif d'annulation du paiement est obligatoire.")
        active = self.s.scalar(select(AffectationPaiementImportModel.id_affectation).where(
            AffectationPaiementImportModel.paiement_id == payment_id,
            AffectationPaiementImportModel.organisation_id == organisation_id,
            AffectationPaiementImportModel.statut == "ACTIVE").limit(1))
        if active:
            raise ImportPaymentError("PAIEMENT_AFFECTE", "Annulez d'abord ses affectations avec justification.")
        before = {"statut": row.statut, "montant": str(row.montant), "devise": row.devise}
        row.statut, row.annule_par = "ANNULE", acteur_id
        row.annule_le, row.motif_annulation = datetime.now(timezone.utc), reason[:2000]
        row.revision += 1
        self.s.flush()
        self._event(row, "PAIEMENT_ANNULE", acteur_id,
            {"motif": reason, "montant": str(row.montant), "devise": row.devise},
            f"cancel:{row.id_paiement}:{row.revision}", before)
        return self._data(row)

    def conversions_p1_eligibles(self, *, organisation_id, site_id, dossier_id, payment_id):
        payment = self._payment(organisation_id, site_id, dossier_id, payment_id)
        config = self.s.get(OrganisationMonnaieModel, organisation_id)
        if config is None:
            raise ImportPaymentError("DEVISE_REFERENCE_ABSENTE", "La devise de référence doit être configurée dans P1.")
        if payment.devise == config.devise_reference:
            return []
        snapshots = self.s.scalars(select(SnapshotConversionModel).where(
            SnapshotConversionModel.organisation_id == organisation_id,
            SnapshotConversionModel.devise_source == payment.devise,
            SnapshotConversionModel.devise_cible == config.devise_reference,
            SnapshotConversionModel.montant_original == payment.montant,
            SnapshotConversionModel.date_valeur == payment.date_paiement,
            SnapshotConversionModel.finalite == "VALIDATION",
        ).order_by(SnapshotConversionModel.cree_le.desc()))
        return [{"snapshot_id": row.id, "montant_original": row.montant_original,
                 "devise_source": row.devise_source, "montant_converti": row.montant_converti,
                 "devise_cible": row.devise_cible, "taux": row.taux,
                 "provenance": row.source_taux, "nature": row.nature,
                 "date_valeur": row.date_valeur, "finalite": row.finalite}
                for row in snapshots]

    def lier_conversion_p1(self, *, organisation_id, site_id, dossier_id, payment_id,
                           snapshot_id, acteur_id):
        payment = self._payment(organisation_id, site_id, dossier_id, payment_id, lock=True)
        if payment.statut != "ENREGISTRE":
            raise ImportPaymentError("PAIEMENT_INACTIF", "Un paiement annulé ne peut pas recevoir de conversion P1.")
        eligible = {row["snapshot_id"]: row for row in self.conversions_p1_eligibles(
            organisation_id=organisation_id, site_id=site_id, dossier_id=dossier_id,
            payment_id=payment_id)}
        if snapshot_id not in eligible:
            raise ImportPaymentError("SNAPSHOT_P1_NON_ELIGIBLE", "Le snapshot P1 doit correspondre au montant, aux devises, à la date de paiement et à la finalité VALIDATION.")
        snapshot = self.s.get(SnapshotConversionModel, snapshot_id)
        existing = self.s.scalar(select(ConversionPaiementImportModel).where(
            ConversionPaiementImportModel.snapshot_conversion_id == snapshot.id))
        if existing:
            if existing.paiement_id != payment_id:
                raise ImportPaymentError("SNAPSHOT_P1_DEJA_LIE", "Ce snapshot P1 est déjà associé à un autre paiement.")
            return {"convertible": True, "conversion_id": existing.id_conversion,
                    "snapshot_p1_id": snapshot.id, "montant_local": str(snapshot.montant_converti),
                    "devise_locale": snapshot.devise_cible, "taux": str(snapshot.taux),
                    "provenance": snapshot.source_taux, "date_valeur": snapshot.date_valeur}
        row = ConversionPaiementImportModel(organisation_id=organisation_id,
            site_id=site_id, dossier_id=dossier_id, fournisseur_id=payment.fournisseur_id,
            paiement_id=payment_id, snapshot_conversion_id=snapshot.id, acteur_id=acteur_id)
        self.s.add(row)
        self.s.flush()
        self._event(payment, "CONVERSION_P1_LIEE", acteur_id,
            {"snapshot_id": str(snapshot.id), "montant_converti": str(snapshot.montant_converti),
             "devise": snapshot.devise_cible, "taux": str(snapshot.taux),
             "source_taux": snapshot.source_taux, "date_valeur": _iso(snapshot.date_valeur)},
            f"snapshot:{snapshot.id}")
        return {"convertible": True, "conversion_id": row.id_conversion,
                "snapshot_p1_id": snapshot.id, "montant_local": str(snapshot.montant_converti),
                "devise_locale": snapshot.devise_cible, "taux": str(snapshot.taux),
                "provenance": snapshot.source_taux, "date_valeur": snapshot.date_valeur}

    def deposer_justificatif(self, *, organisation_id, site_id, dossier_id, payment_id,
                            acteur_id, content: bytes, media_type: str, filename: str | None = None):
        payment = self._payment(organisation_id, site_id, dossier_id, payment_id, lock=True)
        if payment.statut != "ENREGISTRE":
            raise ImportPaymentError("PAIEMENT_INACTIF", "Un justificatif ne peut être ajouté qu'à un paiement actif.")
        allowed = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
        if media_type not in allowed or not content or len(content) > 20 * 1024 * 1024:
            raise ImportPaymentError("JUSTIFICATIF_INVALIDE", "Formats autorisés : PDF, JPEG ou PNG, 20 Mo maximum.")
        # Check content signatures; request MIME alone is not trusted.
        signatures = {"application/pdf": b"%PDF-", "image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}
        if not content.startswith(signatures[media_type]):
            raise ImportPaymentError("JUSTIFICATIF_INVALIDE", "Le contenu ne correspond pas au format déclaré.")
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value:
            raise ImportPaymentError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        root = Path(root_value).expanduser().resolve()
        token = uuid4().hex
        relative = Path("p8-paiements") / str(organisation_id) / str(payment_id) / f"{token}{allowed[media_type]}"
        path = (root / relative).resolve()
        if root not in path.parents:
            raise ImportPaymentError("CHEMIN_STOCKAGE_INVALIDE", "Le chemin privé du justificatif est invalide.")
        path.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation prevents overwriting another evidence file.
        with path.open("xb") as stream:
            stream.write(content)
        digest = hashlib.sha256(content).hexdigest()
        row = JustificatifPaiementImportModel(organisation_id=organisation_id,
            site_id=site_id, dossier_id=dossier_id, fournisseur_id=payment.fournisseur_id,
            paiement_id=payment_id, sha256=digest, media_type=media_type,
            taille_octets=len(content), cle_stockage_prive=relative.as_posix(), depose_par=acteur_id)
        try:
            self.s.add(row)
            self.s.flush()
            self._event(payment, "JUSTIFICATIF_AJOUTE", acteur_id,
                {"id_justificatif": str(row.id_justificatif), "sha256": digest,
                 "taille_octets": len(content), "media_type": media_type},
                f"evidence:{digest}")
        except Exception:
            self.s.rollback()
            # The randomly named file is not exposed if the DB transaction fails.
            path.unlink(missing_ok=True)
            raise
        return {"id_justificatif": row.id_justificatif, "sha256": digest,
                "taille_octets": len(content), "media_type": media_type}

    def lire_justificatif(self, *, organisation_id, site_id, dossier_id, payment_id, evidence_id):
        self._payment(organisation_id, site_id, dossier_id, payment_id)
        row = self.s.scalar(select(JustificatifPaiementImportModel).where(
            JustificatifPaiementImportModel.id_justificatif == evidence_id,
            JustificatifPaiementImportModel.organisation_id == organisation_id,
            JustificatifPaiementImportModel.site_id == site_id,
            JustificatifPaiementImportModel.dossier_id == dossier_id,
            JustificatifPaiementImportModel.paiement_id == payment_id))
        if row is None:
            raise LookupError("Justificatif introuvable.")
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value:
            raise ImportPaymentError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        root = Path(root_value).expanduser().resolve()
        path = (root / row.cle_stockage_prive).resolve()
        if root not in path.parents or not path.is_file():
            raise ImportPaymentError("JUSTIFICATIF_INDISPONIBLE", "Le justificatif privé est indisponible.")
        content = path.read_bytes()
        if len(content) != row.taille_octets or hashlib.sha256(content).hexdigest() != row.sha256:
            raise ImportPaymentError("JUSTIFICATIF_INTEGRITE_INVALIDE", "L'intégrité du justificatif ne peut être vérifiée.")
        return content, row.media_type
