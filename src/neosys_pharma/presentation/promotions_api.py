"""API d’administration et d’aperçu des promotions P9."""
from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field, StrictBool
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from neosys_pharma.application.controle_acces import ControleAcces
from neosys_pharma.application.promotions_service import PromotionsService
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant
from neosys_pharma.presentation.catalogue_api import Input

router = APIRouter(prefix="/api/promotions/organisations/{organisation_id}", tags=["Promotions"])


def access(request: Request, organisation_id: UUID, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    try:
        site_id = UUID(request.headers.get("X-Site-ID", ""))
        control = ControleAcces(SqlAlchemySecuriteRepository(session), user, jour_courant())
        if request.method == "GET":
            try:
                control.organisation("promotion.consulter", organisation_id, site_id)
            except PermissionError:
                try:
                    control.organisation("promotion.gerer", organisation_id, site_id)
                except PermissionError:
                    control.organisation("promotion.importer", organisation_id, site_id)
        else:
            control.organisation("promotion.gerer", organisation_id, site_id)
        return site_id
    except (ValueError, PermissionError) as exc:
        raise HTTPException(403, str(exc) or "Site courant autorisé requis.") from exc


def import_access(request: Request, organisation_id: UUID, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    try:
        site_id = UUID(request.headers.get("X-Site-ID", ""))
        ControleAcces(SqlAlchemySecuriteRepository(session), user, jour_courant()).organisation(
            "promotion.importer", organisation_id, site_id)
        return site_id
    except (ValueError, PermissionError) as exc:
        raise HTTPException(403, "Vous ne disposez pas du droit d’importer des promotions sur ce site.") from exc


def policy_access(request: Request, organisation_id: UUID, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    try:
        site_id = UUID(request.headers.get("X-Site-ID", ""))
        ControleAcces(SqlAlchemySecuriteRepository(session), user, jour_courant()).organisation(
            "promotion.plafond.gerer", organisation_id, site_id)
        return site_id
    except (ValueError, PermissionError) as exc:
        raise HTTPException(403, "Vous ne disposez pas du droit d’administration du plafond promotionnel sur ce site.") from exc


class LineInput(Input):
    produit_id: UUID
    conditionnement_id: UUID | None = None


class PromotionInput(Input):
    code: str = Field(min_length=1, max_length=80)
    nom: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    taux: Decimal = Field(gt=0, le=100, max_digits=7, decimal_places=4)
    debut: date
    fin: date | None = None
    active: bool = False
    sites_ids: list[UUID] = Field(min_length=1, max_length=100)
    lignes: list[LineInput] = Field(min_length=1, max_length=500)


class UpdatePromotionInput(PromotionInput):
    active: bool | None = None
    version: int = Field(ge=1)


class PreviewInput(Input):
    promotion_id: UUID | None = None
    produit_id: UUID
    conditionnement_id: UUID
    quantite: int = Field(ge=1, le=1_000_000)
    jour: date | None = None


class PromotionImportInput(Input):
    nom_fichier: str = Field(min_length=1, max_length=200)
    format: str = Field(pattern="^(CSV|XLSX)$")
    contenu_base64: str = Field(min_length=1, max_length=5_400_000)
    feuille: str | None = Field(default=None, max_length=200)
    sites_ids: list[UUID] = Field(min_length=1, max_length=100)


class PromotionImportConfirmation(PromotionImportInput):
    empreinte_attendue: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmer: StrictBool


class CeilingInput(Input):
    plafond_taux: Decimal = Field(ge=0, le=100, max_digits=7, decimal_places=4)
    cle_idempotence: UUID


class PromotionApprovalInput(Input):
    debut_local: str | None = Field(default=None, min_length=16, max_length=32)
    fin_local: str | None = Field(default=None, max_length=32)
    zone_reference: str = Field(min_length=1, max_length=100)
    effet_immediat: bool = False
    cle_idempotence: UUID


class PromotionReasonInput(Input):
    motif: str = Field(min_length=1, max_length=2000)
    cle_idempotence: UUID


class PromotionResumeInput(Input):
    motif: str = Field(min_length=1, max_length=2000)
    cle_idempotence: UUID


@router.get("/plafond", dependencies=[Depends(policy_access)])
def get_promotion_ceiling(organisation_id: UUID, session: Session = Depends(get_db_session)):
    from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
    return PromotionLifecycleService(session).politique(organisation_id)


@router.put("/plafond", dependencies=[Depends(policy_access)])
def set_promotion_ceiling(organisation_id: UUID, data: CeilingInput, user=Depends(utilisateur_courant),
                          session: Session = Depends(get_db_session)):
    from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
    return execute(lambda: PromotionLifecycleService(session).configurer_plafond(
        organisation_id, user.id_utilisateur, data.plafond_taux, data.cle_idempotence))


@router.get("/plafond/depassements", dependencies=[Depends(policy_access)])
def promotion_ceiling_overages(organisation_id: UUID, session: Session = Depends(get_db_session)):
    from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
    return PromotionLifecycleService(session).depassements(organisation_id)


@router.get("/imports/modele", dependencies=[Depends(import_access)], name="promotions_import_template")
def promotion_import_template(format: str = Query("CSV", pattern="^(CSV|XLSX)$")):
    from io import BytesIO, StringIO
    from neosys_pharma.domain.promotion_import import HEADERS
    if format == "CSV":
        import csv
        output = StringIO(newline="")
        writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
        writer.writerow(HEADERS)
        return Response(content="\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=modele-promotions-p9.csv"})
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Promotions"
    sheet.append(list(HEADERS))
    output = BytesIO(); workbook.save(output); workbook.close()
    return Response(content=output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=modele-promotions-p9.xlsx"})


def execute(action):
    try:
        return action()
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except IntegrityError as exc:
        raise HTTPException(409, "Conflit de configuration. Rechargez la promotion puis réessayez.") from exc


@router.get("", dependencies=[Depends(access)])
def list_promotions(organisation_id: UUID, site_id: UUID = Depends(access), q: str = Query("", max_length=200), statut: str | None = Query(None, pattern="^(active|inactive)$"), debut_apres: date | None = None, fin_avant: date | None = None, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), session: Session = Depends(get_db_session)):
    return PromotionsService(session).lister(organisation_id, site_id, query=q, status=statut, date_from=debut_apres, date_to=fin_avant, page=page, page_size=page_size)


@router.get("/produits", dependencies=[Depends(access)])
def promotion_products(organisation_id: UUID, q: str = Query("", max_length=200), page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), session: Session = Depends(get_db_session)):
    return PromotionsService(session).produits(organisation_id, q, page, page_size)


def check_import_sites(session, user, organisation_id, sites):
    access_control = ControleAcces(SqlAlchemySecuriteRepository(session), user, jour_courant())
    try:
        for site_id in set(sites):
            access_control.organisation("promotion.importer", organisation_id, site_id)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(403, "Vous ne pouvez pas importer sur tous les sites sélectionnés.") from exc


@router.post("/imports/previsualiser", dependencies=[Depends(import_access)], name="promotions_import_preview")
def preview_promotion_import(organisation_id: UUID, data: PromotionImportInput,
                             user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    from neosys_pharma.application.promotion_import_service import PromotionImportService
    check_import_sites(session, user, organisation_id, data.sites_ids)
    return _preview_import(organisation_id, data, session)


def _preview_import(organisation_id, data, session):
    from neosys_pharma.application.promotion_import_service import PromotionImportService
    result = execute(lambda: PromotionImportService(session).analyser(
        organisation_id, data.sites_ids, data.model_dump(exclude={"sites_ids"})))
    return {key: value for key, value in result.items() if not key.startswith("_")}


@router.post("/imports/confirmer", dependencies=[Depends(import_access)], name="promotions_import_confirm")
def confirm_promotion_import(organisation_id: UUID, data: PromotionImportConfirmation,
                             user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    from neosys_pharma.application.promotion_import_service import PromotionImportService
    check_import_sites(session, user, organisation_id, data.sites_ids)
    body = data.model_dump(exclude={"sites_ids"})
    return execute(lambda: PromotionImportService(session).confirmer(organisation_id, user.id_utilisateur, data.sites_ids, body))


@router.get("/imports", dependencies=[Depends(access)], name="promotions_imports_list")
def list_promotion_imports(organisation_id: UUID, site_id: UUID = Depends(access),
                          page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
                          session: Session = Depends(get_db_session)):
    from neosys_pharma.application.promotion_import_service import PromotionImportService
    return PromotionImportService(session).lister(organisation_id, site_id, page, page_size)


@router.get("/imports/{import_id}", dependencies=[Depends(access)], name="promotions_import_detail")
def get_promotion_import(organisation_id: UUID, import_id: UUID, site_id: UUID = Depends(access),
                         session: Session = Depends(get_db_session)):
    from neosys_pharma.application.promotion_import_service import PromotionImportService
    return execute(lambda: PromotionImportService(session).consulter(organisation_id, site_id, import_id))


@router.post("", status_code=201, dependencies=[Depends(access)])
def create_promotion(organisation_id: UUID, data: PromotionInput, request: Request, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    service = PromotionsService(session)
    check_sites(session, user, organisation_id, data.sites_ids, "promotion.gerer")
    if data.active:
        raise HTTPException(422, "Une nouvelle promotion est créée en brouillon ; validez explicitement sa version après configuration du plafond.")
    return execute(lambda: service.creer(organisation_id, user.id_utilisateur, data.model_dump()))


def check_sites(session, user, organisation_id, sites, permission):
    access_control = ControleAcces(SqlAlchemySecuriteRepository(session), user, jour_courant())
    try:
        for site_id in set(sites):
            access_control.organisation(permission, organisation_id, site_id)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(403, "Vous ne pouvez pas gérer les promotions sur tous les sites sélectionnés.") from exc


@router.get("/{promotion_id}", dependencies=[Depends(access)])
def get_promotion(organisation_id: UUID, promotion_id: UUID, session: Session = Depends(get_db_session)):
    return execute(lambda: PromotionsService(session).consulter(organisation_id, promotion_id))


@router.put("/{promotion_id}", dependencies=[Depends(access)])
def update_promotion(organisation_id: UUID, promotion_id: UUID, data: UpdatePromotionInput, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    check_sites(session, user, organisation_id, data.sites_ids, "promotion.gerer")
    values = data.model_dump(exclude={"version"})
    return execute(lambda: PromotionsService(session).modifier(organisation_id, user.id_utilisateur, promotion_id, data.version, values))


def check_promotion_scope(session, user, organisation_id, promotion_id):
    service = PromotionsService(session)
    promotion = service._promotion(organisation_id, promotion_id)
    sites, _ = service._scope(promotion)
    check_sites(session, user, organisation_id, sites, "promotion.gerer")


@router.post("/{promotion_id}/versions/{version}/valider", dependencies=[Depends(access)])
def validate_promotion_version(organisation_id: UUID, promotion_id: UUID, version: int, data: PromotionApprovalInput,
                               user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    check_promotion_scope(session, user, organisation_id, promotion_id)
    from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
    return execute(lambda: PromotionLifecycleService(session).valider(
        organisation_id, user.id_utilisateur, promotion_id, version, data.model_dump()))


@router.post("/{promotion_id}/versions/{version}/annuler", dependencies=[Depends(access)])
def cancel_promotion_version(organisation_id: UUID, promotion_id: UUID, version: int, data: PromotionReasonInput,
                             user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    check_promotion_scope(session, user, organisation_id, promotion_id)
    from neosys_pharma.infrastructure.promotion_models import PromotionVersionModel
    row = session.scalar(select(PromotionVersionModel).where(
        PromotionVersionModel.organisation_id == organisation_id,
        PromotionVersionModel.promotion_id == promotion_id,
        PromotionVersionModel.version == version,
    ))
    if row is None:
        raise HTTPException(404, "Version de promotion introuvable.")
    from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
    return execute(lambda: PromotionLifecycleService(session).annuler(
        organisation_id, user.id_utilisateur, promotion_id, row.id, data.motif, data.cle_idempotence))


@router.post("/{promotion_id}/versions/{version}/arreter", dependencies=[Depends(access)])
def stop_promotion_version(organisation_id: UUID, promotion_id: UUID, version: int, data: PromotionReasonInput,
                           user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    check_promotion_scope(session, user, organisation_id, promotion_id)
    from neosys_pharma.infrastructure.promotion_models import PromotionVersionModel
    row = session.scalar(select(PromotionVersionModel).where(
        PromotionVersionModel.organisation_id == organisation_id,
        PromotionVersionModel.promotion_id == promotion_id,
        PromotionVersionModel.version == version,
    ))
    if row is None:
        raise HTTPException(404, "Version de promotion introuvable.")
    from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
    return execute(lambda: PromotionLifecycleService(session).arreter(
        organisation_id, user.id_utilisateur, promotion_id, row.id, data.motif, data.cle_idempotence))


@router.post("/{promotion_id}/versions/{version}/reprendre", dependencies=[Depends(access)])
def resume_promotion_version(organisation_id: UUID, promotion_id: UUID, version: int, data: PromotionResumeInput,
                             user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    check_promotion_scope(session, user, organisation_id, promotion_id)
    from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
    return execute(lambda: PromotionLifecycleService(session).reprendre(
        organisation_id,user.id_utilisateur,promotion_id,version,data.motif,data.cle_idempotence))


@router.post("/previsualisation", dependencies=[Depends(access)])
def preview(organisation_id: UUID, data: PreviewInput, site_id: UUID = Depends(access), session: Session = Depends(get_db_session)):
    day = data.jour or jour_courant()
    return execute(lambda: PromotionsService(session).previsualiser(organisation_id, site_id, data.promotion_id, data.produit_id, data.conditionnement_id, data.quantite, day))
