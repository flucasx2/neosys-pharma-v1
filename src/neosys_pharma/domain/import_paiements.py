"""Règles pures des règlements fournisseurs du sous-domaine P8."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation


class ErreurPaiementImport(ValueError):
    """Erreur métier lisible pour un règlement ou son affectation."""


def montant_exact(value) -> Decimal:
    if isinstance(value, (bool, float)):
        raise ErreurPaiementImport("Le montant doit être une valeur décimale exacte, sans flottant binaire.")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ErreurPaiementImport("Le montant indiqué n'est pas un nombre décimal valide.") from exc
    if not result.is_finite():
        raise ErreurPaiementImport("Le montant doit être fini.")
    return result


def valider_paiement(*, reference: str, montant, devise: str, moyen_paiement: str,
                     date_paiement=None) -> tuple[str, Decimal, str, str]:
    reference = " ".join((reference or "").split())
    devise = (devise or "").strip().upper()
    moyen = " ".join((moyen_paiement or "").split())
    value = montant_exact(montant)
    if not reference or len(reference) > 120:
        raise ErreurPaiementImport("La référence du règlement est obligatoire (120 caractères maximum).")
    if value <= 0 or value.as_tuple().exponent < -4:
        raise ErreurPaiementImport("Le montant payé doit être positif et comporter au plus quatre décimales.")
    if len(devise) != 3 or not devise.isascii() or not devise.isalpha():
        raise ErreurPaiementImport("Sélectionnez une devise ISO à trois lettres.")
    if not moyen or len(moyen) > 40:
        raise ErreurPaiementImport("Le moyen de paiement doit être précisé (40 caractères maximum).")
    if type(date_paiement) is not date:
        raise ErreurPaiementImport("La date du paiement est obligatoire.")
    return reference, value, devise, moyen


def valider_affectation(*, montant, solde_paiement, solde_document,
                         devise_paiement: str, devise_document: str) -> Decimal:
    value = montant_exact(montant)
    if value <= 0 or value.as_tuple().exponent < -4:
        raise ErreurPaiementImport("Le montant affecté doit être positif et comporter au plus quatre décimales.")
    if devise_paiement != devise_document:
        raise ErreurPaiementImport("Le règlement et la proforma doivent être dans la même devise. Enregistrez une conversion P1 distincte si nécessaire.")
    if value > montant_exact(solde_paiement):
        raise ErreurPaiementImport("L'affectation dépasse le montant du paiement encore disponible.")
    if value > montant_exact(solde_document):
        raise ErreurPaiementImport("L'affectation dépasse le montant accepté encore dû sur cette proforma.")
    return value


def montant_proforma_accepte(lines) -> Decimal:
    total = Decimal("0")
    for quantity, unit_price in lines:
        if unit_price is None:
            raise ErreurPaiementImport("Une ligne acceptée sans prix ne peut pas servir de plafond d'affectation.")
        if isinstance(quantity, bool) or not isinstance(quantity, int):
            raise ErreurPaiementImport("La quantité payante acceptée doit être un entier.")
        q = quantity
        price = montant_exact(unit_price)
        if q < 0 or price < 0:
            raise ErreurPaiementImport("La quantité ou le prix de la proforma est invalide.")
        total += Decimal(q) * price
    return total


def regrouper_par_devise(rows, *, amount_key="montant", currency_key="devise") -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for row in rows:
        currency = row[currency_key]
        totals[currency] = totals.get(currency, Decimal("0")) + montant_exact(row[amount_key])
    return totals
