"""Règles métier des commandes fournisseurs P6-03."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from enum import StrEnum
from uuid import UUID, uuid4


class StatutCommandeFournisseur(StrEnum):
    EN_PREPARATION = "EN_PREPARATION"
    VALIDEE = "VALIDEE"
    TRANSMISE = "TRANSMISE"
    ANNULEE = "ANNULEE"


def quantite_ug(quantite_payante: int, quantite_achetee: int | None, quantite_gratuite: int | None) -> int:
    if quantite_payante < 1:
        raise ValueError("La quantité commandée doit être strictement positive.")
    if quantite_achetee is None or quantite_gratuite is None:
        return 0
    if quantite_achetee < 1 or quantite_gratuite < 1:
        raise ValueError("La règle UG doit comporter des quantités strictement positives.")
    return (quantite_payante // quantite_achetee) * quantite_gratuite


def montant_ligne(quantite: int, prix_unitaire: Decimal) -> Decimal:
    if isinstance(quantite, bool) or quantite < 1:
        raise ValueError("La quantité commandée doit être strictement positive.")
    price = Decimal(str(prix_unitaire))
    if not price.is_finite() or price < 0 or price.as_tuple().exponent < -2:
        raise ValueError("Le prix unitaire doit être positif ou nul, avec deux décimales au maximum.")
    return (price * quantite).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class CommandeFournisseur:
    organisation_id: UUID
    site_id: UUID
    fournisseur_id: UUID
    cree_par: UUID
    reference: str
    liste_source_id: UUID | None = None
    date_livraison_souhaitee: object | None = None
    id_commande: UUID | None = None

    def __post_init__(self):
        object.__setattr__(self, "id_commande", self.id_commande or uuid4())
        reference = self.reference.strip() if isinstance(self.reference, str) else ""
        if not reference or len(reference) > 40:
            raise ValueError("La référence interne de commande est obligatoire.")
        object.__setattr__(self, "reference", reference)


@dataclass(frozen=True)
class LigneCommandeFournisseur:
    organisation_id: UUID
    produit_id: UUID
    conditionnement_id: UUID
    quantite: int
    id_ligne: UUID | None = None
    source_ligne_id: UUID | None = None
    quantite_suggeree_initiale: int | None = None

    def __post_init__(self):
        object.__setattr__(self, "id_ligne", self.id_ligne or uuid4())
        if isinstance(self.quantite, bool) or self.quantite < 1:
            raise ValueError("La quantité commandée doit être strictement positive.")
        if self.quantite_suggeree_initiale is not None and self.quantite_suggeree_initiale < 1:
            raise ValueError("La quantité suggérée d’origine doit être strictement positive.")
        if (self.source_ligne_id is None) != (self.quantite_suggeree_initiale is None):
            raise ValueError("La source de réapprovisionnement et sa quantité d’origine sont indissociables.")
