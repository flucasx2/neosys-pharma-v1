import unittest

from neosys_pharma.domain.customer_return_layer_provenance import planifier_provenance_retour_client


class CustomerReturnLayerProvenanceTests(unittest.TestCase):
    def test_partial_return_from_one_fully_traced_layer(self):
        result = planifier_provenance_retour_client(
            quantite_retour=2, quantite_retournee_avant=3,
            sources=[{"quantite": 10, "affectations": [{"couche_id": "layer-a", "quantite": 10}]}],
        )
        self.assertEqual(result["statut"], "TRACE")
        self.assertEqual(result["affectations"], [{"couche_id": "layer-a", "quantite": 2}])

    def test_grouped_sale_or_more_than_one_source_is_not_guessed(self):
        source = {"quantite": 4, "affectations": [{"couche_id": "layer-a", "quantite": 4}]}
        result = planifier_provenance_retour_client(quantite_retour=2, sources=[source, source])
        self.assertEqual(result["statut"], "INDETERMINE")
        self.assertEqual(result["affectations"], [])

    def test_multiple_layers_trace_only_when_complete_source_is_returned_once(self):
        source = {"quantite": 10, "affectations": [
            {"couche_id": "layer-a", "quantite": 6},
            {"couche_id": "layer-b", "quantite": 4},
        ]}
        complete = planifier_provenance_retour_client(quantite_retour=10, sources=[source])
        self.assertEqual(complete["statut"], "TRACE")
        self.assertEqual(complete["affectations"], [
            {"couche_id": "layer-a", "quantite": 6},
            {"couche_id": "layer-b", "quantite": 4},
        ])
        partial = planifier_provenance_retour_client(quantite_retour=3, sources=[source])
        self.assertEqual(partial["statut"], "INDETERMINE")
        self.assertEqual(partial["affectations"], [])

    def test_multi_layer_partial_source_is_partiel(self):
        result = planifier_provenance_retour_client(quantite_retour=2, sources=[{
            "quantite": 10, "affectations": [{"couche_id": "layer-a", "quantite": 6}],
        }])
        self.assertEqual(result["statut"], "PARTIEL")
        self.assertEqual(result["affectations"], [])

    def test_prior_return_prevents_full_multi_layer_claim(self):
        result = planifier_provenance_retour_client(quantite_retour=8, quantite_retournee_avant=2, sources=[{
            "quantite": 10, "affectations": [
                {"couche_id": "layer-a", "quantite": 6},
                {"couche_id": "layer-b", "quantite": 4},
            ],
        }])
        self.assertEqual(result["statut"], "INDETERMINE")

    def test_no_source_and_invalid_quantities_remain_indeterminate(self):
        self.assertEqual(planifier_provenance_retour_client(quantite_retour=1, sources=[])["statut"], "INDETERMINE")
        self.assertEqual(planifier_provenance_retour_client(quantite_retour=0, sources=[])["statut"], "INDETERMINE")
        self.assertEqual(planifier_provenance_retour_client(quantite_retour=True, sources=[])["statut"], "INDETERMINE")


if __name__ == "__main__":
    unittest.main()
