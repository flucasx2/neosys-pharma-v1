"""Enregistrement versionné et rapprochement de factures définitives P7."""
from __future__ import annotations

import hashlib
import os
import re
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import func, select

from neosys_pharma.domain.facture_fournisseur import ecarts_ligne_facture, empreinte_contenu, valider_montants
from neosys_pharma.infrastructure.commandes_fournisseur_models import CommandeFournisseurModel, LigneCommandeFournisseurModel
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel
from neosys_pharma.infrastructure.facture_fournisseur_models import (
    EvenementFactureFournisseurModel, FactureFournisseurModel,
    LigneFactureFournisseurModel, VersionFactureFournisseurModel,
    JustificatifFactureFournisseurModel,
)
from neosys_pharma.infrastructure.import_dossier_models import DossierImportCommandeModel, DossierImportModel
from neosys_pharma.infrastructure.monnaie_models import DeviseModel
from neosys_pharma.infrastructure.reception_models import BonReceptionModel, LigneBonReceptionModel


class SupplierInvoiceError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class SupplierInvoiceService:
    def __init__(self, session):
        self.s = session

    def lister(self, *, organisation_id, site_id, dossier_id=None, commande_id=None):
        stmt = select(FactureFournisseurModel).where(
            FactureFournisseurModel.organisation_id == organisation_id,
            FactureFournisseurModel.site_id == site_id,
        )
        if dossier_id:
            stmt = stmt.where(FactureFournisseurModel.dossier_id == dossier_id)
        rows = list(self.s.scalars(stmt.order_by(FactureFournisseurModel.date_facture.desc())))
        result = []
        for root in rows:
            versions = list(self.s.scalars(select(VersionFactureFournisseurModel).where(
                VersionFactureFournisseurModel.facture_id == root.id_facture,
                VersionFactureFournisseurModel.organisation_id == organisation_id,
            ).order_by(VersionFactureFournisseurModel.revision.desc())))
            if not versions:
                continue
            version = versions[0]
            lines = list(self.s.scalars(select(LigneFactureFournisseurModel).where(
                LigneFactureFournisseurModel.version_id == version.id_version,
                LigneFactureFournisseurModel.organisation_id == organisation_id,
                LigneFactureFournisseurModel.site_id == site_id,
            )))
            if commande_id and not any(line.commande_id == commande_id for line in lines):
                continue
            result.append(self._serialize(root, version, lines))
        return result

    @staticmethod
    def _fingerprint(payload):
        return empreinte_contenu(payload)

    def creer(self, *, organisation_id, site_id, fournisseur_id, reference_fournisseur,
              date_facture, devise, montant_ht, montant_taxes, montant_ttc,
              base_fiscale, conditions_fiscales, dossier_id, lignes, acteur_id,
              cle_idempotence):
        if not reference_fournisseur.strip():
            raise SupplierInvoiceError("REFERENCE_REQUISE", "La référence fournisseur est obligatoire.")
        try:
            valider_montants(montant_ht=montant_ht, montant_taxes=montant_taxes,
                             montant_ttc=montant_ttc, base_fiscale=base_fiscale)
        except ValueError as exc:
            raise SupplierInvoiceError("MONTANT_INVALIDE", str(exc)) from exc
        fingerprint = self._fingerprint({"supplier": fournisseur_id, "reference": reference_fournisseur.strip(),
            "date": date_facture, "currency": devise, "ht": montant_ht, "taxes": montant_taxes,
            "ttc": montant_ttc, "tax_basis": base_fiscale, "tax_terms": conditions_fiscales or {},
            "dossier": dossier_id, "lines": lignes})
        existing = self.s.scalar(select(VersionFactureFournisseurModel).where(
            VersionFactureFournisseurModel.organisation_id == organisation_id,
            VersionFactureFournisseurModel.cle_idempotence == cle_idempotence,
        ))
        if existing:
            if existing.fingerprint != fingerprint:
                raise SupplierInvoiceError("CLE_IDEMPOTENCE_CONFLIT", "Cette clé d'idempotence a déjà été utilisée pour un contenu différent.")
            return self.detail(organisation_id=organisation_id, site_id=site_id,
                               facture_id=existing.facture_id)
        supplier = self.s.scalar(select(FournisseurModel).where(
            FournisseurModel.id_fournisseur == fournisseur_id,
            FournisseurModel.organisation_id == organisation_id,
        ))
        if supplier is None:
            raise SupplierInvoiceError("FOURNISSEUR_HORS_PERIMETRE", "Le fournisseur n'appartient pas à cette organisation.")
        currency = self.s.get(DeviseModel, devise)
        if currency is None or not currency.active:
            raise SupplierInvoiceError("DEVISE_INCONNUE", "La devise doit exister et être active dans le référentiel P1.")
        dossier = None
        if dossier_id:
            dossier = self.s.scalar(select(DossierImportModel).where(
                DossierImportModel.id_dossier == dossier_id,
                DossierImportModel.organisation_id == organisation_id,
                DossierImportModel.site_id == site_id,
            ))
            if dossier is None:
                raise SupplierInvoiceError("DOSSIER_HORS_PERIMETRE", "Le dossier P8 n'appartient pas à ce site.")
        if not lignes:
            raise SupplierInvoiceError("LIGNES_REQUISES", "Une facture doit comporter au moins une ligne P6.")
        verified = []
        for item in lignes:
            if item["devise"] != devise:
                raise SupplierInvoiceError("DEVISE_LIGNE_INCOHERENTE", "Toutes les lignes d'une facture doivent conserver sa devise déclarée.")
            order = self.s.scalar(select(CommandeFournisseurModel).where(
                CommandeFournisseurModel.id_commande == item["commande_id"],
                CommandeFournisseurModel.organisation_id == organisation_id,
                CommandeFournisseurModel.site_id == site_id,
                CommandeFournisseurModel.fournisseur_id == fournisseur_id,
                CommandeFournisseurModel.statut.in_(("VALIDEE", "TRANSMISE")),
            ))
            if order is None:
                raise SupplierInvoiceError("COMMANDE_INELIGIBLE", "La ligne doit provenir d'une commande P6 validée du même fournisseur et site.")
            if dossier:
                linked = self.s.scalar(select(DossierImportCommandeModel.id_liaison).where(
                    DossierImportCommandeModel.organisation_id == organisation_id,
                    DossierImportCommandeModel.site_id == site_id,
                    DossierImportCommandeModel.dossier_id == dossier_id,
                    DossierImportCommandeModel.commande_id == order.id_commande,
                    DossierImportCommandeModel.actif.is_(True),
                ))
                if not linked or order.mode_approvisionnement != "IMPORTATION":
                    raise SupplierInvoiceError("COMMANDE_NON_RATTACHEE", "La commande doit être IMPORTATION et rattachée activement au dossier P8.")
            line = self.s.scalar(select(LigneCommandeFournisseurModel).where(
                LigneCommandeFournisseurModel.id_ligne == item["ligne_commande_id"],
                LigneCommandeFournisseurModel.organisation_id == organisation_id,
                LigneCommandeFournisseurModel.commande_id == order.id_commande,
            ))
            if line is None:
                raise SupplierInvoiceError("LIGNE_P6_HORS_PERIMETRE", "La ligne facturée ne correspond pas à la commande sélectionnée.")
            receipt = None
            receipt_line = None
            if item.get("bon_reception_id"):
                receipt = self.s.scalar(select(BonReceptionModel).where(
                    BonReceptionModel.id_bon == item["bon_reception_id"],
                    BonReceptionModel.organisation_id == organisation_id,
                    BonReceptionModel.site_id == site_id,
                    BonReceptionModel.commande_id == order.id_commande,
                    BonReceptionModel.statut == "CONFIRME",
                ))
                if receipt is None:
                    raise SupplierInvoiceError("RECEPTION_NON_CONFIRMEE", "Une référence P7 doit désigner une réception confirmée de cette commande.")
                receipt_line = self.s.scalar(select(LigneBonReceptionModel).where(
                    LigneBonReceptionModel.bon_id == receipt.id_bon,
                    LigneBonReceptionModel.organisation_id == organisation_id,
                    LigneBonReceptionModel.ligne_commande_id == line.id_ligne,
                ))
                if not receipt_line or (item.get("ligne_reception_id") and item["ligne_reception_id"] != receipt_line.id_ligne_reception):
                    raise SupplierInvoiceError("LIGNE_RECEPTION_INCOHERENTE", "La ligne P7 ne correspond pas à la ligne P6 facturée.")
            receipt_totals = self.s.execute(select(
                func.coalesce(func.sum(LigneBonReceptionModel.acceptee_payante), 0),
                func.coalesce(func.sum(LigneBonReceptionModel.acceptee_gratuite), 0),
            ).join(BonReceptionModel, BonReceptionModel.id_bon == LigneBonReceptionModel.bon_id).where(
                BonReceptionModel.organisation_id == organisation_id,
                BonReceptionModel.site_id == site_id,
                BonReceptionModel.commande_id == order.id_commande,
                BonReceptionModel.statut == "CONFIRME",
                LigneBonReceptionModel.ligne_commande_id == line.id_ligne,
            )).one()
            accepted_paid, accepted_free = int(receipt_totals[0]), int(receipt_totals[1])
            try:
                differences = ecarts_ligne_facture(
                    commande_payante=line.quantite,
                    commande_gratuite=(line.quantite_gratuite_acceptee_snapshot
                                        if line.quantite_gratuite_acceptee_snapshot is not None
                                        else line.quantite_ug_attendue or 0),
                    prix_commande=Decimal(str(line.prix_unitaire)) if line.prix_unitaire is not None else None,
                    devise_commande=line.devise, base_commande=line.base_prix_snapshot,
                    facture_payante=item["quantite_payante"], facture_gratuite=item["quantite_gratuite"],
                    prix_facture=item.get("prix_unitaire"), devise_facture=item["devise"],
                    base_facture=item["base_prix"],
                    recu_accepte_payant=accepted_paid,
                    recu_accepte_gratuit=accepted_free,
                )
            except ValueError as exc:
                raise SupplierInvoiceError("LIGNE_INVALIDE", str(exc)) from exc
            verified.append((order, line, receipt, receipt_line, item, differences,
                             accepted_paid, accepted_free))
        root = FactureFournisseurModel(
            organisation_id=organisation_id, site_id=site_id, fournisseur_id=fournisseur_id,
            dossier_id=dossier_id, reference_fournisseur=reference_fournisseur.strip(),
            date_facture=date_facture, cree_par=acteur_id,
        )
        self.s.add(root)
        self.s.flush()
        version = VersionFactureFournisseurModel(
            facture_id=root.id_facture, organisation_id=organisation_id, site_id=site_id,
            fournisseur_id=fournisseur_id, revision=1, date_facture=date_facture,
            devise=devise, montant_ht=montant_ht, montant_taxes=montant_taxes,
            montant_ttc=montant_ttc, base_fiscale=base_fiscale,
            conditions_fiscales=conditions_fiscales or {}, statut="ENREGISTREE",
            cle_idempotence=cle_idempotence, fingerprint=fingerprint, cree_par=acteur_id,
        )
        self.s.add(version)
        self.s.flush()
        for order, line, receipt, receipt_line, item, differences, accepted_paid, accepted_free in verified:
            self.s.add(LigneFactureFournisseurModel(
                version_id=version.id_version, facture_id=root.id_facture,
                organisation_id=organisation_id, site_id=site_id, fournisseur_id=fournisseur_id,
                commande_id=order.id_commande, ligne_commande_id=line.id_ligne,
                bon_reception_id=receipt.id_bon if receipt else None,
                ligne_reception_id=receipt_line.id_ligne_reception if receipt_line else None,
                quantite_payante=item["quantite_payante"], quantite_gratuite=item["quantite_gratuite"],
                quantite_commandee_payante_snapshot=line.quantite,
                quantite_commandee_gratuite_snapshot=(line.quantite_gratuite_acceptee_snapshot
                    if line.quantite_gratuite_acceptee_snapshot is not None else line.quantite_ug_attendue or 0),
                quantite_recue_acceptee_payante_snapshot=accepted_paid,
                quantite_recue_acceptee_gratuite_snapshot=accepted_free,
                prix_unitaire=item.get("prix_unitaire"), montant_ligne=item.get("montant_ligne"),
                devise=item["devise"], base_prix=item["base_prix"],
                description_snapshot="; ".join(ecart.code for ecart in differences) or None,
            ))
        self.s.add(EvenementFactureFournisseurModel(
            version_id=version.id_version, facture_id=root.id_facture,
            organisation_id=organisation_id, site_id=site_id, fournisseur_id=fournisseur_id,
            action="ENREGISTREE", acteur_id=acteur_id,
            details={"revision": 1, "nombre_lignes": len(verified)},
        ))
        self.s.flush()
        return self.detail(organisation_id=organisation_id, site_id=site_id, facture_id=root.id_facture)

    def corriger(self, *, organisation_id, site_id, facture_id, expected_revision, motif,
                 date_facture, montant_ht, montant_taxes, montant_ttc, base_fiscale,
                 conditions_fiscales, statut, acteur_id, lignes=None):
        """Ajoute une version; aucun enregistrement historique n'est mis à jour."""
        if not motif.strip():
            raise SupplierInvoiceError("MOTIF_REQUIS", "Une correction doit être motivée.")
        if statut not in {"ENREGISTREE", "RAPPROCHEE", "CONTESTEE", "ANNULEE"}:
            raise SupplierInvoiceError("STATUT_INVALIDE", "Statut de facture non autorisé.")
        try:
            valider_montants(montant_ht=montant_ht, montant_taxes=montant_taxes,
                             montant_ttc=montant_ttc, base_fiscale=base_fiscale)
        except ValueError as exc:
            raise SupplierInvoiceError("MONTANT_INVALIDE", str(exc)) from exc
        root = self.s.scalar(select(FactureFournisseurModel).where(
            FactureFournisseurModel.id_facture == facture_id,
            FactureFournisseurModel.organisation_id == organisation_id,
            FactureFournisseurModel.site_id == site_id,
        ).with_for_update())
        if root is None:
            raise LookupError("Facture fournisseur introuvable dans ce site.")
        current = self.s.scalar(select(VersionFactureFournisseurModel).where(
            VersionFactureFournisseurModel.facture_id == facture_id,
            VersionFactureFournisseurModel.organisation_id == organisation_id,
        ).order_by(VersionFactureFournisseurModel.revision.desc()).limit(1).with_for_update())
        correction_key = f"correction:{facture_id}:{expected_revision + 1}"
        fingerprint = self._fingerprint({"invoice": facture_id, "revision": expected_revision,
            "motif": motif.strip(), "date": date_facture, "ht": montant_ht,
            "taxes": montant_taxes, "ttc": montant_ttc, "tax_basis": base_fiscale,
            "terms": conditions_fiscales or {}, "status": statut, "lines": lignes})
        prior = self.s.scalar(select(VersionFactureFournisseurModel).where(
            VersionFactureFournisseurModel.organisation_id == organisation_id,
            VersionFactureFournisseurModel.cle_idempotence == correction_key,
        ))
        if prior:
            if prior.fingerprint != fingerprint:
                raise SupplierInvoiceError("CLE_IDEMPOTENCE_CONFLIT", "La correction de cette révision existe avec un contenu différent.")
            return self.detail(organisation_id=organisation_id, site_id=site_id, facture_id=facture_id)
        if current is None or current.revision != expected_revision:
            raise SupplierInvoiceError("REVISION_CONFLICT", "La facture a changé; rechargez sa dernière version.")
        if current.statut == "ANNULEE":
            raise SupplierInvoiceError("FACTURE_ANNULEE", "Une facture annulée ne peut plus être modifiée.")
        if current.statut == "RAPPROCHEE" and statut != "CONTESTEE":
            raise SupplierInvoiceError("FACTURE_RAPPROCHEE", "Une facture rapprochée ne peut être corrigée qu'après passage motivé en contestation.")
        previous_lines = list(self.s.scalars(select(LigneFactureFournisseurModel).where(
            LigneFactureFournisseurModel.version_id == current.id_version,
            LigneFactureFournisseurModel.organisation_id == organisation_id,
        )))
        replacement_lines = [{
            "commande_id": row.commande_id, "ligne_commande_id": row.ligne_commande_id,
            "bon_reception_id": row.bon_reception_id, "ligne_reception_id": row.ligne_reception_id,
            "quantite_payante": row.quantite_payante, "quantite_gratuite": row.quantite_gratuite,
            "prix_unitaire": row.prix_unitaire, "montant_ligne": row.montant_ligne,
            "devise": row.devise, "base_prix": row.base_prix,
            "quantite_commandee_payante_snapshot": row.quantite_commandee_payante_snapshot,
            "quantite_commandee_gratuite_snapshot": row.quantite_commandee_gratuite_snapshot,
            "quantite_recue_acceptee_payante_snapshot": row.quantite_recue_acceptee_payante_snapshot,
            "quantite_recue_acceptee_gratuite_snapshot": row.quantite_recue_acceptee_gratuite_snapshot,
            "description_snapshot": row.description_snapshot,
        } for row in previous_lines]
        if lignes is not None:
            if not lignes:
                raise SupplierInvoiceError("LIGNES_REQUISES", "Une version corrective doit conserver au moins une ligne de facture.")
            replacement_lines = []
            for item in lignes:
                if item["devise"] != current.devise:
                    raise SupplierInvoiceError("DEVISE_LIGNE_INCOHERENTE", "Toutes les lignes d'une facture doivent conserver sa devise.")
                order = self.s.scalar(select(CommandeFournisseurModel).where(
                    CommandeFournisseurModel.id_commande == item["commande_id"],
                    CommandeFournisseurModel.organisation_id == organisation_id,
                    CommandeFournisseurModel.site_id == site_id,
                    CommandeFournisseurModel.fournisseur_id == root.fournisseur_id,
                    CommandeFournisseurModel.statut.in_(("VALIDEE", "TRANSMISE")),
                ))
                if order is None:
                    raise SupplierInvoiceError("COMMANDE_INELIGIBLE", "Une ligne corrective doit conserver une commande P6 validée du même fournisseur et site.")
                if root.dossier_id:
                    linked = self.s.scalar(select(DossierImportCommandeModel.id_liaison).where(
                        DossierImportCommandeModel.organisation_id == organisation_id,
                        DossierImportCommandeModel.site_id == site_id,
                        DossierImportCommandeModel.dossier_id == root.dossier_id,
                        DossierImportCommandeModel.commande_id == order.id_commande,
                        DossierImportCommandeModel.actif.is_(True),
                    ))
                    if not linked or order.mode_approvisionnement != "IMPORTATION":
                        raise SupplierInvoiceError("COMMANDE_NON_RATTACHEE", "La commande corrective doit rester rattachée au dossier P8.")
                p6_line = self.s.scalar(select(LigneCommandeFournisseurModel).where(
                    LigneCommandeFournisseurModel.id_ligne == item["ligne_commande_id"],
                    LigneCommandeFournisseurModel.organisation_id == organisation_id,
                    LigneCommandeFournisseurModel.commande_id == order.id_commande,
                ))
                if p6_line is None:
                    raise SupplierInvoiceError("LIGNE_P6_HORS_PERIMETRE", "La ligne corrective ne correspond pas à sa commande P6.")
                receipt = receipt_line = None
                if item.get("bon_reception_id"):
                    receipt = self.s.scalar(select(BonReceptionModel).where(
                        BonReceptionModel.id_bon == item["bon_reception_id"],
                        BonReceptionModel.organisation_id == organisation_id,
                        BonReceptionModel.site_id == site_id,
                        BonReceptionModel.commande_id == order.id_commande,
                        BonReceptionModel.statut == "CONFIRME",
                    ))
                    if receipt is None:
                        raise SupplierInvoiceError("RECEPTION_NON_CONFIRMEE", "La correction doit référencer une réception P7 confirmée.")
                    receipt_line = self.s.scalar(select(LigneBonReceptionModel).where(
                        LigneBonReceptionModel.bon_id == receipt.id_bon,
                        LigneBonReceptionModel.organisation_id == organisation_id,
                        LigneBonReceptionModel.ligne_commande_id == p6_line.id_ligne,
                    ))
                    if receipt_line is None or (item.get("ligne_reception_id") and item["ligne_reception_id"] != receipt_line.id_ligne_reception):
                        raise SupplierInvoiceError("LIGNE_RECEPTION_INCOHERENTE", "La ligne P7 corrective ne correspond pas à la ligne P6.")
                totals = self.s.execute(select(
                    func.coalesce(func.sum(LigneBonReceptionModel.acceptee_payante), 0),
                    func.coalesce(func.sum(LigneBonReceptionModel.acceptee_gratuite), 0),
                ).join(BonReceptionModel, BonReceptionModel.id_bon == LigneBonReceptionModel.bon_id).where(
                    BonReceptionModel.organisation_id == organisation_id,
                    BonReceptionModel.site_id == site_id,
                    BonReceptionModel.commande_id == order.id_commande,
                    BonReceptionModel.statut == "CONFIRME",
                    LigneBonReceptionModel.ligne_commande_id == p6_line.id_ligne,
                )).one()
                accepted_paid, accepted_free = int(totals[0]), int(totals[1])
                try:
                    diffs = ecarts_ligne_facture(
                        commande_payante=p6_line.quantite,
                        commande_gratuite=(p6_line.quantite_gratuite_acceptee_snapshot if p6_line.quantite_gratuite_acceptee_snapshot is not None else p6_line.quantite_ug_attendue or 0),
                        prix_commande=Decimal(str(p6_line.prix_unitaire)) if p6_line.prix_unitaire is not None else None,
                        devise_commande=p6_line.devise, base_commande=p6_line.base_prix_snapshot,
                        facture_payante=item["quantite_payante"], facture_gratuite=item["quantite_gratuite"],
                        prix_facture=item.get("prix_unitaire"), devise_facture=item["devise"], base_facture=item["base_prix"],
                        recu_accepte_payant=accepted_paid, recu_accepte_gratuit=accepted_free,
                    )
                except ValueError as exc:
                    raise SupplierInvoiceError("LIGNE_INVALIDE", str(exc)) from exc
                replacement_lines.append({
                    "commande_id": order.id_commande, "ligne_commande_id": p6_line.id_ligne,
                    "bon_reception_id": receipt.id_bon if receipt else None,
                    "ligne_reception_id": receipt_line.id_ligne_reception if receipt_line else None,
                    "quantite_payante": item["quantite_payante"], "quantite_gratuite": item["quantite_gratuite"],
                    "prix_unitaire": item.get("prix_unitaire"), "montant_ligne": item.get("montant_ligne"),
                    "devise": item["devise"], "base_prix": item["base_prix"],
                    "quantite_commandee_payante_snapshot": p6_line.quantite,
                    "quantite_commandee_gratuite_snapshot": (p6_line.quantite_gratuite_acceptee_snapshot if p6_line.quantite_gratuite_acceptee_snapshot is not None else p6_line.quantite_ug_attendue or 0),
                    "quantite_recue_acceptee_payante_snapshot": accepted_paid,
                    "quantite_recue_acceptee_gratuite_snapshot": accepted_free,
                    "description_snapshot": "; ".join(ecart.code for ecart in diffs) or None,
                })
        if statut == "RAPPROCHEE":
            informational = {"PRIX_NON_COMPARABLE", "QUANTITE_PAYANTE_NON_ENCORE_RECUE",
                             "QUANTITE_GRATUITE_NON_ENCORE_RECUE"}
            unresolved = [code for row in replacement_lines for code in (row["description_snapshot"] or "").split("; ")
                          if code and code not in informational]
            if unresolved:
                raise SupplierInvoiceError("ECART_NON_RESOLU", "La facture ne peut être marquée rapprochée tant que des écarts P6/P7 restent non résolus.")
        version = VersionFactureFournisseurModel(
            facture_id=root.id_facture, organisation_id=organisation_id,
            site_id=site_id, fournisseur_id=root.fournisseur_id,
            revision=current.revision + 1, date_facture=date_facture,
            devise=current.devise, montant_ht=montant_ht,
            montant_taxes=montant_taxes, montant_ttc=montant_ttc,
            base_fiscale=base_fiscale, conditions_fiscales=conditions_fiscales or {},
            statut=statut, motif_correction=motif.strip(),
            cle_idempotence=correction_key, fingerprint=fingerprint, cree_par=acteur_id,
        )
        self.s.add(version)
        self.s.flush()
        for line in replacement_lines:
            self.s.add(LigneFactureFournisseurModel(
                version_id=version.id_version, facture_id=root.id_facture,
                organisation_id=organisation_id, site_id=site_id,
                fournisseur_id=root.fournisseur_id, **line,
            ))
        self.s.add(EvenementFactureFournisseurModel(
            version_id=version.id_version, facture_id=root.id_facture,
            organisation_id=organisation_id, site_id=site_id,
            fournisseur_id=root.fournisseur_id, action="CORRECTION",
            acteur_id=acteur_id, details={"revision": version.revision, "motif": motif.strip(), "statut": statut},
        ))
        self.s.flush()
        return self.detail(organisation_id=organisation_id, site_id=site_id, facture_id=facture_id)

    def detail(self, *, organisation_id, site_id, facture_id):
        root = self.s.scalar(select(FactureFournisseurModel).where(
            FactureFournisseurModel.id_facture == facture_id,
            FactureFournisseurModel.organisation_id == organisation_id,
            FactureFournisseurModel.site_id == site_id,
        ))
        if root is None:
            raise LookupError("Facture fournisseur introuvable dans ce site.")
        version = self.s.scalar(select(VersionFactureFournisseurModel).where(
            VersionFactureFournisseurModel.facture_id == facture_id,
            VersionFactureFournisseurModel.organisation_id == organisation_id,
        ).order_by(VersionFactureFournisseurModel.revision.desc()).limit(1))
        lines = list(self.s.scalars(select(LigneFactureFournisseurModel).where(
            LigneFactureFournisseurModel.version_id == version.id_version,
            LigneFactureFournisseurModel.organisation_id == organisation_id,
            LigneFactureFournisseurModel.site_id == site_id,
        )))
        events = list(self.s.scalars(select(EvenementFactureFournisseurModel).where(
            EvenementFactureFournisseurModel.facture_id == facture_id,
            EvenementFactureFournisseurModel.organisation_id == organisation_id,
        ).order_by(EvenementFactureFournisseurModel.cree_le)))
        evidence = list(self.s.scalars(select(JustificatifFactureFournisseurModel).where(
            JustificatifFactureFournisseurModel.facture_id == facture_id,
            JustificatifFactureFournisseurModel.version_id == version.id_version,
            JustificatifFactureFournisseurModel.organisation_id == organisation_id,
        )))
        return self._serialize(root, version, lines, events, evidence)

    def deposer_justificatif(self, *, organisation_id, site_id, facture_id,
                             acteur_id, content: bytes, media_type: str, filename: str):
        invoice = self.detail(organisation_id=organisation_id, site_id=site_id, facture_id=facture_id)
        allowed = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
        signatures = {"application/pdf": b"%PDF-", "image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}
        if media_type not in allowed or not content or len(content) > 20 * 1024 * 1024 or not content.startswith(signatures.get(media_type, b"\x00")):
            raise SupplierInvoiceError("JUSTIFICATIF_INVALIDE", "Formats autorisés : PDF, JPEG ou PNG, 20 Mo maximum; contenu vérifié par signature.")
        digest = hashlib.sha256(content).hexdigest()
        duplicate = self.s.scalar(select(JustificatifFactureFournisseurModel).where(
            JustificatifFactureFournisseurModel.facture_id == facture_id,
            JustificatifFactureFournisseurModel.organisation_id == organisation_id,
            JustificatifFactureFournisseurModel.sha256 == digest,
        ))
        if duplicate:
            return {"id_justificatif": str(duplicate.id_justificatif), "sha256": digest, "duplique": True}
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value:
            raise SupplierInvoiceError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        storage_root = Path(root_value).expanduser().resolve()
        extension = allowed[media_type]
        relative = Path("p7-factures") / str(organisation_id) / str(facture_id) / f"{uuid4().hex}{extension}"
        path = (storage_root / relative).resolve()
        if storage_root not in path.parents:
            raise SupplierInvoiceError("CHEMIN_STOCKAGE_INVALIDE", "Chemin de justificatif invalide.")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(content)
        version_id = UUID(invoice["version_id"])
        row = JustificatifFactureFournisseurModel(
            version_id=version_id, facture_id=facture_id, organisation_id=organisation_id,
            site_id=site_id, fournisseur_id=UUID(invoice["fournisseur_id"]),
            cle_stockage_prive=relative.as_posix(),
            nom_fichier=(re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name)[:255] or f"justificatif{extension}"),
            type_media=media_type, sha256=digest, ajoute_par=acteur_id,
        )
        self.s.info.setdefault("p7_invoice_pending_private_files", []).append(path)
        self.s.add(row)
        self.s.flush()
        return {"id_justificatif": str(row.id_justificatif), "sha256": digest, "duplique": False}

    def lire_justificatif(self, *, organisation_id, site_id, facture_id, evidence_id):
        invoice = self.detail(organisation_id=organisation_id, site_id=site_id, facture_id=facture_id)
        row = self.s.scalar(select(JustificatifFactureFournisseurModel).where(
            JustificatifFactureFournisseurModel.id_justificatif == evidence_id,
            JustificatifFactureFournisseurModel.facture_id == facture_id,
            JustificatifFactureFournisseurModel.organisation_id == organisation_id,
            JustificatifFactureFournisseurModel.site_id == site_id,
        ))
        if row is None:
            raise LookupError("Justificatif de facture introuvable.")
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value:
            raise SupplierInvoiceError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        storage_root = Path(root_value).expanduser().resolve()
        path = (storage_root / row.cle_stockage_prive).resolve()
        if storage_root not in path.parents or not path.is_file():
            raise SupplierInvoiceError("JUSTIFICATIF_INDISPONIBLE", "Le justificatif privé est indisponible.")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != row.sha256:
            raise SupplierInvoiceError("JUSTIFICATIF_INTEGRITE", "L'empreinte du justificatif ne correspond plus au document stocké.")
        return content, row.type_media, row.nom_fichier

    @staticmethod
    def _serialize(root, version, lines, events=(), evidence=()):
        return {
            "id_facture": str(root.id_facture), "organisation_id": str(root.organisation_id),
            "site_id": str(root.site_id), "fournisseur_id": str(root.fournisseur_id),
            "dossier_id": str(root.dossier_id) if root.dossier_id else None,
            "reference_fournisseur": root.reference_fournisseur,
            "date_facture": version.date_facture.isoformat(), "revision": version.revision,
            "devise": version.devise, "montant_ht": str(version.montant_ht) if version.montant_ht is not None else None,
            "montant_taxes": str(version.montant_taxes) if version.montant_taxes is not None else None,
            "montant_ttc": str(version.montant_ttc) if version.montant_ttc is not None else None,
            "base_fiscale": version.base_fiscale, "conditions_fiscales": version.conditions_fiscales,
            "statut": version.statut,
            "lignes": [{"commande_id": str(line.commande_id), "ligne_commande_id": str(line.ligne_commande_id),
                        "bon_reception_id": str(line.bon_reception_id) if line.bon_reception_id else None,
                        "ligne_reception_id": str(line.ligne_reception_id) if line.ligne_reception_id else None,
                        "quantite_payante": line.quantite_payante, "quantite_gratuite": line.quantite_gratuite,
                        "quantite_commandee_payante_snapshot": line.quantite_commandee_payante_snapshot,
                        "quantite_commandee_gratuite_snapshot": line.quantite_commandee_gratuite_snapshot,
                        "quantite_recue_acceptee_payante_snapshot": line.quantite_recue_acceptee_payante_snapshot,
                        "quantite_recue_acceptee_gratuite_snapshot": line.quantite_recue_acceptee_gratuite_snapshot,
                        "prix_unitaire": str(line.prix_unitaire) if line.prix_unitaire is not None else None,
                        "montant_ligne": str(line.montant_ligne) if line.montant_ligne is not None else None,
                        "devise": line.devise, "base_prix": line.base_prix,
                        "ecart_signale": line.description_snapshot} for line in lines],
            "version_id": str(version.id_version),
            "justificatifs": [{"id_justificatif": str(doc.id_justificatif), "nom_fichier": doc.nom_fichier,
                               "type_media": doc.type_media, "sha256": doc.sha256} for doc in evidence],
            "evenements": [{"action": event.action, "acteur_id": str(event.acteur_id),
                            "cree_le": event.cree_le.isoformat(), "details": event.details} for event in events],
            "rapprochement_paiements": {"etat": "CONSULTER_DANS_P8",
                "note": "Les rapprochements financiers sont enregistrés dans P8 sur des lignes distinctes des affectations documentaires aux proformas; aucune affectation historique n'est déplacée."},
        }
