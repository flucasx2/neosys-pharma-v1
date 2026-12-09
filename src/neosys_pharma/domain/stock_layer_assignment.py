"""Contrats purs d'affectation des mouvements P3 aux couches d'acquisition."""
from __future__ import annotations

from dataclasses import dataclass


class ErreurAffectationCouche(ValueError):
    """Une affectation ne respecte pas le mouvement, la couche ou son périmètre."""


@dataclass(frozen=True)
class PropositionCouche:
    statut: str
    couche_id: str | None
    quantite_disponible: int | None
    methode: str | None
    motif: str
    candidates: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "statut": self.statut, "couche_id": self.couche_id,
            "quantite_disponible": self.quantite_disponible,
            "methode_provenance": self.methode, "motif": self.motif,
            "candidates": list(self.candidates), "lecture_seule": True,
        }


def _positive_integer(value, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ErreurAffectationCouche(f"{label} doit être un entier strictement positif.")
    return value


def sens_mouvement(delta_physique: int) -> str:
    if isinstance(delta_physique, bool) or not isinstance(delta_physique, int) or delta_physique == 0:
        raise ErreurAffectationCouche("Le mouvement doit porter un delta physique entier non nul.")
    return "ENTREE" if delta_physique > 0 else "SORTIE"


def couches_eligibles(mouvement: dict, couches: list[dict]) -> list[dict]:
    """Filter by organization, product, lot, unit and site movement scope."""
    required = ("organisation_id", "site_id", "lot_id", "produit_id", "unite_stock")
    if any(mouvement.get(key) is None for key in required):
        return []
    eligible = []
    is_transfer_in = str(mouvement.get("nature_mouvement", "")).upper() == "TRANSFERT_ENTREE"
    for layer in couches:
        if any(layer.get(key) is None for key in ("couche_id", "organisation_id", "site_id", "produit_id", "unite_stock")):
            continue
        if str(layer["organisation_id"]) != str(mouvement["organisation_id"]):
            continue
        if str(layer["produit_id"]) != str(mouvement["produit_id"]):
            continue
        if str(layer["unite_stock"]) != str(mouvement["unite_stock"]):
            continue
        if str(mouvement["lot_id"]) not in {str(x) for x in layer.get("lot_ids", ())}:
            continue
        if str(layer["site_id"]) != str(mouvement["site_id"]) and not is_transfer_in:
            continue
        eligible.append(layer)
    return eligible


def proposer_couche_univoque(*, mouvement: dict, couches: list[dict]) -> PropositionCouche:
    """Suggest only one eligible layer with proven available quantity.

    This function does not write and never chooses FIFO/FEFO when multiple
    layers remain eligible.
    """
    if not mouvement.get("mouvement_id") or not mouvement.get("delta_physique"):
        return PropositionCouche("IMPOSSIBLE", None, None, None,
                                 "Le mouvement ou son delta physique est absent.")
    candidates = couches_eligibles(mouvement, couches)
    ids = tuple(sorted((str(row["couche_id"]) for row in candidates)))
    if not candidates:
        return PropositionCouche("IMPOSSIBLE", None, None, None,
                                 "Aucune couche compatible et démontrable.")
    transfer_in = str(mouvement.get("nature_mouvement", "")).upper() == "TRANSFERT_ENTREE"
    if transfer_in:
        return PropositionCouche("IMPOSSIBLE", None, None, None,
                                 "Le lien avec le mouvement sortant source doit être vérifié par le registre de transfert; aucune proposition automatique n'est faite.", ids)
    if len(candidates) != 1:
        return PropositionCouche("AMBIGU", None, None, None,
                                 "Plusieurs couches sont admissibles; aucune sélection automatique.", ids)
    layer = candidates[0]
    available = layer.get("quantite_disponible_demontree")
    if type(available) is not int or available < 0:
        return PropositionCouche("IMPOSSIBLE", None, None, None,
                                 "La disponibilité de la couche n'est pas démontrée.", ids)
    if (sens_mouvement(int(mouvement["delta_physique"])) == "SORTIE" or transfer_in) and available < abs(int(mouvement["delta_physique"])):
        return PropositionCouche("IMPOSSIBLE", None, available, None,
                                 "La couche unique ne couvre pas la quantité du mouvement.", ids)
    return PropositionCouche("UNIVOQUE", str(layer["couche_id"]), available, "UNIVOQUE",
                             "Une seule couche admissible et sa disponibilité sont démontrées.", ids)


def valider_repartition(*, mouvement: dict, couches: list[dict], affectations: list[dict]) -> list[dict]:
    """Validate an explicit allocation batch without changing its input."""
    if not mouvement.get("mouvement_id"):
        raise ErreurAffectationCouche("Mouvement P3 absent.")
    sign = sens_mouvement(mouvement.get("delta_physique"))
    transfer_in = str(mouvement.get("nature_mouvement", "")).upper() == "TRANSFERT_ENTREE"
    if transfer_in:
        raise ErreurAffectationCouche("La réception de transfert n'est pas reliée à une sortie source démontrée.")
    if not affectations:
        raise ErreurAffectationCouche("Au moins une affectation explicite est requise.")
    layers = {str(row.get("couche_id")): row for row in couches}
    seen = set()
    total = 0
    normalized = []
    for allocation in affectations:
        layer_id = str(allocation.get("couche_id") or "")
        if not layer_id or layer_id in seen:
            raise ErreurAffectationCouche("Une couche est absente ou répétée dans la répartition.")
        seen.add(layer_id)
        quantity = _positive_integer(allocation.get("quantite"), "La quantité attribuée")
        method = allocation.get("methode_provenance", "EXPLICITE")
        if method not in {"EXPLICITE", "UNIVOQUE"}:
            raise ErreurAffectationCouche("Méthode de provenance non reconnue.")
        layer = layers.get(layer_id)
        if layer is None or layer not in couches_eligibles(mouvement, [layer]):
            raise ErreurAffectationCouche("Mouvement et couche incompatibles (organisation, site, produit, lot ou unité).")
        available = layer.get("quantite_disponible_demontree")
        if (sign == "SORTIE" or transfer_in) and (type(available) is not int or available < quantity):
            raise ErreurAffectationCouche("Quantité supérieure à la disponibilité démontrable de la couche.")
        if method == "UNIVOQUE":
            proposal = proposer_couche_univoque(mouvement=mouvement, couches=couches)
            if proposal.statut != "UNIVOQUE" or proposal.couche_id != layer_id:
                raise ErreurAffectationCouche("La provenance univoque n'est pas démontrée pour cette couche.")
        total += quantity
        normalized.append({"couche_id": layer_id, "quantite": quantity,
                           "methode_provenance": method})
    if total > abs(int(mouvement["delta_physique"])):
        raise ErreurAffectationCouche("Le cumul attribué dépasse la quantité physique du mouvement.")
    return normalized


def verifier_reprise_idempotente(existing: list[dict], requested: list[dict]) -> bool:
    """Return True for an identical replay; reject key reuse with a new payload."""
    if not existing:
        return False
    canonical = lambda rows: sorted(
        ((str(row.get("couche_id")), int(row.get("quantite")), row.get("methode_provenance", "EXPLICITE"))
         for row in rows), key=lambda item: item[0])
    if canonical(existing) != canonical(requested):
        raise ErreurAffectationCouche("Clé d'idempotence déjà utilisée avec une répartition différente.")
    return True


def quantite_active_affectation(*, affectations: list[dict], affectation_origine_id: str) -> int:
    """Net quantity of an append-only allocation and its contra-passations."""
    total = 0
    for row in affectations:
        if row.get("type_evenement") == "AFFECTATION" and str(row.get("id_affectation")) == str(affectation_origine_id):
            total += _positive_integer(row.get("quantite"), "La quantité affectée")
        elif row.get("type_evenement") == "CONTREPASSATION" and str(row.get("affectation_origine_id")) == str(affectation_origine_id):
            total -= _positive_integer(row.get("quantite"), "La quantité contre-passée")
    if total < 0:
        raise ErreurAffectationCouche("Les contre-passations dépassent l'affectation d'origine.")
    return total
