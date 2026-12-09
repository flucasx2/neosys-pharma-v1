"""Read-only financial reconciliation for P7 supplier returns.

The result is an estimate for review. It never changes a P3 layer, movement,
invoice or P8 payment. Monetary amounts stay grouped by their source currency.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Mapping, Sequence


_MONEY = Decimal("0.0001")


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return amount if amount.is_finite() else None


def _money(value: Decimal) -> Decimal:
    return value.quantize(_MONEY, rounding=ROUND_HALF_UP)


def derniere_version_facture(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Keep invoice-line snapshots from each invoice's latest revision only."""
    revisions: dict[str, int] = {}
    for row in rows:
        invoice_id = str(row.get("facture_id"))
        revisions[invoice_id] = max(revisions.get(invoice_id, 0), int(row.get("revision") or 0))
    return [row for row in rows
            if int(row.get("revision") or 0) == revisions.get(str(row.get("facture_id")), -1)]


def simuler_ligne_retour(
    *, line: Mapping[str, Any], movement: Mapping[str, Any] | None,
    layer: Mapping[str, Any] | None, effective_cost: Mapping[str, Any] | None,
    invoices: Sequence[Mapping[str, Any]] = (),
    fees: Sequence[Mapping[str, Any]] = (),
    traced_out_quantity: int = 0,
) -> dict[str, Any]:
    """Build a conservative per-return-line reconciliation payload.

    ``movement`` must already have been validated against the line's source
    stock/lot/scope by the persistence adapter. Invoice rows are supplied with
    an ``exact_receipt_match`` flag. A return's declared regularizations are
    deliberately not allocated here: their schema is return/invoice scoped,
    not return-line scoped.
    """
    expected_stock = int(line.get("quantite_stock") or 0)
    physical = 0
    movement_status = "NON_SORTI_PHYSIQUEMENT"
    if movement is not None:
        delta = int(movement.get("delta_physique") or 0)
        if (movement.get("type") == "RETOUR_FOURNISSEUR"
                and delta == -expected_stock and expected_stock > 0):
            physical = expected_stock
            movement_status = "SORTIE_P3_CONFIRMEE"
        else:
            movement_status = "MOUVEMENT_P3_INCOHERENT"

    blockers: list[str] = []
    warnings: list[str] = []
    current_value = None
    currency = None
    unit_cost = None
    current = effective_cost or {}
    if physical == 0:
        blockers.append("SORTIE_PHYSIQUE_P3_NON_DEMONTREE")
    if layer is None:
        blockers.append("COUCHE_ACQUISITION_ABSENTE")
    elif not effective_cost or current.get("statut") != "CONNU":
        blockers.append("COUT_EFFECTIF_INCONNU")
    elif physical > 0:
        paid_quantity = int(layer.get("quantite_payante") or 0)
        stock_quantity = int(layer.get("quantite_stock") or 0)
        price = _decimal(current.get("montant"))
        currency = current.get("devise")
        if price is None or price < 0 or not currency:
            blockers.append("SNAPSHOT_COUT_INCOMPLET")
        elif paid_quantity < 0 or stock_quantity <= 0 or physical > stock_quantity:
            blockers.append("QUANTITES_COUCHE_INCOHERENTES")
        else:
            # Layer price is the effective P6 pack price. Free packs dilute the
            # layer's total over all stock units; they do not add purchase value.
            unit_cost = _money(price * Decimal(paid_quantity) / Decimal(stock_quantity))
            current_value = _money(unit_cost * Decimal(physical))
            if current.get("base_prix") not in {"HT", "TTC"}:
                blockers.append("BASE_DE_PRIX_NON_PRECISEE")
            if int(layer.get("quantite_gratuite") or 0) > 0:
                warnings.append("COUT_UNITAIRE_DILUE_SUR_UNITES_PAYANTES_ET_GRATUITES")
            if current.get("revision_correction", 0):
                warnings.append("COUT_EFFECTIF_ISSU_D_UNE_CORRECTION_HISTORISEE")

    if traced_out_quantity > 0:
        warnings.append("COUCHES_PARTIELLEMENT_CONSOMMEES_TRACABLES_PRESENTES")
    if not invoices:
        blockers.append("FACTURE_P7_LIGNE_ORIGINE_NON_RAPPROCHEE")
    elif not any(inv.get("exact_receipt_match") and inv.get("statut") not in {"ANNULEE", "CONTESTEE"}
                 for inv in invoices):
        blockers.append("FACTURE_NON_RAPPROCHEE_A_LA_RECEPTION_OU_CONTESTEE")
    if fees:
        warnings.append("FRAIS_P8_LIES_A_LA_COUCHE_PRESENTS_PART_NON_ATTRIBUEE_AU_RETOUR")
    else:
        warnings.append("FRAIS_IMPORTATION_RECUPERABLES_EVENTUELS_NON_DEMONTRES")
    # A declared credit/refund is evidence of a declaration only, not proof of
    # receipt. It is surfaced at return level and never used as a P3 correction.

    return {
        "ligne_retour_id": str(line.get("id")),
        "detail_reception_id": str(line.get("detail_reception_id")),
        "bon_reception_id": str(line.get("bon_reception_id")),
        "ligne_commande_id": str(line.get("ligne_commande_id")),
        "lot_id": str(line.get("lot_id")),
        "quantites_retournees": {
            "payantes": int(line.get("quantite_payante") or 0),
            "gratuites": int(line.get("quantite_gratuite") or 0),
            "stock_demande": expected_stock,
            "stock_physiquement_sorti": physical,
        },
        "mouvement_physique": movement_status,
        "factures": [dict(item) for item in invoices],
        "couche": None if layer is None else {
            "id": str(layer.get("id")),
            "quantite_payante_initiale": int(layer.get("quantite_payante") or 0),
            "quantite_gratuite_initiale": int(layer.get("quantite_gratuite") or 0),
            "quantite_stock_initiale": int(layer.get("quantite_stock") or 0),
            "quantite_sortie_tracee": int(traced_out_quantity),
            "quantite_restante": None,
            "raison_restant_inconnu": "Les affectations ne couvrent pas nécessairement les ventes, retours et transferts historiques.",
            "cout_effectif_unitaire_source": str(current.get("montant")) if current.get("montant") is not None else None,
            "devise": currency,
            "base_prix": current.get("base_prix"),
            "revision_correction": current.get("revision_correction", 0),
            "provenance_cout": current.get("provenance"),
            "date_cout_effectif": current.get("date"),
            "acteur_correction": current.get("acteur_id"),
            "motif_correction": current.get("justification"),
        },
        "simulation_valeur_acquisition_retour": {
            "montant": str(current_value) if current_value is not None else None,
            "cout_unitaire_stock": str(unit_cost) if unit_cost is not None else None,
            "devise": currency,
            "provenance": "COUCHE_P3_COUT_EFFECTIF_PRORATA_UNITE_STOCK" if current_value is not None else None,
        },
        "frais_importation_lies": [dict(item) for item in fees],
        "frais_reaffectes_au_retour": None,
        "ecart_avoir_moins_cout": None,
        "motif_ecart_indisponible": "Aucun avoir n'est réparti sur une ligne sans affectation documentaire explicite; frais et devises restent distincts.",
        "bloqueurs": sorted(set(blockers)),
        "avertissements": sorted(set(warnings)),
        "finalisable": False,
        "mention": "SIMULATION — AUCUNE CORRECTION P3 APPLIQUÉE",
    }


def simuler_regularisations(regularisations: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize current declarations per currency without claiming settlement."""
    annulled = {str(row.get("regularisation_origine_id")) for row in regularisations
                if row.get("type") == "ANNULATION_REGULARISATION" and row.get("regularisation_origine_id")}
    by_currency: dict[str, Decimal] = {}
    declared: list[dict[str, Any]] = []
    for row in regularisations:
        if row.get("type") == "ANNULATION_REGULARISATION" or str(row.get("id")) in annulled:
            continue
        if row.get("type") in {"AVOIR", "REMBOURSEMENT_DECLARE"} and row.get("montant") is not None:
            currency = row.get("devise")
            amount = _decimal(row.get("montant"))
            if currency and amount is not None:
                by_currency[currency] = by_currency.get(currency, Decimal("0")) + amount
        declared.append({
            "id": str(row.get("id")), "type": row.get("type"),
            "montant_declare": row.get("montant"), "devise": row.get("devise"),
            "reference_document": row.get("reference_document"),
            "facture_id": row.get("facture_id"), "motif": row.get("motif"),
            "preuve_reglement": "NON_VERIFIEE" if row.get("type") == "REMBOURSEMENT_DECLARE" else "NON_DEMONTREE",
        })
    return {
        "declarations_actives": declared,
        "montants_declares_par_devise": {currency: str(_money(amount)) for currency, amount in sorted(by_currency.items())},
        "montants_verifies_recus": {},
        "ecarts_cout_avoir": None,
        "bloqueurs_cloture_financiere": ["REGLEMENT_EFFECTIF_NON_VERIFIE"] if declared else ["REGULARISATION_COMMERCIALE_ABSENTE"],
        "note": "Déclaration commerciale P7 distincte d'un paiement P8 ou d'une preuve bancaire.",
    }


def diagnostic_cloture_retour(
    *, statut_retour: str, lines: Sequence[Mapping[str, Any]],
    regularisations: Mapping[str, Any],
) -> dict[str, Any]:
    """Report closure evidence by phase; does not approve a transition."""
    active = regularisations.get("declarations_actives", [])
    physical = all((item.get("quantites_retournees") or {}).get("stock_physiquement_sorti", 0)
                   == (item.get("quantites_retournees") or {}).get("stock_demande", 0)
                   for item in lines) and bool(lines)
    supplier_decision = statut_retour if statut_retour in {"ACCEPTE", "REFUSE"} else None
    commercial = bool(active)
    refund_declared = any(item.get("type") == "REMBOURSEMENT_DECLARE" for item in active)
    return {
        "sortie_physique": "CONFIRMEE" if physical else "NON_DEMONTREE_OU_PARTIELLE",
        "decision_fournisseur": supplier_decision or "EN_ATTENTE",
        "regularisation_commerciale": "DECLAREE" if commercial else "ABSENTE",
        "regularisation_financiere": "REMBOURSEMENT_DECLARE_NON_VERIFIE" if refund_declared else "NON_DEMONTREE",
        "consequence_valorisation": "SIMULATION_SEULE_NON_APPLIQUEE_A_P3",
        "cloture_financiere_demontrable": False,
        "blocages": [
            "AUCUNE_PREUVE_DE_REGLEMENT_FINANCIER_LIEE_AU_RETOUR",
            "MONTANT_D_AVOIR_NON_REPARTI_PAR_LIGNE",
            "CONSEQUENCES_COUTS_ET_FRAIS_NON_FINALISEES",
        ],
        "note": "Diagnostic consultatif. Les transitions et règles P7 existantes ne sont pas modifiées.",
    }
