from dataclasses import asdict
from datetime import date
from decimal import Decimal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from neosys_pharma.application.fournisseurs_service import FournisseursService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.domain.organisation.permissions_systeme import P6_PERMISSIONS
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import utilisateur_courant, jour_courant

router = APIRouter(prefix="/api/fournisseurs/organisations/{organisation_id}", tags=["P6 fournisseurs"])


def guard(permission: str):
    async def verifier(organisation_id: UUID, request: Request, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
        if organisation_id != user.organisation_id:
            raise HTTPException(403, "Organisation non autorisée.")
        try:
            site_id = UUID(request.headers.get("X-Site-ID", ""))
        except ValueError as exc:
            raise HTTPException(403, "Sélectionnez un site autorisé.") from exc
        repo = SqlAlchemySecuriteRepository(session)
        site = repo.site(site_id)
        if not site or site.organisation_id != organisation_id or not SecuriteService(repo).autorise(user.id_utilisateur, site_id, permission, jour_courant()):
            raise HTTPException(403, "Votre affectation active ne permet pas cette opération.")
        request.state.p6_user_id = user.id_utilisateur
    return verifier


def guard_any(*permissions: str):
    async def verifier(organisation_id: UUID, request: Request, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
        if organisation_id != user.organisation_id:
            raise HTTPException(403, "Organisation non autorisée.")
        try:
            site_id = UUID(request.headers.get("X-Site-ID", ""))
        except ValueError as exc:
            raise HTTPException(403, "Sélectionnez un site autorisé.") from exc
        repo = SqlAlchemySecuriteRepository(session)
        site = repo.site(site_id)
        security = SecuriteService(repo)
        if not site or site.organisation_id != organisation_id or not any(security.autorise(user.id_utilisateur, site_id, code, jour_courant()) for code in permissions):
            raise HTTPException(403, "Votre affectation active ne permet pas cette opération.")
        request.state.p6_user_id = user.id_utilisateur
    return verifier


class Input(BaseModel):
    model_config = {"str_strip_whitespace": True}


class FournisseurInput(Input):
    code: str = Field(min_length=1, max_length=80)
    nom: str = Field(min_length=1, max_length=200)
    raison_sociale: str | None = Field(default=None, max_length=200)
    contact: str | None = Field(default=None, max_length=200)
    telephone: str | None = Field(default=None, max_length=80)
    email: str | None = Field(default=None, max_length=254)
    adresse: str | None = Field(default=None, max_length=1000)
    actif: bool = True


class ConditionsInput(Input):
    date_debut: date
    date_fin: date | None = None
    conditions: str = Field(min_length=1, max_length=4000)
    reference_document: str | None = Field(default=None, max_length=200)


class OffreInput(Input):
    produit_id: UUID
    conditionnement_id: UUID
    reference_fournisseur: str | None = Field(default=None, max_length=200)
    cip_fournisseur: str | None = Field(default=None, max_length=100)
    designation_fournisseur: str | None = Field(default=None, max_length=300)
    conditionnement_fournisseur: str | None = Field(default=None, max_length=200)
    date_debut: date
    date_fin: date | None = None
    actif: bool = True


class OffreUpdate(Input):
    reference_fournisseur: str | None = Field(default=None, max_length=200)
    cip_fournisseur: str | None = Field(default=None, max_length=100)
    designation_fournisseur: str | None = Field(default=None, max_length=300)
    conditionnement_fournisseur: str | None = Field(default=None, max_length=200)
    date_debut: date
    date_fin: date | None = None
    actif: bool


class TarifInput(Input):
    date_debut: date
    date_fin: date | None = None
    montant: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    devise: str = Field(min_length=3, max_length=3)


class RegleUGInput(Input):
    date_debut: date
    date_fin: date | None = None
    quantite_achetee: int = Field(ge=1, le=1000000)
    quantite_gratuite: int = Field(ge=1, le=1000000)


def payload(model):
    return jsonable_encoder(model)


def execute(action):
    try:
        return payload(action())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/fournisseurs", dependencies=[Depends(guard("fournisseur.consulter"))])
def lister_fournisseurs(organisation_id: UUID, q: str | None = Query(default=None, max_length=200), actif: bool | None = None, session: Session = Depends(get_db_session)):
    return payload(FournisseursService(session).lister(organisation_id, q, actif))


@router.post("/fournisseurs", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("fournisseur.gerer"))])
def creer_fournisseur(organisation_id: UUID, data: FournisseurInput, request: Request, session: Session = Depends(get_db_session)):
    return execute(lambda: FournisseursService(session).creer(organisation_id, data.model_dump(), request.state.p6_user_id))


@router.get("/fournisseurs/{fournisseur_id}", dependencies=[Depends(guard("fournisseur.consulter"))])
def detail_fournisseur(organisation_id: UUID, fournisseur_id: UUID, session: Session = Depends(get_db_session)):
    service = FournisseursService(session)
    fournisseur, conditions, offres, events = service.detail(organisation_id, fournisseur_id)
    return payload({"fournisseur": fournisseur, "conditions": conditions, "offres": offres, "historique": events})


@router.put("/fournisseurs/{fournisseur_id}", dependencies=[Depends(guard("fournisseur.gerer"))])
def modifier_fournisseur(organisation_id: UUID, fournisseur_id: UUID, data: FournisseurInput, request: Request, session: Session = Depends(get_db_session)):
    return execute(lambda: FournisseursService(session).modifier(organisation_id, fournisseur_id, data.model_dump(), request.state.p6_user_id))


@router.post("/fournisseurs/{fournisseur_id}/conditions", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("fournisseur.gerer"))])
def ajouter_conditions(organisation_id: UUID, fournisseur_id: UUID, data: ConditionsInput, request: Request, session: Session = Depends(get_db_session)):
    return execute(lambda: FournisseursService(session).ajouter_conditions(organisation_id, fournisseur_id, data.model_dump(), request.state.p6_user_id))


@router.get("/catalogue-produits", dependencies=[Depends(guard("fournisseur.consulter"))])
def produits_catalogue(organisation_id: UUID, session: Session = Depends(get_db_session)):
    return payload(FournisseursService(session).produits_catalogue(organisation_id))


@router.post("/fournisseurs/{fournisseur_id}/offres", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard_any("fournisseur.rapprochement.gerer", "fournisseur.gerer"))])
def associer_produit(organisation_id: UUID, fournisseur_id: UUID, data: OffreInput, request: Request, session: Session = Depends(get_db_session)):
    return execute(lambda: FournisseursService(session).associer_produit(organisation_id, fournisseur_id, data.model_dump(), request.state.p6_user_id))


@router.put("/fournisseurs/{fournisseur_id}/offres/{offre_id}", dependencies=[Depends(guard_any("fournisseur.rapprochement.gerer", "fournisseur.gerer"))])
def modifier_offre(organisation_id: UUID, fournisseur_id: UUID, offre_id: UUID, data: OffreUpdate, request: Request, session: Session = Depends(get_db_session)):
    values = data.model_dump()
    for field in ("cip_fournisseur", "designation_fournisseur", "conditionnement_fournisseur"):
        if field not in data.model_fields_set:
            values.pop(field)
    return execute(lambda: FournisseursService(session).modifier_offre(organisation_id, fournisseur_id, offre_id, **values, acteur_id=request.state.p6_user_id))


@router.post("/fournisseurs/{fournisseur_id}/offres/{offre_id}/tarifs", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("fournisseur.gerer"))])
def ajouter_tarif(organisation_id: UUID, fournisseur_id: UUID, offre_id: UUID, data: TarifInput, request: Request, session: Session = Depends(get_db_session)):
    return execute(lambda: FournisseursService(session).ajouter_tarif(organisation_id, fournisseur_id, offre_id, data.model_dump(), request.state.p6_user_id))


@router.post("/fournisseurs/{fournisseur_id}/offres/{offre_id}/regles-ug", status_code=status.HTTP_201_CREATED, dependencies=[Depends(guard("fournisseur.gerer"))])
def ajouter_regle_ug(organisation_id: UUID, fournisseur_id: UUID, offre_id: UUID, data: RegleUGInput, request: Request, session: Session = Depends(get_db_session)):
    return execute(lambda: FournisseursService(session).ajouter_regle_ug(organisation_id, fournisseur_id, offre_id, data.model_dump(), request.state.p6_user_id))
