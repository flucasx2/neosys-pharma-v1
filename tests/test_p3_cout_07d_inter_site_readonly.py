import unittest
from pathlib import Path

from neosys_pharma.domain.acquisition_cost_traceability import diagnostiquer_tracabilite_lot
from neosys_pharma.domain.acquisition_cost_provenance_partition import stabiliser_snapshot


ROOT = Path(__file__).resolve().parents[1]


def movement(mid, kind, delta, site, allocations=None, *, acquisition_layer=None):
    row = {"mouvement_id": mid, "type": kind, "delta_physique": delta, "site_id": site}
    if acquisition_layer:
        row.update(couche_id=acquisition_layer, entree_acquisition=True)
    else:
        row["affectations_persisted"] = allocations or []
    return row


class InterSiteTraceabilityTests(unittest.TestCase):
    def test_complete_transfer_keeps_layer_once_across_two_sites(self):
        events = [
            movement("receipt", "RECEPTION", 10, "site-a", acquisition_layer="layer-a"),
            movement("ship", "TRANSFERT_SORTIE", -4, "site-a", [
                {"couche_id": "layer-a", "quantite": 4, "methode_provenance": "EXPLICITE"}]),
            movement("receive", "TRANSFERT_ENTREE", 4, "site-b", [
                {"couche_id": "layer-a", "quantite": 4, "methode_provenance": "EXPLICITE"}]),
        ]
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-a", "quantite_initiale": 10}],
            mouvements=events, stock_physique_courant=10, autoriser_couche_unique=False)
        layer = result["couches"][0]
        self.assertEqual(result["statut"], "TRACE")
        self.assertEqual(layer["quantite_disponible_attribuable"], 10)
        self.assertEqual(result["quantite_disponible_attribuable_totale"], 10)
        site_by_move = {row["mouvement_id"]: row["site_id"]
                        for row in layer["mouvements_attribues"]}
        self.assertEqual(site_by_move["ship"], "site-a")
        self.assertEqual(site_by_move["receive"], "site-b")

    def test_partial_transfer_remains_in_transit_without_double_count(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-a", "quantite_initiale": 10}],
            mouvements=[
                movement("receipt", "RECEPTION", 10, "site-a", acquisition_layer="layer-a"),
                movement("ship", "TRANSFERT_SORTIE", -4, "site-a", [
                    {"couche_id": "layer-a", "quantite": 4, "methode_provenance": "EXPLICITE"}]),
            ], stock_physique_courant=6, autoriser_couche_unique=False)
        self.assertEqual(result["statut"], "TRACE")
        self.assertEqual(result["couches"][0]["quantite_disponible_attribuable"], 6)
        self.assertEqual(result["couches"][0]["quantites_tracees"]["transferts_sortie"], 4)

    def test_destination_sale_and_released_customer_return_stay_with_destination_site(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-a", "quantite_initiale": 10}],
            mouvements=[
                movement("receipt", "RECEPTION", 10, "site-a", acquisition_layer="layer-a"),
                movement("ship", "TRANSFERT_SORTIE", -4, "site-a", [
                    {"couche_id": "layer-a", "quantite": 4, "methode_provenance": "EXPLICITE"}]),
                movement("receive", "TRANSFERT_ENTREE", 4, "site-b", [
                    {"couche_id": "layer-a", "quantite": 4, "methode_provenance": "EXPLICITE"}]),
                movement("sale-b", "VENTE", -3, "site-b", [
                    {"couche_id": "layer-a", "quantite": 3, "methode_provenance": "EXPLICITE"}]),
                movement("return-b", "RETOUR_LIBERE", 1, "site-b", [
                    {"couche_id": "layer-a", "quantite": 1, "methode_provenance": "EXPLICITE"}]),
            ], stock_physique_courant=8, autoriser_couche_unique=False)
        layer = result["couches"][0]
        site_by_move = {row["mouvement_id"]: row["site_id"] for row in layer["mouvements_attribues"]}
        self.assertEqual(result["statut"], "TRACE")
        self.assertEqual(layer["quantites_tracees"]["ventes"], 3)
        self.assertEqual(layer["quantites_tracees"]["retours_clients"], 1)
        self.assertEqual(layer["quantite_disponible_attribuable"], 8)
        self.assertEqual(site_by_move["sale-b"], "site-b")
        self.assertEqual(site_by_move["return-b"], "site-b")

    def test_one_source_can_be_reconciled_to_multiple_destination_sites(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-a", "quantite_initiale": 10}],
            mouvements=[
                movement("receipt", "RECEPTION", 10, "site-a", acquisition_layer="layer-a"),
                movement("ship", "TRANSFERT_SORTIE", -5, "site-a", [
                    {"couche_id": "layer-a", "quantite": 5, "methode_provenance": "EXPLICITE"}]),
                movement("receive-b", "TRANSFERT_ENTREE", 2, "site-b", [
                    {"couche_id": "layer-a", "quantite": 2, "methode_provenance": "EXPLICITE"}]),
                movement("receive-c", "TRANSFERT_ENTREE", 3, "site-c", [
                    {"couche_id": "layer-a", "quantite": 3, "methode_provenance": "EXPLICITE"}]),
            ], stock_physique_courant=10, autoriser_couche_unique=False)
        self.assertEqual(result["statut"], "TRACE")
        self.assertEqual(result["couches"][0]["quantite_disponible_attribuable"], 10)
        self.assertEqual({row["site_id"] for row in result["couches"][0]["mouvements_attribues"]},
                         {"site-a", "site-b", "site-c"})

    def test_multiple_layers_follow_only_explicit_split_across_sites(self):
        movements = [
            movement("r-a", "RECEPTION", 6, "site-a", acquisition_layer="layer-a"),
            movement("r-b", "RECEPTION", 4, "site-a", acquisition_layer="layer-b"),
            movement("ship", "TRANSFERT_SORTIE", -5, "site-a", [
                {"couche_id": "layer-a", "quantite": 3, "methode_provenance": "EXPLICITE"},
                {"couche_id": "layer-b", "quantite": 2, "methode_provenance": "EXPLICITE"}]),
            movement("receive", "TRANSFERT_ENTREE", 5, "site-b", [
                {"couche_id": "layer-a", "quantite": 3, "methode_provenance": "EXPLICITE"},
                {"couche_id": "layer-b", "quantite": 2, "methode_provenance": "EXPLICITE"}]),
        ]
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-a", "quantite_initiale": 6},
                     {"couche_id": "layer-b", "quantite_initiale": 4}],
            mouvements=movements, stock_physique_courant=10, autoriser_couche_unique=False)
        self.assertEqual(result["statut"], "TRACE")
        self.assertEqual(result["quantite_disponible_attribuable_totale"], 10)
        self.assertEqual({row["couche_id"] for row in result["rattachements"]},
                         {"layer-a", "layer-b"})

    def test_unallocated_movement_is_not_inferred_even_with_one_layer(self):
        result = diagnostiquer_tracabilite_lot(
            couches=[{"couche_id": "layer-a", "quantite_initiale": 10}],
            mouvements=[
                movement("receipt", "RECEPTION", 10, "site-a", acquisition_layer="layer-a"),
                movement("ship", "TRANSFERT_SORTIE", -2, "site-a")],
            stock_physique_courant=8, autoriser_couche_unique=False)
        self.assertEqual(result["statut"], "PARTIEL")
        self.assertEqual(result["couches"][0]["quantite_disponible_attribuable"], None)
        self.assertEqual(result["mouvements_non_attribuables"][0]["motif"],
                         "PARTIE_DU_MOUVEMENT_SANS_AFFECTATION_PERSISTEE")

    def test_snapshot_canonicalization_is_order_independent(self):
        first = [{"site_id": "b", "preuves_transferts": [{"id": "2"}, {"id": "1"}]},
                 {"site_id": "a"}]
        second = [{"site_id": "a"},
                  {"preuves_transferts": [{"id": "1"}, {"id": "2"}], "site_id": "b"}]
        self.assertEqual(stabiliser_snapshot(first), stabiliser_snapshot(second))


class InterSiteReaderContractTests(unittest.TestCase):
    def test_reader_checks_each_discovered_site_before_reading_its_balances(self):
        source = (ROOT / "src/neosys_pharma/application/acquisition_cost_correction_plan_read_service.py").read_text(encoding="utf-8")
        gate = source.index("if not self._destinations_visibles(pending_sites")
        read = source.index("select(StockEmplacementModel)", gate)
        self.assertLess(gate, read)
        self.assertIn("received_by_destination_move[event.mouvement_destination_id] += int(event.quantite)", source)
        self.assertIn("source.ligne_transfert_id != event.ligne_transfert_id", source)
        self.assertIn('"CHAINE_INTERSITE_NON_RECONCILIEE"', source)
        self.assertIn("visibility_complete=False", source)
        self.assertIn('("stock.consulter", "frais_import.consulter")', source)
        partition = (ROOT / "src/neosys_pharma/domain/acquisition_cost_provenance_partition.py").read_text(encoding="utf-8")
        self.assertIn('"VISIBILITE_SITE_INSUFFISANTE"', partition)
        self.assertIn('"CHAINE_TRANSFERT_OPERATION_LIGNE_QUANTITE_INCOHERENTE"', source)

    def test_secondary_reads_are_scoped_to_authorized_sites_and_no_write_api_exists(self):
        source = (ROOT / "src/neosys_pharma/application/acquisition_cost_correction_plan_read_service.py").read_text(encoding="utf-8")
        for fragment in (
            "CoucheAcquisitionMouvementModel.site_id.in_(site_ids)",
            "StockEmplacementModel.site_id.in_(site_ids)",
            "RetourClientCoucheProvenanceModel.site_id.in_(site_ids)",
            "MouvementRetourFournisseurModel.site_id.in_(site_ids)",
        ):
            self.assertIn(fragment, source)
        for forbidden in ("self.s.add(", "self.s.commit(", "self.s.flush(", "self.s.delete("):
            self.assertNotIn(forbidden, source)

    def test_multisite_inventory_uses_exclusive_site_buckets_and_initial_totals(self):
        source = (ROOT / "src/neosys_pharma/application/acquisition_cost_correction_plan_read_service.py").read_text(encoding="utf-8")
        self.assertIn("trace_initial = 0", source)
        self.assertIn("trace_initial += lot_initial", source)
        self.assertIn("layers_by_id = {row.id_couche: row for row in layers}", source)
        self.assertIn("transfer_quantity_by_move[event.mouvement_destination_id] += int(event.quantite)", source)
        self.assertIn('"site_id": str(balance.site_id)', source)
        self.assertIn("return stabiliser_snapshot(result[\"dispositions\"])", source)


if __name__ == "__main__":
    unittest.main()
