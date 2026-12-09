"""API P6-03, chaque route est bornée au contexte organisation/site."""
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from neosys_pharma.application.commandes_fournisseur_service import CommandesFournisseurService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.domain.organisation.permissions_systeme import permission_id
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant

router = APIRouter(prefix="/api/fournisseurs/organisations/{organisation_id}/commandes", tags=["P6 commandes fournisseurs"])


def guard(permission):
    async def verifier(organisation_id: UUID, request: Request, user=Depends(utilisateur_courant), session: Session=Depends(get_db_session)):
        if organisation_id != user.organisation_id: raise HTTPException(403, "Organisation non autorisée.")
        try: site_id=UUID(request.headers.get("X-Site-ID", ""))
        except ValueError as exc: raise HTTPException(403, "Sélectionnez un site autorisé.") from exc
        repo=SqlAlchemySecuriteRepository(session)
        site=repo.site(site_id)
        if not site or site.organisation_id != organisation_id or not SecuriteService(repo).autorise(user.id_utilisateur, site_id, permission, jour_courant()):
            raise HTTPException(403, "Votre affectation active ne permet pas cette opération.")
        request.state.p6_user_id=user.id_utilisateur
        request.state.p6_price_deviation=SecuriteService(repo).autorise(user.id_utilisateur, site_id, "commande_fournisseur.prix_deroger", jour_courant())
        request.state.p6_mode_allowed=SecuriteService(repo).autorise(user.id_utilisateur, site_id, "commande_fournisseur.mode_approvisionnement.modifier", jour_courant())
    return verifier


class Input(BaseModel): model_config={"str_strip_whitespace":True}
class OrderInput(Input):
    fournisseur_id: UUID
    # Accepted for older clients only; the service always generates the reference.
    reference: str|None=Field(default=None,min_length=1,max_length=40)
    date_livraison_souhaitee: date|None=None
    mode_approvisionnement: Literal["LOCAL", "IMPORTATION"] = "LOCAL"
class OrderUpdate(Input):
    reference: str|None=Field(default=None,min_length=1,max_length=40)
    date_livraison_souhaitee: date|None=None
class SupplyModeInput(Input):
    mode_approvisionnement: Literal["LOCAL", "IMPORTATION"]
class SourceLineInput(Input):
    source_ligne_id: UUID
    quantite: int|None=Field(default=None,ge=1)
    prix_derogatoire: Decimal|None=Field(default=None,ge=0,max_digits=14,decimal_places=2)
    motif_derogation: str|None=Field(default=None,max_length=1000)
    devise_derogatoire: str|None=Field(default=None,min_length=3,max_length=3)
class FromListInput(OrderInput):
    liste_id: UUID
    lignes: list[SourceLineInput]=Field(min_length=1,max_length=200)
class LineInput(Input):
    produit_id: UUID
    conditionnement_id: UUID
    quantite: int=Field(ge=1,le=1000000)
    reference_fournisseur: str|None=Field(default=None,max_length=200)
    source_ligne_id: UUID|None=None
    quantite_suggeree_initiale: int|None=Field(default=None,ge=1)
    prix_derogatoire: Decimal|None=Field(default=None,ge=0,max_digits=14,decimal_places=2)
    motif_derogation: str|None=Field(default=None,max_length=1000)
    devise_derogatoire: str|None=Field(default=None,min_length=3,max_length=3)
class LineUpdate(Input):
    quantite: int|None=Field(default=None,ge=1,le=1000000)
    reference_fournisseur: str|None=Field(default=None,max_length=200)
    prix_derogatoire: Decimal|None=Field(default=None,ge=0,max_digits=14,decimal_places=2)
    motif_derogation: str|None=Field(default=None,max_length=1000)
    devise_derogatoire: str|None=Field(default=None,min_length=3,max_length=3)
class TransmitInput(Input):
    attestation: bool
    reference_externe: str=Field(min_length=1,max_length=200)
class CancelInput(Input): motif: str=Field(min_length=1,max_length=1000)


def execute(fn):
    try: return jsonable_encoder(fn())
    except LookupError as exc: raise HTTPException(404,str(exc)) from exc
    except PermissionError as exc: raise HTTPException(403,str(exc)) from exc
    except ValueError as exc: raise HTTPException(409,str(exc)) from exc


@router.get("",dependencies=[Depends(guard("commande_fournisseur.consulter"))])
def list_orders(organisation_id:UUID,request:Request,statut:str|None=None,q:str|None=Query(default=None,max_length=100),fournisseur_id:UUID|None=None,session:Session=Depends(get_db_session)):
    return jsonable_encoder(CommandesFournisseurService(session).lister(organisation_id,UUID(request.headers["X-Site-ID"]),statut,q,fournisseur_id))

@router.get("/listes/{liste_id}/disponibilite",dependencies=[Depends(guard("commande_fournisseur.consulter"))])
def list_availability(organisation_id:UUID,liste_id:UUID,request:Request,session:Session=Depends(get_db_session)):
    return execute(lambda:CommandesFournisseurService(session).preparer_liste(organisation_id,UUID(request.headers["X-Site-ID"]),liste_id))

@router.get("/{commande_id}/suggestions/conditionnements/{conditionnement_id}",dependencies=[Depends(guard("commande_fournisseur.consulter"))])
def line_suggestion(organisation_id:UUID,commande_id:UUID,conditionnement_id:UUID,request:Request,session:Session=Depends(get_db_session)):
    return execute(lambda:CommandesFournisseurService(session).suggestion_ligne(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id,conditionnement_id))

@router.post("",status_code=status.HTTP_201_CREATED,dependencies=[Depends(guard("commande_fournisseur.preparer"))])
def create_manual(organisation_id:UUID,data:OrderInput,request:Request,session:Session=Depends(get_db_session)):
    if data.mode_approvisionnement == "IMPORTATION" and not request.state.p6_mode_allowed: raise HTTPException(403,"La permission de choix du mode d’approvisionnement est requise.")
    return execute(lambda:CommandesFournisseurService(session).creer_manuelle(organisation_id,UUID(request.headers["X-Site-ID"]),data.model_dump(),request.state.p6_user_id))

@router.post("/depuis-liste",status_code=status.HTTP_201_CREATED,dependencies=[Depends(guard("commande_fournisseur.preparer"))])
def create_from_list(organisation_id:UUID,data:FromListInput,request:Request,session:Session=Depends(get_db_session)):
    if data.mode_approvisionnement == "IMPORTATION" and not request.state.p6_mode_allowed: raise HTTPException(403,"La permission de choix du mode d’approvisionnement est requise.")
    return execute(lambda:CommandesFournisseurService(session).creer_depuis_liste(organisation_id,UUID(request.headers["X-Site-ID"]),data.model_dump(),request.state.p6_user_id,request.state.p6_price_deviation))

@router.get("/{commande_id}",dependencies=[Depends(guard("commande_fournisseur.consulter"))])
def detail(organisation_id:UUID,commande_id:UUID,request:Request,session:Session=Depends(get_db_session)):
    return execute(lambda:CommandesFournisseurService(session).detail(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id))

@router.patch("/{commande_id}",dependencies=[Depends(guard("commande_fournisseur.preparer"))])
def update_header(organisation_id:UUID,commande_id:UUID,data:OrderUpdate,request:Request,session:Session=Depends(get_db_session)):
    values={k:v for k,v in data.model_dump().items() if v is not None}
    return execute(lambda:CommandesFournisseurService(session).modifier_entete(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id,values,request.state.p6_user_id))

@router.patch("/{commande_id}/mode-approvisionnement",dependencies=[Depends(guard("commande_fournisseur.preparer")),Depends(guard("commande_fournisseur.mode_approvisionnement.modifier"))])
def update_supply_mode(organisation_id:UUID,commande_id:UUID,data:SupplyModeInput,request:Request,session:Session=Depends(get_db_session)):
    return execute(lambda:CommandesFournisseurService(session).modifier_mode_approvisionnement(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id,data.mode_approvisionnement,request.state.p6_user_id))

@router.post("/{commande_id}/lignes",status_code=status.HTTP_201_CREATED,dependencies=[Depends(guard("commande_fournisseur.preparer"))])
def add_line(organisation_id:UUID,commande_id:UUID,data:LineInput,request:Request,session:Session=Depends(get_db_session)):
    return execute(lambda:CommandesFournisseurService(session).ajouter_ligne(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id,data.model_dump(),request.state.p6_user_id,request.state.p6_price_deviation))

@router.patch("/{commande_id}/lignes/{ligne_id}",dependencies=[Depends(guard("commande_fournisseur.preparer"))])
def update_line(organisation_id:UUID,commande_id:UUID,ligne_id:UUID,data:LineUpdate,request:Request,session:Session=Depends(get_db_session)):
    values={k:v for k,v in data.model_dump().items() if v is not None}
    if "prix_derogatoire" in values and not request.state.p6_price_deviation: raise HTTPException(403,"La permission de dérogation de prix est requise.")
    return execute(lambda:CommandesFournisseurService(session).modifier_ligne(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id,ligne_id,values,request.state.p6_user_id))

@router.delete("/{commande_id}/lignes/{ligne_id}",status_code=204,dependencies=[Depends(guard("commande_fournisseur.preparer"))])
def delete_line(organisation_id:UUID,commande_id:UUID,ligne_id:UUID,request:Request,session:Session=Depends(get_db_session)):
    execute(lambda:CommandesFournisseurService(session).supprimer_ligne(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id,ligne_id,request.state.p6_user_id))

@router.post("/{commande_id}/valider",dependencies=[Depends(guard("commande_fournisseur.valider"))])
def validate(organisation_id:UUID,commande_id:UUID,request:Request,session:Session=Depends(get_db_session)):
    return execute(lambda:CommandesFournisseurService(session).transition(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id,request.state.p6_user_id,"valider"))

@router.post("/{commande_id}/transmettre",dependencies=[Depends(guard("commande_fournisseur.transmettre"))])
def transmit(organisation_id:UUID,commande_id:UUID,data:TransmitInput,request:Request,session:Session=Depends(get_db_session)):
    return execute(lambda:CommandesFournisseurService(session).transition(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id,request.state.p6_user_id,"transmettre",data.model_dump()))

@router.post("/{commande_id}/annuler",dependencies=[Depends(guard("commande_fournisseur.annuler"))])
def cancel(organisation_id:UUID,commande_id:UUID,data:CancelInput,request:Request,session:Session=Depends(get_db_session)):
    return execute(lambda:CommandesFournisseurService(session).transition(organisation_id,UUID(request.headers["X-Site-ID"]),commande_id,request.state.p6_user_id,"annuler",data.model_dump()))
