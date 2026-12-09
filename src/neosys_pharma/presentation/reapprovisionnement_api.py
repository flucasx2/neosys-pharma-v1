"""API de paramétrage et listes de préparation P6-02; aucune commande fournisseur."""
from datetime import date
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from neosys_pharma.application.reapprovisionnement_service import ReapprovisionnementService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import utilisateur_courant, jour_courant

router = APIRouter(prefix="/api/fournisseurs/organisations/{organisation_id}/reapprovisionnement", tags=["P6 réapprovisionnement"])


def access(permission):
    async def verify(organisation_id: UUID, request: Request, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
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
        request.state.p6_site_id = site_id
    return verify


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ParametreInput(Input):
    produit_id: UUID
    conditionnement_id: UUID
    stock_minimum: int = Field(ge=0)
    stock_cible: int = Field(ge=0)
    quantite_habituelle: int | None = Field(default=None, ge=0)
    actif: bool = True
    date_prise_effet: date


class ListeInput(Input):
    nom: str = Field(min_length=1, max_length=200)


class LigneInput(Input):
    produit_id: UUID
    conditionnement_id: UUID
    quantite: int = Field(ge=1)


class QuantiteInput(Input):
    quantite: int = Field(ge=1)


def run(fn):
    try:
        return jsonable_encoder(fn())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def service(session):
    return ReapprovisionnementService(session)


@router.get("/parametres", dependencies=[Depends(access("fournisseur.consulter"))])
def parametres(organisation_id: UUID, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: service(session).parametres(organisation_id, request.state.p6_site_id))


@router.put("/parametres", dependencies=[Depends(access("fournisseur.gerer"))])
def enregistrer_parametre(organisation_id: UUID, data: ParametreInput, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: service(session).enregistrer_parametre(organisation_id, request.state.p6_site_id, data.model_dump(), request.state.p6_user_id))


@router.get("/besoins", dependencies=[Depends(access("fournisseur.consulter"))])
def besoins(organisation_id: UUID, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: service(session).besoins(organisation_id, request.state.p6_site_id))


@router.get("/listes", dependencies=[Depends(access("fournisseur.consulter"))])
def listes(organisation_id: UUID, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: service(session).lister_listes(organisation_id, request.state.p6_site_id))


@router.post("/listes", dependencies=[Depends(access("fournisseur.gerer"))])
def creer_liste(organisation_id: UUID, data: ListeInput, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: service(session).creer_liste(organisation_id, request.state.p6_site_id, data.nom, request.state.p6_user_id))


@router.get("/listes/{liste_id}", dependencies=[Depends(access("fournisseur.consulter"))])
def lire_liste(organisation_id: UUID, liste_id: UUID, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: service(session).liste(organisation_id, request.state.p6_site_id, liste_id))


@router.post("/listes/{liste_id}/lignes", dependencies=[Depends(access("fournisseur.gerer"))])
def ajouter_ligne(organisation_id: UUID, liste_id: UUID, data: LigneInput, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: service(session).ajouter_ligne(organisation_id, request.state.p6_site_id, liste_id, data.model_dump(), request.state.p6_user_id))


@router.put("/listes/{liste_id}/lignes/{ligne_id}", dependencies=[Depends(access("fournisseur.gerer"))])
def modifier_ligne(organisation_id: UUID, liste_id: UUID, ligne_id: UUID, data: QuantiteInput, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: service(session).modifier_ligne(organisation_id, request.state.p6_site_id, liste_id, ligne_id, data.quantite, request.state.p6_user_id))


@router.delete("/listes/{liste_id}/lignes/{ligne_id}", dependencies=[Depends(access("fournisseur.gerer"))])
def supprimer_ligne(organisation_id: UUID, liste_id: UUID, ligne_id: UUID, request: Request, session: Session = Depends(get_db_session)):
    run(lambda: service(session).supprimer_ligne(organisation_id, request.state.p6_site_id, liste_id, ligne_id, request.state.p6_user_id))
    return {"supprime": True}
