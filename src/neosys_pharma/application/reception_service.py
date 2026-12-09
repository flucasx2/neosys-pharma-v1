"""Application service for supplier receptions (P7), committed only by P3."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder
from sqlalchemy import and_, func, select

from neosys_pharma.application.catalogue_qualification import CatalogueQualificationService
from neosys_pharma.application.reception_transaction import execute_reception_operation
from neosys_pharma.domain.catalogue import OperationAdmissibilite
from neosys_pharma.domain.reception import quantite_reliquat, ventiler_quantites_lots
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel, ReferenceProduitModel
from neosys_pharma.application.l10_p7_allocation import L10AllocationError, enregistrer_reception_l10
from neosys_pharma.application.acquisition_cost_service import AcquisitionCostError, AcquisitionCostService
from neosys_pharma.infrastructure.commandes_fournisseur_models import (
    CommandeFournisseurModel, LigneCommandeFournisseurModel,
)
from neosys_pharma.infrastructure.reception_models import (
    BonReceptionModel, DetailLotReceptionModel, EvenementReceptionModel,
    LigneBonReceptionModel,
)
from neosys_pharma.infrastructure.reception_draft_models import LotBrouillonReceptionModel
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel, ProduitFournisseurModel
from neosys_pharma.infrastructure.stock_models import LotModel
from neosys_pharma.infrastructure.securite_models import (
    AffectationRoleModel, AffectationSiteModel, RoleModel, UtilisateurModel,
)


class ReceptionError(ValueError):
    """Stable business error code for the later API layer."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ContexteReception:
    organisation_id: UUID
    site_id: UUID
    acteur_id: UUID
    correlation_id: str | None = None


def _uuid(value) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


def _int(value, field: str) -> int:
    if type(value) is not int or value < 0:
        raise ReceptionError("QUANTITE_INVALIDE", f"{field} doit être un entier positif ou nul.")
    return value


def _hash(value) -> str:
    encoded = json.dumps(jsonable_encoder(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class ReceptionService:
    """Prepare, confirms and reads receptions in the StockService session.

    ``authorize(permission, site_id, location_id)`` must consult the caller's
    server-side permission/scope context. It is run before every P3 idempotency
    lookup, including replay. This class never commits or creates a Session.
    """

    def __init__(self, session, stock_service, context: ContexteReception,
                 authorize: Callable[[str, UUID, UUID | None], None], *,
                 qualification=None, today: date | None = None):
        self.s = session
        self.stock = stock_service
        self.ctx = context
        self.authorize = authorize
        self.qualification = qualification or CatalogueQualificationService(session)
        self.today = today or stock_service.jour

    def _allowed(self, permission: str, site: UUID | None = None, location: UUID | None = None):
        if site is not None and site != self.ctx.site_id:
            raise ReceptionError("PERMISSION_REFUSEE", "Ressource hors du site autorisé.")
        self.authorize(permission, site or self.ctx.site_id, location)

    def _command(self, command_id: UUID, *, lock=False):
        q = select(CommandeFournisseurModel).where(
            CommandeFournisseurModel.id_commande == command_id,
            CommandeFournisseurModel.organisation_id == self.ctx.organisation_id,
            CommandeFournisseurModel.site_id == self.ctx.site_id,
        )
        if lock:
            q = q.order_by(CommandeFournisseurModel.id_commande).with_for_update()
        command = self.s.scalar(q.execution_options(populate_existing=True))
        if command is None:
            raise ReceptionError("RECEPTION_INTROUVABLE", "Commande introuvable dans le périmètre autorisé.")
        if command.statut != "TRANSMISE":
            raise ReceptionError("COMMANDE_NON_TRANSMISE", "La commande doit être transmise.")
        return command

    def _event(self, bon, action, before, after, *, justification=None, refs=None, fingerprint=None):
        self.s.add(EvenementReceptionModel(
            organisation_id=self.ctx.organisation_id, bon_id=bon.id_bon,
            action=action, avant=before, apres=after, acteur_id=self.ctx.acteur_id,
            justification=justification, correlation_id=self.ctx.correlation_id,
            empreinte=fingerprint or _hash({"action": action, "bon": str(bon.id_bon), "refs": refs or {}}),
            references_json=refs or {},
        ))

    def _supplier_observation(self, command, p6, supplied=None, previous_snapshot=None):
        offer = self.s.scalar(select(ProduitFournisseurModel).where(
            ProduitFournisseurModel.organisation_id == self.ctx.organisation_id,
            ProduitFournisseurModel.fournisseur_id == command.fournisseur_id,
            ProduitFournisseurModel.produit_id == p6.produit_id,
            ProduitFournisseurModel.conditionnement_id == p6.conditionnement_id,
            ProduitFournisseurModel.actif.is_(True),
            ProduitFournisseurModel.date_debut <= self.today,
            (ProduitFournisseurModel.date_fin.is_(None) | (ProduitFournisseurModel.date_fin >= self.today)),
        ).order_by(ProduitFournisseurModel.date_debut.desc()).limit(1))
        if supplied is None:
            supplied = {}
        if not isinstance(supplied, dict):
            raise ReceptionError("OBSERVATION_INVALIDE", "Les observations fournisseur doivent être un objet.")
        allowed = {"cip_fournisseur", "reference_fournisseur", "designation_fournisseur", "conditionnement_fournisseur", "reference_document_fournisseur"}
        limits = {"cip_fournisseur": 100, "reference_fournisseur": 200,
                  "designation_fournisseur": 300, "conditionnement_fournisseur": 200,
                  "reference_document_fournisseur": 200}
        if set(supplied) - allowed:
            raise ReceptionError("OBSERVATION_INVALIDE", "Champ fournisseur non autorisé.")
        p6_snapshot = p6.instantane_commercial or {}
        source_values, source_provenance = {}, {}
        for key in allowed:
            snapshot_value = p6_snapshot.get(key)
            if key == "reference_fournisseur":
                snapshot_value = snapshot_value or p6.reference_fournisseur_snapshot
            association_value = getattr(offer, key, None) if offer and key != "reference_document_fournisseur" else None
            # Preserve what was actually ordered; current P6 association is only
            # the fallback for fields absent from the commercial order snapshot.
            if snapshot_value:
                source_values[key], source_provenance[key] = snapshot_value, "P6_ORDER_SNAPSHOT"
            elif association_value:
                source_values[key], source_provenance[key] = association_value, "P6_ASSOCIATION"
            else:
                source_values[key], source_provenance[key] = None, "ABSENT"
        previous_snapshot = previous_snapshot or {}
        previous_provenance = previous_snapshot.get("provenance", {})
        values, provenance = {}, {}
        for key in allowed:
            if key not in supplied and key in previous_snapshot:
                values[key] = previous_snapshot.get(key)
                provenance[key] = previous_provenance.get(key, "ABSENT")
                continue
            value = supplied.get(key)
            if value is not None and (not isinstance(value, str) or len(value.strip()) > limits[key]):
                raise ReceptionError("OBSERVATION_INVALIDE", "Une donnée fournisseur est invalide.")
            normalized = value.strip() if isinstance(value, str) and value.strip() else None
            if key not in supplied:
                values[key], provenance[key] = source_values[key], source_provenance[key]
            elif key in previous_snapshot and normalized == previous_snapshot.get(key):
                values[key], provenance[key] = normalized, previous_provenance.get(key, "ABSENT")
            elif normalized is None:
                values[key] = None
                provenance[key] = "EFFACEMENT_EXPLICITE"
            elif normalized == source_values[key]:
                values[key], provenance[key] = normalized, source_provenance[key]
            else:
                values[key], provenance[key] = normalized, "DOCUMENT_SAISI"
        values.update({"association_id": str(offer.id_offre) if offer else None,
                       "provenance": provenance,
                       "entered_by": str(self.ctx.acteur_id),
                       "entered_at": datetime.now(timezone.utc).isoformat()})
        return values

    def preparer(self, *, commande_id: UUID, key: UUID, reference: str,
                 lignes: list[dict[str, Any]]) -> dict:
        command_id, key = _uuid(commande_id), _uuid(key)
        if not reference or len(reference) > 80 or not lignes:
            raise ReceptionError("DONNEES_RECEPTION_INVALIDES", "Référence et au moins une ligne sont requises.")
        payload = {"action": "PREPARER", "commande_id": str(command_id), "reference": reference, "lignes": lignes}

        def permitted():
            self._allowed("reception_fournisseur.preparer")
            self._command(command_id)

        def action():
            command = self._command(command_id, lock=True)
            p6_lines = list(self.s.scalars(select(LigneCommandeFournisseurModel).where(
                LigneCommandeFournisseurModel.commande_id == command.id_commande,
                LigneCommandeFournisseurModel.organisation_id == self.ctx.organisation_id,
            ).order_by(LigneCommandeFournisseurModel.id_ligne).with_for_update()))
            by_id = {row.id_ligne: row for row in p6_lines}
            requested_ids = [_uuid(row["ligne_commande_id"]) for row in lignes]
            if len(requested_ids) != len(set(requested_ids)) or not set(requested_ids) <= by_id.keys():
                raise ReceptionError("LIGNE_COMMANDE_INVALIDE", "Une ligne ne correspond pas à la commande transmise.")
            bon_id = uuid4()
            bon = BonReceptionModel(
                id_bon=bon_id, organisation_id=self.ctx.organisation_id, site_id=command.site_id,
                commande_id=command.id_commande, reference=reference,
                mode_approvisionnement=command.mode_approvisionnement,
                prepare_par=self.ctx.acteur_id,
                cle_idempotence=str(key), fingerprint=_hash(payload), correlation_id=self.ctx.correlation_id,
            )
            self.s.add(bon)
            self.s.flush()
            for source in lignes:
                p6 = by_id[_uuid(source["ligne_commande_id"])]
                delivered_paid = _int(source.get("livree_payante", 0), "Quantité livrée payante")
                delivered_free = _int(source.get("livree_gratuite", 0), "Quantité livrée gratuite")
                accepted_paid = _int(source.get("acceptee_payante", 0), "Quantité acceptée payante")
                accepted_free = _int(source.get("acceptee_gratuite", 0), "Quantité acceptée gratuite")
                refused_paid = _int(source.get("refusee_payante", 0), "Quantité refusée payante")
                refused_free = _int(source.get("refusee_gratuite", 0), "Quantité refusée gratuite")
                excess = _int(source.get("excedent", 0), "Quantité excédentaire")
                if accepted_paid + refused_paid > delivered_paid or accepted_free + refused_free > delivered_free:
                    raise ReceptionError("QUANTITE_INVALIDE", "Accepté et refusé ne peuvent dépasser le livré.")
                if excess > delivered_paid + delivered_free - accepted_paid - accepted_free - refused_paid - refused_free:
                    raise ReceptionError("QUANTITE_INVALIDE", "L'excédent tracé dépasse la quantité livrée non ventilée.")
                numerator = _int(source.get("facteur_numerateur", 1), "Numérateur")
                denominator = _int(source.get("facteur_denominateur", 1), "Dénominateur")
                if not numerator or not denominator:
                    raise ReceptionError("CONVERSION_INVALIDE", "Le facteur de conversion doit être positif.")
                if (numerator, denominator) != (1, 1):
                    raise ReceptionError("CONVERSION_INDISPONIBLE", "Aucun facteur P2 versionné autre que 1:1 n'est défini pour ce conditionnement.")
                accepted_stock = (accepted_paid + accepted_free) * numerator
                if accepted_stock % denominator:
                    raise ReceptionError("CONVERSION_INVALIDE", "La conversion en unités de stock doit être entière.")
                accepted_stock //= denominator
                pack_id = p6.conditionnement_id
                internal_product = self.s.scalar(select(ProduitModel).where(
                    ProduitModel.id_produit == p6.produit_id, ProduitModel.organisation_id == self.ctx.organisation_id))
                internal_cip = self.s.scalar(select(ReferenceProduitModel.valeur).where(
                    ReferenceProduitModel.organisation_id == self.ctx.organisation_id,
                    ReferenceProduitModel.conditionnement_id == pack_id,
                    ReferenceProduitModel.type_reference == "CIP7", ReferenceProduitModel.actif.is_(True)
                ).order_by(ReferenceProduitModel.valeur).limit(1))
                pack = self.s.scalar(select(ConditionnementModel).where(
                    ConditionnementModel.id_conditionnement == pack_id,
                    ConditionnementModel.organisation_id == self.ctx.organisation_id,
                ))
                if pack is None or pack.produit_id != p6.produit_id:
                    raise ReceptionError("LIGNE_COMMANDE_INVALIDE", "Le conditionnement snapshot est incohérent.")
                line = LigneBonReceptionModel(
                    organisation_id=self.ctx.organisation_id, bon_id=bon.id_bon,
                    ligne_commande_id=p6.id_ligne,
                    quantite_commandee_payante=p6.quantite,
                    quantite_commandee_gratuite=p6.quantite_ug_attendue or 0,
                    livree_payante=delivered_paid, livree_gratuite=delivered_free,
                    acceptee_payante=accepted_paid, acceptee_gratuite=accepted_free,
                    refusee_payante=refused_paid, refusee_gratuite=refused_free,
                    excedent=excess, unite_stock="UNITE_CONDITIONNEMENT",
                    facteur_numerateur=numerator, facteur_denominateur=denominator,
                    justification_ecart=source.get("justification_ecart"),
                    snapshot_fournisseur={"schema_version": 1, "internal": {"organisation_id": str(self.ctx.organisation_id), "product_id": str(p6.produit_id), "product_label": internal_product.nom if internal_product else None, "cip_internal": internal_cip, "conditionnement_id": str(p6.conditionnement_id), "conditionnement_label": pack.libelle if pack else None, "p6_order_id": str(command.id_commande), "p6_order_line_id": str(p6.id_ligne), "quantite_commandee": p6.quantite, "quantite_gratuite": p6.quantite_ug_attendue or 0}, "supplier_id": str(command.fournisseur_id), **self._supplier_observation(command, p6, source.get("observation_fournisseur"))},
                )
                self.s.add(line)
                self.s.flush()
                try:
                    allocations = ventiler_quantites_lots(
                        source.get("lots", []), acceptee_payante=accepted_paid,
                        acceptee_gratuite=accepted_free, facteur_numerateur=numerator,
                        facteur_denominateur=denominator,
                    )
                except ValueError as exc:
                    raise ReceptionError("VENTILATION_LOTS_INVALIDE", str(exc)) from exc
                if sum(lot["quantite_stock"] for lot in allocations) != accepted_stock:
                    raise ReceptionError("VENTILATION_LOTS_INVALIDE", "La somme des unités stock issues des lots doit égaler la quantité acceptée normalisée.")
                for lot in allocations:
                    location_id = _uuid(lot["emplacement_id"])
                    location = self.stock.emplacement(location_id, None)
                    if location.site_id != command.site_id:
                        raise ReceptionError("PERMISSION_REFUSEE", "Emplacement hors site de réception.")
                    self._allowed("reception_fournisseur.preparer", command.site_id, location_id)
                    expiry = lot.get("peremption")
                    if isinstance(expiry, str):
                        expiry = date.fromisoformat(expiry)
                    if expiry and expiry < self.today:
                        raise ReceptionError("LOT_NON_CONFORME", "Un lot déjà périmé ne peut être préparé.")
                    self.s.add(LotBrouillonReceptionModel(
                        organisation_id=self.ctx.organisation_id, ligne_reception_id=line.id_ligne_reception,
                        bon_id=bon.id_bon, site_id=command.site_id, conditionnement_id=pack_id,
                        emplacement_id=location.id_emplacement, numero=lot.get("numero"),
                        quantite_stock=lot["quantite_stock"],
                        quantite_payante_commande=lot["quantite_payante_commande"],
                        quantite_gratuite_commande=lot["quantite_gratuite_commande"],
                        quantite_payante_stock=lot["quantite_payante_stock"],
                        quantite_gratuite_stock=lot["quantite_gratuite_stock"],
                        unite_stock="UNITE_CONDITIONNEMENT",
                        facteur_numerateur=numerator, facteur_denominateur=denominator,
                        peremption=expiry, provenance=lot.get("provenance") or {},
                    ))
            self._event(bon, "PREPARE", None, "BROUILLON", refs={"commande_id": str(command_id), "revision": 1}, fingerprint=_hash(payload))
            self.s.flush()
            return {"bon_id": str(bon.id_bon), "reference": bon.reference, "statut": bon.statut, "revision": bon.revision}

        return execute_reception_operation(self.stock, key=key, payload=payload, action=action,
                                           authorize=permitted, kind="P7:RECEPTION_PREPAREE")

    def modifier_observations(self, *, bon_id: UUID, key: UUID, revision: int, observations: dict[str, dict]) -> dict:
        bon_id, key = _uuid(bon_id), _uuid(key)
        payload = {"action": "MODIFIER_OBSERVATIONS", "bon_id": str(bon_id), "revision": revision, "observations": observations}
        def permitted():
            self._allowed("reception_fournisseur.preparer")
            self._get_bon(bon_id)
        def action():
            initial = self._get_bon(bon_id)
            command = self._command(initial.commande_id, lock=True)
            bon = self._get_bon(bon_id, lock=True)
            if bon.statut != "BROUILLON":
                raise ReceptionError("RECEPTION_ETAT_INVALIDE", "Seul un brouillon peut être modifié.")
            if bon.prepare_par != self.ctx.acteur_id:
                raise ReceptionError("PERMISSION_REFUSEE", "Seul le préparateur peut modifier son brouillon.")
            if bon.revision != revision:
                raise ReceptionError("REVISION_CONFLIT", "Le brouillon a changé depuis sa lecture.")
            if not isinstance(observations, dict) or not observations:
                raise ReceptionError("OBSERVATION_INVALIDE", "Fournissez au moins une observation à modifier.")
            if len(observations) > 200:
                raise ReceptionError("OBSERVATION_INVALIDE", "Un bon ne peut contenir plus de 200 lignes.")
            lines = list(self.s.scalars(select(LigneBonReceptionModel).where(
                LigneBonReceptionModel.organisation_id == self.ctx.organisation_id,
                LigneBonReceptionModel.bon_id == bon.id_bon).order_by(LigneBonReceptionModel.ligne_commande_id).with_for_update()))
            p6_lines = {str(x.id_ligne): x for x in self.s.scalars(select(LigneCommandeFournisseurModel).where(
                LigneCommandeFournisseurModel.organisation_id == self.ctx.organisation_id,
                LigneCommandeFournisseurModel.commande_id == command.id_commande))}
            by_id = {str(x.ligne_commande_id): x for x in lines}
            if set(observations) - by_id.keys():
                raise ReceptionError("LIGNE_COMMANDE_INVALIDE", "Observation liée à une ligne étrangère au bon.")
            before = {"revision": bon.revision}
            changed_lines = []
            for line_id, fields in observations.items():
                p6 = p6_lines.get(line_id)
                if p6 is None:
                    raise ReceptionError("LIGNE_COMMANDE_INVALIDE", "Ligne P6 introuvable dans l’organisation.")
                line = by_id[line_id]
                old = dict(line.snapshot_fournisseur or {})
                internal = old.get("internal", {})
                if not isinstance(fields, dict):
                    raise ReceptionError("OBSERVATION_INVALIDE", "Les observations fournisseur doivent être un objet.")
                updated_supplier = self._supplier_observation(command, p6, fields, previous_snapshot=old)
                if "association_id" in old:
                    updated_supplier["association_id"] = old["association_id"]
                old_supplier = {key: old.get(key) for key in (*updated_supplier.keys(), "schema_version", "internal", "supplier_id") if key not in {"entered_by", "entered_at"}}
                new_snapshot = {"schema_version": 1, "internal": internal, "supplier_id": str(command.fournisseur_id), **updated_supplier}
                new_supplier = {key: value for key, value in new_snapshot.items() if key not in {"entered_by", "entered_at"}}
                if new_supplier != old_supplier:
                    line.snapshot_fournisseur = new_snapshot
                    changed_lines.append(line_id)
            if not changed_lines:
                raise ReceptionError("OBSERVATION_INVALIDE", "Aucune observation fournisseur n’a changé.")
            bon.revision += 1
            bon.modifie_le = datetime.now(timezone.utc)
            self._event(bon, "OBS_MODIF", str(before["revision"]), str(bon.revision), refs={"revision": bon.revision, "ligne_ids": sorted(changed_lines)}, fingerprint=_hash(payload))
            self.s.flush()
            return {"bon_id": str(bon.id_bon), "statut": bon.statut, "revision": bon.revision}
        return execute_reception_operation(self.stock, key=key, payload=payload, action=action,
                                           authorize=permitted, kind="P7:OBSERVATION_MODIFIEE")

    def abandonner(self, *, bon_id: UUID, key: UUID, motif: str, revision: int | None = None) -> dict:
        bon_id, key = _uuid(bon_id), _uuid(key)
        if not motif or len(motif) > 2000:
            raise ReceptionError("MOTIF_REQUIS", "Un motif d'abandon est obligatoire.")
        payload = {"action": "ABANDONNER", "bon_id": str(bon_id), "motif": motif, "revision": revision}

        def permitted():
            self._allowed("reception_fournisseur.preparer")
            self._get_bon(bon_id)

        def action():
            bon = self._get_bon(bon_id, lock=True)
            if bon.statut != "BROUILLON":
                raise ReceptionError("RECEPTION_ETAT_INVALIDE", "Seul un brouillon peut être abandonné.")
            if revision is not None and bon.revision != revision:
                raise ReceptionError("REVISION_CONFLIT", "Le brouillon a changé depuis sa lecture.")
            bon.statut, bon.motif_abandon = "ABANDONNE", motif
            bon.revision += 1
            bon.modifie_le = datetime.now(timezone.utc)
            self._event(bon, "ABANDONNE", "BROUILLON", "ABANDONNE", justification=motif, refs={"revision": bon.revision}, fingerprint=_hash(payload))
            self.s.flush()
            return {"bon_id": str(bon.id_bon), "statut": bon.statut, "revision": bon.revision}

        return execute_reception_operation(self.stock, key=key, payload=payload, action=action,
                                           authorize=permitted, kind="P7:RECEPTION_ABANDONNEE")

    def lister_commandes(self, *, q: str | None = None, limit: int = 50) -> list[dict]:
        """List only transmitted P6 orders in the authenticated site scope."""
        self._allowed("reception_fournisseur.consulter")
        query = select(CommandeFournisseurModel).where(
            CommandeFournisseurModel.organisation_id == self.ctx.organisation_id,
            CommandeFournisseurModel.site_id == self.ctx.site_id,
            CommandeFournisseurModel.statut == "TRANSMISE",
        )
        if q:
            query = query.where(CommandeFournisseurModel.reference.ilike(f"%{q}%"))
        orders = list(self.s.scalars(query.order_by(CommandeFournisseurModel.transmise_le.desc(),
                                                    CommandeFournisseurModel.id_commande).limit(limit)))
        result = []
        for row in orders:
            supplier = self.s.scalar(select(FournisseurModel).where(
                FournisseurModel.id_fournisseur == row.fournisseur_id,
                FournisseurModel.organisation_id == self.ctx.organisation_id,
            ))
            result.append({"commande_id": str(row.id_commande), "reference": row.reference,
                           "statut": row.statut, "fournisseur_id": str(row.fournisseur_id),
                           "fournisseur_nom": supplier.nom if supplier else None,
                           "transmise_le": row.transmise_le.isoformat() if row.transmise_le else None,
                           "site_id": str(row.site_id), "devise": row.devise,
                           "total": str(row.total)})
        return result

    def lister(self, *, commande_id: UUID | None = None, limit: int = 50) -> list[dict]:
        """List reception headers without exposing records outside the current site."""
        self._allowed("reception_fournisseur.consulter")
        query = select(BonReceptionModel).where(
            BonReceptionModel.organisation_id == self.ctx.organisation_id,
            BonReceptionModel.site_id == self.ctx.site_id,
        )
        if commande_id is not None:
            query = query.where(BonReceptionModel.commande_id == _uuid(commande_id))
        rows = self.s.scalars(query.order_by(BonReceptionModel.cree_le.desc(), BonReceptionModel.id_bon).limit(limit))
        return [{"bon_id": str(row.id_bon), "reference": row.reference, "statut": row.statut,
                 "revision": row.revision, "commande_id": str(row.commande_id)} for row in rows]

    def _get_bon(self, bon_id: UUID, *, lock=False):
        q = select(BonReceptionModel).where(
            BonReceptionModel.id_bon == bon_id,
            BonReceptionModel.organisation_id == self.ctx.organisation_id,
            BonReceptionModel.site_id == self.ctx.site_id,
        )
        if lock:
            q = q.with_for_update()
        bon = self.s.scalar(q.execution_options(populate_existing=True))
        if bon is None:
            raise ReceptionError("RECEPTION_INTROUVABLE", "Bon introuvable dans le périmètre autorisé.")
        return bon

    def confirmer(self, *, bon_id: UUID, key: UUID, revision: int, rapprochements: dict[str, str] | None = None) -> dict:
        bon_id, key = _uuid(bon_id), _uuid(key)
        rapprochements = rapprochements or {}
        payload = {"action": "CONFIRMER", "bon_id": str(bon_id), "revision": revision, "rapprochements": rapprochements}

        def permitted():
            self._allowed("reception_fournisseur.confirmer")
            bon = self._get_bon(bon_id)
            if bon.prepare_par == self.ctx.acteur_id:
                raise ReceptionError("ACTEURS_IDENTIQUES", "Le préparateur ne peut pas confirmer son propre bon.")
            for allocation in self.s.scalars(select(LotBrouillonReceptionModel).where(
                LotBrouillonReceptionModel.organisation_id == self.ctx.organisation_id,
                LotBrouillonReceptionModel.bon_id == bon_id,
            ).order_by(LotBrouillonReceptionModel.id_allocation)):
                self._allowed("reception_fournisseur.confirmer", bon.site_id, allocation.emplacement_id)

        def action():
            initial = self._get_bon(bon_id)
            command = self._command(initial.commande_id, lock=True)
            if command.site_id != initial.site_id:
                raise ReceptionError("PERMISSION_REFUSEE", "Le site de réception ne correspond plus à la commande.")
            p6_all = list(self.s.scalars(select(LigneCommandeFournisseurModel).where(
                LigneCommandeFournisseurModel.organisation_id == self.ctx.organisation_id,
                LigneCommandeFournisseurModel.commande_id == command.id_commande,
            ).order_by(LigneCommandeFournisseurModel.id_ligne).with_for_update()))
            p6_by_id = {row.id_ligne: row for row in p6_all}
            lines = list(self.s.scalars(select(LigneBonReceptionModel).where(
                LigneBonReceptionModel.organisation_id == self.ctx.organisation_id,
                LigneBonReceptionModel.bon_id == bon_id,
            ).order_by(LigneBonReceptionModel.ligne_commande_id).with_for_update()))
            bon = self._get_bon(bon_id, lock=True)
            if bon.statut != "BROUILLON":
                raise ReceptionError("RECEPTION_ETAT_INVALIDE", "Seul un brouillon peut être confirmé.")
            if bon.revision != revision:
                raise ReceptionError("REVISION_CONFLIT", "Le brouillon a changé depuis sa lecture.")
            if bon.prepare_par == self.ctx.acteur_id:
                raise ReceptionError("ACTEURS_IDENTIQUES", "Le préparateur ne peut pas confirmer son propre bon.")
            if set(rapprochements) - {str(line.ligne_commande_id) for line in lines}:
                raise ReceptionError("RAPPROCHEMENT_INVALIDE", "Une attestation vise une ligne qui ne figure pas sur le bon.")
            for line in lines:
                accepted = line.acceptee_payante + line.acceptee_gratuite
                decision = rapprochements.get(str(line.ligne_commande_id))
                if accepted > 0 and decision == "INCOMPATIBILITE":
                    raise ReceptionError("RAPPROCHEMENT_INCOMPATIBLE", "Une ligne déclarée incompatible ne peut pas être acceptée en stock.")
                if accepted > 0 and decision != "CORRESPONDANCE_ATTESTEE":
                    raise ReceptionError("RAPPROCHEMENT_NON_ATTESTE", "Le confirmateur doit attester le rapprochement de chaque ligne acceptée.")
                snapshot = dict(line.snapshot_fournisseur or {})
                if accepted > 0:
                    if not any(snapshot.get(k) for k in ("cip_fournisseur", "reference_fournisseur", "designation_fournisseur")):
                        raise ReceptionError("IDENTIFICATION_DOCUMENTAIRE_INSUFFISANTE", "La ligne acceptée doit être identifiable sur le document fournisseur.")
                    verification = {"decision": decision, "verified_by": str(self.ctx.acteur_id),
                                    "verified_at": datetime.now(timezone.utc).isoformat(),
                                    "verified_revision": bon.revision,
                                    "verified_fingerprint": _hash({"revision": bon.revision, "supplier_snapshot": snapshot})}
                    snapshot.update(verification)
                line.snapshot_fournisseur = snapshot
            results = []
            acquisition_details = {line.id_ligne_reception: [] for line in lines}
            for line in lines:
                p6 = p6_by_id.get(line.ligne_commande_id)
                if p6 is None:
                    raise ReceptionError("LIGNE_COMMANDE_INVALIDE", "Ligne P6 absente de la commande.")
                if (p6.quantite != line.quantite_commandee_payante or
                        (p6.quantite_ug_attendue or 0) != line.quantite_commandee_gratuite):
                    raise ReceptionError("REVISION_CONFLIT", "Le snapshot des quantités P6 ne correspond plus au brouillon.")
                ratio_num, ratio_den = line.facteur_numerateur, line.facteur_denominateur
                expected_raw = line.quantite_commandee_payante + line.quantite_commandee_gratuite
                if expected_raw * ratio_num % ratio_den:
                    raise ReceptionError("CONVERSION_INVALIDE", "La quantité attendue P6 ne se convertit pas en unité entière.")
                expected = expected_raw * ratio_num // ratio_den
                prior_lines = list(self.s.scalars(select(LigneBonReceptionModel).join(
                    BonReceptionModel, BonReceptionModel.id_bon == LigneBonReceptionModel.bon_id
                ).where(
                    LigneBonReceptionModel.organisation_id == self.ctx.organisation_id,
                    LigneBonReceptionModel.ligne_commande_id == p6.id_ligne,
                    BonReceptionModel.statut == "CONFIRME",
                ).order_by(LigneBonReceptionModel.id_ligne_reception).with_for_update()))
                confirmed = 0
                for prior in prior_lines:
                    if (prior.facteur_numerateur, prior.facteur_denominateur) != (ratio_num, ratio_den):
                        raise ReceptionError("CONVERSION_INVALIDE", "Le facteur de conversion diffère d'une réception antérieure.")
                    amount = (prior.acceptee_payante + prior.acceptee_gratuite) * prior.facteur_numerateur
                    if amount % prior.facteur_denominateur:
                        raise ReceptionError("CONVERSION_INVALIDE", "Conversion historique non entière.")
                    confirmed += amount // prior.facteur_denominateur
                if confirmed + (line.acceptee_payante + line.acceptee_gratuite) * ratio_num // ratio_den > expected:
                    raise ReceptionError("QUANTITE_EXCEDENTAIRE", "La quantité acceptée cumulée dépasse le reliquat.")
                pack = self.s.scalar(select(ConditionnementModel).where(
                    ConditionnementModel.id_conditionnement == p6.conditionnement_id,
                    ConditionnementModel.organisation_id == self.ctx.organisation_id,
                ))
                if pack is None or pack.produit_id != p6.produit_id:
                    raise ReceptionError("LIGNE_COMMANDE_INVALIDE", "Produit ou conditionnement P6 incohérent.")
                eligibility = self.qualification.admissibility(
                    p6.produit_id, p6.conditionnement_id, self.ctx.organisation_id,
                    OperationAdmissibilite.RECEPTION_FOURNISSEUR, lock=True,
                )
                if not eligibility["admissible"]:
                    raise ReceptionError("CATALOGUE_NON_ADMISSIBLE", "Produit ou conditionnement non admissible à la réception.")
                allocations = list(self.s.scalars(select(LotBrouillonReceptionModel).where(
                    LotBrouillonReceptionModel.organisation_id == self.ctx.organisation_id,
                    LotBrouillonReceptionModel.ligne_reception_id == line.id_ligne_reception,
                ).order_by(LotBrouillonReceptionModel.id_allocation).with_for_update()))
                accepted_stock = (line.acceptee_payante + line.acceptee_gratuite) * ratio_num
                if accepted_stock % ratio_den:
                    raise ReceptionError("CONVERSION_INVALIDE", "Conversion acceptée non entière.")
                accepted_stock //= ratio_den
                if sum(a.quantite_stock for a in allocations) != accepted_stock:
                    raise ReceptionError("VENTILATION_LOTS_INVALIDE", "Ventilation de lots différente de l'accepté.")
                if any(a.quantite_payante_commande is None or a.quantite_gratuite_commande is None
                       or a.quantite_payante_stock is None or a.quantite_gratuite_stock is None
                       for a in allocations):
                    raise ReceptionError("VENTILATION_INCONNUE", "Ce brouillon ne contient pas de ventilation payante/gratuite par lot. Abandonnez-le et préparez une nouvelle réception avec les quantités explicites.")
                try:
                    expected_allocations = ventiler_quantites_lots(
                        [{"quantite_payante_commande": a.quantite_payante_commande,
                          "quantite_gratuite_commande": a.quantite_gratuite_commande}
                         for a in allocations],
                        acceptee_payante=line.acceptee_payante,
                        acceptee_gratuite=line.acceptee_gratuite,
                        facteur_numerateur=ratio_num, facteur_denominateur=ratio_den,
                    )
                except ValueError as exc:
                    raise ReceptionError("VENTILATION_LOTS_INVALIDE", str(exc)) from exc
                for allocation, expected_allocation in zip(allocations, expected_allocations):
                    stored = (allocation.quantite_payante_stock, allocation.quantite_gratuite_stock,
                              allocation.quantite_stock, allocation.facteur_numerateur,
                              allocation.facteur_denominateur)
                    expected = (expected_allocation["quantite_payante_stock"],
                                expected_allocation["quantite_gratuite_stock"],
                                expected_allocation["quantite_stock"], ratio_num, ratio_den)
                    if stored != expected:
                        raise ReceptionError("VENTILATION_LOTS_INVALIDE", "Les unités de stock ventilées ne correspondent pas au facteur enregistré.")
                for allocation in allocations:
                    self._allowed("reception_fournisseur.confirmer", command.site_id, allocation.emplacement_id)
                    location = self.stock.emplacement(allocation.emplacement_id, "reception_fournisseur.confirmer")
                    if location.site_id != command.site_id:
                        raise ReceptionError("PERMISSION_REFUSEE", "Emplacement hors site de réception.")
                    if allocation.peremption and allocation.peremption < self.today:
                        raise ReceptionError("LOT_NON_CONFORME", "Un lot périmé ne peut être admis en stock.")
                    key = "LOT:" + allocation.numero if allocation.numero else "SANS_LOT"
                    try:
                        lot = self.stock.lot_reception({
                            "conditionnement_id": str(p6.conditionnement_id), "numero": allocation.numero,
                            "peremption": allocation.peremption,
                        })
                    except ValueError as exc:
                        raise ReceptionError("LOT_NON_CONFORME", str(exc)) from exc
                    movement = self.stock.entree({
                        "lot_id": lot["id"], "emplacement_id": str(location.id_emplacement),
                        "quantite": allocation.quantite_stock, "origine": f"P7:{bon.reference}",
                        "justification": line.justification_ecart,
                        "mode_approvisionnement": command.mode_approvisionnement,
                    }, permission="reception_fournisseur.confirmer")
                    detail = DetailLotReceptionModel(
                        organisation_id=self.ctx.organisation_id,
                        ligne_reception_id=line.id_ligne_reception, bon_id=bon.id_bon,
                        site_id=command.site_id, lot_id=_uuid(lot["id"]), emplacement_id=location.id_emplacement,
                        mouvement_id=_uuid(movement["id"]), quantite_acceptee_stock=allocation.quantite_stock,
                        quantite_payante_commande=allocation.quantite_payante_commande,
                        quantite_gratuite_commande=allocation.quantite_gratuite_commande,
                        quantite_payante_stock=allocation.quantite_payante_stock,
                        quantite_gratuite_stock=allocation.quantite_gratuite_stock,
                        unite_stock=allocation.unite_stock,
                        facteur_numerateur=allocation.facteur_numerateur,
                        facteur_denominateur=allocation.facteur_denominateur,
                        peremption_observee=allocation.peremption, provenance=allocation.provenance,
                    )
                    self.s.add(detail)
                    acquisition_details[line.id_ligne_reception].append(detail)
                    results.append({"ligne_reception_id": str(line.id_ligne_reception), "mouvement_id": movement["id"], "quantite": allocation.quantite_stock})
                # L10's shared quota is released only by actual P7 receipt
                # confirmation. This update shares P3's transaction, so a stock
                # movement can never commit without its corresponding received
                # quantities, and a retry cannot count them twice.
                try:
                    enregistrer_reception_l10(self.s, self.ctx.organisation_id, p6, line)
                except L10AllocationError as exc:
                    raise ReceptionError(exc.code, str(exc)) from exc
            bon.statut, bon.confirme_par, bon.confirme_le = "CONFIRME", self.ctx.acteur_id, datetime.now(timezone.utc)
            bon.revision += 1
            bon.modifie_le = bon.confirme_le
            self.s.flush()
            acquisition_costs = AcquisitionCostService(self.s)
            for line in lines:
                p6 = p6_by_id[line.ligne_commande_id]
                try:
                    acquisition_costs.enregistrer_reception_confirmee(
                        bon=bon, commande=command, ligne_reception=line, ligne_commande=p6,
                        details=acquisition_details[line.id_ligne_reception],
                    )
                except AcquisitionCostError as exc:
                    raise ReceptionError(exc.code, str(exc)) from exc
            self._event(bon, "CONFIRME", "BROUILLON", "CONFIRME", refs={"mouvements": results, "revision": bon.revision}, fingerprint=_hash(payload))
            self.s.flush()
            return {"bon_id": str(bon.id_bon), "statut": bon.statut, "revision": bon.revision, "mouvements": results}

        return execute_reception_operation(self.stock, key=key, payload=payload, action=action,
                                           authorize=permitted, kind="P7:RECEPTION_CONFIRMEE")

    def consulter(self, bon_id: UUID) -> dict:
        self._allowed("reception_fournisseur.consulter")
        bon = self._get_bon(_uuid(bon_id))
        lines = list(self.s.scalars(select(LigneBonReceptionModel).where(
            LigneBonReceptionModel.organisation_id == self.ctx.organisation_id,
            LigneBonReceptionModel.bon_id == bon.id_bon,
        ).order_by(LigneBonReceptionModel.ligne_commande_id)))
        draft_allocations = list(self.s.scalars(select(LotBrouillonReceptionModel).where(
            LotBrouillonReceptionModel.organisation_id == self.ctx.organisation_id,
            LotBrouillonReceptionModel.bon_id == bon.id_bon,
        ).order_by(LotBrouillonReceptionModel.id_allocation)))
        p6_lines = {str(row.id_ligne): row for row in self.s.scalars(select(LigneCommandeFournisseurModel).where(
            LigneCommandeFournisseurModel.organisation_id == self.ctx.organisation_id,
            LigneCommandeFournisseurModel.commande_id == bon.commande_id,
        ))}
        line_details = []
        for line in lines:
            p6_line = p6_lines.get(str(line.ligne_commande_id))
            pack = self.s.scalar(select(ConditionnementModel).where(
                ConditionnementModel.id_conditionnement == p6_line.conditionnement_id,
                ConditionnementModel.organisation_id == self.ctx.organisation_id,
            )) if p6_line else None
            product = self.s.scalar(select(ProduitModel).where(
                ProduitModel.id_produit == p6_line.produit_id,
                ProduitModel.organisation_id == self.ctx.organisation_id,
            )) if p6_line else None
            line_details.append({"id_ligne_reception": str(line.id_ligne_reception),
                            "ligne_commande_id": str(line.ligne_commande_id),
                            "produit_nom": product.nom if product else None,
                            "conditionnement_nom": pack.libelle if pack else None,
                            "snapshot_fournisseur": line.snapshot_fournisseur,
                            "quantite_commandee_payante": line.quantite_commandee_payante,
                            "quantite_commandee_gratuite": line.quantite_commandee_gratuite,
                            "livree_payante": line.livree_payante,
                            "livree_gratuite": line.livree_gratuite,
                            "acceptee_payante": line.acceptee_payante,
                            "acceptee_gratuite": line.acceptee_gratuite,
                            "refusee_payante": line.refusee_payante,
                            "refusee_gratuite": line.refusee_gratuite,
                            "excedent": line.excedent,
                            "justification_ecart": line.justification_ecart,
                            "facteur_numerateur": line.facteur_numerateur,
                            "facteur_denominateur": line.facteur_denominateur})
        final_lots = []
        for detail in self.s.scalars(select(DetailLotReceptionModel).where(
            DetailLotReceptionModel.organisation_id == self.ctx.organisation_id,
            DetailLotReceptionModel.bon_id == bon.id_bon,
        ).order_by(DetailLotReceptionModel.id_detail)):
            lot = self.s.scalar(select(LotModel).where(
                LotModel.id == detail.lot_id,
                LotModel.organisation_id == self.ctx.organisation_id,
            ))
            final_lots.append({"ligne_reception_id": str(detail.ligne_reception_id),
                               "lot_id": str(detail.lot_id), "emplacement_id": str(detail.emplacement_id),
                               "mouvement_id": str(detail.mouvement_id),
                               "quantite_stock": detail.quantite_acceptee_stock,
                               "quantite_payante_commande": detail.quantite_payante_commande,
                               "quantite_gratuite_commande": detail.quantite_gratuite_commande,
                               "quantite_payante_stock": detail.quantite_payante_stock,
                               "quantite_gratuite_stock": detail.quantite_gratuite_stock,
                               "facteur_numerateur": detail.facteur_numerateur,
                               "facteur_denominateur": detail.facteur_denominateur,
                               "etat_ventilation": ("VENTILATION_INCONNUE"
                                   if any(value is None for value in (detail.quantite_payante_commande,
                                       detail.quantite_gratuite_commande, detail.quantite_payante_stock,
                                       detail.quantite_gratuite_stock)) else "VENTILATION_CONNUE"),
                               "unite_stock": detail.unite_stock,
                               "peremption": detail.peremption_observee.isoformat() if detail.peremption_observee else None,
                               "numero": lot.numero if lot else None, "provenance": detail.provenance})
        draft_lots = [{"ligne_reception_id": str(row.ligne_reception_id),
                       "emplacement_id": str(row.emplacement_id), "quantite_stock": row.quantite_stock,
                       "quantite_payante_commande": row.quantite_payante_commande,
                       "quantite_gratuite_commande": row.quantite_gratuite_commande,
                       "quantite_payante_stock": row.quantite_payante_stock,
                       "quantite_gratuite_stock": row.quantite_gratuite_stock,
                       "facteur_numerateur": row.facteur_numerateur,
                       "facteur_denominateur": row.facteur_denominateur,
                       "etat_ventilation": ("VENTILATION_INCONNUE"
                           if any(value is None for value in (row.quantite_payante_commande,
                               row.quantite_gratuite_commande, row.quantite_payante_stock,
                               row.quantite_gratuite_stock)) else "VENTILATION_CONNUE"),
                       "unite_stock": row.unite_stock, "peremption": row.peremption.isoformat() if row.peremption else None,
                       "numero": row.numero, "provenance": row.provenance}
                      for row in draft_allocations]
        events = list(self.s.scalars(select(EvenementReceptionModel).where(
            EvenementReceptionModel.organisation_id == self.ctx.organisation_id,
            EvenementReceptionModel.bon_id == bon.id_bon,
        ).order_by(EvenementReceptionModel.date_utc, EvenementReceptionModel.id_evenement)))
        actor_ids = {event.acteur_id for event in events if event.acteur_id}
        actor_rows = self.s.execute(
            select(UtilisateurModel.id_utilisateur, UtilisateurModel.nom,
                   UtilisateurModel.identifiant, RoleModel.nom)
            .select_from(UtilisateurModel)
            .outerjoin(AffectationSiteModel, and_(
                AffectationSiteModel.utilisateur_id == UtilisateurModel.id_utilisateur,
                AffectationSiteModel.organisation_id == self.ctx.organisation_id,
                AffectationSiteModel.site_id == bon.site_id,
                AffectationSiteModel.actif.is_(True),
                AffectationSiteModel.date_debut <= date.today(),
                (AffectationSiteModel.date_fin.is_(None) | (AffectationSiteModel.date_fin >= date.today())),
            ))
            .outerjoin(AffectationRoleModel, and_(
                AffectationRoleModel.affectation_site_id == AffectationSiteModel.id_affectation_site,
                AffectationRoleModel.organisation_id == self.ctx.organisation_id,
            ))
            .outerjoin(RoleModel, and_(RoleModel.id_role == AffectationRoleModel.role_id,
                                       RoleModel.organisation_id == self.ctx.organisation_id,
                                       RoleModel.actif.is_(True)))
            .where(UtilisateurModel.organisation_id == self.ctx.organisation_id,
                   UtilisateurModel.id_utilisateur.in_(actor_ids))
            .order_by(UtilisateurModel.id_utilisateur, RoleModel.nom)
        ).all() if actor_ids else []
        actors = {}
        for actor_id, actor_name, actor_identifier, actor_role in actor_rows:
            actors.setdefault(actor_id, {"acteur_nom": actor_name,
                                         "acteur_identifiant": actor_identifier,
                                         "acteur_role": actor_role})
        history = []
        for event in events:
            identity = actors.get(event.acteur_id, {})
            history.append({"action": event.action, "avant": event.avant, "apres": event.apres,
                            "acteur_id": str(event.acteur_id),
                            "acteur_nom": identity.get("acteur_nom"),
                            "acteur_identifiant": identity.get("acteur_identifiant"),
                            "acteur_role": identity.get("acteur_role"),
                            "date_utc": event.date_utc.isoformat(), "justification": event.justification})
        return {"bon_id": str(bon.id_bon), "reference": bon.reference, "statut": bon.statut, "mode_approvisionnement": bon.mode_approvisionnement,
                "revision": bon.revision, "commande_id": str(bon.commande_id),
                "site_id": str(bon.site_id), "prepare_par": str(bon.prepare_par),
                "confirme_par": str(bon.confirme_par) if bon.confirme_par else None,
                "cree_le": bon.cree_le.isoformat() if bon.cree_le else None,
                "confirme_le": bon.confirme_le.isoformat() if bon.confirme_le else None,
                "lignes": line_details, "lots": draft_lots if bon.statut == "BROUILLON" else final_lots,
                "historique": history}

    def avancement(self, commande_id: UUID) -> dict:
        self._allowed("reception_fournisseur.consulter")
        command = self._command(_uuid(commande_id))
        lines = list(self.s.scalars(select(LigneCommandeFournisseurModel).where(
            LigneCommandeFournisseurModel.organisation_id == self.ctx.organisation_id,
            LigneCommandeFournisseurModel.commande_id == command.id_commande,
        ).order_by(LigneCommandeFournisseurModel.id_ligne)))
        pack_ids = {row.conditionnement_id for row in lines}
        line_ids = {row.id_ligne for row in lines}
        product_ids = {row.produit_id for row in lines}
        offers_by_pack = {row.conditionnement_id: row for row in self.s.scalars(select(ProduitFournisseurModel).where(
            ProduitFournisseurModel.organisation_id == self.ctx.organisation_id,
            ProduitFournisseurModel.fournisseur_id == command.fournisseur_id,
            ProduitFournisseurModel.conditionnement_id.in_(pack_ids or {UUID(int=0)}),
            ProduitFournisseurModel.actif.is_(True),
            ProduitFournisseurModel.date_debut <= self.today,
            (ProduitFournisseurModel.date_fin.is_(None) | (ProduitFournisseurModel.date_fin >= self.today)),
        ).order_by(ProduitFournisseurModel.date_debut.desc()))}
        cip_by_pack = {}
        for pack_id, value in self.s.execute(select(ReferenceProduitModel.conditionnement_id, ReferenceProduitModel.valeur).where(
            ReferenceProduitModel.organisation_id == self.ctx.organisation_id,
            ReferenceProduitModel.conditionnement_id.in_(pack_ids or {UUID(int=0)}),
            ReferenceProduitModel.type_reference == "CIP7", ReferenceProduitModel.actif.is_(True),
        ).order_by(ReferenceProduitModel.valeur)):
            cip_by_pack.setdefault(pack_id, value)
        confirmed_by_line = {}
        for received in self.s.scalars(select(LigneBonReceptionModel).join(
            BonReceptionModel, BonReceptionModel.id_bon == LigneBonReceptionModel.bon_id
        ).where(
            LigneBonReceptionModel.organisation_id == self.ctx.organisation_id,
            LigneBonReceptionModel.ligne_commande_id.in_(line_ids or {UUID(int=0)}),
            BonReceptionModel.organisation_id == self.ctx.organisation_id,
            BonReceptionModel.statut == "CONFIRME",
        ).order_by(LigneBonReceptionModel.id_ligne_reception)):
            confirmed_by_line.setdefault(received.ligne_commande_id, []).append(received)
        packs_by_id = {row.id_conditionnement: row for row in self.s.scalars(select(ConditionnementModel).where(
            ConditionnementModel.organisation_id == self.ctx.organisation_id,
            ConditionnementModel.id_conditionnement.in_(pack_ids or {UUID(int=0)}),
        ))}
        products_by_id = {row.id_produit: row for row in self.s.scalars(select(ProduitModel).where(
            ProduitModel.organisation_id == self.ctx.organisation_id,
            ProduitModel.id_produit.in_(product_ids or {UUID(int=0)}),
        ))}
        output = []
        for p6 in lines:
            confirmed = confirmed_by_line.get(p6.id_ligne, [])
            num, den = (confirmed[0].facteur_numerateur, confirmed[0].facteur_denominateur) if confirmed else (1, 1)
            if any((row.facteur_numerateur, row.facteur_denominateur) != (num, den) for row in confirmed):
                raise ReceptionError("CONVERSION_INVALIDE", "Les réceptions historiques n'utilisent pas un facteur unique.")
            expected_raw = (p6.quantite + (p6.quantite_ug_attendue or 0)) * num
            if expected_raw % den:
                raise ReceptionError("CONVERSION_INVALIDE", "La quantité attendue P6 ne se convertit pas en stock entier.")
            expected = expected_raw // den
            accepted = sum((row.acceptee_payante + row.acceptee_gratuite) * num // den for row in confirmed)
            pack = packs_by_id.get(p6.conditionnement_id)
            product = products_by_id.get(p6.produit_id)
            supplier_offer = offers_by_pack.get(p6.conditionnement_id)
            cip_internal = cip_by_pack.get(p6.conditionnement_id)
            supplier_snapshot = p6.instantane_commercial or {}
            supplier_fields = ("cip_fournisseur", "reference_fournisseur", "designation_fournisseur", "conditionnement_fournisseur")
            supplier_values = {name: getattr(supplier_offer, name, None) if supplier_offer else None for name in supplier_fields}
            supplier_provenance = {}
            for name in supplier_fields:
                if supplier_snapshot.get(name) or (name == "reference_fournisseur" and p6.reference_fournisseur_snapshot):
                    supplier_values[name] = supplier_snapshot.get(name) or (p6.reference_fournisseur_snapshot if name == "reference_fournisseur" else None)
                    supplier_provenance[name] = "P6_ORDER_SNAPSHOT"
                elif supplier_values[name]:
                    supplier_provenance[name] = "P6_ASSOCIATION"
                else:
                    supplier_provenance[name] = "ABSENT"
            output.append({"ligne_commande_id": str(p6.id_ligne),
                           "produit_nom": product.nom if product else None,
                           "produit_id": str(p6.produit_id),
                           "cip_interne": cip_internal,
                           "conditionnement_nom": pack.libelle if pack else None,
                           "offre_fournisseur": ({"association_id": str(supplier_offer.id_offre) if supplier_offer else None,
                               **supplier_values, "provenance": supplier_provenance}),
                           "quantite_commandee_payante": p6.quantite,
                           "quantite_commandee_gratuite": p6.quantite_ug_attendue or 0,
                           "attendue": expected,
                           "acceptee_confirmee": accepted, "reliquat": quantite_reliquat(expected, accepted),
                           "etat": "NON_RECEPTIONNEE" if accepted == 0 else "COMPLETEMENT_RECUE" if accepted == expected else "PARTIELLEMENT_RECUE"})
        return {"commande_id": str(command.id_commande), "statut_p6": command.statut, "mode_approvisionnement": command.mode_approvisionnement, "lignes": output}
