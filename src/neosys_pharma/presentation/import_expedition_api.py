"""API P8 de suivi des expéditions, bornée au dossier/site courant."""
from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from neosys_pharma.application.import_dossier_service import ImportDossierError
from neosys_pharma.application.import_expedition_service import ImportExpeditionService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant

router = APIRouter(
    prefix="/api/importations/organisations/{organisation_id}/dossiers/{dossier_id}/expeditions",
    tags=["P8 expéditions d'importation"],
)


def guard(permission: str):
    async def verifier(organisation_id: UUID, request: Request,
                       user=Depends(utilisateur_courant),
                       session: Session = Depends(get_db_session)):
        if organisation_id != user.organisation_id:
            raise HTTPException(403, "Organisation non autorisée.")
        try:
            site_id = UUID(request.headers.get("X-Site-ID", ""))
        except ValueError as exc:
            raise HTTPException(403, "Sélectionnez un site autorisé.") from exc
        repo = SqlAlchemySecuriteRepository(session)
        site = repo.site(site_id)
        if not site or site.organisation_id != organisation_id or not SecuriteService(repo).autorise(
            user.id_utilisateur, site_id, permission, jour_courant(),
        ):
            raise HTTPException(403, "Votre affectation active ne permet pas cette opération.")
        request.state.p8_site_id = site_id
        request.state.p8_user_id = user.id_utilisateur
    return verifier


class Input(BaseModel):
    model_config = {"str_strip_whitespace": True}


class ExpeditionCreate(Input):
    reference: str = Field(min_length=1, max_length=80)
    mode_transport: Literal["AERIEN", "MARITIME"]
    transporteur: str = Field(min_length=1, max_length=200)
    reference_transport: str | None = Field(default=None, max_length=200)
    origine: str | None = Field(default=None, max_length=200)
    destination: str | None = Field(default=None, max_length=200)
    date_depart_prevue: date | None = None
    date_arrivee_prevue: date | None = None


class ExpeditionUpdate(Input):
    revision: int = Field(ge=1)
    reference: str | None = Field(default=None, min_length=1, max_length=80)
    mode_transport: Literal["AERIEN", "MARITIME"] | None = None
    transporteur: str | None = Field(default=None, min_length=1, max_length=200)
    reference_transport: str | None = Field(default=None, max_length=200)
    origine: str | None = Field(default=None, max_length=200)
    destination: str | None = Field(default=None, max_length=200)
    date_depart_prevue: date | None = None
    date_arrivee_prevue: date | None = None


class StatusInput(Input):
    revision: int = Field(ge=1)
    statut: Literal["EXPEDIEE", "EN_TRANSIT", "ARRIVEE", "CLOTURE", "ANNULEE"]
    motif: str | None = Field(default=None, max_length=1000)


class AffectationCreate(Input):
    dossier_liaison_id: UUID
    commande_id: UUID
    ligne_commande_id: UUID
    quantite_payante: int = Field(ge=0)
    quantite_gratuite: int = Field(ge=0)


class AffectationUpdate(Input):
    revision: int = Field(ge=1)
    quantite_payante: int = Field(ge=0)
    quantite_gratuite: int = Field(ge=0)


def run(action, session: Session, *, commit=False):
    try:
        result = action()
        if commit:
            session.commit()
        return jsonable_encoder(result)
    except ImportDossierError as exc:
        session.rollback()
        raise HTTPException(409, {"code": exc.code, "message": str(exc)}) from exc
    except LookupError as exc:
        session.rollback()
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        session.rollback()
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        session.rollback()
        raise HTTPException(409, str(exc)) from exc
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "Cette référence ou cette affectation existe déjà, ou ne respecte plus le périmètre du dossier.") from exc
    except Exception:
        session.rollback()
        raise


@router.get("", dependencies=[Depends(guard("expedition_import.consulter"))])
def lister(organisation_id: UUID, dossier_id: UUID, request: Request,
           session: Session = Depends(get_db_session)):
    return run(lambda: ImportExpeditionService(session).lister(
        organisation_id=organisation_id, site_id=request.state.p8_site_id, dossier_id=dossier_id,
    ), session)


@router.post("", status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(guard("expedition_import.gerer"))])
def creer(organisation_id: UUID, dossier_id: UUID, data: ExpeditionCreate,
          request: Request, session: Session = Depends(get_db_session),
          idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: ImportExpeditionService(session).creer(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, acteur_id=request.state.p8_user_id,
        reference=data.reference, mode_transport=data.mode_transport, transporteur=data.transporteur,
        reference_transport=data.reference_transport, origine=data.origine, destination=data.destination,
        date_depart_prevue=data.date_depart_prevue, date_arrivee_prevue=data.date_arrivee_prevue,
        cle_idempotence=idempotency_key,
    ), session, commit=True)


@router.get("/{expedition_id}/lignes-disponibles", dependencies=[Depends(guard("expedition_import.consulter"))])
def lignes_disponibles(organisation_id: UUID, dossier_id: UUID, expedition_id: UUID,
                       request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: ImportExpeditionService(session).lignes_disponibles(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, expedition_id=expedition_id,
    ), session)


@router.get("/{expedition_id}", dependencies=[Depends(guard("expedition_import.consulter"))])
def detail(organisation_id: UUID, dossier_id: UUID, expedition_id: UUID,
           request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: ImportExpeditionService(session).detail(
        organisation_id, request.state.p8_site_id, dossier_id, expedition_id,
    ), session)


@router.patch("/{expedition_id}", dependencies=[Depends(guard("expedition_import.gerer"))])
def modifier(organisation_id: UUID, dossier_id: UUID, expedition_id: UUID,
             data: ExpeditionUpdate, request: Request,
             session: Session = Depends(get_db_session)):
    fields = set(data.model_fields_set) - {"revision"}
    changes = {field: getattr(data, field) for field in fields}
    return run(lambda: ImportExpeditionService(session).modifier(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, expedition_id=expedition_id,
        acteur_id=request.state.p8_user_id, revision_attendue=data.revision, champs=changes,
    ), session, commit=True)


@router.post("/{expedition_id}/statut", dependencies=[Depends(guard("expedition_import.statut.modifier"))])
def changer_statut(organisation_id: UUID, dossier_id: UUID, expedition_id: UUID,
                   data: StatusInput, request: Request,
                   session: Session = Depends(get_db_session)):
    return run(lambda: ImportExpeditionService(session).changer_statut(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, expedition_id=expedition_id,
        acteur_id=request.state.p8_user_id, statut_cible=data.statut,
        revision_attendue=data.revision, motif=data.motif,
    ), session, commit=True)


@router.post("/{expedition_id}/affectations", status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(guard("expedition_import.gerer"))])
def affecter(organisation_id: UUID, dossier_id: UUID, expedition_id: UUID,
             data: AffectationCreate, request: Request,
             session: Session = Depends(get_db_session),
             idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: ImportExpeditionService(session).affecter(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, expedition_id=expedition_id,
        dossier_liaison_id=data.dossier_liaison_id, commande_id=data.commande_id,
        ligne_commande_id=data.ligne_commande_id, quantite_payante=data.quantite_payante,
        quantite_gratuite=data.quantite_gratuite, acteur_id=request.state.p8_user_id,
        cle_idempotence=idempotency_key,
    ), session, commit=True)


@router.patch("/{expedition_id}/affectations/{affectation_id}",
              dependencies=[Depends(guard("expedition_import.gerer"))])
def modifier_affectation(organisation_id: UUID, dossier_id: UUID, expedition_id: UUID,
                         affectation_id: UUID, data: AffectationUpdate, request: Request,
                         session: Session = Depends(get_db_session)):
    return run(lambda: ImportExpeditionService(session).modifier_affectation(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, expedition_id=expedition_id, affectation_id=affectation_id,
        acteur_id=request.state.p8_user_id, revision_attendue=data.revision,
        quantite_payante=data.quantite_payante, quantite_gratuite=data.quantite_gratuite,
    ), session, commit=True)
