"""Règles métier pures des dossiers d'importation P8."""
from __future__ import annotations

STATUTS_DOSSIER_IMPORT = frozenset({"BROUILLON", "OUVERT", "CLOTURE", "ANNULE"})
TRANSITIONS_DOSSIER_IMPORT = {
    "BROUILLON": frozenset({"OUVERT", "ANNULE"}),
    "OUVERT": frozenset({"CLOTURE", "ANNULE"}),
    "CLOTURE": frozenset(),
    "ANNULE": frozenset(),
}
STATUTS_COMMANDE_RATTACHABLES = frozenset({"EN_PREPARATION", "VALIDEE", "TRANSMISE"})


def validate_dossier_fields(label: str, date_depart_prevue=None, date_arrivee_prevue=None) -> str:
    label = " ".join((label or "").split())
    if not label or len(label) > 200:
        raise ValueError("Le libellé du dossier doit contenir de 1 à 200 caractères.")
    if date_depart_prevue and date_arrivee_prevue and date_arrivee_prevue < date_depart_prevue:
        raise ValueError("La date d'arrivée prévue doit être postérieure ou égale au départ prévu.")
    return label


def validate_transition(current: str, target: str) -> None:
    if current not in STATUTS_DOSSIER_IMPORT or target not in STATUTS_DOSSIER_IMPORT:
        raise ValueError("Statut de dossier d'importation inconnu.")
    if target not in TRANSITIONS_DOSSIER_IMPORT[current]:
        raise ValueError(f"Transition de dossier interdite : {current} → {target}.")


def validate_order_attachment(*, order_mode: str, order_status: str, order_org, order_site,
                              dossier_org, dossier_site) -> None:
    if order_org != dossier_org or order_site != dossier_site:
        raise PermissionError("La commande n'appartient pas à l'organisation et au site du dossier.")
    if order_mode != "IMPORTATION":
        raise ValueError("Seules les commandes P6 en mode IMPORTATION peuvent être rattachées.")
    if order_status not in STATUTS_COMMANDE_RATTACHABLES:
        raise ValueError("Une commande annulée ou non disponible ne peut pas être rattachée.")


def validate_open_dossier(status: str) -> None:
    if status not in ("BROUILLON", "OUVERT"):
        raise ValueError("Le dossier n'est plus ouvert aux modifications.")
