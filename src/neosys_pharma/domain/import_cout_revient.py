"""Projection consolidée des coûts P6/P7/P8 par lot, sans écriture P3."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

PRECISION = Decimal("0.0001")


def _d(value):
    if value is None:
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except Exception:
        return None


def _round(value):
    return value.quantize(PRECISION, rounding=ROUND_HALF_UP)


def _split(amount: Decimal, weighted: list[tuple[str, Decimal]]) -> dict[str, Decimal]:
    """Découpe un montant à 4 décimales; résidu déterministe par plus fort reste."""
    if not weighted:
        return {}
    total_weight = sum((weight for _, weight in weighted), Decimal(0))
    if total_weight <= 0 or any(weight <= 0 for _, weight in weighted):
        return {}
    amount = _round(amount)
    units = int((amount / PRECISION).to_integral_value(rounding=ROUND_HALF_UP))
    exact = [(key, Decimal(units) * weight / total_weight) for key, weight in weighted]
    floors = {key: int(value) for key, value in exact}
    remainders = units - sum(floors.values())
    for key, _ in sorted(exact, key=lambda pair: (-(pair[1] - floors[pair[0]]), pair[0]))[:remainders]:
        floors[key] += 1
    return {key: Decimal(value) * PRECISION for key, value in floors.items()}


def projeter_couts_reception(lignes: list[dict]) -> dict:
    """Calcule une vue indicative d'entrées P7 confirmées déjà normalisées.

    Une ligne d'entrée représente une ligne de commande P6, regroupant ses
    réceptions et détails de lot. Les frais fournis sont des quotes-parts de la
    simulation P8 existante. Aucune valeur n'est persistée ni écrite dans P3.
    """
    result_rows = []
    for source in lignes:
        paid = int(source.get("quantite_payante_recue") or 0)
        free = int(source.get("quantite_gratuite_recue") or 0)
        lots = list(source.get("lots") or [])
        lot_weights = [(str(item["detail_reception_id"]), _d(item.get("quantite_stock")) or Decimal(0))
                       for item in lots]
        stock_total = sum((weight for _, weight in lot_weights), Decimal(0))
        p6_price = _d(source.get("prix_unitaire_p6"))
        p6_currency = source.get("devise_p6")
        p6_basis = source.get("base_prix")
        # Le coût P3 est porté par ligne de réception; deux réceptions de la
        # même ligne P6 peuvent donc avoir des corrections différentes.
        receipt_groups: dict[str, list[dict]] = {}
        for item in lots:
            receipt_groups.setdefault(str(item.get("ligne_reception_id") or "__sans_ligne__"), []).append(item)
        detail_costs: dict[str, dict] = {}
        for receipt_line_id, group in receipt_groups.items():
            split_known = all(type(item.get("quantite_payante_commande")) is int
                              and type(item.get("quantite_gratuite_commande")) is int
                              and type(item.get("quantite_payante_stock")) is int
                              and type(item.get("quantite_gratuite_stock")) is int
                              for item in group)
            group_paid = (sum(item["quantite_payante_commande"] for item in group)
                          if split_known else None)
            group_free = (sum(item["quantite_gratuite_commande"] for item in group)
                          if split_known else None)
            layers = [item for item in group if item.get("couche_cout_p3_id") or item.get("cout_p3_effectif")]
            effective_values = [item.get("cout_p3_effectif") for item in layers]
            effective_keys = {
                (value.get("statut_cout"), str(value.get("prix_unitaire_source")), value.get("devise"),
                 value.get("base_prix")) if value else None
                for value in effective_values
            }
            group_blockers = []
            if not split_known:
                group_blockers.append("VENTILATION_INCONNUE: la répartition payante/gratuite de cette réception historique ne peut pas être attribuée aux lots.")
            if layers:
                if len(layers) != len(group) or None in effective_keys or len(effective_keys) != 1:
                    group_price, group_currency, group_basis, group_status, group_effective = None, None, None, "INCONNU", {}
                    group_blockers.append("Couche P3 absente, incomplète ou incohérente entre les lots d'une ligne de réception.")
                else:
                    group_effective = effective_values[0] or {}
                    group_price = _d(group_effective.get("prix_unitaire_source"))
                    group_currency = group_effective.get("devise")
                    group_basis = group_effective.get("base_prix") or p6_basis
                    group_status = group_effective.get("statut_cout")
            else:
                group_effective = {}
                group_price, group_currency, group_basis = p6_price, p6_currency, p6_basis
                group_status = source.get("statut_cout_p3")
            for item in group:
                item_paid = item.get("quantite_payante_commande") if split_known else None
                item_free = item.get("quantite_gratuite_commande") if split_known else None
                item_paid_stock = item.get("quantite_payante_stock") if split_known else None
                item_free_stock = item.get("quantite_gratuite_stock") if split_known else None
                item_purchase = (group_price * item_paid
                                 if item_paid is not None and group_price is not None
                                 and group_status != "INCONNU" else None)
                detail_costs[str(item["detail_reception_id"])] = {
                    "prix": group_price, "devise": group_currency, "base": group_basis,
                    "statut": group_status, "effective": group_effective,
                    "achat": item_purchase, "paid": item_paid, "free": item_free,
                    "paid_stock": item_paid_stock, "free_stock": item_free_stock,
                    "group_paid": group_paid, "group_free": group_free,
                    "blockers": group_blockers,
                }

        fee_allocations = []
        for fee in source.get("frais") or []:
            if fee.get("statut") == "ANNULE":
                continue
            amount = _d(fee.get("montant"))
            if amount is None:
                continue
            distributed = _split(amount, lot_weights)
            for detail_id, share in distributed.items():
                fee_allocations.append((detail_id, {**fee, "montant_lot": share}))

        total_fees_by_detail: dict[str, list[dict]] = {}
        for detail_id, fee in fee_allocations:
            total_fees_by_detail.setdefault(detail_id, []).append(fee)

        for lot in lots:
            detail_id = str(lot["detail_reception_id"])
            qty = int(lot.get("quantite_stock") or 0)
            blockers = list(source.get("motifs_blocage") or [])
            warnings = []
            inventory_blockers = []
            if paid + free <= 0 or qty <= 0:
                blockers.append("Quantités reçues ou unités P3 inconnues.")
            if stock_total <= 0:
                blockers.append("Aucune base fiable en unités P3 pour répartir la valeur sur les lots.")
            if paid < int(source.get("quantite_payante_commandee") or 0) or free < int(source.get("quantite_gratuite_commandee") or 0):
                blockers.append("Réception partielle: des quantités commandées restent à recevoir ou à rapprocher.")
            cost_data = detail_costs.get(detail_id, {})
            price = cost_data.get("prix")
            currency = cost_data.get("devise")
            price_basis = cost_data.get("base")
            source_cost_status = cost_data.get("statut")
            effective = cost_data.get("effective") or {}
            blockers.extend(cost_data.get("blockers") or [])
            if source_cost_status == "INCONNU" or price is None or not currency:
                blockers.append("Coût source P3 inconnu; aucun prix de remplacement n'est utilisé.")
            elif price_basis not in {"HT", "TTC"}:
                blockers.append("Base HT/TTC du prix d'achat non précisée.")
            elif price_basis == "TTC":
                blockers.append("Prix TTC: recouvrabilité des taxes non déterminée; aucune qualification fiscale n'est présumée.")
            if price is not None and not effective.get("provenance"):
                warnings.append("La provenance détaillée du prix source n'est pas disponible dans les données consultées.")
            for fee in total_fees_by_detail.get(detail_id, []):
                ref = fee.get("reference") or fee.get("frais_id") or "frais sans référence"
                decision = fee.get("decision_qualification")
                tax = fee.get("traitement_fiscal")
                if decision in (None, "A_DETERMINER"):
                    blockers.append(f"Frais {ref} non qualifié ou à déterminer.")
                elif decision == "INCORPORABLE":
                    if fee.get("statut") != "JUSTIFIE":
                        blockers.append(f"Frais {ref} déclaré incorporable mais non justifié.")
                    if tax in {"RECUPERABLE", "INDETERMINEE"}:
                        blockers.append(f"Frais {ref}: traitement fiscal incompatible ou indéterminé.")
                elif decision != "NON_INCORPORABLE":
                    blockers.append(f"Frais {ref}: décision d'incorporabilité inconnue.")
                if fee.get("statut") not in {"JUSTIFIE", "ANNULE"} and decision == "INCORPORABLE":
                    blockers.append(f"Frais {ref} non justifié ({fee.get('statut')}).")
            returned = int(lot.get("quantite_retournee_stock") or 0)
            if returned:
                inventory_blockers.append("Retour physique constaté; règle d'affectation du coût retourné à arbitrer.")
                # A supplier return may also alter the eligible acquisition value.
                # Keep its P8 amount unqualified until its commercial/financial
                # regularization is known; traceability alone does not settle it.
                blockers.append("Retour fournisseur constaté; régularisation requise avant qualification du coût P8.")
            stock_out = int(lot.get("sorties_physiques_lot_site") or 0)
            if stock_out > 0:
                inventory_blockers.append("Des sorties physiques du lot existent; elles ne sont pas attribuables à cette couche sans méthode de consommation validée.")

            allocated_purchase = cost_data.get("achat")
            allocated_fees = total_fees_by_detail.get(detail_id, [])
            included_fee_candidates = [fee for fee in allocated_fees
                if fee.get("decision_qualification") == "INCORPORABLE"
                and fee.get("statut") == "JUSTIFIE"
                and fee.get("traitement_fiscal") not in {"RECUPERABLE", "INDETERMINEE"}]
            currency_relevant_fees = included_fee_candidates
            currencies = {currency} if currency else set()
            currencies.update(fee.get("devise") for fee in currency_relevant_fees if fee.get("devise"))
            if any(not fee.get("devise") for fee in currency_relevant_fees):
                blockers.append("Devise absente pour au moins un frais ventilé.")
            currency_comparable = len(currencies) <= 1
            if not currency_comparable:
                blockers.append("Frais et achat en devises différentes sans conversion P1 affectée à ce calcul.")
            fees_same_currency = all(fee.get("devise") == currency for fee in allocated_fees)
            fee_total = sum((fee["montant_lot"] for fee in included_fee_candidates), Decimal(0))
            total = None
            unit = None
            if allocated_purchase is not None and currency_comparable and not blockers:
                total = _round(allocated_purchase + fee_total)
                unit = _round(total / Decimal(qty)) if qty else None
            elif allocated_purchase is not None and currency_comparable and not returned:
                # Sous-total prévisionnel: seuls les frais qualifiés et explicitement
                # incorporables sont ajoutés; les blocages interdisent une conclusion finale.
                total = _round(allocated_purchase + fee_total)
                unit = _round(total / Decimal(qty)) if qty else None

            invoice = lot.get("facture") or {}
            comparison = "NON_COMPARABLE"
            delta = None
            amount_delta = None
            if not invoice or invoice.get("statut") != "RAPPROCHEE":
                blockers.append("Facture définitive absente ou non rapprochée de la réception.")
            if invoice and not invoice.get("conditions_fiscales_documentees"):
                blockers.append("Fiscalité de la facture définitive non documentée; coût non finalisable.")
            if invoice.get("ambiguous"):
                blockers.append("Plusieurs factures courantes éligibles pour cette ligne de réception.")
            if invoice:
                if (invoice.get("devise") == p6_currency
                        and invoice.get("base_prix") == p6_basis
                        and invoice.get("prix_unitaire") is not None
                        and p6_price is not None):
                    invoice_price = _d(invoice.get("prix_unitaire"))
                    if invoice_price is not None:
                        delta = _round(invoice_price - p6_price)
                        comparison = "CONCORDANT" if delta == 0 else "ECART"
                else:
                    comparison = "DEVISE_OU_BASE_INCOMPATIBLE"
            if invoice and invoice.get("devise") == p6_currency and invoice.get("base_prix") == p6_basis:
                invoice_amount = _d(invoice.get("montant_ligne"))
                p6_amount = _d(source.get("montant_ligne_p6"))
                if invoice_amount is not None and p6_amount is not None:
                    amount_delta = _round(invoice_amount - p6_amount)
                if delta not in (None, Decimal(0)):
                    blockers.append("Écart de prix unitaire entre la commande P6 et la facture définitive.")
                if amount_delta not in (None, Decimal(0)):
                    blockers.append("Écart de montant de ligne entre P6 et la facture définitive.")
                if invoice.get("quantite_payante") is not None and int(invoice["quantite_payante"]) != paid:
                    blockers.append("Écart de quantité payante entre facture et réception acceptée.")
                if invoice.get("quantite_gratuite") is not None and int(invoice["quantite_gratuite"]) != free:
                    blockers.append("Écart de quantité gratuite entre facture et réception acceptée.")

            status = "NON_VALORISABLE" if (blockers and (allocated_purchase is None or not currency_comparable or returned)) else "PROVISOIRE"
            if not blockers and total is not None and not inventory_blockers:
                status = "FINALISABLE"
            result_rows.append({
                "reception_id": str(lot.get("reception_id")),
                "ligne_reception_id": str(lot.get("ligne_reception_id")),
                "detail_reception_id": detail_id,
                "mouvement_p3_id": str(lot.get("mouvement_id")) if lot.get("mouvement_id") else None,
                "couche_cout_p3_id": str(lot.get("couche_cout_p3_id")) if lot.get("couche_cout_p3_id") else None,
                "commande_id": str(source.get("commande_id")),
                "ligne_commande_id": str(source.get("ligne_commande_id")),
                "reference_commande": source.get("reference_commande"),
                "produit_id": str(source.get("produit_id")), "produit": source.get("produit"),
                "conditionnement": source.get("conditionnement"), "lot_id": str(lot.get("lot_id")),
                "numero_lot": lot.get("numero_lot"),
                "quantite_payante_recue_ligne": cost_data.get("group_paid"),
                "quantite_gratuite_recue_ligne": cost_data.get("group_free"),
                "quantite_payante_lot_commande": cost_data.get("paid"),
                "quantite_gratuite_lot_commande": cost_data.get("free"),
                "quantite_payante_lot_stock": cost_data.get("paid_stock"),
                "quantite_gratuite_lot_stock": cost_data.get("free_stock"),
                "quantite_stock_unites": qty, "quantite_retournee_stock": returned,
                "prix_unitaire_p6": str(p6_price) if p6_price is not None else None,
                "prix_unitaire_effectif_p3": str(price) if price is not None else None,
                "devise_p6": p6_currency, "base_prix_p6": p6_basis,
                "base_prix": price_basis, "devise": currency,
                "statut_fiscal": ("A_ARBITRER_RECOUVRABILITE" if price_basis == "TTC"
                    else "PRIX_HT" if price_basis == "HT" else "INDETERMINE"),
                "quantite_payante_commandee": int(source.get("quantite_payante_commandee") or 0),
                "quantite_gratuite_commandee": int(source.get("quantite_gratuite_commandee") or 0),
                "ecart_reception_payante_commande": paid - int(source.get("quantite_payante_commandee") or 0),
                "ecart_reception_gratuite_commande": free - int(source.get("quantite_gratuite_commandee") or 0),
                "provenance_valeur_achat": effective.get("provenance") if effective else "P6 · prix validé de la ligne",
                "quantite_facturee_payante": invoice.get("quantite_payante"),
                "quantite_facturee_gratuite": invoice.get("quantite_gratuite"),
                "ecart_facture_payante_reception": (invoice.get("quantite_payante") - paid) if invoice.get("quantite_payante") is not None else None,
                "ecart_facture_gratuite_reception": (invoice.get("quantite_gratuite") - free) if invoice.get("quantite_gratuite") is not None else None,
                "prix_unitaire_facture": invoice.get("prix_unitaire"), "devise_facture": invoice.get("devise"),
                "ecart_unitaire_facture_p6": str(delta) if delta is not None else None,
                "montant_ligne_p6": str(source.get("montant_ligne_p6")) if source.get("montant_ligne_p6") is not None else None,
                "montant_ligne_facture": invoice.get("montant_ligne"),
                "ecart_montant_facture_p6": str(amount_delta) if amount_delta is not None else None,
                "reference_facture": invoice.get("reference"), "statut_facture": invoice.get("statut"),
                "facture": invoice,
                "facture_ambigue": bool(invoice.get("ambiguous")),
                "conditions_fiscales_facture_documentees": bool(invoice.get("conditions_fiscales_documentees")),
                "statut_recouvrabilite_taxes": "INDETERMINE",
                "comparaison_facture": comparison,
                "valeur_achat_allouee": str(_round(allocated_purchase)) if allocated_purchase is not None else None,
                "frais_directs": (str(_round(sum((_d(f.get("montant_lot")) or Decimal(0) for f in allocated_fees if f.get("classification") == "SPECIFIQUE"), Decimal(0)))) if fees_same_currency else None),
                "quote_part_frais_communs": (str(_round(sum((_d(f.get("montant_lot")) or Decimal(0) for f in allocated_fees if f.get("classification") == "COMMUN"), Decimal(0)))) if fees_same_currency else None),
                "frais_par_devise": {fee_currency: str(_round(sum((f["montant_lot"] for f in allocated_fees if f.get("devise") == fee_currency), Decimal(0)))) for fee_currency in sorted({f.get("devise") for f in allocated_fees if f.get("devise")})},
                "frais_sources": [{"frais_id": f.get("frais_id"), "version_id": f.get("version_id"),
                    "revision_frais": f.get("revision_frais"),
                    "revision_qualification": f.get("revision_qualification"),
                    "reference": f.get("reference"), "statut": f.get("statut"),
                    "categorie": f.get("categorie"), "methode": f.get("methode"),
                    "montant": str(_round(f["montant_lot"])), "devise": f.get("devise"),
                    "decision_qualification": f.get("decision_qualification") or "A_DETERMINER",
                    "traitement_fiscal": f.get("traitement_fiscal") or "INDETERMINEE",
                    "reference_composante": f.get("reference_composante"),
                    "motif_qualification": f.get("motif_qualification"),
                    "incorpore_dans_simulation": f in included_fee_candidates,
                    "eligibilite_cout_definitif": f.get("eligibilite_cout_definitif"),
                    "conversion_historique": f.get("conversion_historique")}
                    for f in allocated_fees],
                "frais_non_incorporables": [
                    {"reference": f.get("reference"), "montant": str(_round(f["montant_lot"])),
                     "devise": f.get("devise"), "decision": f.get("decision_qualification"),
                     "motif": f.get("motif_qualification")}
                    for f in allocated_fees if f.get("decision_qualification") == "NON_INCORPORABLE"],
                "frais_a_determiner": [
                    {"reference": f.get("reference"), "montant": str(_round(f["montant_lot"])),
                     "devise": f.get("devise"), "motif": f.get("motif_qualification")}
                    for f in allocated_fees if f.get("decision_qualification") in (None, "A_DETERMINER")],
                "diagnostic_couche_p3": {
                    "id_couche": str(lot.get("couche_cout_p3_id")) if lot.get("couche_cout_p3_id") else None,
                    "tracabilite_couches": lot.get("diagnostic_tracabilite_couches") or {
                        "statut": "INDETERMINE", "couches": [],
                        "mouvements_non_attribuables": [], "lecture_seule": True,
                    },
                    "cout_historique": {"statut": source_cost_status,
                        "prix_unitaire": str(price) if price is not None else None,
                        "devise": currency, "base": price_basis, "provenance": effective.get("provenance")},
                    "cout_recalcule_propose": {"montant": str(total) if total is not None else None,
                        "cout_unitaire": str(unit) if unit is not None else None,
                        "devise": currency, "base": price_basis},
                    "quantite_recue_initiale": int(lot.get("quantite_initiale_couche") or qty),
                    "quantite_stock_actuelle_lot_site": lot.get("quantite_stock_actuelle_lot_site"),
                    "sorties_physiques_lot_site": stock_out,
                    "quantite_retournee": returned,
                    "quantite_transferee_sortie_lot_site": lot.get("quantite_transferee_sortie_lot_site"),
                    "mouvements_stock_par_type": lot.get("mouvements_stock_par_type") or [],
                    "cout_p8_qualifie": bool(total is not None and not blockers),
                    "quantite_sortie_attribuable_a_couche": None,
                    "arbitrages": inventory_blockers,
                },
                "cout_total_previsionnel": str(total) if total is not None else None,
                "cout_unitaire_unite_stock": str(unit) if unit is not None else None,
                "statut_calcul": status, "motifs_blocage": sorted(set(blockers + inventory_blockers)),
                "avertissements_documentaires": sorted(set(warnings)),
                "unite_stock": lot.get("unite_stock"),
            })
    result_rows.sort(key=lambda row: (row["reference_commande"] or "", row["reception_id"], row["lot_id"]))
    return {"items": result_rows, "simulation": True, "appliquee_au_stock": False,
            "note": "CALCUL NON APPLIQUÉ AU STOCK. Vue indicative; P3 demeure inchangé."}
