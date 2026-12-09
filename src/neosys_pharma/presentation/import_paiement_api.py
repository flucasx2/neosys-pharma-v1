"""API P8 d'enregistrement des paiements déclarés d'importation."""
from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.responses import Response

from neosys_pharma.application.import_paiement_service import ImportPaymentError, ImportPaymentService
from neosys_pharma.application.import_rapprochement_facture_service import ErreurRapprochement, RapprochementFactureService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant

router = APIRouter(
    prefix="/api/importations/organisations/{organisation_id}/dossiers/{dossier_id}/paiements",
    tags=["P8 paiements fournisseurs d'importation"],
)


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
        repo = SqlAlchemySecuriteRepository(session)
        site = repo.site(site_id)
        sec = SecuriteService(repo)
        if not site or site.organisation_id != organisation_id or not all(
            sec.autorise(user.id_utilisateur, site_id, permission, jour_courant())
            for permission in permissions
        ):
            raise HTTPException(403, "Votre affectation active ne permet pas cette opération.")
        request.state.p8_site_id = site_id
        request.state.p8_user_id = user.id_utilisateur
    return verifier


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PaymentCreate(Input):
    fournisseur_id: UUID
    reference: str = Field(min_length=1, max_length=120)
    date_paiement: date
    montant: str = Field(min_length=1, max_length=40)
    devise: str = Field(min_length=3, max_length=3)
    moyen_paiement: str = Field(min_length=1, max_length=40)
    observations: str | None = Field(default=None, max_length=2000)


class AllocationCreate(Input):
    version_proforma_id: UUID
    montant: str = Field(min_length=1, max_length=40)


class ReasonInput(Input):
    motif: str = Field(min_length=1, max_length=2000)


class ConvertInput(Input):
    snapshot_p1_id: UUID


class InvoiceAllocationCreate(Input):
    facture_id: UUID
    montant: str = Field(min_length=1, max_length=40)


class InvoiceReasonInput(Input):
    motif: str = Field(min_length=1, max_length=2000)


def run(action, session: Session, *, commit=False):
    try:
        result = action()
        if commit:
            session.commit()
        if isinstance(result, tuple) and result and isinstance(result[0], bytes):
            return result
        return jsonable_encoder(result)
    except ImportPaymentError as exc:
        session.rollback()
        raise HTTPException(409, {"code": exc.code, "message": str(exc)}) from exc
    except ErreurRapprochement as exc:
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
        raise HTTPException(409, {"code": "REGLE_PAIEMENT", "message": str(exc)}) from exc
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, {"code": "CONFLIT_PAIEMENT", "message": "L'opération est dupliquée ou ne respecte plus les liens du fournisseur, du dossier ou du document."}) from exc
    except Exception:
        session.rollback()
        raise


@router.get("/rapprochement-factures",
            dependencies=[Depends(guard("paiement_import.consulter", "facture_fournisseur.consulter"))])
def rapprochement_factures(organisation_id: UUID, dossier_id: UUID, request: Request,
                           session: Session = Depends(get_db_session)):
    return run(lambda: RapprochementFactureService(session).lister(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id), session)


@router.post("/{payment_id}/affectations-factures", status_code=201,
             dependencies=[Depends(guard("paiement_import.affecter", "facture_fournisseur.consulter"))])
def affecter_facture(organisation_id: UUID, dossier_id: UUID, payment_id: UUID,
                     data: InvoiceAllocationCreate, request: Request,
                     session: Session = Depends(get_db_session),
                     idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: RapprochementFactureService(session).affecter(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, payment_id=payment_id, facture_id=data.facture_id,
        montant=data.montant, acteur_id=request.state.p8_user_id,
        cle_idempotence=idempotency_key), session, commit=True)


@router.post("/{payment_id}/affectations-factures/{allocation_id}/annuler",
             dependencies=[Depends(guard("paiement_import.annuler", "facture_fournisseur.consulter"))])
def annuler_affectation_facture(organisation_id: UUID, dossier_id: UUID,
                                payment_id: UUID, allocation_id: UUID,
                                data: InvoiceReasonInput, request: Request,
                                session: Session = Depends(get_db_session),
                                idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: RapprochementFactureService(session).annuler(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, payment_id=payment_id, allocation_id=allocation_id,
        acteur_id=request.state.p8_user_id, motif=data.motif,
        cle_idempotence=idempotency_key), session, commit=True)


@router.post("/factures/{facture_id}/reevaluer-affectations",
             dependencies=[Depends(guard("paiement_import.affecter", "facture_fournisseur.consulter"))])
def reevaluer_affectations_facture(organisation_id: UUID, dossier_id: UUID,
                                   facture_id: UUID, data: InvoiceReasonInput,
                                   request: Request, session: Session = Depends(get_db_session),
                                   idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: RapprochementFactureService(session).reevaluer_facture(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, facture_id=facture_id,
        acteur_id=request.state.p8_user_id, motif=data.motif,
        cle_idempotence=idempotency_key), session, commit=True)


@router.get("", dependencies=[Depends(guard("paiement_import.consulter"))])
def lister(organisation_id: UUID, dossier_id: UUID, request: Request,
           session: Session = Depends(get_db_session)):
    return run(lambda: ImportPaymentService(session).lister(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id), session)


@router.get("/documents-eligibles", dependencies=[Depends(guard("paiement_import.consulter"))])
def documents(organisation_id: UUID, dossier_id: UUID, fournisseur_id: UUID,
              request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: ImportPaymentService(session).documents_eligibles(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, fournisseur_id=fournisseur_id), session)


@router.post("", status_code=201, dependencies=[Depends(guard("paiement_import.enregistrer"))])
def creer(organisation_id: UUID, dossier_id: UUID, data: PaymentCreate,
          request: Request, session: Session = Depends(get_db_session),
          idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: ImportPaymentService(session).creer(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, fournisseur_id=data.fournisseur_id,
        acteur_id=request.state.p8_user_id, reference=data.reference,
        date_paiement=data.date_paiement, montant=data.montant, devise=data.devise,
        moyen_paiement=data.moyen_paiement, observations=data.observations,
        cle_idempotence=idempotency_key), session, commit=True)


@router.post("/{payment_id}/affectations", status_code=201,
             dependencies=[Depends(guard("paiement_import.affecter"))])
def affecter(organisation_id: UUID, dossier_id: UUID, payment_id: UUID,
             data: AllocationCreate, request: Request, session: Session = Depends(get_db_session),
             idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120)):
    return run(lambda: ImportPaymentService(session).affecter(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, payment_id=payment_id,
        version_id=data.version_proforma_id, montant=data.montant,
        acteur_id=request.state.p8_user_id, cle_idempotence=idempotency_key),
        session, commit=True)


@router.post("/{payment_id}/affectations/{allocation_id}/annuler",
             dependencies=[Depends(guard("paiement_import.annuler"))])
def annuler_affectation(organisation_id: UUID, dossier_id: UUID, payment_id: UUID,
                        allocation_id: UUID, data: ReasonInput, request: Request,
                        session: Session = Depends(get_db_session)):
    return run(lambda: ImportPaymentService(session).annuler_affectation(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, payment_id=payment_id, allocation_id=allocation_id,
        acteur_id=request.state.p8_user_id, motif=data.motif), session, commit=True)


@router.post("/{payment_id}/annuler", dependencies=[Depends(guard("paiement_import.annuler"))])
def annuler(organisation_id: UUID, dossier_id: UUID, payment_id: UUID,
            data: ReasonInput, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: ImportPaymentService(session).annuler(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, payment_id=payment_id,
        acteur_id=request.state.p8_user_id, motif=data.motif), session, commit=True)


@router.post("/{payment_id}/conversion-locale",
             dependencies=[Depends(guard("paiement_import.convertir", "monnaie.convertir"))])
def conversion(organisation_id: UUID, dossier_id: UUID, payment_id: UUID,
               data: ConvertInput, request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: ImportPaymentService(session).lier_conversion_p1(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, payment_id=payment_id,
        snapshot_id=data.snapshot_p1_id, acteur_id=request.state.p8_user_id),
        session, commit=True)


@router.get("/{payment_id}/conversions-p1-eligibles",
            dependencies=[Depends(guard("paiement_import.consulter", "paiement_import.convertir", "monnaie.convertir"))])
def conversions_p1_eligibles(organisation_id: UUID, dossier_id: UUID, payment_id: UUID,
                              request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: ImportPaymentService(session).conversions_p1_eligibles(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, payment_id=payment_id), session)


@router.post("/{payment_id}/justificatifs", status_code=201,
             dependencies=[Depends(guard("paiement_import.enregistrer"))])
async def deposer_justificatif(organisation_id: UUID, dossier_id: UUID, payment_id: UUID,
                              request: Request, session: Session = Depends(get_db_session),
                              media_type: str = Header(alias="X-Document-Media-Type", max_length=80)):
    content = await request.body()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(413, "Le justificatif dépasse 20 Mo.")
    return run(lambda: ImportPaymentService(session).deposer_justificatif(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, payment_id=payment_id,
        acteur_id=request.state.p8_user_id, content=content, media_type=media_type),
        session, commit=True)


@router.get("/{payment_id}/justificatifs/{evidence_id}",
            dependencies=[Depends(guard("paiement_import.consulter"))])
def lire_justificatif(organisation_id: UUID, dossier_id: UUID, payment_id: UUID,
                      evidence_id: UUID, request: Request,
                      session: Session = Depends(get_db_session)):
    content, media_type = run(lambda: ImportPaymentService(session).lire_justificatif(
        organisation_id=organisation_id, site_id=request.state.p8_site_id,
        dossier_id=dossier_id, payment_id=payment_id, evidence_id=evidence_id), session)
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": "attachment; filename=justificatif-paiement"})
