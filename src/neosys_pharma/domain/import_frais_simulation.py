"""Calcul prévisionnel, déterministe et sans effet de bord des frais P8."""
from __future__ import annotations

from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from typing import Iterable

PRECISION = Decimal("0.0001")
METHODS = {"VALEUR_ACHAT", "POIDS", "VOLUME", "QUANTITE"}


def _decimal(value) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _round_amount(value: Decimal) -> Decimal:
    return value.quantize(PRECISION, rounding=ROUND_HALF_UP)


def valeur_achat_prorata(montant_ligne, quantite_payante_assiette, quantite_payante_commandee):
    """Valeur d'achat proratisée sur les seules unités payantes.

    Les unités gratuites restent dans la méthode de ventilation QUANTITE, mais
    ne créent pas de montant d'achat lorsqu'on calcule l'assiette VALEUR_ACHAT.
    """
    amount = _decimal(montant_ligne)
    paid = _decimal(quantite_payante_assiette)
    ordered_paid = _decimal(quantite_payante_commandee)
    if amount is None or paid is None or ordered_paid is None or paid <= 0 or ordered_paid <= 0:
        return None
    return amount * paid / ordered_paid


def _line_output(line: dict) -> dict:
    public_fields = (
        "ligne_commande_id", "commande_id", "reference_commande", "produit_id", "produit",
        "conditionnement_id", "conditionnement", "fournisseur_id", "devise_commande", "base_prix",
        "quantite_payante_commandee", "quantite_gratuite_commandee",
        "quantite_expediee_payante", "quantite_expediee_gratuite",
        "quantite_acceptee_payante", "quantite_acceptee_gratuite",
        "receptions_lots", "conversion_historique",
    )
    return {key: line.get(key) for key in public_fields}


def repartir_montant(montant, bases: Iterable[tuple[str, object]]) -> dict[str, Decimal]:
    """Répartit à 4 décimales; les unités résiduelles vont aux plus forts restes.

    Les clés doivent être stables et uniques. Le résultat somme exactement au
    montant arrondi; aucun ordre de requête SQL ne peut donc changer l'issue.
    """
    total = _decimal(montant)
    entries = [(str(key), _decimal(weight)) for key, weight in bases]
    if total is None or total <= 0:
        raise ValueError("Le montant à répartir doit être connu et positif.")
    if not entries or len({key for key, _ in entries}) != len(entries):
        raise ValueError("La base doit contenir des lignes éligibles à clés uniques.")
    if any(weight is None or weight <= 0 for _, weight in entries):
        raise ValueError("Une base de répartition est absente, nulle ou négative.")
    total = _round_amount(total)
    weight_sum = sum((weight for _, weight in entries), Decimal(0))
    units = int((total / PRECISION).to_integral_value(rounding=ROUND_HALF_UP))
    exact_units = [(key, Decimal(units) * weight / weight_sum) for key, weight in entries]
    floors = {key: int(value.to_integral_value(rounding=ROUND_DOWN)) for key, value in exact_units}
    left = units - sum(floors.values())
    order = sorted(exact_units, key=lambda item: (-(item[1] - floors[item[0]]), item[0]))
    for key, _ in order[:left]:
        floors[key] += 1
    return {key: Decimal(value) * PRECISION for key, value in floors.items()}


def simuler_frais(frais: dict, lignes: list[dict], *, assiette: str) -> dict:
    """Simule un seul frais courant; aucun coût définitif ni écriture P3."""
    if assiette not in {"COMMANDEES", "EXPEDIEES", "RECUES"}:
        raise ValueError("L'assiette doit être COMMANDEES, EXPEDIEES ou RECUES.")
    amount = _decimal(frais.get("montant"))
    if amount is None or amount <= 0:
        raise ValueError("Le montant du frais doit être connu et positif.")
    fee_currency = frais.get("devise")
    result = {"frais_id": frais.get("frais_id"), "reference": frais.get("reference"),
              "categorie": frais.get("categorie"), "statut": frais.get("statut"),
              "classification": frais.get("classification"), "assiette": assiette,
              "montant_source": str(_round_amount(amount)), "devise": fee_currency,
              "eligibilite_cout_definitif": "ARBITRAGE_TAXE_REQUIS" if frais.get("categorie") == "DOUANE" else "A_CONFIRMER",
              "simulations": [], "non_repartissable": None,
              "montant_reparti": "0.0000", "montant_non_reparti": str(_round_amount(amount)),
              "controle_somme_ok": False}
    if frais.get("statut") == "ANNULE":
        result["non_repartissable"] = "Frais annulé; exclu de la simulation."
        return result
    if frais.get("classification") == "SPECIFIQUE":
        target = frais.get("ligne_commande_id")
        row = next((line for line in lignes if str(line.get("ligne_commande_id")) == str(target)), None)
        if row is None:
            result["non_repartissable"] = "La ligne P6 bénéficiaire n'est pas dans le périmètre du dossier/site."
            return result
        result["simulations"] = [{**_line_output(row), "frais_direct": str(_round_amount(amount)),
                                  "part_frais_communs": "0.0000", "methode": "DIRECTE",
                                  "conversion_historique": None}]
        result.update(montant_reparti=str(_round_amount(amount)), montant_non_reparti="0.0000", controle_somme_ok=True)
        return result

    method = frais.get("base_ventilation")
    result["methode"] = method
    if method not in METHODS:
        result["non_repartissable"] = "Aucune méthode de ventilation connue n'est explicitement renseignée."
        return result
    if method in {"POIDS", "VOLUME"}:
        basis_key = "poids_kg" if method == "POIDS" else "volume_m3"
        bases = []
        for line in lignes:
            value = _decimal(line.get(basis_key))
            if value is None or value <= 0:
                result["non_repartissable"] = f"Donnée structurée de {method.lower()} absente, nulle ou invalide pour au moins une ligne."
                return result
            bases.append((str(line["ligne_commande_id"]), value))
        if not bases:
            result["non_repartissable"] = "Aucune ligne éligible dans le périmètre."
            return result
    elif method == "VALEUR_ACHAT":
        bases = []
        for line in lignes:
            value = _decimal(line.get("valeur_achat_devise_frais"))
            if value is None or value <= 0:
                result["non_repartissable"] = "Valeur d'achat absente, nulle ou non comparable pour au moins une ligne."
                return result
            if line.get("base_prix") not in {"HT", "TTC"}:
                result["non_repartissable"] = "Base fiscale d'au moins une ligne inconnue ou NON_PRECISEE."
                return result
            bases.append((str(line["ligne_commande_id"]), value))
        if not bases:
            result["non_repartissable"] = "Aucune ligne éligible dans le périmètre."
            return result
        if len({line.get("base_prix") for line in lignes}) != 1:
            result["non_repartissable"] = "Bases HT/TTC mixtes; aucune comparaison fiable n'est possible."
            return result
    elif method == "QUANTITE":
        quantity_key = {"COMMANDEES": "quantite_totale_commandee",
                        "EXPEDIEES": "quantite_totale_expediee",
                        "RECUES": "quantite_totale_acceptee"}[assiette]
        bases = []
        for line in lignes:
            qty = _decimal(line.get(quantity_key))
            if qty is None or qty <= 0:
                continue
            bases.append((str(line["ligne_commande_id"]), qty))
        if not bases:
            result["non_repartissable"] = f"Aucune quantité totale {assiette.lower()} connue et positive."
            return result
    else:  # garde défensive si la liste METHODS évolue
        result["non_repartissable"] = "Méthode de ventilation non implémentée."
        return result
    try:
        shares = repartir_montant(amount, bases)
    except ValueError as exc:
        result["non_repartissable"] = str(exc)
        return result
    by_id = {str(line["ligne_commande_id"]): line for line in lignes}
    result["simulations"] = [{**_line_output(by_id[key]), "frais_direct": "0.0000",
                              "part_frais_communs": str(value), "methode": method,
                              "conversion_historique": by_id[key].get("conversion_historique")}
                             for key, value in sorted(shares.items())]
    allocated = sum(shares.values(), Decimal(0))
    result.update(montant_reparti=str(allocated), montant_non_reparti="0.0000",
                  controle_somme_ok=allocated == _round_amount(amount))
    return result


def synthese_simulations(items: Iterable[dict]) -> list[dict]:
    """Agrège par statut et devise, sans addition croisée ni frais annulés."""
    totals: dict[tuple[str, str], dict] = {}
    for item in items:
        if item.get("statut") == "ANNULE":
            continue
        key = (item.get("statut"), item.get("devise"))
        bucket = totals.setdefault(key, {"statut": key[0], "devise": key[1],
            "montant_source": Decimal(0), "montant_reparti": Decimal(0),
            "montant_non_reparti": Decimal(0)})
        for field in ("montant_source", "montant_reparti", "montant_non_reparti"):
            bucket[field] += Decimal(str(item[field]))
    return [{key: str(value) if isinstance(value, Decimal) else value for key, value in bucket.items()}
            for _, bucket in sorted(totals.items())]
