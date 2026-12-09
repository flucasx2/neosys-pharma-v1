"""Règles P6-02 pour le paramétrage et la préparation des besoins."""
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID, uuid4


def quantite_suggeree(stock_cible: int, stock_vendable: int) -> int:
    if stock_cible < 0 or stock_vendable < 0:
        raise ValueError("Les stocks ne peuvent pas être négatifs.")
    return max(0, stock_cible - stock_vendable)


@dataclass(frozen=True)
class ParametrageStockSite:
    organisation_id: UUID
    site_id: UUID
    produit_id: UUID
    conditionnement_id: UUID
    stock_minimum: int
    stock_cible: int
    quantite_habituelle: int | None = None
    actif: bool = True
    date_prise_effet: date = field(default_factory=date.today)
    id_parametrage: UUID | None = None

    def __post_init__(self):
        object.__setattr__(self, "id_parametrage", self.id_parametrage or uuid4())
        if self.stock_minimum < 0 or self.stock_cible < 0:
            raise ValueError("Les seuils de stock ne peuvent pas être négatifs.")
        if self.stock_cible < self.stock_minimum:
            raise ValueError("Le stock cible ne peut pas être inférieur au stock minimum.")
        if self.quantite_habituelle is not None and self.quantite_habituelle < 0:
            raise ValueError("La quantité habituelle ne peut pas être négative.")


@dataclass(frozen=True)
class ListeCommande:
    organisation_id: UUID
    site_id: UUID
    nom: str
    id_liste: UUID | None = None
    statut: str = "EN_PREPARATION"

    def __post_init__(self):
        object.__setattr__(self, "id_liste", self.id_liste or uuid4())
        nom = self.nom.strip()
        if not nom or len(nom) > 200:
            raise ValueError("Le nom de la liste est obligatoire (200 caractères maximum).")
        object.__setattr__(self, "nom", nom)
        if self.statut != "EN_PREPARATION":
            raise ValueError("Une liste P6-02 doit rester en préparation.")


@dataclass(frozen=True)
class LigneListeCommande:
    organisation_id: UUID
    liste_id: UUID
    produit_id: UUID
    conditionnement_id: UUID
    quantite: int
    id_ligne: UUID | None = None

    def __post_init__(self):
        object.__setattr__(self, "id_ligne", self.id_ligne or uuid4())
        if self.quantite < 1:
            raise ValueError("La quantité souhaitée doit être supérieure à zéro.")
