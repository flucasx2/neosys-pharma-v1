from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4


def _required(value: str, label: str, limit: int) -> str:
    value = value.strip() if isinstance(value, str) else ""
    if not value:
        raise ValueError(f"{label} est obligatoire.")
    if len(value) > limit:
        raise ValueError(f"{label} dépasse {limit} caractères.")
    return value


def _period(start: date, end: date | None) -> None:
    if end is not None and end < start:
        raise ValueError("La date de fin doit être égale ou postérieure à la date de début.")


@dataclass(frozen=True)
class Fournisseur:
    organisation_id: UUID
    code: str
    nom: str
    id_fournisseur: UUID = None
    raison_sociale: str | None = None
    contact: str | None = None
    telephone: str | None = None
    email: str | None = None
    adresse: str | None = None
    actif: bool = True

    def __post_init__(self):
        object.__setattr__(self, "id_fournisseur", self.id_fournisseur or uuid4())
        object.__setattr__(self, "code", _required(self.code, "Le code fournisseur", 80).upper())
        object.__setattr__(self, "nom", _required(self.nom, "Le nom du fournisseur", 200))
        for field, label, limit in (("raison_sociale", "La raison sociale", 200), ("contact", "Le contact", 200), ("telephone", "Le téléphone", 80), ("email", "L’adresse e-mail", 254), ("adresse", "L’adresse", 1000)):
            value = getattr(self, field)
            if value is not None:
                value = value.strip()
                if not value or len(value) > limit:
                    raise ValueError(f"{label} est invalide.")
                object.__setattr__(self, field, value)
        if self.email and ("@" not in self.email or "\n" in self.email):
            raise ValueError("L’adresse e-mail est invalide.")


@dataclass(frozen=True)
class ConditionsCommercialesFournisseur:
    organisation_id: UUID
    fournisseur_id: UUID
    version: int
    date_debut: date
    conditions: str
    id_conditions: UUID = None
    date_fin: date | None = None
    reference_document: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "id_conditions", self.id_conditions or uuid4())
        object.__setattr__(self, "conditions", _required(self.conditions, "Les conditions commerciales", 4000))
        if self.version < 1:
            raise ValueError("La version des conditions doit être positive.")
        _period(self.date_debut, self.date_fin)
        if self.reference_document is not None:
            object.__setattr__(self, "reference_document", _required(self.reference_document, "La référence documentaire", 200))


@dataclass(frozen=True)
class ProduitFournisseur:
    organisation_id: UUID
    fournisseur_id: UUID
    produit_id: UUID
    conditionnement_id: UUID
    date_debut: date
    id_offre: UUID = None
    reference_fournisseur: str | None = None
    cip_fournisseur: str | None = None
    designation_fournisseur: str | None = None
    conditionnement_fournisseur: str | None = None
    date_fin: date | None = None
    actif: bool = True

    def __post_init__(self):
        object.__setattr__(self, "id_offre", self.id_offre or uuid4())
        _period(self.date_debut, self.date_fin)
        if self.reference_fournisseur is not None:
            object.__setattr__(self, "reference_fournisseur", _required(self.reference_fournisseur, "La référence fournisseur", 200))
        for name, label, limit in (("cip_fournisseur", "Le CIP fournisseur", 100), ("designation_fournisseur", "La désignation fournisseur", 300), ("conditionnement_fournisseur", "Le conditionnement fournisseur", 200)):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _required(value, label, limit))


@dataclass(frozen=True)
class TarifFournisseur:
    organisation_id: UUID
    offre_id: UUID
    version: int
    date_debut: date
    montant: Decimal
    devise: str
    id_tarif: UUID = None
    date_fin: date | None = None

    def __post_init__(self):
        object.__setattr__(self, "id_tarif", self.id_tarif or uuid4())
        amount = Decimal(str(self.montant))
        if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
            raise ValueError("Le tarif doit être un montant positif ou nul, avec deux décimales au maximum.")
        object.__setattr__(self, "montant", amount)
        currency = _required(self.devise, "La devise", 3).upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ValueError("La devise doit être un code de trois lettres.")
        object.__setattr__(self, "devise", currency)
        if self.version < 1:
            raise ValueError("La version du tarif doit être positive.")
        _period(self.date_debut, self.date_fin)


@dataclass(frozen=True)
class RegleUGFournisseur:
    organisation_id: UUID
    offre_id: UUID
    version: int
    date_debut: date
    quantite_achetee: int
    quantite_gratuite: int
    id_regle_ug: UUID = None
    date_fin: date | None = None

    def __post_init__(self):
        object.__setattr__(self, "id_regle_ug", self.id_regle_ug or uuid4())
        if self.version < 1 or self.quantite_achetee < 1 or self.quantite_gratuite < 1:
            raise ValueError("La version, la quantité achetée et la quantité gratuite doivent être positives.")
        _period(self.date_debut, self.date_fin)
