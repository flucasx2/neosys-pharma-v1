"""Organization isolated P9 API for package composition only."""
from datetime import date
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from neosys_pharma.application.controle_acces import ControleAcces
from neosys_pharma.application.package_composition_service import PackageCompositionService
from neosys_pharma.application.package_assembly_service import PackageAssemblyService
from neosys_pharma.application.stock_service import StockService
from neosys_pharma.domain.stock import ConflitStock
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant
from neosys_pharma.presentation.catalogue_api import Input

router=APIRouter(prefix="/api/paquetages/organisations/{organisation_id}",tags=["Paquetages"])
PERMISSION="paquetage.composition.gerer"

def authorize(request:Request, organisation_id:UUID, user=Depends(utilisateur_courant), session:Session=Depends(get_db_session)):
    try:
        site=UUID(request.headers.get("X-Site-ID",""))
        ControleAcces(SqlAlchemySecuriteRepository(session),user,jour_courant()).organisation(PERMISSION,organisation_id,site)
    except (ValueError,PermissionError) as exc: raise HTTPException(403,"Accès aux compositions de paquetages refusé.") from exc

def authorize_read(request:Request, organisation_id:UUID, user=Depends(utilisateur_courant), session:Session=Depends(get_db_session)):
    try:
        site=UUID(request.headers.get("X-Site-ID",""));control=ControleAcces(SqlAlchemySecuriteRepository(session),user,jour_courant())
        for permission in (PERMISSION,"paquetage.assembler"):
            try:control.organisation(permission,organisation_id,site);return
            except PermissionError:pass
        raise PermissionError("Lecture des compositions de paquetages refusée.")
    except (ValueError,PermissionError) as exc:raise HTTPException(403,"Accès en lecture aux paquetages refusé.") from exc

class LineInput(Input):
    produit_id:UUID
    conditionnement_id:UUID
    quantite:int=Field(gt=0,strict=True)
class CompositionInput(Input):
    debut:date
    fin:date|None=None
    lignes:list[LineInput]
class CreateInput(CompositionInput): produit_id:UUID
class AssemblyInput(Input):
    cle:UUID
    composition_id:UUID
    conditionnement_id:UUID
    emplacement_id:UUID
    quantite_paquetages:int=Field(gt=0,strict=True,le=1000000)
    numero_lot:str=Field(min_length=1,max_length=100)
    peremption:date|None=None
    justification:str=Field(min_length=1,max_length=2000)

def execute(call):
    try:return call()
    except PermissionError as exc:raise HTTPException(403,str(exc)) from exc
    except ConflitStock as exc:raise HTTPException(409,str(exc)) from exc
    except LookupError as exc:raise HTTPException(404,str(exc)) from exc
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    except IntegrityError as exc:raise HTTPException(409,"Cette composition existe déjà ou une référence liée est invalide.") from exc

@router.get("",dependencies=[Depends(authorize_read)])
def liste(organisation_id:UUID,session:Session=Depends(get_db_session)):
    return execute(lambda:PackageCompositionService(session).liste(organisation_id))

@router.get("/produits",dependencies=[Depends(authorize_read)])
def candidats(organisation_id:UUID,session:Session=Depends(get_db_session)):
    return PackageCompositionService(session).candidats(organisation_id)

@router.post("",status_code=201,dependencies=[Depends(authorize)])
def creer(data:CreateInput,organisation_id:UUID,user=Depends(utilisateur_courant),session:Session=Depends(get_db_session)):
    return execute(lambda:PackageCompositionService(session).creer(organisation_id,user.id_utilisateur,data.produit_id,data.debut,data.fin,[x.model_dump() for x in data.lignes]))

@router.get("/{identifiant}",dependencies=[Depends(authorize_read)])
def detail(identifiant:UUID,organisation_id:UUID,session:Session=Depends(get_db_session)):
    return execute(lambda:PackageCompositionService(session).detail(organisation_id,identifiant))

@router.post("/{identifiant}/versions",dependencies=[Depends(authorize)])
def version(identifiant:UUID,data:CompositionInput,organisation_id:UUID,user=Depends(utilisateur_courant),session:Session=Depends(get_db_session)):
    return execute(lambda:PackageCompositionService(session).nouvelle_version(organisation_id,user.id_utilisateur,identifiant,data.debut,data.fin,[x.model_dump() for x in data.lignes]))

@router.post("/{identifiant}/activer",dependencies=[Depends(authorize)])
def activer(identifiant:UUID,organisation_id:UUID,user=Depends(utilisateur_courant),session:Session=Depends(get_db_session)):
    return execute(lambda:PackageCompositionService(session).activer(organisation_id,identifiant,user.id_utilisateur))

@router.post("/assemblages",status_code=201,name="package_assemble")
def assembler(data:AssemblyInput,request:Request,organisation_id:UUID,user=Depends(utilisateur_courant),session:Session=Depends(get_db_session)):
    try:
        site=UUID(request.headers.get("X-Site-ID",""))
        control=ControleAcces(SqlAlchemySecuriteRepository(session),user,jour_courant())
        control.organisation("paquetage.assembler",organisation_id,site)
        control.organisation("stock.gerer",organisation_id,site)
        control.verifier("stock.gerer",site,data.emplacement_id)
    except (ValueError,PermissionError) as exc:
        raise HTTPException(403,"Permission paquetage/stock et emplacement courant requis.") from exc
    def access(permission,site_id,location_id=None):
        if site_id!=site:raise PermissionError("Site différent du contexte courant.")
        control.verifier(permission,site_id,location_id)
    stock=StockService(session,organisation_id,user.id_utilisateur,access,jour_courant())
    body=data.model_dump(exclude={"cle"})
    return execute(lambda:stock.operation(data.cle,"ASSEMBLAGE_P9",body,
        lambda:PackageAssemblyService(stock).assembler(data.model_dump())))
