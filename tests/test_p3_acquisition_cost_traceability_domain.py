import copy
import unittest
from decimal import Decimal

from neosys_pharma.domain.acquisition_cost_traceability import (
    diagnostiquer_tracabilite_lot,
    simuler_correction_couche,
)


def movement(mid, kind, delta, layer=None, acquisition=False):
    return {"mouvement_id": mid, "type": kind, "delta_physique": delta,
            "couche_id": layer, "entree_acquisition": acquisition}


class AcquisitionLayerTraceabilityTests(unittest.TestCase):
    def test_single_layer_stock_fully_available_is_traceable(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True)],
            stock_physique_courant=10)
        self.assertEqual(result["statut"], "TRACE")
        self.assertEqual(result["couches"][0]["quantite_disponible_attribuable"], 10)
        self.assertEqual(result["quantite_non_attribuable_totale"], 0)

    def test_partial_consumption_with_explicit_layer_link_is_traceable(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True),
                        movement("M2", "VENTE", -4, "L1")],
            stock_physique_courant=6)
        layer = result["couches"][0]
        self.assertEqual(layer["statut"], "TRACE")
        self.assertEqual(layer["quantite_disponible_attribuable"], 6)
        self.assertEqual(layer["quantite_vendue_tracee"], 4)

    def test_several_layers_same_lot_do_not_absorb_unlinked_sale(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10},
                     {"couche_id":"L2", "quantite_initiale":6}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True),
                        movement("M2", "ENTREE", 6, "L2", True),
                        movement("M3", "VENTE", -4)],
            stock_physique_courant=12)
        self.assertEqual(result["statut"], "PARTIEL")
        self.assertTrue(all(row["quantite_disponible_attribuable"] is None for row in result["couches"]))
        self.assertEqual(result["quantite_non_attribuable_totale"], 4)
        self.assertEqual(sum(row["quantite_vendue_tracee"] for row in result["couches"]), 0)

    def test_single_layer_sale_then_released_customer_return(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True),
                        movement("M2", "VENTE", -4),
                        movement("M3", "RETOUR_LIBERE", 1)],
            stock_physique_courant=7)
        layer = result["couches"][0]
        self.assertEqual(layer["statut"], "TRACE")
        self.assertEqual(layer["quantite_vendue_tracee"], 4)
        self.assertEqual(layer["quantite_retournee_client_tracee"], 1)
        self.assertEqual(layer["quantite_disponible_attribuable"], 7)
        simulated = simuler_correction_couche(diagnostic=result, couche_id="L1",
            valeur_p3_effective="100", valeur_p8_proposee="120", devise="EUR", p8_qualifie=True)
        self.assertEqual(simulated["variation_disponible_simulee"], "14.0000")
        self.assertEqual(simulated["variation_ventes_simulee"], "6.0000")

    def test_unique_layer_inference_is_disabled_by_unlinked_inbound(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True),
                        movement("M2", "AJUSTEMENT_ENTREE", 2),
                        movement("M3", "VENTE", -1)],
            stock_physique_courant=11, autoriser_couche_unique=False)
        self.assertEqual(result["statut"], "PARTIEL")
        self.assertIsNone(result["couches"][0]["quantite_disponible_attribuable"])
        self.assertEqual(result["quantite_non_attribuable_totale"], 3)

    def test_single_layer_transfer_out_is_traceable_at_source_only(self):
        source = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True),
                        movement("M2", "TRANSFERT_SORTIE", -3)],
            stock_physique_courant=7)
        destination = diagnostiquer_tracabilite_lot(
            couches=[], mouvements=[], stock_physique_courant=3)
        self.assertEqual(source["statut"], "TRACE")
        self.assertEqual(source["couches"][0]["quantite_transferee_tracee"], 3)
        self.assertEqual(destination["statut"], "INDETERMINE")

    def test_supplier_return_is_attributable_only_when_receipt_detail_link_is_supplied(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True),
                        movement("M2", "RETOUR_FOURNISSEUR", -2, "L1")],
            stock_physique_courant=8)
        self.assertEqual(result["couches"][0]["quantite_retournee_fournisseur_tracee"], 2)
        self.assertEqual(result["couches"][0]["statut"], "TRACE")

    def test_unlinked_supplier_return_is_not_guessed(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True),
                        movement("M2", "RETOUR_FOURNISSEUR", -2)],
            stock_physique_courant=8)
        self.assertEqual(result["statut"], "PARTIEL")
        self.assertEqual(result["quantite_non_attribuable_totale"], 2)
        self.assertEqual(result["couches"][0]["quantite_retournee_fournisseur_tracee"], 0)

    def test_late_cost_delta_is_simulated_across_available_and_sold_units(self):
        diagnostic = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True),
                        movement("M2", "VENTE", -4)], stock_physique_courant=6)
        result = simuler_correction_couche(diagnostic=diagnostic, couche_id="L1",
            valeur_p3_effective="100", valeur_p8_proposee="120", devise="EUR", p8_qualifie=True)
        self.assertEqual(result["ecart_total_propose"], "20.0000")
        self.assertEqual(result["variation_disponible_simulee"], "12.0000")
        self.assertEqual(result["variation_ventes_simulee"], "8.0000")
        self.assertFalse(result["calcul_monetaire_definitif"])

    def test_tiny_late_cost_delta_is_rounded_deterministically_without_loss(self):
        diagnostic = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":3}],
            mouvements=[movement("M1", "ENTREE", 3, "L1", True),
                        movement("M2", "VENTE", -1, "L1")], stock_physique_courant=2)
        result = simuler_correction_couche(diagnostic=diagnostic, couche_id="L1",
            valeur_p3_effective="1.0000", valeur_p8_proposee="1.0001", devise="EUR", p8_qualifie=True)
        self.assertEqual(result["variation_disponible_simulee"], "0.0001")
        self.assertEqual(result["variation_ventes_simulee"], "0.0000")
        self.assertEqual(Decimal(result["variation_disponible_simulee"])
                         + Decimal(result["variation_ventes_simulee"]), Decimal("0.0001"))

    def test_unassigned_historical_quantity_has_no_monetary_allocation(self):
        diagnostic = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":10},
                     {"couche_id":"L2", "quantite_initiale":5}],
            mouvements=[movement("M1", "ENTREE", 10, "L1", True),
                        movement("M2", "ENTREE", 5, "L2", True),
                        movement("M3", "VENTE", -3)], stock_physique_courant=12)
        result = simuler_correction_couche(diagnostic=diagnostic, couche_id="L1",
            valeur_p3_effective="100", valeur_p8_proposee="130", devise="EUR", p8_qualifie=True)
        self.assertEqual(result["statut_tracabilite"], "PARTIEL")
        self.assertIsNone(result["variation_disponible_simulee"])
        self.assertEqual(result["quantite_non_attribuable"], 3)
        self.assertIsNone(result["variation_non_attribuable"])
        self.assertIn("QUANTITES_COUCHE_PARTIELLES_OU_INDETERMINEES", result["bloquants"])

    def test_unqualified_p8_cost_does_not_produce_monetary_proposal(self):
        diagnostic = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id":"L1", "quantite_initiale":5}], mouvements=[],
            stock_physique_courant=5)
        result = simuler_correction_couche(diagnostic=diagnostic, couche_id="L1",
            valeur_p3_effective="50", valeur_p8_proposee="60", devise="EUR", p8_qualifie=False)
        self.assertIsNone(result["valeur_p8_proposee"])
        self.assertIsNone(result["ecart_total_propose"])
        self.assertIn("COUT_P8_NON_QUALIFIE", result["bloquants"])

    def test_read_only_functions_leave_input_evidence_unchanged(self):
        layers = [{"couche_id":"L1", "quantite_initiale":5}]
        events = [movement("M1", "ENTREE", 5, "L1", True)]
        before = copy.deepcopy((layers, events))
        diagnostic = diagnostiquer_tracabilite_lot(couches=layers, mouvements=events,
                                                    stock_physique_courant=5)
        simuler_correction_couche(diagnostic=diagnostic, couche_id="L1",
            valeur_p3_effective="50", valeur_p8_proposee="55", devise="EUR", p8_qualifie=True)
        self.assertEqual((layers, events), before)
        self.assertTrue(diagnostic["lecture_seule"])


if __name__ == "__main__":
    unittest.main()
