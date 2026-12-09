"""API L10. Toutes les mutations exigent une session CSRF et une permission de site."""
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from neosys_pharma.application.approvisionnement_fournisseur_service import (
    ApprovisionnementError, ApprovisionnementFournisseurService,
)
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.organisation_models import SiteModel
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant

router = APIRouter(prefix="/api/fournisseurs/organisations/{organisation_id}/approvisionnement", tags=["L10 approvisionnement fournisseur"])


def guard(permission):
    def verifier(organisation_id: UUID, request: Request, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
        if organisation_id != user.organisation_id:
            raise HTTPException(403, detail={"code": "ORGANISATION_INTERDITE", "message": "Organisation non autorisée."})
        try:
            site_id = UUID(request.headers.get("X-Site-ID", ""))
        except ValueError as exc:
            raise HTTPException(403, detail={"code": "SITE_REQUIS", "message": "Sélectionnez un site autorisé."}) from exc
        security = SecuriteService(SqlAlchemySecuriteRepository(session))
        site = session.get(SiteModel, site_id)
        if not site or site.organisation_id != organisation_id or not site.actif or not security.autorise(user.id_utilisateur, site_id, permission, jour_courant()):
            raise HTTPException(403, detail={"code": "PERMISSION_REFUSEE", "message": "Votre affectation active ne permet pas cette opération."})
        request.state.l10_user_id = user.id_utilisateur
        request.state.l10_site_id = site_id
        request.state.l10_price_override = security.autorise(user.id_utilisateur, site_id, "commande_fournisseur.prix_deroger", jour_courant())
        request.state.l10_mode_allowed = security.autorise(user.id_utilisateur, site_id, "commande_fournisseur.mode_approvisionnement.modifier", jour_courant())
    return verifier


def service_dep(organisation_id: UUID, request: Request, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    if organisation_id != user.organisation_id:
        raise HTTPException(403, detail={"code": "ORGANISATION_INTERDITE", "message": "Organisation non autorisée."})
    try:
        site_id = UUID(request.headers.get("X-Site-ID", ""))
    except ValueError as exc:
        raise HTTPException(403, detail={"code": "SITE_REQUIS", "message": "Sélectionnez un site autorisé."}) from exc
    site = session.get(SiteModel, site_id)
    if not site or site.organisation_id != organisation_id or not site.actif:
        raise HTTPException(403, detail={"code": "SITE_HORS_PERIMETRE", "message": "Site non autorisé."})
    request.state.l10_user_id = user.id_utilisateur
    request.state.l10_site_id = site_id
    return ApprovisionnementFournisseurService(session, organisation_id, site_id, user.id_utilisateur)


def execute(action):
    try:
        return jsonable_encoder(action())
    except ApprovisionnementError as exc:
        code = 404 if exc.code.endswith("INTROUVABLE") else 403 if "PERMISSION" in exc.code or "HORS_PERIMETRE" in exc.code else 409 if "CONFLIT" in exc.code or "REVISION" in exc.code or "QUOTA" in exc.code or "TRANSITION" in exc.code else 422
        raise HTTPException(code, detail={"code": exc.code, "message": str(exc)}) from exc


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ConsultationInput(StrictInput):
    reference: str = Field(min_length=1, max_length=80)
    date_limite_reponse: date | None = None
    devise_souhaitee: str | None = Field(default=None, min_length=3, max_length=3)
    mode_approvisionnement: Literal["LOCAL", "IMPORTATION"] = "LOCAL"


class ConsultationLineInput(StrictInput):
    produit_id: UUID
    conditionnement_id: UUID
    quantite_demandee_payante: int = Field(ge=1, le=1_000_000)


class SuppliersInput(StrictInput):
    fournisseur_ids: list[UUID] = Field(min_length=1, max_length=100)


class ProformaLineInput(StrictInput):
    ligne_consultation_id: UUID
    cip_fournisseur: str | None = Field(default=None, max_length=100)
    reference_fournisseur: str | None = Field(default=None, max_length=200)
    designation_fournisseur: str | None = Field(default=None, max_length=300)
    conditionnement_fournisseur: str | None = Field(default=None, max_length=200)
    quantite_payante_proposee: int = Field(ge=0, le=1_000_000)
    quantite_gratuite_proposee: int = Field(default=0, ge=0, le=1_000_000)
    prix_unitaire: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    observations: str | None = Field(default=None, max_length=2000)
    justification: str | None = Field(default=None, max_length=2000)


class ProformaInput(StrictInput):
    reference_document: str | None = Field(default=None, max_length=200)
    date_document: date | None = None
    valide_jusquau: date | None = None
    devise: str = Field(min_length=3, max_length=3)
    base_prix: Literal["HT", "TTC", "NON_PRECISEE"]
    justification_base_non_precisee: str | None = Field(default=None, max_length=2000)
    revision_attendue: int | None = Field(default=None, ge=1)
    lignes: list[ProformaLineInput] = Field(min_length=1, max_length=200)


class DepositInput(StrictInput):
    revision_attendue: int = Field(ge=1)


class DecisionLineInput(StrictInput):
    ligne_proforma_id: UUID
    quantite_payante_acceptee: int = Field(ge=0, le=1_000_000)
    quantite_gratuite_acceptee: int = Field(default=0, ge=0, le=1_000_000)
    justification: str | None = Field(default=None, max_length=2000)


class DecisionInput(StrictInput):
    revision_attendue: int = Field(ge=1)
    resultat: Literal["ACCEPTEE", "ACCEPTEE_PARTIELLEMENT", "REFUSEE"]
    justification: str | None = Field(default=None, max_length=2000)
    justification_base_non_precisee: str | None = Field(default=None, max_length=2000)
    lignes: list[DecisionLineInput] = Field(default_factory=list, max_length=200)


class SoldeNonProposeInput(StrictInput):
    action: Literal["ANNULER", "COMMANDER_AILLEURS"]
    version_id: UUID
    ligne_proforma_id: UUID
    quantite: int = Field(ge=1, le=1_000_000)
    motif: str = Field(min_length=1, max_length=2000)
    fournisseur_id: UUID | None = None
    devise_souhaitee: str | None = Field(default=None, min_length=3, max_length=3)


@router.get("/catalogue", dependencies=[Depends(guard("consultation_prix.consulter"))])
def catalogue(organisation_id: UUID, q: str = Query(default="", max_length=120), limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.catalogue(q, limit, offset))


@router.get("/fournisseurs", dependencies=[Depends(guard("consultation_prix.consulter"))])
def fournisseurs(organisation_id: UUID, q: str = Query(default="", max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.fournisseurs(q))


@router.get("/devises", dependencies=[Depends(guard("consultation_prix.consulter"))])
def devises(organisation_id: UUID, service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(service.referentiel_devises)


@router.get("/consultations", dependencies=[Depends(guard("consultation_prix.consulter"))])
def consultations(organisation_id: UUID, q: str = Query(default="", max_length=100), limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.lister_consultations(q, limit, offset))


@router.post("/consultations", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("consultation_prix.gerer"))])
def creer_consultation(organisation_id: UUID, data: ConsultationInput, request: Request, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    if data.mode_approvisionnement == "IMPORTATION" and not getattr(request.state, "l10_mode_allowed", False):
        raise HTTPException(403, detail={"code": "MODE_APPROVISIONNEMENT_INTERDIT", "message": "La permission de choix du mode d’approvisionnement est requise."})
    return execute(lambda: service.creer_consultation(data.model_dump(), key))


@router.post("/consultations/{consultation_id}/lignes", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("consultation_prix.gerer"))])
def ajouter_ligne(organisation_id: UUID, consultation_id: UUID, data: ConsultationLineInput, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.ajouter_ligne(consultation_id, data.model_dump(), key))


@router.post("/consultations/{consultation_id}/fournisseurs", dependencies=[Depends(guard("demande_fournisseur.gerer"))])
def inviter_fournisseurs(organisation_id: UUID, consultation_id: UUID, data: SuppliersInput, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.inviter_fournisseurs(consultation_id, data.fournisseur_ids, key))


@router.post("/consultations/{consultation_id}/transmettre", dependencies=[Depends(guard("consultation_prix.transmettre"))])
def transmettre(organisation_id: UUID, consultation_id: UUID, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.transmettre(consultation_id, key))


@router.post("/commandes/{commande_id}/demande-prix/{consultation_id}", dependencies=[Depends(guard("consultation_prix.gerer")), Depends(guard("commande_fournisseur.preparer"))])
def lier_commande_demande_prix(organisation_id: UUID, commande_id: UUID, consultation_id: UUID, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.lier_commande_demande_prix(commande_id, consultation_id, key))


@router.post("/lignes-consultation/{line_id}/solde-non-propose", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("proforma_fournisseur.accepter"))])
def traiter_solde_non_propose(organisation_id: UUID, line_id: UUID, data: SoldeNonProposeInput, request: Request, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep), session: Session = Depends(get_db_session)):
    if data.action == "COMMANDER_AILLEURS":
        security = SecuriteService(SqlAlchemySecuriteRepository(session))
        for permission in ("demande_fournisseur.gerer", "consultation_prix.transmettre"):
            if not security.autorise(request.state.l10_user_id, request.state.l10_site_id, permission, jour_courant()):
                raise HTTPException(403, detail={"code": "PERMISSION_REFUSEE", "message": "La réaffectation exige les droits de gestion et de transmission d’une demande fournisseur."})
    return execute(lambda: service.traiter_solde_non_propose(line_id, data.model_dump(), key))


@router.get("/demandes", dependencies=[Depends(guard("demande_fournisseur.consulter"))])
def demandes(organisation_id: UUID, limit: int = Query(default=100, ge=1, le=200), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.lister_demandes(limit))


@router.post("/demandes/{demande_id}/proformas", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("proforma_fournisseur.saisir"))])
def enregistrer_proforma(organisation_id: UUID, demande_id: UUID, data: ProformaInput, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.enregistrer_proforma(demande_id, data.model_dump(), key))


@router.post("/proformas/{version_id}/deposer", dependencies=[Depends(guard("proforma_fournisseur.deposer"))])
def deposer_proforma(organisation_id: UUID, version_id: UUID, data: DepositInput, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.deposer_proforma(version_id, data.revision_attendue, key))


@router.get("/proformas/{version_id}", dependencies=[Depends(guard("proforma_fournisseur.consulter"))])
def consulter_proforma(organisation_id: UUID, version_id: UUID, service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service._detail_version(version_id))


@router.post("/proformas/{version_id}/decision", dependencies=[Depends(guard("proforma_fournisseur.consulter"))])
def decider_proforma(organisation_id: UUID, version_id: UUID, data: DecisionInput, request: Request, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep), session: Session = Depends(get_db_session)):
    permission = "proforma_fournisseur.refuser" if data.resultat == "REFUSEE" else "proforma_fournisseur.accepter"
    repo = SqlAlchemySecuriteRepository(session)
    if not SecuriteService(repo).autorise(request.state.l10_user_id, request.state.l10_site_id, permission, jour_courant()):
        raise HTTPException(403, detail={"code": "PERMISSION_REFUSEE", "message": "La permission requise pour cette décision est absente."})
    if any(x.quantite_gratuite_acceptee and not x.quantite_payante_acceptee for x in data.lignes):
        if not SecuriteService(repo).autorise(request.state.l10_user_id, request.state.l10_site_id, "proforma_fournisseur.accepter_gratuite_sans_achat", jour_courant()):
            raise HTTPException(403, detail={"code": "PERMISSION_REFUSEE", "message": "L'acceptation gratuite sans achat exige une habilitation spécifique."})
    return execute(lambda: service.decider_proforma(version_id, data.model_dump(), key))


@router.post("/decisions/{decision_id}/convertir", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("proforma_fournisseur.convertir"))])
def convertir(organisation_id: UUID, decision_id: UUID, request: Request, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    return execute(lambda: service.convertir_en_commande(decision_id, key, derogation_autorisee=request.state.l10_price_override))


@router.post("/proformas/{version_id}/pieces", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("proforma_fournisseur.saisir"))])
async def ajouter_piece(organisation_id: UUID, version_id: UUID, request: Request, key: str = Header(alias="Idempotency-Key", min_length=1, max_length=120), service: ApprovisionnementFournisseurService = Depends(service_dep)):
    chunks = []; size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > 20 * 1024 * 1024:
            raise HTTPException(413, detail={"code": "JUSTIFICATIF_TROP_VOLUMINEUX", "message": "Le justificatif dépasse 20 Mo."})
        chunks.append(chunk)
    content = b"".join(chunks)
    return execute(lambda: service.ajouter_piece(version_id, content, request.headers.get("Content-Type", "").split(";")[0], key))


@router.get("/pieces/{piece_id}", dependencies=[Depends(guard("proforma_fournisseur.consulter"))])
def telecharger_piece(organisation_id: UUID, piece_id: UUID, service: ApprovisionnementFournisseurService = Depends(service_dep)):
    try:
        content, media_type = service.telecharger_piece(piece_id)
    except ApprovisionnementError as exc:
        code = 404 if "INTROUVABLE" in exc.code else 403 if "PERMISSION" in exc.code else 409
        raise HTTPException(code, detail={"code": exc.code, "message": str(exc)}) from exc
    return Response(content, media_type=media_type, headers={"Content-Disposition": "attachment; filename=justificatif"})
