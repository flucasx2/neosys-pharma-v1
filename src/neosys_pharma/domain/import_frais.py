"""Règles pures des frais réels d'importation P8.

Ce domaine enregistre des faits et des versions ; il ne calcule ni taxes,
ventilation, change, ni coût d'acquisition.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation


CATEGORIES = frozenset({"TRANSPORT", "ASSURANCE", "DOUANE", "TRANSIT", "MANUTENTION", "AUTRE"})
CLASSIFICATIONS = frozenset({"SPECIFIQUE", "COMMUN"})
STATUTS = frozenset({"ESTIME", "ENGAGE", "JUSTIFIE", "ANNULE"})
BASES_VENTILATION = frozenset({"VALEUR_ACHAT", "POIDS", "VOLUME", "QUANTITE", "INCONNUE"})
PORTEES_COMMUNES = frozenset({"DOSSIER", "FOURNISSEUR", "COMMANDE", "EXPEDITION"})
NATURES_VERSION = frozenset({"CREATION", "TRANSITION", "CORRECTION"})
TRANSITIONS = {
    "ESTIME": frozenset({"ENGAGE", "ANNULE"}),
    "ENGAGE": frozenset({"JUSTIFIE", "ANNULE"}),
    "JUSTIFIE": frozenset(),
    "ANNULE": frozenset(),
}


class ErreurFraisImport(ValueError):
    """Erreur métier explicite sur un frais d'importation."""


def montant_exact(value) -> Decimal:
    if isinstance(value, (bool, float)):
        raise ErreurFraisImport("Le montant doit être fourni comme décimal exact, sans flottant binaire.")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ErreurFraisImport("Le montant du frais n'est pas un décimal valide.") from exc
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -4:
        raise ErreurFraisImport("Le montant doit être positif et comporter au plus quatre décimales.")
    return amount


def devise_normalisee(value: str) -> str:
    code = (value or "").strip().upper()
    if len(code) != 3 or not code.isascii() or not code.isalpha():
        raise ErreurFraisImport("La devise doit être un code de trois lettres du référentiel P1.")
    return code


def valider_creation(*, reference: str, categorie: str, classification: str,
                     portee_commune: str | None, base_ventilation: str | None,
                     commande_id=None, ligne_commande_id=None, fournisseur_id=None,
                     expedition_id=None, documente: bool = False) -> tuple[str, str]:
    reference = " ".join((reference or "").split())
    if not reference or len(reference) > 80:
        raise ErreurFraisImport("La référence du frais est obligatoire (80 caractères maximum).")
    if categorie not in CATEGORIES:
        raise ErreurFraisImport("Catégorie de frais inconnue.")
    if categorie == "AUTRE" and not documente:
        raise ErreurFraisImport("Un autre frais doit comporter une référence documentaire ou une provenance documentée.")
    if classification not in CLASSIFICATIONS:
        raise ErreurFraisImport("Choisissez un frais spécifique ou commun.")
    if classification == "SPECIFIQUE":
        if (not commande_id or not ligne_commande_id or portee_commune is not None
                or base_ventilation is not None or expedition_id is not None):
            raise ErreurFraisImport("Un frais spécifique doit désigner une ligne P6; aucune base de ventilation ne s'applique.")
    else:
        if ligne_commande_id is not None:
            raise ErreurFraisImport("Un frais commun ne peut pas désigner une ligne P6 comme bénéficiaire spécifique.")
        if portee_commune not in PORTEES_COMMUNES:
            raise ErreurFraisImport("La portée du frais commun doit être explicitement définie.")
        if base_ventilation not in BASES_VENTILATION:
            raise ErreurFraisImport("La base de ventilation doit être précisée ou déclarée INCONNUE.")
        if portee_commune == "FOURNISSEUR" and not fournisseur_id:
            raise ErreurFraisImport("La portée fournisseur exige un fournisseur du dossier.")
        if portee_commune == "COMMANDE" and not commande_id:
            raise ErreurFraisImport("La portée commande exige une commande P6 du dossier.")
        if portee_commune == "EXPEDITION" and not expedition_id:
            raise ErreurFraisImport("La portée expédition exige une expédition P8 du dossier.")
        expected = {
            "DOSSIER": (None, None, None),
            "FOURNISSEUR": (fournisseur_id, None, None),
            "COMMANDE": (None, commande_id, None),
            "EXPEDITION": (None, None, expedition_id),
        }[portee_commune]
        if (fournisseur_id, commande_id, expedition_id) != expected:
            raise ErreurFraisImport("Un frais commun ne peut porter que le rattachement correspondant à sa portée déclarée.")
    return reference, categorie


def valider_version(*, montant, devise, date_frais, beneficiaire: str,
                    reference_document: str | None, statut: str,
                    nature_version: str, motif: str | None,
                    ancien_statut: str | None = None,
                    justificatif_present: bool = False) -> tuple[Decimal, str, str]:
    amount = montant_exact(montant)
    currency = devise_normalisee(devise)
    if date_frais is None:
        raise ErreurFraisImport("La date du frais est obligatoire.")
    payee = " ".join((beneficiaire or "").split())
    if not payee or len(payee) > 200:
        raise ErreurFraisImport("Le bénéficiaire du paiement est obligatoire (200 caractères maximum).")
    doc = " ".join((reference_document or "").split()) or None
    if doc and len(doc) > 200:
        raise ErreurFraisImport("La référence documentaire dépasse 200 caractères.")
    if statut not in STATUTS or nature_version not in NATURES_VERSION:
        raise ErreurFraisImport("Statut ou nature de version du frais invalide.")
    reason = " ".join((motif or "").split())
    if nature_version == "CREATION":
        if ancien_statut is not None or statut != "ESTIME":
            raise ErreurFraisImport("Un nouveau frais commence au statut ESTIME.")
    elif nature_version == "TRANSITION":
        if ancien_statut is None or statut not in TRANSITIONS.get(ancien_statut, frozenset()):
            raise ErreurFraisImport("Transition de statut du frais interdite.")
        if not reason:
            raise ErreurFraisImport("Un motif est obligatoire pour changer le statut du frais.")
        if statut == "JUSTIFIE" and not (justificatif_present or doc):
            raise ErreurFraisImport("Un frais ne peut être justifié sans référence documentaire ou justificatif déposé.")
    elif nature_version == "CORRECTION":
        if ancien_statut is None or statut != ancien_statut or not reason:
            raise ErreurFraisImport("Une correction doit conserver le statut courant et porter un motif.")
    return amount, currency, payee


def soldes_par_categorie_statut_devise(rows) -> dict:
    """Agrège uniquement la dernière version de chaque frais, sans change implicite."""
    totals: dict[tuple[str, str, str], Decimal] = {}
    for row in rows:
        key = (row["categorie"], row["statut"], row["devise"])
        totals[key] = totals.get(key, Decimal("0")) + montant_exact(row["montant"])
    return [
        {"categorie": category, "statut": status, "devise": currency, "montant": amount}
        for (category, status, currency), amount in sorted(totals.items())
    ]
