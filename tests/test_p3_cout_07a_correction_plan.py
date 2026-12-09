"""Tests purs du plan de correction P8 vers P3 (aucune base requise)."""
import unittest
from copy import deepcopy
from decimal import Decimal

from neosys_pharma.domain.acquisition_cost_correction_plan import (
    PlanCorrectionInvalide,
    planifier_correction_couche,
    planifier_corrections_couches,
)


class CorrectionPlanTests(unittest.TestCase):
    def setUp(self):
        self.layer = {
            "id_couche": "layer-1", "organisation_id": "org-1",
            "quantite_initiale_stock": 100,
            "cout_historique_source": {
                "statut": "CONNU", "cout_unitaire_stock": "10.0000",
                "devise": "EUR", "base_prix": "HT", "provenance": {"doc": "invoice-old"},
            },
            "corrections_existantes": [],
        }
        self.proposal = {
            "reference_calcul": "P8-CALC-001", "version_qualification": "Q2",
            "empreinte_calcul": "sha256:p8-calc-001", "statut_calcul": "FINALISABLE",
            "cout_p8_qualifie": True, "simulation": True, "appliquee_au_stock": False,
            "cout_unitaire_stock": "12.0000", "devise": "EUR", "base_prix": "HT",
            "fiscalite_documentee": True,
            "facture": {"exacte": True, "statut": "RAPPROCHEE",
                        "conditions_fiscales_documentees": True},
            "provenance": [{"source": "P7 invoice"}], "frais_sources": [],
        }

    def bucket(self, ref, nature, qty, **kw):
        defaults = {"bucket_ref": ref, "nature": nature, "quantite": qty,
                    "statut_tracabilite": "TRACE", "quantite_attribuable": qty,
                    "couche_id": "layer-1", "mouvement_id": f"move-{ref}",
                    "site_id": "site-1", "stock_id": f"stock-{ref}",
                    "references_justificatives": [f"evidence-{ref}"]}
        defaults.update(kw)
        return defaults

    def plan(self, layer=None, proposal=None, buckets=None):
        return planifier_correction_couche(
            couche=layer or self.layer,
            proposition_p8=proposal or self.proposal,
            dispositions=buckets if buckets is not None else [
                self.bucket("available", "STOCK_DISPONIBLE", 100)],
        )

    def test_all_available_stock_builds_non_applied_plan(self):
        result = self.plan()
        self.assertEqual(result["plan_statut"], "PLAN_PREPARE_NON_APPLIQUE")
        self.assertEqual(result["correction_p8_proposee"]["ecart_unitaire"], "2.0000")
        self.assertEqual(result["correction_p8_proposee"]["ecart_total_trace"], "200.0000")
        self.assertEqual(result["impacts_indicatifs"][0]["ecart_indicatif"], "200.0000")
        self.assertFalse(result["application_effectuee"])

    def test_history_is_preserved_and_inputs_are_not_mutated(self):
        layer, proposal = deepcopy(self.layer), deepcopy(self.proposal)
        buckets = [self.bucket("available", "STOCK_DISPONIBLE", 100)]
        before = deepcopy((layer, proposal, buckets))
        result = self.plan(layer=layer, proposal=proposal, buckets=buckets)
        self.assertEqual((layer, proposal, buckets), before)
        self.assertEqual(result["historique_cout"]["source"]["cout_unitaire_stock"], "10.0000")
        self.assertEqual(result["historique_cout"]["corrections"], [])

    def test_sold_and_available_impacts_are_separate_and_blocked_for_layer_level_write(self):
        buckets = [self.bucket("on-hand", "STOCK_DISPONIBLE", 60),
                   self.bucket("sold", "VENTE", 40)]
        result = self.plan(buckets=buckets)
        self.assertEqual(result["plan_statut"], "BLOQUEE")
        amounts = {x["bucket_ref"]: x["ecart_indicatif"] for x in result["impacts_indicatifs"]}
        self.assertEqual(amounts, {"on-hand": "120.0000", "sold": "80.0000"})
        self.assertIn("CORRECTION_P3_COUCHE_UNIQUE_NE_SEGMENTE_PAS_STOCK_ET_COGS",
                      result["motifs_blocage"])

    def test_transfer_destination_is_counted_once_and_dispositions_partition_layer(self):
        buckets = [self.bucket("destination", "TRANSFERT_DESTINATION", 30,
                               mouvement_source_id="source-movement", site_id="site-2",
                               stock_id="stock-site-2"),
                   self.bucket("available", "STOCK_DISPONIBLE", 20),
                   self.bucket("sold", "VENTE", 50)]
        result = self.plan(buckets=buckets)
        self.assertEqual(result["quantites"]["initiale"], 100)
        self.assertEqual(result["quantites"]["attribuable"], 100)
        self.assertEqual(result["correction_p8_proposee"]["ecart_total_trace"], "200.0000")
        amounts = {x["bucket_ref"]: x["ecart_indicatif"] for x in result["impacts_indicatifs"]}
        self.assertEqual(amounts["destination"], "60.0000")
        self.assertEqual(amounts["available"], "40.0000")
        self.assertEqual(amounts["sold"], "100.0000")

    def test_reintegrated_customer_return_is_stock_but_quarantine_blocks(self):
        released = self.bucket("return", "RETOUR_CLIENT_REINTEGRE", 10,
                               libere_sanitairement=True)
        result = self.plan(buckets=[self.bucket("available", "STOCK_DISPONIBLE", 90), released])
        self.assertEqual(result["plan_statut"], "PLAN_PREPARE_NON_APPLIQUE")
        quarantine = self.bucket("quarantine", "RETOUR_CLIENT_QUARANTAINE", 10,
                                 statut_tracabilite="INDETERMINE", quantite_attribuable=0)
        result = self.plan(buckets=[self.bucket("available", "STOCK_DISPONIBLE", 90), quarantine])
        self.assertEqual(result["plan_statut"], "BLOQUEE")
        self.assertIn("RETOUR_CLIENT_EN_QUARANTAINE:quarantine", result["motifs_blocage"])

    def test_confirmed_supplier_return_needs_documented_regularization(self):
        returned = self.bucket("supplier-return", "RETOUR_FOURNISSEUR_CONFIRME", 10,
                               confirmation_physique=True, regularisation_documentee=False)
        result = self.plan(buckets=[self.bucket("available", "STOCK_DISPONIBLE", 90), returned])
        self.assertIn("REGULARISATION_RETOUR_FOURNISSEUR_NON_PROUVEE:supplier-return",
                      result["motifs_blocage"])

    def test_unknown_disposition_is_not_monetarily_attributed(self):
        unknown = self.bucket("unknown", "NON_ATTRIBUABLE", 25,
                              statut_tracabilite="INDETERMINE", quantite_attribuable=0,
                              couche_id=None, mouvement_id=None)
        result = self.plan(buckets=[self.bucket("available", "STOCK_DISPONIBLE", 75), unknown])
        unknown_impact = next(x for x in result["impacts_indicatifs"] if x["bucket_ref"] == "unknown")
        self.assertEqual(unknown_impact["ecart_indicatif"], None)
        self.assertEqual(unknown_impact["quantite_non_attribuable"], 25)
        self.assertEqual(result["plan_statut"], "BLOQUEE")

    def test_unresolved_or_recoverable_incorporable_fee_blocks(self):
        for fee in (
            {"decision_qualification": "A_DETERMINER", "statut": "JUSTIFIE", "devise": "EUR"},
            {"decision_qualification": "INCORPORABLE", "statut": "JUSTIFIE",
             "devise": "EUR", "traitement_fiscal": "INDETERMINEE"},
        ):
            proposal = deepcopy(self.proposal)
            proposal["frais_sources"] = [fee]
            self.assertEqual(self.plan(proposal=proposal)["plan_statut"], "BLOQUEE")

    def test_non_incorporable_fee_is_preserved_but_does_not_block_or_add_cost(self):
        proposal = deepcopy(self.proposal)
        proposal["frais_sources"] = [{"decision_qualification": "NON_INCORPORABLE",
                                      "statut": "JUSTIFIE", "montant": "900",
                                      "devise": "USD", "traitement_fiscal": "RECUPERABLE"}]
        result = self.plan(proposal=proposal)
        self.assertEqual(result["plan_statut"], "PLAN_PREPARE_NON_APPLIQUE")
        self.assertEqual(result["correction_p8_proposee"]["cout_unitaire_source"], "12.0000")
        self.assertFalse(result["application_effectuee"])

    def test_cross_currency_comparison_requires_explicit_historical_p1_proof(self):
        proposal = deepcopy(self.proposal)
        proposal["devise"] = "USD"
        result = self.plan(proposal=proposal)
        self.assertIn("CONVERSION_P1_NON_DEMONTREE_POUR_COMPARAISON_HISTORIQUE",
                      result["motifs_blocage"])
        proposal["conversion_comparable"] = {
            "fournisseur": "P1", "valide": True, "reference_snapshot": "fx-snapshot-7",
            "devise_historique": "EUR", "devise_p8_source": "USD",
            "devise_comparaison": "EUR", "cout_p8_unitaire_converti": "11.2500",
            "taux_historique": "0.92",
        }
        result = self.plan(proposal=proposal)
        self.assertEqual(result["correction_p8_proposee"]["ecart_unitaire"], "1.2500")
        self.assertEqual(result["correction_p8_proposee"]["devise_comparaison"], "EUR")

    def test_incorporable_foreign_currency_fee_requires_historical_p1_conversion(self):
        proposal = deepcopy(self.proposal)
        proposal["frais_sources"] = [{"decision_qualification": "INCORPORABLE",
                                      "statut": "JUSTIFIE", "devise": "USD", "reference": "FEE-1",
                                      "montant": "100", "motif_qualification": "Facture transport",
                                      "incorpore_dans_simulation": True,
                                      "traitement_fiscal": "NON_RECUPERABLE"}]
        result = self.plan(proposal=proposal)
        self.assertIn("CONVERSION_FRAIS_P1_HISTORIQUE_ABSENTE_OU_INVALIDE",
                      result["motifs_blocage"])
        proposal["frais_sources"][0]["conversion_historique"] = {
            "fournisseur": "P1", "valide": True, "devise_source": "USD",
            "devise_cible": "EUR", "reference_snapshot": "fee-fx-snapshot",
            "taux_historique": "0.92",
        }
        result = self.plan(proposal=proposal)
        self.assertNotIn("CONVERSION_FRAIS_P1_HISTORIQUE_ABSENTE_OU_INVALIDE",
                         result["motifs_blocage"])
        self.assertEqual(result["plan_statut"], "PLAN_PREPARE_NON_APPLIQUE")

    def test_rounding_is_deterministic_and_preserves_total(self):
        proposal = deepcopy(self.proposal)
        proposal["cout_unitaire_stock"] = "10.0001"
        buckets = [self.bucket("a", "STOCK_DISPONIBLE", 1),
                   self.bucket("b", "STOCK_DISPONIBLE", 1),
                   self.bucket("c", "STOCK_DISPONIBLE", 1)]
        result = self.plan(layer={**self.layer, "quantite_initiale_stock": 3},
                           proposal=proposal, buckets=buckets)
        values = [Decimal(x["ecart_indicatif"]) for x in result["impacts_indicatifs"]]
        self.assertEqual(sum(values), Decimal("0.0003"))
        self.assertEqual(values, [Decimal("0.0001")] * 3)
        self.assertEqual(result["impacts_indicatifs"],
                         self.plan(layer={**self.layer, "quantite_initiale_stock": 3},
                                    proposal=proposal, buckets=buckets)["impacts_indicatifs"])

    def test_correction_history_deduplicates_replay_and_rejects_conflicting_reuse(self):
        first = self.plan()
        layer = deepcopy(self.layer)
        layer["corrections_existantes"] = [{
            "revision": 1, "id_correction": "correction-1", "correction_precedente_id": None,
            "statut_cout": "CONNU", "cout_unitaire_stock": "12.0000",
            "devise": "EUR", "base_prix": "HT",
            "provenance": {"reference_calcul_source": "P8-CALC-001",
                           "version_qualification": "Q2",
                           "proposition_id": first["id_proposition_correction"]},
        }]
        replay = self.plan(layer=layer)
        self.assertEqual(replay["plan_statut"], "DEJA_APPLIQUEE")
        self.assertEqual(first["id_proposition_correction"], replay["id_proposition_correction"])
        proposal = deepcopy(self.proposal)
        proposal["cout_unitaire_stock"] = "13.0000"
        conflict = self.plan(layer=layer, proposal=proposal)
        self.assertEqual(conflict["plan_statut"], "BLOQUEE")
        self.assertIn("REFERENCE_SOURCE_P8_DEJA_UTILISEE_AVEC_COUT_EFFECTIF_DIFFERENT",
                      conflict["motifs_blocage"])

    def test_new_calculation_compares_with_latest_append_only_correction(self):
        layer = deepcopy(self.layer)
        layer["corrections_existantes"] = [
            {"revision": 1, "id_correction": "corr-1", "correction_precedente_id": None,
             "statut_cout": "CONNU", "cout_unitaire_stock": "11.0000", "devise": "EUR",
             "base_prix": "HT", "provenance": {"reference_calcul_source": "older-1"}},
            {"revision": 2, "id_correction": "corr-2", "correction_precedente_id": "corr-1",
             "statut_cout": "CONNU", "cout_unitaire_stock": "12.0000", "devise": "EUR",
             "base_prix": "HT", "provenance": {"reference_calcul_source": "older-2"}},
        ]
        proposal = deepcopy(self.proposal)
        proposal.update(reference_calcul="P8-CALC-003", empreinte_calcul="sha256:p8-calc-003",
                        cout_unitaire_stock="13.0000")
        result = self.plan(layer=layer, proposal=proposal)
        self.assertEqual(result["cout_historique_effectif"]["cout_unitaire_stock"], "12.0000")
        self.assertEqual(result["revision_cout_p3_attendue"], 3)
        self.assertEqual(result["correction_p8_proposee"]["ecart_total_trace"], "100.0000")

    def test_multiple_layers_keep_currency_totals_separate(self):
        second_layer = deepcopy(self.layer)
        second_layer.update(id_couche="layer-2", cout_historique_source={
            "statut": "CONNU", "cout_unitaire_stock": "100.0000", "devise": "USD", "base_prix": "HT"})
        second_proposal = deepcopy(self.proposal)
        second_proposal.update(reference_calcul="P8-CALC-002", empreinte_calcul="sha256:p8-calc-002",
                               cout_unitaire_stock="101.0000", devise="USD")
        second_bucket = self.bucket("available-2", "STOCK_DISPONIBLE", 100, couche_id="layer-2")
        result = planifier_corrections_couches([
            {"couche": self.layer, "proposition_p8": self.proposal,
             "dispositions": [self.bucket("available-1", "STOCK_DISPONIBLE", 100)]},
            {"couche": second_layer, "proposition_p8": second_proposal, "dispositions": [second_bucket]},
        ])
        self.assertEqual(result["ecarts_traces_par_devise"], {"EUR": "200.0000", "USD": "100.0000"})
        self.assertFalse(result["application_effectuee"])

    def test_reused_source_without_proposal_id_is_still_detected_as_applied(self):
        layer = deepcopy(self.layer)
        layer["corrections_existantes"] = [{
            "revision": 1, "id_correction": "correction-legacy", "correction_precedente_id": None,
            "statut_cout": "CONNU", "cout_unitaire_stock": "12.0000",
            "devise": "EUR", "base_prix": "HT",
            "provenance": {"reference_calcul_source": "P8-CALC-001",
                           "version_qualification": "Q2"},
        }]
        replay = self.plan(layer=layer)
        self.assertEqual(replay["plan_statut"], "DEJA_APPLIQUEE")
        self.assertIn("SOURCE_P8_DEJA_PRISE_EN_COMPTE_DANS_L_HISTORIQUE_P3",
                      replay["motifs_blocage"])

    def test_incomplete_partition_and_invalid_values_are_not_accepted_as_ready(self):
        result = self.plan(buckets=[self.bucket("available", "STOCK_DISPONIBLE", 99)])
        self.assertEqual(result["plan_statut"], "BLOQUEE")
        with self.assertRaises(PlanCorrectionInvalide):
            self.plan(buckets=[self.bucket("negative", "STOCK_DISPONIBLE", -1)])
        with self.assertRaises(PlanCorrectionInvalide):
            self.plan(buckets=[self.bucket("dup", "STOCK_DISPONIBLE", 50),
                                self.bucket("dup", "VENTE", 50)])


if __name__ == "__main__":
    unittest.main()
