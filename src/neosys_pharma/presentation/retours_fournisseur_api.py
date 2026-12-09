"""Authenticated P7 supplier-return API."""
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from urllib.parse import quote
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from neosys_pharma.application.retour_fournisseur_service import RetourFournisseurError, RetourFournisseurService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.application.stock_service import StockService
from neosys_pharma.domain.stock import ConflitStock
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/p7/organisations/{organisation_id}/retours-fournisseur", tags=["P7 retours fournisseurs"])


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReturnLineInput(StrictInput):
    detail_reception_id: UUID
    quantite_payante: int = Field(default=0, strict=True, ge=0, le=1_000_000_000)
    quantite_gratuite: int = Field(default=0, strict=True, ge=0, le=1_000_000_000)
    motif: str
    motif_detail: str | None = Field(default=None, max_length=2000)


class ReturnCreateInput(StrictInput):
    commande_id: UUID
    reference: str = Field(min_length=1, max_length=80)
    cle_idempotence: UUID
    dossier_id: UUID | None = None
    motif_general: str | None = Field(default=None, max_length=2000)
    lignes: list[ReturnLineInput] = Field(min_length=1, max_length=200)


class ReturnTransitionInput(StrictInput):
    action: str
    revision: int = Field(strict=True, ge=1)
    cle_idempotence: UUID
    motif: str | None = Field(default=None, max_length=2000)


class ReturnSettlementInput(StrictInput):
    type_regularisation: str
    motif: str = Field(min_length=1, max_length=2000)
    cle_idempotence: UUID
    facture_id: UUID | None = None
    regularisation_origine_id: UUID | None = None
    reference_document: str | None = Field(default=None, max_length=160)
    montant: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=4)
    devise: str | None = Field(default=None, min_length=3, max_length=3)
    justificatif: dict[str, Any] | None = None


class ReturnSettlementAllocationInput(StrictInput):
    regularisation_id: UUID
    ligne_retour_id: UUID
    cle_idempotence: UUID
    motif: str = Field(min_length=1, max_length=2000)
    montant: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=4)
    devise: str | None = Field(default=None, min_length=3, max_length=3)
    quantite_payante: int | None = Field(default=None, strict=True, ge=0, le=1_000_000_000)
    quantite_gratuite: int | None = Field(default=None, strict=True, ge=0, le=1_000_000_000)
    facture_id: UUID | None = None
    justificatif_id: UUID | None = None
    reference_document: str | None = Field(default=None, max_length=160)
    chevauchement_justifie: bool = False


class ReturnSettlementAllocationCancelInput(StrictInput):
    cle_idempotence: UUID
    motif: str = Field(min_length=1, max_length=2000)


class ReturnServiceDependency:
    def __call__(self, organisation_id: UUID, request: Request,
                 user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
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
        def authorize(permission, scoped_site, location_id=None):
            if scoped_site != site_id or not security.autorise(user.id_utilisateur, scoped_site, permission, jour_courant(), location_id):
                raise PermissionError("Votre affectation active ne permet pas cette opération.")
        stock = StockService(session, organisation_id, user.id_utilisateur, authorize, jour=jour_courant())
        return RetourFournisseurService(session, stock, organisation_id, site_id, user.id_utilisateur, authorize)


service_dep = ReturnServiceDependency()


def _execute(action):
    try:
        return action()
    except RetourFournisseurError as exc:
        code = 404 if exc.code == "RETOUR_INTROUVABLE" else 403 if exc.code == "PERMISSION_REFUSEE" else 409
        raise HTTPException(code, detail={"code": exc.code, "message": str(exc)}) from exc
    except PermissionError as exc:
        raise HTTPException(403, detail={"code": "PERMISSION_REFUSEE", "message": str(exc)}) from exc
    except ConflitStock as exc:
        raise HTTPException(409, detail={"code": "CONFLIT_STOCK", "message": str(exc)}) from exc
    except (InvalidOperation, ValueError) as exc:
        raise HTTPException(422, detail={"code": "DONNEE_INVALIDE", "message": str(exc)}) from exc
    except SQLAlchemyError as exc:
        logger.exception("Erreur SQL pendant une opération de retour P7")
        raise HTTPException(500, detail={"code": "ECHEC_TRANSACTION", "message": "L'opération n'a pas abouti."}) from exc


@router.get("")
def lister(limit: int = Query(default=50, ge=1, le=100), service=Depends(service_dep)):
    return _execute(lambda: service.lister(limit))


@router.get("/sources")
def sources(commande_id: UUID | None = None, service=Depends(service_dep)):
    return _execute(lambda: service.sources(commande_id))


@router.post("", status_code=201)
def creer(data: ReturnCreateInput, service=Depends(service_dep)):
    return _execute(lambda: service.creer(**data.model_dump(exclude={"lignes"}), lignes=[x.model_dump() for x in data.lignes]))


@router.get("/{retour_id}")
def consulter(retour_id: UUID, service=Depends(service_dep)):
    return _execute(lambda: service.detail(retour_id))


@router.post("/{retour_id}/transitions")
def transition(retour_id: UUID, data: ReturnTransitionInput, service=Depends(service_dep)):
    return _execute(lambda: service.transition(retour_id, data.action, data.revision, data.cle_idempotence, data.motif))


@router.post("/{retour_id}/regularisations", status_code=201)
def regulariser(retour_id: UUID, data: ReturnSettlementInput, service=Depends(service_dep)):
    return _execute(lambda: service.regulariser(retour_id, **data.model_dump()))


@router.post("/{retour_id}/affectations-regularisations", status_code=201)
def affecter_regularisation(retour_id: UUID, data: ReturnSettlementAllocationInput, service=Depends(service_dep)):
    return _execute(lambda: service.affecter_regularisation(retour_id, **data.model_dump()))


@router.post("/{retour_id}/affectations-regularisations/{affectation_id}/annuler")
def annuler_affectation(retour_id: UUID, affectation_id: UUID,
                        data: ReturnSettlementAllocationCancelInput, service=Depends(service_dep)):
    return _execute(lambda: service.annuler_affectation_regularisation(
        retour_id, affectation_id, **data.model_dump()))


@router.post("/{retour_id}/justificatifs", status_code=201)
async def ajouter_justificatif(retour_id: UUID, request: Request,
                              cle_idempotence: UUID = Query(...),
                              nom_fichier: str = Query(default="justificatif", max_length=255),
                              service=Depends(service_dep)):
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    content = await request.body()
    return _execute(lambda: service.ajouter_justificatif(retour_id, content=content, media_type=media_type,
                                                          file_name=nom_fichier, cle_idempotence=cle_idempotence))


@router.get("/{retour_id}/justificatifs/{piece_id}")
def telecharger_justificatif(retour_id: UUID, piece_id: UUID, service=Depends(service_dep)):
    content, media_type, filename = _execute(lambda: service.telecharger_justificatif(retour_id, piece_id))
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})
