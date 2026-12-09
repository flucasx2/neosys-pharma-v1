"""Static contracts that remain runnable without SQLAlchemy/PostgreSQL."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class StockLayerAssignmentContractTests(unittest.TestCase):
    def test_prepared_migration_is_additive_and_linear_from_current_head(self):
        migration = (ROOT / "migrations/versions/p3_20261216_01_layer_movement_allocations.py").read_text(encoding="utf-8")
        self.assertIn('revision = "p3_20261216_01"', migration)
        self.assertIn('down_revision = "p8_20261215_01"', migration)
        self.assertIn('op.create_table(', migration)
        self.assertNotIn('op.drop_table(', migration.split("def upgrade():", 1)[1].split("def downgrade():", 1)[0])
        self.assertIn("BEFORE UPDATE OR DELETE", migration)
        self.assertIn("FOR UPDATE OF m,b", migration)

    def test_service_locks_movement_and_balance_and_never_commits(self):
        service = (ROOT / "src/neosys_pharma/application/stock_layer_assignment_service.py").read_text(encoding="utf-8")
        self.assertIn("with_for_update(of=(MouvementStockModel, StockEmplacementModel))", service)
        self.assertIn("self.s.flush()", service)
        self.assertNotIn("self.s.commit(", service)
        self.assertNotIn("StockService(", service)
        self.assertNotIn("MouvementStockModel(", service)
        self.assertNotIn("StockEmplacementModel(", service)

    def test_http_exposes_only_read_routes_for_assignment_register(self):
        api = (ROOT / "src/neosys_pharma/presentation/stock_api.py").read_text(encoding="utf-8")
        self.assertIn("@router.get('/mouvements/{mouvement_id}/affectations-couches'", api)
        self.assertIn("@router.get('/mouvements/{mouvement_id}/proposition-couche'", api)
        self.assertNotIn("@router.post('/mouvements/{mouvement_id}/affectations-couches'", api)
        self.assertIn("'affectations_couches':('stock.consulter',)", api)


if __name__ == "__main__":
    unittest.main()
