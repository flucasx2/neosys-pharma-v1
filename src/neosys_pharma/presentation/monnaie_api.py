"""API d'administration P1; aucune confiance accordée au tenant fourni par le client."""
from datetime import date, datetime
from decimal import Decimal
import os
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from neosys_pharma.application.monnaie_service import FrankfurterIndicatif, MonnaieService
from neosys_pharma.domain.monnaie import ErreurMonetaire, FinaliteConversion, decimal_exact
from neosys_pharma.infrastructure.database import get_db_session
from neosys_pharma.infrastructure.monnaie_models import SnapshotConversionModel
from neosys_pharma.presentation.authentification_api import utilisateur_courant

router = APIRouter(prefix="/api/organisation/organisations/{organisation_id}/monnaie", tags=["Monnaie P1"])


class ConfigurationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pays_iso: str = Field(min_length=2, max_length=2)
    devise_reference: str = Field(min_length=3, max_length=3)
    validite_taux_indicatif_heures: int = Field(default=72, ge=1, le=168)


class TauxManuelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    devise_source: str = Field(min_length=3, max_length=3)
    devise_cible: str = Field(min_length=3, max_length=3)
    taux: str = Field(min_length=1, max_length=40)
    date_valeur: date
    valide_jusqua: datetime
    justification: str = Field(min_length=8, max_length=1000)

    @field_validator("valide_jusqua")
    @classmethod
    def expiration_timezone_required(cls, value: datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Une fin de validité avec fuseau explicite est requise.")
        return value


class ActualisationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    devise_source: str = Field(min_length=3, max_length=3)
    devise_cible: str = Field(min_length=3, max_length=3)


class ConversionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    montant: str = Field(min_length=1, max_length=40)
    devise_source: str = Field(min_length=3, max_length=3)
    devise_cible: str = Field(min_length=3, max_length=3)
    finalite: FinaliteConversion


def _error(exc: ErreurMonetaire):
    message = str(exc)
    status = 409 if "verrouill" in message.lower() or "idempotence" in message.lower() else 422
    if "fournisseur indicatif désactivé" in message.lower():
        status = 503
    raise HTTPException(status, message) from exc


def _fournisseur_indicatif():
    if os.getenv("NEOSYS_FX_PROVIDER_ENABLED", "false").lower() != "true":
        raise ErreurMonetaire("Fournisseur indicatif désactivé par configuration.")
    return FrankfurterIndicatif()


def _configuration(row):
    if row is None:
        return None
    return {"pays_iso": row.pays_iso, "devise_reference": row.devise_reference,
            "validite_taux_indicatif_heures": row.validite_taux_indicatif_heures,
            "verrouillee_le": row.verrouillee_le.isoformat() if row.verrouillee_le else None,
            "modifiee_le": row.modifiee_le.isoformat()}


def _taux(row):
    return {"id": str(row.id), "devise_source": row.devise_source, "devise_cible": row.devise_cible,
            "taux": str(row.taux), "source": row.source, "date_valeur": row.date_valeur.isoformat(),
            "acquis_le": row.acquis_le.isoformat(), "valide_jusqua": row.valide_jusqua.isoformat(),
            "nature": row.nature, "auteur_id": str(row.auteur_id) if row.auteur_id else None,
            "justification": row.justification}


def _snapshot(row):
    return {"id": str(row.id), "devise_source": row.devise_source, "devise_cible": row.devise_cible,
            "montant_original": str(row.montant_original), "taux": str(row.taux),
            "montant_converti": str(row.montant_converti), "residu_arrondi": str(row.residu_arrondi),
            "version_arrondi": row.version_arrondi, "nature": row.nature, "source_taux": row.source_taux,
            "finalite": row.finalite,
            "date_valeur": row.date_valeur.isoformat(), "acquis_le": row.acquis_le.isoformat(),
            "cree_le": row.cree_le.isoformat()}


@router.get("/devises")
def devises(session: Session = Depends(get_db_session)):
    return MonnaieService.cataloguer_devises(session)


@router.get("")
def lire_configuration(organisation_id: UUID, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    return _configuration(MonnaieService(session).configuration(organisation_id))


@router.put("")
def configurer(organisation_id: UUID, data: ConfigurationInput, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    try:
        row = MonnaieService(session).configurer(organisation_id, data.pays_iso, data.devise_reference, data.validite_taux_indicatif_heures)
        session.commit()
        return _configuration(row)
    except ErreurMonetaire as exc:
        _error(exc)


@router.get("/taux")
def lister_taux(organisation_id: UUID, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    return [_taux(row) for row in MonnaieService(session).taux(organisation_id)]


@router.post("/taux/manuels", status_code=201)
def saisir_taux(organisation_id: UUID, data: TauxManuelInput,
                idempotency_key: UUID = Header(alias="Idempotency-Key"),
                user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    try:
        row = MonnaieService(session).saisir_taux_manuel(organisation_id, user.id_utilisateur,
            data.devise_source, data.devise_cible, data.taux, data.date_valeur,
            data.valide_jusqua, data.justification, idempotency_key)
        session.commit()
        return _taux(row)
    except ErreurMonetaire as exc:
        _error(exc)


@router.post("/taux/actualiser", status_code=201)
def actualiser(organisation_id: UUID, data: ActualisationInput, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    try:
        provider = _fournisseur_indicatif()
        service = MonnaieService(session)
        config = service.configuration(organisation_id)
        if config is None:
            raise ErreurMonetaire("La configuration monétaire doit être créée avant l'acquisition d'un taux.")
        # The route owns this read transaction and ends it before network I/O.
        session.rollback()
        value, value_date = provider.recuperer(data.devise_source, data.devise_cible)
        row = MonnaieService(session).enregistrer_taux_indicatif(
            organisation_id, data.devise_source, data.devise_cible, value, value_date,
            provider.code)
        session.commit()
        return _taux(row)
    except ErreurMonetaire as exc:
        _error(exc)


@router.get("/conversions")
def lister_conversions(organisation_id: UUID, user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    rows = session.scalars(select(SnapshotConversionModel).where(
        SnapshotConversionModel.organisation_id == organisation_id).order_by(SnapshotConversionModel.cree_le.desc()).limit(100))
    return [_snapshot(row) for row in rows]


@router.post("/conversions", status_code=201)
def convertir(organisation_id: UUID, data: ConversionInput, idempotency_key: UUID = Header(alias="Idempotency-Key"),
              user=Depends(utilisateur_courant), session: Session = Depends(get_db_session)):
    try:
        value = decimal_exact(data.montant)
        if not value.is_finite() or value < 0:
            raise ErreurMonetaire("Le montant doit être fini et positif ou nul.")
        row = MonnaieService(session).convertir(organisation_id, user.id_utilisateur, value,
            data.devise_source, data.devise_cible, data.finalite, idempotency_key)
        session.commit()
        return _snapshot(row)
    except (ErreurMonetaire, ValueError) as exc:
        _error(exc if isinstance(exc, ErreurMonetaire) else ErreurMonetaire("Montant décimal invalide."))
