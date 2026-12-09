"""Qualification traçable des frais susceptibles d'entrer dans un coût P3."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation


DECISIONS = frozenset({"INCORPORABLE", "NON_INCORPORABLE", "A_DETERMINER"})
TRAITEMENTS_FISCAUX = frozenset({
    "NON_APPLICABLE", "RECUPERABLE", "NON_RECUPERABLE", "INDETERMINEE",
})
PORTEES = frozenset({"FRAIS", "COMPOSANTE_FISCALE"})


class ErreurQualificationFrais(ValueError):
    """Rejet explicite d'une décision de qualification incohérente."""


def montant_source_exact(value) -> Decimal:
    if isinstance(value, (bool, float)):
        raise ErreurQualificationFrais("Le montant de la composante doit être un décimal exact.")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ErreurQualificationFrais("Montant de composante invalide.") from exc
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -4:
        raise ErreurQualificationFrais("Le montant de composante doit être positif, avec quatre décimales au plus.")
    return amount


def normaliser_reference_composante(value: str | None) -> str | None:
    normalized = " ".join((value or "").split())
    if not normalized:
        return None
    if len(normalized) > 120:
        raise ErreurQualificationFrais("La référence de composante est limitée à 120 caractères.")
    return normalized


def valider_qualification(*, portee: str, reference_composante: str | None,
                           montant_composante, devise: str, decision: str,
                           traitement_fiscal: str, motif: str,
                           provenance_document: dict | None = None,
                           montant_frais_source=None, montant_composantes_courantes=None,
                           statut_frais: str | None = None,
                           justificatif_present: bool = False,
                           reference_document_presente: bool = False) -> dict:
    if portee not in PORTEES:
        raise ErreurQualificationFrais("Portée de qualification inconnue.")
    if decision not in DECISIONS:
        raise ErreurQualificationFrais("Décision d'incorporabilité inconnue.")
    if traitement_fiscal not in TRAITEMENTS_FISCAUX:
        raise ErreurQualificationFrais("Traitement fiscal inconnu.")
    if not devise or len(devise) != 3 or not devise.isascii() or not devise.isalpha() or devise != devise.upper():
        raise ErreurQualificationFrais("La devise doit correspondre au snapshot source en code P1 majuscule.")
    reason = " ".join((motif or "").split())
    if not reason or len(reason) > 2000:
        raise ErreurQualificationFrais("Un motif est obligatoire (2000 caractères maximum).")
    provenance = dict(provenance_document or {})
    if portee == "FRAIS":
        if reference_composante or montant_composante is not None:
            raise ErreurQualificationFrais("Une qualification du frais entier ne porte pas de composante ni de montant partiel.")
    else:
        reference_composante = normaliser_reference_composante(reference_composante)
        if reference_composante is None:
            raise ErreurQualificationFrais("Une composante fiscale doit être identifiée explicitement.")
        amount = montant_source_exact(montant_composante)
        total = montant_source_exact(montant_frais_source)
        already = Decimal(str(montant_composantes_courantes or 0))
        if already + amount > total:
            raise ErreurQualificationFrais("Le cumul des composantes qualifiées dépasserait le montant source du frais.")
        if traitement_fiscal == "NON_APPLICABLE":
            raise ErreurQualificationFrais("Une composante fiscale exige un traitement fiscal explicite.")
    if traitement_fiscal == "RECUPERABLE" and decision != "NON_INCORPORABLE":
        raise ErreurQualificationFrais("Une taxe récupérable doit être exclue du coût d'acquisition.")
    if traitement_fiscal == "INDETERMINEE" and decision == "INCORPORABLE":
        raise ErreurQualificationFrais("Une taxe indéterminée ne peut pas être incorporée avant qualification fiscale.")
    if decision == "INCORPORABLE":
        if statut_frais != "JUSTIFIE":
            raise ErreurQualificationFrais("Seul un frais au statut JUSTIFIE peut être déclaré incorporable.")
        if not (justificatif_present or reference_document_presente):
            raise ErreurQualificationFrais("Une décision incorporable exige une preuve documentaire fiable.")
        if traitement_fiscal == "INDETERMINEE":
            raise ErreurQualificationFrais("La fiscalité doit être déterminée avant l'incorporation.")
    return {
        "portee": portee,
        "reference_composante": reference_composante,
        "montant_composante": amount if portee == "COMPOSANTE_FISCALE" else None,
        "devise": devise,
        "decision": decision,
        "traitement_fiscal": traitement_fiscal,
        "motif": reason,
        "provenance_document": provenance,
    }


def repartition_qualifications(montant_source, qualifications: list[dict]) -> dict:
    """Évalue les montants inclus/exclus et le reliquat non qualifié d'un snapshot."""
    total = montant_source_exact(montant_source)
    if not qualifications:
        return {"incorporable": Decimal(0), "non_incorporable": Decimal(0),
                "a_determiner": total, "bloquants": ["FRAIS_NON_QUALIFIE"]}
    whole = [row for row in qualifications if row.get("portee") == "FRAIS"]
    components = [row for row in qualifications if row.get("portee") == "COMPOSANTE_FISCALE"]
    if whole and components:
        return {"incorporable": Decimal(0), "non_incorporable": Decimal(0),
                "a_determiner": total, "bloquants": ["QUALIFICATIONS_CHEVAUCHANTES"]}
    if len(whole) > 1:
        return {"incorporable": Decimal(0), "non_incorporable": Decimal(0),
                "a_determiner": total, "bloquants": ["QUALIFICATION_FRAIS_AMBIGUE"]}
    rows = whole or components
    incorporated = Decimal(0)
    excluded = Decimal(0)
    blockers = []
    for row in rows:
        amount = total if row.get("portee") == "FRAIS" else montant_source_exact(row.get("montant_composante"))
        decision = row.get("decision")
        fiscal = row.get("traitement_fiscal")
        if fiscal == "INDETERMINEE":
            blockers.append("FISCALITE_A_DETERMINER")
        if decision == "INCORPORABLE" and fiscal not in {"RECUPERABLE", "INDETERMINEE"}:
            incorporated += amount
        elif decision == "NON_INCORPORABLE" or fiscal == "RECUPERABLE":
            excluded += amount
        else:
            blockers.append("QUALIFICATION_A_DETERMINER")
    remainder = total - incorporated - excluded
    if remainder < 0:
        return {"incorporable": Decimal(0), "non_incorporable": Decimal(0),
                "a_determiner": total, "bloquants": ["COMPOSANTES_SUPERIEURES_AU_FRAIS"]}
    if remainder:
        blockers.append("COMPOSANTE_RESIDUELLE_NON_QUALIFIEE")
    return {"incorporable": incorporated, "non_incorporable": excluded,
            "a_determiner": remainder, "bloquants": sorted(set(blockers))}
