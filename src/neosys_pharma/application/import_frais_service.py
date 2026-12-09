"""Services transactionnels pour les frais P8; aucun calcul de coût de revient."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from neosys_pharma.domain.import_frais import (
    ErreurFraisImport, montant_exact, soldes_par_categorie_statut_devise,
    valider_creation, valider_version,
)
from neosys_pharma.infrastructure.commandes_fournisseur_models import (
    CommandeFournisseurModel, LigneCommandeFournisseurModel,
)
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel
from neosys_pharma.infrastructure.import_dossier_models import DossierImportCommandeModel, DossierImportModel
from neosys_pharma.infrastructure.import_expedition_models import ExpeditionImportModel
from neosys_pharma.infrastructure.import_frais_models import (
    ConversionFraisImportModel, FraisImportModel, JustificatifFraisImportModel,
    VersionFraisImportModel,
)
from neosys_pharma.infrastructure.monnaie_models import DeviseModel, OrganisationMonnaieModel, SnapshotConversionModel


class ImportFeeError(ErreurFraisImport):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


class ImportFeeService:
    """Les mutations versionnent les faits. Le contrôleur décide du commit."""

    def __init__(self, session):
        self.s = session

    def _dossier(self, org, site, dossier_id, *, lock=False):
        stmt = select(DossierImportModel).where(
            DossierImportModel.id_dossier == dossier_id,
            DossierImportModel.organisation_id == org,
            DossierImportModel.site_id == site,
        )
        if lock:
            stmt = stmt.with_for_update()
        row = self.s.scalar(stmt)
        if row is None:
            raise LookupError("Dossier d'importation introuvable dans ce site.")
        return row

    def _open_dossier(self, org, site, dossier_id, *, lock=False):
        row = self._dossier(org, site, dossier_id, lock=lock)
        if row.statut not in {"BROUILLON", "OUVERT"}:
            raise ImportFeeError("DOSSIER_FERME", "Les frais ne peuvent être modifiés que dans un dossier ouvert.")
        return row

    def _root(self, org, site, dossier_id, fee_id, *, lock=False):
        stmt = select(FraisImportModel).where(
            FraisImportModel.id_frais == fee_id,
            FraisImportModel.organisation_id == org,
            FraisImportModel.site_id == site,
            FraisImportModel.dossier_id == dossier_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        row = self.s.scalar(stmt)
        if row is None:
            raise LookupError("Frais introuvable dans ce dossier.")
        return row

    def _versions(self, root):
        return list(self.s.scalars(select(VersionFraisImportModel).where(
            VersionFraisImportModel.frais_id == root.id_frais,
            VersionFraisImportModel.organisation_id == root.organisation_id,
            VersionFraisImportModel.site_id == root.site_id,
            VersionFraisImportModel.dossier_id == root.dossier_id,
        ).order_by(VersionFraisImportModel.revision)))

    def _current(self, root, *, lock=False):
        stmt = select(VersionFraisImportModel).where(
            VersionFraisImportModel.frais_id == root.id_frais,
            VersionFraisImportModel.organisation_id == root.organisation_id,
        ).order_by(VersionFraisImportModel.revision.desc()).limit(1)
        if lock:
            stmt = stmt.with_for_update()
        row = self.s.scalar(stmt)
        if row is None:
            raise RuntimeError("Le frais ne possède aucune version initiale.")
        return row

    def _require_active_currency(self, code, *, historical_code=None):
        currency = self.s.get(DeviseModel, code)
        if currency is None or (not currency.active and code != historical_code):
            raise ImportFeeError("DEVISE_P1_INACTIVE", "La devise doit exister et être active dans le référentiel P1.")

    def _verify_links(self, *, organisation_id, site_id, dossier_id,
                      classification, portee_commune, fournisseur_id,
                      commande_id, ligne_commande_id, expedition_id):
        order = None
        if commande_id:
            order = self.s.scalar(select(CommandeFournisseurModel).join(
                DossierImportCommandeModel,
                (DossierImportCommandeModel.commande_id == CommandeFournisseurModel.id_commande)
                & (DossierImportCommandeModel.organisation_id == CommandeFournisseurModel.organisation_id),
            ).where(
                CommandeFournisseurModel.id_commande == commande_id,
                CommandeFournisseurModel.organisation_id == organisation_id,
                CommandeFournisseurModel.site_id == site_id,
                CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION",
                DossierImportCommandeModel.dossier_id == dossier_id,
                DossierImportCommandeModel.site_id == site_id,
                DossierImportCommandeModel.actif.is_(True),
            ))
            if order is None:
                raise ImportFeeError("COMMANDE_HORS_DOSSIER", "La commande doit être une commande P6 IMPORTATION active de ce dossier.")
        if classification == "SPECIFIQUE":
            line = self.s.scalar(select(LigneCommandeFournisseurModel).where(
                LigneCommandeFournisseurModel.id_ligne == ligne_commande_id,
                LigneCommandeFournisseurModel.commande_id == commande_id,
                LigneCommandeFournisseurModel.organisation_id == organisation_id,
            ))
            if line is None or order is None:
                raise ImportFeeError("LIGNE_P6_HORS_COMMANDE", "La ligne bénéficiaire doit appartenir à la commande P6 désignée.")
            if fournisseur_id and order.fournisseur_id != fournisseur_id:
                raise ImportFeeError("FOURNISSEUR_HORS_COMMANDE", "Le fournisseur du frais ne correspond pas à la commande bénéficiaire.")
        if portee_commune == "FOURNISSEUR":
            if fournisseur_id is None or not self._supplier_in_dossier(organisation_id, site_id, dossier_id, fournisseur_id):
                raise ImportFeeError("FOURNISSEUR_HORS_DOSSIER", "Le fournisseur de portée doit être représenté par une commande active du dossier.")
        if portee_commune == "EXPEDITION" or expedition_id:
            expedition = self.s.scalar(select(ExpeditionImportModel).where(
                ExpeditionImportModel.id_expedition == expedition_id,
                ExpeditionImportModel.organisation_id == organisation_id,
                ExpeditionImportModel.site_id == site_id,
                ExpeditionImportModel.dossier_id == dossier_id,
            ))
            if expedition is None:
                raise ImportFeeError("EXPEDITION_HORS_DOSSIER", "L'expédition doit appartenir au même dossier et au même site.")
        if portee_commune == "COMMANDE" and order is None:
            raise ImportFeeError("COMMANDE_HORS_DOSSIER", "La portée commune COMMANDE exige une commande active du dossier.")

    def _supplier_in_dossier(self, org, site, dossier_id, supplier_id):
        return self.s.scalar(select(CommandeFournisseurModel.id_commande).join(
            DossierImportCommandeModel,
            (DossierImportCommandeModel.commande_id == CommandeFournisseurModel.id_commande)
            & (DossierImportCommandeModel.organisation_id == CommandeFournisseurModel.organisation_id),
        ).where(
            DossierImportCommandeModel.organisation_id == org,
            DossierImportCommandeModel.site_id == site,
            DossierImportCommandeModel.dossier_id == dossier_id,
            DossierImportCommandeModel.actif.is_(True),
            CommandeFournisseurModel.fournisseur_id == supplier_id,
            CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION",
        ).limit(1)) is not None

    @staticmethod
    def _version_payload(row):
        return {
            "id_version": row.id_version, "revision": row.revision,
            "nature_version": row.nature_version, "montant": row.montant,
            "devise": row.devise, "date_frais": row.date_frais,
            "beneficiaire_paiement": row.beneficiaire_paiement,
            "reference_document": row.reference_document, "statut": row.statut,
            "base_ventilation": row.base_ventilation,
            "provenance": row.provenance, "motif": row.motif,
            "cree_par": row.cree_par, "cree_le": row.cree_le,
        }

    def _detail(self, root):
        versions = self._versions(root)
        current = versions[-1]
        evidence = list(self.s.scalars(select(JustificatifFraisImportModel).where(
            JustificatifFraisImportModel.frais_id == root.id_frais,
            JustificatifFraisImportModel.organisation_id == root.organisation_id,
        ).order_by(JustificatifFraisImportModel.depose_le)))
        conversions = list(self.s.scalars(select(ConversionFraisImportModel).where(
            ConversionFraisImportModel.id_version == current.id_version,
            ConversionFraisImportModel.organisation_id == root.organisation_id,
        )))
        converted = []
        for link in conversions:
            snapshot = self.s.get(SnapshotConversionModel, link.snapshot_conversion_id)
            if snapshot:
                converted.append({"snapshot_p1_id": snapshot.id,
                    "montant_converti": snapshot.montant_converti,
                    "devise_cible": snapshot.devise_cible, "taux": snapshot.taux,
                    "provenance": snapshot.source_taux, "date_valeur": snapshot.date_valeur})
        return {
            "id_frais": root.id_frais, "organisation_id": root.organisation_id,
            "site_id": root.site_id, "dossier_id": root.dossier_id,
            "reference": root.reference, "categorie": root.categorie,
            "classification": root.classification, "portee_commune": root.portee_commune,
            "base_ventilation": root.base_ventilation,
            "fournisseur_id": root.fournisseur_id, "commande_id": root.commande_id,
            "ligne_commande_id": root.ligne_commande_id, "expedition_id": root.expedition_id,
            "cree_par": root.cree_par, "cree_le": root.cree_le,
            "version_courante": self._version_payload(current),
            "historique": [self._version_payload(version) for version in versions],
            "justificatifs": [{"id_justificatif": doc.id_justificatif,
                "version_id": doc.id_version, "sha256": doc.sha256,
                "media_type": doc.media_type, "taille_octets": doc.taille_octets,
                "depose_par": doc.depose_par, "depose_le": doc.depose_le}
                for doc in evidence],
            "conversions_p1": converted,
        }

    def lister(self, *, organisation_id, site_id, dossier_id):
        self._dossier(organisation_id, site_id, dossier_id)
        roots = list(self.s.scalars(select(FraisImportModel).where(
            FraisImportModel.organisation_id == organisation_id,
            FraisImportModel.site_id == site_id,
            FraisImportModel.dossier_id == dossier_id,
        ).order_by(FraisImportModel.cree_le.desc(), FraisImportModel.reference)))
        details = [self._detail(root) for root in roots]
        current_rows = [{"categorie": row["categorie"],
                         "statut": row["version_courante"]["statut"],
                         "devise": row["version_courante"]["devise"],
                         "montant": row["version_courante"]["montant"]}
                        for row in details]
        return {"items": details,
                "synthese": soldes_par_categorie_statut_devise(current_rows),
                "ventilation_calculee": False,
                "cout_de_revient_calcule": False}

    def detail(self, *, organisation_id, site_id, dossier_id, frais_id):
        return self._detail(self._root(organisation_id, site_id, dossier_id, frais_id))

    def references_saisies(self, *, organisation_id, site_id, dossier_id):
        """Référentiels de choix issus des commandes et expéditions P6/P8 réelles."""
        self._dossier(organisation_id, site_id, dossier_id)
        orders = self.s.execute(select(CommandeFournisseurModel, FournisseurModel)
            .join(DossierImportCommandeModel,
                (DossierImportCommandeModel.commande_id == CommandeFournisseurModel.id_commande)
                & (DossierImportCommandeModel.organisation_id == CommandeFournisseurModel.organisation_id))
            .join(FournisseurModel,
                (FournisseurModel.id_fournisseur == CommandeFournisseurModel.fournisseur_id)
                & (FournisseurModel.organisation_id == CommandeFournisseurModel.organisation_id))
            .where(DossierImportCommandeModel.organisation_id == organisation_id,
                DossierImportCommandeModel.site_id == site_id,
                DossierImportCommandeModel.dossier_id == dossier_id,
                DossierImportCommandeModel.actif.is_(True),
                CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION")
            .order_by(CommandeFournisseurModel.reference)).all()
        order_items, line_items, suppliers = [], [], {}
        for order, supplier in orders:
            order_items.append({"id": order.id_commande, "reference": order.reference,
                                "fournisseur_id": supplier.id_fournisseur,
                                "fournisseur": supplier.nom})
            suppliers[str(supplier.id_fournisseur)] = supplier.nom
            lines = self.s.execute(select(LigneCommandeFournisseurModel, ProduitModel, ConditionnementModel)
                .join(ProduitModel,
                    (ProduitModel.id_produit == LigneCommandeFournisseurModel.produit_id)
                    & (ProduitModel.organisation_id == LigneCommandeFournisseurModel.organisation_id))
                .join(ConditionnementModel,
                    (ConditionnementModel.id_conditionnement == LigneCommandeFournisseurModel.conditionnement_id)
                    & (ConditionnementModel.organisation_id == LigneCommandeFournisseurModel.organisation_id))
                .where(LigneCommandeFournisseurModel.commande_id == order.id_commande,
                    LigneCommandeFournisseurModel.organisation_id == organisation_id)
                .order_by(ProduitModel.nom, ConditionnementModel.libelle)).all()
            for line, product, packaging in lines:
                line_items.append({"id": line.id_ligne, "commande_id": order.id_commande,
                    "reference_commande": order.reference, "produit": product.nom,
                    "conditionnement": packaging.libelle})
        expeditions = list(self.s.scalars(select(ExpeditionImportModel).where(
            ExpeditionImportModel.organisation_id == organisation_id,
            ExpeditionImportModel.site_id == site_id,
            ExpeditionImportModel.dossier_id == dossier_id,
            ExpeditionImportModel.statut != "ANNULEE",
        ).order_by(ExpeditionImportModel.reference)))
        currencies = list(self.s.scalars(select(DeviseModel).where(
            DeviseModel.active.is_(True)).order_by(DeviseModel.code)))
        return {"commandes": order_items, "lignes": line_items,
                "fournisseurs": [{"id": key, "nom": value} for key, value in suppliers.items()],
                "expeditions": [{"id": row.id_expedition, "reference": row.reference,
                    "transporteur": row.transporteur} for row in expeditions],
                "devises": [{"code": row.code, "nom": row.nom} for row in currencies]}

    def creer(self, *, organisation_id, site_id, dossier_id, acteur_id,
              reference, categorie, classification, portee_commune,
              base_ventilation, fournisseur_id, commande_id,
              ligne_commande_id, expedition_id, montant, devise, date_frais,
              beneficiaire_paiement, reference_document, statut,
              provenance, cle_idempotence):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        ref, category = valider_creation(reference=reference, categorie=categorie,
            classification=classification, portee_commune=portee_commune,
            base_ventilation=base_ventilation, commande_id=commande_id,
            ligne_commande_id=ligne_commande_id, fournisseur_id=fournisseur_id,
            expedition_id=expedition_id,
            documente=bool(" ".join((reference_document or "").split())
                or any(value not in (None, "", {}, []) for value in (provenance or {}).values())))
        if not cle_idempotence:
            raise ImportFeeError("CLE_IDEMPOTENCE_REQUISE", "Une clé Idempotency-Key est obligatoire.")
        amount, currency, payee = valider_version(montant=montant,
            devise=devise, date_frais=date_frais, beneficiaire=beneficiaire_paiement,
            reference_document=reference_document, statut=statut,
            nature_version="CREATION", motif=None)
        self._require_active_currency(currency)
        normalized_document = " ".join((reference_document or "").split()) or None
        normalized_provenance = provenance or {}
        request_fingerprint = (
            dossier_id, site_id, ref, category, classification, portee_commune,
            base_ventilation, fournisseur_id, commande_id, ligne_commande_id,
            expedition_id, amount, currency, date_frais, payee, normalized_document,
            json.dumps(normalized_provenance, sort_keys=True, ensure_ascii=False),
        )
        previous = self.s.scalar(select(FraisImportModel).where(
            FraisImportModel.organisation_id == organisation_id,
            FraisImportModel.cle_idempotence == cle_idempotence))
        if previous:
            current = self._detail(previous)
            old = current["historique"][0]
            if previous.cree_par != acteur_id:
                raise ImportFeeError("IDEMPOTENCY_CONFLICT", "Cette clé de création appartient à un autre acteur.")
            prior_fingerprint = (
                previous.dossier_id, previous.site_id, previous.reference,
                previous.categorie, previous.classification, previous.portee_commune,
                previous.base_ventilation, previous.fournisseur_id, previous.commande_id,
                previous.ligne_commande_id, previous.expedition_id, old["montant"],
                old["devise"], old["date_frais"], old["beneficiaire_paiement"],
                old["reference_document"], json.dumps(old["provenance"] or {}, sort_keys=True, ensure_ascii=False),
            )
            if prior_fingerprint != request_fingerprint:
                raise ImportFeeError("IDEMPOTENCY_CONFLICT", "Cette clé a déjà servi à une création de frais différente.")
            return current
        if dossier.statut not in {"BROUILLON", "OUVERT"}:
            raise ImportFeeError("DOSSIER_FERME", "Les frais ne peuvent être créés que dans un dossier ouvert.")
        self._verify_links(organisation_id=organisation_id, site_id=site_id,
            dossier_id=dossier_id, classification=classification,
            portee_commune=portee_commune, fournisseur_id=fournisseur_id,
            commande_id=commande_id, ligne_commande_id=ligne_commande_id,
            expedition_id=expedition_id)
        root = FraisImportModel(organisation_id=organisation_id,
            site_id=site_id, dossier_id=dossier_id, reference=ref, categorie=category,
            classification=classification, portee_commune=portee_commune,
            base_ventilation=base_ventilation, fournisseur_id=fournisseur_id,
            commande_id=commande_id, ligne_commande_id=ligne_commande_id,
            expedition_id=expedition_id, cle_idempotence=cle_idempotence,
            cree_par=acteur_id)
        self.s.add(root)
        self.s.flush()
        version = VersionFraisImportModel(organisation_id=organisation_id,
            site_id=site_id, dossier_id=dossier_id, frais_id=root.id_frais,
            revision=1, nature_version="CREATION", montant=amount, devise=currency,
            date_frais=date_frais, beneficiaire_paiement=payee,
            reference_document=(reference_document or "").strip() or None,
            statut=statut, base_ventilation=base_ventilation,
            provenance=normalized_provenance, cle_idempotence=f"{cle_idempotence}:v1",
            cree_par=acteur_id)
        self.s.add(version)
        self.s.flush()
        return self._detail(root)

    def _append_version(self, *, root, current, actor, amount, currency,
                        date_frais, payee, document, status, provenance,
                        nature, motif, idempotency_key):
        row = VersionFraisImportModel(
            organisation_id=root.organisation_id, site_id=root.site_id,
            dossier_id=root.dossier_id, frais_id=root.id_frais,
            revision=current.revision + 1, nature_version=nature,
            montant=amount, devise=currency, date_frais=date_frais,
            beneficiaire_paiement=payee, reference_document=document,
            statut=status, base_ventilation=root.base_ventilation,
            provenance=provenance or {}, motif=(motif or None),
            cle_idempotence=idempotency_key, cree_par=actor)
        self.s.add(row)
        self.s.flush()
        return row

    def changer_statut(self, *, organisation_id, site_id, dossier_id, frais_id,
                       acteur_id, revision, statut, motif, cle_idempotence):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        root = self._root(organisation_id, site_id, dossier_id, frais_id, lock=True)
        current = self._current(root, lock=True)
        if not cle_idempotence:
            raise ImportFeeError("CLE_IDEMPOTENCE_REQUISE", "Une clé Idempotency-Key est obligatoire.")
        reason = " ".join((motif or "").split())
        previous = self.s.scalar(select(VersionFraisImportModel).where(
            VersionFraisImportModel.organisation_id == organisation_id,
            VersionFraisImportModel.cle_idempotence == cle_idempotence))
        if previous:
            if (previous.frais_id, previous.nature_version, previous.statut, previous.motif) != (
                    frais_id, "TRANSITION", statut, reason):
                raise ImportFeeError("IDEMPOTENCY_CONFLICT", "Cette clé a déjà servi à une transition différente.")
            return self._detail(root)
        if dossier.statut not in {"BROUILLON", "OUVERT"}:
            raise ImportFeeError("DOSSIER_FERME", "Le statut d'un frais ne peut être modifié que dans un dossier ouvert.")
        if current.revision != revision:
            raise ImportFeeError("REVISION_CONFLICT", "Le frais a changé depuis son affichage; rechargez-le avant de poursuivre.")
        evidence = self.s.scalar(select(JustificatifFraisImportModel.id_justificatif).where(
            JustificatifFraisImportModel.frais_id == frais_id,
            JustificatifFraisImportModel.organisation_id == organisation_id,
            JustificatifFraisImportModel.site_id == site_id,
            JustificatifFraisImportModel.dossier_id == dossier_id).limit(1)) is not None
        amount, currency, payee = valider_version(montant=current.montant,
            devise=current.devise, date_frais=current.date_frais,
            beneficiaire=current.beneficiaire_paiement,
            reference_document=current.reference_document, statut=statut,
            nature_version="TRANSITION", motif=reason, ancien_statut=current.statut,
            justificatif_present=evidence)
        self._append_version(root=root, current=current, actor=acteur_id,
            amount=amount, currency=currency, date_frais=current.date_frais,
            payee=payee, document=current.reference_document, status=statut,
            provenance=current.provenance, nature="TRANSITION", motif=reason,
            idempotency_key=cle_idempotence)
        return self._detail(root)

    def corriger(self, *, organisation_id, site_id, dossier_id, frais_id,
                 acteur_id, revision, montant, devise, date_frais,
                 beneficiaire_paiement, reference_document, provenance,
                 motif, cle_idempotence):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        root = self._root(organisation_id, site_id, dossier_id, frais_id, lock=True)
        current = self._current(root, lock=True)
        if current.revision != revision:
            raise ImportFeeError("REVISION_CONFLICT", "Le frais a changé depuis son affichage; rechargez-le avant de poursuivre.")
        if not cle_idempotence:
            raise ImportFeeError("CLE_IDEMPOTENCE_REQUISE", "Une clé Idempotency-Key est obligatoire.")
        amount, currency, payee = valider_version(montant=montant,
            devise=devise, date_frais=date_frais, beneficiaire=beneficiaire_paiement,
            reference_document=reference_document, statut=current.statut,
            nature_version="CORRECTION", motif=motif, ancien_statut=current.statut)
        self._require_active_currency(currency, historical_code=current.devise)
        document = " ".join((reference_document or "").split()) or None
        reason = " ".join((motif or "").split())
        normalized_provenance = provenance or {}
        previous = self.s.scalar(select(VersionFraisImportModel).where(
            VersionFraisImportModel.organisation_id == organisation_id,
            VersionFraisImportModel.cle_idempotence == cle_idempotence))
        if previous:
            same = (previous.frais_id == frais_id and previous.nature_version == "CORRECTION"
                and previous.statut == current.statut and previous.montant == amount
                and previous.devise == currency and previous.date_frais == date_frais
                and previous.beneficiaire_paiement == payee
                and previous.reference_document == document and previous.motif == reason
                and (previous.provenance or {}) == normalized_provenance)
            if not same:
                raise ImportFeeError("IDEMPOTENCY_CONFLICT", "Cette clé a déjà servi à une correction différente.")
            return self._detail(root)
        if dossier.statut not in {"BROUILLON", "OUVERT"}:
            raise ImportFeeError("DOSSIER_FERME", "Un frais ne peut être corrigé que dans un dossier ouvert.")
        if current.revision != revision:
            raise ImportFeeError("REVISION_CONFLICT", "Le frais a changé depuis son affichage; rechargez-le avant de poursuivre.")
        self._append_version(root=root, current=current, actor=acteur_id,
            amount=amount, currency=currency, date_frais=date_frais,
            payee=payee, document=document, status=current.statut,
            provenance=normalized_provenance, nature="CORRECTION", motif=reason,
            idempotency_key=cle_idempotence)
        return self._detail(root)

    def conversions_p1_eligibles(self, *, organisation_id, site_id, dossier_id, frais_id):
        root = self._root(organisation_id, site_id, dossier_id, frais_id)
        version = self._current(root)
        if version.statut != "JUSTIFIE":
            return []
        config = self.s.get(OrganisationMonnaieModel, organisation_id)
        if config is None or version.devise == config.devise_reference:
            return []
        rows = self.s.scalars(select(SnapshotConversionModel).where(
            SnapshotConversionModel.organisation_id == organisation_id,
            SnapshotConversionModel.devise_source == version.devise,
            SnapshotConversionModel.devise_cible == config.devise_reference,
            SnapshotConversionModel.montant_original == version.montant,
            SnapshotConversionModel.date_valeur == version.date_frais,
            SnapshotConversionModel.finalite == "VALIDATION",
        ).order_by(SnapshotConversionModel.cree_le.desc()))
        return [{"snapshot_id": row.id, "montant_original": row.montant_original,
                 "devise_source": row.devise_source, "montant_converti": row.montant_converti,
                 "devise_cible": row.devise_cible, "taux": row.taux,
                 "provenance": row.source_taux, "date_valeur": row.date_valeur}
                for row in rows]

    def lier_conversion_p1(self, *, organisation_id, site_id, dossier_id,
                           frais_id, snapshot_id, acteur_id):
        root = self._root(organisation_id, site_id, dossier_id, frais_id, lock=True)
        version = self._current(root, lock=True)
        eligible = {row["snapshot_id"] for row in self.conversions_p1_eligibles(
            organisation_id=organisation_id, site_id=site_id,
            dossier_id=dossier_id, frais_id=frais_id)}
        if snapshot_id not in eligible:
            raise ImportFeeError("SNAPSHOT_P1_NON_ELIGIBLE", "Seul un snapshot P1 VALIDATION correspondant exactement au montant, à la devise et à la date peut être lié.")
        existing = self.s.scalar(select(ConversionFraisImportModel).where(
            ConversionFraisImportModel.id_version == version.id_version))
        if existing:
            if existing.snapshot_conversion_id != snapshot_id:
                raise ImportFeeError("CONVERSION_DEJA_LIEE", "Un seul snapshot P1 historique peut être lié à cette version de frais.")
            return {"id_conversion": existing.id_conversion, "snapshot_p1_id": snapshot_id}
        snapshot = self.s.get(SnapshotConversionModel, snapshot_id)
        row = ConversionFraisImportModel(organisation_id=organisation_id,
            site_id=site_id, dossier_id=dossier_id, frais_id=frais_id,
            id_version=version.id_version, snapshot_conversion_id=snapshot_id,
            acteur_id=acteur_id)
        self.s.add(row)
        self.s.flush()
        return {"id_conversion": row.id_conversion, "snapshot_p1_id": snapshot_id,
                "montant_converti": snapshot.montant_converti,
                "devise_cible": snapshot.devise_cible, "taux": snapshot.taux,
                "provenance": snapshot.source_taux, "date_valeur": snapshot.date_valeur}

    def deposer_justificatif(self, *, organisation_id, site_id, dossier_id,
                             frais_id, acteur_id, content: bytes, media_type: str):
        root = self._root(organisation_id, site_id, dossier_id, frais_id, lock=True)
        version = self._current(root, lock=True)
        allowed = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
        signatures = {"application/pdf": b"%PDF-", "image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}
        if media_type not in allowed or not content or len(content) > 20 * 1024 * 1024 or not content.startswith(signatures.get(media_type, b"\x00")):
            raise ImportFeeError("JUSTIFICATIF_INVALIDE", "Formats autorisés : PDF, JPEG ou PNG, 20 Mo maximum; le contenu doit correspondre au format.")
        digest = hashlib.sha256(content).hexdigest()
        existing = self.s.scalar(select(JustificatifFraisImportModel).where(
            JustificatifFraisImportModel.frais_id == frais_id,
            JustificatifFraisImportModel.organisation_id == organisation_id,
            JustificatifFraisImportModel.sha256 == digest))
        if existing:
            return {"id_justificatif": existing.id_justificatif,
                    "sha256": digest, "taille_octets": existing.taille_octets,
                    "media_type": existing.media_type, "version_id": existing.id_version}
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value:
            raise ImportFeeError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        storage_root = Path(root_value).expanduser().resolve()
        relative = Path("p8-frais") / str(organisation_id) / str(frais_id) / f"{uuid4().hex}{allowed[media_type]}"
        path = (storage_root / relative).resolve()
        if storage_root not in path.parents:
            raise ImportFeeError("CHEMIN_STOCKAGE_INVALIDE", "Chemin de justificatif invalide.")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(content)
        row = JustificatifFraisImportModel(organisation_id=organisation_id,
            site_id=site_id, dossier_id=dossier_id, frais_id=frais_id,
            id_version=version.id_version, sha256=digest, media_type=media_type,
            taille_octets=len(content), cle_stockage_prive=relative.as_posix(),
            depose_par=acteur_id)
        self.s.info.setdefault("p8_fee_pending_private_files", []).append(path)
        self.s.add(row)
        self.s.flush()
        return {"id_justificatif": row.id_justificatif,
                "sha256": digest, "taille_octets": len(content),
                "media_type": media_type, "version_id": version.id_version}

    def lire_justificatif(self, *, organisation_id, site_id, dossier_id,
                          frais_id, evidence_id):
        self._root(organisation_id, site_id, dossier_id, frais_id)
        row = self.s.scalar(select(JustificatifFraisImportModel).where(
            JustificatifFraisImportModel.id_justificatif == evidence_id,
            JustificatifFraisImportModel.organisation_id == organisation_id,
            JustificatifFraisImportModel.site_id == site_id,
            JustificatifFraisImportModel.dossier_id == dossier_id,
            JustificatifFraisImportModel.frais_id == frais_id))
        if row is None:
            raise LookupError("Justificatif de frais introuvable.")
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value:
            raise ImportFeeError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        storage_root = Path(root_value).expanduser().resolve()
        path = (storage_root / row.cle_stockage_prive).resolve()
        if storage_root not in path.parents or not path.is_file():
            raise ImportFeeError("JUSTIFICATIF_INDISPONIBLE", "Le justificatif privé est indisponible.")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != row.sha256:
            raise ImportFeeError("JUSTIFICATIF_INTEGRETE", "L'empreinte du justificatif ne correspond plus au document stocké.")
        return content, row.media_type
