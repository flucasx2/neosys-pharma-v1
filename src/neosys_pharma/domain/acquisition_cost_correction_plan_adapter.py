"""Pure adapter from P3/P7/P8 read snapshots to the 07A correction planner."""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from neosys_pharma.domain.acquisition_cost_correction_plan import planifier_correction_couche


PRECISION = Decimal("0.0001")


def _decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def _fingerprint(value):
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _stock_unit_cost(amount_value, *, paid_qty, free_qty, stock_qty, factor_num, factor_den):
    """Normalize a persisted paid-pack price using the layer's stored snapshot."""
    amount = _decimal(amount_value)
    if (amount is None or stock_qty <= 0 or paid_qty < 0
            or factor_num <= 0 or factor_den <= 0):
        return None
    pack_qty = paid_qty
    # Both paid and free P6 units contributed physical units. Validate that the
    # layer's immutable package ratio explains its recorded physical quantity.
    total_order_units = paid_qty + free_qty
    if total_order_units * factor_num % factor_den:
        return None
    if total_order_units * factor_num // factor_den != stock_qty:
        return None
    return (amount * Decimal(pack_qty) / Decimal(stock_qty)).quantize(PRECISION, rounding=ROUND_HALF_UP)


def _history_cost(value, *, layer, status):
    if status == "INCONNU":
        return {"statut": "INCONNU", "cout_unitaire_stock": None,
                "devise": None, "base_prix": value.get("base_prix"),
                "provenance": value.get("provenance")}
    normalized = _stock_unit_cost(
        value.get("prix_unitaire_source"), paid_qty=int(layer.quantite_payante),
        free_qty=int(layer.quantite_gratuite),
        stock_qty=int(layer.quantite_stock), factor_num=int(layer.facteur_numerateur),
        factor_den=int(layer.facteur_denominateur),
    )
    if normalized is None:
        return {"statut": "CONNU", "cout_unitaire_stock": None,
                "devise": value.get("devise"), "base_prix": value.get("base_prix"),
                "provenance": value.get("provenance"), "conversion_unite_valide": False}
    return {"statut": "CONNU", "cout_unitaire_stock": normalized,
            "devise": value.get("devise"), "base_prix": value.get("base_prix"),
            "provenance": value.get("provenance"), "conversion_unite_valide": True}


def planifier_depuis_snapshots(*, couche, corrections, projection_items, dispositions,
                               organisation_id, dossier_id):
    """Adapt normalized SQL read results without inventing missing source facts.

    ``projection_items`` must be all P8 rows belonging to one persisted P3 layer.
    A projection reference is an ephemeral identity derived from the exact
    persisted invoice/fee versions; it does not pretend that P8 stored a plan.
    """
    if not projection_items:
        raise ValueError("Le plan exige au moins une ligne P8 pour la couche.")
    layer_id = str(couche.id_couche)
    stock_qty = int(couche.quantite_stock)
    paid_qty = int(couche.quantite_payante)
    free_qty = int(couche.quantite_gratuite)
    factor_num = int(couche.facteur_numerateur)
    factor_den = int(couche.facteur_denominateur)
    if (paid_qty + free_qty) * factor_num % factor_den or (
        (paid_qty + free_qty) * factor_num // factor_den != stock_qty
    ):
        dispositions = [{"bucket_ref": "unite-non-demontree", "nature": "NON_ATTRIBUABLE",
                         "quantite": stock_qty, "statut_tracabilite": "INDETERMINE",
                         "quantite_attribuable": 0}]

    historical = _history_cost({
        "prix_unitaire_source": couche.prix_unitaire_source,
        "devise": couche.devise, "base_prix": couche.base_prix,
        "provenance": couche.provenance,
    }, layer=couche, status=couche.statut_cout)
    history_rows = []
    for row in corrections:
        normalized = _history_cost({
            "prix_unitaire_source": row.prix_unitaire_source,
            "devise": row.devise, "base_prix": row.base_prix,
            "provenance": row.provenance,
        }, layer=couche, status=row.statut_cout)
        history_rows.append({
            "id_correction": str(row.id_correction), "revision": int(row.revision),
            "correction_precedente_id": str(row.correction_precedente_id) if row.correction_precedente_id else None,
            "statut_cout": normalized["statut"],
            "cout_unitaire_stock": normalized["cout_unitaire_stock"],
            "devise": normalized["devise"], "base_prix": normalized["base_prix"],
            "provenance": row.provenance,
            "conversion_unite_valide": normalized.get("conversion_unite_valide", True),
        })

    currencies = {row.get("devise") for row in projection_items}
    bases = {row.get("base_prix") for row in projection_items}
    totals = [_decimal(row.get("cout_total_previsionnel")) for row in projection_items]
    total = sum((value for value in totals if value is not None), Decimal(0))
    invoices = []
    fees = {}
    provenance = {"organisation_id": str(organisation_id), "dossier_id": str(dossier_id),
                  "couche_id": layer_id, "facteurs_unite": {
                      "numerateur": factor_num, "denominateur": factor_den,
                      "quantite_payante": paid_qty, "quantite_gratuite": free_qty,
                      "quantite_stock": stock_qty}, "factures": [], "versions_frais": []}
    for row in projection_items:
        invoice = row.get("facture") or {}
        if invoice.get("version_id"):
            invoices.append(invoice)
        for fee in row.get("frais_sources") or []:
            key = (fee.get("frais_id"), fee.get("version_id"), fee.get("reference_composante"),
                   fee.get("decision_qualification"), fee.get("traitement_fiscal"), fee.get("devise"))
            prior = fees.get(key)
            if prior is None:
                fees[key] = {**fee, "montant": _decimal(fee.get("montant")) or Decimal(0)}
            else:
                prior["montant"] += _decimal(fee.get("montant")) or Decimal(0)
    invoice_ids = {(str(row.get("facture_id")), str(row.get("version_id")), int(row.get("revision") or 0))
                   for row in invoices}
    invoice_exact = len(invoice_ids) == 1 and len(invoices) == len(projection_items) and all(
        row.get("statut") == "RAPPROCHEE" and row.get("conditions_fiscales_documentees") is True
        for row in invoices)
    invoice_provenance = sorted({(str(row.get("facture_id")), str(row.get("version_id")),
                                  str(row.get("ligne_facture_id"))) for row in invoices})
    fee_sources = []
    for key, fee in sorted(fees.items(), key=lambda pair: tuple(str(v or "") for v in pair[0])):
        proof = fee.get("conversion_historique")
        if proof:
            proof = {
                **proof, "fournisseur": "P1", "valide": bool(proof.get("snapshot_id")),
                "reference_snapshot": proof.get("snapshot_id"),
                "taux_historique": proof.get("taux"),
                "devise_source": proof.get("devise_source"), "devise_cible": proof.get("devise_cible"),
            }
        fee_sources.append({**fee, "montant": fee["montant"],
                            "reference": fee.get("reference") or fee.get("frais_id"),
                            "incorpore_dans_simulation": fee.get("incorpore_dans_simulation") is True,
                            "conversion_historique": proof})
        provenance["versions_frais"].append({"frais_id": key[0], "version_id": key[1],
                                              "revision_frais": fee.get("revision_frais"),
                                              "revision_qualification": fee.get("revision_qualification"),
                                              "reference_composante": key[2]})
    provenance["factures"] = [{"facture_id": a, "version_id": b, "ligne_facture_id": c}
                               for a, b, c in invoice_provenance]
    provenance["versions_frais"].sort(key=lambda row: tuple(str(v or "") for v in row.values()))

    source_fingerprint = _fingerprint({
        "layer_id": layer_id, "layer_revision": len(corrections),
        "p8_items": projection_items, "invoices": provenance["factures"],
        "fees": provenance["versions_frais"], "corrections": history_rows,
    })
    qualification_version = "|".join(sorted({
        *(f"FACTURE:{row[1]}:R{row[2]}" for row in invoice_ids),
        *(f"FRAIS:{row['version_id']}:{row.get('revision_frais')}" for row in provenance["versions_frais"]),
    }))
    proposal = {
        "reference_calcul": f"P8-PROJECTION:{dossier_id}:{layer_id}",
        "version_qualification": qualification_version,
        "empreinte_calcul": source_fingerprint,
        "statut_calcul": ("FINALISABLE" if all(row.get("statut_calcul") == "FINALISABLE"
                                                 for row in projection_items) else "BLOQUE"),
        "cout_p8_qualifie": all((row.get("diagnostic_couche_p3") or {}).get("cout_p8_qualifie") is True
                                 for row in projection_items),
        "simulation": True, "appliquee_au_stock": False,
        "cout_unitaire_stock": (total / Decimal(stock_qty)).quantize(PRECISION, rounding=ROUND_HALF_UP)
                               if stock_qty and len(totals) == len(projection_items) and all(v is not None for v in totals) else None,
        "devise": next(iter(currencies)) if len(currencies) == 1 else None,
        "base_prix": next(iter(bases)) if len(bases) == 1 else None,
        "fiscalite_documentee": invoice_exact,
        "facture": {"exacte": invoice_exact, "statut": "RAPPROCHEE" if invoice_exact else "NON_RAPPROCHEE",
                    "conditions_fiscales_documentees": invoice_exact},
        "provenance": provenance, "frais_sources": fee_sources,
    }
    normalized_layer = {
        "id_couche": layer_id, "organisation_id": str(organisation_id),
        "quantite_initiale_stock": stock_qty,
        "cout_historique_source": historical,
        "corrections_existantes": history_rows,
    }
    return planifier_correction_couche(couche=normalized_layer, proposition_p8=proposal,
                                       dispositions=dispositions)
