"""API P7 des factures fournisseurs définitives (distinctes des proformas L10)."""
from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.responses import Response

from neosys_pharma.application.facture_fournisseur_service import SupplierInvoiceError, SupplierInvoiceService
from neosys_pharma.application.securite_service import SecuriteService
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.securite_repository import SqlAlchemySecuriteRepository
from neosys_pharma.presentation.authentification_api import jour_courant, utilisateur_courant

router = APIRouter(prefix="/api/p7/organisations/{organisation_id}/factures-fournisseur", tags=["P7 factures fournisseurs"])


def guard(*permissions: str):
    async def check(organisation_id: UUID, request: Request,
                   user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
        if organisation_id != user.organisation_id:
            raise HTTPException(403, "Organisation non autorisée.")
        try:
            site_id = UUID(request.headers.get("X-Site-ID", ""))
        except (TypeError, ValueError) as exc:
            raise HTTPException(403, "Sélectionnez un site autorisé.") from exc
        repository = SqlAlchemySecuriteRepository(session)
        site = repository.site(site_id)
        if not site or site.organisation_id != organisation_id or not all(
            SecuriteService(repository).autorise(user.id_utilisateur, site_id, permission, jour_courant())
            for permission in permissions
        ):
            raise HTTPException(403, "Votre affectation active ne permet pas cette opération.")
        request.state.p7_invoice_site_id = site_id
        request.state.p7_invoice_actor_id = user.id_utilisateur
    return check


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InvoiceLineInput(StrictInput):
    commande_id: UUID
    ligne_commande_id: UUID
    bon_reception_id: UUID | None = None
    ligne_reception_id: UUID | None = None
    quantite_payante: int = Field(strict=True, ge=0, le=2_000_000_000)
    quantite_gratuite: int = Field(default=0, strict=True, ge=0, le=2_000_000_000)
    prix_unitaire: Decimal | None = Field(default=None, ge=0)
    montant_ligne: Decimal | None = Field(default=None, ge=0)
    devise: str = Field(min_length=3, max_length=3)
    base_prix: str


class InvoiceCreate(StrictInput):
    fournisseur_id: UUID
    dossier_id: UUID | None = None
    reference_fournisseur: str = Field(min_length=1, max_length=120)
    date_facture: date
    devise: str = Field(min_length=3, max_length=3)
    montant_ht: Decimal | None = Field(default=None, ge=0)
    montant_taxes: Decimal | None = Field(default=None, ge=0)
    montant_ttc: Decimal | None = Field(default=None, ge=0)
    base_fiscale: str
    conditions_fiscales: dict = Field(default_factory=dict)
    cle_idempotence: str = Field(min_length=1, max_length=120)
    lignes: list[InvoiceLineInput] = Field(min_length=1, max_length=500)


class InvoiceCorrection(StrictInput):
    revision: int = Field(ge=1)
    motif: str = Field(min_length=1, max_length=2000)
    date_facture: date
    montant_ht: Decimal | None = Field(default=None, ge=0)
    montant_taxes: Decimal | None = Field(default=None, ge=0)
    montant_ttc: Decimal | None = Field(default=None, ge=0)
    base_fiscale: str
    conditions_fiscales: dict = Field(default_factory=dict)
    statut: str = "ENREGISTREE"
    lignes: list[InvoiceLineInput] | None = Field(default=None, min_length=1, max_length=500)


def run(action, session: Session, commit=False):
    try:
        result = action()
        if commit:
            session.commit()
        session.info.pop("p7_invoice_pending_private_files", None)
        if isinstance(result, tuple) and result and isinstance(result[0], bytes):
            return result
        return jsonable_encoder(result)
    except SupplierInvoiceError as exc:
        session.rollback()
        _discard_files(session)
        raise HTTPException(409, {"code": exc.code, "message": str(exc)}) from exc
    except LookupError as exc:
        session.rollback()
        _discard_files(session)
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        session.rollback()
        _discard_files(session)
        raise HTTPException(403, str(exc)) from exc
    except IntegrityError as exc:
        session.rollback()
        _discard_files(session)
        raise HTTPException(409, {"code": "CONFLIT_FACTURE", "message": "La référence, la clé d'idempotence ou le périmètre de facture est déjà utilisé."}) from exc
    except Exception:
        session.rollback()
        _discard_files(session)
        raise


def _discard_files(session: Session):
    for path in session.info.pop("p7_invoice_pending_private_files", []):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


@router.get("", dependencies=[Depends(guard("facture_fournisseur.consulter"))])
def list_invoices(organisation_id: UUID, request: Request, dossier_id: UUID | None = None,
                  commande_id: UUID | None = None, limit: int = Query(100, ge=1, le=500),
                  session: Session = Depends(get_db_session)):
    rows = run(lambda: SupplierInvoiceService(session).lister(
        organisation_id=organisation_id, site_id=request.state.p7_invoice_site_id,
        dossier_id=dossier_id, commande_id=commande_id), session)
    return rows[:limit]


@router.post("", dependencies=[Depends(guard("facture_fournisseur.enregistrer"))], status_code=201)
def create_invoice(organisation_id: UUID, body: InvoiceCreate, request: Request,
                   session: Session = Depends(get_db_session)):
    return run(lambda: SupplierInvoiceService(session).creer(
        organisation_id=organisation_id, site_id=request.state.p7_invoice_site_id,
        fournisseur_id=body.fournisseur_id, reference_fournisseur=body.reference_fournisseur,
        date_facture=body.date_facture, devise=body.devise, montant_ht=body.montant_ht,
        montant_taxes=body.montant_taxes, montant_ttc=body.montant_ttc,
        base_fiscale=body.base_fiscale, conditions_fiscales=body.conditions_fiscales,
        dossier_id=body.dossier_id, lignes=[line.model_dump() for line in body.lignes],
        acteur_id=request.state.p7_invoice_actor_id, cle_idempotence=body.cle_idempotence,
    ), session, commit=True)


@router.get("/{facture_id}", dependencies=[Depends(guard("facture_fournisseur.consulter"))])
def read_invoice(organisation_id: UUID, facture_id: UUID, request: Request,
                 session: Session = Depends(get_db_session)):
    return run(lambda: SupplierInvoiceService(session).detail(
        organisation_id=organisation_id, site_id=request.state.p7_invoice_site_id,
        facture_id=facture_id), session)


@router.post("/{facture_id}/corrections", dependencies=[Depends(guard("facture_fournisseur.corriger"))])
def correct_invoice(organisation_id: UUID, facture_id: UUID, body: InvoiceCorrection,
                    request: Request, session: Session = Depends(get_db_session)):
    return run(lambda: SupplierInvoiceService(session).corriger(
        organisation_id=organisation_id, site_id=request.state.p7_invoice_site_id,
        facture_id=facture_id, expected_revision=body.revision, motif=body.motif,
        date_facture=body.date_facture, montant_ht=body.montant_ht,
        montant_taxes=body.montant_taxes, montant_ttc=body.montant_ttc,
        base_fiscale=body.base_fiscale, conditions_fiscales=body.conditions_fiscales,
        statut=body.statut, acteur_id=request.state.p7_invoice_actor_id,
        lignes=[line.model_dump() for line in body.lignes] if body.lignes is not None else None), session, commit=True)


@router.post("/{facture_id}/justificatifs", status_code=201,
             dependencies=[Depends(guard("facture_fournisseur.justificatif.gerer"))])
async def upload_evidence(organisation_id: UUID, facture_id: UUID, request: Request,
                          session: Session = Depends(get_db_session),
                          media_type: str = Header(alias="X-Document-Media-Type", max_length=80),
                          filename: str = Header(default="justificatif", alias="X-Document-Name", max_length=255)):
    content = await request.body()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(413, "Le justificatif dépasse 20 Mo.")
    return run(lambda: SupplierInvoiceService(session).deposer_justificatif(
        organisation_id=organisation_id, site_id=request.state.p7_invoice_site_id,
        facture_id=facture_id, acteur_id=request.state.p7_invoice_actor_id,
        content=content, media_type=media_type, filename=filename), session, commit=True)


@router.get("/{facture_id}/justificatifs/{evidence_id}",
            dependencies=[Depends(guard("facture_fournisseur.consulter", "facture_fournisseur.justificatif.gerer"))])
def download_evidence(organisation_id: UUID, facture_id: UUID, evidence_id: UUID,
                      request: Request, session: Session = Depends(get_db_session)):
    content, media_type, filename = run(lambda: SupplierInvoiceService(session).lire_justificatif(
        organisation_id=organisation_id, site_id=request.state.p7_invoice_site_id,
        facture_id=facture_id, evidence_id=evidence_id), session)
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
