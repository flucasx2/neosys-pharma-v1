import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ProvenanceReadContractTests(unittest.TestCase):
    def test_existing_cost_projection_get_uses_consistent_read_only_snapshot(self):
        api = (ROOT / "src/neosys_pharma/presentation/import_frais_api.py").read_text(encoding="utf-8")
        self.assertIn("@router.get(\"/cout-revient\"", api)
        self.assertIn("Depends(coherent_read_snapshot)", api)
        self.assertIn("Depends(guard(\"frais_import.consulter\"))", api)
        self.assertIn('exec_driver_sql("SET TRANSACTION READ ONLY")', api)
        self.assertIn("actor_id=request.state.p8_fee_actor_id", api)

    def test_reader_does_not_mutate_persistent_state(self):
        reader = (ROOT / "src/neosys_pharma/application/acquisition_cost_correction_plan_read_service.py").read_text(encoding="utf-8")
        projection = (ROOT / "src/neosys_pharma/application/import_cout_revient_service.py").read_text(encoding="utf-8")
        for source in (reader, projection):
            for forbidden in ("self.s.add(", "self.s.commit(", "self.s.flush(",
                              "self.s.delete(", "session.add(", "session.commit("):
                self.assertNotIn(forbidden, source)

    def test_ui_keeps_no_apply_banner_and_displays_provenance_evidence(self):
        ui = (ROOT / "src/neosys_pharma/presentation/web/p8_imports.js").read_text(encoding="utf-8")
        self.assertIn("PLAN DE CORRECTION — SIMULATION NON APPLIQUÉE À P3", ui)
        self.assertIn("Preuves de provenance", ui)
        self.assertIn("preuves_transferts", ui)
        self.assertIn("regularisation_references", ui)
        self.assertNotIn("plan-correction/appliquer", ui)

    def test_plan_output_carries_transfer_and_return_proof_references(self):
        planner = (ROOT / "src/neosys_pharma/domain/acquisition_cost_correction_plan.py").read_text(encoding="utf-8")
        for field in ("preuves_transferts", "preuves_retours_clients_liberes", "regularisation_references"):
            self.assertIn(f'"{field}"', planner)


if __name__ == "__main__":
    unittest.main()
