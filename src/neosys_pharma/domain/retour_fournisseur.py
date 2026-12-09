"""Pure business rules for P7 supplier returns."""

STATUTS = {"BROUILLON", "VALIDE", "EXPEDIE", "CONFIRME_PHYSIQUEMENT", "ACCEPTE", "REFUSE", "CLOTURE", "ANNULE"}
MOTIFS = {"ERREUR_LIVRAISON", "ENDOMMAGE", "NON_CONFORMITE", "PEREMPTION", "AUTRE"}
REGULARISATIONS = {"AVOIR", "REMBOURSEMENT_DECLARE", "REMPLACEMENT", "LIVRAISON_COMPLEMENTAIRE", "ACCORD_COMMERCIAL", "ANNULATION_REGULARISATION"}


class RetourInvalide(ValueError):
    pass


def qte_positive(value: int, field: str) -> int:
    if type(value) is not int or value <= 0 or value > 1_000_000_000:
        raise RetourInvalide(f"{field} doit être un entier positif (maximum 1 milliard).")
    return value


def stock_quantity(paid: int, free: int, numerator: int, denominator: int) -> int:
    """Convert supplier packs to stock units using only the receipt snapshot."""
    qte_positive(numerator, "Facteur de conversion")
    qte_positive(denominator, "Facteur de conversion")
    if type(paid) is not int or type(free) is not int or paid < 0 or free < 0 or paid + free <= 0:
        raise RetourInvalide("Quantités payante/gratuite invalides.")
    normalized, remainder = divmod((paid + free) * numerator, denominator)
    if remainder or normalized <= 0:
        raise RetourInvalide("La quantité retournée ne correspond pas à un nombre entier d'unités de stock.")
    return normalized


def remaining(received: int, already_returned: int) -> int:
    if received < 0 or already_returned < 0:
        raise RetourInvalide("Quantités de réception invalides.")
    available = received - already_returned
    if available < 0:
        raise RetourInvalide("Les retours antérieurs dépassent la quantité reçue.")
    return available


def validate_return_allocation(*, paid: int, free: int, received_paid: int, received_free: int,
                               already_paid: int, already_free: int, stock_qty: int,
                               received_stock: int, already_returned_stock: int) -> None:
    """Validate both commercial quantities at receipt-line level and the lot stock cap."""
    for value, label in ((paid, "payante"), (free, "gratuite")):
        if type(value) is not int or value < 0:
            raise RetourInvalide(f"Quantité {label} invalide.")
    if paid + free <= 0:
        raise RetourInvalide("Un retour doit contenir une quantité payante ou gratuite positive.")
    if paid > remaining(received_paid, already_paid) or free > remaining(received_free, already_free):
        raise RetourInvalide("Le retour dépasse les quantités payantes ou gratuites acceptées après les retours antérieurs.")
    if stock_qty > remaining(received_stock, already_returned_stock):
        raise RetourInvalide("Le retour dépasse la quantité acceptée dans le lot après les retours antérieurs.")


def next_status(current: str, action: str) -> str:
    transitions = {
        ("BROUILLON", "VALIDER"): "VALIDE",
        ("BROUILLON", "ANNULER"): "ANNULE",
        ("VALIDE", "EXPEDIER"): "EXPEDIE",
        ("VALIDE", "ANNULER"): "ANNULE",
        ("EXPEDIE", "CONFIRMER_PHYSIQUEMENT"): "CONFIRME_PHYSIQUEMENT",
        ("CONFIRME_PHYSIQUEMENT", "ACCEPTER"): "ACCEPTE",
        ("CONFIRME_PHYSIQUEMENT", "REFUSER"): "REFUSE",
        ("ACCEPTE", "CLOTURER"): "CLOTURE",
        ("REFUSE", "CLOTURER"): "CLOTURE",
    }
    try:
        return transitions[(current, action)]
    except KeyError as exc:
        raise RetourInvalide(f"Transition de retour non autorisée ({current} → {action}).") from exc
