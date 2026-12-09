"""Types monétaires purs : aucune dépendance à l'infrastructure ou au web."""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from enum import StrEnum


class ErreurMonetaire(ValueError):
    pass


class NatureTaux(StrEnum):
    INDICATIF = "INDICATIF"
    BANCAIRE_REEL = "BANCAIRE_REEL"


class FinaliteConversion(StrEnum):
    ESTIMATION = "ESTIMATION"
    VALIDATION = "VALIDATION"


DEVISES_INITIALES = {
    "XAF": ("950", "Franc CFA BEAC", 0),
    "EUR": ("978", "Euro", 2),
    "USD": ("840", "Dollar des États-Unis", 2),
    "CNY": ("156", "Yuan renminbi", 2),
}
PRECISION_TAUX = Decimal("0.000000000001")
PRECISION_COUT_UNITAIRE = Decimal("0.000001")
VERSION_ARRONDI = "HALF_UP_V1"


def decimal_exact(value: Decimal | str | int) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise ErreurMonetaire("Les montants et taux doivent être fournis sans flottant binaire.")
    try:
        result = value if isinstance(value, Decimal) else Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ErreurMonetaire("Valeur décimale invalide.") from exc
    if not result.is_finite():
        raise ErreurMonetaire("La valeur doit être finie.")
    return result


def quantifier_cout_unitaire(value: Decimal | str | int) -> tuple[Decimal, Decimal]:
    """Return the CT01 six-place unit cost and its exact reconciliation residual."""
    exact = decimal_exact(value)
    with localcontext() as ctx:
        ctx.prec = 38
        rounded = exact.quantize(PRECISION_COUT_UNITAIRE, rounding=ROUND_HALF_UP)
        return rounded, exact - rounded


def normaliser_devise(code: str) -> str:
    normalized = code.strip().upper() if isinstance(code, str) else ""
    if normalized not in DEVISES_INITIALES:
        raise ErreurMonetaire("Devise ISO non prise en charge.")
    return normalized


@dataclass(frozen=True, slots=True)
class Montant:
    valeur: Decimal
    devise: str

    def __post_init__(self):
        object.__setattr__(self, "valeur", decimal_exact(self.valeur))
        object.__setattr__(self, "devise", normaliser_devise(self.devise))


@dataclass(frozen=True, slots=True)
class TauxChange:
    devise_source: str
    devise_cible: str
    valeur: Decimal
    source: str
    date_valeur: date
    acquis_le: datetime
    nature: NatureTaux
    valide_jusqua: datetime
    justificatif: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "devise_source", normaliser_devise(self.devise_source))
        object.__setattr__(self, "devise_cible", normaliser_devise(self.devise_cible))
        # SQLite strips timezone metadata; persisted instants are UTC by contract.
        for field in ("acquis_le", "valide_jusqua"):
            instant = getattr(self, field)
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
            else:
                instant = instant.astimezone(timezone.utc)
            object.__setattr__(self, field, instant)
        rate = decimal_exact(self.valeur)
        if rate <= 0:
            raise ErreurMonetaire("Le taux doit être strictement positif.")
        quantized = rate.quantize(PRECISION_TAUX, rounding=ROUND_HALF_UP)
        if quantized <= 0 or quantized.adjusted() >= 8:
            raise ErreurMonetaire("Le taux doit rester positif et tenir dans NUMERIC(20,12).")
        object.__setattr__(self, "valeur", quantized)
        if self.devise_source == self.devise_cible:
            raise ErreurMonetaire("Un taux persistant ne représente pas une conversion identitaire.")
        if not self.source.strip():
            raise ErreurMonetaire("La provenance du taux est obligatoire.")
        if self.valide_jusqua < self.acquis_le:
            raise ErreurMonetaire("La fin de validité précède l'acquisition du taux.")

    def est_valide(self, a_la_date: datetime, date_operation: date) -> bool:
        return self.date_valeur <= date_operation and self.valide_jusqua >= a_la_date


@dataclass(frozen=True, slots=True)
class SnapshotConversion:
    montant_original: Montant
    montant_converti: Montant
    taux: Decimal
    nature: NatureTaux
    source_taux: str
    date_valeur: date
    acquis_le: datetime
    residu_arrondi: Decimal
    version_arrondi: str = VERSION_ARRONDI


def convertir(montant: Montant, cible: str, taux: TauxChange | None, a_la_date: datetime,
              date_operation: date, nature_requise: NatureTaux) -> SnapshotConversion:
    cible = normaliser_devise(cible)
    if cible == montant.devise:
        if taux is not None:
            raise ErreurMonetaire("Une conversion identitaire ne sollicite ni ne consomme de taux.")
        return SnapshotConversion(montant, Montant(montant.valeur, cible), Decimal("1"), nature_requise,
                                  "IDENTITE", date_operation, a_la_date, Decimal("0"))
    if taux is None:
        raise ErreurMonetaire("Aucun taux recevable pour cette paire de devises.")
    if (taux.devise_source, taux.devise_cible) != (montant.devise, cible):
        raise ErreurMonetaire("L'orientation du taux ne correspond pas à source → cible.")
    if taux.nature != nature_requise:
        raise ErreurMonetaire("La nature du taux ne correspond pas à la finalité.")
    if not taux.est_valide(a_la_date, date_operation):
        raise ErreurMonetaire("Le taux est absent de la période valide ou périmé.")
    minor_unit = DEVISES_INITIALES[cible][2]
    quantum = Decimal(1).scaleb(-minor_unit)
    with localcontext() as ctx:
        ctx.prec = 38
        exact = montant.valeur * taux.valeur
        rounded = exact.quantize(quantum, rounding=ROUND_HALF_UP)
        residual = exact - rounded
    return SnapshotConversion(montant, Montant(rounded, cible), taux.valeur, taux.nature,
                              taux.source, taux.date_valeur, taux.acquis_le, residual)
