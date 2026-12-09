"""Rapprochement des paiements P8 avec les factures définitives P7."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select

from neosys_pharma.domain.import_paiement_facture import (
    ErreurRapprochementFinancier, solde_facture, solde_paiement,
    valider_affectation_facture, versions_a_reevaluer,
)
from neosys_pharma.infrastructure.facture_fournisseur_models import (
    FactureFournisseurModel, VersionFactureFournisseurModel,
)
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel
from neosys_pharma.infrastructure.import_dossier_models import DossierImportModel
from neosys_pharma.infrastructure.import_paiement_models import (
    AffectationPaiementImportModel, EvenementPaiementImportModel, PaiementImportModel,
)
from neosys_pharma.infrastructure.import_rapprochement_facture_models import AffectationPaiementFactureModel


class ErreurRapprochement(ErreurRapprochementFinancier):
    pass


class RapprochementFactureService:
    def __init__(self, session):
        self.s = session

    def _dossier(self, org, site, dossier_id, *, lock=False):
        query = select(DossierImportModel).where(
            DossierImportModel.id_dossier == dossier_id,
            DossierImportModel.organisation_id == org,
            DossierImportModel.site_id == site)
        if lock:
            query = query.with_for_update()
        row = self.s.scalar(query)
        if row is None:
            raise LookupError("Dossier d'importation introuvable dans ce site.")
        return row

    def _payment(self, org, site, dossier, payment_id, *, lock=False):
        query = select(PaiementImportModel).where(
            PaiementImportModel.id_paiement == payment_id,
            PaiementImportModel.organisation_id == org,
            PaiementImportModel.site_id == site,
            PaiementImportModel.dossier_id == dossier)
        if lock:
            query = query.with_for_update()
        row = self.s.scalar(query)
        if row is None:
            raise LookupError("Paiement introuvable dans ce dossier.")
        return row

    def _invoice(self, org, site, dossier, invoice_id, *, lock=False):
        query = select(FactureFournisseurModel).where(
            FactureFournisseurModel.id_facture == invoice_id,
            FactureFournisseurModel.organisation_id == org,
            FactureFournisseurModel.site_id == site,
            FactureFournisseurModel.dossier_id == dossier)
        if lock:
            query = query.with_for_update()
        root = self.s.scalar(query)
        if root is None:
            raise LookupError("Facture introuvable dans ce dossier et ce site.")
        version = self.s.scalar(select(VersionFactureFournisseurModel).where(
            VersionFactureFournisseurModel.facture_id == invoice_id,
            VersionFactureFournisseurModel.organisation_id == org,
            VersionFactureFournisseurModel.site_id == site
        ).order_by(VersionFactureFournisseurModel.revision.desc()).limit(1).with_for_update())
        if version is None:
            raise ErreurRapprochement("VERSION_FACTURE_ABSENTE", "La facture ne possède pas de version exploitable.")
        return root, version

    def _events(self, payment, operation, actor, key, before, after):
        self.s.add(EvenementPaiementImportModel(
            organisation_id=payment.organisation_id, site_id=payment.site_id,
            dossier_id=payment.dossier_id, fournisseur_id=payment.fournisseur_id,
            paiement_id=payment.id_paiement, operation=operation, acteur_id=actor,
            cle_idempotence=key, avant=before, apres=after))
        self.s.flush()

    def _active_payment_allocations(self, org, payment_id):
        return list(self.s.scalars(select(AffectationPaiementFactureModel).where(
            AffectationPaiementFactureModel.organisation_id == org,
            AffectationPaiementFactureModel.paiement_id == payment_id,
            AffectationPaiementFactureModel.statut == "ACTIVE")))

    def _active_invoice_allocations(self, org, invoice_id):
        return list(self.s.scalars(select(AffectationPaiementFactureModel).where(
            AffectationPaiementFactureModel.organisation_id == org,
            AffectationPaiementFactureModel.facture_id == invoice_id,
            AffectationPaiementFactureModel.statut == "ACTIVE")))

    def lister(self, *, organisation_id, site_id, dossier_id):
        self._dossier(organisation_id, site_id, dossier_id)
        suppliers = {row.id_fournisseur: row.nom for row in self.s.scalars(select(FournisseurModel).where(
            FournisseurModel.organisation_id == organisation_id))}
        payment_rows = self.s.execute(select(PaiementImportModel, FournisseurModel).join(
            FournisseurModel,
            (FournisseurModel.id_fournisseur == PaiementImportModel.fournisseur_id)
            & (FournisseurModel.organisation_id == PaiementImportModel.organisation_id)
        ).where(PaiementImportModel.organisation_id == organisation_id,
                PaiementImportModel.site_id == site_id,
                PaiementImportModel.dossier_id == dossier_id
        ).order_by(PaiementImportModel.date_paiement.desc())).all()
        payments = []
        for payment, supplier in payment_rows:
            proforma_amount = self.s.scalar(select(func.coalesce(func.sum(AffectationPaiementImportModel.montant), 0)).where(
                AffectationPaiementImportModel.organisation_id == organisation_id,
                AffectationPaiementImportModel.paiement_id == payment.id_paiement,
                AffectationPaiementImportModel.statut == "ACTIVE")) or Decimal("0")
            invoice_amount = self.s.scalar(select(func.coalesce(func.sum(AffectationPaiementFactureModel.montant), 0)).where(
                AffectationPaiementFactureModel.organisation_id == organisation_id,
                AffectationPaiementFactureModel.paiement_id == payment.id_paiement,
                AffectationPaiementFactureModel.statut == "ACTIVE")) or Decimal("0")
            finance_events = list(self.s.scalars(select(EvenementPaiementImportModel).where(
                EvenementPaiementImportModel.organisation_id == organisation_id,
                EvenementPaiementImportModel.site_id == site_id,
                EvenementPaiementImportModel.dossier_id == dossier_id,
                EvenementPaiementImportModel.paiement_id == payment.id_paiement,
                EvenementPaiementImportModel.operation.in_(("AFFECTATION_FACTURE_CREEE", "AFFECTATION_FACTURE_ANNULEE", "AFFECTATION_FACTURE_REEVALUEE"))
            ).order_by(EvenementPaiementImportModel.cree_le)))
            payments.append({
                "id_paiement": str(payment.id_paiement), "reference": payment.reference,
                "fournisseur_id": str(payment.fournisseur_id), "fournisseur": supplier.nom,
                "statut": payment.statut, "montant_paye": str(payment.montant), "devise": payment.devise,
                "montant_documentaire_proforma": str(proforma_amount),
                "montant_rapproche_facture": str(invoice_amount),
                "solde_financier_disponible": str(solde_paiement(payment.montant, [invoice_amount])),
                "date_paiement": payment.date_paiement.isoformat(),
                "evenements_financiers": [{"operation": event.operation, "acteur_id": str(event.acteur_id),
                    "cree_le": event.cree_le.isoformat(), "avant": event.avant,
                    "apres": event.apres, "cle_idempotence": event.cle_idempotence}
                    for event in finance_events],
            })
        roots = list(self.s.scalars(select(FactureFournisseurModel).where(
            FactureFournisseurModel.organisation_id == organisation_id,
            FactureFournisseurModel.site_id == site_id,
            FactureFournisseurModel.dossier_id == dossier_id
        ).order_by(FactureFournisseurModel.date_facture.desc())))
        invoices = []
        for root in roots:
            _, version = self._invoice(organisation_id, site_id, dossier_id, root.id_facture)
            allocations = list(self.s.scalars(select(AffectationPaiementFactureModel).where(
                AffectationPaiementFactureModel.organisation_id == organisation_id,
                AffectationPaiementFactureModel.facture_id == root.id_facture
            ).order_by(AffectationPaiementFactureModel.cree_le)))
            active_allocations = [row for row in allocations if row.statut == "ACTIVE"]
            total = sum((Decimal(row.montant) for row in active_allocations), Decimal("0"))
            stale = versions_a_reevaluer(version.id_version, active_allocations)
            status_eligible = version.statut in {"ENREGISTREE", "RAPPROCHEE"}
            amount_eligible = version.montant_ttc is not None
            exceeds_current_ttc = amount_eligible and total > Decimal(version.montant_ttc)
            balance_eligible = status_eligible and amount_eligible and not exceeds_current_ttc
            balance = solde_facture(version.montant_ttc, [total]) if balance_eligible else None
            supplier = suppliers.get(root.fournisseur_id)
            invoices.append({
                "id_facture": str(root.id_facture), "fournisseur_id": str(root.fournisseur_id),
                "fournisseur": supplier or str(root.fournisseur_id), "reference_fournisseur": root.reference_fournisseur,
                "version_id": str(version.id_version), "revision": version.revision,
                "statut": version.statut, "devise": version.devise,
                "montant_ttc": str(version.montant_ttc) if version.montant_ttc is not None else None,
                "montant_rapproche": str(total), "solde_restant": str(balance) if balance is not None else None,
                "rapprochements_a_reevaluer": len(stale),
                "solde_non_evaluable": None if balance_eligible else ("TTC_ABSENT" if not amount_eligible else "STATUT_FACTURE_NON_ELIGIBLE" if not status_eligible else "AFFECTATIONS_SUPERIEURES_AU_NOUVEAU_TTC"),
                "affectations": [{"id_affectation": str(row.id_affectation_facture),
                    "paiement_id": str(row.paiement_id), "montant": str(row.montant),
                    "devise": row.devise, "version_facture_id": str(row.version_facture_id),
                    "a_reevaluer": row.statut == "ACTIVE" and row.version_facture_id != version.id_version,
                    "statut": row.statut, "cree_par": str(row.cree_par), "cree_le": row.cree_le.isoformat(),
                    "annule_par": str(row.annule_par) if row.annule_par else None,
                    "annule_le": row.annule_le.isoformat() if row.annule_le else None,
                    "motif_annulation": row.motif_annulation} for row in allocations],
            })
        totals_by_currency = {}
        totals_by_supplier_currency = {}
        for item in payments:
            key = item["devise"]
            total = totals_by_currency.setdefault(key, {"montant_paye": Decimal("0"), "proforma_documentaire": Decimal("0"), "rapproche_factures": Decimal("0"), "disponible_financier": Decimal("0")})
            supplier_key = (item["fournisseur_id"], key)
            supplier_total = totals_by_supplier_currency.setdefault(supplier_key, {"fournisseur_id": item["fournisseur_id"], "fournisseur": item["fournisseur"], "devise": key, "montant_paye": Decimal("0"), "proforma_documentaire": Decimal("0"), "rapproche_factures": Decimal("0"), "disponible_financier": Decimal("0")})
            if item["statut"] == "ENREGISTRE":
                amounts = ("montant_paye", "montant_documentaire_proforma", "montant_rapproche_facture", "solde_financier_disponible")
                target_keys = ("montant_paye", "proforma_documentaire", "rapproche_factures", "disponible_financier")
                for source, target in zip(amounts, target_keys):
                    value = Decimal(item[source]); total[target] += value; supplier_total[target] += value
        invoice_totals = {}
        supplier_invoice_totals = {}
        for item in invoices:
            currency = item["devise"]
            target = invoice_totals.setdefault(currency, {"ttc_declare": Decimal("0"), "rapproche": Decimal("0"), "solde_restant": Decimal("0"), "ttc_non_evaluable": 0, "factures_statut_non_eligible": 0, "factures_affectations_superieures_au_ttc": 0})
            supplier_target = supplier_invoice_totals.setdefault((item["fournisseur_id"], currency), {"fournisseur_id": item["fournisseur_id"], "fournisseur": item["fournisseur"], "devise": currency, "ttc_declare": Decimal("0"), "rapproche": Decimal("0"), "solde_restant": Decimal("0"), "ttc_non_evaluable": 0, "factures_statut_non_eligible": 0, "factures_affectations_superieures_au_ttc": 0})
            for values in (target, supplier_target):
                if item["montant_ttc"] is None:
                    values["ttc_non_evaluable"] += 1
                elif item["solde_non_evaluable"] == "STATUT_FACTURE_NON_ELIGIBLE":
                    values["ttc_declare"] += Decimal(item["montant_ttc"])
                    values["factures_statut_non_eligible"] += 1
                elif item["solde_non_evaluable"] == "AFFECTATIONS_SUPERIEURES_AU_NOUVEAU_TTC":
                    values["ttc_declare"] += Decimal(item["montant_ttc"])
                    values["factures_affectations_superieures_au_ttc"] += 1
                else:
                    values["ttc_declare"] += Decimal(item["montant_ttc"])
                    values["solde_restant"] += Decimal(item["solde_restant"])
                values["rapproche"] += Decimal(item["montant_rapproche"])
        fmt = lambda groups: {"|".join(key) if isinstance(key, tuple) else key: {
            name: (str(value) if isinstance(value, Decimal) else value) for name, value in row.items()
        } for key, row in groups.items()}
        return {"paiements": payments, "factures": invoices,
            "soldes_paiements_par_devise": fmt(totals_by_currency),
            "soldes_paiements_par_fournisseur_et_devise": fmt(totals_by_supplier_currency),
            "soldes_factures_par_devise": fmt(invoice_totals),
            "soldes_factures_par_fournisseur_et_devise": fmt(supplier_invoice_totals),
            "regle_comptage": "Les affectations aux proformas sont documentaires. Seules les affectations de facture réduisent le disponible financier d'un paiement; le montant payé reste inchangé."}

    def affecter(self, *, organisation_id, site_id, dossier_id, payment_id, facture_id,
                 montant, acteur_id, cle_idempotence):
        if not cle_idempotence or len(cle_idempotence) > 120:
            raise ErreurRapprochement("CLE_IDEMPOTENCE_REQUISE", "Une clé d'idempotence valide est obligatoire.")
        payment = self._payment(organisation_id, site_id, dossier_id, payment_id, lock=True)
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        if dossier.statut not in {"BROUILLON", "OUVERT"}:
            raise ErreurRapprochement("DOSSIER_FERME", "Un rapprochement ne peut être créé que dans un dossier ouvert.")
        existing = self.s.scalar(select(AffectationPaiementFactureModel).where(
            AffectationPaiementFactureModel.organisation_id == organisation_id,
            AffectationPaiementFactureModel.cle_idempotence == cle_idempotence))
        if existing:
            if (existing.paiement_id, existing.facture_id, Decimal(existing.montant)) != (payment_id, facture_id, Decimal(str(montant))):
                raise ErreurRapprochement("IDEMPOTENCY_CONFLICT", "Cette clé d'idempotence est déjà associée à un autre rapprochement.")
            return {"id_affectation_facture": str(existing.id_affectation_facture), "statut": existing.statut, "montant": str(existing.montant), "rejouee": True}
        # Match P8's existing payment-then-dossier lock order; invoice locking
        # then serializes its ceiling with P7 correction.
        root, version = self._invoice(organisation_id, site_id, dossier_id, facture_id, lock=True)
        if root.fournisseur_id != payment.fournisseur_id:
            raise ErreurRapprochement("FOURNISSEUR_INCOMPATIBLE", "Le paiement et la facture doivent concerner le même fournisseur.")
        all_invoice_allocations = self._active_invoice_allocations(organisation_id, facture_id)
        stale = versions_a_reevaluer(version.id_version, all_invoice_allocations)
        if stale:
            raise ErreurRapprochement("VERSION_FACTURE_A_REEVALUER", "Des rapprochements pointent vers une ancienne version. Une réévaluation explicite est requise avant toute nouvelle affectation.")
        financial_used = [row.montant for row in self._active_payment_allocations(organisation_id, payment_id)]
        invoice_used = [row.montant for row in all_invoice_allocations]
        amount = valider_affectation_facture(
            montant=montant, devise_paiement=payment.devise, devise_facture=version.devise,
            statut_paiement=payment.statut, statut_facture=version.statut,
            disponible_paiement=solde_paiement(payment.montant, financial_used),
            solde_facture_courant=solde_facture(version.montant_ttc, invoice_used))
        row = AffectationPaiementFactureModel(
            organisation_id=organisation_id, site_id=site_id, dossier_id=dossier_id,
            fournisseur_id=payment.fournisseur_id, paiement_id=payment_id,
            facture_id=facture_id, version_facture_id=version.id_version,
            montant=amount, devise=payment.devise, cree_par=acteur_id,
            cle_idempotence=cle_idempotence)
        self.s.add(row)
        self.s.flush()
        self._events(payment, "AFFECTATION_FACTURE_CREEE", acteur_id, cle_idempotence, None,
            {"id_affectation_facture": str(row.id_affectation_facture), "facture_id": str(facture_id),
             "version_facture_id": str(version.id_version), "montant": str(amount), "devise": payment.devise})
        return {"id_affectation_facture": str(row.id_affectation_facture), "statut": row.statut, "montant": str(amount), "rejouee": False}

    def annuler(self, *, organisation_id, site_id, dossier_id, payment_id, allocation_id,
                acteur_id, motif, cle_idempotence):
        if not motif or not motif.strip():
            raise ErreurRapprochement("MOTIF_REQUIS", "Le motif d'annulation est obligatoire.")
        if not cle_idempotence:
            raise ErreurRapprochement("CLE_IDEMPOTENCE_REQUISE", "Une clé d'idempotence est obligatoire.")
        payment = self._payment(organisation_id, site_id, dossier_id, payment_id, lock=True)
        self._dossier(organisation_id, site_id, dossier_id, lock=True)
        row = self.s.scalar(select(AffectationPaiementFactureModel).where(
            AffectationPaiementFactureModel.id_affectation_facture == allocation_id,
            AffectationPaiementFactureModel.organisation_id == organisation_id,
            AffectationPaiementFactureModel.site_id == site_id,
            AffectationPaiementFactureModel.dossier_id == dossier_id,
            AffectationPaiementFactureModel.paiement_id == payment_id).with_for_update())
        if row is None:
            raise LookupError("Rapprochement de facture introuvable pour ce paiement.")
        if row.statut == "ANNULEE":
            if row.motif_annulation == motif.strip():
                return {"id_affectation_facture": str(row.id_affectation_facture), "statut": row.statut, "rejouee": True}
            raise ErreurRapprochement("AFFECTATION_DEJA_ANNULEE", "Le rapprochement est déjà annulé avec un autre motif.")
        before = {"id_affectation_facture": str(row.id_affectation_facture), "facture_id": str(row.facture_id), "version_facture_id": str(row.version_facture_id), "montant": str(row.montant), "devise": row.devise}
        row.statut = "ANNULEE"; row.annule_par = acteur_id; row.annule_le = datetime.now(timezone.utc); row.motif_annulation = motif.strip()
        self.s.flush()
        self._events(payment, "AFFECTATION_FACTURE_ANNULEE", acteur_id, cle_idempotence, before,
            {**before, "motif": motif.strip(), "annule_le": row.annule_le.isoformat()})
        return {"id_affectation_facture": str(row.id_affectation_facture), "statut": row.statut, "rejouee": False}

    def reevaluer_facture(self, *, organisation_id, site_id, dossier_id, facture_id,
                          acteur_id, motif, cle_idempotence):
        if not motif or not motif.strip() or not cle_idempotence:
            raise ErreurRapprochement("MOTIF_ET_CLE_REQUIS", "La réévaluation exige un motif et une clé d'idempotence.")
        # Read the candidate rows first, then lock all related payments in a
        # stable order before the dossier/invoice, matching existing P8 writes.
        root, version = self._invoice(organisation_id, site_id, dossier_id, facture_id)
        observed_active = self._active_invoice_allocations(organisation_id, facture_id)
        payment_ids = sorted({row.paiement_id for row in observed_active}, key=str)
        payments = {}
        for payment_id in payment_ids:
            payments[payment_id] = self._payment(organisation_id, site_id, dossier_id, payment_id, lock=True)
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        if dossier.statut not in {"BROUILLON", "OUVERT"}:
            raise ErreurRapprochement("DOSSIER_FERME", "Une réévaluation financière ne peut être réalisée que dans un dossier ouvert.")
        root, version = self._invoice(organisation_id, site_id, dossier_id, facture_id, lock=True)
        if version.statut not in {"ENREGISTREE", "RAPPROCHEE"}:
            raise ErreurRapprochement("FACTURE_NON_ELIGIBLE", "La version courante ne permet pas une réévaluation financière.")
        active = self._active_invoice_allocations(organisation_id, facture_id)
        if {row.paiement_id for row in active} - set(payments):
            raise ErreurRapprochement("CONCURRENCE_A_REESSAYER", "Les rapprochements ont changé pendant la réévaluation; rechargez la facture et recommencez explicitement.")
        stale = list(versions_a_reevaluer(version.id_version, active))
        if not stale:
            return {"facture_id": str(facture_id), "version_id": str(version.id_version), "reaffectations": 0, "rejouee": True}
        if sum((Decimal(row.montant) for row in active), Decimal("0")) > Decimal(version.montant_ttc or 0):
            raise ErreurRapprochement("NOUVEAU_TTC_INSUFFISANT", "Le nouveau TTC est inférieur aux rapprochements actifs; aucune réaffectation n'a été modifiée.")
        for old in sorted(stale, key=lambda x: str(x.paiement_id)):
            payment = payments.get(old.paiement_id)
            if payment is None:
                raise ErreurRapprochement("CONCURRENCE_A_REESSAYER", "La liste des paiements a changé; rechargez la facture.")
            if payment.statut != "ENREGISTRE" or payment.fournisseur_id != root.fournisseur_id or payment.devise != version.devise:
                raise ErreurRapprochement("PAIEMENT_NON_COMPATIBLE", "Une affectation historique ne peut pas être réévaluée vers cette version; aucune modification n'a été conservée.")
        # The caller commits one transaction: each old row is reason-cancelled and
        # replaced by a new row pinned to the current immutable invoice version.
        moved = []
        for old in stale:
            payment = payments[old.paiement_id]
            if Decimal(old.montant) > Decimal(version.montant_ttc):
                raise ErreurRapprochement("NOUVEAU_TTC_INSUFFISANT", "Une affectation historique excède le nouveau TTC.")
            old.statut = "ANNULEE"; old.annule_par = acteur_id
            old.annule_le = datetime.now(timezone.utc); old.motif_annulation = motif.strip()
            new_key = f"reeval:{cle_idempotence[:70]}:{old.id_affectation_facture}"
            replacement = AffectationPaiementFactureModel(
                organisation_id=organisation_id, site_id=site_id, dossier_id=dossier_id,
                fournisseur_id=root.fournisseur_id, paiement_id=old.paiement_id,
                facture_id=facture_id, version_facture_id=version.id_version,
                montant=old.montant, devise=old.devise, statut="ACTIVE",
                cle_idempotence=new_key, cree_par=acteur_id)
            self.s.add(replacement); self.s.flush()
            self._events(payment, "AFFECTATION_FACTURE_REEVALUEE", acteur_id, new_key,
                {"id_affectation_facture": str(old.id_affectation_facture), "version_facture_id": str(old.version_facture_id), "motif": motif.strip()},
                {"id_affectation_facture": str(replacement.id_affectation_facture), "version_facture_id": str(version.id_version), "montant": str(old.montant)})
            moved.append(str(replacement.id_affectation_facture))
        return {"facture_id": str(facture_id), "version_id": str(version.id_version), "reaffectations": len(moved), "ids_nouveaux": moved, "rejouee": False}
