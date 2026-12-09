import unittest
from copy import deepcopy

from neosys_pharma.domain.supplier_return_cost_simulation import (
    derniere_version_facture, diagnostic_cloture_retour,
    simuler_ligne_retour, simuler_regularisations,
)


class SupplierReturnCostSimulationTests(unittest.TestCase):
    def setUp(self):
        self.line = {
            "id": "return-line-1", "detail_reception_id": "receipt-detail-1",
            "bon_reception_id": "receipt-1", "ligne_commande_id": "order-line-1",
            "lot_id": "lot-1", "quantite_payante": 2,
            "quantite_gratuite": 1, "quantite_stock": 3,
        }
        self.layer = {
            "id": "layer-1", "quantite_payante": 10,
            "quantite_gratuite": 2, "quantite_stock": 12,
        }
        self.cost = {
            "statut": "CONNU", "montant": "12.0000", "devise": "USD",
            "base_prix": "HT", "revision_correction": 0,
        }
        self.movement = {"type": "RETOUR_FOURNISSEUR", "delta_physique": -3}
        self.invoice = [{
            "facture_id": "invoice-1", "reference": "INV-1", "revision": 1,
            "statut": "RAPPROCHEE", "devise": "USD", "montant_ligne": "9.0000",
            "exact_receipt_match": True,
        }]

    def simulate(self, **updates):
        values = dict(line=self.line, movement=self.movement, layer=self.layer,
                      effective_cost=self.cost, invoices=self.invoice)
        values.update(updates)
        return simuler_ligne_retour(**values)

    def test_partial_return_with_free_units_uses_diluted_layer_value(self):
        result = self.simulate()
        self.assertEqual(result["simulation_valeur_acquisition_retour"]["montant"], "30.0000")
        self.assertEqual(result["simulation_valeur_acquisition_retour"]["devise"], "USD")
        self.assertEqual(result["quantites_retournees"]["stock_physiquement_sorti"], 3)
        self.assertFalse(result["finalisable"])
        self.assertEqual(result["mention"], "SIMULATION — AUCUNE CORRECTION P3 APPLIQUÉE")

    def test_multilot_lines_remain_independent_and_currency_is_not_converted(self):
        first = self.simulate()
        second_line = dict(self.line, id="return-line-2", lot_id="lot-2")
        second = self.simulate(line=second_line, effective_cost=dict(self.cost, devise="EUR"))
        self.assertEqual(first["simulation_valeur_acquisition_retour"]["devise"], "USD")
        self.assertEqual(second["simulation_valeur_acquisition_retour"]["devise"], "EUR")

    def test_no_physical_movement_does_not_simulate_returned_value(self):
        result = self.simulate(movement=None)
        self.assertIsNone(result["simulation_valeur_acquisition_retour"]["montant"])
        self.assertIn("SORTIE_PHYSIQUE_P3_NON_DEMONTREE", result["bloqueurs"])

    def test_mismatched_movement_is_rejected(self):
        result = self.simulate(movement={"type": "RETOUR_FOURNISSEUR", "delta_physique": -2})
        self.assertEqual(result["mouvement_physique"], "MOUVEMENT_P3_INCOHERENT")
        self.assertIn("SORTIE_PHYSIQUE_P3_NON_DEMONTREE", result["bloqueurs"])

    def test_unknown_or_tax_unspecified_cost_is_not_finalizable(self):
        result = self.simulate(effective_cost=dict(self.cost, base_prix="NON_PRECISEE"))
        self.assertIn("BASE_DE_PRIX_NON_PRECISEE", result["bloqueurs"])
        self.assertFalse(result["finalisable"])
        unknown = self.simulate(effective_cost=dict(self.cost, statut="INCONNU", montant=None))
        self.assertIsNone(unknown["simulation_valeur_acquisition_retour"]["montant"])

    def test_corrected_layer_price_is_used_without_rewriting_original(self):
        result = self.simulate(effective_cost=dict(self.cost, montant="15.0000", revision_correction=2))
        self.assertEqual(result["simulation_valeur_acquisition_retour"]["montant"], "37.5000")
        self.assertIn("COUT_EFFECTIF_ISSU_D_UNE_CORRECTION_HISTORISEE", result["avertissements"])

    def test_invoice_requires_exact_receipt_match(self):
        result = self.simulate(invoices=[dict(self.invoice[0], exact_receipt_match=False)])
        self.assertIn("FACTURE_NON_RAPPROCHEE_A_LA_RECEPTION_OU_CONTESTEE", result["bloqueurs"])

    def test_invoice_correction_uses_latest_revision_only(self):
        rows = [
            {"facture_id": "inv", "revision": 1, "statut": "RAPPROCHEE", "amount": "8"},
            {"facture_id": "inv", "revision": 2, "statut": "CONTESTEE", "amount": "9"},
            {"facture_id": "other", "revision": 1, "statut": "ENREGISTREE", "amount": "5"},
        ]
        result = derniere_version_facture(rows)
        self.assertEqual([(row["facture_id"], row["revision"]) for row in result], [("inv", 2), ("other", 1)])

    def test_traced_consumption_is_reported_but_remaining_is_not_guessed(self):
        result = self.simulate(traced_out_quantity=4)
        self.assertEqual(result["couche"]["quantite_sortie_tracee"], 4)
        self.assertIsNone(result["couche"]["quantite_restante"])
        self.assertIn("COUCHES_PARTIELLEMENT_CONSOMMEES_TRACABLES_PRESENTES", result["avertissements"])

    def test_read_simulation_is_idempotent(self):
        self.assertEqual(self.simulate(), self.simulate())

    def test_simulation_does_not_mutate_evidence_payloads(self):
        inputs = (self.line, self.layer, self.cost, self.movement, self.invoice)
        before = deepcopy(inputs)
        self.simulate()
        self.assertEqual(inputs, before)

    def test_declared_credit_and_refund_are_not_verified_or_added_across_currency(self):
        settlements = simuler_regularisations([
            {"id": "credit", "type": "AVOIR", "montant": "4.0000", "devise": "USD", "reference_document": "CN-1"},
            {"id": "refund", "type": "REMBOURSEMENT_DECLARE", "montant": "2.0000", "devise": "EUR"},
        ])
        self.assertEqual(settlements["montants_declares_par_devise"], {"EUR": "2.0000", "USD": "4.0000"})
        self.assertEqual(settlements["montants_verifies_recus"], {})
        refund = next(x for x in settlements["declarations_actives"] if x["type"] == "REMBOURSEMENT_DECLARE")
        self.assertEqual(refund["preuve_reglement"], "NON_VERIFIEE")

    def test_cancelled_settlement_is_excluded_but_retained_as_history_input(self):
        result = simuler_regularisations([
            {"id": "credit", "type": "AVOIR", "montant": "4", "devise": "USD"},
            {"id": "reverse", "type": "ANNULATION_REGULARISATION", "regularisation_origine_id": "credit"},
        ])
        self.assertEqual(result["montants_declares_par_devise"], {})

    def test_fees_with_unknown_return_allocation_block_final_cost(self):
        fee = {"frais_id": "fee", "montant_source": "6.00", "devise": "USD",
               "qualification": "INCORPORABLE", "traitement_fiscal": "NON_RECUPERABLE",
               "montant_impute_au_retour": None}
        result = self.simulate(fees=[fee])
        self.assertIsNone(result["frais_reaffectes_au_retour"])
        self.assertIn("FRAIS_P8_LIES_A_LA_COUCHE_PRESENTS_PART_NON_ATTRIBUEE_AU_RETOUR", result["avertissements"])

    def test_refused_return_and_declared_refund_do_not_prove_financial_closure(self):
        line_simulation = self.simulate()
        regularizations = simuler_regularisations([
            {"id": "refund", "type": "REMBOURSEMENT_DECLARE", "montant": "5", "devise": "USD"},
        ])
        result = diagnostic_cloture_retour(
            statut_retour="REFUSE", lines=[line_simulation], regularisations=regularizations,
        )
        self.assertEqual(result["decision_fournisseur"], "REFUSE")
        self.assertEqual(result["regularisation_financiere"], "REMBOURSEMENT_DECLARE_NON_VERIFIE")
        self.assertFalse(result["cloture_financiere_demontrable"])

    def test_replacement_or_complementary_delivery_is_commercial_not_a_payment(self):
        regularizations = simuler_regularisations([
            {"id": "replacement", "type": "REMPLACEMENT", "reference_document": "R-1"},
            {"id": "delivery", "type": "LIVRAISON_COMPLEMENTAIRE", "reference_document": "D-1"},
        ])
        self.assertEqual(regularizations["montants_declares_par_devise"], {})
        self.assertEqual(len(regularizations["declarations_actives"]), 2)
        self.assertEqual(regularizations["montants_verifies_recus"], {})


if __name__ == "__main__":
    unittest.main()
