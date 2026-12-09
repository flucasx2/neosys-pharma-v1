"""Pure rules for immutable P3 acquisition-cost evidence."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


PRICE_BASES = frozenset({"HT", "TTC", "NON_PRECISEE"})
PROCUREMENT_MODES = frozenset({"LOCAL", "IMPORTATION"})
COST_STATUSES = frozenset({"CONNU", "INCONNU"})
CORRECTION_KINDS = frozenset({"COUT_DOCUMENTE", "COUT_CORRIGE", "COUT_REQUALIFIE_INCONNU"})


@dataclass(frozen=True)
class CostSnapshot:
    status: str
    amount: Decimal | None
    currency: str | None
    price_basis: str


def _decimal_or_none(value: object | None) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Un prix d’acquisition doit être un nombre décimal.")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Un prix d’acquisition doit être un nombre décimal.") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Un prix d’acquisition doit être fini et positif ou nul.")
    return amount


def normalize_currency(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) != 3 or not value.isascii() or not value.isalpha():
        raise ValueError("La devise source doit être un code de trois lettres.")
    return value.upper()


def snapshot_cost(
    *, amount: object | None, currency: str | None, price_basis: str | None,
) -> CostSnapshot:
    """Keep source facts verbatim; a price is valued only with its currency.

    A present amount with a missing currency remains in ``amount`` for audit,
    while status stays INCONNU. No zero, tax basis, or exchange rate is inferred.
    """
    parsed_amount = _decimal_or_none(amount)
    normalized_currency = normalize_currency(currency)
    basis = "NON_PRECISEE" if price_basis is None else price_basis
    if basis not in PRICE_BASES:
        raise ValueError("La base de prix doit être HT, TTC ou NON_PRECISEE.")
    known = parsed_amount is not None and normalized_currency is not None
    return CostSnapshot(
        status="CONNU" if known else "INCONNU",
        amount=parsed_amount,
        currency=normalized_currency,
        price_basis=basis,
    )


def validate_acquisition_layer(
    *, receipt_status: str, paid_quantity: int, free_quantity: int,
    movement_quantities: tuple[int, ...], procurement_mode: str,
) -> int:
    """Validate the stock quantity linkage without changing P7 quantities."""
    if receipt_status != "CONFIRME":
        raise ValueError("Une couche d’acquisition exige une réception P7 confirmée.")
    if procurement_mode not in PROCUREMENT_MODES:
        raise ValueError("Mode d’approvisionnement invalide.")
    if (isinstance(paid_quantity, bool) or not isinstance(paid_quantity, int) or paid_quantity < 0
            or isinstance(free_quantity, bool) or not isinstance(free_quantity, int) or free_quantity < 0):
        raise ValueError("Les quantités payantes et gratuites doivent être des entiers positifs ou nuls.")
    if paid_quantity + free_quantity == 0:
        if movement_quantities:
            raise ValueError("Une ligne sans quantité acceptée ne peut être liée à un mouvement.")
        return 0
    if not movement_quantities or any(
        isinstance(q, bool) or not isinstance(q, int) or q <= 0 for q in movement_quantities
    ):
        raise ValueError("Chaque détail de mouvement doit porter une quantité entière positive.")
    return sum(movement_quantities)


def validate_cost_correction(
    *, kind: str, amount: object | None, currency: str | None,
    price_basis: str | None, justification: str,
) -> CostSnapshot:
    if kind not in CORRECTION_KINDS:
        raise ValueError("Nature de correction de coût inconnue.")
    if not isinstance(justification, str) or not justification.strip():
        raise ValueError("Une justification est obligatoire pour corriger un coût.")
    if kind == "COUT_REQUALIFIE_INCONNU":
        if amount is not None or currency is not None:
            raise ValueError("Une requalification en coût inconnu ne peut contenir de montant ni de devise.")
        return snapshot_cost(amount=None, currency=None, price_basis=price_basis)
    snapshot = snapshot_cost(amount=amount, currency=currency, price_basis=price_basis)
    if snapshot.status != "CONNU":
        raise ValueError("Un coût documenté ou corrigé doit avoir un montant et une devise explicites.")
    return snapshot
