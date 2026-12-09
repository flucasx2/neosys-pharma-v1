"""Pure quantity rules for supplier reception; no persistence or side effects."""
from decimal import Decimal


def _stock_quantity(value: int | Decimal) -> int:
    if type(value) is int:
        return value
    if isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value():
        return int(value)
    raise ValueError("Les quantités de réception doivent être des entiers positifs ou nuls.")


def quantite_reliquat(attendue_stock: int, acceptee_cumulee_stock: int) -> int:
    """Return remaining commanded stock units, rejecting over-receipt."""
    attendue_stock = _stock_quantity(attendue_stock)
    acceptee_cumulee_stock = _stock_quantity(acceptee_cumulee_stock)
    if attendue_stock < 0 or acceptee_cumulee_stock < 0:
        raise ValueError("Les quantités de réception doivent être des entiers positifs ou nuls.")
    if acceptee_cumulee_stock > attendue_stock:
        raise ValueError("La quantité acceptée cumulée dépasse la quantité attendue.")
    return attendue_stock - acceptee_cumulee_stock


def ventiler_quantites_lots(lots: list[dict], *, acceptee_payante: int,
                            acceptee_gratuite: int, facteur_numerateur: int,
                            facteur_denominateur: int) -> list[dict]:
    """Validate an explicit paid/free lot split and derive exact stock units.

    Historical records are not passed through this function: the function is
    only for newly prepared receipts where every lot must have an explicit
    split. No paid/free distribution is inferred from total physical units.
    """
    values = (acceptee_payante, acceptee_gratuite, facteur_numerateur, facteur_denominateur)
    if any(type(value) is not int for value in values):
        raise ValueError("Les quantités et facteurs doivent être des entiers stricts.")
    if acceptee_payante < 0 or acceptee_gratuite < 0:
        raise ValueError("Les quantités acceptées ne peuvent pas être négatives.")
    if facteur_numerateur <= 0 or facteur_denominateur <= 0:
        raise ValueError("Le facteur de conversion doit être positif.")
    if not isinstance(lots, list):
        raise ValueError("La ventilation des lots doit être une liste.")

    normalized = []
    total_paid = 0
    total_free = 0
    for lot in lots:
        paid = lot.get("quantite_payante_commande")
        free = lot.get("quantite_gratuite_commande")
        if type(paid) is not int or type(free) is not int or paid < 0 or free < 0:
            raise ValueError("Chaque lot doit préciser des quantités payantes et gratuites entières, positives ou nulles.")
        if paid + free <= 0:
            raise ValueError("Chaque lot doit contenir une quantité payante ou gratuite positive.")
        paid_numerator = paid * facteur_numerateur
        free_numerator = free * facteur_numerateur
        if paid_numerator % facteur_denominateur or free_numerator % facteur_denominateur:
            raise ValueError("La conversion payante ou gratuite du lot ne produit pas une unité de stock entière.")
        paid_stock = paid_numerator // facteur_denominateur
        free_stock = free_numerator // facteur_denominateur
        normalized.append({**lot, "quantite_payante_commande": paid,
            "quantite_gratuite_commande": free, "quantite_payante_stock": paid_stock,
            "quantite_gratuite_stock": free_stock, "quantite_stock": paid_stock + free_stock,
            "facteur_numerateur": facteur_numerateur, "facteur_denominateur": facteur_denominateur})
        total_paid += paid
        total_free += free
    if total_paid != acceptee_payante or total_free != acceptee_gratuite:
        raise ValueError("La somme payante et la somme gratuite des lots doivent égaler séparément la ligne acceptée.")
    return normalized
