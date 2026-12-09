"""Read-only presentation rules for acquisition evidence in P3 reports."""
def valorisation_couche(cost_status: str, amount, currency: str | None, price_basis: str):
    if cost_status != "CONNU" or amount is None or not currency:
        return "NON VALORISABLE", "Le coût source est inconnu ou incomplet."
    if price_basis not in ("HT", "TTC"):
        return "NON VALORISABLE", "La base de prix source n’est pas précisée."
    return (
        "COÛT SOURCE CONNU — VALEUR DU STOCK NON CALCULÉE",
        "Aucun coût total n’est calculé : l’affectation des sorties aux couches n’est pas définie.",
    )


def effective_cost_record(layer, corrections):
    """Select the latest correction, keeping the original layer untouched."""
    latest = max(
        (row for row in corrections if row.couche_id == layer.id_couche),
        key=lambda row: row.revision,
        default=None,
    )
    if latest is None:
        return {
            "statut": layer.statut_cout, "montant": layer.prix_unitaire_source,
            "devise": layer.devise, "base_prix": layer.base_prix,
            "revision_correction": 0, "provenance": layer.provenance,
            "acteur_id": None, "date": layer.cree_le.isoformat(), "justification": None,
        }
    return {
        "statut": latest.statut_cout, "montant": latest.prix_unitaire_source,
        "devise": latest.devise, "base_prix": latest.base_prix,
        "revision_correction": latest.revision, "provenance": latest.provenance,
        "acteur_id": str(latest.acteur_id), "date": latest.cree_le.isoformat(),
        "justification": latest.justification,
    }


def cout_effectif_payload(layer, effective: dict):
    status_value, reason = valorisation_couche(
        effective["statut"], effective["montant"], effective["devise"], effective["base_prix"],
    )
    return {
        "couche_id": str(layer.id_couche),
        "reception_id": str(layer.bon_id),
        "ligne_reception_id": str(layer.ligne_reception_id),
        "ligne_commande_id": str(layer.ligne_commande_id),
        "produit_id": str(layer.produit_id),
        "conditionnement_id": str(layer.conditionnement_id),
        "site_id": str(layer.site_id),
        "quantite_payante": layer.quantite_payante,
        "quantite_gratuite": layer.quantite_gratuite,
        "quantite_stock": layer.quantite_stock,
        "unite_stock": layer.unite_stock,
        "facteur_numerateur": layer.facteur_numerateur,
        "facteur_denominateur": layer.facteur_denominateur,
        "mode_approvisionnement": layer.mode_approvisionnement,
        "cout_source": {
            "statut": layer.statut_cout,
            "montant_unitaire": str(layer.prix_unitaire_source) if layer.prix_unitaire_source is not None else None,
            "devise": layer.devise,
            "base_prix": layer.base_prix,
            "provenance": layer.provenance,
        },
        "cout_effectif": {
            "statut": effective["statut"],
            "montant_unitaire": str(effective["montant"]) if effective["montant"] is not None else None,
            "devise": effective["devise"],
            "base_prix": effective["base_prix"],
            "revision_correction": effective["revision_correction"],
            "provenance": effective["provenance"],
            "acteur_id": effective.get("acteur_id"),
            "date": effective.get("date"),
            "justification": effective.get("justification"),
        },
        "statut_valorisation": status_value,
        "motif_valorisation": reason,
    }


def assert_stock_read_scope(*, requested_organisation, requested_site, layer_organisation, layer_site, location_id, allowed_locations):
    if requested_organisation != layer_organisation or requested_site != layer_site:
        raise PermissionError("Coût d’acquisition hors de l’organisation ou du site autorisé.")
    if location_id not in set(allowed_locations):
        raise PermissionError("Aucune affectation de lecture sur l’emplacement de cette entrée.")
    return True


def couches_export_text(items):
    """Compact source/effective facts for existing CSV/XLSX/PDF stock reports."""
    summaries = []
    for item in items:
        source = item["cout_source"]
        effective = item["cout_effectif"]
        source_amount = source["montant_unitaire"] or "inconnu"
        source_currency = source["devise"] or "devise inconnue"
        effective_amount = effective["montant_unitaire"] or "inconnu"
        effective_currency = effective["devise"] or "devise inconnue"
        summaries.append(
            f"{item['reference_reception']} · payant {item['quantite_payante']} + gratuit {item['quantite_gratuite']} "
            f"· source {source_amount} {source_currency} {source['base_prix']} ({source['statut']}) "
            f"· effectif {effective_amount} {effective_currency} {effective['base_prix']} "
            f"(révision {effective['revision_correction']}) · {item['statut_valorisation']}"
        )
    return " | ".join(summaries) if summaries else "Aucune couche P7 d’acquisition documentée"
