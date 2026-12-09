"""Règles métier pures des expéditions internationales P8."""
from __future__ import annotations

TRANSPORT_MODES = frozenset({"AERIEN", "MARITIME"})
EXPEDITION_STATUSES = frozenset({"BROUILLON", "EXPEDIEE", "EN_TRANSIT", "ARRIVEE", "CLOTURE", "ANNULEE"})
EXPEDITION_TRANSITIONS = {
    "BROUILLON": frozenset({"EXPEDIEE", "ANNULEE"}),
    "EXPEDIEE": frozenset({"EN_TRANSIT"}),
    "EN_TRANSIT": frozenset({"ARRIVEE"}),
    "ARRIVEE": frozenset({"CLOTURE"}),
    "CLOTURE": frozenset(),
    "ANNULEE": frozenset(),
}


def validate_expedition_fields(*, reference: str, mode_transport: str, transporteur: str,
                               date_depart_prevue=None, date_arrivee_prevue=None) -> tuple[str, str, str]:
    reference = " ".join((reference or "").split())
    transporteur = " ".join((transporteur or "").split())
    if not reference or len(reference) > 80:
        raise ValueError("La référence d'expédition doit contenir de 1 à 80 caractères.")
    if mode_transport not in TRANSPORT_MODES:
        raise ValueError("Le mode de transport doit être AERIEN ou MARITIME.")
    if not transporteur or len(transporteur) > 200:
        raise ValueError("Le transporteur est obligatoire (1 à 200 caractères).")
    if date_depart_prevue and date_arrivee_prevue and date_arrivee_prevue < date_depart_prevue:
        raise ValueError("L'arrivée prévue doit être postérieure ou égale au départ prévu.")
    return reference, mode_transport, transporteur


def validate_expedition_transition(current: str, target: str, *, has_allocations: bool,
                                   dossier_reconciled: bool = False) -> None:
    if current not in EXPEDITION_STATUSES or target not in EXPEDITION_STATUSES:
        raise ValueError("Statut d'expédition inconnu.")
    if target not in EXPEDITION_TRANSITIONS[current]:
        raise ValueError(f"Transition d'expédition interdite : {current} → {target}.")
    if target == "EXPEDIEE" and not has_allocations:
        raise ValueError("Ajoutez au moins une ligne avant de marquer l'expédition comme expédiée.")
    if target == "CLOTURE" and not dossier_reconciled:
        raise ValueError("La clôture exige que les quantités expédiées du dossier soient rapprochées des réceptions P7 confirmées.")


def validate_expedition_allocation(*, quantite_payante: int, quantite_gratuite: int,
                                   quantite_payante_restante: int,
                                   quantite_gratuite_restante: int) -> None:
    if quantite_payante < 0 or quantite_gratuite < 0:
        raise ValueError("Les quantités expédiées ne peuvent pas être négatives.")
    if quantite_payante + quantite_gratuite <= 0:
        raise ValueError("Renseignez au moins une quantité payante ou gratuite expédiée.")
    if quantite_payante > quantite_payante_restante:
        raise ValueError("La quantité payante expédiée dépasse le solde de la ligne P6.")
    if quantite_gratuite > quantite_gratuite_restante:
        raise ValueError("La quantité gratuite expédiée dépasse le solde gratuit accepté de la ligne P6.")


def dossier_reconciliation_complete(*, allocations: dict, receptions_confirmees: dict) -> bool:
    """Compare les totaux par ligne P6; l'allocation individuelle P7 sera future."""
    line_ids = set(allocations) | set(receptions_confirmees)
    return all(
        allocations.get(line_id, (0, 0)) == receptions_confirmees.get(line_id, (0, 0))
        for line_id in line_ids
    )
