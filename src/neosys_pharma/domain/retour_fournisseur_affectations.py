"""Pure validation and summaries for P7 return-settlement line allocations."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence


MONEY_TYPES = frozenset({"AVOIR", "REMBOURSEMENT_DECLARE"})
PHYSICAL_TYPES = frozenset({"REMPLACEMENT", "LIVRAISON_COMPLEMENTAIRE"})
ALLOCATION_TYPES = MONEY_TYPES | PHYSICAL_TYPES | {"ACCORD_COMMERCIAL"}


class AllocationInvalide(ValueError):
    pass


def _amount(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise AllocationInvalide("Le montant doit être décimal.") from exc
    if not result.is_finite() or result <= 0:
        raise AllocationInvalide("Le montant affecté doit être strictement positif et fini.")
    return result


def _active_allocations(events: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    cancelled = {str(event.get("affectation_origine_id")) for event in events
                 if event.get("type_evenement") == "ANNULATION" and event.get("affectation_origine_id")}
    return [event for event in events
            if event.get("type_evenement") == "AFFECTATION"
            and str(event.get("id_affectation")) not in cancelled]


def valider_affectation(
    *, origin: Mapping[str, Any], line: Mapping[str, Any], amount: Any = None,
    currency: str | None = None, paid_qty: int | None = None, free_qty: int | None = None,
    active_origin_allocations: Sequence[Mapping[str, Any]] = (),
    active_line_allocations: Sequence[Mapping[str, Any]] = (),
    proof_available: bool, overlap_justified: bool = False, motive: str = "",
) -> dict[str, Any]:
    """Check caps before persistence; caller locks return, source and line rows."""
    kind = origin.get("type")
    if kind not in ALLOCATION_TYPES:
        raise AllocationInvalide("Cette nature de régularisation ne peut pas être affectée.")
    parsed_amount = _amount(amount)
    if (parsed_amount is None) != (currency is None):
        raise AllocationInvalide("Un montant affecté exige sa devise, et inversement.")
    if currency is not None and (len(currency) != 3 or not currency.isascii() or currency != currency.upper() or not currency.isalpha()):
        raise AllocationInvalide("La devise doit être un code ISO majuscule de trois lettres.")
    if parsed_amount is not None:
        source_amount = _amount(origin.get("montant"))
        if source_amount is None or currency != origin.get("devise"):
            raise AllocationInvalide("Le montant ou la devise ne correspond pas à la régularisation source.")
        used = sum((_amount(row.get("montant")) or Decimal(0)) for row in active_origin_allocations)
        if used + parsed_amount > source_amount:
            raise AllocationInvalide("Le montant affecté dépasserait le solde de la régularisation source.")

    paid = 0 if paid_qty is None else paid_qty
    free = 0 if free_qty is None else free_qty
    if (isinstance(paid_qty, bool) or isinstance(free_qty, bool)
            or not isinstance(paid, int) or not isinstance(free, int) or paid < 0 or free < 0):
        raise AllocationInvalide("Les quantités payantes et gratuites doivent être des entiers positifs ou nuls.")
    physical_provided = paid_qty is not None or free_qty is not None
    if physical_provided and paid + free <= 0:
        raise AllocationInvalide("Une affectation physique doit porter une quantité positive.")
    if kind in MONEY_TYPES and (parsed_amount is None or physical_provided):
        raise AllocationInvalide("Cette régularisation monétaire exige un montant et n'accepte pas de quantité physique.")
    if kind in PHYSICAL_TYPES and not physical_provided:
        raise AllocationInvalide("Cette régularisation exige les quantités documentées payantes/gratuites.")
    if kind == "ACCORD_COMMERCIAL" and parsed_amount is None and not physical_provided:
        raise AllocationInvalide("L'accord doit préciser un montant ou des quantités documentées.")
    if (parsed_amount is not None or physical_provided) and not proof_available:
        raise AllocationInvalide("Une référence documentaire ou un justificatif existant est requis.")
    if not isinstance(motive, str) or not motive.strip():
        raise AllocationInvalide("Un motif est obligatoire.")

    returned_paid = int(line.get("quantite_payante") or 0)
    returned_free = int(line.get("quantite_gratuite") or 0)
    used_paid = sum(int(row.get("quantite_payante") or 0) for row in active_line_allocations)
    used_free = sum(int(row.get("quantite_gratuite") or 0) for row in active_line_allocations)
    exceeds = used_paid + paid > returned_paid or used_free + free > returned_free
    if exceeds and not overlap_justified:
        raise AllocationInvalide("Les quantités se chevauchent avec une autre régularisation physique active; documentez explicitement ce chevauchement.")
    if exceeds and len(motive.strip()) < 8:
        raise AllocationInvalide("Le chevauchement physique exige un motif détaillé.")
    return {"montant": parsed_amount, "devise": currency, "quantite_payante": paid if physical_provided else None,
            "quantite_gratuite": free if physical_provided else None,
            "chevauchement_justifie": bool(overlap_justified)}


def resumer_affectations(
    *, events: Sequence[Mapping[str, Any]], regularisations: Sequence[Mapping[str, Any]],
    lines: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compute unallocated amounts and per-line confirmed allocations only."""
    active = _active_allocations(events)
    by_origin: dict[str, list[Mapping[str, Any]]] = {}
    by_line: dict[str, list[Mapping[str, Any]]] = {}
    for allocation in active:
        by_origin.setdefault(str(allocation.get("regularisation_id")), []).append(allocation)
        by_line.setdefault(str(allocation.get("ligne_retour_id")), []).append(allocation)
    unallocated = []
    cancelled_origins = {str(row.get("regularisation_origine_id")) for row in regularisations
                         if row.get("type") == "ANNULATION_REGULARISATION" and row.get("regularisation_origine_id")}
    current_origins = {str(row.get("id")): row for row in regularisations
                       if row.get("type") != "ANNULATION_REGULARISATION"
                       and str(row.get("id")) not in cancelled_origins}
    for origin_id, origin in current_origins.items():
        rows = by_origin.get(origin_id, [])
        amount = Decimal(str(origin["montant"])) if origin.get("montant") is not None else None
        allocated = sum((Decimal(str(item["montant"])) for item in rows if item.get("montant") is not None), Decimal(0))
        unallocated.append({
            "regularisation_id": origin_id, "type": origin.get("type"),
            "montant_source": str(amount) if amount is not None else None,
            "montant_affecte": str(allocated) if amount is not None else None,
            "montant_non_affecte": str(max(Decimal(0), amount - allocated)) if amount is not None else None,
            "devise": origin.get("devise"),
            "quantite_source_documentee": None,
            "quantites_non_affectees": None if origin.get("type") in PHYSICAL_TYPES else None,
            "note": "Le modèle source ne porte pas de quantité totale de remplacement; les quantités non documentées restent inconnues." if origin.get("type") in PHYSICAL_TYPES else None,
        })
    per_line = {}
    for line in lines:
        line_id = str(line.get("id"))
        entries = by_line.get(line_id, [])
        monetary: dict[str, dict[str, Decimal]] = {}
        physical: dict[str, dict[str, int]] = {}
        for item in entries:
            kind = item.get("nature_snapshot")
            if item.get("montant") is not None:
                bucket = monetary.setdefault(str(item.get("devise")), {"avoir": Decimal(0), "remboursement_declare": Decimal(0), "accord": Decimal(0)})
                key = "avoir" if kind == "AVOIR" else "remboursement_declare" if kind == "REMBOURSEMENT_DECLARE" else "accord"
                bucket[key] += Decimal(str(item["montant"]))
            if item.get("quantite_payante") is not None or item.get("quantite_gratuite") is not None:
                bucket = physical.setdefault(str(kind), {"payantes": 0, "gratuites": 0})
                bucket["payantes"] += int(item.get("quantite_payante") or 0)
                bucket["gratuites"] += int(item.get("quantite_gratuite") or 0)
        per_line[line_id] = {
            "affectations_actives": [dict(item) for item in entries],
            "montants_par_devise": {currency: {key: str(value) for key, value in values.items()} for currency, values in sorted(monetary.items())},
            "quantites_physiques_par_nature": physical,
            "montants_non_affectes_par_origine": [],
            "note_montant_non_affecte": "Le solde non affecté reste au niveau de la régularisation source, sans imputation arbitraire à une ligne.",
        }
    return {"lignes": per_line, "soldes_non_affectes": unallocated,
            "affectations_actives": [dict(item) for item in active]}


def enrichir_simulation_ligne(
    simulation: Mapping[str, Any], *, line_summary: Mapping[str, Any],
) -> dict[str, Any]:
    """Join allocated evidence to RET-02A simulation; compare only trusted same-currency data."""
    result = dict(simulation)
    monetary = line_summary.get("montants_par_devise", {})
    result["montants_avoirs_affectes"] = {currency: values["avoir"]
                                           for currency, values in monetary.items() if values.get("avoir") != "0"}
    result["remboursements_declares_affectes"] = {
        currency: values["remboursement_declare"]
        for currency, values in monetary.items() if values.get("remboursement_declare") != "0"
    }
    result["quantites_remplacement_livraison"] = line_summary.get("quantites_physiques_par_nature", {})
    result["affectations_reglement_ligne"] = line_summary.get("affectations_actives", [])
    result["montants_non_affectes_par_origine"] = line_summary.get("montants_non_affectes_par_origine", [])
    values = result.get("simulation_valeur_acquisition_retour", {})
    comparison_currency = values.get("devise")
    eligible_credit = Decimal(0)
    eligible = bool(comparison_currency and values.get("montant") is not None)
    if "BASE_DE_PRIX_NON_PRECISEE" in set(result.get("bloqueurs", [])):
        eligible = False
    has_credit = False
    for allocation in line_summary.get("affectations_actives", []):
        if allocation.get("nature_snapshot") != "AVOIR" or allocation.get("montant") is None:
            continue
        has_credit = True
        if allocation.get("devise") != comparison_currency or not allocation.get("facture_exacte"):
            eligible = False
            continue
        eligible_credit += Decimal(str(allocation["montant"]))
    result["ecart_avoir_moins_cout"] = (
        {comparison_currency: str(eligible_credit - Decimal(str(values["montant"]))) }
        if eligible and has_credit else None
    )
    result["motif_ecart_indisponible"] = (
        None if eligible and has_credit else
        "Écart non calculé : montant/devise de coût, facture exacte ou affectation d'avoir fiable manquant. Les frais et fiscalités restent hors comparaison."
    )
    return result
