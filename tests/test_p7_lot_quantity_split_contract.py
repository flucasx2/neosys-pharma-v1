import unittest
from pathlib import Path


class ReceptionLotSplitContractTests(unittest.TestCase):
    def test_additive_migration_keeps_historic_splits_unknown(self):
        migration = Path("migrations/versions/p7_20261214_01_lot_paid_free_quantities.py").read_text(encoding="utf-8")
        self.assertIn('down_revision = "p7_20261213_01"', migration)
        self.assertIn('"p7_lots_brouillon_reception", "p7_details_lots_reception"', migration)
        self.assertIn("nullable=True", migration)
        self.assertNotIn("UPDATE p7_", migration.upper())
        self.assertIn("quantite_payante_stock", migration)
        self.assertIn("quantite_gratuite_stock", migration)

    def test_api_requires_explicit_paid_and_free_command_quantities(self):
        api = Path("src/neosys_pharma/presentation/receptions_api.py").read_text(encoding="utf-8")
        self.assertIn("quantite_payante_commande: int = Field(strict=True", api)
        self.assertIn("quantite_gratuite_commande: int = Field(strict=True", api)
        self.assertNotIn("quantite_stock: int = Field", api)

    def test_service_persists_split_and_keeps_confirmation_as_stock_boundary(self):
        service = Path("src/neosys_pharma/application/reception_service.py").read_text(encoding="utf-8")
        self.assertIn("ventiler_quantites_lots(", service)
        self.assertIn("quantite_payante_stock=allocation.quantite_payante_stock", service)
        self.assertIn("quantite_gratuite_stock=allocation.quantite_gratuite_stock", service)
        self.assertIn('self.stock.entree(', service)
        self.assertIn('if any(a.quantite_payante_commande is None', service)

    def test_cost_projection_does_not_infer_historic_lot_split(self):
        projection = Path("src/neosys_pharma/domain/import_cout_revient.py").read_text(encoding="utf-8")
        self.assertIn('"VENTILATION_INCONNUE', projection)
        self.assertIn('item_purchase = (group_price * item_paid', projection)
        self.assertIn('"appliquee_au_stock": False', projection)


if __name__ == "__main__":
    unittest.main()
