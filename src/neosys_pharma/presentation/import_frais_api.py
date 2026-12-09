"""API des frais d'importation, strictement bornée à l'organisation/site/dossier."""
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.responses import Response

from neosys_pharma.application.import_frais_service import ImportFeeError, ImportFeeService
from neosys_pharma.application.import_frais_qualification_service import ImportFeeQualificationService
from neosys_pharma.application.import_frais_simulation_service import ImportFeeSimulationService
from neosys_pharma.application.import_cout_revient_service import ImportCostProjectionService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant

router = APIRouter(
    prefix="/api/importations/organisations/{organisation_id}/dossiers/{dossier_id}/frais",
    tags=["P8 frais d'importation"],
)


def coherent_read_snapshot(session: Session = Depends(get_db_session)):
    """Start the GET's consistent PostgreSQL snapshot before auth/data reads."""
    if session.get_bind().dialect.name != "postgresql":
        raise HTTPException(503, "La consultation cohérente exige PostgreSQL en transaction READ ONLY.")
    connection = session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    connection.exec_driver_sql("SET TRANSACTION READ ONLY")


def guard(*permissions: str):
    async def verifier(organisation_id: UUID, request: Request,
                       user=Depends(utilisateur_courant),
                       session: Session = Depends(get_db_session)):
        if organisation_id != user.organisation_id:
            raise HTTPException(403, "Organisation non autorisée.")
        try:
            site_id = UUID(request.headers.get("X-Site-ID", ""))
        except ValueError as exc:
            raise HTTPException(403, "Sélectionnez un site autorisé.") from exc
        repository = SqlAlchemySecuriteRepository(session)
        site = repository.site(site_id)
        security = SecuriteService(repository)
        if not site or site.organisation_id != organisation_id or not all(
            security.autorise(user.id_utilisateur, site_id, permission, jour_courant())
            for permission in permissions
        ):
            raise HTTPException(403, "Votre affectation active ne permet pas cette opération.")
        request.state.p8_fee_site_id = site_id
        request.state.p8_fee_actor_id = user.id_utilisateur
    return verifier


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FeeCreate(Input):
    reference: str = Field(min_length=1, max_length=80)
    categorie: str
    classification: str
    portee_commune: str | None = None
    base_ventilation: str | None = None
    fournisseur_id: UUID | None = None
    commande_id: UUID | None = None
    ligne_commande_id: UUID | None = None
    expedition_id: UUID | None = None
    montant: str = Field(min_length=1, max_length=40)
    devise: str = Field(min_length=3, max_length=3)
    date_frais: str
    beneficiaire_paiement: str = Field(min_length=1, max_length=200)
    reference_document: str | None = Field(default=None, max_length=200)
    statut: str = "ESTIME"
    provenance: dict = Field(default_factory=dict)


class StatusInput(Input):
    revision: int = Field(ge=1)
    statut: str
    motif: str = Field(min_length=1, max_length=2000)


class CorrectionInput(Input):
    revision: int = Field(ge=1)
    montant: str = Field(min_length=1, max_length=40)
    devise: str = Field(min_length=3, max_length=3)
    date_frais: str
    beneficiaire_paiement: str = Field(min_length=1, max_length=200)
    reference_document: str | None = Field(default=None, max_length=200)
    provenance: dict = Field(default_factory=dict)
    motif: str = Field(min_length=1, max_length=2000)


class ConversionInput(Input):
    snapshot_p1_id: UUID


class QualificationInput(Input):
    revision_attendue: int = Field(ge=0)
    portee: str
    reference_composante: str | None = Field(default=None, max_length=120)
    montant_composante: str | None = Field(default=None, max_length=40)
    decision: str
    traitement_fiscal: str
    motif: str = Field(min_length=1, max_length=2000)
    provenance_document: dict = Field(default_factory=dict)


def run(action, session: Session, *, commit=False):
    try:
        result = action()
        if commit:
            session.commit()
        session.info.pop("p8_fee_pending_private_files", None)
        if isinstance(result, tuple) and result and isinstance(result[0], bytes):
            return result
        return jsonable_encoder(result)
    except ImportFeeError as exc:
        session.rollback()
        _discard_pending_private_files(session)
        raise HTTPException(409, {"code": exc.code, "message": str(exc)}) from exc
    except LookupError as exc:
        session.rollback()
        _discard_pending_private_files(session)
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        session.rollback()
        _discard_pending_private_files(session)
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        session.rollback()
        _discard_pending_private_files(session)
        raise HTTPException(409, {"code": "REGLE_FRAIS", "message": str(exc)}) from exc
    except IntegrityError as exc:
        session.rollback()
        _discard_pending_private_files(session)
        raise HTTPException(409, {"code": "CONFLIT_FRAIS", "message": "Le frais ou sa version a changé, ou une référence de périmètre n'est pas cohérente."}) from exc
    except Exception:
        session.rollback()
        _discard_pending_private_files(session)
        raise


def _discard_pending_private_files(session: Session):
    for path in session.info.pop("p8_fee_pending_private_files", []):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # Le rollback SQL reste la vérité; un résidu de stockage est signalé
            # par la supervision du volume documentaire, jamais par le client.
            pass


@router.get("", dependencies=[Depends(guard("frais_import.consulter"))])
def lister(organisation_id: UUID, dossier_id: UUID, request: Request,
           session: Session = Depends(get_db_session)):
    return run(lambda: ImportFeeService(session).lister(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id), session)


@router.get("/references-saisie", dependencies=[Depends(guard("frais_import.enregistrer"))])
def references_saisie(organisation_id: UUID, dossier_id: UUID, request: Request,
                      session: Session = Depends(get_db_session)):
    return run(lambda: ImportFeeService(session).references_saisies(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id), session)


@router.get("/simulation", dependencies=[Depends(guard("frais_import.consulter"))])
def simuler(organisation_id: UUID, dossier_id: UUID, request: Request,
            assiette: str = "COMMANDEES", session: Session = Depends(get_db_session)):
    if assiette not in {"COMMANDEES", "EXPEDIEES", "RECUES"}:
        raise HTTPException(422, "L'assiette doit être COMMANDEES, EXPEDIEES ou RECUES.")
    return run(lambda: ImportFeeSimulationService(session).simuler(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, assiette=assiette), session)


@router.get("/cout-revient", dependencies=[Depends(coherent_read_snapshot),
                                            Depends(guard("frais_import.consulter"))])
def cout_revient(organisation_id: UUID, dossier_id: UUID, request: Request,
                 session: Session = Depends(get_db_session)):
    """Projection consolidée en lecture seule; aucune écriture P3 ou financière."""
    return run(lambda: ImportCostProjectionService(session).projeter(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, actor_id=request.state.p8_fee_actor_id), session)


@router.get("/qualifications", dependencies=[Depends(guard("frais_import.consulter"))])
def lister_qualifications(organisation_id: UUID, dossier_id: UUID, request: Request,
                          session: Session = Depends(get_db_session)):
    return run(lambda: ImportFeeQualificationService(session).lister_dossier(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id), session)


@router.get("/{frais_id}", dependencies=[Depends(guard("frais_import.consulter"))])
def detail(organisation_id: UUID, dossier_id: UUID, frais_id: UUID,
           request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: ImportFeeService(session).detail(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, frais_id=frais_id), session)


@router.post("", status_code=201, dependencies=[Depends(guard("frais_import.enregistrer"))])
def creer(organisation_id: UUID, dossier_id: UUID, data: FeeCreate, request: Request,
          session: Session = Depends(get_db_session),
          idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    from datetime import date
    try:
        expense_date = date.fromisoformat(data.date_frais)
    except ValueError as exc:
        raise HTTPException(422, "La date du frais doit être au format ISO YYYY-MM-DD.") from exc
    return run(lambda: ImportFeeService(session).creer(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, acteur_id=request.state.p8_fee_actor_id,
        reference=data.reference, categorie=data.categorie,
        classification=data.classification, portee_commune=data.portee_commune,
        base_ventilation=data.base_ventilation, fournisseur_id=data.fournisseur_id,
        commande_id=data.commande_id, ligne_commande_id=data.ligne_commande_id,
        expedition_id=data.expedition_id, montant=data.montant, devise=data.devise,
        date_frais=expense_date, beneficiaire_paiement=data.beneficiaire_paiement,
        reference_document=data.reference_document, statut=data.statut,
        provenance=data.provenance, cle_idempotence=idempotency_key), session, commit=True)


@router.post("/{frais_id}/statut", dependencies=[Depends(guard("frais_import.statut.modifier"))])
def changer_statut(organisation_id: UUID, dossier_id: UUID, frais_id: UUID,
                   data: StatusInput, request: Request, session: Session = Depends(get_db_session),
                   idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: ImportFeeService(session).changer_statut(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, frais_id=frais_id, acteur_id=request.state.p8_fee_actor_id,
        revision=data.revision, statut=data.statut, motif=data.motif,
        cle_idempotence=idempotency_key), session, commit=True)


@router.post("/{frais_id}/corrections", dependencies=[Depends(guard("frais_import.corriger"))])
def corriger(organisation_id: UUID, dossier_id: UUID, frais_id: UUID,
             data: CorrectionInput, request: Request, session: Session = Depends(get_db_session),
             idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    from datetime import date
    try:
        expense_date = date.fromisoformat(data.date_frais)
    except ValueError as exc:
        raise HTTPException(422, "La date du frais doit être au format ISO YYYY-MM-DD.") from exc
    return run(lambda: ImportFeeService(session).corriger(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, frais_id=frais_id, acteur_id=request.state.p8_fee_actor_id,
        revision=data.revision, montant=data.montant, devise=data.devise,
        date_frais=expense_date, beneficiaire_paiement=data.beneficiaire_paiement,
        reference_document=data.reference_document, provenance=data.provenance,
        motif=data.motif, cle_idempotence=idempotency_key), session, commit=True)


@router.post("/{frais_id}/qualification", dependencies=[Depends(guard("frais_import.cout.qualifier"))])
def qualifier_frais(organisation_id: UUID, dossier_id: UUID, frais_id: UUID,
                    data: QualificationInput, request: Request,
                    session: Session = Depends(get_db_session),
                    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: ImportFeeQualificationService(session).qualifier(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, frais_id=frais_id, acteur_id=request.state.p8_fee_actor_id,
        revision_attendue=data.revision_attendue, portee=data.portee,
        reference_composante=data.reference_composante,
        montant_composante=data.montant_composante, decision=data.decision,
        traitement_fiscal=data.traitement_fiscal, motif=data.motif,
        provenance_document=data.provenance_document,
        cle_idempotence=idempotency_key), session, commit=True)


@router.get("/{frais_id}/conversions-p1-eligibles",
            dependencies=[Depends(guard("frais_import.consulter", "frais_import.conversion.consulter", "monnaie.convertir"))])
def conversions_eligibles(organisation_id: UUID, dossier_id: UUID, frais_id: UUID,
                          request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: ImportFeeService(session).conversions_p1_eligibles(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, frais_id=frais_id), session)


@router.post("/{frais_id}/conversion-p1",
             dependencies=[Depends(guard("frais_import.conversion.consulter", "monnaie.convertir"))])
def lier_conversion(organisation_id: UUID, dossier_id: UUID, frais_id: UUID,
                    data: ConversionInput, request: Request,
                    session: Session = Depends(get_db_session)):
    return run(lambda: ImportFeeService(session).lier_conversion_p1(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, frais_id=frais_id,
        snapshot_id=data.snapshot_p1_id, acteur_id=request.state.p8_fee_actor_id),
        session, commit=True)


@router.post("/{frais_id}/justificatifs", status_code=201,
             dependencies=[Depends(guard("frais_import.justificatif.gerer"))])
async def deposer_justificatif(organisation_id: UUID, dossier_id: UUID, frais_id: UUID,
                              request: Request, session: Session = Depends(get_db_session),
                              media_type: str = Header(alias="X-Document-Media-Type", max_length=80)):
    content = await request.body()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(413, "Le justificatif dépasse 20 Mo.")
    return run(lambda: ImportFeeService(session).deposer_justificatif(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, frais_id=frais_id, acteur_id=request.state.p8_fee_actor_id,
        content=content, media_type=media_type), session, commit=True)


@router.get("/{frais_id}/justificatifs/{evidence_id}",
            dependencies=[Depends(guard("frais_import.consulter", "frais_import.justificatif.gerer"))])
def lire_justificatif(organisation_id: UUID, dossier_id: UUID, frais_id: UUID,
                      evidence_id: UUID, request: Request,
                      session: Session = Depends(get_db_session)):
    content, media_type = run(lambda: ImportFeeService(session).lire_justificatif(
        organisation_id=organisation_id, site_id=request.state.p8_fee_site_id,
        dossier_id=dossier_id, frais_id=frais_id, evidence_id=evidence_id), session)
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": "attachment; filename=justificatif-frais"})
