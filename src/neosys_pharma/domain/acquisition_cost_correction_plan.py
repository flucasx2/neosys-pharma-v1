"""Pure, deterministic planning for P8-to-P3 acquisition-cost corrections.

This module consumes normalized read models only. It never imports SQLAlchemy,
opens a session, or applies a P3/P8 write. Every amount is an indicative plan.
"""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP
from uuid import UUID, uuid5


PRECISION = Decimal("0.0001")
_PLAN_NAMESPACE = UUID("7ef6d491-a8c6-4ef1-8d58-413f4ab4c467")
_DISPOSITIONS = frozenset({
    "STOCK_DISPONIBLE", "VENTE", "TRANSFERT_DESTINATION", "TRANSFERT_EN_COURS",
    "RETOUR_CLIENT_REINTEGRE", "RETOUR_CLIENT_QUARANTAINE",
    "RETOUR_FOURNISSEUR_CONFIRME", "NON_ATTRIBUABLE",
})
_STOCK_DISPOSITIONS = frozenset({
    "STOCK_DISPONIBLE", "TRANSFERT_DESTINATION", "RETOUR_CLIENT_REINTEGRE",
})


class PlanCorrectionInvalide(ValueError):
    """Malformed normalized input; do not silently omit it from a plan."""


def _decimal(value, label: str, *, nullable: bool = False) -> Decimal | None:
    if value is None and nullable:
        return None
    if isinstance(value, bool):
        raise PlanCorrectionInvalide(f"{label}: montant décimal invalide.")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise PlanCorrectionInvalide(f"{label}: montant décimal invalide.") from exc
    if not amount.is_finite():
        raise PlanCorrectionInvalide(f"{label}: le montant doit être fini.")
    return amount


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(PRECISION, rounding=ROUND_HALF_UP))


def _integer(value, label: str, *, nullable: bool = False) -> int | None:
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PlanCorrectionInvalide(f"{label}: quantité attendue en entier positif ou nul.")
    return value


def _currency(value, label: str) -> str | None:
    if value is None:
        return None
    if (not isinstance(value, str) or len(value) != 3 or not value.isascii()
            or not value.isalpha() or value != value.upper()):
        raise PlanCorrectionInvalide(f"{label}: code devise invalide.")
    return value


def _jsonable(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _fingerprint(value) -> str:
    canonical = json.dumps(_jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _rounded_split(total: Decimal, rows: list[dict], quantity_key: str) -> dict[str, Decimal]:
    """Allocate a signed, 4-decimal total exactly using largest remainder."""
    if not rows:
        return {}
    amount = total.quantize(PRECISION, rounding=ROUND_HALF_UP)
    units = int((abs(amount) / PRECISION).to_integral_value(rounding=ROUND_HALF_UP))
    weights = [(row["bucket_ref"], row[quantity_key]) for row in rows if row[quantity_key] > 0]
    denominator = sum(q for _, q in weights)
    if not denominator or not units:
        return {ref: Decimal(0).quantize(PRECISION) for ref, _ in weights}
    exact = [(ref, Decimal(units) * Decimal(q) / Decimal(denominator)) for ref, q in weights]
    floors = {ref: int(value.to_integral_value(rounding=ROUND_FLOOR)) for ref, value in exact}
    remaining = units - sum(floors.values())
    ordered = sorted(exact, key=lambda pair: (-(pair[1] - floors[pair[0]]), pair[0]))
    for ref, _ in ordered[:remaining]:
        floors[ref] += 1
    sign = Decimal(-1) if amount < 0 else Decimal(1)
    return {ref: sign * Decimal(value) * PRECISION for ref, value in floors.items()}


def _correction_history(layer: dict, blockers: list[str]) -> tuple[dict, list[dict], int]:
    source = dict(layer.get("cout_historique_source") or {})
    source_status = source.get("statut", "INCONNU")
    if source_status not in {"CONNU", "INCONNU"}:
        blockers.append("STATUT_COUT_HISTORIQUE_INVALIDE")
        source_status = "INCONNU"
    source_amount = _decimal(source.get("cout_unitaire_stock"), "Coût historique source", nullable=True)
    source_currency = _currency(source.get("devise"), "Devise historique")
    source_basis = source.get("base_prix")
    if source_status == "CONNU" and (source_amount is None or source_currency is None):
        blockers.append("COUT_HISTORIQUE_CONNU_INCOMPLET")
    if source_status == "INCONNU" and source_amount is not None and source_currency is not None:
        # A value lacking a reliable status must not be promoted to a known cost.
        blockers.append("COUT_HISTORIQUE_STATUT_INCOHERENT")
    effective = {
        "statut": source_status, "cout_unitaire_stock": source_amount,
        "devise": source_currency, "base_prix": source_basis,
        "provenance": source.get("provenance"), "revision": 0,
        "id_correction": None,
    }
    corrections = list(layer.get("corrections_existantes") or [])
    corrections.sort(key=lambda row: row.get("revision", -1))
    seen_revisions = set()
    previous_id = None
    for expected, row in enumerate(corrections, start=1):
        revision = row.get("revision")
        if type(revision) is not int or revision != expected or revision in seen_revisions:
            blockers.append("HISTORIQUE_CORRECTIONS_NON_CONTIGU_OU_DUPLIQUE")
            continue
        seen_revisions.add(revision)
        if row.get("correction_precedente_id") != previous_id:
            blockers.append("CHAINE_CORRECTION_PRECEDENTE_INCOHERENTE")
        status = row.get("statut_cout")
        if status not in {"CONNU", "INCONNU"}:
            blockers.append("STATUT_CORRECTION_HISTORIQUE_INVALIDE")
            continue
        amount = _decimal(row.get("cout_unitaire_stock"), "Correction historique", nullable=True)
        currency = _currency(row.get("devise"), "Devise correction historique")
        if status == "CONNU" and (amount is None or currency is None):
            blockers.append("CORRECTION_HISTORIQUE_CONNUE_INCOMPLETE")
        if status == "INCONNU" and (amount is not None or currency is not None):
            blockers.append("CORRECTION_HISTORIQUE_INCONNUE_INCOHERENTE")
        effective = {
            "statut": status, "cout_unitaire_stock": amount, "devise": currency,
            "base_prix": row.get("base_prix"), "provenance": row.get("provenance"),
            "revision": revision, "id_correction": str(row.get("id_correction") or "") or None,
        }
        previous_id = row.get("id_correction")
    return effective, corrections, len(corrections)


def _history_payload(source: dict, corrections: list[dict]) -> dict:
    """Expose source and append-only correction evidence without flattening it."""
    return {
        "source": {
            "statut": source.get("statut", "INCONNU"),
            "cout_unitaire_stock": _money(_decimal(
                source.get("cout_unitaire_stock"), "Coût source historique", nullable=True)),
            "devise": _currency(source.get("devise"), "Devise source historique"),
            "base_prix": source.get("base_prix"),
            "provenance": source.get("provenance"),
        },
        "corrections": [{
            "id_correction": str(row.get("id_correction") or "") or None,
            "revision": row.get("revision"),
            "correction_precedente_id": str(row.get("correction_precedente_id") or "") or None,
            "statut": row.get("statut_cout"),
            "cout_unitaire_stock": _money(_decimal(
                row.get("cout_unitaire_stock"), "Coût de correction", nullable=True)),
            "devise": _currency(row.get("devise"), "Devise de correction"),
            "base_prix": row.get("base_prix"),
            "provenance": row.get("provenance"),
        } for row in corrections],
    }


def _validate_p1_conversion(proof: dict | None, source: str, target: str) -> bool:
    if not proof:
        return False
    rate = _decimal(proof.get("taux_historique"), "Taux P1", nullable=True)
    return (
        proof.get("fournisseur") == "P1"
        and proof.get("valide") is True
        and proof.get("devise_source") == source
        and proof.get("devise_cible") == target
        and bool(proof.get("reference_snapshot"))
        and rate is not None and rate > 0
    )


def _validate_p8(proposal: dict, blockers: list[str], warnings: list[str]) -> tuple[Decimal | None, str | None, str | None, dict]:
    ref = str(proposal.get("reference_calcul") or "").strip()
    version = str(proposal.get("version_qualification") or "").strip()
    p8_fingerprint = str(proposal.get("empreinte_calcul") or "").strip()
    if not ref or not version:
        blockers.append("REFERENCE_CALCUL_P8_OU_VERSION_QUALIFICATION_ABSENTE")
    if proposal.get("statut_calcul") != "FINALISABLE" or proposal.get("cout_p8_qualifie") is not True:
        blockers.append("CALCUL_P8_NON_FINALISABLE")
    if proposal.get("simulation") is not True or proposal.get("appliquee_au_stock") is not False:
        blockers.append("SOURCE_P8_NON_IDENTIFIEE_COMME_SIMULATION_NON_APPLIQUEE")
    if proposal.get("bloqueurs"):
        blockers.extend(f"P8:{item}" for item in proposal.get("bloqueurs", []))
    if not proposal.get("provenance"):
        blockers.append("PROVENANCE_P8_ABSENTE")
    if not p8_fingerprint:
        p8_fingerprint = _fingerprint(proposal)

    amount = _decimal(proposal.get("cout_unitaire_stock"), "Coût unitaire P8 proposé", nullable=True)
    currency = _currency(proposal.get("devise"), "Devise P8")
    basis = proposal.get("base_prix")
    if amount is None or currency is None:
        blockers.append("COUT_P8_PROPOSE_INCOMPLET")
    if basis not in {"HT", "TTC"}:
        blockers.append("BASE_PRIX_P8_ABSENTE_OU_NON_PRECISEE")
    if proposal.get("fiscalite_documentee") is not True:
        blockers.append("FISCALITE_P8_NON_DOCUMENTEE")
    invoice = proposal.get("facture") or {}
    if invoice.get("exacte") is not True or invoice.get("statut") != "RAPPROCHEE":
        blockers.append("FACTURE_P7_ABSENTE_NON_EXACTE_OU_NON_RAPPROCHEE")
    if invoice.get("conditions_fiscales_documentees") is not True:
        blockers.append("CONDITIONS_FISCALES_FACTURE_NON_DOCUMENTEES")

    for fee in proposal.get("frais_sources", []):
        decision = fee.get("decision_qualification")
        status = fee.get("statut")
        fee_currency = _currency(fee.get("devise"), "Devise frais")
        if decision == "NON_INCORPORABLE":
            continue
        if decision != "INCORPORABLE":
            blockers.append("FRAIS_NON_QUALIFIE_OU_A_DETERMINER")
            continue
        if status != "JUSTIFIE":
            blockers.append("FRAIS_INCORPORABLE_NON_JUSTIFIE")
        if not fee.get("reference") or not fee.get("motif_qualification"):
            blockers.append("PROVENANCE_OU_MOTIF_FRAIS_INCORPORABLE_ABSENT")
        fee_amount = _decimal(fee.get("montant"), "Montant du frais incorporable", nullable=True)
        if fee_amount is None or fee_amount <= 0:
            blockers.append("MONTANT_FRAIS_INCORPORABLE_ABSENT_OU_INVALIDE")
        if fee.get("incorpore_dans_simulation") is not True:
            blockers.append("FRAIS_QUALIFIE_NON_INCLUS_DANS_SIMULATION_P8")
        if fee.get("traitement_fiscal") not in {"NON_APPLICABLE", "NON_RECUPERABLE"}:
            blockers.append("FRAIS_FISCAL_RECUPERABLE_OU_INDETERMINE")
        if fee_currency and currency and fee_currency != currency:
            if not _validate_p1_conversion(fee.get("conversion_historique"), fee_currency, currency):
                blockers.append("CONVERSION_FRAIS_P1_HISTORIQUE_ABSENTE_OU_INVALIDE")
    return amount, currency, basis, {
        "reference_calcul": ref, "version_qualification": version,
        "empreinte_calcul": p8_fingerprint,
    }


def _normalize_buckets(layer_id: str, initial: int, buckets: list[dict], blockers: list[str]) -> list[dict]:
    normalized = []
    refs = set()
    total = 0
    for index, row in enumerate(buckets):
        nature = row.get("nature")
        if nature not in _DISPOSITIONS:
            raise PlanCorrectionInvalide(f"Disposition inconnue : {nature!r}.")
        ref = str(row.get("bucket_ref") or "").strip()
        if not ref or ref in refs:
            raise PlanCorrectionInvalide("Chaque disposition exige une référence unique.")
        refs.add(ref)
        quantity = _integer(row.get("quantite"), f"Quantité {ref}")
        if quantity <= 0:
            raise PlanCorrectionInvalide(f"La disposition {ref} doit avoir une quantité positive.")
        trace = row.get("statut_tracabilite")
        if trace not in {"TRACE", "PARTIEL", "INDETERMINE"}:
            raise PlanCorrectionInvalide(f"Statut de traçabilité invalide pour {ref}.")
        attributable_default = quantity if trace == "TRACE" else 0
        attributable = _integer(row.get("quantite_attribuable", attributable_default),
                                f"Quantité attribuable {ref}")
        if attributable > quantity:
            blockers.append(f"ATTRIBUTION_SUPERIEURE_A_LA_DISPOSITION:{ref}")
            attributable = quantity
        if trace == "TRACE" and attributable != quantity:
            blockers.append(f"TRACE_INCOMPLETE:{ref}")
        if trace == "INDETERMINE" and attributable:
            blockers.append(f"INDETERMINE_AVEC_QUANTITE_ATTRIBUEE:{ref}")
            attributable = 0
        layer_ref = str(row.get("couche_id") or "")
        if attributable and layer_ref != layer_id:
            blockers.append(f"COUCHE_SOURCE_NON_DEMONTREE:{ref}")
            attributable = 0
        movement_id = str(row.get("mouvement_id") or "")
        if not movement_id and nature not in {"NON_ATTRIBUABLE"}:
            blockers.append(f"MOUVEMENT_SOURCE_ABSENT:{ref}")
        if nature in _STOCK_DISPOSITIONS and attributable:
            if not row.get("site_id") or not row.get("stock_id"):
                blockers.append(f"EMPLACEMENT_STOCK_NON_DEMONTRE:{ref}")
            if nature == "TRANSFERT_DESTINATION" and not row.get("mouvement_source_id"):
                blockers.append(f"PROVENANCE_TRANSFERT_SOURCE_ABSENTE:{ref}")
            if nature == "RETOUR_CLIENT_REINTEGRE" and row.get("libere_sanitairement") is not True:
                blockers.append(f"RETOUR_CLIENT_NON_LIBERE_SANITAIREMENT:{ref}")
        if nature == "RETOUR_CLIENT_QUARANTAINE":
            blockers.append(f"RETOUR_CLIENT_EN_QUARANTAINE:{ref}")
        if nature == "TRANSFERT_EN_COURS":
            blockers.append(f"TRANSFERT_NON_RECU_A_DESTINATION:{ref}")
        if nature == "RETOUR_FOURNISSEUR_CONFIRME":
            if row.get("confirmation_physique") is not True:
                blockers.append(f"RETOUR_FOURNISSEUR_NON_CONFIRME:{ref}")
            if row.get("regularisation_documentee") is not True or not row.get("regularisation_references"):
                blockers.append(f"REGULARISATION_RETOUR_FOURNISSEUR_NON_PROUVEE:{ref}")
        if nature == "NON_ATTRIBUABLE" and attributable:
            blockers.append(f"DISPOSITION_NON_ATTRIBUABLE_INCOHERENTE:{ref}")
        total += quantity
        normalized.append({
            **row, "bucket_ref": ref, "nature": nature, "quantite": quantity,
            "quantite_attribuable": attributable, "quantite_non_attribuable": quantity - attributable,
            "statut_tracabilite": trace,
        })
    if total != initial:
        blockers.append(f"SOMME_DISPOSITIONS_DIFFERENTE_QUANTITE_INITIALE:{total}/{initial}")
    return normalized


def planifier_correction_couche(*, couche: dict, proposition_p8: dict,
                                dispositions: list[dict]) -> dict:
    """Build a pure plan for one acquisition layer.

    ``cout_historique_source`` and P8 ``cout_unitaire_stock`` must already be
    normalized to the same real P3 stock unit from persisted conversion
    snapshots. This function never derives a conversion factor or exchange rate.
    ``dispositions`` is an exclusive partition of the layer's original physical
    quantity at its current disposition; a transfer is represented at its
    current destination, not once at source and again at destination.
    """
    blockers: list[str] = []
    warnings: list[str] = []
    layer_id = str(couche.get("id_couche") or "").strip()
    organisation_id = str(couche.get("organisation_id") or "").strip()
    if not layer_id or not organisation_id:
        raise PlanCorrectionInvalide("La couche et son organisation sont obligatoires.")
    initial = _integer(couche.get("quantite_initiale_stock"), "Quantité initiale de couche")
    if initial is None or initial <= 0:
        raise PlanCorrectionInvalide("La quantité physique initiale doit être positive.")

    effective, corrections, latest_revision = _correction_history(couche, blockers)
    source_history = dict(couche.get("cout_historique_source") or {})
    p8_amount, p8_currency, p8_basis, p8_source = _validate_p8(proposition_p8, blockers, warnings)
    comparison_amount = p8_amount
    comparison_currency = p8_currency
    conversion = proposition_p8.get("conversion_comparable")
    historical_currency = effective.get("devise")
    historical_basis = effective.get("base_prix")
    if effective.get("statut") == "CONNU":
        if not historical_currency or effective.get("cout_unitaire_stock") is None:
            blockers.append("COUT_HISTORIQUE_NON_COMPARABLE")
        if not historical_basis or historical_basis == "NON_PRECISEE":
            blockers.append("BASE_HISTORIQUE_NON_PRECISEE")
        if p8_basis != historical_basis:
            blockers.append("BASE_HT_TTC_DIFFERENTE_OU_NON_COMPARABLE")
        if historical_currency != p8_currency:
            proof = conversion or {}
            comparison_currency = proof.get("devise_comparaison")
            rate = _decimal(proof.get("taux_historique"), "Taux P1 comparaison", nullable=True)
            if (proof.get("fournisseur") != "P1" or proof.get("valide") is not True
                    or not proof.get("reference_snapshot")
                    or proof.get("devise_historique") != historical_currency
                    or proof.get("devise_p8_source") != p8_currency
                    or comparison_currency != historical_currency or rate is None or rate <= 0):
                blockers.append("CONVERSION_P1_NON_DEMONTREE_POUR_COMPARAISON_HISTORIQUE")
            else:
                comparison_amount = _decimal(proof.get("cout_p8_unitaire_converti"),
                                             "Coût P8 converti P1", nullable=True)
                if comparison_amount is None:
                    blockers.append("MONTANT_CONVERTI_P1_ABSENT")
        else:
            comparison_currency = historical_currency
    else:
        if effective.get("statut") != "INCONNU":
            blockers.append("COUT_HISTORIQUE_INDETERMINE")
        # A first documented cost has no mathematical delta against an unknown baseline.
        comparison_currency = p8_currency
        warnings.append("La valeur proposée documente un coût jusque-là inconnu ; aucun écart historique n'est calculé.")

    p8_ref = p8_source["reference_calcul"]
    qualification_version = p8_source["version_qualification"]
    p8_fingerprint = p8_source["empreinte_calcul"]
    proposition_id = str(uuid5(_PLAN_NAMESPACE,
        "|".join((organisation_id, layer_id, p8_ref, qualification_version, p8_fingerprint))))

    prior_same_source = []
    for row in corrections:
        provenance = row.get("provenance") or {}
        if (provenance.get("reference_calcul_source") == p8_ref
                and provenance.get("version_qualification") == qualification_version):
            prior_same_source.append(row)
    already_applied = [row for row in corrections
                       if (row.get("provenance") or {}).get("proposition_id") == proposition_id]
    if prior_same_source or already_applied:
        if (effective.get("statut") == "CONNU" and p8_amount is not None
                and historical_currency == p8_currency
                and effective.get("cout_unitaire_stock") == p8_amount
                and historical_basis == p8_basis):
            plan_state = "DEJA_APPLIQUEE"
            blockers.append("SOURCE_P8_DEJA_PRISE_EN_COMPTE_DANS_L_HISTORIQUE_P3")
        else:
            plan_state = "SOURCE_DEJA_APPLIQUEE_ETAT_DIFFERENT"
            blockers.append("REFERENCE_SOURCE_P8_DEJA_UTILISEE_AVEC_COUT_EFFECTIF_DIFFERENT")
    else:
        plan_state = "A_PREPARER"

    buckets = _normalize_buckets(layer_id, initial, dispositions, blockers)
    attributable_total = sum(row["quantite_attribuable"] for row in buckets)
    unattributable_total = max(initial - attributable_total, 0)
    if unattributable_total:
        blockers.append("QUANTITE_OU_PROVENANCE_NON_ATTRIBUABLE")

    current_amount = effective.get("cout_unitaire_stock") if effective.get("statut") == "CONNU" else None
    delta_unit = (comparison_amount - current_amount
                  if comparison_amount is not None and current_amount is not None else None)
    total_delta = ((delta_unit * attributable_total).quantize(PRECISION, rounding=ROUND_HALF_UP)
                   if delta_unit is not None else None)
    if delta_unit is None and effective.get("statut") == "CONNU":
        blockers.append("ECART_UNITAIRE_NON_CALCULABLE")

    alloc_rows = [row for row in buckets if row["quantite_attribuable"] > 0]
    by_ref = _rounded_split(total_delta, alloc_rows, "quantite_attribuable") if total_delta is not None else {}
    impacts = []
    for row in buckets:
        qty = row["quantite_attribuable"]
        delta = by_ref.get(row["bucket_ref"])
        if row["nature"] in _STOCK_DISPOSITIONS:
            category = "STOCK" if row["nature"] != "TRANSFERT_DESTINATION" else "STOCK_TRANSFERE_DESTINATION"
        elif row["nature"] == "VENTE":
            category = "COGS_DIAGNOSTIC_SANS_ECRITURE"
        elif row["nature"] == "RETOUR_FOURNISSEUR_CONFIRME":
            category = "REGULARISATION_RETOUR_FOURNISSEUR_A_PART"
        else:
            category = "HORS_STOCK_OU_NON_FINALISE"
        impacts.append({
            "bucket_ref": row["bucket_ref"], "nature": row["nature"], "categorie_impact": category,
            "quantite_tracee": qty, "quantite_non_attribuable": row["quantite_non_attribuable"],
            "site_id": row.get("site_id"), "stock_id": row.get("stock_id"),
            "mouvement_id": row.get("mouvement_id"), "mouvement_source_id": row.get("mouvement_source_id"),
            "preuves_transferts": row.get("preuves_transferts") or [],
            "preuves_retours_clients_liberes": row.get("preuves_retours_clients_liberes") or [],
            "preuves_retours_clients_lies": row.get("preuves_retours_clients_lies") or [],
            "regularisation_references": row.get("regularisation_references") or [],
            "retour_id": row.get("retour_id"), "ligne_retour_id": row.get("ligne_retour_id"),
            "ecart_indicatif": _money(delta), "devise": comparison_currency if delta is not None else None,
            "justificatifs": row.get("references_justificatives") or [],
        })

    # The existing P3 correction record is layer/unit-price scoped. Splitting a
    # layer impact between inventory and realized COGS needs a separately approved
    # accounting contract; retain calculations but prevent a false readiness claim.
    represented_natures = {row["nature"] for row in buckets if row["quantite_attribuable"]}
    if {"VENTE"} & represented_natures and represented_natures & _STOCK_DISPOSITIONS:
        blockers.append("CORRECTION_P3_COUCHE_UNIQUE_NE_SEGMENTE_PAS_STOCK_ET_COGS")
    if any(row["nature"] in {"RETOUR_CLIENT_QUARANTAINE", "TRANSFERT_EN_COURS"} for row in buckets):
        blockers.append("DISPOSITION_PHYSIQUE_NON_DISPONIBLE_A_FINALISER")

    quantity_snapshot = {
        "quantite_initiale": initial,
        "dispositions": [{"bucket_ref": row["bucket_ref"], "nature": row["nature"],
                          "quantite": row["quantite"], "quantite_attribuable": row["quantite_attribuable"],
                          "statut_tracabilite": row["statut_tracabilite"], "site_id": row.get("site_id"),
                          "stock_id": row.get("stock_id"), "mouvement_id": row.get("mouvement_id"),
                          "mouvement_source_id": row.get("mouvement_source_id"),
                          "preuves_transferts": row.get("preuves_transferts") or [],
                          "preuves_retours_clients_liberes": row.get("preuves_retours_clients_liberes") or [],
                          "regularisation_references": row.get("regularisation_references") or []}
                         for row in buckets],
    }
    quantity_fingerprint = _fingerprint(quantity_snapshot)
    data_fingerprint = _fingerprint({
        "couche": couche, "proposition_p8": proposition_p8, "dispositions": dispositions,
        "effectif": effective,
    })
    if plan_state == "DEJA_APPLIQUEE":
        # A replay of a completed proposal returns the same identity and no new delta.
        status = "DEJA_APPLIQUEE"
    elif blockers:
        status = "BLOQUEE"
    elif delta_unit is not None and delta_unit == 0:
        status = "SANS_ECART"
    elif effective.get("statut") == "INCONNU":
        status = "COUT_DOCUMENTE_A_ARBITRER"
    else:
        status = "PLAN_PREPARE_NON_APPLIQUE"

    return {
        "plan_version": "P3-COUT-07A-1",
        "plan_statut": status,
        "application_effectuee": False,
        "id_proposition_correction": proposition_id,
        "reference_calcul_source": p8_ref,
        "version_qualification_p8": qualification_version,
        "empreinte_calcul_p8": p8_fingerprint,
        "empreinte_donnees_utilisees": data_fingerprint,
        "empreinte_instantane_quantites": quantity_fingerprint,
        "revision_cout_p3_attendue": latest_revision + 1,
        "couche_id": layer_id, "organisation_id": organisation_id,
        "cout_historique_effectif": {
            "statut": effective.get("statut"),
            "cout_unitaire_stock": _money(effective.get("cout_unitaire_stock")),
            "devise": effective.get("devise"), "base_prix": effective.get("base_prix"),
            "revision_correction": effective.get("revision"), "correction_id": effective.get("id_correction"),
            "provenance": effective.get("provenance"),
        },
        "historique_cout": _history_payload(source_history, corrections),
        "correction_p8_proposee": {
            "cout_unitaire_source": _money(p8_amount), "devise_source": p8_currency,
            "cout_unitaire_compare": _money(comparison_amount), "devise_comparaison": comparison_currency,
            "base_prix": p8_basis, "provenance": proposition_p8.get("provenance"),
            "ecart_unitaire": _money(delta_unit), "ecart_total_trace": _money(total_delta),
        },
        "quantites": {
            "initiale": initial, "attribuable": attributable_total,
            "non_attribuable": unattributable_total,
            "par_disposition": quantity_snapshot["dispositions"],
        },
        "impacts_indicatifs": impacts,
        "motifs_blocage": sorted(set(blockers)),
        "avertissements": sorted(set(warnings)),
        "note": "PLAN DE SIMULATION — aucune correction P3, aucun mouvement de stock, aucune écriture P8.",
    }


def planifier_corrections_couches(items: list[dict]) -> dict:
    """Plan multiple layers independently; never aggregate across currencies."""
    plans = []
    for item in items:
        plans.append(planifier_correction_couche(
            couche=item["couche"], proposition_p8=item["proposition_p8"],
            dispositions=item["dispositions"],
        ))
    plans.sort(key=lambda row: (row["organisation_id"], row["couche_id"]))
    by_currency: dict[str, Decimal] = {}
    for plan in plans:
        currency = plan["correction_p8_proposee"].get("devise_comparaison")
        amount = _decimal(plan["correction_p8_proposee"].get("ecart_total_trace"),
                          "Écart de couche", nullable=True)
        if currency and amount is not None:
            by_currency[currency] = by_currency.get(currency, Decimal(0)) + amount
    return {
        "items": plans,
        "ecarts_traces_par_devise": {currency: _money(amount) for currency, amount in sorted(by_currency.items())},
        "simulation": True, "application_effectuee": False,
        "note": "Les devises restent séparées. Aucun changement de valeur ou de stock n'a été écrit.",
    }
