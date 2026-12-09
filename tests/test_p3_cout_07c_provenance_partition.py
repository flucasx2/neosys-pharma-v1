import unittest

from neosys_pharma.domain.acquisition_cost_provenance_partition import partitionner_dispositions
from neosys_pharma.domain.acquisition_cost_traceability import diagnostiquer_tracabilite_lot


class ProvenancePartitionTests(unittest.TestCase):
    def test_snapshot_supports_multiple_persisted_layers_on_one_movement(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-A", "quantite_initiale": 6},
                     {"couche_id": "layer-B", "quantite_initiale": 4}],
            mouvements=[{"mouvement_id": "receipt-A", "type": "RECEPTION",
                          "delta_physique": 6, "couche_id": "layer-A", "entree_acquisition": True},
                         {"mouvement_id": "receipt-B", "type": "RECEPTION",
                          "delta_physique": 4, "couche_id": "layer-B", "entree_acquisition": True},
                         {"mouvement_id": "sale-multi", "type": "VENTE", "delta_physique": -5,
                          "affectations_persisted": [
                              {"couche_id": "layer-A", "quantite": 3, "methode_provenance": "EXPLICITE"},
                              {"couche_id": "layer-B", "quantite": 2, "methode_provenance": "UNIVOQUE"}]}],
            stock_physique_courant=5,
        )
        self.assertEqual(result["statut"], "TRACE")
        self.assertEqual({row["couche_id"]: row["quantite_disponible_attribuable"]
                          for row in result["couches"]}, {"layer-A": 3, "layer-B": 2})
        self.assertEqual(len([row for row in result["rattachements"]
                              if row["mouvement_id"] == "sale-multi"]), 2)

    def test_snapshot_empty_assignment_never_falls_back_to_single_layer(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-A", "quantite_initiale": 10}],
            mouvements=[{"mouvement_id": "receipt", "type": "RECEPTION", "delta_physique": 10,
                          "couche_id": "layer-A", "entree_acquisition": True},
                         {"mouvement_id": "sale", "type": "VENTE", "delta_physique": -2,
                          "affectations_persisted": []}],
            stock_physique_courant=8,
        )
        self.assertEqual(result["statut"], "PARTIEL")
        self.assertIsNone(result["couches"][0]["quantite_disponible_attribuable"])
        self.assertEqual(result["mouvements_non_attribuables"][0]["quantite"], 2)

    def test_snapshot_rejects_partial_overrun_and_unknown_layer(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-A", "quantite_initiale": 10}],
            mouvements=[{"mouvement_id": "receipt", "type": "RECEPTION", "delta_physique": 10,
                          "couche_id": "layer-A", "entree_acquisition": True},
                         {"mouvement_id": "sale", "type": "VENTE", "delta_physique": -4,
                          "affectations_persisted": [
                              {"couche_id": "layer-A", "quantite": 3, "methode_provenance": "EXPLICITE"},
                              {"couche_id": "missing", "quantite": 1, "methode_provenance": "EXPLICITE"}]}],
            stock_physique_courant=6,
        )
        self.assertEqual(result["statut"], "PARTIEL")
        self.assertIn("AFFECTATION_COUCHE_PERSISTEE_INVALIDE_OU_HORS_PERIMETRE",
                      result["mouvements_non_attribuables"][0]["motif"])

    def test_exclusive_stock_sale_supplier_and_transfer_partition(self):
        result = partitionner_dispositions(
            couche_id="layer-A", quantite_initiale=100,
            stock=[{"bucket_ref": "stock:origin", "quantite": 20},
                   {"bucket_ref": "stock:destination", "quantite": 20,
                    "nature": "TRANSFERT_DESTINATION", "mouvement_source_id": "move-out"}],
            ventes=[{"bucket_ref": "sale-net", "quantite": 40}],
            quarantaines=[{"bucket_ref": "customer-quarantine", "quantite": 5}],
            retours_fournisseur=[{"bucket_ref": "supplier-return", "quantite": 5,
                                  "regularisation_documentee": False}],
            transferts_en_cours=[{"bucket_ref": "transfer-pending", "quantite": 10}],
        )
        self.assertEqual(result["statut"], "TRACE")
        self.assertEqual(sum(row["quantite"] for row in result["dispositions"]), 100)
        self.assertEqual(result["quantite_attribuable"], 100)
        vendor = next(row for row in result["dispositions"] if row["nature"] == "RETOUR_FOURNISSEUR_CONFIRME")
        self.assertFalse(vendor["regularisation_documentee"])

    def test_customer_release_is_counted_once_as_current_stock(self):
        result = partitionner_dispositions(
            couche_id="layer-A", quantite_initiale=10,
            stock=[{"bucket_ref": "stock-after-release", "quantite": 5,
                    "preuves_retours_clients_liberes": [{"id": "return-1", "quantite": 2}]}],
            ventes=[{"bucket_ref": "sale-net-of-release", "quantite": 5}],
            quarantaines=[], retours_fournisseur=[],
        )
        self.assertEqual(sum(row["quantite"] for row in result["dispositions"]), 10)
        self.assertEqual(sum(row["quantite"] for row in result["dispositions"]
                             if row["nature"] == "STOCK_DISPONIBLE"), 5)
        self.assertEqual(sum(row["quantite"] for row in result["dispositions"]
                             if row["nature"] == "VENTE"), 5)

    def test_partial_evidence_is_split_without_double_counting(self):
        result = partitionner_dispositions(
            couche_id="layer-A", quantite_initiale=10,
            stock=[{"bucket_ref": "stock-partial", "quantite": 6, "quantite_attribuable": 4}],
            ventes=[], quarantaines=[], retours_fournisseur=[],
        )
        self.assertEqual(sum(row["quantite"] for row in result["dispositions"]), 10)
        self.assertEqual(result["quantite_attribuable"], 4)
        self.assertEqual(result["quantite_non_attribuable"], 6)
        self.assertEqual(result["statut"], "PARTIEL")

    def test_missing_partition_remainder_is_unattributable(self):
        result = partitionner_dispositions(
            couche_id="layer-A", quantite_initiale=10,
            stock=[{"bucket_ref": "stock", "quantite": 6}],
            ventes=[], quarantaines=[], retours_fournisseur=[],
        )
        self.assertEqual(sum(row["quantite"] for row in result["dispositions"]), 10)
        self.assertEqual(result["quantite_non_attribuable"], 4)
        self.assertEqual(result["statut"], "PARTIEL")

    def test_unauthorized_site_returns_generic_diagnostic_only(self):
        result = partitionner_dispositions(
            couche_id="layer-A", quantite_initiale=10,
            stock=[], ventes=[], quarantaines=[], retours_fournisseur=[],
            visibility_complete=False,
        )
        self.assertEqual(result["motifs_blocage"], ["VISIBILITE_SITE_INSUFFISANTE"])
        self.assertNotIn("site_destination_id", str(result))
        self.assertNotIn("destination-secret", str(result))
        self.assertEqual(result["quantite_attribuable"], 0)

    def test_overlapping_or_inconsistent_evidence_blocks_whole_layer(self):
        result = partitionner_dispositions(
            couche_id="layer-A", quantite_initiale=10,
            stock=[{"bucket_ref": "stock", "quantite": 8}],
            ventes=[{"bucket_ref": "sale", "quantite": 4}],
            quarantaines=[], retours_fournisseur=[],
        )
        self.assertEqual(result["statut"], "INDETERMINE")
        self.assertEqual(result["quantite_attribuable"], 0)
        self.assertEqual(sum(row["quantite"] for row in result["dispositions"]), 10)

    def test_layers_in_same_lot_are_partitioned_independently(self):
        first = partitionner_dispositions(
            couche_id="layer-A", quantite_initiale=6,
            stock=[{"bucket_ref": "bin-A", "quantite": 2}],
            ventes=[{"bucket_ref": "sale-A", "quantite": 4}],
            quarantaines=[], retours_fournisseur=[],
        )
        second = partitionner_dispositions(
            couche_id="layer-B", quantite_initiale=4,
            stock=[{"bucket_ref": "bin-B", "quantite": 3}],
            ventes=[{"bucket_ref": "sale-B", "quantite": 1}],
            quarantaines=[], retours_fournisseur=[],
        )
        self.assertEqual(sum(row["quantite"] for row in first["dispositions"]), 6)
        self.assertEqual(sum(row["quantite"] for row in second["dispositions"]), 4)


if __name__ == "__main__":
    unittest.main()
