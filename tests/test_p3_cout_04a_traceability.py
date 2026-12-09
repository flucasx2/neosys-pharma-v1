import unittest

from neosys_pharma.domain.acquisition_cost_traceability import diagnostiquer_tracabilite_lot


class PriorUnassignedSaleTests(unittest.TestCase):
    def test_legacy_sale_is_not_inferred_from_single_layer_when_flag_is_disabled(self):
        diagnostic = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-1", "quantite_initiale": 8}],
            mouvements=[{"mouvement_id": "legacy-sale", "type": "VENTE",
                         "delta_physique": -2, "couche_id": None}],
            stock_physique_courant=6,
            autoriser_couche_unique=False,
        )
        self.assertEqual(diagnostic["statut"], "INDETERMINE")
        self.assertIsNone(diagnostic["couches"][0]["quantite_disponible_attribuable"])
        self.assertEqual(diagnostic["mouvements_non_attribuables"][0]["mouvement_id"], "legacy-sale")


if __name__ == "__main__":
    unittest.main()
