"""Gestion transactionnelle des expéditions P8, sans réception ni mouvement P3."""
from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, select

from neosys_pharma.domain.import_expedition import (
    dossier_reconciliation_complete, validate_expedition_allocation,
    validate_expedition_fields, validate_expedition_transition,
)
from neosys_pharma.application.import_dossier_service import ImportDossierError
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.commandes_fournisseur_models import (
    CommandeFournisseurModel, LigneCommandeFournisseurModel,
)
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel
from neosys_pharma.infrastructure.import_dossier_models import (
    DossierImportCommandeModel, DossierImportModel,
)
from neosys_pharma.infrastructure.import_expedition_models import (
    AffectationExpeditionModel, EvenementExpeditionImportModel, ExpeditionImportModel,
)
from neosys_pharma.infrastructure.reception_models import BonReceptionModel, LigneBonReceptionModel


def _json(value):
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


class ImportExpeditionService:
    """La session et la transaction sont possédées par le service applicatif appelant."""

    def __init__(self, session):
        self.s = session

    def _dossier(self, organisation_id, site_id, dossier_id, *, lock=False):
        stmt = select(DossierImportModel).where(
            DossierImportModel.id_dossier == dossier_id,
            DossierImportModel.organisation_id == organisation_id,
            DossierImportModel.site_id == site_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        row = self.s.scalar(stmt)
        if row is None:
            raise LookupError("Dossier d'importation introuvable dans ce site.")
        return row

    def _expedition(self, organisation_id, site_id, dossier_id, expedition_id, *, lock=False):
        stmt = select(ExpeditionImportModel).where(
            ExpeditionImportModel.id_expedition == expedition_id,
            ExpeditionImportModel.organisation_id == organisation_id,
            ExpeditionImportModel.site_id == site_id,
            ExpeditionImportModel.dossier_id == dossier_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        row = self.s.scalar(stmt)
        if row is None:
            raise LookupError("Expédition introuvable dans ce dossier.")
        return row

    def _verifier_dossier_ouvert(self, organisation_id, site_id, dossier_id, *, lock=False):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=lock)
        if dossier.statut not in ("BROUILLON", "OUVERT"):
            raise ValueError("Le dossier d’importation est clôturé ou annulé ; aucune expédition ne peut être modifiée.")
        return dossier

    @staticmethod
    def _expedition_data(row):
        return {
            "id_expedition": row.id_expedition, "organisation_id": row.organisation_id,
            "site_id": row.site_id, "dossier_id": row.dossier_id,
            "reference": row.reference, "mode_transport": row.mode_transport,
            "transporteur": row.transporteur, "reference_transport": row.reference_transport,
            "origine": row.origine, "destination": row.destination,
            "date_depart_prevue": row.date_depart_prevue, "date_depart_reelle": row.date_depart_reelle,
            "date_arrivee_prevue": row.date_arrivee_prevue, "date_arrivee_reelle": row.date_arrivee_reelle,
            "statut": row.statut, "revision": row.revision,
            "cree_par": row.cree_par, "cree_le": row.cree_le,
            "modifie_par": row.modifie_par, "modifie_le": row.modifie_le,
        }

    def _event(self, expedition, action, actor_id, before, after):
        self.s.add(EvenementExpeditionImportModel(
            organisation_id=expedition.organisation_id, site_id=expedition.site_id,
            dossier_id=expedition.dossier_id, expedition_id=expedition.id_expedition,
            action=action, acteur_id=actor_id,
            avant=_json(before) if before is not None else None, apres=_json(after),
        ))
        self.s.flush()

    def creer(self, *, organisation_id, site_id, dossier_id, acteur_id, reference,
              mode_transport, transporteur, reference_transport=None, origine=None,
              destination=None, date_depart_prevue=None, date_arrivee_prevue=None,
              cle_idempotence=None):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        if dossier.statut not in ("BROUILLON", "OUVERT"):
            raise ValueError("Une expédition ne peut être créée que dans un dossier ouvert.")
        reference, mode_transport, transporteur = validate_expedition_fields(
            reference=reference, mode_transport=mode_transport, transporteur=transporteur,
            date_depart_prevue=date_depart_prevue, date_arrivee_prevue=date_arrivee_prevue,
        )
        if cle_idempotence:
            previous = self.s.scalar(select(ExpeditionImportModel).where(
                ExpeditionImportModel.organisation_id == organisation_id,
                ExpeditionImportModel.cle_idempotence == cle_idempotence,
            ).with_for_update())
            if previous:
                candidate = (previous.dossier_id, previous.reference, previous.mode_transport, previous.transporteur)
                requested = (dossier_id, reference, mode_transport, transporteur)
                if candidate != requested:
                    raise ImportDossierError("IDEMPOTENCY_CONFLICT", "Cette clé d'idempotence a déjà servi à une autre création d'expédition.")
                return self.detail(organisation_id, site_id, dossier_id, previous.id_expedition)
        expedition = ExpeditionImportModel(
            organisation_id=organisation_id, site_id=site_id, dossier_id=dossier_id,
            reference=reference, mode_transport=mode_transport, transporteur=transporteur,
            reference_transport=reference_transport, origine=origine, destination=destination,
            date_depart_prevue=date_depart_prevue, date_arrivee_prevue=date_arrivee_prevue,
            statut="BROUILLON", revision=1, cree_par=acteur_id, modifie_par=acteur_id,
            cle_idempotence=cle_idempotence,
        )
        self.s.add(expedition)
        self.s.flush()
        self._event(expedition, "CREATION", acteur_id, None, self._expedition_data(expedition))
        dossier.revision += 1
        return self.detail(organisation_id, site_id, dossier_id, expedition.id_expedition)

    def _allocation_rows(self, expedition):
        return self.s.execute(
            select(AffectationExpeditionModel, CommandeFournisseurModel, FournisseurModel,
                   LigneCommandeFournisseurModel, ProduitModel, ConditionnementModel)
            .join(CommandeFournisseurModel,
                  (CommandeFournisseurModel.id_commande == AffectationExpeditionModel.commande_id)
                  & (CommandeFournisseurModel.organisation_id == AffectationExpeditionModel.organisation_id))
            .join(FournisseurModel,
                  (FournisseurModel.id_fournisseur == CommandeFournisseurModel.fournisseur_id)
                  & (FournisseurModel.organisation_id == CommandeFournisseurModel.organisation_id))
            .join(LigneCommandeFournisseurModel,
                  (LigneCommandeFournisseurModel.id_ligne == AffectationExpeditionModel.ligne_commande_id)
                  & (LigneCommandeFournisseurModel.organisation_id == AffectationExpeditionModel.organisation_id))
            .join(ProduitModel,
                  (ProduitModel.id_produit == LigneCommandeFournisseurModel.produit_id)
                  & (ProduitModel.organisation_id == LigneCommandeFournisseurModel.organisation_id))
            .join(ConditionnementModel,
                  (ConditionnementModel.id_conditionnement == LigneCommandeFournisseurModel.conditionnement_id)
                  & (ConditionnementModel.organisation_id == LigneCommandeFournisseurModel.organisation_id))
            .where(AffectationExpeditionModel.organisation_id == expedition.organisation_id,
                   AffectationExpeditionModel.site_id == expedition.site_id,
                   AffectationExpeditionModel.dossier_id == expedition.dossier_id,
                   AffectationExpeditionModel.expedition_id == expedition.id_expedition)
            .order_by(CommandeFournisseurModel.reference, ProduitModel.nom, ConditionnementModel.libelle)
        ).all()

    def detail(self, organisation_id, site_id, dossier_id, expedition_id):
        expedition = self._expedition(organisation_id, site_id, dossier_id, expedition_id)
        allocations = []
        for allocation, order, supplier, line, product, packaging in self._allocation_rows(expedition):
            allocations.append({
                "id_affectation": allocation.id_affectation,
                "commande_id": order.id_commande, "reference_commande": order.reference,
                "fournisseur_id": supplier.id_fournisseur, "fournisseur": supplier.nom,
                "ligne_commande_id": line.id_ligne, "produit_id": line.produit_id,
                "produit": product.nom, "conditionnement_id": line.conditionnement_id,
                "conditionnement": packaging.libelle,
                "quantite_commandee_payante": line.quantite,
                "quantite_commandee_gratuite": line.quantite_gratuite_acceptee_snapshot or 0,
                "quantite_payante": allocation.quantite_payante,
                "quantite_gratuite": allocation.quantite_gratuite,
                "cle_idempotence": allocation.cle_idempotence,
            })
        events = self.s.scalars(select(EvenementExpeditionImportModel).where(
            EvenementExpeditionImportModel.organisation_id == organisation_id,
            EvenementExpeditionImportModel.site_id == site_id,
            EvenementExpeditionImportModel.dossier_id == dossier_id,
            EvenementExpeditionImportModel.expedition_id == expedition_id,
        ).order_by(EvenementExpeditionImportModel.cree_le, EvenementExpeditionImportModel.id_evenement)).all()
        history = [{"action": row.action, "acteur_id": row.acteur_id,
                    "avant": row.avant, "apres": row.apres, "cree_le": row.cree_le}
                   for row in events]
        return {**self._expedition_data(expedition), "affectations": allocations, "historique": history}

    def lister(self, *, organisation_id, site_id, dossier_id):
        self._dossier(organisation_id, site_id, dossier_id)
        rows = self.s.scalars(select(ExpeditionImportModel).where(
            ExpeditionImportModel.organisation_id == organisation_id,
            ExpeditionImportModel.site_id == site_id,
            ExpeditionImportModel.dossier_id == dossier_id,
        ).order_by(ExpeditionImportModel.cree_le, ExpeditionImportModel.reference)).all()
        return {"items": [self.detail(organisation_id, site_id, dossier_id, row.id_expedition) for row in rows],
                "total": len(rows)}

    def modifier(self, *, organisation_id, site_id, dossier_id, expedition_id, acteur_id,
                 revision_attendue, champs):
        self._verifier_dossier_ouvert(organisation_id, site_id, dossier_id, lock=True)
        expedition = self._expedition(organisation_id, site_id, dossier_id, expedition_id, lock=True)
        if expedition.statut != "BROUILLON":
            raise ValueError("Les informations logistiques ne sont modifiables qu'au brouillon.")
        if expedition.revision != revision_attendue:
            raise ImportDossierError("REVISION_CONFLICT", "L'expédition a été modifiée. Actualisez-la avant de réessayer.")
        before = self._expedition_data(expedition)
        values = {key: fields_value for key, fields_value in champs.items() if key in {
            "reference", "mode_transport", "transporteur", "reference_transport", "origine", "destination",
            "date_depart_prevue", "date_arrivee_prevue",
        }}
        next_values = {key: values.get(key, getattr(expedition, key)) for key in (
            "reference", "mode_transport", "transporteur", "date_depart_prevue", "date_arrivee_prevue")}
        reference, mode_transport, transporteur = validate_expedition_fields(**next_values)
        expedition.reference, expedition.mode_transport, expedition.transporteur = reference, mode_transport, transporteur
        for key in ("reference_transport", "origine", "destination", "date_depart_prevue", "date_arrivee_prevue"):
            if key in values:
                setattr(expedition, key, values[key])
        if expedition.date_depart_prevue and expedition.date_arrivee_prevue and expedition.date_arrivee_prevue < expedition.date_depart_prevue:
            raise ValueError("L'arrivée prévue doit être postérieure ou égale au départ prévu.")
        expedition.revision += 1
        expedition.modifie_par = acteur_id
        expedition.modifie_le = datetime.now(timezone.utc)
        self.s.flush()
        self._event(expedition, "MODIFICATION", acteur_id, before, self._expedition_data(expedition))
        return self.detail(organisation_id, site_id, dossier_id, expedition_id)

    def lignes_disponibles(self, *, organisation_id, site_id, dossier_id, expedition_id):
        expedition = self._expedition(organisation_id, site_id, dossier_id, expedition_id)
        if expedition.statut != "BROUILLON":
            return {"items": [], "total": 0}
        rows = self.s.execute(
            select(DossierImportCommandeModel, CommandeFournisseurModel, FournisseurModel,
                   LigneCommandeFournisseurModel, ProduitModel, ConditionnementModel)
            .join(CommandeFournisseurModel,
                  (CommandeFournisseurModel.id_commande == DossierImportCommandeModel.commande_id)
                  & (CommandeFournisseurModel.organisation_id == DossierImportCommandeModel.organisation_id))
            .join(FournisseurModel,
                  (FournisseurModel.id_fournisseur == CommandeFournisseurModel.fournisseur_id)
                  & (FournisseurModel.organisation_id == CommandeFournisseurModel.organisation_id))
            .join(LigneCommandeFournisseurModel,
                  (LigneCommandeFournisseurModel.commande_id == CommandeFournisseurModel.id_commande)
                  & (LigneCommandeFournisseurModel.organisation_id == CommandeFournisseurModel.organisation_id))
            .join(ProduitModel,
                  (ProduitModel.id_produit == LigneCommandeFournisseurModel.produit_id)
                  & (ProduitModel.organisation_id == LigneCommandeFournisseurModel.organisation_id))
            .join(ConditionnementModel,
                  (ConditionnementModel.id_conditionnement == LigneCommandeFournisseurModel.conditionnement_id)
                  & (ConditionnementModel.organisation_id == LigneCommandeFournisseurModel.organisation_id))
            .where(DossierImportCommandeModel.organisation_id == organisation_id,
                   DossierImportCommandeModel.site_id == site_id,
                   DossierImportCommandeModel.dossier_id == dossier_id,
                   DossierImportCommandeModel.actif.is_(True),
                   CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION",
                   CommandeFournisseurModel.statut == "TRANSMISE")
            .order_by(CommandeFournisseurModel.reference, ProduitModel.nom, ConditionnementModel.libelle)
        ).all()
        output = []
        for link, order, supplier, line, product, packaging in rows:
            current = self.s.scalar(select(AffectationExpeditionModel).where(
                AffectationExpeditionModel.organisation_id == organisation_id,
                AffectationExpeditionModel.expedition_id == expedition_id,
                AffectationExpeditionModel.ligne_commande_id == line.id_ligne,
            ))
            paid, free = self._allocated_totals(
                organisation_id, line.id_ligne,
                exclude_id=current.id_affectation if current else None,
            )
            paid_remaining = max(0, int(line.quantite) - paid)
            free_total = int(line.quantite_gratuite_acceptee_snapshot or 0)
            free_remaining = max(0, free_total - free)
            if paid_remaining == 0 and free_remaining == 0 and current is None:
                continue
            output.append({
                "dossier_liaison_id": link.id_liaison, "commande_id": order.id_commande,
                "reference_commande": order.reference, "fournisseur_id": supplier.id_fournisseur,
                "fournisseur": supplier.nom, "ligne_commande_id": line.id_ligne,
                "produit_id": line.produit_id, "produit": product.nom,
                "conditionnement_id": line.conditionnement_id, "conditionnement": packaging.libelle,
                "quantite_payante_restante": paid_remaining,
                "quantite_gratuite_restante": free_remaining,
                "id_affectation": current.id_affectation if current else None,
                "quantite_payante_affectee": current.quantite_payante if current else 0,
                "quantite_gratuite_affectee": current.quantite_gratuite if current else 0,
            })
        return {"items": output, "total": len(output)}

    def _allocated_totals(self, organisation_id, line_id, *, exclude_id=None):
        stmt = select(
            func.coalesce(func.sum(AffectationExpeditionModel.quantite_payante), 0),
            func.coalesce(func.sum(AffectationExpeditionModel.quantite_gratuite), 0),
        ).join(ExpeditionImportModel,
               (ExpeditionImportModel.id_expedition == AffectationExpeditionModel.expedition_id)
               & (ExpeditionImportModel.organisation_id == AffectationExpeditionModel.organisation_id))
        stmt = stmt.where(AffectationExpeditionModel.organisation_id == organisation_id,
                          AffectationExpeditionModel.ligne_commande_id == line_id,
                          ExpeditionImportModel.statut != "ANNULEE")
        if exclude_id:
            stmt = stmt.where(AffectationExpeditionModel.id_affectation != exclude_id)
        paid, free = self.s.execute(stmt).one()
        return int(paid or 0), int(free or 0)

    def affecter(self, *, organisation_id, site_id, dossier_id, expedition_id,
                 dossier_liaison_id, commande_id, ligne_commande_id, acteur_id,
                 quantite_payante, quantite_gratuite, cle_idempotence):
        self._verifier_dossier_ouvert(organisation_id, site_id, dossier_id, lock=True)
        expedition = self._expedition(organisation_id, site_id, dossier_id, expedition_id, lock=True)
        if expedition.statut != "BROUILLON":
            raise ValueError("Les lignes ne peuvent être affectées qu'à une expédition en brouillon.")
        if cle_idempotence:
            previous = self.s.scalar(select(AffectationExpeditionModel).where(
                AffectationExpeditionModel.organisation_id == organisation_id,
                AffectationExpeditionModel.cle_idempotence == cle_idempotence,
            ).with_for_update())
            if previous:
                expected = (expedition_id, dossier_liaison_id, commande_id, ligne_commande_id,
                            quantite_payante, quantite_gratuite)
                actual = (previous.expedition_id, previous.dossier_liaison_id, previous.commande_id,
                          previous.ligne_commande_id, previous.quantite_payante, previous.quantite_gratuite)
                if actual != expected:
                    raise ImportDossierError("IDEMPOTENCY_CONFLICT", "Cette clé d'idempotence a déjà servi à une autre affectation.")
                return self.detail(organisation_id, site_id, dossier_id, expedition_id)
        link = self.s.scalar(select(DossierImportCommandeModel).where(
            DossierImportCommandeModel.id_liaison == dossier_liaison_id,
            DossierImportCommandeModel.organisation_id == organisation_id,
            DossierImportCommandeModel.site_id == site_id,
            DossierImportCommandeModel.dossier_id == dossier_id,
            DossierImportCommandeModel.commande_id == commande_id,
            DossierImportCommandeModel.actif.is_(True),
        ).with_for_update())
        if link is None:
            raise ValueError("La commande n'est plus activement rattachée à ce dossier.")
        order = self.s.scalar(select(CommandeFournisseurModel).where(
            CommandeFournisseurModel.id_commande == commande_id,
            CommandeFournisseurModel.organisation_id == organisation_id,
            CommandeFournisseurModel.site_id == site_id,
            CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION",
            CommandeFournisseurModel.statut == "TRANSMISE",
        ).with_for_update())
        if order is None:
            raise ValueError("L'expédition exige une commande P6 IMPORTATION transmise.")
        line = self.s.scalar(select(LigneCommandeFournisseurModel).where(
            LigneCommandeFournisseurModel.id_ligne == ligne_commande_id,
            LigneCommandeFournisseurModel.organisation_id == organisation_id,
            LigneCommandeFournisseurModel.commande_id == commande_id,
        ).with_for_update())
        if line is None:
            raise ValueError("La ligne sélectionnée n'appartient pas à cette commande P6.")
        previous_line = self.s.scalar(select(AffectationExpeditionModel).where(
            AffectationExpeditionModel.organisation_id == organisation_id,
            AffectationExpeditionModel.expedition_id == expedition_id,
            AffectationExpeditionModel.ligne_commande_id == ligne_commande_id,
        ).with_for_update())
        if previous_line:
            raise ValueError("Cette ligne est déjà affectée à l'expédition. Modifiez l'affectation existante.")
        paid_allocated, free_allocated = self._allocated_totals(organisation_id, line.id_ligne)
        validate_expedition_allocation(
            quantite_payante=quantite_payante, quantite_gratuite=quantite_gratuite,
            quantite_payante_restante=max(0, int(line.quantite) - paid_allocated),
            quantite_gratuite_restante=max(0, int(line.quantite_gratuite_acceptee_snapshot or 0) - free_allocated),
        )
        allocation = AffectationExpeditionModel(
            organisation_id=organisation_id, site_id=site_id, dossier_id=dossier_id,
            expedition_id=expedition_id, dossier_liaison_id=dossier_liaison_id,
            commande_id=commande_id, ligne_commande_id=ligne_commande_id,
            quantite_payante=quantite_payante, quantite_gratuite=quantite_gratuite,
            cle_idempotence=cle_idempotence, cree_par=acteur_id,
        )
        self.s.add(allocation)
        expedition.revision += 1
        expedition.modifie_par = acteur_id
        expedition.modifie_le = datetime.now(timezone.utc)
        self.s.flush()
        self._event(expedition, "AFFECTATION_AJOUTEE", acteur_id, None, {
            "id_affectation": allocation.id_affectation, "commande_id": commande_id,
            "ligne_commande_id": ligne_commande_id, "quantite_payante": quantite_payante,
            "quantite_gratuite": quantite_gratuite,
        })
        return self.detail(organisation_id, site_id, dossier_id, expedition_id)

    def modifier_affectation(self, *, organisation_id, site_id, dossier_id, expedition_id,
                             affectation_id, acteur_id, revision_attendue,
                             quantite_payante, quantite_gratuite):
        self._verifier_dossier_ouvert(organisation_id, site_id, dossier_id, lock=True)
        expedition = self._expedition(organisation_id, site_id, dossier_id, expedition_id, lock=True)
        if expedition.statut != "BROUILLON":
            raise ValueError("Une affectation d'expédition n'est modifiable qu'au brouillon.")
        if expedition.revision != revision_attendue:
            raise ImportDossierError("REVISION_CONFLICT", "L'expédition a été modifiée. Actualisez-la avant de réessayer.")
        allocation = self.s.scalar(select(AffectationExpeditionModel).where(
            AffectationExpeditionModel.id_affectation == affectation_id,
            AffectationExpeditionModel.organisation_id == organisation_id,
            AffectationExpeditionModel.expedition_id == expedition_id,
        ).with_for_update())
        if allocation is None:
            raise LookupError("Affectation introuvable dans cette expédition.")
        line = self.s.scalar(select(LigneCommandeFournisseurModel).where(
            LigneCommandeFournisseurModel.id_ligne == allocation.ligne_commande_id,
            LigneCommandeFournisseurModel.organisation_id == organisation_id,
        ).with_for_update())
        paid_allocated, free_allocated = self._allocated_totals(
            organisation_id, allocation.ligne_commande_id, exclude_id=allocation.id_affectation,
        )
        validate_expedition_allocation(
            quantite_payante=quantite_payante, quantite_gratuite=quantite_gratuite,
            quantite_payante_restante=max(0, int(line.quantite) - paid_allocated),
            quantite_gratuite_restante=max(0, int(line.quantite_gratuite_acceptee_snapshot or 0) - free_allocated),
        )
        before = {"quantite_payante": allocation.quantite_payante, "quantite_gratuite": allocation.quantite_gratuite}
        allocation.quantite_payante, allocation.quantite_gratuite = quantite_payante, quantite_gratuite
        allocation.modifie_le = datetime.now(timezone.utc)
        expedition.revision += 1
        expedition.modifie_par = acteur_id
        expedition.modifie_le = datetime.now(timezone.utc)
        self.s.flush()
        self._event(expedition, "AFFECTATION_MODIFIEE", acteur_id, before,
                    {"id_affectation": allocation.id_affectation,
                     "quantite_payante": quantite_payante, "quantite_gratuite": quantite_gratuite})
        return self.detail(organisation_id, site_id, dossier_id, expedition_id)

    def _dossier_reconciliation(self, organisation_id, site_id, dossier_id):
        active_order_ids = self.s.scalars(select(DossierImportCommandeModel.commande_id).where(
            DossierImportCommandeModel.organisation_id == organisation_id,
            DossierImportCommandeModel.site_id == site_id,
            DossierImportCommandeModel.dossier_id == dossier_id,
            DossierImportCommandeModel.actif.is_(True),
        )).all()
        line_ids = set(self.s.scalars(select(LigneCommandeFournisseurModel.id_ligne).where(
            LigneCommandeFournisseurModel.organisation_id == organisation_id,
            LigneCommandeFournisseurModel.commande_id.in_(active_order_ids or [UUID(int=0)]),
        )).all())
        allocated = {}
        shipment_rows = self.s.execute(
            select(AffectationExpeditionModel.ligne_commande_id,
                   func.sum(AffectationExpeditionModel.quantite_payante),
                   func.sum(AffectationExpeditionModel.quantite_gratuite))
            .join(ExpeditionImportModel,
                  (ExpeditionImportModel.id_expedition == AffectationExpeditionModel.expedition_id)
                  & (ExpeditionImportModel.organisation_id == AffectationExpeditionModel.organisation_id))
            .where(AffectationExpeditionModel.organisation_id == organisation_id,
                   AffectationExpeditionModel.site_id == site_id,
                   AffectationExpeditionModel.dossier_id == dossier_id,
                   ExpeditionImportModel.statut != "ANNULEE")
            .group_by(AffectationExpeditionModel.ligne_commande_id)
        ).all()
        for line_id, paid, free in shipment_rows:
            allocated[line_id] = (int(paid or 0), int(free or 0))
        received = {}
        if active_order_ids:
            receipt_rows = self.s.execute(
                select(LigneBonReceptionModel.ligne_commande_id,
                       func.sum(LigneBonReceptionModel.livree_payante),
                       func.sum(LigneBonReceptionModel.livree_gratuite))
                .join(BonReceptionModel,
                      (BonReceptionModel.id_bon == LigneBonReceptionModel.bon_id)
                      & (BonReceptionModel.organisation_id == LigneBonReceptionModel.organisation_id))
                .where(BonReceptionModel.organisation_id == organisation_id,
                       BonReceptionModel.site_id == site_id,
                       BonReceptionModel.commande_id.in_(active_order_ids),
                       BonReceptionModel.statut == "CONFIRME")
                .group_by(LigneBonReceptionModel.ligne_commande_id)
            ).all()
            received = {line_id: (int(paid or 0), int(free or 0)) for line_id, paid, free in receipt_rows}
        complete = dossier_reconciliation_complete(allocations=allocated, receptions_confirmees=received)
        differences = []
        for line_id in sorted(line_ids | set(allocated) | set(received), key=str):
            expected, actual = allocated.get(line_id, (0, 0)), received.get(line_id, (0, 0))
            if expected != actual:
                differences.append({"ligne_commande_id": str(line_id),
                                    "expedie_payant": expected[0], "expedie_gratuit": expected[1],
                                    "recu_confirme_payant": actual[0], "recu_confirme_gratuit": actual[1]})
        return complete, differences

    def changer_statut(self, *, organisation_id, site_id, dossier_id, expedition_id,
                       acteur_id, statut_cible, revision_attendue, motif=None):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        if dossier.statut not in ("BROUILLON", "OUVERT"):
            raise ValueError("Le dossier d’importation est clôturé ou annulé ; le statut logistique ne peut plus évoluer.")
        expedition = self._expedition(organisation_id, site_id, dossier_id, expedition_id, lock=True)
        if expedition.revision != revision_attendue:
            raise ImportDossierError("REVISION_CONFLICT", "L'expédition a été modifiée. Actualisez-la avant de réessayer.")
        has_allocations = self.s.scalar(select(AffectationExpeditionModel.id_affectation).where(
            AffectationExpeditionModel.organisation_id == organisation_id,
            AffectationExpeditionModel.expedition_id == expedition_id,
        ).limit(1)) is not None
        complete, differences = self._dossier_reconciliation(organisation_id, site_id, dossier_id)
        others = self.s.scalars(select(ExpeditionImportModel.statut).where(
            ExpeditionImportModel.organisation_id == organisation_id,
            ExpeditionImportModel.site_id == site_id,
            ExpeditionImportModel.dossier_id == dossier_id,
            ExpeditionImportModel.id_expedition != expedition_id,
        )).all()
        all_arrived = all(status in ("ARRIVEE", "CLOTURE", "ANNULEE") for status in others)
        if statut_cible == "CLOTURE" and not complete:
            raise ValueError(f"Quantités non rapprochées avec P7 : {len(differences)} ligne(s) en écart.")
        if statut_cible == "CLOTURE" and not all_arrived:
            raise ValueError("L'expédition ne peut pas être clôturée tant qu'une autre expédition du dossier n'est pas arrivée ou clôturée.")
        validate_expedition_transition(
            expedition.statut, statut_cible, has_allocations=has_allocations,
            dossier_reconciled=complete and all_arrived,
        )
        reason = " ".join((motif or "").split())
        if statut_cible == "ANNULEE" and (not reason or len(reason) > 1000):
            raise ValueError("Un motif d'annulation de 1 à 1 000 caractères est obligatoire.")
        before = self._expedition_data(expedition)
        today = date.today()
        if statut_cible == "EXPEDIEE":
            expedition.date_depart_reelle = expedition.date_depart_reelle or today
        elif statut_cible == "ARRIVEE":
            expedition.date_arrivee_reelle = expedition.date_arrivee_reelle or today
        expedition.statut = statut_cible
        expedition.revision += 1
        expedition.modifie_par = acteur_id
        expedition.modifie_le = datetime.now(timezone.utc)
        self.s.flush()
        after = self._expedition_data(expedition)
        if statut_cible == "ANNULEE":
            after["motif_annulation"] = reason
        self._event(expedition, "STATUT_CHANGE", acteur_id, before, after)
        dossier.revision += 1
        return self.detail(organisation_id, site_id, dossier_id, expedition_id)

    def verifier_cloture_dossier(self, *, organisation_id, site_id, dossier_id):
        shipments = self.s.scalars(select(ExpeditionImportModel.statut).where(
            ExpeditionImportModel.organisation_id == organisation_id,
            ExpeditionImportModel.site_id == site_id,
            ExpeditionImportModel.dossier_id == dossier_id,
        )).all()
        if not shipments:
            return
        if any(status not in ("CLOTURE", "ANNULEE") for status in shipments):
            raise ValueError("Le dossier ne peut pas être clôturé : une ou plusieurs expéditions ne sont pas terminées.")
        complete, differences = self._dossier_reconciliation(organisation_id, site_id, dossier_id)
        if not complete:
            raise ValueError(f"Le dossier ne peut pas être clôturé : {len(differences)} quantité(s) d'expédition restent non rapprochées avec les réceptions P7 confirmées.")
