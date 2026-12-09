import unittest
from pathlib import Path

from neosys_pharma.domain.transfer_layer_provenance import plan_destination_provenance


ROOT = Path(__file__).resolve().parents[1]


class TransferLayerProvenanceTests(unittest.TestCase):
    def test_single_fully_traced_layer_follows_partial_receipt(self):
        result = plan_destination_provenance(source_quantity=10,
            source_layers=[{"couche_id": "layer-a", "quantite": 10}],
            previously_received=0, previously_traced=0, received_quantity=4)
        self.assertEqual(result["allocations"], [{"couche_id": "layer-a", "quantite": 4}])
        self.assertEqual(result["statut_provenance"], "TRACE")

    def test_multiple_layers_are_carried_only_when_receipt_completes_known_remainder(self):
        result = plan_destination_provenance(source_quantity=10,
            source_layers=[{"couche_id": "layer-a", "quantite": 6},
                           {"couche_id": "layer-b", "quantite": 4}],
            previously_received=2, previously_traced=2, received_quantity=8,
            previous_layer_receipts=[{"couche_id": "layer-a", "quantite": 2}])
        self.assertEqual(result["allocations"], [
            {"couche_id": "layer-a", "quantite": 4}, {"couche_id": "layer-b", "quantite": 4}])
        self.assertEqual(result["statut_provenance"], "TRACE")

    def test_partial_multi_layer_receipt_stays_unattributed(self):
        result = plan_destination_provenance(source_quantity=10,
            source_layers=[{"couche_id": "layer-a", "quantite": 6},
                           {"couche_id": "layer-b", "quantite": 4}],
            previously_received=0, previously_traced=0, received_quantity=3)
        self.assertEqual(result["allocations"], [])
        self.assertEqual(result["statut_provenance"], "INDETERMINE")
        self.assertEqual(result["quantite_non_attribuable"], 3)

    def test_partial_source_trace_is_preserved_without_becoming_complete(self):
        result = plan_destination_provenance(source_quantity=10,
            source_layers=[{"couche_id": "layer-a", "quantite": 4}],
            previously_received=0, previously_traced=0, received_quantity=10)
        self.assertEqual(result["allocations"], [{"couche_id": "layer-a", "quantite": 4}])
        self.assertEqual(result["quantite_non_attribuable"], 6)
        self.assertEqual(result["statut_provenance"], "PARTIEL")

    def test_prior_untraced_receipt_prevents_later_inference(self):
        result = plan_destination_provenance(source_quantity=10,
            source_layers=[{"couche_id": "layer-a", "quantite": 6},
                           {"couche_id": "layer-b", "quantite": 4}],
            previously_received=3, previously_traced=0, received_quantity=7)
        self.assertEqual(result["allocations"], [])
        self.assertEqual(result["statut_provenance"], "INDETERMINE")

    def test_over_receipt_and_invalid_split_are_rejected(self):
        with self.assertRaises(ValueError):
            plan_destination_provenance(source_quantity=5, source_layers=[],
                previously_received=0, previously_traced=0, received_quantity=6)
        with self.assertRaises(ValueError):
            plan_destination_provenance(source_quantity=5,
                source_layers=[{"couche_id": "a", "quantite": 3}, {"couche_id": "a", "quantite": 2}],
                previously_received=0, previously_traced=0, received_quantity=1)


class TransferIntegrationContractTests(unittest.TestCase):
    def test_existing_movements_are_reused_and_lineage_is_written_in_workflow(self):
        source = (ROOT / "src/neosys_pharma/application/stock_service.py").read_text(encoding="utf-8")
        self.assertIn("physical_moves.append(movement)", source)
        self.assertIn("self._transfer_source_event(d,t,movement,transfer_line)", source)
        self.assertIn("self._transfer_destination_events(d,t,line,movement,permission)", source)
        self.assertEqual(source.count("MouvementStockModel("), 0)
        self.assertIn("mouvement_source_id=movement.id", source)
        self.assertIn("provenance_mouvements", source)

    def test_transfer_registry_migration_is_additive_and_immutable(self):
        migration = ROOT / "migrations/versions/p3_20261217_01_transfer_movement_provenance.py"
        source = migration.read_text(encoding="utf-8")
        self.assertIn('down_revision = "p3_20261216_01"', source)
        self.assertIn("CREATE TRIGGER p3_transfer_provenance_append_only", source)
        self.assertIn("CREATE TRIGGER p3_transfer_provenance_validate", source)
        self.assertIn("already_linked+NEW.quantite>source_qty", source)

    def test_transfer_detail_displays_unknown_quantities_and_layer_links(self):
        ui = (ROOT / "src/neosys_pharma/presentation/web/stock.js").read_text(encoding="utf-8")
        self.assertIn("row.provenance_mouvements", ui)
        self.assertIn("couche non attribuable", ui)
        self.assertIn("statut_provenance", ui)


if __name__ == "__main__":
    unittest.main()
