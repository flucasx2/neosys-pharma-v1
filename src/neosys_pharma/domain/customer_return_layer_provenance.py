"""Pure, conservative planning for provenance on an already released customer return."""
from __future__ import annotations


def planifier_provenance_retour_client(*, quantite_retour: int, sources: list[dict],
                                       quantite_retournee_avant: int = 0) -> dict:
    """Return layer quantities only when sale-line and layer evidence is exact.

    A single fully traced layer may support partial returns. A multi-layer sale
    movement is traceable only when that complete source movement is returned
    at once and no earlier return exists; otherwise the returned units cannot
    be assigned to particular layers without an assumption.
    """
    if type(quantite_retour) is not int or quantite_retour <= 0:
        return {"statut": "INDETERMINE", "motif": "La quantité libérée doit être un entier positif.", "affectations": []}
    if type(quantite_retournee_avant) is not int or quantite_retournee_avant < 0:
        return {"statut": "INDETERMINE", "motif": "Le cumul des retours précédents est invalide.", "affectations": []}
    if len(sources) != 1:
        return {"statut": "INDETERMINE", "motif": "Aucun mouvement source unique n'est démontré pour cette ligne et ce lot.", "affectations": []}
    source = sources[0]
    source_quantity = source.get("quantite")
    allocations = source.get("affectations") or []
    if type(source_quantity) is not int or source_quantity <= 0:
        return {"statut": "INDETERMINE", "motif": "La quantité du mouvement de vente source est inconnue.", "affectations": []}
    normalized = []
    for row in allocations:
        layer_id, quantity = row.get("couche_id"), row.get("quantite")
        if not layer_id or type(quantity) is not int or quantity <= 0:
            return {"statut": "INDETERMINE", "motif": "Les affectations de la vente source sont incomplètes.", "affectations": []}
        normalized.append({"couche_id": str(layer_id), "quantite": quantity})
    if not normalized or sum(row["quantite"] for row in normalized) != source_quantity:
        status = "PARTIEL" if normalized else "INDETERMINE"
        return {"statut": status, "motif": "La vente source n'est pas entièrement attribuée à ses couches.", "affectations": []}
    if quantite_retour + quantite_retournee_avant > source_quantity:
        return {"statut": "INDETERMINE", "motif": "Les retours dépassent la quantité démontrée du mouvement source.", "affectations": []}
    by_layer = {}
    for row in normalized:
        by_layer[row["couche_id"]] = by_layer.get(row["couche_id"], 0) + row["quantite"]
    if len(by_layer) == 1:
        layer_id = next(iter(by_layer))
        return {"statut": "TRACE", "motif": "Le mouvement source complet provient d'une couche unique.",
                "affectations": [{"couche_id": layer_id, "quantite": quantite_retour}]}
    if quantite_retournee_avant == 0 and quantite_retour == source_quantity:
        return {"statut": "TRACE", "motif": "Le retour couvre en une fois l'intégralité du mouvement source multi-couches.",
                "affectations": [{"couche_id": key, "quantite": value}
                                 for key, value in sorted(by_layer.items())]}
    return {"statut": "INDETERMINE", "motif": "Le mouvement source utilise plusieurs couches et les unités retournées ne peuvent pas être distinguées.", "affectations": []}
