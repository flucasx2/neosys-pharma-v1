"""Services de gestion des dossiers d'importation P8, sans duplication P6."""
from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, select

from neosys_pharma.domain.import_dossier import (
    STATUTS_COMMANDE_RATTACHABLES, validate_dossier_fields,
    validate_open_dossier, validate_order_attachment, validate_transition,
)
from neosys_pharma.infrastructure.commandes_fournisseur_models import CommandeFournisseurModel
from neosys_pharma.infrastructure.fournisseurs_models import FournisseurModel
from neosys_pharma.infrastructure.import_dossier_models import (
    DossierImportCommandeModel, DossierImportModel, EvenementDossierImportModel,
)
from neosys_pharma.infrastructure.import_expedition_models import AffectationExpeditionModel
from neosys_pharma.infrastructure.organisation_models import SiteModel


class ImportDossierError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _text_json(value):
    if isinstance(value, dict):
        return {str(key): _text_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_text_json(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "hex"):
        return str(value)
    return value


class ImportDossierService:
    """Session-scoped; caller owns commit/rollback and permission checks."""

    def __init__(self, session):
        self.s = session

    def _site(self, organisation_id, site_id):
        site = self.s.scalar(select(SiteModel).where(
            SiteModel.id_site == site_id,
            SiteModel.organisation_id == organisation_id,
            SiteModel.actif.is_(True),
        ))
        if site is None:
            raise LookupError("Site introuvable ou inactif dans cette organisation.")
        return site

    def _dossier(self, organisation_id, site_id, dossier_id, *, lock=False):
        stmt = select(DossierImportModel).where(
            DossierImportModel.id_dossier == dossier_id,
            DossierImportModel.organisation_id == organisation_id,
            DossierImportModel.site_id == site_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        dossier = self.s.scalar(stmt)
        if dossier is None:
            raise LookupError("Dossier d'importation introuvable dans ce site.")
        return dossier

    def _event(self, dossier, action, actor_id, before, after, key=None):
        event = EvenementDossierImportModel(
            organisation_id=dossier.organisation_id, site_id=dossier.site_id,
            dossier_id=dossier.id_dossier, action=action, acteur_id=actor_id,
            avant=_text_json(before) if before is not None else None,
            apres=_text_json(after), cle_idempotence=key,
        )
        self.s.add(event)
        self.s.flush()
        return event

    @staticmethod
    def _dossier_data(row):
        return {
            "id_dossier": row.id_dossier, "organisation_id": row.organisation_id,
            "site_id": row.site_id, "reference": row.reference, "libelle": row.libelle,
            "date_depart_prevue": row.date_depart_prevue,
            "date_arrivee_prevue": row.date_arrivee_prevue,
            "statut": row.statut, "revision": row.revision,
            "cree_par": row.cree_par, "cree_le": row.cree_le,
            "modifie_le": row.modifie_le,
        }

    def creer(self, *, organisation_id: UUID, site_id: UUID, libelle: str,
              acteur_id: UUID, date_depart_prevue=None, date_arrivee_prevue=None):
        self._site(organisation_id, site_id)
        libelle = validate_dossier_fields(libelle, date_depart_prevue, date_arrivee_prevue)
        reference = f"IMP-{date.today():%Y%m%d}-{uuid4().hex[:16].upper()}"
        dossier = DossierImportModel(
            organisation_id=organisation_id, site_id=site_id, reference=reference,
            libelle=libelle, date_depart_prevue=date_depart_prevue,
            date_arrivee_prevue=date_arrivee_prevue, statut="BROUILLON", revision=1,
            cree_par=acteur_id,
        )
        self.s.add(dossier)
        self.s.flush()
        self._event(dossier, "CREATION", acteur_id, None, self._dossier_data(dossier))
        return self.detail(organisation_id, site_id, dossier.id_dossier)

    def lister(self, *, organisation_id: UUID, site_id: UUID, statut=None,
               q=None, page=1, page_size=25):
        self._site(organisation_id, site_id)
        stmt = select(DossierImportModel).where(
            DossierImportModel.organisation_id == organisation_id,
            DossierImportModel.site_id == site_id,
        )
        if statut:
            stmt = stmt.where(DossierImportModel.statut == statut)
        if q:
            needle = f"%{q.strip()}%"
            stmt = stmt.where((DossierImportModel.reference.ilike(needle)) | (DossierImportModel.libelle.ilike(needle)))
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        dossiers = list(self.s.scalars(stmt.order_by(DossierImportModel.cree_le.desc(), DossierImportModel.id_dossier)
                                       .offset((page - 1) * page_size).limit(page_size)))
        items = []
        for dossier in dossiers:
            count = self.s.scalar(select(func.count()).select_from(DossierImportCommandeModel).where(
                DossierImportCommandeModel.organisation_id == organisation_id,
                DossierImportCommandeModel.dossier_id == dossier.id_dossier,
                DossierImportCommandeModel.actif.is_(True),
            )) or 0
            suppliers = self.s.scalar(select(func.count(func.distinct(CommandeFournisseurModel.fournisseur_id)))
                .select_from(DossierImportCommandeModel)
                .join(CommandeFournisseurModel, (CommandeFournisseurModel.id_commande == DossierImportCommandeModel.commande_id)
                      & (CommandeFournisseurModel.organisation_id == DossierImportCommandeModel.organisation_id))
                .where(DossierImportCommandeModel.organisation_id == organisation_id,
                       DossierImportCommandeModel.dossier_id == dossier.id_dossier,
                       DossierImportCommandeModel.actif.is_(True))) or 0
            items.append({**self._dossier_data(dossier), "commandes_actives": count,
                          "fournisseurs_distincts": suppliers})
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def detail(self, organisation_id: UUID, site_id: UUID, dossier_id: UUID):
        dossier = self._dossier(organisation_id, site_id, dossier_id)
        attached = self.s.execute(
            select(DossierImportCommandeModel, CommandeFournisseurModel, FournisseurModel)
            .join(CommandeFournisseurModel,
                  (CommandeFournisseurModel.id_commande == DossierImportCommandeModel.commande_id)
                  & (CommandeFournisseurModel.organisation_id == DossierImportCommandeModel.organisation_id))
            .join(FournisseurModel,
                  (FournisseurModel.id_fournisseur == CommandeFournisseurModel.fournisseur_id)
                  & (FournisseurModel.organisation_id == CommandeFournisseurModel.organisation_id))
            .where(DossierImportCommandeModel.organisation_id == organisation_id,
                   DossierImportCommandeModel.site_id == site_id,
                   DossierImportCommandeModel.dossier_id == dossier_id)
            .order_by(DossierImportCommandeModel.ajoute_le, DossierImportCommandeModel.id_liaison)
        ).all()
        events = self.s.scalars(select(EvenementDossierImportModel).where(
            EvenementDossierImportModel.organisation_id == organisation_id,
            EvenementDossierImportModel.site_id == site_id,
            EvenementDossierImportModel.dossier_id == dossier_id,
        ).order_by(EvenementDossierImportModel.cree_le, EvenementDossierImportModel.id_evenement)).all()
        orders = [{
            "id_liaison": link.id_liaison, "commande_id": order.id_commande,
            "reference_commande": order.reference, "statut_commande": order.statut,
            "mode_approvisionnement": order.mode_approvisionnement,
            "fournisseur_id": supplier.id_fournisseur, "fournisseur": supplier.nom,
            "total": order.total, "devise": order.devise,
            "actif": link.actif, "ajoute_par": link.ajoute_par, "ajoute_le": link.ajoute_le,
            "retire_par": link.retire_par, "retire_le": link.retire_le,
            "motif_retrait": link.motif_retrait,
        } for link, order, supplier in attached]
        event_payload = [{
            "id_evenement": row.id_evenement, "action": row.action,
            "acteur_id": row.acteur_id, "avant": row.avant, "apres": row.apres,
            "cree_le": row.cree_le,
        } for row in events]
        return {**self._dossier_data(dossier), "commandes": orders, "historique": event_payload}

    def modifier(self, *, organisation_id, site_id, dossier_id, acteur_id,
                 revision_attendue: int, libelle=None, date_depart_prevue=None,
                 date_arrivee_prevue=None, champs_fournis=None):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        validate_open_dossier(dossier.statut)
        if dossier.revision != revision_attendue:
            raise ImportDossierError("REVISION_CONFLICT", "Le dossier a été modifié. Actualisez-le avant de réessayer.")
        provided = set(champs_fournis or ())
        next_label = libelle if "libelle" in provided else dossier.libelle
        next_depart = date_depart_prevue if "date_depart_prevue" in provided else dossier.date_depart_prevue
        next_arrivee = date_arrivee_prevue if "date_arrivee_prevue" in provided else dossier.date_arrivee_prevue
        before = self._dossier_data(dossier)
        dossier.libelle = validate_dossier_fields(next_label, next_depart, next_arrivee)
        dossier.date_depart_prevue = next_depart
        dossier.date_arrivee_prevue = next_arrivee
        dossier.revision += 1
        self.s.flush()
        self._event(dossier, "MODIFICATION", acteur_id, before, self._dossier_data(dossier))
        return self.detail(organisation_id, site_id, dossier_id)

    def changer_statut(self, *, organisation_id, site_id, dossier_id, acteur_id,
                       statut_cible: str, revision_attendue: int):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        if dossier.revision != revision_attendue:
            raise ImportDossierError("REVISION_CONFLICT", "Le dossier a été modifié. Actualisez-le avant de réessayer.")
        validate_transition(dossier.statut, statut_cible)
        if statut_cible == "ANNULE":
            attached = self.s.scalar(select(DossierImportCommandeModel.id_liaison).where(
                DossierImportCommandeModel.organisation_id == organisation_id,
                DossierImportCommandeModel.dossier_id == dossier_id,
                DossierImportCommandeModel.actif.is_(True),
            ).limit(1))
            if attached:
                raise ValueError("Retirez d'abord les commandes actives avant d'annuler le dossier.")
        if statut_cible == "CLOTURE":
            from neosys_pharma.application.import_expedition_service import ImportExpeditionService
            ImportExpeditionService(self.s).verifier_cloture_dossier(
                organisation_id=organisation_id, site_id=site_id, dossier_id=dossier_id,
            )
        before = self._dossier_data(dossier)
        dossier.statut = statut_cible
        dossier.revision += 1
        self.s.flush()
        self._event(dossier, "STATUT_CHANGE", acteur_id, before, self._dossier_data(dossier))
        return self.detail(organisation_id, site_id, dossier_id)

    def commandes_disponibles(self, *, organisation_id, site_id, q=None, page=1, page_size=25):
        self._site(organisation_id, site_id)
        link = DossierImportCommandeModel
        attached = select(link.id_liaison).where(
            link.organisation_id == organisation_id,
            link.commande_id == CommandeFournisseurModel.id_commande,
            link.actif.is_(True),
        ).exists()
        stmt = select(CommandeFournisseurModel, FournisseurModel).join(
            FournisseurModel, (FournisseurModel.id_fournisseur == CommandeFournisseurModel.fournisseur_id)
            & (FournisseurModel.organisation_id == CommandeFournisseurModel.organisation_id),
        ).where(
            CommandeFournisseurModel.organisation_id == organisation_id,
            CommandeFournisseurModel.site_id == site_id,
            CommandeFournisseurModel.mode_approvisionnement == "IMPORTATION",
            CommandeFournisseurModel.statut.in_(STATUTS_COMMANDE_RATTACHABLES),
            ~attached,
        )
        if q:
            needle = f"%{q.strip()}%"
            stmt = stmt.where((CommandeFournisseurModel.reference.ilike(needle)) | (FournisseurModel.nom.ilike(needle)))
        total = self.s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = self.s.execute(stmt.order_by(CommandeFournisseurModel.cree_le.desc(), CommandeFournisseurModel.id_commande)
                              .offset((page - 1) * page_size).limit(page_size)).all()
        return {"items": [{"id_commande": order.id_commande, "reference": order.reference,
                           "statut": order.statut, "mode_approvisionnement": order.mode_approvisionnement,
                           "fournisseur_id": supplier.id_fournisseur, "fournisseur": supplier.nom,
                           "total": order.total, "devise": order.devise, "revision": order.revision}
                          for order, supplier in rows], "total": total, "page": page, "page_size": page_size}

    def rattacher(self, *, organisation_id, site_id, dossier_id, commande_id,
                  acteur_id, cle_idempotence=None):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        validate_open_dossier(dossier.statut)
        if cle_idempotence:
            previous = self.s.scalar(select(DossierImportCommandeModel).where(
                DossierImportCommandeModel.organisation_id == organisation_id,
                DossierImportCommandeModel.cle_idempotence == cle_idempotence,
            ))
            if previous:
                if previous.dossier_id != dossier_id or previous.commande_id != commande_id:
                    raise ImportDossierError("IDEMPOTENCY_CONFLICT", "Cette clé d'idempotence a déjà servi à une autre opération.")
                return self.detail(organisation_id, site_id, dossier_id)
        order = self.s.scalar(select(CommandeFournisseurModel).where(
            CommandeFournisseurModel.id_commande == commande_id,
            CommandeFournisseurModel.organisation_id == organisation_id,
        ).with_for_update())
        if order is None:
            raise LookupError("Commande fournisseur introuvable dans cette organisation.")
        validate_order_attachment(
            order_mode=order.mode_approvisionnement, order_status=order.statut,
            order_org=order.organisation_id, order_site=order.site_id,
            dossier_org=organisation_id, dossier_site=site_id,
        )
        elsewhere = self.s.scalar(select(DossierImportCommandeModel).where(
            DossierImportCommandeModel.organisation_id == organisation_id,
            DossierImportCommandeModel.commande_id == commande_id,
            DossierImportCommandeModel.actif.is_(True),
            DossierImportCommandeModel.dossier_id != dossier_id,
        ).with_for_update())
        if elsewhere:
            raise ValueError("Cette commande est déjà rattachée à un autre dossier d'importation actif.")
        link = self.s.scalar(select(DossierImportCommandeModel).where(
            DossierImportCommandeModel.organisation_id == organisation_id,
            DossierImportCommandeModel.dossier_id == dossier_id,
            DossierImportCommandeModel.commande_id == commande_id,
        ).with_for_update())
        if link is not None and link.actif:
            if cle_idempotence and not link.cle_idempotence:
                link.cle_idempotence = cle_idempotence
                self.s.flush()
            return self.detail(organisation_id, site_id, dossier_id)
        if link is None:
            link = DossierImportCommandeModel(
                organisation_id=organisation_id, site_id=site_id, dossier_id=dossier_id,
                commande_id=commande_id, ajoute_par=acteur_id,
                cle_idempotence=cle_idempotence, actif=True,
            )
            self.s.add(link)
            action = "COMMANDE_RATTACHEE"
            before = None
        else:
            before = {"actif": False, "retire_par": link.retire_par,
                      "retire_le": link.retire_le, "motif_retrait": link.motif_retrait}
            link.actif = True
            link.ajoute_par = acteur_id
            link.ajoute_le = datetime.now(timezone.utc)
            link.cle_idempotence = cle_idempotence
            link.retire_par = link.retire_le = link.motif_retrait = None
            action = "COMMANDE_RATTACHEE"
        dossier.revision += 1
        self.s.flush()
        self._event(dossier, action, acteur_id, before,
                    {"commande_id": commande_id, "fournisseur_id": order.fournisseur_id,
                     "association_id": link.id_liaison, "actif": True}, key=cle_idempotence)
        return self.detail(organisation_id, site_id, dossier_id)

    def retirer(self, *, organisation_id, site_id, dossier_id, liaison_id,
                acteur_id, motif: str, revision_attendue: int):
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True)
        validate_open_dossier(dossier.statut)
        if dossier.revision != revision_attendue:
            raise ImportDossierError("REVISION_CONFLICT", "Le dossier a été modifié. Actualisez-le avant de réessayer.")
        reason = " ".join((motif or "").split())
        if not reason or len(reason) > 1000:
            raise ValueError("Le motif de retrait est obligatoire (1 à 1 000 caractères).")
        link = self.s.scalar(select(DossierImportCommandeModel).where(
            DossierImportCommandeModel.id_liaison == liaison_id,
            DossierImportCommandeModel.organisation_id == organisation_id,
            DossierImportCommandeModel.dossier_id == dossier_id,
            DossierImportCommandeModel.site_id == site_id,
        ).with_for_update())
        if link is None:
            raise LookupError("Rattachement de commande introuvable dans ce dossier.")
        if not link.actif:
            return self.detail(organisation_id, site_id, dossier_id)
        expedition_exists = self.s.scalar(select(AffectationExpeditionModel.id_affectation).where(
            AffectationExpeditionModel.organisation_id == organisation_id,
            AffectationExpeditionModel.site_id == site_id,
            AffectationExpeditionModel.dossier_id == dossier_id,
            AffectationExpeditionModel.dossier_liaison_id == link.id_liaison,
        ).limit(1))
        if expedition_exists:
            raise ValueError("Ce rattachement est utilisé par une expédition. Conservez-le pour préserver la traçabilité logistique.")
        before = {"commande_id": link.commande_id, "actif": True}
        link.actif = False
        link.retire_par = acteur_id
        link.retire_le = datetime.now(timezone.utc)
        link.motif_retrait = reason
        dossier.revision += 1
        self.s.flush()
        self._event(dossier, "COMMANDE_RETIRE", acteur_id, before,
                    {"commande_id": link.commande_id, "actif": False, "motif": reason,
                     "revision": dossier.revision})
        return self.detail(organisation_id, site_id, dossier_id)
