"""Authenticated HTTP boundary for P7 supplier receptions."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from neosys_pharma.application.reception_service import ContexteReception, ReceptionError, ReceptionService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.application.stock_service import StockService
from neosys_pharma.domain.stock import ConflitStock
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/p7/organisations/{organisation_id}", tags=["P7 réceptions"])


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AllocationInput(StrictInput):
    emplacement_id: UUID
    quantite_payante_commande: int = Field(strict=True, ge=0, le=2_000_000_000)
    quantite_gratuite_commande: int = Field(strict=True, ge=0, le=2_000_000_000)
    numero: str | None = Field(default=None, min_length=1, max_length=100)
    peremption: date | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)


class LignePreparationInput(StrictInput):
    ligne_commande_id: UUID
    livree_payante: int = Field(default=0, strict=True, ge=0, le=2_000_000_000)
    livree_gratuite: int = Field(default=0, strict=True, ge=0, le=2_000_000_000)
    acceptee_payante: int = Field(default=0, strict=True, ge=0, le=2_000_000_000)
    acceptee_gratuite: int = Field(default=0, strict=True, ge=0, le=2_000_000_000)
    refusee_payante: int = Field(default=0, strict=True, ge=0, le=2_000_000_000)
    refusee_gratuite: int = Field(default=0, strict=True, ge=0, le=2_000_000_000)
    excedent: int = Field(default=0, strict=True, ge=0, le=2_000_000_000)
    justification_ecart: str | None = Field(default=None, max_length=2000)
    facteur_numerateur: int = Field(default=1, strict=True, gt=0, le=1)
    facteur_denominateur: int = Field(default=1, strict=True, gt=0, le=1)
    lots: list[AllocationInput] = Field(default_factory=list, max_length=100)
    observation_fournisseur: dict[str, Any] | None = None


class PreparationInput(StrictInput):
    commande_id: UUID
    cle_idempotence: UUID
    reference: str = Field(min_length=1, max_length=80)
    lignes: list[LignePreparationInput] = Field(min_length=1, max_length=200)


class ConfirmerInput(StrictInput):
    cle_idempotence: UUID
    revision: int = Field(strict=True, ge=1, le=2_000_000_000)
    rapprochements: dict[UUID, str] = Field(default_factory=dict)


class ModifierBrouillonInput(StrictInput):
    cle_idempotence: UUID
    revision: int = Field(strict=True, ge=1, le=2_000_000_000)
    observations: dict[UUID, dict[str, Any]] = Field(min_length=1, max_length=200)


class AbandonnerInput(StrictInput):
    cle_idempotence: UUID
    revision: int = Field(strict=True, ge=1, le=2_000_000_000)
    motif: str = Field(min_length=1, max_length=2000)


class ReceptionServiceDependency:
    def __call__(self, organisation_id: UUID, request: Request,
                 user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)) -> ReceptionService:
        if organisation_id != user.organisation_id:
            raise HTTPException(403, detail={"code": "PERMISSION_REFUSEE", "message": "Organisation non autorisée."})
        try:
            site_id = UUID(request.headers.get("X-Site-ID", ""))
        except (TypeError, ValueError) as exc:
            raise HTTPException(403, detail={"code": "PERMISSION_REFUSEE", "message": "Sélectionnez un site autorisé."}) from exc
        repo = SqlAlchemySecuriteRepository(session)
        site = repo.site(site_id)
        if not site or site.organisation_id != organisation_id or not site.actif:
            raise HTTPException(403, detail={"code": "PERMISSION_REFUSEE", "message": "Site non autorisé."})
        security = SecuriteService(repo)

        def authorize(permission: str, scoped_site: UUID, location_id: UUID | None = None):
            if scoped_site != site_id or not security.autorise(
                user.id_utilisateur, scoped_site, permission, jour_courant(), location_id
            ):
                raise PermissionError("Votre affectation active ne permet pas cette opération.")

        stock = StockService(session, organisation_id, user.id_utilisateur, authorize, jour=jour_courant())
        context = ContexteReception(organisation_id, site_id, user.id_utilisateur,
                                    request.headers.get("X-Correlation-ID"))
        return ReceptionService(session, stock, context, authorize)


service_dep = ReceptionServiceDependency()


def _execute(action):
    try:
        return jsonable_encoder(action())
    except ReceptionError as exc:
        status_code = 404 if exc.code == "RECEPTION_INTROUVABLE" else 403 if exc.code == "PERMISSION_REFUSEE" else 409
        raise HTTPException(status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    except PermissionError as exc:
        raise HTTPException(403, detail={"code": "PERMISSION_REFUSEE", "message": str(exc)}) from exc
    except ConflitStock as exc:
        raise HTTPException(409, detail={"code": "CLE_IDEMPOTENCE_CONFLIT", "message": "La clé d’idempotence est déjà utilisée."}) from exc
    except SQLAlchemyError as exc:
        logger.exception("Erreur SQL pendant une opération P7")
        raise HTTPException(500, detail={"code": "ECHEC_TRANSACTION", "message": "L’opération de réception n’a pas abouti."}) from exc
    except Exception as exc:
        logger.exception("Erreur inattendue pendant une opération P7")
        raise HTTPException(500, detail={"code": "ECHEC_TRANSACTION", "message": "L’opération de réception n’a pas abouti."}) from exc


@router.get("/receptions/commandes")
def lister_commandes(organisation_id: UUID, q: str | None = Query(default=None, max_length=100),
                     limit: int = Query(default=50, ge=1, le=100), service: ReceptionService = Depends(service_dep)):
    return _execute(lambda: service.lister_commandes(q=q, limit=limit))


@router.get("/commandes/{commande_id}/avancement-reception")
def avancement(organisation_id: UUID, commande_id: UUID, service: ReceptionService = Depends(service_dep)):
    return _execute(lambda: service.avancement(commande_id))


@router.post("/receptions", status_code=status.HTTP_201_CREATED)
def preparer(organisation_id: UUID, data: PreparationInput, request: Request,
             service: ReceptionService = Depends(service_dep)):
    return _execute(lambda: service.preparer(
        commande_id=data.commande_id, key=data.cle_idempotence, reference=data.reference,
        lignes=[line.model_dump() for line in data.lignes],
    ))


@router.get("/receptions")
def lister(organisation_id: UUID, commande_id: UUID | None = None,
           limit: int = Query(default=50, ge=1, le=100), service: ReceptionService = Depends(service_dep)):
    return _execute(lambda: service.lister(commande_id=commande_id, limit=limit))


@router.get("/receptions/{bon_id}")
def consulter(organisation_id: UUID, bon_id: UUID, service: ReceptionService = Depends(service_dep)):
    return _execute(lambda: service.consulter(bon_id))


@router.post("/receptions/{bon_id}/confirmer")
def confirmer(organisation_id: UUID, bon_id: UUID, data: ConfirmerInput,
              service: ReceptionService = Depends(service_dep)):
    return _execute(lambda: service.confirmer(bon_id=bon_id, key=data.cle_idempotence, revision=data.revision, rapprochements={str(k): v for k,v in data.rapprochements.items()}))


@router.put("/receptions/{bon_id}/brouillon")
def modifier_brouillon(organisation_id: UUID, bon_id: UUID, data: ModifierBrouillonInput,
                       service: ReceptionService = Depends(service_dep)):
    return _execute(lambda: service.modifier_observations(bon_id=bon_id, key=data.cle_idempotence,
                    revision=data.revision, observations={str(k): v for k,v in data.observations.items()}))


@router.post("/receptions/{bon_id}/abandonner")
def abandonner(organisation_id: UUID, bon_id: UUID, data: AbandonnerInput,
               service: ReceptionService = Depends(service_dep)):
    return _execute(lambda: service.abandonner(
        bon_id=bon_id, key=data.cle_idempotence, revision=data.revision, motif=data.motif
    ))
