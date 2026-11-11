"""Règles et aperçu des promotions commerciales P9."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID, uuid4

from neosys_pharma.domain.catalogue import texte


def promotion_rate(value: Decimal | str | int) -> Decimal:
    rate = Decimal(str(value))
    if not rate.is_finite() or rate <= 0 or rate > 100:
        raise ValueError("Le taux de réduction doit être supérieur à 0 et inférieur ou égal à 100 %.")
    if rate != rate.quantize(Decimal(".0001")):
        raise ValueError("Le taux accepte au plus quatre décimales.")
    return rate


def validate_period(start: date, end: date | None) -> None:
    if end is not None and end < start:
        raise ValueError("La date de fin doit être postérieure ou égale à la date de début.")


def periods_overlap(a_start: date, a_end: date | None, b_start: date, b_end: date | None) -> bool:
    return a_start <= (b_end or date.max) and b_start <= (a_end or date.max)


@dataclass(kw_only=True)
class Promotion:
    organisation_id: UUID
    code: str
    nom: str
    debut: date
    taux: Decimal
    fin: date | None = None
    active: bool = False
    version: int = 1
    id_promotion: UUID = field(default_factory=uuid4)

    def __post_init__(self):
        self.code = texte(self.code, 80).upper()
        self.nom = texte(self.nom, 200)
        self.taux = promotion_rate(self.taux)
        validate_period(self.debut, self.fin)
        if type(self.active) is not bool:
            raise ValueError("Le statut actif doit être explicite.")


def money(value: Decimal) -> Decimal:
    """Use P2's monetary scale and ROUND_HALF_UP rule."""
    return Decimal(value).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)


def reduction(base_ht: Decimal, rate: Decimal) -> Decimal:
    return money(base_ht * rate / Decimal("100"))
