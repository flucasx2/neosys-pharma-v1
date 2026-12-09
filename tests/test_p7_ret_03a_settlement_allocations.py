import unittest
from decimal import Decimal

from neosys_pharma.domain.retour_fournisseur_affectations import (
    AllocationInvalide, enrichir_simulation_ligne, resumer_affectations,
    valider_affectation,
)


class ReturnSettlementAllocationTests(unittest.TestCase):
    def setUp(self):
        self.origin = {"id": "reg-1", "type": "AVOIR", "montant": "100.0000", "devise": "USD"}
        self.line_a = {"id": "line-a", "quantite_payante": 3, "quantite_gratuite": 1}
        self.line_b = {"id": "line-b", "quantite_payante": 2, "quantite_gratuite": 0}

    def validate(self, **updates):
        values = {"origin": self.origin, "line": self.line_a, "amount": "40.0000", "currency": "USD",
                  "proof_available": True, "motive": "Avoir CN-1 affecté au lot."}
        values.update(updates)
        return valider_affectation(**values)

    def test_credit_can_be_split_across_multiple_return_lines(self):
        first = self.validate()
        second = self.validate(line=self.line_b, amount="60", active_origin_allocations=[{"montant": "40"}])
        self.assertEqual(first["montant"], Decimal("40.0000"))
        self.assertEqual(second["montant"], Decimal("60"))

    def test_example_balances_100_usd_credit_as_40_and_60(self):
        summary = resumer_affectations(events=[
            {"id_affectation": "a", "type_evenement": "AFFECTATION", "regularisation_id": "reg-1",
             "ligne_retour_id": "line-a", "nature_snapshot": "AVOIR", "montant": "40", "devise": "USD",
             "facture_id": "invoice-a", "facture_exacte": True},
            {"id_affectation": "b", "type_evenement": "AFFECTATION", "regularisation_id": "reg-1",
             "ligne_retour_id": "line-b", "nature_snapshot": "AVOIR", "montant": "60", "devise": "USD",
             "facture_id": "invoice-b", "facture_exacte": True},
        ], regularisations=[self.origin], lines=[self.line_a, self.line_b])
        self.assertEqual(summary["lignes"]["line-a"]["montants_par_devise"]["USD"]["avoir"], "40")
        self.assertEqual(summary["lignes"]["line-b"]["montants_par_devise"]["USD"]["avoir"], "60")
        self.assertEqual(summary["soldes_non_affectes"][0]["montant_non_affecte"], "0")

    def test_origin_credit_overallocation_is_refused(self):
        with self.assertRaises(AllocationInvalide):
            self.validate(amount="60", active_origin_allocations=[{"montant": "50"}])

    def test_currency_must_match_origin_currency(self):
        with self.assertRaises(AllocationInvalide):
            self.validate(currency="EUR")

    def test_replacement_records_paid_and_free_quantities_separately(self):
        allocation = valider_affectation(
            origin={"type": "REMPLACEMENT", "montant": None, "devise": None},
            line=self.line_a, paid_qty=1, free_qty=1, proof_available=True,
            motive="Bon de remplacement documenté.",
        )
        self.assertEqual(allocation["quantite_payante"], 1)
        self.assertEqual(allocation["quantite_gratuite"], 1)
        self.assertIsNone(allocation["montant"])

    def test_physical_overlap_requires_explicit_justification(self):
        prior = [{"quantite_payante": 3, "quantite_gratuite": 1}]
        with self.assertRaises(AllocationInvalide):
            valider_affectation(
                origin={"type": "LIVRAISON_COMPLEMENTAIRE"}, line=self.line_a,
                paid_qty=1, free_qty=0, proof_available=True, motive="Complément.",
                active_line_allocations=prior,
            )
        justified = valider_affectation(
            origin={"type": "LIVRAISON_COMPLEMENTAIRE"}, line=self.line_a,
            paid_qty=1, free_qty=0, proof_available=True, motive="Doublon accepté par accord écrit.",
            overlap_justified=True, active_line_allocations=prior,
        )
        self.assertTrue(justified["chevauchement_justifie"])

    def test_commercial_credit_and_physical_replacement_can_coexist(self):
        credit = self.validate()
        replacement = valider_affectation(
            origin={"type": "REMPLACEMENT"}, line=self.line_a,
            paid_qty=1, free_qty=0, proof_available=True,
            motive="Remplacement différent confirmé.",
        )
        self.assertEqual(credit["montant"], Decimal("40.0000"))
        self.assertEqual(replacement["quantite_payante"], 1)

    def test_missing_documentary_proof_is_refused(self):
        with self.assertRaises(AllocationInvalide):
            self.validate(proof_available=False)

    def test_remittance_declaration_does_not_become_bank_confirmation(self):
        result = valider_affectation(
            origin={"type": "REMBOURSEMENT_DECLARE", "montant": "20", "devise": "USD"},
            line=self.line_a, amount="10", currency="USD", proof_available=True,
            motive="Déclaration avec référence document.",
        )
        self.assertEqual(result["montant"], Decimal("10"))

    def test_annulled_allocations_restore_unallocated_balance(self):
        origin = {"id": "reg-1", "type": "AVOIR", "montant": "100", "devise": "USD"}
        events = [
            {"id_affectation": "a1", "type_evenement": "AFFECTATION", "regularisation_id": "reg-1",
             "ligne_retour_id": "line-a", "nature_snapshot": "AVOIR", "montant": "40", "devise": "USD"},
            {"id_affectation": "r1", "type_evenement": "ANNULATION", "affectation_origine_id": "a1",
             "regularisation_id": "reg-1", "ligne_retour_id": "line-a", "nature_snapshot": "AVOIR"},
        ]
        result = resumer_affectations(events=events, regularisations=[origin], lines=[self.line_a])
        self.assertEqual(result["affectations_actives"], [])
        self.assertEqual(result["soldes_non_affectes"][0]["montant_non_affecte"], "100")

    def test_cancelled_source_regularization_is_not_counted_as_open_balance(self):
        result = resumer_affectations(events=[], regularisations=[
            {"id": "reg-1", "type": "AVOIR", "montant": "50", "devise": "USD"},
            {"id": "rev", "type": "ANNULATION_REGULARISATION", "regularisation_origine_id": "reg-1"},
        ], lines=[self.line_a])
        self.assertEqual(result["soldes_non_affectes"], [])

    def test_indicative_gap_only_when_invoice_and_currency_are_exact(self):
        allocation = {"type_evenement": "AFFECTATION", "id_affectation": "a", "regularisation_id": "r",
                      "ligne_retour_id": "line-a", "nature_snapshot": "AVOIR", "montant": "24",
                      "devise": "USD", "facture_exacte": True}
        summary = resumer_affectations(events=[allocation], regularisations=[], lines=[self.line_a])["lignes"]["line-a"]
        simulation = {"simulation_valeur_acquisition_retour": {"montant": "30", "devise": "USD"}}
        enriched = enrichir_simulation_ligne(simulation, line_summary=summary)
        self.assertEqual(enriched["ecart_avoir_moins_cout"], {"USD": "-6"})
        foreign = enrichir_simulation_ligne(simulation, line_summary=dict(summary, affectations_actives=[dict(allocation, devise="EUR", facture_exacte=False)]))
        self.assertIsNone(foreign["ecart_avoir_moins_cout"])


if __name__ == "__main__":
    unittest.main()
