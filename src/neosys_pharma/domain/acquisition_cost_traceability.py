"""Lecture et simulation de traçabilité des couches P3, sans effet de bord."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP

PRECISION = Decimal("0.0001")
STATUSES = {"TRACE", "PARTIEL", "INDETERMINE"}

_INFERABLE_WITH_SINGLE_LAYER = {
    "VENTE", "CONSOMMATION", "RETOUR_LIBERE", "TRANSFERT_SORTIE", "EXPEDITION",
}
_CATEGORIES = {
    "VENTE": "ventes",
    "CONSOMMATION": "ventes",
    "RETOUR_LIBERE": "retours_clients",
    "RETOUR_FOURNISSEUR": "retours_fournisseur",
    "TRANSFERT_SORTIE": "transferts_sortie",
    "EXPEDITION": "transferts_sortie",
    "TRANSFERT_ENTREE": "transferts_entree",
}


class ErreurTracabiliteCouche(ValueError):
    """Entrée de diagnostic de couche invalide."""


def _quantity(value, *, nullable=False):
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ErreurTracabiliteCouche("Les quantités de traçabilité doivent être des entiers positifs ou nuls.")
    return value


def _money(value):
    if isinstance(value, bool):
        raise ErreurTracabiliteCouche("Montant monétaire invalide.")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ErreurTracabiliteCouche("Montant monétaire invalide.") from exc
    if not amount.is_finite() or amount < 0:
        raise ErreurTracabiliteCouche("Le montant monétaire doit être positif ou nul.")
    return amount


def diagnostiquer_tracabilite_lot(*, couches: list[dict], mouvements: list[dict],
                                   stock_physique_courant: int | None,
                                   autoriser_couche_unique: bool = True) -> dict:
    """Attribue les mouvements seulement par lien explicite ou source unique admissible.

    Les mouvements d'ajustement et les entrées non liées à une réception P7 ne sont
    jamais imputés implicitement à une couche. Les ventes et transferts sortants
    peuvent être attribués par unicité lorsque le lot/site ne possède qu'une couche.
    """
    stock_physique_courant = _quantity(stock_physique_courant, nullable=True)
    layer_map = {}
    for row in couches:
        layer_id = str(row.get("couche_id") or "")
        quantity = _quantity(row.get("quantite_initiale"), nullable=True)
        if not layer_id or layer_id in layer_map:
            raise ErreurTracabiliteCouche("Identifiant de couche absent ou dupliqué dans le lot/site.")
        layer_map[layer_id] = {"quantite_initiale": quantity}

    movement_ids = set()
    layers = {layer_id: {
        "couche_id": layer_id, "quantite_initiale": info["quantite_initiale"],
        "quantites_tracees": {key: 0 for key in (
            "ventes", "transferts_sortie", "transferts_entree", "retours_clients",
            "retours_fournisseur", "receptions_acquisition", "autres_entrees", "autres_sorties")},
        "mouvements_attribues": [], "mouvements_non_attribuables": [],
        "quantite_disponible_attribuable": None,
    } for layer_id, info in layer_map.items()}
    unassigned = []
    assigned_quantity = {layer_id: 0 for layer_id in layer_map}
    assigned_delta = {layer_id: 0 for layer_id in layer_map}
    attributed_events = {layer_id: 0 for layer_id in layer_map}
    assigned_rows = []

    for movement in mouvements:
        movement_id = str(movement.get("mouvement_id") or "")
        if not movement_id or movement_id in movement_ids:
            raise ErreurTracabiliteCouche("Identifiant de mouvement absent ou dupliqué.")
        movement_ids.add(movement_id)
        delta = movement.get("delta_physique")
        if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0:
            raise ErreurTracabiliteCouche("Un mouvement diagnostiqué doit porter un delta physique entier non nul.")
        kind = str(movement.get("type") or "INCONNU").upper()
        # A confirmed P7 receipt is the origin of the layer, linked by the
        # dedicated immutable receipt/movement register (not by a consumption
        # allocation). Keep this evidence separate from subsequent movements.
        if movement.get("entree_acquisition") is True:
            layer_id = str(movement.get("couche_id") or "")
            if layer_id not in layer_map or delta <= 0:
                unassigned.append({"mouvement_id": movement_id, "type": kind,
                    "quantite": abs(delta), "sens": "ENTREE",
                    "motif": "LIEN_RECEPTION_COUCHE_ABSENT_OU_INCOHERENT"})
                continue
            amount = abs(delta)
            layers[layer_id]["quantites_tracees"]["receptions_acquisition"] += amount
            layers[layer_id]["mouvements_attribues"].append({
                "mouvement_id": movement_id, "type": kind, "quantite": amount,
                "sens": "ENTREE", "site_id": movement.get("site_id"),
                "attribution": "LIEN_RECEPTION_P7_P3_PERSISTE",
            })
            assigned_quantity[layer_id] += amount
            attributed_events[layer_id] += 1
            assigned_rows.append({"mouvement_id": movement_id, "couche_id": layer_id,
                                  "site_id": movement.get("site_id"),
                                  "delta_physique": amount})
            continue
        if "affectations_persisted" in movement:
            # Snapshot mode: only persisted P3/P7 provenance may allocate these
            # units. Never fall back to a lot-singleton guess in this mode.
            rows = movement.get("affectations_persisted") or []
            normalized = []
            seen_layers = set()
            valid = True
            for allocation in rows:
                layer_id = str(allocation.get("couche_id") or "")
                quantity = allocation.get("quantite")
                if (not layer_id or layer_id not in layer_map or layer_id in seen_layers
                        or isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0):
                    valid = False
                    break
                seen_layers.add(layer_id)
                method = allocation.get("methode_provenance")
                if method not in {"EXPLICITE", "UNIVOQUE"}:
                    valid = False
                    break
                normalized.append((layer_id, quantity, method))
            if not valid or sum(quantity for _, quantity, _ in normalized) > abs(delta):
                item = {"mouvement_id": movement_id, "type": kind,
                        "quantite": abs(delta), "sens": "ENTREE" if delta > 0 else "SORTIE",
                        "motif": "AFFECTATION_COUCHE_PERSISTEE_INVALIDE_OU_HORS_PERIMETRE"}
                unassigned.append(item)
                continue
            for layer_id, amount, method in normalized:
                category = ("receptions_acquisition" if movement.get("entree_acquisition") is True
                            else _CATEGORIES.get(kind, "autres_entrees" if delta > 0 else "autres_sorties"))
                layers[layer_id]["quantites_tracees"][category] += amount
                layers[layer_id]["mouvements_attribues"].append({
                    "mouvement_id": movement_id, "type": kind, "quantite": amount,
                    "sens": "ENTREE" if delta > 0 else "SORTIE",
                    "site_id": movement.get("site_id"),
                    "attribution": ("AFFECTATION_EXPLICITE_PERSISTEE" if method == "EXPLICITE"
                                    else "AFFECTATION_UNIVOQUE_PERSISTEE"),
                })
                assigned_quantity[layer_id] += amount
                if movement.get("entree_acquisition") is not True:
                    assigned_delta[layer_id] += amount if delta > 0 else -amount
                attributed_events[layer_id] += 1
                assigned_rows.append({"mouvement_id": movement_id, "couche_id": layer_id,
                                      "site_id": movement.get("site_id"),
                                      "delta_physique": amount if delta > 0 else -amount})
            remainder = abs(delta) - sum(quantity for _, quantity, _ in normalized)
            if remainder:
                unassigned.append({"mouvement_id": movement_id, "type": kind,
                    "quantite": remainder, "sens": "ENTREE" if delta > 0 else "SORTIE",
                    "motif": "PARTIE_DU_MOUVEMENT_SANS_AFFECTATION_PERSISTEE"})
            continue
        layer_id = str(movement.get("couche_id") or "") or None
        attribution = "LIEN_EXPLICITE"
        if layer_id not in layer_map:
            layer_id = None
            if autoriser_couche_unique and len(layer_map) == 1 and kind in _INFERABLE_WITH_SINGLE_LAYER:
                layer_id = next(iter(layer_map))
                attribution = "COUCHE_UNIQUE_DANS_LE_LOT_SITE"
        if layer_id is None:
            item = {"mouvement_id": movement_id, "type": kind,
                    "quantite": abs(delta), "sens": "ENTREE" if delta > 0 else "SORTIE",
                    "motif": "AFFECTATION_COUCHE_ABSENTE_OU_AMBIGUE"}
            unassigned.append(item)
            continue

        if movement.get("entree_acquisition") is True:
            category = "receptions_acquisition"
        else:
            category = _CATEGORIES.get(kind)
            if category is None:
                category = "autres_entrees" if delta > 0 else "autres_sorties"
        amount = abs(delta)
        layers[layer_id]["quantites_tracees"][category] += amount
        layers[layer_id]["mouvements_attribues"].append({
            "mouvement_id": movement_id, "type": kind, "quantite": amount,
            "sens": "ENTREE" if delta > 0 else "SORTIE",
            "site_id": movement.get("site_id"), "attribution": attribution,
        })
        assigned_quantity[layer_id] += amount
        if movement.get("entree_acquisition") is not True:
            assigned_delta[layer_id] += delta
        attributed_events[layer_id] += 1
        assigned_rows.append({"mouvement_id": movement_id, "couche_id": layer_id,
                              "site_id": movement.get("site_id"),
                              "delta_physique": delta})

    for layer_id, item in layers.items():
        initial = item["quantite_initiale"]
        calculated = initial + assigned_delta[layer_id] if initial is not None else None
        unclassified = (item["quantites_tracees"]["autres_entrees"]
                       + item["quantites_tracees"]["autres_sorties"])
        if not unassigned and not unclassified and calculated is not None and calculated >= 0:
            item["quantite_disponible_attribuable"] = calculated
        item["statut"] = ("INDETERMINE" if initial is None else
                          "PARTIEL" if unassigned or unclassified or calculated is None or calculated < 0 else "TRACE")
        item["quantite_mouvements_tracee"] = assigned_quantity[layer_id]
        item["quantite_non_attribuable_lot_site"] = sum(x["quantite"] for x in unassigned) + unclassified
        item["mouvements_non_attribuables"] = list(unassigned)
        item["quantite_vendue_tracee"] = item["quantites_tracees"]["ventes"]
        item["quantite_transferee_tracee"] = (item["quantites_tracees"]["transferts_sortie"]
                                               + item["quantites_tracees"]["transferts_entree"])
        item["quantite_retournee_fournisseur_tracee"] = item["quantites_tracees"]["retours_fournisseur"]
        item["quantite_retournee_client_tracee"] = item["quantites_tracees"]["retours_clients"]
    if not layers:
        lot_status = "INDETERMINE"
    elif unassigned or any(row["statut"] != "TRACE" for row in layers.values()):
        lot_status = "PARTIEL" if assigned_rows else "INDETERMINE"
    else:
        reconstructed = sum(row["quantite_disponible_attribuable"] or 0 for row in layers.values())
        lot_status = ("TRACE" if stock_physique_courant is not None
                      and reconstructed == stock_physique_courant else "PARTIEL")
        if lot_status != "TRACE":
            for row in layers.values():
                row["statut"] = "PARTIEL"
                row["quantite_disponible_attribuable"] = None
    return {
        "statut": lot_status,
        "couches": list(layers.values()),
        "stock_physique_courant_lot_site": stock_physique_courant,
        "quantite_disponible_attribuable_totale": (
            sum(row["quantite_disponible_attribuable"] or 0 for row in layers.values())
            if lot_status == "TRACE" else None),
        "quantite_non_attribuable_totale": sum(row["quantite"] for row in unassigned),
        "mouvements_non_attribuables": unassigned,
        "rattachements": assigned_rows,
        "lecture_seule": True,
    }


def simuler_correction_couche(*, diagnostic: dict, couche_id: str,
                              valeur_p3_effective, valeur_p8_proposee,
                              devise: str, p8_qualifie: bool) -> dict:
    """Répartit uniquement la variation indicative sur des quantités attribuées."""
    if not devise or len(devise) != 3 or devise != devise.upper():
        raise ErreurTracabiliteCouche("La devise doit être explicitement fournie en code majuscule.")
    old = _money(valeur_p3_effective)
    proposed = _money(valeur_p8_proposee)
    layer = next((row for row in diagnostic.get("couches", [])
                  if row.get("couche_id") == str(couche_id)), None)
    if layer is None:
        raise ErreurTracabiliteCouche("La couche n'appartient pas au diagnostic du lot.")
    qty = layer.get("quantite_initiale")
    if qty is None or qty <= 0:
        raise ErreurTracabiliteCouche("Quantité initiale de couche inconnue.")
    delta = proposed - old
    if not p8_qualifie:
        return {
            "couche_id": str(couche_id), "statut_tracabilite": layer.get("statut", "INDETERMINE"),
            "valeur_p3_originale": str(old), "valeur_p3_effective": str(old),
            "valeur_p8_proposee": None, "devise": devise, "ecart_total_propose": None,
            "quantite_initiale": qty, "quantite_disponible_attribuable": layer.get("quantite_disponible_attribuable"),
            "variation_disponible_simulee": None, "quantite_vendue_tracee": None,
            "variation_ventes_simulee": None, "quantite_transferee_tracee": None,
            "variation_transferts_simulee": None, "quantite_retournee_fournisseur_tracee": None,
            "variation_retours_simulee": None,
            "quantite_non_attribuable": layer.get("quantite_non_attribuable_lot_site"),
            "variation_non_attribuable": None, "calcul_monetaire_definitif": False,
            "p8_qualifie": False, "bloquants": ["COUT_P8_NON_QUALIFIE"],
            "note": "Le coût P8 doit être qualifié avant toute simulation monétaire.",
        }
    delta_per_unit = delta / Decimal(qty)
    available = layer.get("quantite_disponible_attribuable")
    categories = layer.get("quantites_tracees", {})
    # A released customer return is physically back in stock. Keep gross sales
    # in the trace record, but do not allocate the same units to both sold and
    # available portions of a late cost delta.
    sold_gross = int(categories.get("ventes", 0))
    customer_returns = int(categories.get("retours_clients", 0))
    sold = max(0, sold_gross - customer_returns)
    transfer_out = int(categories.get("transferts_sortie", 0))
    returned_supplier = int(categories.get("retours_fournisseur", 0))
    unresolved_qty = int(layer.get("quantite_non_attribuable_lot_site") or 0)
    status = layer.get("statut", "INDETERMINE")
    def delta_for(quantity):
        if quantity is None:
            return None
        return str((delta_per_unit * Decimal(quantity)).quantize(PRECISION, rounding=ROUND_HALF_UP))

    allocations = {}
    allocation_parts = {
        "disponible": available,
        "ventes": sold,
        "transferts": transfer_out,
        "retours_fournisseur": returned_supplier,
    }
    if status == "TRACE" and all(value is not None for value in allocation_parts.values()) \
            and sum(allocation_parts.values()) == qty:
        total_units = int((abs(delta).quantize(PRECISION, rounding=ROUND_HALF_UP) / PRECISION))
        exact = {key: Decimal(total_units) * Decimal(value) / Decimal(qty)
                 for key, value in allocation_parts.items()}
        allocated_units = {key: int(value.to_integral_value(rounding=ROUND_FLOOR))
                           for key, value in exact.items()}
        residual = total_units - sum(allocated_units.values())
        for key in sorted(exact, key=lambda name: (-(exact[name] - allocated_units[name]), name))[:residual]:
            allocated_units[key] += 1
        sign = Decimal(-1) if delta < 0 else Decimal(1)
        allocations = {key: str(sign * Decimal(units) * PRECISION)
                       for key, units in allocated_units.items()}

    def share(key, quantity):
        return allocations.get(key) if allocations else delta_for(quantity)

    blockers = []
    if status != "TRACE":
        blockers.append("QUANTITES_COUCHE_PARTIELLES_OU_INDETERMINEES")
    return {
        "couche_id": str(couche_id), "statut_tracabilite": status,
        "valeur_p3_originale": str(old), "valeur_p3_effective": str(old),
        "valeur_p8_proposee": str(proposed), "devise": devise,
        "ecart_total_propose": str(delta.quantize(PRECISION, rounding=ROUND_HALF_UP)),
        "quantite_initiale": qty,
        "quantite_disponible_attribuable": available,
        "variation_disponible_simulee": share("disponible", available),
        "quantite_vendue_tracee": sold_gross,
        "quantite_vendue_nette_apres_retours_client": sold,
        "quantite_retournee_client_tracee": customer_returns,
        "variation_ventes_simulee": share("ventes", sold),
        "quantite_transferee_tracee": transfer_out,
        "variation_transferts_simulee": share("transferts", transfer_out),
        "quantite_retournee_fournisseur_tracee": returned_supplier,
        "variation_retours_simulee": share("retours_fournisseur", returned_supplier),
        "quantite_non_attribuable": unresolved_qty,
        "variation_non_attribuable": None if unresolved_qty or status != "TRACE" else "0.0000",
        "calcul_monetaire_definitif": False,
        "p8_qualifie": bool(p8_qualifie), "bloquants": blockers,
        "note": "Simulation indicative seulement; aucune correction de couche ou écriture P3 n'est effectuée.",
    }
