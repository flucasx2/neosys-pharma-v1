"""Workflow de consultation fournisseur L10, sans effet direct sur le stock."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4
from pathlib import Path

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from neosys_pharma.infrastructure.approvisionnement_models import (
    AllocationBesoinModel, ConsultationPrixModel, DemandeFournisseurModel,
    DecisionProformaModel, EvenementApprovisionnementModel,
    LigneConsultationPrixModel, LigneDecisionProformaModel,
    LigneProformaFournisseurModel, PieceJustificativeProformaModel,
    VersionProformaFournisseurModel,
)
from neosys_pharma.infrastructure.catalogue_models import (
    ConditionnementModel, ProduitModel, ReferenceProduitModel,
)
from neosys_pharma.infrastructure.commandes_fournisseur_models import (
    CommandeFournisseurModel, EvenementCommandeFournisseurModel,
    LigneCommandeFournisseurModel,
)
from neosys_pharma.infrastructure.fournisseurs_models import (
    FournisseurModel, ProduitFournisseurModel, TarifFournisseurModel,
)
from neosys_pharma.infrastructure.monnaie_models import DeviseModel, OrganisationMonnaieModel
from neosys_pharma.infrastructure.organisation_models import SiteModel
from neosys_pharma.infrastructure.reapprovisionnement_models import ListeCommandeModel as _ListeCommandeModel  # register P6 FK target
from neosys_pharma.infrastructure.securite_models import (
    AffectationRoleModel, AffectationSiteModel, RoleModel, UtilisateurModel,
)


class ApprovisionnementError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _json(value):
    return json.loads(json.dumps(value, default=lambda item: item.isoformat() if hasattr(item, "isoformat") else str(item), sort_keys=True))


def _fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(_json(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc)


def _as_uuid(value, label="Identifiant"):
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ApprovisionnementError("IDENTIFIANT_INVALIDE", f"{label} invalide.") from exc


class ApprovisionnementFournisseurService:
    """Services L10 bornés à l'organisation et au site transmis par l'API."""

    def __init__(self, session: Session, organisation_id: UUID, site_id: UUID, acteur_id: UUID):
        self.s = session
        self.org = _as_uuid(organisation_id, "Organisation")
        self.site = _as_uuid(site_id, "Site")
        self.actor = _as_uuid(acteur_id, "Acteur")

    def _scope(self):
        site = self.s.scalar(select(SiteModel).where(
            SiteModel.id_site == self.site, SiteModel.organisation_id == self.org, SiteModel.actif.is_(True)))
        actor = self.s.scalar(select(UtilisateurModel).where(
            UtilisateurModel.id_utilisateur == self.actor,
            UtilisateurModel.organisation_id == self.org, UtilisateurModel.actif.is_(True)))
        if site is None:
            raise ApprovisionnementError("SITE_HORS_PERIMETRE", "Le site n'appartient pas à l'organisation autorisée.")
        if actor is None:
            raise ApprovisionnementError("ACTEUR_HORS_PERIMETRE", "L'utilisateur actif n'appartient pas à l'organisation.")

    def _event(self, kind, aggregate_id, action, operation, key, payload, *, before=None, revision_before=None, revision_after=None):
        if not key or len(str(key)) > 120:
            raise ApprovisionnementError("CLE_IDEMPOTENCE_INVALIDE", "Une clé d'idempotence valide est obligatoire.")
        digest = _fingerprint(payload)
        old = self.s.scalar(select(EvenementApprovisionnementModel).where(
            EvenementApprovisionnementModel.organisation_id == self.org,
            EvenementApprovisionnementModel.operation == operation,
            EvenementApprovisionnementModel.cle_idempotence == str(key)))
        if old:
            if old.empreinte_requete != digest:
                raise ApprovisionnementError("CLE_IDEMPOTENCE_CONFLIT", "Cette clé a déjà été utilisée avec un contenu différent.")
            old._l10_replay = True
            return old
        event = EvenementApprovisionnementModel(
            organisation_id=self.org, type_agregat=kind, id_agregat=aggregate_id,
            action=action, operation=operation, cle_idempotence=str(key),
            empreinte_requete=digest, acteur_id=self.actor,
            revision_avant=revision_before, revision_apres=revision_after,
            avant=_json(before) if before is not None else None,
            apres=_json(payload),
        )
        event._l10_replay = False
        self.s.add(event)
        return event

    def _commit(self, message="L'opération n'a pas pu être enregistrée."):
        try:
            self.s.commit()
        except IntegrityError as exc:
            self.s.rollback()
            raise ApprovisionnementError("CONFLIT_INTEGRITE", message) from exc

    def _consultation(self, consultation_id, *, lock=False):
        stmt = select(ConsultationPrixModel).where(
            ConsultationPrixModel.id_consultation == _as_uuid(consultation_id),
            ConsultationPrixModel.organisation_id == self.org,
            ConsultationPrixModel.site_id == self.site)
        if lock:
            stmt = stmt.with_for_update()
        row = self.s.scalar(stmt)
        if row is None:
            raise ApprovisionnementError("CONSULTATION_INTROUVABLE", "Consultation introuvable dans ce site.")
        return row

    def _supplier(self, supplier_id):
        row = self.s.scalar(select(FournisseurModel).where(
            FournisseurModel.id_fournisseur == _as_uuid(supplier_id, "Fournisseur"),
            FournisseurModel.organisation_id == self.org, FournisseurModel.actif.is_(True)))
        if row is None:
            raise ApprovisionnementError("FOURNISSEUR_INVALIDE", "Le fournisseur est inactif ou hors organisation.")
        return row

    def _allocation_family(self, line_id):
        """Return the root demand line and all child lines routed to other suppliers.

        L10-02 has no dedicated parent-line column. The immutable audit event is
        therefore the authoritative link until a future additive schema change.
        """
        line_id = _as_uuid(line_id)
        events = list(self.s.scalars(select(EvenementApprovisionnementModel).where(
            EvenementApprovisionnementModel.organisation_id == self.org,
            EvenementApprovisionnementModel.type_agregat == "LIGNE_CONSULTATION_PRIX",
            EvenementApprovisionnementModel.action.in_(("SOLDE_REAFFECTE", "SOLDE_NON_PROPOSE_ANNULE")))))
        roots = {line_id}
        root_id = line_id
        changed = True
        while changed:
            changed = False
            for event in events:
                detail = event.apres or {}
                child = str(detail.get("child_line_id", ""))
                root = str(detail.get("root_line_id", ""))
                if child in {str(x) for x in roots} and root:
                    root_uuid = _as_uuid(root)
                    if root_uuid not in roots:
                        roots.add(root_uuid); root_id = root_uuid; changed = True
                if root in {str(x) for x in roots} and child:
                    child_uuid = _as_uuid(child)
                    if child_uuid not in roots:
                        roots.add(child_uuid); changed = True
        root_line = self.s.scalar(select(LigneConsultationPrixModel).where(
            LigneConsultationPrixModel.id_ligne == root_id,
            LigneConsultationPrixModel.organisation_id == self.org,
            LigneConsultationPrixModel.site_id == self.site).with_for_update())
        if root_line is None:
            raise ApprovisionnementError("LIGNE_CONSULTATION_INTROUVABLE", "La ligne d'origine n'existe plus dans ce site.")
        return root_line, roots, events

    def _quota_remaining(self, line_id):
        line_id = _as_uuid(line_id)
        states = self._quota_states([line_id], lock=True)
        state = states.get(line_id)
        if state is None:
            raise ApprovisionnementError("LIGNE_CONSULTATION_INTROUVABLE", "Ligne de besoin introuvable dans ce site.")
        return state["line"], {line_id}, state["quota_payant_restant"]

    def _quota_states(self, line_ids, *, lock=False):
        """Batched paid-quota projection shared by reads and write guards."""
        ids = sorted({_as_uuid(value) for value in line_ids}, key=str)
        if not ids:
            return {}
        stmt = select(LigneConsultationPrixModel).where(
            LigneConsultationPrixModel.id_ligne.in_(ids),
            LigneConsultationPrixModel.organisation_id == self.org,
            LigneConsultationPrixModel.site_id == self.site,
        )
        if lock:
            stmt = stmt.with_for_update()
        lines = list(self.s.scalars(stmt))
        if not lines:
            return {}
        actual_ids = [line.id_ligne for line in lines]
        allocation_rows = self.s.execute(select(
            AllocationBesoinModel.ligne_consultation_id,
            func.coalesce(func.sum(
                AllocationBesoinModel.quantite_payante_allouee
                - AllocationBesoinModel.quantite_payante_liberee
            ), 0),
        ).where(
            AllocationBesoinModel.organisation_id == self.org,
            AllocationBesoinModel.ligne_consultation_id.in_(actual_ids),
        ).group_by(AllocationBesoinModel.ligne_consultation_id)).all()
        allocated_by_line = {line_id: int(amount or 0) for line_id, amount in allocation_rows}
        events = list(self.s.scalars(select(EvenementApprovisionnementModel).where(
            EvenementApprovisionnementModel.organisation_id == self.org,
            EvenementApprovisionnementModel.type_agregat == "LIGNE_CONSULTATION_PRIX",
            EvenementApprovisionnementModel.id_agregat.in_(actual_ids),
            EvenementApprovisionnementModel.action.in_(("SOLDE_REAFFECTE", "SOLDE_NON_PROPOSE_ANNULE")),
        )))
        routed_by_line = {}
        canceled_by_line = {}
        for event in events:
            detail = event.apres or {}
            if event.action == "SOLDE_REAFFECTE":
                routed_by_line[event.id_agregat] = routed_by_line.get(event.id_agregat, 0) + int(detail.get("quantite", 0))
            elif event.action == "SOLDE_NON_PROPOSE_ANNULE":
                canceled_by_line[event.id_agregat] = canceled_by_line.get(event.id_agregat, 0) + int(detail.get("quantite_annulee", 0))
        result = {}
        for line in lines:
            allocated = allocated_by_line.get(line.id_ligne, 0)
            routed = routed_by_line.get(line.id_ligne, 0)
            canceled = canceled_by_line.get(line.id_ligne, 0)
            result[line.id_ligne] = {
                "line": line,
                "quantite_payante_allouee": allocated,
                "quantite_payante_reaffectee": routed,
                "quantite_payante_annulee": canceled,
                "quota_payant_restant": max(0, int(line.quantite_demandee_payante) - allocated - routed - canceled),
            }
        return result

    def lier_commande_demande_prix(self, order_id, consultation_id, key):
        """Mark a P6 draft as a non-firm price request and preserve its origin."""
        self._scope()
        order = self.s.scalar(select(CommandeFournisseurModel).where(
            CommandeFournisseurModel.id_commande == _as_uuid(order_id),
            CommandeFournisseurModel.organisation_id == self.org,
            CommandeFournisseurModel.site_id == self.site).with_for_update())
        consultation = self._consultation(consultation_id, lock=True)
        if order is None or order.statut != "EN_PREPARATION":
            raise ApprovisionnementError("COMMANDE_DEMANDE_PRIX_INVALIDE", "Seule une commande P6 en préparation peut servir de demande de prix.")
        if consultation.statut != "TRANSMISE":
            raise ApprovisionnementError("CONSULTATION_NON_TRANSMISE", "La demande de prix doit être transmise aux fournisseurs avant son association à la commande P6.")
        if consultation.mode_approvisionnement != order.mode_approvisionnement:
            raise ApprovisionnementError("MODE_APPROVISIONNEMENT_INCOHERENT", "Le mode de la demande de prix doit correspondre à celui de la commande P6.")
        lines = list(self.s.scalars(select(LigneCommandeFournisseurModel).where(
            LigneCommandeFournisseurModel.commande_id == order.id_commande,
            LigneCommandeFournisseurModel.organisation_id == self.org)))
        quote_lines = list(self.s.scalars(select(LigneConsultationPrixModel).where(
            LigneConsultationPrixModel.consultation_id == consultation.id_consultation,
            LigneConsultationPrixModel.organisation_id == self.org)))
        command_keys = {(str(x.produit_id), str(x.conditionnement_id), int(x.quantite)) for x in lines}
        quote_keys = {(str(x.produit_id), str(x.conditionnement_id), int(x.quantite_demandee_payante)) for x in quote_lines}
        if not lines or command_keys != quote_keys:
            raise ApprovisionnementError("DEMANDE_PRIX_LIGNES_INCOHERENTES", "Les produits, conditionnements et quantités doivent correspondre exactement à la commande initiale.")
        snapshot = dict(order.instantane_commercial or {})
        workflow = snapshot.get("workflow_l10")
        if workflow:
            if workflow.get("consultation_id") != str(consultation.id_consultation):
                raise ApprovisionnementError("COMMANDE_DEJA_LIEE", "Cette commande est déjà liée à une autre consultation.")
            return {"commande_id": str(order.id_commande), "consultation_id": str(consultation.id_consultation), "statut": order.statut}
        payload = {"commande_id": str(order.id_commande), "consultation_id": str(consultation.id_consultation),
                   "reference_commande": order.reference, "mode_approvisionnement": order.mode_approvisionnement, "lignes_initiales": [
                       {"ligne_id": str(x.id_ligne), "produit_id": str(x.produit_id), "conditionnement_id": str(x.conditionnement_id), "quantite_demandee": int(x.quantite)} for x in lines]}
        snapshot["workflow_l10"] = {"role": "DEMANDE_PRIX", "mode_approvisionnement": order.mode_approvisionnement, "consultation_id": str(consultation.id_consultation), "reference_consultation": consultation.reference,
                                     "reference_initiale": order.reference, "lignes_initiales": payload["lignes_initiales"]}
        order.instantane_commercial = snapshot
        order.revision += 1; order.modifie_le = _now()
        self.s.add(EvenementCommandeFournisseurModel(
            organisation_id=self.org, commande_id=order.id_commande, type_objet="COMMANDE",
            id_objet=order.id_commande, action="LIEE_DEMANDE_PRIX", acteur_id=self.actor,
            avant={"statut": order.statut, "revision": order.revision - 1,
                   "reference": order.reference, "lignes_initiales": payload["lignes_initiales"]},
            apres=payload, cle_idempotence=str(key)))
        self._event("COMMANDE_P6", order.id_commande, "LIEE_CONSULTATION", "commande.demande_prix.lier", key, payload)
        self._commit("La demande de prix P6 n'a pas pu être liée à la consultation.")
        return {"commande_id": str(order.id_commande), "consultation_id": str(consultation.id_consultation), "statut": order.statut}

    def traiter_solde_non_propose(self, line_id, data, key):
        """Explicitly cancel or route unoffered need; never creates a P7 backorder."""
        self._scope()
        line = self.s.scalar(select(LigneConsultationPrixModel).where(
            LigneConsultationPrixModel.id_ligne == _as_uuid(line_id),
            LigneConsultationPrixModel.organisation_id == self.org,
            LigneConsultationPrixModel.site_id == self.site).with_for_update())
        if line is None:
            raise ApprovisionnementError("LIGNE_CONSULTATION_INTROUVABLE", "Ligne de demande introuvable dans ce site.")
        version = self._version(data.get("version_id"), lock=True)
        decision = self.s.scalar(select(DecisionProformaModel).where(
            DecisionProformaModel.version_id == version.id_version,
            DecisionProformaModel.organisation_id == self.org,
            DecisionProformaModel.site_id == self.site))
        quote = self.s.scalar(select(LigneProformaFournisseurModel).where(
            LigneProformaFournisseurModel.id_ligne_proforma == _as_uuid(data.get("ligne_proforma_id")),
            LigneProformaFournisseurModel.version_id == version.id_version,
            LigneProformaFournisseurModel.ligne_consultation_id == line.id_ligne,
            LigneProformaFournisseurModel.organisation_id == self.org))
        accepted_line = self.s.scalar(select(LigneDecisionProformaModel).where(
            LigneDecisionProformaModel.decision_id == (decision.id_decision if decision else None),
            LigneDecisionProformaModel.ligne_proforma_id == (quote.id_ligne_proforma if quote else None),
            LigneDecisionProformaModel.organisation_id == self.org))
        if decision is None or decision.resultat not in {"ACCEPTEE", "ACCEPTEE_PARTIELLEMENT"} or quote is None or accepted_line is None:
            raise ApprovisionnementError("DECISION_INVALIDE", "Le solde ne peut être traité qu'après une décision d'acceptation de cette ligne.")
        proposed_unoffered = max(0, int(quote.quantite_demandee_payante_snapshot) - int(quote.quantite_payante_proposee))
        root, family, _ = self._allocation_family(line.id_ligne)
        quantity = int(data.get("quantite", 0))
        action = data.get("action")
        supplier_id = _as_uuid(data.get("fournisseur_id"), "Fournisseur") if data.get("fournisseur_id") else None
        justification = (data.get("motif") or "").strip()
        replay = self.s.scalar(select(EvenementApprovisionnementModel).where(
            EvenementApprovisionnementModel.organisation_id == self.org,
            EvenementApprovisionnementModel.operation == "consultation.solde.traiter",
            EvenementApprovisionnementModel.cle_idempotence == str(key)))
        if replay:
            previous = replay.apres or {}
            same = (previous.get("action") == action and previous.get("root_line_id") == str(root.id_ligne)
                    and previous.get("source_line_id") == str(line.id_ligne)
                    and previous.get("version_id") == str(version.id_version)
                    and previous.get("ligne_proforma_id") == str(quote.id_ligne_proforma)
                    and previous.get("quantite") == quantity and previous.get("motif") == justification
                    and (action != "COMMANDER_AILLEURS" or previous.get("fournisseur_id") == str(supplier_id)))
            if not same:
                raise ApprovisionnementError("CLE_IDEMPOTENCE_CONFLIT", "Cette clé a déjà servi à traiter un autre solde.")
            return previous.get("resultat", previous)
        if quantity < 1:
            raise ApprovisionnementError("QUANTITE_SOLDE_INVALIDE", "La quantité à traiter doit être positive.")
        if quantity > self._quota_remaining(line.id_ligne)[2]:
            raise ApprovisionnementError("QUOTA_PARTAGE_DEPASSE", "Le solde choisi dépasse le besoin encore disponible entre fournisseurs.")
        if quantity > proposed_unoffered:
            raise ApprovisionnementError("QUANTITE_NON_PROPOSEE_DEPASSEE", "La quantité choisie dépasse le solde non proposé par ce fournisseur.")
        if not justification:
            raise ApprovisionnementError("JUSTIFICATION_REQUISE", "Un motif est obligatoire pour tracer le traitement du solde.")
        payload = {"action": action, "root_line_id": str(root.id_ligne), "source_line_id": str(line.id_ligne),
                   "decision_id": str(decision.id_decision), "version_id": str(version.id_version),
                   "ligne_proforma_id": str(quote.id_ligne_proforma), "quantite": quantity, "motif": justification}
        if action == "ANNULER":
            payload["quantite_annulee"] = quantity
            payload["resultat"] = {"action": action, "quantite": quantity, "motif": justification,
                                   "acteur_id": str(self.actor), "cree_le": _now().isoformat()}
            self._event("LIGNE_CONSULTATION_PRIX", line.id_ligne, "SOLDE_NON_PROPOSE_ANNULE",
                        "consultation.solde.traiter", key, payload)
            self._commit("L'annulation du solde n'a pas pu être enregistrée.")
            return payload["resultat"]
        if action != "COMMANDER_AILLEURS":
            raise ApprovisionnementError("ACTION_SOLDE_INVALIDE", "Choisissez Annuler le solde ou Commander ailleurs.")
        if supplier_id is None:
            raise ApprovisionnementError("FOURNISSEUR_REQUIS", "Choisissez un autre fournisseur.")
        supplier = self._supplier(supplier_id)
        if supplier_id == decision.fournisseur_id:
            raise ApprovisionnementError("FOURNISSEUR_IDENTIQUE", "Choisissez un fournisseur différent de celui de la proposition.")
        reference = f"REPRISE-{root.id_ligne.hex[:12].upper()}-{secrets.token_hex(3).upper()}"
        consultation = ConsultationPrixModel(
            organisation_id=self.org, site_id=self.site, reference=reference,
            devise_souhaitee=data.get("devise_souhaitee"), mode_approvisionnement=decision.mode_approvisionnement,
            cree_par=self.actor, statut="TRANSMISE", revision=1,
            transmise_par=self.actor, transmise_le=_now())
        self.s.add(consultation); self.s.flush()
        position = int(self.s.scalar(select(func.coalesce(func.max(LigneConsultationPrixModel.position), 0)).where(
            LigneConsultationPrixModel.consultation_id == consultation.id_consultation,
            LigneConsultationPrixModel.organisation_id == self.org)) or 0) + 1
        child = LigneConsultationPrixModel(
            organisation_id=self.org, consultation_id=consultation.id_consultation, site_id=self.site,
            produit_id=root.produit_id, conditionnement_id=root.conditionnement_id, position=position,
            quantite_demandee_payante=quantity, designation_interne_snapshot=root.designation_interne_snapshot,
            cip_interne_snapshot=root.cip_interne_snapshot, conditionnement_interne_snapshot=root.conditionnement_interne_snapshot)
        self.s.add(child); self.s.flush()
        request = DemandeFournisseurModel(
            organisation_id=self.org, consultation_id=consultation.id_consultation, site_id=self.site,
            fournisseur_id=supplier.id_fournisseur, mode_approvisionnement=consultation.mode_approvisionnement,
            statut="TRANSMISE", revision=1, cree_par=self.actor,
            transmise_par=self.actor, transmise_le=_now(), canal_transmission="MANUEL")
        self.s.add(request); self.s.flush()
        payload.update({"child_consultation_id": str(consultation.id_consultation), "child_line_id": str(child.id_ligne),
                        "fournisseur_id": str(supplier.id_fournisseur), "fournisseur_nom": supplier.nom,
                        "root_line_id": str(root.id_ligne), "canal_transmission": "MANUEL"})
        payload["resultat"] = {"action": action, "quantite": quantity, "consultation_id": str(consultation.id_consultation),
                               "fournisseur_id": str(supplier.id_fournisseur), "reference": reference, "statut": "TRANSMISE"}
        self._event("LIGNE_CONSULTATION_PRIX", line.id_ligne, "SOLDE_REAFFECTE",
                    "consultation.solde.traiter", key, payload)
        origin_link = next((event for event in self.s.scalars(select(EvenementApprovisionnementModel).where(
            EvenementApprovisionnementModel.organisation_id == self.org,
            EvenementApprovisionnementModel.operation == "commande.demande_prix.lier"))
            if str((event.apres or {}).get("consultation_id")) == str(root.consultation_id)), None)
        origin_order = self.s.scalar(select(CommandeFournisseurModel).where(
            CommandeFournisseurModel.id_commande == _as_uuid((origin_link.apres or {}).get("commande_id")),
            CommandeFournisseurModel.organisation_id == self.org,
            CommandeFournisseurModel.site_id == self.site).with_for_update()) if origin_link else None
        if origin_order:
            self.s.add(EvenementCommandeFournisseurModel(
                organisation_id=self.org, commande_id=origin_order.id_commande,
                type_objet="CONSULTATION_L10", id_objet=consultation.id_consultation,
                action="SOLDE_REAFFECTE", acteur_id=self.actor,
                avant={"ligne_consultation_id": str(line.id_ligne), "quantite_non_proposee": quantity},
                apres={"consultation_id": str(consultation.id_consultation), "reference": reference,
                       "fournisseur_id": str(supplier.id_fournisseur), "fournisseur_nom": supplier.nom,
                       "quantite": quantity, "root_line_id": str(root.id_ligne)},
                cle_idempotence=str(key)))
        self._commit("La nouvelle demande fournisseur n'a pas pu être créée.")
        return payload["resultat"]

    def catalogue(self, q="", limit=50, offset=0):
        self._scope()
        cip = select(ReferenceProduitModel.valeur).where(
            ReferenceProduitModel.organisation_id == self.org,
            ReferenceProduitModel.conditionnement_id == ConditionnementModel.id_conditionnement,
            ReferenceProduitModel.type_reference == "CIP7",
            ReferenceProduitModel.actif.is_(True),
        ).order_by(ReferenceProduitModel.valeur).limit(1).scalar_subquery()
        query = select(ProduitModel, ConditionnementModel, cip.label("cip")).join(
            ConditionnementModel, ConditionnementModel.produit_id == ProduitModel.id_produit).where(
                ProduitModel.organisation_id == self.org,
                ConditionnementModel.organisation_id == self.org,
                ProduitModel.actif.is_(True))
        if q:
            term = f"%{q.strip()}%"
            query = query.where(or_(ProduitModel.nom.ilike(term), ConditionnementModel.libelle.ilike(term), cip.ilike(term)))
        rows = self.s.execute(query.order_by(ProduitModel.nom, ConditionnementModel.libelle).offset(offset).limit(min(max(limit, 1), 100))).all()
        result = []
        for product, pack, cip_value in rows:
            result.append({"produit_id": str(product.id_produit), "conditionnement_id": str(pack.id_conditionnement),
                           "designation": product.nom, "cip": cip_value, "conditionnement": pack.libelle,
                           "qualification": product.etat_qualification, "qualification_conditionnement": pack.etat_qualification})
        return result

    def fournisseurs(self, q="", limit=100):
        self._scope()
        stmt = select(FournisseurModel).where(FournisseurModel.organisation_id == self.org, FournisseurModel.actif.is_(True))
        if q:
            stmt = stmt.where(or_(FournisseurModel.nom.ilike(f"%{q.strip()}%"), FournisseurModel.code.ilike(f"%{q.strip()}%")))
        return [{"id": str(row.id_fournisseur), "code": row.code, "nom": row.nom}
                for row in self.s.scalars(stmt.order_by(FournisseurModel.nom).limit(min(max(limit, 1), 200)))]

    def referentiel_devises(self):
        self._scope()
        configuration = self.s.get(OrganisationMonnaieModel, self.org)
        devises = self.s.scalars(select(DeviseModel).where(DeviseModel.active.is_(True)).order_by(DeviseModel.code))
        return {
            "devise_reference": configuration.devise_reference if configuration else None,
            "devises": [{"code": row.code, "nom": row.nom, "unites_mineures": row.unites_mineures} for row in devises],
        }

    def creer_consultation(self, data, key):
        self._scope()
        mode = data.get("mode_approvisionnement", "LOCAL")
        if mode not in {"LOCAL", "IMPORTATION"}:
            raise ApprovisionnementError("MODE_APPROVISIONNEMENT_INVALIDE", "Le mode doit être LOCAL ou IMPORTATION.")
        payload = {"reference": data["reference"].strip(), "date_limite_reponse": data.get("date_limite_reponse"), "devise_souhaitee": data.get("devise_souhaitee"), "mode_approvisionnement": mode}
        digest = _fingerprint(payload)
        existing = self.s.scalar(select(EvenementApprovisionnementModel).where(
            EvenementApprovisionnementModel.organisation_id == self.org,
            EvenementApprovisionnementModel.operation == "consultation.creer",
            EvenementApprovisionnementModel.cle_idempotence == str(key)))
        if existing:
            if existing.empreinte_requete != digest:
                raise ApprovisionnementError("CLE_IDEMPOTENCE_CONFLIT", "Clé de création déjà utilisée avec un autre contenu.")
            return self._detail_consultation(existing.id_agregat)
        row = ConsultationPrixModel(
            organisation_id=self.org, site_id=self.site, reference=payload["reference"],
            date_limite_reponse=payload["date_limite_reponse"], devise_souhaitee=payload["devise_souhaitee"],
            mode_approvisionnement=mode, cree_par=self.actor, statut="BROUILLON", revision=1)
        self.s.add(row); self.s.flush()
        self._event("CONSULTATION_PRIX", row.id_consultation, "CREATION", "consultation.creer", key,
                    payload, revision_after=1)
        self._commit("La référence de consultation existe déjà ou les données sont invalides.")
        return self._detail_consultation(row.id_consultation)

    def ajouter_ligne(self, consultation_id, data, key):
        self._scope(); row = self._consultation(consultation_id, lock=True)
        if row.statut != "BROUILLON":
            raise ApprovisionnementError("CONSULTATION_NON_MODIFIABLE", "Seule une consultation en brouillon peut être modifiée.")
        product_id, pack_id = _as_uuid(data["produit_id"]), _as_uuid(data["conditionnement_id"])
        product = self.s.scalar(select(ProduitModel).where(ProduitModel.id_produit == product_id, ProduitModel.organisation_id == self.org, ProduitModel.actif.is_(True)))
        pack = self.s.scalar(select(ConditionnementModel).where(ConditionnementModel.id_conditionnement == pack_id, ConditionnementModel.produit_id == product_id, ConditionnementModel.organisation_id == self.org))
        if product is None or pack is None or not pack.actif:
            raise ApprovisionnementError("PRODUIT_CONDITIONNEMENT_INVALIDE", "Le produit ou son conditionnement est inactif ou hors organisation.")
        if self.s.scalar(select(LigneConsultationPrixModel.id_ligne).where(
            LigneConsultationPrixModel.consultation_id == row.id_consultation,
            LigneConsultationPrixModel.organisation_id == self.org,
            LigneConsultationPrixModel.produit_id == product_id,
            LigneConsultationPrixModel.conditionnement_id == pack_id,
        ).limit(1)):
            raise ApprovisionnementError("LIGNE_DEJA_PRESENTE", "Ce produit et ce conditionnement figurent déjà dans la consultation.")
        quantity = int(data["quantite_demandee_payante"])
        if quantity < 1:
            raise ApprovisionnementError("QUANTITE_INVALIDE", "La quantité demandée doit être positive.")
        payload = {"consultation_id": str(row.id_consultation), "produit_id": str(product_id), "conditionnement_id": str(pack_id), "quantite_demandee_payante": quantity}
        ev = self._event("CONSULTATION_PRIX", row.id_consultation, "AJOUT_LIGNE", "consultation.ligne.ajouter", key, payload, revision_before=row.revision, revision_after=row.revision + 1)
        if getattr(ev, "_l10_replay", False):
            self.s.rollback(); return self._detail_consultation(row.id_consultation)
        cip = self.s.scalar(select(ReferenceProduitModel.valeur).where(ReferenceProduitModel.organisation_id == self.org, ReferenceProduitModel.conditionnement_id == pack_id, ReferenceProduitModel.type_reference == "CIP7", ReferenceProduitModel.actif.is_(True)).limit(1))
        position = self.s.scalar(select(func.coalesce(func.max(LigneConsultationPrixModel.position), 0)).where(LigneConsultationPrixModel.consultation_id == row.id_consultation, LigneConsultationPrixModel.organisation_id == self.org)) + 1
        self.s.add(LigneConsultationPrixModel(organisation_id=self.org, consultation_id=row.id_consultation, site_id=self.site, produit_id=product_id, conditionnement_id=pack_id, position=position, quantite_demandee_payante=quantity, designation_interne_snapshot=product.nom, cip_interne_snapshot=cip, conditionnement_interne_snapshot=pack.libelle))
        row.revision += 1; row.modifie_le = _now()
        self._commit("Cette ligne existe déjà ou ses références ne sont plus valides.")
        return self._detail_consultation(row.id_consultation)

    def inviter_fournisseurs(self, consultation_id, supplier_ids, key):
        self._scope(); row = self._consultation(consultation_id, lock=True)
        if row.statut != "BROUILLON":
            raise ApprovisionnementError("CONSULTATION_NON_MODIFIABLE", "Les fournisseurs ne peuvent être ajoutés qu'avant transmission.")
        ids = sorted({_as_uuid(i, "Fournisseur") for i in supplier_ids}, key=str)
        if not ids:
            raise ApprovisionnementError("FOURNISSEUR_REQUIS", "Sélectionnez au moins un fournisseur.")
        payload = {"consultation_id": str(row.id_consultation), "fournisseurs": [str(x) for x in ids]}
        ev = self._event("CONSULTATION_PRIX", row.id_consultation, "INVITATIONS_PREPAREES", "consultation.fournisseurs.inviter", key, payload, revision_before=row.revision, revision_after=row.revision + 1)
        if getattr(ev, "_l10_replay", False):
            self.s.rollback(); return self._detail_consultation(row.id_consultation)
        for supplier_id in ids:
            self._supplier(supplier_id)
            existing = self.s.scalar(select(DemandeFournisseurModel).where(DemandeFournisseurModel.consultation_id == row.id_consultation, DemandeFournisseurModel.organisation_id == self.org, DemandeFournisseurModel.fournisseur_id == supplier_id))
            if existing is None:
                self.s.add(DemandeFournisseurModel(organisation_id=self.org, consultation_id=row.id_consultation, site_id=self.site, fournisseur_id=supplier_id, mode_approvisionnement=row.mode_approvisionnement, statut="BROUILLON", revision=1, cree_par=self.actor))
        row.revision += 1; row.modifie_le = _now()
        self._commit("Un fournisseur est déjà invité ou n'appartient pas à cette organisation.")
        return self._detail_consultation(row.id_consultation)

    def transmettre(self, consultation_id, key):
        self._scope(); row = self._consultation(consultation_id, lock=True)
        if row.statut == "TRANSMISE":
            return self._detail_consultation(row.id_consultation)
        if row.statut != "BROUILLON":
            raise ApprovisionnementError("TRANSITION_INTERDITE", "Cette consultation ne peut plus être transmise.")
        lines = list(self.s.scalars(select(LigneConsultationPrixModel).where(LigneConsultationPrixModel.consultation_id == row.id_consultation, LigneConsultationPrixModel.organisation_id == self.org)))
        requests = list(self.s.scalars(select(DemandeFournisseurModel).where(DemandeFournisseurModel.consultation_id == row.id_consultation, DemandeFournisseurModel.organisation_id == self.org).with_for_update()))
        if not lines or not requests:
            raise ApprovisionnementError("CONSULTATION_INCOMPLETE", "Ajoutez au moins une ligne et un fournisseur avant transmission.")
        payload = {"consultation_id": str(row.id_consultation), "demandes": sorted(str(r.id_demande) for r in requests)}
        self._event("CONSULTATION_PRIX", row.id_consultation, "TRANSMISSION", "consultation.transmettre", key, payload, revision_before=row.revision, revision_after=row.revision + 1)
        now = _now()
        row.statut = "TRANSMISE"; row.transmise_par = self.actor; row.transmise_le = now; row.revision += 1; row.modifie_le = now
        for request in requests:
            request.statut = "TRANSMISE"; request.transmise_par = self.actor; request.transmise_le = now; request.canal_transmission = "MANUEL"; request.revision += 1
        self._commit("La transmission de la consultation n'a pas pu être enregistrée.")
        return self._detail_consultation(row.id_consultation)

    def lister_consultations(self, q="", limit=50, offset=0):
        self._scope(); stmt = select(ConsultationPrixModel).where(ConsultationPrixModel.organisation_id == self.org, ConsultationPrixModel.site_id == self.site)
        if q:
            stmt = stmt.where(ConsultationPrixModel.reference.ilike(f"%{q.strip()}%"))
        rows = list(self.s.scalars(stmt.order_by(ConsultationPrixModel.cree_le.desc()).offset(offset).limit(min(limit, 100))))
        if not rows:
            return []
        ids = [row.id_consultation for row in rows]
        lines = list(self.s.scalars(select(LigneConsultationPrixModel).where(
            LigneConsultationPrixModel.consultation_id.in_(ids),
            LigneConsultationPrixModel.organisation_id == self.org,
            LigneConsultationPrixModel.site_id == self.site,
        ).order_by(LigneConsultationPrixModel.consultation_id, LigneConsultationPrixModel.position)))
        requests = list(self.s.scalars(select(DemandeFournisseurModel).where(
            DemandeFournisseurModel.consultation_id.in_(ids),
            DemandeFournisseurModel.organisation_id == self.org,
            DemandeFournisseurModel.site_id == self.site,
        )))
        lines_by_consultation, requests_by_consultation = {}, {}
        for line in lines:
            lines_by_consultation.setdefault(line.consultation_id, []).append(line)
        for request in requests:
            requests_by_consultation.setdefault(request.consultation_id, []).append(request)
        return [self._projection_consultation(row, lines_by_consultation.get(row.id_consultation, []),
                                               requests_by_consultation.get(row.id_consultation, [])) for row in rows]

    def _detail_consultation(self, consultation_id):
        row = self._consultation(consultation_id)
        lines = list(self.s.scalars(select(LigneConsultationPrixModel).where(LigneConsultationPrixModel.consultation_id == row.id_consultation, LigneConsultationPrixModel.organisation_id == self.org).order_by(LigneConsultationPrixModel.position)))
        requests = list(self.s.scalars(select(DemandeFournisseurModel).where(DemandeFournisseurModel.consultation_id == row.id_consultation, DemandeFournisseurModel.organisation_id == self.org)))
        return self._projection_consultation(row, lines, requests)

    @staticmethod
    def _projection_consultation(row, lines, requests):
        return {"id": str(row.id_consultation), "reference": row.reference, "statut": row.statut, "mode_approvisionnement": row.mode_approvisionnement, "revision": row.revision, "site_id": str(row.site_id), "date_limite_reponse": row.date_limite_reponse.isoformat() if row.date_limite_reponse else None, "devise_souhaitee": row.devise_souhaitee,
                "lignes": [{"id": str(x.id_ligne), "produit_id": str(x.produit_id), "conditionnement_id": str(x.conditionnement_id), "position": x.position, "quantite_demandee_payante": x.quantite_demandee_payante, "designation": x.designation_interne_snapshot, "cip": x.cip_interne_snapshot, "conditionnement": x.conditionnement_interne_snapshot} for x in lines],
                "fournisseurs": [{"demande_id": str(r.id_demande), "fournisseur_id": str(r.fournisseur_id), "mode_approvisionnement": r.mode_approvisionnement, "statut": r.statut, "revision": r.revision} for r in requests]}

    def lister_demandes(self, limit=100):
        self._scope()
        rows = self.s.scalars(select(DemandeFournisseurModel).where(
            DemandeFournisseurModel.organisation_id == self.org,
            DemandeFournisseurModel.site_id == self.site).order_by(DemandeFournisseurModel.cree_le.desc()).limit(min(limit, 200)))
        return [self._detail_demande(row.id_demande) for row in rows]

    def _demande(self, request_id, *, lock=False):
        stmt = select(DemandeFournisseurModel).where(
            DemandeFournisseurModel.id_demande == _as_uuid(request_id),
            DemandeFournisseurModel.organisation_id == self.org,
            DemandeFournisseurModel.site_id == self.site)
        if lock: stmt = stmt.with_for_update()
        row = self.s.scalar(stmt)
        if row is None: raise ApprovisionnementError("DEMANDE_INTROUVABLE", "Demande fournisseur introuvable dans ce site.")
        return row

    def _detail_demande(self, request_id):
        row = self._demande(request_id)
        supplier = self._supplier(row.fournisseur_id)
        versions = list(self.s.scalars(select(VersionProformaFournisseurModel).where(
            VersionProformaFournisseurModel.demande_id == row.id_demande,
            VersionProformaFournisseurModel.organisation_id == self.org).order_by(VersionProformaFournisseurModel.numero_version.desc())))
        return {"id": str(row.id_demande), "consultation_id": str(row.consultation_id), "fournisseur_id": str(row.fournisseur_id),
                "fournisseur_nom": supplier.nom, "statut": row.statut, "revision": row.revision,
                "reference_externe": row.reference_externe, "versions": [self._detail_version(v.id_version) for v in versions]}

    def _version(self, version_id, *, lock=False):
        stmt = select(VersionProformaFournisseurModel).where(
            VersionProformaFournisseurModel.id_version == _as_uuid(version_id),
            VersionProformaFournisseurModel.organisation_id == self.org,
            VersionProformaFournisseurModel.site_id == self.site)
        if lock: stmt = stmt.with_for_update()
        row = self.s.scalar(stmt)
        if row is None: raise ApprovisionnementError("PROFORMA_INTROUVABLE", "Version de proforma introuvable dans ce site.")
        return row

    def _detail_version(self, version_id):
        row = self._version(version_id)
        lines = list(self.s.scalars(select(LigneProformaFournisseurModel).where(
            LigneProformaFournisseurModel.version_id == row.id_version,
            LigneProformaFournisseurModel.organisation_id == self.org)))
        source_ids = [x.ligne_consultation_id for x in lines]
        source_rows = list(self.s.scalars(select(LigneConsultationPrixModel).where(
            LigneConsultationPrixModel.id_ligne.in_(source_ids),
            LigneConsultationPrixModel.organisation_id == self.org))) if source_ids else []
        source_by_id = {x.id_ligne: x for x in source_rows}
        evidence = list(self.s.scalars(select(PieceJustificativeProformaModel).where(
            PieceJustificativeProformaModel.version_id == row.id_version,
            PieceJustificativeProformaModel.organisation_id == self.org)))
        decision = self.s.scalar(select(DecisionProformaModel).where(
            DecisionProformaModel.version_id == row.id_version,
            DecisionProformaModel.organisation_id == self.org))
        quota_by_line = self._quota_states(source_ids)
        decision_detail = self._detail_decision(decision.id_decision) if decision else None
        accepted_by_quote = {item["ligne_proforma_id"]: item for item in (decision_detail or {}).get("lignes", [])}
        quote_lines = []
        for quote_line in lines:
            source = source_by_id[quote_line.ligne_consultation_id]
            quota = quota_by_line[quote_line.ligne_consultation_id]
            accepted = accepted_by_quote.get(str(quote_line.id_ligne_proforma), {})
            unoffered = max(0, int(quote_line.quantite_demandee_payante_snapshot) - int(quote_line.quantite_payante_proposee))
            quote_lines.append({
                "id": str(quote_line.id_ligne_proforma), "ligne_consultation_id": str(quote_line.ligne_consultation_id),
                "produit_id": str(quote_line.produit_id), "conditionnement_id": str(quote_line.conditionnement_id),
                "designation_interne": source.designation_interne_snapshot, "cip_interne": source.cip_interne_snapshot,
                "conditionnement_interne": source.conditionnement_interne_snapshot,
                "cip_fournisseur": quote_line.cip_fournisseur, "reference_fournisseur": quote_line.reference_fournisseur,
                "designation_fournisseur": quote_line.designation_fournisseur,
                "conditionnement_fournisseur": quote_line.conditionnement_fournisseur,
                "quantite_demandee": quote_line.quantite_demandee_payante_snapshot,
                "quantite_payante_proposee": quote_line.quantite_payante_proposee,
                "quantite_gratuite_proposee": quote_line.quantite_gratuite_proposee,
                "quantite_payante_acceptee": accepted.get("quantite_payante_acceptee", 0),
                "quantite_gratuite_acceptee": accepted.get("quantite_gratuite_acceptee", 0),
                "quantite_payante_allouee": quota["quantite_payante_allouee"],
                "quantite_payante_reaffectee": quota["quantite_payante_reaffectee"],
                "quantite_payante_annulee": quota["quantite_payante_annulee"],
                "quota_payant_restant": quota["quota_payant_restant"],
                "quantite_non_proposee_initiale": unoffered,
                "quantite_non_proposee_restante": min(unoffered, quota["quota_payant_restant"]),
                "prix_unitaire": str(quote_line.prix_unitaire) if quote_line.prix_unitaire is not None else None,
                "provenance": quote_line.provenance_observation, "observations": quote_line.observations,
                "justification": quote_line.justification,
            })
        return {"id": str(row.id_version), "demande_id": str(row.demande_id), "consultation_id": str(row.consultation_id), "fournisseur_id": str(row.fournisseur_id), "mode_approvisionnement": row.mode_approvisionnement, "numero_version": row.numero_version,
                "statut": row.statut, "revision": row.revision, "reference_document": row.reference_document,
                "date_document": row.date_document.isoformat() if row.date_document else None,
                "devise": row.devise, "base_prix": row.base_prix,
                "justification_base_non_precisee": row.justification_base_non_precisee,
                "saisie_par": str(row.saisie_par), "depose_par": str(row.depose_par) if row.depose_par else None,
                "lignes": quote_lines,
                "pieces": [{"id": str(x.id_piece), "media_type": x.media_type, "taille_octets": x.taille_octets, "sha256": x.sha256} for x in evidence],
                "decision": decision_detail}

    def enregistrer_proforma(self, demande_id, data, key):
        self._scope(); request = self._demande(demande_id, lock=True)
        if request.statut not in {"TRANSMISE", "REPONSES_EN_COURS"}:
            raise ApprovisionnementError("DEMANDE_NON_TRANSMISE", "La proforma ne peut être saisie que pour une demande transmise.")
        basis = data.get("base_prix")
        currency = str(data.get("devise", "")).upper()
        if basis not in {"HT", "TTC", "NON_PRECISEE"} or len(currency) != 3:
            raise ApprovisionnementError("BASE_PRIX_INVALIDE", "Précisez la devise et une base HT, TTC ou non précisée.")
        if basis == "NON_PRECISEE" and not (data.get("justification_base_non_precisee") or "").strip():
            raise ApprovisionnementError("JUSTIFICATION_REQUISE", "Justifiez l'absence de base de prix précisée.")
        lines_data = data.get("lignes") or []
        if not lines_data:
            raise ApprovisionnementError("PROFORMA_SANS_LIGNE", "Une proforma doit contenir au moins une ligne.")
        payload = {"demande_id": str(request.id_demande), **_json(data)}
        existing_event = self.s.scalar(select(EvenementApprovisionnementModel).where(
            EvenementApprovisionnementModel.organisation_id == self.org,
            EvenementApprovisionnementModel.operation == "proforma.enregistrer",
            EvenementApprovisionnementModel.cle_idempotence == str(key)))
        if existing_event:
            if existing_event.empreinte_requete != _fingerprint(payload):
                raise ApprovisionnementError("CLE_IDEMPOTENCE_CONFLIT", "Cette clé a déjà servi à enregistrer un autre contenu.")
            return self._detail_version(existing_event.id_agregat)
        draft = self.s.scalar(select(VersionProformaFournisseurModel).where(
            VersionProformaFournisseurModel.demande_id == request.id_demande,
            VersionProformaFournisseurModel.organisation_id == self.org,
            VersionProformaFournisseurModel.statut == "BROUILLON").with_for_update())
        if draft:
            expected = data.get("revision_attendue")
            if expected is None or int(expected) != draft.revision:
                raise ApprovisionnementError("REVISION_OBSOLETE", "Le brouillon a changé. Rechargez-le avant de modifier vos informations.")
            before = {"revision": draft.revision, "reference_document": draft.reference_document}
            draft.numero_version = draft.numero_version
            draft.reference_document = data.get("reference_document")
            draft.date_document = data.get("date_document")
            draft.valide_jusquau = data.get("valide_jusquau")
            draft.devise = currency; draft.base_prix = basis
            draft.justification_base_non_precisee = data.get("justification_base_non_precisee")
            draft.revision += 1
            self.s.query(LigneProformaFournisseurModel).filter_by(version_id=draft.id_version, organisation_id=self.org).delete(synchronize_session=False)
            version = draft
        else:
            highest = self.s.scalar(select(func.coalesce(func.max(VersionProformaFournisseurModel.numero_version), 0)).where(
                VersionProformaFournisseurModel.demande_id == request.id_demande,
                VersionProformaFournisseurModel.organisation_id == self.org))
            version = VersionProformaFournisseurModel(
                organisation_id=self.org, demande_id=request.id_demande, consultation_id=request.consultation_id,
                site_id=self.site, fournisseur_id=request.fournisseur_id, numero_version=highest + 1,
                mode_approvisionnement=request.mode_approvisionnement, statut="BROUILLON", revision=1, reference_document=data.get("reference_document"),
                date_document=data.get("date_document"), valide_jusquau=data.get("valide_jusquau"),
                devise=currency, base_prix=basis,
                justification_base_non_precisee=data.get("justification_base_non_precisee"), saisie_par=self.actor)
            self.s.add(version); self.s.flush()
            before = None
        for item in lines_data:
            source_id = _as_uuid(item.get("ligne_consultation_id"), "Ligne demandée")
            source = self.s.scalar(select(LigneConsultationPrixModel).where(
                LigneConsultationPrixModel.id_ligne == source_id,
                LigneConsultationPrixModel.consultation_id == request.consultation_id,
                LigneConsultationPrixModel.organisation_id == self.org,
                LigneConsultationPrixModel.site_id == self.site))
            if source is None:
                raise ApprovisionnementError("LIGNE_HORS_DEMANDE", "Une ligne de proforma ne correspond pas à la consultation.")
            supplied = {k: item.get(k) for k in ("cip_fournisseur", "reference_fournisseur", "designation_fournisseur", "conditionnement_fournisseur")}
            provenance = "DOCUMENT_SAISI"
            offer = self.s.scalar(select(ProduitFournisseurModel).where(
                ProduitFournisseurModel.organisation_id == self.org,
                ProduitFournisseurModel.fournisseur_id == request.fournisseur_id,
                ProduitFournisseurModel.conditionnement_id == source.conditionnement_id,
                ProduitFournisseurModel.actif.is_(True), ProduitFournisseurModel.date_debut <= date.today(),
                or_(ProduitFournisseurModel.date_fin.is_(None), ProduitFournisseurModel.date_fin >= date.today())).limit(1))
            if offer:
                candidate = {"cip_fournisseur": offer.cip_fournisseur, "reference_fournisseur": offer.reference_fournisseur,
                             "designation_fournisseur": offer.designation_fournisseur, "conditionnement_fournisseur": offer.conditionnement_fournisseur}
                if not any(supplied.values()):
                    supplied = candidate; provenance = "P6_ASSOCIATION"
                else:
                    provenance = "DOCUMENT_SAISI"
            price = item.get("prix_unitaire")
            price_value = Decimal(str(price)) if price is not None else None
            paid = int(item.get("quantite_payante_proposee", 0)); free = int(item.get("quantite_gratuite_proposee", 0))
            if paid < 0 or free < 0 or (paid == 0 and free > 0) or (paid > 0 and price_value is None) or (price_value is not None and price_value < 0):
                raise ApprovisionnementError("LIGNE_PROFORMA_INVALIDE", "Vérifiez les quantités et le prix de la ligne fournisseur.")
            self.s.add(LigneProformaFournisseurModel(
                organisation_id=self.org, version_id=version.id_version, demande_id=request.id_demande,
                consultation_id=request.consultation_id, site_id=self.site, fournisseur_id=request.fournisseur_id,
                ligne_consultation_id=source.id_ligne, produit_id=source.produit_id, conditionnement_id=source.conditionnement_id,
                **supplied, quantite_demandee_payante_snapshot=source.quantite_demandee_payante,
                quantite_payante_proposee=paid, quantite_gratuite_proposee=free, prix_unitaire=price_value,
                provenance_observation=provenance, observations=item.get("observations"), justification=item.get("justification")))
        request.statut = "REPONSES_EN_COURS"; request.revision += 1
        self._event("PROFORMA_FOURNISSEUR", version.id_version, "BROUILLON_ENREGISTRE", "proforma.enregistrer", key, payload,
                    before=before, revision_before=version.revision - 1 if draft else None, revision_after=version.revision)
        self._commit("Le brouillon de proforma est en conflit ou ses lignes ne sont pas cohérentes.")
        return self._detail_version(version.id_version)

    def deposer_proforma(self, version_id, revision_attendue, key):
        self._scope(); version = self._version(version_id, lock=True)
        payload = {"version_id": str(version.id_version), "revision_attendue": int(revision_attendue)}
        if version.statut == "DEPOSEE":
            return self._detail_version(version.id_version)
        if version.statut != "BROUILLON":
            raise ApprovisionnementError("VERSION_NON_MODIFIABLE", "Cette version ne peut plus être déposée.")
        if version.revision != int(revision_attendue):
            raise ApprovisionnementError("REVISION_OBSOLETE", "Le brouillon a changé. Rechargez-le avant son dépôt.")
        if version.saisie_par == self.actor:
            raise ApprovisionnementError("SEPARATION_ACTEURS", "Le dépôt doit être effectué par un autre utilisateur que le saisisseur.")
        lines = list(self.s.scalars(select(LigneProformaFournisseurModel).where(LigneProformaFournisseurModel.version_id == version.id_version, LigneProformaFournisseurModel.organisation_id == self.org)))
        if not lines:
            raise ApprovisionnementError("PROFORMA_SANS_LIGNE", "Ajoutez au moins une ligne avant dépôt.")
        version.statut = "DEPOSEE"; version.depose_par = self.actor; version.depose_le = _now()
        self._event("PROFORMA_FOURNISSEUR", version.id_version, "DEPOT", "proforma.deposer", key, payload, revision_before=version.revision, revision_after=version.revision)
        self._commit("La version n'a pas pu être déposée.")
        return self._detail_version(version.id_version)

    def ajouter_piece(self, version_id, content: bytes, media_type: str, key="piece"):
        self._scope(); version = self._version(version_id, lock=True)
        if version.statut != "BROUILLON":
            raise ApprovisionnementError("VERSION_NON_MODIFIABLE", "Un justificatif ne peut être ajouté qu'au brouillon.")
        allowed = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
        if media_type not in allowed or not content or len(content) > 20 * 1024 * 1024:
            raise ApprovisionnementError("JUSTIFICATIF_INVALIDE", "Format non accepté ou fichier supérieur à 20 Mo.")
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value:
            raise ApprovisionnementError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        root = Path(root_value).resolve(); root.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(content).hexdigest(); piece_id = uuid4()
        storage_key = f"l10/{self.org}/{version.id_version}/{piece_id}{allowed[media_type]}"
        destination = (root / storage_key).resolve()
        if root not in destination.parents:
            raise ApprovisionnementError("CHEMIN_STOCKAGE_INVALIDE", "Le chemin privé du justificatif est invalide.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as stream:
            stream.write(content)
        self.s.add(PieceJustificativeProformaModel(
            id_piece=piece_id, organisation_id=self.org, version_id=version.id_version,
            demande_id=version.demande_id, consultation_id=version.consultation_id, site_id=self.site,
            fournisseur_id=version.fournisseur_id, sha256=digest, media_type=media_type,
            taille_octets=len(content), cle_stockage_prive=storage_key, deposee_par=self.actor))
        self._event("PROFORMA_FOURNISSEUR", version.id_version, "JUSTIFICATIF_AJOUTE", "proforma.piece.ajouter", key,
                    {"version_id": str(version.id_version), "sha256": digest, "taille": len(content), "media_type": media_type})
        try:
            self.s.commit()
        except IntegrityError as exc:
            self.s.rollback()
            destination.unlink(missing_ok=True)
            raise ApprovisionnementError("JUSTIFICATIF_DUPLIQUE", "Ce justificatif existe déjà pour cette version.") from exc
        return {"id": str(piece_id), "sha256": digest, "taille_octets": len(content), "media_type": media_type}

    def telecharger_piece(self, piece_id):
        self._scope()
        piece = self.s.scalar(select(PieceJustificativeProformaModel).where(
            PieceJustificativeProformaModel.id_piece == _as_uuid(piece_id),
            PieceJustificativeProformaModel.organisation_id == self.org,
            PieceJustificativeProformaModel.site_id == self.site))
        if piece is None: raise ApprovisionnementError("PIECE_INTROUVABLE", "Justificatif introuvable dans ce site.")
        root_value = os.getenv("NEOSYS_PRIVATE_DOCUMENT_ROOT")
        if not root_value: raise ApprovisionnementError("STOCKAGE_PRIVE_NON_CONFIGURE", "Le stockage privé des justificatifs n'est pas configuré.")
        root = Path(root_value).resolve(); path = (root / piece.cle_stockage_prive).resolve()
        if root not in path.parents or not path.is_file(): raise ApprovisionnementError("PIECE_INDISPONIBLE", "Le justificatif privé est indisponible.")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != piece.sha256:
            raise ApprovisionnementError("PIECE_INTEGRETE_INVALIDE", "L'intégrité du justificatif ne peut être vérifiée.")
        return content, piece.media_type

    def decider_proforma(self, version_id, data, key):
        self._scope(); version = self._version(version_id, lock=True)
        if data.get("resultat") not in {"ACCEPTEE", "ACCEPTEE_PARTIELLEMENT", "REFUSEE"}:
            raise ApprovisionnementError("DECISION_INVALIDE", "Résultat de décision inconnu.")
        payload = {"version_id": str(version.id_version), "revision_attendue": int(data["revision_attendue"]),
                   "resultat": data["resultat"], "lignes": data.get("lignes", []),
                   "justification_base_non_precisee": data.get("justification_base_non_precisee")}
        fingerprint = _fingerprint(payload)
        old = self.s.scalar(select(DecisionProformaModel).where(DecisionProformaModel.organisation_id == self.org, DecisionProformaModel.cle_idempotence == str(key)))
        if old:
            if old.empreinte_requete != fingerprint: raise ApprovisionnementError("CLE_IDEMPOTENCE_CONFLIT", "Cette clé a déjà servi à une autre décision.")
            return self._detail_decision(old.id_decision)
        if version.statut != "DEPOSEE" or version.revision != int(data["revision_attendue"]):
            raise ApprovisionnementError("REVISION_OU_STATUT_INVALIDE", "La version déposée a changé ou n'est plus décidable.")
        if self.actor in {version.saisie_par, version.depose_par}:
            raise ApprovisionnementError("SEPARATION_ACTEURS", "Le décideur doit être distinct du saisisseur et du déposant.")
        if version.base_prix == "NON_PRECISEE" and not (data.get("justification_base_non_precisee") or version.justification_base_non_precisee):
            raise ApprovisionnementError("JUSTIFICATION_REQUISE", "Justifiez la base de prix non précisée avant décision.")
        lines = list(self.s.scalars(select(LigneProformaFournisseurModel).where(LigneProformaFournisseurModel.version_id == version.id_version, LigneProformaFournisseurModel.organisation_id == self.org)))
        by_id = {str(line.id_ligne_proforma): line for line in lines}
        decisions = data.get("lignes", [])
        if data["resultat"] == "REFUSEE":
            if decisions: raise ApprovisionnementError("DECISION_INVALIDE", "Une décision refusée ne porte pas de quantités acceptées.")
            if not (data.get("justification") or "").strip(): raise ApprovisionnementError("JUSTIFICATION_REQUISE", "Justifiez le refus de la proforma.")
        else:
            if not decisions: raise ApprovisionnementError("DECISION_SANS_LIGNE", "Sélectionnez au moins une quantité à accepter.")
            line_ids = set()
            for item in decisions:
                quote = by_id.get(str(item.get("ligne_proforma_id")))
                if quote is None or quote.id_ligne_proforma in line_ids: raise ApprovisionnementError("LIGNE_DECISION_INVALIDE", "Une ligne est absente ou répétée.")
                line_ids.add(quote.id_ligne_proforma)
                paid = int(item.get("quantite_payante_acceptee", 0)); free = int(item.get("quantite_gratuite_acceptee", 0))
                if paid < 0 or free < 0 or paid > quote.quantite_payante_proposee or free > quote.quantite_gratuite_proposee:
                    raise ApprovisionnementError("QUANTITE_ACCEPTATION_INVALIDE", "Les quantités acceptées dépassent la proposition fournisseur.")
                if free and not paid and not (item.get("justification") or "").strip():
                    raise ApprovisionnementError("JUSTIFICATION_GRATUITE_REQUISE", "Justifiez l'acceptation gratuite sans achat payant.")
                if (paid or free) and quote.prix_unitaire is None and paid:
                    raise ApprovisionnementError("PRIX_ABSENT", "Une quantité payante acceptée doit avoir un prix.")
                source = self.s.scalar(select(LigneConsultationPrixModel).where(
                    LigneConsultationPrixModel.id_ligne == quote.ligne_consultation_id,
                    LigneConsultationPrixModel.organisation_id == self.org).with_for_update())
                if source is None: raise ApprovisionnementError("LIGNE_CONSULTATION_INTROUVABLE", "La ligne de besoin n'existe plus.")
                remaining = self._quota_remaining(source.id_ligne)[2]
                if paid > remaining:
                    raise ApprovisionnementError("QUOTA_PARTAGE_DEPASSE", "La quantité acceptée dépasse le besoin encore disponible entre fournisseurs.")
            full_acceptance = len(line_ids) == len(lines) and all(
                int(next((x.get("quantite_payante_acceptee", 0) for x in decisions if str(x.get("ligne_proforma_id")) == str(q.id_ligne_proforma)), 0)) == q.quantite_payante_proposee
                and int(next((x.get("quantite_gratuite_acceptee", 0) for x in decisions if str(x.get("ligne_proforma_id")) == str(q.id_ligne_proforma)), 0)) == q.quantite_gratuite_proposee
                for q in lines)
            expected_result = "ACCEPTEE" if full_acceptance else "ACCEPTEE_PARTIELLEMENT"
            if data["resultat"] != expected_result:
                raise ApprovisionnementError("DECISION_RESULTAT_INCOHERENT", "Le résultat choisi ne correspond pas aux quantités acceptées.")
        decision = DecisionProformaModel(
            organisation_id=self.org, version_id=version.id_version, demande_id=version.demande_id,
            consultation_id=version.consultation_id, site_id=self.site, fournisseur_id=version.fournisseur_id,
            resultat=data["resultat"], mode_approvisionnement=version.mode_approvisionnement, revision_version_attendue=version.revision,
            cle_idempotence=str(key), empreinte_requete=fingerprint, acteur_id=self.actor,
            justification_base_non_precisee=data.get("justification_base_non_precisee"))
        self.s.add(decision); self.s.flush()
        for item in decisions:
            quote = by_id[str(item["ligne_proforma_id"])]
            paid = int(item.get("quantite_payante_acceptee", 0)); free = int(item.get("quantite_gratuite_acceptee", 0))
            line_result = "REFUSEE" if paid == 0 and free == 0 else "ACCEPTEE" if paid == quote.quantite_payante_proposee and free == quote.quantite_gratuite_proposee else "PARTIELLEMENT_ACCEPTEE"
            accepted_line = LigneDecisionProformaModel(
                organisation_id=self.org, decision_id=decision.id_decision, version_id=version.id_version,
                ligne_proforma_id=quote.id_ligne_proforma, ligne_consultation_id=quote.ligne_consultation_id,
                produit_id=quote.produit_id, conditionnement_id=quote.conditionnement_id,
                resultat_ligne=line_result, quantite_payante_acceptee=paid, quantite_gratuite_acceptee=free,
                justification=item.get("justification"))
            self.s.add(accepted_line); self.s.flush()
            if paid or free:
                self.s.add(AllocationBesoinModel(
                    organisation_id=self.org, decision_id=decision.id_decision,
                    decision_line_id=accepted_line.id_ligne_decision, ligne_consultation_id=quote.ligne_consultation_id,
                    quantite_payante_allouee=paid, quantite_gratuite_allouee=free, statut="RESERVEE"))
        self._event("DECISION_PROFORMA", decision.id_decision, data["resultat"], "proforma.decision", key, payload,
                    revision_before=version.revision, revision_after=version.revision)
        self._commit("La décision dépasse le quota partagé ou viole une contrainte de cohérence.")
        return self._detail_decision(decision.id_decision)

    def _detail_decision(self, decision_id):
        d = self.s.scalar(select(DecisionProformaModel).where(DecisionProformaModel.id_decision == _as_uuid(decision_id), DecisionProformaModel.organisation_id == self.org, DecisionProformaModel.site_id == self.site))
        if d is None: raise ApprovisionnementError("DECISION_INTROUVABLE", "Décision introuvable dans ce site.")
        rows = list(self.s.scalars(select(LigneDecisionProformaModel).where(LigneDecisionProformaModel.decision_id == d.id_decision, LigneDecisionProformaModel.organisation_id == self.org)))
        order_id = self.s.scalar(select(CommandeFournisseurModel.id_commande).where(
            CommandeFournisseurModel.source_decision_id == d.id_decision,
            CommandeFournisseurModel.organisation_id == self.org))
        actor = self.s.execute(
            select(UtilisateurModel.nom, UtilisateurModel.identifiant, RoleModel.nom)
            .select_from(UtilisateurModel)
            .outerjoin(AffectationSiteModel, and_(
                AffectationSiteModel.utilisateur_id == UtilisateurModel.id_utilisateur,
                AffectationSiteModel.organisation_id == self.org,
                AffectationSiteModel.site_id == self.site,
                AffectationSiteModel.actif.is_(True),
                AffectationSiteModel.date_debut <= date.today(),
                (AffectationSiteModel.date_fin.is_(None) | (AffectationSiteModel.date_fin >= date.today())),
            ))
            .outerjoin(AffectationRoleModel, and_(
                AffectationRoleModel.affectation_site_id == AffectationSiteModel.id_affectation_site,
                AffectationRoleModel.organisation_id == self.org,
            ))
            .outerjoin(RoleModel, and_(RoleModel.id_role == AffectationRoleModel.role_id,
                                       RoleModel.actif.is_(True)))
            .where(UtilisateurModel.id_utilisateur == d.acteur_id,
                   UtilisateurModel.organisation_id == self.org)
            .order_by(RoleModel.nom)
        ).first()
        return {"id": str(d.id_decision), "version_id": str(d.version_id), "mode_approvisionnement": d.mode_approvisionnement, "resultat": d.resultat,
                "acteur_id": str(d.acteur_id), "acteur_nom": actor[0] if actor else None,
                "acteur_identifiant": actor[1] if actor else None,
                "acteur_role": actor[2] if actor else None,
                "decidee_le": d.decidee_le.isoformat(), "commande_id": str(order_id) if order_id else None,
                "lignes": [{"id": str(x.id_ligne_decision), "ligne_proforma_id": str(x.ligne_proforma_id), "ligne_consultation_id": str(x.ligne_consultation_id), "resultat": x.resultat_ligne, "quantite_payante_acceptee": x.quantite_payante_acceptee, "quantite_gratuite_acceptee": x.quantite_gratuite_acceptee} for x in rows]}

    def convertir_en_commande(self, decision_id, key, *, derogation_autorisee=False):
        self._scope(); decision = self.s.scalar(select(DecisionProformaModel).where(
            DecisionProformaModel.id_decision == _as_uuid(decision_id), DecisionProformaModel.organisation_id == self.org,
            DecisionProformaModel.site_id == self.site).with_for_update())
        if decision is None: raise ApprovisionnementError("DECISION_INTROUVABLE", "Décision introuvable dans ce site.")
        old = self.s.scalar(select(CommandeFournisseurModel).where(CommandeFournisseurModel.source_decision_id == decision.id_decision, CommandeFournisseurModel.organisation_id == self.org))
        if old: return {"commande_id": str(old.id_commande), "reference": old.reference, "statut": old.statut, "revision": old.revision}
        if decision.resultat not in {"ACCEPTEE", "ACCEPTEE_PARTIELLEMENT"}:
            raise ApprovisionnementError("DECISION_NON_ACCEPTABLE", "Seule une décision acceptée peut devenir une commande P6.")
        key = str(key or "")
        if not key: raise ApprovisionnementError("CLE_IDEMPOTENCE_INVALIDE", "Une clé d'idempotence est obligatoire.")
        supplier = self._supplier(decision.fournisseur_id)
        version = self._version(decision.version_id)
        accepted = list(self.s.scalars(select(LigneDecisionProformaModel).where(LigneDecisionProformaModel.decision_id == decision.id_decision, LigneDecisionProformaModel.organisation_id == self.org)))
        if not accepted: raise ApprovisionnementError("DECISION_SANS_LIGNE", "La décision ne contient aucune ligne acceptée.")
        reference = f"L10-{decision.id_decision.hex[:20].upper()}"
        origin_link = next((event for event in self.s.scalars(select(EvenementApprovisionnementModel).where(
            EvenementApprovisionnementModel.organisation_id == self.org,
            EvenementApprovisionnementModel.operation == "commande.demande_prix.lier"))
            if str((event.apres or {}).get("consultation_id")) == str(decision.consultation_id)), None)
        origin_order = self.s.scalar(select(CommandeFournisseurModel).where(
            CommandeFournisseurModel.id_commande == _as_uuid((origin_link.apres or {}).get("commande_id")),
            CommandeFournisseurModel.organisation_id == self.org,
            CommandeFournisseurModel.site_id == self.site)) if origin_link else None
        reuse_origin = bool(origin_order and origin_order.source_decision_id is None
                            and (origin_order.instantane_commercial or {}).get("workflow_l10", {}).get("role") == "DEMANDE_PRIX")
        if origin_order and origin_order.mode_approvisionnement != decision.mode_approvisionnement:
            raise ApprovisionnementError("MODE_APPROVISIONNEMENT_INCOHERENT", "Le mode de la décision ne correspond pas à la commande P6 d’origine.")
        initial_order_state = None
        if reuse_origin:
            reference = origin_order.reference
            original_lines = list(self.s.scalars(select(LigneCommandeFournisseurModel).where(
                LigneCommandeFournisseurModel.commande_id == origin_order.id_commande,
                LigneCommandeFournisseurModel.organisation_id == self.org).with_for_update()))
            initial_order_state = {
                "statut": origin_order.statut, "revision": origin_order.revision,
                "fournisseur_id": str(origin_order.fournisseur_id), "reference": origin_order.reference,
                "instantane_commercial": origin_order.instantane_commercial,
                "lignes": [{"id_ligne": str(line.id_ligne), "produit_id": str(line.produit_id),
                            "conditionnement_id": str(line.conditionnement_id), "quantite_demandee": line.quantite,
                            "prix_unitaire_initial": str(line.prix_unitaire) if line.prix_unitaire is not None else None}
                           for line in original_lines],
            }
            for line in original_lines:
                self.s.delete(line)
            self.s.flush()
            order = origin_order
            order.fournisseur_id = supplier.id_fournisseur
            order.source_decision_id = decision.id_decision
            order.devise = version.devise
            order.total = None
            order.instantane_commercial = {
                "workflow_l10": {"role": "COMMANDE_FERME", "mode_approvisionnement": decision.mode_approvisionnement, "consultation_id": str(decision.consultation_id),
                                 "reference_consultation": (origin_link.apres or {}).get("reference_consultation"),
                                 "reference_initiale": origin_order.reference, "decision_id": str(decision.id_decision)},
                "workflow_l10_origin": {"commande_demande_prix_id": str(origin_order.id_commande),
                                         "reference_demande_prix": origin_order.reference,
                                         "consultation_id": str(decision.consultation_id),
                                         "decision_id": str(decision.id_decision)},
            }
            order.revision += 1; order.modifie_le = _now()
        else:
            order = CommandeFournisseurModel(
                organisation_id=self.org, site_id=self.site, fournisseur_id=supplier.id_fournisseur,
                reference=reference, statut="EN_PREPARATION", cree_par=self.actor, source_decision_id=decision.id_decision,
                mode_approvisionnement=decision.mode_approvisionnement, revision=1, devise=version.devise)
            if origin_order:
                order.instantane_commercial = {"workflow_l10": {"role": "COMMANDE_FERME", "mode_approvisionnement": decision.mode_approvisionnement, "consultation_id": str(decision.consultation_id),
                                                                  "reference_consultation": (origin_link.apres or {}).get("reference_consultation"),
                                                                  "reference_initiale": origin_order.reference, "decision_id": str(decision.id_decision)},
                                               "workflow_l10_origin": {"commande_demande_prix_id": str(origin_order.id_commande),
                                                                       "reference_demande_prix": origin_order.reference,
                                                                       "consultation_id": str(decision.consultation_id),
                                                                       "decision_id": str(decision.id_decision)}}
            self.s.add(order); self.s.flush()
        order_total = Decimal("0.00")
        order_lines = []
        for accepted_line in accepted:
            if accepted_line.quantite_payante_acceptee <= 0:
                if accepted_line.quantite_gratuite_acceptee:
                    raise ApprovisionnementError(
                        "QUANTITE_GRATUITE_NON_REPRESENTABLE_P6",
                        "P6 ne peut pas représenter une ligne sans quantité payante; rattachez la quantité gratuite à une ligne payante du même conditionnement avant acceptation.",
                    )
                continue
            quote = self.s.scalar(select(LigneProformaFournisseurModel).where(
                LigneProformaFournisseurModel.id_ligne_proforma == accepted_line.ligne_proforma_id,
                LigneProformaFournisseurModel.organisation_id == self.org))
            if quote is None or quote.prix_unitaire is None: raise ApprovisionnementError("PRIX_ABSENT", "Une ligne payante acceptée ne comporte pas de prix.")
            price = Decimal(quote.prix_unitaire)
            p6price = price.quantize(Decimal("0.01"))
            if p6price != price:
                raise ApprovisionnementError("PRECISION_PRIX_P6", "Le prix comporte plus de deux décimales et ne peut être converti sans perte dans P6.")
            if not quote.reference_fournisseur or not quote.designation_fournisseur:
                raise ApprovisionnementError("IDENTITE_FOURNISSEUR_INCOMPLETE", "Référence et désignation fournisseur sont requises pour la commande.")
            tariff = self.s.scalar(select(TarifFournisseurModel).join(
                ProduitFournisseurModel, ProduitFournisseurModel.id_offre == TarifFournisseurModel.offre_id).where(
                TarifFournisseurModel.organisation_id == self.org,
                ProduitFournisseurModel.fournisseur_id == supplier.id_fournisseur,
                ProduitFournisseurModel.conditionnement_id == quote.conditionnement_id,
                ProduitFournisseurModel.actif.is_(True),
                TarifFournisseurModel.date_debut <= date.today(),
                or_(TarifFournisseurModel.date_fin.is_(None), TarifFournisseurModel.date_fin >= date.today())).order_by(TarifFournisseurModel.version.desc()).limit(1))
            is_override = tariff is None or Decimal(tariff.montant) != price or tariff.devise != version.devise
            if is_override and not derogation_autorisee:
                raise ApprovisionnementError("PERMISSION_DEROGATION_REQUISE", "Le prix accepté diffère du tarif P6 actif; la permission de dérogation P6 est requise.")
            amount = (p6price * accepted_line.quantite_payante_acceptee).quantize(Decimal("0.01"))
            order_total += amount
            snapshot = {"provenance": "L10_PROFORMA_ACCEPTÉE", "decision_id": str(decision.id_decision),
                "decision_line_id": str(accepted_line.id_ligne_decision), "version_proforma_id": str(version.id_version),
                "source_ligne_proforma_id": str(quote.id_ligne_proforma), "reference_document": version.reference_document,
                "base_prix": version.base_prix, "devise": version.devise, "prix_source": str(price),
                "prix_p6": str(p6price), "quantite_payante": accepted_line.quantite_payante_acceptee,
                "quantite_gratuite": accepted_line.quantite_gratuite_acceptee,
                "reference_fournisseur": quote.reference_fournisseur, "cip_fournisseur": quote.cip_fournisseur,
                "designation_fournisseur": quote.designation_fournisseur, "conditionnement_fournisseur": quote.conditionnement_fournisseur}
            line = LigneCommandeFournisseurModel(
                organisation_id=self.org, commande_id=order.id_commande, produit_id=quote.produit_id,
                conditionnement_id=quote.conditionnement_id, quantite=accepted_line.quantite_payante_acceptee,
                prix_unitaire=p6price, devise=version.devise, montant_ligne=amount,
                tarif_id=tariff.id_tarif if tariff and not is_override else None,
                tarif_version=tariff.version if tariff and not is_override else None,
                prix_derogatoire=is_override,
                motif_derogation=f"Proforma acceptée {version.reference_document or version.id_version}" if is_override else None,
                reference_fournisseur_snapshot=quote.reference_fournisseur,
                quantite_ug_attendue=accepted_line.quantite_gratuite_acceptee,
                source_decision_id=decision.id_decision, source_decision_line_id=accepted_line.id_ligne_decision,
                base_prix_snapshot=version.base_prix, quantite_gratuite_acceptee_snapshot=accepted_line.quantite_gratuite_acceptee,
                instantane_commercial=snapshot)
            self.s.add(line); order_lines.append(line)
        if not order_lines: raise ApprovisionnementError("COMMANDE_SANS_LIGNE_PAYANTE", "P6 n'accepte pas une commande sans quantité payante.")
        order.devise = version.devise; order.total = order_total
        for alloc in self.s.scalars(select(AllocationBesoinModel).where(AllocationBesoinModel.decision_id == decision.id_decision, AllocationBesoinModel.organisation_id == self.org).with_for_update()):
            alloc.statut = "COMMANDEE"; alloc.revision += 1; alloc.modifie_le = _now()
        self.s.add(EvenementCommandeFournisseurModel(
            organisation_id=self.org, commande_id=order.id_commande, type_objet="COMMANDE",
            id_objet=order.id_commande, action="MISE_A_JOUR_APRES_PROFORMA" if reuse_origin else "CREATION_DEPUIS_L10", acteur_id=self.actor,
            avant=initial_order_state, apres={"source_decision_id": str(decision.id_decision), "reference": reference, "total": str(order_total), "devise": version.devise,
                                              "lignes_acceptees": [{"produit_id": str(line.produit_id), "conditionnement_id": str(line.conditionnement_id),
                                                                    "quantite_payante": line.quantite, "quantite_gratuite": line.quantite_ug_attendue,
                                                                    "prix_unitaire": str(line.prix_unitaire)} for line in order_lines]}, cle_idempotence=key))
        if origin_order and not reuse_origin:
            self.s.add(EvenementCommandeFournisseurModel(
                organisation_id=self.org, commande_id=origin_order.id_commande, type_objet="COMMANDE",
                id_objet=order.id_commande, action="COMMANDE_FERME_CREEE", acteur_id=self.actor,
                avant=None, apres={"commande_ferme_id": str(order.id_commande), "reference": reference,
                                  "decision_id": str(decision.id_decision), "mode_approvisionnement": decision.mode_approvisionnement, "quantites_provenant_de": str(origin_order.id_commande)},
                cle_idempotence=key))
        payload = {"decision_id": str(decision.id_decision), "commande_id": str(order.id_commande), "reference": reference, "mode_approvisionnement": decision.mode_approvisionnement}
        self._event("DECISION_PROFORMA", decision.id_decision, "CONVERSION_P6", "decision.convertir_p6", key, payload)
        try:
            self.s.commit()
        except IntegrityError as exc:
            self.s.rollback()
            existing = self.s.scalar(select(CommandeFournisseurModel).where(CommandeFournisseurModel.source_decision_id == decision.id_decision, CommandeFournisseurModel.organisation_id == self.org))
            if existing: return {"commande_id": str(existing.id_commande), "reference": existing.reference, "statut": existing.statut, "revision": existing.revision}
            raise ApprovisionnementError("COMMANDE_CONVERSION_CONFLIT", "La décision n'a pas pu être convertie; aucun doublon n'a été créé.") from exc
        return {"commande_id": str(order.id_commande), "reference": order.reference, "statut": order.statut, "revision": order.revision}
