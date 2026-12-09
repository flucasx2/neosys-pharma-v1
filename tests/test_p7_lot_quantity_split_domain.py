import unittest

from neosys_pharma.domain.reception import ventiler_quantites_lots


class ReceptionLotQuantitySplitTests(unittest.TestCase):
    def test_multiple_lots_keep_paid_and_free_quantities_separate(self):
        rows = ventiler_quantites_lots([
            {"quantite_payante_commande": 3, "quantite_gratuite_commande": 1},
            {"quantite_payante_commande": 2, "quantite_gratuite_commande": 2},
        ], acceptee_payante=5, acceptee_gratuite=3,
            facteur_numerateur=1, facteur_denominateur=1)
        self.assertEqual([(row["quantite_stock"], row["quantite_payante_stock"],
                           row["quantite_gratuite_stock"]) for row in rows],
                         [(4, 3, 1), (4, 2, 2)])
        self.assertEqual(sum(row["quantite_payante_commande"] for row in rows), 5)
        self.assertEqual(sum(row["quantite_gratuite_commande"] for row in rows), 3)

    def test_factor_is_applied_and_retained_by_quantity_kind(self):
        rows = ventiler_quantites_lots([
            {"quantite_payante_commande": 2, "quantite_gratuite_commande": 1},
        ], acceptee_payante=2, acceptee_gratuite=1,
            facteur_numerateur=3, facteur_denominateur=1)
        self.assertEqual(rows[0]["quantite_payante_stock"], 6)
        self.assertEqual(rows[0]["quantite_gratuite_stock"], 3)
        self.assertEqual(rows[0]["quantite_stock"], 9)
        self.assertEqual((rows[0]["facteur_numerateur"], rows[0]["facteur_denominateur"]), (3, 1))

    def test_factor_that_rounds_either_quantity_kind_is_refused(self):
        with self.assertRaisesRegex(ValueError, "conversion.*entière"):
            ventiler_quantites_lots([
                {"quantite_payante_commande": 1, "quantite_gratuite_commande": 1},
            ], acceptee_payante=1, acceptee_gratuite=1,
                facteur_numerateur=1, facteur_denominateur=2)

    def test_paid_and_free_sums_must_match_line_independently(self):
        with self.assertRaisesRegex(ValueError, "séparément"):
            ventiler_quantites_lots([
                {"quantite_payante_commande": 4, "quantite_gratuite_commande": 0},
            ], acceptee_payante=3, acceptee_gratuite=1,
                facteur_numerateur=1, facteur_denominateur=1)

    def test_negative_missing_or_empty_lot_split_is_refused(self):
        for lot in (
            {"quantite_payante_commande": -1, "quantite_gratuite_commande": 1},
            {"quantite_payante_commande": 1},
            {"quantite_payante_commande": 0, "quantite_gratuite_commande": 0},
        ):
            with self.subTest(lot=lot), self.assertRaises(ValueError):
                ventiler_quantites_lots([lot], acceptee_payante=1, acceptee_gratuite=0,
                    facteur_numerateur=1, facteur_denominateur=1)

    def test_zero_acceptance_allows_no_lots(self):
        self.assertEqual(ventiler_quantites_lots([], acceptee_payante=0,
            acceptee_gratuite=0, facteur_numerateur=1, facteur_denominateur=1), [])


if __name__ == "__main__":
    unittest.main()
