"""API P8 des dossiers d'importation, bornée à l'organisation et au site courant."""
from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from neosys_pharma.application.import_dossier_service import ImportDossierError, ImportDossierService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant

router = APIRouter(
    prefix="/api/importations/organisations/{organisation_id}/dossiers",
    tags=["P8 dossiers d'importation"],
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
        request.state.p8_user_id = user.id_utilisateur
        request.state.p8_site_id = site_id
    return verifier


class Input(BaseModel):
    model_config = {"str_strip_whitespace": True}


class DossierCreate(Input):
    libelle: str = Field(min_length=1, max_length=200)
    date_depart_prevue: date | None = None
    date_arrivee_prevue: date | None = None


class DossierUpdate(Input):
    revision: int = Field(ge=1)
    libelle: str | None = Field(default=None, min_length=1, max_length=200)
    date_depart_prevue: date | None = None
    date_arrivee_prevue: date | None = None


class StatusInput(Input):
    revision: int = Field(ge=1)
    statut: Literal["OUVERT", "CLOTURE", "ANNULE"]


class AttachInput(Input):
    commande_id: UUID


class WithdrawInput(Input):
    revision: int = Field(ge=1)
    motif: str = Field(min_length=1, max_length=1000)


def run(action, session: Session, *, commit=False):
    try:
        result = action()
        if commit:
            session.commit()
        return jsonable_encoder(result)
    except ImportDossierError as exc:
        session.rollback()
        code = 409
        if exc.code in {"REVISION_CONFLICT", "IDEMPOTENCY_CONFLICT"}:
            code = 409
        raise HTTPException(code, {"code": exc.code, "message": str(exc)}) from exc
    except LookupError as exc:
        session.rollback()
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        session.rollback()
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        session.rollback()
        raise HTTPException(409, str(exc)) from exc
    except Exception:
        session.rollback()
        raise


@router.get("", dependencies=[Depends(guard("dossier_import.consulter"))])
def lister(organisation_id: UUID, request: Request,
           statut: Literal["BROUILLON", "OUVERT", "CLOTURE", "ANNULE"] | None = None,
           q: str | None = Query(default=None, max_length=120),
           page: int = Query(default=1, ge=1),
           page_size: int = Query(default=25, ge=1, le=100),
           session: Session = Depends(get_db_session)):
    return run(lambda: ImportDossierService(session).lister(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        statut=statut, q=q, page=page, page_size=page_size,
    ), session)


@router.get("/commandes-disponibles", dependencies=[Depends(guard("dossier_import.consulter"))])
def commandes_disponibles(organisation_id: UUID, request: Request,
                          q: str | None = Query(default=None, max_length=120),
                          page: int = Query(default=1, ge=1),
                          page_size: int = Query(default=25, ge=1, le=100),
                          session: Session = Depends(get_db_session)):
    return run(lambda: ImportDossierService(session).commandes_disponibles(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        q=q, page=page, page_size=page_size,
    ), session)


@router.post("", status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(guard("dossier_import.gerer"))])
def creer(organisation_id: UUID, data: DossierCreate, request: Request,
          session: Session = Depends(get_db_session)):
    return run(lambda: ImportDossierService(session).creer(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        libelle=data.libelle, date_depart_prevue=data.date_depart_prevue,
        date_arrivee_prevue=data.date_arrivee_prevue,
        acteur_id=request.state.p8_user_id,
    ), session, commit=True)


@router.get("/{dossier_id}", dependencies=[Depends(guard("dossier_import.consulter"))])
def detail(organisation_id: UUID, dossier_id: UUID, request: Request,
           session: Session = Depends(get_db_session)):
    return run(lambda: ImportDossierService(session).detail(
        organisation_id, request.state.p8_site_id, dossier_id,
    ), session)


@router.patch("/{dossier_id}", dependencies=[Depends(guard("dossier_import.gerer"))])
def modifier(organisation_id: UUID, dossier_id: UUID, data: DossierUpdate,
             request: Request, session: Session = Depends(get_db_session)):
    provided = set(data.model_fields_set) - {"revision"}
    return run(lambda: ImportDossierService(session).modifier(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, acteur_id=request.state.p8_user_id,
        revision_attendue=data.revision, champs_fournis=provided,
        libelle=data.libelle, date_depart_prevue=data.date_depart_prevue,
        date_arrivee_prevue=data.date_arrivee_prevue,
    ), session, commit=True)


@router.post("/{dossier_id}/statut", dependencies=[Depends(guard("dossier_import.statut.modifier"))])
def changer_statut(organisation_id: UUID, dossier_id: UUID, data: StatusInput,
                   request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: ImportDossierService(session).changer_statut(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, acteur_id=request.state.p8_user_id,
        statut_cible=data.statut, revision_attendue=data.revision,
    ), session, commit=True)


@router.post("/{dossier_id}/commandes", dependencies=[Depends(guard("dossier_import.commande.rattacher"))])
def rattacher(organisation_id: UUID, dossier_id: UUID, data: AttachInput,
              request: Request, session: Session = Depends(get_db_session),
              idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: ImportDossierService(session).rattacher(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, commande_id=data.commande_id,
        acteur_id=request.state.p8_user_id, cle_idempotence=idempotency_key,
    ), session, commit=True)


@router.post("/{dossier_id}/commandes/{liaison_id}/retirer",
             dependencies=[Depends(guard("dossier_import.commande.retirer"))])
def retirer(organisation_id: UUID, dossier_id: UUID, liaison_id: UUID,
           data: WithdrawInput, request: Request,
           session: Session = Depends(get_db_session)):
    return run(lambda: ImportDossierService(session).retirer(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, liaison_id=liaison_id,
        acteur_id=request.state.p8_user_id, motif=data.motif,
        revision_attendue=data.revision,
    ), session, commit=True)
