"""Static checks for the P4/P3 sale provenance hook (no DB needed)."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SaleLayerTraceContractTests(unittest.TestCase):
    def test_trace_hook_runs_after_the_existing_sale_movement_is_flushed(self):
        source = (ROOT / "src/neosys_pharma/application/stock_service.py").read_text(encoding="utf-8")
        body = source.split("def mouvement(", 1)[1].split("def _tracer_sortie_vente(", 1)[0]
        self.assertLess(body.index("self.ajouter(MouvementStockModel"), body.index("self._tracer_sortie_vente(move, balance)"))
        self.assertIn("if kind == 'VENTE' and physical < 0", body)
        self.assertNotIn("MouvementStockModel(", source.split("def _tracer_sortie_vente(", 1)[1].split("def entree(", 1)[0])

    def test_ambiguous_provenance_is_nonblocking_but_integrity_errors_are_not_swallowed(self):
        source = (ROOT / "src/neosys_pharma/application/stock_service.py").read_text(encoding="utf-8")
        body = source.split("def _tracer_sortie_vente(", 1)[1].split("def entree(", 1)[0]
        self.assertIn("proposal.get('statut') != 'UNIVOQUE'", body)
        self.assertIn("except AffectationCoucheError", body)
        self.assertNotIn("except IntegrityError", body)
        self.assertIn("cle_idempotence=f\"P4-VENTE:{move.id}\"", body)

    def test_individual_and_group_sales_keep_the_existing_vente_movement_path(self):
        individual = (ROOT / "src/neosys_pharma/application/caisse_service.py").read_text(encoding="utf-8")
        grouped = (ROOT / "src/neosys_pharma/application/encaissement_groupe_service.py").read_text(encoding="utf-8")
        self.assertIn("terminer_reservation(reservation.id,True,'VENTE','caisse.encaisser',True)", individual)
        self.assertIn('"VENTE", "caisse.encaisser", True', grouped)

    def test_movement_consultation_exposes_trace_status_without_a_write_route(self):
        api = (ROOT / "src/neosys_pharma/presentation/stock_api.py").read_text(encoding="utf-8")
        service = (ROOT / "src/neosys_pharma/application/stock_layer_assignment_service.py").read_text(encoding="utf-8")
        self.assertIn("statut_tracabilite_couches", api)
        self.assertIn("quantite_non_attribuable", service)
        self.assertNotIn("@router.post('/mouvements/{mouvement_id}/affectations-couches'", api)

    def test_prior_unassigned_movement_disables_single_layer_inference(self):
        service = (ROOT / "src/neosys_pharma/application/stock_layer_assignment_service.py").read_text(encoding="utf-8")
        self.assertIn("unlinked_history = any(event.get(\"couche_id\") is None for event in events)", service)
        self.assertIn("autoriser_couche_unique=not unlinked_history", service)


if __name__ == "__main__":
    unittest.main()
