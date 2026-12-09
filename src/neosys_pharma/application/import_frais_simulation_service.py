"""Lecture des faits P6/P8/P7 et simulation P8 sans persistance ni écriture P3."""
from __future__ import annotations

from sqlalchemy import select

from neosys_pharma.domain.import_frais_simulation import simuler_frais, synthese_simulations, valeur_achat_prorata
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.commandes_fournisseur_models import CommandeFournisseurModel, LigneCommandeFournisseurModel
from neosys_pharma.infrastructure.import_dossier_models import DossierImportCommandeModel, DossierImportModel
from neosys_pharma.infrastructure.import_expedition_models import AffectationExpeditionModel, ExpeditionImportModel
from neosys_pharma.infrastructure.import_frais_models import FraisImportModel, VersionFraisImportModel
from neosys_pharma.infrastructure.monnaie_models import SnapshotConversionModel
from neosys_pharma.infrastructure.reception_models import BonReceptionModel, LigneBonReceptionModel, DetailLotReceptionModel


class ImportFeeSimulationService:
    """Produit un aperçu basé sur la dernière version de chaque frais uniquement."""

    def __init__(self, session):
        self.s = session

    def simuler(self, *, organisation_id, site_id, dossier_id, assiette="COMMANDEES"):
        dossier = self.s.scalar(select(DossierImportModel).where(
            DossierImportModel.id_dossier == dossier_id,
            DossierImportModel.organisation_id == organisation_id,
            DossierImportModel.site_id == site_id,
        ))
        if dossier is None:
            raise LookupError("Dossier d'importation introuvable dans ce site.")

        rows = self._purchase_lines(organisation_id, site_id, dossier_id)
        roots = list(self.s.scalars(select(FraisImportModel).where(
            FraisImportModel.organisation_id == organisation_id,
            FraisImportModel.site_id == site_id,
            FraisImportModel.dossier_id == dossier_id,
        ).order_by(FraisImportModel.reference)))
        current = []
        for root in roots:
            version = self.s.scalar(select(VersionFraisImportModel).where(
                VersionFraisImportModel.organisation_id == organisation_id,
                VersionFraisImportModel.site_id == site_id,
                VersionFraisImportModel.dossier_id == dossier_id,
                VersionFraisImportModel.frais_id == root.id_frais,
            ).order_by(VersionFraisImportModel.revision.desc()).limit(1))
            if version is None:
                continue
            fee_rows = self._fee_scope_rows(root, rows, organisation_id, version.devise, assiette)
            simulated = simuler_frais({
                "frais_id": str(root.id_frais), "reference": root.reference,
                "categorie": root.categorie, "classification": root.classification,
                "ligne_commande_id": str(root.ligne_commande_id) if root.ligne_commande_id else None,
                "base_ventilation": version.base_ventilation or root.base_ventilation,
                "statut": version.statut, "montant": version.montant,
                "devise": version.devise,
            }, fee_rows, assiette=assiette)
            simulated.update({"id_version_frais": str(version.id_version),
                              "revision_frais": version.revision,
                              "montant_source": str(version.montant)})
            current.append(simulated)
        return {"assiette": assiette, "items": current,
                "totaux_par_statut_devise": synthese_simulations(current),
                "simulation": True, "appliquee_au_stock": False,
                "valorisation_definitive": False,
                "note": "Simulation prévisionnelle uniquement; aucun coût P3 ni stock n'est modifié."}

    def _purchase_lines(self, org, site, dossier_id):
        stmt = select(CommandeFournisseurModel, LigneCommandeFournisseurModel, ProduitModel, ConditionnementModel).join(
            DossierImportCommandeModel,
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
        ).where(DossierImportCommandeModel.organisation_id == org,
            DossierImportCommandeModel.site_id == site,
            DossierImportCommandeModel.dossier_id == dossier_id,
            DossierImportCommandeModel.actif.is_(True),
            CommandeFournisseurModel.organisation_id == org,
            CommandeFournisseurModel.site_id == site,
            CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION",
            CommandeFournisseurModel.statut.in_(("VALIDEE", "TRANSMISE")),
        ).order_by(CommandeFournisseurModel.reference, LigneCommandeFournisseurModel.id_ligne)
        rows = []
        for order, line, product, pack in self.s.execute(stmt).all():
            shipments = list(self.s.scalars(select(AffectationExpeditionModel).join(
                ExpeditionImportModel,
                (ExpeditionImportModel.id_expedition == AffectationExpeditionModel.expedition_id)
                & (ExpeditionImportModel.organisation_id == AffectationExpeditionModel.organisation_id)
                & (ExpeditionImportModel.site_id == AffectationExpeditionModel.site_id)
                & (ExpeditionImportModel.dossier_id == AffectationExpeditionModel.dossier_id),
            ).where(AffectationExpeditionModel.organisation_id == order.organisation_id,
                AffectationExpeditionModel.site_id == site, AffectationExpeditionModel.dossier_id == dossier_id,
                AffectationExpeditionModel.commande_id == order.id_commande,
                AffectationExpeditionModel.ligne_commande_id == line.id_ligne,
                ExpeditionImportModel.statut.in_(("EXPEDIEE", "EN_TRANSIT", "ARRIVEE", "CLOTURE")))))
            received = list(self.s.execute(select(LigneBonReceptionModel, BonReceptionModel).join(
                BonReceptionModel, (BonReceptionModel.id_bon == LigneBonReceptionModel.bon_id)
                    & (BonReceptionModel.organisation_id == LigneBonReceptionModel.organisation_id),
            ).where(LigneBonReceptionModel.organisation_id == org,
                LigneBonReceptionModel.ligne_commande_id == line.id_ligne,
                BonReceptionModel.organisation_id == org, BonReceptionModel.site_id == site,
                BonReceptionModel.commande_id == order.id_commande,
                BonReceptionModel.statut == "CONFIRME")).all())
            accepted_paid = sum((int(reception.acceptee_payante) for reception, _ in received), 0)
            accepted_free = sum((int(reception.acceptee_gratuite) for reception, _ in received), 0)
            lot_details = []
            for reception, bon in received:
                details = self.s.scalars(select(DetailLotReceptionModel).where(
                    DetailLotReceptionModel.organisation_id == org,
                    DetailLotReceptionModel.site_id == site,
                    DetailLotReceptionModel.bon_id == bon.id_bon,
                    DetailLotReceptionModel.ligne_reception_id == reception.id_ligne_reception,
                ))
                lot_details.extend({"reception_id": str(bon.id_bon), "ligne_reception_id": str(reception.id_ligne_reception),
                    "lot_id": str(detail.lot_id), "quantite_stock_acceptee": detail.quantite_acceptee_stock,
                    "unite_stock": detail.unite_stock} for detail in details)
            price_basis = line.base_prix_snapshot
            line_currency = line.devise or order.devise
            rows.append({"ligne_commande_id": str(line.id_ligne), "commande_id": str(order.id_commande),
                "reference_commande": order.reference, "produit_id": str(product.id_produit), "produit": product.nom,
                "conditionnement_id": str(pack.id_conditionnement), "conditionnement": pack.libelle,
                "fournisseur_id": str(order.fournisseur_id), "devise_commande": line_currency,
                "devise_frais": None, "base_prix": price_basis,
                "quantite_payante_commandee": line.quantite,
                "quantite_gratuite_commandee": (line.quantite_gratuite_acceptee_snapshot
                    if line.quantite_gratuite_acceptee_snapshot is not None else line.quantite_ug_attendue),
                "quantite_expediee_payante": sum(int(a.quantite_payante) for a in shipments),
                "quantite_expediee_gratuite": sum(int(a.quantite_gratuite) for a in shipments),
                "quantite_acceptee_payante": accepted_paid, "quantite_acceptee_gratuite": accepted_free,
                "quantite_totale_commandee": line.quantite + int((line.quantite_gratuite_acceptee_snapshot
                    if line.quantite_gratuite_acceptee_snapshot is not None else line.quantite_ug_attendue) or 0),
                "quantite_totale_expediee": sum(int(a.quantite_payante) + int(a.quantite_gratuite) for a in shipments),
                "quantite_totale_acceptee": accepted_paid + accepted_free,
                "receptions_lots": lot_details, "montant_ligne_source": line.montant_ligne,
                "date_validation": order.validee_le.date() if order.validee_le else None,
                "devise_commande": line_currency, "conversion_historique": None,
                "expedition_ids": [str(a.expedition_id) for a in shipments]})
        return rows

    def _fee_scope_rows(self, root, rows, organisation_id, fee_currency, assiette):
        if root.classification == "SPECIFIQUE":
            target = str(root.ligne_commande_id)
            return [row for row in rows if row["ligne_commande_id"] == target]
        filtered = rows
        if root.portee_commune == "FOURNISSEUR":
            filtered = [row for row in filtered if row["fournisseur_id"] == str(root.fournisseur_id)]
        elif root.portee_commune == "COMMANDE":
            filtered = [row for row in filtered if row["commande_id"] == str(root.commande_id)]
        elif root.portee_commune == "EXPEDITION":
            filtered = [row for row in filtered if str(root.expedition_id) in row["expedition_ids"]]
        quantity_key = {"COMMANDEES": "quantite_totale_commandee",
                        "EXPEDIEES": "quantite_totale_expediee",
                        "RECUES": "quantite_totale_acceptee"}[assiette]
        paid_quantity_key = {"COMMANDEES": "quantite_payante_commandee",
                             "EXPEDIEES": "quantite_expediee_payante",
                             "RECUES": "quantite_acceptee_payante"}[assiette]
        valued = []
        for row in filtered:
            quantity = int(row.get(quantity_key) or 0)
            ordered = int(row.get("quantite_payante_commandee") or 0)
            paid_quantity = int(row.get(paid_quantity_key) or 0)
            amount = row.get("montant_ligne_source")
            source_currency = row.get("devise_commande")
            row["valeur_achat_devise_frais"] = None
            row["conversion_historique"] = None
            if paid_quantity > 0 and ordered > 0 and amount is not None and source_currency:
                source_amount = Decimal(str(amount))
                if source_currency == fee_currency:
                    row["valeur_achat_devise_frais"] = valeur_achat_prorata(source_amount, paid_quantity, ordered)
                elif row.get("date_validation"):
                    snapshots = list(self.s.scalars(select(SnapshotConversionModel).where(
                        SnapshotConversionModel.organisation_id == organisation_id,
                        SnapshotConversionModel.devise_source == source_currency,
                        SnapshotConversionModel.devise_cible == fee_currency,
                        SnapshotConversionModel.montant_original == source_amount,
                        SnapshotConversionModel.date_valeur == row["date_validation"],
                        SnapshotConversionModel.finalite == "VALIDATION",
                    ).order_by(SnapshotConversionModel.cree_le)))
                    if len(snapshots) == 1:
                        snapshot = snapshots[0]
                        row["valeur_achat_devise_frais"] = valeur_achat_prorata(
                            Decimal(str(snapshot.montant_converti)), paid_quantity, ordered)
                        row["conversion_historique"] = {"snapshot_id": str(snapshot.id),
                            "devise_source": snapshot.devise_source, "devise_cible": snapshot.devise_cible,
                            "taux": str(snapshot.taux), "source": snapshot.source_taux,
                            "date_valeur": snapshot.date_valeur.isoformat()}
            if quantity > 0:
                row["quantite_payante_assiette"] = paid_quantity
                row["quantite_totale_assiette"] = quantity
                valued.append(row)
        return valued
