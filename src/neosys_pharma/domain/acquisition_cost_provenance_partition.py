"""Build a conservative, exclusive quantity partition from persisted evidence."""
from __future__ import annotations

import json


def stabiliser_snapshot(value):
    """Canonicalize unordered read evidence before hashing or returning it."""
    if isinstance(value, dict):
        return {key: stabiliser_snapshot(value[key]) for key in sorted(value)}
    if isinstance(value, (list, tuple)):
        rows = [stabiliser_snapshot(row) for row in value]
        return sorted(rows, key=lambda row: json.dumps(
            row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str))
    return value


def partitionner_dispositions(*, couche_id: str, quantite_initiale: int,
                               stock: list[dict], ventes: list[dict],
                               quarantaines: list[dict], retours_fournisseur: list[dict],
                               transferts_en_cours: list[dict] | None = None,
                               visibility_complete: bool = True,
                               coherence: bool = True,
                               block_reason: str | None = None) -> dict:
    """Normalize verified quantities; residuals stay unattributable.

    Inputs are read snapshots, already scoped to the authorized organization/sites.
    ``ventes`` must contain net sold quantities after only explicitly linked
    customer returns. No movement or cohort is inferred here.
    """
    if (not couche_id or isinstance(quantite_initiale, bool)
            or not isinstance(quantite_initiale, int) or quantite_initiale <= 0):
        raise ValueError("Couche et quantité initiale valides requis.")
    if not visibility_complete:
        return _blocked(couche_id, quantite_initiale, "VISIBILITE_SITE_INSUFFISANTE")
    if not coherence:
        return _blocked(couche_id, quantite_initiale, block_reason or
                        "MOUVEMENTS_AFFECTATIONS_ET_SOLDES_INCOHERENTS")

    rows: list[dict] = []
    attributable_total = 0
    for nature, values in (
        ("STOCK_DISPONIBLE", stock), ("VENTE", ventes),
        ("RETOUR_CLIENT_QUARANTAINE", quarantaines),
        ("RETOUR_FOURNISSEUR_CONFIRME", retours_fournisseur),
        ("TRANSFERT_EN_COURS", transferts_en_cours or []),
    ):
        for value in values:
            quantity = value.get("quantite")
            if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
                return _blocked(couche_id, quantite_initiale, "QUANTITE_SOURCE_INVALIDE")
            attributed = value.get("quantite_attribuable", quantity)
            if (isinstance(attributed, bool) or not isinstance(attributed, int)
                    or attributed < 0 or attributed > quantity):
                return _blocked(couche_id, quantite_initiale, "QUANTITE_ATTRIBUABLE_INVALIDE")
            if attributed:
                effective_nature = value.get("nature", nature) if nature == "STOCK_DISPONIBLE" else nature
                if effective_nature not in {"STOCK_DISPONIBLE", "TRANSFERT_DESTINATION",
                                             "RETOUR_CLIENT_REINTEGRE"} and nature == "STOCK_DISPONIBLE":
                    return _blocked(couche_id, quantite_initiale, "NATURE_STOCK_INVALIDE")
                row = {**value, "nature": effective_nature, "quantite": attributed,
                       "quantite_attribuable": attributed,
                       "statut_tracabilite": value.get("statut_tracabilite", "TRACE")}
                if nature == "RETOUR_FOURNISSEUR_CONFIRME":
                    row.setdefault("confirmation_physique", True)
                    # A declaration is not a proven commercial/financial outcome.
                    row.setdefault("regularisation_documentee", False)
                    row.setdefault("regularisation_references", [])
                rows.append(row)
                attributable_total += attributed
            if quantity > attributed:
                rows.append({"bucket_ref": f"{value.get('bucket_ref', nature)}:non-attribuable",
                    "nature": "NON_ATTRIBUABLE", "quantite": quantity - attributed,
                    "quantite_attribuable": 0, "quantite_non_attribuable": quantity - attributed,
                    "statut_tracabilite": "INDETERMINE",
                    "motif": "La preuve ne couvre qu'une partie de la quantité.",
                    "mouvement_id": value.get("mouvement_id")})

    represented = sum(row["quantite"] for row in rows)
    residual = quantite_initiale - represented
    if residual < 0:
        return _blocked(couche_id, quantite_initiale, "PARTITION_SUPERIEURE_A_LA_COUCHE")
    if residual:
        rows.append({"bucket_ref": f"{couche_id}:non-attribuable", "nature": "NON_ATTRIBUABLE",
                     "quantite": residual, "quantite_attribuable": 0,
                     "quantite_non_attribuable": residual, "statut_tracabilite": "INDETERMINE",
                     "motif": "Des mouvements ou quantités de la couche ne sont pas couverts par une preuve complète."})
    elif represented != quantite_initiale:
        return _blocked(couche_id, quantite_initiale, "PARTITION_INCOMPLETE")
    return {"statut": "TRACE" if residual == 0 and attributable_total == quantite_initiale else "PARTIEL",
            "couche_id": couche_id, "quantite_initiale": quantite_initiale,
            "quantite_attribuable": attributable_total,
            "quantite_non_attribuable": quantite_initiale - attributable_total,
            "motifs_blocage": [], "dispositions": rows,
            "lecture_seule": True}


def _blocked(couche_id: str, quantity: int, reason: str) -> dict:
    return {"statut": "INDETERMINE", "couche_id": couche_id,
            "quantite_initiale": quantity, "quantite_attribuable": 0,
            "quantite_non_attribuable": quantity,
            "motifs_blocage": [reason],
            "dispositions": [{"bucket_ref": f"{couche_id}:diagnostic-incomplet",
                              "nature": "NON_ATTRIBUABLE", "quantite": quantity,
                              "quantite_attribuable": 0, "quantite_non_attribuable": quantity,
                              "statut_tracabilite": "INDETERMINE", "motif": reason}],
            "lecture_seule": True}
