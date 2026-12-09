"""Règles pures de rapprochement des factures fournisseurs définitives."""
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json


@dataclass(frozen=True)
class EcartFacture:
    code: str
    attendu: Decimal | int | str | None
    constate: Decimal | int | str | None
    explicable: bool = False


def empreinte_contenu(payload: dict) -> str:
    """Empreinte déterministe pour rendre une clé d'idempotence vérifiable."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def ecarts_ligne_facture(*, commande_payante: int, commande_gratuite: int,
                         prix_commande: Decimal | None, devise_commande: str | None,
                         base_commande: str | None, facture_payante: int,
                         facture_gratuite: int, prix_facture: Decimal | None,
                         devise_facture: str, base_facture: str,
                         recu_accepte_payant: int | None = None,
                         recu_accepte_gratuit: int | None = None) -> tuple[EcartFacture, ...]:
    """Compare les faits sans modifier P6/P7 ni transformer un écart en écriture.

    Une facture antérieure à la réception peut excéder le reçu à date : le code
    d'écart le signale sans l'interdire, afin de permettre le rapprochement ultérieur.
    """
    if min(commande_payante, commande_gratuite, facture_payante, facture_gratuite) < 0:
        raise ValueError("Les quantités facturées et commandées ne peuvent être négatives.")
    if prix_facture is not None and prix_facture < 0:
        raise ValueError("Le prix facturé ne peut être négatif.")
    if devise_facture != devise_facture.upper() or len(devise_facture) != 3:
        raise ValueError("La devise de facture doit être un code ISO 4217 en majuscules.")
    if base_facture not in {"HT", "TTC", "NON_PRECISEE"}:
        raise ValueError("La base fiscale de facture est invalide.")
    ecarts: list[EcartFacture] = []
    if facture_payante > commande_payante:
        ecarts.append(EcartFacture("QUANTITE_PAYANTE_SUPERIEURE_COMMANDE", commande_payante, facture_payante))
    if facture_gratuite > commande_gratuite:
        ecarts.append(EcartFacture("QUANTITE_GRATUITE_SUPERIEURE_COMMANDE", commande_gratuite, facture_gratuite))
    if recu_accepte_payant is not None and facture_payante > recu_accepte_payant:
        ecarts.append(EcartFacture("QUANTITE_PAYANTE_NON_ENCORE_RECUE", recu_accepte_payant, facture_payante, True))
    if recu_accepte_gratuit is not None and facture_gratuite > recu_accepte_gratuit:
        ecarts.append(EcartFacture("QUANTITE_GRATUITE_NON_ENCORE_RECUE", recu_accepte_gratuit, facture_gratuite, True))
    comparable = (prix_commande is not None and prix_facture is not None
                  and devise_commande == devise_facture and base_commande == base_facture
                  and base_facture != "NON_PRECISEE")
    if comparable and prix_commande != prix_facture:
        ecarts.append(EcartFacture("PRIX_UNITAIRE_DIFFERENT", prix_commande, prix_facture))
    elif prix_commande is not None and prix_facture is not None and not comparable:
        ecarts.append(EcartFacture("PRIX_NON_COMPARABLE", None, None, True))
    return tuple(ecarts)


def valider_montants(*, montant_ht: Decimal | None, montant_taxes: Decimal | None,
                     montant_ttc: Decimal | None, base_fiscale: str) -> None:
    if base_fiscale not in {"HT", "TTC", "NON_PRECISEE"}:
        raise ValueError("La base fiscale doit être HT, TTC ou NON_PRECISEE.")
    for amount in (montant_ht, montant_taxes, montant_ttc):
        if amount is not None and amount < 0:
            raise ValueError("Les montants de facture ne peuvent être négatifs.")
    if not any(value is not None for value in (montant_ht, montant_taxes, montant_ttc)):
        raise ValueError("Renseignez au moins un montant déclaré par le fournisseur.")
