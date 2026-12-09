"""Pure, conservative planning for carrying layer provenance through P3 transfers."""
from __future__ import annotations


def plan_destination_provenance(*, source_quantity: int, source_layers: list[dict],
                                previously_received: int, previously_traced: int,
                                received_quantity: int,
                                previous_layer_receipts: list[dict] | None = None) -> dict:
    """Plan only demonstrable layer portions; never choose FIFO/FEFO.

    A single fully allocated source layer can follow partial receipts. A split
    source movement is carried only by the final receipt and only when every
    previous receipt was already traced. Other quantities stay unattributed.
    """
    values = (source_quantity, previously_received, previously_traced, received_quantity)
    if any(isinstance(v, bool) or not isinstance(v, int) for v in values):
        raise ValueError("Les quantités de provenance doivent être des entiers.")
    if source_quantity <= 0 or min(previously_received, previously_traced) < 0 or received_quantity <= 0:
        raise ValueError("Quantités de transfert invalides.")
    if previously_traced > previously_received or previously_received + received_quantity > source_quantity:
        raise ValueError("La réception dépasse la quantité source ou sa traçabilité.")
    layers: dict[str, int] = {}
    for row in source_layers:
        layer_id, quantity = str(row.get("couche_id") or ""), row.get("quantite")
        if not layer_id or isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("Ventilation source par couche invalide.")
        if layer_id in layers:
            raise ValueError("Couche source dupliquée.")
        layers[layer_id] = quantity
    total = sum(layers.values())
    allocations: list[dict] = []
    if total > source_quantity:
        raise ValueError("La ventilation source dépasse le mouvement expédié.")
    if total == source_quantity and len(layers) == 1:
        allocations = [{"couche_id": next(iter(layers)), "quantite": received_quantity}]
    elif (layers and previously_received == previously_traced
          and previously_received + received_quantity == source_quantity):
        remaining = dict(layers)
        consumed = 0
        for prior in previous_layer_receipts or []:
            layer_id, quantity = str(prior.get("couche_id") or ""), prior.get("quantite")
            if layer_id not in remaining or isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
                raise ValueError("Historique de réception par couche invalide.")
            remaining[layer_id] -= quantity
            consumed += quantity
        if consumed == previously_traced and all(quantity >= 0 for quantity in remaining.values()):
            need = received_quantity
            for layer_id, amount in sorted(remaining.items()):
                take = min(amount, need)
                if take:
                    allocations.append({"couche_id": layer_id, "quantite": take})
                    need -= take
            if need < 0:
                allocations = []
    attributed = sum(row["quantite"] for row in allocations)
    status = "TRACE" if attributed == received_quantity else "PARTIEL" if attributed else "INDETERMINE"
    return {"allocations": allocations, "quantite_non_attribuable": received_quantity - attributed,
            "statut_provenance": status}
