"""Règles pures du rapprochement financier P8–P7.

Les affectations proforma sont des liens documentaires et ne diminuent jamais
le montant d'un paiement disponible pour un rapprochement de facture.
"""
from decimal import Decimal, InvalidOperation


class ErreurRapprochementFinancier(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def montant_decimal(value, *, nom="montant") -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ErreurRapprochementFinancier("MONTANT_INVALIDE", f"Le {nom} doit être un montant décimal valide.") from exc
    if not result.is_finite():
        raise ErreurRapprochementFinancier("MONTANT_INVALIDE", f"Le {nom} doit être fini.")
    if result != result.quantize(Decimal("0.0001")):
        raise ErreurRapprochementFinancier("PRECISION_MONTANT", f"Le {nom} ne peut pas dépasser quatre décimales.")
    return result


def solde_paiement(montant_paye, rapprochements_factures_actifs) -> Decimal:
    """Solde du paiement après rapprochements financiers seulement."""
    paid = montant_decimal(montant_paye, nom="montant payé")
    used = sum((montant_decimal(x) for x in rapprochements_factures_actifs), Decimal("0"))
    if paid <= 0 or used < 0 or used > paid:
        raise ErreurRapprochementFinancier("INVARIANT_PAIEMENT", "Les rapprochements financiers dépassent le montant réellement payé.")
    return paid - used


def solde_facture(montant_ttc, rapprochements_facture_actifs) -> Decimal:
    """Le TTC explicitement déclaré est le seul plafond payable inféré."""
    if montant_ttc is None:
        raise ErreurRapprochementFinancier("MONTANT_TTC_REQUIS", "Le montant TTC de la facture n'est pas déclaré; le solde payable ne peut pas être établi.")
    cap = montant_decimal(montant_ttc, nom="TTC de facture")
    used = sum((montant_decimal(x) for x in rapprochements_facture_actifs), Decimal("0"))
    if cap < 0 or used < 0 or used > cap:
        raise ErreurRapprochementFinancier("INVARIANT_FACTURE", "Les rapprochements dépassent le TTC déclaré de la facture.")
    return cap - used


def valider_affectation_facture(*, montant, devise_paiement, devise_facture,
                                statut_paiement, statut_facture,
                                disponible_paiement, solde_facture_courant) -> Decimal:
    amount = montant_decimal(montant)
    if amount <= 0:
        raise ErreurRapprochementFinancier("MONTANT_POSITIF_REQUIS", "Le montant affecté doit être strictement positif.")
    if statut_paiement != "ENREGISTRE":
        raise ErreurRapprochementFinancier("PAIEMENT_INACTIF", "Un paiement annulé ne peut pas être rapproché.")
    if statut_facture not in {"ENREGISTREE", "RAPPROCHEE"}:
        raise ErreurRapprochementFinancier("FACTURE_NON_ELIGIBLE", "Le statut courant de la facture ne permet pas un rapprochement financier.")
    if devise_paiement != devise_facture:
        raise ErreurRapprochementFinancier("DEVISE_INCOMPATIBLE", "Le paiement et la facture doivent avoir la même devise; aucune conversion implicite n'est appliquée.")
    if amount > montant_decimal(disponible_paiement, nom="solde du paiement"):
        raise ErreurRapprochementFinancier("PLAFOND_PAIEMENT_DEPASSE", "Le montant dépasse le solde du paiement non encore rapproché à des factures.")
    if amount > montant_decimal(solde_facture_courant, nom="solde de facture"):
        raise ErreurRapprochementFinancier("PLAFOND_FACTURE_DEPASSE", "Le montant dépasse le solde TTC de la facture.")
    return amount


def versions_a_reevaluer(version_courante, affectations_actives):
    """Retourne les affectations actives épinglées à une version antérieure."""
    return tuple(row for row in affectations_actives if row.version_facture_id != version_courante)
